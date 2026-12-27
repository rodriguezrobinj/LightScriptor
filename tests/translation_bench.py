"""Mediciones de la traducción con proveedor simulado, sin red ni claves. No es parte de la suite.

    python tests/translation_bench.py consumo
    python tests/translation_bench.py motor 10000 50000 100000
    python tests/translation_bench.py ventana 10000

Con PYTHONPATH apuntando a otra copia del repositorio mide aquella: así se compara con antes con el mismo corpus. Escribe
una línea JSON por medida."""
import json
import os
import platform
import queue
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
# Detrás de PYTHONPATH, que puede traer otra copia de lnc, y delante de site-packages, que tiene su propio «tests»
sys.path.insert(1 + bool(os.environ.get("PYTHONPATH")), str(HERE))

from lnc.motor import translate  # noqa: E402
from tests import translation_tools as tools  # noqa: E402

NAME = "DeepSeek"


def peak_memory():
    """MB que ha llegado a ocupar este proceso."""
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD), ("peak", ctypes.c_size_t)] + [
            (f"x{n}", ctypes.c_size_t) for n in range(7)]

    data = Counters()
    data.cb = ctypes.sizeof(data)
    get = ctypes.windll.psapi.GetProcessMemoryInfo
    get.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    ctypes.windll.kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    get(ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(data), data.cb)
    return round(data.peak / 1e6, 1)


def written():
    """Bytes que ha escrito este proceso."""
    import ctypes
    from ctypes import wintypes
    found = (ctypes.c_ulonglong * 6)()
    get = ctypes.windll.kernel32.GetProcessIoCounters
    get.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    ctypes.windll.kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    get(ctypes.windll.kernel32.GetCurrentProcess(), found)
    return found[4]


def tokens(text):
    return getattr(translate.extras, "_tokens_of", None)(text)  # la cuenta de antes


def say(**data):
    print(json.dumps(data, ensure_ascii=False), flush=True)


def rows_of(chapters):
    """[(capítulo, texto)] en orden, con el título de cada uno."""
    return [(c, t) for c, (title, lines) in enumerate(chapters) for t in (title, *lines)]


def old_groups(chapters, chapter=True):
    """Los grupos como los armaba la ventana: cada texto una vez en todo el libro."""
    groups, seen = [], set()
    for title, lines in chapters:
        texts = [translate._hide_icons(t) for t in (title, *lines)]
        items = [(translate.key(t), t) for t in dict.fromkeys(texts) if translate.key(t) not in seen]
        seen.update(k for k, _ in items)
        if items:
            groups.append({"items": items, "context": [], "chapter": "\n".join(texts) if chapter else ""})
    return groups


def old_run(chapters, fake, chapter=True, workers=3):
    from lnc.ventana.translation import jobs
    out = queue.Queue()
    job = {"engine": NAME, "src": "en", "dst": "es", "key": "falsa", "model": "falso", "base": "", "glossary": [],
           "style": {"variant": "", "honorifics": True}, "workers": workers, "groups": old_groups(chapters, chapter)}
    with tools.offline(fake):
        jobs._translate_thread(job, out, threading.Event())
    done = {}
    for event in out.queue:
        if event[0] == "done":
            done.update(event[1])
        elif event[0] in ("error", "log"):
            raise SystemExit(event[1])
    return done


def new_run(chapters, fake, profile, folder, workers=3):
    """El trabajo entero como lo hace la ventana: identidad de los párrafos, plan, peticiones, base de datos y copia."""
    from lnc.sesion import translation
    from lnc.util import sidefiles
    sidefiles.SETTINGS = Path(folder) / "datos" / "ajustes.json"
    translate.forget_limiters()
    before = written()
    book = translation.open_book(Path(folder) / "Libro.pdf")
    places = book.place([(title, [translate._hide_icons(t) for t in (title, *lines)]) for title, lines in chapters])
    order = translate.Order(NAME, "en", "es", profile=profile, style={"variant": "", "honorifics": True}, workers=workers)
    ids, saves, deliver = [p.id for p in places], [], book.deliver
    start = time.perf_counter()
    estimate = translation.plan_for(book, order, ids).estimate()
    plan = time.perf_counter() - start

    def timed(*args):
        begin = time.perf_counter()
        try:
            return deliver(*args)
        finally:
            saves.append(time.perf_counter() - begin)

    book.deliver = timed
    with tools.offline(fake):
        job = translation.Job(book, order, ids, "falsa").start()
        job.wait()
    if job.state != "terminado":
        raise SystemExit(f"{job.state}: {job.error}")
    book.close()
    saves.sort()
    return {"saved": len(book.entries), "estimate": estimate, "plan_s": plan, "save_s": statistics.median(saves),
            "save_p95": saves[int(len(saves) * .95)], "bytes": written() - before}


def consumo():
    """240 párrafos de 200 letras en un capítulo, como en la auditoría: peticiones y tokens de entrada de verdad."""
    chapters = tools.corpus(letters=200, chapters=1, paragraphs=240, marks=False, dialogue=False)
    texts = [t for _, t in rows_of(chapters)]
    if not hasattr(translate, "PROFILES"):
        for chapter in (True, False):
            fake = tools.FakeTransport(say=tools.spanish)
            done = old_run(chapters, fake, chapter)
            say(medida="consumo", motor="anterior", capitulo=chapter, peticiones=len(fake.calls), parrafos=len(done),
                entrada=fake.tokens(tokens), estimado=translate.estimate_cost(texts, "falso")["input"])
        return
    for profile in translate.PROFILES:
        with tempfile.TemporaryDirectory(prefix="lnepub-", ignore_cleanup_errors=True) as folder:
            fake = tools.FakeTransport(say=tools.spanish)
            got = new_run(chapters, fake, profile, folder)
            say(medida="consumo", motor="nuevo", perfil=profile, peticiones=len(fake.calls), parrafos=got["saved"],
                entrada=fake.tokens(translate.count_tokens), estimado=got["estimate"]["input"])


