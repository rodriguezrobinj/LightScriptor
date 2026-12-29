"""Franjas importadas, dibujadas cuando ya se conoce el total de páginas."""
import base64
import html
from itertools import groupby
import re

import pymupdf

from lnc.motor.design.reference import SIDES, THICK, declarations
from lnc.motor.convert.fonts import find_system_font, font_data, screen_epub_fonts
from lnc.motor.convert.structure import chapter_number
from .composer import _locked


def band_for(ref, side, folio, opening=False):
    """La franja que toca en la página, o None. opening: la página empieza un capítulo."""
    row = ref.get("even_" + side, ref.get(side)) if folio % 2 == 0 else ref.get(side)
    return None if opening and row and row.get("opening") is False else row


def chapter_mark(title, count):
    """(número, etiqueta) de un capítulo para «Capítulo {chapter_number}»: el que dice su título o, si no lleva, su orden.
    Un prólogo o un epílogo no son «Capítulo 1»: salen con su etiqueta."""
    known = chapter_number(title)
    if known and known[0] != "chapter":
        return count, re.split(r"\s*[:.\-\u2013\u2014]\s", title)[0]
    return f"{known[1]:g}" if known and known[1] is not None else count, ""


def has_number(ref, folio):
    return any(re.search(r"\{(?:page|spread_left|spread_right)\}", (band_for(ref, side, folio) or {}).get("text", "")) for side in SIDES)


def _face(family, bold, italic):
    """(letra, si es la del modelo). Sin ella, una como la del texto: así la franja no se mueve de sitio."""
    faces = find_system_font(family) if family else []
    weight, style = ("700" if bold else "400"), ("italic" if italic else "normal")
    for _, _, path, index in sorted(faces, key=lambda f: (f[1] != style, f[0] != weight)):
        try:
            _, denied, whole = screen_epub_fonts({"margin.ttf": (path, index)}, "")
            if denied or whole:
                continue
            data = font_data(path, index)
            if not _locked(data):
                return pymupdf.Font(fontbuffer=data), True
        except (OSError, ValueError, RuntimeError):
            continue
    return pymupdf.Font("ti" + ("bi" if bold and italic else "bo" if bold else "it" if italic else "ro")), False


def unusable_fonts(ref):
    """Las letras del modelo que salen con otra: no están en el equipo o no permiten ir dentro de un PDF."""
    rows = [look for row in ref.values() for look in (row, *row.get("runs", ()))]
    looks = {(row["family"], row.get("bold"), row.get("italic")) for row in rows if row.get("family")}
    return sorted({f"{row['wanted']} (sale {row['family']})" for row in rows if "wanted" in row and "family" in row}
                  | {look[0] for look in looks if not _face(*look)[1]}, key=str.casefold)


def _pieces(row, text):
    """[(texto, aspecto)] de una franja: uno o, si el modelo cambia de letra o color dentro de la línea, varios."""
    if "runs" not in row:
        return [(text, row)]
    out, at = [], 0
    for run in row["runs"]:
        out.append((text[at:at + run["n"]], {"size": row.get("size", 9), **run}))
        at += run["n"]
    return out


def _rewrite(pieces, pattern, change):
    """re.sub sobre una franja partida: lo que se pone toma el aspecto de donde empezaba lo que se quita."""
    whole = "".join(text for text, _ in pieces)
    owner = [n for n, (text, _) in enumerate(pieces) for _ in text]
    parts, done = [""] * len(pieces), 0

    def keep(a, b):
        for at in range(a, b):
            parts[owner[at]] += whole[at]
    for m in re.finditer(pattern, whole):
        keep(done, m.start())
        if m.end() > m.start():
            parts[owner[m.start()]] += change(m)
        done = m.end()
    keep(done, len(whole))
    return [(text, look) for text, (_, look) in zip(parts, pieces) if text]


def _filled(pieces, words, number, spread):
    """La franja con sus campos rellenos para esta página."""
    whole = "".join(text for text, _ in pieces)
    if "{spread_left}" in whole and (not spread or spread >= words["pages"]):
        pieces = _rewrite(pieces, r"\{spread_left\}\s*[-\u2013\u2014]\s*\{spread_right\}", lambda m: f"{number:03}")
    if words.get("chapter_number") is None and "{chapter_number}" in whole:
        # el índice, antes del primer capítulo: «Capítulo 3 | 6» queda en «6»
        pieces = _rewrite(pieces, r"(?i)(?:\b(?:cap[ií]tulo|chapter)\s+)?\{chapter_number\}", lambda m: "")
        pieces = _rewrite(pieces, r"^[ |·•:\u2013\u2014-]+|[ |·•:\u2013\u2014-]+$", lambda m: "")
    if words.get("chapter_label"):
        pieces = _rewrite(pieces, r"(?i)\b(?:cap[ií]tulo|chapter)\s+\{chapter_number\}", lambda m: words["chapter_label"])
    return _rewrite(pieces, r"\{(\w+)\}", lambda m: str(words.get(m[1], m[0])))


