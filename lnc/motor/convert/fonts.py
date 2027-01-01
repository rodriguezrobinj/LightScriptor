"""Fuentes empaquetadas, resolución de fuentes del equipo y reducción a los caracteres usados por el EPUB."""

import html
import io
import logging
import os
import posixpath
import re
import struct
import sys
import time
import urllib.parse
import zipfile
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from lnc import ROOT
from lnc.util import sidefiles
from lnc.util.sidefiles import file_size as _file_size


logger = logging.getLogger("convert")


# tipografías libres (OFL) en la carpeta fonts; Liberation Serif se parece a Times New Roman
FONTS = {"Literata": "literata", "Bitter": "bitter", "Liberation Serif": "liberation"}
FONT_DIR = ROOT / "fonts"  # en el .exe, junto a los módulos (--add-data fonts;fonts)
READER_FONTS = {  # Familias genéricas de las vistas del editor en Windows.
    "serif": ["Times New Roman", "serif"],
    "sans-serif": ["Arial", "sans-serif"],
    "monospace": ["Consolas", "Courier New", "monospace"],
    "cursive": ["Comic Sans MS", "cursive"],
    "fantasy": ["Impact", "fantasy"],
}


HEADING_FONTS = {"Eagle Lake": "eaglelake.ttf"}  # fuentes de títulos libres (OFL) en la carpeta fonts
HEADING_FONT_CHOICES = ["La del texto"] + list(HEADING_FONTS)
JAPANESE_FACES = "MS Mincho", "MS Gothic"  # las de Word, con remates y sin ellos
JAPANESE_FONT = FONT_DIR / "bizudmincho.ttf"  # BIZ UDMincho (OFL): la de un PDF, que no puede contar con las de Word
JAPANESE_LINE = .97, .33, 1.3  # a una letra japonesa, Word nunca le da menos (medido en Word)
_BUNDLED_FAMILIES = frozenset(name.casefold() for name in (*FONTS, *HEADING_FONTS))

_GENERIC_FAMILIES = frozenset({
    "", "serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui",
    "ui-serif", "ui-sans-serif", "ui-monospace", "ui-rounded", "emoji", "math", "fangsong",
    "inherit", "initial", "unset", "revert", "revert-layer",
})
_FONT_EXTS = (".ttf", ".otf", ".ttc")
_STYLE_ATTR_RE = re.compile(r'\bstyle\s*=\s*"([^"]*)"', re.I)
_FONT_FAMILY_DECL_RE = re.compile(r"(?:^|;)\s*font-family\s*:\s*([^;\}]+)", re.I)
_FONT_FACE_BLOCK_RE = re.compile(r"@font-face\s*\{([^}]*)\}", re.I | re.S)
_FONT_URL_RE = re.compile(r"""url\(\s*["']?([^"')]+)["']?\s*\)""", re.I)
_SYSTEM_FONT_SRC_RE = re.compile(r"(?:^|/)fonts/(?:(?:sel|est)\d+-[^/]+|propia|titulos)\.(?:ttf|otf)$", re.I)


class EmbeddedFont(NamedTuple):
    """Fuente del equipo incrustada en un EPUB: familia, peso total en bytes (tras reducirla) y archivos en el zip."""
    family: str
    size: int
    files: tuple

_SYSTEM_INDEX = None  # {familia_minúsculas: [(Path, ttc_idx, weight, italic)]}
_FONT_STAMP = None  # fechas de las carpetas de letras cuando se leyeron: las del equipo y la de los modelos
_FONT_LOOKED = 0  # cuándo se miraron
_TTC_EXTRACT_CACHE = {}  # (Path, ttc_idx) -> bytes .ttf suelto (de una colección o de una instancia variable)


def _needed_chars(texts):
    """Caracteres que debe conservar una fuente reducida: el texto de las páginas, sus mayúsculas y minúsculas
    (CSS text-transform y versalitas), ASCII visible y la puntuación que usa el libro."""
    chars = set("«»—–…¡¿“”‘’\u00a0") | {chr(c) for c in range(0x20, 0x7f)}
    for text in texts:
        chars.update(html.unescape(text))
    return chars | {c for ch in list(chars) for c in ch.upper() + ch.lower()}


