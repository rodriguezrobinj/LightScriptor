"""Qué página del resultado es cada una del original, aunque sobren, falten, se dividan o se unan."""
from collections import Counter
from difflib import SequenceMatcher

from .ink import similarity
from .sheet import thumbnail

SAME = 0.275         # parecido desde el que dos páginas pueden ser la misma
GAP = 60_000         # pares de páginas que se comparan entre dos páginas ya emparejadas
MOST = 0.6           # parte del texto de una página sin pareja que ha de estar en otra para ser un trozo suyo


class Aligner:
    """Empareja las páginas de dos libros. docs: los PDF abiertos, para mirar las que no tienen texto."""

    def __init__(self, left, right, docs):
        self.a, self.b, self.docs = left, right, docs
        self.bags = [[Counter(s.words) for s in side] for side in (left, right)]

    def thumb(self, side, n):
        return thumbnail((self.a, self.b)[side][n], self.docs[side][n])

    def alike(self, i, j):
        """Parecido de 0 a 1. Con texto en las dos, por sus palabras; si no (escaneos, láminas), por la imagen reducida."""
        a, b = self.a[i], self.b[j]
        if a.blank or b.blank:
            return 1.0 if a.blank and b.blank else 0.0
        if a.words and b.words:
            return 2 * (self.bags[0][i] & self.bags[1][j]).total() / (len(a.words) + len(b.words))
        if {p.digest for p in a.images} & {p.digest for p in b.images}:
            return 1.0
        return similarity(self.thumb(0, i), self.thumb(1, j)) / 100

    def pairs(self):
        """[(i | None, j | None)] sin cruzarlas. Primero las idénticas; en los huecos, el emparejamiento que más suma."""
        keys = [[(tuple(s.words) if s.words else ("img", *(p.digest for p in s.images)) if s.images else ("blank", s.blank, n))
                 for n, s in enumerate(side)] for side in (self.a, self.b)]
        count = [Counter(k) for k in keys]
        marks = [[k if count[0][k] == count[1][k] == 1 else (side, n) for n, k in enumerate(ks)] for side, ks in enumerate(keys)]
        out, i, j = [], 0, 0
        for block in SequenceMatcher(None, *marks, autojunk=False).get_matching_blocks():
            out += self.gap(i, block.a, j, block.b)
            out += [(block.a + n, block.b + n) for n in range(block.size)]
            i, j = block.a + block.size, block.b + block.size
        return out

    def gap(self, i1, i2, j1, j2):
        n, m = i2 - i1, j2 - j1
        if not n or not m:
            return [(i, None) for i in range(i1, i2)] + [(None, j) for j in range(j1, j2)]
        if n * m > GAP:  # sin nada idéntico en cientos de páginas: solo se miran las que caen cerca en proporción
            wide = max(20, GAP // max(n, m) // 2)
        else:
            wide = m
        like = []
        for i in range(n):
            near = round(i * m / n)
            like.append({j: v for j in range(max(0, near - wide), min(m, near + wide + 1))
                         if (v := self.alike(i1 + i, j1 + j)) >= SAME})
        if n == m == 1:  # la única que queda entre dos seguras: es ella aunque haya cambiado, si se parece en algo
            sure = like[0] or self.alike(i1, j1) > 0 or self.a[i1].blank == self.b[j1].blank
            return [(i1, j1)] if sure else [(i1, None), (None, j1)]
        best = [[0.0] * (m + 1) for _ in range(n + 1)]
        for i in range(n - 1, -1, -1):
            for j in range(m - 1, -1, -1):
                pair = best[i + 1][j + 1] + like[i][j] if j in like[i] else -1
                best[i][j] = max(pair, best[i + 1][j], best[i][j + 1])
        out, i, j = [], 0, 0
        while i < n and j < m:
            if j in like[i] and best[i][j] == best[i + 1][j + 1] + like[i][j]:
                out.append((i1 + i, j1 + j))
                i, j = i + 1, j + 1
            elif best[i][j] == best[i + 1][j]:
                out.append((i1 + i, None))
                i += 1
            else:
                out.append((None, j1 + j))
                j += 1
        return out + [(k, None) for k in range(i1 + i, i2)] + [(None, k) for k in range(j1 + j, j2)]

    def halves(self, wide, first, second):
        """¿La hoja apaisada wide (lado, página), sin texto, es first y second juntas? Una doble página partida en dos."""
        side, n = wide
        sheet, parts = (self.a, self.b)[side][n], [(self.b, self.a)[side][k] for k in (first, second)]
        if sheet.words or any(p.words or p.blank for p in parts) or sheet.size[0] < 1.2 * sheet.size[1]:
            return False
        if any(p.size[0] > p.size[1] for p in parts):
            return False
        from . import ink
        whole = ink._draw(self.docs[side][n], ink.WIDTH)
        middle = whole.width // 2
        for piece, k in (((0, 0, middle, whole.height), first), ((middle, 0, whole.width, whole.height), second)):
            half = whole.crop(piece).convert("L").resize((24, 24))
            other = ink._draw(self.docs[1 - side][k], ink.WIDTH, True).resize((24, 24))
            if similarity(half.convert("RGB"), other.convert("RGB")) < 70:
                return False
        return True


def spreads(pairs, into, out, aligner):
    """Las páginas sin pareja cuyo texto está en otra son trozos suyos, no páginas que faltan o sobran. Devuelve
    [(izquierdas, derechas)] en el orden de pairs; la primera de cada lado es la pareja principal. into[j][i] y
    out[i][j]: palabras de la página i que están en la j."""
    rows = [([i] if i is not None else [], [j] if j is not None else []) for i, j in pairs]
    for side in (1, 0):  # primero lo que sobra en el resultado (páginas divididas); luego lo que falta (unidas)
        sheets = (aligner.a, aligner.b)[side]
        home = {n: row for row in rows for n in row[1 - side]}
        for row in list(rows):
            if row[1 - side] or len(row[side]) != 1:
                continue
            n = row[side][0]
            found = (out, into)[side][n]
            if sheets[n].words and found.total() >= MOST * len(sheets[n].words):
                main = home[found.most_common(1)[0][0]]
                main[side].append(n)
                rows.remove(row)
            elif not sheets[n].words and not sheets[n].blank:
                for near in (n - 1, n + 1):  # la otra mitad de una doble página
                    whole = next((r for r in rows if r[side] == [near] and len(r[1 - side]) == 1), None)
                    if whole and aligner.halves((1 - side, whole[1 - side][0]), *sorted((n, near))):
                        whole[side].append(n)
                        rows.remove(row)
                        break
    return rows
