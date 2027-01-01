"""EpubView: un archivo del EPUB como en un lector, seguido o paginado."""
import json
import logging
import posixpath
from urllib.parse import quote, unquote, urlsplit

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QLabel, QScrollBar

from . import runtime
from .files import _clean_zip_path, note_html
from .page import _Interceptor, _Page, _Zip
from .runtime import LOG, SCHEME, WORLD, _alive
from .scripts import (
    CLICK_JS,
    DARK,
    FLOW_JS,
    GOTO_OVERFLOW_JS,
    HEADING_COLORS_JS,
    MARK_JS,
    NOTE_JS,
    OVERFLOW_JS,
    PAGE_JS,
    PAGED,
    PATCH_JS,
    PLACE_PAGE_JS,
    PLATE,
    SCROLL_JS,
    SCROLL_TO,
    SCROLLED,
    TAG_JS,
)

DRAWN_MS = (1000, 2000, 3000, 4000)  # esperas tras la primera carga para dar por hecho que la gráfica no dibuja
NOT_DRAWN = ("La tarjeta gráfica de este equipo no dibuja esta vista. Cierra LightScriptor y vuelve a abrirlo: la dibujará "
             "el procesador (Opciones › Vista previa › Dibujar sin la tarjeta gráfica).")


class EpubView(QWebEngineView):
    """Un archivo del EPUB como en un lector de size=(ancho, alto) en px de CSS, encogido o agrandado a lo que
    mide la vista, seguido y con barra de desplazamiento. paged(páginas) avisa al cargar (una página: lo que cabe
    en la vista); go(n) va a una, step(±1) a la de al lado de donde se esté. La barra de desplazamiento (bar) es
    de Qt y va fuera, donde la ponga quien la usa, como la del panel del original; moved() avisa al moverse."""
    paged = Signal(int)
    moved = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.profile_ = QWebEngineProfile()  # propio y sin disco: nada del libro se queda en la caché
        self.profile_.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
        self.interceptor = _Interceptor(self.profile_)
        self.profile_.setUrlRequestInterceptor(self.interceptor)
        self.zip = _Zip(self.profile_)
        self.profile_.installUrlSchemeHandler(SCHEME, self.zip)
        self.going = None  # la URL que se carga en cuanto se vacíe la caché (open_url)
        self.profile_.clearHttpCacheCompleted.connect(self._cleared)
        self.setPage(_Page(self.profile_, self))
        # El perfil, hijo de la página: se destruye tras ella. Hijo de la vista, caía antes y Qt avisaba al cerrar
        # («Release of profile requested but WebEnginePage still not deleted»)
        self.profile_.setParent(self.page())
        settings = self.page().settings()
        # JS del contenido desactivado: ningún script del libro corre; los nuestros van por runJavaScript en WORLD
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.ShowScrollBars, False)  # la de Qt, fuera
        self.bar = QScrollBar(Qt.Orientation.Vertical)
        self.bar.setRange(0, 0)
        self.bar.valueChanged.connect(lambda v: self.page().runJavaScript(f"{SCROLL_TO}({v})", WORLD))
        self.page().scrolled.connect(self._scrolled)
        self.page().note.connect(self._note)
        self.scale = 1.0  # el zoom de quien la mira (− y +), sobre el del tamaño del lector
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # solo se mira: el teclado sigue en la lista
        self.size_, self.dark, self.page_, self.pages, self.target = (300, 400), False, 0, 0, None
        self.paper()
        self.paginated = False  # «Paginado»: columnas de lado, como un lector; si no, seguido hacia abajo
        self._want_end = False  # al cargar por el final (page < 0), reajustar si imágenes/fuentes crecen el alto
        self.restore = None  # la letra a la que vuelve la carga en curso (show_file con keep)
        self.keeping = False  # avisando de una carga que volvió a su sitio: mark() no desplaza la vista
        self.anchor = None  # (letra, página) a la que volvió la última carga con keep
        self.loads = 0  # páginas ya cargadas y medidas: quien pasa de capítulo sabe cuándo ha llegado el nuevo
        # Lo que se ve de antes tapa la página mientras carga la nueva: sin el blanco de una web que recarga
        self.cover = QLabel(self)
        self.cover.hide()
        self.blanks = 0  # capturas en blanco seguidas con texto a la vista (check_drawn)
        self.drawn_timer = QTimer(self)
        self.drawn_timer.setSingleShot(True)
        self.drawn_timer.timeout.connect(self.check_drawn)
        self.loadFinished.connect(lambda ok: self.url().scheme() == SCHEME.decode() and self._loaded(ok))
        self.loadFinished.connect(lambda ok: ok or LOG.warning("No se pudo cargar %s", self.url().toString()))
        # Chromium dibuja en otro proceso: si muere (memoria, GPU), la vista se queda en blanco sin más aviso
        self.page().renderProcessTerminated.connect(
            lambda status, code: LOG.log(logging.DEBUG if status.name == "NormalTerminationStatus" else logging.ERROR,
                                         "El proceso de Chromium terminó: %s (código %s)", status.name, code))
        # Una página vacía ya crea la superficie de Chromium: la ventana nace preparada para ella. Si no, Windows
        # la vuelve a crear al mostrarse la vista (parpadeaba como si se abriera dos veces)
        self.setHtml("")

    def sizeHint(self):
        """El tamaño máximo que le da la ventana (la página del lector), si lo tiene."""
        biggest = self.maximumSize()
        return biggest if biggest.height() < 10000 else super().sizeHint()

    def hold(self):
        """Deja a la vista lo que se ve ahora hasta unveil(): se llama antes de cargar otra página."""
        # con su proceso muerto no hay qué enseñar: grab() cerraba la aplicación (access violation)
        if self.isVisible() and self.url().scheme() == SCHEME.decode() and not getattr(self, "dead", False):
            # limpia texto y padding dejados por cover_text
            self.cover.setText("")
            self.cover.setStyleSheet("")
            self.cover.setAutoFillBackground(False)
            self.cover.setPixmap(self.grab())
            self.cover.setGeometry(self.rect())
            self.cover.show()
            self.cover.raise_()

    def unveil(self):
        """Quita lo tapado por hold() cuando Chromium ya dibujó la página nueva."""
        if runtime.draws is False:
            self.cover_text(NOT_DRAWN)
            return
        QTimer.singleShot(60, self.cover, self.cover.hide)
        if runtime.draws is None and not self.drawn_timer.isActive():
            self.blanks = 0
            self.drawn_timer.start(DRAWN_MS[0])

    def cover_text(self, text):
        """text en lugar de la página, en una etiqueta de Qt: vale aunque Chromium no conteste o no dibuje."""
        self.cover.setPixmap(QPixmap())
        self.cover.setText(text)
        self.cover.setWordWrap(True)
        self.cover.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.cover.setAutoFillBackground(True)  # el fondo y la letra del tema (claro u oscuro)
        self.cover.setStyleSheet("font: 14px; padding: 24px")
        self.cover.setGeometry(self.rect())
        self.cover.show()
        self.cover.raise_()

    def check_drawn(self):
        """Hay gráficas con las que la página carga y contesta, pero no se pinta: quien la mira ve un panel en blanco sin
        más aviso. Una vez por sesión: si con texto a la vista la captura sale lisa en todas las esperas, se avisa y la
        próxima vez dibuja el procesador (runtime.not_drawn)."""
        if runtime.draws is not None:
            return
        if (not self.isVisible() or self.window().isMinimized() or self.cover.isVisible()
                or self.page().place is None or getattr(self, "dead", False)
                # panel plegado: fuera de la ventana y a 0 px, pero isVisible() sigue en True y grab() sale nula
                or self.window().rect().intersected(QRect(self.mapTo(self.window(), QPoint()), self.size())).isEmpty()):
            return  # nada que mirar ahora: lo comprueba la próxima carga
        shot = self.grab().toImage().convertToFormat(QImage.Format.Format_RGB32)  # viva: constBits() no la retiene
        pixels = bytes(shot.constBits())
        if pixels != pixels[:4] * (len(pixels) // 4):  # más de un color: se pinta
            runtime.draws = True
            return
        self.blanks += 1
        if self.blanks < len(DRAWN_MS):
            self.drawn_timer.start(DRAWN_MS[self.blanks])
        else:
            runtime.not_drawn()
            self.cover_text(NOT_DRAWN)

    def show_file(self, data, path, size, dark=False, page=0, find=None, override=None, keep=False):
        """Muestra path del EPUB data (bytes) como en un lector de size (None: tamaño libre del panel);
        page: la página (-1: la última); find: un texto que buscar, y se va a su página. override: {ruta: bytes}.
        keep: el mismo capítulo con otro lector o desplazamiento, en la página de la letra que se veía arriba.
        data None: el EPUB que ya enseña, sin leerlo otra vez."""
        # La letra de la que se volvió la última vez, mientras se siga en esa página: la primera a la vista tras
        # volver es otra de más arriba, y cada cambio de lector retrocedía hasta el principio del capítulo
        anchor = self.anchor[0] if self.anchor and self.anchor[1] == self.page_ else self.page().place
        self.restore = anchor if keep and self.loads else None
        self.anchor = None
        self.hold()
        if data is None:
            self.zip.files = dict(self.zip.files)
        else:
            self.zip.load(data)
        for name, raw in (override or {}).items():
            clean = _clean_zip_path(name)
            if clean:
                self.zip.files[clean] = raw
        self.size_ = tuple(size) if size is not None else None
        self.dark, self.page_, self.target = dark, page, find
        self.paper()
        self._want_end = page < 0
        self.fit()
        clean_path = _clean_zip_path(path) or path.lstrip("/")
        self.open_url(QUrl("epub:///" + quote(clean_path, safe="/")), self.zip.stale())

    def open_url(self, url, fresh=True):
        """Carga url; fresh: con la caché vaciada antes (_Zip.stale: con la misma ruta, Chromium seguía usando la
        ilustración de la carga de antes). clearHttpCache es asíncrono: se carga al acabar, la última pedida;
        cargar antes cortaba la página."""
        if not fresh and self.going is None:
            self.setUrl(url)
            return
        pending, self.going = self.going is not None, url
        if not pending:
            self.zip.cached.clear()
            self.profile_.clearHttpCache()
            QTimer.singleShot(2000, self, self._cleared)  # si la señal no llegara, la página no se quedaría sin cargar

    def _cleared(self):
        url, self.going = self.going, None
        if url is not None:
            self.setUrl(url)

    def paper(self):
        """El fondo de Chromium mientras no hay página: el de DARK en oscuro (al abrir daba un fogonazo blanco)."""
        self.page().setBackgroundColor(QColor("#1a1a1a" if self.dark else "#ffffff"))

    def fit(self):
        """El zoom: el ancho del lector al de la vista, por el de quien la mira (en modo libre, 1 × scale)."""
        factor = self.scale if self.size_ is None else self.width() / max(self.size_[0], 1) * self.scale
        self.setZoomFactor(max(0.25, min(5.0, factor)))

    def match_sheet_width(self, width):
        """Ancho de lectura del editor en px CSS. El ajuste vive fuera del contenido editable."""
        css = ""
        if width:
            css = "body { text-rendering: geometricPrecision; }"
            if self.paginated:
                css += (f"html {{ padding-inline: calc((100vw - {width}px) / 2) !important;"
                        f"column-width: {width}px !important; column-gap: calc(100vw - {width}px) !important; }}")
            else:
                css += (f"html body {{ box-sizing: content-box !important; width: {width}px !important;"
                        "margin: 0 auto !important; padding: 24px 0 !important; }")
        self.page().runJavaScript(
            """(function(css) {
                if (!document.head) return;
                let s = document.querySelector('head > style[data-lnc-width]');
                if (!css) { if (s) s.remove(); return; }
                if (!s) {
                    s = document.createElement('style');
                    s.setAttribute('data-lnc-width', '');
                    document.head.appendChild(s);
                }
                if (s.textContent !== css) s.textContent = css;
            })(%s)""" % json.dumps(css), WORLD)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.cover.setGeometry(self.rect())  # el aviso de cover_text, al ancho nuevo
        self.fit()

    def _scrolled(self, top, height, view):
        """Chromium se desplazó (o cambió de alto): la barra de fuera y la página de ahora."""
        self.bar.blockSignals(True)
        self.bar.setRange(0, max(0, height - view))
        self.bar.setPageStep(max(1, view))
        self.bar.setSingleStep(max(1, view // 12))
        self.bar.setValue(top)
        self.bar.blockSignals(False)
        self.pages = max(1, -(-height // max(1, view)))
        self.page_ = min(self.pages - 1, round(top / max(1, view)))
        if self._want_end and height > view and top < height - view:
            self._want_end = False
            self.page().runJavaScript(f"{SCROLL_TO}(1e9)", WORLD)
        self.moved.emit()

    def _note(self, href):
        """La nota de la llamada href, sacada del EPUB que se muestra, en su recuadro."""
        here = _clean_zip_path(unquote(self.url().path())) or ""
        target = urlsplit(href)
        if target.scheme and target.scheme.lower() != SCHEME.decode():
            return
        raw = unquote(target.path)
        path = _clean_zip_path(raw if raw.startswith("/") else posixpath.join(posixpath.dirname(here), raw)) if raw else here
        data = self.zip.files.get(path, b"").decode("utf-8", "replace") if path else ""
        inner = note_html(data, unquote(target.fragment))
        if inner:
            self.page().runJavaScript(f"window.lncShowNote({json.dumps(inner)}, {json.dumps(self.dark)})", WORLD)

    def tag(self, items):
        """Cada párrafo de la vista con su n.º en la hoja (TAG_JS): items [[n.º, letras, n.º]] como mark."""
        self.page().runJavaScript(TAG_JS % json.dumps(items), WORLD)

    def patch(self, n, html, missing=None):
        """El párrafo n.º n de la hoja (TAG_JS) con html, al momento, sin rehacer la página. missing(): no está."""
        self.page().runJavaScript(PATCH_JS % (int(n), json.dumps(html)), WORLD,
                                  _alive(self, lambda ok: ok is False and missing and missing()))

    def mark(self, text, color, nth=0, image=-1, line=-1, also=()):
        """Recuadra el párrafo n.º nth cuyas letras (minúsculas, sin lo demás) contienen text ("": el n.º nth sin
        letras) y lo trae a la vista; con image, la ilustración n.º image. text None quita el recuadro. En una
        vista sellada (convert._stamp) solo cuenta line, la línea del capítulo: -1 quita el recuadro.
        also: más líneas que recuadrar (párrafos unidos)."""
        self.page().runJavaScript(MARK_JS % (json.dumps(text), json.dumps(color), int(nth), int(image),
                                             int(line), json.dumps(not self.keeping), json.dumps(list(also))), WORLD)

    def overflows(self, done, color=None):
        """Busca y marca los elementos que se salen a lo ancho; done(cuántos)."""
        if color is None:
            from lnc.qt import theme
            color = theme.colors(self.dark)["warn"]
        self.page().runJavaScript(OVERFLOW_JS % json.dumps(color), WORLD,
                                  _alive(self, lambda n: done(int(n or 0))))

    def goto_overflow(self, index=0):
        """Lleva a la vista el elemento desbordado n.º index (por defecto el primero)."""
        self.page().runJavaScript(GOTO_OVERFLOW_JS % int(index), WORLD)

    def _loaded(self, ok):
        if not ok:
            self.loads += 1
            self.pages = 0
            self.cover.hide()
            self.paged.emit(0)
            return
        w, h = self.size_ if self.size_ is not None else (max(self.width(), 1), max(self.height(), 1))
        pad_x, pad_y = round(w * 0.06), round(h * 0.04)
        css = (PAGED if self.paginated else SCROLLED) % {"pad_x": pad_x, "pad_y": pad_y, "pad_x2": pad_x * 2,
                                                          "pad_y2": pad_y * 2}
        css += PLATE + (DARK if self.dark else "")
        if self.dark:
            self.page().runJavaScript(HEADING_COLORS_JS, WORLD)
        self.page().runJavaScript(FLOW_JS % json.dumps(self.paginated), WORLD)
        self.page().runJavaScript(SCROLL_JS, WORLD)
        self.page().runJavaScript(CLICK_JS, WORLD)
        self.page().runJavaScript(NOTE_JS, WORLD)
        script = ("(function(){var s=document.createElement('style');s.textContent=%s;"
                  "(document.head||document.documentElement).appendChild(s);%s;"
                  "return Math.max(1,Math.ceil(window.lncHeight()/window.innerHeight));})()"
                  % (json.dumps(css), PAGE_JS.strip()))
        self.page().runJavaScript(script, WORLD, _alive(self, self._paged))

    def _paged(self, pages):
        self.loads += 1
        self.pages = int(pages or 1)
        if self.target:
            self.find_page(self.target, lambda n: (self.go(n), self.paged.emit(self.pages)))
            self.target = None
            return
        if self.restore:
            place, self.restore = self.restore, None
            self.page().runJavaScript(PLACE_PAGE_JS % place, WORLD, _alive(self, lambda n: self._kept(n, place)))
            return
        self.go(self.pages - 1 if self.page_ < 0 else self.page_)
        self.paged.emit(self.pages)

    def _kept(self, n, place):
        """La página de la letra que se veía antes de rehacer la vista; quien marca el cursor no la mueve."""
        self.go(int(n) if isinstance(n, (int, float)) and n >= 0 else 0)
        self.anchor = (place, self.page_) if isinstance(n, (int, float)) and n >= 0 else None
        self.keeping = True
        try:
            self.paged.emit(self.pages)
        finally:
            self.keeping = False

    def go(self, n):
        self.page_ = max(0, min(n, self.pages - 1))
        self.page().runJavaScript(f"{SCROLL_TO}({self.page_} * window.innerHeight);"
                                  "window.lncReport && window.lncReport();", WORLD,
                                  _alive(self, lambda _: self.unveil()))

    def step(self, delta):
        """Una pantalla más abajo (o más arriba) de donde se está, como la barra de fuera."""
        self.bar.setValue(self.bar.value() + delta * self.bar.pageStep())

    def find_page(self, text, done):
        """done(página) de la primera vez que sale text (o 0)."""
        script = ("(function(t){var w=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);var n;"
                  "while((n=w.nextNode())){var i=n.data.indexOf(t);if(i>=0){var r=document.createRange();"
                  "r.setStart(n,i);r.setEnd(n,i+Math.min(t.length,n.data.length-i));var b=r.getBoundingClientRect();"
                  "return window.lncPaged?Math.floor((b.left+window.scrollX+1)/window.innerWidth):"
                  "Math.floor((b.top+document.scrollingElement.scrollTop)/window.innerHeight);}}return 0;})"
                  "(%s)" % json.dumps(text))
        self.page().runJavaScript(script, WORLD, _alive(self, lambda n: done(int(n or 0))))

    def evaluate(self, script, done, world=None):
        """JavaScript en la página; done(resultado). Para las pruebas: estilos calculados, páginas."""
        self.page().runJavaScript(script, WORLD if world is None else world, done)
