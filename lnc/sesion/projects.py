"""Proyectos portátiles (.lncproj): un zip con el original, la revisión, las versiones, el trabajo pendiente y los recursos
de un libro, para seguir en otro equipo o recuperar una copia. survey dice qué hay y qué queda fuera; pack lo escribe y
unpack lo recupera. Nada de lo que trae un proyecto se ejecuta, y ninguna ruta del equipo de origen viaja en él."""
import contextlib
import hashlib
import json
import ntpath
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import time
import unicodedata
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

from lnc.motor import convert
from lnc.motor.convert.markup import PICTURE
from lnc.motor.convert.text_input import _read_decoded
from lnc.motor.series.files import fingerprint, identity, review_path
from lnc.sesion import versions
from lnc.sesion.translation import exchange, store
from lnc.util import sidefiles, unitstore

STAGES = ("Importado", "En traducción", "En revisión", "Maquetación", "Validado", "Publicado")
SOURCES = (".pdf", ".epub", ".docx", ".doc") + convert.TEXT_EXTS + convert.MOBI_EXTS + convert.FB2_EXTS
PICTURES = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg", ".tif", ".tiff", ".jp2", ".avif")
FONTS = (".ttf", ".otf", ".ttc")
PACKED = (".pdf", ".epub", ".docx", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".mobi", ".azw3", ".azw")  # ya comprimidos
MAX_TOTAL = 2 * 1024**3
MAX_FILES = 20000
MAX_JSON = 64 * 1024**2
FORMAT = 2
OLD = "lightscriptor-project-1"
PARTS = {"source": "Libro original", "linked": "Imágenes enlazadas del original", "assets": "Ilustraciones y archivos añadidos",
         "versions": "Versiones guardadas", "translation": "Traducción y su trabajo pendiente",
         "drafts": "Borrador del editor y avisos de gramática", "units": "OCR y mejora de imágenes a medias", "fonts": "Letras propias"}
SIDES = {"draft": ".lnepub.borrador.json", "grammar": ".lnepub.gramatica.json", "grammar-picky": ".lnepub.gramatica.intensiva.json",
         "ocr": ".lnepub.ocr.json", "bilingual": ".lnepub.bilingue.json",
         "audio": ".lnepub.audio.json"}
OPEN_LICENSE = re.compile(r"open font license|scripts\.sil\.org/ofl|openfontlicense\.org|apache license|apache\.org/licenses|"
                          r"public domain|dominio p[úu]blico|creative commons zero|\bcc0\b", re.I)
STORED = re.compile(r"[a-f0-9]{16}\.[a-zA-Z0-9_-]{1,10}")
IMAGE_REF = re.compile(r"""!\[[^\]]*\]\(\s*<?([^)>"']+?)>?\s*(?:["'][^)]*)?\)|<(?:img|image)\b[^>]*?(?:src|xlink:href|href)\s*=\s*["']([^"']+)""", re.I)


@dataclass
class Survey:
    """Lo que se puede llevar un libro. files: {parte: {entrada del zip: archivo de este equipo}}; left: [(qué, por qué)]
    ausente o excluido."""
    source: Path
    folder: bool
    state: dict
    files: dict = field(default_factory=lambda: {name: {} for name in PARTS})
    left: list = field(default_factory=list)
    paths: dict = field(default_factory=dict)  # ruta de este equipo -> entrada del zip, "" si no viaja

    def size(self, part):
        return sum(p.stat().st_size for p in self.files[part].values())


def _strings(value):
    if isinstance(value, dict):
        value = [*value.keys(), *value.values()]
    if isinstance(value, list):
        for v in value:
            yield from _strings(v)
    elif isinstance(value, str):
        yield value


def _replace(value, mapping):
    if isinstance(value, dict):
        return {k: _replace(v, mapping) for k, v in value.items()}
    if isinstance(value, list):
        return [_replace(v, mapping) for v in value]
    return mapping.get(value, value) if isinstance(value, str) else value