def _extract_ttc_font(data, font_number=0):
    """Extrae una sola fuente .ttf de una colección .ttc (los lectores EPUB no aceptan .ttc)."""
    from fontTools.ttLib import TTFont

    font = TTFont(io.BytesIO(data), fontNumber=font_number)
    out = io.BytesIO()
    font.save(out)
    return out.getvalue()


def _named_instance(path, idx, style):
    """Número de cara (como FreeType: instancia << 16 | idx) de la instancia style («condensed») de la fuente
    variable path; idx tal cual si no es variable o no la tiene."""
    try:
        from fontTools.ttLib import TTFont

        with TTFont(path, fontNumber=idx, lazy=True) as font:
            for n, instance in enumerate(font["fvar"].instances if "fvar" in font else [], 1):
                if (font["name"].getDebugName(instance.subfamilyNameID) or "").casefold() == style:
                    return n << 16 | idx
    except Exception as e:  # fuente rara del equipo: entera, como antes
        logger.info("Fuente variable sin leer (%s): %s", path.name, e)
    return idx


def _static_font(data, face):
    """(bytes, ttc_idx) de la cara: si face lleva una instancia de fuente variable (_named_instance), la fija en una
    fuente normal; muchos lectores ignoran los ejes y la dibujaban con el ancho y peso por defecto."""
    number, idx = face >> 16, face & 0xffff
    if not number:
        return data, idx
    try:
        from fontTools.ttLib import TTFont
        from fontTools.varLib import instancer

        font = TTFont(io.BytesIO(data), fontNumber=idx)
        out = io.BytesIO()
        instancer.instantiateVariableFont(font, font["fvar"].instances[number - 1].coordinates).save(out)
        return out.getvalue(), 0
    except Exception as e:  # mejor la variable entera que sin EPUB
        logger.info("Fuente variable sin fijar: %s", e)
        return data, idx


def _subset_font(data, chars, font_number=0):
    """Fuente reducida a los glifos de chars con fontTools (el pyftsubset de Google Fonts): guarda interletraje y
    ligaduras (GPOS, GSUB y la tabla kern, la que leen Kindle y Adobe). Si falla, pierde un carácter o no pesa
    menos, la entera (o extraída si era .ttc): el EPUB sale igual, solo más grande."""
    logging.getLogger("fontTools").setLevel(logging.ERROR)  # «FFTM NOT subset» en cada libro llenaba el registro
    is_ttc = data[:4] == b"ttcf"
    try:
        from fontTools import subset  # dentro: sin fontTools en el .exe, fuentes enteras en vez de sin EPUB
        from fontTools.ttLib import TTFont

        options = subset.Options()
        options.layout_features, options.name_IDs, options.name_languages = ["*"], ["*"], ["*"]
        options.legacy_kern, options.notdef_outline = True, True
        font = TTFont(io.BytesIO(data), fontNumber=font_number) if is_ttc else TTFont(io.BytesIO(data))
        cmap = font.getBestCmap() or {}
        subsetter = subset.Subsetter(options)
        subsetter.populate(unicodes=[ord(ch) for ch in chars])
        subsetter.subset(font)
        out = io.BytesIO()
        font.save(out)
        reduced = out.getvalue()
        if not is_ttc and len(reduced) >= len(data):
            raise ValueError("el resultado no pesa menos")
        kept = TTFont(io.BytesIO(reduced)).getBestCmap() or {}
        lost = next((ch for ch in chars if ord(ch) in cmap and ord(ch) not in kept), None)
        if lost:
            raise ValueError(f"la fuente reducida pierde {lost!r}")
        return reduced
    except Exception as e:  # fuente propia rara: mejor entera que sin EPUB
        logger.info("Fuente sin reducir (%s bytes): %s", len(data), e)
        if is_ttc:
            try:
                return _extract_ttc_font(data, font_number)
            except Exception:
                return data
        return data


