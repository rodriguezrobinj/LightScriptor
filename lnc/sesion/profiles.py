"""Perfil de párrafos por grupo de traducción: lo que el motor aprende de las correcciones de sus libros."""

import contextlib
import json
import re
from pathlib import Path

from lnc.motor import convert
from lnc.util import sidefiles

PROFILES_FILE = "perfiles-parrafo.json"  # junto a los ajustes; el proceso de trabajo lo lee al analizar
BOOK_SAMPLES = 2000  # muestras guardadas por libro: las de un libro enorme no tapan las de los demás


def _profiles_path():
    return sidefiles.SETTINGS.parent / PROFILES_FILE


def _group(pdf):
    """El grupo de traducción del nombre del archivo («Oukoku… - Volumen 02 [BtoomT].pdf» → «BtoomT»), o ""."""
    match = re.search(r"\[([^\]]+)\]\s*$", Path(pdf).stem)
    return match[1].strip() if match else ""


def _load_profiles():
    """Los perfiles guardados. OSError si están pero ahora no se pueden leer (OneDrive, antivirus); ValueError si el
    archivo está dañado."""
    try:
        data = json.loads(_profiles_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError("perfiles sin grupos")
    return data


def _read_profiles():
    try:
        return _load_profiles()
    except (OSError, ValueError):
        return {}


def _threshold(pdf, review=None):
    """Los puntos para abrir párrafo al analizar pdf. Con revisión guardada, los de su análisis (review: la revisión
    leída): un umbral nuevo movería sus párrafos. Si no, los aprendidos del grupo, o los de siempre."""
    if isinstance(review, dict):
        value = review.get("threshold", convert.PARAGRAPH_SCORE)
    else:
        entry = _read_profiles().get(_group(pdf))
        value = entry.get("threshold") if isinstance(entry, dict) and not entry.get("off") else None
    return value if isinstance(value, int) and value in convert.LEARN_RANGE else convert.PARAGRAPH_SCORE


def _learn(pdf, samples, tries=3):
    """Guarda lo que enseñan las correcciones del libro pdf (las suyas sustituyen a las de antes: abrirlo otra vez no
    las cuenta dos veces, y sin ninguna, porque se deshicieron, el libro deja de contar) y recalcula el umbral del grupo
    con las de todos sus libros. Devuelve (grupo, umbral, correcciones) o None si el archivo no dice el grupo."""
    group = _group(pdf)
    if not group:
        return None
    readable = True
    try:
        profiles = _load_profiles()
    except ValueError:  # dañado: se aparta en .bak y se empieza otro
        profiles = {}
        try:
            _profiles_path().replace(sidefiles.backup(_profiles_path()))
        except OSError:
            readable = False
    except OSError:  # ocupado: escribir encima borraba lo aprendido de todos los demás grupos
        profiles, readable = {}, False
    entry = profiles.get(group) if isinstance(profiles.get(group), dict) else {}
    books = _books(entry)
    name, rows = Path(pdf).name, [[score, bool(cut)] for score, cut in samples[-BOOK_SAMPLES:]]
    if rows != _books(entry.get("forgotten")).get(name):  # lo olvidado a propósito no vuelve al abrir su libro
        books[name] = rows
    if not books.get(name):
        books.pop(name, None)
    every = [(score, cut) for rows in books.values() for score, cut in rows]
    threshold = convert.learned_threshold(every, books=books.values())
    fixes = sum((score < convert.PARAGRAPH_SCORE) == cut for score, cut in every)
    if not readable:  # se aprende la próxima vez
        return group, threshold, fixes
    after = {**entry, "books": books, "threshold": threshold}
    if after == entry or not books and not entry:
        return group, threshold, fixes  # nada nuevo que escribir
    if tries and _read_profiles() != profiles:  # otra ventana lo ha escrito mientras: se empieza con lo suyo
        return _learn(pdf, samples, tries - 1)
    profiles[group] = after
    with contextlib.suppress(OSError):  # sin perfil guardado: se aprende la próxima vez
        _save_profiles(profiles)
    return group, threshold, fixes


def _books(entry):
    """Las muestras por libro de un perfil; {} si no las tiene o el archivo se tocó a mano."""
    books = entry.get("books") if isinstance(entry, dict) else None
    return {name: rows for name, rows in books.items() if isinstance(rows, list)
            and all(isinstance(r, list) and len(r) == 2 and isinstance(r[0], (int, float)) for r in rows)} if isinstance(books, dict) else {}


def _save_profiles(profiles):
    _profiles_path().parent.mkdir(parents=True, exist_ok=True)
    sidefiles.write_json(_profiles_path(), profiles)


def learned():
    """Lo aprendido, para enseñarlo: [{group, books, fixes, threshold, off, forgotten}] por nombre de grupo."""
    rows = []
    for group, entry in sorted(_read_profiles().items(), key=lambda pair: pair[0].casefold()):
        if isinstance(entry, dict):
            books = _books(entry)
            rows.append({"group": group, "books": len(books), "off": bool(entry.get("off")),
                         "fixes": sum((score < convert.PARAGRAPH_SCORE) == cut for part in books.values() for score, cut in part),
                         "threshold": entry.get("threshold", convert.PARAGRAPH_SCORE), "forgotten": bool(entry.get("forgotten"))})
    return rows


def change(group, action):
    """Lo que la persona decide sobre un grupo: «off» no usa lo aprendido, «on» lo vuelve a usar, «forget» lo olvida y
    «recover» trae lo olvidado. OSError o ValueError si el archivo no se puede leer o escribir."""
    profiles = _load_profiles()
    entry = profiles.get(group)
    if not isinstance(entry, dict):
        return
    if action in ("on", "off"):
        entry["off"] = action == "off"
    elif action == "forget" and _books(entry):
        entry = {"off": bool(entry.get("off")), "books": {}, "threshold": convert.PARAGRAPH_SCORE,
                 "forgotten": {"books": {**_books(entry.get("forgotten")), **_books(entry)}}}
    elif action == "recover" and entry.get("forgotten"):
        books = {**_books(entry["forgotten"]), **_books(entry)}  # lo corregido después manda
        every = [tuple(row) for rows in books.values() for row in rows]
        entry = {"off": bool(entry.get("off")), "books": books, "threshold": convert.learned_threshold(every, books=books.values())}
    profiles[group] = entry
    _save_profiles(profiles)
