"""Los envíos aplazados (lnc.sesion.translation.remote) en la ventana «Traducir»: entregarlos, preguntar cómo van, recogerlos y
cancelarlos. Siempre con permiso: cada entrega dice antes a dónde va el texto, cuánto tarda y lo más que puede costar."""
import queue
import threading
import time
import traceback

import shiboken6

from lnc.motor import convert, translate
from lnc.motor.translate import money
from lnc.motor.translate.remote import KEPT_DAYS, LONGEST
from lnc.qt import qtk
from lnc.qt.qtk import messagebox
from lnc.sesion import translation as session
from lnc.sesion.translation import remote, series_queue
from lnc.util import sidefiles

TITLE = "Envío aplazado"
TERMS = (f"Cuesta la mitad. Suele tardar menos de una hora y como mucho {LONGEST}; mientras, se puede cerrar la aplicación. El "
         f"servicio guarda los resultados {KEPT_DAYS} días. Llega sin segunda pasada ni revisión con IA.")
TALKING = set()  # hilos que hablan ahora con el servicio: salir de la aplicación a medias perdería un envío ya cobrado
GONE = (404, 410)  # el servicio ya no tiene ese envío, o la clave es de otra cuenta


def queues_running():
    """Lo que trabaja sin ventana: las colas de series y los envíos aplazados que se están entregando o recogiendo."""
    return [*series_queue.running(), *(thread for thread in list(TALKING) if thread.is_alive())]


def _apart(found, held, work):
    """En un hilo: work() y su resultado, o su fallo, a la cola found. El libro (held) se suelta al acabar: cerrar la ventana a
    medias no deja sin apuntar un envío que ya salió."""
    try:
        got = work()
    except Exception as e:
        got = e
        if not isinstance(e, translate.TranslateError | OSError):
            sidefiles.log_error(traceback.format_exc())
    held.close()
    TALKING.discard(threading.current_thread())
    found.put(got)


