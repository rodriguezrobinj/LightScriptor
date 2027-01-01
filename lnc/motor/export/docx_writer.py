"""ExportDocument a Word (.docx): estilos de verdad, notas al pie, tablas, recuadros, furigana e ilustraciones.

Lo que aquí se escribe lo vuelve a leer convert.docx_input; los nombres de estilo que comparten (OWN_FRAMES,
OWN_TABLES) están en docx_styles. El orden de los elementos de cada propiedad es el del esquema: Word lo exige."""

import base64
from datetime import datetime
import re
import unicodedata
import zipfile
from dataclasses import replace
from itertools import groupby
from pathlib import Path

from lnc.motor.convert.docx_styles import A_NS, OWN_ANCHOR, OWN_BREAK, OWN_ICON, OWN_ORNAMENT, R_NS, W_NS
from lnc.motor.convert.epub_render import _links, _rich, chapter_parts
from lnc.motor.convert.fonts import line_metrics
from lnc.motor.convert.images import _gray, _trim, image_key
from lnc.motor.convert.markup import style_colors
from lnc.motor.convert.svg import trace_svg
from lnc.motor.design.reference import on_paper

from . import docx_parts as parts
from .docx_fonts import font_files
from .docx_model import page_of, pdf_reference, spaced
from .files import atomic, escape
from .inline import parse_inline
from .ir import build_document, image_node
from .nodes import BreakNode, FrameNode, HeadingNode, ImageNode, InlineRun, ListNode, ParagraphNode, TableNode
from .tables import SIDES, default_border

WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
PIC_NS = "http://schemas.openxmlformats.org/drawingml/2006/picture"
EMU = 635  # por vigésima de punto
PIXEL = 9525
MAX_PAGE_TWIPS = 31680  # límite de 22 pulgadas de Word
MAX_IMAGE = 5_040_000, 7_200_000  # 14 × 20 cm
ICON_HEIGHT, BREAK_HEIGHT = 140_000, 220_000  # como la letra; algo más un adorno de separador
_SPACER_P = '<w:p><w:pPr><w:spacing w:before="0" w:after="0" w:line="20" w:lineRule="exact"/></w:pPr></w:p>'


def _new_page(xml):
    """El bloque con su primer párrafo al empezar una página."""
    return re.sub(r"<w:p>(?:(<w:pPr>(?:<w:pStyle [^>]*/>|<w:keepNext/>)*)|)", lambda m: "<w:p>" + (
        f"{m[1]}<w:pageBreakBefore/>" if m[1] else "<w:pPr><w:pageBreakBefore/></w:pPr>"), xml, count=1)


def _props(tag, body):
    return f"<w:{tag}>{body}</w:{tag}>" if body else ""


def _initial_span(text):
    """Cuántos caracteres al principio de text forman la inicial (incluye signos de apertura como «E o —¿Q)."""
    end, found = 0, False
    for i, ch in enumerate(text):
        cat = unicodedata.category(ch)
        if found and not cat.startswith("M"):
            break
        if not ch.isspace() and not cat.startswith("P"):
            found = True
        end = i + 1
        if end >= 3 and found:
            break
    return end if found else 0


def _svg_to_png(svg_text, color=""):
    """Convierte un icono SVG de separador en PNG nítido para incrustarlo en Word; b'' si no se puede."""
    import pymupdf

    if not svg_text:
        return b""
    svg = svg_text.replace('fill="currentColor"', f'fill="{color or "#000000"}"')
    try:
        with pymupdf.open("svg", svg.encode("utf-8")) as doc:
            if not len(doc):
                return b""
            pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(4, 4), alpha=True)
            return pix.tobytes("png")
    except Exception:
        return b""


def _fit_header_text(text, max_chars=72):
    """Recorta una cabecera muy larga con «…» para que no salte a dos renglones."""
    text = " ".join((text or "").split())
    if len(text) <= max_chars:
        return text
    return text[:max_chars - 1].rstrip(" …,.:;—-") + "…"


