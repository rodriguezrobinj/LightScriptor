"""Proyección sin Qt del CSS y del DesignTheme hacia especificaciones de títulos y párrafos para la hoja."""

import functools
import math
from pathlib import Path
import re

from lnc.motor.convert.fonts import FONTS, HEADING_FONTS
from lnc.motor.convert.named_styles import GENERIC_FONT_FAMILIES

from .cssrules import Rule, _split_top_level, parse
from .stylesheets import BASE_CSS, BOX_STYLES, ORIGINAL, STYLES, TITLE_STYLES
from .template import LINE_HEIGHT, PARAGRAPH_GAP, template_css
from .reference import reference_css
from .tokens import _resolve_system_font_file

_BORDER_STYLE_RE = re.compile(r"\b(solid|double|dashed|dotted|none|hidden)\b", re.I)
_BORDER_WIDTH_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(px|pt|em|rem)\b", re.I)
UA_SIZES = {"h1": 2.0, "h2": 1.5, "h3": 1.17, "h4": 1.0, "h5": 0.83, "h6": 0.67}  # sin font-size, las de un navegador
SIZE_WORDS = {"xx-small": 0.5625, "x-small": 0.625, "small": 0.8125, "medium": 1.0, "large": 1.125, "x-large": 1.5,
              "xx-large": 2.0, "smaller": 1 / 1.2, "larger": 1.2}
_TARGETS = ("body", "p", "h1", "h1_num", "h1_name", "h1_name_long", "h1_after", "h2", "h3", "h4", "h5", "h6")


def css_number(value, units):
    """Extrae (número, unidad) de una longitud CSS o (0, None) si no encaja."""
    m = re.fullmatch(r"([0-9.]+)\s*" + units, value)
    if m:
        try:
            number = float(m[1])
        except ValueError:
            number = math.inf
        if math.isfinite(number):
            return number, m[2]
    return 0, None


def _parse_raw_families(raw):
    """Lista de nombres de familia CSS sin mapear a Qt (conserva genéricas y concretas sin duplicados)."""
    out = []
    for part in _split_top_level(raw or "", ","):  # una coma entre comillas es del nombre
        name = part.strip().strip("\"'")
        if not name:
            continue
        if name.lower() in ("inherit", "initial", "unset", "revert"):
            continue
        if name not in out:
            out.append(name)
    return out


def _em_value(raw, default=0.0, pct_scale=0.3, em=1.0):
    """Convierte un valor CSS (em, rem, px, pt, %) a tamaños de letra del texto. em: lo que mide la letra de quien lo
    lleva; un % es del ancho de la página, unas 30 letras en un lector."""
    val = (raw or "").strip().lower().removesuffix("!important").strip()
    if not val or val in ("0", "auto", "normal", "none"):
        return 0.0
    num, unit = css_number(val, "(em|rem|px|pt|%)?")
    if unit is None:
        return default
    if unit == "em":
        return num * em
    if unit == "rem":
        return num
    if unit == "px":
        return num / 16.0
    if unit == "pt":
        return num / 12.0
    if unit == "%":
        return num * pct_scale
    return default


def _four_sides(raw, em=1.0):
    """Expande un shorthand CSS de 1..4 valores a (top, right, bottom, left) en tamaños de letra del texto."""
    parts = [p for p in (raw or "").strip().split() if p]
    if not parts:
        return None
    vals = [_em_value(p, 0.0, em=em) for p in parts[:4]]
    if len(vals) == 1:
        return (vals[0], vals[0], vals[0], vals[0])
    if len(vals) == 2:
        return (vals[0], vals[1], vals[0], vals[1])
    if len(vals) == 3:
        return (vals[0], vals[1], vals[2], vals[1])
    return tuple(vals)


def _size_em(raw, parent=1.0):
    """font-size en veces la letra de quien lo contiene, que mide parent; 0 si no se entiende."""
    raw = raw.strip().lower()
    if raw in SIZE_WORDS:
        return SIZE_WORDS[raw] / (1.0 if raw in ("smaller", "larger") else parent)
    n, unit = css_number(raw, "(em|rem|px|pt|%)?")
    return {"em": n, "%": n / 100.0, "rem": n / parent, "px": n / 16.0 / parent, "pt": n / 12.0 / parent}.get(unit, 0)


