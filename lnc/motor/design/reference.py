"""Estilos medidos en puntos y franjas de página portátiles. Nunca se acepta CSS del documento."""
import base64
import io
import re

from PIL import Image

from .cssrules import luminance

TOC = ("toc",)  # las líneas del índice
ROLES = ("p", "h1", "name", "h2")  # name: el nombre del capítulo, cuando va en otra línea que su número (h1)
MARKS = ("break", "cap", "ornament")  # separador de escena, inicial del capítulo y dibujo junto a su título
SHEETS = ("page", "even_page", "opening_page")  # el fondo de la hoja
LOOK = ("bold", "italic", "underline", "color", "family")
SIDES = ("header", "footer", "folio", "header2", "footer2", "header3", "footer3")
BANDS = SIDES + tuple("even_" + side for side in SIDES)
LIMITS = {"size": (4, 120), "leading": (0.8, 4), "indent": (0, 100),
          "space_after": (0, 200), "space_before": (0, 900), "first_indent": (0, 100), "inset_left": (0, 300), "inset_right": (0, 300),
          "height": (.3, 400), "tracking": (-.1, .6), "slant": (.05, .6),
          "gap": (0, 60), "fall": (0, 400), "lift": (0, 40)}
THICK = .028  # grosor del trazo con el que Word engorda una letra sin negrita, en parte de su tamaño
PICTURE = 300000  # letras de una imagen en base64
SHEET = (1000, 1414), 700000  # puntos y letras de un fondo de página
ALONE = 100  # puntos: un título a media página no baja tanto en la pantalla de un lector


