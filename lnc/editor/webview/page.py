"""Lo que sirve y vigila Chromium: los archivos del zip por epub://, nada de red y los avisos de la página."""
import mimetypes
import posixpath
import zipfile
from urllib.parse import unquote

from PySide6.QtCore import QBuffer, QByteArray, Signal
from PySide6.QtWebEngineCore import (
    QWebEnginePage,
    QWebEngineUrlRequestInterceptor,
    QWebEngineUrlRequestJob,
    QWebEngineUrlSchemeHandler,
)

from .files import CACHED, MEDIA, _clean_zip_path, _inject_csp
from .runtime import LOG, SCHEME


class _Zip(QWebEngineUrlSchemeHandler):
    """Sirve epub:///ruta/dentro/del/zip desde los bytes del EPUB que se muestra."""

    def __init__(self, parent):
        super().__init__(parent)
        self.files = {}
        self.cached = {}  # {ruta: hash} de lo que Chromium puede tener guardado: lo servido desde que se vació su caché

    def load(self, data):
        import io
        files = {}
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for name in z.namelist():
                if name.endswith("/"):
                    continue
                clean = _clean_zip_path(name)
                if clean:
                    files[clean] = z.read(name)
        self.files = files

    def stale(self):
        """¿Guarda Chromium otra versión de una ilustración de las que ahora se sirven? Solo entonces hay que vaciar su
        caché: tarda un segundo, o varios con el equipo cargado, y en una vista recién nacida hacía arrancar dos
        procesos de Chromium en vez de uno."""
        return any(name in self.files and hash(self.files[name]) != seen for name, seen in self.cached.items())

    def requestStarted(self, job):
        path = _clean_zip_path(unquote(job.requestUrl().path()))
        data = self.files.get(path) if path else None
        if data is None:
            job.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
            return
        ext = posixpath.splitext(path)[1].lower()
        if ext in CACHED:
            self.cached[path] = hash(data)
        else:  # sin esto también guardaba las hojas de estilo: cambiar el color o el diseño no se veía
            job.setAdditionalResponseHeaders({b"Cache-Control": [b"no-cache"]})
        if ext in (".xhtml", ".html", ".htm"):
            # Defensa en profundidad junto a JavascriptEnabled=False y ApplicationWorld
            data = _inject_csp(data)
        buffer = QBuffer(job)
        buffer.setData(QByteArray(data))
        media = MEDIA.get(ext) or mimetypes.guess_type(path)[0] or "application/octet-stream"
        job.reply(media.encode(), buffer)


class _Interceptor(QWebEngineUrlRequestInterceptor):
    """Bloquea subrecursos fuera de epub:, data:, blob: y about: (ni red externa ni file://)."""

    def interceptRequest(self, info):
        if info.requestUrl().scheme().lower() not in ("epub", "data", "blob", "about"):
            info.block(True)


class _Page(QWebEnginePage):
    """Página que recoge los avisos de desplazamiento de SCROLL_JS y restringe la navegación a epub://."""
    scrolled = Signal(int, int, int)  # arriba, alto del documento y de la vista, en px de CSS
    clicked = Signal(str)  # texto del párrafo pulsado (CLICK_JS)
    note = Signal(str)  # href de la llamada a nota pulsada (NOTE_JS)
    picked = Signal(int)  # número de la ilustración pulsada (CLICK_JS)
    lined = Signal(int)  # línea (data-lnc) del elemento pulsado, en una vista sellada (CLICK_JS)
    paint_due = Signal()  # la hoja web pide repintar marcas (con JavascriptEnabled=False, setTimeout no corre)
    sheet_event = Signal()  # la hoja web avisa al instante de selección, edición o petición (reduce el sondeo)
    place = None  # (n.º de nodo de texto, posición) de la primera letra a la vista (SCROLL_JS)

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        scheme = url.scheme().lower()
        if scheme == SCHEME.decode():
            return True
        # setHtml usa data:/about:blank con NavigationTypeTyped; cualquier otra navegación (http, file, meta refresh) se frena
        return is_main_frame and scheme in ("about", "data") and nav_type == QWebEnginePage.NavigationType.NavigationTypeTyped

    def createWindow(self, win_type):
        return None  # target="_blank" o clic central no abren ventanas nuevas

    def javaScriptConsoleMessage(self, level, message, line, source):
        try:
            if message == "lnc-paint":
                self.paint_due.emit()
            elif message == "lnc-event":
                self.sheet_event.emit()
            elif message.startswith("lnc-line "):
                self.lined.emit(int(message.split()[1]))
            elif message.startswith("lnc-pick "):
                self.picked.emit(int(message.split()[1]))
            elif message.startswith("lnc-note "):
                self.note.emit(message[len("lnc-note "):])
            elif message.startswith("lnc-click "):
                self.clicked.emit(message[len("lnc-click "):])
            elif message.startswith("lnc-scroll "):
                top, height, view, *place = (int(x) for x in message.split()[1:6])
                self.place = tuple(place) if len(place) == 2 and place[0] >= 0 else None
                self.scrolled.emit(top, height, view)
            elif (level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel
                  and not message.startswith("Refused to")):  # lo que la CSP frena del libro: buscado, no un fallo
                LOG.warning("JavaScript: %s (%s:%s)", message, source, line)
        except (ValueError, IndexError):
            pass  # un data-lnc o aviso mal formado en el libro no debe lanzar excepción en el puente Qt
