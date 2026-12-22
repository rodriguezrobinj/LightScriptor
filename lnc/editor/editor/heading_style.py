"""Aspecto visual de los títulos en «Hoja» a partir del CSS efectivo del EPUB."""

from pathlib import Path
import re

from PySide6.QtGui import QColor, QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from lnc.motor import convert
from lnc.qt import theme

from . import formats
from .formats import css_color, css_number, system_families

_BOOK_FONTS = {}  # str(Path) -> familia registrada en Qt (no contamina system_families)
_CSS_RULE_RE = re.compile(r"([^{}@]+)\{([^{}]*)\}")
_BORDER_STYLE_RE = re.compile(r"\b(solid|double|dashed|dotted|none|hidden)\b", re.I)
_IMPORTANT_RE = re.compile(r"\s*!\s*important\s*$", re.I)
_BORDER_WIDTH_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(px|pt|em|rem)\b", re.I)

_GENERIC_MAP = {
    "serif": ["Georgia", "Times New Roman", "serif"],
    "sans-serif": ["Segoe UI", "Arial", "sans-serif"],
    "monospace": ["Consolas", "monospace"],
    "cursive": ["Segoe Script", "Georgia", "serif"],
    "fantasy": ["Georgia", "serif"],
}

_TARGETS = ("body", "h1", "h1_num", "h1_name", "h1_name_long", "h1_after", "h2", "h3", "h4")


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


def _parse_families(raw, font_map):
    """Lista de familias Qt desde una declaración CSS font-family."""
    out = []
    for part in (raw or "").split(","):
        name = part.strip().strip("\"'")
        if not name:
            continue
        low = name.lower()
        if low in ("inherit", "initial", "unset", "revert"):
            continue
        if name in font_map and font_map[name]:
            mapped = font_map[name]
            if mapped not in out:
                out.append(mapped)
        elif low in _GENERIC_MAP:
            for g in _GENERIC_MAP[low]:
                if g not in out:
                    out.append(g)
        else:
            mapped = formats.FAMILIES.get(name, name)
            if mapped not in out:
                out.append(mapped)
    return out


def _em_value(raw, default=0.0, pct_scale=0.18):
    """Convierte un valor CSS (em, rem, px, %) a unidades em aproximadas para la hoja."""
    val = (raw or "").strip().lower().removesuffix("!important").strip()
    if not val or val in ("0", "auto", "normal", "none"):
        return 0.0
    num, unit = css_number(val, "(em|rem|px|pt|%)?")
    if unit is None:
        return default
    if unit in ("em", "rem"):
        return num
    if unit == "px":
        return num / 16.0
    if unit == "pt":
        return num / 12.0
    if unit == "%":
        return num * pct_scale
    return default


def _four_sides(raw):
    """Expande un shorthand CSS de 1..4 valores a (top, right, bottom, left) en em."""
    parts = [p for p in (raw or "").strip().split() if p]
    if not parts:
        return None
    vals = [_em_value(p, 0.0) for p in parts[:4]]
    if len(vals) == 1:
        return (vals[0], vals[0], vals[0], vals[0])
    if len(vals) == 2:
        return (vals[0], vals[1], vals[0], vals[1])
    if len(vals) == 3:
        return (vals[0], vals[1], vals[2], vals[1])
    return tuple(vals)


def _parse_border(raw):
    """Analiza un valor CSS de borde (grosor, estilo y color) -> (px, estilo, color) o None."""
    val = (raw or "").strip().removesuffix("!important").strip()
    if not val or val.lower() in ("0", "none", "hidden"):
        return None
    m_style = _BORDER_STYLE_RE.search(val)
    style = m_style.group(1).lower() if m_style else "solid"
    if style in ("none", "hidden"):
        return None
    m_w = _BORDER_WIDTH_RE.search(val)
    width = 1.0
    if m_w:
        n, unit = float(m_w.group(1)), m_w.group(2).lower()
        width = n if unit == "px" else (n * 1.33 if unit == "pt" else n * 16.0)
    if width <= 0:
        return None
    rest = _BORDER_WIDTH_RE.sub("", _BORDER_STYLE_RE.sub("", val)).strip()
    color = rest if rest and rest.lower() not in ("transparent",) else ""
    return (width, style, color)


