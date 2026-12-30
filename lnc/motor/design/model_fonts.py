"""Las letras de un modelo que no están en el equipo: la que trae dentro o, si el usuario lo pide, la de Google Fonts. Se guardan
junto a las preferencias y desde entonces cuentan como una más. Solo las enteras que permiten instalarse: casi todos los PDF llevan
recortes, y de esas se busca la más parecida (reference_fonts)."""
from http.client import HTTPException
import io
from pathlib import Path
import re
import string
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from zipfile import BadZipFile

import pymupdf
from PIL import ImageFont

from lnc.motor.convert import fonts
from lnc.motor.convert.docx_styles import R, W, DocxZip, _media_path, _read_rels, _wattr
from lnc.util.sidefiles import store_image

from . import reference_fonts, reference_pdf

NEEDED = string.ascii_letters + string.digits + "áéíóúüñÁÉÍÓÚÑ¿¡.,"  # sin una de estas, la letra viene recortada
GOOGLE = "https://fonts.googleapis.com/css?family="
FILES = "https://fonts.gstatic.com/"
_stamp = None


def obfuscate(data, key):
    """Una letra dentro de un Word lleva sus 32 primeros bytes mezclados con el GUID que la acompaña. Hacerlo dos veces la deja igual."""
    mask = bytes.fromhex(re.sub(r"[{}\-]", "", key))[::-1]
    return bytes(b ^ mask[n % 16] for n, b in enumerate(data[:32])) + data[32:]


def _from_pdf(path):
    seen = set()
    with pymupdf.open(path) as doc:
        for page in doc.pages(0, min(len(doc), reference_pdf.SAMPLE)):
            for xref, kind, _, name, *_ in page.get_fonts(True):
                if name not in seen and kind in ("ttf", "otf") and "+" not in name:  # «ABCDEF+» va recortada
                    yield doc.extract_font(xref)[3]
                seen.add(name)


def _from_word(path):
    with DocxZip(path) as z:
        if "word/fontTable.xml" not in z.namelist():
            return
        rels = _read_rels(z, "word/_rels/fontTable.xml.rels")
        for font in ET.fromstring(z.read("word/fontTable.xml")):
            for face in ("Regular", "Bold", "Italic", "BoldItalic"):
                el = font.find(f"{W}embed{face}")
                if el is not None and (rel := rels.get(el.get(R + "id"))):
                    info = z.getinfo(_media_path(rel[0]))
                    if info.file_size <= reference_fonts.HEAVY:
                        yield obfuscate(z.read(info.filename), _wattr(el, "fontKey"))


def _from_google(name):
    """Las caras de una familia en Google Fonts, o nada si no está."""
    # dentro de un PDF van sin espacios: «EBGaramond» es EB Garamond
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z0-9])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name)
    for family in dict.fromkeys((spaced, name)):
        try:
            sheet = _get(GOOGLE + urllib.parse.quote_plus(family) + ":400,700,400i,700i").decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code not in (400, 404):
                raise
            continue  # no tiene esa familia
        for url in dict.fromkeys(re.findall(r"url\((" + re.escape(FILES) + r"[^)\s]+)\)", sheet)):
            yield _get(url)
        return


def _get(url):
    # con el nombre de un navegador, Google manda las letras en woff2 y a trozos
    request = urllib.request.Request(url, headers={"User-Agent": "LightScriptor"})
    with urllib.request.urlopen(request, timeout=30) as reply:
        return reply.read(reference_fonts.HEAVY + 1)


def download(names):
    """Guarda de Google Fonts las letras que tenga de esas. Solo sale del equipo su nombre."""
    try:
        for name in names:
            _keep_all(_from_google(name))
    except (OSError, HTTPException) as e:
        raise ValueError("No se pudieron buscar las letras en Google Fonts: comprueba la conexión a internet.") from e


def _keep_all(found):
    for data in found:
        try:
            _keep(data)
        except Exception:  # una letra dañada falla de cualquier manera
            continue


def _keep(data):
    """Guarda una letra si falta en el equipo, está entera y su permiso es el de instalarla."""
    from fontTools.ttLib import TTFont
    entries = fonts._read_sfnt_stream(io.BytesIO(data))
    if len(entries) != 1 or len(data) > reference_fonts.HEAVY:
        return
    names, weight, italic, _ = entries[0]
    index, look = fonts._system_font_index(True), (weight >= 600, bool(italic))
    if all(name.casefold() in fonts._BUNDLED_FAMILIES or any((w >= 600, bool(i)) == look for _, _, w, i in index.get(name.casefold(), ()))
           for name in names):
        return
    with TTFont(io.BytesIO(data), lazy=True) as font:
        if font["OS/2"].fsType or not set(map(ord, NEEDED)) <= set(font.getBestCmap() or ()):
            return
    drawn = ImageFont.truetype(io.BytesIO(data), 40)
    if not all(drawn.getmask(char).getbbox() for char in NEEDED):  # recortada por dentro: el carácter está, pero vacío
        return
    store_image(data, ".otf" if data[:4] == b"OTTO" else ".ttf", folder=fonts.model_font_dir())


def keep_fonts(path):
    """Guarda las letras de un PDF o un Word que falten. Lo que no se pueda leer lo dirá quien lea el modelo."""
    global _stamp
    try:
        _keep_all((_from_word if Path(path).suffix.lower() == ".docx" else _from_pdf)(path))
    except (OSError, ValueError, RuntimeError, KeyError, BadZipFile, ET.ParseError):
        pass
    fonts._system_font_index(True)
    if fonts._FONT_STAMP != _stamp:
        _stamp = fonts._FONT_STAMP
        for cached in (reference_pdf._inner_names, reference_pdf.family_name, reference_fonts._candidates):
            cached.cache_clear()
