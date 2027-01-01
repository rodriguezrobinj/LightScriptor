"""El aspecto de dos páginas: la tinta que tienen en común.

Dos medidas. La estricta resta las dos imágenes tal cual. La tolerante encaja antes la segunda sobre la primera (desplazamiento
y escala) y solo cuenta la tinta que no tiene otra a un píxel, por celdas: el suavizado de las letras y la resolución de un
escaneo no dejan ninguna celda distinta, y una sola línea ausente sí. Lo que se midió para elegirla está en docs/fidelidad.md."""
from dataclasses import dataclass, field
from operator import sub

import pymupdf
from PIL import Image, ImageChops, ImageOps, ImageStat

WIDTH = 384          # px del lado mayor con que se mide la coincidencia estricta
FINE = 960           # y la tolerante
CELL = 24            # lado de una celda, en px de FINE: algo menos que dos líneas de texto
SHIFT = 24           # px (de WIDTH) que se busca un desplazamiento de la mancha
SCALE = 0.18         # cambio de tamaño que se corrige
FAINT = 48           # tinta que no cuenta: el fondo de un escaneo
VIEWS = ("Lado a lado", "Mapa de diferencias", "Diferencias en rojo", "Superposición")
_LEVELS = [0 if v < FAINT else min(255, round((v - FAINT) * 255 / 160)) for v in range(256)]


@dataclass
class Look:
    """tolerant: celdas con tinta que coinciden (0-100). fit: (escala, dx, dy) en puntos. boxes: zonas distintas, en puntos."""
    tolerant: float
    fit: tuple = (1.0, 0.0, 0.0)
    boxes: list = field(default_factory=list)


def _draw(page, width, gray=False):
    rect = page.rect
    scale = width / max(rect.width, rect.height)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY if gray else pymupdf.csRGB)
    return Image.frombytes("L" if gray else "RGB", (pix.width, pix.height), pix.samples)


def raster(page, width=WIDTH, gray=False):
    """La página en un cuadrado blanco de width píxeles, arriba a la izquierda."""
    drawn = _draw(page, width, gray)
    image = Image.new(drawn.mode, (width, width), "white")
    image.paste(drawn)
    return image


def difference(a, b):
    return ImageChops.difference(a, b).convert("L")


def _mass(image):
    return ImageStat.Stat(image).sum[0]


def similarity(a, b):
    """Coincidencia de color relativa a la tinta de las dos hojas: el blanco común no cuenta."""
    ink = ImageOps.invert(ImageChops.darker(a, b).convert("L"))
    return round(max(0.0, 100 * (1 - _mass(difference(a, b)) / max(1, _mass(ink)))), 2)


def darkness(image):
    """Fracción de tinta de la hoja."""
    return _mass(ImageOps.invert(image.convert("L"))) / (255 * image.width * image.height)


def _profile(ink, vertical):
    size = (1, ink.height) if vertical else (ink.width, 1)
    return list(ink.resize(size, Image.Resampling.BOX).tobytes())


def _best_shift(a, b):
    wide = [0] * SHIFT + b + [0] * SHIFT

    def error(d):
        return sum(map(abs, map(sub, a, wide[SHIFT + d:], strict=False)))
    return min(range(-SHIFT, SHIFT + 1), key=lambda d: (error(d), abs(d)))


def displacement(a, b):
    """(dx, dy) en píxeles de la mancha de b respecto de la de a."""
    a, b = ImageOps.invert(a.convert("L")), ImageOps.invert(b.convert("L"))
    return tuple(_best_shift(_profile(a, v), _profile(b, v)) for v in (False, True))


def moved_back(image, shift, blank=255):
    """image con la mancha devuelta a su sitio; lo que entra por el borde, de valor blank."""
    out = Image.new(image.mode, image.size, (blank,) * len(image.getbands()))
    out.paste(image, (-shift[0], -shift[1]))
    return out


