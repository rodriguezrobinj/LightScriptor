"""Perfil de párrafos por grupo de traducción: lo que el motor aprende de las correcciones de sus libros."""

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


def _read_profiles():
    try:
        data = json.loads(_profiles_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _threshold(pdf, review=None):
    """Los puntos para abrir párrafo al analizar pdf. Con revisión guardada, los de su análisis (review: la revisión
    leída): un umbral nuevo movería sus párrafos. Si no, los aprendidos del grupo, o los de siempre."""
    if isinstance(review, dict):
        value = review.get("threshold", convert.PARAGRAPH_SCORE)
    else:
        entry = _read_profiles().get(_group(pdf))
        value = entry.get("threshold") if isinstance(entry, dict) else None
    return value if isinstance(value, int) and value in convert.LEARN_RANGE else convert.PARAGRAPH_SCORE


def _learn(pdf, samples):
    """Guarda lo que enseñan las correcciones del libro pdf (las suyas sustituyen a las de antes: abrirlo otra vez no
    las cuenta dos veces) y recalcula el umbral del grupo con las de todos sus libros. Devuelve (grupo, umbral,
    correcciones) o None si el archivo no dice el grupo."""
    group = _group(pdf)
    if not group:
        return None
    profiles = _read_profiles()
    entry = profiles.get(group) if isinstance(profiles.get(group), dict) else {}
    books = entry.get("books") if isinstance(entry.get("books"), dict) else {}
    books[Path(pdf).name] = [[score, bool(cut)] for score, cut in samples[-BOOK_SAMPLES:]]
    every = [(score, cut) for rows in books.values() for score, cut in rows]
    threshold = convert.learned_threshold(every)
    fixes = sum((score < convert.PARAGRAPH_SCORE) == cut for score, cut in every)
    profiles[group] = {"books": books, "threshold": threshold}
    try:
        _profiles_path().parent.mkdir(parents=True, exist_ok=True)
        sidefiles.write_json(_profiles_path(), profiles)
    except OSError:
        pass  # sin perfil guardado: se aprende la próxima vez
    return group, threshold, fixes
