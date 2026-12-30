"""Lo que se decidió sobre el escaneo de un libro: con qué ajustes se lee y las hojas corregidas a mano. Vive junto al libro
(«Libro.lnepub.ocr.json») y vale solo para ese mismo archivo."""
import hashlib
import json

from lnc.util import sidefiles

from .languages import LANGUAGES
from .layout import KINDS, TEXT
from .prepare import DEFAULT

TAIL = ".lnepub.ocr.json"
FORMAT = 1
DIRECTIONS = ("auto", "horizontal", "vertical")
MANY = 5000  # renglones de una hoja


def clean_settings(raw):
    raw = raw if isinstance(raw, dict) else {}
    langs = [code for code in raw.get("langs") or () if code in LANGUAGES] if isinstance(raw.get("langs"), list) else []
    steps = raw.get("steps") if isinstance(raw.get("steps"), dict) else {}
    return {"langs": list(dict.fromkeys(langs))[:3] or ["es"], "direction": raw.get("direction") if raw.get("direction") in DIRECTIONS else "auto",
            "steps": {k: steps[k] if isinstance(steps.get(k), bool) else on for k, on in DEFAULT.items()},
            "check": raw.get("check") is not False} | ({"reader": reader} if isinstance(reader := raw.get("reader"), str) and reader else {})


def settings_key(settings):
    return json.dumps(clean_settings(settings), sort_keys=True)


def _box(raw, limit=20000):
    good = isinstance(raw, list) and len(raw) == 4 and all(type(v) in (int, float) and -limit < v < limit for v in raw)
    return [float(v) for v in raw] if good and raw[0] <= raw[2] and raw[1] <= raw[3] else None


def clean_page(raw):
    """Una hoja leída, validada (el archivo se puede editar a mano); None si no lo es."""
    if not isinstance(raw, dict) or not isinstance(raw.get("regions"), list):
        return None
    size = raw.get("size")
    if not (isinstance(size, list) and len(size) == 2 and all(type(v) in (int, float) and 0 < v < 20000 for v in size)):
        return None
    regions = []
    for r in raw["regions"][:MANY]:
        box = _box(r.get("box")) if isinstance(r, dict) else None
        if not box:
            continue
        lines = []
        for line in (r.get("lines") if isinstance(r.get("lines"), list) else [])[:MANY]:
            at = _box(line.get("box")) if isinstance(line, dict) else None
            if at and isinstance(line.get("text"), str):
                sure = line.get("sure")
                lines.append({"text": " ".join(line["text"].split())[:2000], "box": at}
                             | ({"sure": min(1, max(0, sure))} if type(sure) in (int, float) else {}))
        regions.append({"kind": r["kind"] if r.get("kind") in KINDS else TEXT, "box": box, "lines": lines})
    return {"size": size, "vertical": raw.get("vertical") is True, "regions": regions}


def identity(pdf):
    with open(pdf, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class Corrections:
    """settings: cómo se leen las hojas sin corregir. pages: {número de hoja, desde 0: la hoja corregida}. everything: leer también las
    que ya traen texto (el de un OCR malo)."""

    def __init__(self, pdf, settings=None, pages=None, everything=False):
        self.pdf, self.settings = pdf, clean_settings(settings)
        self.pages, self.everything = pages or {}, everything

    @classmethod
    def load(cls, pdf):
        """Las del libro, o None si no hay, no se entienden o son de otro archivo."""
        try:
            data = json.loads(sidefiles.path(pdf, TAIL).read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("format") != FORMAT or data.get("source") != identity(pdf):
                return None
        except (OSError, ValueError):
            return None
        raw = data.get("pages") if isinstance(data.get("pages"), dict) else {}
        pages = {int(n): page for n, found in raw.items() if n.isdecimal() and (page := clean_page(found))}
        return cls(pdf, data.get("settings"), pages, data.get("everything") is True)

    def save(self):
        """OSError si no se pudo escribir."""
        sidefiles.write_json(sidefiles.path(self.pdf, TAIL), {
            "format": FORMAT, "source": identity(self.pdf), "settings": self.settings, "everything": self.everything,
            "pages": {str(n): self.pages[n] for n in sorted(self.pages)}})
