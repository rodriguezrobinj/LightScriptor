"""Cambios en las revisiones de varios tomos a la vez: diseño, estilos con nombre, vocabulario y nombres. Cada revisión se
copia antes en un .bak y se escribe entera o nada; su EPUB queda desfasado, listo para «Regenerar desfasados»."""

import json
import logging
import re
import zipfile
import zlib
from contextlib import nullcontext
from pathlib import Path
from typing import NamedTuple

from lnc.motor import convert
from lnc.motor.grammar_rules import clean as clean_rules
from lnc.util import sidefiles

from .canon import NOTE
from .cards import merge_cards
from .catalog import digest
from .files import in_cloud, outdate_epub, read_review, review_path
from .model import DESIGN, ISSUES, KINDS, VOCAB

LOG = logging.getLogger("series")


class SyncResult(NamedTuple):
    changed: list  # tomos cambiados
    failed: list   # los que no se pudieron leer o escribir: siguen como estaban


def _load(pdf):
    state = json.loads(review_path(pdf).read_text(encoding="utf-8"))
    if not isinstance(state, dict):
        raise ValueError("la revisión no es un objeto")
    return state


def _rewrite(targets, change, lock):
    """Aplica change(revisión, ruta del tomo) -> revisión nueva a cada tomo. Los que no cambian no se tocan."""
    changed, failed = [], []
    for pdf in map(Path, targets):
        path = review_path(pdf)
        try:
            with lock(pdf) if lock else nullcontext():
                state = _load(pdf)
                if not in_cloud(pdf) and read_review(pdf) is None:
                    raise ValueError("la revisión es de otro archivo: al abrir el tomo se aparta")
                new = change(state, pdf)
                if new == state:
                    continue
                sidefiles.backup(path).write_bytes(path.read_bytes())
                sidefiles.write_json(path, new)
                outdate_epub(pdf)
        except (OSError, ValueError, TypeError, AttributeError):
            LOG.warning("No se pudo cambiar la revisión de «%s»", pdf.name, exc_info=True)
            failed.append(pdf)
            continue
        changed.append(pdf)
    return SyncResult(changed, failed)


def _used_styles(state, source):
    """Los id de los estilos con nombre que usa el texto de un tomo: los de sus correcciones y, si es un EPUB, los que ya
    traían sus páginas. Lanza ValueError si el EPUB no se puede leer."""
    texts = [json.dumps(state.get("edits") or [])]
    if source.suffix.lower() == ".epub":
        try:
            with zipfile.ZipFile(source) as z:
                texts += [convert.decode_xml(z.read(name)) for name in z.namelist()
                          if name.lower().endswith((".xhtml", ".html", ".htm"))]
        except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as e:
            raise ValueError("no se puede leer el EPUB") from e
    return {key for text in texts for key in re.findall(r"\best-[a-z0-9-]+", text)}


def merge_styles(source, target, used=()):
    """Los estilos con nombre de target con los de source, por id: gana source. used None: fusión, los que solo tiene
    target se quedan; si no, solo los de used (los que su texto usa: sin ellos perdería el formato)."""
    source, target = convert.clean_named_styles(source), convert.clean_named_styles(target)
    new = {s["id"]: s for s in source}
    kept = [new.pop(s["id"], s) for s in target if s["id"] in new or used is None or s["id"] in used]
    return kept + list(new.values())


def _merge_vocab(source, target):
    """El vocabulario de target con lo que le falta del de source; lo que target ya decía no se pierde. En el glosario de
    traducción gana source: es justo lo que se quiere igualar."""
    out, mine, theirs = {}, digest(target)["vocab"], digest(source)["vocab"]
    for key in ("words", "glossary"):
        out[key] = list(dict.fromkeys(mine[key] + theirs[key]))
    out["tr_glossary"] = [list(p) for p in {**dict(mine["tr_glossary"]), **dict(theirs["tr_glossary"])}.items()]

    def about(line):
        found = NOTE.fullmatch(line)
        return found[1].casefold() if found else line.strip().casefold()

    lines = [line for line in mine["tr_notes"].splitlines() if line.strip()]
    have = set(map(about, lines))
    out["tr_notes"] = "\n".join(lines + [line for line in theirs["tr_notes"].splitlines()
                                         if line.strip() and about(line) not in have])
    # como el glosario y las notas: en los términos gana source; en los personajes, lo que target ya decía
    ours, other = mine.get("tr_cards"), theirs.get("tr_cards")
    out["tr_cards"] = {part: cards for part, first, second in (("terms", other, ours), ("people", ours, other))
                       if (cards := merge_cards(first, second).get(part))}
    snippets = {s["name"]: s for state in (source, target) for s in state.get("snippets") or ()
                if isinstance(s, dict) and isinstance(s.get("name"), str)}
    out["snippets"] = list(snippets.values())
    rules = [r for state in (target, source) for r in clean_rules(state.get("grammar_rules"))]
    out["grammar_rules"] = [r for n, r in enumerate(rules) if r not in rules[:n]]
    # sin claves nuevas vacías: una revisión que ya estaba igual no se reescribe
    return {k: out[k] for k in VOCAB if out[k] or k in target}


