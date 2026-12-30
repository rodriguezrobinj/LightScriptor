"""Índice de las series: qué tomos tiene cada una aunque vivan en carpetas distintas, y lo leído de cada revisión, para no
leerlas enteras cada vez. Un .json por serie en la carpeta de datos («series»); se puede borrar: se rehace solo."""

import dataclasses
import hashlib
import json
import logging
import re
import shutil
import unicodedata
from datetime import datetime
from pathlib import Path

from lnc.motor import convert
from lnc.util import sidefiles

from .cards import clean_cards
from .files import epub_state, exported_volume, in_cloud, path_key, review_matches, review_path, sources
from .model import DESIGN, SeriesRecord, VolumeRef, volume_number

LOG = logging.getLogger("series")
FORMAT = 4  # de digest: al cambiarlo, lo guardado por otra versión se vuelve a leer
CHAPTER = "Capítulo"  # tipo de las filas que son capítulo en la revisión (sesion.rows.ON)
META = ("author", "illustrator", "translator", "lang")  # lo que debe coincidir en toda la colección
RESERVED = re.compile(r"(?:con|prn|aux|nul|com\d|lpt\d)", re.I)  # Windows no deja llamar así a un archivo
BROKEN = (OSError, TypeError, ValueError, KeyError, AttributeError)


def series_id(name):
    """Nombre de archivo de una serie: sin mayúsculas, tildes ni signos, así «Re:Zero» y «re zero» son la misma. "" si
    no hay nombre."""
    name = " ".join(str(name or "").split())
    plain = re.sub(r"[\u0300-\u036f]", "", unicodedata.normalize("NFD", name))
    slug = re.sub(r"[\W_]+", "-", unicodedata.normalize("NFC", plain).casefold()).strip("-")
    if name and (not slug or len(slug) > 80 or RESERVED.fullmatch(slug)):
        slug = f"{slug[:60]}-{hashlib.sha1(name.casefold().encode()).hexdigest()[:8]}".strip("-")
    return slug


def folder():
    return sidefiles.data_dir() / "series"


def _file(key):
    return folder() / f"{key}.json"


def _read(path):
    """La serie de un archivo del índice; si está dañado, la de su copia. None si no hay ninguna."""
    for source in (path, path.with_name(path.name + ".bak")):
        try:
            record = SeriesRecord.from_dict(json.loads(source.read_text(encoding="utf-8")))
            # El formato 2 no tenía "output": vale hasta que read_volume lea la revisión otra vez (stamp None); tirado,
            # «Personajes» se quedaba vacío hasta releer el texto de cada tomo
            digests = {k: {**d, "format": FORMAT, "output": "", "stamp": None} if d.get("format") == 2 else d
                       for k, d in record.digests.items()}
            return dataclasses.replace(record, digests={k: d for k, d in digests.items() if d.get("format") == FORMAT})
        except FileNotFoundError:
            if source == path:
                return None
        except BROKEN:
            LOG.warning("Índice de serie ilegible: %s", source.name, exc_info=True)
    return None


def load_series(name):
    """La serie name del índice (también por otro de sus nombres), o None."""
    key = series_id(name)
    if not key:
        return None
    record = _read(_file(key))
    if record is None and folder().is_dir():
        record = next((r for r in map(_read, sorted(folder().glob("*.json")))
                       if r and key in map(series_id, r.aliases)), None)
    return record