def _weight_value(raw, fallback=QFont.Weight.Bold):
    val = (raw or "").strip().lower().removesuffix("!important").strip()
    if val in ("normal", "400", "300", "200", "100"):
        return QFont.Weight.Normal
    if val in ("bold", "700", "800", "900"):
        return QFont.Weight.Bold
    if val in ("600", "semibold", "demibold"):
        return QFont.Weight.DemiBold
    if val == "500":
        return QFont.Weight.Medium
    if val.isdigit():
        return QFont.Weight.Bold if int(val) >= 650 else (
            QFont.Weight.DemiBold if int(val) >= 550 else QFont.Weight.Normal)
    return fallback


def _match_selector(sel):
    """Mapea un selector CSS simple/descendiente a [(target, specificity)] o []."""
    s = re.sub(r"\s+", " ", sel.strip().lower())
    if not s:
        return []
    if s == "body":
        return [("body", (0, 1))]
    if s == "h1":
        return [("h1", (0, 1))]
    if s == "h1 span":
        return [("h1_num", (0, 2)), ("h1_name", (0, 2)), ("h1_name_long", (0, 2))]
    if s in ("h1 .num", "h1 span.num", ".num"):
        return [("h1_num", (1, 1 if s.startswith("h1") else 0))]
    if s in ("h1 .name", "h1 span.name"):
        return [("h1_name", (1, 1)), ("h1_name_long", (1, 1))]
    if s in ("h1 .name.long", "h1 span.name.long"):
        return [("h1_name_long", (2, 1))]
    if s in ("h1::after", "h1:after"):
        return [("h1_after", (0, 2))]
    if s == "h2":
        return [("h2", (0, 1))]
    if s == "h3":
        return [("h3", (0, 1))]
    if s == "h4":
        return [("h4", (0, 1))]
    return []


def _collect_decls(css):
    """Extrae las declaraciones ganadoras por target respetando !important, especificidad y orden CSS."""
    clean = re.sub(r"/\*.*?\*/", "", css or "", flags=re.S)
    clean = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", clean, flags=re.I)
    clean = re.sub(r"@font-face\s*\{[^{}]*\}", "", clean, flags=re.I)
    rules = {t: [] for t in _TARGETS}
    order = 0
    for selectors, body in _CSS_RULE_RE.findall(clean):
        decls = []
        for item in body.split(";"):
            k, sep, v = item.partition(":")
            if sep and k.strip() and v.strip():
                clean_val, important = _IMPORTANT_RE.subn("", v.strip())
                decls.append((k.strip().lower(), clean_val, bool(important)))
        if not decls:
            continue
        for sel in selectors.split(","):
            for target, spec in _match_selector(sel):
                order += 1
                rules[target].append((spec, order, decls))
    resolved = {}
    for target, entries in rules.items():
        entries.sort(key=lambda r: (r[0], r[1]))
        props = {}
        borders = {"top": None, "right": None, "bottom": None, "left": None}
        padding = [0.0, 0.0, 0.0, 0.0]
        margin = [None, None, None, None]
        for wanted in (False, True):  # las !important, detrás de todas: ganan aunque su selector sea menos específico
            for key, clean_val in [(k, v) for _, _, decls in entries for k, v, important in decls if important == wanted]:
                if key == "border":
                    parsed = _parse_border(clean_val)
                    for side in borders:
                        borders[side] = parsed
                elif key in ("border-top", "border-right", "border-bottom", "border-left"):
                    borders[key.split("-", 1)[1]] = _parse_border(clean_val)
                elif key == "border-color":
                    for side, cur in list(borders.items()):
                        if cur is not None:
                            borders[side] = (cur[0], cur[1], clean_val)
                elif key in ("border-top-color", "border-right-color", "border-bottom-color", "border-left-color"):
                    side = key.split("-")[1]
                    if borders[side] is not None:
                        borders[side] = (borders[side][0], borders[side][1], clean_val)
                elif key == "padding":
                    sides = _four_sides(clean_val)
                    if sides is not None:
                        padding = list(sides)
                elif key in ("padding-top", "padding-right", "padding-bottom", "padding-left"):
                    idx = ("top", "right", "bottom", "left").index(key.split("-", 1)[1])
                    padding[idx] = _em_value(clean_val, 0.0)
                elif key == "margin":
                    parts = [p for p in clean_val.split() if p]
                    if parts:
                        props["_margin_raw"] = parts
                        sides = _four_sides(clean_val)
                        if sides is not None:
                            margin = list(sides)
                elif key in ("margin-top", "margin-right", "margin-bottom", "margin-left"):
                    idx = ("top", "right", "bottom", "left").index(key.split("-", 1)[1])
                    margin[idx] = _em_value(clean_val, 0.0)
                else:
                    props[key] = clean_val
        props["_borders"] = borders
        props["_padding"] = tuple(padding)
        props["_margin"] = tuple(margin)
        resolved[target] = props
    return resolved


