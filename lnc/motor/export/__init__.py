"""Exportación del libro a otros formatos, sin interfaz: Word, Markdown, texto plano y página web.

build_document resuelve el libro una sola vez (reemplazos, tipografía, estilos con nombre, tablas, notas) en un
ExportDocument, y cada escritor lo recorre. convert.write_docx, write_text y write_html son su entrada desde fuera."""
from .docx_writer import write_docx
from .html_writer import write_html
from .ir import build_document, plain_text
from .markdown_writer import write_text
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
    TableCell,
    TableNode,
)

__all__ = ["BreakNode", "ExportDocument", "Footnote", "FrameNode", "HeadingNode", "ImageNode", "InlineRun", "ListNode",
           "ParagraphNode", "ParagraphStyle", "TableCell", "TableNode", "build_document", "plain_text", "write_docx",
           "write_html", "write_text"]
