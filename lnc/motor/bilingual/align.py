"""Empareja los párrafos de un original y su traducción: primero los capítulos, por su número, y dentro de cada uno los párrafos, por su
largo (Gale y Church) y por lo que no cambia al traducir: cifras, preguntas, diálogos y términos del glosario."""
import collections
import math
import re
import statistics

# (cuántos del original, cuántos de la traducción): lo que cuesta de entrada, -ln de lo raro que es
MOVES = {(1, 1): .12, (1, 2): 2.6, (2, 1): 2.6, (1, 0): 4.2, (0, 1): 4.2, (1, 3): 4.6, (3, 1): 4.6, (2, 2): 4.8}
SPREAD = 6.8   # varianza del largo por letra (Gale y Church)
BAND = 16      # párrafos que se puede desviar de la diagonal; si el camino roza el borde, se busca otra vez con el doble
DIGITS = re.compile(r"\d+")
KANJI = {c: n for n, c in enumerate("〇一二三四五六七八九")}
KANJI_NUMBER = re.compile(r"第([〇一二三四五六七八九十百]+)")
NAME = re.compile(r"\b[A-ZÁÉÍÓÚÑ][\w’'-]{2,}")
WORD = re.compile(r"[^\W\d_]{4,}|[ァ-ヿー]{2,}|[一-鿿]{2,}")
SPEECH = re.compile(r"\s*[—–―\-«“\"「『〈]")
ASKS, CRIES = re.compile(r"[?？]"), re.compile(r"[!！]")


def chapter_number(title):
    """El número de un título de capítulo, también en cifras japonesas; None si no tiene."""
    if m := KANJI_NUMBER.search(title):
        total = here = 0
        for c in m[1]:
            if c in "十百":
                total += (here or 1) * (10 if c == "十" else 100)
                here = 0
            else:
                here = here * 10 + KANJI[c]
        return total + here
    m = DIGITS.search(title)
    return int(m[0]) if m else None


BEAM = 26       # lo que puede costar de más un camino a medias antes de dejarlo
GAIN = 5.5     # lo más que puede bajar un coste lo que casa: por debajo de eso no hace falta calcularlo


class _Side:
    def __init__(self, texts, headings, terms):
        self.sizes, self.headings, self.spans = [max(1, len("".join(t.split()))) for t in texts], headings, {}
        low = [t.casefold() for t in texts]
        words = collections.defaultdict(set)  # lo que es una palabra suelta se busca como palabra: miles de términos por miles de párrafos
        for n, term in enumerate(terms):
            words[term].add(n)
        plain = {t for t in words if WORD.fullmatch(t)}
        others = [t for t in words if t not in plain]
        self.facts = [({str(int(d)) for d in DIGITS.findall(t)}, bool(SPEECH.match(t)), bool(ASKS.search(t)), bool(CRIES.search(t)),
                       set().union(*(words[w] for w in (plain.intersection(WORD.findall(small)) | {t for t in others if t in small}))))
                      for t, small in zip(texts, low)]

    def span(self, i, n):
        """(largo, si hay un título, cifras, si empieza hablando, si pregunta, si exclama, términos) de n párrafos desde i."""
        found = self.spans.get((i, n))
        if found is None:
            facts = self.facts[i:i + n]
            found = self.spans[i, n] = (sum(self.sizes[i:i + n]), any(self.headings[i:i + n]), frozenset().union(*(f[0] for f in facts)),
                                        facts[0][1], any(f[2] for f in facts), any(f[3] for f in facts), frozenset().union(*(f[4] for f in facts)))
        return found


def _names(source, target):
    """Las palabras con mayúscula que salen iguales en los dos lados: casi siempre, nombres propios."""
    one, other = ({w for t, _ in side for w in NAME.findall(t)} for side in (source, target))
    return [(w.casefold(), w.casefold()) for w in sorted(one & other)]


