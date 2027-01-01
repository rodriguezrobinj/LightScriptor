"""Gestiona los procesos de trabajo y los eventos que recibe la ventana."""

import contextlib
import logging
import multiprocessing
import os
import pickle
import pymupdf
import queue
import shiboken6
import shutil
import subprocess
import tempfile
import time
import traceback
from PySide6.QtWidgets import QApplication
from lnc.motor import convert
from lnc.qt import qtk
from lnc.qt.qtk import messagebox
from lnc.sesion.review import _fit_review
from lnc.sesion.work import _kill_tree, _worker
from lnc.util import registro, sidefiles
from pathlib import Path
from .constants import LOG
from .paths import _disk_error


STANDBY = True  # un proceso de trabajo preparado de antemano (warm_worker); las pruebas lo apagan


def _analyze_ebook(path, style=False, progress=None):
    """Prepara la vista del libro en el proceso de trabajo, como la de Word."""
    book = convert.analyze(path, progress)
    _fit_review(path, book)
    shown = {"toc": None, "jpx": [], "docx": None if book.origin else convert.docx_preview(book)}
    report = convert.quality_report(book)
    if style:
        convert.quality_report(book, echoes=True)
    return book, convert.duplicate_images(book), report, convert.report_memos(), shown


THUMB_H = 480  # px de alto de las portadas guardadas: nítida en el inicio (hasta 340) con zoom de Windows


def _render_thumbs(jobs):
    """Proceso aparte: miniatura de la primera página de cada tomo [(archivo, destino)], que en las novelas es su
    portada. En la ventana, PyMuPDF congelaba el arranque."""
    for src, dest in jobs:
        try:
            if str(src).lower().endswith(".docx"):
                cover = convert.docx_cover(src)
                if not cover:
                    continue
                pix = pymupdf.Pixmap(cover)
                zoom = THUMB_H / max(pix.height, 1)
                if zoom < 1:
                    pix = pymupdf.Pixmap(pix, max(1, round(pix.width * zoom)), max(1, round(pix.height * zoom)), None)
                data = pix.tobytes("jpg", jpg_quality=85)
            else:
                with convert.open_pdf(src) as doc:
                    page = doc[0]
                    zoom = THUMB_H / max(page.rect.height, 1)
                    data = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("jpg", jpg_quality=85)
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            Path(dest).write_bytes(data)
        except Exception:  # PDF roto, protegido o vacío: la tarjeta se queda con el icono
            continue


def _standby(events, jobs):
    """Proceso de trabajo preparado de antemano: con todo ya importado, espera su encargo (work, args, report) y lo
    hace como _worker. Arrancar uno nuevo para cada trabajo costaba 1,7 s en el .exe antes de empezar."""
    parent = multiprocessing.parent_process()
    while True:
        try:
            job = jobs.get(timeout=2)
            break
        except queue.Empty:
            if parent is not None and not parent.is_alive():
                return  # la ventana murió sin avisar: nadie le daría encargo
    _worker(events, *job)


def _start_standby():
    """(proceso, eventos, encargos) de _standby, o None si no arranca: los trabajos arrancan su proceso al momento."""
    try:
        events, jobs = multiprocessing.Queue(), multiprocessing.Queue()
        proc = multiprocessing.Process(target=_standby, args=(events, jobs), daemon=True)
        proc.start()
        return proc, events, jobs
    except Exception:
        LOG.warning("No se pudo preparar el proceso de trabajo", exc_info=True)
        return None


