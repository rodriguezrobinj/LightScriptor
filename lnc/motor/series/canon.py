"""El canon de una serie: cómo se llama cada personaje, lugar, habilidad y término, y en qué tomos se escribió de otra
forma. Los nombres se leen del texto de cada tomo una vez (refresh_names) y quedan en el índice; lo demás sale de su
revisión (glosarios, notas de personajes, reemplazos)."""

import collections
import dataclasses
import html
import re
import unicodedata

from lnc.motor import convert
from lnc.motor.convert.language import HONORIFICS, _fold, _honorific_key, _one_edit
from lnc.motor.convert.markup import TAGS
from lnc.motor.convert.memo import _memo
from lnc.motor.quality import ENGLISH, _name_variants, _one_apart, known
from lnc.motor.quality.lemma import verb_lemma
from lnc.motor.quality.spelling import _is_stutter

from .files import path_key
from .model import Canon, CanonEntry, volume_number

OFTEN = 5  # veces desde las que un nombre que nadie puso en un glosario entra en el canon
LANDS = "aldea ciudad pueblo reino imperio país isla"
TITLES = ("lord lady sir señor señora señorita sr sra srta don doña dama majestad alteza excelencia rey reina príncipe "
          "princesa emperador emperatriz conde condesa duque duquesa marqués marquesa barón baronesa vizconde vizcondesa "
          "capitán capitana maestro maestra").split()  # no son nombres; el que los lleva delante es un personaje
# Lo que dice de un nombre la palabra de antes, y la de antes de «de»: «en Aincrad», «miembros de Grieving Souls»
HINTS = dict.fromkeys(TITLES, "honorifico") | {word: hint for hint, words in {
    "lugar": f"en hacia desde {LANDS}",
    "grupo": "gremio clan orden compañía escuadrón academia ejército secta facción hermandad",
    "articulo": "el la los las un una unos unas al del este esta estos estas ese esa esos esas aquel aquella su sus mi mis "
                "tu tus nuestro nuestra nuestros nuestras cada otro otra otros otras"}.items() for word in words.split()}
OF_HINTS = dict.fromkeys(f"{LANDS} capital frontera norte sur este oeste".split(), "lugar") | dict.fromkeys(
    "miembro miembros integrante integrantes líder".split(), "grupo")
CLITIC = frozenset("se le lo la les los las me te nos no ya".split())  # entre un nombre y su verbo: «Liz se rio»
WORD = r"[^\W\d_]+(?:-[^\W\d_]+)*"
PHRASE = re.compile(rf"{WORD}(?: {WORD})*")  # palabras seguidas, sin puntuación
QUOTED = re.compile(r"«([^«»]{3,40})»|“([^“”]{3,40})”")
BOXED = re.compile(r"\[([^\[\]]{3,40})\]|【([^【】]{3,40})】|『([^『』]{3,40})』")
CAPS = re.compile(r"<sc>([^<]{3,40})</sc>")
NOTE = re.compile(r"\s*([^:]{1,40}?)\s*:\s*(\S.*)")  # «Nombre: nota», como en Traducir → Personajes
SPELLED = {h for h in HONORIFICS if sum(_honorific_key(h) == _honorific_key(o) for o in HONORIFICS) > 1}  # senpai/sempai


def _is_skill(text, boxed):
    """¿Es el nombre de una habilidad y no un diálogo? Entre corchetes basta la mayúscula; entre comillas, cada palabra
    larga la lleva («Corte Vertical», no «Buenos días») y una sola no es palabra del español («Hola»)."""
    words = text.split()
    if not text[:1].isupper() or len(words) > 5 or re.search(r"[.,;:?!¿¡…]", text):
        return False
    if boxed:
        return True
    return all(w[:1].isupper() for w in words if len(w) > 3) if len(words) > 1 else not known(text)


@_memo
def _is_verb(word):
    return word.islower() and word not in ("como", "entre", "sobre", "una", "para") and (
        word.endswith("ó") or bool(verb_lemma(word)))


