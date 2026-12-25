"""Qué es cada ilustración (color de verdad, márgenes, dorso transparentado, huella) y qué láminas dobles vienen
partidas en dos."""
import functools
import logging
from dataclasses import dataclass

from PIL import Image, ImageChops

from . import raster
from .raster import ArtworkError

LOG = logging.getLogger("artwork")

WHITE, DARK = 235, 48   # desde aquí es papel; hasta aquí, tinta o tapa del escáner
WIDE = 1.15             # más ancha que esto por su alto: dos páginas del libro en una imagen
PROFILE_SIDE = 640      # lado menor con el que se mira una imagen: de sobra para juzgarla y rápido
PAGE_INCHES = 148 / 25.4  # alto de una novela ligera (bunko, A6): da los ppp aproximados de la lámina


@dataclass(frozen=True)
class ImageProfile:
    width: int
    height: int
    format: str
    bytes_size: int
    has_alpha: bool
    is_grayscale: bool         # sin color de verdad, aunque venga guardada en RGB
    is_wide: bool
    has_white_margin: bool
    has_dark_scan_border: bool
    bleed_through_score: float  # 0-1: parte del papel con grises tenues (dorso transparentado o sombreado suave)
    effective_dpi_hint: int     # ppp si la lámina ocupa el alto de una página de bolsillo
    phash: str                  # huella de 128 bits sin contar los márgenes (phash_distance)
    channels: int = 3           # canales de color guardados: 1, 3 o 4 (CMYK)

    @property
    def is_false_rgb(self):
        """Blanco y negro guardado en color: ocupa de más."""
        return self.is_grayscale and self.channels > 1

    @property
    def tone(self):
        """La etiqueta que ve el usuario."""
        return "Color" if not self.is_grayscale else "B&N en RGB" if self.is_false_rgb else "Escala de grises"


@dataclass(frozen=True)
class SpreadPair:
    """Dos bloques seguidos que parecen las mitades de una lámina doble. rtl: la primera es la mitad derecha."""
    first: int
    second: int
    rtl: bool
    score: float


def _table(test):
    return [255 if test(v) else 0 for v in range(256)]


_INK, _DARK, _PAPER = _table(lambda v: v < WHITE), _table(lambda v: v < DARK), _table(lambda v: v >= WHITE)


def _profile_line(mask, axis):
    """Parte (0-255) de cada columna (axis "x") o fila ("y") que cubre la máscara."""
    size = (mask.width, 1) if axis == "x" else (1, mask.height)
    return mask.resize(size, Image.Resampling.BOX).tobytes()


def ink_box(tone):
    """(x0, y0, x1, y1) de lo que no es margen blanco; None si toda la imagen es blanca."""
    return tone.point(_INK).getbbox()


def dark_edges(tone, limit=0.04):
    """Grosor (izquierda, arriba, derecha, abajo) de los filos negros del escáner: una franja casi toda negra en el
    mismo borde, fina (hasta limit) y con algo más claro detrás. Un fondo negro dibujado no acaba: no cuenta."""
    mask = tone.point(_DARK)

    def run(line):
        k, most = 0, max(1, round(len(line) * limit))
        while k <= most and k < len(line) and line[k] >= 217:  # 85 % de la fila
            k += 1
        if not 0 < k <= most:
            return 0
        if k < len(line) and line[k] >= 40:  # la fila a medias entre el filo y el dibujo
            k += 1
        after = line[k:k + 4]
        return k if after and max(after) < 140 else 0

    columns, rows = _profile_line(mask, "x"), _profile_line(mask, "y")
    return run(columns), run(rows), run(columns[::-1]), run(rows[::-1])


def gutter(tone, side, limit=0.12):
    """Columnas lisas (todo papel o todo negro) pegadas al borde side ("left" o "right"): el pliegue o su sombra.
    None si pasan de limit: es fondo del dibujo, no pliegue."""
    paper, dark = _profile_line(tone.point(_PAPER), "x"), _profile_line(tone.point(_DARK), "x")
    if side == "right":
        paper, dark = paper[::-1], dark[::-1]
    k = 0
    while k < len(paper) and (paper[k] >= 252 or dark[k] >= 252):
        k += 1
    return k if k <= limit * len(paper) else None


