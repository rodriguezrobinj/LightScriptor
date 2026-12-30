"""Hechos fechados de la serie. Solo pasan al traductor los autorizados de tomos anteriores."""
from .files import path_key
from .model import volume_number

KINDS = ("Suceso", "Personaje", "Relación", "Lugar", "Organización", "Habilidad", "Objeto", "Decisión editorial")


def clean(entries):
    result = []
    for raw in entries if isinstance(entries, list) else ():
        if not isinstance(raw, dict) or raw.get("kind") not in KINDS:
            continue
        row = {k: " ".join(raw[k].split())[:limit] if isinstance(raw.get(k), str) else ""
               for k, limit in (("subject", 100), ("chapter", 160), ("fact", 500))}
        if row["subject"] and row["fact"]:
            result.append(dict(row, kind=raw["kind"], share=raw.get("share") is True))
    return result


def earlier(record, path, volume):
    number = volume_number(volume)
    if record is None or number is None:
        return []
    rows = []
    for ref in sorted(record.volumes, key=lambda v: v.number or 0):
        if ref.number is None or ref.number >= number or path_key(ref.path) == path_key(path):
            continue
        data = record.digests.get(path_key(ref.path), {})
        if volume_number(data.get("volume", "")) == ref.number:
            rows.extend((ref.volume, item) for item in clean(data.get("timeline")))
    return rows


def context(rows, text):
    """Los datos más recientes de cada tema, solo si aparece en el fragmento."""
    selected = {}
    lower = text.casefold()
    for volume, row in reversed(rows):
        subject = row["subject"].casefold()
        if row["share"] and subject in lower:
            key = row["kind"], subject
            selected.setdefault(key, f"{row['subject']}: {row['kind']} (tomo {volume}) · {row['fact']}")
            if len(selected) == 12:
                break
    return tuple(selected.values())
