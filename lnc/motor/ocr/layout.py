"""Las zonas de una hoja y su orden de lectura: columnas, párrafos, títulos, ilustraciones y lo de los márgenes. Se corta por los huecos
en blanco (XY-cut) sobre la hoja reducida."""
from statistics import median

from PIL import Image

HEIGHT = 1100  # píxeles de alto a los que se mira la hoja: ~100 ppp
DARK = 150     # de 255: más oscuro que esto es tinta
TEXT, TITLE, PICTURE, MARGIN, SKIP = "texto", "título", "ilustración", "margen", "ignorar"
KINDS = (TEXT, TITLE, PICTURE, MARGIN, SKIP)


def _runs(profile, least=1):
    """[(principio, fin)] de lo que tiene tinta."""
    out, start = [], None
    for n, v in enumerate(profile):
        if v >= least and start is None:
            start = n
        elif v < least and start is not None:
            out.append((start, n))
            start = None
    return [*out, (start, len(profile))] if start is not None else out


def _profile(mask, box, across):
    """Tinta de cada fila (across) o de cada columna de esa caja."""
    part = mask.crop(box)
    return part.resize((1, part.height) if across else (part.width, 1), Image.Resampling.BOX).tobytes()


def _trim(mask, box):
    found = mask.crop(box).getbbox()
    return found and (box[0] + found[0], box[1] + found[1], box[0] + found[2], box[1] + found[3])


def line_size(mask):
    """(alto de un renglón, hueco entre dos) de la hoja, mirada a tiras: dos columnas no van a la par."""
    tall, gaps = [], []
    for n in range(8):
        runs = [r for r in _runs(_profile(mask, (n * mask.width // 8, 0, (n + 1) * mask.width // 8, mask.height), True), 6) if r[1] - r[0] > 3]
        tall += [b - a for a, b in runs if b - a < mask.height / 12]
        gaps += [b[0] - a[1] for a, b in zip(runs, runs[1:])]
    height = median(tall) if tall else 12
    close = [g for g in gaps if g < 3 * height]
    return height, median(close) if close else height * .6


def is_vertical(grey):
    """¿Se escribe de arriba abajo? Por qué lado se ven más separados los renglones."""
    mask = _mask(grey)

    def contrast(size):
        rows = mask.resize(size, Image.Resampling.BOX).tobytes()
        wide = 8
        total = 0.0
        for n in range(wide):
            line = rows[n::wide] if size[0] == wide else rows[n * size[0]:(n + 1) * size[0]]
            mean = sum(line) / len(line)
            total += sum(abs(v - mean) for v in line) / len(line) / (mean + 1)
        return total
    return contrast((mask.width, 8)) > 1.1 * contrast((8, mask.height))


def _mask(grey):
    small = grey.resize((max(1, round(grey.width * HEIGHT / grey.height)), HEIGHT), Image.Resampling.BOX)
    return small.point(lambda v: 255 if v < DARK else 0)


def _picture_gap(profile, height, gap):
    """Separa una franja de dibujo de sus renglones aunque haya motas en el blanco. Solo decide el corte, no borra tinta."""
    # Ignorar filas con menos del 2 % de tinta y unir los pequeños claros del propio grabado.
    bands = []
    for a, b in _runs(profile, 5):
        if bands and a - bands[-1][1] < min(.45 * gap, .4 * height):
            bands[-1] = bands[-1][0], b
        else:
            bands.append((a, b))
    bands = [(a, b) for a, b in bands if b - a >= .25 * height]
    for i, (a, b) in enumerate(bands):
        if b - a <= 7 * height:  # una mancha sobre dos o tres renglones no justifica aislarlos
            continue
        if i and a - bands[i - 1][1] > .7 * height:
            return (a + bands[i - 1][1]) // 2
        if i + 1 < len(bands) and bands[i + 1][0] - b > .7 * height:
            return (b + bands[i + 1][0]) // 2
    return None


def _cut(mask, box, height, gap, out, depth=0):
    """Parte box por su hueco: primero en columnas; si no las hay, por el blanco más alto entre renglones."""
    box = _trim(mask, box)
    if not box or box[2] - box[0] < 3 or box[3] - box[1] < 3:
        return
    profile = _profile(mask, box, True)
    lines = _runs(profile)
    if depth < 40:
        if len(lines) > 2:  # en un renglón o dos, un hueco ancho es de un título o un diálogo
            runs = _runs(_profile(mask, box, False))
            holes = [(b[0] - a[1], a[1], b[0]) for a, b in zip(runs, runs[1:])]
            wide = max(holes, default=(0, 0, 0))
            sides = (wide[1], box[2] - box[0] - wide[2])
            if wide[0] > 1.3 * height and min(sides) > 4 * height:
                x = box[0] + (wide[1] + wide[2]) // 2
                _cut(mask, (box[0], box[1], x, box[3]), height, gap, out, depth + 1)
                _cut(mask, (x, box[1], box[2], box[3]), height, gap, out, depth + 1)
                return
        space, y0, y1 = max(((b[0] - a[1], a[1], b[0]) for a, b in zip(lines, lines[1:])), default=(0, 0, 0))
        split = (y0 + y1) // 2 if space > max(1.9 * gap, .9 * height) else None
        if split is None and any(b - a > 7 * height for a, b in lines):
            split = _picture_gap(profile, height, gap)
        if split is not None:
            y = box[1] + split
            _cut(mask, (box[0], box[1], box[2], y), height, gap, out, depth + 1)
            _cut(mask, (box[0], y, box[2], box[3]), height, gap, out, depth + 1)
            return
    tallest = max((b - a for a, b in lines), default=0)
    if tallest > 5 * height:  # el borde oscuro del papel también une renglones de texto
        clean = _runs(profile, 5)
        if sum(.55 * height <= b - a <= 1.6 * height for a, b in clean) >= 5:
            tallest = max(b - a for a, b in clean)
    out.append((box, len(lines), tallest))


def _is_picture(grey, mask, box, tallest, height):
    """Un dibujo: grande y sin renglones, o con grises por todas partes."""
    w, h = box[2] - box[0], box[3] - box[1]
    if min(w, h) < 5 * height:
        return False
    tones = grey.crop(box).histogram()
    middle = sum(tones[60:215]) / (w * h)
    return tallest > 5 * height or middle > .38


def zones(image):
    """[(caja en píxeles de image, clase)] de la hoja ya preparada, en orden de lectura."""
    mask = _mask(image)
    small = image.resize(mask.size, Image.Resampling.BOX)
    height, gap = line_size(mask)
    found = []
    _cut(mask, (0, 0, *mask.size), height, gap, found)
    scale, out = image.height / mask.height, []
    for box, lines, tallest in found:
        w, h = box[2] - box[0], box[3] - box[1]
        if w * h < .3 * height * height:  # una mota
            continue
        edge = box[3] < .08 * mask.height or box[1] > .92 * mask.height
        kind = (PICTURE if _is_picture(small, mask, box, tallest, height) else MARGIN if edge and lines < 2 and h < 2.5 * height
                else TITLE if lines < 4 and tallest > 1.45 * height and w > height else TEXT)
        out.append(([v * scale for v in box], kind))
    return out