def paper_level(histogram):
    """(tono del papel, parte de la imagen que ocupa): el pico de la mitad clara. 0 si hay blanco bien por encima: en un
    escaneo nada es más claro que el papel, así que ese gris es del dibujo (un mapa con letras blancas)."""
    total = sum(histogram) or 1
    peak = max(range(128, 256), key=lambda v: (sum(histogram[max(128, v - 3):v + 4]), v))
    if sum(histogram[peak + 30:]) > 0.01 * total:
        return peak, 0.0
    return peak, sum(histogram[max(0, peak - 12):peak + 13]) / total


def is_neutral(im):
    """Sin color de verdad: casi ningún píxel con color y sin tinte general (un papel amarillento es color)."""
    flat = raster.flatten(im)
    if flat.mode == "L":
        return True
    red, green, blue = flat.split()
    chroma = ImageChops.subtract(ImageChops.lighter(ImageChops.lighter(red, green), blue),
                                 ImageChops.darker(ImageChops.darker(red, green), blue)).histogram()
    total = sum(chroma)
    strong = sum(chroma[28:])
    return strong <= max(4, total // 20000) and sum(v * n for v, n in enumerate(chroma)) / total < 4


def has_pure_white(histogram):
    """El papel ya es blanco, puro o casi (250, tras comprimirlo): un dibujo digital o un escaneo ya limpio. Sus grises
    claros son del dibujo, no el dorso (el papel escaneado no pasa de 247)."""
    return sum(histogram[254:]) > 0.05 * sum(histogram) or paper_level(histogram)[0] >= 248


def _bleed_score(tone):
    histogram = tone.histogram()
    paper, share = paper_level(histogram)
    if share < 0.2 or has_pure_white(histogram):  # sin papel a la vista (una lámina a sangre) o ya limpio
        return 0.0
    light = sum(histogram[max(0, paper - 90):])
    return round(sum(histogram[max(0, paper - 90):max(0, paper - 13)]) / max(1, light), 3)


def _phash(tone):
    """Dos huellas de gradiente (horizontal y vertical) de la imagen sin sus márgenes: el tamaño, la compresión y el
    recorte del margen no la cambian."""
    left, top, right, bottom = dark_edges(tone)
    inner = tone.crop((left, top, tone.width - right, tone.height - bottom))
    inner = inner.crop(ink_box(inner) or (0, 0, *inner.size))
    bits = 0
    for size, step in (((9, 8), 1), ((8, 9), 8)):
        small = inner.resize(size, Image.Resampling.BOX).tobytes()
        for y in range(8):
            for x in range(8):
                at = y * size[0] + x
                bits = bits << 1 | (small[at + step] > small[at] + 2)  # +2: el ruido en lo liso no cuenta
    return f"{bits:032x}"


def phash_distance(a, b):
    """Bits distintos (0-128) entre dos huellas: hasta unos 12 es la misma imagen."""
    return (int(a, 16) ^ int(b, 16)).bit_count()


@functools.lru_cache(maxsize=128)  # «Ilustraciones…» lo pregunta en cada fila que se elige
def inspect_image(data):
    """Perfil de una imagen. ArtworkError si es ilegible o pasa de MAX_IMAGE_PIXELS (se sabe por la cabecera)."""
    source = raster.open_image(data)
    width, height = source.size
    channels = len(source.getbands()) - raster.has_alpha(source) if source.mode != "P" else 3
    im = raster.load(data, (PROFILE_SIDE, PROFILE_SIDE))
    scale = PROFILE_SIDE / min(im.size)
    if scale < 1:
        im = im.resize((round(im.width * scale), round(im.height * scale)), Image.Resampling.BOX, reducing_gap=2.0)
    tone = raster.gray(im)
    box = ink_box(tone) or (0, 0, *tone.size)
    margin = max(box[0] / tone.width, 1 - box[2] / tone.width, box[1] / tone.height, 1 - box[3] / tone.height)
    return ImageProfile(
        width=width, height=height, format=source.format or "", bytes_size=len(data),
        has_alpha=raster.has_alpha(im), is_grayscale=is_neutral(im), is_wide=width > height * WIDE,
        has_white_margin=margin >= 0.015, has_dark_scan_border=any(dark_edges(tone)),
        bleed_through_score=_bleed_score(tone), effective_dpi_hint=round(height / PAGE_INCHES),
        phash=_phash(tone), channels=channels)


SAMPLES = 128  # puntos en que se compara el borde de una mitad con el de la otra


@functools.lru_cache(maxsize=128)
def _seams(data):
    """(ancho, alto, borde izquierdo, borde derecho): cada borde, SAMPLES colores tras el pliegue, o None si ahí hay
    margen y no dibujo."""
    source = raster.open_image(data)
    im = raster.flatten(raster.load(data, (800, 800))).convert("RGB")
    tone, thick, edges = im.convert("L"), max(1, round(im.width * 0.004)), []
    for side in ("left", "right"):
        skip = gutter(tone, side, 0.06)
        if skip is None:
            edges.append(None)
            continue
        skip += bool(skip)  # la columna a medias entre la franja y el dibujo falsea el color
        x0 = skip if side == "left" else im.width - skip - thick
        strip = im.crop((x0, 0, x0 + thick, im.height)).resize((1, SAMPLES), Image.Resampling.BOX).tobytes()
        edges.append([tuple(strip[k:k + 3]) for k in range(0, len(strip), 3)])
    return *source.size, *edges


def _correlation(a, b):
    """(correlación, menor desviación típica) de dos series."""
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    va, vb = sum((x - ma) ** 2 for x in a) / n, sum((y - mb) ** 2 for y in b) / n
    if va < 1e-6 or vb < 1e-6:
        return 0.0, 0.0
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / n / (va * vb) ** 0.5, min(va, vb) ** 0.5


def _detail(line, reach=6):
    """La serie sin sus cambios lentos: dos cielos degradados se parecen; los trazos que cruzan el pliegue, no."""
    return [v - sum(part) / len(part) for k, v in enumerate(line)
            for part in (line[max(0, k - reach):k + reach + 1],)]


def _affinity(a, b):
    """0-1: cuánto continúa el borde a en el b. 0 si no llega a parecer el mismo dibujo. Prueba desplazamientos de
    hasta un 3 % del alto: dos escaneos no quedan a la misma altura."""
    if a is None or b is None:
        return 0.0
    luma = lambda edge: [(299 * r + 587 * g + 114 * bl) / 1000 for r, g, bl in edge]  # noqa: E731
    la, lb = luma(a), luma(b)
    da, db, best = _detail(la), _detail(lb), 0.0
    for shift in range(-4, 5):
        cut_a = slice(max(0, shift), SAMPLES + min(0, shift))
        cut_b = slice(max(0, -shift), SAMPLES + min(0, -shift))
        pairs = list(zip(a[cut_a], b[cut_b]))
        gap = sum(abs(x - y) for p, q in pairs for x, y in zip(p, q)) / (3 * len(pairs))
        whole, spread = _correlation(la[cut_a], lb[cut_b])
        fine, energy = _correlation(da[cut_a], db[cut_b])
        # Umbrales medidos con 50 láminas dobles reales partidas y 123 parejas de láminas sueltas. Sin detalle
        # (energy) no se decide: dos páginas con la misma franja de adorno encajan en los dos sentidos.
        if spread < 8 or energy < 4 or gap > 30 or whole < 0.6 or fine < 0.3 or whole + fine < 1.1:
            continue
        best = max(best, 0.6 * whole + 0.4 * (1 - gap / 60))
    return round(best, 3)


def detect_split_spreads(blocks):
    """Parejas de ilustraciones seguidas (sin nada en medio) que parecen las dos mitades de una lámina doble: retratos
    del mismo alto (±3 %) cuyo dibujo sigue de un borde al otro. Se prueba el orden japonés (la primera es la mitad
    derecha) y el occidental. Es una propuesta: quien la usa la confirma."""
    found, k = [], 0
    while k + 1 < len(blocks):
        a, b = blocks[k], blocks[k + 1]
        if a.kind == b.kind == "image" and a.image and b.image and 0 <= b.page - a.page <= 2:
            try:
                wa, ha, left_a, right_a = _seams(a.image)
                wb, hb, left_b, right_b = _seams(b.image)
            except ArtworkError as e:
                LOG.info("Lámina partida: bloques %d y %d sin comparar: %s", k, k + 1, e)
                k += 1
                continue
            if (abs(ha - hb) <= 0.03 * max(ha, hb) and abs(wa - wb) <= 0.2 * max(wa, wb)
                    and ha > wa * 1.05 and hb > wb * 1.05):
                japanese, western = _affinity(left_a, right_b), _affinity(right_a, left_b)
                if max(japanese, western) > 0:
                    found.append(SpreadPair(k, k + 1, japanese >= western, max(japanese, western)))
                    k += 1  # la segunda mitad ya tiene pareja
        k += 1
    return found
