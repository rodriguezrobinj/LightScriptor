"""La revisión guardada junto al libro: leerla, trasladarla a un análisis nuevo, heredar la serie y repetir sus
cambios. Sin interfaz."""

import contextlib
import dataclasses
import glob
import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from lnc.motor import convert
from lnc.motor.grammar_rules import clean as clean_rules
from lnc.motor.series.cards import clean_cards
from lnc.motor.series.files import (fingerprint as _fingerprint, output_path, read_review as _read_review,  # noqa: F401
                                     review_path as _review_path, same_pdf as _same_pdf)
from lnc.motor.series.model import volume_number
from lnc.util import sidefiles
from lnc.util.sidefiles import images as _images

from .fields import INHERITED, SERIES_VOCAB, WORK_KEYS, clean_looks
from .migrate import anchors_match, build_anchors, migrate_by_anchors
from .paths import _stored_extra, _stored_image
from .profiles import _learn


def _swap_image(book, k, data):
    """Cambia la imagen del bloque k en una lista nueva: la de antes queda intacta para deshacer."""
    book.blocks = book.blocks[:k] + [dataclasses.replace(book.blocks[k], image=data)] + book.blocks[k + 1:]


def _grammar_path(pdf):
    return sidefiles.path(pdf, ".lnepub.gramatica.json")


def _migrate_review(state, book):
    """Revisión hecha con el análisis de antes de convert._credit_pages_as_images (la página del grupo como texto) o,
    en un EPUB, de leer entera cada tabla (era un bloque por celda), trasladada a los bloques de ahora: sus cambios se
    repiten sobre el libro de antes y cada índice se cuenta con la página ya en una ilustración o la tabla en un bloque.
    None si no es de ese análisis o si algún cambio tocaba la página del grupo o la tabla."""
    raw, candidates, spans_before = convert.uncredited(book)
    raw = [dataclasses.replace(b) for b in raw]  # copias: repetir los cambios no toca el libro
    regions = [raw[s:s + n] for s, n in spans_before]
    if not regions or state.get("blocks") != len(raw):
        return None
    work = dataclasses.replace(book, blocks=raw, candidates=candidates, credit_pages=[])

    def spans():  # dónde está ahora cada página del grupo: (inicio, bloques)
        found = []
        for region in regions:
            at = next((i for i, b in enumerate(work.blocks) if b is region[0]), None)
            if at is None or any(work.blocks[at + j] is not b for j, b in enumerate(region)):
                raise LookupError
            found.append((at, len(region)))
        return found

    def new(i, where):  # índice de antes -> de ahora; dentro de una página del grupo no hay
        if any(s < i < s + n for s, n in where):
            raise LookupError
        return i - sum(n - 1 for s, n in where if s + n <= i)

    edits = []
    try:
        for edit in state.get("edits", []):
            where = spans()
            if edit[0] == "image":
                edits.append(["image", new(int(edit[1]), where), edit[2]])
            elif edit[0] in ("head", "title"):
                edits.append([edit[0], new(int(edit[1]), where), *edit[2:5]])
            elif edit[0] == "move":
                start, end, dest = int(edit[1]), int(edit[2]), int(edit[3])
                if any(start < s + n and end > s for s, n in where):
                    raise LookupError
                edits.append(["move", new(start, where), new(end, where), new(dest, where)])
                convert.move_section(work, start, end, dest)
            else:
                start, end = int(edit[0]), int(edit[1])
                if any(start < s + n and end > s for s, n in where):
                    raise LookupError
                edits.append([new(start, where), new(end, where), *edit[2:4]])
                convert.edit_section(work, start, end, str(edit[2]), _images(), exact=len(edit) > 3)
        where = spans()
        rows = {}
        for item, row in state["rows"].items():
            k = int(item)
            if not any(s <= k < s + n for s, n in where):  # las filas de la página del grupo ya no existen
                rows[str(new(k, where))] = row
        at = state.get("editor_at")
        at = new(at, where) if isinstance(at, int) and not any(s <= at < s + n for s, n in where) else None
    except (LookupError, ValueError, TypeError, IndexError):
        return None
    return {**state, "blocks": len(book.blocks), "edits": edits, "rows": rows, "editor_at": at}


