"""Parser CSS único sin dependencias y utilidades de color y contraste WCAG."""

from dataclasses import dataclass
import re

# Colores CSS estándar (CSS Color 4) para parse_color; transparent se descarta a propósito.
NAMED_COLORS = {
    "aliceblue": (240, 248, 255), "antiquewhite": (250, 235, 215), "aqua": (0, 255, 255),
    "aquamarine": (127, 255, 212), "azure": (240, 255, 255), "beige": (245, 245, 220),
    "bisque": (255, 228, 196), "black": (0, 0, 0), "blanchedalmond": (255, 235, 205),
    "blue": (0, 0, 255), "blueviolet": (138, 43, 226), "brown": (165, 42, 42),
    "burlywood": (222, 184, 135), "cadetblue": (95, 158, 160), "chartreuse": (127, 255, 0),
    "chocolate": (210, 105, 30), "coral": (255, 127, 80), "cornflowerblue": (100, 149, 237),
    "cornsilk": (255, 248, 220), "crimson": (220, 20, 60), "cyan": (0, 255, 255),
    "darkblue": (0, 0, 139), "darkcyan": (0, 139, 139), "darkgoldenrod": (184, 134, 11),
    "darkgray": (169, 169, 169), "darkgreen": (0, 100, 0), "darkgrey": (169, 169, 169),
    "darkkhaki": (189, 183, 107), "darkmagenta": (139, 0, 139), "darkolivegreen": (85, 107, 47),
    "darkorange": (255, 140, 0), "darkorchid": (153, 50, 204), "darkred": (139, 0, 0),
    "darksalmon": (233, 150, 122), "darkseagreen": (143, 188, 143), "darkslateblue": (72, 61, 139),
    "darkslategray": (47, 79, 79), "darkslategrey": (47, 79, 79), "darkturquoise": (0, 206, 209),
    "darkviolet": (148, 0, 211), "deeppink": (255, 20, 147), "deepskyblue": (0, 191, 255),
    "dimgray": (105, 105, 105), "dimgrey": (105, 105, 105), "dodgerblue": (30, 144, 255),
    "firebrick": (178, 34, 34), "floralwhite": (255, 250, 240), "forestgreen": (34, 139, 34),
    "fuchsia": (255, 0, 255), "gainsboro": (220, 220, 220), "ghostwhite": (248, 248, 255),
    "gold": (255, 215, 0), "goldenrod": (218, 165, 32), "gray": (128, 128, 128),
    "green": (0, 128, 0), "greenyellow": (173, 255, 47), "grey": (128, 128, 128),
    "honeydew": (240, 255, 240), "hotpink": (255, 105, 180), "indianred": (205, 92, 92),
    "indigo": (75, 0, 130), "ivory": (255, 255, 240), "khaki": (240, 230, 140),
    "lavender": (230, 230, 250), "lavenderblush": (255, 240, 245), "lawngreen": (124, 252, 0),
    "lemonchiffon": (255, 250, 205), "lightblue": (173, 216, 230), "lightcoral": (240, 128, 128),
    "lightcyan": (224, 255, 255), "lightgoldenrodyellow": (250, 250, 210), "lightgray": (211, 211, 211),
    "lightgreen": (144, 238, 144), "lightgrey": (211, 211, 211), "lightpink": (255, 182, 193),
    "lightsalmon": (255, 160, 122), "lightseagreen": (32, 178, 170), "lightskyblue": (135, 206, 250),
    "lightslategray": (119, 136, 153), "lightslategrey": (119, 136, 153), "lightsteelblue": (176, 196, 222),
    "lightyellow": (255, 255, 224), "lime": (0, 255, 0), "limegreen": (50, 205, 50),
    "linen": (250, 240, 230), "magenta": (255, 0, 255), "maroon": (128, 0, 0),
    "mediumaquamarine": (102, 205, 170), "mediumblue": (0, 0, 205), "mediumorchid": (186, 85, 211),
    "mediumpurple": (147, 112, 219), "mediumseagreen": (60, 179, 113), "mediumslateblue": (123, 104, 238),
    "mediumspringgreen": (0, 250, 154), "mediumturquoise": (72, 209, 204), "mediumvioletred": (199, 21, 133),
    "midnightblue": (25, 25, 112), "mintcream": (245, 255, 250), "mistyrose": (255, 228, 225),
    "moccasin": (255, 228, 181), "navajowhite": (255, 222, 173), "navy": (0, 0, 128),
    "oldlace": (253, 245, 230), "olive": (128, 128, 0), "olivedrab": (107, 142, 35),
    "orange": (255, 165, 0), "orangered": (255, 69, 0), "orchid": (218, 112, 214),
    "palegoldenrod": (238, 232, 170), "palegreen": (152, 251, 152), "paleturquoise": (175, 238, 238),
    "palevioletred": (219, 112, 147), "papayawhip": (255, 239, 213), "peachpuff": (255, 218, 185),
    "peru": (205, 133, 63), "pink": (255, 192, 203), "plum": (221, 160, 221),
    "powderblue": (176, 224, 230), "purple": (128, 0, 128), "rebeccapurple": (102, 51, 153),
    "red": (255, 0, 0), "rosybrown": (188, 143, 143), "royalblue": (65, 105, 225),
    "saddlebrown": (139, 69, 19), "salmon": (250, 128, 114), "sandybrown": (244, 164, 96),
    "seagreen": (46, 139, 87), "seashell": (255, 245, 238), "sienna": (160, 82, 45),
    "silver": (192, 192, 192), "skyblue": (135, 206, 235), "slateblue": (106, 90, 205),
    "slategray": (112, 128, 144), "slategrey": (112, 128, 144), "snow": (255, 250, 250),
    "springgreen": (0, 255, 127), "steelblue": (70, 130, 180), "tan": (210, 180, 140),
    "teal": (0, 128, 128), "thistle": (216, 191, 216), "tomato": (255, 99, 71),
    "turquoise": (64, 224, 208), "violet": (238, 130, 238), "wheat": (245, 222, 179),
    "white": (255, 255, 255), "whitesmoke": (245, 245, 245), "yellow": (255, 255, 0),
    "yellowgreen": (154, 205, 50),
}

