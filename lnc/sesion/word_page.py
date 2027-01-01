"""PDF de salida de la vista previa «Word», compuesto en otro proceso con el motor de exportación."""

import tempfile

from lnc.motor.typeset import TypesetOptions, build_pdf, compose
from lnc.sesion.pdf_live import render_pdf_page

_LAST = {}


def warm_word():
    """Prepara el índice de fuentes del proceso antes de la primera composición."""
    from lnc.motor.convert.fonts import find_system_font
    find_system_font("Calibri")


def _destinations(page_map):
    """Primera página de cada fila, incluyendo portadillas y párrafos que cruzan páginas."""
    pages, anchors = {}, []
    for n, page in enumerate(page_map.pages):
        anchors.append(None)
        section = page.section
        if section is None:
            continue
        if section.kind in ("cover", "contents"):
            pages.setdefault(section.kind, n)
            anchors[n] = section.kind
        if section.first_block is not None:
            if pages.setdefault(section.first_block, n) == n and anchors[n] is None:
                anchors[n] = section.first_block
        if page.picture_block_id is not None:
            pages.setdefault(page.picture_block_id, n)
            if anchors[n] is None:
                anchors[n] = page.picture_block_id
        for band in page.bands:
            for block, rect, _ in band.segment.block_boxes:
                if rect.y1 > band.y0 and rect.y0 < band.y1:
                    pages.setdefault(block, n)
                    if anchors[n] is None:
                        anchors[n] = block
    return pages, anchors


def word_page(key, snapshot, target, n, size, dark):
    """Dibuja la página solicitada sin escribir archivos de salida ni repetir la composición."""
    if _LAST.get("key") != key:
        if snapshot is None:
            raise ValueError("Falta el libro para preparar la vista PDF.")
        if "doc" in _LAST:
            _LAST["doc"].close()
        _LAST.clear()
        # Las marcas de bloque permiten localizar la fila sin alterar el aspecto del PDF.
        options = TypesetOptions.from_options(snapshot.size, removed=snapshot.removed,
                                              **{**snapshot.options, "stamp": True})
        with tempfile.TemporaryDirectory(prefix="lnepub-pdf-", ignore_cleanup_errors=True) as folder:
            document = compose(snapshot.book, snapshot.chapters, options, folder)
        doc, page_map = build_pdf(document, options)
        pages, anchors = _destinations(page_map)
        # En EPUB de origen sin marcas, los marcadores del PDF identifican los capítulos.
        by_title = {name: page - 1 for _, name, page in doc.get_toc() if page > 0}
        for block, title in snapshot.chapters:
            if title in by_title:
                pages.setdefault(block, by_title[title])
                if anchors[pages[block]] is None:
                    anchors[pages[block]] = block
        _LAST.update(key=key, doc=doc, pages=pages, anchors=anchors)
    doc, pages = _LAST["doc"], _LAST["pages"]
    if n is None:
        n = pages.get(target)
        if n is None and isinstance(target, int):
            previous = max((k for k in pages if isinstance(k, int) and k <= target), default=None)
            n = pages.get(previous)
    if n is None:
        return None, 0, len(doc)
    n = max(0, min(n, len(doc) - 1))
    rect = doc[n].rect
    zoom = min(size[0] / rect.width, size[1] / rect.height)
    return render_pdf_page(doc, n, zoom, dark), n, len(doc)


def word_preview(*args):
    """Incluye el bloque visible para navegar desde el PDF hacia las otras vistas."""
    image, n, total = word_page(*args)
    return image, n, total, _LAST["anchors"][n] if image else None
