"""Páginas del original (PDF o EPUB dibujado por MuPDF): en cuál está un bloque, el recuadro de un párrafo
japonés y la página dibujada, también en modo oscuro."""
import bisect
import functools
import itertools
import re

import pymupdf

from lnc.motor import convert
from lnc.qt import theme

DEVICES = {"Móvil": (300, 560), 'E-reader 6"': (420, 560), "Tablet": (560, 750)}  # página en puntos


class Section:
    """Una parte del original que reparte MuPDF (el archivo de un EPUB, la sección de un Word): en qué página está cada
    uno de sus textos, por las veces que ya salió antes («—¿Qué?» se repite en todo el capítulo). Las páginas (load da
    cada una) se leen según hacen falta."""

    def __init__(self, load, pages, texts):
        keys = [match_key(text) for text in texts]
        self.text, self.at = "".join(keys), [0, *itertools.accumulate(map(len, keys))]
        self.load, self.pending = load, list(pages)[::-1]
        self.drawn, self.starts, self.pages = "", [], []

    def find(self, key, nth):
        """Página donde empieza la aparición nth (desde 0, también las que se pisan) de key (match_key), que puede
        cruzar a la siguiente; la última si hay menos, y None si no está."""
        at, hit = 0, None
        while True:
            found = self.drawn.find(key, at)
            if found >= 0:
                at, hit = found + 1, self.pages[bisect.bisect_right(self.starts, found) - 1]
                if not nth:
                    return hit
                nth -= 1
            elif self.pending:
                at = max(at, len(self.drawn) - len(key) + 1)
                self.pages.append(self.pending.pop())
                self.starts.append(len(self.drawn))  # sin las ligaduras de la letra («ﬁ» no es «fi»)
                self.drawn += match_key(self.load(self.pages[-1]).get_text(flags=pymupdf.TEXTFLAGS_SEARCH))
            else:
                return hit

    def page(self, n, key=""):
        """Página donde empieza el texto n (o lo que le sigue, si no tiene letras) o, en él, key; None si no está. Las
        veces que sale antes se cuentan también entre dos textos («…a Lu. Nadia…»), como en las páginas."""
        start = self.at[n]
        if key:
            start = self.text.find(key, start)
        tries = (key,) if key else (self.text[start:start + 40], self.text[start:min(start + 24, self.at[n + 1])])
        for key in filter(None, dict.fromkeys(tries if start >= 0 else ())):
            nth, at = 0, self.text.find(key)
            while at < start:
                nth, at = nth + 1, self.text.find(key, at + 1)
            if (page := self.find(key, nth)) is not None:
                return page
        return None


def number_source(doc, blocks):
    """Numera los bloques del análisis, que son los del original doc: un libro editado ya no tiene los mismos."""
    doc.source_blocks = blocks
    for n, block in enumerate(blocks):
        block.at = n


def source_index(book, doc, k):
    """(bloques del análisis, el número en ellos del bloque k del libro): uno nuevo está donde el de antes."""
    blocks = getattr(doc, "source_blocks", None)
    if blocks is None:
        return book.blocks, k
    return blocks, next((at for j in range(k, -1, -1) if (at := book.blocks[j].at) >= 0), 0)


def _text_page(doc, blocks, n, opens, closes, pages):
    """Página del bloque n del análisis, que está en la parte opens..closes-1 y en alguna de pages, o None."""
    memo = getattr(doc, "sections", None)
    if memo is None or memo[0] is not blocks:
        memo = doc.sections = (blocks, {})
    if opens not in memo[1]:
        memo[1][opens] = Section(doc.load_page, pages, [source_plain(b) for b in blocks[opens:closes]])
    return memo[1][opens].page(n - opens)


def epub_block_page(book, doc, k):
    """Página (desde 0) del original de MuPDF donde está el bloque k de un EPUB: el bloque solo sabe la primera
    página de su archivo, y un capítulo ocupa varias. Se busca su texto (o el del párrafo siguiente, si es una
    ilustración o un separador) en las páginas de su archivo."""
    blocks, n = source_index(book, doc, k)
    block = blocks[n]
    start = block.page - 1
    if doc is None or not block.src:
        return start
    opens, closes = n, n + 1
    while opens and blocks[opens - 1].src[:1] in ((), block.src[:1]):
        opens -= 1
    while closes < len(blocks) and blocks[closes].src[:1] in ((), block.src[:1]):
        closes += 1
    end = blocks[closes].page - 1 if closes < len(blocks) else doc.page_count
    pages = range(start, min(end + 1, doc.page_count))
    if block.kind == "image":  # la n.ª imagen de su archivo: la página donde se llega a ella
        left = sum(1 for b in blocks[opens:n] if b.image)
        for i in pages:
            left -= len(doc[i].get_image_info())
            if left < 0:
                return i
        return start
    page = _text_page(doc, blocks, n, opens, closes, pages)
    return start if page is None else page


def is_flow(book, doc):
    """¿El original no tiene páginas fijas (EPUB o Word)? Las reparte MuPDF, y Block.page no es la de cada bloque."""
    return bool(book.origin) or getattr(doc, "docx_pages", None) is not None


def first_page(book, doc, k):
    """Página del original (desde 0) donde empieza lo del bloque k, sin buscar su texto: la suya en un PDF, la primera
    de su archivo en un EPUB y la de su sección en un Word (Block.page solo cuenta sus saltos de página)."""
    if getattr(doc, "docx_pages", None):
        return _docx_section(doc, source_index(book, doc, k)[1])[1]
    return book.blocks[k].page - 1


def _docx_section(doc, n):
    """(primer bloque del análisis, primera página, primer bloque y página de la siguiente o None) de la sección de la
    vista previa de un Word donde está el bloque n."""
    pages = doc.docx_pages
    i = bisect.bisect_right(pages, n, key=lambda section: section[0])
    return *(pages[i - 1] if i else (0, 0)), *(pages[i] if i < len(pages) else (None, doc.page_count))


def docx_block_page(book, doc, k):
    """Página (desde 0) de la vista previa paginada en A4 de un Word (.docx) donde está el bloque k."""
    if doc is None or doc.page_count <= 0:
        return 0
    blocks, n = source_index(book, doc, k)
    opens, start, closes, end = _docx_section(doc, n)
    start = max(0, min(start, doc.page_count - 1))
    pages = range(start, max(start + 1, min(end, doc.page_count)))
    if blocks[n].kind == "image":
        # la 2.ª de la sección, no otra vez la 1.ª; los iconos de dentro del texto también se dibujan
        left = sum(bool(b.image) + len(convert.ICON.findall(b.html)) for b in blocks[opens:n])
        for i in pages:
            left -= len(doc[i].get_image_info())
            if left < 0:
                return i
        return start
    page = _text_page(doc, blocks, n, opens, closes, pages)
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