def bind_deferred(ui):
    """Pone en ui: defer, collect, cancel_remote y offer_remote."""
    win, book, work, prefs, status = ui.win, ui.book, ui.work, ui.prefs, ui.status

    def apart(text, action, then):
        """action() en un hilo; luego then(resultado) aquí. Mientras, no se puede empezar otra cosa."""
        found, locked = queue.Queue(), (*ui.idle_only, ui.run_btn, ui.resume_btn, ui.notice_btn)
        held = session.open_book(ui.pdf, bool(prefs.get("classic")))  # la misma, con otro dueño
        for widget in locked:
            widget.setEnabled(False)
        status.setText(text)
        thread = threading.Thread(target=_apart, args=(found, held, action), daemon=True)
        TALKING.add(thread)
        thread.start()

        def wait():
            if not shiboken6.isValid(win):
                return
            try:
                got = found.get_nowait()
            except queue.Empty:
                qtk.after(100, wait)
                return
            for widget in locked:
                widget.setEnabled(True)
            status.setText(work["line"])
            if isinstance(got, Exception):
                messagebox.showerror(TITLE, (str(got) if isinstance(got, translate.TranslateError) else
                                             getattr(got, "strerror", "") or "Fallo inesperado: los detalles están en el registro."),
                                     parent=win)
            then(got)

        qtk.after(20, wait)

    def defer(ids, order):
        """Enseña lo que saldría y, con permiso, lo entrega."""
        limits = ui.limits()

        def ask(ready):
            if isinstance(ready, Exception):
                return
            lots, _, costs, left = ready
            usd, inside = sum(c for _, c in costs), len(ids) - left
            if messagebox.askyesno(TITLE, (
                    f"{convert.counted(inside, 'párrafo')} en {convert.counted(len(lots), 'petición', 'peticiones')} para {order.engine} "
                    f"({order.model}). El texto del libro, el glosario y las notas que use el perfil van a api.anthropic.com.\n\n{TERMS}"
                    f"\n\nCostará como mucho {money(usd)}."
                    + (f"\n\n{convert.counted(left, 'párrafo no cabe', 'párrafos no caben')} en una petición: quedan pendientes para "
                       "traducirlos de la forma normal." if left else "") + "\n\n¿Entregarlo?"), parent=win):
                apart("Entregando el envío aplazado…", lambda: remote.send(book, order, ids, ui.key_of(order.engine), limits), sent)

        def sent(done):
            offer_remote()
            ui.count()
            if not isinstance(done, Exception):
                status.setText(f"Entregado: {convert.counted(done.paragraphs, 'párrafo')}. Se recoge con «Consultar ahora».")

        apart("Preparando el envío aplazado…", lambda: remote.prepare(book, order, ids, limits), ask)

    def lost(job, error):
        """El servicio ya no conoce el envío: esperarlo para siempre dejaría sus párrafos sin poder pedirse."""
        if getattr(error, "code", 0) in GONE and messagebox.askyesno(
                TITLE, f"El servicio no encuentra este envío: puede haber caducado (guarda {KEPT_DAYS} días los resultados) o ser de "
                       "otra clave.\n\n¿Dejar de esperarlo? Sus párrafos se podrán pedir otra vez, y se cobrarían de nuevo.", parent=win):
            remote.give_up(book, job)
            offer_remote()
            ui.count()

    def collect(job, then=lambda: None):
        """Pregunta por el envío y, si acabó, pone lo que trae. Cierto si llegó a preguntar; then(), al tener la respuesta."""
        engine = job["request"]["engine"]
        if not ui.ready(engine, TITLE):
            return False

        def arrived(got):
            if isinstance(got, Exception):
                lost(job, got)
            elif not got["ended"]:
                counts = got["counts"]
                many, left = sum(counts.values()), counts.get("processing", 0)
                status.setText(f"{engine} aún trabaja en el envío: {many - left} de {many} peticiones hechas.")
            else:
                ui.keep()  # lo que se está escribiendo cuenta como corregido a mano
                ui.refresh(ui.view.sync())
                ui.check()
                ui.show_trouble()
                offer_remote()
                ui.offer_resume()
                bad, late = sum(got["failed"].values()), len(got["late"])
                if got["state"] == "bloqueado":
                    status.setText("Envío bloqueado por las políticas del proveedor. Se guardaron los resultados disponibles.")
                    messagebox.showwarning(TITLE, "El proveedor rechazó contenido de un lote ya enviado. No se reintentará. "
                                           "Revisa sus políticas antes de iniciar otro trabajo.", parent=win)
                    then()
                    return
                status.setText(f"Recogido: {convert.counted(len(got['put']), 'párrafo traducido', 'párrafos traducidos')}"
                               + (f", {late} en «Por decidir» porque los cambiaste mientras tanto" if late else "")
                               + (f", {bad} sin traducir ({'; '.join(got['failed'])}): «Continuar» los pide de la forma normal"
                                  if bad else "") + ".")
            then()

        apart(f"Preguntando a {engine} por el envío…", lambda: remote.collect(book, job, ui.key_of(engine)), arrived)
        return True

    def cancel_remote(job, then=lambda: None):
        engine = job["request"]["engine"]
        if not ui.ready(engine, TITLE) or not messagebox.askyesno(
                TITLE, "El servicio dejará sin hacer lo que no haya empezado. Lo que ya esté hecho se cobra y se puede recoger con "
                       "«Consultar ahora».\n\n¿Cancelar el envío?", parent=win):
            return False

        def told(got):
            if isinstance(got, Exception):
                lost(job, got)
            else:
                status.setText("Cancelación pedida. Dentro de unos minutos, «Consultar ahora» recoge lo que llegó a hacerse.")
            then()

        apart("Cancelando el envío…", lambda: remote.cancel(book, job, ui.key_of(engine)), told)
        return True

    def offer_remote():
        """El aviso de que hay algo por recoger, mientras lo haya."""
        found = remote.waiting(book)
        if found and not book.trouble:
            made = time.strftime("%d-%m a las %H:%M", time.localtime(found[0]["made"]))
            ui.say_notice(f"{found[0]['request']['engine']} tiene un envío aplazado de este libro desde el {made}"
                          + (f", y {convert.counted(len(found) - 1, 'otro')} más" if len(found) > 1 else "")
                          + ". Sus párrafos no se piden otra vez.", "Consultar ahora", consult)
        elif work["remedy"] is consult:
            ui.say_notice()

    def consult():
        found = remote.waiting(book)
        if found:
            collect(found[0])

    for fn in (defer, collect, cancel_remote, offer_remote):
        setattr(ui, fn.__name__, fn)