class WorkerMixin:
    """Arranca, supervisa y detiene el proceso de trabajo."""

    def run(self, work, args, done, report=False, busy="Analizando…", partial=(), parent=None, stopped=None):
        """Ejecuta work(*args) en otro proceso y llama a done(resultado) en la ventana.
        Con report=True, work recibe progress=... y la barra avanza junto al texto busy. partial: archivos a medio
        escribir, o su carpeta temporal, que se borran si el trabajo se cancela o se cierra la ventana. parent: la ventana que lo
        pide, donde sale la barra; sin decirla, la modal abierta (tapa la principal) o, si no hay, la principal. stopped(): si se
        cancela o falla. False si ya había un trabajo en curso (su resultado llegaría a este done) o si no se pudo empezar."""
        if self.done:
            self.status.setText("Espera a que termine el trabajo en curso")  # el menú no se desactiva como los botones
            return False
        self.open_btn.setEnabled(False)
        self.batch_btn.setEnabled(False)
        self.gen_btn.setEnabled(False)
        self.pdf_btn.setEnabled(False)
        self.done, self.busy, self.partial, self.stopped = done, busy, list(partial), stopped
        self.status_before = self.status.text()
        place = parent or QApplication.activeModalWidget()
        if isinstance(place, qtk.Dialog) and shiboken6.isValid(place) and place.isVisible():
            self.work_bar = qtk.WorkBar(place, busy, self.cancel_work)
        else:
            self.status.setText(busy)
        self.progress.setRange(0, 0)  # barra animada mientras arranca el proceso o en tareas sin porcentaje
        self.update_chrome()  # sin libro, la barra de abajo aparece para el progreso
        # Los datos van en un archivo: por la tubería del proceso nuevo, la ventana esperaba a que arrancara
        # para leerlos (unos 3 s con un libro con ilustraciones). Así start() vuelve enseguida.
        try:
            fd, self.args_file = tempfile.mkstemp(prefix="lnepub-trabajo-", suffix=".pickle")
            with os.fdopen(fd, "wb") as f:
                pickle.dump(args, f, protocol=pickle.HIGHEST_PROTOCOL)
            standby, self.standby = self.standby, None
            if standby and standby[0].is_alive():  # el preparado: ya importado, empieza enseguida
                self.proc, self.events, self.jobs = standby  # jobs, guardada: en Linux, soltarla la borra antes de que el proceso la abra
                self.jobs.put((work, self.args_file, report))
            else:
                self.proc = multiprocessing.Process(target=_worker, args=(self.events, work, self.args_file, report),
                                                    daemon=True)
                self.proc.start()
            self.work_log = (getattr(work, "__name__", str(work)), time.perf_counter())
            LOG.info("Trabajo %s: empieza (proceso %s) · %s", self.work_log[0], self.proc.pid, busy)
        except Exception as e:  # disco lleno, sin permisos en %TEMP%: sin esto la ventana se quedaba ocupada
            sidefiles.log_error(traceback.format_exc())
            self.proc = None
            self.finish(("error", f"No se pudo empezar el trabajo: {e or type(e).__name__}"))
            return False
        return True

    def warm_worker(self):
        """Deja un proceso de trabajo arrancado y esperando (_standby), para que el siguiente trabajo no espere a que
        arranque. Uno solo, y no mientras trabaja otro (le quitaría CPU)."""
        if not STANDBY or self.closed or self.resting or self.done or (self.standby and self.standby[0].is_alive()):
            return
        self.standby = _start_standby()

    def stop_work(self):
        """Detiene el proceso de trabajo y borra lo que dejó a medias: el EPUB o PDF y el archivo de sus datos."""
        if self.proc is not None and self.proc.is_alive():
            _kill_tree(self.proc.pid)
            self.proc.terminate()
            self.proc.join(5)
        ours = [f"{path}".removesuffix(".tmp") + f".{self.proc.pid}.tmp" for path in self.partial or () if self.proc]
        for path in (*(self.partial or ()), *ours):  # HTML y Markdown llevan el proceso en el nombre (export.files)
            # El antivirus aún lo tiene abierto: sin suppress, Cancelar fallaba antes de finish y la ventana se quedaba
            # ocupada para siempre; el .tmp lo barre la próxima escritura
            with contextlib.suppress(OSError):
                shutil.rmtree(path) if Path(path).is_dir() else Path(path).unlink(missing_ok=True)
        if self.args_file:
            with contextlib.suppress(OSError):  # el proceso lo borra al leerlo
                os.remove(self.args_file)

    def cancel_work(self):
        """«Cancelar», junto a la barra de progreso."""
        if not self.done:
            return
        self.stop_work()
        self.events = multiprocessing.Queue()  # la del proceso detenido puede quedar a medias o con su último aviso
        self.finish(("cancel",))

    def report(self, done, total):
        # Solo se guarda el último valor: pintar cada evento de progreso cuesta llamadas a Tk.
        self.latest = (done, total)

    def poll(self):
        while True:  # el proceso envía 2 eventos por página: la ventana lee mucho más rápido
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            if event[0] == "progress":
                self.report(event[1], event[2])
            elif event[0] == "log":  # detalle del fallo del proceso de trabajo, tras su "error"
                sidefiles.log_error(event[1])
            elif event[0] == "rec":  # una línea de su registro
                registro.replay(event)
            elif self.resting:  # detrás de otra pestaña: su resultado, y lo que abra, cuando se vuelva (wake)
                self.held = event
            else:
                self.finish(event)
        # Un proceso que muere sin avisar (fallo de MuPDF, falta de memoria) no envía "error".
        # Su último evento ya está en la cola antes de que termine, así que se mira después de vaciarla.
        if self.done and not self.held and not self.proc.is_alive() and self.events.empty():
            event = ("error", f"El proceso de trabajo terminó inesperadamente (código {self.proc.exitcode}).")
            if self.resting:
                self.held = event
            else:
                self.finish(event)
        if self.work_bar and not self.resting and not (shiboken6.isValid(self.work_bar) and self.work_bar.isVisible()):
            self.drop_work_bar()  # se cerró la ventana que lo pidió y el trabajo sigue: a la vista en la principal
            self.status.setText(self.busy)
            self.update_chrome()
        latest, self.latest = self.latest, None
        if latest:
            done, total = latest
            self.progress.setRange(0, total)  # también sin verse: de aquí sale el avance en el nombre de la pestaña
            self.progress.setValue(done)
            text = f"{self.busy} {done * 100 // total} %"
            self.work_bar.step(done, total, text) if self.work_bar else self.status.setText(text)

    def drop_work_bar(self):
        bar, self.work_bar = self.work_bar, None
        if bar and shiboken6.isValid(bar):
            bar.finish()

    def finish(self, event):
        """Cierra el trabajo en curso: desbloquea la ventana y entrega el resultado o el error."""
        done, self.done, self.latest, self.partial = self.done, None, None, None
        stopped, self.stopped = self.stopped, None
        self.drop_work_bar()
        qtk.after(1000, self.warm_worker)  # el de este trabajo ya terminó: otro preparado para el siguiente
        name, started = getattr(self, "work_log", ("?", time.perf_counter()))
        ok = event[0] in ("done", "cancel")
        LOG.log(logging.INFO if ok else logging.ERROR, "Trabajo %s: %s en %.1f s%s", name,
                {"done": "hecho", "cancel": "cancelado"}.get(event[0], "error"), time.perf_counter() - started,
                "" if ok else f" · {event[1]}")
        self.update_chrome()
        with contextlib.suppress(OSError):  # el proceso lo borra al leerlo; si murió antes, queda aquí
            os.remove(self.args_file)
        self.open_btn.setEnabled(True)
        self.batch_btn.setEnabled(True)
        if self.book:
            self.gen_btn.setEnabled(True)
            self.pdf_btn.setEnabled(True)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        if event[0] != "done" and not self.book:
            # análisis cancelado o fallido: el libro de antes ya se cerró, se vuelve al inicio (con un error se
            # quedaba la página de un libro vacío y su candado puesto)
            self.pdf = None
            self.lock_book(None)  # otra ventana ya lo puede abrir
            self.stack.setCurrentIndex(0)
            self.update_header()
        if event[0] == "done":
            # Quien no dice nada al acabar (panel de serie, peso) dejaba «Comprobando los tomos… 100 %» para siempre
            if self.busy and self.status.text().startswith(self.busy):
                self.status.setText(self.status_before)
            done(event[1])
            return
        if stopped:
            stopped()
        if event[0] == "cancel":
            self.status.setText("Cancelado")
        else:
            self.status.setText("Error")
            messagebox.showerror("Error", f"{event[1]}\n\nEl detalle queda en {sidefiles.SETTINGS.parent / 'errores.log'}")
