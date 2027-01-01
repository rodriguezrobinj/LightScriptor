"""ExportDocument a una página web (.html) que se basta sola: índice, hoja de estilo, notas e ilustraciones.

Es XHTML bien formado con las clases del EPUB (marco, tabla, lista…): la misma hoja de estilo sirve para los dos."""

import base64
from itertools import groupby

from lnc.motor.convert.epub_render import own_css
from lnc.motor.convert.markup import BAD_XML, frame_css, style_colors
from lnc.motor.convert.named_styles import named_styles_css
from lnc.motor.design.compile_css import sheet_css

from .files import ImageFolder, atomic, escape
from .ir import build_document, plain_text
from .nodes import FrameNode, HeadingNode, ImageNode, ListNode, ParagraphNode, TableNode
from .tables import SIDES, border_at, default_border

WEB_CSS = """
html { scroll-behavior: smooth; }
body { margin: 0; background-color: #ffffff; color: #1f1f1f; }
main { max-width: 42em; margin: 0 auto; padding: 1.5em 1.2em 4em; }
main div.img { margin: 1.5em 0; }
main div.img img { height: auto; }
main figure { margin: 0; }
main h1, main h2, main h3, main h4 { scroll-margin-top: 1em; }
main .marco a, main [style*="background-color"] a { color: inherit; }
h1.oculto { position: absolute; width: 1px; height: 1px; margin: 0; padding: 0; overflow: hidden; clip-path: inset(50%); }
p.libro { font-size: 1.7em; font-weight: bold; text-align: center; margin: 1em 0 0.2em; }
p.autor { text-align: center; margin: 0 0 2em; }
code { font-family: Consolas, monospace; }
nav.indice { padding: 1em 1.2em; border-bottom: 1px solid #99999955; font-family: sans-serif; font-size: 0.9em; }
nav.indice summary { font-weight: bold; cursor: pointer; }
nav.indice ol { list-style: none; margin: 0.4em 0; padding: 0; }
nav.indice ol ol { padding-left: 1em; font-size: 0.92em; }
nav.indice li { margin: 0.35em 0; }
nav.indice a { color: inherit; text-decoration: none; }
nav.indice a:hover, nav.indice a:focus-visible { text-decoration: underline; }
section.notas { border-top: 1px solid #99999955; margin-top: 3em; font-size: 0.9em; }
section.notas li:target, a.nref:target { background-color: #ffe58a66; }
@media (min-width: 70em) {
  nav.indice { position: fixed; top: 0; bottom: 0; left: 0; width: 15em; overflow-y: auto; border-bottom: 0;
    border-right: 1px solid #99999955; }
  main { margin-left: max(19em, calc(50% - 21em)); }
}
@media print { nav.indice, label.tema { display: none; } main { margin: 0 auto; } }
"""
# Sin JavaScript: muchas webs lo quitan al pegar la página
THEME_CSS = """label.tema { position: fixed; top: 0.6em; right: 0.8em; font: 0.85em sans-serif; cursor: pointer; }
body:has(#oscuro:checked) { background-color: #17181c; color: #dddddd; color-scheme: dark; }
body:has(#oscuro:checked) main a:not(.marco a, [style*="background-color"] a) { color: #8ab4f8; }
"""


INK = "#1f1f1f"  # la letra sobre un fondo propio: en modo oscuro, la clara del texto no se leería


def _css(**rules):
    """Atributo style con las reglas que tienen valor (text_align="center"), o ""."""
    text = "; ".join(f"{name.replace('_', '-')}: {value}" for name, value in rules.items() if value)
    return f' style="{escape(text)}"' if text else ""


def _em(value):
    return "" if value is None else f"{value:g}em"


