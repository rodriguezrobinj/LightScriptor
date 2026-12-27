"""Publicación de un documento y su carpeta de ilustraciones, común a todos los exportadores: o sale todo lo nuevo, o
la publicación anterior se sigue viendo como estaba."""

import contextlib
import hashlib
import html
import itertools
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import quote, unquote

from lnc.motor.convert.markup import BAD_XML
from lnc.motor.convert.model import BookError
from lnc.motor.convert.storage import partial_path

DOCUMENTS = (".html", ".htm", ".xhtml", ".md", ".markdown", ".txt")  # los que pueden citar la carpeta de ilustraciones
# Una ilustración que no pudo llevar el nombre de siempre: su resumen en el nombre prueba que la escribió la app
OWN_IMAGE = re.compile(r"ilustracion-\d{3,}-([0-9a-f]{16})(?:-\d+)?\.\w+")
OWN_PARTIAL = re.compile(r"ilustracion-\d{3,}(?:-[0-9a-f]{16}(?:-\d+)?)?\.\w+\.\d+\.tmp")


def escape(text):
    """Texto listo para XML o HTML (contenido y atributos), sin los caracteres de control que lo romperían."""
    return html.escape(BAD_XML.sub("", str(text or "")), quote=True)


@contextlib.contextmanager
def _only_writer(path):
    """Nadie más exporta a path mientras tanto (otra ventana, la línea de comandos). El candado va en la carpeta de
    temporales, no junto al libro, y Windows lo suelta si el proceso muere."""
    key = hashlib.sha1(os.path.normcase(os.path.abspath(path)).encode("utf-8", "surrogatepass")).hexdigest()
    guard = Path(tempfile.gettempdir()) / f"lnepub-exportar-{key}.lock"
    try:
        file = open(guard, "a+b")
    except OSError:  # temporales sin sitio o sin permiso: se exporta igual, como antes de haber candado
        yield
        return
    try:
        try:
            _lock(file)
        except OSError:
            raise BookError(f"Ya se está exportando «{Path(path).name}» en otra ventana. Espera a que acabe.") from None
        yield
    finally:
        file.close()
        with contextlib.suppress(OSError):  # otro lo tiene abierto: lo borra él
            guard.unlink()


def _lock(file):
    if os.name == "nt":
        import msvcrt
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextlib.contextmanager
def _replacing(out):
    """Da la ruta temporal en la que escribir out; al acabar bien toma su nombre y, si algo falla, se borra. Lleva el
    proceso en el nombre: cancelar en una ventana no borra lo que escribe otra (ver stop_work)."""
    part = Path(partial_path(f"{out}.{os.getpid()}"))
    try:
        yield part
        os.replace(part, out)
    except BaseException:
        part.unlink(missing_ok=True)
        raise


@contextlib.contextmanager
def atomic(out_path):
    """Da la ruta temporal en la que escribir; al acabar bien toma el nombre definitivo y, si algo falla, se borra."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with _only_writer(out):
        cut = re.compile(re.escape(out.name) + r"\.\d+\.tmp")
        _drop(file for file in out.parent.iterdir() if cut.fullmatch(file.name))
        with _replacing(out) as part:
            yield part


def _drop(paths):
    """Quita restos: con el candado puesto nadie los escribe, y el que no se deja se queda sin estorbar."""
    for path in list(paths):
        with contextlib.suppress(OSError):
            path.unlink()


class ImageFolder:
    """Las ilustraciones de «libro.md» en «libro_imagenes/», numeradas; una repetida se escribe una sola vez.

    Nunca pisa una que ya está: la cita la publicación anterior (o la de otro formato con el mismo nombre), que si algo
    falla antes de sustituir el documento tiene que seguir entera. Se usa con «with», y publish escribe el documento."""

    def __init__(self, out_path):
        self.out = Path(out_path)
        self.path = self.out.with_name(f"{self.out.stem}_imagenes")
        self.names = {}  # datos de la imagen -> nombre de su archivo
        self.new = {}  # los que ha creado esta exportación -> sus datos
        self._guard = _only_writer(self.path)

    def __enter__(self):
        self._guard.__enter__()
        if self.path.is_dir():
            _drop(file for file in self.path.iterdir() if OWN_PARTIAL.fullmatch(file.name))
        return self

    def __exit__(self, *error):
        try:
            if error[0]:  # no se publicó: lo que se escribió para ello no lo cita nadie
                self._sweep(name for name, data in self.new.items() if _holds(self.path / name, data))
        finally:
            self._guard.__exit__(*error)

    def add(self, data, ext):
        """Escribe la imagen y devuelve su dirección relativa, codificada para un enlace."""
        name = self.names.get(data)
        if name is None:
            name = self.names[data] = self._name_for(data, ext)
            if not (self.path / name).exists():
                self.path.mkdir(parents=True, exist_ok=True)
                with _replacing(self.path / name) as part:
                    part.write_bytes(data)
                self.new[name] = data
        return quote(f"{self.path.name}/{name}")

    def _name_for(self, data, ext):
        """El primer nombre libre, o que ya tiene justo estos datos: el de siempre, con su resumen y con otro número."""
        number = f"ilustracion-{len(self.names) + 1:03d}"
        marked = f"{number}-{hashlib.sha256(data).hexdigest()[:16]}"
        for name in itertools.chain((number, marked), (f"{marked}-{n}" for n in itertools.count(2))):
            file = self.path / f"{name}.{ext}"
            if not file.exists() or _holds(file, data):
                return file.name

    def publish(self, text):
        """Escribe el documento, ya con todas sus ilustraciones en su sitio, y quita las suyas de antes que nadie cita."""
        before = self._cited([self.out]) if self.out.is_file() else set()
        with atomic(self.out) as part:
            part.write_text(text, encoding="utf-8")
        # Una numerada sin resumen, o cambiada desde entonces, pudo tocarla el usuario: se queda
        self._sweep(name for name in before if (own := OWN_IMAGE.fullmatch(name)) and _digest(self.path / name) == own[1])

    def _sweep(self, names):
        """Quita estas ilustraciones si no las cita ningún documento de la carpeta."""
        with contextlib.suppress(OSError):  # el documento ya está: ante la duda, se quedan
            if names := set(names):
                cited = self._cited(f for f in self.out.parent.iterdir() if f.suffix.lower() in DOCUMENTS and f.is_file())
                _drop(self.path / name for name in names - cited)

    def _cited(self, documents):
        """Nombres de las ilustraciones de esta carpeta que citan los documentos, en minúsculas: Windows no las distingue."""
        cite, found = re.compile(rf"{re.escape(self.path.name)}[\\/](ilustracion-[\w-]+\.\w+)", re.I), set()
        for file in documents:
            raw = file.read_bytes()  # el Bloc de notas guarda en UTF-16 si se le pide: sus citas también cuentan
            text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", errors="replace")
            text = unquote(html.unescape(text))
            found.update(name.lower() for name in cite.findall(text))
        return found


def _digest(file):
    try:
        return hashlib.sha256(file.read_bytes()).hexdigest()[:16]
    except OSError:
        return ""


def _holds(file, data):
    """¿El archivo ya tiene justo esos bytes?"""
    try:
        return file.stat().st_size == len(data) and file.read_bytes() == data
    except OSError:
        return False
