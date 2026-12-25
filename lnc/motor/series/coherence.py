"""Lo que no cuadra entre los tomos de una serie: nombres y términos, diseño, estilos con nombre y datos de la colección.
Sale de lo leído de cada revisión (catalog.digest); el texto solo hace falta para los nombres (canon.refresh_names)."""

import collections

from lnc.motor import convert
from lnc.motor.quality import LEVELS

from .canon import build_canon, refresh_names
from .catalog import missing_volumes
from .files import path_key
from .model import DESIGN, ISSUES, SeriesIssue

FIELDS = {"author": ("El autor", "Revisar"), "illustrator": ("El ilustrador", "Revisar"),
          "lang": ("El idioma", "Revisar"), "translator": ("El traductor", "Menor")}  # cambia de verdad en algunas series


def _styles(design):
    return {s["id"]: s for s in design.get("named_styles") or ()}


def design_differences(master, design):
    """Qué cambia de design respecto a master, dicho para leerlo. Solo cuenta lo que ambos guardan: una revisión de antes
    sin ese campo no es otro diseño. Un estilo con nombre que solo tiene el tomo tampoco lo es."""
    names = [DESIGN[k] for k, value in master.items()
             if k in DESIGN and k != "named_styles" and k in design and design[k] != value]
    if "named_styles" in master and "named_styles" in design:
        have = _styles(design)
        if any(have.get(key) != style for key, style in _styles(master).items()):
            names.append(DESIGN["named_styles"])
    return list(dict.fromkeys(names))


def master_design(record):
    """El diseño que manda: el fijado al igualar la serie o, si nunca se igualó, el del último tomo revisado."""
    revised = [v for v in record.volumes if v.stamp is not None and path_key(v.path) in record.digests]
    if record.design_master or not revised:
        return record.design_master
    return record.digests[path_key(max(revised, key=lambda v: v.stamp).path)]["design"]


def _listed(labels):
    """«tomo 3», «tomos 1, 2 y 4»."""
    labels = list(dict.fromkeys(labels))
    names = labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " y " + labels[-1]
    return ("tomo " if len(labels) == 1 else "tomos ") + names


def _term_issues(record):
    by_path = {ref.path: ref for ref in record.volumes}
    for entry in build_canon(record, variant_paths=True).entries:
        listed = entry.source != "detectado"
        for variant, paths in entry.variants.items():
            refs = [by_path[path] for path in paths]
            places = [ref.volume or ref.label for ref in refs]
            for ref in refs:
                origin = f" para «{entry.term}»" if entry.source == "traduccion" else ""
                yield SeriesIssue(
                    "glosario_desviado" if listed else "nombre_inconsistente", "Revisar" if listed else "Menor",
                    ref.path, ref.label, f"«{variant}» en vez de «{entry.canonical}»{origin}",
                    f"{'El glosario de la serie escribe' if listed else 'La serie escribe casi siempre'} "
                    f"«{entry.canonical}»; «{variant}» sale en: {_listed(places)}."
                    + (f" Aparece por primera vez en: {_listed([entry.first_volume])}." if entry.first_volume else ""),
                    f"Cambiar «{variant}» por «{entry.canonical}» en ese tomo. Si son dos nombres distintos, pon los dos "
                    "en el glosario de un tomo.", (variant, entry.canonical))


def _order_issues(record):
    missing = missing_volumes(record)
    if missing:
        yield SeriesIssue("orden_volumen", "Menor", "", "Serie", f"Falta en la serie: {_listed(map(str, missing))}",
                          "No hay ningún tomo revisado con ese número.",
                          "Abre el tomo que falta, o corrige el campo «Volumen» si es otro.")
    places = collections.defaultdict(list)
    for ref in record.volumes:
        if not ref.volume:
            yield SeriesIssue("orden_volumen", "Revisar", ref.path, ref.label, "Sin número de volumen",
                              "El EPUB sale sin posición en la colección (group-position): el lector no sabe ordenarlo.",
                              "Rellena «Volumen» en «Editar datos».")
        elif ref.number is not None:
            places[ref.number].append(ref)
    for same in places.values():
        for ref in same if len(same) > 1 else ():
            others = ", ".join(f"«{o.path.replace(chr(92), '/').rsplit('/', 1)[-1]}»" for o in same if o is not ref)
            yield SeriesIssue("orden_volumen", "Revisar", ref.path, ref.label, f"Número repetido: {ref.volume}",
                              f"También es el tomo {ref.volume}: {others}.",
                              "Corrige «Volumen» en uno de los dos, o borra la revisión del que no uses.")


