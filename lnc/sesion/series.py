"""Los trabajos de una serie en el proceso de trabajo: comprobar la coherencia de sus tomos (leyendo su texto si hace
falta) y cambiar varias revisiones a la vez. Y lo que de ella sirve para traducir un tomo (terms)."""

import dataclasses
import json
import logging
from pathlib import Path

from lnc.motor import convert, series, translate
from lnc.motor.series import changes, sync as sync_engine
from lnc.motor.series.files import in_cloud

from .conversion import _cached_analysis
from .profiles import _threshold
from .review import _fit_review, _read_review, _replay, _review_for, inherited_for, series_data
from .rows import ON, _new_row_kinds, list_rows, saved_rows, wide_items

LOG = logging.getLogger("series")


def volume_book(path, deep=True):
    """El libro de un tomo como quedó revisado, para leer sus nombres. El EPUB al día es lo más rápido y trae todo lo
    corregido; sin él hay que analizar el original (deep), que tarda. None si no se puede."""
    try:
        if series.volume_status(path) == series.DONE:
            return convert.analyze(series.volume_epub(path))
        if not deep:
            return None
        # keep=False: leer una serie entera no debe borrar del disco los análisis de los libros en que se trabaja
        book = _cached_analysis(path, None, _threshold(path, _read_review(path)), keep=False)
        _fit_review(path, book)
        state = _review_for(path, book)
        if state:
            _replay(book, state)
        return book
    except (convert.BookError, OSError, ValueError, KeyError):
        LOG.warning("No se pudo leer el texto de «%s»", Path(path).name, exc_info=True)
        return None


def _find(name, recent, folder):
    found = series.discover_series(recent, (folder,))
    if name:
        record = next((r for r in found if r.series_id == series.series_id(name)), None)
    else:  # sin libro abierto: la serie con más tomos en la carpeta
        here = series.path_key(folder)
        record = max(found, key=lambda r: sum(series.path_key(Path(v.path).parent) == here for v in r.volumes),
                     default=None)
    if record is None:
        raise convert.BookError("Aún no hay tomos revisados de esta serie. Abre cada tomo, rellena «Serie» en «Editar "
                                "datos» y vuelve a comprobar.")
    return record


def audit(name, recent, folder, deep=False, progress=None):
    """(la serie, sus avisos, cuántos tomos quedan con el texto sin leer). recent: rutas de libros recientes; deep: lee
    también los tomos sin EPUB al día."""
    record = series.refresh_names(_find(name, recent, folder), lambda path: volume_book(path, deep), progress,
                                  series.save_series)
    record = series.save_series(dataclasses.replace(record, canon=series.build_canon(record)))
    return record, series.audit_series(record), len(series.unread(record))


def people(name, volume):
    """[(personaje, nota, tomo en el que aparece)] de la serie hasta ese volumen: nada de los posteriores."""
    record = series.load_series(name)
    return [(e.canonical, e.notes, e.first_volume) for e in series.characters(record, volume)] if record else []


def terms(path, name, volume, text, dst):
    """translate.SeriesTerms: lo que los demás tomos de la serie name, hasta volume, ya decidieron y sirve para traducir text
    al idioma dst. Cuentan los tomos de la carpeta de path y los que el índice conoce de otras."""
    key = series.series_id(name)
    here = series.discover_series((), (Path(path).parent,)) if key else ()
    record = next((r for r in here if r.series_id == key), None) or series.load_series(name)
    return translate.from_series(record, path, volume, text, dst)


def to_translate(path, dst):
    """Lo que la cola de la serie necesita de un tomo para traducirlo sin abrirlo: sus capítulos como los enseña la ventana,
    [(título, [texto])], su serie y con qué se traduce: su glosario y sus personajes con lo de la serie hasta él."""
    book = _cached_analysis(path, None, _threshold(path, _read_review(path)), keep=False)
    _fit_review(path, book)
    state = _review_for(path, book)
    if state:
        _replay(book, state)
    state, rows = state or inherited_for(path, book) | {"series": book.series, "volume": book.volume}, state["rows"] if state else {}
    heads = {int(row["item"]): row["title"] for row in list_rows(book, saved_rows(book, rows, wide_items(book)), _new_row_kinds(book, rows))
             if row["kind"] == ON}
    starts = sorted({0, *heads})
    sections = [(heads.get(a, "Inicio del libro"), [text for _, _, text in translate.units(book, a, b)])
                for a, b in zip(starts, [*starts[1:], len(book.blocks)])]
    return for_translation(path, dst, state, sections)


def for_translation(path, dst, state, sections):
    """Lo de to_translate de un tomo ya leído: sus sections y, de su revisión (state), con qué se traduce."""
    own = series_data(state, {"tr_glossary": [], "tr_notes": "", "tr_cards": {}})
    name, volume, cards = str(state.get("series", "")).strip(), str(state.get("volume", "")).strip(), own["tr_cards"]
    known = terms(path, name, volume, "\n".join(text for _, texts in sections for text in texts), dst)
    return {"sections": sections, "series": name, "glossary": known.glossary(own["tr_glossary"], cards),
            "style": {"notes": known.notes(own["tr_notes"], cards), "names": list(known.names), "called": known.called(cards),
                      "kept": list(known.kept)}, "timeline": state.get("timeline")}