class _Writer:
    def __init__(self, doc, reference=None, layout=None, book=None):
        self.doc, self.book = doc, book
        reference = reference or {}
        self.ref = spaced(pdf_reference(reference, layout) if layout else reference)
        self.design = self.ref.get("_design")
        self.page, self.margins, self.mirror = page_of(self.ref)
        if layout:
            self.mirror = layout.geometry.mirror_margins
        self.body_pt = self.ref.get("p", {}).get("size", parts.BASE_SIZE / 2)
        self.body_size = max(2, round(self.body_pt * 2)) if self.design else parts.BASE_SIZE
        self.note_size = max(2, round(self.body_size * 0.82)) if self.design else 18
        self.use_endnotes = bool(self.design and self.design["footnote_mode"] == "end" and doc.notes)
        self.first_indent = self.ref.get("p", {}).get("first_indent")
        self.column = self.page[0] - self.margins["left"] - self.margins["right"]
        room = self.page[1] - self.margins["top"] - self.margins["bottom"]
        self.limits = min(MAX_IMAGE[0], self.column * EMU), min(MAX_IMAGE[1], round(room * .9) * EMU)
        self.mark_limits = self.column * EMU, min(8_600_000, round(room * .95) * EMU)
        self.initial = self.alone = self.after_break = False
        self.named = {style.id: style for style in doc.styles}
        self.anchors = {node.anchor: f"{OWN_ANCHOR}{n}" for n, node in enumerate(
            (node for node in doc.nodes if isinstance(node, HeadingNode)), 1)}
        base_rels = ["styles", "numbering", "settings", "footnotes"]
        if self.use_endnotes:
            base_rels.append("endnotes")
        self.rels = [(f"rId{n}", f"{parts.OFFICE}/{kind}", f"{kind}.xml", False)
                     for n, kind in enumerate(base_rels, 1)]
        self.base_rel_count = len(self.rels)
        self.links, self.media = {}, {}  # dirección -> rId; imagen -> (rId, archivo)
        self.lists, self.drawings, self.bookmarks = [], 0, 0
        # Partes de cabecera/pie generadas dinámicamente (se rellenan en save)
        self.extra_files, self.extra_overrides = {}, []
        self.even_headers = any(key.startswith("even_") for key in self.ref if not key.startswith("_"))
        self.diff_first = self._needs_first_page_diff()
        self.chapter_sections = self.diff_first or bool(self.design and self.design["chapter_start"] == "recto")
        self.chapter_header_parts = {}  # (chapter_title, prefix) -> rId
        self.default_refs = self.first_refs = self.front_refs = self.blank_refs = ""
        self.base_page_xml = ""

    def _needs_first_page_diff(self):
        if "opening_page" in self.ref:
            return True
        return any(isinstance(v, dict) and v.get("opening") is False
                   for k, v in self.ref.items() if not k.startswith("_"))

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
            if self.use_endnotes:
                return ('<w:r><w:rPr><w:rStyle w:val="EndnoteReference"/></w:rPr>'
                        f'<w:endnoteReference w:id="{run.footnote_id}"/></w:r>')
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

    def runs(self, runs, size=None, hidden=False, bold=False):
        size = self.body_size if size is None else size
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

    def drawing(self, image, name, limits=None, height=0, strip=None, sheet_box=None, fixed_width=0):
        """<w:r> con la imagen. height: alto fijo; fixed_width: ancho fijo en EMU (proporcional);
        sheet_box: (x_off, y_off, cx, cy) en EMU sobre la hoja; strip: (arriba, alto) en partes de la hoja detrás del texto."""
        known = self.media.get(image.data)
        if known is None:
            target = f"media/image{len(self.media) + 1}.{image.ext}"
            known = self.media[image.data] = (self.relation("image", target), target)
        width, tall = max(1, image.width) * PIXEL, max(1, image.height) * PIXEL
        limits = limits or self.limits
        if fixed_width:
            scale = fixed_width / width
        elif height:
            scale = min(height / tall, limits[0] / width)
        else:
            scale = min(limits[0] / width, limits[1] / tall, 1)
        cx, cy = max(PIXEL, round(width * scale)), max(PIXEL, round(tall * scale))
        opening, closing = f'<wp:inline xmlns:wp="{WP_NS}" distT="0" distB="0" distL="0" distR="0">', "</wp:inline>"
        wrap = ""
        if sheet_box or strip:
            if sheet_box:
                x_off, y_off, cx, cy = sheet_box
                behind = 0
            else:
                x_off, y_off = 0, round(strip[0] * self.page[1] * EMU)
                cx, cy = self.page[0] * EMU, round(strip[1] * self.page[1] * EMU)
                behind = 1
            opening = (f'<wp:anchor xmlns:wp="{WP_NS}" distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="1" '
                       f'behindDoc="{behind}" locked="0" layoutInCell="1" allowOverlap="1"><wp:simplePos x="0" y="0"/>'
                       f'<wp:positionH relativeFrom="page"><wp:posOffset>{x_off}</wp:posOffset></wp:positionH><wp:positionV '
                       f'relativeFrom="page"><wp:posOffset>{y_off}</wp:posOffset></wp:positionV>')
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

    def heading(self, node, in_new_section=False):
        self.bookmarks += 1
        level = min(4, node.level)
        head = self.ref.get("h1", {}) if level == 1 else {}
        self.initial, self.alone = level == 1 and not node.hidden, head.get("alone", False)
        self.after_break = True
        if level == 1 and node.hidden:
            # Título oculto: sin bordes, fondo ni alto para que nunca deje hueco ni cree hoja en blanco.
            runs = self.runs(node.runs, self.body_size, hidden=True)
            return (f'<w:p><w:pPr><w:pStyle w:val="Heading1"/><w:pageBreakBefore w:val="0"/>'
                    '<w:pBdr><w:top w:val="nil"/><w:left w:val="nil"/><w:bottom w:val="nil"/><w:right w:val="nil"/></w:pBdr>'
                    '<w:shd w:val="clear" w:color="auto" w:fill="auto"/>'
                    '<w:spacing w:before="0" w:after="0" w:line="20" w:lineRule="exact"/>'
                    '<w:ind w:left="0" w:right="0" w:firstLine="0"/></w:pPr>'
                    f'<w:bookmarkStart w:id="{self.bookmarks}" w:name="{self.anchors[node.anchor]}"/>'
                    f'{runs}<w:bookmarkEnd w:id="{self.bookmarks}"/></w:p>')
        name = level == 1 and self.ref.get("name")
        h_size = (round(head["size"] * 2) if "size" in head else
                  round(self.ref.get("h2", {}).get("size", parts.HEADING_SIZES[level] / 2) * 2) if level == 2 else
                  parts.HEADING_SIZES[level])
        text = (name and self.two_lines(node, head, name)) or self.runs(node.runs, h_size, False)
        after_orn = self.ref.get("_after_ornament") if level == 1 else None
        ppr_extra = ""
        if in_new_section and level == 1:
            ppr_extra += '<w:pageBreakBefore w:val="0"/>'
        if after_orn:
            ppr_extra += '<w:spacing w:after="40"/>'
        out = (f'<w:p><w:pPr><w:pStyle w:val="Heading{level}"/>{ppr_extra}</w:pPr>'
               f'<w:bookmarkStart w:id="{self.bookmarks}" w:name="{self.anchors[node.anchor]}"/>'
               f'{text}<w:bookmarkEnd w:id="{self.bookmarks}"/></w:p>')
        if level == 1 and "ornament" in self.ref:
            rule = self.mark(self.ref["ornament"], OWN_ORNAMENT, "<w:keepNext/>")
            if not self.ref["ornament"].get("above"):
                return out + rule
            # la página la empieza él, y el título va en la misma
            if in_new_section:
                return rule + out
            return _new_page(rule) + out.replace('<w:pStyle w:val="Heading1"/>', '<w:pStyle w:val="Heading1"/><w:pageBreakBefore w:val="0"/>', 1)
        if after_orn:
            return out + self.after_ornament(after_orn, head)
        return out

    def after_ornament(self, spec, head):
        """Adorno posterior de h1::after (Línea corta, Ornamentado o plantilla): estilo AdornoTitulo (ignorado al reabrir)."""
        align = parts.JUSTIFY.get(spec.get("align", "center"), "center")
        after_twips = max(80, round(head.get("space_after", 14) * 20))
        color = (spec.get("color") or "#888888").lstrip("#")
        if spec["kind"] == "line":
            gap = round(self.column * 0.34)
            left, right = (0, round(self.column * 0.68)) if align == "left" else (round(self.column * 0.68), 0) if align == "right" else (gap, gap)
            return (f'<w:p><w:pPr><w:pStyle w:val="{parts.ORNAMENT_STYLE_ID}"/><w:keepNext/>'
                    f'<w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1" w:color="{color}"/></w:pBdr>'
                    f'<w:spacing w:before="80" w:after="{after_twips}" w:line="60" w:lineRule="exact"/>'
                    f'<w:ind w:left="{left}" w:right="{right}" w:firstLine="0"/></w:pPr></w:p>')
        size = spec.get("base_size", 14) * spec.get("scale", 0.7)
        run_look = {"bold": False, "italic": False, "size": size, "color": "#" + color,
                    "tracking": spec.get("tracking", 0)}
        return (f'<w:p><w:pPr><w:pStyle w:val="{parts.ORNAMENT_STYLE_ID}"/><w:keepNext/>'
                f'<w:spacing w:before="60" w:after="{after_twips}"/><w:ind w:firstLine="0"/><w:jc w:val="{align}"/></w:pPr>'
                f'<w:r>{_props("rPr", parts.reference_run(run_look))}<w:t>{escape(spec["text"])}</w:t></w:r></w:p>')

    def mark(self, row, name, before=""):
        """Un párrafo con el dibujo o el texto de una fila de la plantilla: su separador o el adorno de sus títulos."""
        if "image" in row:
            content = self.drawing(image_node(base64.b64decode(row["image"])), name, self.mark_limits,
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
        num_text, _, name_text, kind = found
        write = lambda text, row, extra="": (
            f'<w:r>{_props("rPr", parts.reference_run(row) + extra)}<w:t xml:space="preserve">{escape(text)}</w:t></w:r>')
        num_row = self.ref.get("_num")
        name_row = dict(name)
        if kind == "name long" and "long_size" in name_row:
            name_row["size"] = name_row["long_size"]
        name_look = {"bold": False, "italic": False, "caps": False, "small_caps": False, "color": "#000000", **on_paper(name_row)}
        if num_row and num_row.get("hidden"):
            return write(num_text + ": ", {"bold": False, "italic": False}, "<w:vanish/>") + write(name_text, name_look)
        if num_row is not None:
            num_look = {"bold": False, "italic": False, "caps": False, "small_caps": False,
                        "color": head.get("color", "#000000"), **on_paper(num_row)}
        else:
            num_look = {}
        return write(num_text + ":" * head.get("colon", False), num_look) + "<w:r><w:br/></w:r>" + write(name_text, name_look)

    def drop_cap(self, node):
        """La inicial de un capítulo en su marco, como la escribe Word, y el párrafo sin ella."""
        cap, body, first = self.ref["cap"], self.ref["p"], node.runs[0]
        cut = _initial_span(first.text)
        if not cut:
            return ""
        lines = max(2, cap["lines"])
        # la última línea, sin su hueco de abajo: si sobra algo, Word aparta también la siguiente
        leading = body.get("leading", 1.2)
        tall = round(((lines - 1) * leading + min(leading, 1.15)) * body.get("size", 11) * 20)
        letter = f'<w:r>{_props("rPr", parts.reference_run(on_paper(cap)))}<w:t>{escape(first.text[:cut])}</w:t></w:r>'
        node.runs[0] = replace(first, text=first.text[cut:])
        node.indent = 0
        return (f'<w:p><w:pPr><w:keepNext/><w:framePr w:dropCap="drop" w:lines="{lines}" w:wrap="around" w:vAnchor="text" '
                f'w:hAnchor="text"/><w:spacing w:before="0" w:after="0" w:line="{tall}" w:lineRule="exact"/><w:ind w:firstLine="0"/>'
                f'<w:textAlignment w:val="baseline"/></w:pPr>{letter}</w:p>')

    def opening(self, node):
        """Un párrafo suelto del texto: el que sigue al título de su capítulo puede llevar letra capital."""
        first, start = node.runs[0] if node.runs else None, ""
        if self.initial and "cap" in self.ref and "size" in self.ref["cap"] and first and _initial_span(first.text) and not node.style_id:
            start = self.drop_cap(node)
        return start + self.paragraph(node)

    def paragraph(self, node, style="", before_spacing="", bold=False):
        """before_spacing: lo que el esquema pide antes de la separación (numeración, bordes, fondo)."""
        named = self.named.get(node.style_id)
        style = style or (named.id if named else "Cita" if node.quote else "")
        size = parts.named_size(named, self.body_size) if named else self.body_size
        ppr = f'<w:pStyle w:val="{style}"/>' if style else ""
        ppr += before_spacing + parts.spacing(node.space_before, node.space_after, size * 10)
        indent = node.indent
        if indent is None and not style:
            if node.align in ("center", "right") and self.ref.get("p", {}).get("indent"):
                indent = 0
            elif self.after_break and self.first_indent is not None:
                indent = self.first_indent / max(1, self.body_pt)
        ppr += parts.first_line(indent, size * 10)
        ppr += f'<w:jc w:val="{parts.JUSTIFY[node.align]}"/>' if node.align in parts.JUSTIFY else ""
        self.after_break = False
        return f"<w:p>{_props('pPr', ppr)}{self.runs(node.runs, size, bold=bold)}</w:p>"

    def frame(self, node):
        self.after_break = False
        colors = style_colors(node.style_raw)
        override = self.design["frames"].get(node.kind) if self.design else None
        own = parts.frame_look(node.kind, colors, node.border, override) if node.border or colors else ""
        style = parts.style_id(parts.FRAME_NAMES[node.kind])
        out = []
        for paragraph in node.paragraphs:
            if color := colors.get("texto"):
                for run in paragraph.runs:
                    run.color = run.color or color
            out.append(self.paragraph(paragraph, style, own))
        return "".join(out)

    def list(self, node):
        self.after_break = False
        self.lists.append(node.style)
        number = f'<w:numPr><w:ilvl w:val="0"/><w:numId w:val="{len(self.lists)}"/></w:numPr>'
        return "".join(self.paragraph(item, "ListParagraph", number) for item in node.items)

    def scene_break(self, node):
        self.after_break = True
        sep = self.design["separator"] if self.design else ""
        model = self.ref.get("break")
        if model and (node.image or node.text) and sep in ("", "Según el estilo"):
            return self.mark(model, OWN_BREAK)
        if not node.image and not node.text:
            return ('<w:p><w:pPr><w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1" w:color="999999"/></w:pBdr>'
                    '<w:ind w:firstLine="0"/></w:pPr></w:p>')
        if sep:
            color = self.design["separator_color"]
            em_twips = round(self.body_pt * 20)
            if sep == "Línea":
                side = round(self.column * 0.33)
                line_col = (color or "#999999").lstrip("#")
                return (f'<w:p><w:pPr><w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1" w:color="{line_col}"/></w:pBdr>'
                        f'<w:spacing w:before="{round(em_twips * 1.2)}" w:after="{round(em_twips * 1.2)}" w:line="60" w:lineRule="exact"/>'
                        f'<w:ind w:left="{side}" w:right="{side}" w:firstLine="0"/></w:pPr></w:p>')
            if sep == "Espacio en blanco":
                return f'<w:p><w:pPr><w:spacing w:before="{round(em_twips * 1.5)}" w:after="0" w:line="20" w:lineRule="exact"/><w:ind w:firstLine="0"/></w:pPr></w:p>'
            if sep == "Icono propio" and self.design["separator_icon"]:
                if png := _svg_to_png(self.design["separator_icon"], color):
                    content = self.drawing(image_node(png, "* * *"), OWN_BREAK, height=BREAK_HEIGHT)
                    return f'<w:p><w:pPr><w:spacing w:before="{em_twips}" w:after="{em_twips}"/><w:ind w:firstLine="0"/><w:jc w:val="center"/></w:pPr>{content}</w:p>'
                sep = "Según el estilo"
            if sep == "Icono del original" and node.image:
                if color and (svg := trace_svg(node.image)) and (png := _svg_to_png(svg, color)):
                    content = self.drawing(image_node(png, "* * *"), OWN_BREAK, height=BREAK_HEIGHT)
                else:
                    content = self.drawing(node.image, OWN_BREAK, height=BREAK_HEIGHT)
                return f'<w:p><w:pPr><w:spacing w:before="{em_twips}" w:after="{em_twips}"/><w:ind w:firstLine="0"/><w:jc w:val="center"/></w:pPr>{content}</w:p>'
            if sep == "Imagen del original" and node.image:
                content = self.drawing(node.image, OWN_BREAK, height=BREAK_HEIGHT)
                return f'<w:p><w:pPr><w:spacing w:before="{em_twips}" w:after="{em_twips}"/><w:ind w:firstLine="0"/><w:jc w:val="center"/></w:pPr>{content}</w:p>'
            symbol = (node.text if sep in ("Icono del original", "Imagen del original") and node.text
                      else self.design["separator_default"] if sep in ("Según el estilo", "Icono del original", "Imagen del original")
                      else sep)
            look = {"size": self.design["brk_size"], "tracking": self.design["brk_tracking"]}
            if color:
                look["color"] = color
            return (f'<w:p><w:pPr><w:spacing w:before="{em_twips}" w:after="{em_twips}"/><w:ind w:firstLine="0"/><w:jc w:val="center"/></w:pPr>'
                    f'<w:r>{_props("rPr", parts.reference_run(look))}<w:t>{escape(symbol)}</w:t></w:r></w:p>')
        content = (self.drawing(node.image, OWN_BREAK, height=BREAK_HEIGHT) if node.image
                   else self.runs([InlineRun(node.text)]))
        return f'<w:p><w:pPr><w:spacing w:before="160" w:after="160"/><w:ind w:firstLine="0"/><w:jc w:val="center"/></w:pPr>{content}</w:p>'

    def table(self, node):
        self.after_break = False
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

    # Páginas de lámina y preliminares

    def _processed_image(self, node, is_cover):
        if is_cover or not self.design or node.ext == "gif":
            return node
        data = node.data
        changed = False
        if self.design["trim"]:
            trimmed = _trim(data)
            if trimmed is not data:
                data, changed = trimmed, True
        if self.design["gray"]:
            gray = _gray(data)
            if gray is not data:
                data, changed = gray, True
        return image_node(data, node.alt, node.caption, node.align) if changed else node

    def picture_sheet(self, node, name, is_cover=False):
        """Como picture_page del PDF: el ancho manda (y en modo impresión con espejo mantiene la hoja uniforme)."""
        node = self._processed_image(node, is_cover)
        width = self.page[0]
        if self.mirror:
            page_h = self.page[1]
            scale = min(width / max(1, node.width), page_h / max(1, node.height))
            cx = max(PIXEL, round(node.width * scale * EMU))
            cy = max(PIXEL, round(node.height * scale * EMU))
            x_off = max(0, round((width * EMU - cx) / 2))
            y_off = max(0, round((page_h * EMU - cy) / 2))
        else:
            natural_h = max(1, round(width * node.height / max(1, node.width)))
            if natural_h <= MAX_PAGE_TWIPS:
                page_h = natural_h
                x_off, y_off, cx, cy = 0, 0, width * EMU, natural_h * EMU
            else:
                page_h = MAX_PAGE_TWIPS
                scale = MAX_PAGE_TWIPS / natural_h
                cx, cy = max(PIXEL, round(width * scale * EMU)), MAX_PAGE_TWIPS * EMU
                x_off, y_off = max(0, round((width * EMU - cx) / 2)), 0
        drawing = self.drawing(node, name, sheet_box=(x_off, y_off, cx, cy))
        paragraph = ('<w:p><w:pPr><w:spacing w:before="0" w:after="0" w:line="20" w:lineRule="exact"/>'
                     f'<w:ind w:firstLine="0"/></w:pPr>{drawing}</w:p>')
        orient = ' w:orient="landscape"' if width > page_h else ""
        section = (f'<w:sectPr>{self.blank_refs}<w:pgSz w:w="{width}" w:h="{page_h}"{orient}/>'
                   '<w:pgMar w:top="0" w:right="0" w:bottom="0" w:left="0" w:header="0" w:footer="0" w:gutter="0"/>'
                   '<w:titlePg/></w:sectPr>')
        return paragraph, section

    def _synopsis_section(self):
        lines = _rich(self.doc.description)
        if not lines:
            return None
        out = ['<w:p><w:pPr><w:pStyle w:val="FrontTitle"/></w:pPr><w:r><w:t>Sinopsis</w:t></w:r></w:p>']
        for line in lines:
            for runs, _ in parse_inline(line, lambda _: 0, []):
                out.append(self.paragraph(ParagraphNode(runs)))
        return "".join(out), self.sect_pr("front")

    def _credits_sections(self):
        if not self.book:
            return
        book = self.book
        title_img = self.design["title_image"]
        if title_img:
            data = next((b.image for b in book.blocks if b.kind == "image" and b.image and image_key(b.image) == title_img), b"")
            if data:
                yield self.picture_sheet(image_node(data), "Ilustración de título")
        em = self.body_pt
        out = []
        title_sz = round(em * 1.6 * 2)
        sub_sz = round(em * 1.6 * 0.7 * 2)
        title_runs = f'<w:r><w:rPr><w:b/><w:sz w:val="{title_sz}"/><w:szCs w:val="{title_sz}"/></w:rPr><w:t>{escape(book.title)}</w:t></w:r>'
        if getattr(book, "subtitle", "").strip():
            title_runs += (f'<w:r><w:br/></w:r><w:r><w:rPr><w:sz w:val="{sub_sz}"/><w:szCs w:val="{sub_sz}"/></w:rPr>'
                           f'<w:t>{escape(book.subtitle.strip())}</w:t></w:r>')
        out.append(f'<w:p><w:pPr><w:spacing w:before="{round(em * 1.5 * 20)}" w:after="{round(em * 0.3 * 20)}"/>'
                   f'<w:ind w:firstLine="0"/><w:jc w:val="center"/></w:pPr>{title_runs}</w:p>')
        vol_sz = round(em * 1.15 * 2)
        vol_runs = ""
        if book.volume:
            vol_runs += f'<w:r><w:rPr><w:sz w:val="{vol_sz}"/></w:rPr><w:t>Volumen {escape(book.volume)}</w:t></w:r><w:r><w:br/></w:r>'
        kind = getattr(book, "book_type", "").strip() or "Novela ligera"
        vol_runs += f'<w:r><w:rPr><w:sz w:val="{round(em * 0.95 * 2)}"/></w:rPr><w:t>[{escape(kind)}]</w:t></w:r>'
        out.append(f'<w:p><w:pPr><w:spacing w:before="0" w:after="{round(em * 1.5 * 20)}"/>'
                   f'<w:ind w:firstLine="0"/><w:jc w:val="center"/></w:pPr>{vol_runs}</w:p>')
        serie = f"{book.series}, volumen {book.volume}" if book.series and book.volume else book.series
        def person_runs(name, native):
            if not name.strip():
                return ""
            if native.strip():
                return self.run(InlineRun(native.strip(), ruby=(native.strip(), name.strip())), self.body_size, False, False)
            return f'<w:r><w:t xml:space="preserve">{escape(name.strip())}</w:t></w:r>'
        groups = [
            [("Autor", person_runs(book.author, getattr(book, "author_native", ""))),
             ("Ilustraciones", person_runs(getattr(book, "illustrator", ""), getattr(book, "illustrator_native", "")))],
            [("Título original", escape(getattr(book, "original_title", "").strip())),
             ("Serie", escape(serie.strip()))],
            [("Traducción intermedia", escape(getattr(book, "relay", "").strip())),
             ("Traducción", escape(book.translator.strip())),
             ("Corrección", escape(getattr(book, "proofreader", "").strip())),
             ("Edición", escape(getattr(book, "editor", "").strip()))],
            [("Maquetación", escape(getattr(book, "epub_by", "").strip())),
             ("Grupo", escape(getattr(book, "publisher", "").strip())),
             ("Distribuye", escape(getattr(book, "distributor", "").strip()))],
        ]
        for group in groups:
            rows = [(label, val) for label, val in group if val]
            for i, (label, val) in enumerate(rows):
                before = round(em * 20) if i == 0 else round(em * 0.2 * 20)
                val_xml = val if val.startswith("<w:r") else f'<w:r><w:t xml:space="preserve">{val}</w:t></w:r>'
                out.append(f'<w:p><w:pPr><w:spacing w:before="{before}" w:after="{round(em * 0.2 * 20)}"/>'
                           f'<w:ind w:firstLine="0"/><w:jc w:val="center"/></w:pPr>'
                           f'<w:r><w:rPr><w:b/></w:rPr><w:t xml:space="preserve">{escape(label)}: </w:t></w:r>{val_xml}</w:p>')
        link_rows = _links(getattr(book, "links", ""))
        for i, (label, url) in enumerate(link_rows):
            before = round(em * 20) if i == 0 else round(em * 0.2 * 20)
            content = self.runs([InlineRun(label, href=url)]) if url else f'<w:r><w:t>{escape(label)}</w:t></w:r>'
            out.append(f'<w:p><w:pPr><w:spacing w:before="{before}" w:after="{round(em * 0.2 * 20)}"/>'
                       f'<w:ind w:firstLine="0"/><w:jc w:val="center"/></w:pPr>{content}</w:p>')
        dates = ([("Última corrección", getattr(book, "revised", "").strip())] if getattr(book, "revised", "").strip() else [])
        dates.append(("", f"Documento creado el {datetime.now():%d/%m/%Y}"))
        for i, (label, val) in enumerate(dates):
            before = round(em * 20) if i == 0 else round(em * 0.2 * 20)
            prefix = f'<w:r><w:rPr><w:b/></w:rPr><w:t xml:space="preserve">{escape(label)}: </w:t></w:r>' if label else ""
            out.append(f'<w:p><w:pPr><w:spacing w:before="{before}" w:after="{round(em * 0.2 * 20)}"/>'
                       f'<w:ind w:firstLine="0"/><w:jc w:val="center"/></w:pPr>{prefix}<w:r><w:t>{escape(val)}</w:t></w:r></w:p>')
        yield "".join(out), self.sect_pr("front")

    def _logo_section(self):
        logo_path = self.design["logo"]
        if not logo_path or not Path(logo_path).is_file():
            return None
        try:
            data = Path(logo_path).read_bytes()
        except OSError:
            return None
        if not (data[:4] == b"\x89PNG" or data[:3] == b"\xff\xd8\xff"):
            return None
        node = image_node(data, "Logo")
        top_space = round(self.page[1] * 0.28)
        drawing = self.drawing(node, "Logo", fixed_width=round(self.column * 0.54 * EMU))
        p = f'<w:p><w:pPr><w:spacing w:before="{top_space}" w:after="0"/><w:ind w:firstLine="0"/><w:jc w:val="center"/></w:pPr>{drawing}</w:p>'
        return p, self.sect_pr("front")

    def _toc_section(self):
        headings = [n for n in self.doc.nodes if isinstance(n, HeadingNode)
                    and (n.level == 1 or (self.design["toc_subtitles"] and n.level == 2))]
        if not any(n.level == 1 for n in headings):
            return None
        toc_style = self.design["toc_style"]
        h_align = self.design["toc_heading_align"]
        align_val = ("left" if h_align == "Izquierda" else "center" if h_align == "Centrado"
                     else "center" if toc_style in ("Clásico", "Novela ligera", "Editorial") else "left")
        out = [f'<w:p><w:pPr><w:pStyle w:val="TOCHeading"/><w:jc w:val="{align_val}"/></w:pPr>'
               f'<w:r><w:t>{escape(self.design["toc_title"])}</w:t></w:r></w:p>']
        sub_style = self.design["toc_sub_style"]
        sub_layout = self.design["toc_sub_layout"]
        for node in headings:
            bm = self.anchors[node.anchor]
            is_sub = node.level > 1
            st_id = "TOC2" if is_sub else "TOC1"
            ppr_extra = ""
            rpr_extra = ""
            if not is_sub:
                if toc_style == "Editorial":
                    rpr_extra += "<w:b/>"
                elif toc_style == "Con líneas":
                    ppr_extra += '<w:pBdr><w:bottom w:val="single" w:sz="4" w:space="4" w:color="cccccc"/></w:pBdr>'
                elif toc_style == "Tarjetas":
                    ppr_extra += '<w:pBdr><w:left w:val="single" w:sz="18" w:space="6" w:color="888888"/></w:pBdr><w:shd w:val="clear" w:color="auto" w:fill="f5f5f5"/>'
            else:
                if toc_style in ("Clásico", "Con líneas") and sub_layout == "Según el diseño":
                    ppr_extra += '<w:pBdr><w:left w:val="single" w:sz="4" w:space="6" w:color="999999"/></w:pBdr>'
                if sub_style in ("Cursiva", "Cursiva y tenue") or (sub_style == "Según el diseño" and toc_style in ("Novela ligera", "Editorial")):
                    rpr_extra += "<w:i/>"
                if sub_style in ("Tenue (gris)", "Cursiva y tenue") or (sub_style == "Según el diseño" and toc_style in ("Numerado", "Minimalista", "Compacto")):
                    rpr_extra += '<w:color w:val="666666"/>'
            prefix = ("— " if sub_layout == "Con raya (—)" else "• " if sub_layout == "Con viñeta (•)" else "") if is_sub else ""
            rpr = _props("rPr", rpr_extra)
            page_field = (f'<w:r>{rpr}<w:fldChar w:fldCharType="begin"/></w:r>'
                          f'<w:r>{rpr}<w:instrText xml:space="preserve"> PAGEREF {bm} \\h </w:instrText></w:r>'
                          f'<w:r>{rpr}<w:fldChar w:fldCharType="separate"/></w:r>'
                          f'<w:r>{rpr}<w:t>1</w:t></w:r>'
                          f'<w:r>{rpr}<w:fldChar w:fldCharType="end"/></w:r>')
            out.append(
                f'<w:p><w:pPr><w:pStyle w:val="{st_id}"/>{ppr_extra}'
                f'<w:tabs><w:tab w:val="right" w:leader="dot" w:pos="{self.column}"/></w:tabs></w:pPr>'
                f'<w:hyperlink w:anchor="{bm}"><w:r>{rpr}<w:t xml:space="preserve">{escape(prefix + node.text)}</w:t></w:r>'
                f'<w:r>{rpr}<w:tab/></w:r>{page_field}</w:hyperlink></w:p>')
        return "".join(out), self.sect_pr("front")

    # Secciones y cuerpo

    def _chapter_header_refs(self, chapter_title):
        """Referencias de cabecera/pie para una sección de capítulo con título limpio en una sola línea."""
        if not chapter_title or not self.chapter_sections:
            return self.default_refs
        needs_override = any("{chapter}" in (self.ref.get(p + k, self.ref.get(k)) or {}).get("text", "")
                             for p in ("", "even_")[:1 + self.even_headers] for k in ("header", "header2", "header3"))
        if not needs_override:
            return self.default_refs
        refs = self.default_refs
        for prefix, variant in (("", "default"), ("even_", "even"))[:1 + self.even_headers]:
            keys = ("header", "header2", "header3")
            rows = [row for key in keys if (row := self.ref.get(prefix + key, self.ref.get(key)))]
            if not any("{chapter}" in (row.get("text") or "") for row in rows):
                continue
            cache_key = (chapter_title, prefix)
            rid = self.chapter_header_parts.get(cache_key)
            if rid is None:
                idx = len(self.chapter_header_parts) + 1
                name = f"{prefix}header_ch{idx}.xml"
                rid = self.relation("header", name)
                self.chapter_header_parts[cache_key] = rid
                self.extra_overrides.append((name, "header"))
                self.extra_files[name] = self._build_band_part(rows, "header", "hdr", prefix, chapter_title=chapter_title, part_name=name)
            refs = re.sub(rf'<w:headerReference w:type="{variant}" r:id="[^"]+"/>',
                          f'<w:headerReference w:type="{variant}" r:id="{rid}"/>', refs, count=1)
        return refs

    def sect_pr(self, kind="normal", chapter_title="", recto=False):
        """<w:sectPr> en orden estricto del esquema: headerRef, footerRef, type, pgSz, pgMar, titlePg."""
        if kind == "front":
            refs = self.front_refs
            title_pg = ""
        elif kind == "chapter":
            refs = self._chapter_header_refs(chapter_title) + self.first_refs
            title_pg = "<w:titlePg/>" if self.diff_first else ""
        else:
            refs = self._chapter_header_refs(chapter_title)
            title_pg = ""
        sec_type = '<w:type w:val="oddPage"/>' if (kind == "chapter" and recto) else ""
        return f"<w:sectPr>{refs}{sec_type}{self.base_page_xml}{title_pg}</w:sectPr>"

    def sections(self, include_cover, progress):
        """Cada lámina forma una sección sin franjas; los capítulos abren sección propia si su cabecera/apertura lo pide."""
        draw = {HeadingNode: self.heading, ParagraphNode: self.opening, FrameNode: self.frame, ListNode: self.list,
                TableNode: self.table, BreakNode: self.scene_break}
        nodes, out = self.doc.nodes, []
        recto = bool(self.design and self.design["chapter_start"] == "recto")

        # 1. Portada
        if include_cover and self.doc.cover:
            yield self.picture_sheet(self.doc.cover, "Portada", is_cover=True)

        # 2. Sinopsis (antes de las láminas preliminares, igual que write_epub)
        if self.design and self.design["synopsis"]:
            if syn := self._synopsis_section():
                yield syn

        # 3. Ilustraciones iniciales (si hay bloques de imagen antes del primer capítulo)
        first_ch = next((i for i, n in enumerate(nodes) if isinstance(n, HeadingNode) and n.level == 1), len(nodes))
        front_only_imgs = bool(first_ch and all(isinstance(n, ImageNode) for n in nodes[:first_ch]))
        start_idx = 0
        if front_only_imgs:
            for node in nodes[:first_ch]:
                yield self.picture_sheet(node, f"Ilustración {self.drawings + 1}")
            start_idx = first_ch

        # 4. Página de título / Créditos, Logo y Contenido (en el mismo orden que write_epub)
        if self.design:
            if self.design["credits"]:
                yield from self._credits_sections()
            if self.design["logo"]:
                if logo_sec := self._logo_section():
                    yield logo_sec
            if self.design["contents"]:
                if toc_sec := self._toc_section():
                    yield toc_sec

        # 5. Cuerpo del libro
        sec_kind = "front" if (self.design and first_ch > start_idx) else "normal"
        cur_chapter = ""
        for n in range(start_idx + 1, len(nodes) + 1):
            node = nodes[n - 1]
            jump, self.alone = self.alone, False
            if isinstance(node, ImageNode):
                # El marcador del título oculto pertenece a la lámina, sin una página vacía delante.
                title = ""
                if n > start_idx + 1 and isinstance(nodes[n - 2], HeadingNode) and nodes[n - 2].hidden:
                    title = out.pop()
                    if nodes[n - 2].level == 1:
                        cur_chapter = nodes[n - 2].text
                if out:
                    yield "".join(out), self.sect_pr(sec_kind, cur_chapter, recto)
                    out = []
                    sec_kind = "normal"
                picture, section = self.picture_sheet(node, f"Ilustración {self.drawings + 1}")
                yield title + picture, section
                self.after_break = True
                if node.caption:
                    side = node.align if node.align in ("left", "right") else "center"
                    out.append(self.paragraph(ParagraphNode([InlineRun(node.caption)], side)))
            elif isinstance(node, HeadingNode) and node.level == 1:
                starts_section = self.chapter_sections and not node.hidden
                if starts_section:
                    if out:
                        yield "".join(out), self.sect_pr(sec_kind, cur_chapter, recto)
                        out = []
                    sec_kind = "chapter"
                elif sec_kind == "front":
                    if out:
                        yield "".join(out), self.sect_pr("front", "", False)
                        out = []
                    sec_kind = "normal"
                cur_chapter = node.text
                out.append(self.heading(node, in_new_section=starts_section))
            else:
                xml = draw[type(node)](node)
                if jump and out and not xml.startswith("<w:p><w:pPr><w:keepNext/><w:pageBreakBefore/>"):
                    xml = _new_page(xml)
                out.append(xml)
                if isinstance(node, TableNode) and (n == len(nodes) or isinstance(nodes[n], (TableNode, ImageNode))):
                    out.append(_SPACER_P)
            if not isinstance(node, HeadingNode):
                self.initial = False
            if progress and (n % 50 == 0 or n == len(nodes)):
                progress(n, len(nodes))
        if out:
            yield "".join(out), self.sect_pr(sec_kind, cur_chapter, recto)

    def body(self, include_cover, progress):
        # Salvo la última, cada sección se cierra en las propiedades de su último párrafo (nunca dentro de una tabla).
        chunks = []
        previous, section = "", self.sect_pr("normal")
        for content, current in self.sections(include_cover, progress):
            if previous:
                if previous.endswith("</w:tbl>"):
                    previous += _SPACER_P
                prefix, _, last = previous.rpartition("<w:p>")
                if last.startswith("<w:pPr>"):
                    last = last.replace("</w:pPr>", section + "</w:pPr>", 1)
                else:
                    last = f"<w:pPr>{section}</w:pPr>" + last
                chunks.append(prefix + "<w:p>" + last)
            previous, section = content, current
        return "".join(chunks) + previous + section

    def _build_band_part(self, rows, kind, tag, prefix, sheet="", chapter_title=None, part_name=""):
        picture, used, first = "", [], rows[0] if rows else {}
        for data, tall in ((sheet, 1), (first.get("image"), first.get("depth"))):
            if data:
                image = image_node(base64.b64decode(data))
                picture += (self.drawing(image, kind, strip=(0 if kind == "header" else 1 - tall, tall)) if tall
                            else self.drawing(image, kind, limits=(2000000, 340000)))
                image_id, target = self.media[image.data]
                used.append((image_id, f"{parts.OFFICE}/image", target, False))
        if used and part_name:
            self.extra_files[f"_rels/{part_name}.rels"] = parts.relationships(dict.fromkeys(used))
        side = first.get("image_align", "left")
        return (f'{parts.XML}<w:{tag} xmlns:w="{W_NS}" xmlns:r="{R_NS}">{self.band_lines(rows, kind, chapter_title)}'
                f'<w:p><w:pPr><w:spacing w:after="0"/><w:jc w:val="{side}"/></w:pPr>{picture}</w:p></w:{tag}>')

    def page_parts(self, ref):
        """Prepara cabeceras y pies por defecto, pares, de apertura de capítulo, preliminares y en blanco (láminas)."""
        even = self.even_headers
        default_refs, first_refs, front_refs = "", "", ""
        has_header = has_footer = False

        for kind, tag in (("header", "hdr"), ("footer", "ftr")):
            for prefix, variant in (("", "default"), ("even_", "even"))[:1 + even]:
                keys = (kind, kind + "2", kind + "3") + ("folio",) * (kind == "footer")
                rows = [row for key in keys if (row := ref.get(prefix + key, ref.get(key)))]
                sheet = ref.get(prefix + "page", ref.get("page", {})).get("image") if kind == "header" else ""
                if not rows and not sheet:
                    continue
                name = prefix + kind + ".xml"
                rid = self.relation(kind, name)
                ref_xml = f'<w:{kind}Reference w:type="{variant}" r:id="{rid}"/>'
                default_refs += ref_xml
                if kind == "footer" or (self.design and self.design["has_ref_header"]):
                    front_refs += ref_xml
                if kind == "header":
                    has_header = True
                else:
                    has_footer = True
                self.extra_overrides.append((name, kind))
                self.extra_files[name] = self._build_band_part(rows, kind, tag, prefix, sheet=sheet, part_name=name)

        # Partes vacías para desvincular láminas y aperturas de capítulo sin cabecera
        blank_hdr = blank_ftr = ""
        if has_header or self.diff_first:
            blank_hdr = self.relation("header", "blank_header.xml")
            self.extra_overrides.append(("blank_header.xml", "header"))
            self.extra_files["blank_header.xml"] = f'{parts.XML}<w:hdr xmlns:w="{W_NS}">{_SPACER_P}</w:hdr>'
        if has_footer:
            blank_ftr = self.relation("footer", "blank_footer.xml")
            self.extra_overrides.append(("blank_footer.xml", "footer"))
            self.extra_files["blank_footer.xml"] = f'{parts.XML}<w:ftr xmlns:w="{W_NS}">{_SPACER_P}</w:ftr>'

        if has_header and not (self.design and self.design["has_ref_header"]):
            for prefix, variant in (("", "default"), ("even_", "even"))[:1 + even]:
                # En preliminares no va la cabecera corriente, pero sí el folio si está en «Arriba al exterior»
                folio_row = ref.get(prefix + "header3", ref.get("header3"))
                if folio_row:
                    fname = f"{prefix}front_header.xml"
                    frid = self.relation("header", fname)
                    self.extra_overrides.append((fname, "header"))
                    self.extra_files[fname] = self._build_band_part([folio_row], "header", "hdr", prefix, part_name=fname)
                    front_refs = f'<w:headerReference w:type="{variant}" r:id="{frid}"/>' + front_refs
                else:
                    front_refs = f'<w:headerReference w:type="{variant}" r:id="{blank_hdr}"/>' + front_refs

        if self.diff_first:
            for kind, tag, blank_id in (("header", "hdr", blank_hdr), ("footer", "ftr", blank_ftr)):
                keys = (kind, kind + "2", kind + "3") + ("folio",) * (kind == "footer")
                rows = [row for key in keys if (row := ref.get(key)) and row.get("opening") is not False]
                page_bg = ref.get("page") or {}
                sheet = (ref.get("opening_page") or (page_bg if page_bg.get("opening") is not False else {})).get("image", "") if kind == "header" else ""
                if rows or sheet:
                    name = f"first_{kind}.xml"
                    rid = self.relation(kind, name)
                    first_refs += f'<w:{kind}Reference w:type="first" r:id="{rid}"/>'
                    self.extra_overrides.append((name, kind))
                    self.extra_files[name] = self._build_band_part(rows, kind, tag, "", sheet=sheet, part_name=name)
                elif blank_id:
                    first_refs += f'<w:{kind}Reference w:type="first" r:id="{blank_id}"/>'

        blank_refs = ""
        if blank_hdr:
            blank_refs += f'<w:headerReference w:type="default" r:id="{blank_hdr}"/><w:headerReference w:type="first" r:id="{blank_hdr}"/>'
            if even:
                blank_refs += f'<w:headerReference w:type="even" r:id="{blank_hdr}"/>'
        if blank_ftr:
            blank_refs += f'<w:footerReference w:type="default" r:id="{blank_ftr}"/><w:footerReference w:type="first" r:id="{blank_ftr}"/>'
            if even:
                blank_refs += f'<w:footerReference w:type="even" r:id="{blank_ftr}"/>'

        self.default_refs, self.first_refs, self.front_refs, self.blank_refs = default_refs, first_refs, front_refs, blank_refs

    def band_lines(self, rows, kind, chapter_title=None):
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
            rule = ('<w:pBdr><w:bottom w:val="single" w:sz="4" w:space="3" w:color="999999"/></w:pBdr>'
                    if kind == "header" and any(r.get("rule") is True for r in line) else "")
            out += (f'<w:p><w:pPr><w:framePr w:w="{self.page[0]}" w:wrap="around" w:vAnchor="page" w:hAnchor="page" w:x="1" w:y="{top}"/>'
                    f'{rule}<w:tabs>{tabs}</w:tabs><w:spacing w:before="0" w:after="0" w:line="240" w:lineRule="auto"/>'
                    '<w:ind w:firstLine="0"/><w:jc w:val="left"/></w:pPr>'
                    + "".join("<w:r><w:tab/></w:r>" + self.band_text(r, chapter_title) for r in line) + "</w:p>")
        return out

    def band_text(self, row, chapter_title=None):
        fields = {"{page}": "PAGE", "{pages}": "NUMPAGES", "{chapter}": "STYLEREF 1", "{title}": "TITLE", "{author}": "AUTHOR"}
        props = _props("rPr", parts.reference_run(row))
        text = re.sub(r"\{spread_left\}.*?\{spread_right\}", "{page}", row["text"])
        text = re.sub(r"(?i)\b(?:cap[i\u00ed]tulo|chapter)\s+\{chapter_number\}", "{chapter}", text)
        out = ""
        for token in re.split(r"(\{\w+\})", text):
            if token == "{chapter}" and chapter_title is not None:
                out += f'<w:r>{props}<w:t xml:space="preserve">{escape(_fit_header_text(chapter_title))}</w:t></w:r>'
            elif token in fields:
                # campo por partes: en un fldSimple, Word olvida la letra y el color al calcularlo
                mark = lambda kind: f'<w:r>{props}<w:fldChar w:fldCharType="{kind}"/></w:r>'
                out += (f'{mark("begin")}<w:r>{props}<w:instrText xml:space="preserve"> {fields[token]} </w:instrText></w:r>'
                        f'{mark("separate")}<w:r>{props}<w:t>1</w:t></w:r>{mark("end")}')
            elif token:
                value = self.doc.series if token == "{series}" else token
                out += f'<w:r>{props}<w:t xml:space="preserve">{escape(value)}</w:t></w:r>'
        return out

    def save(self, path, include_cover, progress):
        self.page_parts(self.ref)
        edges = dict(self.margins)
        if "paper_width" not in self.ref.get("p", {}):  # sin los márgenes del modelo, una franja alta empuja el texto
            for side, edge in (("header", "top"), ("footer", "bottom")):
                edges[edge] = max([edges[edge], *(round((row.get("depth", 0) + .012) * self.page[1])
                                                  for key, row in self.ref.items() if not key.startswith("_") and side in key)])
        orientation = ' w:orient="landscape"' if self.page[0] > self.page[1] else ""
        self.base_page_xml = (
            f'<w:pgSz w:w="{self.page[0]}" w:h="{self.page[1]}"{orientation}/><w:pgMar w:top="{edges["top"]}" w:right="{edges["right"]}" '
            f'w:bottom="{edges["bottom"]}" w:left="{edges["left"]}" w:header="{min(709, edges["top"] // 2)}" '
            f'w:footer="{min(709, edges["bottom"] // 2)}" w:gutter="0"/>')
        body = self.body(include_cover, progress)
        document = f'{parts.XML}<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}"><w:body>{body}</w:body></w:document>'
        rendered_notes = [(note.id, self.runs(note.runs, self.note_size)) for note in self.doc.notes]
        notes = parts.footnotes_xml([] if self.use_endnotes else rendered_notes)
        endnotes = parts.endnotes_xml(rendered_notes) if self.use_endnotes else ""
        styles = parts.styles_xml(self.doc, self.ref)
        shared = [rel for rel in self.rels[self.base_rel_count:] if rel[1].endswith(("/hyperlink", "/image"))]
        extra_fonts = self.design["custom_fonts"] if self.design else ()
        embedded = font_files("".join((document, styles, notes, endnotes, *self.extra_files.values())), extra_fonts)
        hyphenate = bool(self.design and self.design["hyphenate"])
        settings = parts.settings_xml(self.mirror, self.even_headers, bool(embedded), hyphenate,
                                      "docEnd" if self.use_endnotes else "")
        if embedded:
            self.extra_files |= embedded
            self.extra_overrides.append(("fontTable.xml", "fontTable"))
            self.relation("fontTable", "fontTable.xml")
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", parts.content_types(self.extra_overrides, self.use_endnotes))
            for name, xml in self.extra_files.items():
                z.writestr("word/" + name, xml)
            z.writestr("_rels/.rels", parts.root_relationships())
            z.writestr("word/document.xml", document)
            z.writestr("word/styles.xml", styles)
            z.writestr("word/numbering.xml", parts.numbering_xml(self.lists))
            z.writestr("word/settings.xml", settings)
            z.writestr("word/footnotes.xml", notes)
            z.writestr("word/_rels/footnotes.xml.rels", parts.relationships(shared))
            if self.use_endnotes:
                z.writestr("word/endnotes.xml", endnotes)
                z.writestr("word/_rels/endnotes.xml.rels", parts.relationships(shared))
            z.writestr("word/_rels/document.xml.rels", parts.relationships(self.rels))
            z.writestr("docProps/core.xml", parts.core_xml(self.doc))
            for data, (_, target) in self.media.items():
                z.writestr(f"word/{target}", data, compress_type=zipfile.ZIP_STORED)


def write_docx(book, chapters, out_path, removed=(), typography=False, replacements=(), breaks=(), progress=None,
               alts=None, include_cover=False, template=None, pdf_options=None):
    """Exporta el libro como documento Word (.docx) editable. alts: {image_key: descripción} de las ilustraciones;
    include_cover: la portada en la primera página. pdf_options: tamaño y ajustes de TypesetOptions y diseño."""
    doc = build_document(book, chapters, removed, breaks, replacements, typography, alts, include_cover)
    with atomic(out_path) as part:
        from lnc.motor.design.template import clean_template
        from lnc.motor.typeset.spec import TypesetOptions
        reference = clean_template(template).get("reference")
        layout = None
        if pdf_options is not None or not reference:
            opts = dict(pdf_options or {})
            opts.setdefault("template", template)
            layout = TypesetOptions.from_options(**opts)
        _Writer(doc, reference, layout, book).save(part, include_cover, progress)
    return str(out_path)
