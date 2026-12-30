"""Compara dos ediciones por sus elementos y da una nota por aspecto, con su fórmula, su cobertura y su confianza. Lo que
un formato no fija se dice que no se puede medir, nunca se puntúa."""
from bisect import bisect_right
from collections import Counter
from dataclasses import asdict, dataclass, field
import html
import json

from lnc.motor.artwork import phash_distance

from .elements import NAMES
from .sequence import changes, equal_runs, tokens

KINDS = {"omitido": "Omitido", "añadido": "Añadido", "duplicado": "Duplicado", "movido": "Desplazado", "dividido": "Dividido",
         "fusionado": "Fusionado", "cambiado": "Texto cambiado", "tipo": "Otra estructura", "formato": "Énfasis distinto"}
GRAVE = ("omitido", "cambiado", "duplicado")
SAME_PICTURE = 12    # bits de phash_distance
REPEATED = 8         # palabras desde las que un añadido que ya estaba cuenta como duplicado


@dataclass
class Difference:
    kind: str
    text: str
    left: str = ""       # dónde está en el original
    right: str = ""      # y en el resultado
    page: int = 0        # página del original, o del resultado si solo está allí
    left_id: str = ""
    right_id: str = ""
    detail: str = ""

    @property
    def title(self):
        return KINDS[self.kind]


@dataclass
class Score:
    """value: 0-100, o None si no se puede medir (y reason dice por qué). coverage: qué parte del libro se midió."""
    name: str
    value: float | None
    formula: str
    coverage: float = 0.0
    confidence: str = ""
    reason: str = ""


@dataclass
class Comparison:
    left: dict
    right: dict
    scores: list
    differences: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    @property
    def lost(self):
        return [d for d in self.differences if d.kind in ("omitido", "cambiado")]


def _short(text, limit=220):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


class _Side:
    """Las palabras de una edición con el elemento de cada una."""

    def __init__(self, elements):
        self.elements = [e for e in elements if e.kind not in ("image", "break")]
        self.words, self.starts = [], []
        for e in self.elements:
            self.starts.append(len(self.words))
            self.words += tokens(e.text)

    def at(self, word):
        n = bisect_right(self.starts, word) - 1
        return n

    def covered(self, span):
        """Elementos que toca el tramo de palabras span."""
        return range(self.at(span[0]), self.at(span[1] - 1) + 1) if span[1] > span[0] else range(0)


def _ratio(part, total):
    return 100 * part / total if total else None


def _pictures(left, right):
    """Empareja las imágenes por su huella, sin repetir. Devuelve (parejas, sin pareja a la izquierda, a la derecha)."""
    free, pairs, lost = list(range(len(right))), [], []
    for i, e in enumerate(left):
        def distance(j, e=e):
            other = right[j].picture
            if e.picture.startswith("sha:") or other.startswith("sha:"):
                return 0 if e.picture == other else 999
            return phash_distance(e.picture, other)
        near = min(free, key=lambda j: (distance(j), abs(j - i)), default=None)
        if near is not None and distance(near) <= SAME_PICTURE:
            pairs.append((i, near))
            free.remove(near)
        else:
            lost.append(i)
    return pairs, lost, free


def _increasing(values):
    """Largo de la subsecuencia creciente más larga: cuántos siguen en su orden."""
    tails = []
    for v in values:
        at = bisect_right(tails, v)
        tails[at:at + 1] = [v]
    return len(tails)


def _text(a, b, out):
    """Recorre las diferencias de texto. Devuelve cuántas palabras del original faltan."""
    known = {}
    for i, e in enumerate(a.elements):
        words = tuple(a.words[a.starts[i]:a.starts[i] + REPEATED])
        if len(words) == REPEATED:
            known.setdefault(words, e)
    lost = 0
    for c in changes(a.words, b.words):
        old, new = " ".join(a.words[slice(*c.a)]), " ".join(b.words[slice(*c.b)])
        x = a.elements[a.at(c.a[0])] if old else None
        y = b.elements[b.at(c.b[0])] if new else None
        kind = {"falta": "omitido", "añadido": "añadido", "cambiado": "cambiado", "movido": "movido"}[c.kind]
        if c.kind != "movido":
            lost += c.a[1] - c.a[0]
        if kind == "añadido" and tuple(b.words[c.b[0]:c.b[0] + REPEATED]) in known:
            kind = "duplicado"
        out.append(Difference(kind, _short(old or new), x.where if x else "", y.where if y else "", (x or y).page,
                              x.uid if x else "", y.uid if y else "", f"→ {_short(new)}" if kind == "cambiado" else ""))
    return lost


