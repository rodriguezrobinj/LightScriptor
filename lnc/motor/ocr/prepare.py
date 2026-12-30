"""La imagen de un escaneo lista para leerla: sin sombras, derecha y sin la curva del lomo. Cada paso se puede apagar, el original no se
toca y lo leído vuelve a su sitio en él."""
import math

from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat

STEPS = {"shadows": "Quitar sombras y fondo", "deskew": "Enderezar", "dewarp": "Aplanar la curva del lomo", "denoise": "Quitar motas"}
DEFAULT = {"shadows": True, "deskew": True, "dewarp": False, "denoise": False}
INK = 70      # de 255: lo que se aparta del papel algo que está impreso
SHADE = .5    # del blanco de la hoja: más oscuro no es una sombra
STRIPS = 24   # tiras en que se mide la curva
CURVE = 900   # píxeles de alto a los que se mide

_LOG = [round(255 * math.log1p(v) / math.log(256)) for v in range(256)]
_EXP = [round(255 * math.exp(-v * math.log(256) / 255)) for v in range(256)]


def flatten(im):
    """La hoja en gris con el papel en blanco: cada punto, dividido por el papel que tiene alrededor."""
    grey = im.convert("L")
    small = grey.resize((max(1, grey.width // 16), max(1, grey.height // 16)), Image.Resampling.BOX)
    paper = small.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(4)).resize(grey.size, Image.Resampling.BICUBIC)
    counts, seen, lightest = small.histogram(), 0, 255
    while seen < small.width * small.height / 10:
        seen += counts[lightest]
        lightest -= 1
    paper = paper.point(lambda v: max(v, lightest * SHADE))  # una lámina oscura no es papel en sombra
    return ImageChops.subtract(paper.point(_LOG), grey.point(_LOG)).point(_EXP)


def skew(im):
    """Los grados que hay que girar la hoja: derecha, las filas con letra y las vacías se distinguen más que torcida."""
    small = im.convert("L").resize((500, max(1, round(500 * im.height / im.width))))
    small = ImageChops.invert(small).point(lambda v: v if v > INK else 0)

    def contrast(angle):
        rows = small.rotate(angle, Image.Resampling.BILINEAR).resize((1, small.height), Image.Resampling.BOX)
        return ImageStat.Stat(rows).var[0]
    best = max((a / 4 for a in range(-12, 13)), key=contrast)
    best = max((best + a / 20 for a in range(-4, 5)), key=contrast)
    return best if abs(best) > .04 else 0


def curve(grey):
    """Lo que baja o sube la letra en cada borde de las STRIPS tiras, en píxeles de grey. Todo a cero si no hay curva.
    shortcut: la misma curva en toda la altura; una hoja con el lomo solo levantado abajo pide una malla por filas."""
    scale = CURVE / grey.height
    small = ImageOps.invert(grey.resize((max(STRIPS, round(grey.width * scale)), CURVE))).point(lambda v: v if v > INK else 0)
    step = small.width / STRIPS
    rows = [small.crop((round(n * step), 0, round((n + 1) * step), CURVE)).resize((1, CURVE), Image.Resampling.BOX).tobytes() for n in range(STRIPS)]
    shifts, total = [0.0], 0.0
    for a, b in zip(rows, rows[1:]):
        def alike(d, a=a, b=b):
            return sum(x * y for x, y in zip(a[8:-8], b[8 + d:CURVE - 8 + d]) if x and y)
        scores = {d: alike(d) for d in range(-5, 6)}
        best = max(scores, key=scores.get)
        if sum(map(bool, a)) < CURVE / 40 or sum(map(bool, b)) < CURVE / 40:
            best = 0  # una tira casi vacía no dice nada
        elif -5 < best < 5:  # entre dos píxeles: el vértice de la parábola
            low, high = scores[best - 1], scores[best + 1]
            best += (high - low) / (2 * (2 * scores[best] - low - high) or 1)
        total += best
        shifts.append(total)
    smooth = [sum(shifts[max(0, n - 1):n + 2]) / len(shifts[max(0, n - 1):n + 2]) for n in range(STRIPS)]
    middle = sorted(smooth)[STRIPS // 2]
    # de los centros de las tiras a sus bordes
    edges = [smooth[0], *((a + b) / 2 for a, b in zip(smooth, smooth[1:])), smooth[-1]]
    out = [(v - middle) / scale for v in edges]
    return out if max(out) - min(out) > 2 / scale else [0.0] * (STRIPS + 1)


class Prepared:
    """image: la hoja lista, del tamaño del original. back(caja): esa caja en el original."""

    def __init__(self, im, steps=None, turned=False):
        """turned: la escritura es vertical; se trabaja con la hoja girada, con sus columnas como renglones."""
        steps = DEFAULT | (steps or {})
        self.turned, self.size = turned, im.size
        im = im.convert("RGB")
        if turned:
            im = im.rotate(90, expand=True)
        self.color = im
        grey = flatten(im) if steps["shadows"] else im.convert("L")
        self.angle = skew(grey) if steps["deskew"] else 0
        if self.angle:
            grey = grey.rotate(self.angle, Image.Resampling.BICUBIC, fillcolor=255)
        self.shifts = curve(grey) if steps["dewarp"] else [0.0] * (STRIPS + 1)
        if any(self.shifts):
            w, h, step = grey.width, grey.height, grey.width / STRIPS
            mesh = []
            for n in range(STRIPS):
                x0, x1 = round(n * step), round((n + 1) * step)
                a, b = self.shifts[n], self.shifts[n + 1]
                mesh.append(((x0, 0, x1, h), (x0, a, x0, h + a, x1, h + b, x1, b)))
            grey = grey.transform((w, h), Image.Transform.MESH, mesh, Image.Resampling.BICUBIC, fillcolor=255)
        self.image = grey.filter(ImageFilter.MedianFilter(3)) if steps["denoise"] else grey

    def _point(self, x, y):
        w, h = self.image.size
        at = min(max(x / w * STRIPS, 0), STRIPS)
        n = min(int(at), STRIPS - 1)
        y += self.shifts[n] + (self.shifts[n + 1] - self.shifts[n]) * (at - n)
        if self.angle:
            a = -math.radians(self.angle)
            dx, dy = x - w / 2, y - h / 2
            x, y = w / 2 + math.cos(a) * dx + math.sin(a) * dy, h / 2 - math.sin(a) * dx + math.cos(a) * dy
        return (self.size[0] - y, x) if self.turned else (x, y)

    def back(self, box):
        x0, y0, x1, y1 = box
        points = [self._point(x, y) for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))]
        # el medio de los lados y no la caja de las cuatro esquinas: un renglón torcido pisaba el de al lado
        xs, ys = sorted(p[0] for p in points), sorted(p[1] for p in points)
        w, h = self.size
        return [max(0, (xs[0] + xs[1]) / 2), max(0, (ys[0] + ys[1]) / 2), min(w, (xs[2] + xs[3]) / 2), min(h, (ys[2] + ys[3]) / 2)]
