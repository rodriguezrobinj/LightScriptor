"""Qué ve la IA además de los párrafos que traduce. Cada perfil es un trato entre lo que cuesta y lo que entiende."""
import collections
import dataclasses
import re

from .segments import CJK, LETTER

VERSION = 2  # de las instrucciones del resumen: al cambiarlas, los guardados ya no valen


@dataclasses.dataclass(frozen=True)
class Profile:
    """near y after: párrafos de antes y de después que ve; chapter: el capítulo entero; summary: un resumen suyo; relevant:
    solo los términos y personajes que salen en el lote; windows: un capítulo enorme se puede traducir por tramos a la vez;
    repeats: un diálogo corto repetido se traduce una vez para todos; review: la IA revisa cada lote al acabarlo; thinks: se
    deja razonar al modelo que lo hace por su cuenta, que entiende mejor y cobra lo que razona."""
    title: str
    about: str
    near: int = 5
    after: int = 0
    chapter: bool = False
    summary: bool = False
    relevant: bool = False
    windows: bool = False
    repeats: bool = True
    review: bool = False
    thinks: bool = False


PROFILES = {
    "completo": Profile("Completo", "El capítulo original entero si cabe. Si es demasiado largo, "
                                    "se usa un resumen o un extracto local.", chapter=True, thinks=True),
    "literario": Profile("Literario", "Resumen del capítulo, más párrafos alrededor, todo el glosario y una revisión de la IA "
                                      "al acabar cada lote. Es el que más peticiones hace.", near=12, after=8, summary=True,
                         repeats=False, review=True, thinks=True),
    "equilibrado": Profile("Equilibrado", "Resumen del capítulo, los personajes y términos que salen y los párrafos vecinos. "
                                          "Mucho menos texto de entrada que Completo.", after=3, summary=True, relevant=True,
                           windows=True, repeats=False),
    "economico": Profile("Económico", "Solo los párrafos vecinos y los términos que salen. Reduce el texto de entrada y "
                                      "omite el resumen.", near=3, after=2, relevant=True, windows=True),
}


def profile_name(prefs):
    """El perfil elegido; sin elegir, el que hace lo mismo que la casilla «La IA ve el capítulo entero» de antes."""
    name = prefs.get("profile")
    return name if name in PROFILES else "completo" if prefs.get("chapter", True) else "economico"


def short_line(text):
    """¿Una frase tan corta que su traducción depende de quién la dice? «—¿Eh?», «Sí.», «Ya voy.»"""
    return len(text) + 2 * len(CJK.findall(text)) < 60


def relevant_terms(glossary, text):
    """Los términos del glosario que salen en text."""
    low = text.casefold()
    return [(a, b) for a, b in glossary if a and a.casefold() in low]


NOTE_LINE = re.compile(r"\s*([^:]{1,40}?)\s*:\s*\S")


def relevant_notes(notes, text, glossary=()):
    """De las notas («Nombre: cómo habla», una por línea), las de quien sale en text y las indicaciones generales. De un
    nombre que no se puede buscar (el original está en japonés y el glosario no lo trae) se queda la nota."""
    kept, foreign = [], len(CJK.findall(text)) > len(text) / 3
    forms = collections.defaultdict(set)
    for a, b in glossary:  # y los otros nombres de cada personaje: [(otro nombre, personaje)]
        forms[b.casefold()].add(a.casefold())
    low = text.casefold()
    for line in str(notes or "").splitlines():
        found = NOTE_LINE.match(line)
        name = found[1].casefold() if found and len(found[1].split()) <= 4 else ""
        if not name:
            kept.append(line)
            continue
        spelled = forms.get(name, set())
        there = any(word in low for word in {name, *spelled, *(w for w in name.split() if len(w) > 2)})
        if there or (foreign and not any(CJK.search(word) for word in spelled)):
            kept.append(line)
    return "\n".join(line for line in kept if line.strip())


def lot_context(profile, glossary, style, lines, start, end, summary=""):
    """(glosario, style) para traducir lines[start:end], los párrafos del capítulo en orden."""
    after = lines[end:end + profile.after]
    style = style | {"near": profile.near, "after": after, "chapter": "", "summary": summary if profile.summary or profile.chapter else ""}
    if profile.chapter and not summary:
        style["chapter"] = "\n".join(lines)
    if profile.relevant:
        seen = "\n".join([*lines[max(0, start - profile.near):end], *after])
        full, glossary = glossary, relevant_terms(glossary, seen)
        style["notes"] = relevant_notes(style.get("notes"), seen, [*full, *(style.get("called") or ())])
        style["names"] = [name for name in style.get("names") or () if name.casefold() in seen.casefold() or CJK.search(seen)]
    return glossary, style


SENTENCE = re.compile(r"[^.!?…。！？]+[.!?…。！？]+[\"'”’»」』)]*")


def digest(lines, names=()):
    """Resumen hecho aquí, sin pedirlo a nadie: quién sale más, cómo empieza y cómo acaba el capítulo. Peor que el de la
    IA, pero no cuesta ni manda nada fuera."""
    text = "\n".join(lines)
    low = collections.Counter({name: text.count(name) for name in names if name and name in text})
    if not low:
        words = re.findall(r"(?<=[a-zà-ÿ,;] )[A-ZÀ-Þ][^\W\d_]{2,}", text)
        low = collections.Counter(words)
    people = ", ".join(f"{name} ({n})" for name, n in low.most_common(8) if n > 1)
    prose = [line for line in lines if LETTER.search(line)]
    first = " ".join(s.strip() for s in SENTENCE.findall(" ".join(prose[:3])[:1500])[:3])
    last = " ".join(s.strip() for s in SENTENCE.findall(" ".join(prose[-3:])[-1500:])[-2:])
    result = " ".join(part for part in (people and f"People and names most mentioned: {people}.", first and f"It opens: {first}",
                                        last and f"It ends: {last}") if part)
    return result[:1200] or text[:600] + text[max(600, len(text) - 600):]


def chapter_parts(lines, limit):
    """Conserva también el centro del capítulo. Solo parte un párrafo si él solo supera el límite."""
    group, size = [], 0
    for line in lines:
        if group and size + len(line) + 1 > limit:
            yield "\n".join(group)
            group, size = [], 0
        while len(line) > limit:
            yield line[:limit]
            line = line[limit:]
        size += len(line) + bool(group)
        group.append(line)
    if group:
        yield "\n".join(group)
