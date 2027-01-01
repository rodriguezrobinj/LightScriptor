"""La plantilla y el diseño del PDF en medidas de Word: hoja, márgenes, fuentes, títulos, separadores, recuadros y franjas.

Deshace las cuentas de design.reference_word (que pasa Word al maquetador del PDF) y traduce también los estilos,
plantillas y opciones de TypesetOptions para que el Word exportado reproduzca el PDF maquetado."""

from pathlib import Path

from lnc.motor.convert.fonts import FONTS, HEADING_FONTS, HEADING_FONT_CHOICES, _sfnt_family_name, line_metrics
from lnc.motor.design.cssrules import blend_on_white
from lnc.motor.design.stylesheets import SEPARATORS, separator_choice, separator_color_value
from lnc.motor.design.template import ALIGN, LINE_HEIGHT, ORNAMENT, PARAGRAPH_GAP, SIZE, clean_template

A4, MARGIN = (11906, 16838), 1417  # y 2,5 cm, en vigésimas de punto
CHROME_COLOR = "#737373"  # el mismo gris suave que chrome.Painter usa en el PDF

# Estilos base del libro (espejo de design.stylesheets.STYLES + BASE_CSS). Medidas de texto en em sobre el cuerpo.
_STYLES = {
    "Clásico": {
        "family": "Times New Roman", "align": "justify", "leading": 1.5, "space_after": 0.4,
        "h1": {"align": "center", "size": 1.4, "bold": True, "space_before": 2.0, "space_after": 1.0},
        "num": {"size": 0.7, "bold": False},
        "name": {"size": 1.0},
    },
    "Moderno": {
        "family": "Arial", "align": "left", "leading": 1.5, "space_after": 0.8,
        "h1": {"align": "left", "size": 1.3, "bold": True, "space_before": 1.5, "space_after": 1.0},
        "num": {"size": 0.65, "bold": False, "caps": True, "tracking": 0.1, "color": "#666666"},
        "name": {"size": 1.0},
    },
    "Novela ligera": {
        "family": "Times New Roman", "align": "justify", "leading": 1.5, "space_after": 0.4,
        "h1": {"align": "center", "size": 1.25, "bold": True, "space_before_pct": 0.12, "space_after": 1.2,
               "borders": {"bottom": (1, "solid", "#999999")}, "pad_v": 6},
        "num": {"size": 0.8, "bold": False, "small_caps": True, "tracking": 0.15},
        "name": {"size": 1.2, "long_size": 1.0},
        "brk": {"size": 1.2},
    },
    "Editorial": {
        "family": "Times New Roman", "align": "justify", "leading": 1.6, "space_after": 0.0,
        "h1": {"align": "center", "size": 1.35, "bold": False, "space_before_pct": 0.15, "space_after": 1.6},
        "num": {"size": 0.72, "bold": False, "italic": True, "tracking": 0.06, "color": "#666666"},
        "name": {"size": 1.15, "long_size": 0.98, "tracking": 0.03},
    },
    "Novela web": {
        "family": "Arial", "align": "left", "leading": 1.55, "space_after": 0.9,
        "h1": {"align": "left", "size": 1.3, "bold": True, "space_before": 1.8, "space_after": 1.2,
               "borders": {"left": (3, "solid", "#777777")}, "pad_h": 9, "inset_left": 0.75},
        "num": {"size": 0.68, "bold": False, "caps": True, "tracking": 0.1, "color": "#666666"},
        "name": {"size": 1.05},
    },
    "Fantasía": {
        "family": "Times New Roman", "align": "justify", "leading": 1.55, "space_after": 0.4,
        "h1": {"align": "center", "size": 1.25, "bold": True, "space_before_pct": 0.11, "space_after": 1.4,
               "borders": {"top": (1, "solid", "#999999"), "bottom": (1, "solid", "#999999")}, "pad_v": 6},
        "num": {"size": 0.78, "bold": False, "small_caps": True, "tracking": 0.16},
        "name": {"size": 1.2, "long_size": 1.0},
        "brk": {"size": 1.15, "tracking": 0.12},
    },
}

