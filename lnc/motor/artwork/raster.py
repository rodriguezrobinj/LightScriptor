"""Abrir y guardar imágenes con los mismos límites en todo artwork: ninguna se descodifica sin mirar antes su tamaño."""
import io

import pymupdf
from PIL import Image

MAX_IMAGE_PIXELS = 75_000_000  # píxeles máximos para proteger contra bombas de imagen
PNG = b"\x89PNG\r\n\x1a\n"
JPEG = b"\xff\xd8\xff"
GIF = b"GIF8"


class ArtworkError(ValueError):
    """Una imagen con la que no se puede trabajar y el porqué, en español."""


def check_size(width, height):
    if width * height > MAX_IMAGE_PIXELS:
        raise ArtworkError(f"La imagen es demasiado grande para abrirla con seguridad ({width}×{height} píxeles).")


def _from_svg(data):
    """Un dibujo SVG, sobre transparente. Al triple de su tamaño: suele ser un adorno de pocos píxeles."""
    try:
        with pymupdf.open(stream=data, filetype="svg") as doc:
            width, height = doc[0].rect.width * 3, doc[0].rect.height * 3
            check_size(width, height)
            pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(3, 3), alpha=True)
        return Image.frombytes("RGBA", (pix.width, pix.height), pix.samples, "raw", "RGBa", pix.stride, 1)
    except ArtworkError:
        raise
    except Exception as e:
        raise ArtworkError("No se pudo leer la imagen.") from e


def _from_mupdf(data):
    """Lo que Pillow no lee o convierte mal (CMYK con perfil, 16 bits, JPX raro, SVG), con MuPDF."""
    if b"<svg" in data[:4096]:
        return _from_svg(data)
    try:
        # pymupdf.image_profile, que hacía justo esto, falla siempre en PyMuPDF 2.2
        image = pymupdf.mupdf.fz_new_image_from_buffer(pymupdf.mupdf.fz_new_buffer_from_copied_data(data))
        width, height = image.w(), image.h()
    except Exception as e:
        raise ArtworkError("No se pudo leer la imagen.") from e
    check_size(width, height)
    try:
        pix = pymupdf.Pixmap(data)
        if pix.colorspace is None or pix.colorspace.n not in (1, 3):
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        mode = {(1, 0): "L", (1, 1): "LA", (3, 0): "RGB", (3, 1): "RGBA"}[pix.colorspace.n, int(bool(pix.alpha))]
        return Image.frombytes(mode, (pix.width, pix.height), pix.samples, "raw", mode, pix.stride, 1)
    except Exception as e:
        raise ArtworkError("No se pudo leer la imagen.") from e


def open_image(data):
    """La imagen de Pillow sin descodificar (solo la cabecera). ArtworkError si es ilegible o demasiado grande."""
    try:
        im = Image.open(io.BytesIO(data))
    except Image.DecompressionBombError as e:
        raise ArtworkError("La imagen es demasiado grande para abrirla con seguridad.") from e
    except Exception:
        return _from_mupdf(data)
    check_size(*im.size)
    return im


def load(data, size=None):
    """La imagen descodificada en L, LA, RGB o RGBA. size (ancho, alto): basta con ese tamaño; un JPEG se descodifica
    ya reducido (varias veces más rápido), nunca por debajo de él."""
    im = open_image(data)
    if im.mode not in ("1", "L", "LA", "P", "PA", "RGB", "RGBA"):
        return _from_mupdf(data)
    try:
        if size and im.format == "JPEG":
            im.draft(None, (max(1, int(size[0])), max(1, int(size[1]))))
        im.load()
    except Exception as e:  # truncada o dañada
        raise ArtworkError("No se pudo leer la imagen: está dañada.") from e
    if im.mode == "PA" or (im.mode != "RGBA" and "transparency" in im.info):
        return im.convert("RGBA")
    return im.convert({"1": "L", "P": "RGB"}[im.mode]) if im.mode in ("1", "P") else im


def has_alpha(im):
    return im.mode in ("LA", "RGBA")


def flatten(im):
    """Sin transparencia, sobre blanco (como en la página): en L si es gris y en RGB si no."""
    if not has_alpha(im):
        return im
    alpha, mode = im.getchannel("A"), "L" if im.mode == "LA" else "RGB"
    page = Image.new(mode, im.size, "white")
    page.paste(im.convert(mode), mask=alpha)
    return page


def gray(im):
    """El tono de cada píxel, en L y sobre blanco."""
    flat = flatten(im)
    return flat if flat.mode == "L" else flat.convert("L")


def jpeg(im, quality=90, **options):
    """JPEG progresivo y optimizado; con el perfil de color de la imagen, si lo trae."""
    flat = flatten(im)
    if flat.mode == "RGB" and flat.info.get("icc_profile"):
        options.setdefault("icc_profile", flat.info["icc_profile"])
    out = io.BytesIO()
    flat.save(out, "JPEG", **({} if "qtables" in options else {"quality": quality}), optimize=True, progressive=True,
              **options)
    return out.getvalue()


def fits_jpeg(im):
    """¿Puede ir en JPEG? Sin transparencia y con lados de hasta 65 500 px, el máximo del formato."""
    return max(im.size) <= 65_500 and not has_alpha(im)


def png(im, **options):
    out = io.BytesIO()
    im.save(out, "PNG", **options)
    return out.getvalue()


def lighter_jpeg(data):
    """Un PNG sin transparencia, en JPEG si así pesa menos (una lámina en color; un dibujo a línea suele pesar más).
    Lo demás, igual, y también uno ilegible."""
    try:
        if data[:8] != PNG or not fits_jpeg(im := load(data)):
            return data
    except ArtworkError:
        return data
    out = jpeg(im, 92)
    return out if len(out) < len(data) else data


def portable(data):
    """La imagen en un formato que enseñan Word y cualquier lector: SVG, WebP o TIFF pasan a PNG, o a JPEG si no tienen
    transparencia. Una ilegible, igual."""
    if data.startswith((JPEG, PNG, GIF)):
        return data
    try:
        im = load(data)
    except ArtworkError:
        return data
    return jpeg(im) if fits_jpeg(im) else png(im)


def in_format(new, old):
    """new en el formato de old, que es el que declara el manifiesto: una PNG reducida a JPEG vuelve a PNG."""
    if old[:8] == PNG and new[:8] != PNG:
        return png(load(new), optimize=True)
    if old[:3] == JPEG and new[:3] != JPEG:
        return jpeg(load(new), 85)
    return new


def encode_like(im, data, quality=90):
    """im en el formato de data: el EPUB ya declaró su tipo, y un PNG conserva su transparencia."""
    return png(im) if data[:8] == PNG or has_alpha(im) else jpeg(im, quality)


def fitted(im, side):
    """im con su lado mayor en side como mucho; nunca la agranda."""
    scale = side / max(im.size)
    if scale >= 1:
        return im
    return im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.Resampling.LANCZOS,
                     reducing_gap=3.0)
