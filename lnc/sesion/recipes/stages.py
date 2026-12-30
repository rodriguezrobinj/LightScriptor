"""Lo que una receta hace con un tomo, en el proceso de trabajo: leerlo, limpiarlo, ponerle la traducción guardada, corregirlo, validarlo y
exportarlo. Los cambios van solo a los archivos que salen: la revisión del libro y su original no se tocan."""
import collections
import contextlib
import copy
import dataclasses
import hashlib
import json
import time
from pathlib import Path

import pymupdf

from lnc.motor import convert, publication, translate
from lnc.motor.convert import BookError
from lnc.motor.ocr import Corrections
from lnc.motor.series import path_key
from lnc.motor.translate import key

from .. import series as series_jobs
from ..cli import OUT_EXTS, UNREVIEWED, _default_output, _options, _output_path, _theme, _write
from ..conversion import STALE, _engine_stamp, _export_options, _prepare, stale_notes, unread_notes
from ..review import book_data, issue_key, series_data
from ..rows import _block_title
from ..translation import exchange

PASSES = 4  # un párrafo con varias erratas las arregla de una en una
SHOWN = 200  # cambios que se apuntan uno a uno
TEXTS = ("docx", "md", "txt")  # sin hoja de estilo: el tema no les cambia nada


def _is_scan(path):
    if Path(path).suffix.lower() != ".pdf":
        return False
    with contextlib.suppress(Exception), pymupdf.open(path) as doc:  # dañado o con contraseña: lo dirá quien lo lea
        return bool(len(doc)) and not any(page.get_text().strip() for page in doc)
    return False


def recognise(path, recipe):
    """Deja dicho en qué idioma se lee un escaneado, si nadie lo decidió ya en «Escaneo y texto…». BookError si lo es y la receta no
    reconoce texto."""
    if not _is_scan(path):
        return
    if "reconocer" not in recipe["stages"]:
        raise BookError("Es un escaneado sin texto y la receta no incluye «Reconocer el texto».")
    if recipe["langs"] != ["es"] and Corrections.load(path) is None:
        Corrections(path, {"langs": recipe["langs"]}).save()


class Work:
    """Un tomo según va quedando. done: {tipo de aviso: arreglos}; changes: [(antes, después)] para enseñarlos."""

    def __init__(self, path, recipe):
        recognise(path, recipe)
        self.path, self.recipe = path, recipe
        self.book, chapters, removed, self.state = _prepare(path, UNREVIEWED)
        self.chapters, self.removed, self.breaks = list(chapters), set(removed), list(self.state["_breaks"])
        self.done, self.changes, self.notes = collections.Counter(), [], unread_notes(self.book)

    def issues(self):
        """El informe de calidad como el de la ventana, sin lo que se ignoró en el libro."""
        own, ignored = series_data(self.state, {"words": [], "glossary": []}), book_data(self.state)["ignored"]
        return [i for i in convert.quality_report(
            self.book, glossary=tuple(own["glossary"]), lang=str(self.state.get("lang") or "es"), known=tuple(own["words"]),
            titles=tuple(t for _, t in self.chapters), chapters=tuple(k for k, _ in self.chapters)) if issue_key(i) not in ignored]

    def edit(self, start, end, text):
        """Un cambio de edit_section, con los capítulos y lo quitado en su sitio nuevo. Sin texto, el párrafo se da por quitado: los
        demás no se mueven."""
        blocks = self.book.blocks
        if not text.strip():
            self.removed.update(range(start, end))
            return
        old, was = len(blocks), {k: _block_title(blocks[k]) for k in range(start, end) if blocks[k].kind == "heading"}
        convert.edit_section(self.book, start, end, text, exact=True)
        blocks, shift = self.book.blocks, len(self.book.blocks) - old

        def at(k):
            return k if k < start or k < end and not shift else k + shift if k >= end else start

        self.chapters = [(at(k), _block_title(blocks[at(k)]) if was.get(k) == title else title) for k, title in self.chapters]
        self.removed, self.breaks = {at(k) for k in self.removed}, [at(k) for k in self.breaks]

    def fix(self, kinds):
        """Arregla los avisos de esos tipos que tienen arreglo seguro."""
        kinds, tried = set(kinds), set()
        for _ in range(PASSES):
            chosen = {}
            for issue in self.issues():
                mark = (issue.kind, issue.before, issue.after)
                if (issue.kind in kinds and issue.edit and issue.confidence == "high" and mark not in tried
                        and issue.edit[0] not in self.removed):
                    chosen.setdefault(issue.edit[0], (issue, mark))
            last = len(self.book.blocks) + 1
            for start in sorted(chosen, reverse=True):  # de atrás adelante: los sitios de los demás siguen valiendo
                issue, mark = chosen[start]
                if issue.edit[1] > last:  # toca el párrafo del siguiente: en la vuelta que viene
                    continue
                last = start
                tried.add(mark)
                self.edit(*issue.edit[:3])
                self.done[issue.kind] += 1
                self.changes.append((issue.before[:200], issue.after[:200]))
            if not chosen:
                break

    def lines(self):
        return translate.units(self.book, 0, len(self.book.blocks))

    def put(self, found):
        """Pone la traducción guardada, found: [(clave del original, traducción o "")] en el orden de lines. Devuelve cuántos párrafos
        se quedan en su idioma."""
        lines = self.lines()
        if [key(text) for *_, text in lines] != [k for k, _ in found]:
            raise BookError("El libro cambió mientras se traducía: vuelve a poner el tomo en marcha.")
        done = {k: text for (k, *_), (_, text) in zip(lines, found) if text}
        starts = sorted({0, *(k for k, _ in self.chapters)})
        for a, b in reversed(list(zip(starts, [*starts[1:], len(self.book.blocks)]))):
            before, after = convert.section_text(self.book, a, b), translate.translated_section(self.book, a, b, done)
            if after != before:
                self.edit(a, b, after)
        self.state["lang"] = self.book.language = self.recipe["dst"]
        return len(lines) - len(done)