def _char_spec(props, font_map, *, parent_families, default_size, default_weight,
               parent_italic=False, parent_sc=False, parent_transform="none",
               parent_spacing=0.0, parent_color="", rem_base=1.0):
    """Construye los atributos tipográficos resueltos para un nivel de título o tramo (.num/.name).
    rem_base: tamaño por el que la hoja multiplicará size_em (el del h1 en sus tramos); un rem no depende de él.
    letter_spacing va en em del propio tramo: lo absoluto (rem, px, pt) y lo heredado, que en CSS es una longitud ya
    calculada, se pasan a su tamaño."""
    fams = _parse_families(props.get("font-family", ""), font_map) or list(parent_families)
    size_em = default_size
    if "font-size" in props:
        raw_sz = props["font-size"].strip().lower()
        n, unit = css_number(raw_sz, "(em|rem|%)?")
        if unit == "em" and n > 0:
            size_em = n
        elif unit == "rem" and n > 0:
            size_em = n / rem_base
        elif unit == "%" and n > 0:
            size_em = n / 100.0
    weight = _weight_value(props["font-weight"], default_weight) if "font-weight" in props else default_weight
    italic = props["font-style"].lower() in ("italic", "oblique") if "font-style" in props else parent_italic
    small_caps = ("small-caps" in props["font-variant"].lower()) if "font-variant" in props else parent_sc
    transform = props["text-transform"].lower() if "text-transform" in props else parent_transform
    if transform not in ("uppercase", "lowercase", "none"):
        transform = "none"
    if "letter-spacing" in props:
        raw_spacing = props["letter-spacing"].strip().lower()
        spacing = _em_value(raw_spacing, 0.0)
        if raw_spacing.endswith(("rem", "px", "pt")):
            spacing /= size_em * rem_base
    else:
        spacing = parent_spacing / size_em
    raw_color = props.get("color", "").strip()
    if not raw_color or raw_color.lower() in ("inherit", "currentcolor", "initial", "unset"):
        color = parent_color
    else:
        color = raw_color
    return {
        "families": fams,
        "size_em": size_em,
        "weight": weight,
        "italic": italic,
        "small_caps": small_caps,
        "transform": transform,
        "letter_spacing": spacing,
        "color": color,
        "hidden": props.get("display", "").strip().lower() == "none",
    }


