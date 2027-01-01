"""Tercer panel de «Los tres»: PDF de salida con el tamaño preferido del libro."""

from PySide6.QtGui import QImage

from lnc.motor import convert
from lnc.qt import qtk
from lnc.sesion.pdf_snapshot import build_live_snapshot
from lnc.sesion.render import Renderer
from lnc.sesion.word_page import warm_word, word_preview
from lnc.ventana.rows import CUT, DROPPED

from .constants import CONTENTS, COVER, LOG

SHOWN = 3


class WordViewMixin:
    """Mantiene el PDF completo en el proceso de dibujo y pide solo la página visible."""

    word_renderer = word_key = word_target = None
    word_sent = word_pending = word_ready = None
    word_n = word_total = 0
    word_block = word_snapshot = None
    word_navigating = syncing_word = False

    def prepare_word(self):
        if not self.closed and self.book and self.word_renderer is None:
            self.word_renderer = Renderer()
            self.word_renderer.ask(warm_word)
            self.poll_word()

    def draw_word(self, reset=False):
        if self.syncing_word:
            return
        if reset:
            self.word_block = None
            self.word_navigating = False
            self.word_total = 0
        if self.closed or self.tabs.currentIndex() != SHOWN:
            return
        item = self.tree.current() if self.book else None
        if item not in (COVER, CONTENTS):
            item = self.shown_row() if self.book else None
        excluded = item is not None and self.tree.exists(item) and self.tree.set(item, "inc") in (CUT, DROPPED)
        if item is None or excluded:
            self.word_snapshot = None
            self.word_target = None
            self.word_pending = None
            self.word_total = 0
            self.word_caption.setText("PDF de salida")
            self.blank(self.word_view, "Esta fila no aparece en el PDF" if excluded else "Sin vista previa")
            return
        target = item if item in (COVER, CONTENTS) else int(item)
        if isinstance(target, int) and self.word_block is not None:
            target = self.word_block
        state = {name: var.get() for name, var in self.fields().items()}
        state.update(replacements=list(self.replacements), alts=dict(self.alts), template=self.template,
                     description=self.description, cover_choice=self.cover_choice,
                     pdf_stem=self.pdf.stem if self.pdf else "")
        if state.get("pdf_size") == convert.MODEL_SIZE and not convert.has_paper(self.template):
            state["pdf_size"] = "A5"
        snapshot = build_live_snapshot(self.book, self.rows(), state)
        self.word_snapshot = snapshot
        key = (snapshot.content_hash, snapshot.options_hash)
        if (key, target) != (self.word_key, self.word_target):
            self.word_key, self.word_target = key, target
            self.word_total = 0
            self.word_caption.setText("Preparando PDF…")
            self.blank(self.word_view, "Maquetando el libro…" if key != self.word_ready else "Cargando página…")
        self.word_paper = snapshot.size
        self.ask_word(snapshot, self.word_n if self.word_total else None)

    def ask_word(self, snapshot, n):
        if self.word_renderer is None:
            self.word_renderer = Renderer()
        request = (self.word_key, self.word_target, n, self.box_size(), self.dark_var.get())
        if self.word_renderer.waiting:
            # No reenviar el libro al cambiar de fila mientras aún se está maquetando.
            self.word_pending = (snapshot, n) if request != self.word_sent else None
            return
        self.word_sent = request
        key, target, n, size, dark = request
        self.word_renderer.ask(word_preview, key, None if self.word_ready == key else snapshot, target, n, size, dark)
        self.poll_word()

    def poll_word(self):
        if self.closed or self.word_renderer is None:
            return
        found = self.word_renderer.poll()
        if found is None:
            if self.word_renderer.waiting:
                qtk.after(25, self.poll_word)
            return
        result, error = found
        if error:
            self.word_ready = None
            LOG.warning("Vista previa del PDF de salida: %s", error)
        elif result is not None:
            self.word_ready = self.word_sent[0]
        if self.word_pending is not None:
            pending, self.word_pending = self.word_pending, None
            self.ask_word(*pending)
            return
        if self.tabs.currentIndex() != SHOWN or self.word_target is None or self.word_sent is None:
            return
        if error or result is None or result[0] is None:
            self.word_caption.setText("PDF de salida")
            self.blank(self.word_view, "No se pudo maquetar el PDF" if error else "Esta fila no aparece en el PDF")
            self.word_total = 0
            return
        (w, h, rgb), self.word_n, self.word_total, anchor = result
        image = QImage(rgb, w, h, w * 3, QImage.Format.Format_RGB888)
        self.word_view.show_image(self.box_size(), image)
        self.word_caption.setText(f"PDF de salida · {self.word_n + 1}/{self.word_total}")
        self.word_caption.setToolTip(f"Tamaño preferido del PDF: {self.word_paper}")
        if self.word_navigating:
            self.word_navigating = False
            if anchor is not None:
                self.follow_word(anchor)

    def word_at_block(self, block):
        """Sigue al original o al EPUB sin volver a copiar el libro al pasar página."""
        if self.syncing_word:
            return
        self.word_block = block
        self.word_navigating = False
        self.word_total = 0
        if self.tabs.currentIndex() != SHOWN or self.word_snapshot is None:
            return
        self.word_target = block
        self.ask_word(self.word_snapshot, None)

    def follow_word(self, anchor):
        """La selección puede disparar update_preview. Conserva la página exacta del PDF."""
        if isinstance(anchor, int):
            rows = (i for i in self.reading_rows() if int(i) <= anchor)
            item = next((i for i in sorted(rows, key=int, reverse=True) if anchor < self.section_of(i)[1]), None)
            if item is None and self.tree.get_children():
                return
        else:
            item = anchor
            if not self.tree.exists(item):
                return
        self.syncing_word = True
        try:
            self.word_target = anchor
            self.word_block = anchor if isinstance(anchor, int) else None
            if item is None:
                self.tree.clearSelection()
            elif item != self.tree.current():
                self.tree.selection_set(item)
                self.tree.see(item)
            if isinstance(anchor, int):
                self.epub_at_block(anchor)
                if self.pdf_doc:
                    page = self.original_page(anchor)
                    if 0 <= page < self.pdf_doc.page_count and page != self.pdf_page:
                        self.pdf_page = page
                        self.draw_pdf()
        finally:
            self.syncing_word = False

    def word_step(self, delta):
        if 0 <= self.word_n + delta < self.word_total:
            self.word_navigating = True
            self.word_n += delta
            self.ask_word(self.word_snapshot, self.word_n)

    def stop_word(self):
        if self.word_renderer is not None:
            self.word_renderer.close()
            self.word_renderer = None
        self.word_sent = self.word_pending = self.word_ready = None
        self.word_snapshot = self.word_block = None
        self.word_navigating = False
        self.word_total = 0
