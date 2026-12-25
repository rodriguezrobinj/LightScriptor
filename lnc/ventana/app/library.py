"""Biblioteca de la pantalla de inicio: los tomos recientes agrupados por serie con su estado (capítulos revisados,
nota de calidad, EPUB al día) y lo que se hace con toda la serie: ver qué tomos tienen otro diseño y copiar el de uno a
los demás. Lo hace lnc.motor.series; aquí, lo que la ventana (files.py, home.py) le pide. Sin Qt."""

from collections import Counter

from lnc.motor import series
from lnc.motor.series import DESIGN, STALE  # noqa: F401
from lnc.motor.series.files import path_key as _key  # noqa: F401


def volume(pdf, memo):
    """Un tomo para su tarjeta: ruta, serie, número, capítulos revisados de los que hay, nota de calidad, estado y
    diseño. memo: lo leído de cada revisión, que no se repite mientras no cambie."""
    return series.read_volume(pdf, memo)


def shelves(recent, memo):
    """Los recientes por serie: ([(serie, [tomo…])], [ruta suelta…]). Una serie junta los recientes que la nombran, los
    tomos con revisión de su misma carpeta y los que el índice conoce de otras (series.gather), ordenados por número; con
    un solo tomo va suelta, como antes."""
    groups, loose = series.gather(recent, memo)
    shelf = []
    for found in groups.values():
        if len(found) > 1:
            shelf.append((found[-1]["series"], found))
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
    """Los de pdfs cuyo EPUB no es también el de otro tomo conocido (dos guardados con el mismo nombre en la misma
    carpeta): «Regenerar desfasados» solo escribe encima de esos; lo que hay en el otro puede ser ya del otro tomo."""
    owners = Counter(_key(series.volume_epub(path, info["output"])) for path, info in memo.items() if isinstance(path, str))
    return [str(pdf) for pdf in pdfs if owners[_key(series.volume_epub(pdf))] < 2]


def align(source, targets, *, lock=None):
    """Copia el diseño (DESIGN) de la revisión de source a las de targets, guardando antes cada una en .bak, y lo fija
    como el de la serie. Devuelve (tomos cambiados, los que no se pudo); uno sin revisión se salta (al abrirlo ya hereda
    de la serie)."""
    try:
        result = series.sync_design(source, targets, lock=lock)
    except (OSError, ValueError):
        return [], targets
    series.pin_design(source)
    return result
