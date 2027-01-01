"""Lo que va delante del libro en un Word con el diseño del PDF: sinopsis, página de título, logotipo y «Contenido»."""

from datetime import datetime
from pathlib import Path

from lnc.motor.convert.epub_render import _links, _rich
from lnc.motor.convert.images import image_key

from .docx_parts import EMU, _props
from .files import escape
from .inline import parse_inline
from .ir import image_node
from .nodes import HeadingNode, InlineRun, ParagraphNode


class FrontSections:
    """La parte de _Writer que escribe las secciones preliminares."""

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
                          f'<w:r>{rpr}<w:fldChar w:fldCharType="end"/></w:r>')
            out.append(
                f'<w:p><w:pPr><w:pStyle w:val="{st_id}"/>{ppr_extra}'
                f'<w:tabs><w:tab w:val="right" w:leader="dot" w:pos="{self.column}"/></w:tabs></w:pPr>'
                f'<w:hyperlink w:anchor="{bm}"><w:r>{rpr}<w:t xml:space="preserve">{escape(prefix + node.text)}</w:t></w:r>'
                f'<w:r>{rpr}<w:tab/></w:r>{page_field}</w:hyperlink></w:p>')
        return "".join(out), self.sect_pr("front")
