"""Portadas y operaciones ráster para reutilizar imágenes entre formatos."""

import colorsys
import functools
import hashlib
import io
import zlib
from collections import defaultdict
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps

from .fonts import FONT_DIR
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
    return data if data[:8] == b"\x89PNG\r\n\x1a\n" else to_jpeg(data)


def to_jpeg(data):
    """La imagen (JPEG, PNG, WebP…) en JPEG, como van las ilustraciones del libro."""
    if data[:3] == b"\xff\xd8\xff":
        return data
    try:
        pix = pymupdf.Pixmap(data)
    except Exception as e:
        raise BookError(f"No se pudo abrir la imagen: {e}") from e
    return _jpeg(_rgb(pix, alpha=False), 90)


COVER_STYLES = ("Clásico", "Oscuro", "Minimalista", "Fantasía")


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


def crop_cover_2_3(data, focus="top"):
    """Recorta una imagen a proporción editorial estándar 2:3 (ancho:alto) centrando o priorizando la parte superior."""
    with Image.open(io.BytesIO(data)) as im:
        im = im.convert("RGB")
        w, h = im.size
        target_ratio = 2 / 3
        ratio = w / max(1, h)
        if abs(ratio - target_ratio) < 0.01:
            out = io.BytesIO()
            im.save(out, "JPEG", quality=92)
            return out.getvalue()
        if ratio > target_ratio:
            new_w = max(1, round(h * target_ratio))
            x0 = 0 if focus == "left" else (w - new_w if focus == "right" else (w - new_w) // 2)
            box = (x0, 0, x0 + new_w, h)
        else:
            new_h = max(1, round(w / target_ratio))
            y0 = 0 if focus == "top" else (h - new_h if focus == "bottom" else (h - new_h) // 2)
            box = (0, y0, w, y0 + new_h)
        cropped = im.crop(box)
        out = io.BytesIO()
        cropped.save(out, "JPEG", quality=92)
        return out.getvalue()


def text_cover(book, style="Clásico", seal=""):
    """Portada dibujada con serie, volumen, título y autor, en varios estilos (COVER_STYLES). El color
    del fondo en Clásico/Fantasía sale de la serie: todos los tomos de una serie comparten color."""
    style = style if style in COVER_STYLES else "Clásico"
    hue = zlib.crc32((book.series or book.title).encode()) % 360 / 360
    with pymupdf.open() as doc:
        page = doc.new_page(width=600, height=900)
        if style == "Oscuro":
            bg, fg, accent = (0.09, 0.10, 0.14), (0.95, 0.94, 0.90), (0.82, 0.68, 0.36)
        elif style == "Minimalista":
            bg, fg, accent = (0.96, 0.95, 0.92), (0.12, 0.12, 0.14), (0.45, 0.43, 0.40)
        elif style == "Fantasía":
            bg, fg, accent = colorsys.hls_to_rgb(hue, 0.18, 0.50), (0.98, 0.95, 0.86), (0.86, 0.72, 0.40)
        else:
            bg, fg, accent = colorsys.hls_to_rgb(hue, 0.22, 0.45), (1, 1, 1), (1, 1, 1)
        page.draw_rect(page.rect, color=None, fill=bg)
        if style in ("Oscuro", "Fantasía"):
            page.draw_rect(pymupdf.Rect(28, 28, 572, 872), color=accent, width=2.0)
            if style == "Fantasía":
                page.draw_rect(pymupdf.Rect(38, 38, 562, 862), color=accent, width=0.8)
        title_font = FONT_DIR / ("eaglelake-400-normal.ttf" if style == "Fantasía" else "literata-700-normal.ttf")
        if not title_font.is_file():
            title_font = FONT_DIR / "literata-700-normal.ttf"
        page.insert_font("bold", fontfile=str(title_font))
        page.insert_font("text", fontfile=str(FONT_DIR / "literata-400-normal.ttf"))
        top = " · ".join(filter(None, [book.series, book.volume and f"Volumen {book.volume}"]))
        badge = seal or getattr(book, "publisher", "") or ""
        boxes = [((50, 110, 550, 260), top, "text", 30),
                 ((50, 300, 550, 660), book.title, "bold", 64),
                 ((50, 710, 550, 795), book.author, "text", 28)]
        if badge and style != "Clásico":
            boxes.append(((50, 805, 550, 855), badge, "text", 18))
        for rect, text, font, size in boxes:
            while text and size > 10 and page.insert_textbox(rect, text, fontname=font, fontsize=size,
                                                             color=fg, align=1) < 0:
                size -= 4  # no cabe: nada se escribió, se prueba más pequeño
        page.draw_line((200, 285), (400, 285), color=accent, width=1.5)
        return _jpeg(page.get_pixmap(matrix=pymupdf.Matrix(2, 2)), 90)


SHRINK = 1400  # lado mayor de las imágenes reducidas, en píxeles: de sobra para un celular o un e-reader


def _shrink(data, limit=SHRINK):
    """Imagen más ligera: lado mayor de limit píxeles como mucho y JPEG de calidad 75. Con
    transparencia sigue en PNG. Si no gana nada, devuelve la original."""
    pix = pymupdf.Pixmap(data)
    scale = limit / max(pix.width, pix.height)
    if scale < 1:
        pix = pymupdf.Pixmap(pix, round(pix.width * scale), round(pix.height * scale), None)
    small = pix.tobytes("png") if pix.alpha else _jpeg(pix, 75)
    return small if len(small) < len(data) else data


GRAY_GAMMA = [round(255 * (v / 255) ** 1.15) for v in range(256)]  # oscurece un poco los grises medios


def _gray(data):
    """Imagen en escala de grises con más contraste: en un e-reader de tinta pesa menos, y las ilustraciones
    escaneadas, que salen lavadas (grises en vez de negro y blanco), se ven nítidas."""
    pix = pymupdf.Pixmap(data)
    if pix.n - pix.alpha != 1:
        pix = pymupdf.Pixmap(pymupdf.csGRAY, pix)
    mode = "LA" if pix.alpha else "L"
    img = Image.frombuffer(mode, (pix.width, pix.height), pix.samples_mv, "raw", mode, pix.stride, 1)
    gray = ImageOps.autocontrast(img.getchannel("L"), cutoff=0.5).point(GRAY_GAMMA)
    out = io.BytesIO()
    if pix.alpha:
        Image.merge("LA", (gray, img.getchannel("A"))).save(out, "PNG")
    else:
        gray.save(out, "JPEG", quality=85)
    return out.getvalue()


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


def _spread(data, layout):
    """Imagen doble preparada para una pantalla vertical: "split", las dos mitades como páginas
    (la derecha primero, como en el libro japonés); "rotate", girada 90° a la derecha."""
    pix = pymupdf.Pixmap(data)
    with pymupdf.open() as doc:
        page = doc.new_page(width=pix.width, height=pix.height)  # 1 punto = 1 píxel a 72 ppp
        page.insert_image(page.rect, stream=data)
        if layout == "rotate":
            page.set_rotation(90)
            return [_jpeg(page.get_pixmap(), 90)]
        w, h = page.rect.width, page.rect.height
        return [_jpeg(page.get_pixmap(clip=pymupdf.Rect(x0, 0, x0 + w / 2, h)), 90)
                for x0 in (w / 2, 0)]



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
    portada repetida en su página de portada es parte del libro."""
    if book.origin:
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
    pix = pymupdf.Pixmap(data)
    if pix.alpha:
        return data
    gray = pymupdf.Pixmap(pymupdf.csGRAY, pix) if pix.n > 1 else pix
    w, h, s = gray.width, gray.height, gray.samples

    def ink(line):
        return min(line) < 235

    top = next((y for y in range(h) if ink(s[y * w:(y + 1) * w])), h)
    bottom = next((y for y in range(h - 1, -1, -1) if ink(s[y * w:(y + 1) * w])), -1) + 1
    left = next((x for x in range(w) if ink(s[x::w])), w)
    right = next((x for x in range(w - 1, -1, -1) if ink(s[x::w])), -1) + 1
    if bottom <= top or right <= left:
        return data
    if (right - left) * (bottom - top) < 0.5 * w * h or (left, top, right, bottom) == (0, 0, w, h):
        return data
    with pymupdf.open() as doc:
        page = doc.new_page(width=w, height=h)
        page.insert_image(page.rect, stream=data)
        return _jpeg(page.get_pixmap(clip=pymupdf.Rect(left, top, right, bottom)), 90)



def image_key(data):
    """Clave de una ilustración para recordar su descripción: el índice del bloque cambia al editar, ella no."""
    return hashlib.sha1(data).hexdigest()[:16]


