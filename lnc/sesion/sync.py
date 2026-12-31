"""Sincroniza la revisión de los libros que la persona elige con una carpeta WebDAV suya.

Cada versión se sube con un nombre propio y no se vuelve a tocar; «actual.json» dice cuál vale y solo cambia si sigue siendo la que
se vio (If-Match). Así, una subida cortada no estropea nada y dos equipos nunca se pisan: el segundo se entera y elige."""
import contextlib
import hashlib
import json
import logging
import os
import re
import secrets
import tempfile
import threading
import time
import zipfile
from pathlib import Path

from lnc.motor.series.files import identity, review_path
from lnc.sesion import backups, projects
from lnc.sesion.webdav import Changed, Client, DavError, Offline, check_url
from lnc.util import credentials, sidefiles
from lnc.util.system import disk_reason

LOG = logging.getLogger("sync")
ROOT, POINTER, VERSIONS = "LightScriptor", "actual.json", "versiones"
KEEP = 10  # versiones de cada libro en el servidor
WAITS = (60, 120, 300, 900, 3600)  # segundos entre intentos sin conexión
STORE = "webdav"
SAME, SENT, NEWER, CONFLICT, WAITING, FAILED = "igual", "subido", "nueva", "conflicto", "espera", "error"
STATES = {SAME: "Al día", SENT: "Al día", NEWER: "Hay una versión más nueva", CONFLICT: "Cambió aquí y en otro equipo",
          WAITING: "Pendiente de subir", FAILED: "No se pudo"}
_LOCK, _WORK = threading.RLock(), threading.Lock()
_NAME = re.compile(r"\d{8}-\d{6}-[0-9a-f]{12}\.lncproj")


def _folder():
    return sidefiles.data_dir() / "sincronizacion"