def _master(name):
    record = series.load_series(name)
    return record.design_master if record else {}


def _source(path):
    """La revisión del tomo del que se copia, comprobada. BookError si no se puede usar: copiaría el diseño de otro
    libro a toda la serie."""
    if in_cloud(path):
        raise convert.BookError(f"«{Path(path).name}» está solo en la nube: ábrelo una vez para descargarlo y repite.")
    state = _read_review(path)
    if state is None:
        raise convert.BookError(f"La revisión de «{Path(path).name}» es de otro archivo o está dañada: abre ese tomo, "
                                "comprueba su diseño y repite.")
    return state


def apply_design(source, targets, vocab=False, replace_styles=False, lock=None, seen=None):
    """Copia el diseño de source a targets y lo fija como el de la serie. Un tomo que ya lo tiene no se toca, así que
    repetirlo solo cambia los que faltaron. (SyncResult, {ruta: por qué no})."""
    name, now = str(_source(source).get("series") or ""), changes.digest(series.review_path(source))
    if (seen or {}).get(str(source), now) != now:
        raise convert.BookError(f"La revisión de «{Path(source).name}» cambió después de la vista previa: repite para ver "
                                "qué se copiaría ahora.")
    with changes.Change(name, lock, seen) as change:
        before = _master(name)
        result = series.sync_design(source, targets, include_vocab=vocab, replace_styles=replace_styles, lock=change.volume)
        if changes.digest(series.review_path(source)) == now:
            series.pin_design(source)
        else:  # guardado desde otra ventana entretanto: se fijaría un diseño que no es el copiado
            change.failed[str(source)] = "su diseño cambió mientras se copiaba: repite para fijarlo como el de la serie"
            result = series.SyncResult(result.changed, [*result.failed, source])
        change.pin = [before, _master(name)]
    return result, change.failed


VOCAB_NAMES = {"words": ("palabra", "palabras"), "glossary": ("nombre del glosario", "nombres del glosario"),
               "tr_glossary": ("término de traducción", "términos de traducción"),
               "tr_notes": ("nota de personaje", "notas de personajes"), "snippets": ("fragmento", "fragmentos"),
               "grammar_rules": ("regla de gramática", "reglas de gramática")}


def preview(source, targets, vocab=False, replace_styles=False):
    """Qué cambiaría apply_design en cada tomo, sin escribir nada: [(ruta, resumen de su revisión, [cambio…])], el de
    origen el primero. El resumen vuelve a apply_design (seen): si la revisión cambia entretanto, ese tomo se queda como
    está, y si es la del origen no se copia nada."""
    out = [(str(source), changes.digest(series.review_path(source)), [])]
    base = _source(source)

    def items(value):
        return value.splitlines() if isinstance(value, str) else value or []

    for pdf in map(Path, targets):
        try:
            review = series.review_path(pdf)
            stamp, state = changes.digest(review), json.loads(review.read_text(encoding="utf-8"))
            names = [name for key, name in series.DESIGN.items()
                     if key != "named_styles" and state.get(key, None) != base.get(key, None)]
            if "named_styles" in base:
                styles = series.merge_styles(base["named_styles"], state.get("named_styles"),
                                             sync_engine._used_styles(state, pdf) if replace_styles else None)
                if styles != convert.clean_named_styles(state.get("named_styles")):
                    names.append(series.DESIGN["named_styles"])
            merged = sync_engine._merge_vocab(base, state) if vocab else {}
            more = [(len([x for x in items(merged[key]) if x not in items(state.get(key))]), key)
                    for key in VOCAB_NAMES if key in merged]
        except (OSError, ValueError, TypeError, AttributeError):
            continue  # al aplicarlo se dice por qué no se puede
        out.append((str(pdf), stamp, [*dict.fromkeys(names), *(convert.counted(n, *VOCAB_NAMES[key]) for n, key in more if n)]))
    return out


def sync(name, recent, folder, source, targets, vocab=False, replace_styles=False, lock=None, seen=None):
    """apply_design y la serie comprobada de nuevo: (SyncResult, audit, {ruta: por qué no})."""
    result, reasons = apply_design(source, targets, vocab, replace_styles, lock, seen)
    return result, audit(name, recent, folder), reasons


def replace_terms(name, recent, folder, fixes, lock=None):
    """fixes: [(ruta, forma mala, forma buena)]. (SyncResult, audit, {ruta: por qué no})."""
    changed, failed = [], []
    with changes.Change(name, lock) as change:
        for path, wrong, right in fixes:
            result = series.apply_canon_replacement([path], wrong, right, lock=change.volume)
            changed += result.changed
            failed += result.failed
    result = series.SyncResult(list(dict.fromkeys(changed)), list(dict.fromkeys(failed)))
    return result, audit(name, recent, folder), change.failed


def undo(name, recent, folder, lock=None):
    """Deshace el último cambio de sync o replace_terms en la serie. (([ruta], {ruta: por qué no}), audit)."""
    return changes.undo(name, lock), audit(name, recent, folder)
