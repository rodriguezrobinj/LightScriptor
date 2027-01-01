"""El .json de la traducción, junto al libro: la copia que viaja con él y que leen los demás tomos, el editor y las
versiones anteriores de la aplicación. Y la memoria de la serie, que sale de esos archivos."""
import collections
import hashlib
import json
import os
from pathlib import Path

from lnc.motor.translate import Place, key
from lnc.util import sidefiles

EMPTY = {"src": "auto", "dst": "es"}
DAMAGED = (ValueError, KeyError, TypeError, AttributeError)  # no es JSON, o no es una traducción
VERSION = 2  # con «apariciones» y «alternativas»; sin número, la de antes


class NewerFile(Exception):
    """El archivo lo hizo una versión más nueva: escribir encima perdería lo que trae."""


def path(pdf):
    return sidefiles.path(pdf, ".lnepub.traduccion.json")


def clean(v, src, dst):
    """Una traducción guardada, con lo suyo y nada más: el .json se puede editar a mano. None si no lo es."""
    if not isinstance(v, dict) or not str(v.get("text") or "").strip():
        return None
    entry = {"text": str(v["text"]), "hand": bool(v.get("hand")), "src": str(v.get("src") or src), "dst": str(v.get("dst") or dst)}
    if isinstance(v.get("engine"), str) and v["engine"]:
        entry["engine"] = v["engine"][:160]
    if v.get("source"):
        entry["source"] = str(v["source"])
    if v.get("memory"):
        entry["memory"] = True
    check = v.get("review")
    if isinstance(check, dict) and check.get("for"):
        problem, fix = str(check.get("problem") or "").strip(), str(check.get("fix") or "").strip()
        # Un problema sin corrección sigue siendo un problema: antes, al volver a abrir, salía «Revisado»
        entry["review"] = {"for": str(check["for"])} | ({"problem": problem, "fix": fix} if problem or fix else {"ok": True})
        if check.get("decision") in ("aceptada", "descartada") and "ok" in entry["review"]:
            entry["review"]["decision"] = check["decision"]
    return entry


def parse(file_path):
    """Todo lo del archivo: {"src", "dst", "done", "places": {id: traducción o None}, "alternatives", "book", "version"}."""
    data = json.loads(Path(file_path).read_text(encoding="utf-8"))
    version = data.get("version") if isinstance(data.get("version"), int) else 1
    if version > VERSION:
        raise NewerFile()
    src, dst = str(data.get("src") or "auto"), str(data.get("dst") or "es")
    done = {str(k): entry for k, v in data["done"].items() if (entry := clean(v, src, dst))}
    placed = data.get("apariciones") if isinstance(data.get("apariciones"), dict) else {}
    others = data.get("alternativas") if isinstance(data.get("alternativas"), dict) else {}
    alternatives = {str(k): [entry | {"why": str(v.get("why") or "otra versión"), "at": float(v.get("at") or 0)}
                             for v in found if (entry := clean(v, src, dst))]
                    for k, found in others.items() if isinstance(found, list)}
    return {"src": src, "dst": dst, "done": done, "places": {str(k): clean(v, src, dst) for k, v in placed.items()},
            "alternatives": {k: v for k, v in alternatives.items() if v}, "book": str(data.get("libro") or ""), "version": version}


def _together(data):
    """Lo que ve quien solo busca por clave: lo inequívoco y, con su id, cada aparición con traducción propia."""
    done = data["done"] | {k: v for k, v in data["places"].items() if v}
    for k in [k for k, v in data["places"].items() if v is None]:
        done.pop(k, None)
    return {"src": data["src"], "dst": data["dst"], "done": done}


def read(pdf):
    """Traducciones guardadas de este libro: {"src", "dst", "done": {id: {"text", "hand", "src", "dst"}}}. El id de un
    párrafo es la clave de su original (translate.key), con «-2», «-3»… en las repeticiones que tienen traducción propia. Cada
    una lleva sus idiomas: se puede haber traducido parte a otro por error. Además, si los tiene: "source" (el original),
    "engine" (motor de origen), "memory" (viene de otro tomo) y "review" (lo que dijo la IA revisora: {"for": clave de la traducción que miró, y "ok" o
    "problem" y "fix"}). "backup": la copia del archivo, si estaba dañado. OSError si otro programa lo tiene bloqueado:
    tomarlo por vacío borraba lo corregido a mano al guardar el párrafo siguiente."""
    from . import service  # el servicio usa este módulo
    service.flush(pdf)  # abierto ahora mismo: lo último puede no estar aún en el archivo
    file_path = path(pdf)
    try:
        return _together(parse(file_path))
    except FileNotFoundError:
        return dict(EMPTY, done={})
    except DAMAGED:
        return dict(EMPTY, done={}, backup=set_aside(file_path))


