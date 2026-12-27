"""Vista previa del EPUB dibujada por Chromium (QtWebEngine): todo el HTML y el CSS del libro, como en un navegador o
en un lector como Apple Books, Kobo o Thorium. Pagina como un lector, con columnas CSS del tamaño del dispositivo.
Los archivos se sirven desde el zip del EPUB (esquema epub://), sin escribirlos en disco.

Chromium pide dos cosas antes de crear la QApplication: importar QtWebEngine y registrar el esquema. qtk.app() llama
a prepare(); si QtWebEngine no está (otro equipo, un .exe sin él), available() es False y la ventana usa MuPDF."""
from .files import CACHED, CSP_META, MEDIA, _clean_zip_path, _inject_csp, merge_files, note_html, section_path
from .runtime import AVAILABLE, ERROR, LOG, SCHEME, WORLD, _alive, available, prepare, software
from .scripts import (
    CLICK_JS,
    DARK,
    FIND_JS,
    FLOW_JS,
    GOTO_OVERFLOW_JS,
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
    SHEET_DARK,
    TAG_JS,
)

if AVAILABLE:  # sin Chromium no hay vistas: quien las crea mira antes available()
    from .page import _Interceptor, _Page, _Zip
    from .sheet import RECOVER_S, WebSheet
    from .view import EpubView
