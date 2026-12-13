"""Decisión de párrafo del PDF: si una línea abre párrafo o sigue el anterior, con su puntuación y las pistas que
la dieron, y las uniones dudosas que avisa el informe de calidad."""

import re
from collections import Counter
from dataclasses import dataclass, replace

from .markup import _plain, cut_before


PARAGRAPH_SCORE = 3
INDENT_WEIGHT = 5      # una sangría vence a un ajuste dudoso
WORD_FIT_WEIGHT = 3    # si cabía la palabra siguiente, el salto fue deliberado
SPACING_WEIGHT = 5     # el aire también separa párrafos que llegan al margen
DIALOGUE_WEIGHT = 5    # al cambiar de página, la apertura de diálogo vence a un margen lleno
STYLE_WEIGHT = 2       # la cursiva refuerza otros indicios de que empieza una carta o un pensamiento
PAGE_WEIGHT = 5        # el marcador o el cierre de frase ya señalaban el cambio de página
DROP_CAP_WEIGHT = 8    # la capitular abre el párrafo aunque su línea empiece más abajo
HYPHEN_WEIGHT = -12    # un guion de partición deja la palabra a medias
WRAP_WEIGHT = -2       # si la palabra no cabía, hace falta otra señal para cortar

DIALOGUE_OPEN = ('—', '―', '─', '–', '«', '“', '"', '「')
DIALOGUE_CLOSE = ('»', '”', '"', '’', '」')
SENTENCE_END = re.compile(r'[.!?…]["”»’」)\]]*$')
SPEECH_TAG = re.compile(r'[!?,…]["”»’」)]*$')  # acotación tras «…a todos,"» o «…ocultarlo…”» (Kage 7)
LINE_HYPHEN = re.compile(r'\w-$')
DOUBTFUL_OPEN = "¡¿—–-«\"“'(["  # signos que pueden abrir la frase delante de su mayúscula
DIALOGUE_INDENT_MIN, DIALOGUE_INDENT_SHARE = 10, 0.8  # los libros salen o casi sin sangría en diálogos o casi todos


@dataclass(frozen=True)
class Decision:
    new: bool               # la línea abre párrafo
    score: float            # suma de pesos; ±inf cuando una regla decide sola (minúscula, centrada)
    reasons: tuple = ()     # pistas que sumaron: «sangría», «cabía», «aire», «diálogo»…


def _sentence_end(text):
    return bool(SENTENCE_END.search(text))


def dialogue_indent(pages, profiles, body, inside_pages, skip=()):
    """¿Sangra el libro sus diálogos? Bell T, Mitsuha, Eminence: casi todas las líneas que abren con «“» o «—» llevan
    sangría, y la que va pegada al margen sigue el párrafo («…desconcertadas. “Señor Van…”»). Devuelve el margen
    izquierdo del libro en páginas pares e impares, o None si no los sangra. Es el del libro y no el de cada página:
    en Harem 1, una página solo de réplicas toma la sangría por margen. skip: páginas que no cuentan (índice, dos
    columnas: la columna derecha parecería sangrada), como en _document_profile."""
    lefts = [Counter(round(p.left) for i, p in enumerate(profiles) if i % 2 == side and i not in skip).most_common(1)
             for side in (0, 1)]
    lefts = [found[0][0] if found else None for found in lefts]
    lefts = [lefts[0] if lefts[0] is not None else lefts[1], lefts[1] if lefts[1] is not None else lefts[0]]
    rows = [(r, i) for i, (page, inside) in enumerate(zip(pages, inside_pages)) if i not in skip for r in page
            if not r.heading and abs(r.size - body) < 0.5 and id(r) not in inside and r.text.startswith(DIALOGUE_OPEN)]
    if len(rows) < DIALOGUE_INDENT_MIN or None in lefts:
        return None
    indented = sum(r.x0 > lefts[i % 2] + body * 0.8 for r, i in rows)
    return tuple(lefts) if indented >= DIALOGUE_INDENT_SHARE * len(rows) else None