def screen_epub_fonts(fonts, css):
    """Retira las fuentes que no se pueden incrustar y conserva enteras las que lo exigen."""
    if not fonts:
        return css, {}, set()
    from fontTools.ttLib import TTFont, TTLibError

    checked, denied, whole = {}, {}, set()
    for src, target in list(fonts.items()):
        path, face = target if isinstance(target, tuple) else (target, 0)
        key = (path, face & 0xffff)
        if key not in checked:
            try:
                with TTFont(path, fontNumber=key[1], lazy=True) as font:
                    flags = font["OS/2"].fsType if "OS/2" in font else 0
                    # Bitmap-only tampoco autoriza incrustar los contornos de la fuente.
                    forbidden = flags & 0x0200 or (flags & 0x0002 and not flags & 0x000c)
                    family = font["name"].getBestFamilyName() if forbidden and "name" in font else ""
                    if forbidden and not family:
                        family = path.stem
                    checked[key] = family, bool(flags & 0x0100)
            except (TTLibError, KeyError, OSError, struct.error, ValueError):
                checked[key] = "", False
        family, no_subset = checked[key]
        if family:
            denied[src] = family
            del fonts[src]
        elif no_subset:
            whole.add(src)
    if denied:
        def keep(match):
            urls = _FONT_URL_RE.findall(match[1])
            return "" if any(url.strip() in denied for url in urls) else match[0]

        css = _FONT_FACE_BLOCK_RE.sub(keep, css)
        for family in sorted(set(denied.values()), key=str.casefold):
            logger.warning("La fuente «%s» no permite ir dentro de un EPUB: se usará otra en su lugar.", family)
    return css, denied, whole


def restricted_font_options(font, heading_font):
    """Fuentes de archivo que se omiten al editar un EPUB de entrada."""
    choices = {"font": font, "heading_font": heading_font}
    selected = {key: Path(path) for key, path in choices.items() if path and Path(path).is_file()}
    _, denied, _ = screen_epub_fonts(selected, "")
    return denied


def font_data(path, ttc_index=0, chars=None):
    """Bytes listos para empaquetar en el EPUB de un archivo .ttf/.otf/.ttc (reducidos si se pasa chars)."""
    path = Path(path)
    if chars is not None:
        data, index = _static_font(path.read_bytes(), ttc_index)
        return _subset_font(data, chars, font_number=index)
    if path.suffix.lower() == ".ttc" or ttc_index >> 16:
        key = (path, ttc_index)
        cached = _TTC_EXTRACT_CACHE.get(key)
        if cached is None:
            cached, index = _static_font(path.read_bytes(), ttc_index)
            if cached[:4] == b"ttcf":
                cached = _extract_ttc_font(cached, index)
            _TTC_EXTRACT_CACHE[key] = cached
        return cached
    return path.read_bytes()


def _read_sfnt_stream(f):
    """Lee nombres de familia (name IDs 1, 16, 21), peso y cursiva (OS/2) de un flujo .ttf/.otf/.ttc sin cargar glifos."""
    out = []  # [(familias, weight, italic, ttc_idx)]
    tag = f.read(4)
    if tag == b"ttcf":
        hdr = f.read(8)
        if len(hdr) < 8:
            return out
        _, count = struct.unpack(">II", hdr)
        if count > 64:
            return out
        raw_offs = f.read(4 * count)
        if len(raw_offs) < 4 * count:
            return out
        offsets = struct.unpack(f">{count}I", raw_offs)
    else:
        offsets = (0,)
    for idx, off in enumerate(offsets):
        f.seek(off)
        hdr = f.read(12)
        if len(hdr) < 12:
            continue
        sfnt, num_tables = struct.unpack(">4sH", hdr[:6])
        if sfnt not in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
            continue
        rec = f.read(16 * num_tables)
        if len(rec) < 16 * num_tables:
            continue
        tables = {}
        for i in range(num_tables):
            t, _, toff, tlen = struct.unpack_from(">4sIII", rec, i * 16)
            if t in (b"name", b"OS/2"):
                tables[t] = (toff, tlen)
        if b"name" not in tables:
            continue
        noff, nlen = tables[b"name"]
        f.seek(noff)
        ndata = f.read(nlen)
        if len(ndata) < 6:
            continue
        _, ncount, str_off = struct.unpack_from(">HHH", ndata, 0)
        names = {}
        for i in range(ncount):
            if 6 + (i + 1) * 12 > len(ndata):
                break
            pid, eid, lid, nid, length, soff = struct.unpack_from(">HHHHHH", ndata, 6 + i * 12)
            if nid not in (1, 16, 21):
                continue
            pos = str_off + soff
            raw = ndata[pos:pos + length]
            if pid == 3 and eid in (1, 10):
                text = raw.decode("utf-16-be", "ignore").strip()
                pri = 2 if lid == 0x0409 else 1
            elif pid == 1 and eid == 0:
                text = raw.decode("latin-1", "ignore").strip()
                pri = 0
            else:
                continue
            if text and (nid not in names or pri > names[nid][0]):
                names[nid] = (pri, text)
        fams = {v[1] for v in names.values() if v[1]}
        if not fams:
            continue
        weight, italic = 400, False
        if b"OS/2" in tables:
            ooff, olen = tables[b"OS/2"]
            f.seek(ooff)
            odata = f.read(min(olen, 66))
            if len(odata) >= 64:
                weight = struct.unpack_from(">H", odata, 4)[0]
                italic = bool(struct.unpack_from(">H", odata, 62)[0] & 1)
        out.append((fams, weight, italic, idx))
    return out


