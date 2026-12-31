"""Registro de un cambio en las revisiones de varios tomos a la vez (sync): cómo estaba cada una y cómo quedó. Dice por
qué falló cada tomo y permite deshacer el cambio sin pisar lo que el usuario haya hecho después."""

import dataclasses
import glob
import hashlib
import json
import logging
import os
import time
import uuid
from contextlib import contextmanager, nullcontext, suppress
from datetime import datetime
from pathlib import Path

from lnc.util import sidefiles
from lnc.util.system import disk_reason

from .catalog import load_series, save_series, series_id
from .files import in_cloud, outdate_epub, review_path, volume_epub

LOG = logging.getLogger("series")
KEPT = 10  # cambios que se recuerdan
STILL = 60  # segundos sin apuntar nada para dar un cambio por cortado: en marcha, apunta cada tomo


def folder():
    return sidefiles.data_dir() / "cambios de series"


def digest(path):
    """Resumen de los bytes de una revisión: dice si es la misma."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _epub_time(pdf):
    epub = volume_epub(pdf)
    return epub.stat().st_mtime_ns if epub.is_file() else 0


def _reason(error):
    if isinstance(error, json.JSONDecodeError):
        return "su revisión está dañada"
    if isinstance(error, OSError) and error.strerror:
        return f"no se pudo leer o escribir su revisión ({disk_reason(error)})"
    return str(error) or type(error).__name__


class Change:
    """Un cambio en marcha en los tomos de la serie name. volume es el candado que recibe sync._rewrite: envuelve la
    lectura y la escritura de cada tomo. Antes de tocarlo queda escrito cómo estaba: si el programa se corta ahí, el
    siguiente cambio lo sabe (_recover). seen: {ruta: resumen de su revisión en la vista previa}."""

    def __init__(self, name, lock=None, seen=None):
        self.lock, self.seen = lock, seen or {}
        self.failed = {}  # ruta -> por qué
        self.volumes = {}  # ruta -> {before, after, time, epub}; after None: aún no se sabe
        self.pin = None  # (diseño fijado de la serie antes, después)
        self.name = name
        self.path = folder() / f"{datetime.now():%Y%m%d-%H%M%S-%f}-{uuid.uuid4().hex[:6]}.json"

    def __enter__(self):
        _recover()
        return self

    def __exit__(self, *error):
        with suppress(OSError):
            if not self.volumes and not _pinned({"pin": self.pin}):
                self.path.unlink(missing_ok=True)
            else:
                self._save()
            for old in sorted(folder().glob("*.json"))[:-KEPT]:
                old.unlink()

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        sidefiles.write_json(self.path, {"series": series_id(self.name), "volumes": self.volumes, "pin": self.pin})

    @contextmanager
    def volume(self, pdf):
        key, review = str(pdf), review_path(pdf)
        try:
            with self.lock(pdf) if self.lock else nullcontext():
                if in_cloud(pdf):
                    raise OSError("su original está solo en la nube: ábrelo una vez para descargarlo")
                now = digest(review)
                if self.seen.get(key, now) != now:
                    raise OSError("su revisión cambió después de la vista previa")
                info = self.volumes.get(key) or {"before": now, "time": review.stat().st_mtime_ns, "epub": _epub_time(pdf)}
                self.volumes[key] = {**info, "after": None}
                self._save()
                problem = None
                try:
                    yield
                except Exception as e:  # puede haber fallado después de escribir: manda lo que haya en el disco
                    problem = e
                after = digest(review)
                if after == info["before"]:
                    del self.volumes[key]
                else:
                    self.volumes[key]["after"] = after
                    with suppress(OSError):
                        outdate_epub(pdf)
                with suppress(OSError):
                    self._save()
                if problem and after == now:
                    raise problem
        except (OSError, ValueError, TypeError, AttributeError) as e:
            self.failed[key] = _reason(e)
            raise


def _pinned(data):
    """¿El cambio fijó otro diseño para la serie?"""
    return bool(data.get("pin")) and data["pin"][0] != data["pin"][1]


def _recorded():
    """[(archivo, su contenido)] de los cambios que se recuerdan, el último primero."""
    out = []
    for path in sorted(folder().glob("*.json"), reverse=True) if folder().is_dir() else ():
        with suppress(OSError, ValueError):
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("volumes"), dict):
                out.append((path, data))
    return out


def _recover():
    """Un tomo que quedó a medias porque el programa se cortó: si se llegó a escribir, su EPUB ya no está al día. No se
    ofrece deshacerlo, porque no se sabe si después lo cambió el usuario."""
    for path, data in _recorded():
        with suppress(OSError):
            if time.time() - path.stat().st_mtime < STILL:  # otra ventana puede estar en ello: se mira la próxima vez
                continue
        cut = [key for key, info in data["volumes"].items() if info.get("after") is None]
        for key in cut:
            with suppress(OSError):
                if digest(review_path(key)) != data["volumes"][key]["before"]:
                    outdate_epub(key)
            del data["volumes"][key]
        if cut:
            LOG.warning("Un cambio de serie se quedó a medias en %d tomos", len(cut))
            _store(path, data)


def _store(path, data):
    with suppress(OSError):
        if data["volumes"]:
            sidefiles.write_json(path, data)
        else:
            path.unlink()


def last(name):
    """(archivo, contenido) del último cambio de la serie name que se puede deshacer, o None."""
    return next(((path, data) for path, data in _recorded() if data.get("series") == series_id(name)
                 and (_pinned(data) or any(info.get("after") for info in data["volumes"].values()))), None)


def undo(name, lock=None):
    """Deja las revisiones del último cambio de la serie como estaban antes de él, y su diseño fijado. La que el usuario
    haya cambiado después no se toca, y ya no se vuelve a ofrecer: tapaba los cambios de antes. Devuelve ([ruta
    restaurada], {ruta: por qué no}), o None si no hay ningún cambio que deshacer."""
    found = last(name)
    if not found:
        return None
    path, data = found
    restored, kept = [], {}
    for key, info in list(data["volumes"].items()):
        review = review_path(key)
        try:
            with lock(key) if lock else nullcontext():
                if digest(review) != info["after"]:
                    kept[key] = "su revisión ha cambiado después"
                    del data["volumes"][key]
                    continue
                copies = review.parent.glob(glob.escape(review.name) + "*.bak")
                copy = next((c for c in copies if digest(c) == info["before"]), None)
                if copy is None:
                    kept[key] = "ya no está su copia .bak"
                    del data["volumes"][key]
                    continue
                sidefiles.write_json(review, json.loads(copy.read_text(encoding="utf-8")))
                if _epub_time(key) == info["epub"]:
                    os.utime(review, ns=(info["time"], info["time"]))  # el EPUB de entonces vuelve a estar como estaba
                else:
                    outdate_epub(key)
        except (OSError, ValueError) as e:
            kept[key] = _reason(e)
            continue
        restored.append(key)
        del data["volumes"][key]
    record = load_series(name)
    if data.get("pin"):
        if record and record.design_master == data["pin"][1]:
            save_series(dataclasses.replace(record, design_master=data["pin"][0]))
        data["pin"] = None
    _store(path, data)
    return restored, kept
