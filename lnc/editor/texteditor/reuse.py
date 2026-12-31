"""La ventana del editor que se guarda oculta: hecha por adelantado o de la última vez, para no hacerla al pedirla."""

from copy import deepcopy

import shiboken6


class ReuseMixin:
    closed, reuse_key, win = True, None, None  # aún sin empezar (prepare)

    @classmethod
    def prepare(cls, app):
        """Generador que hace la ventana por partes, sin capítulo y sin arrancar Chromium. Lo primero que da es el editor."""
        made = cls.__new__(cls)
        yield made
        yield from made.building(app, chromium=False)
        made.remember_reuse_key()

    def remember_reuse_key(self):
        self.reuse_key = self._reuse_key()

    def _reuse_key(self):
        from lnc.editor import webview

        app, book = self.app, self.app.book
        options = {key: value for key, value in app.settings.items() if key.startswith("editor_")}
        return (book, app.pdf, app.dark, app.settings.get("accent"), app.settings.get("ui_font"),
                app.dark_var.get(), app.device_var.get(), app.settings.get("speech_voice"),
                app.settings.get("speech_rate"), webview.available(), deepcopy(options), self.source_text_stamp(),
                book.origin, self._file_stamp(book.origin), deepcopy(book.css_overrides),
                app.epub_style_var.get(), app.epub2_var.get())

    def can_reuse(self):
        if not self.closed or self.reuse_key is None or self.win is None or not shiboken6.isValid(self.win) or self.app.closed:
            return False
        book, pdf, *options = self.reuse_key
        return (self.app.book is book and self.app.pdf is pdf
                and tuple(options) == self._reuse_key()[2:])