_IMPORTANT_RE = re.compile(r"\s*!\s*important\s*$", re.I)
_HEX_RE = re.compile(r"^#([0-9a-f]{3}|[0-9a-f]{4}|[0-9a-f]{6}|[0-9a-f]{8})$", re.I)
_RGB_RE = re.compile(
    r"^rgba?\(\s*([+-]?\d+(?:\.\d+)?%?)\s*[,\s]\s*([+-]?\d+(?:\.\d+)?%?)\s*[,\s]\s*([+-]?\d+(?:\.\d+)?%?)"
    r"(?:\s*[,/]\s*([+-]?\d*(?:\.\d+)?%?))?\s*\)$",
    re.I,
)
_FIRST_LETTER_RE = re.compile(r"::?first-letter\b", re.I)
_PSEUDO_EL_RE = re.compile(r"::?(:?after|before|first-letter|first-line)\b", re.I)
_NON_COLOR_KEYWORDS = frozenset({"inherit", "transparent", "currentcolor", "initial", "unset", "revert", "revert-layer", "none"})
BLACK = (0, 0, 0, 1.0)
WHITE = (255, 255, 255, 1.0)


@dataclass
class Rule:
    """Regla CSS con sus selectores, declaraciones (prop, valor, important), @media y posiciones en el texto."""
    selectors: tuple
    decls: list
    media: str = ""
    start: int = 0
    end: int = 0


def _skip_ws_and_comments(css, pos, end):
    """Avanza espacios y comentarios /* ... */ sin lanzar nunca aunque falte el cierre."""
    while pos < end:
        ch = css[pos]
        if ch in " \t\r\n\f":
            pos += 1
        elif ch == "/" and pos + 1 < end and css[pos + 1] == "*":
            close = css.find("*/", pos + 2, end)
            pos = end if close < 0 else close + 2
        else:
            break
    return pos


