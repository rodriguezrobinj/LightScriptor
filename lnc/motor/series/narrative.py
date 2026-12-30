"""Lo que cuenta la historia: hechos con su prueba en el texto, su orden, quién se relaciona con quién y lo que no casa. Aquí nada se da
por bueno: lo que se encuentra es una propuesta, y lo que no casa, una señal que mirar."""
import re

from lnc.motor import dialogue

from .bible import EARLIER, FACT, NOW, appears, clean
from .cards import PROPOSED, aliases, clean_cards
from .model import volume_number

AGE, EYES, HAIR, STATE, MANNER, FIRST = "edad", "ojos", "cabello", "estado", "forma de hablar", "aparición"
FIXED = (EYES, HAIR, "origen", "nacimiento", "género", "especie", "altura")  # no cambian sin una razón
CHANGES = ("carácter", "habilidad", "trato", MANNER)  # pueden cambiar, y conviene saber por qué
DEAD = re.compile(r"\b(?:muert[oa]|fallecid[oa]|dead)\b", re.I)

_NUMBERS = {w: n for n, w in enumerate("cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciséis diecisiete "
                                       "dieciocho diecinueve veinte veintiuno veintidós veintitrés veinticuatro veinticinco".split())}
_NUM = r"(\d{1,3}|" + "|".join(w for w in _NUMBERS if len(w) > 2) + ")"
_COLORS = (r"(azul(?:es)?|verdes?|negr[oa]s?|castañ[oa]s?|marr(?:ón|ones)|grises|gris|roj[oa]s?|dorad[oa]s?|violetas?|platead[oa]s?|blanc[oa]s?|"
           r"rubi[oa]s?|pelirroj[oa]s?|rosas?|ámbar|plata|blue|green|black|brown|gr[ae]y|red|golden|violet|silver|white|blond|pink|amber)")
_AGE = [re.compile(p, re.I) for p in (rf"\b(?:tenía|tiene|cumplió|cumplía|cumple|de)\s+(?:solo\s+|apenas\s+|ya\s+)?{_NUM}\s+años\b",
                                      r"\b(\d{1,3})[- ]years?[- ]old\b", r"(\d{1,3})歳")]
_EYES = [re.compile(p, re.I) for p in (rf"\bojos\s+(?:muy\s+|de\s+color\s+|de\s+un\s+)?{_COLORS}\b", rf"\b{_COLORS}\s+eyes\b")]
_HAIR = [re.compile(p, re.I) for p in (rf"\b(?:cabello|pelo|melena|cabellera)\s+(?:(?:largo|corto|larga|corta|liso|rizado|de\s+color|de\s+un)\s+)?{_COLORS}\b",
                                       rf"\b{_COLORS}\s+hair\b")]
_DIED = re.compile(r"\s+(?:ya\s+)?(?:murió|falleció|había\s+muerto|estaba\s+muert[oa]|died|was\s+dead)\b", re.I)
_KIN = r"(herman[oa]|gemel[oa]|padre|madre|hij[oa]|abuel[oa]|tí[oa]|prim[oa]|espos[oa]|marido|mujer|novi[oa]|prometid[oa]|maestr[oa]|discípul[oa]|amig[oa]|rival|enemig[oa])"
SENTENCE = re.compile(r"[^.!?…。！？]+[.!?…。！？]*[»”\"」]?")
_WHEN = ((re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{1,4})\b"), lambda m: ("fecha", int(m[3]) * 372 + int(m[2]) * 31 + int(m[1]))),
         (re.compile(r"\b(año|mes|semana|día|hora|year|month|week|day)\s+(\d{1,5})\b", re.I), lambda m: (m[1].casefold(), int(m[2]))))


def flat(text):
    return " ".join(dialogue.plain(text).split())


def proves(fragment, text):
    """El fragmento está en el texto, sin contar comillas, rayas ni espacios: una prueba inventada no vale."""
    bare = lambda t: re.sub(r"[\W_]+", " ", flat(t).casefold()).strip()  # noqa: E731
    wanted = bare(fragment)
    return len(wanted) >= 4 and wanted in bare(text)


