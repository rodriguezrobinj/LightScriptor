"""WebSheet: la hoja editable de Chromium («Hoja web» del editor)."""
import json
import time
from functools import partial
from urllib.parse import quote

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtWebEngineCore import QWebEnginePage

from .files import _clean_zip_path
from .runtime import WORLD, _alive
from .scripts import SCROLL_JS, SHEET_DARK
from .view import EpubView

RECOVER_S = 5  # segundos tras morir el proceso de Chromium antes de cargar otra página en la hoja web


class WebSheet(EpubView):
    """Hoja editable de Chromium (websheet): el capítulo con el CSS del libro, sin paginar. ready() avisa al cargar;
    las órdenes de la cinta y el volcado van por JavaScript (window.lnc de websheet.SHEET_JS)."""
    ready = Signal()
    failed = Signal()  # la carga falló (loadFinished(False)): el editor suelta web_busy y no se queda congelado
    menu_at = Signal(object)  # QPoint del clic derecho
    died = Signal()  # el proceso de Chromium murió (memoria, GPU): lo pendiente ya contestó None
    changed = Signal()  # empuje coalescido de cambios/selección desde SHEET_JS

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # aquí sí se escribe
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.DefaultContextMenu)  # copiar, pegar
        self.loaded, self.closing = False, False  # closing: el editor se cerró (TextEditor.on_destroy)
        self.initial_dump = None  # volcado inicial devuelto al terminar SHEET_JS, antes de cualquier tecla
        # respuestas de Chromium por llegar: si su proceso muere no llegan nunca, y Aceptar y Cancelar esperaban
        # para siempre (el editor no se podía cerrar)
        self.waiting, self.asked, self.dead = {}, 0, False
        self._renderer_generation = 0
        # Con JavascriptEnabled=False, setTimeout no corre en Chromium: el repintado diferido lo lleva Qt
        self._paint_timer = QTimer(self)
        self._paint_timer.setSingleShot(True)
        self._paint_timer.timeout.connect(lambda: self.loaded and not self.closing and self.call("paint"))
        self.page().paint_due.connect(lambda: self._paint_timer.start(300))
        self._event_timer = QTimer(self)
        self._event_timer.setSingleShot(True)
        self._event_timer.timeout.connect(lambda: self.loaded and not self.closing and self.changed.emit())
        self.page().sheet_event.connect(lambda: self._event_timer.isActive() or self._event_timer.start(40))
        self.page().renderProcessTerminated.connect(self._died)

    def load_sheet(self, files, path, text):
        """Muestra text (la página de websheet.page) como el archivo path, con files (ruta -> bytes) a mano."""
        from lnc.editor import websheet  # noqa: F401  (solo para que el .exe lo incluya junto a esta vista)
        self.hold()
        clean_files = {}
        for name, raw in files.items():
            clean = _clean_zip_path(name)
            if clean:
                clean_files[clean] = raw
        clean_path = _clean_zip_path(path) or "lnc/hoja.xhtml"
        clean_files[clean_path] = text.encode("utf-8")
        self.zip.files = clean_files
        self.loaded, self.dead, self.initial_dump = False, False, None  # cargar otra vez arranca otro proceso
        self.setZoomFactor(self.scale)
        self.paper()
        self.open_url(QUrl("epub:///" + quote(clean_path, safe="/")), self.zip.stale())

    def fit(self):
        self.setZoomFactor(self.scale)  # sin la escala del lector: se lee a su tamaño, por el zoom del panel

    def set_dark(self, on):
        """Fondo oscuro y letra clara (las ilustraciones, tal cual); se vuelve a poner al cargar otra página."""
        self.dark = on
        self.paper()
        css = (SHEET_DARK if on else "")
        self.page().runJavaScript(
            "(function(c){var s=document.getElementById('lnc-dark');if(!s){s=document.createElement('style');"
            "s.id='lnc-dark';document.documentElement.appendChild(s);}s.textContent=c;return true;})(%s)"
            % json.dumps(css), WORLD)

    def show_note(self, text):
        """Un aviso en lugar del capítulo (lo que no se edita aquí)."""
        import html
        from lnc.qt import theme
        self.loaded = False
        if self.dead:  # setHtml con el proceso muerto cerraba la aplicación (Chromium, 0x80000003): encima, en Qt
            self.cover_text(text)
            return
        self.cover.hide()  # si hold() tapaba una carga anterior, el aviso no queda debajo
        colors = theme.colors(self.dark)
        self.setHtml(f"<html style='background:{colors['sheet']}'><body style='background:{colors['sheet']};margin:0'>"
                     f"<p style='font:14px \"Segoe UI\",sans-serif;color:{colors['muted']};margin:24px'>"
                     f"{html.escape(text)}</p></body></html>")

    def _loaded(self, ok):
        from lnc.editor import websheet
        if ok:
            self.page().runJavaScript(SCROLL_JS, WORLD)
            ready = partial(self._ready, self._renderer_generation)
            self.page().runJavaScript(websheet.SHEET_JS, WORLD, _alive(self, ready))
        else:
            self.loads += 1
            self.cover.hide()
            if not self.closing:
                self.failed.emit()

    def _ready(self, generation, dumped=None):
        # Chromium puede contestar al destruir la página, incluso tras iniciar otra carga.
        if self.closing or generation != self._renderer_generation:
            return
        self.loads += 1
        self.initial_dump = dumped if isinstance(dumped, str) else None
        if self.dark:
            self.set_dark(True)
        self.loaded = True
        self.ready.emit()
        self.unveil()

    def contextMenuEvent(self, event):
        """El clic derecho lo pone el editor (sugerencias, avisos), en español."""
        self.menu_at.emit(event.pos())

    def call(self, name, *args, done=None):
        """window.lnc.name(*args); done(resultado)."""
        import shiboken6
        script = f"window.lnc && window.lnc.{name}({', '.join(json.dumps(a) for a in args)})"
        if self.dead:  # sin proceso no contesta nadie: None al momento, como una página sin lnc
            if done:
                QTimer.singleShot(0, lambda: shiboken6.isValid(self) and not self.closing and done(None))
            return
        self.asked += 1
        key = self.asked
        if done:
            self.waiting[key] = done

        def answer(result):  # la respuesta puede llegar con la ventana ya cerrada: entonces no se hace nada
            late = self.waiting.pop(key, None) if shiboken6.isValid(self) else None
            if late and not self.closing:
                late(result)
        self.page().runJavaScript(script, WORLD, answer)

    def recovering(self):
        """¿Murió su proceso hace poco? Cargar otra página en los primeros segundos cerraba la aplicación entera
        (access violation en Chromium, en la pantalla de verdad): se espera."""
        return self.dead and time.monotonic() - self.died_at < RECOVER_S

    def _died(self, status, code):
        if status == QWebEnginePage.RenderProcessTerminationStatus.NormalTerminationStatus:
            return
        self._renderer_generation += 1
        self.loaded, self.dead, self.died_at = False, True, time.monotonic()
        waiting, self.waiting = self.waiting, {}
        self.died.emit()  # antes de las respuestas: el editor ya sabe que la web no está
        for done in waiting.values():
            if not self.closing:
                done(None)
