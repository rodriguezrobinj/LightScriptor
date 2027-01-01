"""El texto dibujado en una ilustración: encontrarlo, taparlo con el fondo y escribir encima otro. Todo son capas sobre la imagen original:
la receta guarda las zonas y sus ajustes, y el resultado se vuelve a hacer entero desde ella."""
import collections
import functools
import io

import pymupdf
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageStat

from lnc import ROOT

from . import raster

FONTS = {"Bitter": "bitter-700-normal", "Bitter fina": "bitter-400-normal", "Bitter cursiva": "bitter-700-italic", "Liberation": "liberation-700-normal",
         "Liberation fina": "liberation-400-normal", "Literata": "literata-400-normal", "Literata cursiva": "literata-400-italic", "Eagle Lake": "eaglelake"}
FLAT, SMOOTH, KEEP = "liso", "degradado", "sin tapar"
FILLS = (FLAT, SMOOTH, KEEP)
ALIGNS = ("izquierda", "centro", "derecha")
# De fábrica. size 0: la mayor que quepa. ink: cuánto se aparta del fondo lo que se tapa; grow: píxeles que se ensancha la máscara;
# strokes: [[x, y, radio, 1 tapa o 0 deja]] a mano. Las medidas de la zona van en partes de la imagen, de 0 a 1
ZONE = {"box": [0, 0, 1, 1], "source": "", "text": "", "engine": "", "font": "Bitter", "size": 0, "align": "centro", "vertical": False, "color": "#000000",
        "outline": 0, "outline_color": "#ffffff", "fill": FLAT, "ink": 48, "grow": 3, "strokes": []}
MIN_SIZE, MAX_SIZE = 6, 400
LEAD = 1.12  # interlineado
# En vertical estos signos se tumban, y la coma y el punto van arriba a la derecha
TURNED, CORNER = "ー〜～…‥—―「」『』（）()［］【】〈〉《》-–=＝:：", "、。，．"


def clean(zones):
    """Las zonas con todos sus ajustes y sin nada que no lo sea: la revisión se puede editar a mano."""
    out = []
    for raw in zones if isinstance(zones, list) else ():
        if not isinstance(raw, dict):
            continue
        zone = {k: raw[k] if type(raw.get(k)) is type(v) or isinstance(v, int) and not isinstance(v, bool) and type(raw.get(k)) in (int, float) else v
                for k, v in ZONE.items()}
        box = zone["box"]
        if len(box) != 4 or not all(isinstance(v, int | float) for v in box):
            continue
        x0, y0, x1, y1 = (min(1.0, max(0.0, float(v))) for v in box)
        if x1 - x0 < .002 or y1 - y0 < .002:
            continue
        zone |= {"box": [round(v, 5) for v in (x0, y0, x1, y1)], "size": min(MAX_SIZE, max(0, int(zone["size"]))), "ink": min(255, max(1, int(zone["ink"]))),
                 "grow": min(40, max(0, int(zone["grow"]))), "outline": min(40, max(0, int(zone["outline"])))}
        zone["font"] = zone["font"] if zone["font"] in FONTS else ZONE["font"]
        zone["fill"] = zone["fill"] if zone["fill"] in FILLS else FLAT
        zone["align"] = zone["align"] if zone["align"] in ALIGNS else ZONE["align"]
        for key in ("color", "outline_color"):
            if not (len(zone[key]) == 7 and zone[key][0] == "#" and all(c in "0123456789abcdefABCDEF" for c in zone[key][1:])):
                zone[key] = ZONE[key]
        zone["strokes"] = [[float(v) for v in s[:3]] + [int(bool(s[3]))] for s in zone["strokes"]
                           if isinstance(s, list) and len(s) == 4 and all(isinstance(v, int | float) for v in s)][:5000]
        out.append(zone)
    return out


def pixels(im, zone):
    """La caja de la zona en píxeles."""
    x0, y0, x1, y1 = zone["box"]
    return (round(x0 * im.width), round(y0 * im.height), max(round(x0 * im.width) + 1, round(x1 * im.width)), max(round(y0 * im.height) + 1, round(y1 * im.height)))


# --- Encontrar ---

def _blobs(mask, value=255):
    """[(píxeles, caja)] de las manchas de value de una máscara pequeña, de cuatro en cuatro vecinos."""
    wide, high = mask.size
    data, out = bytearray(mask.tobytes()), []
    for start in range(len(data)):
        if data[start] != value:
            continue
        data[start], line, count = value ^ 1, collections.deque([start]), 0
        x0, y0, x1, y1 = wide, high, 0, 0
        while line:
            at = line.popleft()
            y, x = divmod(at, wide)
            count, x0, y0, x1, y1 = count + 1, min(x0, x), min(y0, y), max(x1, x), max(y1, y)
            for near in (at - 1 if x else -1, at + 1 if x + 1 < wide else -1, at - wide, at + wide):
                if 0 <= near < len(data) and data[near] == value:
                    data[near] = value ^ 1
                    line.append(near)
        out.append((count, (x0, y0, x1 + 1, y1 + 1)))
    return out


