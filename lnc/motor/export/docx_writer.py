"""ExportDocument a Word (.docx): estilos de verdad, notas al pie, tablas, recuadros, furigana e ilustraciones.

Lo que aquí se escribe lo vuelve a leer convert.docx_input; los nombres de estilo que comparten (OWN_FRAMES,
OWN_TABLES) están en docx_styles. El orden de los elementos de cada propiedad es el del esquema: Word lo exige."""

import base64
import re
import zipfile
from dataclasses import replace
from itertools import groupby

from lnc.motor.convert.docx_styles import A_NS, OWN_ANCHOR, OWN_BREAK, OWN_ICON, OWN_ORNAMENT, R_NS, W_NS
from lnc.motor.convert.epub_render import chapter_parts
from lnc.motor.convert.fonts import line_metrics
from lnc.motor.convert.markup import style_colors
from lnc.motor.design.reference import on_paper

from . import docx_parts as parts
from .docx_fonts import font_files
from .files import atomic, escape
from .docx_model import page_of, spaced
from .ir import build_document, image_node
from .nodes import BreakNode, FrameNode, HeadingNode, ImageNode, InlineRun, ListNode, ParagraphNode, TableNode
from .tables import SIDES, default_border

WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
PIC_NS = "http://schemas.openxmlformats.org/drawingml/2006/picture"
EMU = 635  # por vigésima de punto
PIXEL = 9525
MAX_IMAGE = 5_040_000, 7_200_000  # 14 × 20 cm
ICON_HEIGHT, BREAK_HEIGHT = 140_000, 220_000  # como la letra; algo más un adorno de separador


def _new_page(xml):
    """El bloque con su primer párrafo al empezar una página."""
    return re.sub(r"<w:p>(?:(<w:pPr>(?:<w:pStyle [^>]*/>|<w:keepNext/>)*)|)", lambda m: "<w:p>" + (
        f"{m[1]}<w:pageBreakBefore/>" if m[1] else "<w:pPr><w:pageBreakBefore/></w:pPr>"), xml, count=1)


def _props(tag, body):
    return f"<w:{tag}>{body}</w:{tag}>" if body else ""