def _positioned(page, row, pieces, side, cache):
    if "baseline" not in row or "x" not in row or (row.get("image") and not row.get("artwork")):
        return False
    spare = cache.setdefault("spare", (pymupdf.Font("tiro"), False, "MarginSpare"))
    runs = []  # (texto, letra, si es la del modelo, su nombre en el PDF, aspecto)
    for text, look in pieces:
        key = (look.get("family", ""), look.get("bold"), look.get("italic"))
        if key not in cache:
            cache[key] = (*_face(*key), f"Margin{len(cache)}")
        font = cache[key][0]
        # una letra de adorno sin «ō»: ese carácter sale con otra, y el resto con la suya
        for known, run in groupby(text, lambda c: bool(font.has_glyph(ord(c)))):
            run = "".join(run)
            if not known and not all(spare[0].has_glyph(ord(c)) for c in run):
                return False
            runs.append((run, *(cache[key] if known else spare), look))
    x = row["x"] * page.rect.width
    y = row["baseline"] * page.rect.height
    size = row.get("size", 9)
    spaced, slant = row.get("tracking", 0), row.get("slant", 0)
    width = sum(font.text_length(run, fontsize=look.get("size", size)) + spaced * look.get("size", size) * len(run)
                for run, font, _, _, look in runs)
    if side == "folio":
        line = row.get("rule", 0) * page.rect.width
        if line:
            top = y - size * 1.1
            page.draw_line((x - line / 2, top), (x + line / 2, top), color=(.6, .6, .6), width=.9)
    # sin punto fijo (plantillas de antes), el número va centrado y lo demás empieza en x
    anchor = row.get("anchor") or ("center" if side == "folio" else "left")
    sheet = page.rect.width
    available = {"left": .98 * sheet - x, "right": x - .02 * sheet, "center": 2 * min(x, sheet - x) - .04 * sheet}[anchor]
    if available <= 0:
        return False
    shrink = min(1, available / max(width, 1))
    x -= {"left": 0, "center": width / 2, "right": width}[anchor] * shrink
    for run, font, own, label, look in runs:
        size = look.get("size", row.get("size", 9)) * shrink
        color = tuple(c / 255 for c in bytes.fromhex(look.get("color", "#000000")[1:]))
        page.insert_font(fontname=label, fontbuffer=font.buffer)
        start = x
        for part in run if spaced else (run,):
            page.insert_text((x, y), part, fontname=label, fontsize=size, color=color, fill=color,
                             render_mode=2 if row.get("thick") and own else 0, border_width=THICK,
                             morph=(pymupdf.Point(x, y), pymupdf.Matrix(1, 0, slant, 1, 0, 0)) if slant else None)
            x += font.text_length(part, fontsize=size) + spaced * size
        if look.get("underline"):
            page.draw_line((start, y + size * .13), (x, y + size * .13), color=color, width=size * .06)
    return True


def draw_bands(page, ref, box, words, cache, opening=False):
    number = page.number + 1
    spread = number // 2 * 2
    words.update(spread_left=f"{spread:03}", spread_right=f"{spread+1:03}")
    if sheet := opening and ref.get("opening_page") or band_for(ref, "page", number, opening):
        if sheet["image"] not in cache:
            cache[sheet["image"]] = [1, base64.b64decode(sheet["image"]), 0]
        kept = cache[sheet["image"]]
        kept[2] = page.insert_image(page.rect, stream=kept[1], xref=kept[2], keep_proportion=False, overlay=False)
    for side in SIDES:
        row = band_for(ref, side, page.number + 1, opening)
        if not row:
            continue
        side = side.rstrip("23")
        top, bottom = (0, box.y0) if side == "header" else (box.y1, page.rect.height)
        height = (bottom - top) * .7
        center = (top + bottom) / 2
        left, right = box.x0, box.x1
        if height < 2:
            continue
        if data := row.get("image"):
            if data not in cache:
                image = base64.b64decode(data)
                pix = pymupdf.Pixmap(image)
                cache[data] = [pix.width / pix.height, image, 0]
            ratio, image, xref = cache[data]
            if row.get("artwork"):
                h = page.rect.height * row.get("depth", .13)
                start = 0 if side == "header" else page.rect.height - h
                rect = pymupdf.Rect(0, start, page.rect.width, start + h)
                cache[data][2] = page.insert_image(rect, stream=image, xref=xref, keep_proportion=False, overlay=False)
                data = None
        if data:
            width = min(height * ratio, box.width * (.35 if row.get("text") else 1))
            x = (left + right - width) / 2
            if row.get("text"):
                if row.get("image_align") == "right":
                    x = right - width
                    right -= width + 4
                else:
                    x = left
                    left += width + 4
            rect = pymupdf.Rect(x, center - height / 2, x + width, center + height / 2)
            cache[data][2] = page.insert_image(rect, stream=image, xref=xref)
        if row.get("text"):
            pieces = _filled(_pieces(row, row["text"]), words, number, spread)
            if row.get("caps"):
                pieces = [(text.upper(), look) for text, look in pieces]
            if _positioned(page, row, pieces, side, cache):
                continue
            text = "".join(text for text, _ in pieces)
            size = min(row.get("size", 9), height / 1.3)
            css = " ".join(declarations({"align": "center", **row}))
            if "baseline" in row and "x" in row:
                center = row["baseline"] * page.rect.height - size * .36
                left, right = row["x"] * page.rect.width, page.rect.width
                height = size * 1.5
                css += " text-align:left;"
            elif side == "folio":
                left, right = box.x1 - size * 3, page.rect.width - size
            rect = pymupdf.Rect(left, center - size * .65, right, center + height / 2)
            page.insert_htmlbox(rect, "<div>" + html.escape(text) + "</div>",
                                css=f"* {{ margin:0; font-size:{size}pt; {css} line-height:1.15; }}")
