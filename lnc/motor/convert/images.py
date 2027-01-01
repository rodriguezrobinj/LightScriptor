"""Operaciones ráster de la conversión. El tratamiento de las ilustraciones (gris, recorte, dobles, peso) y las
portadas dibujadas están en lnc.motor.artwork; aquí quedan sus nombres de siempre."""

import functools
import hashlib
import io
from collections import defaultdict
from pathlib import Path

import pymupdf
from PIL import Image

from lnc.motor import artwork
from lnc.motor.artwork import COVER_STYLES, crop_cover_2_3, text_cover

from .model import BookError
from .storage import MAX_IMAGE_PIXELS


def _image_uses(doc):
    """Páginas por xref y por contenido comprimido, para fondos exportados como objetos distintos (Jitsu 1)."""
    pages, resources = defaultdict(set), {}
    for index, page in enumerate(doc):
        for xref, mask, width, height, bpc, space, alt, _, encoding in page.get_images():
            pages[xref].add(index)
            resources[xref] = width, height, bpc, space, alt, encoding, mask
    uses = {xref: len(found) for xref, found in pages.items()}
    sizes = defaultdict(list)
    for xref, spec in resources.items():
        sizes[spec[:-1]].append(xref)
    hashes, matches = {}, defaultdict(list)
    for spec, xrefs in sizes.items():
        if len(xrefs) == 1:
            continue
        for xref in xrefs:
            mask = resources[xref][-1]
            for stream in (xref, mask) if mask else (xref,):
                if stream not in hashes:
                    data = doc.xref_stream_raw(stream)
                    hashes[stream] = hashlib.blake2b(data, digest_size=16).digest() if data else None
            if hashes[xref] is not None:
                matches[spec, hashes[xref], hashes.get(mask)].append(xref)
    for xrefs in matches.values():
        if len(xrefs) > 1:
            count = len(set().union(*(pages[xref] for xref in xrefs)))
            uses.update(dict.fromkeys(xrefs, count))
    return uses


def _jpeg(pix, quality):
    """JPEG de un pixmap sin transparencia. Con Pillow (libjpeg-turbo): el codificador de MuPDF tardaba 270–600 ms
    por página-ilustración, casi la mitad del análisis (Kage 6). CMYK y otros raros, con MuPDF."""
    mode = {1: "L", 3: "RGB"}.get(pix.n)
    if mode is None or pix.alpha:
        return pix.tobytes("jpg", jpg_quality=quality)
    out = io.BytesIO()
    Image.frombuffer(mode, (pix.width, pix.height), pix.samples_mv, "raw", mode, pix.stride, 1).save(
        out, "JPEG", quality=quality)
    return out.getvalue()


def _rgb(pix, alpha=True):
    """Pixmap en gris o RGB: CMYK u otros pasan a RGB. Con alpha=False, sin transparencia."""
    if pix.alpha and not alpha:
        pix = pymupdf.Pixmap(pix, 0)
    if pix.colorspace and pix.colorspace.n not in (1, 3):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    return pix


def load_cover(path):
    """Imagen de portada desde un archivo, en JPEG: el EPUB declara la portada como cover.jpg."""
    try:
        data = Path(path).read_bytes()
    except OSError as e:
        raise BookError(f"No se pudo abrir la imagen: {e}") from e
    return to_jpeg(data)


def load_picture(path):
    """Ilustración nueva desde un archivo: un PNG sigue en PNG (su transparencia, el recorte de «Recortar…»); lo
    demás, en JPEG como las del libro. La misma al cambiarla y al reabrir la revisión."""
    try:
        data = Path(path).read_bytes()
    except OSError as e:
        raise BookError(f"No se pudo abrir la imagen: {e}") from e
    return to_picture(data)


IMAGE_MEDIA = {"jpg": "image/jpeg", "png": "image/png", "gif": "image/gif", "svg": "image/svg+xml", "webp": "image/webp"}


