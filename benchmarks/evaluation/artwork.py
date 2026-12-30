"""Ilustraciones: recortes que no se comen el dibujo, láminas dobles, huellas, peso y formatos raros."""
import io
import random

from PIL import Image, ImageDraw, ImageFilter

from benchmarks.core import family
from benchmarks.generators.books import picture
from benchmarks.generators.paper import grain


def encode(im, fmt="PNG", **options):
    out = io.BytesIO()
    im.save(out, fmt, **options)
    return out.getvalue()


def drawing(rng, size=(400, 560), color=True, frame=(110, 90, 130)):
    im = Image.open(io.BytesIO(picture(rng, size))).convert("RGB")
    draw = ImageDraw.Draw(im)
    draw.rectangle((0, 0, size[0] - 1, size[1] - 1), outline=frame, width=6)  # hasta el borde: sin margen propio
    return im if color else im.convert("L")


def near(a, b, limit=12):
    """Diferencia media por píxel entre dos imágenes del mismo tamaño."""
    from PIL import ImageChops, ImageStat
    return sum(ImageStat.Stat(ImageChops.difference(a.convert("RGB"), b.convert("RGB"))).mean) / 3 <= limit


@family("artwork", "margen", "media")
def margins(case):
    """El margen blanco del escaneo se quita y el dibujo queda entero."""
    from lnc.motor import artwork
    black = case.cycle("marco negro dibujado", (False, False, True))
    art = drawing(case.rng, color=case.pick("color", (True, False)), frame=(20, 20, 30) if black else (110, 90, 130))
    sides = [case.rng.randrange(0, 60) for _ in range(4)]
    paper = case.pick("papel", (255, 250, 246))
    page = Image.new(art.mode, (art.width + sides[0] + sides[2], art.height + sides[1] + sides[3]), paper if art.mode == "L" else (paper,) * 3)
    page.paste(art, (sides[0], sides[1]))
    data = encode(page)
    case.content(data)
    cut = Image.open(io.BytesIO(case.engine(artwork.auto_trim, data)))
    case.apply("márgenes", sides)
    case.count("recorte exacto (±2 px)", abs(cut.width - art.width) <= 2 and abs(cut.height - art.height) <= 2, 1)
    case.check("el dibujo queda entero", cut.width >= art.width - 2 and cut.height >= art.height - 2, art.size, cut.size, critical=True)


@family("artwork", "blanco-del-dibujo", "difícil")
def meaningful_white(case):
    """Una firma, una letra pequeña o una figura clara en el margen es dibujo: no se corta."""
    from lnc.motor import artwork
    r = case.rng
    page = Image.new("RGB", (600, 800), "white")
    box = [r.randrange(100, 200), r.randrange(150, 250), r.randrange(400, 480), r.randrange(500, 620)]
    page.paste(drawing(r, (box[2] - box[0], box[3] - box[1])), (box[0], box[1]))
    what = case.cycle("detalle", ("firma", "letra pequeña", "figura clara", "línea fina"))
    x, y = r.randrange(30, 60), r.choice((r.randrange(40, 100), r.randrange(700, 750)))
    draw = ImageDraw.Draw(page)
    if what == "firma":
        draw.line([(x + n * 4, y + r.randrange(12)) for n in range(12)], fill=(40, 40, 40), width=2)
    elif what == "letra pequeña":
        draw.text((x, y), "Fin de la primera parte", fill=(30, 30, 30))
    elif what == "figura clara":
        draw.ellipse((x, y, x + 40, y + 40), fill=(225, 230, 240))
    else:
        draw.line((x, y, x + 60, y), fill=(90, 90, 90), width=1)
    data = encode(page)
    case.content(data)
    cut = Image.open(io.BytesIO(case.engine(artwork.auto_trim, data)))
    from lnc.motor.artwork.analyze import ink_box
    ink = page.convert("L").point(lambda v: 255 if v < 240 else 0).getbbox()
    kept = cut.convert("L").point(lambda v: 255 if v < 240 else 0).getbbox()
    whole = kept and kept[2] - kept[0] >= ink[2] - ink[0] - 1 and kept[3] - kept[1] >= ink[3] - ink[1] - 1
    case.count("detalles del margen conservados", whole, 1)
    case.check(f"{what}: sigue ahí", whole, ink, f"{kept} de {cut.size}, {ink_box(page.convert('L'))}", critical=True)


