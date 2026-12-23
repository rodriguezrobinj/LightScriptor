"""Portadas compuestas: con la tipografía sola o sobre una ilustración del libro, y el recorte a 2:3."""
import colorsys
import zlib

import pymupdf
from PIL import Image

from lnc import ROOT

from . import raster
from .analyze import inspect_image
from .raster import ArtworkError

FONT_DIR = ROOT / "fonts"
WITH_PICTURE = "Con ilustración de fondo"
COVER_STYLES = ("Clásico", "Oscuro", "Minimalista", "Fantasía", "Novela ligera", WITH_PICTURE)
WIDTH, HEIGHT, SCALE = 600, 900, 2  # página en puntos; la portada sale a 1200×1800
LEADING = 1.22  # entre líneas, en veces la letra
MIN_SIZE = 11  # letra más pequeña: por debajo, el texto se acorta con «…»


def crop_cover_2_3(data, focus="top"):
    """Recorta una imagen a proporción editorial estándar 2:3 (ancho:alto) centrando o priorizando la parte superior."""
    im = raster.flatten(raster.load(data)).convert("RGB")
    return raster.jpeg(_crop_2_3(im, focus), 92)


def _crop_2_3(im, focus="top"):
    w, h = im.size
    if abs(w / max(1, h) - 2 / 3) < 0.01:
        return im
    if w * 3 > h * 2:
        new_w = max(1, round(h * 2 / 3))
        x0 = 0 if focus == "left" else (w - new_w if focus == "right" else (w - new_w) // 2)
        return im.crop((x0, 0, x0 + new_w, h))
    new_h = max(1, round(w * 3 / 2))
    y0 = 0 if focus == "top" else (h - new_h if focus == "bottom" else (h - new_h) // 2)
    return im.crop((0, y0, w, y0 + new_h))


def cover_picture(book):
    """La ilustración del libro para el fondo de la portada: la primera vertical en color; si no hay, la primera
    vertical; b"" si el libro no tiene. La portada actual no: suele llevar ya su título."""
    fallback = b""
    for b in book.blocks:
        if b.kind != "image" or not b.image or not b.keep:
            continue
        try:
            profile = inspect_image(b.image)
        except ArtworkError:
            continue
        if profile.width > profile.height or profile.height < 300:  # doble o un adorno
            continue
        if not profile.is_grayscale:
            return b.image
        fallback = fallback or b.image
    return fallback


def _background(picture, tint):
    """La ilustración a 2:3 y tamaño de portada, oscurecida arriba y abajo para que el texto se lea."""
    im = _crop_2_3(raster.flatten(raster.load(picture)).convert("RGB")).resize(
        (WIDTH * SCALE, HEIGHT * SCALE), Image.Resampling.LANCZOS)
    shade = Image.new("L", (1, 180))
    for y in range(180):
        t = y / 179
        top, bottom = max(0.0, 1 - t / 0.2) * 0.55, min(1.0, max(0.0, (t - 0.42) / 0.3)) * 0.88
        shade.putpixel((0, y), round(255 * max(top, bottom)))
    dark = Image.new("RGB", im.size, tuple(round(255 * c) for c in tint))
    return raster.jpeg(Image.composite(dark, im, shade.resize(im.size, Image.Resampling.BICUBIC)), 93)


def _wrap(font, text, size, width, split=False):
    """Las líneas de text a ese tamaño en ese ancho. None si una palabra no cabe entera; con split, se parte."""
    lines, line = [], ""
    for word in text.split(" "):
        trial = f"{line} {word}" if line else word
        if font.text_length(trial, size) <= width:
            line = trial
            continue
        if line:
            lines.append(line)
        line = word
        while font.text_length(line, size) > width:
            if not split:
                return None
            cut = next(n for n in range(len(line) - 1, 0, -1) if n == 1 or font.text_length(line[:n], size) <= width)
            lines.append(line[:cut])
            line = line[cut:]
    return lines + [line]


def _place(page, fonts, placed, rect, text, name, size, color, align=1, anchor="top"):
    """Escribe text en rect con la letra más grande hasta size que quepa; al mínimo, lo acorta con «…». anchor: dónde
    queda en la caja ("top", "middle" o "bottom"). Apunta en placed (caja, texto, letra). Mide con la fuente: la
    cuenta de insert_textbox da por buenas cajas en las que las últimas líneas se salen."""
    text = " ".join((text or "").split())
    if not text:
        return
    rect, font = pymupdf.Rect(rect), fonts[name]
    glyphs = font.ascender - font.descender

    def height(lines, size):
        return (LEADING * (len(lines) - 1) + glyphs) * size

    lines = _wrap(font, text, size, rect.width)
    while size > MIN_SIZE and (lines is None or height(lines, size) > rect.height):
        size = max(MIN_SIZE, size * 0.93)
        lines = _wrap(font, text, size, rect.width)
    lines = lines or _wrap(font, text, size, rect.width, split=True)
    most = max(1, int((rect.height / size - glyphs) / LEADING) + 1)
    if len(lines) > most:
        lines, last = lines[:most], lines[most - 1]
        while last and font.text_length(last + "…", size) > rect.width:
            last = last[:-1]
        lines[-1] = last.rstrip(" ,.;:") + "…"
    y = rect.y0 + {"top": 0, "middle": 0.5, "bottom": 1}[anchor] * max(0, rect.height - height(lines, size))
    y += font.ascender * size
    for line in lines:
        x = rect.x0 + (rect.width - font.text_length(line, size)) * align / 2
        page.insert_text((x, y), line, fontname=name, fontsize=size, color=color)
        y += LEADING * size
    placed.append((rect, " ".join(lines), size))


def _fonts(page, style):
    """{nombre: fuente} de la página: "bold" es la del título."""
    title = "eaglelake.ttf" if style == "Fantasía" else "literata-700-normal.ttf"
    out = {}
    for name, file in (("bold", title), ("strong", "literata-700-normal.ttf"), ("text", "literata-400-normal.ttf")):
        page.insert_font(name, fontfile=str(FONT_DIR / file))
        out[name] = pymupdf.Font(fontfile=str(FONT_DIR / file))
    return out


def _typographic(page, fonts, book, style, badge, hue):
    """Los estilos de solo letra de siempre: la misma composición con distintos colores y marcos."""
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
    top = " · ".join(filter(None, [book.series, book.volume and f"Volumen {book.volume}"]))
    placed = []
    _place(page, fonts, placed, (60, 110, 540, 260), top, "text", 30, fg)
    _place(page, fonts, placed, (60, 300, 540, 660), book.title, "bold", 64, fg)
    _place(page, fonts, placed, (60, 710, 540, 795), book.author, "text", 28, fg)
    if style != "Clásico":
        _place(page, fonts, placed, (60, 805, 540, 855), badge, "text", 18, fg)
    page.draw_line((200, 285), (400, 285), color=accent, width=1.5)
    return placed


def _light_novel(page, fonts, book, badge, hue):
    """«Novela ligera»: papel claro, lomo de color con la serie y el volumen en grande."""
    strong, soft = colorsys.hls_to_rgb(hue, 0.36, 0.62), colorsys.hls_to_rgb(hue, 0.93, 0.55)
    dark = (0.11, 0.11, 0.14)
    page.draw_rect(page.rect, color=None, fill=soft)
    page.draw_rect(pymupdf.Rect(0, 0, 26, HEIGHT), color=None, fill=strong)
    page.draw_rect(pymupdf.Rect(26, 640, WIDTH, HEIGHT), color=None, fill=strong)
    placed = []
    _place(page, fonts, placed, (64, 70, 560, 150), book.series, "strong", 28, strong, align=0)
    page.draw_line((66, 165), (190, 165), color=strong, width=4)
    _place(page, fonts, placed, (64, 190, 560, 610), book.title, "bold", 66, dark, align=0, anchor="middle")
    right = 560
    if book.volume:
        right = 390
        page.draw_circle((480, 750), 74, color=None, fill=(1, 1, 1))
        _place(page, fonts, placed, (414, 690, 546, 722), "VOL.", "text", 17, strong, anchor="middle")
        _place(page, fonts, placed, (414, 716, 546, 806), str(book.volume), "strong", 62, strong, anchor="middle")
    _place(page, fonts, placed, (64, 680, right, 770), book.author, "strong", 28, (1, 1, 1), align=0, anchor="bottom")
    _place(page, fonts, placed, (64, 785, right, 850), badge, "text", 17, (1, 1, 1), align=0)
    return placed


def _over_picture(page, fonts, book, badge, hue, picture):
    """«Con ilustración de fondo»: la lámina entera, la serie y el volumen en una banda y el título abajo."""
    page.insert_image(page.rect, stream=_background(picture, colorsys.hls_to_rgb(hue, 0.07, 0.45)))
    white, strong = (1, 1, 1), colorsys.hls_to_rgb(hue, 0.42, 0.65)
    placed = []
    top = " · ".join(filter(None, [book.series, book.volume and f"Volumen {book.volume}"]))
    if top:
        page.draw_rect(pymupdf.Rect(0, 44, WIDTH, 100), color=None, fill=strong, fill_opacity=0.88)
        _place(page, fonts, placed, (40, 50, 560, 96), top, "strong", 24, white, anchor="middle")
    _place(page, fonts, placed, (40, 540, 560, 770), book.title, "bold", 58, white, anchor="bottom")
    page.draw_line((230, 785), (370, 785), color=strong, width=3)
    _place(page, fonts, placed, (40, 796, 560, 836), book.author, "text", 25, white)
    _place(page, fonts, placed, (40, 842, 560, 876), badge, "text", 15, white)
    return placed


def compose(doc, book, style="Clásico", seal="", picture=None):
    """Dibuja la portada en una página nueva de doc. Devuelve (página, [(caja, texto, letra)]) de lo escrito."""
    style = style if style in COVER_STYLES else "Clásico"
    hue = zlib.crc32((book.series or book.title).encode()) % 360 / 360  # todos los tomos de una serie, igual color
    badge = seal or getattr(book, "publisher", "") or ""
    page = doc.new_page(width=WIDTH, height=HEIGHT)
    fonts = _fonts(page, style)
    if style == WITH_PICTURE:
        picture = cover_picture(book) if picture is None else picture
        if picture:
            try:
                return page, _over_picture(page, fonts, book, badge, hue, picture)
            except ArtworkError:
                pass  # ilegible: la de letra sola
        style = "Novela ligera"
    if style == "Novela ligera":
        return page, _light_novel(page, fonts, book, badge, hue)
    return page, _typographic(page, fonts, book, style, badge, hue)


def text_cover(book, style="Clásico", seal="", picture=None):
    """Portada dibujada con serie, volumen, título y autor, en varios estilos (COVER_STYLES), en JPEG de 1200×1800.
    El color sale de la serie. picture: la ilustración del estilo WITH_PICTURE; None, la elige cover_picture."""
    with pymupdf.open() as doc:
        page, _ = compose(doc, book, style, seal, picture)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(SCALE, SCALE), alpha=False)
        return raster.jpeg(Image.frombytes("RGB", (pix.width, pix.height), pix.samples), 90)