def image_extension(data):
    """La extensión de una imagen por sus primeros bytes (su tipo, en IMAGE_MEDIA): con otra, el lector no la abre."""
    if data.startswith(b"\x89PNG"):
        return "png"
    if data.startswith(b"GIF8"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return "svg" if b"<svg" in data[:4096] else "jpg"


def to_picture(data):
    """Conserva el PNG de una ilustración para mantener su transparencia."""
    return data if data[:8] == b"\x89PNG\r\n\x1a\n" else to_jpeg(data)


def to_jpeg(data):
    """La imagen (JPEG, PNG, WebP…) en JPEG, como van las ilustraciones del libro."""
    if data[:3] == b"\xff\xd8\xff":
        return data
    try:
        pix = pymupdf.Pixmap(data)
    except Exception as e:
        raise BookError(f"No se pudo abrir la imagen: {e}") from e
    if pix.alpha:
        from lnc.motor.artwork.raster import jpeg, load

        return jpeg(load(data))
    return _jpeg(_rgb(pix), 90)


def crop_image(data, box):
    """La parte box (x0, y0, x1, y1, en píxeles de la imagen) de una ilustración, en su formato: un PNG sigue en PNG
    (su transparencia) y lo demás en JPEG de calidad alta, para que recortar no la estropee."""
    with Image.open(io.BytesIO(data)) as im:
        x0, y0, x1, y1 = (int(round(v)) for v in box)
        x0, x1 = sorted((max(0, min(x0, im.width)), max(0, min(x1, im.width))))
        y0, y1 = sorted((max(0, min(y0, im.height)), max(0, min(y1, im.height))))
        if x1 - x0 < 1 or y1 - y0 < 1:
            raise ValueError("El recorte está vacío")
        cropped = im.crop((x0, y0, x1, y1))
        out = io.BytesIO()
        if data[:4] == b"\x89PNG":
            cropped.save(out, "PNG", optimize=True)
        else:
            cropped.convert("RGB").save(out, "JPEG", quality=95)
        return out.getvalue()


SHRINK = 1400  # lado mayor de las imágenes reducidas, en píxeles: de sobra para un celular o un e-reader
GRAY_GAMMA = artwork.EINK_CURVE


def _shrink(data, limit=SHRINK):
    """Imagen más ligera: lado mayor de limit píxeles como mucho, JPEG de calidad 75 y un solo canal si no tiene color
    de verdad. Con transparencia sigue en PNG. Si no gana nada o es ilegible, devuelve la original."""
    try:
        return artwork.shrink(data, limit)
    except artwork.ArtworkError:  # una lámina dañada no puede dejar sin libro
        return data


def _gray(data):
    """Imagen en escala de grises con más contraste: en un e-reader de tinta pesa menos, y las ilustraciones
    escaneadas, que salen lavadas (grises en vez de negro y blanco), se ven nítidas."""
    try:
        return artwork.optimize_for_eink(data)
    except artwork.ArtworkError:
        return data


@functools.lru_cache(maxsize=256)  # la lista lo pregunta en cada edición: decodificar costaba 2 s (Kage 5)
def is_wide(data):
    """Ilustración doble (dos páginas del libro en una imagen apaisada): en un celular en vertical
    se ve diminuta, así que la ventana ofrece dividirla o girarla."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            width, height = im.size
            if width * height > MAX_IMAGE_PIXELS:
                return False
    except Image.DecompressionBombError:
        return False
    except Exception:  # un formato que Pillow no lee
        try:
            pix = pymupdf.Pixmap(data)
            if pix.width * pix.height > MAX_IMAGE_PIXELS:
                return False
            width, height = pix.width, pix.height
        except Exception:
            return False
    return width > height * 1.15


def is_strip(size, width):
    """¿Es un rótulo alto y estrecho, como el título en vertical de un capítulo japonés? Al ancho de la hoja (width, en puntos) se
    saldría de ella. size, en píxeles."""
    return size[0] * .75 < width / 3 and size[1] > 3 * size[0]


def _spread(data, layout):
    """Imagen doble preparada para una pantalla vertical: "split", las dos mitades como páginas
    (la derecha primero, como en el libro japonés); "rotate", girada 90° a la derecha."""
    if layout == "rotate":
        return [artwork.rotate_spread(data)]
    return artwork.split_spread(data, trim_center=False)  # partes iguales: el usuario no ve qué se quitaría


def _hash(data):
    """Huella de 64×64 en gris de una imagen, para encontrar repetidas aunque cambie la compresión. None si MuPDF
    no la lee (dañada): no se compara con nada."""
    try:
        pix = _rgb(pymupdf.Pixmap(data), alpha=False)
    except Exception:
        return None
    pix = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.Pixmap(pix, 64, 64, None))
    return pix.samples


def _same(a, b):
    """Misma imagen salvo la compresión: como mucho un 1 % de píxeles muy distintos. Las portadas de
    capítulo con el mismo marco y otro título (Kage) cambian bastante más en la zona del título."""
    return sum(abs(x - y) > 40 for x, y in zip(a, b)) <= len(a) // 100


def duplicate_images(book):
    """Ilustraciones repetidas (la portada otra vez dentro del libro, un inserto duplicado): índices
    de las que sobran. Se conserva la primera; la portada cuenta como ya vista. En un EPUB de entrada, ninguna: la
    portada repetida en su página de portada es parte del libro; ni en un cómic escaneado, cuyas páginas son el libro.
    No usa la huella de artwork (phash): descarta sin preguntar, y dos portadillas con el mismo marco casi la comparten."""
    if book.origin or not any(b.kind == "p" for b in book.blocks):
        return []
    seen = [mark for mark in [_hash(book.cover) if book.cover else None] if mark]
    found = []
    for k, b in enumerate(book.blocks):
        if b.kind != "image" or not b.image:
            continue
        mark = _hash(b.image)
        if mark is None:
            continue
        if any(_same(mark, other) for other in seen):
            found.append(k)
        else:
            seen.append(mark)
    return found


def _trim(data):
    """Recorta el margen blanco uniforme de una ilustración escaneada; si el borde no es blanco o el
    recorte se comería más de la mitad, la deja como está."""
    try:
        return artwork.auto_trim(data, trim_dark=False, max_loss=0.5)
    except artwork.ArtworkError:
        return data


def image_key(data):
    """Clave de una ilustración para recordar su descripción: el índice del bloque cambia al editar, ella no."""
    return hashlib.sha1(data).hexdigest()[:16]