def _read(name):
    try:
        with _LOCK:  # en Windows, leerlo mientras otro hilo lo cambia o lo borra hace fallar al otro
            data = json.loads((_folder() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(name, data):
    _folder().mkdir(parents=True, exist_ok=True)
    sidefiles.write_json(_folder() / name, data)


def account():
    """{"url", "user", "original"}, o None si no hay cuenta."""
    data = _read("cuenta.json")
    return data if isinstance(data.get("url"), str) and isinstance(data.get("user"), str) else None


def books():
    """{identidad: lo que se sabe de un libro sincronizado}: source, title, version (la última vista aquí), local (la huella de lo que
    había aquí entonces), state, why, tries, next."""
    return {k: v for k, v in _read("libros.json").items() if isinstance(v, dict) and isinstance(v.get("source"), str)}


def _note(key, **facts):
    """Apunta algo de un libro que se sincroniza; si ya se quitó, nada."""
    with _LOCK:
        known = books()
        if key in known:
            known[key].update(facts)
            _write("libros.json", known)


def client(stop=None):
    known = account()
    password = credentials.get(STORE) if known else ""
    if not password:
        raise DavError("No hay cuenta conectada.")
    return Client(known["url"], known["user"], password, stop)


def connect(url, user, password, original=False):
    """Comprueba la carpeta y guarda la cuenta; la contraseña, solo en el almacén del sistema. Rechaza un servidor que no mira las
    condiciones: ahí dos equipos se pisarían."""
    url = check_url(url)
    if not user or not password:
        raise ValueError("Faltan el usuario o la contraseña.")
    link, probe = Client(url, user, password), f"{ROOT}/prueba-{secrets.token_hex(6)}"
    link.folder(ROOT)
    link.write(probe, b"1", "")
    try:
        for etag in ("", '"otra"'):
            try:
                link.write(probe, b"2", etag)
            except Changed:
                continue
            raise DavError("Este servidor no comprueba versiones: dos equipos se pisarían el trabajo. No se puede usar.")
        if not link.read(probe)[1]:
            raise DavError("Este servidor no dice la versión de cada archivo. No se puede usar.")
    finally:
        with contextlib.suppress(DavError):
            link.delete(probe)
    old = account()
    credentials.put(STORE, user, password)
    with _LOCK:
        if old and (old["url"], old["user"]) != (url, user):
            _write("libros.json", {})  # lo apuntado era de otra carpeta
        _write("cuenta.json", {"url": url, "user": user, "original": bool(original)})


def disconnect():
    """Olvida la cuenta, la contraseña y lo apuntado. No borra ningún libro, ni aquí ni en el servidor."""
    credentials.forget(STORE)
    with _LOCK:
        for name in ("cuenta.json", "libros.json"):
            _write(name, {})  # vacío y no borrado: escribir reintenta si otro proceso lo tiene abierto


def track(source, title=""):
    """Empieza a sincronizar un libro."""
    key = identity(source)
    with _LOCK:
        known = books()
        known[key] = known.get(key, {}) | {"source": str(Path(source).resolve()), "title": title or Path(source).stem, "state": WAITING,
                                           "why": "", "tries": 0, "next": 0}
        _write("libros.json", known)
    return key


def untrack(key):
    with _LOCK:
        known = books()
        known.pop(key, None)
        _write("libros.json", known)


def touch(source):
    """Este libro cambió aquí: a la cola, que sigue en el disco aunque se cierre la aplicación."""
    where = str(Path(source).resolve())
    for key, book in books().items():
        if book["source"] == where and book.get("state") not in (CONFLICT, NEWER):
            _note(key, state=WAITING, next=0, tries=0, asked=time.time_ns())
            return key
    return None


def due(now=None):
    """Los libros que toca subir ya."""
    now = time.time() if now is None else now
    return [k for k, b in books().items() if b.get("state") == WAITING and b.get("next", 0) <= now] if account() else []


def _place(key):
    return f"{ROOT}/{key.rpartition(':')[2]}"


def _pack(source, target, original):
    """Deja el libro en target y da su huella, que no cuenta lo que cambia solo."""
    left_out = ("units",) if original else ("source", "linked", "units")
    projects.pack(source, target, [p for p in projects.PARTS if p not in left_out])
    return _mark(projects.manifest(target))


def _mark(head):
    said = sorted((k, v) for k, v in head["files"].items() if k != "data/translation.sqlite" and not k.startswith("source/"))
    return hashlib.sha256(json.dumps(said).encode()).hexdigest()


def _pointer(link, key):
    """(lo que dice «actual.json», su seña); ({}, "") si el libro no está en el servidor."""
    data, etag = link.read(f"{_place(key)}/{POINTER}")
    if data is None:
        return {}, ""
    try:
        found = json.loads(data)
        if not etag or not _NAME.fullmatch(found["version"]) or not isinstance(found["mark"], str):
            raise ValueError
    except (ValueError, KeyError, TypeError) as e:
        raise DavError("Lo guardado en el servidor está dañado; no se toca.") from e
    return found, etag


def sync(key, stop=None, keep_here=False):
    """Pone al día un libro y dice cómo quedó. Solo sube: lo que hay más nuevo en el servidor se baja con bring, cuando la persona
    quiere. keep_here: ante un conflicto, vale lo de aquí; lo otro queda entre las versiones."""
    with _WORK:
        book = books().get(key)
        if not book:
            return None
        try:
            state, why = _sync(key, book, client(stop), keep_here), ""
        except Offline as e:
            tries = book.get("tries", 0)
            _note(key, state=WAITING, why=str(e), tries=tries + 1, next=time.time() + WAITS[min(tries, len(WAITS) - 1)])
            return WAITING
        except (OSError, ValueError, zipfile.BadZipFile) as e:
            LOG.warning("No se pudo sincronizar un libro: %s", type(e).__name__)
            state, why = FAILED, str(e) if isinstance(e, (DavError, ValueError)) else f"No se puede leer el libro: {disk_reason(e)}."
        again = books().get(key, {}).get("asked") != book.get("asked") and state in (SAME, SENT)  # cambió mientras se subía
        _note(key, state=WAITING if again else state, why=why, tries=0, next=0)
        return state


def _sync(key, book, link, keep_here):
    source, original = Path(book["source"]), (account() or {}).get("original")
    if not source.exists():
        raise ValueError("El original ya no está donde estaba.")
    if identity(source) != key:
        raise ValueError("El original cambió: quítalo de la lista y vuelve a añadirlo.")
    for _ in range(2):
        found, etag = _pointer(link, key)
        if not review_path(source).is_file():
            return NEWER if found else SAME
        with tempfile.TemporaryDirectory(prefix="lnepub-nube-", ignore_cleanup_errors=True) as tmp:
            mine = Path(tmp) / "libro.lncproj"
            mark = _pack(source, mine, original)
            if found and (found["mark"] == mark or found["version"] == book.get("version") and book.get("local") == mark):
                _note(key, version=found["version"], local=mark)
                return SAME
            if found and found["version"] != book.get("version") and not keep_here:
                return NEWER if book.get("local") == mark else CONFLICT
            name = f"{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-{secrets.token_hex(6)}.lncproj"
            link.folder(f"{_place(key)}/{VERSIONS}")
            link.write(f"{_place(key)}/{VERSIONS}/{name}", mine, "")
            head = {"version": name, "mark": mark, "before": found.get("version", ""), "title": book.get("title", ""), "name": source.name,
                    "at": int(time.time()), "original": bool(original)}
            try:
                link.write(f"{_place(key)}/{POINTER}", json.dumps(head, ensure_ascii=False).encode(), etag)
            except Changed:  # otro equipo entre medias: se vuelve a mirar, y ahora sí es un conflicto
                with contextlib.suppress(DavError):
                    link.delete(f"{_place(key)}/{VERSIONS}/{name}")
                keep_here = False
                continue
        _note(key, version=name, local=mark)
        with contextlib.suppress(DavError):  # no poder limpiar no estropea nada
            _prune(link, key, name)
        return SENT
    return CONFLICT


def _prune(link, key, current):
    for old in versions(key, link)[KEEP:]:
        if old.name != current:
            link.delete(f"{_place(key)}/{VERSIONS}/{old.name}")


def versions(key, link=None):
    """Las versiones de un libro en el servidor, la más nueva primero según el reloj del servidor."""
    found = [i for i in (link or client()).listing(f"{_place(key)}/{VERSIONS}") if not i.folder and _NAME.fullmatch(i.name)]
    return sorted(found, key=lambda i: (i.at, i.name), reverse=True)


def remote_books(link=None):
    """[(identidad, lo que dice «actual.json»)] de lo que hay en el servidor, por título."""
    link, out = link or client(), []
    for item in link.listing(ROOT):
        if item.folder and re.fullmatch("[0-9a-f]{64}", item.name):
            with contextlib.suppress(DavError):
                found, _ = _pointer(link, f"sha256:{item.name}")
                if found:
                    out.append((f"sha256:{item.name}", found))
    return sorted(out, key=lambda b: str(b[1].get("title", "")).casefold())


def current(key):
    """La versión que vale ahora en el servidor."""
    return _pointer(client(), key)[0].get("version")


def download(key, target, version=None, stop=None):
    """Baja una versión (la actual, si no se dice) y comprueba que está entera y es de ese libro. Da su nombre."""
    link = client(stop)
    version = version or _pointer(link, key)[0].get("version")
    if not version:
        raise DavError("El libro ya no está en el servidor.")
    link.download(f"{_place(key)}/{VERSIONS}/{version}", target)
    if projects.manifest(target).get("identity") != key:
        raise ValueError("Lo que hay en el servidor es de otro libro.")
    return version


def adopt(source, version, copy=None, options=None, old=False):
    """El libro de aquí pasa a ser esa versión. copy: el archivo bajado, que se instala guardando antes una copia de lo que hay; sin él,
    ya está instalado (un equipo nuevo). old: copy es una versión anterior; se subirá como la nueva detrás de version."""
    with _WORK:
        if copy:
            backups.restore(copy, source, options)
        key, home = identity(source), Path(tempfile.gettempdir())
        if key not in books():
            track(source, projects.manifest(copy)["title"] if copy else "")
        target = home / f"lnepub-nube-{os.getpid()}-{secrets.token_hex(4)}.lncproj"
        try:
            local = _pack(source, target, (account() or {}).get("original"))
            _note(key, version=version, local="" if old else local, state=WAITING if old else SAME, why="", tries=0, next=0)
        finally:
            target.unlink(missing_ok=True)
    return str(source)
