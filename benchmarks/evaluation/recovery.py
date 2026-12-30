"""Recuperación: un guardado que falla deja lo de antes entero, lo dice y no deja restos; repetirlo funciona. Los fallos se
simulan (disco lleno, archivo ocupado, corte del proceso): ni se llena el disco ni se toca un proceso que no sea del caso."""
import builtins
import contextlib
import dataclasses
import errno
import io
import json
import os
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from unittest.mock import patch

from benchmarks.core import family
from benchmarks.evaluation.epub import NOTE
from benchmarks.evaluation.metrics import visible
from benchmarks.generators import books


class _Full:
    """Un archivo abierto para escribir en un disco al que le quedan `left` bytes (los comparte con los demás)."""

    def __init__(self, file, left):
        self._file, self._left = file, left

    def write(self, data):
        size = len(data) if not isinstance(data, str) else len(data.encode("utf-8"))
        if size > self._left[0]:
            raise OSError(errno.ENOSPC, "No queda espacio en el disco", self._file.name)
        self._left[0] -= size
        return self._file.write(data)

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def __getattr__(self, name):
        return getattr(self._file, name)

    def __enter__(self):
        self._file.__enter__()
        return self

    def __exit__(self, *error):
        return self._file.__exit__(*error)

    def __iter__(self):
        return iter(self._file)


@contextlib.contextmanager
def full_disk(folder, room):
    """Bajo folder solo caben room bytes más. No llena nada: lo hace creer a open, Path.open y zipfile."""
    left, root = [room], os.path.normcase(str(folder))
    real = io.open

    def limited(file, mode="r", *args, **kwargs):
        out = real(file, mode, *args, **kwargs)
        inside = isinstance(file, (str, os.PathLike)) and os.path.normcase(os.path.abspath(file)).startswith(root)
        return _Full(out, left) if inside and set(mode) & set("wax+") else out

    with patch.object(builtins, "open", limited), patch.object(io, "open", limited):
        yield


@contextlib.contextmanager
def busy(target, times=None):
    """target está abierto por otro (OneDrive, el antivirus): no se puede sustituir. times: solo las primeras veces."""
    real, seen = os.replace, [0]

    def replace(src, dst, **kwargs):
        if os.path.normcase(os.path.abspath(dst)) == os.path.normcase(str(target)) and (times is None or seen[0] < times):
            seen[0] += 1
            raise PermissionError(errno.EACCES, "Lo usa otro proceso", str(dst))
        return real(src, dst, **kwargs)

    with patch.object(os, "replace", replace):
        yield seen


def _review(case, path, n):
    from lnc.util import sidefiles
    sidefiles.write_json(path, {"n": n, "edits": [[1, 2, f"texto {n} " * 400]]})


def _export(kind):
    def save(case, path, n):
        from lnc.motor import convert
        from lnc.motor.export import write_docx, write_html, write_text
        book, rows = case.books[n]
        if kind == "epub":
            convert.write_epub(book, rows, path)
        elif kind == "docx":
            write_docx(book, rows, path)
        elif kind == "html":
            write_html(book, rows, path, embed_images=False)
        else:
            write_text(book, rows, path, markdown=kind == "md", export_images=kind == "md")
    return save


def _theme(case, path, n):
    from lnc.motor import design
    design.export_theme(dataclasses.replace(design.DesignTheme(), base_style=("Clásico", "Moderno")[n]), path)


def _versions(case, path, n):
    from lnc.ventana import versions
    pdf = path.with_name(path.name.removesuffix(".lnepub.versiones.zip") + ".pdf")
    versions.append(pdf, {"name": f"v{n}", "state": {"n": n, "x": "y" * 4000}})


def _project(case, path, n):
    from lnc.sesion import projects
    from lnc.util import sidefiles
    source = path.parent / "Fuente.txt"
    source.write_text("Una línea.\n" * 50, encoding="utf-8")
    sidefiles.write_json(sidefiles.path(source, ".lnepub.json"), {"n": n, "x": "z" * 3000})
    projects.pack(source, path)


SAVERS = {"revisión": ("Libro.lnepub.json", _review), "epub": ("Libro.epub", _export("epub")), "docx": ("Libro.docx", _export("docx")),
          "html": ("Libro.html", _export("html")), "txt": ("Libro.txt", _export("txt")), "markdown": ("Libro.md", _export("md")),
          "tema": ("Tema.lnstyle", _theme), "versiones": ("Libro.lnepub.versiones.zip", _versions), "proyecto": ("Libro.lnproj", _project)}


