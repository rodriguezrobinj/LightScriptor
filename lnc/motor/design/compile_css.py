"""Compilación de hojas CSS por lector y degradación determinista e idempotente."""

from pathlib import Path
import re

from lnc.motor.convert.fonts import FONTS, FONT_DIR, HEADING_FONTS, HEADING_FONT_CHOICES
from lnc.motor.convert.named_styles import named_style_fonts, named_styles_css

from .cssrules import (
    _split_top_level,
    analyze_rule_colors,
    blend_on_white,
    contrast_text_for_bg,
    extract_bg_color,
    is_extreme_dark_mode_color,
    is_opaque_color,
    luminance,
    normalize_selector,
    parse,
    parse_color,
)
from .stylesheets import (
    BASE_CSS,
    BOX_STYLES,
    MARKUP_CSS,
    ORIGINAL,
    STYLES,
    TITLE_STYLES,
    indent_css,
    separator_color_css,
    toc_css,
)
from .template import template_css
from .tokens import theme_to_options

TARGETS = ("epub3", "epub2", "kindle", "kobo", "apple", "ade", "preview")

_RGBA_RE = re.compile(r"rgba\(\s*[^)]+\)", re.I)
_FIRST_LETTER_RE = re.compile(r"::?first-letter\b", re.I)
_DOUBLE_PSEUDO_RE = re.compile(r"::(after|before|first-letter|first-line)\b", re.I)
_ZERO_BORDER_RE = re.compile(r"^(?:0(?:px|pt|em|rem|%)?|none|hidden)(?:\s+(?:none|hidden|0(?:px|pt|em|rem|%)?))*$", re.I)
_ZERO_RADIUS_RE = re.compile(r"^(?:0(?:px|pt|em|rem|%)?\s*)+$", re.I)
_BORDER_RADIUS_PROPS = frozenset({
    "border-radius", "border-top-left-radius", "border-top-right-radius",
    "border-bottom-left-radius", "border-bottom-right-radius",
})
_DROP_CAP_REMOVE = frozenset({
    "float", "line-height", "margin", "margin-top", "margin-right", "margin-bottom", "margin-left",
})
_BORDER_SIDE_PROPS = frozenset({"border-top", "border-right", "border-bottom", "border-left"})


def target_for(profile, epub2=False, kepub=False):
    """Destino de compatibilidad CSS para un perfil de salida y las banderas epub2/kepub."""
    if epub2:
        return "epub2"
    if profile == "Kindle":
        return "kindle"
    if kepub or profile in ("Kobo", "E-reader de tinta"):
        return "kobo"
    if profile in ("Móvil", "Tablet"):
        return "apple"
    if profile == "Lector antiguo (EPUB 2)":
        return "epub2"
    return "epub3"


def font_faces(font, heading_font):
    """Reglas @font-face y diccionario {ruta_epub: Path} para la fuente del texto y la de títulos."""
    fonts = {}
    css = ""
    if font in FONTS:
        for weight, slant in (("400", "normal"), ("400", "italic"), ("700", "normal"), ("700", "italic")):
            fonts[f"fonts/{FONTS[font]}-{weight}-{slant}.ttf"] = FONT_DIR / f"{FONTS[font]}-{weight}-{slant}.ttf"
            css += (f'@font-face {{ font-family: "{font}"; font-weight: {weight}; font-style: {slant}; '
                    f'src: url("fonts/{FONTS[font]}-{weight}-{slant}.ttf"); }}\n')
        css += f'body {{ font-family: "{font}", serif; }}\n'
    elif font and Path(font).is_file():  # fuente propia: un solo archivo, el lector simula negrita y cursiva
        src, family = f"fonts/propia{Path(font).suffix.lower()}", re.sub(r'["\\]', "", Path(font).stem)
        fonts[src] = Path(font)  # nombre fijo: el del usuario puede llevar espacios o tildes, que rompen el href
        css += f'@font-face {{ font-family: "{family}"; src: url("{src}"); }}\nbody {{ font-family: "{family}", serif; }}\n'
    bundled = HEADING_FONTS.get(heading_font)
    if bundled or (heading_font and heading_font not in HEADING_FONT_CHOICES and Path(heading_font).is_file()):
        src = f"fonts/{bundled}" if bundled else f"fonts/titulos{Path(heading_font).suffix.lower()}"
        fonts[src] = FONT_DIR / bundled if bundled else Path(heading_font)
        css += (f'@font-face {{ font-family: "Titulos"; src: url("{src}"); }}\n'
                'h1, h1 span, h2 { font-family: "Titulos", serif; font-weight: normal; }\n')
    return css, fonts