def _read_sfnt_info(path):
    """Lee nombres de familia (name IDs 1, 16, 21), peso y cursiva (OS/2) de un .ttf/.otf/.ttc sin cargar glifos."""
    with open(path, "rb") as f:
        return _read_sfnt_stream(f)


def _sfnt_family_name(data):
    """Nombre legible de familia de un archivo de fuente en memoria, o '' si no se puede leer."""
    try:
        entries = _read_sfnt_stream(io.BytesIO(data))
    except (OSError, struct.error, ValueError):
        return ""
    if not entries or not entries[0][0]:
        return ""
    return min(entries[0][0], key=lambda name: (len(name), name.casefold()))


def _font_folders():
    if sys.platform == "win32":
        return (Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
                Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts")
    return (Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), Path.home() / ".local" / "share" / "fonts", Path.home() / ".fonts",
            Path("/System/Library/Fonts"), Path("/Library/Fonts"), Path.home() / "Library" / "Fonts")


def _system_font_paths():
    """Rutas de archivos .ttf/.otf/.ttc instalados en el equipo (Windows, macOS y Linux), sin duplicados."""
    paths, seen = [], set()

    def add(p):
        p = Path(p)
        if p.suffix.lower() not in _FONT_EXTS:
            return
        key = str(p).lower()
        if key not in seen and p.is_file():
            seen.add(key)
            paths.append(p)

    if sys.platform == "win32":
        import winreg

        win_fonts, user_fonts = _font_folders()
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as reg:
                    i = 0
                    while True:
                        try:
                            _, val, _ = winreg.EnumValue(reg, i)
                            i += 1
                        except OSError:
                            break
                        if isinstance(val, str) and val:
                            cand = Path(val)
                            add(cand if cand.is_absolute() else win_fonts / cand)
            except OSError:
                pass
        for folder in (win_fonts, user_fonts):
            if folder.is_dir():
                for p in folder.iterdir():
                    add(p)
    else:
        for folder in _font_folders():
            if folder.is_dir():
                for p in folder.rglob("*"):
                    add(p)
    return paths


def model_font_dir():
    """Donde se guardan las letras que traían los modelos importados (design.model_fonts)."""
    return sidefiles.SETTINGS.parent / "letras"


def _add_fonts(index, paths):
    for path in paths:
        try:
            for fams, weight, italic, idx in _read_sfnt_info(path):
                entry = (path, idx, weight, italic)
                for fam in fams:
                    if entry not in (faces := index.setdefault(fam.casefold(), [])):
                        faces.append(entry)
        except OSError:
            continue


def _dated(folder):
    try:
        return os.stat(folder).st_mtime_ns
    except OSError:
        return 0


