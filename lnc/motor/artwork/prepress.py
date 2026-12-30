"""Preprensa de las ilustraciones: recortar lo que dejó el escáner, limpiar el fondo y el dorso, gris para tinta
electrónica. Cada operación recibe bytes y devuelve bytes; una receta (apply_recipe) las repite siempre desde la
imagen original, para que limpiar dos veces no degrade dos veces."""
from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat

from . import lettering, raster
from .analyze import dark_edges, has_pure_white, ink_box, inspect_image, is_neutral, paper_level


def _smooth(t):
    t = min(1.0, max(0.0, t))
    return t * t * (3 - 2 * t)


def auto_trim(data, *, trim_dark=True, max_loss=0.35, quality=90):
    """Sin los márgenes blancos del escaneo ni los filos negros del escáner (trim_dark). La misma imagen si no hay nada
    que quitar o si se perdería más de max_loss de su superficie: entonces el blanco es parte del dibujo."""
    im = raster.load(data)
    if raster.has_alpha(im):  # recortada a mano: lo transparente no es margen
        return data
    tone, box = raster.gray(im), (0, 0, *im.size)
    for _ in range(4):  # el filo puede ir por fuera del margen o por dentro
        x0, y0, x1, y1 = box
        inner = tone.crop(box)
        # primero el blanco: un marco dibujado con un lado al borde de la hoja perdía ese lado, como si fuera un filo
        if (ink := ink_box(inner)) and ink != (0, 0, *inner.size):
            box = x0 + ink[0], y0 + ink[1], x0 + ink[2], y0 + ink[3]
        # por los cuatro lados y con el mismo grosor no es el filo del escáner: es el marco del dibujo
        elif trim_dark and any(cut := dark_edges(inner)) and not (0 < min(cut) and max(cut) <= min(cut) + 2):
            box = x0 + cut[0], y0 + cut[1], x1 - cut[2], y1 - cut[3]
        else:
            break
    x0, y0, x1, y1 = box
    if box == (0, 0, *im.size) or x1 <= x0 or y1 <= y0:
        return data
    if (x1 - x0) * (y1 - y0) < (1 - max_loss) * im.width * im.height:
        return data
    return raster.encode_like(im.crop(box), data, quality)


def _levels(histogram, black_point):
    """(tono de la tinta, tono del papel, hay papel a la vista). Sin papel (lámina a sangre), sus tonos extremos."""
    total, seen, ink = sum(histogram), 0, 0
    for ink, count in enumerate(histogram):
        seen += count
        if seen > total * black_point / 4:
            break
    paper, share = paper_level(histogram)
    if share < 0.2:
        seen = 0
        for paper in range(255, -1, -1):
            seen += histogram[paper]
            if seen > total * 0.005:
                break
    if paper - ink < 40:  # casi en blanco o casi lisa: no hay contraste que estirar
        ink, paper = 0, 255
    return ink, paper, share >= 0.2


def _curve(ink, paper, black_point, white_point):
    """Estira [ink, paper] a negro y blanco: hasta black_point del recorrido, negro; desde white_point, blanco."""
    reach = paper - ink
    low, high = ink + black_point * reach, ink + white_point * reach
    return [round(255 * min(1.0, max(0.0, (v - low) / (high - low)))) for v in range(256)]


def _near_ink(tone, limit):
    """Máscara (255 = cerca de un trazo de tinta) a un cuarto de tamaño y ampliada con bordes suaves."""
    ink = tone.point([255 if v < limit else 0 for v in range(256)]).reduce(4)
    near = ink.point([255 if v > 8 else 0 for v in range(256)]).filter(ImageFilter.MaxFilter(3))
    return near.filter(ImageFilter.GaussianBlur(1)).resize(tone.size, Image.Resampling.BILINEAR)