def _join(runs):
    """Une en runs [([nombres seguidos], …)] los que casi siempre van juntos («Grieving Souls»): la pareja es al menos la
    mitad de las veces que sale uno de los dos. Nombre y apellido no: «Krai» va casi siempre sin «Andrey». Devuelve las
    veces de cada nombre."""
    while True:
        counts, alone, pairs = collections.Counter(), collections.Counter(), collections.Counter()
        for names, *_ in runs:
            counts.update(names)
            alone.update(names if len(names) == 1 else ())
            pairs.update(zip(names, names[1:]))
        fixed = {(a, b) for (a, b), n in pairs.items()
                 if n > 1 and 2 * n >= min(counts[a], counts[b]) and 2 * alone[a] <= counts[a]}
        if not fixed:
            return counts
        for names, *_ in runs:
            for at in range(len(names) - 1, 0, -1):
                if (names[at - 1], names[at]) in fixed:
                    names[at - 1:at + 1] = [f"{names[at - 1]} {names[at]}"]


def _kind(n, seen, usual):
    """Tipo de un nombre que sale n veces, por lo que lleva alrededor (seen). Un personaje hace cosas: lleva un verbo casi
    tan a menudo como el resto de nombres del tomo (usual), y no lleva artículo («la Reliquia»)."""
    if seen["honorifico"]:
        return "personaje"
    if seen["grupo"] > 1 and seen["grupo"] >= .03 * n:
        return "organizacion"
    if seen["lugar"] > 1 and seen["lugar"] >= .03 * n and seen["lugar"] + seen["de"] >= .4 * n:
        return "lugar"
    return "personaje" if seen["verbo"] >= .6 * usual * n and seen["verbo"] and seen["articulo"] < .4 * n else "termino"


def names_in(book):
    """Lo que el texto de un tomo dice de sus nombres: {forma: [veces, tipo]}. El honorífico no cuenta como parte del
    nombre («Kaito-senpai» es «Kaito»), pero sus dos grafías se apuntan aparte."""
    names, votes, skills = {}, collections.defaultdict(collections.Counter), collections.Counter()
    for form in convert.proper_names(book):
        form = unicodedata.normalize("NFKC", form)  # «Inﬁnite» del PDF
        base, _, tail = form.rpartition("-")
        if base and tail.lower() in HONORIFICS:
            votes[base]["honorifico"] += 1
        else:
            base = form
        # «Onee-sama» y «Lord» no son un nombre; «T-Tino» y «Su-ba-ru», unificados, perderían cómo se dicen
        if base.lower() not in {*HONORIFICS, *TITLES} and not _is_stutter(base.split("-")) and base.count("-") < 2:
            names[form] = base
    runs = []  # [([nombres seguidos], qué dice de ellos lo de antes, ¿hacen algo?, ¿acaba ahí el nombre?)]
    for block in book.blocks:
        if block.kind not in ("p", "heading"):
            continue
        plain = unicodedata.normalize("NFKC", html.unescape(TAGS.sub("", block.html)))
        for phrase in PHRASE.findall(plain):
            words, at = phrase.split(" "), 0
            while at < len(words):
                end = at
                while end < len(words) and words[end] in names:
                    end += 1
                if end > at:
                    before, of = [w.lower() for w in (["", ""] + words[:at])[-2:]][::-1]
                    after = next((w for w in words[end:] if w not in CLITIC), "")
                    runs.append(([names[w] for w in words[at:end]],
                                 OF_HINTS.get(of, "de") if before == "de" else HINTS.get(before),
                                 at == 1 and _is_verb(before) or _is_verb(after),  # «—dijo Liz», «Liz se rio»
                                 not after[:1].isupper() or not after.strip("IVX")))  # «Alexandro I» acaba en Alexandro
                at = end + 1
        for word in re.findall(WORD, plain):
            low = word.lower().rpartition("-")[2]
            if low in SPELLED:
                skills[low, "termino"] += 1
        for pattern, text in ((QUOTED, plain), (BOXED, plain), (CAPS, block.html)):
            for found in pattern.findall(text):
                name = " ".join((found if isinstance(found, str) else next(filter(None, found))).split())
                if _is_skill(name, pattern is not QUOTED):
                    skills[html.unescape(name), "termino" if pattern is QUOTED else "habilidad"] += 1
    counts = _join(runs)
    for found, hint, verb, ends in runs:
        votes[found[0]][hint] += 1
        votes[found[-1]]["verbo"] += verb
        votes[found[-1]]["final"] += ends
    usual = sum(verb for _, _, verb, _ in runs) / max(1, sum(counts.values()))
    # «High», siempre delante de otra palabra con mayúscula, no es un nombre
    out = {name: [n, _kind(n, votes[name], usual)] for name, n in counts.items() if votes[name]["final"]}
    surnames = collections.Counter(b for found, *_ in runs for a, b in zip(found, found[1:])
                                   if out.get(a, ("", ""))[1] == "personaje" and b in out)
    for name, n in surnames.items():
        if 2 * n >= out[name][0]:
            out[name][1] = "personaje"
    for (name, kind), n in skills.items():
        if out.get(name, [0, "termino"])[1] == "termino" and (n > 1 or name in SPELLED):
            out[name] = [max(n, *out.get(name, [0])[:1]), kind]
    # Una errata suelta dentro de un mismo tomo ya la da su informe de calidad con su arreglo
    for issue in _name_variants(book.blocks):
        out.pop(issue.text, None)
    return out


