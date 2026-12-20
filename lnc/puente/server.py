"""El puente de Flutter: lee órdenes por stdin y responde por stdout. Los trabajos (abrir, generar) van en su hilo,
así una página de la vista previa no espera al análisis; las órdenes cortas se responden en orden de llegada, así
«deshacer» nunca se adelanta a la «fila» que debe revertir."""

import contextlib
import json
import logging
import threading
import time

from lnc.motor import convert
from lnc.sesion.paths import _disk_error
from lnc.sesion.review import AUTOSAVE_MS
from lnc.util import registro

from .jobs import Cancelled, Job, WorkError

LOG = logging.getLogger("puente")
PROGRESS_S = 0.1  # el proceso de trabajo manda 2 eventos por página: a Flutter, como mucho 10 por segundo


class UserError(Exception):
    """Lo que se le dice a quien usa la app, ya en español."""


class _PendingJob:
    """Hueco reservado en Bridge.jobs desde que llega la petición hasta que arranca el proceso de trabajo:
    evita que dos trabajos llegados seguidos choquen en BookLock o se adelanten entre hilos."""

    def __init__(self):
        self.cancelled = self.finished = False
        self.job = None

    def cancel(self):
        self.cancelled = True
        job = self.job
        if job is not None:
            job.cancel()


class Bridge:
    def __init__(self, channel):
        from .orders import JOB_ORDERS, ORDERS

        self.channel, self.orders, self.job_orders = channel, ORDERS, JOB_ORDERS
        self.session = self.book_lock = self.doc = self.saver = None
        self.state = threading.Lock()  # la sesión y el candado del libro
        self.pages = threading.Lock()  # el documento de la vista previa, de otro hilo
        self.jobs, self.jobs_lock, self.threads = {}, threading.Lock(), []

    def serve(self):
        for line in self.channel.requests():
            request = None
            try:
                request = json.loads(line)
                json.dumps(request, ensure_ascii=False).encode("utf-8")  # rechaza sustitutos sueltos (\ud800)
                rid, cmd, args = request.get("id"), request["cmd"], request.get("args", {})
                if (not isinstance(cmd, str) or not isinstance(args, dict)
                        or not isinstance(rid, (int, str, type(None))) or isinstance(rid, bool)):
                    raise TypeError
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                rid = request.get("id") if isinstance(request, dict) else None
                if not isinstance(rid, (int, str, type(None))) or isinstance(rid, bool):
                    rid = None
                with contextlib.suppress(OSError):
                    self.channel.send({"id": rid, "ok": False, "error": "Petición mal formada."})
                continue
            if cmd not in self.job_orders:
                self.answer(rid, cmd, args)
                continue
            with self.jobs_lock:
                if self.jobs:
                    with contextlib.suppress(OSError):
                        self.channel.send({"id": rid, "ok": False,
                                           "error": "Espera a que termine el trabajo en curso."})
                    continue
                pending = _PendingJob()
                self.jobs[rid] = pending
            thread = threading.Thread(target=self.answer, args=(rid, cmd, args, pending), daemon=True)
            thread.start()
            self.threads.append(thread)
            self.threads = [t for t in self.threads if t.is_alive()]
        self.shutdown()

    def answer(self, rid, cmd, args, pending=None):
        try:
            order = self.orders.get(cmd)
            if order is None:
                raise UserError(f"Orden desconocida: {cmd}.")
            reply = {"id": rid, "ok": True, "result": order(self, rid, args)}
        except KeyError as e:
            reply = {"id": rid, "ok": False, "error": f"Falta el argumento «{e.args[0]}»."}
        except Cancelled:
            reply = {"id": rid, "ok": False, "error": "Cancelado."}
        except (UserError, WorkError, convert.BookError, ValueError) as e:
            reply = {"id": rid, "ok": False, "error": str(e)}
        except OSError as e:
            reply = {"id": rid, "ok": False, "error": _disk_error(e)}
        except Exception as e:
            LOG.exception("Orden %s falló\n%s", cmd, registro.crash_details(e.__traceback__))
            reply = {"id": rid, "ok": False,
                     "error": f"Error interno del motor ({type(e).__name__}). Los detalles están en el registro."}
        finally:
            if pending is not None:
                with self.jobs_lock:
                    if self.jobs.get(rid) is pending:
                        self.jobs.pop(rid, None)
        with contextlib.suppress(OSError):
            self.channel.send(reply)

    def need_session(self):
        """La sesión abierta; se llama con self.state tomado."""
        if self.session is None:
            raise UserError("No hay ningún libro abierto.")
        return self.session

    def run_job(self, rid, work, args):
        """work(*args) en el proceso de trabajo, uno a la vez como en la ventana, con su progreso a Flutter."""
        last = [0.0]

        def progress(done, total):
            now = time.perf_counter()
            if done >= total or now - last[0] >= PROGRESS_S:
                last[0] = now
                with contextlib.suppress(OSError):
                    self.channel.send({"evento": "progreso", "id": rid, "hecho": done, "total": total})

        job = Job(work, args, progress)
        with self.jobs_lock:
            current = self.jobs.get(rid)
            if isinstance(current, _PendingJob):
                current.job = job  # antes de leer cancelled: o vemos la marca, o cancel() ve el Job real
                if current.cancelled:
                    self.jobs.pop(rid, None)
                    raise Cancelled
            elif self.jobs:
                raise UserError("Espera a que termine el trabajo en curso.")
            self.jobs[rid] = job
        try:
            result = job.run()
        finally:
            with self.jobs_lock:
                if isinstance(current, _PendingJob):
                    current.job = None
                    self.jobs[rid] = current  # queda reservado hasta que answer() termine e instale la sesión
                else:
                    self.jobs.pop(rid, None)
        if isinstance(current, _PendingJob):
            with self.jobs_lock:
                if current.cancelled:  # «cancelar» llegó con el trabajo ya hecho y respondió que sí
                    raise Cancelled
                current.finished = True  # desde aquí «cancelar» responde que no
        return result

    def autosave(self):
        """Guarda AUTOSAVE_MS después del último cambio, como la ventana; se llama con self.state tomado."""
        if self.saver:
            self.saver.cancel()
        self.saver = threading.Timer(AUTOSAVE_MS / 1000, self._save_later)
        self.saver.daemon = True
        self.saver.start()

    def _save_later(self):
        with self.state:
            if not self.session:
                return
            self.session.try_save()
            notes = self.session.pop_notes()
        for note in notes:
            with contextlib.suppress(OSError):
                self.channel.send({"evento": "aviso", "texto": note})

    def close_book(self, save=True):
        """Guarda y suelta el libro abierto; devuelve sus avisos (un guardado que falló). Con self.state tomado."""
        notes = []
        if self.saver:
            self.saver.cancel()
            self.saver = None
        if self.session:
            if save:
                self.session.try_save()
            notes = self.session.pop_notes()
            self.session = None
        if self.book_lock:
            self.book_lock.release()
            self.book_lock = None
        with self.pages:
            if self.doc is not None:
                self.doc.close()
                self.doc = None
        return notes

    def shutdown(self):
        """Flutter cerró la entrada: se cancela el trabajo en curso, se espera a las órdenes cortas y se guarda."""
        with self.jobs_lock:
            for job in self.jobs.values():
                job.cancel()
        for thread in self.threads:
            thread.join(30)
        with self.state:
            self.close_book()
        LOG.info("Puente: termina")