def _migrate_dropped(state, book):
    """Revisión hecha cuando los títulos de solo ilustraciones (Witch 1: «Insert», «Title Page») aún eran
    capítulos, trasladada: cada índice se cuenta sin ellos y sus filas se van. None si no es de ese análisis o si
    algún cambio de texto los tocaba."""
    marks = [i for i, _ in book.dropped_titles]  # dónde estaban, en el análisis de antes
    if not marks or state.get("blocks") != len(book.blocks) + len(marks):
        return None

    def new(i):
        if i in marks:
            raise LookupError
        return i - sum(1 for m in marks if m < i)

    try:
        edits = []
        for edit in state.get("edits", []):
            if edit[0] == "image":
                edits.append(["image", new(int(edit[1])), edit[2]])
            elif edit[0] in ("head", "title"):
                edits.append([edit[0], new(int(edit[1])), *edit[2:5]])
            elif edit[0] == "move" or int(edit[0]) <= max(marks):
                raise LookupError  # mover, o reescribir antes de ellos (cambia dónde quedan): ya no se puede contar
            else:
                edits.append([new(int(edit[0])), new(int(edit[1])), *edit[2:4]])
        rows = {str(new(int(item))): row for item, row in state["rows"].items() if int(item) not in marks}
        at = state.get("editor_at")
        at = new(at) if isinstance(at, int) and at not in marks else None
    except (LookupError, ValueError, TypeError, IndexError, KeyError):
        return None
    return {**state, "blocks": len(book.blocks), "edits": edits, "rows": rows, "editor_at": at}


def _review_for(pdf, book):
    """La revisión guardada de pdf para este análisis: la suya o, si cambió el análisis (página del grupo,
    títulos de solo ilustraciones o cambio general de bloques), trasladada. None si no hay o no encaja."""
    return _match_review(_read_review(pdf), book)


def _match_review(old, book):
    """Conserva la misma revisión si encaja y devuelve otra solo cuando hubo que trasladarla."""
    if not old or (book.origin and not old.get("faithful")):
        return None
    try:
        if old["blocks"] == len(book.blocks):
            return old if anchors_match(old, book) else migrate_by_anchors(old, book)
        # El recuento por sí solo puede coincidir por casualidad con el de un análisis histórico.
        if old.get("anchors"):
            return migrate_by_anchors(old, book)
        migrated = (_migrate_review(old, book) if book.credit_pages else None) or _migrate_dropped(old, book)
        return migrated or migrate_by_anchors(old, book)
    except (ValueError, TypeError, KeyError, IndexError, OverflowError):
        return None  # anclas dañadas o editadas a mano


def _fit_review(pdf, book):
    """Si la revisión de antes tocaba la página del grupo (Eminence 7 editó la suya) o las celdas de una tabla y no se
    puede trasladar, el libro vuelve a llevarlas como texto: así la revisión coincide entera y no se pierde nada."""
    if not book.credit_pages or _review_for(pdf, book):
        return
    old = _read_review(pdf)
    blocks, candidates, _ = convert.uncredited(book)
    if old and old.get("blocks") == len(blocks):
        book.blocks, book.candidates, book.credit_pages = blocks, candidates, []


def _set_aside(pdf):
    """Revisión guardada que ya no vale (otro análisis u otro PDF), apartada en .bak antes de que la ventana
    escriba la nueva encima. Devuelve la copia, o None si no había revisión."""
    review = _review_path(pdf)
    backup = sidefiles.backup(review)
    try:
        os.replace(review, backup)
    except FileNotFoundError:
        return None  # no había revisión
    except OSError:  # OneDrive o el antivirus la tienen abierta: al menos una copia antes de que se escriba encima
        try:
            shutil.copy2(review, backup)
        except OSError:
            return None
    return backup


def output_entry(pdf, out):
    """Cómo guarda la revisión el EPUB de salida: junto al libro (o debajo), relativo a su carpeta, para que al
    copiar o mover la carpeta apunte al EPUB de la copia y no al de la carpeta vieja; si no, la ruta entera."""
    with contextlib.suppress(ValueError, TypeError):  # TypeError: sin libro (pdf None)
        return Path(out).resolve().relative_to(Path(pdf).resolve().parent).as_posix()
    return str(out)


