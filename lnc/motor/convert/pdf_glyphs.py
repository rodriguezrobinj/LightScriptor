"""Reconocimiento de glifos/iconos incrustados como imagen diminuta dentro de líneas de PDF."""

import base64
import functools
import os
import re
from pathlib import Path

import pymupdf

from .images import _rgb

# Símbolos que algunas novelas meten como imagen diminuta en el texto, y su dibujo en la fuente de símbolos del sistema
GLYPHS = "■□◆◇●○♥♡★☆♪♫➔→▶▲△▼▽✓✗※"
SYMBOLS_TTF = (Path(os.environ.get("WINDIR") or r"C:\Windows") / "Fonts" / "seguisym.ttf" if os.name == "nt"
               else Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"))  # shortcut: solo Debian y Ubuntu; sin ella, esos símbolos se pierden

def _shape(pix):
    """(silueta rellena en cuadrícula de 24x24, tinta/silueta, ancho/alto) del dibujo de pix recortado a su tinta;
    None sin tinta. La silueta rellena compara la forma aunque el trazo sea fino; la proporción de tinta distingue
    ♡ de ♥ y ◇ de ◆."""
    w, h, data, stride = pix.width, pix.height, pix.samples, pix.stride
    ink = [[data[y * stride + x] < 128 for x in range(w)] for y in range(h)]
    ys = [y for y in range(h) if any(ink[y])]
    if not ys:
        return None
    xs = [x for x in range(w) if any(ink[y][x] for y in ys)]
    y0, y1, x0, x1 = ys[0], ys[-1] + 1, xs[0], xs[-1] + 1
    w, h = x1 - x0, y1 - y0
    # Una celda tiene tinta si la tiene cualquier punto suyo: tomar uno solo abría huecos en un trazo fino (♡)
    grid = [[any(ink[y][x] for y in range(y0 + h * j // 24, max(y0 + h * (j + 1) // 24, y0 + h * j // 24 + 1))
                 for x in range(x0 + w * i // 24, max(x0 + w * (i + 1) // 24, x0 + w * i // 24 + 1)))
             for i in range(24)] for j in range(24)]
    outside, todo = set(), [(i, j) for i in range(24) for j in (0, 23)] + [(i, j) for j in range(24) for i in (0, 23)]
    while todo:  # lo que se alcanza desde el borde sin cruzar tinta es fuera; el resto, la silueta
        i, j = todo.pop()
        if 0 <= i < 24 and 0 <= j < 24 and (i, j) not in outside and not grid[j][i]:
            outside.add((i, j))
            todo += [(i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)]
    filled = tuple((i, j) not in outside for j in range(24) for i in range(24))
    return filled, sum(map(sum, grid)) / max(1, sum(filled)), w / h


@functools.cache
def _glyph_shapes():
    """{símbolo: _shape} de GLYPHS; vacío sin la fuente de símbolos (entonces la imagen se pierde, como antes)."""
    if not SYMBOLS_TTF.is_file():
        return {}
    doc, out = pymupdf.open(), {}
    for ch in GLYPHS:
        page = doc.new_page(width=100, height=100)
        page.insert_font(fontname="sym", fontfile=str(SYMBOLS_TTF))
        page.insert_text((14, 76), ch, fontsize=64, fontname="sym")
        shape = _shape(page.get_pixmap(colorspace=pymupdf.csGRAY))
        if shape:
            out[ch] = shape
    return out


def _glyph(page, box):
    """El símbolo que dibuja una imagen diminuta del texto (Witch 1: ♡, ♥, ♪, ◇, ➔, viñetas ■ ◆), o "" si no se
    parece a ninguno."""
    zoom = 48 / max(1, box.height)
    pix = page.get_pixmap(clip=box, matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY)
    return _classify(pix.width, pix.height, pix.stride, pix.samples)


@functools.lru_cache(maxsize=256)  # el mismo ♡ sale decenas de veces en un tomo: se mira una vez
def _classify(width, height, stride, samples):
    """_glyph de un dibujo ya pasado a gris."""
    shapes = _glyph_shapes()
    found = _shape(type("Pix", (), {"width": width, "height": height, "stride": stride, "samples": samples}))
    if not shapes or not found:
        return ""
    filled, density, ratio = found

    def score(shape):
        other, other_density, other_ratio = shape
        overlap = sum(a and b for a, b in zip(filled, other)) / max(1, sum(a or b for a, b in zip(filled, other)))
        return (overlap - abs(density - other_density)
                - (0.3 if abs(ratio - other_ratio) > 0.4 * max(ratio, other_ratio) else 0))

    best = max(shapes, key=lambda ch: score(shapes[ch]))
    return best if score(shapes[best]) >= 0.55 else ""


def _icon(page, box):
    """<img> de ICON con el dibujo de box sin el papel: lo blanco queda transparente y el color, el mismo sobre
    blanco. Un icono que no se reconoce se ve como en el PDF en vez de perderse."""
    zoom = 48 / max(1, box.height)
    pix = page.get_pixmap(clip=box, matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csRGB, alpha=False)
    rgb, out = pix.samples, bytearray()
    for i in range(0, len(rgb), 3):
        px = rgb[i:i + 3]
        a = 255 - min(px)
        out += bytes(255 - (255 - c) * 255 // a if a else 255 for c in px) + bytes([a])
    png = pymupdf.Pixmap(pymupdf.csRGB, pix.width, pix.height, bytes(out), True).tobytes("png")
    return f'<img class="icono" src="data:image/png;base64,{base64.b64encode(png).decode()}" alt=""/>'


def _split_span(page, span, x):
    """span partido en x, donde un símbolo en imagen va dentro de su texto («find! ♪”»); None si no se puede. Las
    letras salen de rawdict con las mismas opciones que _rows (con recorte, MuPDF añadía una letra de más)."""
    flags = pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    chars = next((t["chars"] for block in page.get_text("rawdict", flags=flags)["blocks"]
                  for line in block.get("lines", []) for t in line["spans"]
                  if abs(t["origin"][1] - span["origin"][1]) <= 1 and abs(t["bbox"][0] - span["bbox"][0]) <= 1), [])
    chars = [c for c in chars if (c["bbox"][0] + c["bbox"][2]) / 2 <= span["bbox"][2] + 1]  # ya partido: solo lo suyo
    k = sum((c["bbox"][0] + c["bbox"][2]) / 2 < x for c in chars)
    end = k
    while end and not chars[end - 1]["c"].strip():  # la mitad izquierda acaba en su última letra
        end -= 1
    while k < len(chars) and not chars[k]["c"].strip():  # el hueco de las imágenes: la otra mitad empieza tras él
        k += 1
    if not (end and k < len(chars)):
        return None
    text = "".join(c["c"] for c in chars)
    return ({**span, "text": text[:end], "bbox": (*span["bbox"][:2], chars[end - 1]["bbox"][2], span["bbox"][3])},
            {**span, "text": text[k:], "origin": (chars[k]["origin"][0], span["origin"][1]),
             "bbox": (chars[k]["bbox"][0], *span["bbox"][1:])})


def _inline_glyphs(page, spans, infos=None):
    """Añade a spans los símbolos en imagen de una línea de texto: sin ellos «Margrave! ♡» perdía el ♡. Una imagen
    el doble de ancha que alta lleva dos (Witch 1: «♥♥»); dentro del texto de un span, lo parte.
    infos: page.get_image_info(), que _image_info vuelve a usar."""
    for info in page.get_image_info() if infos is None else infos:
        box = pymupdf.Rect(info["bbox"])
        if not (3 <= box.width <= 40 and 3 <= box.height <= 20):
            continue
        middle = (box.y0 + box.y1) / 2

        def away(t):
            return 0 if t["bbox"][0] <= box.x0 <= t["bbox"][2] else min(abs(box.x0 - t["bbox"][2]),
                                                                         abs(t["bbox"][0] - box.x1))

        near = [t for t in spans if t["bbox"][1] - 2 <= middle <= t["bbox"][3] + 2 and away(t) < 3 * t["size"]]
        if not near:
            continue
        line = min(near, key=away)
        words = " ".join(t["text"] for t in spans if abs(t["origin"][1] - line["origin"][1]) <= 2)
        if re.fullmatch(r"[\d\s.|·–—-]*", words):  # Kage 5: el adorno del número de página no es texto
            continue
        text = _glyph(page, box)
        if not text and box.width >= 1.6 * box.height:  # no es un símbolo ancho (➔): varios seguidos («♥♥»)
            n = round(box.width / box.height)
            text = "".join(_glyph(page, pymupdf.Rect(box.x0 + box.width * j / n, box.y0,
                                                     box.x0 + box.width * (j + 1) / n, box.y1)) for j in range(n))
        # Nageki 1, pág. 9: con Cambria el bbox de la línea sube dos letras sobre su base y abarcaba el adorno-separador
        # de encima; un icono va a la altura de las letras de su línea
        if not text and not line["origin"][1] - 1.2 * line["size"] <= middle <= line["origin"][1] + 0.3 * line["size"]:
            continue
        icon = "" if text else _icon(page, box)
        if line["bbox"][0] + 1 < box.x0 and box.x1 < line["bbox"][2] - 1:
            halves = _split_span(page, line, box.x0)
            if halves:
                spans.remove(line)
                spans += halves
        # Sin negrita ni cursiva: el símbolo no parte la etiqueta de su línea («■ <b>Lorna</b>»)
        spans.append({**line, "text": text, "bbox": tuple(box), "origin": (box.x0, line["origin"][1]), "flags": 0,
                      "font": "glyph", "icon": icon})


