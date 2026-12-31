"""Matriz de conversiones: un libro conocido entra en un formato, pasa por la aplicación y se lee la salida con lectores propios.
«fiel» conserva el diseño del original; «refluida» lo rehace con el de la aplicación. Las rutas largas miran cada paso."""
import io
import os
import time
import unicodedata
from collections import Counter
from pathlib import Path

from PIL import Image

from benchmarks.core import family
from benchmarks.evaluation import metrics, reading
from benchmarks.evaluation.epub import official
from benchmarks.generators import known, paper

# Contenido de cada libro: opciones de known() y de su escritor
CONTENT = {"novela ilustrada": {}, "notas al pie": {"notes": True}, "tabla": {"table": True}, "capitular": {"drop": True},
           "enlaces": {"links": True}, "columnas": {"columns": 2}, "encabezado y pie": {"header": "Crónicas de Lunaria", "footer": "{}"},
           "fuente propia": {"font": True}, "EPUB 2": {"version": 2, "notes": True},
           "inglés": {"lang": "en", "notes": True}, "japonés": {"lang": "ja"}, "chino": {"lang": "zh"}, "coreano": {"lang": "ko"},
           "todo junto": {"notes": True, "table": True, "links": True, "drop": True}}
ONLY = {"pdf": ("columnas", "encabezado y pie"), "epub": ("EPUB 2", "fuente propia"), "docx": ("columnas", "encabezado y pie", "fuente propia")}
WRITER = ("columns", "header", "footer", "font", "version")


def contents(source):
    special = {name for names in ONLY.values() for name in names}
    return [name for name in CONTENT if name not in special or name in ONLY[source]]


def _picture(rng, number):
    data = paper.picture(rng, 300, 390)
    out = io.BytesIO()
    Image.open(io.BytesIO(data)).save(out, "JPEG", quality=88)
    return out.getvalue()


def make(case, source, scan=False, **size):
    """(libro conocido, archivo)."""
    options = dict(CONTENT["novela ilustrada" if scan else case.cycle("contenido", contents(source))])
    how = {k: options.pop(k) for k in WRITER if k in options}
    book = known.known(case.rng, _picture, **{**options, **size})
    path = case.dir / f"original.{source}"
    if source == "docx":
        how = {"font": "Bitter" if how.pop("font", False) else "", **{k: v for k, v in how.items() if k != "footer"}}
    if source == "pdf":
        how["scan"] = scan
    getattr(known, source)(book, path, **how)
    data = path.read_bytes()
    case.keep(path.name, data)
    case.content(*book.paragraphs, *book.notes, repr(sorted(how.items())))
    return book, path


def convert(case, path, target, faithful, name):
    """Lo que hace la ventana al abrir un archivo y exportarlo. Devuelve (archivo, avisos)."""
    from lnc.motor import convert as engine
    before = case.seconds
    book = case.engine(engine.analyze, path)
    case.value(f"{name}: leer (s)", case.seconds - before)
    rows = [(k, book.blocks[k].title or metrics.visible(book.blocks[k].html)) for k in book.candidates]
    out, before = case.dir / f"{name}.{target}", case.seconds
    if target == "docx":
        case.engine(engine.write_docx, book, rows, out)
    elif target == "pdf":
        case.engine(engine.write_pdf, book, rows, out, "A5", contents=False)
    elif faithful:
        case.engine(engine.write_epub, book, rows, out, style=engine.ORIGINAL, contents=False)
    else:
        case.engine(engine.write_epub, book, rows, out, contents=False, rebuild_epub=True)
    case.value(f"{name}: escribir (s)", case.seconds - before)
    case.value(f"{name}: tamaño (KB)", out.stat().st_size / 1024)
    case.keep(out.name, out.read_bytes())
    return out