def to_translate(path, recipe):
    """Lo que la cola de traducción necesita del tomo (series.to_translate), con el texto ya limpio."""
    work = _cleaned(path, recipe)
    starts = sorted({0, *(k for k, _ in work.chapters)})
    names = dict(work.chapters)
    sections = [(names.get(a, "Inicio del libro"), [text for *_, text in translate.units(work.book, a, b)])
                for a, b in zip(starts, [*starts[1:], len(work.book.blocks)])]
    state = work.state | {"series": work.book.series, "volume": work.book.volume}
    return series_jobs.for_translation(path, recipe["dst"], state, sections)


def _cleaned(path, recipe):
    work = Work(path, recipe)
    if "limpiar" in recipe["stages"]:
        work.fix(recipe["clean"])
    return work


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=repr).encode()).hexdigest()


def _content(work):
    """Huella de lo que dice el libro, con sus imágenes: si no cambia, no hay que volver a escribirlo."""
    def plain(value):
        if isinstance(value, bytes):
            return hashlib.sha256(value).hexdigest()
        if dataclasses.is_dataclass(value):
            return [plain(getattr(value, f.name)) for f in dataclasses.fields(value)]
        if isinstance(value, dict):
            return {str(k): plain(v) for k, v in value.items()}
        return [plain(v) for v in value] if isinstance(value, (list, tuple)) else value
    return _digest([plain(work.book), work.chapters, sorted(work.removed), work.breaks, _engine_stamp()])


def _settings(work, fmt):
    """(opciones de write_epub, lo que de ellas cambia ese formato)."""
    recipe, asked = work.recipe, {}
    if "maquetar" in recipe["stages"] and recipe["theme"] and fmt not in TEXTS:
        asked = _theme(recipe["theme"])
        if work.book.origin and fmt in ("epub", "kepub"):  # con el diseño del EPUB original el tema no se vería
            asked["rebuild_epub"] = True
    reader = recipe["reader"] if "maquetar" in recipe["stages"] else ""
    options = _options(work.state | (convert.OUTPUT_PROFILES[reader] | {"profile": reader} if reader else {}), fmt, None, asked)
    options["breaks"] = list(work.breaks)
    if fmt in ("md", "txt"):
        return options, _export_options(options)
    if fmt == "docx":
        return options, _export_options(options, "template", "lang")
    return options, options | ({"size": recipe["pdf_size"]} if fmt == "pdf" else {})


def untouched(output):
    """¿El archivo que dejó una vuelta anterior sigue como se dejó?"""
    try:
        info = Path(output["path"]).stat()
    except OSError:
        return False
    return [info.st_size, info.st_mtime_ns] == output["stat"]


def _target(path, fmt, folder, before, taken):
    """Dónde sale: el sitio de la vuelta anterior si nadie ha tocado ese archivo; si no, uno que no pise nada."""
    wanted = _default_output(path, fmt, fmt == "kepub", folder or None)
    if before and Path(before["path"]).parent == wanted.parent and (untouched(before) or not Path(before["path"]).exists()):
        return Path(before["path"])
    target, used, n = _output_path(path, fmt, fmt == "kepub", folder or None, taken), {path_key(p) for p in taken}, 0
    ext = OUT_EXTS[fmt]
    stem = target.name.removesuffix(ext).removesuffix(" (LNC)")
    # de un texto no se sabe quién lo escribió; y en una simulación lo de los demás tomos aún no está en el disco
    while path_key(target) in used or target.exists() and fmt in ("html", "md", "txt"):
        n += 1
        target = target.with_name(f"{stem}{f' {n}' if n > 1 else ''} (LNC){ext}")
    return target


def _profile(recipe, fmt):
    ext = ".epub" if fmt == "kepub" else "." + fmt
    return publication.clean_profile({"format": ext, "strict": recipe["strict"], "epubcheck": recipe["epubcheck"]})


def _rows(checks):
    return [{"level": c.level, "area": c.area, "title": c.title, "detail": c.detail, "page": c.page} for c in checks]


