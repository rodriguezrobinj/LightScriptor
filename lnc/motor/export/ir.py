"""Representación intermedia del libro para exportarlo: nodos con significado, sin HTML ni opciones por resolver.

Se construye una vez (build_document) y cada escritor (Word, Markdown, texto, web) solo la recorre. Las medidas de
párrafo van en em; None es «lo del estilo»."""

import html
import re
from dataclasses import replace

from lnc.motor.artwork import raster
from lnc.motor.convert.images import _spread, image_key
from lnc.motor.convert.markup import (
    HEADING_TAGS,
    HIDDEN_TITLE,
    OPENING,
    TAGS,
    _plain,
    body_text,
    box_border,
    box_kind,
    double_quoted,
    is_raw_table,
    is_rule,
    style_border,
)
from lnc.motor.convert.markup_tables import group_table_blocks
from lnc.motor.convert.named_styles import clean_named_styles, named_style_ids
from lnc.motor.convert.sections import skipped
from lnc.motor.convert.typography import _replace, _rules, _typography

from .inline import attributes, css_align, css_length, declarations, parse_inline
from .nodes import (
    BreakNode,
    ExportDocument,
    Footnote,
    FrameNode,
    HeadingNode,
    ImageNode,
    InlineRun,
    ListNode,
    ParagraphNode,
    ParagraphStyle,
)
from .tables import native_table, raw_table

SCENE = "* * *"  # separador de escena sin texto propio


def plain_text(runs):
    """Texto de unos fragmentos, sin formato, lecturas ni llamadas de nota."""
    return "".join(" " if run.line_break else run.text for run in runs)


def image_node(data, alt="", caption="", align=""):
    """Imagen con su tamaño en píxeles, leído de la cabecera."""
    data = raster.portable(data)
    try:
        width, height = raster.open_image(data).size
    except raster.ArtworkError:  # ilegible: el tamaño de una página, como hacía la exportación a Word
        width, height = 800, 1200
    ext = "png" if data[:4] == b"\x89PNG" else "gif" if data[:4] == b"GIF8" else "jpg"
    return ImageNode(data, ext, alt, caption, align, width, height)


def _slug(text):
    """Ancla de un título como la hace GitHub: «Capítulo 1: Alba» -> «capítulo-1-alba»."""
    return re.sub(r"[^\w\- ]", "", text.strip().lower()).replace(" ", "-") or "seccion"


