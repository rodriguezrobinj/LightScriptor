"""Los trabajos de «Traducir» vistos desde la ventana: pedirlos, seguirlos, pararlos y continuarlos. Los hace
lnc.sesion.translation.jobs en sus hilos; aquí solo se leen sus sucesos."""
import dataclasses
import queue
import threading
import time

import shiboken6

from lnc.motor import convert, translate
from lnc.motor.translate import PROFILES, profile_name
from lnc.motor.translate.remote import available as deferrable
from lnc.qt import qtk
from lnc.qt.qtk import messagebox
from lnc.sesion import translation as session
from lnc.util import sidefiles

WAIT = 200  # ms entre dos vistazos a los sucesos


def _request_models(found, name, api_key, url):
    try:
        found.put(translate.models(name, api_key, url))
    except Exception as e:  # TranslateError ya viene en español
        found.put(str(e) or type(e).__name__)


def _estimate(found, book, order, ids):
    try:
        found.put(session.plan_for(book, order, ids).estimate())
    except Exception as e:  # sin estimación se puede traducir igual
        sidefiles.log_error(f"Estimación de la traducción: {type(e).__name__}: {e}")
        found.put(None)


def limits_of(prefs):
    """Los topes que el usuario puso en «Plan y presupuesto…»: solo los que son un número mayor que cero."""
    saved = prefs.get("budget") if isinstance(prefs.get("budget"), dict) else {}
    return {k: saved[k] for k in ("requests", "tokens", "usd") if isinstance(saved.get(k), int | float) and saved[k] > 0}


def order_from(prefs, name, model, base, src, dst, mode="translate"):
    """El pedido a ese motor con lo elegido en «Plan y presupuesto…», sin lo que es de cada libro."""
    info = translate.ENGINES[name]
    judge = str(prefs.get("review_model") or "") if prefs.get("review_engine") in (None, "", name) else ""
    # Google gratis corta con peticiones seguidas y un modelo local va de una en una
    usual = 1 if info["kind"] == "google" or info.get("custom") else 3
    return translate.Order(
        engine=name, src=src, dst=dst, mode=mode, model=judge or model if mode == "review" else model,
        base=base if info.get("custom") else "", profile=profile_name(prefs),
        style={"variant": prefs.get("variant", ""), "honorifics": prefs.get("honorifics", True)} if mode == "translate" else {},
        workers=int(prefs.get("workers") or usual), letters=prefs.get("letters") or None, window=prefs.get("window") or None,
        reviewer=judge if mode == "translate" else "")