def _strip_comments(text):
    """Elimina comentarios /* ... */ fuera de cadenas entrecomilladas."""
    if "/*" not in text:
        return text
    out, i, n = [], 0, len(text)
    while i < n:
        ch = text[i]
        if ch in ("'", '"'):
            j = i + 1
            while j < n and text[j] != ch:
                j += 2 if text[j] == "\\" and j + 1 < n else 1
            end_q = min(n, j + 1)
            out.append(text[i:end_q])
            i = end_q
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            close = text.find("*/", i + 2)
            i = n if close < 0 else close + 2
            out.append(" ")
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _split_top_level(text, sep):
    """Parte text por sep ignorando cadenas, comentarios, paréntesis y corchetes."""
    parts, start, i, n = [], 0, 0, len(text)
    parens = brackets = 0
    while i < n:
        ch = text[i]
        if ch in ("'", '"'):
            i += 1
            while i < n and text[i] != ch:
                i += 2 if text[i] == "\\" and i + 1 < n else 1
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            close = text.find("*/", i + 2)
            i = n if close < 0 else close + 2
            continue
        if ch == "(":
            parens += 1
        elif ch == ")" and parens:
            parens -= 1
        elif ch == "[":
            brackets += 1
        elif ch == "]" and brackets:
            brackets -= 1
        elif ch == sep and parens == 0 and brackets == 0:
            parts.append(text[start:i])
            start = i + 1
        i += 1
    parts.append(text[start:])
    return parts


def _find_matching_brace(css, open_pos, end):
    """Encuentra el cierre '}' correspondiente al '{' en open_pos respetando cadenas, comentarios y anidado."""
    depth, i = 1, open_pos + 1
    while i < end and depth > 0:
        ch = css[i]
        if ch in ("'", '"'):
            i += 1
            while i < end and css[i] != ch:
                i += 2 if css[i] == "\\" and i + 1 < end else 1
            i += 1
            continue
        if ch == "/" and i + 1 < end and css[i + 1] == "*":
            close = css.find("*/", i + 2, end)
            i = end if close < 0 else close + 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _parse_decls(body):
    """Extrae lista [(prop, valor, important)] de un bloque de declaraciones CSS."""
    decls = []
    for raw in _split_top_level(body, ";"):
        item = _strip_comments(raw).strip()
        if not item:
            continue
        colon = -1
        parens = brackets = 0
        i, n = 0, len(item)
        while i < n:
            ch = item[i]
            if ch in ("'", '"'):
                i += 1
                while i < n and item[i] != ch:
                    i += 2 if item[i] == "\\" and i + 1 < n else 1
            elif ch == "(":
                parens += 1
            elif ch == ")" and parens:
                parens -= 1
            elif ch == "[":
                brackets += 1
            elif ch == "]" and brackets:
                brackets -= 1
            elif ch == ":" and parens == 0 and brackets == 0:
                colon = i
                break
            i += 1
        if colon <= 0:
            continue
        prop = item[:colon].strip().lower()
        val_raw = item[colon + 1:].strip()
        if not prop or not val_raw:
            continue
        val, count = _IMPORTANT_RE.subn("", val_raw)
        val = val.strip()
        if val:
            decls.append((prop, val, bool(count)))
    return decls


