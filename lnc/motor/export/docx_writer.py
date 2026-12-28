"""ExportDocument a Word (.docx): estilos de verdad, notas al pie, tablas, recuadros, furigana e ilustraciones.

Lo que aquí se escribe lo vuelve a leer convert.docx_input; los nombres de estilo que comparten (OWN_FRAMES,
OWN_TABLES) están en docx_styles. El orden de los elementos de cada propiedad es el del esquema: Word lo exige."""

import base64
import re
import zipfile
from itertools import groupby

from lnc.motor.convert.docx_styles import A_NS, OWN_ANCHOR, OWN_BREAK, OWN_ICON, R_NS, W_NS
from lnc.motor.convert.markup import style_colors

from . import docx_parts as parts
from .files import atomic, escape
from .ir import build_document, image_node
from .nodes import BreakNode, FrameNode, HeadingNode, ImageNode, InlineRun, ListNode, ParagraphNode, TableNode
from .tables import SIDES, default_border

WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
PIC_NS = "http://schemas.openxmlformats.org/drawingml/2006/picture"
PAGE, MARGIN = (11906, 16838), 1417  # A4 y 2,5 cm, en vigésimas de punto
TEXT_WIDTH = PAGE[0] - 2 * MARGIN
EMU = 635  # por vigésima de punto
PIXEL = 9525
MAX_IMAGE = 5_040_000, 7_200_000  # 14 × 20 cm
TEXT_IMAGE = TEXT_WIDTH * EMU, 8_600_000  # «justificada»: todo el ancho del texto
ICON_HEIGHT, BREAK_HEIGHT = 140_000, 220_000  # como la letra; algo más un adorno de separador


def _props(tag, body):
    return f"<w:{tag}>{body}</w:{tag}>" if body else ""