def _shadow_color(val, blend_rgba):
    """Extrae el primer color de una declaración box-shadow (o '' si es none o no lleva color)."""
    low = (val or "").strip().lower()
    if not low or low in ("none", "inherit", "initial", "unset"):
        return ""
    first = _split_top_level(low, ",")[0]
    i, n, tokens, start, depth = 0, len(first), [], 0, 0
    while i < n:
        ch = first[i]
        if ch == "(":
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
        elif ch in " \t\r\n" and depth == 0:
            if i > start:
                tokens.append(first[start:i])
            start = i + 1
        i += 1
    if start < n:
        tokens.append(first[start:])
    for tok in tokens:
        col = parse_color(tok)
        if col is not None:
            if blend_rgba and col[3] < 1.0:
                return blend_on_white(col)
            return tok
    return ""


def _replace_rgba(val):
    """Sustituye cada rgba(...) por su equivalente #rrggbb mezclado sobre blanco."""
    changed = False

    def repl(match):
        nonlocal changed
        col = parse_color(match.group(0))
        if col is None:
            return match.group(0)
        changed = True
        return blend_on_white(col)

    return _RGBA_RE.sub(repl, val), changed


def _has_visible_border(decls):
    """Indica si las declaraciones de la regla ya dibujan algún borde distinto de 0/none."""
    visible = False
    for prop, val, _ in decls:
        low = val.strip().lower()
        if prop == "border":
            visible = not _ZERO_BORDER_RE.match(low)
        elif prop in _BORDER_SIDE_PROPS and not _ZERO_BORDER_RE.match(low):
            visible = True
    return visible


def _fmt_decl(prop, val, important):
    return f"{prop}: {val} !important" if important else f"{prop}: {val}"


