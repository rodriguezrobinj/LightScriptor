"""Formatos de entrada de la ventana y sus lotes."""

from pathlib import Path

from lnc.motor import convert
from lnc.sesion.paths import _epub_name, _has_epub, _out, _sources as _session_sources

EBOOK_EXTS = convert.MOBI_EXTS + convert.FB2_EXTS
SOURCE_EXTS = (".pdf", ".epub", ".docx", ".doc") + convert.TEXT_EXTS + EBOOK_EXTS
DROP_EXTS = tuple(ext for ext in SOURCE_EXTS if ext != ".txt")


def ebook_kind(path):
    name = str(path).lower()
    if name.endswith(convert.FB2_EXTS):
        return "FB2"
    if name.endswith(convert.MOBI_EXTS):
        return Path(path).suffix[1:].upper()
    return ""


def sources(folder, *, include_outputs=False):
    """Enumera los originales y, para planificar el lote, las posibles salidas existentes."""
    books = [path for path in Path(folder).iterdir()
             if (ebook_kind(path) or (include_outputs and path.suffix.lower() == ".epub")) and path.is_file()]
    originals = _session_sources(folder)
    if include_outputs:
        return sorted(set(books + originals))
    generated = {Path(_epub_name(_out(path), False)).name.casefold() for path in books}
    return sorted(books + [path for path in originals if path.name.casefold() not in generated])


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
