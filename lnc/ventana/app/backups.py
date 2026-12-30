"""Copias automáticas de la revisión del libro abierto, en un hilo: no lleva el original, así que tarda un momento."""
import logging
import threading
import time
import zipfile

from lnc.motor.series.files import review_path
from lnc.qt import qtk
from lnc.sesion import backups
from lnc.ventana import sync
from .constants import BLOCK_TOOLS, BOOK_TOOLS

LOG = logging.getLogger("app")


class BackupMixin:
    """Cuándo se hace una copia: cada tantos minutos con cambios y al dejar el libro."""

    def backup_state(self):
        try:
            return self.pdf and review_path(self.pdf).stat().st_mtime_ns
        except OSError:
            return None

    def start_backups(self):
        """Al abrir un libro empieza a contar el tiempo."""
        self.backup_seen, self.backup_since = self.backup_state(), time.monotonic()
        if self.backup_timer:
            qtk.cancel(self.backup_timer)
        self.backup_timer = qtk.after(60_000, self.backup_tick)
        sync.opened(self)

    def backup_tick(self):
        self.backup_timer = None
        if self.closed or not self.book:
            return
        if time.monotonic() - self.backup_since >= 60 * backups.clean(self.settings.get("backups"))["every"]:
            self.save_review()
            self.backup_now()
        sync.beat(self)
        self.backup_timer = qtk.after(60_000, self.backup_tick)

    def leave_backup(self):
        """Al cerrar el libro, si se trabajó en él más de un minuto."""
        if self.book and time.monotonic() - self.backup_since > 60:
            self.backup_now()
        sync.leave(self)

    def backup_now(self):
        """La copia, en un hilo que la acaba aunque se cierre la ventana. Nada, si está apagada o no cambió la revisión."""
        options, state = backups.clean(self.settings.get("backups")), self.backup_state()
        if not options["on"] or state is None or state == self.backup_seen:
            return None
        self.backup_seen, self.backup_since = state, time.monotonic()

        def work(source=self.pdf):
            try:
                backups.make(source, options)
            except (OSError, ValueError, zipfile.BadZipFile) as e:  # disco lleno, original cambiado: el trabajo sigue
                LOG.warning("No se pudo hacer la copia automática de «%s»: %s", source.name, e)
        thread = threading.Thread(target=work, name="copia")
        thread.start()
        return thread

    def release_book(self):
        """Suelta el libro abierto sin guardarlo: otra cosa va a escribir su revisión."""
        self.close_tools(BLOCK_TOOLS + BOOK_TOOLS)
        self.discard_spare_editor()
        self.book, self.history = None, []
        self.update_chrome()