def _system_font_index(now=False):
    """Índice cacheado {familia_casefold: [(Path, ttc_idx, weight, italic)]} de las fuentes del equipo y las de los modelos. Si hay
    letras nuevas se mira una vez por segundo (cuesta un milisegundo), o now."""
    global _SYSTEM_INDEX, _FONT_STAMP, _FONT_LOOKED
    if _SYSTEM_INDEX is not None and not now and time.monotonic() - _FONT_LOOKED < 1:
        return _SYSTEM_INDEX
    _FONT_LOOKED = time.monotonic()
    stamp = [*map(_dated, _font_folders()), _dated(model_font_dir())]
    if _SYSTEM_INDEX is None or _FONT_STAMP and stamp[:-1] != _FONT_STAMP[:-1]:  # se instaló una con la app abierta
        index = {}
        _add_fonts(index, _system_font_paths())
        _SYSTEM_INDEX, _FONT_STAMP = index, None
    if stamp != _FONT_STAMP:
        _add_fonts(_SYSTEM_INDEX, [p for p in model_font_dir().glob("*.?tf") if p.suffix in _FONT_EXTS])
        line_metrics.cache_clear()
        japanese_face.cache_clear()
        _FONT_STAMP = stamp
    return _SYSTEM_INDEX


def _regular_face(family):
    """(archivo, número dentro de él) de la cara normal de una familia, o None sin ella en el equipo."""
    if faces := _system_font_index().get((family or "").casefold()):
        path, face, *_ = min(faces, key=lambda f: (f[3], abs(f[2] - 400)))
    elif bundled := find_system_font(family):
        _, _, path, face = min(bundled, key=lambda f: (f[1] == "italic", abs(int(f[0] or 400) - 400)))
    else:
        return None
    return path, face & 0xffff


@lru_cache(maxsize=256)
def line_metrics(family):
    """(alto sobre la línea base, bajo ella, alto de una línea sencilla de Word) de una letra, en partes de su tamaño.
    Sin la letra en el equipo, lo de una normal."""
    from fontTools.ttLib import TTFont, TTLibError
    if found := _regular_face(family):
        try:
            with TTFont(found[0], fontNumber=found[1], lazy=True) as font:
                unit, os2, hhea = font["head"].unitsPerEm, font["OS/2"], font["hhea"]
                rise, fall = os2.usWinAscent, os2.usWinDescent
                gap = max(0, hhea.lineGap - (rise + fall - (hhea.ascent - hhea.descent)))
                if os2.ulCodePageRange1 >> 17 & 1 and rise + fall + gap < JAPANESE_LINE[2] * unit:
                    return JAPANESE_LINE
                if rise + fall:
                    return rise / unit, fall / unit, (rise + fall + gap) / unit
        except (OSError, KeyError, AttributeError, TTLibError):
            pass
    return JAPANESE_LINE if family in JAPANESE_FACES else (.9, .25, 1.15)


@lru_cache(maxsize=256)
def japanese_face(family):
    """La letra con que Word escribe lo japonés de un texto en family: la misma si lo trae; si no, una de Word, con remates o
    sin ellos como la suya. Sin decírsela, Word la elige por su cuenta y corta mal los renglones."""
    from fontTools.ttLib import TTFont, TTLibError
    serif, sans = JAPANESE_FACES
    if found := _regular_face(family):
        try:
            with TTFont(found[0], fontNumber=found[1], lazy=True) as font:
                if 0x3042 in (font.getBestCmap() or ()):  # «あ»
                    return family
                look = font["OS/2"].panose
                return sans if look.bFamilyType == 2 and 11 <= look.bSerifStyle <= 15 else serif
        except (OSError, KeyError, AttributeError, TTLibError):
            pass
    return serif