def _parse_border(raw):
    """Analiza un valor CSS de borde -> (px, estilo, color) o None."""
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


def _weight_int(raw, fallback=700):
    """Peso tipográfico como entero 400/500/600/700."""
    val = (raw or "").strip().lower().removesuffix("!important").strip()
    if val in ("normal", "400", "300", "200", "100"):
        return 400
    if val in ("bold", "700", "800", "900"):
        return 700
    if val in ("600", "semibold", "demibold"):
        return 600
    if val == "500":
        return 500
    if val.isdigit():
        return 700 if int(val) >= 650 else (600 if int(val) >= 550 else 400)
    return fallback


def _match_selector(sel):
    """Mapea un selector CSS simple/descendiente a [(target, specificity)] o []."""
    s = re.sub(r"\s+", " ", sel.strip().lower())
    if not s:
        return []
    if s in ("body", "p"):
        return [(s, (0, 1))]
    if s in ("body p", "body > p"):
        return [("p", (0, 2))]
    if s in UA_SIZES:
        return [(s, (0, 1))]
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
    return []


def _collect_from_rules(parsed_rules):
    """Aplica la cascada CSS (!important, especificidad y orden) sobre una secuencia de Rule ya parseadas."""
    buckets = {t: [] for t in _TARGETS}
    order = 0
    for rule in parsed_rules:
        if rule.media or rule.selectors == ("@font-face",) or not rule.decls:
            continue
        for sel in rule.selectors:
            for target, spec in _match_selector(sel):
                order += 1
                buckets[target].append((spec, order, rule.decls))

    resolved, sizes = {}, {}
    for target, entries in buckets.items():  # body y h1 van antes que sus tramos (_TARGETS)
        entries.sort(key=lambda r: (r[0], r[1]))
        props = {}
        borders = {"top": None, "right": None, "bottom": None, "left": None}
        padding = [0.0, 0.0, 0.0, 0.0]
        margin = [None, None, None, None]
        said = [v for wanted in (False, True) for _, _, decls in entries for k, v, important in decls
                if k == "font-size" and important == wanted]
        parent = sizes.get("h1", 1.0) if target.startswith("h1_") else 1.0
        em = sizes[target] = parent * (_size_em(said[-1], parent) if said else 0) or parent * UA_SIZES.get(target, 1.0)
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
                    sides = _four_sides(clean_val, em)
                    if sides is not None:
                        padding = list(sides)
                elif key in ("padding-top", "padding-right", "padding-bottom", "padding-left"):
                    idx = ("top", "right", "bottom", "left").index(key.split("-", 1)[1])
                    padding[idx] = _em_value(clean_val, 0.0, em=em)
                elif key == "margin":
                    parts = [p for p in clean_val.split() if p]
                    if parts:
                        props["_margin_raw"] = parts
                        sides = _four_sides(clean_val, em)
                        if sides is not None:
                            margin = list(sides)
                elif key in ("margin-top", "margin-right", "margin-bottom", "margin-left"):
                    idx = ("top", "right", "bottom", "left").index(key.split("-", 1)[1])
                    margin[idx] = _em_value(clean_val, 0.0, em=em)
                else:
                    props[key] = clean_val
        props["_borders"] = borders
        props["_padding"] = tuple(padding)
        props["_margin"] = tuple(margin)
        resolved[target] = props
    return resolved


def _char_spec(props, *, parent_families, default_size, default_weight,
               parent_italic=False, parent_sc=False, parent_transform="none",
               parent_spacing=0.0, parent_color="", rem_base=1.0):
    """Atributos tipográficos resueltos para un nivel de título o tramo (.num/.name), con pesos int y familias crudas."""
    fams = _parse_raw_families(props.get("font-family", "")) or list(parent_families)
    size_em = default_size
    if "font-size" in props:
        raw_sz = props["font-size"].strip().lower()
        size_em = _size_em(raw_sz, rem_base) or default_size
    weight = _weight_int(props["font-weight"], default_weight) if "font-weight" in props else default_weight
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
    color = parent_color if (not raw_color or raw_color.lower() in ("inherit", "currentcolor", "initial", "unset")) else raw_color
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


