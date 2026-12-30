"""Coloca las cabeceras y los pies de un Word en la hoja: sus textos, con su sitio exacto, y sus dibujos en una imagen.

Un párrafo corre desde la distancia de la cabecera al borde, con sus tabuladores; una tabla reparte sus celdas; las
formas y los cuadros de texto van donde dice su ancla. Lo que no es texto se dibuja en una página de pymupdf."""
import re

import pymupdf

from lnc.motor.convert.docx_styles import A, HEX6, R, THEME_ALIAS, V, W, _parse_borders_box, _parse_shd, _tint_shade, _wattr
from lnc.motor.convert.fonts import find_system_font

from .reference import band_picture
from .word_marks import lacks_bold

MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
WPS = "{http://schemas.microsoft.com/office/word/2010/wordprocessingShape}"
WPG = "{http://schemas.microsoft.com/office/word/2010/wordprocessingGroup}"
PIC = "{http://schemas.openxmlformats.org/drawingml/2006/picture}"
W10 = "{urn:schemas-microsoft-com:office:word}"
EMU = 12700
STRIP = .3        # parte de la hoja que puede ocupar una franja: algo más alto es un fondo o una marca de agua
PICTURE = 16_000_000
FIELDS = {"PAGE": "{page}", "NUMPAGES": "{pages}", "SECTIONPAGES": "{pages}", "TITLE": "{title}", "AUTHOR": "{author}",
          "SUBJECT": "{series}", "STYLEREF": "{chapter}"}
UNITS = {"pt": 1, "in": 72, "cm": 72 / 2.54, "mm": 72 / 25.4, "px": .75, "": 1}
NAMED = {"black": "000000", "white": "ffffff", "red": "ff0000", "green": "008000", "blue": "0000ff", "yellow": "ffff00",
         "gray": "808080", "silver": "c0c0c0", "navy": "000080", "teal": "008080", "maroon": "800000", "purple": "800080",
         "olive": "808000", "lime": "00ff00", "aqua": "00ffff", "fuchsia": "ff00ff"}


def _rgb(color):
    """«#0a1b2c» en las partes de 0 a 1 de pymupdf; None sin color."""
    return tuple(c / 255 for c in bytes.fromhex(color[1:])) if color else None


def _length(value, default=None):
    m = re.fullmatch(r"\s*(-?(?:\d+\.?\d*|\.\d+))\s*(pt|in|cm|mm|px|)\s*", value or "")
    return float(m[1]) * UNITS[m[2]] if m else default


def _number(el, key, default=0):
    """Un número de un atributo. Los Word de otros programas lo omiten o lo dejan vacío."""
    try:
        value = float(el.get(key))
    except (AttributeError, TypeError, ValueError):
        return default
    return value if abs(value) < 1e10 else default  # «nan» e «inf» también son float


def _pair(value, default, read=float):
    """«1000,1000» o «1000 1000»."""
    found = re.split(r"[\s,]+", (value or "").strip())
    try:
        return [read(found[0]), read(found[1])]
    except (IndexError, ValueError):
        return [default, default]


def _vml_color(value):
    word = (value or "").split(" ")[0].lower().lstrip("#")
    word = NAMED.get(word, word)
    if len(word) == 3:
        word = "".join(c * 2 for c in word)
    return "#" + word if HEX6.match(word) else ""


def text_width(text, look):
    """Lo que ocupa un texto, para saber en qué tabulador cae lo que sigue."""
    faces = find_system_font(look["family"])
    try:
        font = pymupdf.Font(fontfile=str(faces[0][2])) if faces else pymupdf.Font("tiro")
    except (RuntimeError, ValueError, OSError):
        font = pymupdf.Font("tiro")
    return font.text_length(text, fontsize=look["size"])


