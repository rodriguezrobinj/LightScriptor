"""Reparto del peso del libro entre sus imágenes: que el EPUB quepa en un límite (el correo de Kindle) perdiendo lo
menos posible, y donde menos se nota."""
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field

from . import raster
from .analyze import inspect_image
from .prepress import SHRINK_QUALITY, auto_color_to_gray, optimize_for_eink, shrink
from .raster import ArtworkError

LOG = logging.getLogger("artwork")

MB = 1_000_000  # decimales, como da Amazon sus límites
KINDLE_MAIL_MB = 48  # «Enviar a Kindle» por correo admite 50 MB: margen para el propio correo
COVER = "cover"  # clave de la portada en el resultado
PIXELS_AT_ONCE = 100_000_000  # de las láminas abiertas a la vez, entre todos los hilos
STEPS = 16  # finura de la búsqueda: 4 pruebas por imagen como mucho
COVER_KIND, COLOR_KIND, GRAY_KIND = "portada", "color", "b/n"


@dataclass(frozen=True)
class ImageStats:
    name: str
    kind: str            # COVER_KIND, COLOR_KIND o GRAY_KIND; "" si está dañada: va tal cual
    before_bytes: int
    after_bytes: int
    width: int
    height: int
    quality: int | None  # None: sin volver a comprimir


@dataclass(frozen=True)
class BudgetReport:
    """before_bytes y after_bytes: solo imágenes; overhead_bytes: el resto del EPUB; target_bytes: el límite entero."""
    before_bytes: int
    after_bytes: int
    overhead_bytes: int
    target_bytes: int
    per_image_stats: list = field(default_factory=list)

    @property
    def total_bytes(self):
        return self.after_bytes + self.overhead_bytes

    @property
    def fits(self):
        return self.total_bytes <= self.target_bytes

    @property
    def unreadable(self):
        """Las imágenes dañadas: cuentan con su peso, así que el libro puede caber y no estar bien."""
        return [s.name for s in self.per_image_stats if not s.kind]


def text_overhead(characters, fonts=0):
    """Peso aproximado de lo que no son imágenes: el texto comprimido (unos 0,45 bytes por letra), las fuentes ya
    reducidas a sus letras y las páginas fijas."""
    return round(characters * 0.45) + fonts * 60_000 + 60_000


