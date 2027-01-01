"""Nodos de ExportDocument: el libro ya resuelto, tal como lo recorren los escritores.

Las medidas de párrafo van en em; None es «lo del estilo»."""

from dataclasses import dataclass, field

from lnc.motor.convert.markup import LIST_STYLES


@dataclass
class InlineRun:
    """Trozo de texto con un mismo formato; o un salto de línea, una llamada de nota o un icono, sin texto."""
    text: str = ""
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    small_caps: bool = False
    sup: bool = False
    sub: bool = False
    mono: bool = False
    highlight: str = ""  # «#rrggbb»
    color: str = ""
    font_family: str = ""
    size: float = 1.0    # respecto del texto del párrafo
    href: str = ""       # dirección web, o «#ancla» de un título del libro
    ruby: tuple = ()     # (base, lectura); text es la base
    footnote_id: int = 0
    line_break: bool = False
    image: bytes = b""   # icono PNG dentro de la línea


@dataclass
class ParagraphStyle:
    """Estilo con nombre del libro, normalizado; None o "" en lo que no define."""
    id: str
    name: str
    font_family: str = ""
    font_size: float | None = None
    bold: bool | None = None
    italic: bool | None = None
    small_caps: bool | None = None
    color: str = ""
    align: str = ""
    indent: float | None = None
    space_before: float | None = None
    space_after: float | None = None


@dataclass
class HeadingNode:
    level: int
    text: str
    anchor: str
    hidden: bool = False  # en el índice, pero no a la vista (capítulo de solo una ilustración)
    runs: list = field(default_factory=list)
    origin: tuple = ()  # (bloque del libro, página) de donde sale


@dataclass
class ParagraphNode:
    runs: list
    align: str = ""
    indent: float | None = None
    space_before: float | None = None
    space_after: float | None = None
    style_id: str = ""
    quote: bool = False
    origin: tuple = ()  # (bloque del libro, página) de donde sale


@dataclass
class FrameNode:
    kind: str       # una de BOX_KINDS o "" (el de siempre)
    border: str     # una de FRAME_BORDERS o "" (el de su tipo)
    style_raw: str  # borde y colores (markup.frame_style)
    paragraphs: list
    origin: tuple = ()  # (bloque del libro, página) de donde sale


@dataclass
class ListNode:
    style: str  # una de LIST_STYLES
    items: list  # [ParagraphNode]
    origin: tuple = ()  # (bloque del libro, página) de donde sale

    @property
    def ordered(self):
        return self.style not in LIST_STYLES[:3]


@dataclass
class ImageNode:
    data: bytes
    ext: str
    alt: str = ""
    caption: str = ""
    align: str = ""
    width: int = 0
    height: int = 0
    em: float = 0       # alto dentro de su párrafo, si es un dibujo pequeño; 0, una lámina
    origin: tuple = ()  # (bloque del libro, página) de donde sale


@dataclass
class BreakNode:
    text: str = ""  # vacío y sin imagen: una raya
    image: ImageNode | None = None
    origin: tuple = ()  # (bloque del libro, página) de donde sale


@dataclass
class Footnote:
    id: int
    number: int
    runs: list


@dataclass
class ExportDocument:
    title: str
    author: str
    series: str
    volume: str
    translator: str
    language: str
    description: str
    subjects: str
    cover: ImageNode | None
    styles: list  # [ParagraphStyle]
    nodes: list
    notes: list   # [Footnote], en el orden del texto


@dataclass
class TableCell:
    column: int
    colspan: int
    rowspan: int
    paragraphs: list  # [ParagraphNode]
    header: bool = False
    align: str = ""
    valign: str = "top"
    background: str = ""
    borders: dict = field(default_factory=dict)  # lado -> (ancho en px, estilo CSS, color), solo los propios


@dataclass
class TableNode:
    rows: list        # [[TableCell]]: las celdas que empiezan en cada fila, en orden de columna
    col_widths: list  # % de cada columna
    table_style: str = ""  # una de TABLE_STYLES o "" (la de siempre)
    borders: dict = field(default_factory=dict)  # top, bottom, left, right, insideH, insideV, como en TableCell
    header_rows: int = 0
    width: int = 100  # % del texto
    position: str = ""  # "center", "right" o "" (a la izquierda)
    background: str = ""
    color: str = ""
    origin: tuple = ()  # (bloque del libro, página) de donde sale
