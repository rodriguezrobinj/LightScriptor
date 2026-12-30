"""Tercera vista previa: la sección elegida en el Word que saldría de «Exportar como». Se escribe y se dibuja en otro proceso:
hacerlo en la ventana la paraba con cada fila."""

from PySide6.QtGui import QImage
from lnc.qt import qtk
from lnc.sesion.render import Renderer
from lnc.sesion.word_page import word_page

SHOWN = 3  # pestaña «Los tres»


class WordViewMixin:
    """Pide las páginas del Word y las pone en su vista."""
    word_renderer = word_key = preview_part = None
    word_n = word_total = 0

    def draw_word(self):
        """Pide la página de la sección a la vista. Lo llama draw_epub: cambian a la vez."""
        if self.tabs.currentIndex() != SHOWN:
            return
        if self.epub_cut or self.epub_pages < 0 or not self.preview_part:
            self.word_key = None
            self.word_caption.setText("Word")
            self.blank(self.word_view, "Esta sección no irá en el Word" if self.epub_cut else "Sin vista previa")
            return
        if self.preview_key != self.word_key:  # otra sección, u otro contenido
            self.word_key, self.word_n = self.preview_key, 0
        self.ask_word()

    def ask_word(self):
        if self.word_renderer is None:
            self.word_renderer = Renderer()
        waiting = self.word_renderer.waiting
        part, chapters, options = self.preview_part
        self.word_renderer.ask(word_page, id(self.word_key), part, chapters, options, self.word_n,
                               [round(v * self.root.devicePixelRatioF()) for v in self.box_size()], self.dark_var.get())
        if not waiting:
            self.poll_word()

    def poll_word(self):
        if self.closed or self.word_renderer is None:
            return
        found = self.word_renderer.poll()
        if found is None:
            if self.word_renderer.waiting:
                qtk.after(60, self.poll_word)
            return
        result, error = found
        if self.tabs.currentIndex() != SHOWN:
            return
        if error:
            self.word_caption.setText("Word")
            self.blank(self.word_view, "Sin vista previa del Word")
            return
        png, self.word_n, self.word_total = result
        self.word_view.show_image(self.box_size(), QImage.fromData(png))
        self.word_caption.setText(f"Word · aproximado · {self.word_n + 1}/{self.word_total}")

    def word_step(self, delta):
        if self.word_key and 0 <= self.word_n + delta < self.word_total:
            self.word_n += delta
            self.ask_word()

    def stop_word(self):
        if self.word_renderer is not None:
            self.word_renderer.close()
            self.word_renderer = None
