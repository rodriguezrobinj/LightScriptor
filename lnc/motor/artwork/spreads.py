"""Láminas dobles: coser dos mitades en una, partir una en dos páginas y girarla."""
from PIL import Image

from . import raster
from .analyze import gutter

TURNS = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}


def _common_mode(*images):
    """Las imágenes en un mismo modo: transparencia si alguna la tiene, gris solo si todas lo son."""
    alpha = any(raster.has_alpha(im) for im in images)
    plain = all(im.mode in ("L", "LA") for im in images)
    mode = ("LA" if plain else "RGBA") if alpha else "L" if plain else "RGB"
    return [im if im.mode == mode else im.convert(mode) for im in images]


def stitch_spread(first_data, second_data, *, rtl=True, trim_gutter=True, align_height=True):
    """Las dos mitades de una lámina en una sola imagen. rtl: orden japonés, la primera es la mitad derecha.
    trim_gutter quita la franja lisa (blanca o negra) del pliegue; align_height iguala el alto escalando, sin deformar
    (si no, la más baja va centrada sobre blanco). PNG si las dos lo son o hay transparencia; si no, JPEG."""
    halves = [raster.load(second_data), raster.load(first_data)] if rtl else [raster.load(first_data),
                                                                               raster.load(second_data)]
    left, right = _common_mode(*halves)
    if trim_gutter:
        left = left.crop((0, 0, left.width - (gutter(raster.gray(left), "right") or 0), left.height))
        right = right.crop((gutter(raster.gray(right), "left") or 0, 0, right.width, right.height))
    height = max(left.height, right.height)
    if align_height:
        left, right = (im if im.height == height else
                       im.resize((max(1, round(im.width * height / im.height)), height), Image.Resampling.LANCZOS)
                       for im in (left, right))
    raster.check_size(left.width + right.width, height)
    alpha = raster.has_alpha(left)
    whole = Image.new(left.mode, (left.width + right.width, height), {"L": 255, "RGB": (255, 255, 255)}.get(left.mode, 0))
    whole.paste(left, (0, (height - left.height) // 2))
    whole.paste(right, (left.width, (height - right.height) // 2))
    lossless = alpha or first_data[:8] == second_data[:8] == raster.PNG
    return raster.png(whole) if lossless else raster.jpeg(whole, 93)


def stitch_orders(first_data, second_data):
    """{rtl: lámina cosida} en los dos sentidos: la ventana deja elegir viendo el resultado."""
    return {rtl: stitch_spread(first_data, second_data, rtl=rtl) for rtl in (True, False)}


def _fold(im, limit=0.03):
    """(x0, x1) de la franja lisa del pliegue en el centro; sin ella, el centro exacto dos veces."""
    middle = im.width // 2
    reach = max(1, round(im.width * limit))
    tone = raster.gray(im)
    left = gutter(tone.crop((0, 0, middle, im.height)), "right", 1.0) or 0
    right = gutter(tone.crop((middle, 0, im.width, im.height)), "left", 1.0) or 0
    if left > reach or right > reach:  # liso más allá de un pliegue: es el fondo del dibujo
        return middle, middle
    return middle - left, middle + right


def split_spread(data, *, rtl=True, overlap_pct=0.0, trim_center=True, quality=90):
    """Una lámina doble en sus dos páginas, en orden de lectura (rtl: la derecha primero). overlap_pct: parte del
    ancho que repiten las dos, para que una cara en el centro salga entera en una (0.04 = 4 %). trim_center quita la
    franja lisa del pliegue; con solape no, porque el centro se ve en las dos."""
    im = raster.load(data)
    end, start = _fold(im) if trim_center and not overlap_pct else (im.width // 2,) * 2
    extra = round(im.width * max(0.0, min(overlap_pct, 0.5)) / 2)
    left = im.crop((0, 0, max(1, min(im.width, end + extra)), im.height))
    right = im.crop((min(im.width - 1, max(0, start - extra)), 0, im.width, im.height))
    return [raster.encode_like(half, data, quality) for half in ((right, left) if rtl else (left, right))]


def rotate_spread(data, degrees=90, quality=90):
    """La lámina girada a la derecha 90, 180 o 270 grados."""
    turn = TURNS.get(degrees % 360)
    if turn is None:
        if degrees % 360 == 0:
            return data
        raise raster.ArtworkError("Una lámina solo se gira de 90 en 90 grados.")
    return raster.encode_like(raster.load(data).transpose(turn), data, quality)