def set_aside(file_path):
    """Aparta un archivo dañado. Devuelve su copia."""
    backup = sidefiles.backup(file_path)
    os.replace(file_path, backup)
    return backup


def fingerprint(entry):
    """Huella de lo que dice una traducción, para saber si cambió desde la última copia; "" si no hay."""
    if entry is None:
        return ""
    said = [entry["text"], entry["hand"], entry.get("src"), entry.get("dst"), bool(entry.get("memory")), entry.get("review")]
    if entry.get("engine"):
        said.append(entry["engine"])
    return hashlib.sha1(json.dumps(said, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:12]


def same(a, b):
    return all(a.get(field) == b.get(field) for field in ("text", "hand", "src", "dst", "engine"))


def arrange(entries, places):
    """(lo inequívoco por clave, lo que va por aparición). Un texto cuyas repeticiones dicen lo mismo va por su clave, como
    siempre: lo entienden las versiones anteriores. Con traducciones distintas solo va por aparición: aplanarlas sería perder
    una sin avisar."""
    groups = collections.defaultdict(list)
    for p in places:
        groups[key(p.text)].append(p.id)
    placed = {p.id for p in places}
    for k, entry in entries.items():
        if k not in placed:  # un párrafo que ya no está en el libro: se conserva
            groups[key(entry["source"]) if entry.get("source") else k.split("-")[0]].append(k)
    done, apart = {}, {}
    for code, ids in groups.items():
        here = [k for k in ids if k in entries]
        if not here:
            continue
        agreed = all(same(entries[k], entries[here[0]]) for k in here[1:])
        if agreed:
            done[code] = entries[here[0]]
        plain = agreed and len(here) == len(ids) and all(k.split("-")[0] == code for k in ids)
        if not plain:
            apart |= {k: entries.get(k) for k in ids}
    return done, apart


def spread(data, places):
    """{id: traducción} de un archivo para las apariciones de places: la suya propia o la de su texto."""
    out = {}
    for p in places:
        found = data["places"][p.id] if p.id in data["places"] else data["done"].get(key(p.text))
        if found:
            out[p.id] = found
    used = {key(p.text) for p in places} | {p.id for p in places}
    out |= {k: v for k, v in data["done"].items() if k not in used}
    return out | {k: v for k, v in data["places"].items() if v and k not in out and k not in used}


def lines(book_id, src, dst, entries, places, alternatives):
    """El texto del .json, en trozos: armarlo de una vez con un libro entero pararía la ventana."""
    done, apart = arrange(entries, places)
    say = lambda value: json.dumps(value, ensure_ascii=False)  # noqa: E731
    yield (f'{{\n "version": {VERSION},\n "libro": {say(book_id)},\n "src": {say(src)},\n "dst": {say(dst)}')
    for name, section in (("done", done), ("apariciones", apart), ("alternativas", alternatives)):
        if name != "done" and not section:
            continue
        yield f',\n "{name}": {{'
        for n, (k, value) in enumerate(section.items()):
            yield f'{"," if n else ""}\n  {say(k)}: {say(value)}'
        yield "\n }"
    yield "\n}\n"


def as_place(row):
    return Place(*row[:6], doubt=bool(row[6]))


# La memoria de la serie: los .json de los demás tomos
def _read_file(file_path):
    """La traducción de otro tomo, para la memoria de la serie: si no se puede leer, no aporta nada."""
    try:
        return parse(file_path)
    except (OSError, NewerFile, *DAMAGED):
        return dict(EMPTY, done={}, places={})


def _memory_path():
    return sidefiles.SETTINGS.with_suffix(".memoria.json")  # junto a las preferencias: vale para cualquier carpeta


def memory_index():
    """{serie en minúsculas: [archivos de traducción de sus tomos]}."""
    try:
        store = json.loads(_memory_path().read_text(encoding="utf-8"))
        return store if isinstance(store, dict) else {}
    except (OSError, ValueError):
        return {}


def remember_series(pdf, series):
    """Apunta dónde está la traducción de este tomo con el nombre de su serie: los demás tomos reutilizan lo ya
    traducido aunque estén en otra carpeta. No copia nada: cada tomo sigue con su archivo."""
    series, file_path = series.strip().lower(), str(path(pdf).resolve())
    store = memory_index()
    paths = store.get(series) if isinstance(store.get(series), list) else []
    if not series or file_path in paths:
        return
    store[series] = paths + [file_path]
    try:
        _memory_path().parent.mkdir(parents=True, exist_ok=True)
        sidefiles.write_json(_memory_path(), store)
    except OSError:
        pass  # sin esto solo se reutiliza lo de la misma carpeta


def known_elsewhere(book, memory, ids, dst):
    """{id: traducción} de los párrafos de ids que otro tomo de la serie (memory, de series_memory) ya tradujo a ese idioma: no se
    pagan otra vez. Con varias traducciones no se sabe cuál toca, y uno que aquí se borró se quiso borrar."""
    found = {}
    for k in ids:
        known = memory.get(key(book.text[k]))
        if known and known["dst"] == dst and len(known.get("variants", ())) < 2 and k not in book.version:
            found[k] = {"text": known["text"], "hand": False, "src": known["src"], "dst": dst, "memory": True, "source": book.text[k]}
            if known.get("engine"):
                found[k]["engine"] = known["engine"]
    return found


def series_memory(pdf, series):
    """Lo ya traducido en los otros tomos de la serie: {clave del original: {"text", "hand", "src", "dst", "volume"
    y, si se guardó, "source"}}. Tomos apuntados por remember_series y los de la carpeta de este (uno movido
    pierde su ruta); cada uno, solo si su revisión dice que es de la serie. Entre dos tomos gana lo corregido a
    mano y luego el más reciente. "variants": las traducciones distintas de un texto que se repite en su tomo; entonces no
    se sabe cuál toca y solo se pueden sugerir."""
    series = series.strip().lower()
    if not series:
        return {}
    store, own = memory_index(), path(pdf).resolve()
    listed = [Path(p) for p in store.get(series, []) if isinstance(p, str)] if isinstance(store.get(series), list) else []
    alive = [p for p in listed if p.is_file()]
    if len(alive) != len(listed):  # tomos borrados o movidos: fuera del índice
        store[series] = [str(p) for p in alive]
        try:
            sidefiles.write_json(_memory_path(), store)
        except OSError:
            pass
    found, seen = [], {own}
    for file_path in alive + sorted(own.parent.glob("*.lnepub.traduccion.json")):
        file_path = file_path.resolve()
        if file_path in seen:
            continue
        seen.add(file_path)
        try:
            review = file_path.with_name(file_path.name.removesuffix(".traduccion.json") + ".json")
            state = json.loads(review.read_text(encoding="utf-8"))
            if str(state.get("series", "")).strip().lower() == series:
                found.append((file_path.stat().st_mtime, str(state.get("volume", "")).strip(), _read_file(file_path)))
        except (OSError, ValueError, AttributeError):
            continue
    memory = {}
    for _, volume, data in sorted(found, key=lambda f: f[0]):
        variants = collections.defaultdict(list)
        for k, entry in data["places"].items():
            if entry and k not in data["done"] and entry.get("source") and key(entry["source"]) not in data["done"]:
                if entry["text"] not in [v["text"] for v in variants[key(entry["source"])]]:
                    variants[key(entry["source"])].append(entry)
        several = {k: v[0] | {"variants": [e["text"] for e in v]} for k, v in variants.items()}
        for k, entry in (data["done"] | several).items():
            if k not in memory or entry["hand"] or not memory[k]["hand"]:
                memory[k] = entry | {"volume": volume}
    return memory


def unapplied(pdf, lines):
    """Cuántos párrafos del libro (lines: los de convert.section_text) tienen una traducción guardada que no está puesta, o un
    problema de la IA revisora sin decidir."""
    from lnc.motor import convert
    if not path(pdf).is_file():
        return 0
    done, n = read(pdf)["done"], 0
    said = {e["text"].strip(): e for e in done.values()}
    for line in lines:
        text = convert.split_prefix(line)[1].strip()
        entry = done.get(key(text))
        n += bool(entry and entry["text"].strip() != text)
        put = said.get(text)
        n += bool(put and (put.get("review") or {}).get("problem") and not put["review"].get("decision"))
    return n