def degrade(css, target):
    """Adapta css a las limitaciones del lector target editando solo las reglas afectadas.
    Determinista e idempotente; epub3 devuelve css tal cual y preview (MuPDF, sobre papel blanco) solo cambia rgba()."""
    if not css or target == "epub3" or target not in TARGETS:
        return css
    if target == "preview":
        return _replace_rgba(css)[0]
    rules = parse(css)
    if not rules:
        return css

    is_legacy = target in ("epub2", "ade")
    is_restricted = target in ("kindle", "epub2", "ade")
    # En Kindle rgba() se conserva: un tinte translúcido se adapta mejor al modo oscuro que un sólido sobre blanco.

    work = []  # lista paralela a rules: [selectors_list, decls_list, changed_bool]
    for rule in rules:
        sels = list(rule.selectors)
        decls = list(rule.decls)
        changed = False

        if rule.selectors == ("@font-face",):
            work.append([sels, decls, False])
            continue

        # 1. Selectores con doble «::» en EPUB 2 / ADE -> un solo «:»
        if is_legacy:
            new_sels = [_DOUBLE_PSEUDO_RE.sub(r":\1", s) for s in sels]
            if new_sels != sels:
                sels = new_sels
                changed = True

        # 2. Sombras (box-shadow, text-shadow) en Kindle, EPUB 2 y ADE
        if is_restricted:
            shadow_col = ""
            filtered = []
            for prop, val, imp in decls:
                if prop == "box-shadow":
                    if not shadow_col:
                        shadow_col = _shadow_color(val, blend_rgba=is_legacy)
                    changed = True
                    continue
                if prop == "text-shadow":
                    changed = True
                    continue
                filtered.append((prop, val, imp))
            if shadow_col and not _has_visible_border(filtered):
                replaced = False
                for i, (prop, val, imp) in enumerate(filtered):
                    if prop == "border" and _ZERO_BORDER_RE.match(val.strip().lower()):
                        filtered[i] = ("border", f"1px solid {shadow_col}", imp)
                        replaced = True
                        break
                if not replaced:
                    filtered.append(("border", f"1px solid {shadow_col}", False))
                changed = True
            decls = filtered

        # 3. Capitular flotante (::first-letter / :first-letter con float) en Kindle, EPUB 2 y ADE
        if is_restricted and any(_FIRST_LETTER_RE.search(s) for s in sels):
            has_float = any(p == "float" and v.strip().lower() not in ("none", "initial", "unset") for p, v, _ in decls)
            if has_float:
                new_decls = []
                set_size = False
                for prop, val, imp in decls:
                    if prop in _DROP_CAP_REMOVE:
                        changed = True
                        continue
                    if prop == "font-size":
                        new_decls.append(("font-size", "1.6em", imp))
                        set_size = True
                        changed = True
                    else:
                        new_decls.append((prop, val, imp))
                if not set_size:
                    new_decls.append(("font-size", "1.6em", False))
                    changed = True
                decls = new_decls

        # 4. rgba() -> #rrggbb mezclado sobre blanco en EPUB 2 y ADE
        if is_legacy:
            rgba_bg = None
            new_decls = []
            for prop, val, imp in decls:
                if "rgba(" in val.lower():
                    new_val, did = _replace_rgba(val)
                    if did:
                        changed = True
                        if prop in ("background", "background-color"):
                            rgba_bg = extract_bg_color(prop, new_val)
                    new_decls.append((prop, new_val, imp))
                else:
                    new_decls.append((prop, val, imp))
            decls = new_decls
            if is_opaque_color(rgba_bg) and not any(p == "color" for p, _, _ in decls):
                decls.append(("color", contrast_text_for_bg(rgba_bg), False))
                changed = True

        work.append([sels, decls, changed])

    # Construir reglas temporales tras rgba/sombras para compartir exactamente el criterio de color con compat.
    from .cssrules import Rule

    temp_rules = [Rule(tuple(sels), decls, r.media, r.start, r.end) for r, (sels, decls, _) in zip(rules, work)]
    bad_text, bad_bg, opaque_bg_for, has_fg_for = analyze_rule_colors(temp_rules)
    bad_text_indices = {idx for idx, _, _ in bad_text}
    bad_bg_by_rule = {}
    for idx, sel, bg_rgba in bad_bg:
        bad_bg_by_rule.setdefault(idx, []).append((sel, bg_rgba))

    extra_after = {}  # rule_idx -> texto de regla adicional si solo algunos selectores necesitaban color

    for idx, rule in enumerate(rules):
        if rule.media or rule.selectors == ("@font-face",):
            continue
        sels, decls, changed = work[idx]

        # 5. border-radius en reglas con fondo oscuro (luminancia < 0.2) en Kindle, EPUB 2 y ADE
        if is_restricted:
            has_dark_bg = any(
                (bg := opaque_bg_for(s)) is not None and luminance(bg) < 0.2
                for s in sels
            )
            if has_dark_bg:
                new_decls = []
                for prop, val, imp in decls:
                    if prop in _BORDER_RADIUS_PROPS and not _ZERO_RADIUS_RE.match(val.strip().lower()):
                        changed = True
                        continue
                    new_decls.append((prop, val, imp))
                decls = new_decls

        # 6. Modo oscuro (todos los destinos degradados): color extremo sin fondo opaco
        own_opaque_bg = any(
            is_opaque_color(extract_bg_color(p, v))
            for p, v, _ in decls if p in ("background", "background-color")
        )
        new_decls = []
        for prop, val, imp in decls:
            if prop == "color":
                col = parse_color(val)
                if col is not None and is_extreme_dark_mode_color(col):
                    backed = [s for s in sels if opaque_bg_for(s) is not None]
                    if len(backed) < len(sels) and (not own_opaque_bg or idx in bad_text_indices):
                        changed = True
                        if backed:  # los que sí tienen fondo conservan su color, en una regla aparte
                            extra_after[idx] = f"\n{', '.join(backed)} {{ {_fmt_decl(prop, val, imp)}; }}"
                        continue
            new_decls.append((prop, val, imp))
        decls = new_decls

        # 7. Modo oscuro: fondo opaco sin color (mismo selector o ancestro)
        if idx in bad_bg_by_rule and not any(p == "color" for p, _, _ in decls):
            missing_sels = [sel for sel, _ in bad_bg_by_rule[idx]]
            bg_rgba = bad_bg_by_rule[idx][0][1]
            fg = contrast_text_for_bg(bg_rgba)
            if len(missing_sels) == len(sels) or all(not has_fg_for(s) for s in sels):
                decls.append(("color", fg, False))
                changed = True
            else:
                extra_after[idx] = f"\n{', '.join(missing_sels)} {{ color: {fg}; }}"

        work[idx] = [sels, decls, changed]

    edits = []
    for idx, (rule, (sels, decls, changed)) in enumerate(zip(rules, work)):
        extra = extra_after.get(idx, "")
        if not changed and not extra:
            continue
        start, end = rule.start, rule.end
        if not changed:
            edits.append((end, end, extra))
        elif not decls:
            if end < len(css) and css[end] == "\n" and (start == 0 or css[start - 1] == "\n"):
                end += 1
            edits.append((start, end, extra.lstrip("\n")))
        else:
            body = "; ".join(_fmt_decl(p, v, imp) for p, v, imp in decls) + ";"
            rebuilt = f"{', '.join(sels)} {{ {body} }}"
            edits.append((start, end, rebuilt + extra))

    if not edits:
        return css
    out = css
    for start, end, repl in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        out = out[:start] + repl + out[end:]
    return out