# Variantes independientes de título de capítulo (espejo de design.stylesheets.TITLE_STYLES).
_TITLE_STYLES = {
    "Clásico": {
        "h1": {"align": "center", "size": 1.4, "bold": True, "space_before": 2.0, "space_after": 1.0},
        "num": {"size": 0.7, "bold": False},
        "name": {"size": 1.0, "long_size": 0.9},
    },
    "Moderno": {
        "h1": {"align": "left", "size": 1.3, "bold": True, "space_before": 1.5, "space_after": 1.0},
        "num": {"size": 0.65, "bold": False, "caps": True, "tracking": 0.1, "color": "#666666"},
        "name": {"size": 1.0, "long_size": 0.92},
    },
    "Novela ligera": {
        "h1": {"align": "center", "size": 1.25, "bold": True, "space_before_pct": 0.12, "space_after": 1.2,
               "borders": {"bottom": (1, "solid", "#999999")}, "pad_v": 6},
        "num": {"size": 0.8, "bold": False, "small_caps": True, "tracking": 0.15},
        "name": {"size": 1.2, "long_size": 1.0},
    },
    "Editorial": {
        "h1": {"align": "center", "size": 1.35, "bold": False, "space_before_pct": 0.15, "space_after": 1.6, "tracking": 0.03},
        "num": {"size": 0.72, "bold": False, "italic": True, "tracking": 0.06, "color": "#666666"},
        "name": {"size": 1.15, "long_size": 0.98, "tracking": 0.03},
    },
    "Línea corta": {
        "h1": {"align": "center", "size": 1.3, "bold": True, "space_before_pct": 0.12, "space_after": 1.3},
        "num": {"size": 0.76, "bold": False, "small_caps": True, "tracking": 0.14, "color": "#666666"},
        "name": {"size": 1.12, "long_size": 0.96},
        "after": {"kind": "line", "color": "#888888"},
    },
    "Doble línea": {
        "h1": {"align": "center", "size": 1.25, "bold": True, "space_before_pct": 0.10, "space_after": 1.3,
               "borders": {"top": (1, "solid", "#999999"), "bottom": (1, "solid", "#999999")}, "pad_v": 6},
        "num": {"size": 0.75, "bold": False, "small_caps": True, "tracking": 0.14},
        "name": {"size": 1.15, "long_size": 0.95},
    },
    "Ornamentado": {
        "h1": {"align": "center", "size": 1.25, "bold": True, "space_before_pct": 0.11, "space_after": 1.4, "tracking": 0.03,
               "borders": {"top": (1, "solid", "#999999"), "bottom": (1, "solid", "#999999")}, "pad_v": 6},
        "num": {"size": 0.78, "bold": False, "small_caps": True, "tracking": 0.16},
        "name": {"size": 1.18, "long_size": 0.98, "tracking": 0.02},
        "after": {"kind": "text", "text": "❖", "color": "#777777", "scale": 0.7, "tracking": 0.03},
    },
    "Barra lateral": {
        "h1": {"align": "left", "size": 1.3, "bold": True, "space_before": 2.0, "space_after": 1.1,
               "borders": {"left": (3, "solid", "#777777")}, "pad_h": 9, "inset_left": 0.75},
        "num": {"size": 0.7, "bold": False, "caps": True, "tracking": 0.1, "color": "#666666"},
        "name": {"size": 1.05, "long_size": 0.92},
    },
    "Recuadro": {
        "h1": {"align": "center", "size": 1.25, "bold": True, "space_before_pct": 0.10, "space_after": 1.4, "tracking": 0.02,
               "borders": dict.fromkeys(("top", "right", "bottom", "left"), (1, "solid", "#888888")), "pad_v": 7, "pad_h": 11},
        "num": {"size": 0.75, "bold": False, "small_caps": True, "tracking": 0.14, "color": "#666666"},
        "name": {"size": 1.12, "long_size": 0.95},
    },
    "Recuadro doble": {
        "h1": {"align": "center", "size": 1.25, "bold": True, "space_before_pct": 0.10, "space_after": 1.4, "tracking": 0.03,
               "borders": dict.fromkeys(("top", "right", "bottom", "left"), (3, "double", "#777777")), "pad_v": 7, "pad_h": 11},
        "num": {"size": 0.75, "bold": False, "small_caps": True, "tracking": 0.15},
        "name": {"size": 1.15, "long_size": 0.95},
    },
    "Cinta": {
        "h1": {"align": "center", "size": 1.25, "bold": True, "space_before_pct": 0.10, "space_after": 1.4, "tracking": 0.02,
               "borders": {"top": (1, "solid", "#888888"), "bottom": (1, "solid", "#888888")}, "background": "#f0f0f0",
               "pad_v": 8, "pad_h": 10},
        "num": {"size": 0.74, "bold": False, "small_caps": True, "tracking": 0.14},
        "name": {"size": 1.12, "long_size": 0.95},
    },
    "Derecha": {
        "h1": {"align": "right", "size": 1.3, "bold": True, "space_before_pct": 0.10, "space_after": 1.3,
               "borders": {"bottom": (1, "solid", "#999999")}, "pad_v": 5},
        "num": {"size": 0.68, "bold": False, "caps": True, "tracking": 0.12, "color": "#666666"},
        "name": {"size": 1.08, "long_size": 0.94},
    },
    "Minimalista": {
        "h1": {"align": "center", "size": 1.15, "bold": True, "space_before": 1.6, "space_after": 1.0,
               "caps": True, "tracking": 0.08},
        "num": {"size": 0.75, "bold": False, "caps": True, "tracking": 0.16, "color": "#666666"},
        "name": {"size": 1.0, "long_size": 0.92, "caps": False, "tracking": 0.0},
    },
}

