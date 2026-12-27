"""Aspecto visual de los títulos en «Hoja» (proyección a Qt sobre lnc.motor.design.qt_model)."""

from pathlib import Path
import functools
import re

from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF
from PySide6.QtWidgets import QApplication

from lnc.motor import convert
from lnc.motor.design.compile_css import faithful_css
from lnc.motor.design.qt_model import UA_SIZES, heading_spec_from_css, qt_heading_spec
from lnc.motor.design.tokens import theme_from_options
from lnc.qt import theme

from . import formats
from .document import hidden_title, objects_of, source_of
from .formats import css_color, own_look, system_families

PX_PER_PT = 96 / 72
_BOOK_FONTS = {}  # str(Path) -> familia registrada en Qt (no contamina system_families)

_GENERIC_MAP = {  # las de Chromium en Windows, que dibuja «EPUB» y «Hoja web»
    "serif": ["Times New Roman", "serif"],
    "sans-serif": ["Arial", "sans-serif"],
    "monospace": ["Consolas", "Courier New", "monospace"],
    "cursive": ["Comic Sans MS", "cursive"],
    "fantasy": ["Impact", "fantasy"],
}

_INT_TO_WEIGHT = {
    400: QFont.Weight.Normal,
    500: QFont.Weight.Medium,
    600: QFont.Weight.DemiBold,
    700: QFont.Weight.Bold,
}


def register_book_font(paths):
    """Registra una o varias variantes (.ttf/.otf) de una fuente del libro en Qt y devuelve su nombre de familia."""
    if isinstance(paths, (str, Path)):
        paths = [paths]
    if QApplication.instance() is not None:
        system_families()  # instantánea de fuentes del equipo antes de añadir las del libro
    family = ""
    for raw in paths:
        path = Path(raw)
        if not path.is_file():
            continue
        key = str(path.resolve())
        if key not in _BOOK_FONTS:
            ident = QFontDatabase.addApplicationFont(key)
            names = QFontDatabase.applicationFontFamilies(ident) if ident >= 0 else []
            _BOOK_FONTS[key] = names[0] if names else ""
        if _BOOK_FONTS[key] and not family:
            family = _BOOK_FONTS[key]
    return family


def _map_families(raw_families, font_map):
    """Mapea familias CSS sin resolver a la lista de familias que entiende Qt."""
    out = []
    for name in raw_families:
        low = name.lower()
        if name in font_map and font_map[name]:
            mapped = font_map[name]
            if mapped not in out:
                out.append(mapped)
        elif low in _GENERIC_MAP:
            for generic in _GENERIC_MAP[low]:
                if generic not in out:
                    out.append(generic)
        else:
            mapped = formats.FAMILIES.get(name, name)
            if mapped not in out:
                out.append(mapped)
    return out


def _to_qt_weight(weight):
    return _INT_TO_WEIGHT.get(weight, QFont.Weight.Bold if weight >= 650 else QFont.Weight.Normal)


def _to_qt_spec(spec, font_map):
    """Convierte una especificación sin Qt de qt_model al formato con familias Qt y QFont.Weight."""
    font_map = font_map or {}
    out = {}
    for key, section in spec.items():
        item = dict(section)
        if "families" in item:
            item["families"] = _map_families(item["families"], font_map)
        if "weight" in item:
            item["weight"] = _to_qt_weight(item["weight"])
        out[key] = item
    return out


def parse_heading_css(css, font_map=None):
    """Interpreta el CSS efectivo del EPUB y devuelve las propiedades visuales de h1, .num, .name, ::after y h2..h6."""
    return _to_qt_spec(heading_spec_from_css(css), font_map)