def _shape(a, b, out):
    """Divisiones, fusiones y cambios de tipo entre elementos que comparten texto. Devuelve los que conservan su forma."""
    to, back = {}, {}
    for i, j, n in equal_runs(a.words, b.words):
        while n:  # por tramos que no salen de un elemento en ninguno de los dos lados
            x, y = a.at(i), b.at(j)
            ends = [side.starts[k + 1] if k + 1 < len(side.starts) else len(side.words) for side, k in ((a, x), (b, y))]
            step = min(n, ends[0] - i, ends[1] - j)
            to.setdefault(x, Counter())[y] += step
            back.setdefault(y, Counter())[x] += step
            i, j, n = i + step, j + step, n - step
    same = 0
    for x, found in to.items():
        e, parts = a.elements[x], [y for y, n in found.items() if n >= 3 or n == found.total()]
        if len(parts) > 1:
            out.append(Difference("dividido", _short(e.text), e.where, b.elements[parts[0]].where, e.page, e.uid,
                                  b.elements[parts[0]].uid, f"En {len(parts)} partes"))
            continue
        y = parts[0] if parts else max(found, key=found.get)
        other = b.elements[y]
        if (e.kind == "heading") != (other.kind == "heading") or "table" in (e.kind, other.kind) and e.kind != other.kind:
            out.append(Difference("tipo", _short(e.text), e.where, other.where, e.page, e.uid, other.uid,
                                  f"{NAMES[e.kind]} → {NAMES[other.kind]}"))
        elif len([x for x, n in back[y].items() if n >= 3]) <= 1:
            same += 1
    for y, found in back.items():
        parts = [x for x, n in found.items() if n >= 3]
        if len(parts) > 1:
            e, other = a.elements[parts[0]], b.elements[y]
            out.append(Difference("fusionado", _short(other.text), e.where, other.where, e.page, e.uid, other.uid,
                                  f"Une {len(parts)} partes"))
    return same


def compare(left, right, left_info=None, right_info=None):
    """Comparison de dos listas de Element."""
    a, b, found = _Side(left), _Side(right), []
    info = left_info or {}, right_info or {}
    lost = _text(a, b, found) if a.words and b.words else len(a.words)
    kept = _shape(a, b, found) if a.words and b.words else 0
    scores = [Score("Contenido", _ratio(len(a.words) - lost, len(a.words)) if a.words and b.words else None,
                    "palabras del original presentes en el resultado ÷ palabras del original", 1.0 if a.words else 0.0,
                    "Alta" if a.words and b.words else "", "" if a.words and b.words else "Una edición no tiene texto que leer."),
              Score("Estructura", _ratio(kept, len(a.elements)) if a.words and b.words else None,
                    "títulos, párrafos, notas y tablas que siguen enteros y del mismo tipo ÷ los del original",
                    1.0 if a.elements else 0.0, "Media" if "pdf" in (info[0].get("format"), info[1].get("format")) else "Alta",
                    "" if a.words and b.words else "Una edición no tiene texto que leer.")]
    marked = [Counter(w for e in side.elements if e.kind != "heading" for w in e.marked) for side in (a, b)]
    if any(marked):
        shared, total = (marked[0] & marked[1]).total(), max(m.total() for m in marked)
        scores.append(Score("Tipografía", _ratio(shared, total),
                            "palabras en cursiva o negrita en las dos ediciones ÷ las de la edición que más tiene",
                            marked[0].total() / max(1, len(a.words)), "Media"))
        gone = marked[0] - marked[1]
        if gone:
            found.append(Difference("formato", _short(", ".join(w for w, _ in gone.most_common(25))),
                                    detail=f"{gone.total()} palabras pierden la cursiva o la negrita"))
    else:
        scores.append(Score("Tipografía", None, "palabras en cursiva o negrita en las dos ediciones ÷ las de la edición que "
                            "más tiene", reason="Ninguna edición tiene cursivas ni negritas."))
    pictures = [[e for e in side if e.kind == "image"] for side in (left, right)]
    pairs, gone, new = _pictures(*pictures)
    for side, rows, kind in ((0, gone, "omitido"), (1, new, "añadido")):
        for n in rows:
            e = pictures[side][n]
            found.append(Difference(kind, f"Imagen de {e.size[0]} × {e.size[1]} px", *((e.where, "") if not side else ("", e.where)),
                                    e.page, *((e.uid, "") if not side else ("", e.uid))))
    if pictures[0]:
        order = _increasing([j for _, j in pairs])
        scores.append(Score("Imágenes", _ratio(order, max(map(len, pictures))),
                            "imágenes iguales y en el mismo orden ÷ las de la edición que más tiene", 1.0, "Media"))
    else:
        scores.append(Score("Imágenes", None, "imágenes iguales y en el mismo orden ÷ las de la edición que más tiene",
                            reason="El original no tiene imágenes."))
    order = list(KINDS)
    found.sort(key=lambda d: (d.kind not in GRAVE, d.page, order.index(d.kind)))
    return Comparison(*info, scores, found)