def _read(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data


def _linked(text_file, root):
    """(encontradas, ausentes) de las imágenes que cita un Markdown o una página: las mismas que lee el importador, solo
    dentro de su carpeta."""
    text, found, lost = _read_decoded(text_file), {}, []
    for pair in IMAGE_REF.findall(text):
        ref = (pair[0] or pair[1]).strip()
        if not ref or re.match(r"[a-z][a-z0-9+.-]+:|//|#", ref, re.I):
            continue
        target = next((t for name in (ref, unquote(ref)) if (t := (text_file.parent / name).resolve()).is_file()), None)
        if target is None:
            lost.append((ref, "no se encuentra"))
        elif not target.is_relative_to(root.resolve()) or target.suffix.lower() not in PICTURES:
            lost.append((ref, "está fuera de la carpeta del libro o no es una imagen"))
        else:
            found[target.relative_to(root.resolve()).as_posix()] = target
    return found, lost


def font_is_free(path):
    """¿La licencia que declara la letra deja repartirla? Solo cuenta una libre escrita dentro del archivo: poder incrustarla
    en un libro no es poder dársela a otro."""
    from fontTools.ttLib import TTFont, TTLibError
    try:
        with TTFont(path, fontNumber=0, lazy=True) as font:
            said = " ".join(str(font["name"].getDebugName(n) or "") for n in (0, 13, 14))
            return not font["OS/2"].fsType & 0x0002 and bool(OPEN_LICENSE.search(said))
    except (TTLibError, KeyError, OSError, ValueError, AssertionError):
        return False


def survey(source):
    """Mira, sin escribir nada, qué se puede empaquetar de este libro."""
    source = Path(source)
    folder, state = source.is_dir(), _read(review_path(source))
    if not isinstance(state, dict):
        raise ValueError("El libro aún no tiene revisión guardada, o está dañada.")
    if state.get("source_id") and state["source_id"] != identity(source):
        raise ValueError("El original cambió desde que se abrió. Vuelve a abrirlo antes de empaquetar.")
    state.pop("epub_output", None)
    out = Survey(source, folder, state)
    texts = sorted(p for p in source.iterdir() if p.is_file() and p.suffix.lower() in convert.TEXT_EXTS
                   and not p.is_symlink()) if folder else [source]
    if not texts or any(p.suffix.lower() not in SOURCES for p in texts):
        raise ValueError("No se encontraron originales compatibles.")
    out.files["source"] = {"source/" + p.name: p for p in texts}
    for path in texts:
        if path.suffix.lower() in (".md", ".markdown", ".html", ".htm"):
            found, lost = _linked(path, source if folder else source.parent)
            out.files["linked"] |= {"source/" + name: p for name, p in found.items()}
            out.left += [(f"Imagen {ref}", why) for ref, why in lost]
    for name, tail in SIDES.items():
        if (path := sidefiles.path(source, tail)).is_file():
            out.files["drafts"][f"data/{name}.json"] = path
    if (path := versions.path(source)).is_file():
        out.files["versions"]["data/versions.json"] = path
    if (path := exchange.path(source)).is_file():
        exchange.read(source)  # lo que la ventana aún no llevó al archivo
        out.files["translation"]["data/translation.json"] = path
    for base in store.find_by_path(str(exchange.path(source).resolve()))[:1]:
        out.files["translation"]["data/translation.sqlite"] = store.path_of(base["id"])
    out.files["units"] = {f"units/{job.name}/{p.name}": p for job in _jobs(source, state) for p in sorted(job.iterdir())
                          if re.fullmatch(r"[\w-]{1,80}", p.name)}
    _assets(out)
    return out


def _jobs(source, state):
    """Las carpetas de lo que quedó a medias de este libro: hoy, el OCR de un escaneado."""
    if source.suffix.lower() != ".pdf":
        return []
    from lnc.motor.convert.pdf_input import _ocr_store
    from lnc.motor.ocr import Corrections, settings_key
    work = Corrections.load(source)
    jobs = [_ocr_store(source), work and _ocr_store(source, settings_key(work.settings))]
    return [job.path for job in jobs if job and job.path.is_dir()]


def _assets(out):
    """Los recursos que nombran la revisión, sus versiones y el borrador."""
    said = set(_strings(out.state))
    for path in out.files["drafts"].values():
        said.update(_strings(_read(path)))
    for path in out.files["versions"].values():
        try:
            with zipfile.ZipFile(path) as z:
                for name in z.namelist():
                    said.update(_strings(json.loads(z.read(name))))
        except (zipfile.BadZipFile, ValueError):
            out.left.append(("Versiones guardadas", "el archivo está dañado"))
            out.files["versions"] = {}
    said.update(str(sidefiles.images() / m[2]) for value in tuple(said) for m in PICTURE.finditer(value))
    for value in sorted(said):
        if len(value) > 500 or "\n" in value or not re.match(r"[A-Za-z]:[\\/]|\\\\|/", value):
            continue
        path = Path(value)
        kind = next((k for k, root in (("images", sidefiles.images()), ("extras", sidefiles.extra_files()))
                     if path.parent == root and STORED.fullmatch(path.name)), "")
        suffix = path.suffix.lower()
        if not kind and suffix not in PICTURES + FONTS:
            continue  # un texto que empieza por «/», no un recurso
        if not path.is_file() or path.is_symlink():
            out.left.append((path.name, "no se encuentra"))
            out.paths[value] = f"{kind}/{path.name}" if kind else ""
        elif kind:
            out.files["assets"][f"{kind}/{path.name}"], out.paths[value] = path, f"{kind}/{path.name}"
        else:  # una letra, un logo o una portada de cualquier carpeta: con el nombre de su contenido
            if suffix in FONTS and not font_is_free(path):
                out.left.append((path.name, "su licencia no dice que se pueda repartir"))
                out.paths[value] = ""
                continue
            entry = f"{'fonts' if suffix in FONTS else 'images'}/{hashlib.sha1(path.read_bytes()).hexdigest()[:16]}{suffix}"
            out.files["fonts" if suffix in FONTS else "assets"][entry], out.paths[value] = path, entry


def _state_of(found, parts):
    """La revisión que viaja: sin rutas de este equipo ni salidas suyas. Una letra que no viaja deja la del lector."""
    skipped = {entry for part in PARTS if part not in parts for entry in found.files[part]}
    mapping = {value: "" if entry in skipped else entry for value, entry in found.paths.items()}

    def clean(state):
        state = _replace(state, mapping)
        state.pop("epub_output", None)
        if isinstance(state.get("pdf"), list) and len(state["pdf"]) > 1:
            state["pdf"][1] = 0  # la fecha del archivo de este equipo
        return state
    return clean


def _database(path, folder):
    """Copia coherente de la base de traducción, sin su ruta: puede estar abierta en la ventana."""
    copy = Path(folder) / "translation.sqlite"
    with contextlib.closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.execute("VACUUM INTO ?", (str(copy),))
    with contextlib.closing(sqlite3.connect(copy)) as db:
        db.execute("UPDATE meta SET value = '' WHERE name IN ('path', 'stamp')")
        db.commit()
    return copy


def pack(source, target, parts=tuple(PARTS), origin=False, progress=None):
    """Escribe el proyecto, entero o nada. origin: guarda la ruta del original, solo para las copias automáticas, que se
    quedan en este equipo."""
    target, found = Path(target), survey(source)
    parts = {p for p in parts if p in PARTS}
    clean = _state_of(found, parts)
    todo = {entry: path for part in PARTS if part in parts for entry, path in found.files[part].items()}
    if len(todo) > MAX_FILES or sum(p.stat().st_size for p in todo.values()) > MAX_TOTAL:
        raise ValueError("El proyecto supera el límite de 2 GiB o de 20 000 archivos.")
    review = json.dumps(clean(found.state), ensure_ascii=False).encode()
    if len(review) > MAX_JSON:
        raise ValueError("La revisión supera 64 MiB.")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".lncproj-") as tmp:
        out, files = Path(tmp) / "project.zip", {}
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
            def add(entry, data):
                files[entry] = [len(data), hashlib.sha256(data).hexdigest()]
                archive.writestr(entry, data)
            add("review.json", review)
            for n, (entry, path) in enumerate(todo.items(), 1):
                if entry == "data/versions.json":
                    add(entry, json.dumps([v | {"state": clean(v["state"])} for v in _versions(path)], ensure_ascii=False).encode())
                elif entry.startswith("data/") and entry.endswith(".json"):
                    data = _replace(_read(path), {k: "" if v not in todo else v for k, v in found.paths.items()})
                    if data is None:
                        found.left.append((path.name, "está dañado"))
                        continue
                    add(entry, json.dumps(data, ensure_ascii=False).encode())
                else:
                    if entry == "data/translation.sqlite":
                        path = _database(path, tmp)
                    digest = hashlib.sha256()
                    info = zipfile.ZipInfo.from_file(path, entry, strict_timestamps=False)
                    info.compress_type = zipfile.ZIP_STORED if path.suffix.lower() in PACKED else zipfile.ZIP_DEFLATED
                    with open(path, "rb") as reader, archive.open(info, "w") as writer:
                        while chunk := reader.read(1 << 20):
                            digest.update(chunk)
                            writer.write(chunk)
                    files[entry] = [info.file_size, digest.hexdigest()]
                if progress:
                    progress(n, len(todo))
            manifest = {"format": FORMAT, "name": found.source.name, "folder": found.folder, "made": int(time.time()),
                        "title": str(found.state.get("title") or ""), "stage": str(found.state.get("stage") or STAGES[0]),
                        "identity": identity(found.source), "parts": [p for p in PARTS if p in parts and found.files[p]],
                        "left_out": [list(x) for x in found.left], "files": files}
            if origin:
                manifest["origin"] = str(found.source.resolve())
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
        os.replace(out, target)
    return str(target)


