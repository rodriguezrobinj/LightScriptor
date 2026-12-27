"""Resuelve las rutas del libro y de sus archivos auxiliares."""

import contextlib
import hashlib
import os
import re
import shutil
import tempfile
import time
from lnc.motor.series.files import documents as _sources, epub_name as _epub_name, in_cloud as _in_cloud, out_base as _out  # noqa: F401
from lnc.util import sidefiles
from lnc.util.sidefiles import images as _images
from pathlib import Path


def _store_image(path):
    """Copia la imagen elegida junto a las preferencias y devuelve esa ruta: la revisión la guarda, y la del usuario
    (una carpeta de exportación) puede borrarse; entonces, al reabrir, el cambio se perdía."""
    return _store_bytes(Path(path).read_bytes(), Path(path).suffix.lower())


_store_bytes = sidefiles.store_image  # en sidefiles: el editor también lo usa y nunca importa app


def _network_path(path):
    """Ruta de red (\\\\servidor\\…): con solo mirarla, Windows se conecta y entrega el hash de la contraseña. Una
    revisión de otro (el .json junto al PDF) puede traerla, así que se mira el texto antes de tocar el disco."""
    return re.match(r"[\\/]{2}", str(path)) is not None


def _font_file(path):
    """Fuente propia de una revisión o de los ajustes si es una ruta local absoluta a un .ttf/.otf; si no, ""."""
    path = str(path or "")
    return path if Path(path).is_absolute() and not _network_path(path) and path.lower().endswith((".ttf", ".otf")) \
        else ""


def _stored_image(path):
    """La ruta es de la carpeta de ilustraciones del programa (_store_image), la única que escribe la ventana."""
    folder = os.path.normcase(str(_images())) + os.sep
    return not _network_path(path) and os.path.normcase(os.path.normpath(str(path))).startswith(folder)


def _stored_extra(path):
    """La ruta es de la carpeta de archivos añadidos del programa (sidefiles.store_extra)."""
    folder = os.path.normcase(str(sidefiles.extra_files())) + os.sep
    return not _network_path(path) and os.path.normcase(os.path.normpath(str(path))).startswith(folder)


def _thumb_path(path):
    """Miniatura de la portada de un tomo para la pantalla de inicio, junto a las preferencias."""
    return sidefiles.SETTINGS.parent / "miniaturas" / (hashlib.sha1(str(Path(path).resolve()).lower().encode()).hexdigest()[:16]
                                             + ".jpg")


MAX_PATH = 260  # caracteres de ruta desde los que Windows y casi todos los programas ya no abren un archivo


def _disk_error(e):
    """Un OSError del proceso de trabajo, en español y con qué hacer: «[Errno 13] Permission denied: '….epub.tmp'»
    salía tal cual y se apuntaba como fallo de la aplicación."""
    import errno
    # Sin «.tmp»: el usuario conoce el archivo que eligió, no el temporal con el que se escribe
    where = f" «{re.sub(r'(\.\d+)?\.tmp$', '', Path(str(e.filename)).name)}»" if getattr(e, "filename", None) else ""
    if isinstance(e, PermissionError):
        return (f"No se pudo escribir{where}: la carpeta es de solo lectura o el archivo está abierto en otro "
                "programa. Elige otra carpeta o cierra ese programa.")
    if e.errno == errno.ENOSPC:
        return f"No queda espacio en el disco para escribir{where}."
    if isinstance(e, FileNotFoundError):
        if where and not Path(str(e.filename)).parent.exists():  # guardar en un USB que ya no está
            return f"No se encontró la carpeta de{where}: elige otra o conecta el disco."
        return f"No se encontró{where}: puede que se haya movido o borrado."
    return f"No se pudo leer o escribir{where}: {e.strerror or e}."


def _sweep_temp(age=86400):
    """Borra de %TEMP% los datos de trabajos y las vistas previas de más de un día, y las copias de EPUBCheck junto a
    su .jar: los deja una ventana que se cerró de golpe (corte de luz, Administrador de tareas)."""
    for path in (*Path(tempfile.gettempdir()).glob("lnepub-*"),
                 *sidefiles.SETTINGS.parent.glob("epubcheck-*/lnepub-epubcheck-*")):
        if (path.name.startswith(("lnepub-trabajo-", "lnepub-vista-", "lnepub-epubcheck-"))
                and path.suffix in (".pickle", ".epub", ".json")):
            with contextlib.suppress(OSError):  # otra ventana lo tiene abierto
                if time.time() - path.stat().st_mtime > age:
                    path.unlink()
        elif path.name.startswith("lnepub-pdf-") and path.is_dir():  # la de write_pdf que el antivirus no dejó borrar
            with contextlib.suppress(OSError):
                if time.time() - path.stat().st_mtime > age:
                    shutil.rmtree(path, ignore_errors=True)


def _image_file(path):
    """Imagen PNG o JPG local de los ajustes (el logo); "" si no lo es o ya no existe."""
    path = str(path or "")
    return path if (Path(path).is_absolute() and not _network_path(path) and path.lower().endswith((".png", ".jpg", ".jpeg"))
                    and Path(path).is_file()) else ""


def _has_epub(source):
    """El original ya tiene su EPUB de salida (normal o KEPUB)."""
    return any(Path(_epub_name(_out(source), kepub)).exists() for kepub in (False, True))