def _pool(images):
    """Los hilos que comprimen (Pillow suelta el GIL: varios dividen la espera). Con láminas enormes, menos a la vez:
    abierta, cada una ocupa hasta 4 bytes por píxel."""
    largest = 1
    for data in images:
        with suppress(ArtworkError):
            width, height = raster.open_image(data).size
            largest = max(largest, width * height)
    return ThreadPoolExecutor(max_workers=max(1, min(4, os.cpu_count() or 1, PIXELS_AT_ONCE // largest)))


def _lossless(data):
    """La imagen sin pérdida que se vea: un canal si no tiene color y el JPEG con sus mismas tablas, mejor empaquetado."""
    data = auto_color_to_gray(data)
    try:
        im = raster.open_image(data)
        if im.format != "JPEG" or im.mode not in ("L", "RGB"):
            return data
        out = raster.jpeg(im, "keep", subsampling="keep") if im.mode == "RGB" else raster.jpeg(im, "keep")
    except (ArtworkError, OSError, ValueError):
        return data
    return out if len(out) < len(data) else data


def _encode(data, side, quality, gray=False):
    """data con lado mayor side y esa calidad, en su formato (gray: sin color, un solo canal); un PNG sin transparencia, además, con 256 colores."""
    width, height = raster.open_image(data).size
    scale = min(1.0, side / max(width, height))
    im = raster.fitted(raster.load(data, (width * scale, height * scale)), side)
    if gray and im.mode in ("RGB", "RGBA"):
        im = im.convert("LA" if raster.has_alpha(im) else "L")
    if data[:8] != raster.PNG:
        return raster.jpeg(im, quality)
    if raster.has_alpha(im):
        return raster.png(im)
    return raster.png(im if im.mode == "L" else im.quantize(256))


def _pressure(kind, p, color_priority):
    """Cuánto cede una imagen (0-1) con la presión p del libro: primero las de blanco y negro, luego las de color y,
    al final, la portada."""
    if kind == COVER_KIND:
        value = 4 * p - 3
    elif not color_priority:
        value = p
    else:
        value = 2 * p if kind == GRAY_KIND else 2 * p - 1
    return min(1.0, max(0.0, value))


def fit_size_budget(cover, images, *, target_mb=45.0, min_quality=68, max_quality=90, min_dim=1000, max_dim=1800,
                    color_priority=True, overhead_bytes=0, progress=None):
    """({clave: imagen}, BudgetReport) para que el EPUB entero (imágenes y overhead_bytes) quepa en target_mb.

    images: {clave: imagen}; la portada (cover, puede ser b"") vuelve con la clave COVER. Si ya cabe, solo se
    comprime sin pérdida visible. Si no, se busca la menor presión con la que cabe: cada imagen baja a la vez de
    max_dim a min_dim y de max_quality a min_quality, según su prioridad (_pressure). Ninguna cambia de formato ni sale
    más pesada de lo que entró. Si ni al mínimo cabe, se devuelve el mínimo y report.fits es False."""
    sources = ({COVER: cover} if cover else {}) | dict(images)
    target = round(target_mb * MB)
    min_dim = min(min_dim, max_dim)
    kinds, tick = {}, [0]
    total_ticks = max(1, len(sources) * 6)

    def advance():
        tick[0] = min(tick[0] + 1, total_ticks - 1)
        if progress:
            progress(tick[0], total_ticks)

    for name, data in sources.items():
        try:
            gray = inspect_image(data).is_grayscale  # también la portada: una dañada tumbaba la exportación al final
            kinds[name] = COVER_KIND if name == COVER else GRAY_KIND if gray else COLOR_KIND
        except ArtworkError:  # ilegible: pasa tal cual y cuenta con su peso
            kinds[name] = None

    with _pool(sources.values()) as pool:
        def each(work):
            result = {}
            for name, value in zip(sources, pool.map(work, sources)):
                result[name] = value
                advance()
            return result

        clean = each(lambda name: sources[name] if kinds[name] is None else _lossless(sources[name]))

        def attempt(step):
            """{clave: (imagen, calidad o None, (lado, calidad) pedidos)} con la presión step / STEPS. Solo se guardan la
            mejor prueba y la que se está haciendo: guardarlas todas retenía 540 MB con 300 láminas de 1 MB."""
            def one(name):
                if kinds[name] is None:
                    return chosen[name]
                p = _pressure(kinds[name], step / STEPS, color_priority)
                asked = round(max_dim - p * (max_dim - min_dim)), round(max_quality - p * (max_quality - min_quality))
                if chosen[name][2] == asked:
                    return chosen[name]
                try:
                    data = _encode(sources[name], *asked, kinds[name] == GRAY_KIND)
                except (ArtworkError, OSError, ValueError):
                    LOG.warning("Imagen %s: no se pudo volver a comprimir", name, exc_info=True)
                    data = sources[name]
                return (data, asked[1], asked) if len(data) < len(clean[name]) else (clean[name], None, asked)
            return each(one)

        def weight(result):
            return overhead_bytes + sum(len(data) for data, _, _ in result.values())

        chosen = {name: (data, None, None) for name, data in clean.items()}
        if weight(chosen) > target:
            low, high = 0, STEPS  # la menor presión que cabe; al tope aunque no quepa
            chosen = attempt(high)
            if weight(chosen) <= target:
                while low < high:
                    middle = (low + high) // 2
                    result = attempt(middle)
                    if weight(result) <= target:
                        chosen, high = result, middle
                    else:
                        low = middle + 1
                    result = None  # la que no cupo, fuera antes de hacer la siguiente
    stats = []
    for name, (data, quality, _) in chosen.items():
        width, height = raster.open_image(data).size if kinds[name] else (0, 0)
        stats.append(ImageStats(name, kinds[name] or "", len(sources[name]), len(data), width, height, quality))
    report = BudgetReport(sum(map(len, sources.values())), sum(s.after_bytes for s in stats), overhead_bytes, target,
                          stats)
    LOG.info("Presupuesto de %.1f MB: imágenes de %.1f a %.1f MB, resto %.1f MB%s", target_mb,
             report.before_bytes / MB, report.after_bytes / MB, overhead_bytes / MB, "" if report.fits else " · no cabe")
    if progress:
        progress(total_ticks, total_ticks)
    return {name: data for name, (data, _, _) in chosen.items()}, report


def _or_same(change, data):
    """La imagen cambiada, o la de antes si está dañada: el libro sale igual y check_epub dice cuál es."""
    try:
        return change()
    except (ArtworkError, OSError, ValueError):
        return data


def limit_book(cover, images, target_mb, overhead_bytes=0, limit=0, progress=None):
    """(({clave: imagen}, BudgetReport), peso sin el límite) de un libro con target_mb como tope. limit: el lado mayor
    al que ya se reducen las imágenes (0, ninguno): si así cabe, salen como sin tope, sin gastar tiempo en comprimirlas; si
    no, se parte de las originales, para no comprimir dos veces."""
    sources = usual = ({COVER: cover} if cover else {}) | dict(images)

    def reduced(data):
        return _or_same(lambda: raster.in_format(shrink(data, limit), data), data)

    if limit:
        with _pool(sources.values()) as pool:
            usual = dict(zip(sources, pool.map(reduced, sources.values())))
    weight = sum(map(len, usual.values())) + overhead_bytes
    if weight > target_mb * MB:
        # Con la calidad de siempre como techo: con más, las de color pesaban más que sin tope y las de blanco y negro
        # pagaban la diferencia
        most = {"max_quality": SHRINK_QUALITY, "max_dim": limit} if limit else {}
        return fit_size_budget(cover, images, target_mb=target_mb, overhead_bytes=overhead_bytes, progress=progress,
                               **most), weight
    if progress:
        progress(1, 1)
    return (usual, BudgetReport(sum(map(len, sources.values())), weight - overhead_bytes, overhead_bytes,
                                round(target_mb * MB))), weight


def zip_overhead(infos, names):
    """Lo que ya ocupa en el zip lo escrito (infos) más las cabeceras de las imágenes que faltan (names)."""
    return 1000 + sum(i.compress_size + 100 + 2 * len(i.filename.encode()) for i in infos) + sum(
        100 + 2 * len(name.encode()) for name in names)


def preview_budget(cover, images, target_mb, overhead_bytes=0, limit=0, gray=False, progress=None):
    """«Optimizar peso del libro…» en el proceso de trabajo: (BudgetReport, peso del EPUB sin el límite)."""
    if gray:
        images = {name: _or_same(lambda data=data: optimize_for_eink(data), data) for name, data in images.items()}
    (_, report), current = limit_book(cover, images, target_mb, overhead_bytes, limit, progress)
    return report, current