def paged_scores(report):
    """Márgenes y distribución, de la comparación de dos ediciones con páginas (fidelity.audit)."""
    pairs = [p for p in report.pages if p.left and p.right]
    total = sum(p.left is not None for p in report.pages)
    if not pairs:
        return unpaged("Ninguna página tiene pareja.")
    steady = sum(p.shift == (0, 0) and not any(f.startswith("Hoja") for f in p.facts) for p in pairs)
    return [Score("Márgenes", _ratio(steady, len(pairs)), "páginas emparejadas con la misma hoja y la mancha en su sitio ÷ "
                  "páginas emparejadas", len(pairs) / max(1, total), "Media"),
            Score("Distribución", _ratio(sum(not any(f.startswith("Texto movido") for f in p.facts) for p in pairs), total),
                  "páginas del original que conservan su texto en una página pareja ÷ páginas del original", 1.0, "Media")]


def unpaged(reason):
    return [Score(name, None, formula, reason=reason) for name, formula in (
        ("Márgenes", "páginas emparejadas con la misma hoja y la mancha en su sitio ÷ páginas emparejadas"),
        ("Distribución", "páginas del original que conservan su texto en una página pareja ÷ páginas del original"))]


def export(result, path):
    """Guarda la comparación en .json o en una página .html que se lee sin la app."""
    if str(path).lower().endswith(".json"):
        text = json.dumps({"format": "lightscriptor-comparison-1", **asdict(result)}, ensure_ascii=False, indent=1)
    else:
        def row(cells, tag="td"):
            return "<tr>" + "".join(f"<{tag}>{html.escape(str(c))}</{tag}>" for c in cells) + "</tr>"
        title = f"{result.left.get('name', 'Original')} → {result.right.get('name', 'Resultado')}"
        text = (f'<!doctype html><html lang="es"><head><meta charset="utf-8"><title>{html.escape(title)}</title><style>'
                'body{font:15px/1.45 "Segoe UI",sans-serif;margin:24px;color:#222}table{border-collapse:collapse;width:100%;'
                'margin:0 0 24px}th,td{border-bottom:1px solid #ddd;padding:6px 8px;text-align:left;vertical-align:top}'
                f'th{{background:#f3f3f3}}</style></head><body><h1>Comparación de ediciones</h1><p>{html.escape(title)}</p>'
                + "".join(f"<p>{html.escape(n)}</p>" for n in result.notes)
                + "<table>" + row(("Aspecto", "Nota", "Cobertura", "Confianza", "Fórmula"), "th")
                + "".join(row((s.name, "No medible" if s.value is None else f"{s.value:.1f}",
                               s.reason if s.value is None else f"{100 * s.coverage:.0f} %", s.confidence, s.formula))
                          for s in result.scores) + "</table><table>"
                + row(("Diferencia", "Original", "Resultado", "Texto", "Detalle"), "th")
                + "".join(row((d.title, d.left, d.right, d.text, d.detail)) for d in result.differences)
                + "</table></body></html>")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