def decide(previous, row, room, *, indented, centered=False, spaced=False, style=False, across=False,
           page_start=False, threshold=PARAGRAPH_SCORE, flush=False):
    """¿Abre párrafo la línea row tras previous (texto de la anterior, que dejó room de hueco hasta el margen)?
    threshold: los puntos que hacen falta; el perfil del grupo de traducción puede moverlo.
    flush: la línea va pegada al margen de un libro que sangra sus diálogos (dialogue_indent): tras una línea
    llena, su diálogo no abre."""
    ended = _sentence_end(previous)
    # Una continuación en minúscula puede ir centrada (Maryoku 1, Eminence 7).
    if row.text[:1].islower() and (not ended or SPEECH_TAG.search(previous)):
        return Decision(False, float("-inf"), ("minúscula",))
    if centered:
        return Decision(True, float("inf"), ("centrada",))
    hyphen = bool(LINE_HYPHEN.search(previous))
    fits = row.lead > 0 and room > row.lead + 0.3 * row.size
    wrap = row.lead > 0 and not fits and not ended and not hyphen
    opens = row.text.startswith(DIALOGUE_OPEN)
    closes = ended and previous.endswith(DIALOGUE_CLOSE)
    dialogue = (opens and (ended or not across and previous.endswith(':'))
                # «¿Qué…?» y «¡No…!» tras cerrar un diálogo abren párrafo como una mayúscula
                or closes and (room > 0.3 * row.size or opens or row.text.lstrip('¡¿')[:1].isupper())
                ) and not (flush and room <= row.size)
    signals = (("sangría", INDENT_WEIGHT, indented), ("cabía", WORD_FIT_WEIGHT, fits), ("aire", SPACING_WEIGHT, spaced),
               ("diálogo", DIALOGUE_WEIGHT, dialogue), ("cursiva", STYLE_WEIGHT, style),
               ("página", PAGE_WEIGHT, page_start), ("capitular", DROP_CAP_WEIGHT, row.drop_cap),
               ("guion", HYPHEN_WEIGHT, hyphen), ("no cabía", WRAP_WEIGHT, wrap))
    score = sum(weight for _, weight, on in signals if on)
    # «frase abierta» no puntúa: la línea anterior no acababa frase ni diálogo (un corte ahí es el dudoso;
    # Strange Grief cierra «…Yo me encargo"» sin punto)
    still = not ended and not previous.rstrip().endswith(DIALOGUE_CLOSE)
    return Decision(score >= threshold, score,
                    tuple(name for name, _, on in signals if on) + (("frase abierta",) if still else ()))


def why_text(block):
    """«corte: sangría, aire (10 puntos)»: por qué el motor abrió el párrafo del PDF; "" si no lo sabe (editado,
    EPUB, Word, primera línea de página)."""
    if not block.why:
        return ""
    score, reasons = block.why
    points = f" ({score:g} punto{'' if abs(score) == 1 else 's'})" if abs(score) != float("inf") else ""
    return f"corte: {', '.join(reasons) or 'sin señales'}{points}"


def _paragraph_break(previous, row, room, **signals):
    return decide(previous, row, room, **signals).new


def _justified(joins):
    """Texto justificado: casi todas las líneas de en medio de párrafo llegan al margen."""
    return bool(joins) and sum(j[1] < 0.5 * j[2] for j in joins) >= 0.75 * len(joins)


def _closing(join):
    """La línea anterior acaba la frase lejos del margen y la que siguió empieza en mayúscula."""
    para, room, size, ended, text = join[:5]
    return ended and room > 1.5 * size and not para.align and text.lstrip(DOUBTFUL_OPEN)[:1].isupper()