def _thicker(ink):
    """La tinta con un píxel más por cada lado. Da lo mismo que MaxFilter(3), que tardaba ocho veces más."""
    for ahead, behind in (((1, 0), (-1, 0)), ((0, 1), (0, -1))):
        ink = ImageChops.lighter(ink, ImageChops.lighter(moved_back(ink, ahead, 0), moved_back(ink, behind, 0)))
    return ink


def _warp(image, fit):
    """image encajada: fit es (escala, dx, dy) en píxeles, de la hoja original a esta."""
    scale, dx, dy = fit
    if fit == (1, 0, 0):
        return image
    if scale == 1 and dx == int(dx) and dy == int(dy):
        return moved_back(image, (int(dx), int(dy)))
    white = 255 if image.mode == "L" else (255, 255, 255)
    return image.transform(image.size, Image.Transform.AFFINE, (scale, 0, dx, 0, scale, dy), Image.Resampling.BILINEAR,
                           fillcolor=white)


def _ink(image):
    return ImageOps.invert(image).point(_LEVELS)


def _fit(a, b):
    """El mejor encaje de b sobre a: ninguno, desplazada o, si la mancha creció por igual en las dos medidas, a escala."""
    step = 2
    small = [i.resize((i.width // step, i.height // step), Image.Resampling.BOX) for i in (a, b)]
    dx, dy = displacement(*small)
    options = [(1, 0, 0), (1, dx * step, dy * step)]
    boxes = [_ink(i).getbbox() for i in (a, b)]
    if all(boxes):
        (l1, t1, r1, b1), (l2, t2, r2, b2) = boxes
        wide, high = (r2 - l2) / (r1 - l1), (b2 - t2) / (b1 - t1)
        if abs(wide - high) < 0.02 and abs(wide - 1) < SCALE and (r1 - l1) > a.width // 4:
            scale = (wide + high) / 2
            options.append((scale, l2 - l1 * scale, t2 - t1 * scale))
    best = max(options, key=lambda f: similarity(small[0], _warp(small[1], (f[0], f[1] / step, f[2] / step))))
    if best == (1, 0, 0):
        return best
    placed = _warp(b, best)  # a escala una vez; los ocho vecinos son solo moverla un píxel
    x, y = max(((x, y) for x in (0, -1, 1) for y in (0, -1, 1)), key=lambda s: similarity(a, moved_back(placed, s)))
    return best[0], best[1] + x, best[2] + y


def _residue(a, b):
    """(tinta de a sin ninguna de b al lado, y al revés, tinta de a, tinta de b)."""
    left, right = _ink(a), _ink(b)
    near = [_thicker(i) for i in (left, right)]
    return ImageChops.subtract(left, near[1]), ImageChops.subtract(right, near[0]), left, right


def _regions(hits, wide):
    """Agrupa las celdas vecinas: [(izquierda, arriba, derecha, abajo)] en celdas, la mayor primero."""
    out, todo = [], set(hits)
    while todo:
        queue, cells = [todo.pop()], []
        while queue:
            x, y = queue.pop()
            cells.append((x, y))
            for near in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if near in todo:
                    todo.discard(near)
                    queue.append(near)
        xs, ys = zip(*cells)
        out.append((len(cells), (min(xs), min(ys), min(max(xs) + 1, wide), max(ys) + 1)))
    return [box for _, box in sorted(out, reverse=True)]


def _hits(size, *masks):
    """(celdas con tinta, [(columna, fila) de las distintas]) de lo que da _residue."""
    full, hits = 0, []
    for n, (gone, extra, one, two) in enumerate(zip(*(i.resize(size, Image.Resampling.BOX).tobytes() for i in masks))):
        most = max(one, two)
        if most >= 8:  # una celda casi blanca no dice nada
            full += 1
            if gone + extra > max(6, most / 4):
                hits.append((n % size[0], n // size[0]))
    return full, hits


def look(page, other):
    """Look de dos páginas, corregidos su desplazamiento y su tamaño."""
    a, b = raster(page, FINE, True), raster(other, FINE, True)
    fit = (1, 0, 0) if similarity(a, b) > 99.5 else _fit(a, b)
    lost, new, left, right = _residue(a, _warp(b, fit))
    size = FINE // CELL, FINE // CELL
    full, hits = _hits(size, lost, new, left, right)
    point = max(page.rect.width, page.rect.height) / FINE
    boxes = [tuple(round(v * CELL * point, 1) for v in box) for box in _regions(hits, size[0])]
    return Look(round(100 * (1 - len(hits) / full), 2) if full else 100.0,
                (round(fit[0], 4), round(fit[1] * point, 1), round(fit[2] * point, 1)), boxes)


def _side(path, numbers, width, gray=False):
    """Las páginas numbers de un PDF, una al lado de otra, y los puntos que mide el lado mayor de la primera."""
    if not numbers:
        return Image.new("L" if gray else "RGB", (width, width), "white"), 0
    with pymupdf.open(path) as doc:
        drawn = [_draw(doc[n - 1], width, gray) for n in numbers]
        size = max(doc[numbers[0] - 1].rect.width, doc[numbers[0] - 1].rect.height)
    out = Image.new(drawn[0].mode, (sum(i.width for i in drawn) + 8 * (len(drawn) - 1), max(i.height for i in drawn)), "gray")
    at = 0
    for image in drawn:
        out.paste(image, (at, 0))
        at += image.width + 8
    return out, size


def _same_size(a, b):
    size = max(a.width, b.width), max(a.height, b.height)
    out = []
    for image in (a, b):
        sheet = Image.new(image.mode, size, "white")
        sheet.paste(image)
        out.append(sheet)
    return out


def _map(a, b):
    """La hoja original, tenue; en rojo lo que falta y en azul lo que sobra, solo en las celdas que la nota cuenta."""
    masks = _residue(a, b)
    size = max(1, a.width // CELL), max(1, a.height // CELL)
    seen = Image.new("L", size)
    for cell in _hits(size, *masks)[1]:
        seen.putpixel(cell, 255)
    lost, new = (ImageChops.multiply(m, seen.resize(a.size, Image.Resampling.NEAREST)) for m in masks[:2])
    out = Image.blend(ImageChops.darker(a, b), Image.new("L", a.size, "white"), 0.75).convert("RGB")
    for mask, color in ((lost, (196, 30, 30)), (new, (20, 90, 200))):
        out.paste(color, mask=_thicker(mask))
    return out


def view(original, result, left, right, mode, width, opacity=0.5, fit=(1, 0, 0)):
    """Las imágenes de una fila para el visor: [(ancho, alto, píxeles RGB)], dos lado a lado o una compuesta. left y right:
    las páginas de cada lado, primero la principal. fit: (escala, dx, dy) en puntos con que se encaja el resultado antes de compararlo."""
    gray = mode == VIEWS[1]
    wanted, width = width, max(width, FINE) if gray else width  # con menos, el suavizado parece una diferencia
    left, right = (sorted(n) if mode == VIEWS[0] else n[:1] for n in (left, right))
    (a, _), (b, size) = _side(original, left, width, gray), _side(result, right, width, gray)
    if size and tuple(fit) != (1, 0, 0) and len(right) == 1:
        b = _warp(b, (fit[0], *(v * width / size for v in fit[1:])))
    if mode != VIEWS[0]:
        a, b = _same_size(a, b)
        a = (_map(a, b) if mode == VIEWS[1] else ImageOps.colorize(difference(a, b), "white", "red") if mode == VIEWS[2]
             else Image.blend(a, b, opacity))
        if wanted != width:
            a = a.resize((max(1, a.width * wanted // width), max(1, a.height * wanted // width)), Image.Resampling.BOX)
        return [(a.width, a.height, a.tobytes())]
    return [(i.width, i.height, i.tobytes()) for i in (a, b)]
