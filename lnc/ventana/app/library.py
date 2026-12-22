"""Biblioteca de la pantalla de inicio: los tomos recientes agrupados por serie con su estado (capítulos revisados,
nota de calidad, EPUB al día) y lo que se hace con toda la serie: regenerar los EPUB desfasados, ver qué tomos
tienen otro diseño y copiar el de uno a los demás. Sin Qt: la ventana (files.py) lo dibuja."""

import json
import os
import re
from pathlib import Path
from lnc.util import sidefiles
from lnc.ventana.rows import ON
from .metadata import _volume_status
from .input_formats import sources as _sources
from .review import _review_path

# Lo que da el aspecto al libro: lo que se compara entre tomos y lo que «Igualar el diseño» copia (no los datos del
# tomo ni los glosarios, que ya se heredan aparte)
DESIGN = {"style": "estilo", "separator": "separador", "separator_icon": "separador", "separator_color": "separador",
          "font": "letra", "font_file": "letra", "typography": "tipografía", "indent_all": "sangría",
          "hyphenate": "guiones", "title_style": "títulos", "heading_font": "letra de títulos",
          "heading_font_file": "letra de títulos", "box_style": "recuadros", "note_style": "notas",
          "toc_style": "índice", "full_page": "ilustraciones", "css_overrides": "CSS", "template": "plantilla"}
STALE = "EPUB anterior a la revisión"


def _key(path):
    return os.path.normcase(os.path.abspath(path))


def _number(volume):
    """Orden de los tomos por su número («2.5» entre 2 y 3); los que no lo tienen, al final."""
    found = re.search(r"\d+(?:[.,]\d+)?", str(volume.get("volume") or ""))
    return (0, float(found[0].replace(",", ".")), volume["path"].name) if found else (1, 0, volume["path"].name)


def volume(pdf, memo):
    """Un tomo para su tarjeta: ruta, serie, número, capítulos revisados de los que hay, nota de calidad, estado y
    diseño. memo: lo leído de cada revisión por su fecha; leerlas enteras en cada repintado paraba el arranque."""
    pdf, review = Path(pdf), _review_path(pdf)
    try:
        stamp = review.stat().st_mtime_ns
    except OSError:
        stamp = None
    summary = memo.get(_key(pdf))
    if summary is None or summary["stamp"] != stamp:
        state = {}
        if stamp is not None:
            try:
                state = json.loads(review.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                state = {}
        state = state if isinstance(state, dict) else {}
        rows = state.get("rows") if isinstance(state.get("rows"), dict) else {}
        chapters = [r for r in rows.values() if isinstance(r, list) and r and r[0] == ON]
        score = state.get("score")
        summary = {"stamp": stamp, "series": str(state.get("series") or "").strip(),
                   "volume": str(state.get("volume") or "").strip(),
                   "done": sum(len(r) > 2 and bool(r[2]) for r in chapters), "total": len(chapters),
                   "score": score if isinstance(score, int) and not isinstance(score, bool) else None,
                   "cover": bool(state.get("cover")),  # portada elegida a mano
                   "design": {k: state[k] for k in DESIGN if k in state}}
        memo[_key(pdf)] = summary
    return {**summary, "path": pdf, "status": _volume_status(pdf) if pdf.exists() else "No se encuentra"}


def shelves(recent, memo):
    """Los recientes por serie: ([(serie, [tomo…])], [ruta suelta…]). Una serie junta los recientes que la nombran
    y los tomos con revisión de su misma carpeta, ordenados por número; con un solo tomo va suelta, como antes."""
    groups, loose, order = {}, [], []
    for path in recent:
        if not Path(path).is_file():
            loose.append(path)
            continue
        info = volume(path, memo)
        name = info["series"].lower()
        if not name:
            loose.append(path)
            continue
        if name not in groups:
            groups[name], order = {}, order + [(name, path)]
        groups[name][_key(path)] = info
    for folder in {Path(info["path"]).parent for found in groups.values() for info in found.values()}:
        try:
            sources = _sources(folder)
        except OSError:
            continue
        for source in sources:
            if _key(source) not in {k for found in groups.values() for k in found} and _review_path(source).is_file():
                info = volume(source, memo)
                if info["series"].lower() in groups:
                    groups[info["series"].lower()][_key(source)] = info
    shelf = []
    for name, first in order:
        found = sorted(groups[name].values(), key=_number)
        if len(found) > 1:
            shelf.append((found[-1]["series"], found))
        else:
            loose.append(first)
    keep = {p: n for n, p in enumerate(recent)}
    return shelf, sorted(loose, key=lambda p: keep.get(p, len(keep)))


def differences(volumes):
    """{ruta: [qué cambia]} de los tomos cuyo diseño no es el del último revisado de la serie. Solo cuenta lo que
    ambos guardan: una revisión de antes sin ese campo no es otro diseño."""
    revised = [v for v in volumes if v["stamp"] is not None]
    if len(revised) < 2:
        return {}
    newest = max(revised, key=lambda v: v["stamp"])
    found = {}
    for vol in revised:
        names = [DESIGN[k] for k, value in newest["design"].items() if k in vol["design"] and vol["design"][k] != value]
        if names:
            found[vol["path"]] = list(dict.fromkeys(names))
    return found


def align(source, targets):
    """Copia el diseño (DESIGN) de la revisión de source a las de targets, guardando antes cada una en .bak.
    Devuelve los tomos cambiados; uno sin revisión se salta (al abrirlo ya hereda de la serie)."""
    try:
        state = json.loads(_review_path(source).read_text(encoding="utf-8"))
        # una clave que falta en la fuente es su valor por defecto: también se quita en el destino
        design = {k: state[k] for k in DESIGN if k in state}
        missing = set(DESIGN) - set(design)
    except (OSError, ValueError, AttributeError):
        return []
    changed = []
    for pdf in targets:
        path = _review_path(pdf)
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(state, dict) or (
                    all(state.get(k) == v for k, v in design.items()) and not missing & set(state)):
                continue
            sidefiles.backup(path).write_bytes(path.read_bytes())
            sidefiles.write_json(path, {k: v for k, v in {**state, **design}.items() if k not in missing})
        except (OSError, ValueError):
            continue
        changed.append(Path(pdf))
    return changed
