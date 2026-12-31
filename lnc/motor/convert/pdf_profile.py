"""Márgenes e interlineado del cuerpo para reconstruir los párrafos del PDF."""

from collections import Counter
from dataclasses import dataclass

from .markup import SCENE_BREAK
from .pdf_paragraphs import DIALOGUE_OPEN, SENTENCE_END


@dataclass
class PageProfile:
    left: float
    right: float
    split: float
    wide_spacing: set[int]
    hang: float | None = None  # sangría francesa: x de las líneas que siguen el párrafo; más a la izquierda, abre
    indent: float = 0.0        # desde cuánto a la derecha del margen una línea va sangrada; 0: 0,8 del cuerpo


def _margin(counts, right, repeated=False):
    """Busca el borde exterior con varias filas alineadas, con un punto de holgura."""
    if not counts:
        return None
    positions = sorted(counts, reverse=right)
    support = max(2, max(counts.values()) * 0.15)
    # Un margen deja casi todo el texto dentro: en Kage 6, sin justificar, las réplicas cortas («─Ah...») acaban
    # todas en el mismo x y pasaban por margen derecho con las líneas largas por fuera
    outside, limit = 0, max(2, sum(counts.values()) * 0.15)
    for x in positions:
        if counts[x] + max(counts[x - 1], counts[x + 1]) >= support:
            return x
        outside += counts[x]
        if outside > limit:
            break
    if repeated:
        return None
    # Sin un borde repetido (composición sin justificar), usa el extremo robusto.
    skip = int(sum(counts.values()) * 0.10)
    for x in positions:
        skip -= counts[x]
        if skip < 0:
            return x


def _gap_counts(gaps):
    return Counter(round(g * 2) / 2 for g in gaps if g)


def _spacing(counts, indent_style):
    gap, top = counts.most_common(1)[0]
    split = gap * 1.3
    if not indent_style:
        # Rendatsu: 19 pt entre líneas y 22 entre párrafos. Re Zero: 12,4 y 12,6 son el mismo paso.
        common = {g for g, count in counts.items() if count >= top * 0.25}
        steps = sorted(g for g in common if g - 0.5 not in common)
        if len(steps) >= 2 and steps[0] * 1.08 <= steps[1] < steps[0] * 1.3:
            gap, split = steps[0], (steps[0] + steps[1]) / 2
        elif len(steps) >= 2 and steps[0] < gap:
            # Oukoku 2: líneas a 21 y párrafos a 29, más común el de párrafo (muchos de una línea): el paso de
            # línea es el menor frecuente, y el corte, entre los dos
            gap, split = steps[0], min(steps[0] * 1.3, (steps[0] + steps[1]) / 2)
    return gap, split


def _wide_spacing(rows, gaps, gap, right, body):
    """Dos pasos seguidos más anchos pueden ser el interlineado de una carta, si sus líneas llegan al margen:
    en Re Zero 4 son párrafos de una línea separados por aire, y el aire sí los separa."""
    spaced = set()
    start = 0
    for end, dy in enumerate(gaps + [0]):
        if end < len(gaps) and abs(dy - gaps[start]) <= max(0.5, gaps[start] * 0.04):
            continue
        full = sum(r.x1 >= right - body * 0.5 for r in rows[start:end])
        if end - start >= 2 and gaps[start] >= gap * 1.3 and full * 3 >= (end - start) * 2:
            spaced.update(id(r) for r in rows[start + 1:end + 1])
        start = end
    return spaced


