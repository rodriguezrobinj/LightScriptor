"""La identidad de cada párrafo del libro. Dos «—¿Eh?» son dos apariciones: cada una con su id, su traducción y su historia.
El id nace de la clave del texto (key) y no cambia aunque el texto cambie o se mueva: el de la primera aparición de un texto es
su clave, que es lo que guardaban las versiones anteriores."""
import collections
import dataclasses

from .segments import key


@dataclasses.dataclass
class Place:
    """Una aparición. text: el original que se tradujo; now: el texto que tiene hoy el libro, si es otro (la traducción ya
    aplicada); doubt: no se supo cuál de varias iguales era."""
    id: str
    text: str
    chapter: str = ""
    before: str = ""  # claves de sus vecinos
    after: str = ""
    now: str = ""
    doubt: bool = False


def flat(text):
    return " ".join(text.split())


def fresh(text, taken, last=None):
    """Un id libre para una aparición nueva de text. last: {clave: último número dado}, para no volver a contarlos."""
    base = key(text)
    if base not in taken:
        return base
    n = (last or {}).get(base, 1) + 1
    while f"{base}-{n}" in taken:
        n += 1
    if last is not None:
        last[base] = n
    return f"{base}-{n}"


def align(old, units, translated=None, ordered=True):
    """Las apariciones de hoy. old: [Place] de la última vez, en orden; units: [(texto, capítulo)] del libro de hoy, en
    orden; translated: {id: traducción}, para reconocer un párrafo que ya se cambió por la suya. ordered: falso si old no
    está en el orden del libro; entonces no se busca por los vecinos.

    Se busca por el texto, luego por la traducción aplicada y por último por los vecinos (un original corregido). Entre
    varias iguales decide a quién tienen alrededor y en qué capítulo están, nunca solo el puesto; si aun así empatan y sus
    traducciones son distintas, la aparición queda en duda."""
    translated = translated or {}
    keys = [key(text) for text, _ in units]
    found, used = [None] * len(units), set()
    near = [(keys[n - 1] if n else "", keys[n + 1] if n + 1 < len(keys) else "") for n in range(len(keys))]
    now_key = {p.id: key(flat(p.now)) for p in old if p.now}
    done_key = now_key | {p.id: key(flat(translated[p.id])) for p in old if translated.get(p.id)}
    alias = {}  # clave del original o de su traducción -> una sola: los vecinos se reconocen también tras aplicar
    for p in old:
        mine = key(p.text)
        alias.setdefault(mine, mine)
        if p.id in done_key:
            alias.setdefault(done_key[p.id], mine)

    def same(a, b):
        return bool(a) and alias.get(a, a) == alias.get(b, b)

    def score(p, n):
        return (2 * same(p.before, near[n][0]) + 2 * same(p.after, near[n][1]) + (p.chapter == units[n][1]))

    def match(old_by_key, now_by_key, applied):
        for k, spots in now_by_key.items():
            places = [p for p in old_by_key.get(k, ()) if p.id not in used]
            if not places:
                continue
            if len(places) == 1 and len(spots) == 1:
                pairs = [(places[0], spots[0], False)]
            else:
                pairs = _best(places, spots, score, translated)
            for p, n, doubt in pairs:
                used.add(p.id)
                found[n] = Place(p.id, p.text, units[n][1], *near[n], now=units[n][0] if applied else "", doubt=p.doubt or doubt)

    def group(items):
        out = collections.defaultdict(list)
        for k, item in items:
            out[k].append(item)
        return out

    match(group((key(p.text), p) for p in old), group((k, n) for n, k in enumerate(keys)), False)
    # el mismo original con otros espacios: los de un EPUB japonés se guardaron sin su espacio ancho
    match(group((key(flat(p.text)), p) for p in old if p.id not in used),
          group((key(flat(units[n][0])), n) for n in range(len(units)) if found[n] is None), False)
    for applied in (now_key, done_key):  # lo que tenía puesto la última vez y, si no, su traducción de ahora
        rest = group((key(flat(units[n][0])), n) for n in range(len(units)) if found[n] is None)
        match(group((applied[p.id], p) for p in old if p.id in applied and p.id not in used), rest, True)

    # Un párrafo corregido en el libro: entre los dos mismos vecinos falta uno y sobra otro. Si estaba traducido, lo que
    # se corrigió es su traducción, no el original
    spot = {p.id: n for n, p in enumerate(old)}
    for n, (text, chapter) in enumerate(units) if ordered else ():
        if found[n] is None:
            left, right = found[n - 1] if n else None, found[n + 1] if n + 1 < len(units) else None
            at = spot.get(left.id, -2) + 1 if left else spot.get(right.id, -2) - 1 if right else -2
            gone = old[at] if 0 <= at < len(old) and old[at].id not in used else None
            sides = (not left or at and old[at - 1].id == left.id) and (
                not right or at + 1 < len(old) and old[at + 1].id == right.id)
            if gone is not None and sides and (left or right):
                used.add(gone.id)
                found[n] = Place(gone.id, gone.text if gone.now else text, chapter, *near[n], now=text if gone.now else "")
    taken, last = {p.id for p in old}, {}
    for n, (text, chapter) in enumerate(units):
        if found[n] is None:
            found[n] = Place(fresh(text, taken, last), text, chapter, *near[n])
            taken.add(found[n].id)
    return found


def _best(places, spots, score, translated):
    """Reparte apariciones iguales: [(place, puesto, en duda)], la pareja más clara primero."""
    if len(places) * len(spots) > 250_000:  # «* * *» no llega aquí; un «Sí.» repetido mil veces, por su orden
        return [(p, n, False) for p, n in zip(places, spots)]
    marks = sorted(((score(p, n), -abs(i - j), i, j) for i, p in enumerate(places) for j, n in enumerate(spots)), reverse=True)
    out, seen_p, seen_n = [], set(), set()
    top = collections.defaultdict(list)
    for mark, _, i, j in marks:
        top[j].append((mark, i))
    for mark, _, i, j in marks:
        if i in seen_p or j in seen_n:
            continue
        seen_p.add(i)
        seen_n.add(j)
        rivals = {translated.get(places[k].id, "") for m, k in top[j] if m == mark}
        moved = len(places) != len(spots) or mark < 4
        out.append((places[i], spots[j], moved and len(rivals) > 1))
    return out
