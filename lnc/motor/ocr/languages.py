"""Los idiomas que sabe leer el Tesseract de MuPDF. El español viene con la aplicación; los demás se descargan una vez (tessdata_fast,
Apache 2.0, de 2 a 4 MB cada uno) y se comprueban con su resumen."""
import hashlib
import os
import shutil
import urllib.error
import urllib.request
from pathlib import Path

from lnc import ROOT
from lnc.motor.convert.model import BookError
from lnc.util import sidefiles

URL = "https://github.com/tesseract-ocr/tessdata_fast/raw/main/{}.traineddata"
LANGUAGES = {"es": "Español", "en": "Inglés", "ja": "Japonés", "zh-Hans": "Chino simplificado", "zh-Hant": "Chino tradicional"}
# idioma: (modelo de la escritura horizontal, el de la vertical)
MODELS = {"es": ("spa", "spa"), "en": ("eng", "eng"), "ja": ("jpn", "jpn_vert"), "zh-Hans": ("chi_sim", "chi_sim_vert"),
          "zh-Hant": ("chi_tra", "chi_tra_vert")}
VERTICAL = ("ja", "zh-Hans", "zh-Hant")
SHA256 = {
    "eng": "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
    "jpn": "1f5de9236d2e85f5fdf4b3c500f2d4926f8d9449f28f5394472d9e8d83b91b4d",
    "jpn_vert": "bf1e2640954691797e2dc14f38533e601b59ee37958698ae0f0b81dc6f09c71b",
    "chi_sim": "a5fcb6f0db1e1d6d8522f39db4e848f05984669172e584e8d76b6b3141e1f730",
    "chi_sim_vert": "20590de84725bab69cde93bd6e8ed360a13cc5421a7e7364ddeb93e9af53d6da",
    "chi_tra": "529c5b5797d64b126065cd55f2bb4c7fd7b15790798091b1ff259941a829330b",
    "chi_tra_vert": "1df02a4b210e5c217b783819538b63e9dfe6904e2b5e53b62664f1b9f7a989d0"}
MB = 3  # de media cada modelo


class OcrError(BookError):
    """No se pudo leer y el porqué, en español: no es un fallo de la aplicación."""


def folder():
    return sidefiles.data_dir() / "tessdata"


def models_for(langs, vertical=False):
    """Los modelos de esos idiomas, el principal primero."""
    return list(dict.fromkeys(MODELS[code][vertical and code in VERTICAL] for code in langs if code in MODELS)) or ["spa"]


def _where(model):
    return ROOT / "tessdata" if model == "spa" else folder()


def missing(langs, vertical=None):
    """Los modelos que faltan por descargar. vertical None: los de las dos escrituras."""
    ways = (False, True) if vertical is None else (vertical,)
    return [m for m in dict.fromkeys(m for way in ways for m in models_for(langs, way)) if not (_where(m) / f"{m}.traineddata").is_file()]


def described(code):
    """El nombre de un idioma y si se puede leer ya: «Japonés · por descargar (6 MB)»."""
    lost = missing([code])
    if "spa" in lost:
        return f"{LANGUAGES[code]} · falta en la instalación"  # viene con la aplicación: no se descarga
    return f"{LANGUAGES[code]} · " + (f"por descargar ({MB * len(lost)} MB)" if lost else "instalado")


def data_for(models):
    """La carpeta con todos esos modelos: Tesseract solo mira en una. OcrError si falta alguno."""
    lost = [m for m in models if not (_where(m) / f"{m}.traineddata").is_file()]
    if lost:
        raise OcrError(f"Falta descargar el idioma del OCR ({', '.join(lost)}).")
    if models == ["spa"]:
        return ROOT / "tessdata"
    mine = folder() / "spa.traineddata"
    if "spa" in models and not mine.is_file():
        shutil.copyfile(ROOT / "tessdata" / "spa.traineddata", mine)
    return folder()


def download(models, progress=None, opener=urllib.request.urlopen):
    """Baja los modelos que falten y los pone en su sitio enteros, ya comprobados. Proceso de trabajo."""
    base = folder()
    base.mkdir(parents=True, exist_ok=True)
    for n, model in enumerate(models):
        part, digest = base / f"{model}.{os.getpid()}.part", hashlib.sha256()
        try:
            request = urllib.request.Request(URL.format(model), headers={"User-Agent": "Mozilla/5.0"})
            with opener(request, timeout=60) as reply, open(part, "wb") as out:
                while chunk := reply.read(1 << 18):
                    out.write(chunk)
                    digest.update(chunk)
            if digest.hexdigest() != SHA256[model]:
                raise OcrError("El idioma descargado no coincide con el oficial: no se usa. Vuelve a probar más tarde.")
            os.replace(part, base / f"{model}.traineddata")
        except urllib.error.HTTPError as e:
            raise OcrError(f"El servidor de Tesseract no dejó descargar el idioma (error {e.code}). Vuelve a probar más tarde.") from e
        except OSError as e:
            raise OcrError("No se pudo descargar el idioma del OCR: comprueba la conexión y el espacio en el disco.") from e
        finally:
            Path(part).unlink(missing_ok=True)
        if progress:
            progress(n + 1, len(models))
    return models
