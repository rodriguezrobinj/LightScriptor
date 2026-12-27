"""La ficha de cada término y personaje: lo que no cabe en «original → traducción» (tr_glossary) ni en «Nombre: nota»
(tr_notes), y si lo decidió una persona o lo propuso la IA. Va aparte, por su nombre: quien no la conoce sigue leyendo el
glosario y las notas de siempre."""
import json
from pathlib import Path

from lnc.util import sidefiles

FORMAT = "lightscriptor-canon-1"  # del archivo de «Exportar canon…»
PROPOSED, LOCKED = "propuesta", "bloqueada"  # sin estado: lo aceptó una persona
FIELDS = {"terms": ("kind", "aliases"), "people": ("gender", "manner", "aliases", "relations")}
LONG = 300  # letras de un dato: va en las peticiones a la IA


def clean_cards(raw):
    """Las fichas {"terms": {original: ficha}, "people": {nombre: ficha}} de una revisión o de un archivo, validadas. {} si no
    hay nada."""
    out = {}
    for part, fields in FIELDS.items():
        found = raw.get(part) if isinstance(raw, dict) else None
        for name, card in found.items() if isinstance(found, dict) else ():
            if not isinstance(card, dict) or not str(name).strip():
                continue
            good = {f: " ".join(card[f].split())[:LONG] for f in fields if isinstance(card.get(f), str) and card[f].strip()}
            if card.get("state") in (PROPOSED, LOCKED):
                good["state"] = card["state"]
            if good:
                out.setdefault(part, {})[str(name).strip()] = good
    return out


def merge_cards(first, second):
    """Las fichas de los dos; en lo que digan distinto de uno mismo, gana first, y también en si está decidido."""
    first, second = clean_cards(first), clean_cards(second)

    def both(part):
        mine, theirs = first.get(part, {}), second.get(part, {})
        return theirs | {name: {k: v for k, v in theirs.get(name, {}).items() if k != "state"} | card for name, card in mine.items()}

    return {part: both(part) for part in FIELDS if part in first or part in second}


def with_state(cards, part, state):
    """Los nombres (en minúsculas) de part que están en ese estado."""
    return {name.casefold() for name, card in (cards or {}).get(part, {}).items() if card.get("state") == state}


def aliases(card):
    """Los otros nombres de una ficha, separados por comas."""
    return [a.strip() for a in card.get("aliases", "").split(",") if a.strip()]


def export_canon(path, pairs, notes, cards):
    """Escribe el glosario, las notas de personajes y sus fichas en un archivo, para otro equipo u otra persona."""
    sidefiles.write_json(Path(path), {"format": FORMAT, "terms": pairs, "notes": notes, "cards": clean_cards(cards)})


def import_canon(path):
    """(pairs, notes, fichas) de un archivo de export_canon. OSError si no se lee; ValueError si no lo es."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except ValueError:  # también UnicodeDecodeError
        data = None
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError("El archivo no es un canon exportado por LightScriptor.")
    terms = data["terms"] if isinstance(data.get("terms"), list) else []
    pairs = [[str(p[0]).strip(), str(p[1]).strip()] for p in terms if isinstance(p, list) and len(p) == 2]
    return [p for p in pairs if all(p)], data["notes"] if isinstance(data.get("notes"), str) else "", clean_cards(data.get("cards"))
