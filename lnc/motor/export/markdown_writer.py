"""ExportDocument a Markdown (GFM, que también entiende Pandoc) y a texto plano."""

import json
import re

from lnc.motor.convert.markup import BAD_XML

from .files import ImageFolder, atomic
from .ir import SCENE, build_document, plain_text
from .nodes import BreakNode, FrameNode, HeadingNode, ImageNode, ListNode, ParagraphNode, TableNode

# Lo que Markdown tomaría por formato: énfasis, código, tachado, etiquetas, entidades, enlaces y notas
SPECIAL = re.compile(r"[\\`*]|~~|(?<!\w)_|_(?!\w)|<(?=[A-Za-z/!?])|&(?=#?\w+;)|\](?=[(\[])|\[(?=\^)")
LINE_START = re.compile(r"(?=(?:#{1,6}|[-+]|>)(?:\s|$)|>|(?:-{3,}|={3,}|\+{3,})\s*$)|(?<=\d)(?=[.)]\s)")
NUMBERED = re.compile(r"\d{1,9}[.)]\s")
PLAIN_YAML = re.compile(r"[^\W\d_](?:[\w ,.()'’¡¿!?«»–—/-]*[\w.)!?»])?")
YAML_WORDS = frozenset({"y", "n", "yes", "no", "on", "off", "true", "false", "null"})
TAG_FORMATS = (("sup", "sup"), ("sub", "sub"), ("underline", "u"), ("highlight", "mark"))


def _yaml(value):
    """Un valor de una línea: tal cual si YAML no puede entender otra cosa; si no, entre comillas dobles, como JSON."""
    value = BAD_XML.sub("", value)
    if PLAIN_YAML.fullmatch(value) and value.lower() not in YAML_WORDS:
        return value
    return json.dumps(value, ensure_ascii=False)


def _frontmatter(doc):
    fields = [("title", doc.title), ("author", doc.author), ("series", doc.series), ("volume", doc.volume),
              ("translator", doc.translator), ("language", doc.language), ("description", doc.description)]
    return "\n".join(["---", *(f"{key}: {_yaml(value.strip())}" for key, value in fields if value.strip()), "---"])


def _escape_line(line):
    """Una línea que por su principio sería título, lista, cita o raya."""
    if NUMBERED.match(line):
        return LINE_START.sub(r"\\", line, count=1)
    return "\\" + line if LINE_START.match(line) else line


class _Markdown:
    def __init__(self, doc, folder):
        self.doc, self.folder = doc, folder

    def run(self, run, cell):
        if run.line_break:
            return "<br>" if cell else "\\\n"
        if run.footnote_id:
            return f"[^{run.footnote_id}]"
        if not run.text:  # un icono: sin texto que dar
            return ""
        lead, text, tail = re.fullmatch(r"(\s*)(.*?)(\s*)", run.text, re.S).groups()
        if not text:
            return run.text
        if run.mono:
            fence = "`" * (max((len(t) for t in re.findall(r"`+", text)), default=0) + 1)
            pad = " " if "`" in (text[0], text[-1]) else ""
            text = f"{fence}{pad}{text}{pad}{fence}"
            text = text.replace("|", "\\|") if cell else text
        else:
            text = SPECIAL.sub(r"\\\g<0>", text)
            text = text.replace("|", "\\|") if cell else text
            if run.ruby:
                text = f"<ruby>{text}<rt>{SPECIAL.sub(r'\\\g<0>', run.ruby[1])}</rt></ruby>"
        for name, tag in TAG_FORMATS:
            if getattr(run, name):
                text = f"<{tag}>{text}</{tag}>"
        mark = "*" * (run.italic + 2 * run.bold)
        text = f"{mark}{text}{mark}"
        # espacios fuera de las marcas: «* hola*» no es cursiva
        return lead + (f"~~{text}~~" if run.strike else text) + tail

    def runs(self, runs, cell=False):
        out, link = [], ""
        for run in [*runs, None]:
            href = run.href if run else ""
            if link and href != link:
                out.append(f"](<{link}>)" if re.search(r"[()\s]", link) else f"]({link})")
            if href and href != link:
                out.append("[")
            link = href
            if run:
                out.append(self.run(run, cell))
        text = "".join(out).strip()
        return text if cell else "\n".join(_escape_line(line) for line in text.split("\n"))

    def table(self, node):
        """Tabla GFM: sin celdas unidas (las que tapan quedan vacías) y con la primera fila de cabecera."""
        columns, rows = len(node.col_widths), []
        for row in node.rows:
            line = [""] * columns
            for cell in row:
                line[cell.column] = "<br>".join(filter(None, (self.runs(p.runs, True) for p in cell.paragraphs)))
            rows.append("| " + " | ".join(line) + " |")
        marks = {"center": ":---:", "right": "---:"}
        aligns = {cell.column: marks.get(cell.align, "---") for cell in node.rows[-1]}
        rule = "| " + " | ".join(aligns.get(c, "---") for c in range(columns)) + " |"
        if not node.header_rows:  # GFM no tiene tablas sin cabecera: una vacía
            rows.insert(0, "|" + "  |" * columns)
        return "\n".join([rows[0], rule, *rows[1:]])

    def node(self, node):
        if isinstance(node, HeadingNode):
            return "#" * node.level + " " + self.runs(node.runs).replace("\\\n", " ")
        if isinstance(node, ParagraphNode):
            text = self.runs(node.runs)
            return _quoted([text]) if node.quote and text else text
        if isinstance(node, FrameNode):
            return _quoted(filter(None, (self.runs(p.runs) for p in node.paragraphs)))
        if isinstance(node, ListNode):
            return "\n".join(f"{n}. {text}" if node.ordered else f"- {text}" for n, text in enumerate(
                (self.runs(item.runs).replace("\n", "\n   ") for item in node.items), 1))
        if isinstance(node, TableNode):
            return self.table(node)
        if isinstance(node, ImageNode):
            if not self.folder:
                return ""
            alt = " ".join(re.sub(r"([\\\[\]])", r"\\\1", node.alt).split())
            return f"![{alt}]({self.folder.add(node.data, node.ext)})" + f"\n\n{node.caption}" * bool(node.caption)
        return "---"

    def write(self, progress):
        out = [_frontmatter(self.doc)]
        for text in _walk(self.doc.nodes, self.node, progress):
            out.append(text)
        out += [f"[^{note.number}]: " + self.runs(note.runs).replace("\\\n", " ") for note in self.doc.notes]
        return out