@family("artwork", "lamina-doble", "difícil")
def spreads(case):
    """Dos mitades de la misma lámina se juntan en su orden; dos láminas distintas seguidas, no."""
    from lnc.motor import artwork, convert
    same = case.cycle("misma lámina", (True, False))
    rtl = case.pick("japonesa", (True, False))
    if same:
        whole = drawing(case.rng, (800, 560))
        halves = [whole.crop((400, 0, 800, 560)), whole.crop((0, 0, 400, 560))] if rtl else [whole.crop((0, 0, 400, 560)), whole.crop((400, 0, 800, 560))]
    else:
        halves = [drawing(case.rng), drawing(case.rng)]
    fmt = case.pick("formato", ("PNG", "JPEG"))
    data = [encode(h, fmt) for h in halves]
    case.content(*data)
    found = case.engine(artwork.detect_split_spreads, [convert.Block("image", n + 1, image=d) for n, d in enumerate(data)])
    case.count("láminas dobles: aciertos", bool(found) == same, 1)
    case.check("las junta" if same else "no las junta", bool(found) == same, same, found)
    if same and found:
        case.check("en su orden", found[0].rtl == rtl, rtl, found[0].rtl)
        joined = Image.open(io.BytesIO(artwork.stitch_spread(*data, rtl=rtl, trim_gutter=False)))
        case.check("cosida queda como era", joined.size == whole.size and near(joined, whole), whole.size, joined.size)


@family("artwork", "huella", "difícil")
def fingerprints(case):
    """La misma ilustración reescalada, comprimida o con otro margen es la misma; una casi igual (otra cara, otro cartel) no."""
    from lnc.motor import artwork
    from lnc.motor.artwork.analyze import phash_distance
    art = drawing(case.rng, (480, 680))
    what = case.cycle("cambio", ("reescalada", "JPEG 40", "margen", "gris", "otra", "espejo"))
    other = {"reescalada": lambda: art.resize((240, 340)), "margen": lambda: _padded(art), "gris": lambda: art.convert("L"),
             "otra": lambda: drawing(random.Random(case.n + 991), (480, 680)), "espejo": lambda: art.transpose(Image.Transpose.FLIP_LEFT_RIGHT)}
    b = encode(art, "JPEG", quality=40) if what == "JPEG 40" else encode(other[what]())
    a = encode(art)
    case.content(a, b)
    distance = phash_distance(case.engine(artwork.inspect_image, a).phash, artwork.inspect_image(b).phash)
    same = what not in ("otra", "espejo")
    case.value("distancia", distance)
    case.count("huella: aciertos", (distance <= 12) == same, 1)
    case.check("es la misma" if same else "es otra", (distance <= 12) == same, "≤ 12" if same else "> 12", distance)


def _padded(art):
    page = Image.new("RGB", (art.width + 60, art.height + 80), "white")
    page.paste(art, (25, 40))
    return page


@family("artwork", "formatos", "extrema")
def formats(case):
    """PNG de paleta y 16 bits, CMYK, transparencia, Exif girado, WebP, un píxel, lámina muy larga, cortada o ilegible: se
    procesa sin cambiarla de contenido o se dice que no se puede."""
    from lnc.motor import artwork
    r = case.rng
    art = drawing(r, (300, 420))
    kinds = {"paleta": lambda: encode(art.quantize(64)), "paleta con transparencia": lambda: encode(art.quantize(64), transparency=3),
             "16 bits": lambda: encode(art.convert("L").convert("I").point(lambda v: v * 256).convert("I;16")), "CMYK": lambda: encode(art.convert("CMYK"), "JPEG"),
             "RGBA": lambda: encode(_alpha(art)), "LA": lambda: encode(_alpha(art).convert("LA")), "WebP": lambda: encode(art, "WEBP", lossless=True),
             "girada por Exif": lambda: _exif(art), "un píxel": lambda: encode(Image.new("RGB", (1, 1), "red")),
             "larguísima": lambda: encode(art.resize((60, 6000))), "progresiva": lambda: encode(art, "JPEG", progressive=True),
             "cortada": lambda: encode(art, "JPEG")[:-900], "ilegible": lambda: b"\x89PNG\r\n\x1a\n" + r.randbytes(400), "vacía": lambda: b"",
             "GIF": lambda: encode(art.quantize(32), "GIF"), "BMP": lambda: encode(art, "BMP"), "TIFF": lambda: encode(art, "TIFF"),
             "perfil de color": lambda: encode(art, icc_profile=_profile())}
    what = case.cycle("formato", tuple(kinds))
    data = kinds[what]()
    case.content(data)
    action = case.pick("operación", ("trim", "gray", "shrink", "portable", "eink", "clean_bw"))
    run = {"trim": artwork.auto_trim, "gray": artwork.auto_color_to_gray, "shrink": lambda d: artwork.shrink(d, 200),
           "portable": artwork.raster.portable, "eink": artwork.optimize_for_eink, "clean_bw": artwork.clean_bw_illustration}[action]
    try:
        out = case.engine(run, data)
    except artwork.ArtworkError as e:
        case.check("solo se niega con lo ilegible, y lo dice", what in ("cortada", "ilegible", "vacía") and str(e), what, e)
        return
    if what in ("ilegible", "vacía"):
        case.check("lo ilegible no se convierte en otra cosa", out == data, "igual", len(out), critical=True)
        return
    if what == "cortada" and out == data:  # portable la deja como está: cambiarla es perder lo que aún se ve
        return
    result = Image.open(io.BytesIO(out))
    result.load()
    source = artwork.raster.load(data)
    case.check("sale una imagen legible", min(result.size) > 0, what, result.size, critical=True)
    if "transparen" in what or what in ("RGBA", "LA"):
        case.check("conserva la transparencia", artwork.raster.has_alpha(result) or "transparency" in result.info, what, result.mode, critical=True)
    if action in ("shrink", "portable") and what != "un píxel":
        small = artwork.raster.flatten(source).convert("RGB").resize(result.size, Image.Resampling.LANCZOS)
        case.check("se ve igual", near(artwork.raster.flatten(artwork.raster.load(out)).convert("RGB"), small, 14), "≤ 14 de diferencia", result.size)


