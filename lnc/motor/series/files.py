"""Los archivos de un tomo: su revisión, su EPUB, su estado, y los libros que hay en una carpeta. sesion y ventana los
usan con su nombre de siempre."""

import hashlib
import json
import logging
import os
import re
import zipfile
from pathlib import Path

from lnc.motor import convert
from lnc.util import sidefiles

from .model import volume_number

LOG = logging.getLogger("series")
DONE, STALE, IN_PROGRESS, FRESH = ("EPUB generado", "EPUB anterior a la revisión", "En curso, sin EPUB",
                                   "Sin empezar")  # estado de un tomo (volume_status)
SOURCE_ID = "source_id"  # en la revisión: el resumen de todo el original con el que se hizo (identity)
SAME, UNPROVED, OTHER = "comprobado", "sin comprobar", "otro"  # de qué original es una revisión (source_match)
SAVED_AFTER = 5  # segundos: la revisión se guarda justo después de escribir el EPUB, y no lo deja desfasado


def path_key(path):
    return os.path.normcase(os.path.abspath(path))


# La revisión (tipos, títulos editados, datos del libro y opciones) se guarda junto al PDF en un
# .json: al volver a abrir el mismo PDF se recupera, aunque se haya cerrado la ventana sin generar.
def review_path(pdf):
    return sidefiles.path(pdf, ".lnepub.json")


