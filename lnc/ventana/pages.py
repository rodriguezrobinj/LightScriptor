"""Páginas del original (PDF o EPUB dibujado por MuPDF): en cuál está un bloque, el recuadro de un párrafo
japonés y la página dibujada, también en modo oscuro."""
import bisect
import functools
import re

import pymupdf

from lnc.motor import convert
from lnc.qt import theme

DEVICES = {"Móvil": (300, 560), 'E-reader 6"': (420, 560), "Tablet": (560, 750)}  # página en puntos


def nth_page(doc, pages, key, nth):
    """Página de pages (seguidas) donde empieza la aparición nth (desde 0) de key (match_key), que puede cruzar a la
    siguiente; la última si hay menos, y None si no está. El texto de cada página se recuerda en doc."""
    memo = doc.__dict__.setdefault("page_keys", {})
    text, starts, at, hit = "", [], 0, None
    for page in pages:
        if page not in memo:  # sin las ligaduras del tipo de letra («ﬁ» no es «fi»)
            memo[page] = match_key(doc[page].get_text(flags=pymupdf.TEXTFLAGS_SEARCH))
        starts.append(len(text))
        text += memo[page]
        while (found := text.find(key, at)) >= 0:
            at, hit = found + len(key), pages[bisect.bisect_right(starts, found) - 1]
            if nth == 0:
                return hit
            nth -= 1
        at = max(at, len(text) - len(key) + 1)
    return hit


def text_page(doc, pages, blocks, k, opens):
    """Página de pages donde empieza el texto del bloque k (o lo que le sigue, si no tiene), o None. Por su número de
    aparición desde el bloque opens, el primero de esas páginas: «—¿Qué?» se repite en todo el capítulo."""
    before = "".join(match_key(source_plain(b)) for b in blocks[opens:k])
    own, more = (match_key("".join(source_plain(b) for b in blocks[k:k + n])) for n in (1, 8))
    for key in dict.fromkeys((more[:40], own[:24])):  # solo el suyo si se cambió el párrafo siguiente
        if key and (page := nth_page(doc, pages, key, before.count(key))) is not None:
            return page
    return None


def epub_block_page(book, doc, k):
    """Página (desde 0) del original de MuPDF donde está el bloque k de un EPUB: el bloque solo sabe la primera
    página de su archivo, y un capítulo ocupa varias. Se busca su texto (o el del párrafo siguiente, si es una
    ilustración o un separador) en las páginas de su archivo."""
    block = book.blocks[k]
    start = block.page - 1
    if doc is None or not block.src:
        return start
    end = next((b.page - 1 for b in book.blocks[k:] if b.src and b.src[0] != block.src[0]), doc.page_count)
    if block.kind == "image":  # la n.ª imagen de su archivo: la página donde se llega a ella
        nth = sum(1 for b in book.blocks[:k] if b.image and b.src and b.src[0] == block.src[0])
        seen = 0
        for i in range(start, min(end + 1, doc.page_count)):
            seen += len(doc[i].get_image_info())
            if seen > nth:
                return i
        return start
    same = [n for n, b in enumerate(book.blocks) if b.src and b.src[0] == block.src[0]]
    page = text_page(doc, range(start, min(end + 1, doc.page_count)), book.blocks[:same[-1] + 1], k, same[0])
    return start if page is None else page


def is_flow(book, doc):
    """¿El original no tiene páginas fijas (EPUB o Word)? Las reparte MuPDF, y Block.page no es la de cada bloque."""
    return bool(book.origin) or getattr(doc, "docx_pages", None) is not None


def first_page(book, doc, k):
    """Página del original (desde 0) donde empieza lo del bloque k, sin buscar su texto: la suya en un PDF, la primera
    de su archivo en un EPUB y la de su sección en un Word (Block.page solo cuenta sus saltos de página)."""
    if getattr(doc, "docx_pages", None):
        return docx_section(book, doc, k)[1]
    return book.blocks[k].page - 1


def docx_section(book, doc, k):
    """(primer bloque, primera página, la siguiente a la última) de la sección de la vista previa de un Word donde está
    el bloque k. doc.docx_pages numera los bloques del análisis (doc.docx_blocks), y al quitar párrafos o mover un
    capítulo los del libro ya no son esos: con su número, el título del siguiente enseñaba el capítulo anterior."""
    blocks, memo = book.blocks, getattr(doc, "docx_memo", None)
    if memo is None or memo[0] is not blocks:  # cada cambio hace otra lista
        memo = doc.docx_memo = (blocks, _docx_sections(blocks, doc))
    n = bisect.bisect_right(memo[1], k, key=lambda section: section[0])
    return memo[1][n - 1] if n else (0, 0, memo[1][0][1] if memo[1] else doc.page_count)


