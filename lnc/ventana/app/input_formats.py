"""Formatos de entrada de la ventana y sus lotes."""

from lnc.motor import convert
from lnc.motor.series.files import ebook_kind, sources  # noqa: F401
from lnc.sesion.paths import _has_epub

EBOOK_EXTS = convert.MOBI_EXTS + convert.FB2_EXTS
SOURCE_EXTS = (".pdf", ".epub", ".docx", ".doc") + convert.TEXT_EXTS + EBOOK_EXTS
DROP_EXTS = (*(ext for ext in SOURCE_EXTS if ext != ".txt"), ".lncproj")


def ready_books(folder, sizes, skip):
    """Espera a que los libros nuevos tengan un tamaño estable en la carpeta vigilada."""
    ready, now = [], {}
    for path in sources(folder):
        name = str(path)
        if name in skip or _has_epub(path):
            continue
        try:
            now[name] = size = path.stat().st_size
        except OSError:
            continue
        if size and sizes.get(name) == size:
            ready.append(name)
    return ready, now