def _roomy(small, box, limit):
    """La caja del texto, ensanchada hacia la del globo mientras su marco siga en blanco: el texto nuevo suele ser más largo."""
    best = box
    for step in range(1, 21):
        x0, y0, x1, y1 = new = [round(a + (b - a) * step / 20) for a, b in zip(box, limit)]
        frame = ((x0, y0, x1, y0 + 1), (x0, y1 - 1, x1, y1), (x0, y0, x0 + 1, y1), (x1 - 1, y0, x1, y1))
        if any(small.crop(line).getextrema()[0] <= 225 for line in frame):
            break
        best = new
    return best


def find(im):
    """Las cajas (de 0 a 1) de los globos y carteles: manchas claras y lisas con trazos oscuros sueltos dentro. Es una ayuda para no
    dibujarlas a mano: el texto sobre el dibujo no lo ve."""
    small = raster.gray(im)
    small = small.resize((max(1, round(small.width * (k := min(1, 480 / max(small.size))))), max(1, round(small.height * k))), Image.Resampling.BOX)
    total, found = small.width * small.height, []
    for count, box in _blobs(small.point(lambda v: 255 if v > 225 else 0)):
        wide, high = box[2] - box[0], box[3] - box[1]
        if not total * .002 < wide * high < total * .4 or min(wide, high) < 14 or count < wide * high * .45:
            continue
        # dentro, sin contar lo que toca el borde: el globo es redondo y sus esquinas son dibujo
        inside = [(n, b) for n, b in _blobs(small.crop(box).point(lambda v: 255 if v < 140 else 0))
                  if b[0] > 0 and b[1] > 0 and b[2] < wide and b[3] < high]
        ink = sum(n for n, _ in inside)
        if len(inside) < 3 or not .015 < ink / count < .5 or max(b[3] - b[1] for _, b in inside) > high * .8 and len(inside) < 4:
            continue
        x0, y0, x1, y1 = _roomy(small, [box[0] + min(b[0] for _, b in inside), box[1] + min(b[1] for _, b in inside),
                                        box[0] + max(b[2] for _, b in inside), box[1] + max(b[3] for _, b in inside)], box)
        found.append([x0 / small.width, y0 / small.height, x1 / small.width, y1 / small.height])
    return sorted(found, key=lambda b: (round(b[1], 1), b[0]))


# --- Tapar ---

def ground(part):
    """El color del fondo de una zona: el más repetido de sus píxeles."""
    small = part.convert("RGB").resize((min(part.width, 160), min(part.height, 160)), Image.Resampling.NEAREST)
    paint = small.quantize(12)
    color = max(paint.getcolors())[1]
    return tuple(paint.getpalette()[color * 3:color * 3 + 3])


def _loose(dark):
    """La máscara sin lo que toca el borde de la zona: el contorno del globo o el dibujo, no letras."""
    k = min(1, 200 / max(dark.size))
    small = dark.resize((max(1, round(dark.width * k)), max(1, round(dark.height * k))), Image.Resampling.BOX).point(lambda v: 255 if v > 90 else 0)
    framed = Image.new("L", (small.width + 2, small.height + 2), 255)
    framed.paste(small, (1, 1))
    ImageDraw.floodfill(framed, (0, 0), 128)
    edge = framed.crop((1, 1, small.width + 1, small.height + 1)).point(lambda v: 255 if v == 128 else 0)
    if not edge.getbbox():
        return dark
    return ImageChops.subtract(dark, edge.filter(ImageFilter.MaxFilter(3)).resize(dark.size, Image.Resampling.NEAREST))


def alone(part):
    """Un trozo con solo sus letras, sobre su fondo: con el contorno del globo dentro, el OCR no lee nada."""
    paper = Image.new("RGB", part.size, ground(part))
    apart = functools.reduce(ImageChops.lighter, ImageChops.difference(part.convert("RGB"), paper).split())
    paper.paste(part, (0, 0), _loose(apart.point(lambda v: 255 if v > 24 else 0)).filter(ImageFilter.MaxFilter(3)))
    return paper