def unread(record):
    """Los tomos cuyo texto falta por leer o cambió desde que se leyó."""
    return [ref for ref in record.volumes
            if (d := record.digests.get(path_key(ref.path))) and d.get("names_key", "") != d["text_key"]]


def refresh_names(record, book_loader, progress=None, save=None):
    """El record con los nombres de los tomos sin leer (unread). book_loader(ruta) da el libro, o None si ese tomo no se
    puede leer ahora: se queda con lo que tenía. save(record): tras cada tomo leído, para que
    cancelar no pierda los de antes."""
    todo, digests = unread(record), dict(record.digests)
    for n, ref in enumerate(todo):
        book = book_loader(ref.path)
        if book is not None:
            old = digests[path_key(ref.path)]
            digests[path_key(ref.path)] = {**old, "names": names_in(book), "names_key": old["text_key"]}
            if save:
                save(dataclasses.replace(record, digests=dict(digests)))
        if progress:
            progress(n + 1, len(todo))
    return dataclasses.replace(record, digests=digests)


@_memo  # cada forma se compara con todas las de su letra: sin memo, 10 tomos tardaban 0,7 s
def _sound(form):
    """Cómo suena un nombre romanizado, sin sus grafías de más: «Sitri» y «Sytry», «Thalia» y «Talia»."""
    key = _fold(form).replace("y", "i").replace("ph", "f").replace("th", "t")
    return re.sub(r"(.)\1", r"\1", key)


def same_term(a, b):
    """¿Dos formas del mismo nombre? Solo cambian tildes, mayúsculas o guiones, su grafía (_sound), una letra de en medio
    (_one_apart) o la consonante final de un nombre largo («Aincrad» / «Aincrat»). Dos palabras del español son dos."""
    vowels = "aeiouáéíóúsn"  # «Tino»/«Tina» y «Rey»/«Reyes» no son la misma palabra
    alike = _honorific_key(a) == _honorific_key(b) or min(len(a), len(b)) >= 4 and a[0] == b[0] and (
        _sound(a) == _sound(b) or _one_apart(a, b)
        or (len(a) == len(b) >= 6 and a[:-1] == b[:-1] and not {a[-1], b[-1]} & set(vowels)))
    # el diccionario, lo caro, solo para las pocas que se parecen
    return alike and not (known(a) and known(b) or a.lower() in ENGLISH or b.lower() in ENGLISH)


def _apart(a, b):
    """Las dos formas no conviven: en cada tomo sale una sola, o la otra es una errata (3 veces o menos, y 8 veces menos).
    Si un tomo usa las dos a menudo son dos personajes («Kaito» y «Kairo»)."""
    return all(min(a[v], b[v]) <= 3 and max(a[v], b[v]) >= 8 * min(a[v], b[v]) for v in a.keys() & b.keys()
               if a[v] and b[v])


