"""El canon de una serie: cómo se llama cada personaje, lugar, habilidad y término, y en qué tomos se escribió de otra
forma. Los nombres se leen del texto de cada tomo una vez (refresh_names) y quedan en el índice; lo demás sale de su
revisión (glosarios, notas de personajes, reemplazos)."""

import collections
import dataclasses
import html
import re
import unicodedata

from lnc.motor import convert
from lnc.motor.convert.language import HONORIFICS, _fold, _honorific_key
from lnc.motor.convert.markup import TAGS
from lnc.motor.quality import ENGLISH, _name_variants, _one_apart, known

from .files import path_key
from .model import Canon, CanonEntry, volume_number

OFTEN = 5  # veces desde las que un nombre que nadie puso en un glosario entra en el canon
PLACE = {"en", "hacia", "desde"}  # antes de un nombre, casi siempre es un lugar
GROUP = {"gremio", "clan", "orden", "compañía", "escuadrón", "academia", "ejército", "secta", "facción", "hermandad"}
WORD = r"[^\W\d_]+(?:-[^\W\d_]+)*"
BEFORE = re.compile(rf"({WORD}) (?=({WORD}))")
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


def names_in(book):
    """Lo que el texto de un tomo dice de sus nombres: {forma: [veces, tipo]}. El honorífico no cuenta como parte del
    nombre («Kaito-senpai» es «Kaito»), pero sus dos grafías se apuntan aparte."""
    counts, votes, skills = collections.Counter(), collections.defaultdict(collections.Counter), collections.Counter()
    for form, n in convert.proper_names(book).items():
        base, _, tail = form.rpartition("-")
        if base and tail.lower() in HONORIFICS:
            votes[base]["personaje"] += n
            form = base
        counts[form] += n
    for block in book.blocks:
        if block.kind not in ("p", "heading"):
            continue
        plain = unicodedata.normalize("NFKC", html.unescape(TAGS.sub("", block.html)))  # «Inﬁnite» del PDF
        for before, name in BEFORE.findall(plain):
            if name in counts:
                low = before.lower()
                votes[name]["lugar" if low in PLACE else "organizacion" if low in GROUP else ""] += 1
        for word in re.findall(WORD, plain):
            low = word.lower().rpartition("-")[2]
            if low in SPELLED:
                skills[low, "termino"] += 1
        for pattern, text in ((QUOTED, plain), (BOXED, plain), (CAPS, block.html)):
            for found in pattern.findall(text):
                name = " ".join((found if isinstance(found, str) else next(filter(None, found))).split())
                if _is_skill(name, pattern is not QUOTED):
                    skills[html.unescape(name), "termino" if pattern is QUOTED else "habilidad"] += 1
    out = {}
    for name, n in counts.items():
        seen = votes[name]
        kind = next((k for k in ("organizacion", "lugar") if seen[k] > 1 and seen[k] >= .3 * n), "personaje")
        out[name] = [n, "personaje" if seen["personaje"] else kind]
    for (name, kind), n in skills.items():
        if name not in out and (n > 1 or name in SPELLED):
            out[name] = [n, kind]
    # Una errata suelta dentro de un mismo tomo ya la da su informe de calidad con su arreglo
    for issue in _name_variants(book.blocks):
        out.pop(issue.text, None)
    return out


def unread(record):
    """Los tomos cuyo texto falta por leer o cambió desde que se leyó."""
    return [ref for ref in record.volumes
            if (d := record.digests.get(path_key(ref.path), {})).get("names_key", "") != d.get("text_key")]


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


def _sound(form):
    """Cómo suena un nombre romanizado, sin sus grafías de más: «Sitri» y «Sytry», «Thalia» y «Talia»."""
    key = _fold(form).replace("y", "i").replace("ph", "f").replace("th", "t")
    return re.sub(r"(.)\1", r"\1", key)


def same_term(a, b):
    """¿Dos formas del mismo nombre? Solo cambian tildes, mayúsculas o guiones, su grafía (_sound), una letra de en medio
    (_one_apart) o la consonante final de un nombre largo («Aincrad» / «Aincrat»). Dos palabras del español son dos."""
    if known(a) and known(b) or a.lower() in ENGLISH or b.lower() in ENGLISH:
        return False
    if _honorific_key(a) == _honorific_key(b):
        return True
    if min(len(a), len(b)) < 4 or a[0] != b[0]:
        return False
    vowels = "aeiouáéíóúsn"  # «Tino»/«Tina» y «Rey»/«Reyes» no son la misma palabra
    return (_sound(a) == _sound(b) or _one_apart(a, b)
            or (len(a) == len(b) >= 6 and a[:-1] == b[:-1] and not {a[-1], b[-1]} & set(vowels)))