def motor(sizes, repeats=3):
    """Planificar, pedir, guardar: con proveedor que contesta al momento. Un caso repartido en 300 capítulos y otro en
    un capítulo gigante."""
    for size in sizes:
        for count in (300, 1):
            chapters = tools.corpus(letters=60, chapters=count, paragraphs=size // count, marks=False, dialogue=False)
            runs = []
            for _ in range(repeats):
                with tempfile.TemporaryDirectory(prefix="lnepub-", ignore_cleanup_errors=True) as folder:
                    fake, start = tools.FakeTransport(say=tools.spanish), time.perf_counter()
                    if hasattr(translate, "PROFILES"):
                        got = new_run(chapters, fake, "equilibrado", folder)
                        runs.append({"total": time.perf_counter() - start, "plan": got["plan_s"], "guardar": got["save_s"],
                                     "p95_guardar": got["save_p95"], "bytes": got["bytes"], "peticiones": len(fake.calls)})
                        continue
                    from lnc.ventana.translation import storage
                    groups = old_groups(chapters)
                    plan = time.perf_counter() - start
                    done = {k: {"text": v, "hand": False, "src": "en", "dst": "es"}
                            for k, v in old_run(chapters, fake).items()}
                    path, begin = Path(folder) / "libro.lnepub.traduccion.json", time.perf_counter()
                    from lnc.util import sidefiles
                    sidefiles.write_json(path, {"src": "en", "dst": "es", "done": done})
                    save = time.perf_counter() - begin
                    # cada lote llegado volvía a escribir el archivo entero: de media, medio archivo por lote
                    runs.append({"total": time.perf_counter() - start, "plan": plan, "guardar": save, "p95_guardar": save,
                                 "bytes": path.stat().st_size * len(fake.calls) // 2, "peticiones": len(fake.calls)})
            middle = {k: round(statistics.median(r[k] for r in runs), 4) for k in runs[0]}
            say(medida="motor", apariciones=size, capitulos=count, memoria_mb=peak_memory(), **middle)


def ventana(sizes):
    """Lo que la ventana tarda en atender mientras llegan traducciones: huecos entre dos vueltas del bucle de Qt."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ["LNC_SIN_CHROMIUM"] = "1"
    from tests import helpers, runner
    runner.no_modal_dialogs()
    for size in sizes:
        with tempfile.TemporaryDirectory(prefix="lnepub-", ignore_cleanup_errors=True) as folder:
            os.environ["APPDATA"] = os.environ["LOCALAPPDATA"] = folder
            helpers.TMP = Path(folder)
            root, window = helpers.visible_window()
            window.pdf = helpers.make_novel()
            # la lista de la ventana principal tarda minutos con 100.000 bloques (23 s con 30.000): aquí se mide la de traducir
            window.show_book(tools.corpus_book(tools.corpus(letters=60, chapters=3, paragraphs=3, marks=False, dialogue=False)))
            window.book = tools.corpus_book(tools.corpus(letters=60, chapters=300, paragraphs=size // 300, marks=False,
                                                         dialogue=False))
            at = [n for n, b in enumerate(window.book.blocks) if b.kind == "heading"]
            window.translation_sections = lambda at=at, book=window.book: [
                (a, b, book.blocks[a].html) for a, b in zip(at, [*at[1:], len(book.blocks)])]
            fake = tools.FakeTransport(say=tools.spanish)
            with tools.offline(fake):
                start = time.perf_counter()
                win = window.translate_book()
                root.update()
                opened, parts = time.perf_counter() - start, win.parts
                parts["engine"].setCurrentIndex(parts["engine"].findText(NAME))
                parts["engine"].activated.emit(parts["engine"].currentIndex())
                parts["key"].setText("falsa")
                parts["src"].setCurrentIndex(parts["src"].findData("en"))
                parts["dst"].setCurrentIndex(parts["dst"].findData("es"))
                gaps, begin = [], time.perf_counter()
                parts["run"]()
                launched = time.perf_counter() - begin
                last = time.perf_counter()
                while parts["work"]["thread"] is not None and last - begin < 60:
                    root.update()
                    now = time.perf_counter()
                    gaps.append(now - last)
                    last = now
                    time.sleep(0.002)
                total = time.perf_counter() - begin
                gaps.sort()
                over = [g for g in gaps if g > 0.05]
                say(medida="ventana", parrafos=size, abrir_s=round(opened, 2), lanzar_s=round(launched, 2),
                    total_s=round(total, 1), acabo=parts["work"]["thread"] is None,
                    hechos=parts["work"]["count"], peticiones=len(fake.calls),
                    p95_ms=round(1000 * gaps[int(len(gaps) * .95)], 1), max_ms=round(1000 * gaps[-1]),
                    parada_s=round(sum(over), 1), memoria_mb=peak_memory())
            os._exit(0) if size == sizes[-1] else None


if __name__ == "__main__":
    what, *rest = sys.argv[1:] or ["consumo"]
    numbers = [int(n) for n in rest] or [10000]
    say(python=platform.python_version(), equipo=f"{platform.processor()} · {os.cpu_count()} hilos",
        lnc=str(Path(translate.__file__).parents[3]))
    {"consumo": lambda _: consumo(), "motor": motor, "ventana": ventana}[what](numbers)
