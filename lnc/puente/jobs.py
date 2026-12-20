"""Trabajos del puente en el proceso de trabajo (_worker), como App.run: PyMuPDF retiene el GIL y, en un hilo,
trabaría las demás respuestas."""

import multiprocessing
import queue

from lnc.sesion.work import _kill_tree, _worker
from lnc.util import registro, sidefiles


class WorkError(Exception):
    """El trabajo no pudo: el texto ya viene en español del proceso de trabajo."""


class Cancelled(Exception):
    pass


class Job:
    def __init__(self, work, args, progress=None):
        self.events = multiprocessing.Queue()
        self.proc = multiprocessing.Process(target=_worker, args=(self.events, work, args, progress is not None),
                                            daemon=True)
        self.progress, self.cancelled = progress, False

    def run(self):
        """Espera el resultado en este hilo; los eventos de progreso y de registro llegan mientras."""
        self.proc.start()
        try:
            return self._wait()
        finally:
            if self.cancelled and self.proc.is_alive():  # cancelado antes de arrancar: aún no tenía pid
                _kill_tree(self.proc.pid)
                self.proc.terminate()  # si taskkill falló, al menos este, como App.stop_work
                self.proc.join(5)

    def _wait(self):
        while True:
            try:
                event = self.events.get(timeout=0.2)
            except queue.Empty:
                if self.cancelled:
                    raise Cancelled from None
                # Un proceso que muere sin avisar (fallo de MuPDF, memoria) no manda "error"
                if not self.proc.is_alive() and self.events.empty():
                    raise WorkError("El proceso de trabajo terminó inesperadamente "
                                    f"(código {self.proc.exitcode}).") from None
                continue
            if self.cancelled:
                raise Cancelled
            if event[0] == "progress":
                if self.progress:
                    self.progress(event[1], event[2])
            elif event[0] == "rec":
                registro.replay(event)
            elif event[0] == "log":
                sidefiles.log_error(event[1])
            elif event[0] == "done":
                return event[1]
            else:
                self._last_log()
                raise WorkError(event[1])

    def _last_log(self):
        """Tras un fallo inesperado, el proceso manda aún el traceback ("log"): a errores.log, como la ventana."""
        try:
            event = self.events.get(timeout=1)
        except queue.Empty:
            return
        if event[0] == "log":
            sidefiles.log_error(event[1])

    def cancel(self):
        self.cancelled = True
        if self.proc.pid:
            _kill_tree(self.proc.pid)  # también los que lanzó (EPUBCheck, Real-ESRGAN)
