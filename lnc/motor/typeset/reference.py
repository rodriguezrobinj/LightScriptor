"""Franjas importadas, dibujadas cuando ya se conoce el total de páginas."""
import base64
import html
import re

import pymupdf

from lnc.motor.design.reference import declarations
from lnc.motor.convert.fonts import find_system_font, font_data, screen_epub_fonts
from .composer import _locked


def band_for(ref, side, folio):
    return ref.get("even_" + side, ref.get(side)) if folio % 2 == 0 else ref.get(side)


def has_number(ref, folio):
    return any(re.search(r"\{(?:page|spread_left|spread_right)\}", (band_for(ref, side, folio) or {}).get("text", "")) for side in ("header", "footer", "folio", "header2", "footer2"))


def _face(family, bold, italic):
    faces = find_system_font(family)
    weight, style = ("700" if bold else "400"), ("italic" if italic else "normal")
    for _, _, path, index in sorted(faces, key=lambda f: (f[1] != style, f[0] != weight)):
        try:
            _, denied, whole = screen_epub_fonts({"margin.ttf": (path, index)}, "")
            if denied or whole:
                continue
            data = font_data(path, index)
            if not _locked(data):
                return pymupdf.Font(fontbuffer=data)
        except (OSError, ValueError, RuntimeError):
            continue


def _positioned(page, row, text, side, size, cache):
    if "baseline" not in row or "x" not in row or (row.get("image") and not row.get("artwork")):
        return False
    if side == "header" and row["baseline"] > .15 or side != "header" and row["baseline"] < .85:
        return False
    key = (row.get("family", ""), row.get("bold"), row.get("italic"))
    if key not in cache:
        cache[key] = (_face(*key), f"Margin{len(cache)}")
    font, name = cache[key]
    if not font or not all(font.has_glyph(ord(c)) for c in text):
        return False
    x = row["x"] * page.rect.width
    y = row["baseline"] * page.rect.height
    width = font.text_length(text, fontsize=size)
    if side == "folio":
        line = row.get("rule", 0) * page.rect.width
        if line:
            top = y - size * 1.1
            page.draw_line((x - line / 2, top), (x + line / 2, top), color=(.6, .6, .6), width=.9)
        x -= width / 2
    available = page.rect.width * .98 - x
    if available <= 0:
        return False
    size *= min(1, available / max(width, 1))
    color = tuple(c / 255 for c in bytes.fromhex(row.get("color", "#000000")[1:]))
    page.insert_font(fontname=name, fontbuffer=font.buffer)
    page.insert_text((x, y), text, fontname=name, fontsize=size, color=color)
    if row.get("underline"):
        y += size * .13
        page.draw_line((x, y), (x + min(width, available), y), color=color, width=size * .06)
    return True


def draw_bands(page, ref, box, words, cache):
    number = page.number + 1
    spread = number // 2 * 2
    words.update(spread_left=f"{spread:03}", spread_right=f"{spread+1:03}")
    for side in ("header", "footer", "folio", "header2", "footer2"):
        row = band_for(ref, side, page.number + 1)
        if not row:
            continue
        side = side.rstrip("2")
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
                h = page.rect.height * .13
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
        if text := row.get("text"):
            if "{spread_left}" in text and (not spread or spread >= words["pages"]):
                text = re.sub(r"\{spread_left\}\s*[-\u2013\u2014]\s*\{spread_right\}", f"{number:03}", text)
            text = re.sub(r"\{(\w+)\}", lambda m: str(words.get(m[1], m[0])), text)
            size = min(row.get("size", 9), height / 1.3)
            if _positioned(page, row, text, side, size, cache):
                continue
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