def tree(folder):
    """{ruta: bytes} de todo lo que hay, para ver qué cambió."""
    return {str(p.relative_to(folder)): p.read_bytes() for p in Path(folder).rglob("*") if p.is_file()}


def _failed_save(case, kinds, trouble):
    what = case.cycle("guardado", kinds)
    name, save = SAVERS[what]
    place = case.dir / "libro ñ"
    place.mkdir()
    target = place / name
    case.books = [books.book(case.rng, chapters=2, paragraphs=4) for _ in range(2)]
    first = case.rng.random() < 0.7
    case.apply("había una versión anterior", first)
    if what == "proyecto":  # sus originales no son parte del guardado
        save(case, target, 0)
        if not first:
            target.unlink()
    elif first:
        save(case, target, 0)
    before = tree(place)
    error = None
    with trouble(case, place, target, before, what):
        try:
            case.engine(save, case, target, 1)
        except Exception as e:
            error = e
    after = tree(place)
    own = {"Fuente.txt", "Fuente.txt.lnepub.json", "Fuente.lnepub.json"}  # los escribe el caso, no el motor
    if error is None:
        case.check("si no avisa, está guardado", after.get(name) not in (None, before.get(name)), "guardado o error", "ni una cosa ni otra",
                   critical=True)
        case.unknown("el fallo simulado no llegó a tocar este guardado")
    lost = [k for k, data in before.items() if k not in own and after.get(k) != data]
    case.count("guardados fallidos que conservan lo anterior", not lost, 1)
    case.check("lo anterior sigue entero", not lost, "", lost, critical=True)
    left = [k for k in after if k not in before and k not in own]
    case.check("no deja restos", not left, "", left)
    case.check("lo dice", str(error).strip(), "un motivo", repr(error))
    case.engine(save, case, target, 1)
    case.check("al repetir, se guarda", tree(place).get(name) not in (None, before.get(name)), critical=True)


@family("recovery", "disco-lleno", "difícil")
def no_room(case):
    """El disco se llena a mitad de guardar cada tipo de archivo."""
    @contextlib.contextmanager
    def trouble(case, place, target, before, what):
        with full_disk(place, case.pick("bytes libres", (0, 1, 100, 1500, 6000))):
            yield
    _failed_save(case, tuple(SAVERS), trouble)


@family("recovery", "archivo-ocupado", "difícil")
def locked(case):
    """El destino está abierto por Word, un lector o OneDrive: no se puede sustituir."""
    @contextlib.contextmanager
    def trouble(case, place, target, before, what):
        with busy(target):
            yield
    _failed_save(case, tuple(SAVERS), trouble)


@family("recovery", "ocupado-un-momento", "media", variants=40)
def briefly_locked(case):
    """OneDrive suelta el archivo enseguida: la revisión se guarda sin molestar a nadie."""
    target = case.dir / "Libro.lnepub.json"
    _review(case, target, 0)
    times = case.cycle("veces", (1, 2, 3))
    with busy(target, times), patch.object(time, "sleep", lambda s: None):
        case.engine(_review, case, target, 1)
    case.equal("guardada", 1, json.loads(target.read_text("utf-8"))["n"], critical=True)


# Lo que hace el proceso que se va a cortar: guardar sin parar versiones distintas y completas
WRITER = """
import sys, json
from pathlib import Path
sys.path[:0] = [{root!r}, {lab!r}]
from benchmarks.pool import sandbox
sandbox(Path({box!r}), Path({root!r}))
import random
from benchmarks.evaluation import recovery
from benchmarks.generators import books
class Case: pass
case = Case()
case.books = [books.book(random.Random(n), chapters=2, paragraphs=4) for n in range(2)]
name, save = recovery.SAVERS[{what!r}]
target = Path({target!r})
save(case, target, 0)
print("listo", flush=True)
n = 0
while True:
    n += 1
    save(case, target, n % 2 if {what!r} != "revisión" else n)
"""


def whole(path):
    """El archivo se abre y está completo."""
    if path.suffix in (".epub", ".docx", ".zip", ".lnproj"):
        with zipfile.ZipFile(path) as z:
            return z.testzip() is None and bool(z.namelist())
    text = path.read_text("utf-8")
    if path.suffix == ".json":
        return bool(json.loads(text)["edits"])
    return text.rstrip().endswith("</html>") if path.suffix == ".html" else len(text) > 200