def sheet_css(style="Clásico", title_style="Según el estilo",
              toc=("Clásico", "Según el diseño", "Según el diseño", "Según el diseño", "Junto al título"),
              toc_total=False, indent_all=False, whole_words=False, faces="",
              box_style="Sencillo", template=None, separator_color="", extra="", target="epub3"):
    """Compone la hoja base de write_epub en el orden exacto de la app y la degrada al destino target."""
    css = BASE_CSS + STYLES.get(style, STYLES["Clásico"])  # «Original» rehecho (EPUB 2): el clásico
    css += TITLE_STYLES.get(title_style, "")
    css += toc_css(*toc, toc_total)
    css = indent_css(css, indent_all)  # sin sangría salvo «Sangría en todos los párrafos»
    if whole_words:  # el PDF maquetado por MuPDF partía «mu-jer», «cue-ro» con hyphens: auto
        css += "p { -webkit-hyphens: none; hyphens: none; }\n"
    css += faces
    css += BOX_STYLES.get(box_style, "")
    css += template_css(template)  # «Diseñar plantilla…»: tras estilo, títulos y recuadros, gana sobre ellos
    css += separator_color_css(separator_color)
    css += extra
    return degrade(css, target)


def _faithful_faces(font, heading_font):
    """Reglas @font-face al estilo de write_faithful para temas con base_style == ORIGINAL."""
    fonts, css = {}, ""
    if font in FONTS:
        for weight, slant in (("400", "normal"), ("400", "italic"), ("700", "normal"), ("700", "italic")):
            fonts[f"fonts/{FONTS[font]}-{weight}-{slant}.ttf"] = FONT_DIR / f"{FONTS[font]}-{weight}-{slant}.ttf"
            css += (f'@font-face {{ font-family: "{font}"; font-weight: {weight}; font-style: {slant}; '
                    f'src: url("fonts/{FONTS[font]}-{weight}-{slant}.ttf"); }}\n')
        css += f'body, p {{ font-family: "{font}", serif; }}\n'
    elif font and Path(font).is_file():
        src = f"fonts/propia{Path(font).suffix.lower()}"
        fonts[src] = Path(font)
        css += f'@font-face {{ font-family: "Propia"; src: url("{src}"); }}\nbody, p {{ font-family: "Propia", serif; }}\n'
    bundled = HEADING_FONTS.get(heading_font)
    if bundled or (heading_font and heading_font not in HEADING_FONT_CHOICES and Path(heading_font).is_file()):
        src = f"fonts/{bundled}" if bundled else f"fonts/titulos{Path(heading_font).suffix.lower()}"
        fonts[src] = FONT_DIR / bundled if bundled else Path(heading_font)
        css += (f'@font-face {{ font-family: "Titulos"; src: url("{src}"); }}\n'
                'h1, h1 span, h2, h3 { font-family: "Titulos", serif; }\n')
    return css, fonts


def faithful_css(style=ORIGINAL, title_style="", font="", heading_font="", box_style="", template=None, markup=False):
    """(CSS que write_faithful añade a un EPUB de entrada, {ruta: fuente}): solo si se eligió otro aspecto o un estilo de
    títulos propio. markup: con algo escrito en el editor (versalitas, recuadros), cuyas reglas no trae el original."""
    css = "" if style in (ORIGINAL, "", None) else BASE_CSS + STYLES.get(style, "")
    if title_style and title_style != "Según el estilo":
        css += TITLE_STYLES.get(title_style, "")
    if not css and markup:
        css = MARKUP_CSS
    faces, fonts = _faithful_faces(font, heading_font)
    return css + faces + BOX_STYLES.get(box_style, "") + template_css(template), fonts


def compile_css(theme, target="epub3"):
    """Compila el CSS completo de un DesignTheme para target (idéntico al style.css que escribe write_epub)."""
    opts = theme_to_options(theme)
    font = (opts["font"] if opts["font"] in FONTS
            else opts["font_file"] if opts["font_file"] and Path(opts["font_file"]).is_file() else "")
    heading_font = (opts["heading_font"] if opts["heading_font"] in HEADING_FONTS
                    else opts["heading_font_file"]
                    if opts["heading_font"] == "Archivo propio" and opts["heading_font_file"]
                    and Path(opts["heading_font_file"]).is_file() else "")

    if theme.base_style == ORIGINAL:
        css, fonts = faithful_css(ORIGINAL, opts["title_style"], font, heading_font, opts["box_style"], opts["template"])
        css += separator_color_css(opts["separator_color"])
        _, style_faces = named_style_fonts(opts["named_styles"], fonts, css)
        css += style_faces + named_styles_css(opts["named_styles"])
        return degrade(css, target)

    faces, fonts = font_faces(font, heading_font)
    toc = (opts["toc_style"], opts["toc_heading_align"], opts["toc_sub_layout"],
           opts["toc_sub_style"], "Junto al título")
    css = sheet_css(
        theme.base_style, opts["title_style"], toc, False, opts["indent_all"], False,
        faces, opts["box_style"], opts["template"], opts["separator_color"], "", target=target,
    )
    _, style_faces = named_style_fonts(opts["named_styles"], fonts, css)
    if style_css := named_styles_css(opts["named_styles"]):
        css += "\n" + degrade(style_faces + style_css, target)
    return css
