"""Lo ya hecho de un trabajo largo, unidad a unidad (páginas leídas con OCR, ilustraciones mejoradas), en la carpeta de
datos: si se cancela, falla o se va la luz, la próxima vez solo se hace lo que falta. Es una caché: se puede borrar
entera, y nada que el usuario haya escrito vive aquí."""

import hashlib
import logging
import os
import shutil
import uuid
from contextlib import suppress

from lnc.util import sidefiles

LOG = logging.getLogger("trabajo")
KEPT = 8  # trabajos que se recuerdan
MAX_BYTES = 500_000_000  # entre todos


def folder():
    return sidefiles.data_dir() / "a medias"


class UnitStore:
    """Las unidades de un trabajo. key: todo lo que cambia el resultado (el resumen del original, las opciones, la
    versión del motor); con otra clave es otro trabajo y no se mezclan.

    Cada unidad es un archivo con el resumen de sus datos delante, que toma su nombre ya completo: existe entero o no
    existe, así que no hace falta una lista aparte y dos ventanas pueden hacer el mismo trabajo a la vez."""

    def __init__(self, kind, *key):
        self.path = folder() / f"{kind}-{hashlib.sha256(repr(key).encode('utf-8')).hexdigest()[:32]}"
        self.failed = False
        with suppress(OSError):
            _sweep(self.path)

    def get(self, unit):
        """Los datos de una unidad ya hecha, o None."""
        try:
            raw = (self.path / str(unit)).read_bytes()
        except OSError:
            return None
        return raw[32:] if hashlib.sha256(raw[32:]).digest() == raw[:32] else None

    def put(self, unit, data):
        """Guarda una unidad. Sin sitio en el disco o sin permiso, el trabajo sigue: solo se pierde poder reanudarlo."""
        part = self.path / f"{unit}.{os.getpid()}-{uuid.uuid4().hex[:8]}.tmp"
        try:
            self.path.mkdir(parents=True, exist_ok=True)
            with open(part, "wb") as out:
                out.write(hashlib.sha256(data).digest())
                out.write(data)
            os.replace(part, self.path / str(unit))
        except OSError:
            if not self.failed:
                LOG.warning("No se puede guardar lo ya hecho en «%s»: el trabajo sigue sin poder reanudarse", self.path.name,
                            exc_info=True)
            self.failed = True
            with suppress(OSError):
                part.unlink()


def _sweep(current):
    """Quita los trabajos más viejos si hay demasiados o pesan demasiado; el actual se queda."""
    jobs = [job for job in folder().iterdir() if job.is_dir() and job != current] if folder().is_dir() else []
    total = 0
    for n, job in enumerate(sorted(jobs, key=lambda job: job.stat().st_mtime, reverse=True), 1):
        total += sum(file.stat().st_size for file in job.iterdir())
        if n >= KEPT or total > MAX_BYTES:
            shutil.rmtree(job, ignore_errors=True)