def starting(im, box):
    """Con qué empieza una zona marcada a mano: el fondo, según si a su alrededor hay un solo color, y un texto que se lea encima."""
    x0, y0, x1, y1 = pixels(im, {"box": box})
    part = im.convert("L").crop((x0, y0, x1, y1))
    frame = [part.crop(b) for b in ((0, 0, part.width, 1), (0, part.height - 1, part.width, part.height), (0, 0, 1, part.height),
                                    (part.width - 1, 0, part.width, part.height))]
    low, high = min(f.getextrema()[0] for f in frame), max(f.getextrema()[1] for f in frame)
    dark = sum(ImageStat.Stat(f).mean[0] for f in frame) / 4 < 110
    return {"box": box, "fill": SMOOTH if high - low > 24 else FLAT, "color": "#ffffff" if dark else "#000000"}


def mask(im, zone):
    """Lo que se tapa, en una máscara L del tamaño de la zona: lo que no es fondo, ensanchado, con lo pintado y borrado a mano."""
    box = pixels(im, zone)
    if zone["fill"] == KEEP:
        return Image.new("L", (box[2] - box[0], box[3] - box[1]), 0)
    part = im.convert("RGB").crop(box)
    if zone["fill"] == SMOOTH:  # el fondo de cada sitio: la mediana de alrededor, donde las letras no llegan a la mitad
        k = min(1, 72 / max(part.size))
        under = part.resize((max(1, round(part.width * k)), max(1, round(part.height * k))), Image.Resampling.BOX).filter(ImageFilter.MedianFilter(21))
        under = under.resize(part.size, Image.Resampling.BICUBIC)
    else:
        under = Image.new("RGB", part.size, ground(part))
    apart = functools.reduce(ImageChops.lighter, ImageChops.difference(part, under).split()).point(lambda v: 255 if v > zone["ink"] else 0)
    apart = _loose(apart)
    if zone["grow"]:
        apart = apart.filter(ImageFilter.MaxFilter(zone["grow"] * 2 + 1))
    draw = ImageDraw.Draw(apart)
    for x, y, radius, cover in zone["strokes"]:
        x, y, r = x * im.width - box[0], y * im.height - box[1], max(1, radius * im.width)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=255 if cover else 0)
    return apart


