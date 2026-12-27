"""Lo que se ve de una tabla HTML preservada: lo que dice el style de cada celda y, en un EPUB de entrada, su CSS."""

import re

from PySide6.QtGui import QColor

from lnc.motor.design.cssrules import _split_css_values

from . import formats
from .formats import _css, _style, css_color

SIDES = ("top", "right", "bottom", "left")  # en el orden de los atajos de CSS
BORDER_PROP = re.compile(r"border(?:-(top|right|bottom|left))?(?:-(width|style|color))?")
LINES = {"none", "hidden", "solid", "double", "dashed", "dotted", "groove", "ridge", "inset", "outset"}
WIDTHS = {"thin": 1, "medium": 3, "thick": 5}
TEXT_SIDES = {"start": "left", "end": "right", "left": "left", "center": "center", "right": "right", "justify": "justify"}
HINTS = {"align": "text-align", "valign": "vertical-align", "bgcolor": "background-color", "width": "width"}


def _spread(decls):
    """decls sin atajos ni !important: «border: 1px solid red», el ancho, el estilo y el color de cada lado; de
    «background», su color."""
    out = {}
    for key, value in decls.items():
        value = value.lower().replace("!important", "").strip()
        m, parts = BORDER_PROP.fullmatch(key), _split_css_values(value)
        if key == "background":
            out["background-color"] = next((t for t in parts if css_color(t).isValid()), "transparent")
        elif not m:
            out[key] = value
        elif m[2]:  # de uno a cuatro valores: «2px 0» es arriba y abajo, y a los lados
            four = (parts + parts[1:2] if len(parts) == 3 else parts * 4)[:4]
            out.update((f"border-{side}-{m[2]}", part) for side, part in zip(SIDES, four) if m[1] in (None, side))
        else:
            said = {"width": "medium", "style": "none", "color": ""}
            for part in parts:
                if part != "currentcolor":
                    said["style" if part in LINES else "color" if css_color(part).isValid() else "width"] = part
            out.update((f"border-{side}-{what}", part) for side in ([m[1]] if m[1] else SIDES)
                       for what, part in said.items())
    return out


def _named(color):
    """El color en CSS: #rrggbb o, si deja ver lo de debajo, rgba() sin espacios (un borde se parte por ellos)."""
    red, green, blue, alpha = color.getRgb()
    return color.name() if alpha == 255 else f"rgba({red},{green},{blue},{alpha / 255:.3g})"


def _line(decls, side):
    """El borde de un lado en una sola declaración: «1px solid red», o «0»."""
    style, width = decls.get(f"border-{side}-style", "none"), decls.get(f"border-{side}-width", "medium")
    m = re.match(r"(\d*\.?\d+)(pt|em|rem)?", width)
    px = float(m[1]) * {"pt": 4 / 3, "em": 16, "rem": 16}.get(m[2], 1) if m else WIDTHS.get(width, 3)
    if style in ("none", "hidden") or px <= 0:
        return "0"
    color = css_color(decls.get(f"border-{side}-color", ""))
    return f"{max(1, round(px))}px {style}" + (f" {_named(color)}" if color.isValid() else "")


def _over(under, color):
    """color pintado encima de under (None: nada)."""
    if under is None or color.alpha() == 255:
        return color
    a = color.alphaF()
    mixed = (round(c * a + u * (1 - a)) for c, u in zip(color.getRgb()[:3], under.getRgb()[:3]))
    return QColor(*mixed, max(color.alpha(), under.alpha()))