@family("recovery", "corte-del-proceso", "extrema", weight=0.15)
def killed(case):
    """El proceso muere en un momento al azar mientras guarda: queda la versión anterior o la nueva, nunca media, y otro proceso
    con las preferencias vacías puede volver a guardar encima."""
    import lnc
    what = case.cycle("guardado", ("revisión", "epub", "docx", "html", "markdown", "versiones"))
    name, save = SAVERS[what]
    place = case.dir / "obra"
    place.mkdir()
    target = place / name
    code = WRITER.format(root=str(Path(lnc.__file__).parents[1]), lab=str(Path(__file__).parents[2]), box=str(case.dir / "otro"),
                         what=what, target=str(target))
    child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        ready = child.stdout.readline().strip() == b"listo"
        wait = case.pick("ms hasta el corte", (3, 11, 27, 60, 140, 260)) / 1000
        case.content(what, wait, case.n)
        time.sleep(wait)
    finally:
        child.kill()
        error = child.communicate()[1].decode("utf-8", "replace")
    if not ready:
        case.check("el otro proceso guardó", False, "", error[-500:])
        return
    case.check("el archivo está entero", target.is_file() and whole(target), critical=True)
    case.count("cortes con el archivo entero", target.is_file() and whole(target), 1)
    left = {k for k in tree(place) if k.endswith(".tmp")}
    case.apply("dejó un temporal", bool(left))
    case.books = [books.book(case.rng, chapters=1, paragraphs=4) for _ in range(2)]
    for n in range(20):  # Windows tarda un instante en soltar los archivos del proceso muerto
        try:
            save(case, target, 1)
            break
        except OSError:
            time.sleep(0.05)
    case.check("se puede volver a guardar", whole(target), critical=True)
    still = {k for k in tree(place) if k.endswith(".tmp")}
    case.check("el siguiente guardado barre el resto" if what not in ("revisión", "versiones") else "a lo sumo un resto",
               not still if what not in ("revisión", "versiones") else len(still) <= 1, "", still)


@family("recovery", "traduccion-sin-disco", "difícil", weight=0.3)
def translation_without_disk(case):
    """El almacén de la traducción no se puede escribir un rato: lo traducido sigue en memoria, se avisa y se guarda después."""
    from lnc.sesion import translation
    from lnc.sesion.translation import service
    from lnc.util import sidefiles
    from tests.translation_tools import broken_disk
    many = case.pick("párrafos", (3, 10, 40))
    lines = [f"Line {n} by the old gate." for n in range(many)]
    pdf = case.dir / "Libro.pdf"
    with patch.object(sidefiles, "SETTINGS", case.dir / "ajustes.json"):
        found = translation.open_book(pdf)
        try:
            ids = [p.id for p in found.place([("Uno", lines)])]
            entry = lambda n: {"text": f"Línea {n}.", "hand": True, "src": "en", "dst": "es"}
            found.put({ids[0]: entry(0)})
            told = False
            with broken_disk():
                try:
                    found.put({ids[1]: entry(1), ids[2]: entry(2)})
                except OSError:
                    told = True
                case.check("lo dice", told or found.trouble, critical=True)
                case.equal("sigue en memoria", "Línea 1.", found.entries[ids[1]]["text"], critical=True)
            found.retry()
        finally:
            service.close_all()
        saved = {v["text"] for v in translation.read(pdf)["done"].values()}
        case.equal("todo guardado al volver el disco", {"Línea 0.", "Línea 1.", "Línea 2."}, saved, critical=True)