def _smooth(part, hole):
    """part con el hueco relleno desde sus bordes: se encoge sin contar el hueco hasta que se cierra, y se vuelve a ampliar por debajo."""
    level = part.convert("RGB").convert("RGBA")
    level.putalpha(ImageChops.invert(hole))
    levels = [level.convert("RGBa")]  # con el color ya multiplicado, encoger hace la media solo de lo que hay
    while max(levels[-1].size) > 1:
        last = levels[-1]
        levels.append(last.resize((max(1, (last.width + 1) // 2), max(1, (last.height + 1) // 2)), Image.Resampling.BOX))
    out = levels[-1].convert("RGBA")
    out.putalpha(255)
    for level in reversed(levels[:-1]):
        under = out.resize(level.size, Image.Resampling.BILINEAR)
        out = Image.alpha_composite(under, level.convert("RGBA"))
    return out.convert("RGB")


def cover(im, zone):
    """La imagen, en RGB, con el texto de la zona tapado. Fuera de la máscara no cambia nada."""
    box, hole = pixels(im, zone), mask(im, zone)
    if not hole.getbbox():
        return im
    part = im.crop(box)
    if zone["fill"] == SMOOTH:
        new = _smooth(part, hole)
    else:
        known = ImageChops.invert(hole)
        color = tuple(ImageStat.Stat(part, known).median) if known.getbbox() else ground(part)
        new = Image.new("RGB", part.size, color)
    out = im.copy()
    out.paste(new, box[:2], hole)
    return out


# --- Escribir ---

@functools.lru_cache(1)
def _asian():
    return pymupdf.Font("cjk").buffer


@functools.lru_cache(64)
def _font(name, size, asian):
    if asian:
        return ImageFont.truetype(io.BytesIO(_asian()), size)
    return ImageFont.truetype(str(ROOT / "fonts" / f"{FONTS[name]}.ttf"), size)


def _is_asian(text):
    return any("\u3000" <= c <= "\u9fff" or "\uac00" <= c <= "\ud7a3" or "\uff00" <= c <= "\uffef" for c in text)


def _wrap(text, font, width, asian):
    """(renglones, si caben a lo ancho)."""
    out, fits = [], True
    for paragraph in text.split("\n"):
        words, line = (list(paragraph) if asian else paragraph.split()), ""
        for word in words:
            new = line + word if asian or not line else f"{line} {word}"
            if line and font.getlength(new) > width:
                out.append(line)
                new = word
            line = new
            fits = fits and font.getlength(line) <= width
        out.append(line)
    return out, fits


def _columns(text, high):
    """Las columnas de un texto vertical, de high letras como mucho."""
    out = []
    for paragraph in text.split("\n"):
        paragraph = paragraph.replace(" ", "")
        out += [paragraph[n:n + high] for n in range(0, len(paragraph), high)] or [""]
    return out


def _lay(zone, size, wide, high):
    """(renglones o columnas, si cabe) con esa letra."""
    asian = _is_asian(zone["text"])
    font, edge = _font(zone["font"], size, asian), zone["outline"] * 2
    if zone["vertical"]:
        rows = _columns(zone["text"], max(1, int((high - edge) / (size * 1.05))))
        return rows, len(rows) * size * LEAD + edge <= wide and high >= size
    rows, fits = _wrap(zone["text"], font, wide - edge, asian)
    return rows, fits and len(rows) * size * LEAD + edge <= high


def _size(zone, wide, high):
    """La letra más grande que cabe."""
    low, top = MIN_SIZE, min(MAX_SIZE, max(MIN_SIZE, int(max(wide, high))))
    while low < top:
        middle = (low + top + 1) // 2
        low, top = (middle, top) if _lay(zone, middle, wide, high)[1] else (low, middle - 1)
    return low


def write(im, zone):
    """(imagen con el texto de la zona, si se desborda). Lo que no cabe se corta en el borde de la zona: fuera no se toca nada."""
    if not zone["text"].strip():
        return im, False
    box = pixels(im, zone)
    wide, high = box[2] - box[0], box[3] - box[1]
    pad = round(min(wide, high) * .04)
    size = zone["size"] or _size(zone, wide - 2 * pad, high - 2 * pad)
    rows, fits = _lay(zone, size, wide - 2 * pad, high - 2 * pad)
    font = _font(zone["font"], size, _is_asian(zone["text"]))
    look = {"font": font, "fill": zone["color"], "stroke_width": zone["outline"], "stroke_fill": zone["outline_color"]}
    layer = Image.new("RGBA", (wide, high), (*Image.new("RGB", (1, 1), zone["color"]).getpixel((0, 0)), 0))
    draw = ImageDraw.Draw(layer)
    if zone["vertical"]:
        span = len(rows) * size * LEAD
        right = {"izquierda": pad + span, "centro": (wide + span) / 2, "derecha": wide - pad}[zone["align"]]
        for n, column in enumerate(rows):
            x, top = right - (n + .5) * size * LEAD, max(pad, (high - len(column) * size * 1.05) / 2) if len(rows) == 1 else pad
            for k, char in enumerate(column):
                y = top + (k + .5) * size * 1.05
                if char in TURNED:
                    tile = Image.new("RGBA", (size * 2, size * 2), layer.getpixel((0, 0))[:3] + (0,))
                    ImageDraw.Draw(tile).text((size, size), char, anchor="mm", **look)
                    tile = tile.rotate(-90)
                    layer.alpha_composite(tile, (max(0, round(x - size)), max(0, round(y - size))),
                                          (max(0, -round(x - size)), max(0, -round(y - size))))
                elif char in CORNER:
                    draw.text((x + size * .55, y - size * .55), char, anchor="mm", **look)
                else:
                    draw.text((x, y), char, anchor="mm", **look)
    else:
        top = (high - len(rows) * size * LEAD) / 2
        for n, line in enumerate(rows):
            x, anchor = {"izquierda": (pad, "lm"), "centro": (wide / 2, "mm"), "derecha": (wide - pad, "rm")}[zone["align"]]
            draw.text((x, top + (n + .5) * size * LEAD), line, anchor=anchor, **look)
    out = im.copy()
    out.paste(layer.convert("RGB"), box[:2], layer.getchannel("A"))
    return out, not fits


def compose(im, zones, text=True):
    """(imagen, [números de las zonas que se desbordan]): todas las zonas tapadas y, con text, escritas. Una zona no tapa lo escrito en
    otra: primero se tapan todas. La transparencia se conserva."""
    zones, over = clean(zones), []
    alpha, base = (im.getchannel("A") if raster.has_alpha(im) else None), im.convert("RGB")
    for zone in zones:
        base = cover(base, zone)
    if text:
        for n, zone in enumerate(zones):
            base, spills = write(base, zone)
            over += [n] * spills
    if alpha is not None:
        base = base.convert("RGBA")
        base.putalpha(alpha)
    elif im.mode == "L":
        red, green, blue = base.split()
        if not ImageChops.difference(red, green).getbbox() and not ImageChops.difference(red, blue).getbbox():  # sin color puesto encima
            base = red
    return base, over


def apply(data, zones=()):
    """El paso «lettering» de una receta: la imagen con sus rótulos nuevos, en el formato de la que era."""
    im = raster.load(data)
    out, _ = compose(im, zones)
    if "icc_profile" in im.info:
        out.info["icc_profile"] = im.info["icc_profile"]
    return raster.encode_like(out, data, quality=95)