_TEMPLATE_NUM = {
    "Pequeño": {"size": 0.7, "bold": False, "small_caps": False, "caps": False, "tracking": 0.0},
    "Grande": {"size": 2.4, "bold": True, "small_caps": False, "caps": False, "tracking": 0.0},
    "Versalitas": {"size": 0.8, "bold": False, "small_caps": True, "caps": False, "tracking": 0.15},
    "Oculto": {"hidden": True},
}


def _file_font_family(path_str):
    """Familia real de un archivo .ttf/.otf propio, o '' si no existe."""
    if not path_str:
        return ""
    p = Path(path_str)
    if not p.is_file():
        return ""
    try:
        return _sfnt_family_name(p.read_bytes()) or p.stem
    except OSError:
        return p.stem


def _resolve_body_font(font_opt, default_family):
    if font_opt in FONTS:
        return font_opt, None
    if font_opt and Path(font_opt).is_file():
        return _file_font_family(font_opt) or default_family, Path(font_opt)
    return default_family, None


def _resolve_heading_font(heading_font_opt):
    if heading_font_opt in HEADING_FONTS:
        return heading_font_opt, None
    if heading_font_opt and heading_font_opt not in HEADING_FONT_CHOICES and Path(heading_font_opt).is_file():
        return _file_font_family(heading_font_opt), Path(heading_font_opt)
    return "", None


def _tint_hex(color_hex):
    if not color_hex:
        return "#f0f0f0"
    r, g, b = bytes.fromhex(color_hex[1:])
    return blend_on_white((r, g, b, 0.13))