@family("recovery", "perfiles-ilegibles", "difícil")
def profiles_unreadable(case):
    """El perfil de los grupos no se puede leer un momento, o está dañado: aprender de un libro no borra lo de los demás."""
    from lnc.sesion import profiles
    from lnc.util import sidefiles
    how = case.cycle("problema", ("ocupado", "cortado", "vacío", "otra ventana"))
    with patch.object(sidefiles, "SETTINGS", case.dir / "ajustes.json"):
        place = profiles._profiles_path()
        for n in range(3):
            profiles._learn(f"Libro {n} [Grupo {n}].pdf", [(2, True)] * 6)
        good = place.read_text("utf-8")
        case.content(how, good, case.n)
        if how == "ocupado":
            real = Path.read_text

            def read(self, *args, **kwargs):
                if self == place:
                    raise PermissionError(errno.EACCES, "Lo usa otro proceso")
                return real(self, *args, **kwargs)
            with patch.object(Path, "read_text", read):
                case.engine(profiles._learn, "Otro [Nuevo].pdf", [(2, True)] * 6)
        elif how == "otra ventana":
            # con lo que lee cada versión del motor antes de escribir
            first = "_load_profiles" if hasattr(profiles, "_load_profiles") else "_read_profiles"
            real, other = getattr(profiles, first), []

            def read():
                data = real()
                if not other:  # entre leer y escribir, otra ventana guarda lo suyo
                    other.append(1)
                    with patch.object(profiles, first, real):
                        profiles._learn("Tercero [Rival].pdf", [(2, True)] * 6)
                return data
            with patch.object(profiles, first, read):
                case.engine(profiles._learn, "Otro [Nuevo].pdf", [(2, True)] * 6)
            case.check("no se pierde lo de la otra ventana", "Rival" in place.read_text("utf-8"), "Rival", list(profiles._read_profiles()))
            return
        else:
            place.write_text(good[:len(good) // 2] if how == "cortado" else "", encoding="utf-8")
            case.engine(profiles._learn, "Otro [Nuevo].pdf", [(2, True)] * 6)
        kept = any("Grupo 0" in p.read_text("utf-8") for p in place.parent.glob("perfiles*")) or how == "vacío"
        case.count("perfiles conservados", kept, 1)
        case.check("lo aprendido de los demás no se borra", kept, "Grupo 0", [p.name for p in place.parent.glob("perfiles*")], critical=True)


@family("recovery", "revision-rota", "difícil")
def broken_review(case):
    """Una revisión cortada, vacía, de otro formato o con bytes raros no impide abrir el libro y nunca se pisa sin copia."""
    from lnc.sesion import review
    how = case.cycle("daño", ("cortada", "vacía", "ceros", "lista", "bytes", "campos raros"))
    book, _ = books.book(case.rng, chapters=2, paragraphs=3)
    pdf = case.dir / "Libro.pdf"
    path = review._review_path(pdf)
    pdf.write_bytes(b"%PDF-1.4\n" + case.rng.randbytes(500))
    own = {"pdf": review._fingerprint(pdf), "blocks": len(book.blocks)}
    good = json.dumps({**own, "edits": [[1, 2, "Lo corregí yo."]], "rows": {}}, ensure_ascii=False).encode()
    data = {"cortada": good[:-20], "vacía": b"", "ceros": bytes(len(good)), "lista": b"[1, 2]", "bytes": b"\xff\xfe{" + good,
            "campos raros": json.dumps({**own, "edits": case.rng.choice(([{"a": 1}], 7, [[1], ["move"]], [None])), "rows": {}, "anchors": case.rng.choice((7, {}, None))}).encode()}[how]
    path.write_bytes(data)
    case.content(how, len(book.blocks), case.n)
    found = case.engine(review.restore, pdf, book)
    if found.state:
        case.engine(review.replay_saved, pdf, book, found.state, found.moved)
    copies = [p.read_bytes() for p in case.dir.glob("Libro.lnepub.json*")]
    case.check("lo dañado sigue en algún sitio", data in copies or not data, "", len(copies), critical=True)


@family("recovery", "unidades", "media")
def units(case):
    """El trabajo a medias (UnitStore): una unidad truncada, con un bit cambiado o a medio escribir no se da por buena."""
    from lnc.util import sidefiles, unitstore
    with patch.object(sidefiles, "SETTINGS", case.dir / "ajustes.json"), patch.object(unitstore, "folder", lambda: case.dir / "medias"):
        store = unitstore.UnitStore("prueba", case.n)
        data = case.rng.randbytes(case.pick("bytes", (0, 1, 1000, 200_000)))
        case.content(data)
        case.engine(store.put, 1, data)
        case.equal("vuelve igual", data, store.get(1), critical=True)
        file = store.path / "1"
        raw = bytearray(file.read_bytes())
        how = case.cycle("daño", ("bit", "corte", "vacío"))
        if how == "bit":
            raw[case.rng.randrange(len(raw))] ^= 1 << case.rng.randrange(8)
        file.write_bytes(bytes(raw) if how == "bit" else bytes(raw[:-1]) if how == "corte" else b"")
        case.equal("la dañada no vale", None, store.get(1), critical=True)


@family("recovery", "reabrir", "media", weight=0.5)
def reopen(case):
    """Guardar la revisión, el EPUB y volver a leerlo en frío: el texto es el mismo."""
    from lnc.motor import convert
    book, rows = books.book(case.rng, chapters=case.pick("capítulos", (1, 3)), paragraphs=5)
    case.content(*[b.html for b in book.blocks])
    out = case.dir / "Libro.epub"
    case.engine(convert.write_epub, book, rows, out)
    again = case.engine(convert.analyze, out)
    want = [visible(NOTE.sub("", b.html)) for b in book.blocks if b.kind == "p"]  # la nota va aparte en el EPUB
    text = " ".join(visible(b.html) for b in again.blocks)
    gone = [w for w in want if w[:40] not in text]
    case.check("no falta ningún párrafo", not gone, "", gone[:3], critical=True)
    case.equal("EPUB válido", [], [str(p) for p in convert.check_epub(out)])
