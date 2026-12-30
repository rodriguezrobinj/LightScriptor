"""Los elementos comparables de un libro en cualquier formato. Todos pasan por el mismo camino: convert.analyze lee el
archivo y export.ir lo convierte en nodos con significado."""
import hashlib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from lnc.motor import artwork, convert
from lnc.motor.export import ir, nodes

from .sequence import tokens

NAMES = {"heading": "Título", "p": "Párrafo", "image": "Imagen", "note": "Nota", "table": "Tabla", "break": "Separador",
         "list": "Lista", "frame": "Recuadro"}


@dataclass
class Element:
    """Un trozo del libro. uid se repite entre formatos mientras no cambie su texto."""
    kind: str
    text: str
    chapter: str = ""
    page: int = 0
    block: int = -1
    level: int = 0
    uid: str = ""
    marked: list = field(default_factory=list)   # palabras en cursiva o negrita
    picture: str = ""                            # huella de la imagen
    size: tuple = ()
    align: str = ""

    @property
    def where(self):
        page = f"pág. {self.page}" if self.page else ""
        return " · ".join(filter(None, (self.chapter, page, NAMES[self.kind])))


def _marked(runs):
    return [w for r in runs if r.bold or r.italic for w in tokens(r.text)]


def _picture(node):
    try:
        return artwork.inspect_image(node.data).phash
    except (artwork.ArtworkError, OSError, ValueError):
        return "sha:" + hashlib.sha1(node.data).hexdigest()


def _paragraphs(node):
    if isinstance(node, nodes.TableNode):
        return [p for row in node.rows for cell in row for p in cell.paragraphs]
    return node.items if isinstance(node, nodes.ListNode) else node.paragraphs


def from_document(document):
    """[Element] de un ExportDocument, con las notas detrás del texto."""
    out, chapter = [], ""
    for node in document.nodes:
        block, page = node.origin or (-1, 0)
        common = {"page": page, "block": block}
        if isinstance(node, nodes.HeadingNode):
            if node.level == 1:
                chapter = node.text
            if not node.hidden:
                out.append(Element("heading", node.text, chapter, level=node.level, **common))
        elif isinstance(node, nodes.ImageNode):
            out.append(Element("image", node.caption, chapter, picture=_picture(node), size=(node.width, node.height),
                               align=node.align, **common))
        elif isinstance(node, nodes.BreakNode):
            out.append(Element("break", "", chapter, **common))
        elif isinstance(node, nodes.ParagraphNode):
            out.append(Element("p", ir.plain_text(node.runs), chapter, marked=_marked(node.runs), align=node.align, **common))
        else:
            kind = {"TableNode": "table", "ListNode": "list"}.get(type(node).__name__, "frame")
            rows = _paragraphs(node)
            out.append(Element(kind, "\n".join(ir.plain_text(p.runs) for p in rows), chapter,
                               marked=[w for p in rows for w in _marked(p.runs)], **common))
    out += [Element("note", ir.plain_text(note.runs), "Notas", marked=_marked(note.runs)) for note in document.notes]
    seen = Counter()
    for e in out:
        base = f"{e.kind}-{hashlib.sha1((e.picture or ' '.join(tokens(e.text))).encode()).hexdigest()[:10]}"
        seen[base] += 1
        e.uid = base + (f"-{seen[base]}" if seen[base] > 1 else "")
    return out


def read(path, progress=None):
    """(elementos, datos) de un archivo. Lanza BookError si no se puede leer."""
    book = convert.analyze(path, progress)
    chapters = [(k, book.blocks[k].title or convert._plain(book.blocks[k])) for k in book.candidates]
    document = ir.build_document(book, chapters)
    # un título que solo está en el índice del EPUB («Cubierta») no es texto del libro
    unseen = {k for k, b in enumerate(book.blocks) if b.kind == "heading" and b.src and b.src[1] < 0}
    return [e for e in from_document(document) if e.kind != "heading" or e.block not in unseen], {"name": Path(path).name, "format": Path(path).suffix.lower().lstrip("."),
                                      "title": book.title, "author": book.author, "language": book.language}
