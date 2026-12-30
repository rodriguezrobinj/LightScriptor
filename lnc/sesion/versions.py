"""El archivo de versiones de un libro: un zip junto a él con una revisión entera en cada .json."""
import json
import os
import shutil
import zipfile
import zlib

from lnc.util import sidefiles


def path(pdf):
    return sidefiles.path(pdf, ".lnepub.versiones.zip")


def load(pdf):
    """Versiones guardadas de este PDF, de la más antigua a la más nueva, y el .bak donde se apartó el archivo si
    estaba dañado (si no, None): así la versión siguiente no lo pisa. OSError si no se puede leer."""
    file_path = path(pdf)
    try:
        with zipfile.ZipFile(file_path) as z:
            versions = [json.loads(z.read(name)) for name in sorted(z.namelist())]
        if all(isinstance(v, dict) and isinstance(v.get("state"), dict) and "name" in v for v in versions):
            return versions, None
    except FileNotFoundError:
        return [], None
    except (zipfile.BadZipFile, zlib.error, ValueError, KeyError):
        pass
    backup = sidefiles.backup(file_path)
    os.replace(file_path, backup)
    return [], backup


def write(pdf, versions):
    """Escribe todas las versiones o ninguna, como _write_json; sin versiones, borra el archivo."""
    file_path = path(pdf)
    if not versions:
        file_path.unlink(missing_ok=True)
        return
    tmp = file_path.with_name(f"{file_path.name}.{os.getpid()}.tmp")  # propio: dos ventanas renombraban el mismo a medias
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for n, version in enumerate(versions):
                z.writestr(f"{n:04}.json", json.dumps(version, ensure_ascii=False))
        os.replace(tmp, file_path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def append(pdf, version):
    """Añade una versión al final del zip sin reescribir las de antes: con muchas, rehacerlo entero en cada EPUB
    generado tardaba más y más. Borrar y renombrar sí lo reescriben entero (write). Se añade sobre una
    copia y luego se cambia por el original: un corte a medias no deja el zip roto con todas las versiones dentro."""
    file_path = path(pdf)
    tmp = file_path.with_name(f"{file_path.name}.{os.getpid()}.tmp")  # propio: dos ventanas renombraban el mismo a medias
    try:
        if file_path.exists():
            shutil.copyfile(file_path, tmp)  # copia de bytes, sin recomprimir: sigue siendo rápido
        with zipfile.ZipFile(tmp, "a", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            names = set(z.namelist())
            n = len(names)
            while f"{n:04}.json" in names:  # nombres por orden: load las lee así
                n += 1
            z.writestr(f"{n:04}.json", json.dumps(version, ensure_ascii=False))
        os.replace(tmp, file_path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