class _Page:
    def __init__(self, doc, folder):
        self.doc, self.folder = doc, folder
        self.notes = {note.id: note for note in doc.notes}

    def source(self, data, ext):
        if self.folder:
            return self.folder.add(data, ext)
        kind = "jpeg" if ext == "jpg" else ext
        return f"data:image/{kind};base64,{base64.b64encode(data).decode('ascii')}"

    def run(self, run):
        if run.line_break:
            return "<br/>"
        if run.footnote_id:
            n = run.footnote_id
            tip = escape(plain_text(self.notes[n].runs))  # la nota, sin moverse del texto
            return f'<a class="nref" id="ref{n}" href="#nota{n}" title="{tip}" role="doc-noteref">{n}</a>'
        if run.image:
            return f'<img class="icono" src="{self.source(run.image, "png")}" alt=""/>'
        text = escape(run.text)
        if run.ruby:
            text = f"<ruby>{text}<rp>(</rp><rt>{escape(run.ruby[1])}</rt><rp>)</rp></ruby>"
        for on, tag in ((run.mono, "code"), (run.bold, "b"), (run.italic, "i"), (run.underline, "u"), (run.strike, "s"),
                        (run.sup, "sup"), (run.sub, "sub")):
            if on:
                text = f"<{tag}>{text}</{tag}>"
        if run.small_caps:
            text = f'<small class="sc">{text}</small>'
        look = _css(color=run.color, font_family=run.font_family and f"'{run.font_family}'",
                    font_size="" if run.size == 1 else _em(round(run.size, 3)))
        if run.highlight:
            return f'<mark style="background-color: {run.highlight}; color: {run.color or INK}">' + (
                f"<span{look}>{text}</span>" if look else text) + "</mark>"
        return f"<span{look}>{text}</span>" if look else text

    def runs(self, runs):
        out = []
        for href, group in groupby(runs, key=lambda run: run.href):
            body = "".join(map(self.run, group))
            out.append(f'<a href="{escape(href)}">{body}</a>' if href else body)
        return "".join(out)

    def paragraph(self, node, tag="p"):
        named = f' class="{node.style_id}"' if node.style_id else ""
        look = _css(text_align=node.align, text_indent=_em(node.indent) or ("0" if node.align in ("center", "right") else ""),
                    margin_top=_em(node.space_before), margin_bottom=_em(node.space_after))
        text = f"<{tag}{named}{look}>{self.runs(node.runs)}</{tag}>"
        return f"<blockquote>{text}</blockquote>" if node.quote else text

    def frame(self, node):
        classes = " ".join(filter(None, ("marco", node.kind, node.border)))
        colors = frame_css(node.style_raw, node.kind)
        own = style_colors(node.style_raw)
        if "fondo" in own and "texto" not in own and node.kind in ("", "cita"):  # los demás tipos ya fijan su letra
            colors += f"; color: {INK}"
        inner = "".join(f'<p{f" class=\"{p.align}\"" if p.align else ""}>{self.runs(p.runs)}</p>' for p in node.paragraphs)
        return f'<div class="{classes}"{f" style=\"{colors}\"" if colors else ""}>{inner}</div>'

    def table(self, node):
        style = node.table_style
        place = {"center": "0.8em auto", "right": "0.8em 0 0.8em auto"}.get(node.position, "")
        out = [f'<table class="tabla{f" {style}" if style else ""}"'
               + _css(width=f"{node.width}%" if node.width < 100 else "", margin=place, background_color=node.background,
                      color=node.color or (INK if node.background else ""))
               + "><colgroup>" + "".join(f'<col style="width: {width:.6g}%"/>' for width in node.col_widths) + "</colgroup>"]
        for r, row in enumerate(node.rows):
            stripe = style == "cebra" and r >= node.header_rows and (r - node.header_rows) % 2
            cells = "".join(self.cell(node, r, cell) for cell in row)
            out.append(f'<tr{" class=\"par\"" if stripe else ""}>{cells}</tr>')
        return "".join(out) + "</table>"

    def cell(self, node, row, cell):
        usual = default_border(node.table_style)
        edges = {f"border_{side}": "0" if not edge[0] else f"{edge[0]}px {edge[1]} {edge[2]}"
                 for side in SIDES if (edge := border_at(node, cell, row, side)) != usual}
        if len(edges) == 4 and len(set(edges.values())) == 1:
            edges = {"border": edges["border_top"]}
        look = _css(text_align=cell.align, vertical_align=cell.valign if cell.valign != "top" else "",
                    background_color=cell.background, color=node.color or (INK if cell.background else ""), **edges)
        spans = "".join(f' {name}="{n}"' for name, n in (("colspan", cell.colspan), ("rowspan", cell.rowspan)) if n > 1)
        if len(cell.paragraphs) == 1:
            content = self.runs(cell.paragraphs[0].runs)
        else:
            content = "".join(self.paragraph(p) for p in cell.paragraphs)
        tag = "th" if cell.header else "td"
        return f"<{tag}{spans}{look}>{content}</{tag}>"

    def image(self, node):
        side = f" img-{node.align}" if node.align in ("left", "right", "justify") else ""
        small = f' style="height: {node.em:g}em"' if node.em else ""
        img = f'<img src="{self.source(node.data, node.ext)}" alt="{escape(node.alt)}"{small}/>'
        if node.caption:
            img = f"<figure>{img}<figcaption>{escape(node.caption)}</figcaption></figure>"
        return f'<div class="img{side}">{img}</div>'

    def node(self, node):
        if isinstance(node, HeadingNode):
            hidden = ' class="oculto"' if node.hidden else ""
            return f'<h{node.level} id="{escape(node.anchor)}"{hidden}>{self.runs(node.runs)}</h{node.level}>'
        if isinstance(node, ParagraphNode):
            return self.paragraph(node)
        if isinstance(node, FrameNode):
            return self.frame(node)
        if isinstance(node, ListNode):
            tag = "ol" if node.ordered else "ul"
            items = "".join(self.paragraph(item, "li") for item in node.items)
            return f'<{tag} class="lista" style="list-style-type: {node.style}">{items}</{tag}>'
        if isinstance(node, TableNode):
            return self.table(node)
        if isinstance(node, ImageNode):
            return self.image(node)
        if node.image:
            source = self.source(node.image.data, node.image.ext)
            return f'<div class="brk-img"><img src="{source}" alt="{escape(node.image.alt)}"/></div>'
        return f'<p class="brk">{escape(node.text)}</p>' if node.text else "<hr/>"

    def contents(self):
        """Índice de dos niveles: los capítulos y, dentro, sus subtítulos."""
        entries = []  # [(enlace, [enlaces de sus subtítulos])]
        for node in self.doc.nodes:
            if isinstance(node, HeadingNode):
                link = f'<a href="#{escape(node.anchor)}">{escape(node.text)}</a>'
                if node.level == 1 or not entries:
                    entries.append((link, []))
                else:
                    entries[-1][1].append(link)
        if not entries:
            return ""
        items = "".join(f"<li>{link}" + (f"<ol>{''.join(f'<li>{sub}</li>' for sub in subs)}</ol>" if subs else "")
                        + "</li>" for link, subs in entries)
        return f'<nav class="indice" aria-label="Índice"><details open="open"><summary>Índice</summary><ol>{items}</ol></details></nav>'

    def footnotes(self):
        if not self.doc.notes:
            return ""
        items = "".join(
            f'<li id="nota{note.id}" role="doc-footnote"><p><a href="#ref{note.id}" role="doc-backlink" '
            f'aria-label="Volver al texto">{note.number}</a> {self.runs(note.runs)}</p></li>' for note in self.doc.notes)
        return f'<section class="notas" aria-label="Notas"><ol class="notes">{items}</ol></section>'

    def write(self, css, include_cover, theme_toggle, progress):
        doc, nodes, body = self.doc, self.doc.nodes, []
        for n, node in enumerate(nodes, 1):
            body.append(self.node(node))
            if progress and (n % 50 == 0 or n == len(nodes)):
                progress(n, len(nodes))
        meta = "".join(f'<meta name="{name}" content="{escape(" ".join(value.split()))}"/>' for name, value in (
            ("author", doc.author), ("description", doc.description)) if value.strip())
        toggle = '<label class="tema"><input type="checkbox" id="oscuro"/> Oscuro</label>' if theme_toggle else ""
        cover = self.image(doc.cover) if include_cover and doc.cover else ""
        author = f'<p class="autor">{escape(doc.author)}</p>' if doc.author.strip() else ""
        # CDATA dentro de comentarios: lo aceptan igual un navegador (HTML) y un lector de XML
        css = BAD_XML.sub("", css).replace("</", "<\\/").replace("]]>", "")
        return (f'<!DOCTYPE html>\n<html lang="{escape(doc.language)}">\n<head><meta charset="utf-8"/>'
                f'<meta name="viewport" content="width=device-width, initial-scale=1"/><title>{escape(doc.title)}</title>'
                f"{meta}\n<style>/*<![CDATA[*/\n{css}/*]]>*/</style></head>\n<body>\n{toggle}{self.contents()}\n<main>\n"
                f'<header>{cover}<p class="libro">{escape(doc.title)}</p>{author}</header>\n' + "\n".join(body)
                + f"\n{self.footnotes()}</main>\n</body>\n</html>\n")