def _docx_sections(blocks, doc):
    base = getattr(doc, "docx_blocks", blocks)
    where = {id(b): n for n, b in enumerate(blocks)}
    ids, found = {id(b) for b in base}, []
    for k, page in doc.docx_pages:
        at = where.get(id(base[k]))
        if at is None:  # capítulo editado (sus bloques son copias): tras el último sin tocar, el que diga lo mismo
            j = k
            while j and id(base[j - 1]) not in where:
                j -= 1
            first = where[id(base[j - 1])] + 1 if j else 0
            last = next((n for n in range(first, len(blocks)) if id(blocks[n]) in ids), len(blocks))
            at = next((n for n in range(first, last) if blocks[n].kind == base[k].kind
                       and convert._plain(blocks[n]) == convert._plain(base[k])), first if j == k else None)
        if at is not None:  # sin ella, sus páginas quedan en la sección anterior
            found.append((page, at))
    ends = [page for page, _ in found[1:]] + [doc.page_count]
    return sorted((at, page, end) for (page, at), end in zip(found, ends))


def docx_block_page(book, doc, k):
    """Página (desde 0) de la vista previa paginada en A4 de un Word (.docx) donde está el bloque k."""
    if doc is None or doc.page_count <= 0:
        return 0
    opens, start, end = docx_section(book, doc, k) if getattr(doc, "docx_pages", None) else (0, 0, doc.page_count)
    start = max(0, min(start, doc.page_count - 1))
    end = max(start + 1, min(end, doc.page_count))
    block = book.blocks[k]
    if block.kind == "image":
        # la 2.ª de la sección, no otra vez la 1.ª; los iconos de dentro del texto también se dibujan
        before = sum(bool(b.image) + len(convert.ICON.findall(b.html)) for b in book.blocks[opens:k])
        for i in range(start, end):
            before -= len(doc[i].get_image_info())
            if before < 0:
                return i
        return start
    page = text_page(doc, range(start, end), book.blocks, k, opens)
    return start if page is None else page


@functools.lru_cache(maxsize=8)  # se busca párrafo a párrafo en las mismas páginas
def page_chars(doc, number):
    """Letras de la página (sin espacios) en orden de lectura y el recuadro de cada una."""
    chars = [(c["c"], pymupdf.Rect(c["bbox"])) for b in doc[number].get_text("rawdict")["blocks"] if b["type"] == 0
             for line in b["lines"] for span in line["spans"] for c in span["chars"] if not c["c"].isspace()]
    return "".join(c for c, _ in chars), [r for _, r in chars]


def cjk_box(doc, number, text):
    """Recuadro de un párrafo japonés en la página, letra a letra desde su principio (el furigana va en línea,
    como en _plain); hasta el final de la página si sigue en la siguiente. None si no empieza en ella o si es
    corto y se repite («「──っ！」»)."""
    flat, boxes = page_chars(doc, number)
    at = flat.find(text[:12])
    if at < 0 or (len(text) <= 6 and flat.count(text) > 1):
        return None
    box = pymupdf.Rect(boxes[at])
    for r in boxes[at + 1:at + len(text)]:
        box |= r
    return box


def source_plain(block):
    """Texto del bloque como está en el original: el que se leyó de un EPUB (traducido o corregido, el original
    sigue con el de antes); en un PDF, el de ahora."""
    return convert._unhtml(block.orig) if block.orig else convert._plain(block)


def match_key(text):
    """Texto para buscar un párrafo en una página dibujada: solo letras y cifras, en minúsculas (sin espacios,
    rayas ni comillas, que la tipografía cambia)."""
    return re.sub(r"\W+", "", text.translate(convert.PREVIEW_TABLE)).lower()


def page_pixmap(page, matrix, dark=False, clip=None):
    """Pixmap de una página (o de su parte clip); dark: como el modo oscuro de los lectores, invierte el papel y el
    texto, no las ilustraciones."""
    pix = page.get_pixmap(matrix=matrix, clip=clip)
    if dark:
        art = pymupdf.Pixmap(pix, 0)  # copia, sin alfa como pix (copy exige el mismo)
        pix.invert_irect()
        if pix.colorspace and pix.colorspace.n in (1, 3):  # el papel del gris de la hoja, la letra la del tema
            pix.tint_with(int(theme.DARK["sheet"][1:], 16), int(theme.DARK["ink"][1:], 16))
        for info in page.get_image_info():
            box = (pymupdf.Rect(info["bbox"]) * matrix).irect & pix.irect
            if not box.is_empty:
                pix.copy(art, box)
    return pix
