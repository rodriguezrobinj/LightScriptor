"""Diferencias entre dos secuencias de palabras. difflib es cuadrático con un libro entero: aquí se ancla en grupos de
palabras que salen una sola vez en cada lado y difflib solo mira los huecos."""
import re
import unicodedata
from bisect import bisect_left
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from typing import NamedTuple

WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7a3\uf900-\ufaff]")
GRAM = 5
GAP = 4_000_000  # casillas (n × m) que difflib puede mirar en un hueco; por encima cuenta como cambiado entero


class Change(NamedTuple):
    """kind: «falta», «añadido», «cambiado» o «movido». a y b: tramos [inicio, fin) de cada lado."""
    kind: str
    a: tuple
    b: tuple


def tokens(text):
    """Las palabras de text, comparables: sin mayúsculas ni ligaduras; el japonés, el chino y el coreano (que también se parte
    a media palabra), letra a letra."""
    out = []
    for m in WORD.finditer(unicodedata.normalize("NFKC", text).replace("\xad", "")):
        word = m[0].casefold()
        out.extend(re.findall(CJK.pattern + "|" + CJK.pattern.replace("[", "[^") + "+", word)
                   if CJK.search(word) else (word,))
    return out


def _once(seq):
    grams = [tuple(seq[i:i + GRAM]) for i in range(len(seq) - GRAM + 1)]
    count = Counter(grams)
    return {g: i for i, g in enumerate(grams) if count[g] == 1}


def _anchors(a, b):
    """[(i, j)] crecientes en los dos lados: la subsecuencia más larga de los grupos únicos comunes."""
    left, right = _once(a), _once(b)
    pairs = sorted((i, right[g]) for g, i in left.items() if g in right)
    tails, links, back = [], [], [-1] * len(pairs)
    for n, (_, j) in enumerate(pairs):
        at = bisect_left(tails, j)
        back[n] = links[at - 1] if at else -1
        if at == len(tails):
            tails.append(j)
            links.append(n)
        else:
            tails[at], links[at] = j, n
    out, n = [], links[-1] if links else -1
    while n >= 0:
        out.append(pairs[n])
        n = back[n]
    return out[::-1]


def opcodes(a, b):
    """[(i1, i2, j1, j2)] de los tramos distintos."""
    out, i, j = [], 0, 0
    for x, y in [*_anchors(a, b), (len(a), len(b))]:
        if x < i or y < j:  # dentro del tramo igual que ya se extendió
            continue
        if x > i or y > j:
            if (x - i) * (y - j) > GAP:
                out.append((i, x, j, y))
            else:
                gap = SequenceMatcher(None, a[i:x], b[j:y], autojunk=False)
                out += [(i + p, i + q, j + r, j + s) for tag, p, q, r, s in gap.get_opcodes() if tag != "equal"]
        while x < len(a) and y < len(b) and a[x] == b[y]:
            x, y = x + 1, y + 1
        i, j = x, y
    merged = []
    for op in out:  # dos huecos seguidos son el mismo cambio
        if merged and merged[-1][1] == op[0] and merged[-1][3] == op[2]:
            merged[-1] = (merged[-1][0], op[1], merged[-1][2], op[3])
        else:
            merged.append(op)
    return merged


def changes(a, b, moved=4, ops=None):
    """[Change] entre dos listas de palabras. Un tramo de moved palabras o más que falta en un sitio y aparece en otro
    es «movido», no una pérdida. ops: opcodes(a, b), si ya se sabe."""
    ops = opcodes(a, b) if ops is None else ops
    extra = defaultdict(list)
    for n, (_, _, j1, j2) in enumerate(ops):
        if j2 - j1 >= moved:
            extra[tuple(b[j1:j2])].append(n)
    taken, pairs = set(), {}
    for n, (i1, i2, _, _) in enumerate(ops):
        if i2 - i1 >= moved:
            for m in extra.get(tuple(a[i1:i2]), ()):
                if m != n and m not in taken:
                    pairs[n] = m
                    taken.add(m)
                    break
    out = []
    for n, (i1, i2, j1, j2) in enumerate(ops):
        gone, new = i2 > i1 and n not in pairs, j2 > j1 and n not in taken
        if n in pairs:
            out.append(Change("movido", (i1, i2), tuple(ops[pairs[n]][2:])))
        if gone or new:
            out.append(Change("cambiado" if gone and new else "falta" if gone else "añadido",
                              (i1, i2) if gone else (i1, i1), (j1, j2) if new else (j1, j1)))
    return out


def equal_runs(a, b, moved=4, ops=None):
    """[(i, j, n)]: n palabras iguales desde a[i] y b[j], también las que cambiaron de sitio."""
    ops = opcodes(a, b) if ops is None else ops
    out, i, j = [], 0, 0
    for i1, i2, j1, j2 in [*ops, (len(a), len(a), len(b), len(b))]:
        if i1 > i:
            out.append((i, j, i1 - i))
        i, j = i2, j2
    return out + [(c.a[0], c.b[0], c.a[1] - c.a[0]) for c in changes(a, b, moved, ops) if c.kind == "movido"]