def _line_height(props, size, default):
    """Alto de línea, en veces la letra, de quien mide size; default: el que hereda (None: el de la fuente)."""
    raw = props.get("line-height", "").strip().lower()
    n, unit = css_number(raw, "(em|rem|px|pt|%)?")
    if not n:
        return None if raw == "normal" else default
    return n if unit is None else n / 100.0 if unit == "%" else n if unit == "em" else _em_value(raw) / size


def paragraph_geometry(paragraph, own, em):
    """Márgenes e interlineado en píxeles, incluida la regla particular del párrafo."""
    size = own.get("size") or 1.0
    sides = _four_sides(own.get("margin"), size)
    top = sides[0] if sides else paragraph["margin_top_em"]
    bottom = sides[2] if sides else paragraph["margin_bottom_em"]
    if own.get("above"):
        top = _em_value(own["above"], top, em=size)
    if own.get("below"):
        bottom = _em_value(own["below"], bottom, em=size)
    line = _line_height(own, size, paragraph["line_height"]) if own.get("line-height") else paragraph["line_height"]
    return top * em, bottom * em, line * em * size if line else None


def _box_spec(props, char, size, line_height):
    """El título como caja: alineación, fondo, bordes, relleno y márgenes, en tamaños de letra del texto."""
    align = props.get("text-align", "left").strip().lower()
    align = {"start": "left", "end": "right"}.get(align, align)
    back = (props.get("background-color") or props.get("background") or "").strip()
    top, _, bottom, _ = props["_margin"]
    return {
        **char,
        "align": align if align in ("left", "center", "right") else "left",
        "aligned": "text-align" in props,  # sin decirla, la hereda del <body>
        "bg": "" if back.lower() in ("", "transparent", "none") else back,
        "borders": props["_borders"],
        "padding": props["_padding"],
        "margin_top_em": 0.67 * size if top is None else min(8.0, top),
        "margin_bottom_em": 0.67 * size if bottom is None else min(8.0, bottom),
        "line_height": _line_height(props, size, line_height),
    }


def _build_heading_spec(raw):
    """Arma el diccionario completo de h1, num, name, after y h2..h6 a partir de las declaraciones resueltas."""
    body_fams = _parse_raw_families(raw["body"].get("font-family", "")) or ["serif"]
    body_line = _line_height(raw["body"], 1.0, None)

    h1_raw = raw["h1"]
    h1_char = _char_spec(h1_raw, parent_families=body_fams, default_size=UA_SIZES["h1"], default_weight=700)
    h1 = _box_spec(h1_raw, h1_char, h1_char["size_em"], body_line)
    h1_align = h1["align"]

    num = _char_spec(
        raw["h1_num"], parent_families=h1["families"], default_size=1.0, default_weight=h1["weight"],
        rem_base=h1["size_em"], parent_italic=h1["italic"], parent_sc=h1["small_caps"],
        parent_transform=h1["transform"], parent_spacing=h1["letter_spacing"], parent_color=h1["color"],
    )
    name = _char_spec(
        raw["h1_name"], parent_families=h1["families"], default_size=1.0, default_weight=h1["weight"],
        rem_base=h1["size_em"], parent_italic=h1["italic"], parent_sc=h1["small_caps"],
        parent_transform=h1["transform"], parent_spacing=h1["letter_spacing"], parent_color=h1["color"],
    )
    name_long = _char_spec(
        raw["h1_name_long"], parent_families=name["families"], default_size=name["size_em"],
        default_weight=name["weight"], parent_italic=name["italic"], parent_sc=name["small_caps"],
        parent_transform=name["transform"], parent_spacing=name["letter_spacing"] * name["size_em"],
        parent_color=name["color"], rem_base=h1["size_em"],
    )
    name["margin_top_em"] = raw["h1_name"]["_margin"][0] or 0.0
    name["size_long_em"], name["letter_spacing_long"] = name_long["size_em"], name_long["letter_spacing"]

    after_raw = raw["h1_after"]
    after = {"kind": "", "text": "", "width_frac": 0.32, "align": h1_align, "border": None,
             "color": h1["color"], "size_em": 1.0, "letter_spacing": 0.0, "margin_top_em": 0.0}
    content = after_raw.get("content", "").strip()
    if content and content.lower() not in ("none", "normal"):
        unquoted = content[1:-1] if len(content) >= 2 and content[0] == content[-1] and content[0] in ("'", '"') else content
        if after_raw["_margin"][0] is not None:
            after["margin_top_em"] = min(8.0, after_raw["_margin"][0])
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
            after_char = _char_spec(after_raw, parent_families=h1["families"], default_size=1.0,
                                    default_weight=h1["weight"], parent_color=h1["color"], rem_base=h1["size_em"])
            after["size_em"], after["weight"] = after_char["size_em"], after_char["weight"]
            after["letter_spacing"] = after_char["letter_spacing"]
            after["color"] = after_char["color"]

    subs = {}
    for tag in ("h2", "h3", "h4", "h5", "h6"):
        char = _char_spec(raw[tag], parent_families=body_fams, default_size=UA_SIZES[tag], default_weight=700)
        subs[tag] = _box_spec(raw[tag], char, char["size_em"], body_line)

    p = raw["p"]
    top, _, bottom, _ = p["_margin"]
    paragraph = {
        "families": _parse_raw_families(p.get("font-family", "")) or body_fams,
        "align": p.get("text-align", raw["body"].get("text-align", "left")).strip().lower(),
        "line_height": _line_height(p, 1.0, body_line),
        "margin_top_em": 1.0 if top is None else top,
        "margin_bottom_em": 1.0 if bottom is None else bottom,
    }
    return {"p": paragraph, "h1": h1, "num": num, "name": name, "after": after, **subs}