def _apart(a, b):
    """Las dos formas no conviven: en cada tomo sale una sola, o la otra es una errata (3 veces o menos, y 8 veces menos).
    Si un tomo usa las dos a menudo son dos personajes («Kaito» y «Kairo»)."""
    return all(min(a[v], b[v]) <= 3 and max(a[v], b[v]) >= 8 * min(a[v], b[v]) for v in a.keys() & b.keys()
               if a[v] and b[v])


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


def _notes(text):
    """[(nombre, nota)] de las líneas «Nombre: nota» de tr_notes; las demás son indicaciones generales."""
    found = (NOTE.fullmatch(line) for line in text.splitlines())
    return [(m[1], m[2].strip()) for m in found if m and len(m[1].split()) <= 4]


def build_canon(record, until=None):
    """El canon de la serie. until: el volumen hasta el que contar (incluido): de los tomos posteriores no entra nada, ni
    nombres ni notas, para no destripar la historia."""
    volumes = [(ref, record.digests[path_key(ref.path)]) for ref in record.volumes if path_key(ref.path) in record.digests]
    if until is not None:
        last = volume_number(until)
        volumes = [(ref, d) for ref, d in volumes
                   if (ref.number is not None and ref.number <= last if last is not None else ref.volume == until)]
    label = {n: ref.volume or ref.label for n, (ref, _) in enumerate(volumes)}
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
        for name, note in _notes(d["vocab"]["tr_notes"]):
            notes.setdefault(name, (at, note))  # la del primer tomo que la tiene
    entries = _translated(translated, terms, label)
    for entry in entries:  # la traducción acordada manda sobre las formas parecidas del texto
        terms.add(entry.canonical, min(terms.counts.get(entry.canonical) or {0: 0}))
        terms.glossary[entry.canonical].update(range(len(volumes)))
    entries = _grouped(terms, entries, label)
    return Canon(tuple(sorted(_noted(entries, notes, terms, label, read),
                              key=lambda e: (-e.count, e.canonical.casefold()))))


def _first(places, label):
    return label[min(places)] if places else ""


def _translated(translated, terms, label):
    """Las entradas de los glosarios de traducción: la traducción de más tomos (a igualdad, la primera) es la buena."""
    out = []
    for source, targets in translated.items():
        best = max(targets, key=lambda t: (len(targets[t]), -min(targets[t])))
        places = {at for found in targets.values() for at in found}
        kinds = terms.kinds.get(best)
        out.append(CanonEntry(source, kinds.most_common(1)[0][0] if kinds else "termino", best,
                              {t: [label[at] for at in found] for t, found in targets.items() if t != best},
                              first_volume=_first(places, label), source="traduccion",
                              count=sum(terms.counts[best].values()) if best in terms.counts else 0))
    return out


def _grouped(terms, translated, label):
    """translated y las entradas de los glosarios y de los nombres del texto, con las formas de otros tomos juntas."""
    def rank(form):
        counts = terms.counts[form]
        return -len(terms.glossary.get(form, ())), -sum(n > 0 for n in counts.values()), -sum(counts.values()), form

    groups, by_letter = {}, collections.defaultdict(list)
    for form in sorted(terms.counts, key=rank):
        key = _fold(form)[:1]
        mine = terms.glossary.get(form, set())
        best = next((c for c in by_letter[key] if same_term(form, c) and _apart(terms.counts[form], terms.counts[c])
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
        variants = {o: [label[at] for at, n in sorted(terms.counts[o].items()) if n or at in terms.glossary.get(o, ())]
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
    seen = {_fold(form) for form, counts in terms.counts.items() if sum(counts.values())}
    for name, (at, note) in notes.items():
        n = by_name.get(_fold(name))
        if read and not {_fold(name), *map(_fold, name.split())} & seen:
            continue
        if n is None:
            entries.append(CanonEntry(name, "personaje", name, notes=note, first_volume=label[at], source="traduccion"))
        else:
            entries[n] = dataclasses.replace(entries[n], kind="personaje", notes=note)
    return entries


def characters(record, until, limit=40):
    """Los personajes de la serie hasta el volumen until, los que más salen primero: [CanonEntry]. Los de tomos
    posteriores no salen, ni lo que sus notas cuentan."""
    found = [e for e in build_canon(record, until).entries if e.kind == "personaje"]
    return sorted(found, key=lambda e: (not e.notes, -e.count))[:limit]
