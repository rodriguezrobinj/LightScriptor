"""Comparación de un texto conocido con el que da un motor.

Texto literal: solo se juntan los espacios. No se tocan cifras, signos, acentos ni mayúsculas, así que «no» perdido, «12» por
«21» o «él» por «el» cuentan como cambio. loose() es la única normalización, para CER y WER, y se dice cuándo se usa: NFKC,
minúsculas y sin signos."""
import difflib
import html
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

TAG = re.compile(r"<[^>]+>")
NOTE = re.compile(r'<span class="nota">((?:[^<]|<(?!/?span\b)|<span\b[^>]*>[^<]*</span>)*?)</span>')


def visible(markup):
    """Lo que se lee de un trozo de HTML. Propio, para no comprobar el motor con el motor."""
    return " ".join(html.unescape(TAG.sub("", re.sub(r"<br\b[^>]*>", " ", markup))).split())


def loose(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join("".join(c if c.isalnum() or c.isspace() else " " for c in text).split())


@dataclass
class Difference:
    truth: int = 0          # palabras de la fuente
    matched: int = 0        # las que salen iguales y en su sitio
    lost: list = field(default_factory=list)
    added: list = field(default_factory=list)
    moved: int = 0          # salen, pero en otro sitio
    duplicated: list = field(default_factory=list)  # tramos de la fuente que salen otra vez
    spaces: list = field(default_factory=list)      # mismas letras con los espacios mal puestos
    starts: tuple = (0, 0, 0)  # límites de párrafo: aciertos, de más, de menos
    wrong_starts: list = field(default_factory=list)

    @property
    def f1(self):
        hit, extra, missing = self.starts
        return 1.0 if not hit + extra + missing else 2 * hit / (2 * hit + extra + missing)


def _tokens(paragraphs):
    words, starts = [], []
    for text in paragraphs:
        parts = text.split()
        if parts:
            starts.append(len(words))
            words += parts
    return words, starts


def compare(truth, got):
    """truth y got: listas de párrafos en orden de lectura."""
    a, a_starts = _tokens(truth)
    b, b_starts = _tokens(got)
    out, place = Difference(truth=len(a)), {}
    lost, added = [], []
    for kind, i, j, k, m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if kind == "equal":
            out.matched += j - i
            place.update(zip(range(i, j), range(k, m)))
            continue
        if kind == "replace" and "".join(a[i:j]) == "".join(b[k:m]):
            out.spaces.append((" ".join(a[i:j]), " ".join(b[k:m])))
            offsets, at = {}, 0
            for n in range(k, m):
                offsets[at] = n
                at += len(b[n])
            at = 0
            for n in range(i, j):
                if at in offsets:
                    place[n] = offsets[at]
                at += len(a[n])
            out.matched += j - i
            continue
        lost.append((i, a[i:j]))
        added.append((k, b[k:m]))
    gone = Counter(w for _, words in lost for w in words)
    extra = Counter(w for _, words in added for w in words)
    out.moved = sum((gone & extra).values())
    source = " " + " ".join(a) + " "
    for _, words in added:
        if len(words) >= 4 and f" {' '.join(words)} " in source and not all(gone[w] for w in words):
            out.duplicated.append(" ".join(words))
    out.lost = [" ".join(words) for _, words in lost if words]
    out.added = [" ".join(words) for _, words in added if words]
    expected = {place.get(s) for s in a_starts[1:]}
    found = set(b_starts[1:])
    hit = len((expected - {None}) & found)
    out.starts = (hit, len(found) - hit, len(a_starts[1:]) - hit)
    back = {v: k for k, v in place.items()}
    for s in a_starts[1:]:
        if place.get(s) not in found:
            out.wrong_starts.append("unido: " + " ".join(a[max(0, s - 4):s]) + " ¶ " + " ".join(a[s:s + 4]))
    for s in b_starts[1:]:
        if back.get(s) not in a_starts:
            out.wrong_starts.append("partido: " + " ".join(b[max(0, s - 4):s]) + " | " + " ".join(b[s:s + 4]))
    return out


def judge(case, truth, got, *, min_recall=1.0, min_f1=1.0, name="texto", boundaries=True, order=True):
    """Apunta en el caso las comprobaciones de un texto. min_recall y min_f1: la tolerancia, que cada familia justifica."""
    d = compare(truth, got)
    lost = sum(len(t.split()) for t in d.lost)
    case.count("palabras recuperadas", d.matched, d.truth)
    case.count("palabras sin errores de espacio", d.truth - sum(len(t.split()) for t, _ in d.spaces), d.truth)
    extra = sum(len(t.split()) for t in d.added)
    case.count("palabras de más", extra, max(1, d.truth + extra))
    recall = d.matched / max(1, d.truth)
    really = lost - d.moved
    case.check(f"{name}: no falta nada", recall >= min_recall or really <= 0, "todas las palabras", "faltan: " + " / ".join(d.lost[:8]),
               critical=True)
    case.check(f"{name}: nada de más", not d.duplicated and extra - d.moved <= (1 - min_recall) * d.truth, "",
               "de más: " + " / ".join(d.added[:8]), critical=bool(d.duplicated))
    if order:
        case.check(f"{name}: orden de lectura", d.moved <= (1 - min_recall) * d.truth, "0 palabras movidas", f"{d.moved} palabras movidas")
    case.check(f"{name}: espacios", len(d.spaces) <= (1 - min_recall) * d.truth, " / ".join(a for a, _ in d.spaces[:5]),
               " / ".join(b for _, b in d.spaces[:5]))
    if boundaries:
        hit, more, less = d.starts
        case.count("límites de párrafo: precisión", hit, hit + more)
        case.count("límites de párrafo: exhaustividad", hit, hit + less)
        case.check(f"{name}: límites de párrafo", d.f1 >= min_f1, "F1 " + str(min_f1), f"F1 {d.f1:.3f}. " + " ‖ ".join(d.wrong_starts[:6]))
    return d


def edit_distance(a, b):
    """Levenshtein de dos secuencias."""
    if len(a) < len(b):
        a, b = b, a
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (x != y))
    return row[-1]


def error_rates(truth, got):
    """(errores de letra, letras, errores de palabra, palabras) con loose()."""
    a, b = loose(truth), loose(got)
    return (edit_distance(a.replace(" ", ""), b.replace(" ", "")), len(a.replace(" ", "")),
            edit_distance(a.split(), b.split()), len(a.split()))


def blocks_text(book):
    """Párrafos de un Book en orden, con los títulos: [(clase, texto)]. Las notas van aparte."""
    out, notes = [], []
    for b in book.blocks:
        if b.kind in ("p", "heading"):
            notes += [visible(m) for m in NOTE.findall(b.html)]
            text = visible(NOTE.sub("", b.html)) or (b.title if b.kind == "heading" else "")
            out.append((b.kind, text))
        else:
            out.append((b.kind, ""))
    return out, notes