def judge(case, book, path, name, *, recall=1.0, exact=True, marks=True, headings=True):
    """Compara lo que se lee en el archivo con el libro conocido. exact: respeta mayúsculas y signos; si no, solo letras."""
    kind = path.suffix[1:]
    got = reading.pdf(path, book.notes) if kind == "pdf" else reading.READ[kind](path)
    solid = book.lang in known.CJK
    flat = lambda text: " ".join(reading.letters(text)) if solid else " ".join(filter(None, map(reading.letters, text.split()))) if not exact or kind == "pdf" else text
    notes = {reading.letters(n) for n in book.notes}
    titles = {reading.letters(t) for t in book.headings}  # «Capítulo 1: X» puede salir en dos líneas, sin los dos puntos

    def body(texts):
        """Sin separadores, sin las notas (van aparte) y sin el título que solo encabeza las notas."""
        kept = []
        for t in texts:
            plain = reading.letters(t)
            if plain and plain.lstrip("0123456789") not in notes and plain.rstrip("0123456789") not in notes and plain not in ("Notas", "Notes"):
                kept.append(" ".join(filter(None, map(reading.letters, t.split()))) if not solid and plain in titles else flat(t))
        return kept
    d = metrics.judge(case, body(book.paragraphs), body(got.paragraphs), min_recall=recall, min_f1=0.97 if recall == 1 else 0.6, name=name, boundaries=kind != "pdf")
    case.value(f"{name}: texto (%)", 100 * d.matched / max(1, d.truth))
    whole = reading.letters(got.notes + " ".join(got.paragraphs))
    missing = [n for n in book.notes if reading.letters(n) not in whole]
    if book.notes:
        case.count("notas", len(book.notes) - len(missing), len(book.notes))
        case.check(f"{name}: notas", not missing, book.notes, missing, critical=True)
    kept, ordered = reading.same_images([reading.color(i) for i in book.images], got.images)
    case.count("ilustraciones", kept, len(book.images))
    case.check(f"{name}: ilustraciones", kept == len(book.images), len(book.images), f"{kept} de {len(got.images)}", critical=True)
    case.check(f"{name}: ilustraciones en orden", ordered)
    case.check(f"{name}: enlaces internos", not got.broken, "", got.broken[:5])
    if headings:
        # el OCR se come tildes («Capitulo»): eso ya cuenta como palabra mal leída, no como capítulo perdido
        read = reading.letters if exact else lambda t: reading.letters("".join(c for c in unicodedata.normalize("NFD", t) if not unicodedata.combining(c)))
        plain = lambda texts: [t for t in map(read, texts) if t not in ("Notas", "Notes", "Contenido")]
        want, found = plain(book.headings), plain(got.toc if kind == "pdf" else got.headings)
        case.count("capítulos", sum(t in found for t in want), len(want))
        case.check(f"{name}: capítulos", want == found, book.headings, got.toc if kind == "pdf" else got.headings)
        if kind == "epub":
            case.check(f"{name}: índice", [t for t in plain(got.toc) if t in want] == want, book.headings, got.toc)
    if marks:
        for style, what in (("i", "cursivas"), ("b", "negritas")):
            want, pool = book.marked(style), " ".join(got.marks[style])
            lost = [t for t in want if reading.letters(t) not in reading.letters(pool)]
            case.count(what, len(want) - len(lost), len(want))
            case.check(f"{name}: {what}", not lost, want[:5], lost[:5])
    if book.links:
        lost = [link for link in book.links if link not in got.links]
        case.count("enlaces", len(book.links) - len(lost), len(book.links))
        case.check(f"{name}: enlaces de fuera", not lost, book.links, got.links)
    if kind == "epub":
        from lnc.motor import convert as engine
        case.equal(f"{name}: EPUB válido", [], engine.check_epub(path))
        official(case, path)
    return got


def _fidelity(case, before, after):
    """Las notas de «Comparar» en PDF → PDF. Se apuntan, no aprueban ni suspenden: una edición refluida cambia de aspecto a propósito."""
    from lnc.motor import fidelity
    if not hasattr(fidelity, "scores"):
        return  # un árbol de antes, que aún no daba notas
    report = fidelity.audit(before, after)
    rows = fidelity.scores(report)
    for score in rows:
        if score.value is not None:
            case.value(f"fidelidad · {score.name} (%)", score.value)
    text = next(s.value for s in rows if s.name == "Texto")
    if text is not None:
        case.check("fidelidad: el comparador no ve texto perdido", text >= 97, "≥ 97 %", f"{text:.1f} %")


def route(case, *formats, faithful=False, scan=False, **size):
    book, path = make(case, formats[0], scan, **size)
    first, how = path, {}
    if formats[0] == "pdf":  # la capitular y las columnas de un PDF se deducen: se admite el párrafo dudoso, no la palabra perdida
        how = {"recall": 0.97, "exact": False, "marks": False} if scan else {}
    for n, target in enumerate(formats[1:], 1):
        name = f"{n} {formats[n - 1]} a {target}"
        path = convert(case, path, target, faithful, name)
        judge(case, book, path, name, **how)
    if first.suffix == path.suffix == ".pdf" and not scan and len(formats) == 2:
        _fidelity(case, first, path)


SINGLE = {("pdf", "epub"): "difícil", ("pdf", "docx"): "difícil", ("pdf", "pdf"): "difícil", ("epub", "pdf"): "media", ("epub", "docx"): "media",
          ("docx", "epub"): "media", ("docx", "pdf"): "media", ("docx", "docx"): "media", ("epub", "epub"): "media"}
for pair, hard in SINGLE.items():
    family("conversion", "-".join(pair), hard, variants=10 ** 5)(
        lambda case, pair=pair: route(case, *pair))


@family("conversion", "epub-epub-fiel", "control", variants=10 ** 5)
def faithful_epub(case):
    """Un EPUB abierto y guardado sin cambios, con su propio diseño."""
    route(case, "epub", "epub", faithful=True)