def _dot_screen(tone, smooth, ink, paper):
    """Dónde hay trama de puntos: máscara a un cuarto de tamaño, o None si no la hay. Las letras, el rayado y el grano de
    arena también saltan de un píxel a otro, pero no son puntos regulares: suavizarlos solo los desenfoca."""
    near, reach = ImageFilter.GaussianBlur(2), paper - ink
    # El tono medio de la zona no es ni papel ni negro…
    low, high = ink + 0.15 * reach, ink + 0.93 * reach
    zone = tone.reduce(4).filter(near).point([255 if low < v < high else 0 for v in range(256)])
    # y además salta de un píxel a otro: un sombreado digital es liso
    jumps = ImageChops.difference(tone, smooth).reduce(4).filter(near)
    zone = ImageChops.multiply(zone, jumps.point([255 if v > 0.08 * reach else 0 for v in range(256)]))
    # Un trazo suelto también da un tono medio a su alrededor: solo cuentan las zonas de más de unos 45 píxeles
    zone = zone.filter(ImageFilter.MinFilter(11)).filter(ImageFilter.MaxFilter(11))
    if not zone.getbbox():
        return None
    # Vistos de lejos, los puntos se funden en un gris liso y lo demás sigue marcado. En 46 novelas, lo que queda es del
    # 14 al 25 % en las tramas de puntos y del 29 % en adelante en todo lo demás
    far, around = tone.filter(ImageFilter.GaussianBlur(3)), ImageFilter.GaussianBlur(12)
    dots = ImageChops.difference(tone, far).reduce(4).filter(around)
    left = ImageChops.difference(far, tone.filter(ImageFilter.GaussianBlur(8))).reduce(4).filter(around)
    if ImageStat.Stat(left, zone).sum[0] > 0.28 * ImageStat.Stat(dots, zone).sum[0]:
        return None
    marked = ImageChops.subtract(left, dots.point([round(0.45 * v) for v in range(256)]))  # letras junto a la trama
    return ImageChops.multiply(zone, marked.point([0 if v else 255 for v in range(256)]))


def clean_bw_illustration(data, *, black_point=0.02, white_point=0.92, reduce_bleed=True, descreen=False):
    """Ilustración en blanco y negro lista para tinta: papel blanco, trazo negro y un solo canal. reduce_bleed borra
    lo que se transparenta del dorso: grises claros sin tinta cerca (los del sombreado la tienen). descreen suaviza los
    medios tonos, donde la trama hace moiré, y deja los trazos. JPEG en gris, o PNG con su transparencia."""
    im = raster.load(data)
    alpha = im.getchannel("A") if raster.has_alpha(im) else None
    tone = raster.gray(im)
    # De la original: al suavizar la trama, sus puntos ya no llegan a negro ni se verían como tinta cercana
    histogram = tone.histogram()
    source, (ink, paper, has_paper) = tone, _levels(histogram, black_point)
    if descreen:
        smooth = tone.filter(ImageFilter.GaussianBlur(1.6))
        zone = _dot_screen(tone, smooth, ink, paper)
        if zone:
            tone = Image.composite(smooth, tone, zone.filter(ImageFilter.GaussianBlur(1)).resize(
                tone.size, Image.Resampling.BILINEAR))
    clean = _curve(ink, paper, black_point, white_point)
    out = tone.point(clean)
    if reduce_bleed and has_paper and not has_pure_white(histogram):
        reach = paper - ink
        # Desde el 60 % del recorrido, cada vez más blanco: a partir del 78 % ya es papel
        lifted = [round(c + (255 - c) * _smooth(((v - ink) / reach - 0.6) / 0.18)) for v, c in enumerate(clean)]
        out = Image.composite(out, tone.point(lifted), _near_ink(source, ink + 0.45 * reach))
    if alpha is not None:
        return raster.png(Image.merge("LA", (out, alpha)), optimize=True)
    # Se pidió limpia: aunque no pese menos, va limpia; se baja la calidad solo si así pesa menos que la de antes
    result = raster.jpeg(out, 85)
    return result if len(result) < len(data) else min((result, raster.jpeg(out, 78)), key=len)


def _eink_tone(v):
    """Medios tonos un poco más oscuros (la tinta sale lavada) y sombras algo más abiertas: con 16 grises, lo que
    queda por debajo de 30 se empasta en un solo negro."""
    t = v / 255
    return round(255 * min(1.0, t ** 1.15 + 0.05 * _smooth(t / 0.12) * (1 - _smooth((t - 0.12) / 0.25))))