class _Sheet:
    """Una hoja con su cabecera y su pie. rows: textos colocados; page: los dibujos."""

    def __init__(self, word, page, left, right):
        self.word, self.size, self.left, self.right = word, page, left, page["width"] - right
        self.doc = pymupdf.open()
        self.page = self.doc.new_page(width=page["width"], height=page["height"])
        self.rows, self.drawn, self.dry = [], [], False
        self.rels = {}

    # --- texto que corre ---

    def pieces(self, node, base, stack):
        """Lo que lleva un párrafo, en orden: ("text", texto, letra), ("tab", alineación o ""), ("draw", elemento)."""
        for child in node:
            tag = child.tag
            if tag == MC + "AlternateContent":
                yield from self.pieces(child.find(MC + "Choice") if child.find(MC + "Choice") is not None
                                       else child.find(MC + "Fallback") or [], base, stack)
            elif tag == W + "fldSimple":
                token = _field(_wattr(child, "instr"))
                inner = list(self.pieces(child, base, stack))
                look = next((p[2] for p in inner if p[0] == "text"), None) or self.word.run(child, base)
                yield from [("text", token, look)] if token else inner
            elif tag == W + "r":
                look = self.word.run(child, base)
                for part in self.pieces(child, base, stack):
                    yield (*part[:2], part[2] or look) if part[0] == "text" else part
            elif tag == W + "fldChar":
                kind = _wattr(child, "fldCharType")
                if kind == "begin":
                    stack.append(["", False])
                elif kind == "end" and stack:
                    code, written = stack.pop()
                    if not written and _field(code):
                        yield "text", _field(code), None
                elif stack:  # separate: detrás va lo que Word calculó la última vez
                    stack[-1][1] = True
                    if token := _field(stack[-1][0]):
                        yield "text", token, None
            elif tag == W + "instrText":
                if stack:
                    stack[-1][0] += child.text or ""
            elif stack and (not stack[-1][1] or _field(stack[-1][0])):
                continue
            elif tag == W + "t":
                yield "text", child.text or "", None
            elif tag == W + "noBreakHyphen":
                yield "text", "-", None
            elif tag == W + "tab":
                yield "tab", ""
            elif tag == W + "ptab":
                yield "tab", _wattr(child, "alignment", "left")
            elif tag in (W + "drawing", W + "pict", W + "object"):
                yield "draw", child
            elif tag not in (W + "pPr", W + "rPr", W + "del", W + "moveFrom"):
                yield from self.pieces(child, base, stack)

    def flow(self, nodes, x0, x1, y):
        """Coloca párrafos y tablas desde y; devuelve dónde acaban."""
        after = 0
        for node in nodes:
            if node.tag == W + "p" and (frame := node.find(f"{W}pPr/{W}framePr")) is not None:
                self.framed(node, frame, x0, y)
            elif node.tag == W + "p":
                para, base, _ = self.word.look(node)
                before = para.get("space_before", 0)
                y += before if self.word.adds else max(before - after, 0)
                y = self.paragraph(node, para, base, x0, x1, y)
                after = para.get("space_after", 0)
                y += after
            elif node.tag == W + "tbl":
                y, after = self.table(node, x0, x1, y), 0
            elif node.tag in (W + "sdt", W + "sdtContent"):
                y, after = self.flow(node, x0, x1, y), 0
        return y

    def framed(self, node, frame, x0, y):
        """Un párrafo en su marco, como el número de página que inserta Word: va donde diga y no empuja a los demás."""
        para, base, _ = self.word.look(node)
        measure = lambda key: int(_wattr(frame, key, "0") or 0) / 20
        low, high = self.spans(_wattr(frame, "hAnchor", "text"), x0, y)[:2]
        top, end = self.spans(_wattr(frame, "vAnchor", "text"), x0, y)[2:]
        width, side = measure("w"), {"inside": "left", "outside": "right"}.get(_wattr(frame, "xAlign"), _wattr(frame, "xAlign"))
        if side and not width:  # sin ancho, el marco mide lo que su texto
            para = para | {"align": side, "indent": 0}
        elif side:
            low = {"center": (low + high - width) / 2, "right": high - width}.get(side, low)
            high = low + width
        else:
            low += measure("x")
            high = low + width if width else high
        was, self.dry = self.dry, True
        tall = self.paragraph(node, para, base, low, high, 0)
        self.dry = was
        self.paragraph(node, para, base, low, high, {"center": (top + end - tall) / 2, "bottom": end - tall}.get(
            _wattr(frame, "yAlign"), top + measure("y")))

    def paragraph(self, node, para, base, x0, x1, y):
        edge = x0  # los tabuladores se cuentan desde aquí, no desde la sangría
        x0, x1 = x0 + para.get("ind_left", 0), x1 - para.get("ind_right", 0)
        zones, floating, tall = [["", None, []]], [], 0  # zona: [texto, letra, imágenes en línea]
        stops, places = sorted(para.get("tabs", []), key=lambda t: t[1]), [("", x0 + para.get("indent", 0))]
        end = places[0][1]
        for kind, value, *look in self.pieces(node, base, []):
            zone = zones[-1]
            if kind == "text":
                zone[0] += value
                if value.strip() and zone[1] is None:
                    zone[1] = look[0]
            elif kind == "tab":
                side, at = places[-1]
                width = text_width(zone[0], zone[1] or base) if zone[0].strip() else 0
                end = at + {"center": width / 2, "right": 0, "end": 0}.get(side, width)
                if value:  # tabulador que se mide desde el margen
                    places.append((value, {"center": (x0 + x1) / 2, "right": x1}.get(value, x0)))
                elif stop := next((s for s in stops if s[0] not in ("clear", "bar") and edge + s[1] > end + .5), None):
                    places.append((stop[0], edge + stop[1]))
                else:
                    places.append(("", edge + 35.4 * ((end - edge) // 35.4 + 1)))
                zones.append(["", None, []])
            elif inline := value.find(f"{WP}inline"):
                extent = inline.find(WP + "extent")
                w, h = _number(extent, "cx") / EMU, _number(extent, "cy") / EMU
                zone[2].append((inline, w, h, bool(zone[0].strip())))
                tall = max(tall, h)
            else:
                floating.append(value)
        looks = [zone[1] for zone in zones if zone[1]] or [base]
        big = max(looks, key=lambda k: k["size"])
        pitch, rise = self.word.pitch(para, big["size"], big["family"])
        if tall > rise and not para.get("fixed"):
            pitch, rise = pitch - rise + tall, tall
        line, bottom = y + rise, y + pitch
        if (fill := para.get("bg")) and not self.dry:
            self.rect(pymupdf.Rect(x0, y, x1, bottom), fill)
        for (side, at), (text, look, images) in zip(places, zones):
            if side == "" and len(zones) == 1:
                side = para.get("align", "left")
                at = {"center": (x0 + x1) / 2, "right": x1}.get(side, at)
            side = {"center": "center", "right": "right", "end": "right"}.get(side, "left")
            text = " ".join(text.split())
            total = sum(w for _, w, _, _ in images) + (text_width(text, look or base) if text and images else 0)
            start = at - {"left": 0, "center": total / 2, "right": total}[side]
            for inline, w, h, behind in images:
                at_x = start + (text_width(text, look or base) if behind and text else 0)
                self.graphic(inline.find(f"{A}graphic/{A}graphicData"), pymupdf.Rect(at_x, line - h, at_x + w, line))
                if not behind:
                    start += w
            if text and not self.dry:
                fixed = {"x": start, "anchor": "left"} if images else {"x": at, "anchor": side}
                self.rows.append({**(look or base), **fixed, "text": text, "baseline": line})
        for element in floating:
            self.floating(element, x0, y)
        for side, border in para.get("borders", {}).items():
            if side in ("top", "bottom") and border["style"] != "none":
                level = y - 1 if side == "top" else bottom + 1
                self.line((x0, level), (x1, level), border)
        return bottom

    def table(self, node, x0, x1, y):
        pr = node.find(W + "tblPr")
        grid = [int(_wattr(c, "w", "0") or 0) / 20 for c in node.iterfind(f"{W}tblGrid/{W}gridCol")]
        rows = node.findall(W + "tr")
        columns = len(grid) or max((len(r.findall(W + "tc")) for r in rows), default=1)
        if not sum(grid):
            grid = [(x1 - x0) / columns] * columns
        align = _wattr(pr.find(W + "jc") if pr is not None else None, "val")
        room = pr.find(f"{W}tblCellMar/{W}left") if pr is not None else None
        pad = int(_wattr(room, "w", "108") or 108) / 20  # lo que Word deja a los lados de una celda
        start = x0 + ((x1 - x0 - sum(grid)) / (2 if align == "center" else 1) if align in ("center", "right", "end") else -pad)
        borders = _parse_borders_box(pr.find(W + "tblBorders") if pr is not None else None, self.word.styles.theme)
        for r, row in enumerate(rows):
            cells, x, column = [], start, 0
            for cell in row.findall(W + "tc"):
                look = cell.find(W + "tcPr")
                span = _wattr(look.find(W + "gridSpan") if look is not None else None, "val", "1")
                span = int(span) if span.isdecimal() else 1
                width = sum(grid[column:column + span]) or grid[-1]
                cells.append((cell, look, x, x + width))
                x, column = x + width, column + span
            asked = row.find(f"{W}trPr/{W}trHeight")
            low = int(_wattr(asked, "val", "0") or 0) / 20
            was, self.dry = self.dry, True
            heights = [self.flow(cell, a + pad, b - pad, 0) for cell, _, a, b in cells]
            self.dry = was
            height = max([low, *heights])
            for (cell, look, a, b), tall in zip(cells, heights):
                if not self.dry:
                    if fill := _parse_shd(look.find(W + "shd") if look is not None else None, self.word.styles.theme):
                        self.rect(pymupdf.Rect(a, y, b, y + height), fill)
                    own = _parse_borders_box(look.find(W + "tcBorders") if look is not None else None, self.word.styles.theme)
                    ends = {"top": ((a, y), (b, y)), "bottom": ((a, y + height), (b, y + height)),
                            "left": ((a, y), (a, y + height)), "right": ((b, y), (b, y + height))}
                    edge = {"top": r == 0, "bottom": r == len(rows) - 1, "left": cell is cells[0][0], "right": cell is cells[-1][0]}
                    for side in ends:
                        inside = "insideH" if side in ("top", "bottom") else "insideV"
                        border = own.get(side) or borders.get(side if edge[side] else inside)
                        if border and border["style"] != "none":
                            self.line(*ends[side], border)
                place = _wattr(look.find(W + "vAlign") if look is not None else None, "val")
                self.flow(cell, a + pad, b - pad, y + (height - tall) * {"center": .5, "bottom": 1}.get(place, 0))
            y += height
        return y

    # --- dibujos ---

    def rect(self, rect, fill="", stroke="", width=.75, kind="rect"):
        """Un fondo, si cabe en una franja: lo que ocupa media hoja no es de la cabecera."""
        if self.dry or not (fill or stroke) or rect.is_empty or rect.height > STRIP * self.size["height"]:
            return
        look = {"color": _rgb(stroke), "fill": _rgb(fill), "width": width if stroke else 0}
        if kind == "ellipse":
            self.page.draw_oval(rect, **look)
        else:
            self.page.draw_rect(rect, radius=.17 if "round" in kind else None, **look)
        self.drawn.append(rect)

    def line(self, start, end, border):
        if not self.dry:
            width = border["width"] * .75
            self.page.draw_line(start, end, color=_rgb(border["color"] or "#000000"), width=width)
            self.drawn.append(pymupdf.Rect(min(start[0], end[0]), min(start[1], end[1]) - width,
                                           max(start[0], end[0]), max(start[1], end[1]) + width))

    def picture(self, rid, rect):
        part = self.rels.get(rid, "")
        if self.dry or part not in self.word.names or rect.is_empty or rect.height > STRIP * self.size["height"]:
            return
        if self.word.zip.getinfo(part).file_size <= PICTURE:
            try:
                self.page.insert_image(rect, stream=self.word.zip.read(part), keep_proportion=False)
                self.drawn.append(rect)
            except (RuntimeError, ValueError):  # EMF, WMF: dibujos de Windows que MuPDF no lee
                pass

    def box(self, content, rect, inset):
        """Un cuadro de texto: sus párrafos corren dentro."""
        left, top, right, _ = inset
        self.flow(content, rect.x0 + left, rect.x1 - right, rect.y0 + top)

    def floating(self, element, x0, y):
        """Un dibujo con ancla (DrawingML) o una forma antigua (VML)."""
        anchor = element.find(f"{WP}anchor")
        if anchor is not None:
            extent = anchor.find(WP + "extent")
            w, h = _number(extent, "cx") / EMU, _number(extent, "cy") / EMU
            rect = pymupdf.Rect(0, 0, w, h) + (self.place(anchor, w, h, x0, y) * 2)
            self.graphic(anchor.find(f"{A}graphic/{A}graphicData"), rect)
        elif element.tag != W + "drawing":
            for shape in element:
                self.vml(shape, x0, y)

    def spans(self, base, x0, y):
        """Desde y hasta dónde se mide una posición «respecto a…»."""
        w, h = self.size["width"], self.size["height"]
        return {"page": (0, w, 0, h), "margin": (self.left, self.right, self.size["top"], h - self.size["bottom"]),
                "leftMargin": (0, self.left, 0, h), "rightMargin": (self.right, w, 0, h),
                "insideMargin": (0, self.left, 0, h), "outsideMargin": (self.right, w, 0, h),
                "topMargin": (0, w, 0, self.size["top"]), "bottomMargin": (0, w, h - self.size["bottom"], h),
                }.get(base, (x0 if base == "character" else self.left, self.right, y, h))

    def place(self, anchor, w, h, x0, y):
        out = []
        for axis, size in (("H", w), ("V", h)):
            node = anchor.find(f"{WP}position{axis}")
            if node is None:
                out.append(0)
                continue
            spans = self.spans(node.get("relativeFrom", ""), x0, y)
            low, high = spans[:2] if axis == "H" else spans[2:]
            align, offset = node.findtext(WP + "align", "").strip(), _length(node.findtext(WP + "posOffset"), 0)
            out.append(low + offset / EMU if not align else
                       {"center": (low + high - size) / 2, "right": high - size, "outside": high - size,
                        "bottom": high - size}.get(align, low))
        return tuple(out)

    def graphic(self, node, rect):
        for child in node if node is not None else ():
            self.shape(child, rect)

    def shape(self, node, rect):
        if node.tag in (WPG + "wgp", WPG + "grpSp"):
            frame = node.find(f"{WPG}grpSpPr/{A}xfrm")
            inner = [frame.find(A + name) if frame is not None else None for name in ("chOff", "chExt")]
            if None in inner:
                return
            ox, oy, cw, ch = (_number(el, k) for el, keys in zip(inner, (("x", "y"), ("cx", "cy"))) for k in keys)
            sx, sy = rect.width / (cw or 1), rect.height / (ch or 1)
            for child in node:
                props = next((el for el in child if el.tag.endswith(("spPr", "grpSpPr"))), None)
                own = props.find(A + "xfrm") if props is not None else None
                off, ext = (own.find(A + name) if own is not None else None for name in ("off", "ext"))
                if off is not None and ext is not None:
                    x, y = rect.x0 + (_number(off, "x") - ox) * sx, rect.y0 + (_number(off, "y") - oy) * sy
                    self.shape(child, pymupdf.Rect(x, y, x + _number(ext, "cx") * sx, y + _number(ext, "cy") * sy))
        elif node.tag == PIC + "pic":
            if (blip := node.find(f".//{A}blip")) is not None:
                self.picture(blip.get(R + "embed"), rect)
        elif node.tag == WPS + "wsp":
            props = node.find(WPS + "spPr")
            geometry = props.find(A + "prstGeom") if props is not None else None
            kind = geometry.get("prst", "") if geometry is not None else "rect"
            line = props.find(A + "ln") if props is not None else None
            fill, stroke = self.color(props), self.color(line)
            style = node.find(WPS + "style")  # sin color propio, el del tema que nombra su estilo
            if style is not None and props is not None:
                if not fill and props.find(A + "noFill") is None:
                    fill = self.color(style.find(A + "fillRef"), own=False)
                if not stroke and (line is None or line.find(A + "noFill") is None):
                    stroke = self.color(style.find(A + "lnRef"), own=False)
            width = _number(line, "w", 9525) / EMU
            if "line" in kind.lower() or "connector" in kind.lower():
                if stroke:
                    self.line((rect.x0, rect.y0), (rect.x1, rect.y1), {"color": stroke, "width": width / .75})
            else:
                self.rect(rect, fill, stroke, width, kind)
            content = node.find(f"{WPS}txbx/{W}txbxContent")
            if content is not None:
                body = node.find(WPS + "bodyPr")
                insets = [_number(body, k, d) / EMU for k, d in (("lIns", 91440), ("tIns", 45720), ("rIns", 91440), ("bIns", 45720))]
                spare = 0
                if body is not None and (where := body.get("anchor", "t")) != "t":
                    was, self.dry = self.dry, True
                    spare = rect.height - insets[1] - insets[3] - self.flow(content, 0, rect.width, 0)
                    self.dry, spare = was, max(0, spare / (2 if where == "ctr" else 1))
                self.box(content, rect + (0, spare, 0, 0), insets)

    def color(self, node, own=True):
        """Color de un relleno, un trazo o una referencia al tema de DrawingML; "" si no lo hay."""
        fill = node.find(A + "solidFill") if node is not None and own else node
        if fill is None and node is not None and (stops := node.find(f"{A}gradFill/{A}gsLst")) is not None:
            fill = next(iter(stops), None)  # de un degradado, su primer color
        if fill is None:
            return ""
        if not own and fill.get("idx", "1") == "0":
            return ""
        if (rgb := fill.find(A + "srgbClr")) is not None:
            return "#" + rgb.get("val").lower() if HEX6.match(rgb.get("val", "")) else ""
        if (scheme := fill.find(A + "schemeClr")) is None:
            return ""
        name = scheme.get("val", "")
        base = self.word.styles.theme.get(THEME_ALIAS.get(name, name), "")
        if not HEX6.match(base):
            return ""
        # lumMod oscurece y lumOff aclara; juntos son los tonos claros de la paleta de Word
        mod, off = (_number(scheme.find(A + tag), "val", d) / 100000
                    for tag, d in (("lumMod", 100000), ("lumOff", 0)))
        if off:
            return _tint_shade(base, tint=f"{round(mod * 255):02x}")
        return _tint_shade(base, shade=f"{round(mod * 255):02x}") if mod < 1 else "#" + base

    def vml(self, node, x0, y, scale=None):
        """Una forma VML. scale: (a página x, a página y, factor x, factor y) dentro de un grupo."""
        if node.tag not in (V + "group", V + "shape", V + "rect", V + "roundrect", V + "oval", V + "line"):
            return
        style = dict(pair.split(":", 1) for pair in re.sub(r"\s", "", node.get("style", "")).split(";") if ":" in pair)
        w, h = _length(style.get("width"), 0), _length(style.get("height"), 0)
        if scale:
            ox, oy, sx, sy = scale
            rect = pymupdf.Rect(0, 0, w * sx, h * sy) + (((ox + _length(style.get("left"), 0) * sx),
                                                          (oy + _length(style.get("top"), 0) * sy)) * 2)
        else:
            wrap = node.find(W10 + "wrap")
            spots = []
            for axis, key, attr, size in (("horizontal", "margin-left", "anchorx", w), ("vertical", "margin-top", "anchory", h)):
                base = style.get(f"mso-position-{axis}-relative") or (wrap.get(attr) if wrap is not None else "") or ""
                spans = self.spans(base, x0, y)
                low, high = spans[:2] if axis == "horizontal" else spans[2:]
                spots.append({"center": (low + high - size) / 2, "right": high - size, "bottom": high - size, "left": low,
                              "top": low}.get(style.get(f"mso-position-{axis}"), low + _length(style.get(key), 0)))
            rect = pymupdf.Rect(0, 0, w, h) + tuple(spots * 2)
        if node.tag == V + "group":
            origin, extent = _pair(node.get("coordorigin"), 0), _pair(node.get("coordsize"), 1000)
            sx, sy = rect.width / (extent[0] or 1000), rect.height / (extent[1] or 1000)
            for child in node:
                self.vml(child, x0, y, (rect.x0 - origin[0] * sx, rect.y0 - origin[1] * sy, sx, sy))
            return
        filled = node.get("filled", "t")[:1] not in "f0"
        stroke = _vml_color(node.get("strokecolor", "black")) if node.get("stroked", "t")[:1] not in "f0" else ""
        width = _length(node.get("strokeweight"), .75)
        image = node.find(V + "imagedata")
        content = node.find(f"{V}textbox/{W}txbxContent")
        if node.tag == V + "line":
            ends = [_pair(node.get(k), 0, lambda v: _length(v, 0)) for k in ("from", "to")]
            shift = (scale[0], scale[1]) if scale else (self.left, y)
            factor = scale[2:] if scale else (1, 1)
            points = [(shift[0] + p[0] * factor[0], shift[1] + p[1] * factor[1]) for p in ends]
            self.line(*points, {"color": stroke or "#000000", "width": width / .75})
        elif image is not None:
            self.picture(image.get(R + "id"), rect)
        elif node.tag != V + "shape" or content is not None or node.get("fillcolor"):
            self.rect(rect, _vml_color(node.get("fillcolor", "white")) if filled else "", stroke, width,
                      {V + "oval": "ellipse", V + "roundrect": "roundRect"}.get(node.tag, "rect"))
        if content is not None:
            inset = (node.find(V + "textbox").get("inset") or "").split(",") + [""] * 4
            self.box(content, rect, [_length(v, d) for v, d in zip(inset, (7.2, 3.6, 7.2, 3.6))])

    # --- resultado ---

    def strip(self, side):
        """(imagen, alto en partes de la hoja) de los dibujos de un lado, o None."""
        h, limit = self.size["height"], STRIP * self.size["height"]
        mine = [r for r in self.drawn if (r.y1 <= limit + 1 if side == "header" else r.y0 >= h - limit - 1)]
        if not mine:
            return None
        depth = max(r.y1 for r in mine) if side == "header" else h - min(r.y0 for r in mine)
        depth = min(max(depth + 1, .02 * h), limit)
        area = pymupdf.Rect(0, 0, self.size["width"], depth) if side == "header" else pymupdf.Rect(
            0, h - depth, self.size["width"], h)
        scale = min(1200 / area.width, 390 / area.height)
        image = band_picture(self.page.get_pixmap(clip=area, matrix=pymupdf.Matrix(scale, scale), alpha=True).tobytes("png"))
        return image and (image, depth / h)


def _field(code):
    return FIELDS.get((code.split() or [""])[0].upper(), "")


def _variant(word, page, parts, left, right):
    """Las franjas de una hoja par o impar: {nombre: fila}."""
    sheet = _Sheet(word, page, left, right)
    try:
        for kind in ("header", "footer"):
            root = word.xml(parts.get(kind, ""))
            if root is None:
                continue
            sheet.rels = word.rels(parts[kind])
            y = page["header"]
            if kind == "footer":  # el pie crece hacia arriba
                sheet.dry = True
                y = page["height"] - page["footer"] - sheet.flow(root, sheet.left, sheet.right, 0)
                sheet.dry = False
            sheet.flow(root, sheet.left, sheet.right, y)
        out, h, w = {}, page["height"], page["width"]
        for side in ("header", "footer"):
            rows = [r for r in sheet.rows if 0 < r["baseline"] < h and (r["baseline"] < h / 2) == (side == "header")]
            rows.sort(key=lambda r: (round(r["baseline"]), r["x"]))
            if side == "footer" and (folio := next((r for r in rows if r["text"] == "{page}"), None)):
                rows.remove(folio)
                out["folio"] = folio
            for n, row in enumerate(rows[:3], 1):
                out[side + ("" if n == 1 else str(n))] = row
            if found := sheet.strip(side):
                out.setdefault(side, {}).update(image=found[0], artwork=True, depth=found[1])
        for row in out.values():
            if "x" in row:
                row["x"], row["baseline"] = min(max(row["x"] / w, 0), 1), row["baseline"] / h
        return out
    finally:
        sheet.doc.close()


def read_bands(word, page, refs, first):
    """Las franjas de la sección. refs: {(tipo, header o footer): parte}; first: cada capítulo tiene primera página propia."""
    pick = lambda kind: {side: refs.get((kind, side), "") for side in ("header", "footer")}
    odd = _variant(word, page, pick("default"), page["left"], page["right"])
    outer, inner = (page["right"], page["left"]) if word.mirror else (page["left"], page["right"])
    even = _variant(word, page, pick("even" if word.even else "default"), outer, inner) if word.even or word.mirror else odd
    ref = dict(odd)
    for name, row in even.items():
        if row != odd.get(name):
            ref["even_" + name] = row
    opening = _variant(word, page, pick("first"), page["left"], page["right"]) if first else {}
    for name, row in ref.items():
        side = "header" if "header" in name else "footer"
        if first and not any(key.startswith(side) or side == "footer" and key == "folio" for key in opening):
            row["opening"] = False
        if lacks_bold(row):
            row["thick"] = True
    return ref
