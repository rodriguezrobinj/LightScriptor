"""La letra del equipo más parecida a otra que no se puede usar: no está, no deja incrustarse o es un dibujo. Compara la
tinta del modelo con la misma letra, o el mismo título, escritos en cada una."""
from collections import Counter
from functools import lru_cache
from math import exp, log
from statistics import median

import pymupdf
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageStat

EM = 64         # tamaño al que se escriben las pruebas
LETTERS = 16    # letras distintas que se comparan
FINALISTS = 60  # las que se comparan punto por punto, de las que tienen anchos parecidos
HEAVY = 8_000_000  # las letras chinas y japonesas, de decenas de megas, no se prueban
# Windows trae calcos de estas con otro nombre, para otras escrituras (Mongolian Baiti lleva la Times): en un dibujo borroso ganan
# por una milésima
USUAL = {"arial", "times new roman", "calibri", "cambria", "georgia", "garamond", "verdana", "tahoma", "trebuchet ms", "segoe ui",
         "book antiqua", "palatino linotype", "century schoolbook", "bookman old style", "century gothic", "comic sans ms",
         "courier new", "constantia", "candara", "corbel", "gill sans mt", "literata"}
LOW = set("acemnorsuvwxz")  # las que miden justo la altura de la x


def _ink(im):
    """La tinta de una imagen gris, en blanco sobre negro, o None."""
    paper = max(im.getcolors(256), key=lambda c: c[0])[1]
    ink = ImageChops.difference(im, Image.new("L", im.size, paper))
    peak = ink.getextrema()[1]
    return ink.point(lambda v: min(255, round(v * 255 / peak))) if peak >= 60 else None


def _crop(page, rect, scale):
    pix = page.get_pixmap(clip=rect, matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY, alpha=False)
    return _ink(Image.frombytes("L", (pix.width, pix.height), pix.samples)) if pix.width > 2 and pix.height > 2 else None


def _height(im):
    box = im.point(lambda v: 255 * (v > 90)).getbbox()
    return box[3] - box[1] if box else 0


@lru_cache(maxsize=1)
def _candidates():
    """[(familia, negrita, cursiva, letra abierta)] de las letras del equipo, sin repetir archivos."""
    from lnc.motor.convert.fonts import _system_font_index
    out, seen = [], set()
    for family, faces in sorted(_system_font_index().items()):
        for path, index, weight, italic in faces:
            if (path, index) in seen or path.stat().st_size > HEAVY:
                continue
            seen.add((path, index))
            try:
                out.append((family, weight >= 600, bool(italic), ImageFont.truetype(str(path), EM, index)))
            except OSError:
                continue
    return out


def _alike(a, b):
    """Tinta en común de dos imágenes del mismo tamaño, 0..1."""
    a, b = (im.filter(ImageFilter.GaussianBlur(1.5)) for im in (a, b))
    whole = ImageStat.Stat(a).sum[0] + ImageStat.Stat(b).sum[0]
    return 1 - ImageStat.Stat(ImageChops.difference(a, b)).sum[0] / whole if whole else 0


def _usable(marks):
    """La mejor que puede ir dentro del PDF: (familia, negrita, cursiva, por cuánto se multiplica el tamaño)."""
    from lnc.motor.typeset.reference import _face
    for _, family, bold, italic, scale in sorted(marks, key=lambda m: -m[0])[:15]:
        if _face(family, bold, italic)[1]:
            return " ".join(w.upper() if len(w) == 2 else w.capitalize() for w in family.split()), bold, italic, round(scale, 3)
    return None