def _meta_issues(record, volumes):
    for ref, d in volumes:
        if d["series"] != record.name:
            yield SeriesIssue("metadato_serie", "Revisar", ref.path, ref.label, f"La serie se llama «{d['series']}»",
                              f"Los demás tomos dicen «{record.name}»: el lector los pone en dos colecciones "
                              "(belongs-to-collection).", f"Escribe «{record.name}» en «Serie».")
    for name, (label, level) in FIELDS.items():
        values = [d["meta"][name] for _, d in volumes if d["meta"][name]]
        if not values:
            continue
        usual = max(dict.fromkeys(values), key=values.count)
        if values.count(usual) < 2:
            continue  # cada tomo dice uno: no se sabe cuál es el bueno
        for ref, d in volumes:
            value = d["meta"][name]
            if value.casefold() != usual.casefold():
                yield SeriesIssue("metadato_serie", level if value else "Menor", ref.path, ref.label,
                                  f"{label} es «{value}»" if value else f"{label} está vacío",
                                  f"En los demás tomos: «{usual}».", f"Si es un error, escribe «{usual}» en sus datos.")


def _design_issues(record, volumes):
    master = master_design(record)
    for ref, d in volumes:
        names = [n for n in design_differences(master, d["design"]) if n != DESIGN["named_styles"]]
        if names:
            yield SeriesIssue("diseno_desfasado", "Menor", ref.path, ref.label, f"Otro diseño: {', '.join(names)}",
                              "No es el diseño de la serie: el fijado con «Sincronizar diseño y estilos…» o, si no hay, el "
                              "del último tomo revisado.", "«Sincronizar diseño y estilos…» lo iguala.")
    found = {}
    for design in (master, *(d["design"] for _, d in volumes)):
        for key, style in _styles(design).items():
            found.setdefault(key, style)
    for ref, d in volumes:
        have = _styles(d["design"])
        lost = [f"«{s['name']}»" for key, s in found.items() if key not in have]
        other = [f"«{s['name']}»" for key, s in found.items() if key in have and have[key] != s]
        parts = [f"{text} {', '.join(names)}" for text, names in (("falta", lost), ("distinto", other)) if names]
        if parts:
            yield SeriesIssue("estilo_faltante", "Menor", ref.path, ref.label, f"Estilos con nombre: {'; '.join(parts)}",
                              "Otro tomo de la serie los tiene, o con otro formato.",
                              "«Sincronizar diseño y estilos…» los copia sin borrar los de este tomo.")


def audit_series(record, book_loader=None):
    """Los avisos entre tomos, por tipo y tomo. book_loader(ruta): el libro de un tomo cuyos nombres falta leer; sin él,
    los nombres son los ya leídos y los de las revisiones."""
    if book_loader:
        record = refresh_names(record, book_loader)
    volumes = [(ref, d) for ref in record.volumes
               if ref.stamp is not None and (d := record.digests.get(path_key(ref.path))) is not None]
    found = [*_term_issues(record), *_order_issues(record), *_meta_issues(record, volumes),
             *_design_issues(record, volumes)]
    kinds, order = list(ISSUES), {ref.path: n for n, ref in enumerate(record.volumes)}
    return sorted(found, key=lambda i: (kinds.index(i.kind), order.get(i.volume_path, -1), LEVELS.index(i.severity)))


def summary(issues):
    """«3 avisos en 2 tomos», o que todo cuadra."""
    if not issues:
        return "Todo cuadra entre los tomos"
    places = {i.volume_path for i in issues if i.volume_path}
    return convert.counted(len(issues), "aviso") + (f" en {convert.counted(len(places), 'tomo')}" if places else "")
