"""Motor de ilustraciones (lnc/motor/artwork): perfil, láminas dobles, limpieza, presupuesto de peso, portadas y sus
acciones en «Ilustraciones…»."""
import io
import random
import struct
import zipfile
import zlib

import pymupdf
from PIL import Image, ImageDraw, ImageFilter, ImageStat

from lnc.motor import artwork, convert
from tests.helpers import visible_window

TMP = None


def _bytes(im, kind="JPEG", **options):
    out = io.BytesIO()
    im.save(out, kind, **({"quality": 92} | options if kind == "JPEG" else options))
    return out.getvalue()


def _open(data):
    im = Image.open(io.BytesIO(data))
    im.load()
    return im


def _drawing(width, height, seed=1, mode="RGB", back="white"):
    """Dibujo a línea: trazos negros que llegan a los bordes y manchas grises."""
    rng, im = random.Random(seed), Image.new(mode, (width, height), back)
    draw = ImageDraw.Draw(im)
    for _ in range(14):
        tone = rng.randrange(90, 200)
        x, y = rng.randrange(width), rng.randrange(height)
        draw.ellipse((x, y, x + width // 6, y + height // 9), fill=(tone,) * 3 if mode == "RGB" else tone)
    for _ in range(40):
        points = [(rng.randrange(-20, width + 20), rng.randrange(height)) for _ in range(3)]
        draw.line(points, fill=(0, 0, 0) if mode == "RGB" else 0, width=rng.randrange(4, 16))
    return im


def _painting(width, height, seed=1):
    """Lámina a color con detalle, que un JPEG no puede comprimir a nada."""
    rng = random.Random(seed)
    noise = Image.frombytes("RGB", (width // 40, height // 40), rng.randbytes((width // 40) * (height // 40) * 3))
    im = noise.resize((width, height), Image.Resampling.BICUBIC)
    draw = ImageDraw.Draw(im)
    for _ in range(12):
        x, y = rng.randrange(width), rng.randrange(height)
        draw.rectangle((x, y, x + width // 5, y + height // 6), fill=tuple(rng.randrange(256) for _ in range(3)))
    return im


def _bomb(w, h):
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))  # noqa: E731
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 1, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\0" * 100)) + chunk(b"IEND", b""))


def _rejected(work, *args):
    try:
        work(*args)
    except artwork.ArtworkError as e:
        return str(e)
    return ""


def test_artwork_inspect_tells_color_from_gray_and_finds_margins():
    drawing = _drawing(800, 1200)
    color, false_rgb, gray = (artwork.inspect_image(_bytes(im)) for im in (
        _painting(800, 1200), drawing, drawing.convert("L")))
    assert (color.tone, false_rgb.tone, gray.tone) == ("Color", "B&N en RGB", "Escala de grises"), (color, false_rgb, gray)
    assert false_rgb.is_false_rgb and not gray.is_false_rgb and not color.is_grayscale
    # un detalle pequeño de color, o un papel amarillento, es color: pasarla a gris se notaría
    seal = drawing.copy()
    ImageDraw.Draw(seal).ellipse((700, 1100, 730, 1130), fill=(200, 20, 20))
    assert not artwork.inspect_image(_bytes(seal)).is_grayscale
    assert not artwork.inspect_image(_bytes(Image.composite(drawing, Image.new("RGB", drawing.size, (240, 228, 190)),
                                                            drawing.convert("L").point(lambda v: 255 * (v < 128))))
                                     ).is_grayscale
    dark = Image.new("RGB", (800, 1200), (120, 130, 125))  # sin márgenes
    framed = Image.new("RGB", (900, 1300), "white")
    framed.paste(dark, (50, 50))
    scanned = Image.new("RGB", (812, 1200), "black")  # el filo negro de la tapa del escáner, a la izquierda
    scanned.paste(dark, (12, 0))
    night = Image.new("RGB", (800, 1200), (5, 5, 10))  # noche dibujada: no es un filo
    night.paste((200, 200, 160), (300, 300, 500, 500))
    marks = [(p.has_white_margin, p.has_dark_scan_border) for p in
             (artwork.inspect_image(_bytes(im)) for im in (dark, framed, scanned, night))]
    assert marks == [(False, False), (True, False), (False, True), (False, False)], marks
    wide = artwork.inspect_image(_bytes(_painting(1500, 1000), "PNG"))
    assert (wide.is_wide, wide.format, wide.width, wide.height) == (True, "PNG", 1500, 1000) and not color.is_wide, wide
    assert 190 <= color.effective_dpi_hint <= 220, color.effective_dpi_hint  # 1200 px en los 148 mm de un bunko


def test_artwork_refuses_decompression_bombs_and_broken_images():
    bomb = _bomb(20000, 20000)
    small_bomb = _bomb(9000, 9000)  # 81 millones: Pillow la abriría, pero pasa de MAX_IMAGE_PIXELS
    works = (artwork.inspect_image, artwork.auto_trim, artwork.clean_bw_illustration, artwork.optimize_for_eink,
             artwork.split_spread, artwork.rotate_spread, lambda d: artwork.stitch_spread(d, d),
             lambda d: artwork.shrink(d, 1400), artwork.crop_cover_2_3)
    for data in (bomb, small_bomb):
        told = [_rejected(work, data) for work in works]
        assert all("demasiado grande" in text for text in told), told
    assert _rejected(artwork.inspect_image, b"no es una imagen"), "ilegible"
    assert _rejected(artwork.clean_bw_illustration, _bytes(_painting(400, 600))[:2000]), "truncada"
    # en el lote no tumba a las demás: sale tal cual
    images, report = artwork.fit_size_budget(b"", {"mala": b"no es una imagen", "bomba": bomb}, target_mb=1)
    assert images == {"mala": b"no es una imagen", "bomba": bomb} and report.fits, report
    whole = _bytes(_painting(400, 600))
    images, report = artwork.fit_size_budget(whole[:2000], {"mala": b"no es una imagen", "buena": whole}, target_mb=0.001)
    assert report.unreadable == ["cover", "mala"] and images["cover"] == whole[:2000], report
    assert artwork.auto_color_to_gray(bomb) == bomb


def test_artwork_phash_survives_compression_size_and_margins():
    art = _painting(800, 1200, 3)
    framed = Image.new("RGB", (900, 1340), "white")
    framed.paste(art, (60, 40))
    marks = [artwork.inspect_image(data).phash for data in (
        _bytes(art), _bytes(art.resize((400, 600)), quality=40), _bytes(framed), _bytes(_painting(800, 1200, 4)))]
    near = [artwork.phash_distance(marks[0], mark) for mark in marks[1:]]
    assert near[0] <= 12 and near[1] <= 12 and near[2] > 30, near


def _halves(whole, gutter=0, color="white", drop=0):
    """(mitad izquierda, mitad derecha) de una lámina, con una franja en el pliegue y la derecha algo más baja."""
    middle = whole.width // 2
    left, right = whole.crop((0, 0, middle, whole.height)), whole.crop((middle, 0, whole.width, whole.height))
    out = []
    for im, at in ((left, 0), (right, gutter)):
        page = Image.new("RGB", (im.width + gutter, im.height), color)
        page.paste(im, (at, 0))
        out.append(page)
    if drop:
        out[1] = out[1].resize((round(out[1].width * (1 - drop)), round(out[1].height * (1 - drop))),
                               Image.Resampling.LANCZOS)
    return out


def _pages(*images):
    return [convert.Block("image", n, image=_bytes(im)) for n, im in enumerate(images, 1)]


def test_artwork_split_spreads_are_found_and_stitched_in_both_orders():
    for whole in (_painting(1600, 1150, 7), _drawing(1600, 1150, 7)):
        left, right = _halves(whole, gutter=18, drop=0.02)
        for first, second, rtl in ((right, left, True), (left, right, False)):
            pages = _pages(first, second)
            pairs = artwork.detect_split_spreads([convert.Block("p", 1, "Antes."), *pages])
            assert [(p.first, p.second, p.rtl) for p in pairs] == [(1, 2, rtl)], pairs
            joined = _open(artwork.stitch_spread(pages[0].image, pages[1].image, rtl=rtl))
            assert joined.height == 1150 and abs(joined.width - 1600) <= 12, joined.size
            # cada mitad en su sitio y sin franja en medio: casi igual que la lámina entera
            rest = Image.blend(whole, joined.resize(whole.size), 0.5)
            for box in ((100, 100, 700, 1050), (900, 100, 1500, 1050)):
                a, b = (im.crop(box).resize((12, 12), Image.Resampling.BOX).convert("L").tobytes() for im in (whole, rest))
                assert max(abs(x - y) for x, y in zip(a, b)) < 14, box
            seam = joined.convert("L").crop((joined.width // 2 - 9, 0, joined.width // 2 + 9, 1150))
            blank = [v for v in seam.point(lambda v: 255 * (v > 245)).resize((18, 1), Image.Resampling.BOX).tobytes()]
            assert max(blank) < 250, ("queda pliegue", blank)
    kept = _open(artwork.stitch_spread(pages[0].image, pages[1].image, rtl=False, trim_gutter=False, align_height=False))
    assert kept.size == (left.width + right.width, 1150), kept.size


def test_artwork_unrelated_pictures_are_not_a_spread():
    a, b = _painting(800, 1150, 1), _painting(800, 1150, 2)
    left, right = _halves(_painting(1600, 1150, 7))
    sky = Image.linear_gradient("L").resize((800, 1150))
    figure = lambda x: Image.composite(Image.new("RGB", (800, 1150), "black"), Image.new("RGB", (800, 1150), "white"),  # noqa: E731
                                       _drawing(500, 800, x, "L").point(lambda v: 255 * (v < 128)).resize((800, 1150))
                                       .crop((120, 120, 680, 1030)).resize((800, 1150)))
    framed = Image.new("RGB", (1000, 1350), "white")
    framed.paste(a, (100, 100))
    none = [
        _pages(a, b),                                             # dos láminas distintas
        _pages(_drawing(800, 1150, 1), _drawing(800, 1150, 2)),   # dos dibujos a línea
        _pages(figure(1), figure(2)),
        _pages(framed, framed),                                   # con margen alrededor: cada una es entera
        _pages(right, left.resize((800, 1000))),                  # otro alto
        [_pages(right)[0], convert.Block("p", 1, "Texto."), _pages(left)[0]],  # texto en medio
        _pages(Image.new("RGB", (800, 1150), "white"), Image.new("RGB", (800, 1150), "white")),
    ]
    found = [artwork.detect_split_spreads(blocks) for blocks in none]
    assert found == [[]] * len(none), found
    assert sky.size == (800, 1150)


def test_artwork_split_overlap_order_and_rotation():
    whole = Image.new("RGB", (1000, 600), (200, 30, 30))
    whole.paste((30, 30, 200), (500, 0, 1000, 600))
    data = _bytes(whole)
    japanese, western = artwork.split_spread(data), artwork.split_spread(data, rtl=False)
    colors = [[_open(part).getpixel((250, 300))[0] > 128 for part in parts] for parts in (japanese, western)]
    assert colors == [[False, True], [True, False]], colors
    assert [_open(part).size for part in artwork.split_spread(data, overlap_pct=0.1)] == [(550, 600)] * 2
    folded = whole.copy()
    folded.paste("white", (490, 0, 510, 600))  # pliegue blanco: fuera de las dos mitades
    assert [_open(part).size for part in artwork.split_spread(_bytes(folded, "PNG"))] == [(490, 600)] * 2
    clear = _bytes(whole.convert("RGBA"), "PNG")
    turned = _open(artwork.rotate_spread(clear))
    assert turned.format == "PNG" and turned.size == (600, 1000) and turned.getpixel((300, 100))[0] == 200, turned
    assert artwork.rotate_spread(data, 0) == data and _rejected(artwork.rotate_spread, data, 45)


def _scan(width=1000, height=1450):
    """Una ilustración a línea escaneada: papel gris amarillento, el dorso que se transparenta y ruido.
    Devuelve (imagen, máscara de tinta, máscara del dorso lejos de la tinta)."""
    ink = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(ink)
    for n in range(9):
        draw.line((80 + 45 * n, 100, 120 + 45 * n, 640), fill=12, width=1 + n % 4)  # del trazo fino al grueso
    draw.rectangle((90, 760, 420, 1300), fill=15)
    back = Image.new("L", (width, height), 255)
    ghost = ImageDraw.Draw(back)
    for n in range(12):
        ghost.rectangle((560, 90 + 105 * n, 940, 140 + 105 * n), fill=0)
    back = back.filter(ImageFilter.GaussianBlur(4))
    noise = Image.effect_noise((width, height), 9)
    rows = []
    for paper in (222, 214, 190):  # amarillento
        page = Image.new("L", (width, height), paper)
        page = Image.composite(page, page.point(lambda v: v - 38), back)
        page = Image.blend(page, noise, 0.06)
        rows.append(Image.composite(page, ink, ink.point(lambda v: 255 * (v > 128))))
    return Image.merge("RGB", rows), ink.point(lambda v: 255 * (v < 128)), back.point(lambda v: 255 * (v < 40))


def test_artwork_clean_whitens_paper_and_bleed_and_keeps_the_ink():
    scan, ink, ghost = _scan()
    data = _bytes(scan)
    before = artwork.inspect_image(data)
    out = artwork.clean_bw_illustration(data)
    clean = _open(out)
    assert out[:3] == b"\xff\xd8\xff" and clean.mode == "L" and clean.size == scan.size and len(out) < len(data), (
        clean, len(out), len(data))
    mean = lambda im, mask: sum(v * n for v, n in enumerate(im.histogram(mask))) / sum(mask.histogram()[128:])  # noqa: E731
    paper = Image.new("L", scan.size, 0)
    paper.paste(255, (450, 700, 540, 1400))
    was = scan.convert("L")
    tones = {name: (round(mean(was, mask)), round(mean(clean, mask))) for name, mask in
             (("papel", paper), ("dorso", ghost), ("tinta", ink))}
    assert tones["papel"][1] >= 253 and tones["dorso"][0] < 185 and tones["dorso"][1] >= 252, tones
    assert tones["tinta"][1] < 25, tones
    # el trazo de un píxel sigue siendo negro, no gris
    thin = clean.crop((78, 300, 112, 301)).getextrema()[0]
    assert thin < 60, thin
    assert before.bleed_through_score > 0.15 > artwork.inspect_image(out).bleed_through_score, before
    assert _open(artwork.clean_bw_illustration(data, reduce_bleed=False)).getpixel((750, 115)) < 252, "el dorso, solo si se pide"


def test_artwork_clean_keeps_shading_and_descreens_halftone():
    """El sombreado de trama (puntos de tinta) no se toma por dorso transparentado; descreen lo alisa y pesa menos."""
    dots = Image.new("L", (900, 1200), 250)
    draw = ImageDraw.Draw(dots)
    for y in range(200, 1000, 6):
        for x in range(100, 800, 6):
            draw.ellipse((x, y, x + 2, y + 2), fill=10)
    draw.line((60, 60, 860, 60), fill=0, width=3)
    data = _bytes(dots.convert("RGB"), quality=95)
    zone = (200, 300, 700, 900)
    tone = lambda im: im.crop(zone).resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))  # noqa: E731
    plain, smooth = _open(artwork.clean_bw_illustration(data)), _open(artwork.clean_bw_illustration(data, descreen=True))
    assert abs(tone(plain) - tone(dots)) < 25 and abs(tone(smooth) - tone(dots)) < 40, (tone(dots), tone(plain), tone(smooth))
    contrast = [ImageStat.Stat(im.crop(zone)).stddev[0] for im in (plain, smooth)]
    assert contrast[1] < 0.6 * contrast[0], contrast
    assert smooth.getpixel((400, 61)) < 40, "la línea sigue negra"
    # Un dibujo digital de papel casi blanco (Devidan 2): su gris liso es pelo o ropa, no el dorso
    drawn = Image.new("L", (900, 1200), 250)
    ImageDraw.Draw(drawn).rectangle((150, 300, 750, 900), fill=190)
    ImageDraw.Draw(drawn).rectangle((60, 60, 860, 120), fill=0)
    assert _open(artwork.clean_bw_illustration(_bytes(drawn))).getpixel((450, 600)) < 230, "el gris liso se queda"
    assert len(artwork.clean_bw_illustration(data, descreen=True)) < len(artwork.clean_bw_illustration(data))
    # Una página de texto (Eminence 7) o rayada (Strange Grief 2) no tiene trama: suavizarla la desenfocaba
    page = Image.new("L", (900, 1200), 231)
    draw = ImageDraw.Draw(page)
    for y in range(80, 560, 24):
        draw.text((80, y), "Operating as the Mitsugoshi Company, we secured the succession " * 2, fill=20, font_size=17)
    for n in range(40):  # a mano: ni juntas ni a la misma distancia
        draw.line((100 + 17 * n + 5 * (n % 3), 640, 40 + 17 * n, 1100), fill=10, width=3)
    page = _bytes(page)
    assert artwork.clean_bw_illustration(page, descreen=True) == artwork.clean_bw_illustration(page)
    # Un mapa gris con letras blancas (Farming Life 1): su fondo no es papel, y al aclararlo se borraban
    chart = Image.new("L", (900, 1200), 187)
    draw = ImageDraw.Draw(chart)
    draw.rectangle((100, 700, 800, 1100), outline=20, width=4)
    draw.text((120, 200), "Chapter 3", fill=255, font_size=130)
    letters = _open(artwork.clean_bw_illustration(_bytes(chart))).crop((100, 180, 800, 360)).getextrema()
    assert letters[1] - letters[0] > 50, letters


def test_artwork_trim_removes_paper_and_scanner_edges_only():
    art = _painting(700, 1000, 5)
    page = Image.new("RGB", (800, 1100), "white")
    page.paste(art, (50, 50))
    page.paste("black", (0, 0, 8, 1100))  # filo de la tapa por fuera del margen
    trimmed = _open(artwork.auto_trim(_bytes(page, "PNG")))
    assert trimmed.size == (700, 1000) and trimmed.format == "PNG", trimmed
    kept = _open(artwork.auto_trim(_bytes(page, "PNG"), trim_dark=False)).size
    assert kept[0] > 740, kept  # sin quitar el filo, el margen de ese lado no llega al borde
    lonely = Image.new("RGB", (800, 1100), "white")  # un adorno en medio de la página: el blanco es suyo
    lonely.paste("navy", (350, 500, 450, 600))
    night = Image.new("RGB", (800, 1100), (4, 4, 8))
    night.paste("white", (300, 300, 500, 500))
    framed = art.copy()  # el marco fino del propio dibujo, igual por los cuatro lados, no es el filo del escáner
    ImageDraw.Draw(framed).rectangle((0, 0, 699, 999), outline="black", width=5)
    for data in (_bytes(lonely), _bytes(night), _bytes(art), _bytes(framed)):
        assert artwork.auto_trim(data) == data
    page = Image.new("RGB", (760, 1040), "white")
    page.paste(framed, (30, 40))  # el marco llega abajo al borde de la hoja: ese lado también es suyo
    assert _open(artwork.auto_trim(_bytes(page, "PNG"))).size == (700, 1000)


def test_artwork_gray_eink_and_recipes():
    drawing = _drawing(900, 1300, 9)
    data = _bytes(drawing)
    gray = artwork.auto_color_to_gray(data)
    apart = [abs(a - b) for a, b in zip(_open(gray).tobytes(), _open(data).convert("L").tobytes())]
    assert _open(gray).mode == "L" and len(gray) < len(data) and max(apart) <= 8, (len(gray), len(data), max(apart))
    color = _bytes(_painting(600, 900))
    assert artwork.auto_color_to_gray(color) == color and artwork.auto_color_to_gray(gray) == gray
    clear = drawing.convert("RGBA")
    clear.putalpha(Image.linear_gradient("L").resize(clear.size))
    assert _open(artwork.auto_color_to_gray(_bytes(clear, "PNG"))).mode == "LA"
    ink = _open(artwork.optimize_for_eink(color))
    dithered = _open(artwork.optimize_for_eink(color, dither=True))
    assert (ink.mode, ink.format, dithered.mode, dithered.format) == ("L", "JPEG", "L", "PNG"), (ink, dithered)
    assert {v for v, n in enumerate(dithered.histogram()) if n} <= {v * 17 for v in range(16)}
    curve = artwork.EINK_CURVE
    assert curve[0] == 0 and curve[255] == 255 and curve == sorted(curve) and curve[24] > 24 and curve[128] < 128, curve
    # una receta parte siempre de la original: repetirla no degrada
    scan = _bytes(_scan()[0])
    recipe = [["trim", {}], ["clean_bw", {"descreen": True}]]
    once = artwork.apply_recipe(scan, recipe)
    assert artwork.apply_recipes([(4, scan, recipe)]) == [(4, once)] and artwork.apply_recipe(scan, []) == scan
    assert _rejected(artwork.apply_recipe, scan, [["borrar", {}]])


def _heavy_book():
    """Portada, una lámina a color y otra en blanco y negro guardada en RGB, con grano de escáner."""
    def grainy(im):
        return Image.blend(im, Image.effect_noise(im.size, 60).convert("RGB"), 0.3)

    size = (800, 1120)  # más que min_dim: si no, el presupuesto no reduciría ninguna
    cover, color, gray = (_bytes(grainy(im), quality=96) for im in (
        _painting(*size, 1), _painting(*size, 2), _drawing(*size, 4)))
    return cover, {"c0": color, "g0": gray}


def test_artwork_budget_fits_and_spares_cover_and_color():
    cover, images = _heavy_book()
    before = len(cover) + sum(map(len, images.values()))
    overhead = 200_000
    ticks = []
    loose, report = artwork.fit_size_budget(cover, images, target_mb=before / 1e6 + 1, overhead_bytes=overhead)
    assert report.fits and all(s.quality is None for s in report.per_image_stats), report
    assert all(_open(loose[name]).size == _open(data).size for name, data in images.items()), "si cabe, no se reduce"
    minimum = artwork.fit_size_budget(cover, images, target_mb=0.1, overhead_bytes=overhead)[1]
    assert not minimum.fits and minimum.target_bytes == 100_000, minimum
    assert all(s.quality == 68 and max(s.width, s.height) == 1000 for s in minimum.per_image_stats), minimum
    target = (minimum.total_bytes + 0.15 * (report.total_bytes - minimum.total_bytes)) / 1e6
    out, report = artwork.fit_size_budget(cover, images, target_mb=target, overhead_bytes=overhead,
                                          progress=lambda done, total: ticks.append((done, total)))
    assert report.fits and report.after_bytes + overhead <= target * 1e6, report
    assert set(out) == {"cover", *images} and report.before_bytes == before, report
    assert report.after_bytes == sum(map(len, out.values())) and report.overhead_bytes == overhead
    stats = {s.name: s for s in report.per_image_stats}
    for name, s in stats.items():
        source = cover if name == "cover" else images[name]
        assert (s.before_bytes, s.after_bytes) == (len(source), len(out[name])) and s.after_bytes <= s.before_bytes, s
        assert (s.width, s.height) == _open(out[name]).size, s
    assert [stats[n].kind for n in ("cover", "c0", "g0")] == ["portada", "color", "b/n"], stats
    quality = lambda name: stats[name].quality or 100  # noqa: E731
    assert quality("cover") >= quality("c0") >= quality("g0") and quality("c0") > quality("g0"), stats
    assert stats["c0"].width > stats["g0"].width and _open(out["g0"]).mode == "L", stats
    assert ticks[-1][0] == ticks[-1][1] and all(a[0] <= b[0] for a, b in zip(ticks, ticks[1:])), ticks
    even = artwork.fit_size_budget(cover, images, target_mb=target, overhead_bytes=overhead, color_priority=False)[1]
    flat = {s.name: s.quality for s in even.per_image_stats}
    assert flat["c0"] == flat["g0"], flat
    # Un libro que ya cabe sale tal cual: comprimirlo otra vez tardaba segundos para nada
    (same, _), weight = artwork.limit_book(cover, images, (before + overhead) / 1e6, overhead)
    assert same == {"cover": cover, **images} and weight == before + overhead, weight
    # Un tope apenas por debajo de lo que pesa ya reducido: las de color no salen mejor que sin él a costa de las demás
    small = {name: _bytes(_open(data).resize((400, 560)), quality=96) for name, data in images.items()}
    small |= {f"g{n}": small["g0"] for n in range(1, 4)}
    _, usual = artwork.limit_book(b"", small, 100, 0, 550)
    (tight, _), _ = artwork.limit_book(b"", small, 0.95 * usual / 1e6, 0, 550)
    assert len(tight["c0"]) <= len(artwork.shrink(small["c0"], 550)), (len(tight["c0"]), usual)


def test_artwork_budget_keeps_formats_and_reaches_both_epub_writers():
    """write_epub(size_budget_mb): el archivo entero cabe, la imagen conserva el tipo que dice el manifiesto y el EPUB
    vale; también con un EPUB de entrada. Con «Reducir», el blanco y negro en RGB sale en un canal y una lámina CMYK de
    imprenta, en RGB."""
    cover, images = _heavy_book()
    clear = _painting(400, 1120, 8).convert("RGBA")
    clear.putalpha(200)
    pictures = [*images.values(), _bytes(clear, "PNG"), _bytes(_drawing(700, 1400, 11), "PNG"),
                _bytes(_painting(700, 1500, 12).convert("CMYK"))]
    book = convert.Book("Libro", "", cover, [convert.Block("heading", 1, "Cap 1"), convert.Block("p", 1, "Texto."),
                                             *(convert.Block("image", 2, image=data) for data in pictures)], [0])
    whole, small, again = TMP / "peso-entero.epub", TMP / "peso-justo.epub", TMP / "peso-otra-vez.epub"
    convert.write_epub(book, [(0, "Cap 1")], whole, font="Bitter")
    limit = whole.stat().st_size * 0.5 / 1e6
    convert.write_epub(book, [(0, "Cap 1")], small, font="Bitter", size_budget_mb=limit)
    opened = convert.analyze(whole)
    convert.write_epub(opened, [(k, "Cap 1") for k in opened.candidates], again, size_budget_mb=limit)
    for path in (small, again):
        assert path.stat().st_size <= limit * 1e6, (path.name, path.stat().st_size, limit)
        assert not convert.check_epub(path), convert.check_epub(path)
        with zipfile.ZipFile(path) as z:
            kinds = {n: _open(z.read(n)).format for n in z.namelist() if n.lower().endswith((".jpg", ".png"))}
        assert all(kind == ("PNG" if n.endswith("png") else "JPEG") for n, kind in kinds.items()), kinds
    shrunk = TMP / "peso-reducido.epub"
    convert.write_epub(book, [(0, "Cap 1")], shrunk, shrink=True)
    with zipfile.ZipFile(shrunk) as z:
        names = [n for n in z.namelist() if n.startswith("OEBPS/img/")]
        modes = [_open(z.read(n)).mode for n in names]
        types = {n: _open(z.read(n)).format for n in names}
    assert modes == ["RGB", "L", "RGBA", "L", "RGB"], modes
    assert all(kind == ("PNG" if n.endswith("png") else "JPEG") for n, kind in types.items()), types
    assert not convert.check_epub(shrunk), convert.check_epub(shrunk)


def test_artwork_budget_does_not_hold_every_attempt():
    """Guardaba todas las pruebas de cada lámina: con un libro de 300 se quedaba sin memoria."""
    import tracemalloc
    from unittest.mock import patch

    from lnc.motor.artwork import budget

    def encode(data, side, quality, gray=False):
        return picture + bytes(round(1_000_000 * (side / 1800) ** 2 * quality / 100))

    picture = _bytes(_drawing(60, 80), "PNG")
    images = {str(n): picture + bytes([n]) + bytes(1_000_000) for n in range(12)}
    with patch.object(budget, "_encode", encode), patch.object(budget, "_lossless", lambda data: data):
        tracemalloc.start()
        try:
            _, report = artwork.fit_size_budget(b"", images, target_mb=9.7)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    assert report.fits and peak < 3 * report.after_bytes, (peak, report.after_bytes)


def test_artwork_damaged_pictures_are_told_and_do_not_stop_the_book():
    """Con un límite de peso, una portada dañada dejaba sin EPUB; y una lámina cortada salía sin que nadie lo dijera.
    El aviso de que no cabe habla del archivo ya escrito, también en la ventana."""
    from lnc.sesion.conversion import _write_book_epub

    whole = _bytes(_painting(400, 600))
    book = convert.Book("Libro", "", b"\xff\xd8\xff y nada m\xc3\xa1s", [
        convert.Block("heading", 1, "Cap 1"), convert.Block("p", 1, "Texto."), convert.Block("image", 2, image=whole),
        convert.Block("image", 3, image=whole[:3000])], [0])
    out = TMP / "danada.epub"
    problems, _ = _write_book_epub(book, [(0, "Cap 1")], out, (), {"size_budget_mb": 0.001}, None)
    weight = f"{out.stat().st_size / 1e6:.2f}".replace(".", ",")
    assert problems[0].startswith(f"Pesa {weight} MB"), problems
    damaged = sorted(p.split(":")[0] for p in problems[1:] if "No se pudo leer la imagen" in p)
    assert len(damaged) == 2 and damaged[0] == "cover.jpg" and len(problems) == 3, problems
    book.cover = b"\x89PNG\r\n\x1a\n y nada"  # pasarla a JPEG paraba el libro
    problems, _ = _write_book_epub(book, [(0, "Cap 1")], out, (), {}, None)
    assert len(problems) == 2 and problems[0].startswith("cover.jpg"), problems
    report, _ = artwork.preview_budget(b"", {"a": whole, "b": book.cover}, 0.001, gray=True)
    assert report.unreadable == ["b"], report.unreadable


def test_artwork_covers_keep_text_inside_its_boxes():
    art = _painting(600, 900, 2)
    blocks = [convert.Block("image", 1, image=_bytes(_drawing(600, 900))),
              convert.Block("image", 2, image=_bytes(_painting(900, 600))), convert.Block("image", 3, image=_bytes(art))]
    short = convert.Book("La Torre", "Autora Uno", b"", blocks, [], series="Crónicas", volume="3", publisher="Grupo X")
    long = convert.Book("El extraordinariamente larguísimo título de una novela ligera " * 4, "Nombre Apellido " * 12, b"",
                        blocks, [], series="La serie con el nombre más largo del mundo " * 4, volume="12.5",
                        publisher="Grupo de traducción " * 6)
    assert artwork.cover_picture(short) == blocks[2].image, "la primera vertical en color"
    for book in (short, long):
        for style in artwork.COVER_STYLES:
            with pymupdf.open() as doc:
                page, placed = artwork.compose(doc, book, style)
                words = page.get_text("words")
                assert len(placed) >= 3 and words, (style, placed)
                for rect, text, size in placed:
                    assert page.rect.contains(rect) and size >= 11, (style, text, size)
                loose = [w[4] for w in words if not any(
                    r.x0 - 1 <= w[0] and w[2] <= r.x1 + 1 and r.y0 - 4 <= w[1] and w[3] <= r.y1 + 4 for r, _, _ in placed)]
                assert not loose, (style, loose)
            if book is short:
                im = _open(convert.text_cover(book, style))
                assert im.format == "JPEG" and im.size == (1200, 1800), (style, im)
    painted = _open(convert.text_cover(short, artwork.WITH_PICTURE)).crop((100, 400, 1100, 800)).convert("RGB")
    plain = _open(convert.text_cover(short, "Novela ligera")).crop((100, 400, 1100, 800)).convert("RGB")
    many, few = (len(set(im.resize((40, 16)).tobytes())) for im in (painted, plain))
    assert many > 2 * few, (many, few)  # la lámina se ve entre la banda y el título
    bare = convert.Book("Sin láminas", "", b"", [], [])
    assert convert.text_cover(bare, artwork.WITH_PICTURE) == convert.text_cover(bare, "Novela ligera")
    assert convert.COVER_STYLES[:4] == ("Clásico", "Oscuro", "Minimalista", "Fantasía")


def _here(window):
    """window.run hecho aquí mismo, sin proceso; apunta el nombre de cada trabajo."""
    ran = []

    def run(work, args, done, report=False, **options):
        ran.append(work.__name__)
        done(work(*args, progress=lambda *_: None) if report else work(*args))
        return True

    window.run = run
    return ran


def test_window_illustrations_join_clean_and_budget_with_undo():
    """«Ilustraciones…» → «Preparar»: une la pareja detectada, limpia desde la original y pone un límite de peso; cada
    cosa se deshace con un Ctrl+Z y se conserva al reabrir."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from lnc.sesion.review import book_data
    from lnc.ventana import app
    from lnc.ventana.rows import DROPPED, IMG

    left, right = _halves(_painting(1200, 860, 7), gutter=12)
    scan = _scan(600, 900)[0]
    for x in range(330, 560, 6):  # con un trozo de trama de puntos, para «suavizar la trama»
        for y in range(480, 860, 6):
            ImageDraw.Draw(scan).ellipse((x, y, x + 2, y + 2), fill="black")
    scan = _bytes(scan)
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("image", 1, image=_bytes(right)), B("image", 2, image=_bytes(left)),
              B("p", 2, "Texto."), B("image", 3, image=scan)]
    root, window = visible_window()
    try:
        window.show_book(convert.Book("Libro", "", b"", list(blocks), [0]))
        window.alts[convert.image_key(blocks[1].image)] = "La batalla"
        window.title_image_var.set(convert.image_key(blocks[2].image))
        ran = _here(window)
        window.images_dialog()
        root.update()
        dialog = window.images_window
        parts = dialog.parts
        listing = parts["list"]
        tags = [parts["tags"].text()]
        listing.setCurrentRow(2)
        tags.append(parts["tags"].text())
        assert "Color" in tags[0] and "mitad" in tags[0].lower(), tags
        assert "Color" in tags[1] or "B&N" in tags[1], tags

        # el diálogo de verdad: propone el orden detectado y devuelve el que se elige viéndolo; cancelar, nada
        def answer(work):
            QTimer.singleShot(0, lambda: work(QApplication.activeModalWidget()))
            return window.confirm_join(1, 2, {True: blocks[1].image, False: blocks[2].image}, True)

        assert answer(lambda win: win.parts["accept"]()) == blocks[1].image
        assert answer(lambda win: (win.parts["western"].setChecked(True), win.parts["accept"]())) == blocks[2].image
        assert answer(lambda win: win.reject()) is None

        # unir: la pareja se propone sola; el orden detectado es el japonés
        listing.setCurrentRow(0)
        asked = []
        window.confirm_join = lambda first, second, options, rtl, parent=None: asked.append((first, second, rtl)) or options[rtl]
        parts["join"]()
        assert asked == [(1, 2, True)] and ran == ["stitch_orders"], (asked, ran)
        joined = window.book.blocks[1].image
        kinds = [window.tree.set(i, "inc") for i in ("1", "2")]
        assert convert.is_wide(joined) and kinds == [IMG, DROPPED], kinds
        assert window.alts[convert.image_key(joined)] == "La batalla"
        assert window.title_image_var.get() == convert.image_key(joined)
        assert "Doble" in parts["tags"].text() and "unida" in parts["note"].text(), (parts["tags"].text(), parts["note"].text())
        said = window.tree.set("1", "title"), window.status.text()
        assert "doble" in said[0] and "Ctrl+Z" in said[1], said
        saved = app.json.loads(app.json.dumps(window.review_state()))
        fresh = convert.Book("Libro", "", b"", list(blocks), [0])
        app._replay(fresh, saved)
        app._plan(fresh, saved["rows"])
        assert fresh.blocks[1].image == joined and not fresh.blocks[2].keep, "al reabrir sigue unida"
        window.undo()
        assert [b.image for b in window.book.blocks] == [b.image for b in blocks]
        assert [window.tree.set(i, "inc") for i in ("1", "2")] == [IMG, IMG]
        assert window.title_image_var.get() == convert.image_key(blocks[2].image)
        # y nada sigue hablando de la lámina: ni la fila, ni la barra, ni el diálogo abierto
        said = window.tree.set("1", "title"), window.status.text(), parts["tags"].text(), parts["note"].text()
        assert "doble" not in said[0] and "Ctrl+Z" not in said[1] and "Doble" not in said[2] and not said[3], said

        # dos elegidas a mano valen aunque no se detecten; sin pareja, lo dice y no hace nada
        parts["fill"](2)
        parts["join"]()
        assert len(asked) == 1 and "seguidas" in parts["note"].text(), parts["note"].text()
        listing.item(1).setSelected(True)
        parts["join"]()
        assert asked[-1][:2] == (2, 4) and window.tree.set("4", "inc") == DROPPED, asked
        window.undo()

        # limpiar dos veces (la segunda, con la trama) sale igual que hacerlo una vez desde la original
        parts["fill"](2)
        window.confirm_image = lambda k, data, batch=False, parent=None: "replace"
        parts["clean"]()
        first = window.book.blocks[4].image
        parts["clean"](descreen=True)
        second = window.book.blocks[4].image
        assert first == artwork.clean_bw_illustration(scan) and second == artwork.clean_bw_illustration(scan, descreen=True)
        assert first != second
        # otra vez no cambia nada: lo dice, en vez de enseñar un antes y después iguales
        steps = len(window.history)
        window.confirm_image = lambda *_, **__: asked.append("iguales") or "replace"
        parts["clean"](descreen=True)
        assert (asked[-1] != "iguales" and len(window.history) == steps
                and "Ya estaba limpia" in parts["note"].text()), (asked[-1], parts["note"].text())
        saved = app.json.loads(app.json.dumps(window.review_state()))
        assert convert.image_key(second) in saved["art_recipes"], saved["art_recipes"]
        assert book_data(saved)["art_recipes"] == window.art_recipes
        window.undo()
        window.undo()
        assert window.book.blocks[4].image == scan

        # peso: el cálculo se ve antes de aplicar; aplicarlo es una opción del libro, las imágenes no cambian
        parts["optimize"]()
        root.update()
        weight = window.weight_window
        weight.parts["other"].setChecked(True)
        weight.parts["size"].setValue(1)
        weight.parts["measure"]()
        assert "MB" in weight.parts["result"].text() and ran[-1] == "preview_budget", weight.parts["result"].text()
        assert window.size_budget_var.get() == 0
        weight.parts["apply"]()
        assert window.size_budget_var.get() == 1 and window.write_options()["size_budget_mb"] == 1
        assert [b.image for b in window.book.blocks] == [b.image for b in blocks]
        window.undo()
        assert window.size_budget_var.get() == 0
    finally:
        window.close()