def _parse_range(css, pos, end, media, out):
    """Recorre css[pos:end] añadiendo reglas a out; soporta @media anidado y CSS roto sin lanzar."""
    while pos < end:
        pos = _skip_ws_and_comments(css, pos, end)
        if pos >= end:
            break
        if css[pos] == "}":
            pos += 1
            continue
        start = pos
        i, parens, brackets = pos, 0, 0
        brace_pos = semi_pos = -1
        while i < end:
            ch = css[i]
            if ch in ("'", '"'):
                i += 1
                while i < end and css[i] != ch:
                    i += 2 if css[i] == "\\" and i + 1 < end else 1
                i += 1
                continue
            if ch == "/" and i + 1 < end and css[i + 1] == "*":
                close = css.find("*/", i + 2, end)
                i = end if close < 0 else close + 2
                continue
            if ch == "(":
                parens += 1
            elif ch == ")" and parens:
                parens -= 1
            elif ch == "[":
                brackets += 1
            elif ch == "]" and brackets:
                brackets -= 1
            elif ch == "{" and parens == 0 and brackets == 0:
                brace_pos = i
                break
            elif ch == ";" and parens == 0 and brackets == 0:
                semi_pos = i
                break
            elif ch == "}" and parens == 0 and brackets == 0:
                semi_pos = i
                break
            i += 1
        if semi_pos >= 0:
            pos = semi_pos + 1
            continue
        if brace_pos < 0:
            break
        close_pos = _find_matching_brace(css, brace_pos, end)
        body_end = end if close_pos < 0 else close_pos
        rule_end = end if close_pos < 0 else close_pos + 1
        prelude = _strip_comments(css[start:brace_pos]).strip()
        if prelude.startswith("@"):
            low = prelude.lower()
            if low.startswith("@media"):
                cond = prelude[6:].strip()
                nested = f"{media} and {cond}" if (media and cond) else (cond or media)
                _parse_range(css, brace_pos + 1, body_end, nested, out)
            elif low.startswith("@supports"):
                _parse_range(css, brace_pos + 1, body_end, media, out)
            elif low.startswith("@font-face"):
                decls = _parse_decls(css[brace_pos + 1:body_end])
                out.append(Rule(("@font-face",), decls, media, start, rule_end))
            elif low.startswith("@page"):
                decls = _parse_decls(css[brace_pos + 1:body_end])
                out.append(Rule((prelude,), decls, media, start, rule_end))
            # @keyframes u otras reglas-arroba con bloque: se saltan enteras sin confundir con selectores
        else:
            sels = tuple(" ".join(s.split()) for s in _split_top_level(prelude, ",") if s.strip())
            if sels:
                decls = _parse_decls(css[brace_pos + 1:body_end])
                out.append(Rule(sels, decls, media, start, rule_end))
        pos = rule_end


def parse(css):
    """Analiza una hoja CSS y devuelve list[Rule]. Nunca lanza excepción aunque el CSS esté roto."""
    if not isinstance(css, str) or not css:
        return []
    rules = []
    _parse_range(css, 0, len(css), "", rules)
    return rules


def _rgb_channel(token):
    if token.endswith("%"):
        val = float(token[:-1]) * 2.55
    else:
        val = float(token)
    return max(0, min(255, int(round(val))))


def parse_color(value):
    """Interpreta un color CSS -> (r, g, b, a) con rgb en 0..255 y a en 0..1; None para transparent/inherit/inválido."""
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if not text or text in _NON_COLOR_KEYWORDS:
        return None
    if text in NAMED_COLORS:
        r, g, b = NAMED_COLORS[text]
        return (r, g, b, 1.0)
    m_hex = _HEX_RE.match(text)
    if m_hex:
        h = m_hex.group(1)
        if len(h) == 3:
            return (int(h[0] * 2, 16), int(h[1] * 2, 16), int(h[2] * 2, 16), 1.0)
        if len(h) == 4:
            return (int(h[0] * 2, 16), int(h[1] * 2, 16), int(h[2] * 2, 16), int(h[3] * 2, 16) / 255.0)
        if len(h) == 6:
            return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 1.0)
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), int(h[6:8], 16) / 255.0)
    m_rgb = _RGB_RE.match(text)
    if m_rgb:
        try:
            r = _rgb_channel(m_rgb.group(1))
            g = _rgb_channel(m_rgb.group(2))
            b = _rgb_channel(m_rgb.group(3))
            raw_a = m_rgb.group(4)
            if raw_a is None:
                a = 1.0
            elif raw_a.endswith("%"):
                a = max(0.0, min(1.0, float(raw_a[:-1]) / 100.0))
            else:
                a = max(0.0, min(1.0, float(raw_a)))
            return (r, g, b, a)
        except ValueError:
            return None
    return None


# Lo que puede llevar «rgba(…)» sin ser un color: comentarios, cadenas («content»), url() y letras escapadas. Detrás de
# otra letra tampoco lo es («mi-rgba(»)
_RGBA_TOKEN = re.compile(r"""/\*.*?(?:\*/|\Z)|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\burl\((?:\\.|[^)"'\\])*\)|\\."""
                         r"""|(?<![\w-])(rgba\([^)]+\))""", re.I | re.S)


def replace_rgba(css):
    """css con cada color rgba(…) mezclado sobre blanco, como #rrggbb. Vale para un valor o para una hoja entera."""
    def solid(match):
        color = parse_color(match[1])
        return match[0] if color is None else blend_on_white(color)

    return _RGBA_TOKEN.sub(solid, css) if "rgba(" in css.lower() else css