def _versions(path):
    with zipfile.ZipFile(path) as z:
        return [v for name in sorted(z.namelist()) if isinstance(v := json.loads(z.read(name)), dict) and isinstance(v.get("state"), dict)]


def _name(name):
    if (not isinstance(name, str) or not name or len(name) > 240 or name.endswith((" ", ".")) or
            re.search(r'[\\/:*?"<>|\x00-\x1f]', name) or ntpath.isreserved(name)):
        raise ValueError("Nombre de archivo no válido en el proyecto.")
    return name


def _checked(archive):
    """{entrada: ZipInfo} tras descartar rutas externas, enlaces, colisiones y expansiones desmedidas."""
    infos = archive.infolist()
    if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_TOTAL:
        raise ValueError("Proyecto demasiado grande.")
    seen = set()
    for info in infos:
        parts = PurePosixPath(info.filename).parts
        if info.is_dir() or "\\" in info.orig_filename or len(parts) > 12 or info.filename != "/".join(parts):
            raise ValueError("Nombre de archivo no válido en el proyecto.")
        for part in parts:
            _name(part)
        mode = info.external_attr >> 16
        if stat.S_IFMT(mode) not in (0, stat.S_IFREG) or info.flag_bits & 1:
            raise ValueError("El proyecto contiene enlaces o archivos cifrados.")
        if info.file_size > 20_000_000 and info.file_size > 300 * max(1, info.compress_size):
            raise ValueError("El proyecto se expande demasiado: puede estar hecho para llenar el disco.")
        key = unicodedata.normalize("NFC", info.filename).casefold()
        if key in seen:
            raise ValueError("El proyecto repite un archivo.")
        seen.add(key)
    folders = {"/".join(PurePosixPath(k).parts[:n]) for k in seen for n in range(1, len(PurePosixPath(k).parts))}
    if folders & seen:
        raise ValueError("El proyecto usa un mismo nombre como archivo y como carpeta.")
    return {i.filename: i for i in infos}