def _document_profile(pages, body, inside_pages, toc_pages):
    """Usa márgenes por paridad cuando una página no aporta varias líneas en el mismo borde."""
    edges = [(Counter(), Counter()), (Counter(), Counter())]
    page_edges, page_gaps = [], []
    all_gaps = Counter()
    for i, (rows, inside) in enumerate(zip(pages, inside_pages)):
        normal = {id(r) for r in rows if i not in toc_pages and abs(r.size - body) < 0.5
                  and not r.heading and id(r) not in inside and r.text and not SCENE_BREAK.fullmatch(r.text)}
        left = Counter(round(r.x0) for r in rows if id(r) in normal and not r.cap_inset and not r.drop_cap)
        right = Counter(round(r.x1) for r in rows if id(r) in normal)
        edges[i % 2][0].update(left)
        edges[i % 2][1].update(right)
        page_edges.append((left, right))
        gaps = [b.y - a.y if id(a) in normal and id(b) in normal and 0 < b.y - a.y < body * 3 else 0
                for a, b in zip(rows, rows[1:])]
        counts = _gap_counts(gaps)
        all_gaps.update(counts)
        page_gaps.append((gaps, counts))

    margins = [(_margin(left, False), _margin(right, True)) for left, right in edges]
    measures, indents, total, offsets = [], 0, 0, Counter()
    for i, (rows, (left, right)) in enumerate(zip(pages, page_edges)):
        bounds = []
        for side, counts in enumerate((left, right)):
            x = _margin(counts, right=bool(side), repeated=True)
            if x is None:
                x = margins[i % 2][side]
            if x is None:
                x = margins[1 - i % 2][side]
            if x is None:
                values = (r.x1 if side else r.x0 for r in rows if not r.heading)
                x = (max if side else min)(values, default=0)
            bounds.append(x)
        measures.append(bounds)
        total += sum(left.values())
        indents += sum(count for x, count in left.items() if x > bounds[0] + body * 0.8)
        offsets.update({x - round(bounds[0]): count for x, count in left.items()})

    # Sangría pequeña (0,4 em): un paso fijo a la derecha del margen, el único entre 0,25 y 0,8 del cuerpo, en
    # bastantes líneas y sin otra sangría mayor; si no, la de siempre
    small = [(count, d) for d, count in offsets.items() if body * 0.25 < d <= body * 0.8]
    indent = 0.0
    if small and not indents:
        count, d = max(small)
        if count >= max(5, total * 0.05) and count >= 0.7 * sum(c for c, _ in small):
            indent, indents = d * 0.6, count
    hang = _hanging(pages, measures, body, inside_pages, toc_pages)
    indent_style = indents > total * 0.05 or bool(hang)
    default = _spacing(all_gaps, indent_style) if all_gaps else (body * 1.2, body * 1.56)
    profiles = []
    for rows, (left, right), (gaps, counts) in zip(pages, measures, page_gaps):
        # Solo una página con otro interlineado (carta, flashback) usa el suyo. Su menor paso frecuente es el de línea:
        # en Re Zero 2 las páginas de párrafos cortos repiten más el paso de párrafo (24) que el de línea (17)
        top = max(counts.values(), default=0)
        line = min((g for g, c in counts.items() if c >= max(2, top * 0.25)), default=None)
        local = line is not None and abs(line - default[0]) > default[0] * 0.15
        gap, split = _spacing(counts, indent_style) if local else default
        profiles.append(PageProfile(left, right, split, _wide_spacing(rows, gaps, gap, right, body),
                                    hang[len(profiles) % 2] if hang else None, indent))
    return profiles, indent_style


def _hanging(pages, measures, body, inside_pages, toc_pages):
    """Sangría francesa (glosarios, listas, documentos de Word): la primera línea sale al margen y las demás van
    sangradas. Tras una línea llena que no acaba la frase sigue casi siempre una sangrada; en un libro con sangría,
    una al margen. La que acaba la frase vota medio: tras ella puede venir un párrafo sangrado de los de siempre.
    Devuelve el x de las líneas sangradas en páginas pares e impares, o None."""
    after_full = [Counter(), Counter()]
    votes, unfinished = Counter(), Counter()
    for i, (rows, inside, (left, right)) in enumerate(zip(pages, inside_pages, measures)):
        if i in toc_pages:
            continue
        normal = [r for r in rows if abs(r.size - body) < 0.5 and not r.heading and id(r) not in inside
                  and r.text and not SCENE_BREAK.fullmatch(r.text) and not r.cap_inset and not r.drop_cap]
        for a, b in zip(normal, normal[1:]):
            # una réplica («—Sí, señor.») abre su propio párrafo: no dice nada de las líneas que siguen la frase
            if 0 < b.y - a.y < body * 3 and a.x1 >= right - body and not b.text.startswith(DIALOGUE_OPEN):
                inner = b.x0 > left + body * 0.8
                ended = bool(SENTENCE_END.search(a.text))
                votes[inner] += 0.5 if ended else 1
                unfinished[inner] += not ended
                if inner:
                    after_full[i % 2][round(b.x0)] += 1
    # Un documento corto no junta diez votos: bastan seis líneas a mitad de frase si ninguna vuelve al margen. En un libro con
    # la sangría de siempre, volver al margen es lo que hacen casi todas
    clear = votes[True] >= 10 or unfinished[True] >= 6 and not unfinished[False]
    if not clear or votes[True] < 0.6 * (votes[True] + votes[False]):
        return None
    xs = [c.most_common(1)[0][0] if c else None for c in after_full]
    return (xs[0] if xs[0] is not None else xs[1], xs[1] if xs[1] is not None else xs[0])


def _column_profile(rows, body, fallback):
    """Calibra las fichas de Farming Life 2 con el margen de su propia columna."""
    normal = [r for r in rows if not r.heading and abs(r.size - body) < 0.5] or rows
    left = _margin(Counter(round(r.x0) for r in normal if not r.cap_inset), False)
    right = _margin(Counter(round(r.x1) for r in normal), True)
    gaps = [b.y - a.y if 0 < b.y - a.y < 3 * body else 0 for a, b in zip(rows, rows[1:])]
    counts = _gap_counts(gaps)
    # Farming Life 2: entre fichas (29 pt) se repite más que entre líneas (21), como en Re Zero 2, así que el paso
    # de línea es el menor frecuente. El perfil de la página no sirve: sale de las dos columnas intercaladas.
    top = max(counts.values(), default=0)
    gap = min((g for g, c in counts.items() if c >= max(2, top * 0.25)), default=None)
    split = gap * 1.3 if gap else fallback.split
    gap = gap or body * 1.2
    right = right if right is not None else max(r.x1 for r in rows)
    return PageProfile(left if left is not None else min(r.x0 for r in rows), right, split,
                       _wide_spacing(rows, gaps, gap, right, body))