def sync_design(source_path, target_paths, include_named_styles=True, include_vocab=False, replace_styles=False, *, lock=None):
    """Copia el diseño (DESIGN) de la revisión de source_path a las de target_paths y, si se pide, sus estilos con nombre
    (fusión, o replace_styles) y su vocabulario. Un tomo sin revisión se salta: al abrirlo ya hereda de la serie.
    Devuelve SyncResult. Lanza OSError o ValueError si no se puede leer el tomo de origen."""
    source = _load(source_path)
    # una clave que falta en la fuente es su valor por defecto: también se quita en el destino
    design = {k: source[k] for k in DESIGN if k in source and k != "named_styles"}
    missing = set(DESIGN) - set(design) - {"named_styles"}

    def change(state, pdf):
        new = {k: v for k, v in {**state, **design}.items() if k not in missing}
        if include_named_styles and "named_styles" in source:
            styles = merge_styles(source["named_styles"], state.get("named_styles"),
                                  _used_styles(state, pdf) if replace_styles else None)
            if styles or "named_styles" in state:
                new["named_styles"] = styles
        if include_vocab:
            new.update(_merge_vocab(source, state))
        return new

    return _rewrite([p for p in target_paths if review_path(p).is_file()], change, lock)


def replace_term(state, wrong, right):
    """La revisión (o sus campos sueltos) con «wrong» escrito «right»: una regla en los reemplazos, que lo cambia en el
    EPUB, y el término bueno en los glosarios."""
    rules = [list(rule) for rule in state.get("replacements") or ()]
    rules = [[find, right if new == wrong else new] for find, new in rules if (find, new) != (right, wrong)]
    if not any(find == wrong for find, _ in rules):
        rules.append([wrong, right])
    else:
        rules = [[find, right if find == wrong else new] for find, new in rules]
    glossary = [right if term == wrong else term for term in state.get("glossary") or ()]
    out = {"replacements": rules, "glossary": list(dict.fromkeys([*glossary, right]))}
    if state.get("tr_glossary"):
        out["tr_glossary"] = [[a, right if b == wrong else b] for a, b in state["tr_glossary"]]
    if wrong in (state.get("words") or ()):
        out["words"] = list(dict.fromkeys(right if w == wrong else w for w in state["words"]))
    return {**state, **out}


def apply_canon_replacement(target_paths, wrong, right, *, lock=None):
    """replace_term en las revisiones de los tomos elegidos. Devuelve SyncResult."""
    if not wrong or not right or wrong == right:
        return SyncResult([], [])
    return _rewrite(target_paths, lambda state, _: replace_term(state, wrong, right), lock)


def _cell(text):
    return " ".join(str(text).split()).replace("|", "\\|")


def build_series_report(record, issues):
    """El informe de la serie en Markdown: los tomos, los avisos por tipo y el canon."""
    lines = [f"# {record.name}", "", "## Tomos", "", "| Volumen | Título | Revisados | Nota | Estado |",
             "|---|---|---|---|---|"]
    for v in record.volumes:
        cells = (v.volume or "—", v.title or Path(v.path).stem, f"{v.done}/{v.total}", "—" if v.score is None else v.score,
                 v.epub_status)
        lines.append("| " + " | ".join(map(_cell, cells)) + " |")
    lines += ["", f"## Avisos ({len(issues)})", ""]
    if not issues:
        lines += ["Todo cuadra entre los tomos.", ""]
    for kind, title in ISSUES.items():
        found = [i for i in issues if i.kind == kind]
        if found:
            lines += [f"### {title}", ""]
            lines += [f"- **{i.volume_label}** ({i.severity}): {i.summary}. {i.detail} {i.suggested_fix}".rstrip()
                      for i in found]
            lines.append("")
    if record.canon.entries:
        lines += ["## Nombres y términos", "", "| Término | Tipo | Desde | Otras formas | Notas |", "|---|---|---|---|---|"]
        for e in record.canon.entries:
            name = e.canonical if e.term == e.canonical else f"{e.canonical} ({e.term})"
            others = "; ".join(f"{form} ({', '.join(places)})" for form, places in e.variants.items())
            lines.append("| " + " | ".join(map(_cell, (name, KINDS[e.kind], e.first_volume, others, e.notes))) + " |")
        lines.append("")
    return "\n".join(lines)