def _pick_faces(entries):
    """Elige las variantes (regular, negrita, cursiva, negrita cursiva) que conviene incrustar para una familia.
    Devuelve [(weight_str_o_None, style_str_o_None, Path, ttc_idx)]. Si solo hay un estilo o falta la normal,
    devuelve una sola cara sin restringir peso/estilo para que el texto normal la use siempre."""
    uniq, seen = [], set()
    for path, idx, weight, italic in entries:
        key = (str(path).lower(), idx)
        if key not in seen:
            seen.add(key)
            uniq.append((path, idx, weight, italic))
    if not uniq:
        return []
    slots = {}
    for is_bold, is_italic, target_w in ((False, False, 400), (True, False, 700),
                                         (False, True, 400), (True, True, 700)):
        cands = [e for e in uniq if (e[2] >= 600) == is_bold and e[3] == is_italic]
        if cands:
            best = min(cands, key=lambda e: (abs(e[2] - target_w), e[0].suffix.lower() == ".ttc"))
            slots[(is_bold, is_italic)] = best
    if (False, False) not in slots:
        # Familias sin variante normal (Cooper Black, Arial Rounded MT Bold, Rage Italic): una regla sin peso/estilo
        best = min(uniq, key=lambda e: (e[3], abs(e[2] - 400), e[0].suffix.lower() == ".ttc"))
        return [(None, None, best[0], best[1])]
    if len(slots) == 1:
        reg = slots[(False, False)]
        return [(None, None, reg[0], reg[1])]
    out = []
    for (is_bold, is_italic), (path, idx, _, _) in slots.items():
        out.append(("700" if is_bold else "400", "italic" if is_italic else "normal", path, idx))
    return out


def find_system_font(family):
    """Resuelve un nombre de familia CSS a archivos locales [(weight, slant, Path, ttc_idx)] para @font-face.
    Mira primero las fuentes OFL empaquetadas y después las fuentes instaladas en el equipo."""
    clean = (family or "").strip().strip("\"'")
    if not clean or clean.casefold() in _GENERIC_FAMILIES or clean.lower().startswith("lnc-"):
        return []
    for name, slug in FONTS.items():
        if name.casefold() == clean.casefold():
            faces = []
            for weight, slant in (("400", "normal"), ("400", "italic"), ("700", "normal"), ("700", "italic")):
                p = FONT_DIR / f"{slug}-{weight}-{slant}.ttf"
                if p.is_file():
                    faces.append((weight, slant, p, 0))
            if faces:
                return faces
    for name, filename in HEADING_FONTS.items():
        if name.casefold() == clean.casefold():
            p = FONT_DIR / filename
            if p.is_file():
                return [(None, None, p, 0)]
    index = _system_font_index()
    key = clean.casefold()
    entries = index.get(key)
    if not entries:
        # Familias que Qt recorta del nombre completo («Cooper» -> «Cooper Black», «Rage» -> «Rage Italic»)
        prefix = key + " "
        matched = [e for k, lst in index.items() if k.startswith(prefix) for e in lst]
        if matched:
            entries = matched
    if not entries:
        # Instancias de fuentes variables («Bahnschrift Condensed» -> «Bahnschrift»)
        parents = [k for k in index if key.startswith(k + " ")]
        if parents:
            parent = max(parents, key=len)
            style = key[len(parent) + 1:]
            return [(weight, slant, path, _named_instance(path, idx, style))
                    for weight, slant, path, idx in _pick_faces(index[parent])]
    return _pick_faces(entries) if entries else []


def _declared_font_faces(css):
    """Familias (en minúsculas) que ya tienen su regla @font-face en css."""
    declared = set()
    for block in _FONT_FACE_BLOCK_RE.findall(css or ""):
        for m in _FONT_FAMILY_DECL_RE.finditer(block):
            fam = m[1].split(",")[0].strip().strip("\"'")
            if fam:
                declared.add(fam.casefold())
    return declared


def inline_font_families(texts, css=""):
    """Familias concretas usadas en style="…font-family: …" en texts que aún no tienen @font-face en css."""
    declared = _declared_font_faces(css)
    found, seen = [], set()
    for text in texts:
        if "font-family" not in (text or "").lower():
            continue
        for style_m in _STYLE_ATTR_RE.finditer(text):
            raw = html.unescape(style_m[1])
            if "font-family" not in raw.lower():
                continue
            for fam_m in _FONT_FAMILY_DECL_RE.finditer(raw):
                for part in fam_m[1].split(","):
                    fam = part.strip().strip("\"'")
                    low = fam.casefold()
                    if not fam or low in _GENERIC_FAMILIES or low.startswith("lnc-"):
                        continue
                    if low not in declared and low not in seen:
                        seen.add(low)
                        found.append(fam)
                    break  # solo la primera familia concreta del stack; las demás son respaldo
    return found


