"""Tiempos, memoria y tamaño de la ventana y de los formatos con libros sintéticos. No es parte de la suite.

    python -m tests.roadmap_bench [páginas]...    (30, 300 y 3000 si no se dice)

Una línea JSON por libro, con segundos y MB. «parada» es el rato más largo en que la ventana no atendió a nadie durante ese paso. Cada
libro va en su proceso, uno detrás de otro, y la memoria es el máximo de la ventana y el de su proceso de trabajo."""
import faulthandler
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pymupdf

LINE = "El faro se encendía cada noche y nadie recordaba quién subía a"
END = "hacerlo cuando llovía."


def make(path, pages):
    """PDF de pages páginas, con un capítulo cada 15 y una ilustración cada 60."""
    doc = pymupdf.open()
    picture = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 300, 400), False)
    picture.clear_with(200)
    image = picture.tobytes("png")
    for n in range(pages):
        page = doc.new_page(width=420, height=595)
        writer = pymupdf.TextWriter(page.rect)
        y = 60
        if n % 15 == 0:
            writer.append((150, 80), f"Capítulo {n // 15 + 1}", fontsize=20)
            y = 130
        if n % 60 == 30:
            page.insert_image(pymupdf.Rect(60, 80, 360, 480), stream=image)
            continue
        k = 0
        while y < 540:
            first, last = k % 5 == 0, k % 5 == 4
            writer.append((60 if first else 45, y), f"{END} {n}-{k}." if last else LINE, fontsize=11)
            y, k = y + 15, k + 1
        writer.write_text(page)
    doc.save(path, garbage=1, deflate=True)
    doc.close()


def tracked(work, log, report, *args, progress=None):
    """work en el proceso de trabajo, que apunta en log los MB que llegó a ocupar."""
    from tests.translation_bench import peak_memory
    try:
        return work(*args, **({"progress": progress} if report else {}))
    finally:
        with open(log, "a", encoding="utf-8") as f:
            f.write(f"{work.__name__} {peak_memory():.0f}\n")


def export(h, out, work, *extra):
    chapters, removed, breaks = h.prepare_output()
    h.run(work, (h.book, chapters, str(out), removed, h.write_options(breaks), *extra), lambda problems: None, report=True)


def one(pages):
    faulthandler.dump_traceback_later(100, repeat=True)  # un paso que se queda parado dice dónde
    from PySide6.QtCore import QTimer

    from lnc.motor import convert
    from lnc.sesion.conversion import _write_book_epub, _write_docx, _write_pdf
    from lnc.ventana import app
    from tests import helpers
    from tests.translation_bench import peak_memory
    out = {"páginas": pages}
    with tempfile.TemporaryDirectory(prefix="lnepub-banco-", ignore_cleanup_errors=True) as temp:
        helpers.TMP = Path(temp)
        book = Path(temp) / "libro.pdf"
        make(book, pages)
        out["PDF MB"] = round(book.stat().st_size / 1e6, 1)
        root, h = helpers.visible_window()
        app.workers.STANDBY = True  # como en la aplicación: el proceso de trabajo ya espera arrancado
        sys.modules["lnc.ventana.app.quality"].QUALITY_THREAD = True
        h.warm_worker()
        time.sleep(8)
        run, log = h.run, Path(temp) / "memoria.txt"
        h.run = lambda work, args, done, report=False, **kw: run(tracked, (work, str(log), report, *args), done, report=report, **kw)
        gap, last = [0.0], [time.perf_counter()]

        def beat():
            now = time.perf_counter()
            gap[0], last[0] = max(gap[0], now - last[0]), now
        timer = QTimer()
        timer.timeout.connect(beat)
        timer.start(5)

        def step(name, work, ready=lambda: True):
            gap[0], last[0] = 0.0, time.perf_counter()
            start = time.perf_counter()
            work()
            app.qtk.app().processEvents()
            while not ready():
                app.qtk.app().processEvents()
                time.sleep(0.002)
            beat()
            out[name] = round(time.perf_counter() - start, 2)
            print(name, out[name], file=sys.stderr, flush=True)
            if gap[0] > 0.1:
                out[f"{name} (parada)"] = round(gap[0], 2)
        step("abrir", lambda: h.open_path(str(book)), lambda: h.book is not None and not h.done)
        out["bloques"], out["capítulos"] = len(h.book.blocks), len(h.tree.get_children())
        step("informe de calidad", lambda: None, lambda: not h.quality_due and not h.quality_busy)
        rows = h.tree.get_children()
        step("vista previa", lambda: h.tree.selection_set(rows[len(rows) // 2]))
        k = next(i for i in range(len(h.book.blocks) // 2, len(h.book.blocks)) if h.book.blocks[i].kind == "p")
        step("editar", lambda: h.apply_edits([[k, k + 1, "Un párrafo nuevo."]], h.tree.current()))
        step("deshacer", h.undo)
        step("guardar", h.save_review)
        editor = []
        step("abrir el editor", lambda: editor.append(h.edit_text()))
        editor[0].win.close()
        made = {ext: Path(temp) / f"salida{ext}" for ext in (".epub", ".pdf", ".docx")}
        for ext, work, extra in ((".epub", _write_book_epub, [None]), (".pdf", _write_pdf, [next(iter(convert.PDF_SIZES))]),
                                 (".docx", _write_docx, [])):
            step(ext[1:].upper(), lambda work=work, ext=ext, extra=extra: export(h, made[ext], work, *extra), lambda: not h.done)
        out |= {f"{ext} MB": round(p.stat().st_size / 1e6, 1) for ext, p in made.items() if p.is_file()}
        out["memoria ventana MB"] = round(peak_memory())
        out["memoria trabajo MB"] = {name: int(size) for name, size in map(str.split, log.read_text(encoding="utf-8").splitlines())}
        root.destroy()
    print(json.dumps(out, ensure_ascii=False), flush=True)
    os._exit(0)  # Chromium tarda en soltar el proceso


if __name__ == "__main__":
    if sys.argv[1:2] == ["--uno"]:
        one(int(sys.argv[2]))
    else:
        for size in sys.argv[1:] or ("30", "300", "3000"):
            subprocess.run([sys.executable, "-m", "tests.roadmap_bench", "--uno", size])  # sin check: Chromium, cortado de golpe, a veces da un acceso inválido