def _quoted(texts):
    return "\n>\n".join("\n".join(f"> {line}" for line in text.split("\n")) for text in texts)


def _walk(nodes, write, progress):
    for n, node in enumerate(nodes, 1):
        if text := write(node):
            yield text
        if progress and (n % 50 == 0 or n == len(nodes)):
            progress(n, len(nodes))


class _Text:
    """Texto sin marcas; las notas de cada capítulo, numeradas, a su final."""

    def __init__(self, doc):
        self.doc, self.notes, self.pending = doc, {note.id: note for note in doc.notes}, []

    def runs(self, runs):
        out = []
        for n, run in enumerate(runs):
            if run.line_break:
                out.append("\n")
            elif run.footnote_id:
                self.pending.append(self.notes[run.footnote_id])
                out.append(f"[{run.footnote_id}]")
            else:
                out.append(f"{run.text}({run.ruby[1]})" if run.ruby else run.text)
            follows = runs[n + 1].href if n + 1 < len(runs) else ""
            if run.href and run.href != follows and not run.href.startswith("#") and run.href not in run.text:
                out.append(f" ({run.href})")
        return "".join(out).strip()

    def flush(self):
        done, self.pending = self.pending, []
        return [f"[{note.number}] {plain_text(note.runs)}" for note in done]

    def node(self, node):
        if isinstance(node, HeadingNode):
            text = self.runs(node.runs).replace("\n", " ")
            return text
        if isinstance(node, ParagraphNode):
            return self.runs(node.runs)
        if isinstance(node, FrameNode):
            return "\n\n".join(filter(None, (self.runs(p.runs) for p in node.paragraphs)))
        if isinstance(node, ListNode):
            return "\n".join(f"{n}. {self.runs(item.runs)}" if node.ordered else f"- {self.runs(item.runs)}"
                             for n, item in enumerate(node.items, 1))
        if isinstance(node, TableNode):
            return "\n".join(" | ".join(" ".join(self.runs(p.runs) for p in cell.paragraphs).replace("\n", " ")
                                        for cell in row) for row in node.rows)
        return (node.text or SCENE) if isinstance(node, BreakNode) else ""

    def write(self, progress):
        out = []

        def step(node):
            notes = self.flush() if isinstance(node, HeadingNode) and node.level == 1 else []
            return "\n\n".join(filter(None, [*notes, self.node(node)]))

        out.extend(_walk(self.doc.nodes, step, progress))
        return out + self.flush()


def write_text(book, chapters, out_path, markdown=False, removed=(), typography=False, replacements=(), breaks=(),
               progress=None, alts=None, export_images=False):
    """Exporta el libro a texto plano (.txt) o a Markdown (.md). export_images (solo Markdown): las ilustraciones,
    en la carpeta «<nombre>_imagenes» junto al archivo; alts: su texto alternativo, {image_key: descripción}."""
    doc = build_document(book, chapters, removed, breaks, replacements, typography, alts)
    if markdown and export_images:
        with ImageFolder(out_path) as images:
            images.publish("\n\n".join(_Markdown(doc, images).write(progress)) + "\n")
    else:
        text = "\n\n".join((_Markdown(doc, None) if markdown else _Text(doc)).write(progress)) + "\n"
        with atomic(out_path) as part:
            part.write_text(text, encoding="utf-8")
    return str(out_path)