class _Builder:
    def __init__(self, book, chapters, removed, breaks, replacements, typography, alts):
        self.book, self.alts = book, alts or {}
        self.starts, self.breaks = {int(k): str(t) for k, t in chapters}, set(breaks)
        self.skip = skipped(book, chapters, removed)
        self.rules, self.typography = _rules(replacements), typography
        self.styles = [ParagraphStyle(s["id"], s["name"], **s["props"]) for s in clean_named_styles(book.named_styles)]
        self.style_ids = {s.id for s in self.styles}
        self.nodes, self.notes = [], []
        self.anchors, self.chapters = {}, {}  # ancla emitida -> último sufijo; título de capítulo -> su ancla
        self.linked = []  # fragmentos con un enlace a otro capítulo, por resolver al final
        self.heights = {}  # bloque -> alto en em de su dibujo, si es pequeño

    def fix(self, text, dashes=False):
        """Reemplazos y tipografía, en el mismo orden que write_epub."""
        text = _replace(text, self.rules) if self.rules else text
        return _typography(text, dashes) if self.typography else text

    def inline(self, source, pre=False):
        """[(fragmentos, alineación)] de los párrafos de un HTML en línea; sus notas van a la lista del libro."""
        return parse_inline(source, self.note, self.linked, pre)

    def note(self, runs):
        self.notes.append(Footnote(len(self.notes) + 1, len(self.notes) + 1, runs))
        return self.notes[-1].id

    def runs(self, source, pre=False):
        """Los fragmentos de source en un solo párrafo: lo que traía dentro como bloques va en líneas aparte."""
        out = []
        for runs, _ in self.inline(source, pre):
            if out and runs:
                out.append(InlineRun(line_break=True))
            out += runs
        return out

    def anchor(self, text):
        base = _slug(text)
        anchor = base
        suffix = self.anchors.get(base, 0)
        while anchor in self.anchors:
            suffix += 1
            anchor = f"{base}-{suffix}"
        self.anchors[base] = suffix
        self.anchors.setdefault(anchor, 0)
        return anchor

    def heading(self, level, runs, hidden=False):
        text = " ".join(plain_text(runs).split())
        node = HeadingNode(level, text, self.anchor(text), hidden, runs)
        self.nodes.append(node)
        return node

    def chapter(self, k, b):
        title = self.starts[k]
        words = " ".join(title.split())
        # el título de la fila es texto; si dice lo mismo que el bloque, el del bloque, con su formato y sus notas
        same = b.kind == "heading" and "<" in b.html and words in (" ".join(_plain(b).split()), body_text(b))
        source = b.html if same else html.escape(title, quote=False)
        # un título que solo está en el índice del EPUB no se ve sobre su ilustración, que ya suele traerlo escrito
        following = next(iter(self.book.blocks[k + 1:k + 2]), None)
        unseen = b.src and b.src[1] < 0 and following and (following.image or following.kind == "image")
        node = self.heading(1, self.runs(self.fix(source)), b.kind == "heading" and bool(b.opening == HIDDEN_TITLE or unseen))
        self.chapters.setdefault(title, node.anchor)

    def image(self, b):
        alt = self.alts.get(image_key(b.image)) or ""
        for data in _spread(b.image, b.layout) if b.layout else [b.image]:
            self.nodes.append(image_node(data, alt, _plain(b).strip(), b.align))

    def scene_break(self, b):
        if b.kind != "break":  # «Parte 1» sin nombre, escrito como separador
            self.nodes.append(BreakNode(SCENE))
        elif is_rule(b):
            self.nodes.append(BreakNode())
        else:
            text = " ".join(html.unescape(TAGS.sub(" ", b.html)).split()) or SCENE
            self.nodes.append(BreakNode(text, image_node(b.image, SCENE) if b.image else None))

    def framed(self, b):
        kind, style = box_kind(b.align), box_border(b.align)
        last = self.nodes[-1] if self.nodes else None
        if not (isinstance(last, FrameNode) and (last.kind, last.style_raw) == (kind, style)):
            last = FrameNode(kind, style_border(style), style, [])
            self.nodes.append(last)
        side = b.align.partition(":")[0].removeprefix("frame").strip("-")
        last.paragraphs.append(ParagraphNode(self.runs(self.fix(b.html)), side))

    def listed(self, b, style):
        last = self.nodes[-1] if self.nodes else None
        if not (isinstance(last, ListNode) and last.style == style):
            last = ListNode(style, [])
            self.nodes.append(last)
        last.items.append(ParagraphNode(self.runs(self.fix(b.html, True))))

    def paragraph(self, b):
        opened = OPENING.match(double_quoted(b.opening)) if b.opening else None
        tag, attrs = (opened[1].lower(), attributes(opened[2])) if opened else ("p", {})
        if tag == "li" and not b.align:
            self.listed(b, "disc")
            return
        css, classes = declarations(attrs.get("style", "")), attrs.get("class", "").split()
        align = b.align or css_align(css) or next((c for c in classes if c in ("center", "right")), "")
        runs = self.runs(self.fix(b.html, True), tag == "pre")
        if not runs:
            return
        self.nodes.append(ParagraphNode(
            runs, align, css_length(css.get("text-indent")), css_length(css.get("margin-top")),
            css_length(css.get("margin-bottom")), next((i for i in named_style_ids(b.opening) if i in self.style_ids), ""),
            tag == "blockquote" or "cita" in classes))

    def build(self):
        blocks = [(k, b) for k, b in enumerate(self.book.blocks)
                  if k not in self.skip and not (b.kind == "image" and not (b.keep and b.image))]
        for table, group in group_table_blocks(blocks, self.breaks | set(self.starts)):
            (k, b), first = group[0], len(self.nodes)
            if table:
                rows = [(self.fix(row.html, True), row.align) for _, row in group]
                self.nodes.append(native_table(rows, self.inline))
            elif k in self.starts:
                self.chapter(k, b)
            elif b.kind == "image":
                self.image(b)
            elif b.kind == "break" or k in self.breaks:
                self.scene_break(b)
            elif b.kind == "heading":
                level = int(b.tag[1]) if b.tag in HEADING_TAGS - {"h1"} else 2
                self.heading(level, self.runs(self.fix(b.html)))
            elif is_raw_table(b):
                caption, node = raw_table(double_quoted(b.opening), self.fix(b.html, True), self.inline)
                self.nodes += [ParagraphNode(runs, "center") for runs, _ in caption]
                if node:
                    self.nodes.append(node)
            elif b.align.startswith("frame"):
                self.framed(b)
            elif b.align.startswith("list-"):
                self.listed(b, b.align[5:])
            else:
                self.paragraph(b)
            if b.kind == "p" and b.image and not table:  # lámina dentro de un párrafo de un EPUB
                self.nodes.append(replace(image_node(b.image), em=self.heights.get(k, 0)))
            for node in self.nodes[first:]:
                node.origin = (k, b.page)
        for run in self.linked:  # el capítulo puede ir después del enlace, o ya no estar
            anchor = self.chapters.get(run.href.removeprefix("lnc:cap:"))
            run.href = f"#{anchor}" if anchor else ""
        return self.nodes


def build_document(book, chapters, removed=(), breaks=(), replacements=(), typography=False, alts=None,
                   cover=False):
    """ExportDocument del libro con lo que decidió el usuario: capítulos [(bloque, título)], secciones quitadas,
    títulos que pasan a separador, reemplazos, tipografía y descripciones de las ilustraciones ({image_key: texto}).
    cover: el archivo lleva ya la portada, así que la página de portada de un EPUB no se repite."""
    gone, heights = set(), {}
    if book.origin:
        from lnc.motor import faithful
        page = range(faithful.cover_page(book))  # su título, «Cubierta», solo está en el índice del EPUB: no es un capítulo
        gone = {k for k in page if cover or book.blocks[k].kind == "heading"}
        heights = faithful.picture_heights(book)
        book, notes = faithful.with_notes(faithful.with_pictures(faithful.with_css(book)))
        gone |= notes
    builder = _Builder(book, list(chapters or ()), removed or (), breaks or (), replacements or (), typography, alts)
    builder.skip, builder.heights = set(builder.skip) | gone, heights
    nodes = builder.build()
    return ExportDocument(
        book.title, book.author, book.series, book.volume, book.translator, book.language or "es", book.description,
        book.subjects, image_node(book.cover, "Portada") if book.cover else None, builder.styles, nodes, builder.notes)