def _ready(path, recipe, found):
    """(el tomo listo para exportar, cuántos párrafos se quedan sin traducir)."""
    work, left = _cleaned(path, recipe), 0
    if found is not None:
        left = work.put(found)
    if "corregir" in recipe["stages"]:
        work.fix(recipe["fix"])
    return work, left


def _checked(work, recipe, left, options):
    """[Check] de antes de exportar, uno por asunto aunque varios formatos lo repitan."""
    issues, found = work.issues(), {}
    alts = book_data(work.state)["alts"]
    for fmt in recipe["formats"]:
        for c in publication.before(work.book, work.chapters, work.removed, _profile(recipe, fmt), issues=issues, alts=alts,
                                    options=options, pending=left, cover_lost=work.state["_cover_lost"]):
            found.setdefault((c.key, c.title), c)
    return publication.split(found.values())[0]


def look(path, recipe, folder="", found=None, taken=(), before=None):
    """Lo que la receta haría con el tomo, sin escribir nada: para la simulación y para quien lo tiene que aprobar."""
    recipe, before = dict(recipe), before or {}
    waiting = None
    if "traducir" in recipe["stages"] and found is None:  # aún sin traducir: lo que ya esté guardado no se paga otra vez
        work, left = _cleaned(path, recipe), 0
        saved = exchange._read_file(exchange.path(path))
        have = {k for k, v in (saved["done"] | {k: v for k, v in saved["places"].items() if v}).items() if v.get("dst") == recipe["dst"]}
        waiting = [text for *_, text in work.lines() if key(text) not in have]
    else:
        work, left = _ready(path, recipe, found)
    options, _ = _settings(work, recipe["formats"][0])
    checks = _checked(work, recipe, left, options)
    outputs, used = [], list(taken)
    for fmt in recipe["formats"]:
        target = _target(path, fmt, folder, before.get(fmt), used)
        used.append(target)
        outputs.append({"format": fmt, "path": str(target), "replaces": target.exists()})
    notes = work.notes + ([STALE] if work.state["_stale"] else [])
    return {"title": work.book.title, "series": work.book.series, "volume": work.book.volume, "fixes": dict(work.done),
            "changes": work.changes[:SHOWN], "waiting": waiting, "checks": _rows(checks), "verdict": publication.verdict(checks),
            "outputs": outputs, "notes": notes}


def produce(path, recipe, folder="", found=None, before=None, taken=(), checks_before=None):
    """Escribe el tomo en los formatos de la receta. before: {formato: salida} de la vuelta anterior; lo que saldría igual no se vuelve a
    escribir. Un formato que falla no para los demás. No lanza por ellos: van en "failed"."""
    before, started = before or {}, time.monotonic()
    work, left = _ready(path, recipe, found)
    out = {"title": work.book.title, "series": work.book.series, "volume": work.book.volume, "fixes": dict(work.done),
           "changes": work.changes[:SHOWN], "notes": work.notes, "outputs": {}, "failed": {}, "checks": {}, "kept": [], "stopped": ""}
    validating = "validar" in recipe["stages"]
    if validating:
        checks = _checked(work, recipe, left, _settings(work, recipe["formats"][0])[0])
        out["checks"][""] = _rows(checks)
        errors = [c.title for c in checks if c.level == "Error"]
        if errors and recipe["stop"]:
            out["outputs"] = {fmt: o for fmt, o in before.items() if fmt in recipe["formats"]}
            out["stopped"] = f"{convert.counted(len(errors), 'error')} al validar: {errors[0]}"
            return out
    content = _content(work)
    for fmt in recipe["formats"]:
        last = before.get(fmt)
        try:
            options, matters = _settings(work, fmt)
            stamp = _digest([content, fmt, matters])
            if last and last["stamp"] == stamp and untouched(last) and Path(last["path"]).parent == Path(folder or Path(path).parent):
                out["outputs"][fmt], out["checks"][fmt] = last, (checks_before or {}).get(fmt, [])
                out["kept"].append(fmt)
                continue
            target = _target(path, fmt, folder, last, [*taken, *(o["path"] for o in out["outputs"].values())])
            notes = stale_notes(work.state, target) if work.state["_stale"] or work.state["_cover_lost"] else []
            book = copy.deepcopy(work.book)  # al escribir, un formato no debe cambiar el libro de los demás
            notes += _write(book, work.chapters, sorted(work.removed), work.state, target, options, fmt, recipe["pdf_size"])
            info = target.stat()
            out["outputs"][fmt] = {"path": str(target), "stat": [info.st_size, info.st_mtime_ns], "stamp": stamp}
            rows = [{"level": "Aviso", "area": "Conversión", "title": note, "detail": "", "page": 0} for note in dict.fromkeys(notes)]
            if validating:
                profile = _profile(recipe, fmt)
                rows += _rows(publication.split(publication.after(target, profile, (work.book, work.chapters, sorted(work.removed), options)))[0])
            out["checks"][fmt] = rows
        except Exception as e:  # ese formato no sale; los demás sí
            out["failed"][fmt] = str(e) or type(e).__name__
            if last:
                out["outputs"][fmt] = last
    out["seconds"] = round(time.monotonic() - started, 1)
    return out
