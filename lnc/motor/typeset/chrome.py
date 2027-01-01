"""Lo que rodea al texto: cabeceras corrientes, números de página, filetes, puntos guía e ilustraciones a página
completa; y que las versalitas se copien y se busquen en el PDF."""

import collections
import io
import logging
import re

import pymupdf
from PIL import Image

from lnc.motor.convert.images import is_strip

from .composer import ILLUSTRATION_SHARE
from .layout import lay_out

mupdf = pymupdf.mupdf
PAGE_GRAY = (0.45, 0.45, 0.45)
FOLIO_SCALE = 0.75   # letra del número de página y de la cabecera, respecto de la del texto
HEADER_SCALE = 0.78


class Painter:
    """Textos sueltos con la letra del libro, maquetados una vez y pintados donde haga falta: la misma fuente que el
    texto, sin incrustar otra, y con la de reserva de MuPDF para el japonés."""

    def __init__(self, archive, em):
        self.archive, self.em, self.cache = archive, em, {}

    def text(self, text, css, size, color="#737373", italic=False, more=""):
        """(segmento, línea) de un texto de una sola línea, o (None, None) si no hay nada que pintar."""
        key = text, css, round(size, 2), color, italic, more
        if key not in self.cache:
            escaped = text.replace("&", "&amp;").replace("<", "&lt;")
            style = (f"margin: 0; text-indent: 0; text-align: left; white-space: nowrap; line-height: 1.2; "
                     f"font-size: {size:.2f}pt; color: {color}; font-style: {'italic' if italic else 'normal'}{more}")
            segment = lay_out(f'<html><body><div style="{style}">{escaped}</div></body></html>', css, self.archive,
                              5000, self.em, 5000)[0]
            self.cache[key] = (segment, segment.lines[0]) if segment.lines else (None, None)
        return self.cache[key]

    def write(self, device, text, css, size, x, base, align="left", **look):
        """Escribe text con su base en la altura base; x es su borde izquierdo, su centro o su borde derecho."""
        segment, line = self.text(text, css, size, **look)
        if segment is None:
            return 0
        width = line.x1 - line.x0
        x -= {"left": 0, "center": width / 2, "right": width}[align]
        segment.draw(device, x - line.x0, base - (line.base - line.y0), line.y0, line.y1, above=size, below=size)
        return width

    def rule(self, device, x0, x1, y):
        """Filete fino de x0 a x1. También es HTML: PyMuPDF no deja pintar un trazo con color en el dispositivo."""
        key = "filete", round(x1 - x0, 1)
        if key not in self.cache:
            self.cache[key] = lay_out('<html><body style="margin: 0"><div style="border-top: 0.5pt solid #999999"></div>'
                                      "</body></html>", "", self.archive, x1 - x0, self.em, 100)[0]
        self.cache[key].draw(device, x0, y, 0, 1, text=False)

    def fitted(self, text, css, size, width, **look):
        """text, o su principio con «…» si no cabe en width."""
        while text and (line := self.text(text, css, size, **look)[1]) and line.x1 - line.x0 > width:
            keep = min(len(text) - 2, int(len(text) * width / (line.x1 - line.x0)))
            text = text[:max(keep, 0)].rstrip(" …,.:;—-") + "…" if keep > 0 else ""
        return text


def header(painter, device, spec, box, em, folio, css, words):
    """Cabecera corriente de la página folio: la plantilla de par o impar, centrada sobre el texto."""
    template = spec.odd_template if folio % 2 else spec.even_template
    text = " ".join(template.format(**words).split())
    size, base = HEADER_SCALE * em, box.y0 - 1.6 * em
    room = box.width - (5 * em if spec.folio_position == "top-outer" else 0)
    text = painter.fitted(text, css, size, room, italic=True)
    if text:
        painter.write(device, text, css, size, (box.x0 + box.x1) / 2, base, "center", italic=True)
        if spec.rule:
            painter.rule(device, box.x0, box.x1, base + 0.5 * em)


def folio_place(spec, box, em, height, folio):
    """(x, base, alineación) del número de la página folio."""
    # Abajo, en la mitad del margen: a 17 pt del borde quedaba pegado al texto y a los recuadros
    base = box.y0 - 1.6 * em if spec.folio_position == "top-outer" else height - (height - box.y1) / 2 + 0.5 * em
    if spec.folio_position == "bottom-center":
        return (box.x0 + box.x1) / 2, base, "center"
    return (box.x1, base, "right") if folio % 2 else (box.x0, base, "left")