def _cell_look(outer, own, th, edges):
    """(lo que se ve de una celda, el aspecto de sus letras). outer: declaraciones de <html>, <body>, su tabla, su
    sección y su fila; own: las suyas; edges: los lados que dan al borde de la tabla."""
    side, valign, back, letters = "", "middle", None, {}
    for n, decls in enumerate((*outer, own)):
        side = TEXT_SIDES.get(decls.get("text-align"), side)
        if n < 2:  # lo demás de <html> y <body> es de toda la página
            continue
        color = css_color(decls.get("background-color", ""))
        back = _over(back, color) if color.isValid() and color.alpha() else back
        if n > 2 and (said := decls.get("vertical-align")) in ("top", "middle", "bottom", "baseline"):
            valign = said.replace("baseline", "top")
        if th and decls is own:
            letters["bold"] = True
        _css(letters, {k: v for k, v in decls.items() if k not in ("background-color", "vertical-align")})
    look = {f"border-{s}": _line(own, s) for s in SIDES}
    look |= {f"border-{s}": _line(outer[2], s) for s in edges if look[f"border-{s}"] == "0"}
    look |= {"text-align": side or ("center" if th else "left"), "vertical-align": valign, "width": own.get("width", "")}
    ink = css_color(letters.get("color", ""))
    if back is not None:
        look["background-color"] = _named(back)
    elif ink.isValid() and ink.saturation() < 15 and ink.lightness() < 130:  # negro o gris: el del tema, que en el
        del letters["color"]  # oscuro se lee
    return look, letters


def dress(model, placed):
    """Pone en la tabla y en cada celda de parse_raw_table «look», lo que se ve de ellas, y «css», lo que se vería sin su
    style; en las celdas, «letters», el aspecto de sus letras (formats.visual), y «chain», con lo que rodea a sus
    párrafos (BookStyle.nested). Sin el CSS de un EPUB cuenta solo su style. placed: las filas de _grid_layout."""
    cells = [cell for row in model["rows"] for cell in row]
    if formats.CSS is None:
        for item in (model, *cells):
            item["css"], item["look"], item["chain"] = {}, item["style"], ()
            item["letters"] = {"bold": True} if item.get("tag") == "th" else {}
        return

    def says(chain, attrs, style):
        """(cadena con este elemento, lo que dicen de él el CSS y sus atributos de antes, lo mismo con su style)."""
        chain = (*chain[:-1], (chain[-1], tuple(attrs.get("class", "").split())))
        hints = {HINTS[k]: v for k, v in attrs.items() if k in HINTS and v}
        if chain[-1][0] in ("table", "td", "th") and model["attrs"].get("border", "0") not in ("", "0"):
            hints["border"] = "1px solid"
        css = _spread(hints) | _spread(formats.CSS.nested(chain))
        return chain, css, css | _spread(style)

    page, _, html_ = says(("html",), {}, {})
    page, _, body = says((*page, "body"), {}, {})
    top, model["css"], model["look"] = says((*page, "table"), model["attrs"], model["style"])
    for r, (row, spots) in enumerate(zip(model["rows"], placed)):
        chain, outer = top, [html_, body, model["look"]]
        for tag, attrs in (*([row.section] if row.section else []), ("tr", row.attrs)):
            chain, _, own = says((*chain, tag), attrs, _style(attrs.get("style", "")))
            outer.append(own)
        for cell, (col, cols, height, _) in zip(row, spots):
            edges = [side for side, at in (("top", r == 0), ("bottom", r + height >= len(placed)), ("left", col == 0),
                                           ("right", col + cols >= model["columns"])) if at]
            cell["chain"], css, own = says((*chain, cell["tag"]), cell["attrs"], cell["style"])
            cell["css"] = _cell_look(outer, css, cell["tag"] == "th", edges)[0]
            cell["look"], cell["letters"] = _cell_look(outer, own, cell["tag"] == "th", edges)
    widths = [re.fullmatch(r"(\d+(?:\.\d+)?)%", cell["look"]["width"]) for cell in model["rows"][0]] if cells else []
    if not model["col_widths"] and len(widths) == model["columns"] and all(widths):
        model["col_widths"] = [float(m[1]) for m in widths]


def shown(item):
    """Lo que se ve de una celda, o de la tabla, con lo que se haya cambiado ya en su style."""
    look, style = item["look"], item["style"]
    if look is style:
        return style
    return {k: v for k, v in look.items() if "border" not in style or not k.startswith("border-")} | style


def solid(value):
    """#rrggbb de un color de CSS opaco; "" si no lo es."""
    color = css_color(value)
    return color.name() if color.isValid() and color.alpha() == 255 else ""


def drop(item, key, neutral):
    """Quita key del style de una celda o de la tabla. Lo que también dice el CSS del libro se anula con neutral: sin él,
    «Alinear a la izquierda» no hacía nada en una columna que el libro centra."""
    item["style"].pop(key, None)
    if item["css"].get(key, neutral) != neutral:
        item["style"][key] = neutral