def unused_entries(removed):
    """Lo quitado con «Archivos sin uso» que guarda la revisión: archivos (texto) y reglas ({path, css_selector});
    lo demás (editado a mano, de otra versión) se descarta."""
    return [entry for entry in removed if isinstance(entry, str) or (
        isinstance(entry, dict) and all(isinstance(entry.get(key), str) for key in ("path", "css_selector")))
    ] if isinstance(removed, list) else []


def _valid_snippets(raw):
    """Valida una lista de fragmentos [{"name": str, "lines": [str]}]; None si el valor no es una lista."""
    if not isinstance(raw, list):
        return None
    return [
        {"name": item["name"].strip(),
         "lines": [line for line in item["lines"] if isinstance(line, str) and line.strip()]}
        for item in raw
        if isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"].strip()
        and isinstance(item.get("lines"), list)
        and any(isinstance(line, str) and line.strip() for line in item["lines"])
    ]


def _inherited(pdf, series, volume=""):
    """Datos de la serie (INHERITED) de otros tomos de la misma serie en la misma carpeta: cada uno, del más reciente
    que lo tiene (Making Magic: la revisión del EPUB original, sin glosario y más reciente que la del traducido, dejaba
    el tomo 2 sin glosario). Para snippets gana la revisión válida más reciente aunque esté vacía (borrado explícito),
    validando antes de elegir. Sin ninguno ahí, lo guardado al revisar otro tomo (_remember_series). {} si no hay.
    volume: el número de este tomo. De uno posterior no se toman el glosario de traducción ni los personajes: contarían
    como suyos, llegarían a la IA y destriparían la historia. De un tomo que no es un EPUB no se toma epub_style: nadie
    lo eligió ahí, y pisaba lo de «Libros nuevos»."""
    mine = volume_number(volume)

    def told(state):
        """state sin lo que aún no se sabe en este tomo ni lo que no decidió el suyo."""
        number = volume_number(state.get("volume"))
        hidden = () if mine is None or number is None or number <= mine else ("tr_glossary", "tr_notes", "tr_cards")
        hidden += () if state.get("faithful") else ("epub_style",)
        return {name: value for name, value in state.items() if name not in hidden}

    found = []
    for path in Path(pdf).parent.glob("*.lnepub.json") if series else ():
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            if path != _review_path(pdf) and str(state.get("series", "")).strip().lower() == series.strip().lower():
                found.append((path.stat().st_mtime, path.name, told(state)))
        except (OSError, ValueError, AttributeError):
            continue
    if not found:  # tomo en otra carpeta
        state = told(_series_store().get(series.strip().lower(), {})) if series else {}
        out = {name: state[name] for name in INHERITED if name in state}
        if "snippets" in out:
            raw = out["snippets"]
            valid = _valid_snippets(raw)
            if valid is not None and (valid or raw == []):
                out["snippets"] = valid
            else:
                out.pop("snippets", None)
        return out
    found.sort(key=lambda f: f[:2], reverse=True)
    out = {}
    for name in INHERITED:
        if name == "snippets":
            for _, _, state in found:
                if "snippets" not in state:
                    continue
                raw = state["snippets"]
                valid = _valid_snippets(raw)
                # Gana el más reciente si tiene entradas válidas o si el usuario lo vació explícitamente ([])
                if valid is not None and (valid or raw == []):
                    out["snippets"] = valid
                    break
            continue
        have = [state[name] for _, _, state in found if name in state]
        if have:
            out[name] = next((v for v in have if v not in ("", [], {})), have[0])
    return out


def _series_path():
    return sidefiles.SETTINGS.with_suffix(".series.json")  # junto a las preferencias: vale para cualquier carpeta


def _series_store():
    try:
        store = json.loads(_series_path().read_text(encoding="utf-8"))
        return store if isinstance(store, dict) else {}
    except (OSError, ValueError):
        return {}


