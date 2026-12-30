"""Lo que un libro deja en pausa al quedar detrás de otra pestaña (tabs.Shell) y lo que recupera al volver."""

import sys

import shiboken6
from lnc.qt import qtk
from lnc.qt.qtk import Dialog


class SessionMixin:
    """Lo que una App hace al quedar detrás de otra pestaña y al volver."""

    def company(self):
        """Las demás pestañas con libro o sin él, ya creadas."""
        return [page.app for page in self.host.pages if page.app and page.app is not self] if self.host else []

    def rest(self):
        """Otra pestaña pasa delante: sus ventanas se esconden y lo que acabe su trabajo espera a que se vuelva (poll)."""
        self.resting = True
        self.tucked = [w for w in self.root.findChildren(Dialog) if w.isWindow() and w.isVisible()]
        for win in self.tucked:
            win.hide()
        self.discard_spare_editor()  # su CSS y sus fuentes son de todo el programa: las pondrá el libro que se edite

    def wake(self, last=None):
        """A la vista otra vez. last: la App que lo estaba; de ella vienen los ajustes y lo que es de toda la ventana."""
        self.resting = False
        if last is not None:
            self.settings, self.settings_base = last.settings, last.settings_base
            self.watch, self.watch_sizes, self.watch_skip = last.watch, last.watch_sizes, last.watch_skip
            if self.standby is None:  # el proceso preparado, uno para todas
                self.standby, last.standby = last.standby, None
            self.lt_server = self.lt_server or last.lt_server
            self.follow_settings()
        sys.excepthook = self.on_error
        for win in self.tucked:
            if shiboken6.isValid(win):
                win.show()
        self.tucked = []
        if self.book is None:
            self.fill_recent()
        held, self.held = self.held, None
        if held:
            qtk.after(0, lambda: self.closed or self.finish(held))

    def end_translations(self):
        """Al cerrar esta pestaña con otras abiertas: suelta las traducciones de este libro, no las de los demás."""
        for win in self.translate_windows():
            if win.parts["work"]["thread"]:
                win.parts["work"]["thread"].cancel()
            win.ui.book.drop(save=True)