def band_picture(data, box=(1200, 390), limit=PICTURE):
    """Una imagen de cabecera o pie en PNG reducido y en base64; "" si no se puede leer o no cabe."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            if im.width * im.height > 16000000:
                return ""
            im.thumbnail(box)
            for colors in (128, 32):  # un degradado grande no cabe con 128
                out = io.BytesIO()
                im.convert("RGBA").quantize(colors).save(out, "PNG")
                encoded = base64.b64encode(out.getvalue()).decode("ascii")
                if len(encoded) <= limit:
                    return encoded
    except (OSError, ValueError, Image.DecompressionBombError):
        pass
    return ""


def stage(progress, start, end):
    """progress para una fase que ocupa de start a end (por ciento) de la barra; None si nadie mira."""
    return progress and (lambda done, total: progress(start + (end - start) * min(done, total) // max(total, 1), 100))


def _valid_png(value, box=(1200, 400), limit=PICTURE):
    if not isinstance(value, str) or len(value) > limit:
        return False
    try:
        with Image.open(io.BytesIO(base64.b64decode(value, validate=True)), formats=["PNG"]) as im:
            if im.width > box[0] or im.height > box[1]:
                return False
            im.verify()
        return True
    except (ValueError, OSError, SyntaxError, Image.DecompressionBombError):
        return False


def _look(row):
    """Letra y color de una fila, solo lo que vale."""
    props = {key: row[key] for key in ("bold", "italic", "underline") if type(row.get(key)) is bool}
    # wanted: la letra del modelo, cuando family es la que la sustituye
    for key, pattern in (("family", r"[\w .-]{1,80}"), ("wanted", r"[\w .-]{1,80}"), ("color", r"#[a-fA-F0-9]{6}"),
                         ("background", r"#[a-fA-F0-9]{6}")):
        if isinstance(row.get(key), str) and re.fullmatch(pattern, row[key]):
            props[key] = row[key]
    return props


def _runs(value, text):
    """Los trozos de otro aspecto de una franja: tienen que sumar su texto."""
    if not isinstance(value, list) or not 1 < len(value) <= 8:
        return []
    out = []
    for run in value:
        if not isinstance(run, dict) or type(run.get("n")) is not int or run["n"] < 1:
            return []
        size = run.get("size")
        out.append({"n": run["n"], **_look(run), **({"size": round(size, 1)} if type(size) in (int, float) and 4 <= size <= 120 else {})})
    return out if sum(run["n"] for run in out) == len(text) else []


def clean_reference(raw):
    if not isinstance(raw, dict):
        return {}
    out = {}
    for role in SHEETS:
        row = raw.get(role)
        if isinstance(row, dict) and _valid_png(row.get("image"), *SHEET):
            out[role] = {"image": row["image"], **({"opening": False} if row.get("opening") is False else {})}
    for role in ROLES + TOC + MARKS + BANDS:
        row = raw.get(role)
        if not isinstance(row, dict):
            continue
        props = {}
        for key, (low, high) in LIMITS.items():
            v = row.get(key)
            if type(v) in (int, float) and low <= v <= high:
                props[key] = round(v, 3)
        # thick: negrita trazada, de una letra que no la tiene; caps: en mayúsculas; colon: «Capítulo 1:» con sus dos puntos;
        # alone: el título, solo en su página; above: el adorno, encima del título
        for key in ("thick", "caps", "colon", "alone", "above"):
            if type(row.get(key)) is bool:
                props[key] = row[key]
        if row.get("align") in ("left", "center", "right", "justify"):
            props["align"] = row["align"]
        props |= _look(row)
        if role == "cap":
            if type(row.get("lines")) is not int or not 1 <= row["lines"] <= 9 or "size" not in props:
                continue
            props["lines"] = row["lines"]
        if role in ("break", "ornament"):
            text = " ".join(row["text"].split())[:60] if isinstance(row.get("text"), str) else ""
            if _valid_png(row.get("image")):
                props["image"] = row["image"]
            elif text and role == "break":
                props["text"] = text
            else:
                continue
        if role in BANDS:
            for key in ("x", "baseline", "rule"):
                v = row.get(key)
                if type(v) in (int, float) and 0 <= v <= 1:
                    props[key] = round(v, 5)
            if isinstance(row.get("text"), str):
                text = " ".join(row["text"].split())[:180]
                if text:
                    props["text"] = text
                if runs := _runs(row.get("runs"), text):
                    props["runs"] = runs
            if _valid_png(row.get("image")):
                props["image"] = row["image"]
                if row.get("artwork") is True:
                    props["artwork"] = True
                    depth = row.get("depth")
                    if type(depth) in (int, float) and .02 <= depth <= .3:
                        props["depth"] = round(depth, 5)
                props["image_align"] = "right" if row.get("image_align") == "right" else "left"
            if not ("text" in props or "image" in props):
                continue
            if row.get("anchor") in ("left", "center", "right"):
                props["anchor"] = row["anchor"]
            if row.get("opening") is False:
                props["opening"] = False
        if role == "p":
            for key in ("paper_width", "paper_height"):
                v = row.get(key)
                if type(v) in (int, float) and 150 <= v <= 1800:
                    props[key] = round(v, 2)
            for key in ("left", "right", "even_left", "top", "bottom"):
                v = row.get(key)
                if type(v) in (int, float) and .01 <= v <= .35:
                    props[key] = round(v, 5)
            if type(row.get("kern")) is bool:  # junta las parejas de letras (AV, To)
                props["kern"] = row["kern"]
            if type(row.get("shrink")) in (int, float) and 0 < row["shrink"] <= .4:  # parte que Word encoge sus espacios
                props["shrink"] = round(row["shrink"], 3)
        if props:
            out[role] = props
    return out


def on_paper(row):
    """La fila sin un color que no se lee: el blanco de un título sobre una lámina. El negro tampoco se escribe: taparía
    el texto en el modo oscuro de un lector."""
    color = row.get("color")
    if color and "background" not in row and (luminance(color) > .8 or max(bytes.fromhex(color[1:])) < 48):
        row = {key: value for key, value in row.items() if key != "color"}
    return row


def declarations(row):
    result = []
    if "family" in row:
        result.append('font-family: "' + row["family"] + '", serif;')
    for key, prop in (("align", "text-align"), ("color", "color"), ("leading", "line-height")):
        if key in row:
            result.append(f"{prop}: {row[key]};")
    for key, prop, yes, no in (("bold", "font-weight", "bold", "normal"),
                               ("italic", "font-style", "italic", "normal"),
                               ("underline", "text-decoration", "underline", "none")):
        if key in row:
            result.append(f"{prop}: {yes if row[key] else no};")
    return result


def contents_look(ref):
    """La letra de las líneas de «Contenido» de un PDF con ese modelo: la de su índice o, si no se midió, la tinta del texto."""
    from lnc.motor.convert.fonts import find_system_font
    row = on_paper(ref.get("toc", {}))
    ink = row.get("color") or on_paper(ref.get("p", {})).get("color", "#000000")
    thick = f" -webkit-text-stroke-width: {THICK}em; -webkit-text-stroke-color: {ink};" if (
        row.get("thick") and find_system_font(row.get("family", ""))) else ""
    return " ".join(declarations({**row, "color": ink})) + thick


def reference_css(ref):
    base = ref.get("p", {}).get("size", 12)
    # el nombre va dentro del título: sus medidas son relativas a él
    title = ref.get("h1", {}).get("size", base * 1.5)
    css = ""
    for role in ROLES:
        if role not in ref:
            continue
        row = on_paper(ref[role])
        rules = declarations(row)
        if role in ("h1", "name"):
            rules += ["margin: 0 0 0.5em;" if role == "h1" else "margin: 0;", "border: 0;", "padding: 0;",
                      f"background: {row.get('background', 'transparent')};", "font-variant: normal;"]
        if role != "p" or "tracking" in row:  # menos de eso es redondeo del programa, no estilo
            spaced = row.get("tracking", 0)
            rules.append(f"letter-spacing: {f'{spaced:.3g}em' if spaced > .02 else 'normal'};")
        if role != "p":
            rules.append(f"text-transform: {'uppercase' if row.get('caps') else 'none'};")
        size = row.get("size", base)
        if "size" in row and role != "p":
            rules.append(f"font-size: {size / (title if role == 'name' else base):.4g}em;")
        for key, prop in (("indent", "text-indent"), ("space_after", "margin-bottom"), ("space_before", "margin-top"),
                          ("inset_left", "margin-left"), ("inset_right", "margin-right")):
            if key in row:
                rules.append(f"{prop}: {min(row[key], ALONE if key == 'space_before' else row[key]) / size:.4g}em;")
        if role == "name":
            number = ref.get("h1", {})
            css += (f"h1 .num {{ display: block; margin: 0; font-size: 1em; color: inherit; "
                    f"font-weight: {'bold' if number.get('bold') else 'normal'}; "
                    f"font-style: {'italic' if number.get('italic') else 'normal'}; "
                    f"letter-spacing: normal; font-variant: normal; text-transform: {'uppercase' if number.get('caps') else 'none'}; }}\n")
            css += "h1 .name, h1 .name.long { display: block; " + " ".join(rules) + " }\n"
        else:
            css += role + " { " + " ".join(rules) + " }\n"
    if "first_indent" in ref.get("p", {}):
        css += (", ".join(f"{before} + p" for before in ("h1", "h2", "p.brk", "hr.brk", "div.brk-gap", "div.brk-img", "div.adorno"))
                + f" {{ text-indent: {ref['p']['first_indent'] / base:.4g}em; }}\n")
    return css + _marks_css(ref, base)


def _marks_css(ref, base):
    css = ""
    if row := on_paper(ref.get("break", {})):
        size = row.get("size", base)
        gaps = [row.get(key, base) for key in ("space_before", "space_after")]
        if "image" in row:
            css += (f"div.brk-img {{ text-align: {row.get('align', 'center')}; line-height: 0; margin: {gaps[0] / base:.4g}em 0 "
                    f"{gaps[1] / base:.4g}em; }}\ndiv.brk-img img {{ height: {row.get('height', size) / base:.4g}em; vertical-align: top; }}\n")
        else:
            css += (f"p.brk {{ {' '.join(declarations(row))} font-size: {size / base:.4g}em; letter-spacing: normal; "
                    f"margin: {gaps[0] / size:.4g}em 0 {gaps[1] / size:.4g}em; }}\n")
    if row := ref.get("ornament"):
        gaps = [min(row.get(key, 0), ALONE) / base for key in ("space_before", "space_after")]
        css += (f"div.adorno {{ text-align: {row.get('align', 'center')}; line-height: 0; text-indent: 0; margin: {gaps[0]:.4g}em 0 "
                f"{gaps[1]:.4g}em; }}\ndiv.adorno img {{ height: {row.get('height', base) / base:.4g}em; max-width: 100%; vertical-align: top; }}\n")
    if row := on_paper(ref.get("cap", {})):
        # sin alto propio: la inicial alta no separa la primera línea de la segunda
        fall = ("float: left; line-height: 0.8; margin: 0.04em 0.06em 0 0;" if row["lines"] > 1 else "line-height: 0;")
        css += f"h1 + p::first-letter, div.adorno + p::first-letter {{ {' '.join(declarations(row))} font-size: {row['size'] / base:.4g}em; {fall} }}\n"
    return css