def _resolve_frame_overrides(box_style, tpl, ink):
    """Ajustes de los estilos de recuadro («Marco» y «Marco Nota») según box_style y la plantilla."""
    overrides = {}
    box_choice = tpl.get("box") or (box_style if box_style == "Pantalla de juego" else "")
    if box_choice == "Pantalla de juego":
        overrides[""] = {"borders": dict.fromkeys(("top", "right", "bottom", "left"), (1, "solid", "#00219b")),
                         "fill": "#000000", "color": "#ffffff"}
    elif box_choice == "Ventana clara":
        overrides[""] = {"borders": dict.fromkeys(("top", "right", "bottom", "left"), (1, "solid", "#5b7db8")),
                         "fill": "#eef3fb", "color": "#1d2b44"}
    elif box_choice == "Pergamino":
        overrides[""] = {"borders": dict.fromkeys(("top", "right", "bottom", "left"), (1, "solid", "#b9a77f")),
                         "fill": "#fbf6e9", "color": "#3a3226", "family": "serif"}
    elif box_choice == "Línea simple":
        overrides[""] = {"borders": dict.fromkeys(("top", "right", "bottom", "left"), (1, "solid", ink)),
                         "fill": "", "color": ""}
    note_choice = tpl.get("note", "")
    if note_choice == "Recuadro fino":
        overrides["nota"] = {"borders": dict.fromkeys(("top", "right", "bottom", "left"), (1, "solid", "#999999")),
                             "fill": "", "color": ""}
    elif note_choice == "Discretas":
        overrides["nota"] = {"borders": {}, "fill": "", "color": "#666666", "italic": True}
    return overrides


