"""Candado del libro abierto, el mismo archivo que el QLockFile de la ventana Qt: <ajustes>/abiertos/<clave>.lock,
creado en exclusiva y abierto mientras dura. Windows no deja borrar un archivo abierto sin FILE_SHARE_DELETE (ni
QLockFile ni la CRT lo dan): si se puede borrar, su dueño ya murió."""

import contextlib
import hashlib
import os
import sys
from pathlib import Path

from lnc.util import sidefiles


def lock_key(path):
    """Clave del candado: la de App.lock_book, para que las dos apps choquen en el mismo archivo."""
    return hashlib.sha1(str(path).lower().encode()).hexdigest()[:16]


class BookLock:
    def __init__(self, path):
        self.file = sidefiles.SETTINGS.parent / "abiertos" / f"{lock_key(Path(path).resolve())}.lock"
        self.fd = None

    def acquire(self):
        """True si el libro queda para este proceso, o si no se puede escribir el candado (se abre igual, como la
        ventana). False si otra app lo tiene abierto."""
        with contextlib.suppress(OSError):
            self.file.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                self.fd = os.open(self.file, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:
                    os.remove(self.file)  # de un proceso muerto; si vive, Windows no deja borrarlo
                except PermissionError:
                    return False
                except FileNotFoundError:
                    pass  # su dueño lo soltó mientras tanto
                continue
            except PermissionError:
                # Un candado que su dueño está borrando también da acceso denegado: ocupado, no carpeta sin permisos
                return not self.file.exists()
            except OSError:
                return True
            # Formato de QLockFile: pid, ejecutable sin extensión (lo que Qt compara) y equipo. El equipo vacío es
            # «este» para Qt: así quita el candado si este proceso muere
            try:
                os.write(self.fd, f"{os.getpid()}\n{Path(sys.executable).stem}\n\n".encode())
            except OSError:  # vacío, Qt no sabría de quién es y no lo quitaría nunca
                self.release()
                return True
            return True
        return False

    def release(self):
        if self.fd is None:
            return
        os.close(self.fd)
        self.fd = None
        with contextlib.suppress(OSError):
            os.remove(self.file)
