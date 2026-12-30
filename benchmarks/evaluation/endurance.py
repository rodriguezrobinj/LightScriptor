"""Volumen: libros de cientos a miles de páginas y decenas de miles de segmentos. Solo en el nivel «endurance», con un presupuesto de
tiempo y memoria fijado antes de medir; el crecimiento importa tanto como el total."""
import time

import psutil

from benchmarks.core import family
from benchmarks.evaluation import metrics
from benchmarks.generators.paper import Paper, random_look
from benchmarks.generators.text import Item, Prose

# por página, en el equipo de referencia (i5-7300U): holgado, para ver un cambio de orden y no el ruido
PAGE_BUDGET = 0.12


def _memory():
    return psutil.Process().memory_info().rss / 1e6


@family("pdf", "volumen", "extrema", levels=("endurance",), weight=1)
def big_pdf(case):
    """PDF de 500 a 10 000 páginas: no falta texto y el tiempo crece en proporción."""
    from lnc.motor import convert
    pages = case.cycle("páginas", (500, 1000, 3000, 5000, 10_000))
    prose, paper, chapter = Prose(case.rng), Paper(random_look(case.rng, header="", footer="{}")), 0
    items = []
    while paper.page is None or paper.page.number < pages:
        chapter += 1
        part = [Item("heading", f"Capítulo {chapter}: {prose.title()} {chapter}"), *(Item("p", t) for t in prose.story(60))]
        paper.book(part)
        items += part
    path = case.dir / "grande.pdf"
    paper.save(path)
    case.content(pages, len(items))
    before, start = _memory(), time.perf_counter()
    book = case.engine(convert.analyze, path)
    spent = time.perf_counter() - start
    count = paper.page.number + 1
    case.value("segundos por página", spent / count)
    case.value("MB de más", _memory() - before)
    want, got = sum(len(i.text.split()) for i in items), sum(len(metrics.visible(b.html).split()) for b in book.blocks)
    case.count("palabras recuperadas", min(want, got), want)
    case.check("no falta texto", abs(want - got) <= want * 0.001, want, got, critical=True)
    case.check("todos los capítulos", len(book.candidates) == chapter, chapter, len(book.candidates), critical=True)
    case.check("dentro del presupuesto", spent <= PAGE_BUDGET * count, f"{PAGE_BUDGET * count:.0f} s", f"{spent:.0f} s")


@family("translation", "volumen", "extrema", levels=("endurance",), weight=1)
def many_segments(case):
    """De 10 000 a 100 000 párrafos: colocarlos, guardar y recolocarlos con uno insertado al principio."""
    from unittest.mock import patch
    from lnc.sesion import translation
    from lnc.sesion.translation import service
    from lnc.util import sidefiles
    many = case.cycle("segmentos", (10_000, 50_000, 100_000))
    prose = Prose(case.rng)
    texts = [f"{prose.clause()} {n}." for n in range(many)]
    case.content(many, texts[:50])
    size = 200
    split = lambda rows: [(f"Capítulo {n // size + 1}", rows[n:n + size]) for n in range(0, len(rows), size)]
    with patch.object(sidefiles, "SETTINGS", case.dir / "ajustes.json"):
        found = translation.open_book(case.dir / "Libro.pdf")
        try:
            start = time.perf_counter()
            ids = [p.id for p in case.engine(found.place, split(texts))]
            case.value("s colocar", time.perf_counter() - start)
            start = time.perf_counter()
            case.engine(found.put, {k: {"text": "T " + t, "hand": False, "src": "en", "dst": "es"} for k, t in zip(ids, texts)})
            case.value("s guardar", time.perf_counter() - start)
            start = time.perf_counter()
            again = case.engine(found.place, split(["Un párrafo nuevo al principio.", *texts]))
            spent = time.perf_counter() - start
            case.value("s recolocar", spent)
            case.equal("cada uno conserva su identidad", ids, [p.id for p in again][1:], critical=True)
            case.check("recolocar es ágil", spent <= 2 + many / 2000, f"{2 + many / 2000:.0f} s", f"{spent:.1f} s")
        finally:
            service.close_all()


@family("typeset", "volumen", "extrema", levels=("endurance",), weight=1)
def big_typeset(case):
    """Maquetar de 100 a 800 páginas."""
    import pymupdf
    from lnc.motor import convert
    from benchmarks.generators import books
    many = case.cycle("párrafos por capítulo", (40, 80, 160, 320))
    book, rows = books.book(case.rng, chapters=8, paragraphs=many, pictures=0)
    case.content(many, book.blocks[1].html)
    out = case.dir / "g.pdf"
    start = time.perf_counter()
    case.engine(convert.write_pdf, book, rows, out)
    spent = time.perf_counter() - start
    with pymupdf.open(out) as pdf:
        pages = len(pdf)
        case.check("un marcador por capítulo", len(pdf.get_toc()) >= 8, 8, len(pdf.get_toc()))
    case.value("páginas", pages)
    case.value("segundos por página", spent / pages)
    case.check("dentro del presupuesto", spent <= 0.25 * pages + 5, f"{0.25 * pages + 5:.0f} s", f"{spent:.0f} s")
