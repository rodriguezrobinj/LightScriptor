"""Una carpeta vigilada con receta: cada libro que llega entra en la cola, y nada de lo que la cola escribe vuelve a entrar."""
from pathlib import Path

from lnc.motor import convert
from lnc.motor.series import path_key
from lnc.motor.series.files import sources

from ..cli import _own_export
from .queue import RUNNING


def books(folder, runs=None):
    """Los libros de una carpeta que se pueden poner en la cola, sin lo que sacó la aplicación ni, con runs, lo que escribieron las
    recetas (un texto no lleva marca)."""
    texts = [f for f in Path(folder).iterdir() if f.is_file() and f.suffix.lower() in convert.TEXT_EXTS]
    return [f for f in sorted({*sources(folder, include_outputs=True), *texts})
            if not f.stem.endswith(" (LNC)") and not f.name.lower().endswith(".kepub.epub") and not _own_export(f)
            and not (runs and runs.ours(f))]


class Watcher:
    """skip: lo que ya estaba al activarla."""

    def __init__(self, folder, name, recipe, skip=()):
        self.folder, self.name, self.recipe, self.sizes = str(folder), name, recipe, {}
        self.skip = {path_key(p) for p in skip}

    def poll(self, runs):
        """Pone en la cola los libros nuevos cuyo tamaño ya no cambia (aún copiándose, no). Devuelve los Item nuevos."""
        if any(i.state == RUNNING for i in runs.items):  # lo que está escribiendo aún no se sabe que es suyo
            return []
        known, now, ready = {path_key(i.path) for i in runs.items}, {}, []
        for path in books(self.folder, runs):
            here = path_key(path)
            if here in self.skip or here in known:
                continue
            try:
                now[here] = size = path.stat().st_size
            except OSError:
                continue
            if size and self.sizes.get(here) == size:
                ready.append(path)
        self.sizes = now
        return runs.add(ready, self.name, self.recipe) if ready else []
