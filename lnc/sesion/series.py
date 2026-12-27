"""Los trabajos de una serie en el proceso de trabajo: comprobar la coherencia de sus tomos (leyendo su texto si hace
falta) y cambiar varias revisiones a la vez. Y lo que de ella sirve para traducir un tomo (terms)."""

import dataclasses
import logging
from pathlib import Path

from lnc.motor import convert, series, translate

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
    own = series_data(state, {"tr_glossary": [], "tr_notes": "", "tr_cards": {}})
    name, volume, cards = str(state.get("series", "")).strip(), str(state.get("volume", "")).strip(), own["tr_cards"]
    known = terms(path, name, volume, "\n".join(text for _, texts in sections for text in texts), dst)
    return {"sections": sections, "series": name, "glossary": known.glossary(own["tr_glossary"], cards),
            "style": {"notes": known.notes(own["tr_notes"], cards), "names": list(known.names), "called": known.called(cards),
                      "kept": list(known.kept)}}


def sync(name, recent, folder, source, targets, vocab=False, replace_styles=False, lock=None):
    """Copia el diseño de source a targets y lo fija como el de la serie. (SyncResult, audit)."""
    result = series.sync_design(source, targets, include_vocab=vocab, replace_styles=replace_styles, lock=lock)
    series.pin_design(source)
    return result, audit(name, recent, folder)


def replace_terms(name, recent, folder, changes, lock=None):
    """changes: [(ruta, forma mala, forma buena)]. (SyncResult, audit)."""
    changed, failed = [], []
    for path, wrong, right in changes:
        result = series.apply_canon_replacement([path], wrong, right, lock=lock)
        changed += result.changed
        failed += result.failed
    return series.SyncResult(list(dict.fromkeys(changed)), list(dict.fromkeys(failed))), audit(name, recent, folder)
