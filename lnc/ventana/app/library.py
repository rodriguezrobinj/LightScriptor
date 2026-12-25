"""Biblioteca de la pantalla de inicio: los tomos recientes agrupados por serie con su estado (capítulos revisados,
nota de calidad, EPUB al día) y lo que se hace con toda la serie: ver qué tomos tienen otro diseño y copiar el de uno a
los demás. Lo hace lnc.motor.series; aquí, lo que la ventana (files.py, home.py) le pide. Sin Qt."""

from lnc.motor import series
from lnc.motor.series import DESIGN, STALE  # noqa: F401
from lnc.motor.series.files import epub_name, out_base, output_path, path_key as _key
from lnc.sesion.conversion import _batch_out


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


def own_outputs(pdfs, memo, options):
    """(saved, shared) para «Regenerar desfasados»: los de pdfs que se escriben encima de su último EPUB y los que no se
    tocan, porque tanto ese como el de junto a su libro son también los de otro tomo conocido. Los demás salen junto a
    su libro. options: las de un libro sin revisión que valga."""
    def beside(pdf):
        return {_key(epub_name(out_base(pdf), kepub)) for kepub in (False, True)}

    owners = [(beside(path), {_key(made)} if (made := output_path(path, info["output"])) else set())
              for path, info in memo.items() if isinstance(path, str)]
    saved, shared = [], []
    for pdf in map(str, pdfs):
        own = beside(pdf)  # el PDF y su Word salen en el mismo EPUB: es el mismo libro (_batch_sources)
        others = set().union(*(names | made for names, made in owners if names != own))
        # si la revisión ya no cuadra con el libro (se sabe al analizarlo), sale con options: se miran los dos destinos
        kepubs = {bool(state.get("kepub")) for state in (options, series.read_review(pdf) or options)}
        if others.isdisjoint(_key(_batch_out(pdf, kepub, [pdf])) for kepub in kepubs):
            saved.append(pdf)
        elif not others.isdisjoint(_key(_batch_out(pdf, kepub)) for kepub in kepubs):
            shared.append(pdf)
    return saved, shared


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