def save_series(record):
    """Escribe la serie en el índice, con la de antes en .bak (una sola: el índice se escribe a menudo)."""
    record = dataclasses.replace(record, updated_at=datetime.now().isoformat(timespec="seconds"))
    path = _file(record.series_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copyfile(path, path.with_name(path.name + ".bak"))
    sidefiles.write_json(path, record.to_dict())
    return record


def _texts(value):
    return [str(v) for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _pairs(value):
    return [[str(p[0]), str(p[1])] for p in value if isinstance(p, (list, tuple)) and len(p) == 2] \
        if isinstance(value, list) else []


def digest(state):
    """Lo que el índice y los avisos necesitan de una revisión, validado (el .json se puede editar a mano)."""
    from .bible import clean
    state = state if isinstance(state, dict) else {}
    rows = state.get("rows") if isinstance(state.get("rows"), dict) else {}
    chapters = [r for r in rows.values() if isinstance(r, list) and r and r[0] == CHAPTER]
    score, blocks, pdf = state.get("score"), state.get("blocks"), state.get("pdf")
    edits = state.get("edits") if isinstance(state.get("edits"), list) else []
    design = {k: state[k] for k in DESIGN if k in state}
    if "named_styles" in design:
        design["named_styles"] = convert.clean_named_styles(design["named_styles"])
    text = [pdf[0], pdf[2:]] if isinstance(pdf, list) and pdf else None
    return {"format": FORMAT, "series": str(state.get("series") or "").strip(), "volume": str(state.get("volume") or "").strip(),
            "title": str(state.get("title") or "").strip(),
            "stage": str(state.get("stage") or "Importado")[:30],
            "timeline": clean(state.get("timeline")),
            "done": sum(len(r) > 2 and bool(r[2]) for r in chapters), "total": len(chapters),
            "score": score if isinstance(score, int) and not isinstance(score, bool) else None,
            "blocks": blocks if isinstance(blocks, int) else 0,
            "texts": state["texts"] if type(state.get("texts")) is int else 0,  # párrafos con texto, para el avance de la traducción
            "resume": type(state.get("editor_at")) is int,  # el editor quedó en algún sitio
            "cover": bool(state.get("cover")),  # portada elegida a mano
            "output": state["epub_output"] if isinstance(state.get("epub_output"), str) else "",
            "design": design, "meta": {k: str(state.get(k) or "").strip() for k in META},
            "vocab": {"words": _texts(state.get("words")), "glossary": _texts(state.get("glossary")),
                      "tr_glossary": _pairs(state.get("tr_glossary")), "replacements": _pairs(state.get("replacements")),
                      "tr_notes": state["tr_notes"] if isinstance(state.get("tr_notes"), str) else "",
                      "tr_cards": clean_cards(state.get("tr_cards"))},
            # cambia con el texto del tomo, no con cada guardado: dice si los nombres leídos siguen valiendo
            "text_key": hashlib.sha1(json.dumps([text, edits]).encode()).hexdigest()}


def _stamp(review):
    try:
        info = review.stat()
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size, info.st_ino


def _keep_names(new, old):
    """Los nombres ya leídos del texto siguen con el tomo aunque su revisión cambie (canon.refresh_names los renueva)."""
    return {**new, **{k: old[k] for k in ("names", "names_key") if k in old}} if old else new


def _with_status(read, pdf, source):
    return {**read, "path": pdf,
            "status": epub_state(pdf, read["reviewed"], read["output"]) if source else "No se encuentra"}


def read_volume(pdf, memo):
    """Lo leído de la revisión de un tomo, con su ruta y su estado. memo: lo de antes, por la clave de la ruta; solo se
    vuelve a leer la revisión que cambió: leerlas enteras en cada repintado paraba el arranque."""
    pdf, review = Path(pdf), review_path(pdf)
    stamp, source, key = _stamp(review), list(_stamp(pdf) or ()), path_key(pdf)
    old = memo.get(key)
    if old is None or old["stamp"] != stamp or old.get("source_stamp") != source:
        state = {}
        if stamp is not None:
            try:
                state = json.loads(review.read_text(encoding="utf-8"))
            except ValueError:
                state = {}
            except OSError:  # OneDrive la tiene ocupada: lo de antes, y la próxima vez se vuelve a leer
                old = old or {"stamp": None, "reviewed": False, **digest({})}
                return _with_status(old, pdf, source)
        reviewed = stamp is not None and (in_cloud(pdf) or review_matches(state, pdf))
        memo[key] = old = _keep_names({"stamp": stamp, "source_stamp": source, "reviewed": reviewed, **digest(state)}, old)
    return _with_status(old, pdf, source)


def _saved(key, memo):
    """La serie key del índice; memo recuerda la leída mientras su archivo no cambie."""
    stamp = _stamp(_file(key))
    old = memo.get(("series", key))
    if old is None or old[0] != stamp:
        memo["series", key] = old = stamp, _read(_file(key)) if stamp else None
    return old[1]


def _place(info):
    """El sitio de un tomo en su serie: su número o, si no lo tiene, lo que diga («extra»)."""
    number = volume_number(info["volume"])
    return info["volume"].casefold() if number is None else number


def gather(recent, memo, folders=()):
    """Los tomos por serie: ({series_id: [tomo…]} en orden de número, [ruta suelta…]). Una serie junta los recientes que
    la nombran, los tomos con revisión de sus carpetas y, de otras carpetas, los del índice cuyo número falta (una copia
    de la carpeta no repite los tomos). folders: carpetas en las que buscar también series nuevas."""
    groups, loose = {}, []
    for path in recent:
        info = read_volume(path, memo) if Path(path).is_file() else None
        key = series_id(info["series"]) if info else ""
        if key:
            groups.setdefault(key, {})[path_key(path)] = info
        else:
            loose.append(path)
    new = {Path(f) for f in folders}
    for place in new | {info["path"].parent for found in groups.values() for info in found.values()}:
        try:
            books = sources(place)
        except OSError:
            continue
        for book in books:
            if any(path_key(book) in found for found in groups.values()) or not review_path(book).is_file():
                continue
            info = read_volume(book, memo)
            key = series_id(info["series"])
            if key in groups or key and place in new:
                groups.setdefault(key, {})[path_key(book)] = info
    for key, found in groups.items():
        # El Word exportado de un tomo, si se abrió en la app, tiene su revisión: no es otro tomo, va suelto
        copies = [k for k, info in found.items() if exported_volume(info["path"]) is not None]
        have = {_place(info) for k, info in found.items() if k not in copies}
        for k in copies:
            if _place(found[k]) in have:
                loose += [path for path in recent if path_key(path) == k]
                del found[k]
        record = _saved(key, memo)
        have = {_place(info) for info in found.values()}
        for ref in record.volumes if record else ():
            if path_key(ref.path) in found or not Path(ref.path).is_file():
                continue
            memo.setdefault(path_key(ref.path), record.digests.get(path_key(ref.path)))
            info = read_volume(ref.path, memo)
            if series_id(info["series"]) == key and _place(info) not in have | {""}:
                found[path_key(ref.path)] = info
                have.add(_place(info))
        if record and record.design_master:
            for info in found.values():
                info["master"] = record.design_master
    return {key: sorted(found.values(), key=lambda info: _ref(info).order) for key, found in groups.items()}, loose


def _ref(info):
    return VolumeRef(str(info["path"]), str(review_path(info["path"])), info["volume"], info["title"], info["stamp"],
                     info["done"], info["total"], info["score"], info.get("status", ""), info["blocks"])


def _names(found, before=()):
    """(nombre más usado de la serie, los demás)."""
    names = [name for name in found if name]
    best = max(dict.fromkeys(names), key=names.count)
    return best, tuple(sorted({*names, *before} - {best}))


def discover_series(recent, extra_folders=()):
    """Las series de los recientes y de extra_folders como están ahora en el disco, con lo que el índice ya sabía de
    ellas. No escribe nada (save_series)."""
    memo = {}
    for path in sorted(folder().glob("*.json")) if folder().is_dir() else ():
        record = _saved(path.stem, memo)
        if record:
            memo.update(record.digests)
    out = []
    for key, found in gather(recent, memo, extra_folders)[0].items():
        old = _saved(key, memo) or SeriesRecord(key, "")
        name, aliases = _names([info["series"] for info in found], (old.name, *old.aliases) if old.name else ())
        digests = {path_key(info["path"]): {k: v for k, v in info.items() if k not in ("path", "status", "master")}
                   for info in found}
        out.append(dataclasses.replace(old, name=name, aliases=aliases, volumes=tuple(map(_ref, found)),
                                       digests=digests))
    return out


def _forget(key, keep):
    """Quita el tomo key de las demás series: su campo «Serie» cambió (o se estaba escribiendo)."""
    for path in folder().glob("*.json") if folder().is_dir() else ():
        record = _read(path) if path.stem != keep else None
        if record is None or key not in record.digests:
            continue
        volumes = tuple(v for v in record.volumes if path_key(v.path) != key)
        if volumes:
            save_series(dataclasses.replace(record, volumes=volumes,
                                            digests={k: d for k, d in record.digests.items() if k != key}))
        else:
            path.unlink(missing_ok=True)


def register_volume(book_path, review_state):
    """Apunta en el índice un tomo cuya revisión se acaba de guardar. Se llama con cada guardado: solo lee su serie, y
    solo escribe si cambió algo que el índice muestra. Un fallo al escribirlo no afecta a la revisión."""
    fresh = digest(review_state)
    series, key, book = series_id(fresh["series"]), path_key(book_path), Path(book_path)
    if not series:
        return None
    try:
        record = _read(_file(series)) or SeriesRecord(series, fresh["series"])
        old = record.digests.get(key)
        if old is None:
            _forget(key, series)
        fresh = _keep_names({"stamp": _stamp(review_path(book)), "source_stamp": list(_stamp(book) or ()),
                             "reviewed": True, **fresh}, old)
        if old and {**old, "stamp": None} == {**json.loads(json.dumps(fresh)), "stamp": None}:
            return record
        ref = _ref({**fresh, "path": book, "status": epub_state(book, True, fresh["output"])})
        volumes = sorted([*(v for v in record.volumes if path_key(v.path) != key), ref], key=lambda v: v.order)
        digests = {**record.digests, key: fresh}
        name, aliases = _names([d["series"] for d in digests.values()], (record.name, *record.aliases))
        return save_series(dataclasses.replace(record, name=name, aliases=aliases, volumes=tuple(volumes),
                                               digests=digests))
    except OSError:
        LOG.warning("No se pudo apuntar «%s» en su serie", book.name, exc_info=True)
        return None


def pin_design(source):
    """Fija el diseño del tomo source como el de su serie: los avisos y la biblioteca comparan con él."""
    info = read_volume(source, {})
    key = series_id(info["series"])
    if not key:
        return
    try:
        save_series(dataclasses.replace(_read(_file(key)) or SeriesRecord(key, info["series"]),
                                        design_master=info["design"]))
    except OSError:
        LOG.warning("No se pudo fijar el diseño de «%s»", info["series"], exc_info=True)


def missing_volumes(record):
    """Los tomos enteros que faltan entre el primero y el último."""
    have = {int(v.number) for v in record.volumes if v.number is not None and v.number.is_integer()}
    return [n for n in range(min(have), max(have)) if n not in have] if have else []