def heading_spec_from_css(css):
    """Especificación de títulos sin Qt a partir de una cadena CSS (usando cssrules.parse)."""
    return _build_heading_spec(_collect_from_rules(parse(css)))


@functools.lru_cache(maxsize=64)
def _cached_rules(css_text):
    """Parsea y cachea las reglas activas de una tabla CSS (BASE, STYLES[x], TITLE_STYLES[x])."""
    return tuple(r for r in parse(css_text) if not r.media and r.selectors != ("@font-face",))


@functools.lru_cache(maxsize=128)
def _cached_template_rules(align, number, ornament, band, size, opening, box, note, line_height, paragraph_gap, color):
    """Reglas parseadas y cacheadas de una combinación de plantilla sin recompilar todo el libro."""
    css = template_css({
        "align": align, "number": number, "ornament": ornament, "band": band, "size": size,
        "opening": opening, "box": box, "note": note, "line_height": line_height,
        "paragraph_gap": paragraph_gap, "color": color,
    })
    return _cached_rules(css)


def _theme_font_rules(theme):
    """Reglas sintéticas de font-family equivalentes a las que generan font_faces / write_faithful."""
    ty = theme.typography
    rules = []
    if ty.body_font in FONTS:
        rules.append(Rule(("body",), [("font-family", f'"{ty.body_font}", serif', False)]))
    elif ty.body_font and ty.body_font != "Del lector":
        p = Path(ty.body_font_file) if ty.body_font_file and Path(ty.body_font_file).is_file() else _resolve_system_font_file(ty.body_font)
        if p is not None:
            fam = "Propia" if theme.base_style == ORIGINAL else re.sub(r'["\\]', "", p.stem)
            rules.append(Rule(("body",), [("font-family", f'"{fam}", serif', False)]))

    has_hf = ty.heading_font in HEADING_FONTS
    if not has_hf and ty.heading_font and ty.heading_font != "La del texto":
        p = Path(ty.heading_font_file) if ty.heading_font_file and Path(ty.heading_font_file).is_file() else _resolve_system_font_file(ty.heading_font)
        has_hf = p is not None
    if has_hf:
        if theme.base_style == ORIGINAL:
            rules.append(Rule(("h1", "h1 span", "h2", "h3"), [("font-family", '"Titulos", serif', False)]))
        else:
            rules.append(Rule(("h1", "h1 span", "h2"), [("font-family", '"Titulos", serif', False), ("font-weight", "normal", False)]))
    return rules