def _typo(form, best, counts):
    """Una forma que sale 3 veces o menos en toda la serie solo puede ser una errata de best si ese nombre ya había salido o
    sale en el tomo siguiente («Krais», del tomo 1, no es «Kris», que llega en el 3). Si las dos están en un tomo, cambia
    una letra o, en un nombre largo, su grafía: «Lucci» no es «Lucy»."""
    mine, other = [{at for at, n in counts[name].items() if n} for name in (form, best)]
    keys = _fold(form), _fold(best)
    if not mine or sum(counts[form].values()) > 3 or keys[0] == keys[1]:
        return True
    return bool(other) and min(other) <= max(mine) + 1 and (
        not mine & other or _one_edit(*keys) or min(map(len, keys)) > 5 and _sound(form) == _sound(best))


class _Terms:
    """Las formas de cada término por tomo (posición en la lista de tomos -> veces)."""

    def __init__(self):
        self.counts = collections.defaultdict(collections.Counter)
        self.kinds = collections.defaultdict(collections.Counter)
        self.glossary = collections.defaultdict(set)  # forma -> tomos que la tienen en su glosario

    def add(self, form, at, n=0, kind=None):
        self.counts[form][at] += n
        if kind:
            self.kinds[form][kind] += max(n, 1)


def _fixed(form, rules):
    """La forma como sale en el EPUB, con los reemplazos del tomo."""
    for pattern, new, _ in rules:
        form = pattern.sub(new, form)
    return html.unescape(form)


def notes_of(text):
    """[(nombre, nota)] de las líneas «Nombre: nota» de tr_notes; las demás son indicaciones generales."""
    found = (NOTE.fullmatch(line) for line in text.splitlines())
    return [(m[1], m[2].strip()) for m in found if m and len(m[1].split()) <= 4]


def build_canon(record, until=None, *, variant_paths=False):
    """El canon de la serie. until: el volumen hasta el que contar (incluido): de los tomos posteriores no entra nada, ni
    nombres ni notas, para no destripar la historia. variant_paths: rutas para aplicar los avisos al tomo correcto."""
    volumes = [(ref, record.digests[path_key(ref.path)]) for ref in record.volumes if path_key(ref.path) in record.digests]
    if until is not None:
        last = volume_number(until)
        volumes = [(ref, d) for ref, d in volumes
                   if (ref.number is not None and ref.number <= last if last is not None else ref.volume == until)]
    label = {n: ref.volume or ref.label for n, (ref, _) in enumerate(volumes)}
    places = {n: ref.path for n, (ref, _) in enumerate(volumes)} if variant_paths else label
    terms, translated, notes = _Terms(), collections.defaultdict(lambda: collections.defaultdict(list)), {}
    read = False
    for at, (_, d) in enumerate(volumes):
        rules = convert._rules(d["vocab"]["replacements"])
        read = read or bool(d.get("names"))
        for form, (n, kind) in (d.get("names") or {}).items():
            terms.add(_fixed(form, rules), at, n, kind)
        for form in d["vocab"]["glossary"]:
            terms.add(form, at)
            terms.glossary[form].add(at)
        for form in d["vocab"]["words"]:
            if form[:1].isupper():
                terms.add(form, at)
        for source, target in d["vocab"]["tr_glossary"]:
            if source.strip() and target.strip():
                translated[source.strip()][target.strip()].append(at)
        for name, note in notes_of(d["vocab"]["tr_notes"]):
            notes.setdefault(name, (at, note))  # la del primer tomo que la tiene
    entries = _translated(translated, terms, label, places)
    for entry in entries:  # la traducción acordada manda sobre las formas parecidas del texto
        terms.add(entry.canonical, min(terms.counts.get(entry.canonical) or {0: 0}))
        terms.glossary[entry.canonical].update(range(len(volumes)))
    entries = _grouped(terms, entries, label, places)
    return Canon(tuple(sorted(_noted(entries, notes, terms, label, read),
                              key=lambda e: (-e.count, e.canonical.casefold()))))


def _first(places, label):
    return label[min(places)] if places else ""