def cast_of(vocab, names=()):
    """{personaje: (formas…)}: los de las fichas y notas con sus otros nombres, cómo salen en el glosario y los nombres frecuentes."""
    from .canon import notes_of
    cards, out = clean_cards(vocab.get("tr_cards")).get("people", {}), {}
    for name in dict.fromkeys([*dict(notes_of(vocab.get("tr_notes") or "")), *cards]):
        out[name] = (name, *aliases(cards.get(name, {})))
    for source, target in vocab.get("tr_glossary") or ():
        if target in out:
            out[target] = tuple(dict.fromkeys((*out[target], source)))
    taken = {w.casefold() for forms in out.values() for f in forms for w in (f, *f.split())}
    return out | {n: (n,) for n in names if n.casefold() not in taken}


def known(rows, row):
    """Ese hecho ya está, también si se rechazó."""
    same = lambda r: (r["subject"].casefold(), r["fact"].casefold(), r.get("attribute", ""), r.get("value", "").casefold())  # noqa: E731
    return any(same(r) == same(row) or row.get("attribute") and same(r)[2:] == same(row)[2:] and r["subject"].casefold() == row["subject"].casefold()
               for r in rows)


def scan(sections, cast, timeline=()):
    """Propuestas que se leen en el texto sin pedir nada a nadie: quién aparece y dónde, edades, ojos, cabello, muertes y parentescos.
    sections: [(capítulo, [párrafo])]. Cada una con la frase de la que sale."""
    out, seen = [], set()

    def add(chapter, sentence, **row):
        made = clean([{"chapter": chapter, "fragment": sentence, "state": PROPOSED, **row}])
        if made and not known([*timeline, *out], made[0]):
            out.extend(made)
    forms = sorted(((f, n) for n, fs in cast.items() for f in fs), key=lambda p: -len(p[0]))
    kin = [(re.compile(rf"{re.escape(a)}(?:,| es| era| is| was)\s+(?:el|la|su|un|una)?\s*{_KIN}\s+(?:mayor\s+|menor\s+|pequeñ[oa]\s+|gemel[oa]\s+)?de\s+"
                       rf"([A-ZÁÉÍÓÚÑ][\w-]+)"), n) for a, n in forms]
    for chapter, paragraphs in sections:
        for paragraph in paragraphs:
            for sentence in SENTENCE.findall(flat(paragraph)):
                sentence = sentence.strip()
                here = dialogue._named(sentence, cast)
                for name in here:
                    if name not in seen:
                        seen.add(name)
                        add(chapter, sentence, kind="Personaje", subject=name, fact="Aparece por primera vez", attribute=FIRST)
                for attribute, found, fact in ((AGE, _AGE, "Tiene {} años"), (EYES, _EYES, "Tiene los ojos de color {}"),
                                               (HAIR, _HAIR, "Tiene el cabello de color {}")):
                    m = next(filter(None, (p.search(sentence) for p in found)), None)
                    # el nombre más cercano por delante; sin él no se sabe de quién se habla
                    who = [n for n in dialogue._named(sentence[:m.start()], cast)] if m else []
                    if who:
                        value = str(_NUMBERS.get(m[1].casefold(), m[1])).casefold()
                        add(chapter, sentence, kind="Personaje", subject=who[-1], attribute=attribute, value=value, fact=fact.format(value))
                for form, name in forms if here and _DIED.search(sentence) else ():
                    if name in here and re.search(re.escape(form) + _DIED.pattern, sentence, re.I):
                        add(chapter, sentence, kind="Suceso", subject=name, attribute=STATE, value="muerto", fact="Muere")
                        break
                for pattern, name in kin if len(here) > 1 else ():
                    if name in here and (m := pattern.search(sentence)) and (other := next((n for f, n in forms if f == m[2]), None)) and other != name:
                        add(chapter, sentence, kind="Relación", subject=name, other=other, fact=f"Es {m[1].casefold()} de {other}")
                        break
    return out


# --- El orden ---

