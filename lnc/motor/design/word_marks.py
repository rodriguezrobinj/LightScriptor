"""Lo que un Word dibuja alrededor del texto, leído de su XML: el borde y el sombreado de los títulos, su letra capital, el
separador de escena y el fondo y el marco de la hoja."""
import pymupdf

from lnc.motor.convert.docx_styles import W, _resolve_color, _wattr
from lnc.motor.convert.fonts import find_system_font

from .reference import SHEET, band_picture


def frame_lines(p):
    """Las líneas que baja la letra capital de un <w:p>, o 0 si no lo es."""
    frame = p.find(f"{W}pPr/{W}framePr")
    if _wattr(frame, "dropCap") not in ("drop", "margin"):
        return 0
    lines = _wattr(frame, "lines")
    return min(max(int(lines), 1), 9) if lines.isdecimal() else 1


def is_break(text, para):
    """¿Separa escenas? Centrado, corto y sin letras."""
    text = text.strip()
    return 0 < len(text) <= 12 and para["align"] == "center" and not any(c.isalnum() for c in text)


def _picture(width, height, draw, box=(1200, 390), **limit):
    with pymupdf.open() as doc:
        page = doc.new_page(width=width, height=height)
        draw(page)
        scale = min(box[0] / width, box[1] / height)
        return band_picture(page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes("png"), box, **limit)


def _rgb(color):
    return tuple(c / 255 for c in bytes.fromhex(color[1:]))


def lacks_bold(row):
    """¿La letra de esa fila no tiene negrita? Word la engorda trazando su borde, y aquí igual."""
    faces = find_system_font(row.get("family", "")) if row.get("bold") else ()
    return bool(faces) and not any(int(weight or 400) >= 600 for weight, *_ in faces)


def _strokes(size, double):
    """[(dónde empieza, grueso)] de una raya de Word: la doble ocupa el triple."""
    return [(0, size), (2 * size, size)] if double else [(0, size)]


def title_rule(row, column):
    """{"image", "height", "above", "space"} de la raya que lleva un título encima o debajo."""
    sides = {side: border for side, border in (row.get("borders") or {}).items() if border["style"] != "none"}
    if not sides or {"left", "right"} & sides.keys():  # un recuadro entero no es una raya
        return {}
    side = "bottom" if "bottom" in sides else "top"
    border = sides[side]
    size, double = border["points"], border["style"] == "double"
    height, zoom = size * (3 if double else 1), 8  # una hoja de menos de un punto no existe: se dibuja en grande

    def draw(page):
        for start, wide in _strokes(size, double):
            page.draw_rect((0, start * zoom, column * zoom, (start + wide) * zoom), color=None, fill=_rgb(border["color"]), width=0)
    image = _picture(column * zoom, height * zoom, draw)
    return {"image": image, "height": height, "above": side == "top", "space": border["space"]} if image else {}


def sheet(word, section, page):
    """{"image"} con el fondo y el marco de la hoja, o {}."""
    ground = word.document.find(W + "background") if word.background else None
    color = ground is not None and _resolve_color(_wattr(ground, "color"), _wattr(ground, "themeColor"), _wattr(ground, "themeTint"),
                                                  _wattr(ground, "themeShade"), word.styles.theme)
    box = section.find(W + "pgBorders") if section is not None else None
    width, height, lines = page["width"], page["height"], []
    from_page = _wattr(box, "offsetFrom") == "page"
    for side in ("top", "bottom", "left", "right"):
        border = box.find(W + side) if box is not None else None
        kind = _wattr(border, "val")
        if kind in ("", "nil", "none"):
            continue
        number = lambda name, default: int(_wattr(border, name)) if _wattr(border, name).isdecimal() else default
        double, size, space = kind == "double", number("sz", 4) / 8, number("space", 24 if from_page else 1)
        edge = space if from_page else page[side] - space - size * (3 if double else 1)
        lines.append((side, edge, size, double, _resolve_color(_wattr(border, "color"), _wattr(border, "themeColor"), _wattr(border, "themeTint"),
                                                               _wattr(border, "themeShade"), word.styles.theme) or "#000000"))
    if not lines and color in (False, "", "#ffffff"):
        return {}
    edges = {side: edge for side, edge, *_ in lines}

    def draw(target):
        if color:
            target.draw_rect(target.rect, color=None, fill=_rgb(color), width=0)
        for side, edge, size, double, ink in lines:
            for start, wide in _strokes(size, double):
                a, b = edge + start, edge + start + wide
                left, right = edges.get("left", 0), width - edges.get("right", 0)
                top, bottom = edges.get("top", 0), height - edges.get("bottom", 0)
                target.draw_rect({"top": (left, a, right, b), "bottom": (left, height - b, right, height - a),
                                  "left": (a, top, b, bottom), "right": (width - b, top, width - a, bottom)}[side],
                                 color=None, fill=_rgb(ink), width=0)
    image = _picture(width, height, draw, SHEET[0], limit=SHEET[1])
    return {"image": image} if image else {}