def book_heading_style(style="Clásico", title_style="Según el estilo", font="Del lector", font_file="",
                       heading_font="La del texto", heading_font_file="", template=None,
                       css_override="", origin=False):
    """Construye la especificación visual de títulos para «Hoja» a partir de las opciones actuales del libro. origin: un
    EPUB con su diseño; sus reglas y, si se eligió algo, las que la app le añade (faithful_css)."""
    font_map = {}
    body_font_css = ""
    if font in convert.FONTS:
        slug = convert.FONTS[font]
        variants = [convert.FONT_DIR / f"{slug}-{w}-{s}.ttf"
                    for w, s in (("400", "normal"), ("400", "italic"), ("700", "normal"), ("700", "italic"))]
        if fam := register_book_font(variants):
            font_map[font] = fam
        body_font_css = f'body {{ font-family: "{font}", serif; }}\n'
    elif font_file and Path(font_file).is_file():
        if fam := register_book_font(font_file):
            font_map[fam] = font_map["Propia"] = fam  # «Propia»: su nombre en un EPUB de entrada (faithful_css)
            font_map[re.sub(r'["\\]', "", Path(font_file).stem)] = fam
            body_font_css = f'body {{ font-family: "{fam}", serif; }}\n'

    heading_font_css = ""
    bundled_h = convert.HEADING_FONTS.get(heading_font)
    h_path = (convert.FONT_DIR / bundled_h) if bundled_h else (
        Path(heading_font_file) if heading_font_file and heading_font not in convert.HEADING_FONT_CHOICES
        and Path(heading_font_file).is_file() else None)
    if h_path and h_path.is_file():
        if h_fam := register_book_font(h_path):
            font_map["Titulos"] = h_fam
            heading_font_css = 'h1, h1 span, h2 { font-family: "Titulos", serif; font-weight: normal; }\n'

    if origin:
        rules = [(tag, formats.CSS.props(tag, [])) for tag in ("body", *UA_SIZES)] if formats.CSS else []
        css = "".join(f"{tag} {{ {_declared(props)} }}\n" for tag, props in rules if props)
        css += faithful_css(style, title_style, font if font in convert.FONTS else font_file,
                            heading_font if bundled_h else str(h_path or ""), "", template)[0]
        font_map = {**formats.FAMILIES, **font_map}
        # el <h1> del original va tal cual: sin número y nombre en dos líneas. css: para los que llevan clase (own_title)
        return {**parse_heading_css(css, font_map), "css": css, "fonts": font_map}

    # Sin css_override: vía directa sobre las reglas cacheadas del DesignTheme (sin compilar ni volver a leer CSS)
    if not (css_override or ""):
        state = {
            "style": style if style in convert.STYLES else "Clásico",
            "title_style": title_style,
            "font": font if font in convert.FONTS else (
                Path(font_file).name if font_file and Path(font_file).is_file() else "Del lector"),
            "font_file": font_file if font not in convert.FONTS else "",
            "heading_font": heading_font if heading_font in convert.HEADING_FONT_CHOICES else (
                "Archivo propio" if h_path and h_path.is_file() else "La del texto"),
            "heading_font_file": str(h_path) if h_path and not bundled_h and h_path.is_file() else "",
            "template": template or {},
        }
        return _to_qt_spec(qt_heading_spec(theme_from_options(state)), font_map)

    css = convert.BASE_CSS + convert.STYLES.get(style, convert.STYLES["Clásico"])
    css += convert.TITLE_STYLES.get(title_style, "")
    css += body_font_css + heading_font_css
    css += convert.template_css(template or {})
    css = convert.own_css(css, css_override)
    return parse_heading_css(css, font_map=font_map)


def _declared(props):
    return "; ".join(f"{name}: {value}" for name, value in props.items())


@functools.lru_cache(maxsize=256)
def _own_spec(css, fonts, tag):
    return parse_heading_css(css, dict(fonts))[tag]


def title_tag(block):
    """(etiqueta con la que sale en el EPUB, ¿la escribe la app?) de un título de la hoja: rehecho, el capítulo es
    siempre <h1>, y lo demás, <h2> o la de su nivel."""
    f = block.blockFormat()
    m = convert.OPENING.match(f.property(formats.OPENING) or "")
    tag = m[1].lower() if m and m[1].lower() in UA_SIZES else ""
    chapter = f.property(formats.LEVEL) in (None, "Capítulo")
    if own_look(f) or formats.CSS is not None:  # el original, con su etiqueta; uno nuevo, según su tipo
        k = source_of(block)  # el párrafo partido de otro lleva su mismo bloque: el elemento es del primero
        plain = chapter or k in (block.document().property("plain_h1") or ()) and source_of(block.previous()) != k
        return tag or ("h1" if plain else "h2"), False
    return "h1" if chapter else tag if tag > "h1" else "h2", True


