"""Banco del importador de estilos: rehace el principio de un capítulo del modelo con el estilo que se midió en él y
puntúa cuánto se parecen las dos páginas. 100 es la misma tinta en los mismos sitios. De un Word usa solo sus estilos, y lo compara
con el PDF del mismo nombre que tenga al lado.

    python -m tests.reference_bench <salida> <PDF, Word o carpeta>...

Escribe en la salida una hoja por documento (modelo y copia, tres páginas) y notas.txt, de peor a mejor. El análisis de cada
libro se guarda en <salida>/../analisis: las vueltas siguientes solo pagan el importador."""
import faulthandler
import hashlib
import pickle
import sys
import time
import traceback
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pymupdf
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageStat

from lnc.motor import convert
from lnc.motor.design.import_reference import read_model
from lnc.motor.typeset import MODEL_SIZE

WIDTH = 420
PAGES = 3  # páginas seguidas que se comparan desde el principio del capítulo


def picture(page, width=WIDTH):
    scale = width / page.rect.width
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def likeness(model, copy):
    """Tinta en común, de 0 a 100. El desenfoque perdona un punto o dos, no una línea de más."""
    def ink(im):
        return ImageChops.invert(im.convert("L").resize((210, 297))).filter(ImageFilter.GaussianBlur(2))
    a, b = ink(model), ink(copy)
    whole = ImageStat.Stat(a).sum[0] + ImageStat.Stat(b).sum[0]
    return 100 * (1 - ImageStat.Stat(ImageChops.difference(a, b)).sum[0] / whole) if whole else 100


def chapter(book, page):
    """El capítulo que empieza en esa página, solo él."""
    starts = [i for i in book.candidates if book.blocks[i].page - 1 == page] or book.candidates[:1]
    first = starts[0] if starts else next(i for i, b in enumerate(book.blocks) if b.page - 1 >= page)
    after = [i for i in book.candidates if book.blocks[i].page > book.blocks[first].page]
    blocks = [b for b in book.blocks[first:after[0] if after else None] if b.kind != "image"]
    blocks = [b for b in blocks if b.page <= blocks[0].page + 2 * PAGES]
    return convert.Book(book.title, book.author, b"", blocks, [0] if starts else [], named_styles=book.named_styles)


def measure(job):
    faulthandler.enable()  # MuPDF puede cerrar el proceso sin decir dónde
    path, out = job
    seen, real = [], convert.analyze

    def analyze(source, *args, **kwargs):
        origin = path.with_suffix(".docx") if Path(source).suffix == ".docx" else path  # del PDF puede llegar solo un trozo
        kept = out.parent / "analisis" / (hashlib.md5(str(origin.resolve()).encode()).hexdigest() + ".pkl")
        if not kept.exists():
            kept.parent.mkdir(exist_ok=True)
            kept.write_bytes(pickle.dumps(real(source, *args, **kwargs)))
        seen.append(pickle.loads(kept.read_bytes()))
        return seen[-1]
    convert.analyze = analyze
    clock = time.time()
    try:
        styles, path = path, path.with_suffix(".pdf")  # un Word se compara con el PDF que tenga al lado
        ref, pages, _ = read_model(path)
        if styles != path:
            ref = read_model(styles)[0]
        spent = time.time() - clock
        start = pages.get("start") or 0
        part = chapter(seen[0], start)
        chapters = [(0, convert._plain(part.blocks[0]))] if part.candidates else []
        with pymupdf.open(path) as model:
            written = [p.number for p in model.pages(start) if len(p.get_text()) > 60][:PAGES]  # sin las láminas
        first = written[0] % 2  # una página par del modelo se compara con una par
        if first:
            part.blocks[:0] = [convert.Block("heading", 1, "·")]
            part.candidates[:] = [0, *(i + 1 for i in part.candidates)]
            chapters = [(0, "·"), *((i + 1, title) for i, title in chapters)]
        name = path.stem[:60] + " (Word)" * (styles != path)
        target = out / "pdf" / (name + ".pdf")
        convert.write_pdf(part, chapters, target, MODEL_SIZE, template={"reference": ref}, contents=False)
        with pymupdf.open(path) as model, pymupdf.open(target) as copy:
            pairs = [(picture(model[a]), picture(copy[b])) for a, b in zip(written, range(first, len(copy)))]
        marks = [likeness(a, b) for a, b in pairs]
        high = max(im.height for pair in pairs for im in pair)
        sheet = Image.new("RGB", (len(pairs) * (2 * WIDTH + 30), high + 18), "#777")
        for n, pair in enumerate(pairs):
            for side, im in enumerate(pair):
                sheet.paste(im, (n * (2 * WIDTH + 30) + side * (WIDTH + 6), 18))
        ImageDraw.Draw(sheet).text((4, 3), f"{path.stem[:80]}   " + " ".join(f"{m:.0f}" for m in marks), fill="white")
        sheet.save(out / (name + ".png"))
        return marks[0], sum(marks) / len(marks), spent, name, ref
    except Exception:
        return -1, -1, time.time() - clock, path.stem + "\n" + traceback.format_exc(limit=-3), {}
    finally:
        convert.analyze = real


def main(out, *sources):
    out = Path(out)
    (out / "pdf").mkdir(parents=True, exist_ok=True)
    paths = []
    for source in map(Path, sources):
        paths += sorted(p for p in source.rglob("*") if p.suffix.lower() == ".pdf" or p.suffix == ".docx" and p.with_suffix(".pdf").exists()) if source.is_dir() else [source]
    with ProcessPoolExecutor(2, max_tasks_per_child=8) as pool:  # un Pool se queda esperando si un proceso se cierra solo
        rows = sorted(pool.map(measure, [(p, out) for p in paths]), key=lambda r: r[:2])
    lines = [f"{first:5.1f} {mean:5.1f} {spent:5.1f}s {name}" for first, mean, spent, name, _ in rows]
    good = [r for r in rows if r[0] >= 0]
    lines.append(f"media {sum(r[0] for r in good) / max(1, len(good)):.1f} {sum(r[1] for r in good) / max(1, len(good)):.1f}"
                 f" · {len(good)} de {len(rows)} documentos")
    (out / "notas.txt").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main(*sys.argv[1:])
