"""Estilos de párrafo definidos en la revisión."""

import html
import re
import unicodedata

from .fonts import FONT_DIR, FONTS, HEADING_FONTS, _declared_font_faces, find_system_font


STYLE_ID = re.compile(r"est-[a-z0-9]+(?:-[a-z0-9]+)*")
_CLASS = re.compile(r"""\s+class\s*=\s*(["'])(.*?)\1""", re.I)
GENERIC_FONT_FAMILIES = ("serif", "sans-serif", "monospace", "cursive", "fantasy")
_FORBIDDEN_FONT_CHARS = re.compile(r"""[\x00-\x1f\x7f"'\\;{}()<>/*,]""")
_CSS_KEYWORDS = frozenset({"inherit", "initial", "unset", "revert", "revert-layer", "default", "none"})
STYLE_LENGTHS = {
    "font_size": ("font-size", 0.1, 10),
    "indent": ("text-indent", -20, 20),
    "space_before": ("margin-top", 0, 20),
    "space_after": ("margin-bottom", 0, 20),
}
STYLE_FLAGS = {
    "bold": ("font-weight", "bold"),
    "italic": ("font-style", "italic"),
    "small_caps": ("font-variant", "small-caps"),
}


def named_style_ids(opening):
    """Devuelve todos los ID con forma de estilo, incluso si son clases del EPUB de origen."""
    attrs = _CLASS.search(opening) if opening and "est-" in opening else None
    return tuple(key for key in html.unescape(attrs[2]).split() if STYLE_ID.fullmatch(key)) if attrs else ()


def change_style_classes(opening, changes, add=""):
    """Remapea las clases indicadas. Un valor vacío elimina la clase."""
    attrs = _CLASS.search(opening)
    classes = html.unescape(attrs[2]).split() if attrs else []
    updated = [changes.get(key, key) for key in classes]
    if add and add not in updated:
        updated.append(add)
    if updated == classes:
        return opening
    value = html.escape(" ".join(key for key in updated if key))
    attr = f' class="{value}"' if value else ""
    if attrs:
        return opening[:attrs.start()] + attr + opening[attrs.end():]
    return opening[:-1] + attr + ">"


def _clean_font_family(value):
    """Acepta fuentes empaquetadas, genéricas de CSS y cualquier familia del equipo sin caracteres de inyección."""
    if not isinstance(value, str):
        return None
    name = value.strip()
    if not name or len(name) > 120 or _FORBIDDEN_FONT_CHARS.search(name):
        return None
    low = name.casefold()
    if low in _CSS_KEYWORDS or low.startswith("lnc-"):
        return None
    if low in GENERIC_FONT_FAMILIES:
        return low
    return name


def clean_named_styles(styles):
    """Recupera solo identificadores y propiedades válidos de la revisión."""
    out, seen = [], set()
    for item in styles if isinstance(styles, list) else ():
        if not isinstance(item, dict):
            continue
        key, name, props = item.get("id"), item.get("name"), item.get("props")
        if (not isinstance(key, str) or not STYLE_ID.fullmatch(key) or key in seen
                or not isinstance(name, str) or not name.strip()):
            continue
        props = props if isinstance(props, dict) else {}
        clean = {}
        for prop, (_, low, high) in STYLE_LENGTHS.items():
            value = props.get(prop)
            if type(value) in (int, float) and low <= value <= high:
                clean[prop] = value
        for prop in STYLE_FLAGS:
            if isinstance(props.get(prop), bool):
                clean[prop] = props[prop]
        family, align, color = (props.get(k) for k in ("font_family", "align", "color"))
        if cleaned_family := _clean_font_family(family):
            clean["font_family"] = cleaned_family
        if align in ("left", "center", "right", "justify"):
            clean["align"] = align
        if isinstance(color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            clean["color"] = color.lower()
        out.append({"id": key, "name": name.strip(), "props": clean})
        seen.add(key)
    return out


def new_style_id(name, used):
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-") or "estilo"
    base = key = f"est-{slug}"
    n = 1
    while key in used:
        n += 1
        key = f"{base}-{n}"
    return key


def named_style_declarations(props):
    """Declaraciones de propiedades ya validadas."""
    out = {}
    if "font_family" in props:
        family = props["font_family"]
        out["font-family"] = family if family in GENERIC_FONT_FAMILIES else f'"{family}", serif'
    if "align" in props:
        out["text-align"] = props["align"]
    if "color" in props:
        out["color"] = props["color"]
    for prop, (key, _, _) in STYLE_LENGTHS.items():
        if prop in props:
            out[key] = f"{props[prop]}em"
    for prop, (key, value) in STYLE_FLAGS.items():
        if prop in props:
            out[key] = value if props[prop] else "normal"
    return out


def named_styles_css(styles):
    """Genera una regla por estilo válido."""
    out = []
    for style in clean_named_styles(styles):
        key = style["id"]
        declarations = "".join(f"{k}: {v}; " for k, v in named_style_declarations(style["props"]).items())
        out.append(f"p.{key}, .{key} {{ {declarations}}}\n")
    return "".join(out)


def named_style_fonts(styles, existing=(), css=""):
    """Fuentes de los estilos que aún faltan en la hoja y el EPUB (OFL empaquetadas o instaladas en el equipo)."""
    fonts, rules = {}, []
    declared = _declared_font_faces(css)
    taken = set(existing)
    families = sorted({style["props"]["font_family"] for style in clean_named_styles(styles)
                       if "font_family" in style["props"]}, key=str.casefold)
    n = 0
    for family in families:
        low = family.casefold()
        if low in declared:
            continue
        safe_family = family.replace("\\", "").replace('"', "")
        bundled = next((slug for name, slug in FONTS.items() if name.casefold() == low), None)
        if bundled:
            for weight, slant in (("400", "normal"), ("400", "italic"), ("700", "normal"), ("700", "italic")):
                filename = f"{bundled}-{weight}-{slant}.ttf"
                src = f"fonts/{filename}"
                if src not in taken:
                    taken.add(src)
                    fonts[src] = (FONT_DIR / filename, 0)
                    rules.append(f'@font-face {{ font-family: "{safe_family}"; font-weight: {weight}; font-style: {slant}; '
                                 f'src: url("{src}"); }}\n')
            declared.add(low)
            continue
        bundled_heading = next((fname for name, fname in HEADING_FONTS.items() if name.casefold() == low), None)
        if bundled_heading and (FONT_DIR / bundled_heading).is_file():
            src = f"fonts/{bundled_heading}"
            if src not in taken:
                taken.add(src)
                fonts[src] = (FONT_DIR / bundled_heading, 0)
            rules.append(f'@font-face {{ font-family: "{safe_family}"; src: url("{src}"); }}\n')
            declared.add(low)
            continue
        faces = find_system_font(family)
        if not faces:
            continue
        for j, (weight, slant, path, ttc_idx) in enumerate(faces):
            ext = ".otf" if path.suffix.lower() == ".otf" else ".ttf"
            suffix = f"-{weight}-{slant}" if weight and slant else f"-{j}"
            src = f"fonts/est{n}{suffix}{ext}"
            while src in taken:
                n += 1
                src = f"fonts/est{n}{suffix}{ext}"
            taken.add(src)
            fonts[src] = (path, ttc_idx)
            extra = f" font-weight: {weight}; font-style: {slant};" if weight and slant else ""
            rules.append(f'@font-face {{ font-family: "{safe_family}";{extra} src: url("{src}"); }}\n')
        n += 1
        declared.add(low)
    return fonts, "".join(rules)