def _translated(translated, terms, label, locations):
    """Las entradas de los glosarios de traducción: la traducción de más tomos (a igualdad, la primera) es la buena."""
    out = []
    for source, targets in translated.items():
        best = max(targets, key=lambda t: (len(targets[t]), -min(targets[t])))
        places = {at for found in targets.values() for at in found}
        kinds = terms.kinds.get(best)
        out.append(CanonEntry(source, kinds.most_common(1)[0][0] if kinds else "termino", best,
                              {t: [locations[at] for at in found] for t, found in targets.items() if t != best},
                              first_volume=_first(places, label), source="traduccion",
                              count=sum(terms.counts[best].values()) if best in terms.counts else 0))
    return out


def _grouped(terms, translated, label, locations):
    """translated y las entradas de los glosarios y de los nombres del texto, con las formas de otros tomos juntas."""
    def rank(form):
        counts = terms.counts[form]
        return -len(terms.glossary.get(form, ())), -sum(n > 0 for n in counts.values()), -sum(counts.values()), form

    groups, by_letter = {}, collections.defaultdict(list)
    for form in sorted(terms.counts, key=rank):
        key = _fold(form)[:1]
        mine = terms.glossary.get(form, set())
        # «María» y «Maria» son la misma aunque convivan en un tomo (Oukoku 2: 34 y 7 veces)
        best = next((c for c in by_letter[key] if same_term(form, c)
                     and (_fold(form) == _fold(c) or _apart(terms.counts[form], terms.counts[c]))
                     and _typo(form, c, terms.counts)
                     and not mine & terms.glossary.get(c, set())), None)  # las dos en un glosario: las dos valen
        if best:
            groups[best].append(form)
        else:
            groups[form] = []
            by_letter[key].append(form)
    out, settled = list(translated), {e.canonical: n for n, e in reversed(list(enumerate(translated)))}
    for best, others in groups.items():
        counts, listed = terms.counts[best], bool(terms.glossary.get(best))
        total = sum(counts.values()) + sum(sum(terms.counts[o].values()) for o in others)
        if not listed and total < OFTEN or any(best in e.variants for e in translated):
            continue
        kinds = sum((terms.kinds[f] for f in (best, *others) if f in terms.kinds), collections.Counter())
        seen = {at for f in (best, *others) for at, n in terms.counts[f].items() if n} or set(counts)
        variants = {o: [locations[at] for at, n in sorted(terms.counts[o].items()) if n or at in terms.glossary.get(o, ())]
                    for o in others}
        if best in settled:
            n = settled[best]
            out[n] = dataclasses.replace(out[n], variants={**variants, **out[n].variants}, count=total)
            continue
        out.append(CanonEntry(best, kinds.most_common(1)[0][0] if kinds else "termino", best,
                              {o: found for o, found in variants.items() if found}, first_volume=_first(seen, label),
                              source="glosario" if listed else "detectado", count=total))
    return out


def _noted(entries, notes, terms, label, read):
    """Las entradas con las notas de personajes. Un tomo hereda las notas de otro posterior: si ya se leyó el texto y el
    nombre no sale en él, el personaje aún no ha aparecido."""
    by_name = {_fold(form): n for n, e in reversed(list(enumerate(entries))) for form in (e.canonical, e.term, *e.variants)}
    seen = {_fold(word) for form, counts in terms.counts.items() if sum(counts.values()) for word in (form, *form.split())}
    for name, (at, note) in notes.items():
        n = by_name.get(_fold(name))
        if read and not {_fold(name), *map(_fold, name.split())} & seen:
            continue
        if n is None:
            entries.append(CanonEntry(name, "personaje", name, notes=note, first_volume=label[at], source="notas"))
        else:
            entries[n] = dataclasses.replace(entries[n], kind="personaje", notes=note)
    return entries


def characters(record, until, limit=40):
    """Los personajes de la serie hasta el volumen until, los que más salen primero: [CanonEntry]. Los de tomos
    posteriores no salen, ni lo que sus notas cuentan."""
    found = [e for e in build_canon(record, until).entries if e.kind == "personaje"]
    return sorted(found, key=lambda e: (not e.notes, -e.count))[:limit]
