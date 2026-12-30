"""Biblioteca de la pantalla de inicio: los tomos recientes agrupados por serie con su estado (capítulos revisados,
nota de calidad, EPUB al día) y lo que se hace con toda la serie: ver qué tomos tienen otro diseño y copiar el de uno a
los demás. Lo hace lnc.motor.series; aquí, lo que la ventana (files.py, home.py) le pide. Sin Qt."""

import re
import time
from pathlib import Path

from lnc.motor import series
from lnc.motor.series import DESIGN, STALE  # noqa: F401
from lnc.motor.series.files import DONE, FRESH, IN_PROGRESS, epub_name, out_base, output_path, path_key as _key
from lnc.sesion import series as jobs
from lnc.sesion.conversion import _batch_out
from lnc.sesion.projects import STAGES
from lnc.sesion.translation import exchange

STATUS = (FRESH, IN_PROGRESS, DONE, STALE, "No se encuentra")
PROGRESS = ("Sin empezar", "A medias", "Completa")
DATES = {"Última semana": 7, "Último mes": 31, "Último año": 366}
FILTERS = {"collection": "Colección", "stage": "Estado editorial", "review": "Revisión", "translation": "Traducción", "epub": "EPUB",
           "kind": "Formato", "date": "Revisado"}


def volume(pdf, memo):
    """Un tomo para su tarjeta: ruta, serie, número, capítulos revisados de los que hay, nota de calidad, estado y
    diseño. memo: lo leído de cada revisión, que no se repite mientras no cambie."""
    return _more(series.read_volume(pdf, memo), pdf, memo)


def _more(info, pdf, memo):
    """El tomo con lo que está fuera de su revisión: cuánto hay traducido y cuándo se revisó."""
    return {**info, "translated": _translated(pdf, memo), "when": info["stamp"][0] / 1e9 if info["stamp"] else 0}


def _translated(pdf, memo):
    """Párrafos con traducción guardada junto al libro; solo se vuelve a leer si el archivo cambió."""
    try:
        found = exchange.path(pdf).stat()
    except OSError:
        return 0
    stamp, old = (found.st_mtime_ns, found.st_size), memo.get(("translated", _key(pdf)))
    if old is None or old[0] != stamp:
        try:
            data = exchange.parse(exchange.path(pdf))
            count = len(data["done"]) + sum(v is not None for v in data["places"].values())
        except (OSError, exchange.NewerFile, *exchange.DAMAGED):
            count = 0
        memo["translated", _key(pdf)] = old = stamp, count
    return old[1]


def progress(done, total):
    return PROGRESS[0] if not done else PROGRESS[2] if total and done >= total else PROGRESS[1]


def facts(path, info, collections, kind):
    """Lo que cada filtro mira de un tomo: {filtro: [valores]}."""
    info = info or {}
    return {"collection": [n for n, paths in collections.items() if _key(path) in {_key(p) for p in paths}],
            "stage": [info.get("stage", STAGES[0])], "review": [progress(info.get("done"), info.get("total"))],
            "translation": [progress(info.get("translated"), info.get("texts"))], "epub": [info.get("status", "No se encuentra")],
            "kind": [kind], "date": [n for n, days in DATES.items() if time.time() - (info.get("when") or 0) < 86400 * days]}


def wanted(query, series_name, path, info):
    """¿Están todas las palabras buscadas en el tomo? Un número es el del volumen o una palabra entera: «3» no es «13»."""
    info = info or {}
    volume = str(info.get("volume") or "")
    text = " ".join((series_name, Path(path).name, info.get("title") or "", info.get("series") or "", info.get("stage") or STAGES[0],
                     f"volumen {volume} vol. {volume} tomo {volume}" if volume else "")).casefold()
    return all(re.search(rf"(?<!\d){re.escape(w)}(?!\d)", text) if w.isdigit() else w in text for w in query.casefold().split())


def visible(groups, query, chosen, collections, kind_of):
    """{posición en groups: [los tomos que pasan la búsqueda y todos los filtros]}, sin los grupos vacíos. chosen: {filtro:
    valor}."""
    out = {}
    for n, (_, name, volumes, _) in enumerate(groups):
        keep = [(path, info) for path, info in volumes if wanted(query, name, path, info)
                and all(value in facts(path, info, collections, kind_of(path))[f] for f, value in chosen.items())]
        if keep:
            out[n] = keep
    return out


def clean_collections(value):
    """Las colecciones de los ajustes: {nombre: [ruta]}."""
    value = value if isinstance(value, dict) else {}
    return {str(n)[:60]: [p for p in paths if isinstance(p, str)] for n, paths in value.items() if isinstance(paths, list) and str(n).strip()}


def shelves(recent, memo):
    """Los recientes por serie: ([(serie, [tomo…])], [ruta suelta…]). Una serie junta los recientes que la nombran, los
    tomos con revisión de su misma carpeta y los que el índice conoce de otras (series.gather), ordenados por número; con
    un solo tomo va suelta, como antes."""
    groups, loose = series.gather(recent, memo)
    shelf = []
    for found in groups.values():
        if len(found) > 1:
            shelf.append((found[-1]["series"], [_more(info, info["path"], memo) for info in found]))
        else:
            loose += [p for p in recent if _key(p) == _key(found[0]["path"])]
    keep = {p: n for n, p in enumerate(recent)}
    return shelf, sorted(loose, key=lambda p: keep.get(p, len(keep)))


def differences(volumes):
    """{ruta: [qué cambia]} de los tomos cuyo diseño no es el de la serie: el fijado al igualarla o, si nunca se igualó,
    el del último revisado."""
    revised = [v for v in volumes if v["stamp"] is not None]
    if len(revised) < 2:
        return {}
    master = next((v["master"] for v in revised if v.get("master")), None) \
        or max(revised, key=lambda v: v["stamp"])["design"]
    found = {vol["path"]: series.design_differences(master, vol["design"]) for vol in revised}
    return {path: names for path, names in found.items() if names}


def own_outputs(pdfs, memo):
    """(saved, shared) para «Regenerar desfasados»: los de pdfs que se escriben encima de su último EPUB y los que no se
    tocan, porque tanto ese como el de junto a su libro son también los de otro tomo conocido. Los demás salen junto a
    su libro. Se miran el EPUB y el KEPUB: cuál sale no se sabe hasta analizar el libro (la revisión puede no valer, y
    entonces cuentan las opciones y la serie)."""
    def beside(pdf):
        return {_key(epub_name(out_base(pdf), kepub)) for kepub in (False, True)}

    owners = [(beside(path), {_key(made)} if (made := output_path(path, info["output"])) else set())
              for path, info in memo.items() if isinstance(path, str)]
    saved, shared = [], []
    for pdf in map(str, pdfs):
        own = beside(pdf)  # el PDF y su Word salen en el mismo EPUB: es el mismo libro (_batch_sources)
        others = set().union(*(names | made for names, made in owners if names != own))
        if others.isdisjoint(_key(_batch_out(pdf, kepub, [pdf])) for kepub in (False, True)):
            saved.append(pdf)
        elif not others.isdisjoint(own):
            shared.append(pdf)
    return saved, shared


def align(source, targets, *, lock=None):
    """Copia el diseño (DESIGN) de la revisión de source a las de targets, guardando antes cada una en .bak, y lo fija
    como el de la serie. Devuelve (tomos cambiados, los que no se pudo); uno sin revisión se salta (al abrirlo ya hereda
    de la serie)."""
    try:
        return jobs.apply_design(source, targets, lock=lock)[0]
    except (OSError, ValueError):
        return [], targets