def _remember_series(state):
    """Guarda lo que comparten los tomos (INHERITED) con el nombre de la serie, para heredarlo aunque
    el siguiente tomo esté en otra carpeta."""
    series = str(state.get("series", "")).strip().lower()
    if not series:
        return
    store = _series_store()
    store[series] = {name: state[name] for name in (*INHERITED, "volume", "faithful") if name in state}  # ver _inherited
    try:
        _series_path().parent.mkdir(parents=True, exist_ok=True)
        sidefiles.write_json(_series_path(), store)
    except OSError:
        pass  # sin esto solo se hereda en la misma carpeta, como antes


def _own_files(state):
    """Los archivos del EPUB editados a mano que trae una revisión ({ruta: texto}), o None si no los trae."""
    own = state.get("css_overrides")
    return {str(k): str(v) for k, v in own.items() if isinstance(v, str)} if isinstance(own, dict) else None


def _extra_files(state):
    """Los archivos añadidos manualmente en el explorador ({ruta: entrada}), validados, o None si no vienen."""
    raw = state.get("extra_files")
    return convert.clean_extra_files(raw, allowed_file=_stored_extra) if isinstance(raw, dict) else None


def _replay(book, state, samples=None):
    """Vuelve a aplicar al libro recién analizado los cambios de bloques de una revisión, en su orden
    (cada uno cuenta los bloques tal como los dejó el anterior): textos editados [inicio, fin, texto],
    secciones movidas ["move", inicio, fin, destino], ilustraciones cambiadas ["image", bloque, archivo] y
    cabeceras de capítulo editadas ["head", bloque, archivo, antes, después] y títulos con formato ["title",
    bloque, línea sin «# »]. Devuelve los aplicados. samples: lista a la que añadir lo que cada texto editado enseña
    del motor de párrafos (convert.edit_samples), para el perfil del grupo."""
    # Las clases de los párrafos editados necesitan las definiciones de esa misma revisión.
    book.named_styles = convert.clean_named_styles(state.get("named_styles"))
    own = _own_files(state)
    if own is not None:  # aquí y no solo en la ventana: «Convertir carpeta…» escribía el EPUB sin ellos
        book.css_overrides = own
    extra = _extra_files(state)
    if extra is not None:
        book.extra_files = extra
    done = []
    edits = state.get("edits")
    for edit in edits if isinstance(edits, list) else []:  # el .json dañado no impide abrir el libro
        try:
            if edit[0] == "image":
                k, path = int(edit[1]), str(edit[2])
                if not (0 <= k < len(book.blocks) and book.blocks[k].kind in ("image", "heading")):  # o un título dibujado
                    break
                try:
                    if _stored_image(path):  # otra ruta (de red, de una revisión ajena) no se abre
                        _swap_image(book, k, convert.load_picture(path))
                except ValueError:
                    pass  # la imagen ya no está: se queda la del PDF, y el cambio se recuerda por si vuelve
                done.append(["image", k, path])
                continue
            if edit[0] == "title":
                k, text = int(edit[1]), str(edit[2])
                if not (0 <= k < len(book.blocks) and book.blocks[k].kind == "heading"):
                    break
                convert.set_title_html(book, k, text)
                done.append(["title", k, text])
                continue
            if edit[0] == "head":
                k, shell = int(edit[1]), [str(part) for part in edit[2:5]]
                if not 0 <= k < len(book.blocks) or len(shell) != 3:
                    break
                convert.set_shell(book, k, shell)
                done.append(["head", k, *shell])
                continue
            if edit[0] == "move":
                start, end, dest = int(edit[1]), int(edit[2]), int(edit[3])
                if not (0 <= start < end <= len(book.blocks) and 0 <= dest <= len(book.blocks)) or start <= dest < end:
                    break
                convert.move_section(book, start, end, dest)
                done.append(["move", start, end, dest])
                continue
            start, end, text = int(edit[0]), int(edit[1]), str(edit[2])
            if not 0 <= start <= end <= len(book.blocks):  # 0: página propia o arreglo al principio del libro
                break
        except (TypeError, ValueError, IndexError):
            break  # el .json se puede editar a mano
        exact = len(edit) > 3  # de ahora: «<center>» escrito; una vieja reconoce el centrado sin él
        old, size = book.blocks[start:end], len(book.blocks)
        convert.edit_section(book, start, end, text, _images(), exact=exact)
        if samples is not None:
            samples += convert.edit_samples(old, book.blocks[start:end + len(book.blocks) - size])
        done.append([start, end, text, *edit[3:4]])
    return done