def parse_heading_css(css, font_map=None):
    """Interpreta el CSS efectivo del EPUB y devuelve las propiedades visuales de h1, .num, .name, ::after y h2..h4."""
    font_map = font_map or {}
    raw = _collect_decls(css)
    body_fams = _parse_families(raw["body"].get("font-family", ""), font_map) or _GENERIC_MAP["serif"]

    h1_raw = raw["h1"]
    h1_char = _char_spec(h1_raw, font_map, parent_families=body_fams, default_size=1.4, default_weight=QFont.Weight.Bold)
    h1_align = h1_raw.get("text-align", "left").strip().lower()
    if h1_align not in ("left", "center", "right"):
        h1_align = "left"
    bg_raw = (h1_raw.get("background-color") or h1_raw.get("background") or "").strip()
    h1_bg = "" if bg_raw.lower() in ("", "transparent", "none") else bg_raw
    m_top = h1_raw["_margin"][0]
    m_bot = h1_raw["_margin"][2]
    h1 = {
        **h1_char,
        "align": h1_align,
        "bg": h1_bg,
        "borders": h1_raw["_borders"],
        "padding": h1_raw["_padding"],
        "margin_top_em": 1.6 if m_top is None else max(0.8, min(2.4, m_top)),
        "margin_bottom_em": 1.0 if m_bot is None else max(0.6, min(1.8, m_bot)),
    }

    num_raw = raw["h1_num"]
    num = _char_spec(
        num_raw, font_map, parent_families=h1["families"], default_size=0.75, default_weight=h1["weight"],
        rem_base=h1["size_em"],
        parent_italic=h1["italic"], parent_sc=h1["small_caps"], parent_transform=h1["transform"],
        parent_spacing=h1["letter_spacing"], parent_color=h1["color"],
    )
    name_raw = raw["h1_name"]
    name = _char_spec(
        name_raw, font_map, parent_families=h1["families"], default_size=1.0, default_weight=h1["weight"],
        rem_base=h1["size_em"],
        parent_italic=h1["italic"], parent_sc=h1["small_caps"], parent_transform=h1["transform"],
        parent_spacing=h1["letter_spacing"], parent_color=h1["color"],
    )
    long_raw = raw["h1_name_long"]
    name_long = _char_spec(
        long_raw, font_map, parent_families=name["families"], default_size=name["size_em"],
        default_weight=name["weight"], parent_italic=name["italic"], parent_sc=name["small_caps"],
        parent_transform=name["transform"], parent_spacing=name["letter_spacing"] * name["size_em"],
        parent_color=name["color"], rem_base=h1["size_em"],
    )
    name["size_long_em"], name["letter_spacing_long"] = name_long["size_em"], name_long["letter_spacing"]

    # Pseudo-elemento h1::after (línea corta o adorno como ❖, ✦, ❧, ◆ ◆ ◆, · · ·)
    after_raw = raw["h1_after"]
    after = {"kind": "", "text": "", "width_frac": 0.32, "align": h1_align, "border": None,
             "color": h1["color"], "size_em": 0.7, "letter_spacing": 0.0, "margin_top_em": 0.45}
    content = after_raw.get("content", "").strip()
    if content and content.lower() not in ("none", "normal"):
        unquoted = content[1:-1] if len(content) >= 2 and content[0] == content[-1] and content[0] in ("'", '"') else content
        if after_raw["_margin"][0] is not None:
            after["margin_top_em"] = max(0.2, min(1.5, after_raw["_margin"][0]))
        if not unquoted:
            border = after_raw["_borders"].get("bottom") or after_raw["_borders"].get("top")
            if border:
                after["kind"] = "line"
                after["border"] = border
                w_num, w_unit = css_number(after_raw.get("width", "32%"), "(%|em|px)?")
                if w_unit == "%" and w_num > 0:
                    after["width_frac"] = min(1.0, w_num / 100.0)
                parts = after_raw.get("_margin_raw", [])
                if len(parts) == 3 and parts[1].lower() == "auto":
                    after["align"] = "center"
                elif len(parts) == 4 and parts[3].lower() == "auto" and parts[1].lower() != "auto":
                    after["align"] = "right"
                elif len(parts) >= 2 and all(p.lower() != "auto" for p in parts[1:]):
                    after["align"] = "left"
        else:
            after["kind"] = "text"
            after["text"] = unquoted
            after_char = _char_spec(after_raw, font_map, parent_families=h1["families"], default_size=0.7,
                                    default_weight=QFont.Weight.Normal, parent_color=h1["color"],
                                    rem_base=h1["size_em"])
            after["size_em"] = after_char["size_em"]
            after["letter_spacing"] = after_char["letter_spacing"]
            after["color"] = after_char["color"]

    subs = {}
    for tag, default_sz in (("h2", 1.15), ("h3", 1.08), ("h4", 1.02)):
        sr = raw[tag]
        sc = _char_spec(sr, font_map, parent_families=body_fams, default_size=default_sz, default_weight=QFont.Weight.Bold)
        al = sr.get("text-align", "left").strip().lower()
        subs[tag] = {**sc, "align": al if al in ("left", "center", "right") else "left"}

    return {"h1": h1, "num": num, "name": name, "after": after, **subs}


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
    css = convert.BASE_CSS + convert.STYLES.get(style, convert.STYLES["Clásico"])
    css += convert.TITLE_STYLES.get(title_style, "")

    if font in convert.FONTS:
        slug = convert.FONTS[font]
        variants = [convert.FONT_DIR / f"{slug}-{w}-{s}.ttf"
                    for w, s in (("400", "normal"), ("400", "italic"), ("700", "normal"), ("700", "italic"))]
        if fam := register_book_font(variants):
            font_map[font] = fam
        css += f'body {{ font-family: "{font}", serif; }}\n'
    elif font_file and Path(font_file).is_file():
        if fam := register_book_font(font_file):
            font_map[fam] = fam
            css += f'body {{ font-family: "{fam}", serif; }}\n'

    bundled_h = convert.HEADING_FONTS.get(heading_font)
    h_path = (convert.FONT_DIR / bundled_h) if bundled_h else (
        Path(heading_font_file) if heading_font_file and heading_font not in convert.HEADING_FONT_CHOICES
        and Path(heading_font_file).is_file() else None)
    if h_path and h_path.is_file():
        if h_fam := register_book_font(h_path):
            font_map["Titulos"] = h_fam
            css += 'h1, h1 span, h2 { font-family: "Titulos", serif; font-weight: normal; }\n'
            if origin:  # un EPUB de entrada la lleva también en h3 (faithful.write_faithful)
                css += 'h3 { font-family: "Titulos", serif; }\n'

    css += convert.template_css(template or {})
    css = convert.own_css(css, css_override or "")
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