def place(row, sections):
    """En qué capítulo (su número en sections, [(título, texto)]) está un hecho, o None si no se sabe. Entre lo que dicen su prueba y su
    capítulo, el de más tarde: nunca se cuenta algo antes de tiempo."""
    titles = [n for n, (title, _) in enumerate(sections) if title and title == row["chapter"]]
    spots = [n for n, (_, text) in enumerate(sections) if row.get("fragment") and proves(row["fragment"], text)]
    if len(titles) > 1 and len(spots) != 1:
        return None
    return max([*titles, *(spots if len(spots) == 1 else [])], default=None)


def dated(timeline, sections):
    """[[capítulo, [nombres], línea]] de los hechos de este mismo tomo que el traductor puede saber: compartidos, confirmados y con sitio.
    Cada capítulo recibe solo los de capítulos anteriores."""
    out = []
    for row in clean(timeline):
        if row["share"] and not row.get("state") and (n := place(row, sections)) is not None:
            out.append([n, [row["subject"], *aliases(row)], f"{row['subject']}: {row['kind']} · {row['fact']}"])
    return out


def until(rows, chapter, text):
    """Las líneas de dated que se pueden decir en el capítulo número chapter, si su tema sale en text."""
    return [line for n, names, line in rows or () if n < chapter and any(appears(name, text) for name in names)]


def moment(row):
    """(unidad, número) del momento de la historia que dice su campo «Cuándo», o None: «día 3», «año 1874», «12/4/1874»."""
    return next((read(m) for pattern, read in _WHEN if (m := pattern.search(row.get("moment", "")))), None)


def ordered(rows, sections):
    """Las filas de bible.everything con sitio: cada una con "pos", (tomo, capítulo). Un capítulo de otro tomo no se sabe cuál es: va detrás
    de los que tienen sitio en el suyo, en el orden en que se apuntó."""
    out = []
    for at, row in enumerate(rows):
        chapter = place(row, sections) if row["when"] == NOW else None
        out.append((volume_number(row["volume"]) if volume_number(row["volume"]) is not None else 1e9, chapter if chapter is not None else 1e6, at, row))
    return [{**row, "pos": (volume, chapter)} for volume, chapter, _, row in sorted(out, key=lambda r: r[:3])]


# --- Lo que no casa ---

ERROR, LOOK = "posible error", "para mirar"


def contradictions(rows, lines=(), sections=()):
    """[{"level", "kind", "subject", "why", "first", "second"}]: rows, de ordered; lines: las de dialogue.attribute con el capítulo delante,
    [(capítulo, Line)]. Un cambio que el lector ya marcó como de la historia («meant») no sale."""
    out, last = [], {}

    def tell(level, kind, first, second, why):
        out.append({"level": level, "kind": kind, "subject": second["subject"], "why": why, "first": first, "second": second})
    facts = [r for r in rows if r["source"] == FACT and r["state"] != "rechazada"]
    for row in facts:
        name, attribute, value = row["subject"].casefold(), row.get("attribute", "").casefold(), row.get("value", "").casefold()
        if not attribute or not value:
            continue
        old = last.get((name, attribute))
        last[name, attribute] = row
        if old is None or old["value"].casefold() == value or row.get("meant"):
            continue
        said = f"{row['attribute']}: «{old['value']}» y después «{row['value']}»"
        if attribute == AGE and old["value"].isdigit() and value.isdigit():
            if int(value) < int(old["value"]):
                tell(ERROR, "Tiempo", old, row, f"cumple años hacia atrás, de {old['value']} a {value}")
        elif attribute == STATE:
            if DEAD.search(old["value"]) and not DEAD.search(value):
                tell(ERROR, "Tiempo", old, row, said)
        elif attribute in FIXED:
            tell(ERROR, "Aspecto", old, row, said)
        elif attribute in CHANGES:
            tell(LOOK, {"habilidad": "Habilidad", "carácter": "Personalidad"}.get(attribute, "Forma de hablar"), old, row, said)
    before = {}
    for row in facts:  # el tiempo de la historia
        if at := moment(row):
            old = before.get(at[0])
            if old and at[1] < moment(old)[1] and not row.get("meant"):
                tell(LOOK, "Tiempo", old, row, f"la historia vuelve de «{old['moment']}» a «{row['moment']}»: ¿es un recuerdo?")
            before[at[0]] = row
    dead = {r["subject"]: r for r in facts if r.get("attribute", "").casefold() == STATE and DEAD.search(r.get("value", "")) and r["when"] in (NOW, EARLIER)}
    for name, row in dead.items():
        alive = any(r["subject"] == name and r.get("attribute", "").casefold() == STATE and r["pos"] > row["pos"] for r in facts)
        here = row["pos"][1] if row["when"] == NOW else -1
        later = next(((n, line) for n, line in lines if line.speaker == name and line.sure >= .85 and n > here), None)
        if later and not alive and not row.get("meant") and here < 1e6:
            tell(ERROR, "Tiempo", row, _spoken(name, *later, sections), "habla después de morir")
    return out + _voices(lines, facts, sections)