def resplit(blocks, joins):
    """Segunda pasada (Oukoku 1-4, Kage 7, Rendatsu): en un texto justificado sin sangría, una línea que acaba la
    frase lejos del margen cierra el párrafo aunque la palabra siguiente no cupiera: en justificado las líneas de
    en medio se estiran siempre hasta el margen. Parte esos párrafos por el principio de la línea siguiente; la
    que no se encuentra una sola vez queda en Block.doubtful para el informe de calidad.
    joins: (párrafo, hueco de la línea anterior, tamaño, ¿acababa frase?, texto de la línea, página, n.º de
    esa línea en Block.lines).
    Devuelve los bloques y cuántos párrafos nuevos salieron."""
    if not _justified(joins):
        return blocks, 0
    wanted = {}
    for join in joins:
        if _closing(join):
            wanted.setdefault(id(join[0]), []).append(join)
    if not wanted:
        return blocks, 0
    out, added = [], 0
    for b in blocks:
        cuts = []
        for join in wanted.get(id(b), ()):
            at = cut_before(b.html, join[4])
            if at is None:
                b.doubtful += (join[4].strip()[:40],)
            else:
                cuts.append((at, join[5], join[6]))
        if not cuts:
            out.append(b)
            continue
        cuts.sort()
        # cada trozo con su página y sus líneas del PDF (la del corte abre el trozo siguiente)
        ends = [at for at, _, _ in cuts] + [len(b.html)]
        firsts = [line for _, _, line in cuts] + [len(b.lines)]
        # joins[i] es el salto antes de lines[i + 1]: el del corte pasa a ser el porqué del trozo que abre
        out.append(replace(b, html=b.html[:ends[0]].rstrip(), rect=(), lines=b.lines[:firsts[0]],
                           joins=b.joins[:firsts[0] - 1]))
        for (at, page, line), end, last in zip(cuts, ends[1:], firsts[1:]):
            score, reasons = b.joins[line - 1] if 0 < line <= len(b.joins) else (0, ())
            out.append(replace(b, page=page, html=b.html[at + 1:end].strip(), rect=(), doubtful=(),
                               lines=b.lines[line:last], why=(score, reasons + ("cierra frase",)),
                               joins=b.joins[line:last - 1]))
            added += 1
    return out, added


# Aprender de las correcciones: el umbral que el perfil de un grupo de traducción puede mover, y cuántas
# correcciones hacen falta antes de moverlo (con menos, una sola edición rara cambiaría todos sus libros)
LEARN_RANGE, LEARN_MIN = range(1, 7), 5


def edit_samples(old, new):
    """Lo que una corrección del editor enseña del motor: [(puntos, ¿era corte?)] de cada decisión del análisis en
    los bloques old que la edición cambió por new. Solo si las palabras siguen iguales (partir o unir párrafos):
    con el texto cambiado no se sabe con seguridad dónde cae cada corte. Las de la segunda pasada no cuentan."""
    old, new = [b for b in old if b.kind == "p"], [b for b in new if b.kind == "p"]
    if not old or [w for b in old for w in _plain(b).split()] != [w for b in new for w in _plain(b).split()]:
        return []
    starts, at = set(), 0
    for b in new:
        starts.add(at)
        at += len(_plain(b).split())
    samples, at = [], 0
    for b in old:
        whole = " ".join(_plain(b).split())
        decisions = [(at, b.why)] if b.why else []
        if b.lines and len(b.joins) == len(b.lines) - 1:
            heads = [i for i, c in enumerate(whole) if c != " " and (i == 0 or whole[i - 1] == " ")]
            total = sum(n for *_, n in b.lines) + len(b.lines) - 1
            letters = 0
            for line, join in zip(b.lines, b.joins):
                letters += line[-1] + 1
                pos = letters * len(whole) / max(1, total)
                word = min(range(len(heads)), key=lambda i: abs(heads[i] - pos), default=None)
                if word is not None and abs(heads[word] - pos) <= 2:  # la línea empieza en esa palabra
                    decisions.append((at + word, join))
        for spot, (score, reasons) in decisions:
            if abs(score) != float("inf") and "cierra frase" not in reasons:
                samples.append((score, spot in starts))
        at += len(whole.split())
    return samples


def learned_threshold(samples, default=PARAGRAPH_SCORE):
    """El umbral con menos errores en las muestras (corte con menos puntos, o unión con los suficientes), si el de
    siempre falla al menos LEARN_MIN veces y el nuevo falla menos; si no, el de siempre."""
    errors = lambda t: sum((score < t) == cut for score, cut in samples)
    best = min(LEARN_RANGE, key=lambda t: (errors(t), abs(t - default)))
    return best if errors(default) >= LEARN_MIN and errors(best) < errors(default) else default