SERIES_DATA = ("template", "replacements", "words", "glossary", "tr_glossary", "snippets", "tr_notes", "tr_cards", "grammar_rules")


def series_data(state, base):
    """Lo de la serie que trae una revisión (o lo heredado), validado; lo que falta o está mal escrito a mano se
    queda como en base."""
    out = dict(base)
    if "template" in state:
        out["template"] = convert.clean_template(state["template"])
    try:
        out["replacements"] = [[str(a), str(b)] for a, b in state["replacements"]]
    except (KeyError, TypeError, ValueError):
        pass  # sin reemplazos guardados, o mal escritos a mano
    if isinstance(state.get("words"), list):
        out["words"] = [str(w) for w in state["words"]]
    if isinstance(state.get("glossary"), list):
        out["glossary"] = [str(w) for w in state["glossary"]]
    if isinstance(state.get("tr_glossary"), list):
        out["tr_glossary"] = [[str(a), str(b)] for a, b in (p for p in state["tr_glossary"]
                                                             if isinstance(p, list) and len(p) == 2)]
    snippets = _valid_snippets(state.get("snippets"))
    if snippets is not None:
        out["snippets"] = snippets
    if isinstance(state.get("grammar_rules"), list):
        out["grammar_rules"] = clean_rules(state["grammar_rules"])
    if isinstance(state.get("tr_notes"), str):
        out["tr_notes"] = state["tr_notes"]
    if isinstance(state.get("tr_cards"), dict):
        out["tr_cards"] = clean_cards(state["tr_cards"])
    return out


def issue_key(issue):
    """Cómo se recuerda un aviso ignorado: por su tipo y su texto (o su página); el bloque cambia al editar."""
    return [issue.kind, issue.text or issue.page]


def book_data(state):
    """Lo del tomo que se toma de su revisión, validado (el .json se edita a mano)."""
    at, work = state.get("editor_at"), state.get("work") if isinstance(state.get("work"), dict) else {}
    history, recipes = state.get("editor_history"), state.get("art_recipes")
    return {
        "description": state.get("description", ""), "problems": state.get("problems"),
        "ignored": state["ignored"] if isinstance(state.get("ignored"), list) else [],
        "alts": {str(k): str(v) for k, v in state["alts"].items()} if isinstance(state.get("alts"), dict) else {},
        "art_recipes": {str(k): {"source": r["source"], "recipe": r["recipe"]} for k, r in recipes.items()
                        if isinstance(r, dict) and isinstance(r.get("source"), str) and _stored_image(r["source"])
                        and isinstance(r.get("recipe"), list)} if isinstance(recipes, dict) else {},
        "css_overrides": _own_files(state), "extra_files": _extra_files(state),
        "epub_looks": clean_looks(state.get("epub_looks")),
        "comments": [c for c in state.get("comments", []) if isinstance(c, dict)
                     and isinstance(c.get("note"), str) and isinstance(c.get("text"), str)],
        "marks": [{"k": m["k"] if isinstance(m.get("k"), int) else -1, "text": m["text"],
                   "page": m["page"] if isinstance(m.get("page"), int) else 0, "note": str(m.get("note") or "")}
                  for m in state.get("marks", []) if isinstance(m, dict) and isinstance(m.get("text"), str)],
        "editor_history": dict(history) if isinstance(history, dict) else {},  # history_entry valida cada una
        "editor_at": at if isinstance(at, int) and not isinstance(at, bool) else None,
        "work": {str(day): {key: w[key] for key in WORK_KEYS if isinstance(w.get(key), (int, float))}
                 for day, w in work.items() if isinstance(w, dict)},
    }


@dataclass
class Restored:
    """Qué revisión vale para el libro recién analizado. state: la suya (trasladada si moved); stale: la de otro
    análisis u otro PDF, apartada en backup, de la que solo valen los datos; inherited: datos de otro tomo de la
    serie (con state, solo su vocabulario)."""
    state: dict | None = None
    moved: bool = False
    stale: dict | None = None
    backup: Path | None = None
    inherited: dict = field(default_factory=dict)