def _spoken(name, chapter, line, sections):
    return {"source": "línea", "subject": name, "chapter": sections[chapter][0] if sections else "", "fact": f"—{line.said}", "fragment": line.said[:300],
            "value": "", "block": line.block, "pos": (0, chapter)}


def _voices(lines, facts, sections):
    """Quien cambia de «tú» a «usted», o al revés, entre dos mitades del libro."""
    out, halves = [], sorted({n for n, _ in lines})
    if len(halves) < 2:
        return out
    middle = halves[len(halves) // 2]
    first, second = (dialogue.voices([line for n, line in lines if (n < middle) == early]) for early in (True, False))
    meant = {r["subject"] for r in facts if r.get("attribute", "").casefold() == MANNER and r.get("meant")}
    for name in first.keys() & second.keys() - meant:
        a, b = first[name], second[name]
        if min(a.lines, b.lines) < dialogue.ENOUGH or not a.manner or not b.manner or a.manner == b.manner:
            continue
        shown = []
        for early, voice in ((True, a), (False, b)):
            pattern = dialogue.USTED if voice.manner == "de usted" else dialogue.TU
            n, line = next((n, line) for n, line in lines if (n < middle) == early and line.speaker == name and pattern.search(line.said))
            shown.append(_spoken(name, n, line, sections))
        out.append({"level": LOOK, "kind": "Forma de hablar", "subject": name, "why": f"trata {a.manner} y, desde la mitad, {b.manner}",
                    "first": shown[0], "second": shown[1]})
    return out


# --- Quién con quién ---

def relations(rows, cast):
    """[(personaje, otro, qué son, fila)]: de los hechos de relación y de lo que dicen las fichas."""
    out = []
    for row in rows:
        if row["kind"] != "Relación" or row["state"] == "rechazada":
            continue
        others = [row["other"]] if row.get("other") else [n for n in dialogue._named(row["fact"], cast) if n != row["subject"]]
        out += [(row["subject"], other, row["fact"], row) for other in others]
    return out


def writing(lines, paragraphs):
    """Cómo está contado el libro, en una línea para la IA: persona, tiempo y largo de las frases del narrador."""
    told = " ".join(flat(t) for _, t in paragraphs if not dialogue.split(flat(t)))[:200_000]
    words = re.findall(r"[^\W\d_]+", told.casefold())
    if len(words) < 400:
        return ""
    count = lambda pattern: len(re.findall(pattern, told, re.I))  # noqa: E731
    first = count(r"\b(?:yo|mí|conmigo|estaba yo|\w+é)\b") + 2 * count(r"\b(?:yo|me|mi|mis)\b")
    third = 2 * count(r"\b(?:él|ella|ellos|ellas|se|su|sus)\b")
    past, now = count(r"\b\w{3,}(?:ó|aba|ía|aron|ieron)\b"), count(r"\b(?:es|está|son|tiene|dice|mira|hace|va)\b")
    size = len(words) / max(1, len(re.findall(r"[.!?…]+", told)))
    return ("Escritura del libro: narración en " + ("primera" if first > third else "tercera") + " persona y en " +
            ("pasado" if past > now * 2 else "presente") + f"; frases de unas {size:.0f} palabras.")