def _lexicon(source, target, pairs):
    """[(palabra, su traducción)] que salen juntas una y otra vez en las parejas de una primera vuelta: el diccionario lo pone el libro."""
    ones = [(set(WORD.findall(source[i[0]][0].casefold())), set(WORD.findall(target[j[0]][0].casefold()))) for i, j, sure in pairs
            if len(i) == len(j) == 1 and sure > .5]
    left, right = (collections.Counter(w for row in ones for w in row[n]) for n in (0, 1))
    most = max(3, len(ones) // 20)  # una palabra de cada página no distingue un párrafo de otro
    together = collections.Counter((a, b) for one, other in ones for a in one if 3 <= left[a] <= most for b in other if 3 <= right[b] <= most)
    best = {}
    for (a, b), n in together.items():
        like = 2 * n / (left[a] + right[b])
        if n >= 3 and like >= .5 and like > best.get(a, ("", 0))[1]:
            best[a] = (b, like)
    return [(a, b) for a, (b, _) in best.items()]


def _cost(a, b, i, j, n, m, ratio):
    """Lo mal que casan los n párrafos desde i con los m desde j."""
    cost = MOVES[n, m]
    if not n or not m:
        return cost + (1.5 if (a.headings[i] if n else b.headings[j]) else 0)
    size, heading, digits, *marks, terms = a.span(i, n)
    size2, heading2, digits2, *marks2, terms2 = b.span(j, m)
    left = size * ratio
    cost += min((size2 - left) ** 2 / ((left + size2) * SPREAD * max(1, ratio)), 9)
    if heading != heading2:
        cost += 4
    if digits or digits2:
        cost += -1.5 if digits == digits2 else .6 * min(3, len(digits ^ digits2))
    for mine, theirs in zip(marks, marks2):
        cost += .8 if mine != theirs else -.3 if mine else 0
    if terms or terms2:
        cost += min(2, .7 * len(terms ^ terms2)) - min(3, 1.2 * len(terms & terms2))
    return cost


def _path(a, b, i0, i1, j0, j1, ratio, band=BAND):
    """[(n, m, coste)] del camino más barato por [i0, i1) × [j0, j1)."""
    n, m = i1 - i0, j1 - j0
    if not n or not m:
        return [(1, 0, MOVES[1, 0])] * n + [(0, 1, MOVES[0, 1])] * m
    band = max(band, abs(n - m) + 8)
    best = [{} for _ in range(n + 1)]
    best[0][0] = (0.0, None, 0.0)
    for i in range(n + 1):
        middle, row = i * m // n, best[i]
        for j in range(max(0, middle - band), min(m, middle + band) + 1):
            found = row.get(j)
            for x, y in MOVES:
                if (i >= x and j >= y and (before := best[i - x].get(j - y))
                        and (found is None or before[0] + MOVES[x, y] - GAIN < found[0])):
                    cost = _cost(a, b, i0 + i - x, j0 + j - y, x, y, ratio)
                    if found is None or before[0] + cost < found[0]:
                        found = (before[0] + cost, (x, y), cost)
            if found:
                row[j] = found
        if row and i < n:
            most = min(cell[0] for cell in row.values()) + BEAM
            best[i] = {j: cell for j, cell in row.items() if cell[0] <= most}
    out, i, j, edge = [], n, m, False
    while i or j:
        _, (x, y), cost = best[i][j]
        out.append((x, y, cost))
        i, j = i - x, j - y
        edge = edge or abs(j - i * m // n) >= band - 2
    return _path(a, b, i0, i1, j0, j1, ratio, band * 2) if edge and band < m else out[::-1]


def _chapters(a, b):
    """[(i, j)] de los títulos que son el mismo, en orden: por su número y, si casi ninguno tiene, por su posición."""
    left = [(n, chapter_number(t)) for n, (t, h) in enumerate(a) if h]
    right = [(n, chapter_number(t)) for n, (t, h) in enumerate(b) if h]
    # la subsecuencia común más larga de los números: un capítulo que falta no descoloca los demás
    table = [[0] * (len(right) + 1) for _ in range(len(left) + 1)]
    for x in range(len(left) - 1, -1, -1):
        for y in range(len(right) - 1, -1, -1):
            same = left[x][1] is not None and left[x][1] == right[y][1]
            table[x][y] = table[x + 1][y + 1] + 1 if same else max(table[x + 1][y], table[x][y + 1])
    out, x, y = [], 0, 0
    while x < len(left) and y < len(right):
        if left[x][1] is not None and left[x][1] == right[y][1]:
            out.append((left[x][0], right[y][0]))
            x, y = x + 1, y + 1
        elif table[x + 1][y] >= table[x][y + 1]:
            x += 1
        else:
            y += 1
    if len(out) * 2 < min(len(left), len(right)) and len(left) == len(right):
        return [(i, j) for (i, _), (j, _) in zip(left, right)]
    return out


def _skipped(side, other, i0, i1, j0, j1, ratio):
    """Desde qué párrafo de side falta en el otro lado: un capítulo sin pareja, si el otro lado no tiene sitio para él."""
    extra = [i for i in range(i0 + 1, i1) if side.headings[i]]
    if not extra or any(other.headings[j0 + 1:j1]):
        return i1
    there = sum(other.sizes[j0:j1])
    return min([*extra, i1], key=lambda cut: abs(sum(side.sizes[i0:cut]) * ratio - there))


def _all(a, b, cuts, ratio):
    out, i0, j0 = [], 0, 0
    for i1, j1 in cuts:
        i, j = i0, j0
        i2, j2 = _skipped(a, b, i0, i1, j0, j1, ratio), _skipped(b, a, j0, j1, i0, i1, 1 / ratio)
        for n, m, cost in _path(a, b, i0, i2, j0, j2, ratio) + _path(a, b, i2, i1, j2, j1, ratio):
            out.append((tuple(range(i, i + n)), tuple(range(j, j + m)), round(max(0, min(1, 1 - cost / 9)), 2) if n and m else 0))
            i, j = i + n, j + m
        i0, j0 = i1, j1
    return out


def _sides(source, target, terms):
    return (_Side([t for t, _ in side], [h for _, h in side], [pair[n] for pair in terms]) for n, side in enumerate((source, target)))


def align(source, target, glossary=()):
    """[(índices del original, índices de la traducción, confianza de 0 a 1)] en orden. source y target: [(texto, es título)]."""
    if not source or not target:
        return [((n,), (), 0) for n in range(len(source))] + [((), (n,), 0) for n in range(len(target))]
    terms = [(a.casefold(), b.casefold()) for a, b in glossary if a and b] + _names(source, target)
    a, b = _sides(source, target, terms)
    cuts = [*_chapters(source, target), (len(source), len(target))]
    ratio = sum(b.sizes) / sum(a.sizes)
    out = _all(a, b, cuts, ratio)
    # cuánto se alarga al traducir, de los párrafos que casan: un capítulo que falta o una nota añadida engañan al total
    alone = [b.sizes[j[0]] / a.sizes[i[0]] for i, j, _ in out if len(i) == len(j) == 1 and a.sizes[i[0]] > 15]
    learned = _lexicon(source, target, out)
    if learned or len(alone) >= 3 and abs(statistics.median(alone) / ratio - 1) > .05:
        a, b = _sides(source, target, terms + learned)
        out = _all(a, b, cuts, statistics.median(alone) if len(alone) >= 3 else ratio)
    return out