def inherited_for(pdf, book):
    """Lo que un libro sin revisión toma de su serie, en la ventana y en el lote."""
    inherited = _inherited(pdf, book.series, book.volume)
    if book.origin:  # el EPUB trae sus datos y su aspecto: de la serie, solo su vocabulario y si se rehace
        return {k: v for k, v in inherited.items() if k in SERIES_VOCAB + ("replacements", "epub_style")}
    if book.author:
        inherited.pop("author", None)  # el del PDF manda
    if book.language:
        inherited.pop("lang", None)  # y el idioma en que está: el tomo de al lado puede estar ya traducido
    return inherited


def restore(pdf, book):
    """La revisión guardada de pdf para este análisis. Una trasladada se reescribe (la original, a .bak); una que ya
    no encaja se aparta a .bak antes de que se escriba la nueva encima."""
    saved = _read_review(pdf)
    state = _match_review(saved, book)
    if state:
        moved = state is not saved
        if moved:  # revisión del análisis de antes, trasladada: la original queda en .bak y se guarda la de ahora
            try:
                shutil.copy2(_review_path(pdf), sidefiles.backup(_review_path(pdf)))
                sidefiles.write_json(_review_path(pdf), state)
            except OSError:
                pass  # se vuelve a trasladar la próxima vez
        shared = _inherited(pdf, book.series, state.get("volume") or book.volume)
        vocab = {k: v for k, v in shared.items() if k in SERIES_VOCAB and v}
        return Restored(state=state, moved=moved, inherited=vocab)
    backup = _set_aside(pdf)
    if saved:
        return Restored(stale=saved, backup=backup)
    return Restored(backup=backup, inherited=inherited_for(pdf, book))


def replay_saved(pdf, book, state, moved):
    """Repite en el libro los cambios de su revisión. Lo que enseñan sus textos va al perfil del grupo; si un cambio
    ya no encaja, la lista se corta y la revisión entera queda en .bak (una vez)."""
    samples = []
    edits = _replay(book, state, samples)
    if not book.origin:  # también sin muestras: si las correcciones se deshicieron, dejan de contar
        _learn(pdf, samples)
    saved = state.get("edits") or []
    if not moved and (not isinstance(saved, list) or len(edits) < len(saved)):
        review = _review_path(pdf)
        with contextlib.suppress(OSError):
            data = review.read_bytes()
            if not any(old.read_bytes() == data for old in review.parent.glob(glob.escape(review.name) + "*.bak")):
                shutil.copy2(review, sidefiles.backup(review))
    return edits


# Lo que la revisión guarda además de los campos, en su orden, con lo que vale si no hay nada
DATA_KEYS = (("edits", []), ("description", ""), ("cover", None), ("replacements", []), ("rows", {}),
             ("problems", None), ("words", []), ("glossary", []), ("tr_glossary", []), ("snippets", []), ("grammar_rules", []),
             ("ignored", []), ("comments", []), ("marks", []), ("alts", {}), ("art_recipes", {}), ("tr_notes", ""), ("tr_cards", {}), ("editor_at", None),
             ("work", {}), ("editor_history", {}), ("css_overrides", {}), ("extra_files", {}), ("epub_looks", {}), ("named_styles", []),
             ("score", None), ("template", {}))


def build_state(fields, data, book, analyzed, pristine, cache):
    """La revisión del libro abierto: los campos y lo demás (data), en el orden de siempre. analyzed: bloques que
    dio el análisis antes de repetir los cambios; pristine: los bloques de ese análisis, para las anclas."""
    state = dict(fields)
    state["blocks"] = analyzed
    state["texts"] = sum(b.kind in ("p", "heading") and any(c.isalpha() for c in b.html) for b in book.blocks)
    for key, empty in DATA_KEYS:
        state[key] = data.get(key, empty)
    state["faithful"] = bool(getattr(book, "origin", ""))  # revisión del EPUB leído por su HTML
    state["threshold"] = getattr(book, "threshold", convert.PARAGRAPH_SCORE)  # al reabrir, los mismos párrafos
    state["anchors"] = build_anchors(book, pristine, state["rows"], state["edits"], state["editor_at"], cache=cache)
    return state
