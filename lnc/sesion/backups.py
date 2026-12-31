"""Copias automáticas de la revisión de un libro: proyectos sin el original, que sigue en su sitio, guardados con los datos
de la aplicación. Se quitan las que pasan del número o de los días elegidos; la última se queda siempre."""
import contextlib
import hashlib
import os
import threading
import time
import zipfile
from pathlib import Path

from lnc.motor.series.files import path_key, review_path
from lnc.sesion import projects
from lnc.util import sidefiles

DEFAULTS = {"on": True, "every": 10, "keep": 10, "days": 60}  # minutos entre copias; copias y días que se guardan (0: sin límite)
LIMITS = {"every": (1, 240), "keep": (1, 200), "days": (0, 3650)}
_LOCK = threading.Lock()


def clean(value):
    """Los ajustes guardados, con lo que falte o no valga de fábrica."""
    value = value if isinstance(value, dict) else {}
    out = dict(DEFAULTS, on=value.get("on", True) is True)
    for name, (low, high) in LIMITS.items():
        if type(value.get(name)) is int and low <= value[name] <= high:
            out[name] = value[name]
    return out


def folder(source=None):
    root = sidefiles.data_dir() / "copias"
    # resolve: el mismo libro abierto por un nombre corto de Windows o un acceso a su carpeta tenía sus copias en dos sitios
    return root / hashlib.sha1(path_key(Path(source).resolve()).encode()).hexdigest()[:16] if source else root


def make(source, options=None, always=False):
    """Una copia de ahora mismo; None si no hay revisión o si es igual que la última (always: aunque lo sea)."""
    options, source = clean(options), Path(source)
    if not review_path(source).is_file():
        return None
    with _LOCK:
        home = folder(source)
        last = listing(source)[:1]
        stamp, n = time.strftime("%Y%m%d-%H%M%S"), 1
        while (target := home / (f"{stamp}.lncproj" if n == 1 else f"{stamp}-{n}.lncproj")).exists():
            n += 1
        projects.pack(source, target, [p for p in projects.PARTS if p not in ("source", "linked", "units")], origin=True)
        if last and not always and _same(projects.manifest(target), last[0]):
            target.unlink()
            return None
        prune(source, options)
        return target


def _same(a, b):
    """¿Dicen lo mismo? La base de traducción cambia sola; lo traducido está también en su .json."""
    def said(m):
        return {k: v for k, v in m["files"].items() if k != "data/translation.sqlite"}
    return said(a) == said(b)


def listing(source=None):
    """Las copias de un libro (o de todos), la más nueva primero: su manifiesto con "path" y "size". Una dañada se salta."""
    root, out = folder(source), []
    for path in root.glob("*.lncproj" if source else "*/*.lncproj"):
        with contextlib.suppress(OSError, ValueError, zipfile.BadZipFile):
            out.append(projects.manifest(path) | {"path": path, "size": path.stat().st_size, "at": path.stat().st_mtime})
    return sorted(out, key=lambda m: (m["at"], m["path"].name), reverse=True)


def prune(source, options):
    old = time.time() - 86400 * options["days"] if options["days"] else 0
    for n, copy in enumerate(listing(source)):
        if n and (n >= options["keep"] or copy["at"] < old):
            with contextlib.suppress(OSError):
                os.unlink(copy["path"])


def restore(copy, source, options=None):
    """Vuelve a esa copia en el libro, guardando antes otra de lo que hay."""
    if review_path(source).is_file():
        make(source, options, always=True)
    return projects.restore(copy, source)