def bind_jobs(ui):
    """Pone en ui: run, review, resume_last, cancel, order_for, key_of, ready, limits, offer_resume, find_models, ask_estimate."""
    win, owner, book, view, done, work, prefs = ui.win, ui.owner, ui.book, ui.view, ui.done, ui.work, ui.prefs
    rows, table, status, progress = ui.rows, ui.table, ui.status, ui.progress

    # Qué se pide
    def order_for(mode, name="", chosen=None):
        """El pedido con lo elegido en la ventana y en las preferencias. name: otro motor que el de la ventana. chosen:
        preferencias que aún no se han aceptado (plan_view)."""
        here = not name or name == ui.engine.currentText()
        name = name or ui.engine.currentText()
        info, series = translate.ENGINES[name], work["series"]
        model = ui.model.currentText().strip() if here else prefs["models"].get(name) or info.get("model", "")
        style = {"notes": series.notes(owner.tr_notes, owner.tr_cards), "names": list(series.names),
                 "called": series.called(owner.tr_cards)}
        if mode == "translate":
            style |= {"kept": list(series.kept), "examples": session.examples(book)}
        order = order_from(prefs | (chosen or {}), name, model, ui.base.text().strip() if here else prefs.get("base") or
                           info.get("base", ""), ui.src.currentData(), ui.dst.currentData(), mode)
        return dataclasses.replace(order, glossary=tuple((a, b) for a, b in ui.terms()), style=order.style | style)

    def key_of(name):
        """La clave de ese motor: la de la ventana o, si es otro, la guardada para él y para nadie más."""
        return (ui.api_key.text() if name == ui.engine.currentText() else translate.unprotect(prefs["keys"].get(name, ""))).strip()

    def ready(name, title):
        if translate.ENGINES[name].get("key") and not key_of(name):
            messagebox.showerror(title, f"Falta la clave de {name}. Ponla en «Motor y claves…».", parent=win)
            owner.open_options("Traducción")
            return False
        if book.jobs:
            messagebox.showinfo(title, "Este libro ya tiene un trabajo en marcha en otra ventana: espera a que acabe o páusalo "
                                       "allí.", parent=win)
            return False
        return not book.trouble or ui.retry_save()  # lo nuevo tampoco se podría guardar

    def launch(job, title):
        ui.remember()
        work.update(thread=job, title=title, count=0, total=len(job.wanted), closing=False, late=0, failed={}, lots=set(), back=0,
                    unread=0, tokens=[0, 0], usd=0.0 if job.order.price is not None else None, began=time.monotonic())
        ui.resume_btn.hide()
        job.start()
        busy(True)
        progress_line()
        qtk.after(WAIT, poll)

    def run(again=False):
        if work["thread"]:  # «Pausar»: no sale nada más y lo que está en camino se espera y se guarda
            work["thread"].pause()
            ui.run_btn.setEnabled(False)
            ui.run_btn.setText("Pausando…")
            return
        ui.keep()
        if ui.src.currentData() == ui.dst.currentData():
            messagebox.showinfo("Traducir", "El idioma de origen y el de destino son el mismo.", parent=win)
            return
        if again:
            ids = [rows[i][0] for i in table.selection() if not table.rows[i].isHidden()]
        else:
            ids = [rows[i][0] for i, state in ui.state.items() if state == "Pendiente"]
        away = book.store.away() & set(ids)
        ids = [k for k in ids if k not in away]
        if away and not ids:
            messagebox.showinfo("Traducir", "Lo que falta lo tiene el servicio en un envío aplazado: pedirlo otra vez sería pagarlo dos "
                                            "veces. Recógelo con «Consultar ahora» o cancélalo en «Historial de trabajos…».", parent=win)
            return
        if not ids:
            messagebox.showinfo("Traducir", "Elige en la lista los párrafos que quieres volver a traducir." if again
                                else "No queda nada pendiente de traducir aquí.", parent=win)
            return
        if ready(ui.engine.currentText(), "Traducir"):
            ui.remember()
            order = order_for("translate")
            later = bool(prefs.get("deferred")) and not again
            if later and not deferrable(order):
                if not messagebox.askyesno("Traducir", f"Con {order.engine} · {order.model or 'este modelo'} no hay envíos aplazados.\n\n"
                                                       "¿Traducir ahora, al precio normal?", parent=win):
                    return
                later = False
            if not unsure(ids, order):
                return
            if later:
                ui.defer(ids, order)
            else:
                launch(session.Job(book, order, ids, key_of(order.engine), limits_of(prefs)), "Traduciendo")

    def unsure(ids, order):
        """Lo que salió y no se sabe si se cobró no se pide otra vez sin decirlo."""
        lost = book.store.unknown() & set(ids)
        if not lost:
            return True
        if order.price != (0.0, 0.0) and not messagebox.askyesno(
                "Traducir", f"{convert.counted(len(lost), 'párrafo se envió', 'párrafos se enviaron')} antes de que se cortara "
                            "el trabajo y no se sabe si el servicio los tradujo ni si los cobró.\n\n¿Pedirlos otra vez? Podrían "
                            "cobrarse dos veces.", parent=win):
            return False
        book.store.forget_unknown(lost)
        return True

    def resume_last():
        """«Continuar»: el último trabajo que quedó a medias, como se pidió entonces y con lo ya gastado contado."""
        ui.keep()
        found = book.unfinished()
        if not found:
            ui.resume_btn.hide()
            return
        last, ids = found
        order = translate.Order.load(last["request"])
        now = order_for("translate")
        if (order.engine, order.model) != (now.engine, now.model):
            other = messagebox.askyesno(
                "Continuar", f"Este trabajo se empezó con {order.engine}{f' · {order.model}' if order.model else ''} y ahora está "
                             f"elegido {now.engine}{f' · {now.model}' if now.model else ''}.\n\n¿Seguir con el de ahora? Lo ya "
                             "traducido se queda; solo cambia lo pendiente.", parent=win)
            order = dataclasses.replace(now, src=order.src, dst=order.dst) if other else order
        if ready(order.engine, "Continuar") and unsure(ids, order):
            launch(session.resume(book, last, order, ids, key_of(order.engine), limits_of(prefs)), "Traduciendo")

    def review():
        """La IA compara lo traducido con su original y marca lo que está mal, con una corrección que se acepta o
        se descarta. Revisa las filas elegidas (dos o más) o, si no, lo traducido de la lista que aún no miró;
        nunca lo corregido a mano, que ya lo vio una persona."""
        if work["thread"]:
            return
        ui.keep()
        name = prefs.get("review_engine") if prefs.get("review_engine") in translate.ENGINES else ui.engine.currentText()
        if translate.ENGINES[name]["kind"] not in translate.AI:
            messagebox.showinfo("Revisar con IA", "Solo una IA puede revisar la traducción: elige una en «Motor» "
                                                  "(OpenAI, DeepSeek, Gemini, Claude…).", parent=win)
            return
        picked = {i for i in table.selection() if not table.rows[i].isHidden()}
        ids = [k for i, (k, _, _) in rows.items() if k in done and not done[k]["hand"]
               and done[k].get("dst", ui.dst.currentData()) == ui.dst.currentData()
               and (i in picked if len(picked) > 1 else not ui.reviewed(k))]
        if not ids:
            messagebox.showinfo("Revisar con IA", "Aquí no queda nada traducido sin revisar. Para revisar otra vez, "
                                                  "elige dos párrafos o más (lo corregido a mano no se revisa).",
                                parent=win)
            return
        if ready(name, "Revisar con IA"):
            launch(session.Job(book, order_for("review", name), ids, key_of(name), limits_of(prefs)), "Revisando")

    def cancel():
        """Corta también lo que está en camino. Lo guardado se queda; lo cortado quizá se cobre igual."""
        if work["thread"]:
            work["thread"].cancel()
            for widget in (ui.run_btn, ui.cancel_btn):
                widget.setEnabled(False)
            ui.cancel_btn.setText("Cancelando…")

    # Seguirlo
    def busy(on):
        ui.run_btn.setText("Pausar" if on else "Traducir")
        ui.run_btn.setEnabled(True)
        ui.run_btn.setToolTip("No pide nada más; lo que está en camino se espera y se guarda" if on else "")
        ui.cancel_btn.setEnabled(True)
        ui.cancel_btn.setText("Cancelar")
        ui.cancel_btn.setVisible(on)
        progress.setVisible(on)
        progress.setRange(0, max(1, work["total"]))
        progress.setValue(work["count"])
        for widget in ui.idle_only:
            widget.setEnabled(not on)
        ui.count()
        if not on:
            ui.check()  # la tanda acabó: sus avisos
            offer_resume()

    def offer_resume():
        found = book.unfinished()
        ui.resume_btn.setVisible(bool(found))
        if found:
            ui.resume_btn.setToolTip(f"Sigue el último trabajo donde quedó ({found[0]['state']}): faltan "
                                     f"{convert.counted(len(found[1]), 'párrafo')}")

    def progress_line():
        """«Traduciendo… 40 de 120 párrafos guardados (33 %)», con lo que está en camino, lo que falló y lo gastado."""
        count, total, usage = work["count"], max(1, work["total"]), work["tokens"]
        parts = [f"{work['title']}… {count} de {work['total']} párrafos ({100 * count // total} %)"]
        if len(work["lots"]) > work["back"]:
            parts.append(f"{convert.counted(len(work['lots']) - work['back'], 'lote')} en camino")
        if work["failed"]:
            parts.append(f"{len(work['failed'])} sin traducir")
        if work["late"]:
            parts.append(convert.counted(work["late"], "llegó tarde", "llegaron tarde"))
        spent = translate.format_usage(*usage, "" if work["usd"] is None else work["thread"].order.model,
                                       usd=work["usd"]) if sum(usage) else ""
        if spent:
            parts.append(spent)
        took = time.monotonic() - work["began"]
        if count > 60 and took > 20:  # con menos muestra, el tiempo que falta es inventado
            left = took / count * (total - count)
            parts.append(f"quedan ~{max(1, round(left / 60))} min")
        status.setText(" · ".join(parts))

    def poll():
        if not shiboken6.isValid(win) or not work["thread"]:
            return
        job, touched, reviewed, ended = work["thread"], False, set(), None
        while ended is None:
            try:
                kind, *data = job.events.get_nowait()
            except queue.Empty:
                break
            if kind == "done":
                put, late, problems = data
                touched = True
                work["count"] += len(put) + len(late)
                work["late"] += len(late)
                work["back"] += bool(put or late or problems)
                work["failed"] |= problems
            elif kind == "failed":
                work["back"] += 1
                work["failed"] |= dict.fromkeys(data[0], data[1])
            elif kind == "reviewed":
                touched, reviewed = True, reviewed | data[0]
                work["unread"] += data[1]
                if job.order.mode == "review":
                    work["count"] += len(data[0])
                    work["back"] += 1
            elif kind == "sent":
                work["lots"].add(data[0])
            elif kind == "usage":
                work["tokens"][0] += data[0]
                work["tokens"][1] += data[1]
                if data[2] is None:
                    work["usd"] = None
                elif work["usd"] is not None:
                    work["usd"] += data[2]
            elif kind == "say":
                work["said"] = data[0]
            elif kind == "trouble":
                ui.show_trouble()
            elif kind == "log":
                sidefiles.log_error(data[0])
            elif kind == "end":
                ended = data
        if touched or ended:
            ui.keep()  # lo que se está escribiendo, antes: cuenta como corregido a mano
            ui.refresh(view.sync())
            if work["shown"] in rows and rows[work["shown"]][0] in reviewed:
                ui.notes()  # la fila a la vista: su fallo y su corrección, sin tener que elegirla otra vez
            progress.setValue(work["count"])
            progress_line()
        if ended:
            finish(job, *ended)
        else:
            qtk.after(WAIT, poll)

    def finish(job, state, error):
        work["thread"] = None
        session.remember_series(ui.pdf, ui.series)
        ui.show_trouble()
        if work["closing"] and ui.finish_close():
            return
        busy(False)
        ui.notes()
        left = work["total"] - work["count"]
        if job.order.mode == "review":
            bad = ui.states["Con fallos"]
            found = (f"{convert.counted(bad, 'párrafo')} con fallos."
                     + (" Están en el filtro «Con fallos»; elige uno para ver qué le pasa." if bad else ""))
            unread = work["unread"] + left
            if state == "terminado" and not unread:
                status.setText(f"Revisión terminada: {found}")
            else:
                status.setText(f"La revisión quedó a medias: {convert.counted(unread, 'párrafo')} sin revisar y {found} Pulsa "
                               "«Revisar con IA» para seguir con lo que falta.")
        elif state in ("pausado", "cancelado"):
            status.setText(f"Traducción {state.replace('ausado', 'ausada').replace('ancelado', 'ancelada')}: {work['count']} de "
                           f"{work['total']} párrafos guardados. «Continuar» sigue donde quedó."
                           if ui.resume_btn.isVisibleTo(win) else work["line"])
        elif left and state != "terminado":
            status.setText(f"La traducción quedó a medias: {work['count']} de {work['total']} párrafos guardados, "
                           f"{left} sin traducir. {work['line']}")
        if error and not book.trouble:  # lo del disco ya lo dice el aviso, que no se va
            messagebox.showerror("Traducir", error, parent=win)

    # Cuánto va a costar
    def ask_estimate():
        """Calcula en un hilo, un momento después del último cambio, lo que gastaría «Traducir», y lo añade a la línea de
        estado. Es el mismo plan que se ejecuta."""
        work["guess"] += 1
        qtk.after(150, estimate, work["guess"])

    def estimate(turn):
        if not shiboken6.isValid(win) or turn != work["guess"] or work["thread"]:
            return
        away = book.store.away()
        ids = [rows[i][0] for i, state in ui.state.items() if state == "Pendiente" and rows[i][0] not in away]
        work["estimate"] = None
        if not ids:
            return
        found = queue.Queue()
        threading.Thread(target=_estimate, args=(found, book, order_for("translate"), ids), daemon=True).start()

        def wait():
            if not shiboken6.isValid(win) or turn != work["guess"] or work["thread"]:
                return
            try:
                got = found.get_nowait()
            except queue.Empty:
                qtk.after(100, wait)
                return
            work["estimate"] = got
            if got and status.text() == work["line"]:
                work["line"] += f" · {translate.summary_line(got)}"
                status.setText(work["line"])

        qtk.after(20, wait)

    def find_models():
        """Pide a la API los modelos de hoy con esta clave, en un hilo: sin conexión tardaría en fallar."""
        name, info = ui.engine.currentText(), translate.ENGINES[ui.engine.currentText()]
        if info.get("key") and not ui.api_key.text().strip():
            messagebox.showerror("Traducir", f"Falta la clave de {name}: sin ella la API no da la lista.", parent=win)
            return
        found, url = queue.Queue(), ui.base.text().strip() if info.get("custom") else ""

        ui.models_btn.setEnabled(False)
        ui.models_btn.setText("Buscando…")
        threading.Thread(target=_request_models, args=(found, name, ui.api_key.text().strip(), url), daemon=True).start()

        def wait():
            if not shiboken6.isValid(win):
                return
            try:
                result = found.get_nowait()
            except queue.Empty:
                qtk.after(200, wait)
                return
            ui.models_btn.setText("Buscar modelos")
            ui.models_btn.setEnabled(work["thread"] is None)
            if isinstance(result, str) or not result or ui.engine.currentText() != name:
                if ui.engine.currentText() == name:
                    messagebox.showerror("Traducir", result or f"{name} no devolvió ningún modelo.", parent=win)
                return
            qtk.fill_choices(ui.model, result, ui.model.currentText().strip())
            status.setText(f"{name} ofrece {convert.counted(len(result), 'modelo')}: elige uno en «Modelo».")

        qtk.after(200, wait)

    ui.limits = lambda: limits_of(prefs)
    for fn in (run, review, resume_last, cancel, order_for, key_of, ready, offer_resume, find_models, ask_estimate):
        setattr(ui, fn.__name__, fn)
    ui.profile_title = lambda: PROFILES[profile_name(prefs)].title
