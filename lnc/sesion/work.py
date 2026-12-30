"""Proceso de trabajo: PyMuPDF retiene el GIL, así que analizar y escribir van en otro proceso, nunca en un hilo."""

import contextlib
import logging
import multiprocessing
import os
import pickle
import queue
import subprocess
import time
import traceback

from lnc.motor import artwork, convert
from lnc.motor.design.word_pages import close_word
from lnc.util import registro, sidefiles

from .paths import _disk_error


def _worker(events, work, args, report):
    """Corre en otro proceso: PyMuPDF retiene el GIL y, en un hilo, trabaría la ventana. args es la tupla o,
    desde App.run, la ruta del archivo donde la guardó."""
    if multiprocessing.parent_process() is not None:  # su registro, a la ventana (en las pruebas corre aquí mismo)
        logging.getLogger().handlers[:] = [registro.ToQueue(events)]
        logging.getLogger().setLevel(logging.DEBUG)
    log = logging.getLogger("trabajo")
    started = time.perf_counter()
    try:
        if isinstance(args, str):
            path = args
            try:
                with open(path, "rb") as f:
                    args = pickle.load(f)
            finally:
                with contextlib.suppress(OSError):
                    os.remove(path)
        if report:
            result = work(*args, progress=lambda done, total: events.put(("progress", done, total)))
        else:
            result = work(*args)
        log.info("%s terminó en %.1f s · memoria máx. %s MB", getattr(work, "__name__", work),
                 time.perf_counter() - started, registro.peak_memory_mb())
        events.put(("done", result))
    except (convert.BookError, artwork.ArtworkError) as e:  # el libro no se puede convertir: se avisa, no es un fallo de la app
        log.warning("%s no pudo: %s", getattr(work, "__name__", work), e)
        events.put(("error", str(e)))
    except OSError as e:  # carpeta de solo lectura, disco lleno, archivo abierto en otro programa: no es un fallo
        log.warning("%s no pudo escribir: %s", getattr(work, "__name__", work), e)
        events.put(("error", _disk_error(e)))
    except Exception as e:
        details = registro.crash_details(e.__traceback__)  # qué valía qué donde saltó
        log.exception("%s falló tras %.1f s · memoria máx. %s MB\n%s", getattr(work, "__name__", work),
                      time.perf_counter() - started, registro.peak_memory_mb(), details)
        events.put(("error", str(e) or type(e).__name__))  # MemoryError() no trae mensaje
        events.put(("log", f"{traceback.format_exc()}{details}"))  # la ventana lo apunta en errores.log


def apart(work, *args, stop):
    """work(*args) en otro proceso, para un hilo que no puede pasar por App.run. Devuelve su resultado, o None si se enciende
    stop (un Event) antes de acabar. Lanza BookError con lo que haya fallado."""
    events = multiprocessing.Queue()
    proc = multiprocessing.Process(target=_worker, args=(events, work, args, False), daemon=True)
    proc.start()
    try:
        while not stop.is_set():
            try:
                kind, *data = events.get(timeout=0.3)
            except queue.Empty:
                if proc.is_alive():
                    continue
                with contextlib.suppress(queue.Empty):  # murió justo tras contestar
                    kind, *data = events.get(timeout=0.3)
                    if kind == "done":
                        return data[0]
                raise convert.BookError("El proceso que leía el libro se cerró sin acabar.") from None
            if kind == "rec":
                registro.replay((kind, *data))
            elif kind == "done":
                return data[0]
            elif kind == "error":
                with contextlib.suppress(queue.Empty):  # el detalle llega detrás, si es un fallo nuestro
                    after = events.get(timeout=0.3)
                    if after[0] == "log":
                        sidefiles.log_error(after[1])
                raise convert.BookError(data[0])
        return None
    finally:
        if proc.is_alive():
            proc.join(1)
        if proc.is_alive():
            _kill_tree(proc.pid)


def _kill_tree(pid):
    """Mata el proceso de trabajo con los que lanzó (java de EPUBCheck, Real-ESRGAN): terminate() solo mataba a
    ese y los suyos seguían hasta 10 min gastando CPU o GPU."""
    if os.name == "nt":
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        close_word(pid)