@family("conversion", "escaneo-epub", "extrema", weight=0.2)
def scanned(case):
    """Un PDF hecho de fotos: el texto sale del OCR. Se admite un 3 % de palabras mal leídas; las láminas de una foto no se separan."""
    from lnc.motor import convert as engine
    if not Path(engine.TESSDATA if hasattr(engine, "TESSDATA") else "tessdata").exists():
        case.blocked("falta tessdata/")
    book, path = make(case, "pdf", scan=True, chapters=2, paragraphs=4, pictures=False, marks=False)
    out = convert(case, path, case.cycle("salida", ("epub", "docx")), False, "1 escaneo")
    judge(case, book, out, "1 escaneo", recall=0.97, exact=False, marks=False)


ROUND = (("epub", "docx", "epub"), ("docx", "epub", "docx"), ("pdf", "epub", "pdf"), ("epub", "pdf", "epub"), ("pdf", "docx", "pdf"), ("docx", "pdf", "docx"))
for path in ROUND:
    family("conversion", "vuelta-" + "-".join(path), "difícil", variants=10 ** 5, weight=0.5)(
        lambda case, path=path: route(case, *path))


@family("conversion", "largo", "extrema", levels=("endurance",))
def long(case):
    """Una novela de unas 170 000 palabras: tiempo, memoria y nada perdido. Las palabras se cuentan sin alinearlas (alinear
    dos listas así tarda más que convertirlas): del orden se encargan las rutas cortas."""
    formats = case.cycle("ruta", ("epub-pdf-epub", "docx-epub-docx", "epub-docx-epub")).split("-")
    book, path = make(case, formats[0], chapters=40, paragraphs=140)
    words = lambda texts: Counter(filter(None, (reading.letters(w) for t in texts for w in t.split())))
    want = words(book.paragraphs)
    for n, target in enumerate(formats[1:], 1):
        name = f"{n} {formats[n - 1]} a {target}"
        path = convert(case, path, target, False, name)
        got = reading.READ[target](path)
        lost = want - words([*got.paragraphs, got.notes])
        case.count("palabras que siguen", want.total() - lost.total(), want.total())
        case.check(f"{name}: no falta texto", not lost, "", lost.most_common(8), critical=True)
        found = got.toc if target == "pdf" else got.headings
        case.check(f"{name}: capítulos", [h for h in map(reading.letters, found) if h not in ("Notas", "Notes", "Contenido")]
                   == list(map(reading.letters, book.headings)), len(book.headings), len(found))


@family("conversion", "real", "extrema", levels=("endurance",))
def real(case):
    """Los libros de LNC_MUESTRAS (carpetas separadas por «;»), que nunca van al repositorio: cada uno en los tres formatos. No hay
    respuesta conocida, así que se compara con lo que lee otro lector; solo se apuntan números, no texto."""
    from benchmarks import catalog
    books = catalog.books(os.environ.get("LNC_MUESTRAS", ""))
    if not books:
        case.skip("LNC_MUESTRAS no dice dónde hay libros")
    jobs = [(b, t) for b in books for t in ("epub", "docx", "pdf")]
    if case.n >= len(jobs):
        case.skip("no hay más libros")
    path, target = jobs[case.n]
    case.apply("libro", f"{path.suffix[1:]}-{catalog.digest(path)}")
    case.apply("salida", target)
    case.content(catalog.digest(path), target)
    start = time.perf_counter()
    out = convert(case, path, target, path.suffix == ".epub", "1 real")
    case.files.clear()  # un libro de verdad no se copia al informe
    case.value("1 real: total (s)", time.perf_counter() - start)
    source, got = reading.READ[path.suffix[1:]](path), reading.READ[target](out)
    want, have = catalog.words(source), catalog.words(got)
    lost, extra = (want - have).total(), (have - want).total()
    case.count("palabras del original que siguen", want.total() - lost, want.total())
    case.value("1 real: palabras del original que siguen (%)", 100 * (1 - lost / max(1, want.total())))
    case.value("1 real: palabras nuevas (%)", 100 * extra / max(1, have.total()))
    # un PDF pierde a propósito cabeceras, folios, créditos y el índice; un EPUB o un Word no pierden nada
    least = 0.93 if path.suffix == ".pdf" else 0.995
    case.check("sigue el texto", lost <= (1 - least) * want.total(), f"≥ {least:.1%}", f"{1 - lost / max(1, want.total()):.2%}", critical=True)
    case.check("ilustraciones", len(got.images) >= min(len(source.images), 1), len(source.images), len(got.images))
    case.check("enlaces internos", len(got.broken) <= len(source.broken), len(source.broken), len(got.broken))
    if target == "epub":
        from lnc.motor import convert as engine
        before = engine.check_epub(path) if path.suffix == ".epub" else []  # lo que el original ya traía no es de la conversión
        case.check("EPUB sin avisos nuevos", len(found := engine.check_epub(out)) <= len(before), len(before), len(found))
