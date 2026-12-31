"""Resuelve las rutas del libro y de sus archivos auxiliares."""

import atexit
import contextlib
import hashlib
import os
import re
import shutil
import tempfile
import time
from lnc.motor.series.files import documents as _sources, epub_name as _epub_name, in_cloud as _in_cloud, out_base as _out  # noqa: F401
from lnc.util import sidefiles, system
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


# Lo que la aplicación deja en %TEMP% mientras trabaja: lleva texto o imágenes del libro. Ella misma lo borra al acabar, salvo si algo la
# corta. Solo se barren estos nombres: lnepub-word- y lnepub-exportar- son avisos y candados entre procesos, y lo demás no es suyo.
_OWN_TEMP = tuple(f"lnepub-{name}-" for name in (
    "trabajo vista epubcheck codigo archivo base nube comparar ocr pdf pdfvivo pdfinc pdfprov modelo origen audio escucha voz wav mp3 m4b "
    "overlay complemento salida realesrgan arranque").split()) + tuple(f"lnc-{name}-" for name in "docx mobi cli oc plantilla toc".split())
_session = None  # el candado de esta sesión, abierto hasta que el proceso acabe


def _join_session():
    """Señala en %TEMP% que esta sesión sigue abierta. El candado lo suelta el sistema aunque el programa se corte."""
    global _session
    if _session is None:
        with contextlib.suppress(OSError):
            _session = open(Path(tempfile.gettempdir()) / f"lnepub-sesion-{os.getpid()}.lock", "wb")
            system.lock(_session, wait=True)
            atexit.register(_leave_session, Path(_session.name))


def _leave_session(mark):
    """Cierre normal: las vistas del editor, que se reutilizan mientras el programa está abierto, y la señal."""
    _session.close()
    for path in (mark, *mark.parent.glob(f"lnepub-vista-*-{os.getpid()}.epub")):
        with contextlib.suppress(OSError):
            path.unlink()


def _oldest_session():
    """Cuándo empezó la más antigua de las sesiones abiertas: lo creado desde entonces puede ser suyo."""
    began = time.time()
    for mark in Path(tempfile.gettempdir()).glob("lnepub-sesion-*.lock"):
        with contextlib.suppress(OSError):
            with open(mark, "r+b") as f:
                try:
                    system.lock(f)
                except OSError:  # la tiene su sesión, o esta
                    began = min(began, mark.stat().st_mtime)
                    continue
            mark.unlink()
    return began


def _sweep_temp(age=86400):
    """Borra de %TEMP% los restos de la aplicación (_OWN_TEMP) de más de un día y anteriores a cualquier sesión abierta, y las copias de
    EPUBCheck junto a su .jar: los deja una ventana que se cerró de golpe (corte de luz, Administrador de tareas)."""
    _join_session()
    limit = min(time.time() - age, _oldest_session())
    for path in (*(p for p in Path(tempfile.gettempdir()).glob("ln*") if p.name.startswith(_OWN_TEMP)),
                 *sidefiles.SETTINGS.parent.glob("epubcheck-*/lnepub-epubcheck-*")):
        with contextlib.suppress(OSError):  # otro programa lo tiene abierto
            if path.stat().st_mtime < limit:
                shutil.rmtree(path) if path.is_dir() else path.unlink()


def _image_file(path):
    """Imagen PNG o JPG local de los ajustes (el logo); "" si no lo es o ya no existe."""
    path = str(path or "")
    return path if (Path(path).is_absolute() and not _network_path(path) and path.lower().endswith((".png", ".jpg", ".jpeg"))
                    and Path(path).is_file()) else ""


def _has_epub(source):
    """El original ya tiene su EPUB de salida (normal o KEPUB)."""
    return any(Path(_epub_name(_out(source), kepub)).exists() for kepub in (False, True))