class _Writer:
    def __init__(self, doc, reference=None):
        self.doc, self.ref = doc, spaced(reference or {})
        self.page, self.margins, self.mirror = page_of(self.ref)
        self.column = self.page[0] - self.margins["left"] - self.margins["right"]
        room = self.page[1] - self.margins["top"] - self.margins["bottom"]
        self.limits = min(MAX_IMAGE[0], self.column * EMU), min(MAX_IMAGE[1], round(room * .9) * EMU)
        self.wide = self.column * EMU, min(8_600_000, round(room * .95) * EMU)  # «justificada»: todo el ancho del texto
        self.initial = self.alone = False  # lo que viene lleva la letra capital; empieza página
        self.named = {style.id: style for style in doc.styles}
        self.anchors = {node.anchor: f"{OWN_ANCHOR}{n}" for n, node in enumerate(
            (node for node in doc.nodes if isinstance(node, HeadingNode)), 1)}
        self.rels = [(f"rId{n}", f"{parts.OFFICE}/{kind}", f"{kind}.xml", False) for n, kind in enumerate(
            ("styles", "numbering", "settings", "footnotes"), 1)]
        self.links, self.media = {}, {}  # dirección -> rId; imagen -> (rId, archivo)
        self.lists, self.drawings, self.bookmarks = [], 0, 0

    # Fragmentos

    def relation(self, kind, target, external=False):
        ident = f"rId{len(self.rels) + 1}"
        self.rels.append((ident, f"{parts.OFFICE}/{kind}", target, external))
        return ident

    def run_props(self, run, size, hidden=False, bold=False):
        color, link = run.color, bool(run.href)
        return _props("rPr", "".join((
            '<w:rStyle w:val="Hyperlink"/>' if link else "",
            parts.fonts(parts.MONO if run.mono else run.font_family),
            "<w:b/>" if run.bold or bold else "", "<w:i/>" if run.italic else "",
            "<w:smallCaps/>" if run.small_caps else "", "<w:strike/>" if run.strike else "",
            "<w:vanish/>" if hidden else "", f'<w:color w:val="{color[1:]}"/>' if color else "",
            f'<w:sz w:val="{max(2, round(size * run.size))}"/>' if run.size != 1 else "",
            '<w:u w:val="single"/>' if run.underline else "", parts.shade(run.highlight),
            f'<w:vertAlign w:val="{"superscript" if run.sup else "subscript"}"/>' if run.sup or run.sub else "")))

    def run(self, run, size, hidden, bold):
        if run.line_break:
            return "<w:r><w:br/></w:r>"
        if run.footnote_id:
            return ('<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr>'
                    f'<w:footnoteReference w:id="{run.footnote_id}"/></w:r>')
        if run.image:
            return self.drawing(image_node(run.image), OWN_ICON, height=ICON_HEIGHT)
        props = self.run_props(run, size, hidden, bold)
        if run.ruby:
            base, reading = run.ruby
            half = max(2, round(size * run.size / 2))
            return (f'<w:r>{props}<w:ruby><w:rubyPr><w:rubyAlign w:val="distributeSpace"/><w:hps w:val="{half}"/>'
                    f'<w:hpsRaise w:val="{round(size * run.size * 0.9)}"/><w:hpsBaseText w:val="{round(size * run.size)}"/>'
                    f'<w:lid w:val="ja-JP"/></w:rubyPr><w:rt><w:r><w:rPr><w:sz w:val="{half}"/></w:rPr>'
                    f"<w:t>{escape(reading)}</w:t></w:r></w:rt><w:rubyBase><w:r>{props}<w:t>{escape(base)}</w:t></w:r>"
                    "</w:rubyBase></w:ruby></w:r>")
        return f'<w:r>{props}<w:t xml:space="preserve">{escape(run.text)}</w:t></w:r>'

    def runs(self, runs, size=parts.BASE_SIZE, hidden=False, bold=False):
        out = []
        for href, group in groupby(runs, key=lambda run: run.href):
            body = "".join(self.run(run, size, hidden, bold) for run in group)
            if href.startswith("#"):
                body = f'<w:hyperlink w:anchor="{self.anchors[href[1:]]}">{body}</w:hyperlink>'
            elif href:
                # una relación por dirección, igual en el texto y en las notas (_rels/footnotes.xml.rels)
                ident = self.links.get(href) or self.relation("hyperlink", href, True)
                self.links[href] = ident
                body = f'<w:hyperlink r:id="{ident}">{body}</w:hyperlink>'
            out.append(body)
        return "".join(out)

    def drawing(self, image, name, limits=None, height=0, fill=False, strip=None):
        """<w:r> con la imagen en la línea. height: alto fijo; fill: agranda hasta llenar limits; strip: (arriba, alto) en
        partes de la hoja, de lado a lado y detrás del texto."""
        known = self.media.get(image.data)
        if known is None:
            target = f"media/image{len(self.media) + 1}.{image.ext}"
            known = self.media[image.data] = (self.relation("image", target), target)
        width, tall = max(1, image.width) * PIXEL, max(1, image.height) * PIXEL
        limits = limits or self.limits
        scale = min(limits[0] / width, limits[1] / tall)
        scale = min(height / tall, limits[0] / width) if height else scale if fill else min(scale, 1)
        cx, cy = max(PIXEL, round(width * scale)), max(PIXEL, round(tall * scale))
        opening, closing = f'<wp:inline xmlns:wp="{WP_NS}" distT="0" distB="0" distL="0" distR="0">', "</wp:inline>"
        wrap = ""
        if strip:
            cx, cy = self.page[0] * EMU, round(strip[1] * self.page[1] * EMU)
            opening = (f'<wp:anchor xmlns:wp="{WP_NS}" distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="1" '
                       'behindDoc="1" locked="0" layoutInCell="1" allowOverlap="1"><wp:simplePos x="0" y="0"/>'
                       '<wp:positionH relativeFrom="page"><wp:posOffset>0</wp:posOffset></wp:positionH><wp:positionV '
                       f'relativeFrom="page"><wp:posOffset>{round(strip[0] * self.page[1] * EMU)}</wp:posOffset></wp:positionV>')
            wrap, closing = "<wp:wrapNone/>", "</wp:anchor>"
        self.drawings += 1
        n, alt = self.drawings, f' descr="{escape(image.alt)}"' if image.alt else ""
        return (
            f'<w:r><w:drawing>{opening}<wp:extent cx="{cx}" cy="{cy}"/>{wrap}<wp:docPr id="{n}" name="{name}"{alt}/><a:graphic xmlns:a="{A_NS}">'
            f'<a:graphicData uri="{PIC_NS}"><pic:pic xmlns:pic="{PIC_NS}"><pic:nvPicPr><pic:cNvPr id="{n}" name="{name}"/>'
            f'<pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="{known[0]}"/><a:stretch><a:fillRect/></a:stretch>'
            f'</pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic>'
            f"{closing}</w:drawing></w:r>")

    # Bloques

    def heading(self, node):
        self.bookmarks += 1
        level = min(4, node.level)
        head = self.ref.get("h1", {}) if level == 1 else {}
        self.initial, self.alone = level == 1 and not node.hidden, head.get("alone", False)
        name = level == 1 and self.ref.get("name")
        text = (name and not node.hidden and self.two_lines(node, head, name)) or self.runs(node.runs, parts.HEADING_SIZES[level], node.hidden)
        out = (f'<w:p><w:pPr><w:pStyle w:val="Heading{level}"/></w:pPr><w:bookmarkStart w:id="{self.bookmarks}" '
               f'w:name="{self.anchors[node.anchor]}"/>{text}<w:bookmarkEnd w:id="{self.bookmarks}"/></w:p>')
        if level == 1 and not node.hidden and "ornament" in self.ref:
            rule = self.mark(self.ref["ornament"], OWN_ORNAMENT, "<w:keepNext/>")
            if not self.ref["ornament"].get("above"):
                return out + rule
            # la página la empieza él, y el título va en la misma
            return _new_page(rule) + out.replace('<w:pStyle w:val="Heading1"/>', '<w:pStyle w:val="Heading1"/><w:pageBreakBefore w:val="0"/>', 1)
        return out

    def mark(self, row, name, before=""):
        """Un párrafo con el dibujo o el texto de una fila de la plantilla: su separador o el adorno de sus títulos."""
        if "image" in row:
            content = self.drawing(image_node(base64.b64decode(row["image"])), name, (self.column * EMU, self.wide[1]),
                                   height=round(row.get("height", 17) * 20 * EMU))
        else:
            content = f'<w:r>{_props("rPr", parts.reference_run(on_paper(row)))}<w:t>{escape(row["text"])}</w:t></w:r>'
        look = {"indent": 0, "align": "center"} | {key: row[key] for key in ("space_before", "space_after", "align", "leading", "family")
                                                  if key in row}
        tiny = ""
        if "image" in row:  # sin letra que mida más que el dibujo, ni interlineado que lo multiplique
            look = {**look, "leading": line_metrics(parts.FONT)[2], "family": parts.FONT}
            tiny = '<w:rPr><w:sz w:val="2"/></w:rPr>'
            content = content.replace("<w:r>", "<w:r>" + tiny, 1)
        return f"<w:p><w:pPr>{before}{parts.reference_paragraph(look)}{tiny}</w:pPr>{content}</w:p>"

    def two_lines(self, node, head, name):
        """Un «Capítulo 1: Nombre» sin formato, con el nombre debajo y con su propia letra; "" si no es así."""
        found = chapter_parts(node.text) if len(node.runs) == 1 and node.runs[0].text == node.text else None
        if not found:
            return ""
        write = lambda text, row: f'<w:r>{_props("rPr", parts.reference_run(row))}<w:t xml:space="preserve">{escape(text)}</w:t></w:r>'
        return write(found[0] + ":" * head.get("colon", False), {}) + "<w:r><w:br/></w:r>" + write(found[2], {"bold": False, "italic": False, "caps": False, "color": "#000000", **on_paper(name)})

    def drop_cap(self, node):
        """La inicial de un capítulo en su marco, como la escribe Word, y el párrafo sin ella."""
        cap, body, first = self.ref["cap"], self.ref["p"], node.runs[0]
        lines = max(2, cap["lines"])
        # la última línea, sin su hueco de abajo: si sobra algo, Word aparta también la siguiente
        leading = body.get("leading", 1.2)
        tall = round(((lines - 1) * leading + min(leading, 1.15)) * body.get("size", 11) * 20)
        letter = f'<w:r>{_props("rPr", parts.reference_run(on_paper(cap)))}<w:t>{escape(first.text[0])}</w:t></w:r>'
        node.runs[0] = replace(first, text=first.text[1:])
        node.indent = 0
        return (f'<w:p><w:pPr><w:keepNext/><w:framePr w:dropCap="drop" w:lines="{lines}" w:wrap="around" w:vAnchor="text" '
                f'w:hAnchor="text"/><w:spacing w:before="0" w:after="0" w:line="{tall}" w:lineRule="exact"/><w:ind w:firstLine="0"/>'
                f'<w:textAlignment w:val="baseline"/></w:pPr>{letter}</w:p>')

    def opening(self, node):
        """Un párrafo suelto del texto: el que sigue al título de su capítulo puede llevar letra capital."""
        first, start = node.runs[0] if node.runs else None, ""
        if self.initial and "cap" in self.ref and "size" in self.ref["cap"] and first and first.text[:1].isalpha() and not node.style_id:
            start = self.drop_cap(node)
        return start + self.paragraph(node)

    def paragraph(self, node, style="", before_spacing="", bold=False):
        """before_spacing: lo que el esquema pide antes de la separación (numeración, bordes, fondo)."""
        named = self.named.get(node.style_id)
        style = style or (named.id if named else "Cita" if node.quote else "")
        size = parts.named_size(named) if named else parts.BASE_SIZE
        ppr = f'<w:pStyle w:val="{style}"/>' if style else ""
        ppr += before_spacing + parts.spacing(node.space_before, node.space_after, size * 10)
        ppr += parts.first_line(node.indent, size * 10)
        ppr += f'<w:jc w:val="{parts.JUSTIFY[node.align]}"/>' if node.align in parts.JUSTIFY else ""
        return f"<w:p>{_props('pPr', ppr)}{self.runs(node.runs, size, bold=bold)}</w:p>"

    def frame(self, node):
        colors = style_colors(node.style_raw)
        own = parts.frame_look(node.kind, colors, node.border) if node.border or colors else ""
        style = parts.style_id(parts.FRAME_NAMES[node.kind])
        out = []
        for paragraph in node.paragraphs:
            if color := colors.get("texto"):
                for run in paragraph.runs:
                    run.color = run.color or color
            out.append(self.paragraph(paragraph, style, own))
        return "".join(out)

    def list(self, node):
        self.lists.append(node.style)
        number = f'<w:numPr><w:ilvl w:val="0"/><w:numId w:val="{len(self.lists)}"/></w:numPr>'
        return "".join(self.paragraph(item, "ListParagraph", number) for item in node.items)

    def image(self, node):
        full = node.align == "justify"
        side = node.align if node.align in ("left", "right") else "center"
        drawing = self.drawing(node, f"Ilustración {self.drawings + 1}", self.wide if full else None, fill=full)
        out = f'<w:p><w:pPr><w:jc w:val="{side}"/></w:pPr>{drawing}</w:p>'
        return out + (self.paragraph(ParagraphNode([InlineRun(node.caption)], side)) if node.caption else "")

    def scene_break(self, node):
        model = self.ref.get("break")
        if model and (node.image or node.text):
            return self.mark(model, OWN_BREAK)
        if not node.image and not node.text:
            return ('<w:p><w:pPr><w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1" w:color="999999"/></w:pBdr>'
                    "</w:pPr></w:p>")
        content = (self.drawing(node.image, OWN_BREAK, height=BREAK_HEIGHT) if node.image
                   else self.runs([InlineRun(node.text)]))
        return f'<w:p><w:pPr><w:spacing w:before="160" w:after="160"/><w:jc w:val="center"/></w:pPr>{content}</w:p>'

    def table(self, node):
        line = default_border(node.table_style)
        edges = "".join(parts.border(side, node.borders[side]) for side in (*SIDES, "insideH", "insideV")
                        if node.borders[side] != line)
        total = self.column * node.width // 100
        widths = [max(1, round(total * width / sum(node.col_widths))) for width in node.col_widths]
        head = int(bool(node.header_rows))
        xml = [
            f'<w:tbl><w:tblPr><w:tblStyle w:val="{parts.style_id(parts.TABLE_NAMES[node.table_style])}"/>'
            f'<w:tblW w:w="{node.width * 50}" w:type="pct"/>'
            + (f'<w:jc w:val="{node.position}"/>' if node.position else "") + _props("tblBorders", edges)
            + f'<w:tblLayout w:type="fixed"/><w:tblLook w:val="{"0420" if head else "0400"}" w:firstRow="{head}" '
            'w:lastRow="0" w:firstColumn="0" w:lastColumn="0" w:noHBand="0" w:noVBand="1"/></w:tblPr><w:tblGrid>'
            + "".join(f'<w:gridCol w:w="{width}"/>' for width in widths) + "</w:tblGrid>"]
        open_cells = {}  # columna -> (última fila que ocupa, celda) de las unidas hacia abajo
        for r, row in enumerate(node.rows):
            line = [(cell, "") for _, (last, cell) in open_cells.items() if last >= r]
            for cell in row:
                tall = cell.rowspan > 1
                line.append((cell, "restart" if tall else None))
                if tall:
                    open_cells[cell.column] = r + cell.rowspan - 1, cell
            cells = "".join(self.cell(node, r, cell, merge, widths)
                            for cell, merge in sorted(line, key=lambda pair: pair[0].column))
            header = "<w:trPr><w:cantSplit/><w:tblHeader/></w:trPr>" if r < node.header_rows else ""
            xml.append(f"<w:tr>{header}{cells}</w:tr>")
        return "".join(xml) + "</w:tbl>"

    def cell(self, node, row, cell, merge, widths):
        """merge: None suelta, "restart" la primera de las unidas hacia abajo y "" las que la siguen."""
        width = sum(widths[cell.column:cell.column + cell.colspan])
        props = f'<w:tcW w:w="{width}" w:type="dxa"/>'
        props += f'<w:gridSpan w:val="{cell.colspan}"/>' if cell.colspan > 1 else ""
        props += "" if merge is None else '<w:vMerge w:val="restart"/>' if merge else "<w:vMerge/>"
        props += _props("tcBorders", "".join(parts.border(side, cell.borders[side]) for side in SIDES
                                             if side in cell.borders))
        props += parts.shade(cell.background or node.background)
        props += f'<w:vAlign w:val="{"center" if cell.valign == "middle" else "bottom"}"/>' if cell.valign != "top" else ""
        content = ""
        if merge != "":
            bold = cell.header and row >= node.header_rows  # las de la cabecera, por el estilo de la tabla
            for paragraph in cell.paragraphs:
                for run in paragraph.runs if node.color else ():
                    run.color = run.color or node.color
                content += self.paragraph(paragraph, bold=bold)
        return f"<w:tc><w:tcPr>{props}</w:tcPr>{content or '<w:p/>'}</w:tc>"

    # Documento

    def cover(self):
        # el primer capítulo ya empieza página; lo demás necesita el salto
        chapter = bool(self.doc.nodes) and isinstance(self.doc.nodes[0], HeadingNode) and self.doc.nodes[0].level == 1
        page = "" if chapter else '<w:r><w:br w:type="page"/></w:r>'
        return (f'<w:p><w:pPr><w:jc w:val="center"/></w:pPr>{self.drawing(self.doc.cover, "Portada", self.wide)}'
                f"{page}</w:p>")

    def body(self, include_cover, progress):
        draw = {HeadingNode: self.heading, ParagraphNode: self.opening, FrameNode: self.frame, ListNode: self.list,
                TableNode: self.table, ImageNode: self.image, BreakNode: self.scene_break}
        nodes, hidden = self.doc.nodes, False
        out = [self.cover()] if include_cover and self.doc.cover else []
        for n, node in enumerate(nodes, 1):
            jump, self.alone = self.alone, False
            xml = draw[type(node)](node)
            if isinstance(node, HeadingNode):
                hidden = node.hidden
            else:
                self.initial = False
            if jump and hidden and isinstance(node, ImageNode):  # la ilustración que hace de título va en la página del título
                self.alone = True
            elif jump and not xml.startswith("<w:p><w:pPr><w:keepNext/><w:pageBreakBefore/>"):  # un título con su adorno encima ya la empieza
                xml = _new_page(xml)
            out.append(xml)
            # dos tablas seguidas serían una, y el documento no puede acabar en una tabla
            if isinstance(node, TableNode) and (n == len(nodes) or isinstance(nodes[n], TableNode)):
                out.append("<w:p/>")
            if progress and (n % 50 == 0 or n == len(nodes)):
                progress(n, len(nodes))
        return "".join(out)

    def page_parts(self, ref):
        """Las cabeceras tienen sus propias relaciones con los recursos del paquete."""
        files, section, overrides = {}, "", []
        even = any(key.startswith("even_") for key in ref)
        for kind, tag in (("header", "hdr"), ("footer", "ftr")):
            for prefix, variant in (("", "default"), ("even_", "even"))[:1 + even]:
                keys = (kind, kind + "2", kind + "3") + ("folio",) * (kind == "footer")
                rows = [row for key in keys if (row := ref.get(prefix + key, ref.get(key)))]
                sheet = ref.get(prefix + "page", ref.get("page", {})).get("image") if kind == "header" else ""  # el fondo de la hoja cuelga de su cabecera
                if not rows and not sheet:
                    continue
                name = prefix + kind + ".xml"
                section += f'<w:{kind}Reference w:type="{variant}" r:id="{self.relation(kind, name)}"/>'
                overrides.append((name, kind))
                picture, used, first = "", [], rows[0] if rows else {}
                for data, tall in ((sheet, 1), (first.get("image"), first.get("depth"))):
                    if data:
                        image = image_node(base64.b64decode(data))
                        picture += (self.drawing(image, kind, strip=(0 if kind == "header" else 1 - tall, tall)) if tall
                                    else self.drawing(image, kind, limits=(2000000, 340000)))
                        image_id, target = self.media[image.data]
                        used.append((image_id, f"{parts.OFFICE}/image", target, False))
                if used:
                    files[f"_rels/{name}.rels"] = parts.relationships(dict.fromkeys(used))
                side = first.get("image_align", "left")
                files[name] = (f'{parts.XML}<w:{tag} xmlns:w="{W_NS}" xmlns:r="{R_NS}">{self.band_lines(rows, kind)}'
                               f'<w:p><w:pPr><w:spacing w:after="0"/><w:jc w:val="{side}"/></w:pPr>{picture}</w:p></w:{tag}>')
        return files, section, overrides

    def band_lines(self, rows, kind):
        """Los textos de una cabecera o un pie donde estaban en el modelo: cada renglón en un marco del ancho de la hoja,
        con un tabulador por texto."""
        lines = []
        for row in sorted((r for r in rows if r.get("text")), key=lambda r: r.get("baseline", 0)):
            row = {"size": 9, "x": .5, "anchor": "center", "baseline": .05 if kind == "header" else .95} | row
            if lines and row["baseline"] - lines[-1][0]["baseline"] < .006:
                lines[-1].append(row)
            else:
                lines.append([row])
        out = ""
        for line in lines:
            line.sort(key=lambda r: r["x"])
            tabs = "".join(f'<w:tab w:val="{r["anchor"]}" w:pos="{max(1, round(r["x"] * self.page[0]))}"/>' for r in line)
            rise = max(line_metrics(r.get("family") or parts.FONT)[0] * r["size"] for r in line)
            top = max(1, round(line[0]["baseline"] * self.page[1] - rise * 20))
            out += (f'<w:p><w:pPr><w:framePr w:w="{self.page[0]}" w:wrap="around" w:vAnchor="page" w:hAnchor="page" w:x="1" w:y="{top}"/>'
                    f'<w:tabs>{tabs}</w:tabs><w:spacing w:before="0" w:after="0" w:line="240" w:lineRule="auto"/>'
                    '<w:ind w:firstLine="0"/><w:jc w:val="left"/></w:pPr>'
                    + "".join("<w:r><w:tab/></w:r>" + self.band_text(r) for r in line) + "</w:p>")
        return out

    def band_text(self, row):
        fields = {"{page}": "PAGE", "{pages}": "NUMPAGES", "{chapter}": "STYLEREF 1", "{title}": "TITLE", "{author}": "AUTHOR"}
        props = _props("rPr", parts.reference_run(row))
        text = re.sub(r"\{spread_left\}.*?\{spread_right\}", "{page}", row["text"])
        text = re.sub(r"(?i)\b(?:cap[i\u00ed]tulo|chapter)\s+\{chapter_number\}", "{chapter}", text)
        out = ""
        for token in re.split(r"(\{\w+\})", text):
            if token in fields:
                # campo por partes: en un fldSimple, Word olvida la letra y el color al calcularlo
                mark = lambda kind: f'<w:r>{props}<w:fldChar w:fldCharType="{kind}"/></w:r>'
                out += (f'{mark("begin")}<w:r>{props}<w:instrText xml:space="preserve"> {fields[token]} </w:instrText></w:r>'
                        f'{mark("separate")}<w:r>{props}<w:t>1</w:t></w:r>{mark("end")}')
            elif token:
                value = self.doc.series if token == "{series}" else token
                out += f'<w:r>{props}<w:t xml:space="preserve">{escape(value)}</w:t></w:r>'
        return out

    def save(self, path, include_cover, progress):
        body = self.body(include_cover, progress)
        files, section, overrides = self.page_parts(self.ref)
        edges = dict(self.margins)
        if "paper_width" not in self.ref.get("p", {}):  # sin los márgenes del modelo, una franja alta empuja el texto
            for side, edge in (("header", "top"), ("footer", "bottom")):
                edges[edge] = max([edges[edge], *(round((row.get("depth", 0) + .012) * self.page[1])
                                                  for key, row in self.ref.items() if side in key)])
        notes = parts.footnotes_xml([(note.id, self.runs(note.runs, 18)) for note in self.doc.notes])
        document = (
            f'{parts.XML}<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}"><w:body>{body}<w:sectPr>{section}'
            f'<w:pgSz w:w="{self.page[0]}" w:h="{self.page[1]}"/><w:pgMar w:top="{edges["top"]}" w:right="{edges["right"]}" '
            f'w:bottom="{edges["bottom"]}" w:left="{edges["left"]}" w:header="{min(709, edges["top"] // 2)}" '
            f'w:footer="{min(709, edges["bottom"] // 2)}" w:gutter="0"/></w:sectPr></w:body></w:document>')
        styles, shared = parts.styles_xml(self.doc, self.ref), self.rels[4:]
        embedded = font_files("".join((document, styles, notes, *files.values())))
        settings = parts.settings_xml(self.mirror, any(name.startswith("even_") for name in files), bool(embedded))
        if embedded:
            files |= embedded
            overrides.append(("fontTable.xml", "fontTable"))
            self.relation("fontTable", "fontTable.xml")
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", parts.content_types(overrides))
            for name, xml in files.items():
                z.writestr("word/" + name, xml)
            z.writestr("_rels/.rels", parts.root_relationships())
            z.writestr("word/document.xml", document)
            z.writestr("word/styles.xml", styles)
            z.writestr("word/numbering.xml", parts.numbering_xml(self.lists))
            z.writestr("word/settings.xml", settings)
            z.writestr("word/footnotes.xml", notes)
            z.writestr("word/_rels/document.xml.rels", parts.relationships(self.rels))
            # las notas tienen sus propias relaciones: las mismas direcciones e iconos, con el mismo número
            z.writestr("word/_rels/footnotes.xml.rels", parts.relationships(shared))
            z.writestr("docProps/core.xml", parts.core_xml(self.doc))
            for data, (_, target) in self.media.items():
                z.writestr(f"word/{target}", data, compress_type=zipfile.ZIP_STORED)


def write_docx(book, chapters, out_path, removed=(), typography=False, replacements=(), breaks=(), progress=None,
               alts=None, include_cover=False, template=None):
    """Exporta el libro como documento Word (.docx) editable. alts: {image_key: descripción} de las ilustraciones;
    include_cover: la portada en la primera página."""
    doc = build_document(book, chapters, removed, breaks, replacements, typography, alts, include_cover)
    with atomic(out_path) as part:
        from lnc.motor.design.template import clean_template
        _Writer(doc, clean_template(template).get("reference")).save(part, include_cover, progress)
    return str(out_path)