def pdf_reference(ref, layout):
    """Traslada la geometría, las franjas y el aspecto tipográfico del PDF al modelo de estilos de Word."""
    from lnc.motor.typeset.chrome import FOLIO_SCALE, HEADER_SCALE, folio_place
    from lnc.motor.typeset.reference import band_for, has_number

    ref = ref or {}
    g, spec = layout.geometry, layout.header
    top, bottom, left, right = g.margins
    book_opts = layout.book or {}
    tpl = clean_template(layout.template)
    style_name = layout.style if layout.style in _STYLES else "Clásico"
    style = _STYLES[style_name]
    title_name = book_opts.get("title_style", "Según el estilo")
    title_def = _TITLE_STYLES.get(title_name) or style
    em = g.fontsize
    col_w = g.width - left - right

    # Fuente del texto y de títulos
    body_family, custom_body = _resolve_body_font(layout.font, style["family"])
    head_family, custom_head = _resolve_heading_font(layout.heading_font)
    ref_p = ref.get("p", {})
    if "family" in ref_p:
        body_family = ref_p["family"]

    # Párrafo normal: estilo -> plantilla -> referencia -> opciones PDF
    leading = style["leading"]
    space_after = style["space_after"] * em
    align = style["align"]
    indent = (1.5 * em) if book_opts.get("indent_all") else 0.0
    if "align" in ref_p:
        align = ref_p["align"]
    if "leading" in ref_p:
        leading = ref_p["leading"]
    if "space_after" in ref_p:
        space_after = ref_p["space_after"]
    if "indent" in ref_p:
        indent = ref_p["indent"]
    if lh := LINE_HEIGHT.get(tpl.get("line_height", "")):
        leading = float(lh)
    if pg := PARAGRAPH_GAP.get(tpl.get("paragraph_gap", "")):
        space_after = float(pg.removesuffix("em")) * em if pg.endswith("em") else float(pg)
    if g.line_height:
        leading = g.line_height

    body = dict(ref_p, paper_width=g.width, paper_height=g.height, size=em, family=body_family,
                align=align, leading=leading, space_after=space_after, indent=indent,
                top=top / g.height, bottom=bottom / g.height, left=left / g.width, right=right / g.width)
    result = dict(ref, p=body)

    # Título de capítulo (h1) + número (.num) + nombre (.name) + adorno posterior
    has_ref_h1 = "h1" in ref
    has_ref_name = "name" in ref
    h1_spec = dict(title_def["h1"])
    num_spec = dict(title_def["num"])
    name_spec = dict(title_def["name"])
    after_ornament = dict(title_def["after"]) if "after" in title_def else None

    h1_size = h1_spec["size"] * em
    h1_before = (h1_spec["space_before_pct"] * col_w if "space_before_pct" in h1_spec
                 else h1_spec.get("space_before", 2.0) * h1_size)
    h1_after = h1_spec.get("space_after", 1.0) * h1_size
    h1_row = {
        "align": h1_spec["align"],
        "size": h1_size,
        "bold": h1_spec.get("bold", True),
        "space_before": h1_before,
        "space_after": h1_after,
    }
    if h1_spec.get("caps"):
        h1_row["caps"] = True
    if h1_spec.get("tracking"):
        h1_row["tracking"] = h1_spec["tracking"]
    if "borders" in h1_spec:
        h1_row["borders"] = dict(h1_spec["borders"])
        for k in ("pad_v", "pad_h"):
            if k in h1_spec:
                h1_row[k] = h1_spec[k]
    if "background" in h1_spec:
        h1_row["background"] = h1_spec["background"]
    if "inset_left" in h1_spec:
        h1_row["inset_left"] = h1_spec["inset_left"] * h1_size
    if head_family:
        h1_row["family"] = head_family
        h1_row["bold"] = False

    if has_ref_h1:
        # El modelo importado manda sobre el estilo base (como reference_css detrás de STYLES/TITLE_STYLES).
        h1_row = {**h1_row, **ref["h1"]}
        h1_row.pop("borders", None)
        h1_row.pop("pad_v", None)
        h1_row.pop("pad_h", None)
        if "background" not in ref["h1"]:
            h1_row.pop("background", None)
        after_ornament = None

    # Sobrescrituras de «Diseñar plantilla…» (van después de reference_css en template_css)
    ink = tpl.get("color") or "#888888"
    if tpl_align := ALIGN.get(tpl.get("align", "")):
        h1_row["align"] = tpl_align
    if tpl_size := SIZE.get(tpl.get("size", "")):
        h1_row["size"] = float(tpl_size.removesuffix("em")) * em
    if tpl.get("color"):
        h1_row["color"] = tpl["color"]
    band = tpl.get("band", "")
    if band == "Sin adorno":
        h1_row.pop("borders", None)
        h1_row.pop("background", None)
        h1_row.pop("inset_left", None)
    elif band == "Línea abajo":
        h1_row["borders"] = {"bottom": (1, "solid", ink)}
        h1_row["pad_v"] = 6
        h1_row.pop("background", None)
    elif band == "Doble línea":
        h1_row["borders"] = {"top": (1, "solid", ink), "bottom": (1, "solid", ink)}
        h1_row["pad_v"] = 6
        h1_row.pop("background", None)
    elif band == "Recuadro":
        h1_row["borders"] = dict.fromkeys(("top", "right", "bottom", "left"), (1, "solid", ink))
        h1_row["pad_v"], h1_row["pad_h"] = 7, 11
        h1_row.pop("background", None)
    elif band == "Cinta":
        h1_row.pop("borders", None)
        h1_row["background"] = _tint_hex(tpl.get("color", ""))
        h1_row["pad_v"], h1_row["pad_h"] = 8, 10
    elif band == "Barra lateral":
        h1_row["borders"] = {"left": (4, "solid", ink)}
        h1_row["pad_h"], h1_row["inset_left"] = 9, 0.75 * h1_row["size"]
        h1_row.pop("background", None)

    if tpl_num := _TEMPLATE_NUM.get(tpl.get("number", "")):
        num_spec = {**num_spec, **tpl_num}

    if tpl_orn := ORNAMENT.get(tpl.get("ornament", "")):
        if tpl_orn == "line":
            after_ornament = {"kind": "line", "color": ink}
        else:
            after_ornament = {"kind": "text", "text": tpl_orn, "color": ink, "scale": 0.7, "tracking": 0.2}

    result["h1"] = h1_row

    # Subtítulos (h2)
    h2_size = 1.15 * em
    h2_row = {"align": "left", "size": h2_size, "bold": not head_family,
              "space_before": 1.5 * h2_size, "space_after": 1.0 * h2_size}
    if head_family:
        h2_row["family"] = head_family
    if "h2" in ref:
        h2_row = {**h2_row, **ref["h2"]}
    result["h2"] = h2_row

    # Dos líneas de capítulo (.num + .name): activo salvo cuando el modelo importado trae h1 continuo sin name
    continuous = has_ref_h1 and not has_ref_name and "number" not in tpl
    if not continuous and not has_ref_name:
        base_h1 = h1_row["size"]
        num_row = {k: v for k, v in num_spec.items() if k != "size"}
        num_row["size"] = num_spec.get("size", 0.7) * base_h1
        name_row = {k: v for k, v in name_spec.items() if k not in ("size", "long_size")}
        name_row["size"] = name_spec.get("size", 1.0) * base_h1
        if "long_size" in name_spec:
            name_row["long_size"] = name_spec["long_size"] * base_h1
        if "bold" not in name_row:
            name_row["bold"] = h1_row.get("bold", True)
        if h1_row.get("color") and "color" not in name_row:
            name_row["color"] = h1_row["color"]
        if head_family:
            num_row.setdefault("family", head_family)
            name_row.setdefault("family", head_family)
            num_row["bold"] = False
            name_row["bold"] = False
        result["_num"] = num_row
        result["name"] = name_row

    if after_ornament:
        after_ornament = dict(after_ornament, align=h1_row.get("align", "center"), base_size=h1_row["size"])
        result["_after_ornament"] = after_ornament

    # Capitular de «Diseñar plantilla…» (si el modelo importado no trae la suya)
    if "cap" not in result and tpl.get("opening") in ("Capitular", "Capitular y versalitas"):
        cap_row = {"lines": 2, "size": round(em * 3.1, 1), "bold": True, "family": body_family}
        if tpl.get("color"):
            cap_row["color"] = tpl["color"]
        result["cap"] = cap_row

    # Franjas de cabecera, pie y número de página (color gris y letra del texto, como chrome.py)
    for n, prefix in ((1, ""), (2, "even_")):
        box = g.box(n)
        center = (box.x0 + box.x1) / 2
        size = FOLIO_SCALE * em
        if spec.enabled and not band_for(ref, "header", n):
            result[prefix + "header"] = dict(
                text=spec.odd_template if n == 1 else spec.even_template,
                x=center / g.width, anchor="center", italic=True, family=body_family, color=CHROME_COLOR,
                baseline=(box.y0 - 1.6 * em) / g.height, size=HEADER_SCALE * em,
                opening=not spec.suppress_on_chapter_start, rule=spec.rule,
                box_x0=box.x0 / g.width, box_x1=box.x1 / g.width,
            )
        if band_for(ref, "footer", n):
            continue
        if spec.footer_template:
            base = g.height - bottom / 2 + .5 * em
            if spec.folio_position == "bottom-center":
                base -= 1.15 * size
            outer = spec.folio_position == "bottom-outer"
            x = (box.x0 if n == 1 else box.x1) if outer else center
            anchor = ("left" if n == 1 else "right") if outer else "center"
            result[prefix + "footer"] = dict(
                text=spec.footer_template, size=size, x=x / g.width, anchor=anchor,
                family=body_family, color=CHROME_COLOR, baseline=base / g.height,
            )
        if spec.folio_position != "none" and not has_number(ref, n) and "top" not in ref_p:
            x, base, anchor = folio_place(spec, box, em, g.height, n)
            key = "header3" if spec.folio_position == "top-outer" else "folio"
            result[prefix + key] = dict(
                text="{page}", size=size, x=x / g.width, anchor=anchor,
                family=body_family, color=CHROME_COLOR, baseline=base / g.height,
                **({"opening": False} if spec.folio_position == "top-outer" and spec.suppress_on_chapter_start else {}),
            )

    # Metadatos internos de diseño para docx_parts y docx_writer (no son roles de referencia)
    raw_sep = book_opts.get("separator", "")
    result["_design"] = {
        "style": style_name,
        "body_family": body_family,
        "heading_family": head_family,
        "em": em,
        "frames": _resolve_frame_overrides(layout.box_style, tpl, ink),
        "separator": separator_choice(raw_sep) if raw_sep else "",
        "separator_default": SEPARATORS.get(style_name, "* * *"),
        "separator_icon": book_opts.get("separator_icon", ""),
        "separator_color": separator_color_value(layout.separator_color),
        "brk_size": style.get("brk", {}).get("size", 1.0) * em,
        "brk_tracking": style.get("brk", {}).get("tracking", 0.0),
        "chapter_start": layout.chapter_start,
        "footnote_mode": layout.footnote_mode,
        "note_style": book_opts.get("note_style", "1"),
        "hyphenate": (not layout.whole_words) and not (ref_p.get("paper_width") and not layout.hyphenate),
        "gray": bool(book_opts.get("gray")),
        "trim": bool(book_opts.get("trim")),
        "contents": bool(book_opts.get("contents")),
        "toc_style": book_opts.get("toc_style", "Clásico"),
        "toc_title": str(book_opts.get("toc_title") or "").strip() or "Contenido",
        "toc_subtitles": bool(book_opts.get("toc_subtitles", True)),
        "toc_heading_align": book_opts.get("toc_heading_align", "Según el diseño"),
        "toc_sub_layout": book_opts.get("toc_sub_layout", "Según el diseño"),
        "toc_sub_style": book_opts.get("toc_sub_style", "Según el diseño"),
        "synopsis": bool(book_opts.get("synopsis")),
        "credits": bool(book_opts.get("credits")),
        "title_image": str(book_opts.get("title_image") or ""),
        "logo": str(book_opts.get("logo") or ""),
        "custom_fonts": [p for p in (custom_body, custom_head) if p is not None],
        "has_running_header": bool(spec.enabled),
        "has_ref_header": bool(band_for(ref, "header", 1) or band_for(ref, "header", 2)),
    }
    return result