def is_drop_cap(selector):
    return bool(_FIRST_LETTER_RE.search(selector))


def floats(decls):
    """¿Sacan estas declaraciones el elemento de la línea?"""
    return any(p == "float" and v.strip().lower() not in ("none", "inherit", "initial", "unset") for p, v, _ in decls)


def blend_on_white(rgba):
    """Mezcla un color (r, g, b, a) sobre fondo blanco y devuelve #rrggbb (para EPUB 2 / ADE sin rgba)."""
    r, g, b, a = rgba
    r_out = max(0, min(255, round(r * a + 255.0 * (1.0 - a))))
    g_out = max(0, min(255, round(g * a + 255.0 * (1.0 - a))))
    b_out = max(0, min(255, round(b * a + 255.0 * (1.0 - a))))
    return f"#{r_out:02x}{g_out:02x}{b_out:02x}"


def luminance(color):
    """Luminancia relativa WCAG 2.x en [0.0, 1.0] de un color (r, g, b[, a]) o cadena CSS."""
    if isinstance(color, str):
        parsed = parse_color(color)
        if parsed is None:
            return 0.0
        r, g, b = parsed[:3]
    else:
        r, g, b = color[0], color[1], color[2]

    def _lin(ch):
        s = ch / 255.0
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(a, b):
    """Relación de contraste WCAG entre dos colores (1.0 a 21.0)."""
    la, lb = luminance(a), luminance(b)
    hi, lo = (la, lb) if la >= lb else (lb, la)
    return (hi + 0.05) / (lo + 0.05)


# ------------------------------------------------------------------ criterio compartido de colores (degrade y compat)


def _split_css_values(val):
    """Tokens separados por espacios respetando paréntesis (p. ej. rgba(0, 0, 0, 0.2))."""
    tokens, start, i, n, depth = [], 0, 0, len(val), 0
    while i < n:
        ch = val[i]
        if ch == "(":
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
        elif ch in " \t\r\n" and depth == 0:
            if i > start:
                tokens.append(val[start:i])
            start = i + 1
        i += 1
    if start < n:
        tokens.append(val[start:])
    return tokens


def extract_bg_color(prop, value):
    """Extrae el color de background/background-color: (r,g,b,a), 'transparent' si lo limpia, o None."""
    low = (value or "").strip().lower()
    if prop == "background-color":
        if low in ("transparent", "none"):
            return "transparent"
        return parse_color(low)
    if prop == "background":
        tokens = _split_css_values(low)
        for tok in tokens:
            if tok == "transparent":
                return "transparent"
            col = parse_color(tok)
            if col is not None:
                return col
        if low == "none":
            return "transparent"
    return None


def is_opaque_color(rgba):
    """Indica si un color pintado cubre el fondo del lector (opaco o casi opaco)."""
    return isinstance(rgba, tuple) and rgba[3] >= 0.85


def is_extreme_dark_mode_color(rgba):
    """Color casi negro o casi blanco que se pierde al invertir el fondo en modo oscuro o claro."""
    return contrast(rgba, BLACK) < 2.0 or contrast(rgba, WHITE) < 1.5


def contrast_text_for_bg(rgba):
    """Color de texto legible (#1a1a1a o #ffffff) sobre el fondo opaco rgba."""
    return "#ffffff" if luminance(rgba) < 0.2 else "#1a1a1a"


def normalize_selector(sel):
    """Normaliza espacios y combinadores de un selector CSS para comparar ancestros y duplicados."""
    s = " ".join((sel or "").strip().lower().split())
    s = re.sub(r"\s*([>+~])\s*", r" \1 ", s)
    return " ".join(s.split())


