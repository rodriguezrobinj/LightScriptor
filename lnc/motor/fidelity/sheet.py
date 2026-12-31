"""Lo que se lee de cada página de un PDF: sus palabras con su letra, sus medidas, sus imágenes y sus encabezados."""
import re
from collections import Counter
from dataclasses import dataclass, field
from statistics import median

import pymupdf
from PIL import Image, ImageOps

from lnc.motor.compare import tokens

from . import ink

BLANK = 0.0004       # fracción de tinta por debajo de la cual una hoja está vacía
EDGE = 0.12          # franja de arriba y de abajo donde se buscan encabezados y folios
PHOTO = 0.8          # parte de la hoja que ocupa la foto de una página escaneada
_CUT = re.compile(r"\w[-\u00ad\u2010]$")
_VARIANT = re.compile(r"[\s_-]*(regular|roman|normal|book|medium|bold|semi|demi|italic|oblique|light|black|heavy|"
                      r"mt|ps|std|pro|it|bd)$", re.I)


@dataclass
class Sheet:
    """Una página. words y styles van a la par: styles[i] es (familia, cuerpo, negrita, cursiva) de words[i]."""
    size: tuple
    rotation: int
    words: list
    styles: list
    header: tuple = ()
    footer: tuple = ()
    dropped: int = 0
    fonts: tuple = ()
    images: list = field(default_factory=list)   # [Picture]
    margins: tuple = ()       # izquierda, arriba, derecha y abajo, en puntos, sin contar encabezados ni pies
    lines: int = 0
    body: float = 0.0         # cuerpo de letra del texto
    leading: float = 0.0      # de línea a línea
    capital: bool = False
    blank: bool = False
    thumb: Image.Image | None = None

    @property
    def photo(self):
        """¿Una página que es solo una foto? Un escaneo, o una lámina a toda página."""
        area = self.size[0] * self.size[1]
        return not self.words and any((p.box[2] - p.box[0]) * (p.box[3] - p.box[1]) >= PHOTO * area for p in self.images)


@dataclass
class Picture:
    digest: str
    box: tuple
    pixels: tuple


def _family(name):
    """La familia de un nombre de fuente: «ABCDEF+TimesNewRomanPS-BoldMT» y «Times New Roman» son la misma."""
    name = re.split("[-,]", name.split("+")[-1])[0].replace(" ", "")
    while (short := _VARIANT.sub("", name)) != name and len(short) > 2:
        name = short
    return name.casefold()


def read_lines(page):
    """[(trozos, y central como fracción de la hoja, caja, línea base, bloque)] en el orden de lectura del PDF. Un trozo es
    (texto, estilo, fuente)."""
    height = max(page.rect.height, 1)
    out = []
    for n, block in enumerate(page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]):
        for row in block.get("lines", ()):
            spans = [(s["text"], (_family(s["font"]), round(s["size"], 1),
                                  bool(s["flags"] & 16) or "bold" in s["font"].lower(), bool(s["flags"] & 2)),
                      s["font"].split("+")[-1]) for s in row["spans"]]
            if any(t.strip() for t, _, _ in spans):
                box = pymupdf.Rect(row["bbox"]) * page.rotation_matrix
                base = (pymupdf.Point(row["spans"][0]["origin"]) * page.rotation_matrix).y
                out.append((spans, (box.y0 + box.y1) / 2 / height, box, base, n))
    return out


def _said(line):
    return "".join(t for t, _, _ in line[0]).strip()


def edge_key(text):
    return re.sub(r"\d+", "#", " ".join(text.split()).casefold())