def _json(archive, infos, name):
    if name not in infos or infos[name].file_size > MAX_JSON:
        raise ValueError("Proyecto incompleto o demasiado grande.")
    try:
        return json.loads(archive.read(name))
    except (ValueError, RecursionError, zlib.error) as e:
        raise ValueError("El proyecto está dañado.") from e


def manifest(path):
    """El manifiesto de un proyecto; el de la primera versión del formato se completa con lo que se puede saber."""
    with zipfile.ZipFile(path) as archive:
        return _manifest(archive, _checked(archive))[0]


def _manifest(archive, infos):
    """(manifiesto, revisión). El formato 1 guardaba todo en project.json y sin huellas."""
    if "manifest.json" not in infos:
        record = _json(archive, infos, "project.json")
        if not isinstance(record, dict) or record.get("format") != OLD or not isinstance(record.get("review"), dict):
            raise ValueError("Formato de proyecto desconocido.")
        head = {"format": 1, "name": record.get("name"), "folder": record.get("folder") is True, "made": 0,
                "title": str(record["review"].get("title") or ""), "stage": str(record["review"].get("stage") or STAGES[0]),
                "parts": ["source", "assets"], "left_out": [], "files": None, "identity": record["review"].get("source_id") or ""}
        return head, record["review"]
    head = _json(archive, infos, "manifest.json")
    if not isinstance(head, dict) or type(head.get("format")) is not int or head["format"] < 2:
        raise ValueError("Formato de proyecto desconocido.")
    if head["format"] > FORMAT:
        raise ValueError("El proyecto es de una versión más nueva de LightScriptor. Actualiza la aplicación para abrirlo.")
    files = head.get("files")
    if not isinstance(files, dict) or set(files) != set(infos) - {"manifest.json"}:
        raise ValueError("El proyecto está incompleto o tiene archivos que no son suyos.")
    review = _json(archive, infos, "review.json")
    if not isinstance(review, dict) or files["review.json"] != [infos["review.json"].file_size,
                                                               hashlib.sha256(archive.read("review.json")).hexdigest()]:
        raise ValueError("El proyecto está dañado.")
    head["folder"] = head.get("folder") is True
    return head, review


