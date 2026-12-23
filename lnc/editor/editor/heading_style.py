"""Aspecto visual de los títulos en «Hoja» (proyección a Qt sobre lnc.motor.design.qt_model)."""

from pathlib import Path
import re

from PySide6.QtGui import QColor, QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from lnc.motor import convert
from lnc.motor.design.qt_model import heading_spec_from_css, qt_heading_spec
from lnc.motor.design.tokens import theme_from_options
from lnc.qt import theme

from . import formats
from .formats import css_color, system_families

_BOOK_FONTS = {}  # str(Path) -> familia registrada en Qt (no contamina system_families)

_GENERIC_MAP = {
    "serif": ["Georgia", "Times New Roman", "serif"],
    "sans-serif": ["Segoe UI", "Arial", "sans-serif"],
    "monospace": ["Consolas", "monospace"],
    "cursive": ["Segoe Script", "Georgia", "serif"],
    "fantasy": ["Georgia", "serif"],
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
    """Interpreta el CSS efectivo del EPUB y devuelve las propiedades visuales de h1, .num, .name, ::after y h2..h4."""
    return _to_qt_spec(heading_spec_from_css(css), font_map)


def book_heading_style(style="Clásico", title_style="Según el estilo", font="Del lector", font_file="",
                       heading_font="La del texto", heading_font_file="", template=None,
                       css_override="", origin=False):
    """Construye la especificación visual de títulos para «Hoja» a partir de las opciones actuales del libro."""
    if origin and style == convert.ORIGINAL:
        book_css = formats.CSS
        if book_css is None:
            return None
        lines = []
        for tag in ("body", "h1", "h2", "h3", "h4"):
            props = book_css.props(tag, [])
            if props:
                body = "; ".join(f"{k}: {v}" for k, v in props.items())
                lines.append(f"{tag} {{ {body}; }}")
        if not lines:
            return None
        return parse_heading_css("\n".join(lines), font_map=dict(formats.FAMILIES))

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
            font_map[fam] = fam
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
            if origin:  # un EPUB de entrada la lleva también en h3 (faithful.write_faithful)
                heading_font_css += 'h3 { font-family: "Titulos", serif; }\n'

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
        return _to_qt_spec(qt_heading_spec(theme_from_options(state), faithful_h3=origin), font_map)

    css = convert.BASE_CSS + convert.STYLES.get(style, convert.STYLES["Clásico"])
    css += convert.TITLE_STYLES.get(title_style, "")
    css += body_font_css + heading_font_css
    css += convert.template_css(template or {})
    css = convert.own_css(css, css_override)
    return parse_heading_css(css, font_map=font_map)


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