EINK_CURVE = [_eink_tone(v) for v in range(256)]


def optimize_for_eink(data, *, dither=False, quality=85):
    """Escala de grises para una pantalla de 16 tonos: contraste estirado y EINK_CURVE. JPEG de un canal; PNG con su
    transparencia, o si se pide dither (los 16 tonos ya tramados: el JPEG los rompería)."""
    im = raster.load(data)
    alpha = im.getchannel("A") if raster.has_alpha(im) else None
    tone = im.getchannel(0) if im.mode in ("L", "LA") else im.convert("L")
    tone = ImageOps.autocontrast(tone, cutoff=0.5).point(EINK_CURVE)
    if dither:
        palette = Image.new("P", (1, 1))
        palette.putpalette([level for v in range(16) for level in (v * 17,) * 3])
        tone = tone.convert("RGB").quantize(palette=palette, dither=Image.Dither.FLOYDSTEINBERG).convert("L")
    if alpha is not None:
        return raster.png(Image.merge("LA", (tone, alpha)))
    return raster.png(tone, optimize=True) if dither else raster.jpeg(tone, quality)


def auto_color_to_gray(data):
    """Una imagen en blanco y negro guardada en color, a un solo canal; la misma si tiene color, ya es gris o no gana
    peso. Un JPEG conserva su tabla de cuantización de luminancia: no pierde nada que se vea."""
    try:
        if not inspect_image(data).is_false_rgb:
            return data
        source, im = raster.open_image(data), raster.load(data)
    except raster.ArtworkError:  # ilegible: se queda como está
        return data
    if raster.has_alpha(im):
        out = raster.png(im.convert("LA"))
    elif source.format == "JPEG" and getattr(source, "quantization", None):
        out = raster.jpeg(im.convert("L"), qtables=[source.quantization[min(source.quantization)]])
    else:
        out = raster.encode_like(im.convert("L"), data)
    return out if len(out) < len(data) else data


# Sin cambiar de tamaño, comprimir otra vez pierde calidad: solo compensa si ahorra un 10 % y al menos 32 KB
WORTH, WORTH_BYTES = 0.9, 32_768


SHRINK_QUALITY = 75


def shrink(data, limit, quality=SHRINK_QUALITY):
    """Imagen más ligera: lado mayor de limit píxeles como mucho, un canal si no tiene color, y JPEG (PNG si tiene
    transparencia). La original si no gana nada."""
    size = raster.open_image(data).size
    scale = min(1.0, limit / max(size))
    im = raster.load(data, (size[0] * scale, size[1] * scale))
    if im.mode in ("RGB", "RGBA") and is_neutral(raster.fitted(im, 900)):
        im = im.convert("LA" if raster.has_alpha(im) else "L")
    im = raster.fitted(im, limit)
    small = raster.png(im) if raster.has_alpha(im) else raster.jpeg(im, quality)
    if len(small) < (len(data) if scale < 1 else min(len(data) * WORTH, len(data) - WORTH_BYTES)):
        return small
    gray = auto_color_to_gray(data)  # sin pérdida visible, pero un EPUB de entrada no se toca por unos bytes
    return gray if len(data) - len(gray) >= 4096 else data


OPERATIONS = {"trim": auto_trim, "clean_bw": clean_bw_illustration, "eink": optimize_for_eink,
              "gray": auto_color_to_gray, "lettering": lettering.apply}


def apply_recipe(original, recipe):
    """La imagen original con las operaciones de la receta [[nombre, {opciones}], …], en orden y siempre desde ella."""
    data = original
    for name, options in recipe:
        if name not in OPERATIONS:
            raise raster.ArtworkError(f"Operación desconocida en la receta: {name}")
        data = OPERATIONS[name](data, **options)
    return data


def apply_recipes(items, progress=None):
    """[(clave, imagen nueva)] de [(clave, original, receta)]: el lote de la ventana, en el proceso de trabajo."""
    out = []
    for n, (key, original, recipe) in enumerate(items, 1):
        out.append((key, apply_recipe(original, recipe)))
        if progress:
            progress(n, len(items))
    return out