def _alpha(art):
    mask = Image.new("L", art.size, 0)
    ImageDraw.Draw(mask).ellipse((20, 20, art.width - 20, art.height - 20), fill=255)
    out = art.convert("RGBA")
    out.putalpha(mask)
    return out


def _exif(art):
    exif = Image.Exif()
    exif[0x0112] = 6
    return encode(art, "JPEG", exif=exif)


def _profile():
    from PIL import ImageCms
    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


@family("artwork", "limpieza", "media")
def cleaning(case):
    """Trazo fino, trama y dorso transparentado: la limpieza blanquea el papel y no borra tinta."""
    from lnc.motor import artwork
    r = case.rng
    page = Image.new("L", (500, 700), case.pick("papel", (252, 236, 220)))
    draw = ImageDraw.Draw(page)
    lines = [((r.randrange(40, 460), r.randrange(40, 660)), (r.randrange(40, 460), r.randrange(40, 660))) for _ in range(18)]
    for a, b in lines:
        draw.line((a, b), fill=r.randrange(10, 60), width=r.choice((1, 2, 3)))
    if case.cycle("dorso", (True, False)):
        back = Image.new("L", page.size, 255)
        ImageDraw.Draw(back).ellipse((150, 200, 400, 500), fill=0)
        page = Image.composite(page, page.point(lambda v: round(v * 0.9)), back)
    if case.pick("borroso", (False, True)):
        page = page.filter(ImageFilter.GaussianBlur(0.6))
    data = encode(page, "PNG")
    case.content(data)
    out = Image.open(io.BytesIO(case.engine(artwork.clean_bw_illustration, data))).convert("L")
    kept = sum(min(out.getpixel((min(499, max(0, (a[0] + b[0]) // 2 + dx)), (a[1] + b[1]) // 2 + dy)) for dx in (-1, 0, 1) for dy in (-1, 0, 1)) < 150
               for a, b in lines)
    case.count("trazos conservados", kept, len(lines))
    case.check("no borra trazos", kept == len(lines), len(lines), kept, critical=True)
    case.check("el papel queda blanco", out.getpixel((5, 5)) >= 250, "≥ 250", out.getpixel((5, 5)))


@family("artwork", "peso", "media", weight=0.3)
def weight(case):
    """Un tope de peso para el libro: se cumple o se dice que no cabe, y ninguna ilustración desaparece ni cambia de forma."""
    from lnc.motor import artwork
    r = case.rng
    images = {f"i{n}": encode(Image.blend(drawing(r, (900, 1300)), grain(r, (900, 1300), 60).convert("RGB"), 0.25), "JPEG", quality=95) for n in range(case.pick("láminas", (2, 4)))}
    cover = encode(drawing(r, (900, 1350)), "JPEG", quality=95)
    whole = sum(map(len, images.values())) + len(cover)
    target = whole / 1e6 * case.pick("tope (parte del peso)", (0.8, 0.5, 0.2, 0.02))
    case.content(cover, *images.values(), target)
    (out, report), _ = case.engine(artwork.limit_book, cover, images, target)
    total = sum(map(len, out.values()))
    case.check("están todas", len(out) == len(images) + 1, len(images) + 1, len(out), critical=True)
    case.check("cabe o lo dice", report.fits == (total <= target * 1e6), f"{target:.2f} MB", f"{total / 1e6:.2f} MB, cabe: {report.fits}")
    for name, data in images.items():
        a, b = Image.open(io.BytesIO(data)).size, Image.open(io.BytesIO(out[name])).size
        case.check("misma proporción", abs(a[0] / a[1] - b[0] / b[1]) < 0.01, a, b)