def leaders(painter, device, css, size, start, end, base, **look):
    """Puntos guía de start a end, en una rejilla que parte de end: alineados entre las líneas del índice. look: el de un
    modelo, que los lleva juntos."""
    gap = (0.5 if look else 0.55) * size
    x = end - gap
    while x > start + 0.4 * size:
        painter.write(device, ".", css, size, x, base, **look)
        x -= gap


def picture_size(data):
    """(ancho, alto) en píxeles de una imagen, o None si no se puede leer."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            return image.size
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def picture_height(data, sheet, same=False):
    """El alto de la hoja de una ilustración para picture_page: el de las demás si tienen que ser iguales (same) o si es un
    rótulo estrecho, que a lo ancho pediría varios metros; None, el que pida ella."""
    return sheet.height if same or is_strip(picture_size(data) or (1, 1), sheet.width) else None


def picture_page(pdf, number, data, width, height=None, bleed=0):
    """Página nueva en la posición number (desde 0) con la imagen llenándola: el ancho del libro y el alto que pida
    la imagen; con el alto del libro, una ilustración doble quedaba pequeña entre márgenes blancos (Witch 1). Con
    height (un libro para imprimir: todas las hojas iguales), entera y centrada en su hoja. False si no se lee."""
    size = picture_size(data)
    if not size:
        return False
    page = pdf.new_page(number, width=width, height=height or width * size[1] / size[0])
    # El JPEG tal cual, sin volver a comprimir; el PNG, con su transparencia
    page.insert_image(page.rect + (-bleed, -bleed, bleed, bleed) if bleed else page.rect, stream=data,
                      overlay=True, keep_proportion=True)
    return True


def add_bleed(pdf, bleed):
    """Hoja con sangre: la página crece bleed puntos por lado y su tamaño final queda en TrimBox."""
    for page in pdf:
        trim = page.mediabox
        page.set_mediabox(trim + (-bleed, -bleed, bleed, bleed))
        for name in ("TrimBox", "ArtBox"):
            pdf.xref_set_key(page.xref, name, f"[{trim.x0:g} {trim.y0:g} {trim.x1:g} {trim.y1:g}]")


def full_page_images(pdf):
    """Pone cada ilustración de un PDF ya maquetado en una página entera: antes del texto con el que compartía página
    si estaba encima, después si estaba debajo. Los adornos no se tocan. Cambia pdf en su sitio: copiar página a
    página duplicaba las fuentes (Re Zero 1: de 4 a 20 MB). Devuelve [página nueva de cada página vieja]. El motor no
    la usa (compose separa las ilustraciones antes de maquetar); queda para PDF de fuera."""
    plans = []  # por página: (imágenes antes, se queda la página con su texto, imágenes después, cajas a quitar)
    for page in pdf:
        area, big = page.rect.width * page.rect.height, []
        for image in page.get_images(full=True):
            try:
                box = page.get_image_bbox(image)
            except ValueError:
                continue
            if box.width * box.height > ILLUSTRATION_SHARE * area:
                big.append((image[0], box))
        text = [pymupdf.Rect(b[:4]) for b in page.get_text("blocks") if b[6] == 0 and b[4].strip()]
        if not big or not text:
            plans.append(([xref for xref, _ in big], not big, [], []))
        else:
            top = min(r.y0 for r in text)
            before = [xref for xref, box in big if box.y1 <= top + 1]
            plans.append((before, True, [xref for xref, _ in big if xref not in before], [box for _, box in big]))
    # El ancho de casi todas: una de maquetación fija (la portada de un EPUB japonés) mide 1125×1600
    width = collections.Counter(page.rect.width for page in pdf).most_common(1)[0][0] if len(pdf) else 0
    moved, count = [], 0
    for before, keep, after, _ in plans:
        moved.append(count)
        count += len(before) + keep + len(after)
    for n in range(len(plans) - 1, -1, -1):  # desde el final: las páginas de antes no se mueven
        before, keep, after, boxes = plans[n]
        for xref in reversed(after):
            image_page(pdf, xref, n + 1, width)
        if boxes:
            page = pdf[n]
            for box in boxes:  # quitar la imagen solo de esta página: delete_image cambia el objeto compartido
                page.add_redact_annot(box)
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                                  text=pymupdf.PDF_REDACT_TEXT_NONE)
        for xref in reversed(before):
            image_page(pdf, xref, n, width)
        if not keep:
            pdf.delete_page(n + len(before))
    return moved


def image_page(pdf, xref, number, width):
    """picture_page con una imagen que ya está en el PDF."""
    info = pdf.extract_image(xref)
    data = info["image"]
    if info.get("smask"):  # con transparencia: la máscara va aparte en el PDF
        data = pymupdf.Pixmap(pymupdf.Pixmap(pdf, xref), pymupdf.Pixmap(pdf, info["smask"])).tobytes("png")
    picture_page(pdf, number, data, width)


def _small_cap_letters(data):
    """{glifo de versalita: su letra} de una fuente. MuPDF las saca de la función «smcp» de OpenType o, en su
    Charis SIL (CFF a secas), por el nombre del glifo: «a.sc»."""
    from fontTools import agl
    from fontTools.cffLib import CFFFontSet
    from fontTools.ttLib import TTFont, TTLibError
    if data[:1] == b"\x01":
        fonts = CFFFontSet()
        fonts.decompile(io.BytesIO(data), None)
        return {n: letter for n, name in enumerate(fonts[0].getGlyphOrder())
                if name.endswith(".sc") and (letter := agl.toUnicode(name[:-3]))}
    try:
        with TTFont(io.BytesIO(data), lazy=True) as font:
            cmap = font.getBestCmap() or {}
            # Times New Roman y Arial comparten glifo para el espacio y el espacio duro.
            # MuPDF escoge U+00A0 para ambos y al copiar no quedan espacios normales.
            out = {}
            if cmap.get(32) and cmap[32] == cmap.get(160):
                out[font.getGlyphID(cmap[32])] = " "
            table = font["GSUB"].table if "GSUB" in font else None
            if not table or not table.FeatureList:
                return out
            letters = {}
            for code, name in cmap.items():
                letters.setdefault(name, chr(code))
            # Si smcp y c2sc comparten el glifo, la versalita del texto procede de la minúscula.
            wanted = (n for tag in ("smcp", "c2sc") for r in table.FeatureList.FeatureRecord
                      if r.FeatureTag == tag for n in r.Feature.LookupListIndex)
            for n in dict.fromkeys(wanted):
                for sub in table.LookupList.Lookup[n].SubTable:
                    sub = getattr(sub, "ExtSubTable", sub)
                    for name, small in getattr(sub, "mapping", {}).items():
                        if isinstance(small, str) and name in letters and small != name:
                            out.setdefault(font.getGlyphID(small), letters[name])
            return out
    except (TTLibError, AssertionError, KeyError, ValueError):
        return {}


def restore_small_caps(pdf):
    """Making Magic: «Chapter 3» en versalitas se copiaba y se buscaba como «CƒĵǙǵŧǡ 3», y al reabrir el PDF el
    capítulo perdía su número: MuPDF no sabe de qué letra es cada versalita. Se corrige en el ToUnicode de cada
    fuente, que dice a qué letra corresponde cada glifo."""
    for xref in range(1, pdf.xref_length()):
        if pdf.xref_get_key(xref, "Subtype") != ("name", "/Type0"):
            continue
        kind, value = pdf.xref_get_key(xref, "ToUnicode")
        letters = _small_cap_letters(pdf.extract_font(xref)[3]) if kind == "xref" else {}
        if not letters:
            continue
        stream = int(value.split()[0])
        cmap = pdf.xref_stream(stream).decode("latin-1")
        codes = {}
        for block in re.findall(r"beginbfrange(.*?)endbfrange", cmap, re.S):
            for low, high, to in re.findall(r"<(\w+)>\s*<(\w+)>\s*<(\w+)>", block):
                for n in range(int(high, 16) - int(low, 16) + 1):
                    codes[int(low, 16) + n] = to[:-4] + f"{int(to[-4:], 16) + n:04x}"
        for block in re.findall(r"beginbfchar(.*?)endbfchar", cmap, re.S):
            codes.update((int(a, 16), to) for a, to in re.findall(r"<(\w+)>\s*<(\w+)>", block))
        codes.update((glyph, letter.encode("utf-16-be").hex()) for glyph, letter in letters.items())
        rows = [f"<{glyph:04x}> <{to}>" for glyph, to in sorted(codes.items())]
        body = "\n".join(f"{len(rows[n:n + 100])} beginbfchar\n" + "\n".join(rows[n:n + 100]) + "\nendbfchar"
                         for n in range(0, len(rows), 100))
        head, tail = cmap[:cmap.index("endcodespacerange") + 17], cmap[cmap.index("endcmap"):]
        pdf.update_stream(stream, f"{head}\n{body}\n{tail}".encode("latin-1"))


def trim_fonts(pdf):
    """Cada fuente, solo con las letras que usa el libro: las de reserva de MuPDF (japonés, símbolos) pesan 3 MB y las
    del equipo van enteras. No cambia lo que se ve ni lo que se copia. Después de restore_small_caps, que las lee."""
    try:
        pdf.subset_fonts()
    except Exception as e:  # una fuente rara: enteras, como estaban
        logging.getLogger("typeset").info("Fuentes del PDF sin reducir: %s", e)