def _drop(row, family):
    """Lo que baja en Word la línea base de una fila respecto a donde la pone el maquetador."""
    size = row.get("size", 11)
    return line_metrics(row.get("family") or family)[0] * size - ((row.get("leading", 1.2) - 1) * size / 2 + .8 * size)


def page_of(ref):
    """((ancho, alto), {borde: margen}, si alterna los márgenes) en vigésimas de punto."""
    body = ref.get("p", {})
    if not {"paper_width", "paper_height", "left", "right", "top", "bottom"} <= body.keys():
        return A4, dict.fromkeys(("top", "right", "bottom", "left"), MARGIN), False
    width, height, size = body["paper_width"], body["paper_height"], body.get("size", 11)
    rise = line_metrics(body.get("family", ""))[0] * size
    top = body["top"] * height - rise + .8 * size
    # las líneas que caben en una página del modelo, ni una más
    bottom = (body["top"] + body["bottom"]) * height - top - (body.get("leading", 1.2) - 1) * size
    edges = {"top": top, "right": body["right"] * width, "bottom": bottom, "left": body["left"] * width}
    return (round(width * 20), round(height * 20)), {side: max(0, round(v * 20)) for side, v in edges.items()}, "even_left" in body


def spaced(ref):
    """La plantilla con las separaciones que necesita Word para que cada línea caiga donde en el modelo."""
    body = ref.get("p")
    if not body:
        return ref
    family = body.get("family", "")
    drop = {role: _drop(ref[role], family) for role in ("p", "h1", "name", "h2", "break") if role in ref}
    # name: va dentro del título, tras un salto de línea
    last, out = drop.get("name", drop.get("h1", 0)), dict(ref)
    rule = "ornament" in ref and not ref["ornament"].get("above")  # queda entre el título y el texto
    if rule:
        out["ornament"] = ref["ornament"] | {"space_after": max(0, ref["ornament"].get("space_after", 0) - drop["p"])}
    for role in ("h1", "h2", "break"):
        if role in ref:
            row = out[role] = dict(ref[role])
            before = drop["p"] - drop[role] if role != "h1" else line_metrics(family)[0] * body.get("size", 11) - .8 * body.get("size", 11) - drop[role]
            after = last - (0 if rule else drop["p"]) if role == "h1" else drop[role] - drop["p"]
            for key, shift in (("space_before", before), ("space_after", after)):
                if key in row:
                    row[key] = max(0, row[key] + shift)
    return out