def title_look(style, block, letters=None):
    """(caja, ::after o None, ¿número y nombre en dos líneas?) de un título de la hoja tal como sale en el EPUB, según
    style (book_heading_style); None si no es un título que se vea como texto. letters: lo que hereda (BookStyle.letters)."""
    f = block.blockFormat()
    if not style or not f.property(formats.HEADING) or objects_of(block) or hidden_title(block):
        return None
    m = convert.OPENING.match(f.property(formats.OPENING) or "")
    tag, _ = title_tag(block)
    attrs = m[2] or "" if m and own_look(f) else ""
    base = {k: v for k, v in (letters or {}).items() if k != "font-weight"}  # la negrita la pone ya <h1>
    if "css" in style and (attrs or base):  # detrás de todo, lo de sus clases y su style: ganan a las reglas de <h1>
        classes, own = formats._attr(attrs, "class").split(), {}
        for _, _, ((rule_tag, rule_classes, _), *outer), decls in formats.CSS.rules if formats.CSS else ():
            if not outer and rule_classes and rule_tag in ("", tag) and all(c in classes for c in rule_classes):
                own.update(decls)
        own.update(formats._style(formats._attr(attrs, "style")))
        css = f"{tag} {{ {_declared(base)} }}\n{style['css']}{tag} {{ {_declared(own)} }}"
        box = _own_spec(css, tuple(style["fonts"].items()), tag)
    else:
        box = style[tag]
    return box, style["after"] if tag == "h1" and style["after"]["kind"] else None, tag == "h1" and "css" not in style


def title_parts(style, text):
    """[(inicio, fin, letra)] del número y del nombre de un título de capítulo, que el EPUB escribe en dos líneas y sin
    lo que los separa (epub_render._chapter_heading); None si va entero."""
    lead = len(text) - len(text.lstrip())
    m = convert.CHAPTER_NUMBER.fullmatch(text.strip())
    if not m:
        return None
    h1, num, name = style["h1"], style["num"], style["name"]
    size, spacing = (name["size_long_em"], name["letter_spacing_long"]) if len(m[2]) > 45 else (name["size_em"],
                                                                                              name["letter_spacing"])
    return [(lead + m.start(1), lead + m.end(1), {**num, "effective_em": h1["size_em"] * num["size_em"]}),
            (lead + m.start(2), lead + m.end(2), {**name, "letter_spacing": spacing,
                                                  "effective_em": h1["size_em"] * size})]


def two_lines(parts, text):
    """¿La hoja pone el nombre (title_parts) bajo su número, como el EPUB? shortcut: solo si los separa un espacio, que
    es donde Qt sabe partir la línea; «Capítulo 1:Nombre» va en una, con sus dos puntos."""
    return not parts[0][2]["hidden"] and text[parts[1][0] - 1].isspace()


def title_geometry(style, look, text, base_pt):
    """(márgenes arriba y abajo, relleno a los lados, alto de línea en %) de un título en la hoja: Qt no tiene relleno
    ni margen entre dos líneas de un párrafo, y pone encima de cada línea lo que le sobra."""
    box, after, split = look
    em = base_pt * PX_PER_PT
    parts = title_parts(style, text) if split else None
    last = parts[-1][2] if parts else {**box, "effective_em": box["size_em"]}

    def tall(spec):
        font = QFont()
        font.setFamilies(spec["families"])
        font.setPointSizeF(max(1.0, base_pt * spec["effective_em"]))
        font.setWeight(spec["weight"])
        return QFontMetricsF(font).height()
    line = (box["line_height"] or 1.15) * last["effective_em"] * em
    broken = bool(parts) and two_lines(parts, text)
    gap = style["name"]["margin_top_em"] * em if broken else 0
    percent = max(100, round((line + gap) / tall(last) * 100))
    first = parts[0][2] if gap else last
    # lo que ese alto pone de más sobre la primera línea
    spare = tall(first) * percent / 100 - (box["line_height"] or 1.15) * first["effective_em"] * em
    top, right, bottom, left = (side * em for side in box["padding"])
    extra = 0
    if after:
        extra = after["margin_top_em"] * em + (0 if after["kind"] == "line" else (box["line_height"] or 1.15)
                                               * after["size_em"] * box["size_em"] * em)
    return (max(0, round(box["margin_top_em"] * em + top - spare)), round(box["margin_bottom_em"] * em + bottom + extra),
            round(left), round(right), percent)


def resolve_heading_color(value, fallback, dark, is_decoration=False):
    """QColor de un color CSS de título, adaptando grises neutros oscuros al modo oscuro para que sigan legibles."""
    if not value or value.strip().lower() in ("inherit", "currentcolor", "initial", "unset"):
        return fallback
    col = css_color(value)
    if not col.isValid():
        return fallback
    if dark and col.alpha() >= 200 and col.saturation() < 15:
        if not is_decoration and col.lightness() < 130:
            return QColor(theme.colors(True)["muted"])
        if is_decoration and col.lightness() < 105:
            return QColor(theme.colors(True)["hint"])
    return col
