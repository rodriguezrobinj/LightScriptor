"""Lo que se elige en una receta. Va en los datos de la aplicación (recetas.json) o en un archivo .lnreceta para llevarla a otro equipo.
Nunca lleva claves: con qué se traduce y su clave son las de Opciones."""
import json
from pathlib import Path

from lnc.motor import convert, design, publication, translate
from lnc.motor.convert import BookError
from lnc.motor.ocr import LANGUAGES
from lnc.motor.quality.model import KIND_CONFIDENCE, KINDS
from lnc.util import sidefiles

EXT = ".lnreceta"
FORMAT = 1
STAGES = {"importar": "Leer el libro", "reconocer": "Reconocer el texto de los escaneados", "limpiar": "Limpiar restos del original",
          "traducir": "Traducir", "corregir": "Corregir el texto", "maquetar": "Maquetar con un tema", "validar": "Validar",
          "exportar": "Exportar"}
ALWAYS = ("importar", "exportar")
# Dónde puede esperar a una persona, y qué se le pide
GATES = {"limpiar": "Antes de traducir: qué se va a limpiar", "traducir": "Tras traducir: revisar la traducción",
         "exportar": "Antes de exportar: qué queda por resolver"}
FORMATS = {"epub": "EPUB", "kepub": "KEPUB (Kobo)", "pdf": "PDF", "docx": "Word", "html": "Página web", "md": "Markdown", "txt": "Texto"}
READERS = ("", *(n for n in convert.OUTPUT_PROFILES if n not in ("Personalizado", "Kobo", "Lector antiguo (EPUB 2)")))

_NAMES = {kind: title for kind, title, *_ in KINDS}
# Los avisos de calidad que se arreglan solos. El segundo valor: si va puesto de fábrica. Quitar párrafos enteros o cambiar una palabra
# por otra se deja a quien lo pida.
CLEAN = {k: (_NAMES[k], on) for k, on in (
    ("broken", True), ("lower", True), ("number", True), ("twice", True), ("ocr", True), ("hyphen-break", True), ("glued", True),
    ("split-word", True), ("invisible", True), ("homoglyph", True), ("scene-text", True), ("scene-break", False),
    ("repeated", False), ("duplicate", False), ("link", False))}
RISKY = ("unknown-word", "name-variant", "calque", "paronym", "agreement", "uppercase")  # cambian una palabra por otra
FIX = {k: (title, k not in RISKY) for k, title, _, layer, _ in KINDS
       if layer == "language" and KIND_CONFIDENCE[k] == "high" and k not in ("english", *CLEAN)} | {
    "capital": (_NAMES["capital"], True), "title_case": (_NAMES["title_case"], False), "end": (_NAMES["end"], False)}

BASE = {"stages": ["reconocer", "limpiar", "corregir", "validar"], "langs": ["es"], "clean": [k for k, (_, on) in CLEAN.items() if on],
        "fix": [k for k, (_, on) in FIX.items() if on], "engine": "", "model": "", "src": "auto", "dst": "es", "limits": {}, "total": {},
        "theme": "", "reader": "", "formats": ["epub"], "pdf_size": "A5", "strict": "Normal", "epubcheck": False, "stop": True,
        "review": [], "out": ""}
BUILTIN = {"EPUB limpio": BASE,
           "Todos los formatos": BASE | {"formats": list(FORMATS)},
           "Traducir y revisar": BASE | {"stages": ["reconocer", "limpiar", "traducir", "corregir", "validar"], "review": ["traducir"],
                                         "limits": {"requests": 500, "usd": 2.0}, "total": {"usd": 5.0}}}


def _limits(raw):
    raw = raw if isinstance(raw, dict) else {}
    return {k: raw[k] for k in ("requests", "tokens", "usd") if type(raw.get(k)) in (int, float) and 0 < raw[k] < 1e12}


def clean(raw):
    """Una receta guardada, con lo que falte puesto y lo imposible fuera: el archivo se edita a mano o viene de otro equipo."""
    raw = raw if isinstance(raw, dict) else {}

    def some(name, allowed):
        found = raw.get(name, BASE[name])
        found = found if isinstance(found, list) else BASE[name]
        return [k for k in allowed if k in found]

    def one(name, allowed):
        return raw.get(name) if isinstance(raw.get(name), str) and raw[name] in allowed else BASE[name]
    text = {name: raw[name].strip()[:500] if isinstance(raw.get(name), str) else BASE[name] for name in ("model", "theme", "out")}
    steps = some("stages", [s for s in STAGES if s not in ALWAYS])
    gates = [g for g in some("review", GATES) if g == "exportar" or "traducir" in steps]  # las otras dos son de traducir
    return {"stages": steps, "langs": some("langs", LANGUAGES)[:3] or ["es"],
            "clean": some("clean", CLEAN), "fix": some("fix", FIX), "engine": one("engine", translate.ENGINES),
            "src": one("src", translate.LANGS), "dst": one("dst", [k for k in translate.LANGS if k != "auto"]),
            "limits": _limits(raw.get("limits")), "total": _limits(raw.get("total")), "reader": one("reader", READERS),
            "formats": some("formats", FORMATS) or ["epub"], "pdf_size": one("pdf_size", convert.PDF_SIZES),
            "strict": one("strict", publication.STRICT), "epubcheck": raw.get("epubcheck") is True, "stop": raw.get("stop") is not False,
            "review": gates, **text}


def problems(recipe):
    """Lo que impide usarla, dicho para quien la escribe; [] si vale."""
    found, theme = [], recipe["theme"]
    if "traducir" in recipe["stages"] and recipe["src"] == recipe["dst"]:
        found.append("El idioma de origen y el de destino son el mismo.")
    if "maquetar" in recipe["stages"] and not theme and not recipe["reader"]:
        found.append("Elige un tema o un lector para «Maquetar», o quita esa etapa.")
    if theme and theme not in design.GALLERY and not (theme.lower().endswith(".lnstyle") and Path(theme).is_file()):
        found.append(f"No se encuentra el tema «{theme}».")
    return found


def _path():
    return sidefiles.SETTINGS.parent / "recetas.json"


def load_recipes():
    """{nombre: receta}: las de fábrica y las guardadas, que pueden cambiar una de fábrica con su mismo nombre."""
    try:
        saved = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    own = {str(n)[:80]: clean(r) for n, r in saved.items()} if isinstance(saved, dict) else {}
    return {n: clean(r) for n, r in BUILTIN.items() if n not in own} | own


def save_recipes(recipes):
    """Guarda las que no son de fábrica tal cual."""
    _path().parent.mkdir(parents=True, exist_ok=True)
    sidefiles.write_json(_path(), {n: r for n, r in recipes.items() if clean(BUILTIN.get(n)) != r or n not in BUILTIN})


def export_recipe(name, recipe, path):
    """La receta en un archivo. Sin la carpeta de salida ni la ruta de un tema propio, que son de este equipo."""
    theme = recipe["theme"] if recipe["theme"] in design.GALLERY else ""
    sidefiles.write_json(Path(path), {"format": FORMAT, "name": name, "recipe": recipe | {"out": "", "theme": theme}})


def import_recipe(path):
    """(nombre, receta) de un archivo .lnreceta."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("recipe"), dict):
            raise ValueError
    except (ValueError, UnicodeError):
        raise BookError(f"«{Path(path).name}» no es una receta de LightScriptor.") from None
    if type(data.get("format")) is not int or data["format"] > FORMAT:
        raise BookError("Esa receta la hizo una versión más nueva de LightScriptor: actualiza la aplicación.")
    return str(data.get("name") or Path(path).stem).strip()[:80], clean(data["recipe"])