def inline_font_faces(texts, css="", prefix="fonts/sel"):
    """Reglas @font-face y diccionario {ruta_en_epub: (Path, ttc_idx)} para las fuentes elegidas en el texto.
    Así los lectores EPUB, MuPDF y Chromium muestran la fuente elegida aunque el dispositivo no la tenga."""
    rules, fonts = [], {}
    for n, family in enumerate(inline_font_families(texts, css)):
        faces = find_system_font(family)
        if not faces:
            continue
        safe_family = family.replace("\\", "").replace('"', "")
        for j, (weight, slant, path, ttc_idx) in enumerate(faces):
            ext = ".otf" if path.suffix.lower() == ".otf" else ".ttf"
            suffix = f"-{weight}-{slant}" if weight and slant else f"-{j}"
            src = f"{prefix}{n}{suffix}{ext}"
            fonts[src] = (path, ttc_idx)
            extra = f" font-weight: {weight}; font-style: {slant};" if weight and slant else ""
            rules.append(f'@font-face {{ font-family: "{safe_family}";{extra} src: url("{src}"); }}\n')
    return "".join(rules), fonts


def _embedded_system_fonts_from_zip(z):
    """Inspecciona un ZipFile de EPUB y devuelve [EmbeddedFont] de las fuentes del equipo incrustadas por la app
    (texto inline, estilos con nombre o archivos propios), excluyendo las OFL empaquetadas y las del EPUB original."""
    url_family = {}
    for name in z.namelist():
        if not name.lower().endswith(".css"):
            continue
        css = z.read(name).decode("utf-8", "ignore")
        base = posixpath.dirname(name)
        for block in _FONT_FACE_BLOCK_RE.findall(css):
            fam_m = _FONT_FAMILY_DECL_RE.search(block)
            url_m = _FONT_URL_RE.search(block)
            if not fam_m or not url_m:
                continue
            fam = fam_m[1].split(",")[0].strip().strip("\"'")
            href = urllib.parse.unquote(url_m[1].split("#", 1)[0].split("?", 1)[0]).strip()
            if not fam or not href:
                continue
            resolved = posixpath.normpath(posixpath.join(base, href)).lstrip("/")
            url_family.setdefault(resolved, fam)

    grouped, seen = {}, set()
    for info in z.infolist():
        name = info.filename
        if name in seen or not _SYSTEM_FONT_SRC_RE.search(name):
            continue
        seen.add(name)
        stem = posixpath.basename(name).rsplit(".", 1)[0].lower()
        fam = url_family.get(name, "")
        if stem not in ("propia", "titulos") and fam.casefold() in _BUNDLED_FAMILIES:
            continue  # fuente libre (OFL) empaquetada en la app
        if not fam or (stem in ("propia", "titulos") and fam.casefold() in ("propia", "titulos")):
            try:
                sfnt_name = _sfnt_family_name(z.read(info))
            except (KeyError, OSError, zipfile.BadZipFile):
                sfnt_name = ""
            fam = sfnt_name or ("Fuente propia" if stem == "propia" else "Fuente de títulos" if stem == "titulos" else Path(name).stem)
        key = fam.casefold()
        if key not in grouped:
            grouped[key] = [fam, 0, []]
        grouped[key][1] += info.file_size
        grouped[key][2].append(name)

    return sorted((EmbeddedFont(fam, size, tuple(files)) for fam, size, files in grouped.values()),
                  key=lambda item: item.family.casefold())


def embedded_system_fonts(source):
    """Fuentes del equipo incrustadas en un EPUB (ruta o ZipFile): [EmbeddedFont(family, size, files)]."""
    if isinstance(source, zipfile.ZipFile):
        return _embedded_system_fonts_from_zip(source)
    with zipfile.ZipFile(source) as z:
        return _embedded_system_fonts_from_zip(z)