def selector_ancestors(norm_sel):
    """Selectores ancestro o menos específicos del mismo elemento que pueden aportar fondo o color."""
    out = []
    # Pseudo-elemento: hereda de su elemento base (p. ej. h1::after hereda de h1)
    base = _PSEUDO_EL_RE.sub("", norm_sel).strip()
    if base and base != norm_sel:
        out.append(base)
    parts = base.split(" ") if base else []
    # Prefijos de descendencia o hijo directo (p. ej. table.tabla.juego para table.tabla.juego td)
    for i in range(len(parts) - 1, 0, -1):
        if parts[i] in (">", "+", "~"):
            continue
        if parts[i - 1] in ("+", "~"):
            continue  # hermanos no son ancestros
        prefix = " ".join(parts[:i]).rstrip(" >").strip()
        if prefix and prefix not in out:
            out.append(prefix)
    # Selector del mismo elemento con menos clases (p. ej. div.marco para div.marco.juego)
    if base and " " not in base and "." in base:
        head, *classes = base.split(".")
        if head and len(classes) > 1:
            for k in range(len(classes) - 1, 0, -1):
                cand = head + "." + ".".join(classes[:k])
                if cand not in out:
                    out.append(cand)
        if head and head not in out:
            out.append(head)
    if base not in ("body", "html"):
        for root in ("body", "html"):
            if root not in out:
                out.append(root)
    return out


def analyze_rule_colors(rules):
    """Analiza fondo opaco y color efectivo por selector (criterio único compartido entre degrade y compat).
    Devuelve (bad_text, bad_bg, opaque_bg_for, has_fg_for):
      - bad_text: [(rule_idx, sel, rgba)] de selectores cuyo color efectivo es casi negro/blanco sin fondo opaco.
      - bad_bg: [(rule_idx, sel, bg_rgba)] de selectores cuyo fondo efectivo es opaco sin color propio ni ancestro.
      - opaque_bg_for(sel): color opaco efectivo del selector o de un ancestro, o None.
      - has_fg_for(sel): True si el selector o un ancestro fija un color explícito."""
    sel_bg = {}       # norm_sel -> (r,g,b,a) | "transparent" | None
    sel_bg_idx = {}   # norm_sel -> rule_idx
    sel_fg = {}       # norm_sel -> (r,g,b,a) | None
    sel_fg_idx = {}   # norm_sel -> rule_idx
    orig_name = {}    # norm_sel -> texto original del selector

    for idx, rule in enumerate(rules):
        if rule.media or rule.selectors == ("@font-face",):
            continue
        rule_bg = None
        rule_fg = None
        for prop, val, _ in rule.decls:
            if prop in ("background", "background-color"):
                bg = extract_bg_color(prop, val)
                if bg is not None:
                    rule_bg = bg
            elif prop == "color":
                low = val.strip().lower()
                if low in ("inherit", "currentcolor", "initial", "unset"):
                    rule_fg = "reset"
                else:
                    col = parse_color(val)
                    if col is not None:
                        rule_fg = col
        for raw_sel in rule.selectors:
            ns = normalize_selector(raw_sel)
            if not ns:
                continue
            orig_name.setdefault(ns, raw_sel)
            if rule_bg is not None:
                sel_bg[ns] = rule_bg
                sel_bg_idx[ns] = idx
            if rule_fg == "reset":
                sel_fg[ns] = None
                sel_fg_idx[ns] = idx
            elif rule_fg is not None:
                sel_fg[ns] = rule_fg
                sel_fg_idx[ns] = idx

    def opaque_bg_for(sel):
        ns = normalize_selector(sel)
        own = sel_bg.get(ns)
        if own == "transparent":
            return None
        if is_opaque_color(own):
            return own
        for anc in selector_ancestors(ns):
            anc_bg = sel_bg.get(anc)
            if anc_bg == "transparent":
                continue
            if is_opaque_color(anc_bg):
                return anc_bg
        return None

    def has_fg_for(sel):
        ns = normalize_selector(sel)
        if sel_fg.get(ns) is not None:
            return True
        return any(sel_fg.get(anc) is not None for anc in selector_ancestors(ns))

    bad_text = []
    for ns, fg in sel_fg.items():
        if fg is not None and is_extreme_dark_mode_color(fg) and opaque_bg_for(ns) is None:
            bad_text.append((sel_fg_idx[ns], orig_name[ns], fg))

    bad_bg = []
    for ns, bg in sel_bg.items():
        if is_opaque_color(bg) and not has_fg_for(ns):
            bad_bg.append((sel_bg_idx[ns], orig_name[ns], bg))

    return bad_text, bad_bg, opaque_bg_for, has_fg_for