def like_letters(doc, lines, body=False):
    """La más parecida a la letra de unas líneas. body: es la del texto corrido, que necesita su cara normal."""
    face = Counter(c[:2] for ln in lines for c in ln.chars).most_common(1)[0][0]
    usual = Counter(c[2] for ln in lines for c in ln.chars if c[:2] == face and c[2].isalpha())
    wanted, model = {c for c, _ in usual.most_common(LETTERS)}, {}
    size = face[1]
    for ln in lines:
        for (font, points, char, x), after in zip(ln.chars, ln.chars[1:]):
            if char in wanted and char not in model and (font, points) == face == after[:2]:
                rect = pymupdf.Rect(x, ln.y - .95 * size, after[3], ln.y + .35 * size)
                if im := _crop(doc[ln.page], rect, EM / size):
                    model[char] = im, (after[3] - x) / size
    low = [_height(im) for char, (im, _) in model.items() if char in LOW]
    if len(model) < 5 or not low:
        return None
    rows = []
    for family, bold, italic, font in _candidates():
        if body and (bold or italic):
            continue
        heights = [box[3] - box[1] for char in model if char in LOW and (box := font.getbbox(char))]
        if heights and median(heights) > 0:
            scale = median(low) / median(heights)
            wide = sum(abs(font.getlength(char) / EM * scale - w) for char, (_, w) in model.items()) / len(model)
            rows.append((wide, scale, family, bold, italic, font))
    marks = []
    for wide, scale, family, bold, italic, font in sorted(rows, key=lambda r: r[0])[:FINALISTS]:
        sized, total = font.font_variant(size=EM * scale), 0
        for char, (im, _) in model.items():
            canvas = (max(im.width, round(sized.getlength(char))) + 8, im.height + 8)
            a, b = Image.new("L", canvas), Image.new("L", canvas)
            a.paste(im, (4, 4))
            ImageDraw.Draw(b).text((4, 4 + .95 * EM), char, fill=255, font=sized, anchor="ls")
            total += _alike(a, b)
        marks.append((total / len(model) - wide, family, bold, italic, scale))
    return _usable(marks)


def like_drawing(doc, drawings, size, body=False, main=""):
    """La más parecida a unos títulos que son dibujos. drawings: [(página, rectángulo, lo que dicen)], de una línea. main: la
    del texto, que gana los empates: una cabecera suele llevar la misma."""
    model = []
    for page, rect, text in drawings:
        im = _crop(doc[page], rect, 2 * EM / rect.height)
        box = im and im.point(lambda v: 255 * (v > 90)).getbbox()
        if box:
            model.append((text, im.crop(box), (box[3] - box[1]) * rect.height / (2 * EM)))
    if not model:
        return None
    rows = []
    for family, bold, italic, font in _candidates():
        if body and (bold or italic):
            continue
        written = []
        for text, im, _ in model:
            box = font.getbbox(text)
            if box[2] > box[0] and box[3] > box[1]:
                new = Image.new("L", (box[2] - box[0], box[3] - box[1]))
                ImageDraw.Draw(new).text((-box[0], -box[1]), text, fill=255, font=font)
                written.append(new)
        if len(written) == len(model):
            shape = sum(abs(log(w.width / w.height * im.height / im.width)) for w, (_, im, _) in zip(written, model)) / len(model)
            rows.append((shape, family, bold, italic, written))
    small = [im.resize((max(8, 48 * im.width // im.height), 48)) for _, im, _ in model]

    def alike(row, count):
        """Lo que se parecen las primeras muestras, con lo que la letra es más ancha o estrecha en contra."""
        return sum(_alike(new.resize(im.size), im) for new, im in zip(row[4], small[:count])) / min(count, len(small)) * exp(-row[0])
    # borrosa, la anchura engaña hasta un 12 %: primero todas las posibles con tres muestras, y las mejores con todas
    rows.sort(key=lambda r: r[0])
    rows = sorted((r for n, r in enumerate(rows) if n < FINALISTS or r[0] < .12), key=lambda r: -alike(r, 3))
    marks = []
    for row in rows[:FINALISTS // 2]:
        shape, family, bold, italic, written = row
        scale = median(high / (new.height * size / EM) for new, (_, _, high) in zip(written, model))
        marks.append((alike(row, len(small)) + .03 * ((family in USUAL) + (family == main)), family, bold, italic, scale))
    return _usable(marks)