def embedded_fonts_summary(fonts):
    """(aviso breve, detalle para tooltip) de las fuentes del equipo incrustadas y su peso tras reducirlas."""
    if not fonts:
        return "", ""
    if len(fonts) == 1:
        f = fonts[0]
        short = (f"Fuente del equipo incrustada: {f.family} ({_file_size(f.size)} tras reducirla). "
                 "Comprueba su licencia si vas a distribuir el EPUB.")
        return short, short
    total = sum(f.size for f in fonts)
    if len(fonts) <= 4:
        items = ", ".join(f"{f.family} ({_file_size(f.size)})" for f in fonts)
        short = (f"Fuentes del equipo incrustadas ({_file_size(total)} tras reducirlas): {items}. "
                 "Comprueba sus licencias si vas a distribuir el EPUB.")
        return short, short
    shown = ", ".join(f"{f.family} ({_file_size(f.size)})" for f in fonts[:3])
    rest = len(fonts) - 3
    short = (f"Fuentes del equipo incrustadas ({_file_size(total)} tras reducirlas): {shown} y {rest} más. "
             "Comprueba sus licencias si vas a distribuir el EPUB.")
    lines = "\n".join(f"• {f.family} ({_file_size(f.size)})" for f in fonts)
    detail = (f"Fuentes del equipo incrustadas ({_file_size(total)} tras reducirlas):\n{lines}\n"
              "Comprueba sus licencias si vas a distribuir el EPUB.")
    return short, detail


def pending_system_fonts(book, orig_css="", font="", heading_font=""):
    """Familias del equipo que se incrustarán al generar el EPUB (para un EPUB de entrada aún sin regenerar)."""
    from .named_styles import clean_named_styles

    declared = _declared_font_faces(orig_css)
    found, seen = [], set()

    def add(family):
        key = family.casefold()
        if family and key not in _BUNDLED_FAMILIES and key not in seen:
            seen.add(key)
            found.append(family)

    for style in clean_named_styles(getattr(book, "named_styles", None)):
        fam = style["props"].get("font_family", "")
        if fam and fam.casefold() not in declared and fam.casefold() not in _BUNDLED_FAMILIES and find_system_font(fam):
            add(fam)
    for fam in inline_font_families((b.html for b in book.blocks), orig_css):
        if fam.casefold() not in _BUNDLED_FAMILIES and find_system_font(fam):
            add(fam)
    for raw, skip in ((font, set(FONTS) | {"", "Del lector", "Otra…"}),
                      (heading_font, set(HEADING_FONT_CHOICES) | {"", "Archivo propio"})):
        if raw and raw not in skip and Path(raw).is_file():
            try:
                name = _sfnt_family_name(Path(raw).read_bytes()) or Path(raw).stem
            except OSError:
                name = Path(raw).stem
            add(name)
    return sorted(found, key=str.casefold)


def pending_fonts_summary(families):
    """(aviso breve, detalle) cuando un EPUB de entrada aún no lleva las fuentes del equipo que añadirá al generarse."""
    if not families:
        return "", ""
    if len(families) == 1:
        short = (f"Al generar el EPUB se incrustará del equipo: {families[0]} (se reducirá al guardar). "
                 "Comprueba su licencia si vas a distribuir el EPUB.")
        return short, short
    if len(families) <= 4:
        items = ", ".join(families)
        short = (f"Al generar el EPUB se incrustarán del equipo: {items} (se reducirán al guardar). "
                 "Comprueba sus licencias si vas a distribuir el EPUB.")
        return short, short
    shown = ", ".join(families[:3])
    rest = len(families) - 3
    short = (f"Al generar el EPUB se incrustarán del equipo: {shown} y {rest} más (se reducirán al guardar). "
             "Comprueba sus licencias si vas a distribuir el EPUB.")
    detail = ("Al generar el EPUB se incrustarán del equipo (se reducirán al guardar):\n"
              + "\n".join(f"• {fam}" for fam in families)
              + "\nComprueba sus licencias si vas a distribuir el EPUB.")
    return short, detail