def _extract(archive, info, dest, head):
    """Un archivo del zip a dest, comprobando su huella."""
    digest = hashlib.sha256()
    dest.parent.mkdir(parents=True, exist_ok=True)
    with archive.open(info) as reader, open(dest, "xb") as writer:
        while chunk := reader.read(1 << 20):
            digest.update(chunk)
            writer.write(chunk)
    if head["files"] is not None and head["files"][info.filename] != [info.file_size, digest.hexdigest()]:
        raise ValueError(f"«{Path(info.filename).name}» está dañado dentro del proyecto.")


def _fresh(parent, name):
    """Una carpeta nueva para el libro, sin tocar ninguna que haya."""
    stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", name).strip(" .")[:80] or "Proyecto"
    for n in range(1, 1000):
        dest = Path(parent) / (stem if n == 1 else f"{stem} ({n})")
        with contextlib.suppress(FileExistsError):
            dest.mkdir()
            return dest
    raise OSError("No se pudo crear la carpeta del proyecto.")


def unpack(path, parent, source=None, progress=None):
    """Recupera el proyecto en una carpeta nueva de parent, o nada. source: de dónde sale el original si no viaja en él (las
    copias automáticas). Devuelve la ruta del libro, listo para abrir."""
    with zipfile.ZipFile(path) as archive:
        infos = _checked(archive)
        head, _ = _manifest(archive, infos)
        name = _name(head.get("name"))
        if shutil.disk_usage(parent).free < 1.1 * sum(i.file_size for i in infos.values()):
            raise ValueError("No hay espacio en el disco para recuperar el proyecto.")
        originals = [n for n in infos if n.startswith("source/")]
        dest = _fresh(parent, Path(name).stem)
        try:
            book = dest / name
            if head["folder"]:
                book.mkdir()
            if "source" not in head["parts"]:
                if not source or not Path(source).exists():
                    raise ValueError("La copia no lleva el original, y ya no está donde estaba.")
                shutil.copytree(source, book, dirs_exist_ok=True) if head["folder"] else shutil.copy2(source, book)
            elif not head["folder"] and "source/" + name not in infos:
                raise ValueError("Falta el original del proyecto.")
            for n, entry in enumerate(originals, 1):
                to = (book if head["folder"] else dest) / entry[7:]
                allowed = convert.TEXT_EXTS if head["folder"] else SOURCES if entry == "source/" + name else ()
                if to.suffix.lower() not in (*allowed, *PICTURES):
                    raise ValueError("Tipo de original no admitido.")
                _extract(archive, infos[entry], to, head)
                if progress:
                    progress(n, len(originals) + 1)
            if head.get("identity") and head["identity"] != identity(book):
                raise ValueError("El original no corresponde a la revisión.")
            _install(archive, infos, book)
            return str(book)
        except BaseException:
            shutil.rmtree(dest, ignore_errors=True)
            raise


