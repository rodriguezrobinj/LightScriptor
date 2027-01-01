"""La lista de «Traducir»: qué filas hay, en qué estado está cada una y lo que se corrige en ellas a mano."""
import collections
import re
import threading
import time

import shiboken6
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QMenu

from lnc.motor import convert, translate
from lnc.motor.translate import flat
from lnc.qt import qtk
from lnc.qt.qtk import messagebox
from lnc.sesion.translation import remember_series, service
from lnc.sesion.translation.exchange import known_elsewhere

from .views import DONE_STATES, ENGINE_ROLE, LANG_ROLE, MARKUP, lang_code

TO_DECIDE = (service.LATE, service.OTHER, service.TWIN)  # otras versiones que piden mirarlas; las demás son historia


def bind_rows(ui):
    """Pone en ui lo que hace la lista: fill, refresh, count, keep, pick, apply…"""
    win, owner, book, view, done = ui.win, ui.owner, ui.book, ui.view, ui.done
    work, rows, index, table, chips, status = ui.work, ui.rows, ui.index, ui.table, ui.chips, ui.status
    box, sections, warnings = ui.translation_box, ui.sections, ui.warnings
    states, pending, pairs_now = collections.Counter(), collections.Counter(), collections.Counter()
    state, spoken, blocks = {}, {}, {}  # fila -> estado; fila -> idiomas; bloque -> id
    sense, unread = {}, {}  # (original, traducción, idiomas) -> (avisos, indicios); las que faltan por mirar -> sus párrafos
    shifted = set()  # filas del filtro «Posibles cambios de sentido»

    # Estado de cada fila
    def reviewed(k):
        """Lo que dijo la IA revisora de la traducción de k tal como está ahora, o None: si la traducción
        cambió después, aquello ya no vale."""
        entry = done.get(k) or {}
        found = entry.get("review")
        return found if found and found.get("for") == translate.key(entry["text"]) else None

    def pair_of(k, text):
        entry = done[k]
        return text, entry["text"], entry.get("src", "auto"), entry.get("dst", ui.dst.currentData())

    def sensed(k, text):
        """(avisos, indicios) del sentido de esta traducción. Mirarlo cuesta milisegundos y un libro tiene miles: por tandas, y
        la fila cambia de estado cuando le toca."""
        pair = pair_of(k, text)
        if pair not in sense:
            if not unread:
                qtk.after(30, look)
            unread.setdefault(pair, set()).add(k)
        return sense.get(pair, ((), ()))

    def look():
        if not shiboken6.isValid(win):
            return
        until, found = time.perf_counter() + 0.02, set()
        while unread and time.perf_counter() < until:
            pair = next(iter(unread))
            sense[pair] = translate.meaning(*pair), translate.hints(*pair)
            ids = unread.pop(pair)
            if any(sense[pair]):
                found |= ids
        if unread:
            qtk.after(5, look)
        if found:
            refresh(found)

    def state_of(k, text, glossary):
        entry = done.get(k)
        if not entry:
            return "Pendiente"
        now = ui.places[k].now if k in ui.places else ""
        if now and flat(now) == flat(entry["text"]):
            return "Aplicado"
        if entry["hand"]:
            return "A mano"
        found = reviewed(k)
        if found and not found.get("ok"):
            return "Con fallos"
        if translate.doubts(text, entry["text"], entry.get("dst", ui.dst.currentData()), glossary) or sensed(k, text)[0]:
            return "Dudoso"
        return "Revisado" if found else "De la serie" if entry.get("memory") else "Traducido"

    def why_shifted(k, text, now):
        """Por qué está la fila en «Posibles cambios de sentido». Los avisos ya la ponen en «Dudosos», salvo que la traducción
        sea de la persona o esté en el libro: ahí no hay otro sitio donde verlos."""
        if k not in done:
            return []
        strong, weak = sensed(k, text)
        return [*(strong if now in ("A mano", "Aplicado") else ()), *weak]

    def langs(k):
        """(origen, destino) con que se tradujo k, o None si no tiene traducción."""
        entry = done.get(k)
        return (entry.get("src", "auto"), entry.get("dst", ui.dst.currentData())) if entry else None

    def tally(iid, new, pair):
        """Pone al día las cuentas con el estado nuevo de una fila, sin recorrer las demás."""
        old, size = state.get(iid), len(rows[iid][2])
        for value, sign in ((old, -1), (new, 1)):
            if value is not None:
                states[value] += sign
                pending["letters"] += sign * size * (value == "Pendiente")
        if spoken.get(iid):
            pairs_now[spoken[iid]] -= 1
        if pair:
            pairs_now[pair] += 1
        state[iid], spoken[iid] = new, pair
        (shifted.add if why_shifted(rows[iid][0], rows[iid][2], new) else shifted.discard)(iid)

    def spoken_mark(pair):
        """«EN → ES» bajo el estado; en color de aviso si el destino no es el elegido arriba."""
        return (f"{lang_code(pair[0])} → {lang_code(pair[1])}", pair[1] != ui.dst.currentData()) if pair else None

    # Llenar
    def place():
        """Los párrafos de todo el libro de hoy, cada uno con su id."""
        if work["blocks"] is owner.book.blocks and ui.places:
            return
        units = [(title, translate.units(owner.book, start, end)) for start, end, title in sections]
        found = book.place([(title, [text for _, _, text in part]) for title, part in units])
        view.sync()
        ui.places, ui.twins = {p.id: p for p in found}, collections.defaultdict(list)
        for p in found:
            ui.twins[translate.key(p.text)].append(p.id)
        blocks.clear()
        blocks.update((k, (p.id, prefix)) for (k, prefix, _), p in zip((u for _, part in units for u in part), found))
        work["blocks"] = owner.book.blocks

    def fill():
        keep()
        before, work["shown"] = work["blocks"], None
        now = owner.translation_sections()
        if now != sections:
            # el mismo capítulo aunque haya cambiado de sitio: con su posición, se traducía otro
            old = sections[ui.scope.currentData()] if ui.scope.currentData() is not None and before else None
            chosen = next((n for same in (lambda a, title: owner.book.blocks[a] == before[old[0]],
                                          lambda a, title: title == old[2])
                           for n, (a, _, title) in enumerate(now, 1) if same(a, title)), 0) if old else 0
            sections[:] = now
            ui.scope.clear()
            ui.scope.addItem("Todo el libro", None)
            for n, (_, _, title) in enumerate(sections):
                ui.scope.addItem(title, n)
            ui.scope.setCurrentIndex(chosen)
            work["blocks"] = None
        place()
        start, end = sections[ui.scope.currentData()][:2] if ui.scope.currentData() is not None else (0, len(owner.book.blocks))
        mine = [(str(n), *found) for n, found in blocks.items() if start <= n < end]
        taken = known_elsewhere(book, ui.memory, [k for _, k, _ in mine if k not in done], ui.dst.currentData())
        if taken:
            put(taken, quiet=True)
        table.delete(*table.get_children())
        for each in (rows, index, state, spoken, states, pending, pairs_now, shifted):
            each.clear()
        glossary, batch = ui.terms(), []
        for iid, k, prefix in mine:
            text = ui.places[k].text
            rows[iid] = k, prefix, text
            index[k] = [iid]
            tally(iid, state_of(k, text, glossary), langs(k))
            batch.append((iid, (("# " if prefix == "# " else "") + text, done.get(k, {}).get("text", ""), state[iid]), ()))
        table.insert_batch("", batch)
        for iid, pair in spoken.items():
            table.rows[iid].setData(0, ENGINE_ROLE, done.get(rows[iid][0], {}).get("engine"))
            if pair:
                table.rows[iid].setData(2, LANG_ROLE, spoken_mark(pair))
        pick()
        count(filters=True)
        ui.check()
        if taken:
            status.setText(f"{convert.counted(len(taken), 'párrafo')} ya traducidos en otros tomos de la serie: están "
                           f"en el filtro «De la serie».")

    def renew(event):
        """Al volver a esta ventana tras cambiar el libro en la principal (Ctrl+Z): las filas y los tramos eran de antes."""
        if (event.type() == QEvent.Type.WindowActivate and owner.book is win.parts["book"]
                and work["blocks"] is not owner.book.blocks and not work["thread"]):
            fill()

    # Cuentas y filtros
    def count(filters=False):
        """Las cuentas de los filtros y la línea de estado. filters: además, vuelve a pasar el filtro a toda la lista."""
        if not work["thread"]:
            letters = f"{pending['letters']:,}".replace(",", ".")
            work["line"] = (f"{convert.counted(states['Pendiente'], 'párrafo pendiente', 'párrafos pendientes')} de {len(rows)} · "
                            f"{letters} caracteres por traducir")
            status.setText(work["line"])
            ui.ask_estimate()
        ui.apply_btn.setEnabled(bool(done) and work["thread"] is None)
        many = {"all": len(rows), "done": sum(states[s] for s in DONE_STATES), "warn": sum(k in index for k in warnings),
                "decide": sum(undecided(k) for k in list(book.alternatives) if k in index), "sense": len(shifted)}
        for key, chip in chips.items():
            label = re.sub(r" \(\d+\)$", "", chip.text())
            chip.setText(f"{label} ({many[key] if key in many else states[key]})")  # como los del informe: «Todos (12)»
        for key in ("decide", "sense"):
            chips[key].setVisible(bool(many[key]) or chips[key].isChecked())
        pairs = sorted(((pair, n) for pair, n in pairs_now.items() if n > 0), key=lambda p: -p[1])
        if pairs != work.get("pairs"):
            work["pairs"], chosen = pairs, ui.lang_filter.currentData()
            ui.lang_filter.clear()
            ui.lang_filter.addItem("Todos los idiomas", None)
            for (a, b), n in pairs:
                # «es>ja» y no la tupla: Qt la devuelve como lista y no se encontraría
                ui.lang_filter.addItem(f"{translate.LANGS.get(a, a)} → {translate.LANGS.get(b, b)} ({n})", f"{a}>{b}")
            ui.lang_filter.setCurrentIndex(max(0, ui.lang_filter.findData(chosen)))
            filters = filters or ui.lang_filter.currentData() != chosen
        if filters:
            show_rows()

    def undecided(k):
        """¿Tiene otra versión que hay que mirar? Llegó tarde, viene de fuera o la frase se repite con otra traducción."""
        return any(v["why"] in TO_DECIDE for v in book.alternatives.get(k, ()))

    def show_rows(only=None):
        """Solo las filas del filtro elegido que tienen lo buscado, en el original o en la traducción. only: las que se miran."""
        want = next(key for key, chip in chips.items() if chip.isChecked())
        query, pair, keys = ui.search.text().strip().lower(), ui.lang_filter.currentData(), work["only"]
        table.setUpdatesEnabled(False)
        for iid in only if only is not None else table.rows:
            item, k = table.rows[iid], rows[iid][0]
            shown = (want == "all" or state[iid] == want or (want == "done" and state[iid] in DONE_STATES)
                     or (want == "warn" and k in warnings) or (want == "decide" and undecided(k)) or (want == "sense" and iid in shifted))
            shown = shown and (keys is None or k in keys) and (pair is None or ">".join(langs(k) or ()) == pair)
            hidden = not shown or bool(query and query not in item.text(0).lower() and query not in item.text(1).lower())
            if hidden != item.isHidden():
                item.setHidden(hidden)
        table.setUpdatesEnabled(True)

    def step(delta):
        """«Anterior» y «Siguiente»: la fila de al lado que se ve, sin perder lo corregido."""
        current = table.currentItem()
        item = (table.itemBelow if delta > 0 else table.itemAbove)(current) if current else table.topLevelItem(0)
        while item is not None and item.isHidden():
            item = (table.itemBelow if delta > 0 else table.itemAbove)(item)
        if item is not None:
            table.selection_set(item.data(0, qtk.IID))
            table.see(item.data(0, qtk.IID))
            box.setFocus()

    def refresh(ids):
        """Pone al día las filas de esos párrafos, y solo esas."""
        glossary, changed = ui.terms(), []
        for k in ids:
            for iid in index.get(k, ()):
                text, new, pair = done.get(k, {}).get("text", ""), state_of(k, rows[iid][2], glossary), langs(k)
                table.rows[iid].setData(0, ENGINE_ROLE, done.get(k, {}).get("engine"))
                if table.set(iid, "trans") != text:
                    table.set(iid, "trans", text)
                if new != state[iid]:
                    table.set(iid, "state", new)
                if pair != spoken[iid] or pair and table.rows[iid].data(2, LANG_ROLE) is None:
                    table.rows[iid].setData(2, LANG_ROLE, spoken_mark(pair))
                tally(iid, new, pair)
                changed.append(iid)
                if iid == work["shown"] and flat(box.toPlainText()) == flat(work["loaded"]):
                    show_text(text)
        show_rows(changed)
        count()
        if work["shown"] in changed:
            notes()  # el motivo de lo que se acaba de corregir: ni se queda el viejo ni falta el nuevo

    # Escribir
    def put(changed, quiet=False, **more):
        """Guarda cambios hechos aquí ({id: traducción o None}) y los enseña."""
        book.languages(ui.src.currentData(), ui.dst.currentData())
        book.put(changed, **more)
        ids = view.sync()
        remember_series(ui.pdf, ui.series)
        ui.show_trouble()
        if not quiet:
            refresh(ids)

    def show_text(text):
        """Pone un texto en el cuadro sin que parezca escrito a mano."""
        iid = work["shown"]
        engine = done.get(rows[iid][0], {}).get("engine", "") if iid in rows else ""
        ui.credit.display({engine})
        work["loaded"] = text
        if box.toPlainText() != text:
            box.setPlainText(text)
        view.held = None

    def typing():
        """Lo que se escribe manda: lo que llegue mientras tanto para ese párrafo queda de alternativa."""
        iid = work["shown"]
        if iid in rows and flat(box.toPlainText()) != flat(work["loaded"]):
            view.held = rows[iid][0]

    def keep():
        """Guarda lo corregido a mano en el párrafo que se estaba viendo."""
        iid = work["shown"]
        if iid not in rows:
            return
        k, new = rows[iid][0], flat(box.toPlainText())
        if new == flat(work["loaded"]):
            view.held = None
            return
        old = done.get(k, {})
        entry = {"text": new, "hand": True, "src": old.get("src", ui.src.currentData()),
                 "dst": old.get("dst", ui.dst.currentData()), "source": rows[iid][2]} if new else None
        if entry and (origin := old.get("engine") or (new == work.get("similar") and work.get("similar_engine"))):
            entry["engine"] = origin
        # Escrita de una vez aunque se guarde en varias: solo la primera deja la de antes en «Otras versiones»
        put({k: entry}, why=None if work["edited"] == k else service.BEFORE)
        work["loaded"], work["edited"], view.held = box.toPlainText(), k, None
        ui.check()

    def pick():
        keep()
        selected = table.selection()
        iid = work["shown"] = selected[0] if selected else None
        work["edited"] = None
        ui.original_box.setPlainText(rows[iid][2] if iid else "")
        show_text(done.get(rows[iid][0], {}).get("text", "") if iid else "")
        box.setEnabled(iid is not None)
        ui.typing.stop()  # el texto puesto ya está revisado: no es algo que se haya escrito
        found = notes()
        if found and found[0].startswith("Dudoso"):
            status.setText(found[0])
        near = translate.similar(rows[iid][2], ui.sources) if iid and ui.sources and state[iid] == "Pendiente" else None
        work["similar_engine"] = ui.memory[ui.sources[near[0]]].get("engine") if near else None
        work["similar"] = ui.memory[ui.sources[near[0]]]["text"] if near else None
        ui.similar_row.setVisible(bool(near))
        if near:
            entry = ui.memory[ui.sources[near[0]]]
            where = f"el tomo {entry['volume']}" if entry["volume"] else "otro tomo"
            texts = " / ".join(f"«{convert._cut(MARKUP.sub('', t))}»" for t in entry.get("variants") or [entry["text"]])
            ui.similar_label.setText(f"Parecido ({round(100 * near[1])} %) en {where} de la serie: "
                                     f"«{convert._cut(MARKUP.sub('', near[0]))}» → {texts}")

    def notes():
        """Bajo la traducción elegida, por qué merece otro vistazo: lo dudoso, lo que dijo la IA y sus avisos de español."""
        iid = work["shown"]
        lines, now = [], state.get(iid, "") if iid in rows else ""
        k = rows[iid][0] if iid in rows else None
        found = reviewed(k) if now == "Con fallos" else None
        fix = bool(found and found.get("fix"))
        for widget in (ui.accept_btn, ui.fix_box):
            widget.setVisible(fix)
        ui.discard_btn.setVisible(bool(found))
        ui.accept_all_btn.setVisible(fix and len(faulty()) > 1)
        if found:
            lines.append("Revisión de la IA: " + (found["problem"] or "Propone otra traducción.")
                         + (" Su corrección está bajo la traducción." if fix else " No propuso una corrección."))
            ui.fix_box.setPlainText(found.get("fix", ""))
        if now == "Dudoso":  # la IA ya lo repasó una vez y sigue así
            lines.append("Dudoso: " + "; ".join(translate.doubts(rows[iid][2], done[k]["text"], ui.dst.currentData(), ui.terms())
                                                + translate.meaning(*pair_of(k, rows[iid][2]))) + ".")
        elif now == "A mano" and translate.damage(rows[iid][2], done[k]["text"]):
            lines.append("Comprueba lo escrito: " + "; ".join(translate.damage(rows[iid][2], done[k]["text"])) + ".")
        if k is not None and (found := why_shifted(k, rows[iid][2], now)):
            lines.append("Compáralo con el original: " + "; ".join(found) + ".")
        if k in work["failed"]:
            lines.append("Sin traducir: " + work["failed"][k])
        if k in ui.places and ui.places[k].doubt and undecided(k):
            lines.append("Esta frase se repite y el libro cambió: comprueba que su traducción es la de este sitio.")
        others = book.alternatives.get(k, ()) if k else ()
        ui.others_btn.setVisible(bool(others))
        ui.others_btn.setText(f"Otras versiones ({len(others)})")
        same = same_text(k) if k in done else ()
        ui.same_btn.setVisible(bool(same))
        ui.same_btn.setText(f"Poner también en las otras {len(same)}" if len(same) > 1 else "Poner también en la otra igual")
        lines += warnings.get(k, ()) if k else ()
        ui.doubt.setText("\n".join("▲ " + line for line in lines))
        return lines

    # Otras versiones y repeticiones
    def same_text(k):
        """Las demás apariciones de esa frase que dicen otra cosa o nada."""
        text = ui.places[k].text if k in ui.places else None
        return [other for other in ui.twins.get(translate.key(text), ()) if other != k
                and done.get(other, {}).get("text") != done[k]["text"]] if text else []

    def spread_same():
        """Pone esta traducción en todas las repeticiones de la frase. La que tenían queda en «Otras versiones»."""
        keep()
        k = rows[work["shown"]][0]
        ids = same_text(k)
        put({other: {a: v for a, v in done[k].items() if a != "review"} | {"hand": True} for other in ids})
        notes()
        status.setText(f"Puesta en {convert.counted(len(ids), 'párrafo igual', 'párrafos iguales')} más.")

    def alternatives(iid):
        return book.alternatives.get(rows[iid][0], [])

    def use_other(n):
        """Cambia la traducción del párrafo elegido por otra de sus versiones; la que había pasa a ser otra versión."""
        iid = work["shown"]
        other = alternatives(iid)[n]
        keep()
        put({rows[iid][0]: {a: v for a, v in other.items() if a not in ("why", "at", "review")} | {"hand": True}})
        show_text(done[rows[iid][0]]["text"])
        notes()
        ui.check()

    def forget_others():
        book.forget(rows[work["shown"]][0])
        notes()
        count(filters=chips["decide"].isChecked())

    def others_menu():
        menu = QMenu(ui.others_btn)
        for n, v in enumerate(alternatives(work["shown"])):
            menu.addAction(f"{v['why'].capitalize()}{' · a mano' if v['hand'] else ''}: «{convert._cut(MARKUP.sub('', v['text']))}»",
                           lambda n=n: use_other(n)).setToolTip(v["text"])
        menu.setToolTipsVisible(True)
        menu.addSeparator()
        menu.addAction("Quitar las otras versiones de este párrafo", forget_others)
        return menu

    def use_similar():
        """La traducción del párrafo parecido de otro tomo, para corregir lo que cambia: queda «A mano»."""
        if work.get("similar") and work["shown"] in rows:
            box.setPlainText(work["similar"])
            keep()
            ui.similar_row.hide()
            box.setFocus()

    # Lo que propuso la IA revisora
    def faulty():
        """Ids de los párrafos con una corrección de la IA pendiente («Con fallos»)."""
        return [k for k, v in done.items() if "review" in v and not v["hand"] and (reviewed(k) or {}).get("fix")]

    def settled(k, accept):
        """La traducción de k tras cerrar su revisión: con accept, la corrección, si no rompe nada."""
        entry, found = done[k], reviewed(k)
        text = found["fix"] if accept else entry["text"]
        entry = {a: v for a, v in entry.items() if not (accept and a == "memory")}  # ya no es la del otro tomo
        return entry | {"text": text, "review": {"for": translate.key(text), "ok": True,
                                                 "decision": "aceptada" if accept else "descartada"}}

    def settle(accept):
        """Cierra la revisión de la IA del párrafo elegido: con accept, su corrección pasa a ser la traducción; si
        no, vale la que hay. De las dos formas queda «Revisado»."""
        iid = work["shown"]
        k = rows[iid][0] if iid in rows else None
        found = reviewed(k)
        if not found or found.get("ok") or accept and not found.get("fix"):
            return
        broken = translate.damage(rows[iid][2], found["fix"]) if accept else ()
        if broken:
            messagebox.showinfo("Aceptar corrección", f"La corrección de la IA rompe el párrafo ({'; '.join(broken)}): corrígelo "
                                                      "a mano.", parent=win)
            return
        put({k: settled(k, accept)})
        notes()
        ui.check()

    def settle_all():
        """Todas las correcciones de la IA de una vez: en un tomo entero son cientos (Making Magic: 9 de 117
        párrafos, 8 de ellas buenas), una a una no se acaba. Pregunta antes, con cuántas son."""
        keep()
        keys = [k for k in faulty() if not translate.damage(ui.places[k].text if k in ui.places else "", reviewed(k)["fix"])]
        if not keys or not messagebox.askyesno(
                "Aceptar correcciones",
                f"¿Poner la corrección de la IA en {convert.counted(len(keys), 'párrafo')} «Con fallos»?\n\n"
                "La IA revisora también se equivoca a veces: si puedes, míralas antes con el filtro «Con fallos». "
                "Quedan como revisados; las que no te convenzan, corrígelas después a mano.",
                parent=win):
            return
        put({k: settled(k, True) for k in keys})
        notes()
        ui.check()

    # Al libro
    def apply():
        keep()
        if owner.book is not win.parts["book"]:
            messagebox.showerror("Traducir", "En la ventana principal hay otro libro abierto: vuelve a abrir este para aplicar su "
                                             "traducción.", parent=win)
            return
        place()
        texts, broken, other = {}, 0, collections.Counter()
        for n, (k, _) in blocks.items():
            entry = done.get(k)
            if not entry or flat(entry["text"]) == flat(ui.places[k].now):
                continue
            if not entry["hand"] and translate.damage(ui.places[k].text, entry["text"]):
                broken += 1  # se perdería una nota, un dibujo o una cursiva
                continue
            texts[n] = entry["text"]
            if entry.get("dst", ui.dst.currentData()) != ui.dst.currentData():
                other[entry["dst"]] += 1
        if other:
            where = ", ".join(f"{translate.LANGS.get(c, c)}: {n}" for c, n in other.most_common())
            if not messagebox.askyesno(
                    "Traducir", f"{convert.counted(sum(other.values()), 'párrafo está traducido', 'párrafos están traducidos')} "
                                f"a otro idioma que el elegido ({ui.dst.currentText()}): {where}.\n\nPara "
                                f"encontrarlos, elige su idioma en el filtro de la lista, selecciónalos con Ctrl+A "
                                f"y pulsa «Retraducir selección».\n\n¿Aplicar igual?", parent=win):
                return
        changed = owner.apply_translation(texts, ui.dst.currentData())
        if changed is None:
            messagebox.showerror("Traducir", "No se pudo guardar la versión «Antes de traducir»: el libro queda "
                                             "como estaba.", parent=win)
            return
        if changed:
            from lnc.ventana.publication import remember_translations
            remember_translations(owner, ((done[blocks[n][0]].get("engine", ""), text) for n, text in texts.items()))
        fill()
        threading.Thread(target=book.export, daemon=True).start()  # la copia junto al libro, al día con lo aplicado
        said = (f"{convert.counted(changed, 'párrafo cambiado', 'párrafos cambiados')} en el libro; el idioma "
                f"pasa a {ui.dst.currentText()}. Ctrl+Z en la lista lo deshace."
                if changed else "Nada que cambiar: lo traducido ya está en el libro.")
        if broken:
            said += (f" {convert.counted(broken, 'párrafo no se aplicó', 'párrafos no se aplicaron')} porque su traducción perdió una "
                     f"nota, un dibujo o una cursiva: están en «Dudosos».")
        status.setText(said)

    for fn in (reviewed, fill, renew, count, show_rows, step, refresh, put, show_text, typing, keep, pick, notes, spread_same,
               alternatives, use_other, forget_others, others_menu, use_similar, faulty, settle, settle_all, apply, place, langs):
        setattr(ui, "typed" if fn is typing else fn.__name__, fn)
    ui.state, ui.states = state, states