def write_html(book, chapters, out_path, removed=(), typography=False, replacements=(), breaks=(), progress=None,
               alts=None, include_cover=False, embed_images=True, theme_toggle=True, style="Clásico",
               title_style="Según el estilo", box_style="Sencillo", indent_all=False, template=None):
    """Exporta el libro como una página web en un solo archivo. embed_images=False: las ilustraciones, en la carpeta
    «<nombre>_imagenes»; theme_toggle: la casilla «Oscuro». El aspecto (style, title_style, box_style, indent_all,
    template) son las opciones de write_epub, y el CSS propio del libro también vale aquí."""
    doc = build_document(book, chapters, removed, breaks, replacements, typography, alts, include_cover)
    css = sheet_css(style, title_style, indent_all=indent_all, box_style=box_style, template=template)
    css += WEB_CSS + THEME_CSS * theme_toggle + named_styles_css(book.named_styles)
    css = own_css(css, (book.css_overrides or {}).get("OEBPS/style.css", ""))
    if embed_images:
        text = _Page(doc, None).write(css, include_cover, theme_toggle, progress)
        with atomic(out_path) as part:
            part.write_text(text, encoding="utf-8")
    else:
        with ImageFolder(out_path) as images:
            images.publish(_Page(doc, images).write(css, include_cover, theme_toggle, progress))
    return str(out_path)
