"""Una página del Word que saldría de una sección del libro, para la vista previa «Los tres»."""

import tempfile
from dataclasses import replace
from pathlib import Path

import pymupdf

from lnc.motor import convert

from .conversion import _export_options

_LAST = {}  # la sección ya escrita y abierta: pasar de página no la rehace


def word_page(key, part, chapters, options, n, size, dark):
    """(PNG, página, páginas) de la página n, ajustada a size píxeles. Se escribe el .docx y se vuelve a leer: lo que se ve
    es lo que el archivo lleva, repartido en páginas por MuPDF y no por Word."""
    if _LAST.get("key") != key:
        if _LAST.get("doc"):
            _LAST["doc"].close()
        _LAST.clear()
        with tempfile.TemporaryDirectory(prefix="lnc-docx-") as tmp:
            out = Path(tmp) / "seccion.docx"
            convert.write_docx(replace(part, cover=None), chapters, out, removed=options.get("removed", ()),
                               **_export_options(options, "template"))
            data, _, cover = convert.docx_preview(convert.read_docx(out))
        doc = pymupdf.open(stream=data, filetype="epub")
        doc.layout(rect=pymupdf.paper_rect("a4"), fontsize=11)
        first = doc.page_number_from_location((1, 0)) if cover and doc.chapter_count > 1 else 0
        _LAST.update(key=key, doc=doc, first=first)
    doc, first = _LAST["doc"], _LAST["first"]
    total = max(1, doc.page_count - first)
    n = max(0, min(n, total - 1))
    page = doc[first + n]
    zoom = min(size[0] / page.rect.width, size[1] / page.rect.height)
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    if dark:
        pixmap.invert_irect()
    return pixmap.tobytes("png"), n, total