def _install(archive, infos, book, keep_versions=False):
    """Todo lo que no es el original, junto a book: recursos, versiones, traducción, borrador y revisión. keep_versions: deja
    las que tenga book, que solo se añaden."""
    head, review = _manifest(archive, infos)
    mapping, base, units = {}, None, []

    def data(entry):
        raw = archive.read(entry)
        if head["files"] is not None and head["files"][entry] != [len(raw), hashlib.sha256(raw).hexdigest()]:
            raise ValueError(f"«{Path(entry).name}» está dañado dentro del proyecto.")
        return raw
    known = {"data/versions.json", "data/translation.json", "data/translation.sqlite", *(f"data/{n}.json" for n in SIDES)}
    for entry in infos:
        kind, _, rest = entry.partition("/")
        if entry in ("manifest.json", "project.json", "review.json") or kind == "source" or entry in known:
            continue
        if kind in ("images", "extras", "fonts") and STORED.fullmatch(rest):
            if kind == "fonts" and Path(rest).suffix.lower() not in FONTS:
                raise ValueError("Recurso desconocido.")
            save = {"images": sidefiles.store_image, "extras": sidefiles.store_extra,
                    "fonts": lambda raw, end: sidefiles.store_image(raw, end, sidefiles.SETTINGS.parent / "letras")}[kind]
            mapping[entry] = str(save(data(entry), Path(rest).suffix))
        elif kind == "units" and re.fullmatch(r"(?:ocr|esrgan)-[a-f0-9]{32}/[\w-]{1,80}", rest):
            units.append((rest, entry))
        else:
            raise ValueError("Recurso desconocido.")
    for rest, entry in units:
        to = unitstore.folder() / rest
        if not to.exists():
            to.parent.mkdir(parents=True, exist_ok=True)
            part = to.with_name(f"{to.name}.{os.getpid()}.tmp")
            part.write_bytes(data(entry))
            os.replace(part, to)
    parsed = {entry: json.loads(data(entry)) for entry in known & set(infos) if entry.endswith(".json")}
    if "data/translation.json" in parsed:
        table = parsed["data/translation.json"]
        if not isinstance(table, dict):
            raise ValueError("El proyecto está dañado.")
        table["libro"] = store.new_id()  # otra copia es otro libro: compartir la base las pisaría
        if "data/translation.sqlite" in infos:
            base = _install_base(data("data/translation.sqlite"), table["libro"], exchange.path(book))
        sidefiles.write_json(exchange.path(book), table)
    try:
        for name, tail in SIDES.items():
            if (entry := f"data/{name}.json") in parsed:
                sidefiles.write_json(sidefiles.path(book, tail), _replace(parsed[entry], mapping))
        if (saved := parsed.get("data/versions.json")) and not (keep_versions and versions.path(book).is_file()):
            versions.write(book, [_replace(v, mapping) for v in saved if isinstance(v, dict) and isinstance(v.get("state"), dict)])
        state = _replace(review, mapping)
        state.pop("epub_output", None)
        state["pdf"] = fingerprint(book)
        if state.get("font_file") in mapping.values():  # la letra propia se llama como su archivo, y ahora es otro
            state["font"] = Path(state["font_file"]).name
        sidefiles.write_json(review_path(book), state)
    except BaseException:
        if base:
            base.unlink(missing_ok=True)
        raise


def restore(path, book):
    """Pone la revisión, la traducción y los recursos de una copia en el libro que ya está en su sitio. Quien llama guarda
    antes una copia de lo que hay."""
    with zipfile.ZipFile(path) as archive:
        infos = _checked(archive)
        head, _ = _manifest(archive, infos)
        if head.get("identity") and head["identity"] != identity(book):
            raise ValueError("La copia es de otro original.")
        for tail in SIDES.values():  # un borrador posterior se volvería a aplicar encima
            sidefiles.path(book, tail).unlink(missing_ok=True)
        _install(archive, infos, Path(book), keep_versions=True)
    return str(book)


def _install_base(raw, book_id, where):
    """La base de traducción con su número nuevo. Una dañada se deja: el .json tiene lo traducido."""
    path = store.path_of(book_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    try:
        with contextlib.closing(sqlite3.connect(path)) as db:
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok" or db.execute(
                    "SELECT count(*) FROM sqlite_master WHERE type IN ('trigger', 'view')").fetchone()[0]:
                raise sqlite3.DatabaseError("base alterada")
            db.execute("INSERT OR REPLACE INTO meta VALUES ('path', ?)", (str(where.resolve()),))
            db.commit()
    except sqlite3.Error:
        path.unlink(missing_ok=True)
        return None
    return path
