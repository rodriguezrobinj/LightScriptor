"""Estilos medidos en puntos y franjas de página portátiles. Nunca se acepta CSS del documento."""
import base64
import io
import re

from PIL import Image

ROLES = ("p", "h1", "h2")
BANDS = ("header", "footer", "even_header", "even_footer", "folio", "even_folio", "header2", "footer2", "even_header2", "even_footer2")
LIMITS = {"size": (4, 120), "leading": (0.8, 4), "indent": (0, 100),
          "space_after": (0, 200), "space_before": (0, 200)}


def _valid_png(value):
    if not isinstance(value, str) or len(value) > 300000:
        return False
    try:
        with Image.open(io.BytesIO(base64.b64decode(value, validate=True)), formats=["PNG"]) as im:
            if im.width > 1200 or im.height > 400:
                return False
            im.verify()
        return True
    except (ValueError, OSError, SyntaxError, Image.DecompressionBombError):
        return False


def clean_reference(raw):
    if not isinstance(raw, dict):
        return {}
    out = {}
    for role in ROLES + BANDS:
        row = raw.get(role)
        if not isinstance(row, dict):
            continue
        props = {}
        for key, (low, high) in LIMITS.items():
            v = row.get(key)
            if type(v) in (int, float) and low <= v <= high:
                props[key] = round(v, 3)
        for key in ("bold", "italic", "underline"):
            if type(row.get(key)) is bool:
                props[key] = row[key]
        if row.get("align") in ("left", "center", "right", "justify"):
            props["align"] = row["align"]
        for key, pattern in (("family", r"[\w .-]{1,80}"), ("color", r"#[a-fA-F0-9]{6}")):
            if isinstance(row.get(key), str) and re.fullmatch(pattern, row[key]):
                props[key] = row[key]
        if role in BANDS:
            for key in ("x", "baseline", "rule"):
                v = row.get(key)
                if type(v) in (int, float) and 0 <= v <= 1:
                    props[key] = round(v, 5)
            if isinstance(row.get("text"), str):
                text = " ".join(row["text"].split())[:180]
                if text:
                    props["text"] = text
            if _valid_png(row.get("image")):
                props["image"] = row["image"]
                if row.get("artwork") is True:
                    props["artwork"] = True
                props["image_align"] = "right" if row.get("image_align") == "right" else "left"
            if not ("text" in props or "image" in props):
                continue
        if role == "p":
            for key in ("paper_width", "paper_height"):
                v = row.get(key)
                if type(v) in (int, float) and 150 <= v <= 1800:
                    props[key] = round(v, 2)
            for key in ("left", "right", "even_left"):
                v = row.get(key)
                if type(v) in (int, float) and .025 <= v <= .30:
                    props[key] = round(v, 5)
        if props:
            out[role] = props
    return out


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


def reference_css(ref):
    base = ref.get("p", {}).get("size", 12)
    css = ""
    for role in ROLES:
        if role not in ref:
            continue
        row = ref[role]
        rules = declarations(row)
        if role == "h1":
            rules += ["margin: 0 0 0.5em;", "border: 0;", "padding: 0;", "background: transparent;",
                      "letter-spacing: normal;", "font-variant: normal;", "text-transform: none;"]
        size = row.get("size", base)
        if "size" in row and role != "p":
            rules.append(f"font-size: {size / base:.3g}em;")
        for key, prop in (("indent", "text-indent"), ("space_after", "margin-bottom"), ("space_before", "margin-top")):
            if key in row:
                rules.append(f"{prop}: {row[key] / size:.3g}em;")
        css += role + " { " + " ".join(rules) + " }\n"
    return css