class _Writer:
    def __init__(self, doc):
        self.doc = doc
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

    def drawing(self, image, name, limits=MAX_IMAGE, height=0, fill=False):
        """<w:r> con la imagen en la línea. height: alto fijo; fill: agranda hasta llenar limits."""
        known = self.media.get(image.data)
        if known is None:
            target = f"media/image{len(self.media) + 1}.{image.ext}"
            known = self.media[image.data] = (self.relation("image", target), target)
        width, tall = max(1, image.width) * PIXEL, max(1, image.height) * PIXEL
        scale = min(limits[0] / width, limits[1] / tall)
        scale = min(height / tall, limits[0] / width) if height else scale if fill else min(scale, 1)
        cx, cy = max(PIXEL, round(width * scale)), max(PIXEL, round(tall * scale))
        self.drawings += 1
        n, alt = self.drawings, f' descr="{escape(image.alt)}"' if image.alt else ""
        return (
            f'<w:r><w:drawing><wp:inline xmlns:wp="{WP_NS}" distT="0" distB="0" distL="0" distR="0">'
            f'<wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="{n}" name="{name}"{alt}/><a:graphic xmlns:a="{A_NS}">'
            f'<a:graphicData uri="{PIC_NS}"><pic:pic xmlns:pic="{PIC_NS}"><pic:nvPicPr><pic:cNvPr id="{n}" name="{name}"/>'
            f'<pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="{known[0]}"/><a:stretch><a:fillRect/></a:stretch>'
            f'</pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline>'
            "</w:drawing></w:r>")

    # Bloques

    def heading(self, node):
        self.bookmarks += 1
        level = min(4, node.level)
        text = self.runs(node.runs, parts.HEADING_SIZES[level], node.hidden)
        return (f'<w:p><w:pPr><w:pStyle w:val="Heading{level}"/></w:pPr><w:bookmarkStart w:id="{self.bookmarks}" '
                f'w:name="{self.anchors[node.anchor]}"/>{text}<w:bookmarkEnd w:id="{self.bookmarks}"/></w:p>')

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
        drawing = self.drawing(node, f"Ilustración {self.drawings + 1}", TEXT_IMAGE if full else MAX_IMAGE, fill=full)
        out = f'<w:p><w:pPr><w:jc w:val="{side}"/></w:pPr>{drawing}</w:p>'
        return out + (self.paragraph(ParagraphNode([InlineRun(node.caption)], side)) if node.caption else "")

    def scene_break(self, node):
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
        total = TEXT_WIDTH * node.width // 100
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
        return (f'<w:p><w:pPr><w:jc w:val="center"/></w:pPr>{self.drawing(self.doc.cover, "Portada", TEXT_IMAGE)}'
                f"{page}</w:p>")

    def body(self, include_cover, progress):
        draw = {HeadingNode: self.heading, ParagraphNode: self.paragraph, FrameNode: self.frame, ListNode: self.list,
                TableNode: self.table, ImageNode: self.image, BreakNode: self.scene_break}
        nodes = self.doc.nodes
        out = [self.cover()] if include_cover and self.doc.cover else []
        for n, node in enumerate(nodes, 1):
            out.append(draw[type(node)](node))
            # dos tablas seguidas serían una, y el documento no puede acabar en una tabla
            if isinstance(node, TableNode) and (n == len(nodes) or isinstance(nodes[n], TableNode)):
                out.append("<w:p/>")
            if progress and (n % 50 == 0 or n == len(nodes)):
                progress(n, len(nodes))
        return "".join(out)

    def page_parts(self, ref):
        """Las cabeceras tienen sus propias relaciones con los recursos del paquete."""
        files, section, overrides = {}, "", []
        fields = {"{page}": "PAGE", "{pages}": "NUMPAGES", "{chapter}": "STYLEREF 1",
                  "{title}": "TITLE", "{author}": "AUTHOR"}
        even = any(key.startswith("even_") for key in ref)
        for kind, tag in (("header", "hdr"), ("footer", "ftr")):
            for prefix, variant in (("", "default"), ("even_", "even")):
                row = ref.get(prefix + kind, ref.get(kind) if even else None)
                folio = ref.get(prefix + "folio", ref.get("folio") if even else None) if kind == "footer" else None
                if not row and folio:
                    row, folio = folio, None
                if not row:
                    continue
                name = prefix + kind + ".xml"
                rid = self.relation(kind, name)
                section += f'<w:{kind}Reference w:type="{variant}" r:id="{rid}"/>'
                overrides.append((name, kind))
                picture = ""
                if data := row.get("image"):
                    image = image_node(base64.b64decode(data))
                    picture = self.drawing(image, kind, limits=(2000000, 340000))
                    image_id, target = self.media[image.data]
                    files[f"_rels/{name}.rels"] = parts.relationships([(image_id, f"{parts.OFFICE}/image", target, False)])
                props = _props("rPr", parts.reference_run({"size": 9, **row}))
                body = ""
                extra = ref.get(prefix + kind + "2", ref.get(kind + "2", {}))
                text = row.get("text", "")
                if extra.get("text"):
                    text += "    " + extra["text"]
                text = re.sub(r"\{spread_left\}.*?\{spread_right\}", "{page}", text)
                text = re.sub(r"(?i)\b(?:cap[i\u00ed]tulo|chapter)\s+\{chapter_number\}", "{chapter}", text)
                for token in re.split(r"(\{\w+\})", text):
                    if token in fields:
                        body += f'<w:fldSimple w:instr="{fields[token]}" w:dirty="true"><w:r>{props}<w:t>1</w:t></w:r></w:fldSimple>'
                    elif token:
                        value = self.doc.series if token == "{series}" else token
                        body += f'<w:r>{props}<w:t xml:space="preserve">{escape(value)}</w:t></w:r>'
                content = body + picture if row.get("image_align") == "right" else picture + body
                ppr = parts.reference_paragraph({"align": "center", "indent": 0, **row})
                if folio:
                    ppr = (f'<w:tabs><w:tab w:val="right" w:pos="{TEXT_WIDTH}"/></w:tabs>'
                           + parts.reference_paragraph({**row, "align": "left", "indent": 0}))
                    number_props = parts.reference_run({"size": 9, **folio})
                    content += ('<w:r><w:tab/></w:r><w:fldSimple w:instr="PAGE" w:dirty="true">'
                                f'<w:r><w:rPr>{number_props}</w:rPr><w:t>1</w:t></w:r></w:fldSimple>')
                files[name] = (f'{parts.XML}<w:{tag} xmlns:w="{W_NS}" xmlns:r="{R_NS}">'
                               f'<w:p><w:pPr>{ppr}</w:pPr>{content}</w:p></w:{tag}>')
        return files, section, overrides

    def save(self, path, include_cover, progress, reference):
        body = self.body(include_cover, progress)
        files, section, overrides = self.page_parts(reference)
        settings = parts.settings_xml()
        if any(name.startswith("even_") for name in files):
            settings = settings.replace("<w:footnotePr>", "<w:evenAndOddHeaders/><w:footnotePr>")
        notes = parts.footnotes_xml([(note.id, self.runs(note.runs, 18)) for note in self.doc.notes])
        document = (
            f'{parts.XML}<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}"><w:body>{body}<w:sectPr>{section}'
            f'<w:pgSz w:w="{PAGE[0]}" w:h="{PAGE[1]}"/><w:pgMar w:top="{MARGIN}" w:right="{MARGIN}" w:bottom="{MARGIN}" '
            f'w:left="{MARGIN}" w:header="709" w:footer="709" w:gutter="0"/></w:sectPr></w:body></w:document>')
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", parts.content_types(overrides))
            for name, xml in files.items():
                z.writestr("word/" + name, xml)
            z.writestr("_rels/.rels", parts.root_relationships())
            z.writestr("word/document.xml", document)
            z.writestr("word/styles.xml", parts.styles_xml(self.doc, reference))
            z.writestr("word/numbering.xml", parts.numbering_xml(self.lists))
            z.writestr("word/settings.xml", settings)
            z.writestr("word/footnotes.xml", notes)
            z.writestr("word/_rels/document.xml.rels", parts.relationships(self.rels))
            # las notas tienen sus propias relaciones: las mismas direcciones e iconos, con el mismo número
            z.writestr("word/_rels/footnotes.xml.rels", parts.relationships(self.rels[4:]))
            z.writestr("docProps/core.xml", parts.core_xml(self.doc))
            for data, (_, target) in self.media.items():
                z.writestr(f"word/{target}", data, compress_type=zipfile.ZIP_STORED)


def write_docx(book, chapters, out_path, removed=(), typography=False, replacements=(), breaks=(), progress=None,
               alts=None, include_cover=False, template=None):
    """Exporta el libro como documento Word (.docx) editable. alts: {image_key: descripción} de las ilustraciones;
    include_cover: la portada en la primera página."""
    doc = build_document(book, chapters, removed, breaks, replacements, typography, alts)
    with atomic(out_path) as part:
        from lnc.motor.design.template import clean_template
        _Writer(doc).save(part, include_cover, progress, clean_template(template).get("reference", {}))
    return str(out_path)