def fingerprint(pdf):
    """Tamaño, fecha y resumen del final del archivo (o de los capítulos si es carpeta): si cambian el tamaño o el
    resumen, la revisión guardada es de otro libro y no se usa. La fecha no cuenta: OneDrive la cambia. Es el filtro
    rápido del catálogo y lo que leen las versiones de antes; antes de aplicar una revisión decide source_match."""
    p = Path(pdf)
    if p.is_dir():
        digest, total = hashlib.sha1(), 0
        for f in sorted(x for x in p.iterdir() if x.is_file() and x.suffix.lower() in convert.TEXT_EXTS):
            sz = f.stat().st_size
            total += sz
            digest.update(f"{f.name}:{sz}\0".encode("utf-8"))
        return [total, p.stat().st_mtime_ns, digest.hexdigest()]
    with open(pdf, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        f.seek(max(0, size - 65536))
        return [size, os.fstat(f.fileno()).st_mtime_ns, hashlib.sha1(f.read()).hexdigest()]


_IDENTITIES = {}  # (archivos con su tamaño, fecha y número) -> su resumen: abrir un libro lo pide varias veces


def identity(path):
    """Resumen de todo el contenido del original; de una carpeta, el nombre y el contenido de cada capítulo (el nombre
    da el orden). Las imágenes que cita un texto no cuentan: cambiarlas no mueve ninguna corrección. Lanza OSError si
    no se puede leer o si cambia mientras se lee."""
    p = Path(path)

    def stamps():
        files = [p] if not p.is_dir() else sorted(
            f for f in p.iterdir() if f.is_file() and f.suffix.lower() in convert.TEXT_EXTS)
        return tuple((str(f), i.st_size, i.st_mtime_ns, i.st_ino) for f in files for i in (f.stat(),))

    key = stamps()
    if key not in _IDENTITIES:
        digest = hashlib.sha256()
        for name, *_ in key:
            with open(name, "rb") as f:
                part = hashlib.file_digest(f, "sha256").hexdigest()
            digest.update((f"{Path(name).name}\0{part}\0" if p.is_dir() else part).encode("utf-8"))
        if stamps() != key:
            raise OSError(f"«{p.name}» está cambiando: espera a que acabe de copiarse")
        if len(_IDENTITIES) > 200:
            _IDENTITIES.clear()
        _IDENTITIES[key] = f"sha256:{digest.hexdigest()}"
    return _IDENTITIES[key]


def source_match(state, pdf):
    """De qué original es la revisión state: SAME (su contenido entero es el de pdf), UNPROVED (de una versión de antes,
    que solo guardaba el tamaño y el final: encaja, pero otra edición igual de larga también encajaría) u OTHER."""
    if not same_pdf(state["pdf"], pdf):
        return OTHER
    saved = state.get(SOURCE_ID)
    if not isinstance(saved, str) or not saved.startswith("sha256:"):
        return UNPROVED
    return SAME if saved == identity(pdf) else OTHER


def same_pdf(saved, pdf):
    """saved (el "pdf" de una revisión) es de este PDF. Las revisiones de antes no traen resumen: basta el tamaño."""
    now = fingerprint(pdf)
    return saved[0] == now[0] and list(saved[2:]) in ([], now[2:])


def review_matches(state, pdf, blocks=None):
    """Filtro rápido: la revisión parece del archivo y encaja con el recuento de bloques, si se conoce. Lo usa el
    catálogo, que mira muchos tomos; para aplicarla, read_review."""
    try:
        return (isinstance(state["rows"], dict) and blocks in (None, state["blocks"])
                and same_pdf(state["pdf"], pdf))
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return False


def _saved_review(pdf):
    try:
        return json.loads(review_path(pdf).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_review(pdf, blocks=None):
    """Revisión guardada de este PDF, o None si no hay o si el PDF cambió desde entonces: se compara su contenido entero
    (source_match). Sin blocks (el panel de serie, que no analiza) no se mira el recuento."""
    state = _saved_review(pdf)
    if not review_matches(state, pdf, blocks):
        return None
    try:
        match = source_match(state, pdf)
    except OSError:
        return None
    if match == UNPROVED:
        LOG.info("La revisión de «%s» es de una versión de antes: encaja, sin comprobar todo el original", Path(pdf).name)
    return None if match == OTHER else state


def epub_name(path, kepub):
    """Nombre del EPUB: el Kobo solo usa su motor KEPUB si el archivo acaba en .kepub.epub."""
    return re.sub(r"(\.kepub)?\.epub$", "", str(path), flags=re.I) + (".kepub.epub" if kepub else ".epub")


def out_base(source):
    """Ruta del EPUB de salida sin extensión: junto al original y con su nombre; un EPUB de entrada lleva
    además «(LNC)» para no pisarse."""
    source = Path(source)
    return source.with_name(source.stem + " (LNC)") if source.suffix.lower() == ".epub" else source.with_suffix("")


def output_path(pdf, stored):
    """La ruta entera del EPUB de salida que guarda la revisión (review.output_entry); "" si no es texto."""
    if not isinstance(stored, str) or not stored:
        return ""
    path = Path(stored)
    return str(path if path.is_absolute() else (Path(pdf).resolve().parent / path).resolve())


def saved_output(pdf):
    """El "epub_output" de la revisión de un tomo, aunque el PDF haya cambiado; "" si no hay."""
    try:
        state = json.loads(review_path(pdf).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return state.get("epub_output") if isinstance(state, dict) else ""


def volume_epub(pdf, output=None):
    """El EPUB de un tomo: el último generado entre el que guarda su revisión, aunque esté en otra carpeta (output, su
    "epub_output"; None lo lee de ella), y los que hay junto al libro, el normal y el de Kobo: tras pasar a Kobo seguía
    contando el de antes, desfasado. Una ruta de red no se mira: con solo tocarla Windows se conecta al servidor, y la
    revisión puede ser de otro."""
    output = saved_output(pdf) if output is None else output
    beside = [epub_name(out_base(pdf), kepub) for kepub in (False, True)]
    made = output_path(pdf, output) if output and not re.match(r"[\\/]{2}", str(output)) else ""
    found = [path for path in (made, *beside) if path and os.path.isfile(path)]
    return Path(max(found, key=os.path.getmtime) if found else beside[1])


def in_cloud(path):
    """El archivo es un marcador de OneDrive (u otro proveedor) cuyos datos aún no están en el equipo."""
    try:
        # FILE_ATTRIBUTE_OFFLINE, RECALL_ON_OPEN y RECALL_ON_DATA_ACCESS
        return bool(getattr(os.stat(path), "st_file_attributes", 0) & (0x1000 | 0x40000 | 0x400000))
    except OSError:
        return False


def epub_state(pdf, reviewed, output=None):
    """Estado del EPUB de un tomo según tenga revisión o no (ver volume_status). output: ver volume_epub."""
    epub = volume_epub(pdf, output)
    if epub.exists():
        fresh = not reviewed or epub.stat().st_mtime >= review_path(pdf).stat().st_mtime - SAVED_AFTER
        return DONE if fresh else STALE
    return IN_PROGRESS if reviewed else FRESH


def volume_status(pdf):
    """Estado de un tomo: «EPUB generado», «EPUB anterior a la revisión», «En curso, sin EPUB» o «Sin empezar».
    «Revisado» queda para el ✓ de cada capítulo: una revisión guardada no dice cuántos se han revisado."""
    pdf = Path(pdf)
    # Un PDF solo en la nube (OneDrive «disponible en línea»): leer su huella lo descargaba entero al abrir la app
    return epub_state(pdf, review_path(pdf).exists() if in_cloud(pdf) else review_matches(_saved_review(pdf), pdf))


def outdate_epub(pdf):
    """Tras cambiar la revisión desde fuera, el EPUB queda desfasado aunque sea de hace un momento."""
    epub, review = volume_epub(pdf), review_path(pdf)
    if epub.exists() and epub.stat().st_mtime >= review.stat().st_mtime - SAVED_AFTER:
        when = epub.stat().st_mtime + SAVED_AFTER + 1
        os.utime(review, (when, when))


def ebook_kind(path):
    name = str(path).lower()
    if name.endswith(convert.FB2_EXTS):
        return "FB2"
    if name.endswith(convert.MOBI_EXTS):
        return Path(path).suffix[1:].upper()
    return ""


# Lo que la app añade al nombre del libro en los PDF que genera: «PDF ▾» y «PDF anotado con las correcciones»
OWN_PDF = tuple(f" ({kind}).pdf" for kind in (*convert.PDF_SIZES, "correcciones"))


def exported_volume(path):
    """El volumen («» si no lo dice) de un Word que exportó la app y nadie ha vuelto a guardar; None si es un original."""
    path = Path(path)
    if path.suffix.lower() != ".docx" or in_cloud(path):  # abrirlo lo descargaría
        return None
    try:
        with zipfile.ZipFile(path) as z:
            core = z.read("docProps/core.xml").decode("utf-8")
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return None
    if f"<cp:lastModifiedBy>{sidefiles.APP_NAME}<" not in core:
        return None
    found = re.search(r", volumen ([^<]*)</cp:category>", core)
    return found[1] if found else ""


def documents(folder):
    """PDF, Word (.docx) y EPUB de la carpeta que se pueden convertir. Lo que la app generó de otro archivo no lo es: lo
    que acaba en «(LNC)»; un EPUB .kepub.epub, o con un PDF o Word de su nombre; un PDF «Libro (A5)» o «Libro
    (correcciones)» junto a su libro; un Word exportado con otro nombre junto a un original de ese volumen."""
    found, files = [], sorted(Path(folder).iterdir())
    for path in files:
        suffix = path.suffix.lower()
        if path.stem.endswith(" (LNC)"):
            continue
        if suffix in (".pdf", ".docx", ".md", ".markdown") or (
            suffix == ".epub" and not path.name.lower().endswith(".kepub.epub")
            and not any(path.with_suffix(ext).exists()
                        for ext in (".pdf", ".PDF", ".docx", ".DOCX", ".md", ".MD"))
        ):
            found.append(path)
    names = {out_base(path).name for path in files if path in found or ebook_kind(path)}
    copies = {path: volume_number(volume) for path in found if (volume := exported_volume(path)) is not None}
    volumes = {volume_number(convert._series_volume(path.stem, "")[1]) for path in found if path not in copies}
    return [path for path in found if path.is_file() and not (path in copies and copies[path] in volumes)
            and not any(path.name.endswith(tail) and path.name.removesuffix(tail) in names for tail in OWN_PDF)]


def sources(folder, *, include_outputs=False):
    """Enumera los originales y, para planificar el lote, las posibles salidas existentes."""
    books = [path for path in Path(folder).iterdir()
             if (ebook_kind(path) or (include_outputs and path.suffix.lower() == ".epub")) and path.is_file()]
    originals = documents(folder)
    if include_outputs:
        # Un Word exportado, sin revisión propia, junto a un EPUB de su nombre: su salida pisaría ese EPUB, que puede
        # ser el original del que salió
        return sorted(set(books + [path for path in originals if not (
            path.with_suffix(".epub") in books and exported_volume(path) is not None and not review_path(path).exists())]))
    generated = {Path(epub_name(out_base(path), False)).name.casefold() for path in books}
    return sorted(books + [path for path in originals if path.name.casefold() not in generated])