def qt_heading_spec(theme):
    """Especificación de títulos desde DesignTheme aplicando la cascada a reglas cacheadas, sin compilar CSS."""
    ch, ty, bl = theme.chapter_heading, theme.typography, theme.blocks
    rules = []
    if theme.base_style == ORIGINAL:
        if ch.title_style != "Según el estilo":
            rules.extend(_cached_rules(TITLE_STYLES.get(ch.title_style, "")))
    else:
        rules.extend(_cached_rules(BASE_CSS))
        rules.extend(_cached_rules(STYLES.get(theme.base_style, STYLES["Clásico"])))
        if ts := TITLE_STYLES.get(ch.title_style, ""):
            rules.extend(_cached_rules(ts))
    rules.extend(_theme_font_rules(theme))
    if box_css := BOX_STYLES.get(bl.box_style, ""):
        rules.extend(_cached_rules(box_css))
    if theme.reference:
        rules.extend(_cached_rules(reference_css(theme.reference)))
    rules.extend(_cached_template_rules(
        ch.align, ch.number_style, ch.ornament, ch.band, ch.size, ch.opening,
        bl.box_preset, bl.note_preset, ty.line_height, ty.paragraph_gap, ch.accent_color,
    ))
    return _build_heading_spec(_collect_from_rules(rules))


def qt_paragraph_specs(theme):
    """Especificación sin Qt del párrafo normal («p») y de cada estilo con nombre (por id)."""
    ty = theme.typography
    rules = list(_cached_rules(BASE_CSS))
    if theme.base_style != ORIGINAL:
        rules.extend(_cached_rules(STYLES.get(theme.base_style, STYLES["Clásico"])))
    rules.extend(_theme_font_rules(theme))

    if theme.reference:
        rules.extend(_cached_rules(reference_css(theme.reference)))
    body_props, p_props = {}, {}
    p_margin_bottom = None
    for rule in rules:
        sels = {s.strip().lower() for s in rule.selectors}
        for prop, val, _ in rule.decls:
            if "body" in sels:
                body_props[prop] = val
            if "p" in sels:
                p_props[prop] = val
                if prop == "margin-bottom":
                    p_margin_bottom = _em_value(val, 0.0)
                elif prop == "margin":
                    sides = _four_sides(val)
                    if sides is not None:
                        p_margin_bottom = sides[2]

    body = (theme.reference or {}).get("p", {})
    lh_raw = LINE_HEIGHT.get(ty.line_height) or body.get("leading") or body_props.get("line-height", "1.5")
    try:
        line_height = float(lh_raw)
    except ValueError:
        line_height = 1.5

    gap_raw = PARAGRAPH_GAP.get(ty.paragraph_gap)
    space_after_em = _em_value(gap_raw, 0.4) if gap_raw else (0.4 if p_margin_bottom is None else p_margin_bottom)
    align = p_props.get("text-align", "left").strip().lower()
    if align not in ("left", "center", "right", "justify"):
        align = "left"
    families = _parse_raw_families(p_props.get("font-family", "")) or _parse_raw_families(body_props.get("font-family", "")) or ["serif"]
    size_em = 1.0
    if "font-size" in p_props:
        n, u = css_number(p_props["font-size"].strip().lower(), "(em|rem|%)?")
        if u in ("em", "rem") and n > 0:
            size_em = n
        elif u == "%" and n > 0:
            size_em = n / 100.0
    color = p_props.get("color", "").strip()
    if color.lower() in ("inherit", "currentcolor", "initial", "unset"):
        color = ""

    base_p = {
        "indent_em": body["indent"] / body.get("size", 12) if "indent" in body else 1.5 if ty.indent_all else 0.0,
        "line_height": line_height,
        "space_after_em": space_after_em,
        "align": align,
        "families": families,
        "size_em": size_em,
        "color": color,
    }
    specs = {"p": base_p}
    for style in theme.named_styles:
        props = style.get("props", {})
        fam = props.get("font_family")
        if fam:
            fams = [fam] if fam in GENERIC_FONT_FAMILIES else [fam, "serif"]
        else:
            fams = list(base_p["families"])
        specs[style["id"]] = {
            "indent_em": float(props["indent"]) if "indent" in props else base_p["indent_em"],
            "line_height": base_p["line_height"],
            "space_after_em": float(props["space_after"]) if "space_after" in props else base_p["space_after_em"],
            "align": props.get("align", base_p["align"]),
            "families": fams,
            "size_em": float(props["font_size"]) if "font_size" in props else base_p["size_em"],
            "color": props.get("color", base_p["color"]),
            "bold": bool(props.get("bold", False)),
            "italic": bool(props.get("italic", False)),
            "small_caps": bool(props.get("small_caps", False)),
        }
    return specs