def running(pages):
    """Encabezados, pies y folios: líneas del borde que se repiten, sin contar sus números. El resultado los pone o los
    quita a propósito, así que no son texto del libro."""
    count = Counter()
    for lines in pages:
        count.update({edge_key(_said(line)) for line in lines if not EDGE <= line[1] <= 1 - EDGE})
    least = max(3, len(pages) // 5)
    return {k for k, n in count.items() if n >= least}


def _words(lines):
    """(palabras, su estilo), con las partidas a final de línea otra vez enteras."""
    text, styles = "", []
    for line in lines:
        said = _said(line)
        if _CUT.search(text) and said[:1].islower():
            text, styles = text[:-1], styles[:-1]
        elif text:
            text += "\n"
            styles.append(None)
        whole = "".join(t for t, _, _ in line[0])
        marks = [style for t, style, _ in line[0] for _ in t]
        start = len(whole) - len(whole.lstrip())
        text += said
        styles += marks[start:start + len(said)]
    words, kept = [], []
    for chunk in re.finditer(r"\S+", text):
        # la letra más repetida: una capitular no cambia el estilo de su palabra
        style = Counter(styles[chunk.start():chunk.end()]).most_common(1)[0][0]
        for word in tokens(chunk[0]):
            words.append(word)
            kept.append(style)
    return words, kept


def _measures(sheet, lines, rect):
    """Márgenes, cuerpo, interlineado y capitular, de las líneas que son del libro."""
    size = Counter()
    for spans, *_ in lines:
        for text, style, _ in spans:
            size[style[1]] += len(text.strip())
    sheet.body = size.most_common(1)[0][0]
    boxes = [box for _, _, box, _, _ in lines]
    sheet.margins = tuple(round(v, 1) for v in (min(b.x0 for b in boxes), min(b.y0 for b in boxes),
                          rect.width - max(b.x1 for b in boxes), rect.height - max(b.y1 for b in boxes)))
    plain = [(base, box) for spans, _, box, base, _ in lines if any(abs(s[1] - sheet.body) < 0.2 for _, s, _ in spans)]
    sheet.lines = len(plain)
    steps = [b[0] - a[0] for a, b in zip(plain, plain[1:])]
    steps = [s for s in steps if 0.8 * sheet.body < s < 2.5 * sheet.body]
    if len(steps) >= 3:
        sheet.leading = round(median(steps), 2)
    sheet.capital = any(style[1] >= 1.8 * sheet.body and 0 < len(text.strip(" «“\"—-¡¿")) <= 2
                        and text.strip(" «“\"—-¡¿").isalpha() for spans, *_ in lines for text, style, _ in spans[:1])


def measure(page, lines, repeated):
    """Sheet de una página. lines: read_lines(page); repeated: running(...) de su libro."""
    edge = [line for line in lines if not EDGE <= line[1] <= 1 - EDGE and edge_key(_said(line)) in repeated]
    kept = [line for line in lines if line not in edge]
    rect = page.rect
    words, styles = _words(kept)
    sheet = Sheet((round(rect.width, 1), round(rect.height, 1)), page.rotation, words, styles,
                  tuple(edge_key(_said(e)) for e in edge if e[1] < EDGE), tuple(edge_key(_said(e)) for e in edge if e[1] > 0.5),
                  len(edge), tuple(sorted({font for spans, *_ in lines for text, _, font in spans if text.strip()})))
    for info in page.get_image_info(hashes=True):
        box = pymupdf.Rect(info["bbox"]) * page.rotation_matrix & rect
        if box.width > 1 and box.height > 1:
            sheet.images.append(Picture(info["digest"].hex(), tuple(round(v, 1) for v in box), (info["width"], info["height"])))
    if kept:
        _measures(sheet, kept, rect)
    elif not sheet.images:
        sheet.blank = ink.darkness(ink.raster(page, gray=True)) < BLANK
    if not words:
        thumbnail(sheet, page)
    return sheet


def thumbnail(sheet, page):
    """La página reducida a 24 × 24: con ella se emparejan las que no tienen texto."""
    if sheet.thumb is None:
        small = ink.raster(page, gray=True).resize((24, 24), Image.Resampling.BOX)
        sheet.thumb = ImageOps.autocontrast(small).convert("RGB")
    return sheet.thumb
