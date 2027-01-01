"""«Diseñar plantilla → PDF y Word» en el proceso de trabajo: lee el documento de modelo y maqueta con su estilo la
muestra que se compara con él."""

import tempfile
from pathlib import Path

import pymupdf

from lnc.motor import convert
from lnc.motor.design.import_reference import read_model
from lnc.motor.design.model_fonts import download
from lnc.motor.design.reference import stage
from lnc.motor.typeset import MODEL_SIZE, unusable_fonts

VIEWS = ("start", "even", "odd")  # principio de capítulo, página par y página impar
LETTERS = 9000  # con menos texto, un papel grande no llega a la tercera página
WIDTH = 900     # píxeles de cada página


def sample(book):
    """El primer capítulo del libro, con texto para tres páginas y sin ilustraciones: lo único que viaja al trabajo."""
    blocks, text = [convert.Block("heading", 1, "Capítulo 1: El archivo que respira")], []
    for start, end in zip(book.candidates, [*book.candidates[1:], len(book.blocks)]):
        found = [b for b in book.blocks[start + 1:end] if b.kind in ("p", "break") and "<table" not in b.html]
        if sum(b.kind == "p" for b in found) > 3:  # no la portadilla ni el índice
            blocks, text = [book.blocks[start]], found
            break
    text = text or [convert.Block("p", 1, "La lluvia no había parado en tres días cuando la puerta del archivo se abrió sin "
                                          "que nadie la tocara.")]
    text *= 1 + LETTERS // max(sum(len(b.html) for b in text), 1)
    letters = 0
    for block in text:
        letters += len(block.html)
        blocks.append(block)
        if letters > LETTERS:
            break
    return convert.Book(book.title, book.author, b"", blocks, [0], series=book.series, volume=book.volume,
                        named_styles=book.named_styles)


def _pictures(doc, pages):
    out = {}
    for view, number in pages.items():
        if number is not None and number < len(doc):
            page = doc[number]
            scale = WIDTH / page.rect.width
            out[view] = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale)).tobytes("png")
    return out


def compare(book, options, path=None, companion=None, letters=(), progress=None):
    """book: el de sample. {"model", "result": {vista: PNG}, "fonts": letras del modelo que no se pueden usar, y con path, "reference"}. Con un
    documento que no sirve de modelo, solo {"error": motivo}. letters: las que antes se buscan en Google Fonts. progress(hecho, 100)."""
    out = {}
    template = options["template"]
    if path:
        try:
            download(letters)
            with tempfile.TemporaryDirectory(prefix="lnepub-modelo-", ignore_cleanup_errors=True) as folder:
                ref, pages, shown = read_model(path, companion, folder, stage(progress, 0, 85))
                out["model"] = {}
                if pages:
                    with pymupdf.open(shown) as doc:
                        out["model"] = _pictures(doc, pages)
        except (ValueError, OSError, RuntimeError) as e:  # RuntimeError: los fallos de MuPDF
            return {"error": str(e) or type(e).__name__}
        out["reference"] = ref
        template = template | {"reference": ref}
    ref = template.get("reference", {})
    out["fonts"] = unusable_fonts(ref)
    if "h2" in ref:  # su estilo también se ve
        book.blocks.insert(len(book.blocks) // 2, convert.Block("heading", 1, "Subtítulo de muestra"))
    with tempfile.TemporaryDirectory(prefix="lnepub-modelo-", ignore_cleanup_errors=True) as folder:
        target = Path(folder) / "muestra.pdf"
        convert.write_pdf(book, [(0, convert._plain(book.blocks[0]))], target, MODEL_SIZE,
                          stage(progress, 85 if path else 0, 100), **options | {"template": template})
        with pymupdf.open(target) as doc:
            out["result"] = _pictures(doc, dict(zip(VIEWS, range(3))))
    return out
