"""EPUBCheck, el validador oficial de EPUB: se descarga a petición, se comprueba y se ejecuta con Java. Sin interfaz."""
import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from lnc.util import sidefiles


# EPUBCheck, el validador oficial de EPUB (W3C, licencia BSD): se descarga una vez, a petición, junto a las preferencias
EPUBCHECK_VERSION = "5.4.0"


EPUBCHECK_URL = (f"https://github.com/w3c/epubcheck/releases/download/v{EPUBCHECK_VERSION}/"
                 f"epubcheck-{EPUBCHECK_VERSION}.zip")
# Resumen de lo que trae el zip oficial (_epubcheck_digest), sacado de la copia de 5.4.0 descargada de GitHub: el zip
# no se guarda y así vale sea cual sea su compresión. Con otra versión hay que sacarlo de nuevo; vacío, no se comprueba
EPUBCHECK_SHA256 = "2f6c560858b770a2278c4c319f3a4f657f1e580e91ca0a0f948975a259281886"
EPUBCHECK_LEVELS = {"FATAL": "Error grave", "ERROR": "Error", "WARNING": "Advertencia", "USAGE": "Sugerencia",
                    "INFO": "Información"}


def _epubcheck_jar():
    return sidefiles.SETTINGS.parent / f"epubcheck-{EPUBCHECK_VERSION}" / "epubcheck.jar"


def _epubcheck_digest(z):
    """sha256 de los nombres y el sha256 de cada archivo del zip, en orden."""
    digest = hashlib.sha256()
    for name in sorted(n for n in z.namelist() if not n.endswith("/")):
        digest.update(name.encode() + b"\0" + hashlib.sha256(z.read(name)).digest())
    return digest.hexdigest()


def _download_epubcheck(folder):
    """Descarga EPUBCheck y lo descomprime en folder (proceso de trabajo). Devuelve la ruta de su .jar."""
    folder, inside = Path(folder), f"epubcheck-{EPUBCHECK_VERSION}/"
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / "epubcheck.zip.part"
    try:
        with urllib.request.urlopen(EPUBCHECK_URL, timeout=60) as response, open(part, "wb") as f:
            shutil.copyfileobj(response, f)
    except OSError as e:
        part.unlink(missing_ok=True)
        raise RuntimeError("No se pudo descargar EPUBCheck: comprueba la conexión a internet.") from e
    try:
        with zipfile.ZipFile(part) as z:
            names = z.namelist()
            # Solo su carpeta: un nombre con «..» o fuera de ella escribiría donde no debe
            if not names or any(not n.startswith(inside) or ".." in Path(n).parts for n in names):
                raise RuntimeError("El archivo descargado de EPUBCheck no es el esperado.")
            if EPUBCHECK_SHA256 and _epubcheck_digest(z) != EPUBCHECK_SHA256:  # Java ejecutaría lo que traiga
                raise RuntimeError("El EPUBCheck descargado no coincide con el oficial: no se usa.")
            # Se descomprime aparte y se pone en su sitio de una vez: un corte a mitad dejaba el .jar sin sus
            # bibliotecas y la ventana ya no lo volvía a descargar
            tmp = Path(tempfile.mkdtemp(prefix="lnepub-epubcheck-", dir=folder))
            try:
                z.extractall(tmp)
                shutil.rmtree(folder / inside, ignore_errors=True)
                os.replace(tmp / inside, folder / inside)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
    except zipfile.BadZipFile as e:
        raise RuntimeError("El archivo descargado de EPUBCheck no es el esperado.") from e
    finally:
        part.unlink(missing_ok=True)
    return str(folder / inside / "epubcheck.jar")


def _epubcheck_messages(data):
    """[(gravedad, dónde, mensaje)] del informe JSON de EPUBCheck, en español."""
    found = []
    for m in data.get("messages", []):
        where = (m.get("locations") or [{}])[0]
        place = where.get("path", "") + (f", línea {where['line']}" if (where.get("line") or -1) > 0 else "")
        found.append((EPUBCHECK_LEVELS.get(m.get("severity"), str(m.get("severity"))), place,
                      str(m.get("message", "")).strip()))
    return found


def _epubcheck(jar, epub, copy):
    """EPUBCheck sobre epub con sus mensajes en español (proceso de trabajo: tarda de 5 a 30 s). copy: dónde copiar el
    libro si hace falta, junto al .jar; el informe va a su lado, en .json."""
    java = shutil.which("java")
    if not java:
        raise RuntimeError("EPUBCheck necesita Java, que no está instalado en este equipo.")
    copy, epub = Path(copy), os.path.abspath(epub)
    report = copy.with_suffix(".json")
    try:
        # Java recibe las rutas en la página de códigos de Windows: una japonesa (el libro, la carpeta del usuario) le
        # llega como «????» y no la encuentra. Desde la carpeta del .jar, los nombres son relativos y siempre se leen
        if not epub.isascii():
            shutil.copyfile(epub, copy)
            epub = copy.name
        run = subprocess.run([java, "-jar", Path(jar).name, epub, "--json", report.name, "--locale", "es"],
                             capture_output=True, timeout=600, cwd=copy.parent,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))  # sin consola negra
        found = _epubcheck_messages(json.loads(report.read_text(encoding="utf-8"))) if report.is_file() else []
        if not report.is_file() or run.returncode and not found:  # sin errores que contar y mal acabado: no lo leyó
            detail = (run.stderr or run.stdout).decode("utf-8", "replace").strip().splitlines()[-1:]
            raise RuntimeError("EPUBCheck no pudo revisar el libro." + (f"\n{detail[0]}" if detail else ""))
        return found
    finally:
        for path in (copy, report):
            with contextlib.suppress(OSError):  # el antivirus lo tiene abierto: lo borra _sweep_temp otro día
                path.unlink(missing_ok=True)


def missing():
    """Por qué no se puede usar ahora, o "" si está listo."""
    if not shutil.which("java"):
        return "EPUBCheck necesita Java, que no está instalado en este equipo."
    return "" if _epubcheck_jar().is_file() else "EPUBCheck no está descargado."


def validate(epub):
    """Los mensajes de EPUBCheck sobre epub. Llamar solo si missing() no dice nada."""
    jar = _epubcheck_jar()
    return _epubcheck(str(jar), epub, jar.with_name(f"lnepub-epubcheck-{os.getpid()}.epub"))
