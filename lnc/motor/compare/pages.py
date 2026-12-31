"""Cualquier edición como páginas de PDF, para compararla por la vista. Un EPUB no tiene páginas: se fijan la pantalla y la
letra, y la misma elección da siempre las mismas páginas."""
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from lnc.motor import convert, fidelity
from lnc.motor.design.word_pages import print_word

from . import elements, report

SCREENS = {"Móvil (300 × 560 pt)": (300, 560), "E-reader de 6 pulgadas (420 × 560 pt)": (420, 560),
           "Tablet (560 × 750 pt)": (560, 750), "A5 (420 × 595 pt)": (420, 595)}
FONT = 11
ALL = 5000


@dataclass
class Edition:
    path: str      # PDF con sus páginas, o "" si no se pudo
    engine: str    # quién las dibujó, o por qué no


def paged(path, folder, screen=(420, 560), font=FONT):
    """Edition de path. folder: dónde dejar el PDF intermedio."""
    path, kind = Path(path), Path(path).suffix.lower()
    if kind == ".pdf":
        return Edition(str(path), "Páginas del propio PDF")
    if kind == ".docx" and (printed := print_word(path, folder, 240, ALL)):
        return Edition(str(printed), "Páginas de Microsoft Word, el instalado en este equipo")
    doc = convert.open_pdf(path)
    if doc is None:
        return Edition("", "Este formato solo se compara por su estructura: no hay con qué dibujar sus páginas")
    with doc:
        if doc.is_reflowable:
            doc.layout(width=screen[0], height=screen[1], fontsize=font)
        out = Path(folder) / (path.stem + f"-{kind[1:]}.pdf")
        out.write_bytes(doc.convert_to_pdf())
    engine = f"MuPDF {pymupdf.VersionBind}, pantalla de {screen[0]} × {screen[1]} pt y letra de {font} pt"
    return Edition(str(out), engine + (". Sin Word instalado, su paginación no es la de Word" if kind == ".docx" else ""))


def audit(left, right, visual=True, screen=(420, 560), font=FONT, folder=None, progress=None):
    """(Comparison, fidelity.Report o None, [Edition, Edition]) de dos ediciones en cualquier formato que lea la app."""
    def step(n):
        if progress:
            progress(10 * n, 100)

    def drawn(done, total):  # mirar las páginas es casi todo el trabajo
        if progress:
            progress(30 + 70 * done // total, 100)
    step(0)
    a = elements.read(left)
    step(1)
    b = elements.read(right)
    step(2)
    result = report.compare(a[0], b[0], a[1], b[1])
    if not visual:
        result.scores += report.unpaged("Solo se comparó la estructura.")
        return result, None, []
    folder = folder or tempfile.mkdtemp(prefix="lnepub-comparar-")
    editions = []
    for n, path in enumerate((left, right)):
        (Path(folder) / str(n)).mkdir(exist_ok=True)
        editions.append(paged(path, Path(folder) / str(n), screen, font))
    step(3)
    result.notes += [f"{name} · {e.engine}." for name, e in zip(("Original", "Resultado"), editions)]
    pages = fidelity.audit(*(e.path for e in editions), drawn) if all(e.path for e in editions) else None
    if pages is None or not all(str(p).lower().endswith((".pdf", ".docx")) for p in (left, right)):
        reason = "Un formato de texto fluido no fija la hoja ni la paginación: las decide cada lector."
        result.scores += report.unpaged(reason if pages else editions[not editions[1].path].engine)
    else:
        result.scores += report.paged_scores(pages)
    step(10)
    return result, pages, editions
