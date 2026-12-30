"""Decisión de párrafo del PDF: si una línea abre párrafo o sigue el anterior, con su puntuación y las pistas que
la dieron, y las uniones dudosas que avisa el informe de calidad."""

import re
from collections import Counter
from dataclasses import dataclass, replace

from .markup import _line_starts, _plain, body_text, cut_before, split_html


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
CLOSING_WEIGHT = 3     # segunda pasada: en justificado, acabar la frase lejos del margen cierra el párrafo

DIALOGUE_OPEN = ('—', '―', '─', '–', '«', '“', '"', '「')
DASHES = "—―─–"
CLOSING_SIGNS = frozenset("。、，．」』）")  # en japonés y chino, a veces solos en su renglón: nunca abren párrafo
DIALOGUE_CLOSE = ('»', '”', '"', '’', '」')
# tras ellos el aire separa aunque la línea llegue al margen («…adecuado"», Strange Grief 1; «conjeturo:», «cráneo—»)
STOPS = DIALOGUE_CLOSE + (":", ";") + tuple(DASHES)
SENTENCE_END = re.compile(r'[.!?…。！？]["”»’」』)\]]*$')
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


def dialogue_indent(pages, profiles, body, inside_pages, skip=(), indents=False):
    """¿Sangra el libro sus diálogos? Bell T, Mitsuha, Eminence: casi todas las líneas que abren con «“» o «—» llevan
    sangría, y la que va pegada al margen sigue el párrafo («…desconcertadas. “Señor Van…”»). Devuelve el margen
    izquierdo del libro en páginas pares e impares, con «aire» detrás si los separa con él, o None si no los marca. Es el
    del libro y no el de cada página: en Harem 1, una página solo de réplicas toma la sangría por margen. skip: páginas
    que no cuentan (índice, dos columnas: la columna derecha parecería sangrada), como en _document_profile. indents: el
    libro sangra sus párrafos."""
    lefts = [Counter(round(p.left) for i, p in enumerate(profiles) if i % 2 == side and i not in skip).most_common(1)
             for side in (0, 1)]
    lefts = [found[0][0] if found else None for found in lefts]
    lefts = [lefts[0] if lefts[0] is not None else lefts[1], lefts[1] if lefts[1] is not None else lefts[0]]
    rows = [(r, i) for i, (page, inside) in enumerate(zip(pages, inside_pages)) if i not in skip for r in page
            if not r.heading and abs(r.size - body) < 0.5 and id(r) not in inside and r.text.startswith(DIALOGUE_OPEN)]
    if None in lefts:
        return None
    # la sangría pequeña del perfil (0,4 em) también cuenta, como al abrir párrafo
    inner = {id(r) for r, i in rows if r.x0 > lefts[i % 2] + (profiles[i].indent or body * 0.8)}
    if len(rows) >= DIALOGUE_INDENT_MIN and len(inner) >= DIALOGUE_INDENT_SHARE * len(rows):
        return tuple(lefts)
    # Pocos diálogos, o muchas citas a mitad de párrafo que caen a principio de línea: basta con que ninguna línea sin
    # sangría ni aire siga a una corta, que es lo que haría un libro que no marca sus diálogos
    airy, plain = 0, 0
    wanted = {id(r) for r, _ in rows}
    for i, page in enumerate(pages):
        if i in skip:
            continue
        for before, r in zip(page, page[1:]):
            if id(r) not in wanted or id(r) in inner:
                continue
            if r.y - before.y > profiles[i].split:
                airy += 1
            elif before.heading or profiles[i].right - before.x1 > max(2 * r.size, r.lead + 0.3 * r.size):
                return None
            else:
                plain += 1
    if len(inner) >= max(2, airy) or indents and plain and not airy:
        return tuple(lefts)
    return (*lefts, "aire") if airy >= 2 and not inner else None


def decide(previous, row, room, *, indented, centered=False, spaced=False, style=False, across=False,
           page_start=False, threshold=PARAGRAPH_SCORE, flush=False, wide=False):
    """¿Abre párrafo la línea row tras previous (texto de la anterior, que dejó room de hueco hasta el margen)?
    threshold: los puntos que hacen falta; el perfil del grupo de traducción puede moverlo.
    flush: la línea va pegada al margen de un libro que sangra sus diálogos (dialogue_indent): tras una línea
    llena, su diálogo no abre. wide: el aire pasa de vez y media el que ya separa párrafos: no es interlineado
    irregular (Re Zero 4, pág. 138: «…objetos de burla», sin punto, y «La declaración…» 21 pt más abajo)."""
    ended = _sentence_end(previous)
    # Una continuación en minúscula puede ir centrada (Maryoku 1, Eminence 7) o sangrada tras «!”» (Strange Grief
    # 1, pág. 62: «llegó una voz…»). La acotación «—dijo Elena.» que cae a principio de línea, sin sangría, sigue
    # el diálogo: con sangría sería otra intervención, y con aire otro párrafo (Re Zero 4, pág. 201: «―entonces…»;
    # Azure 2, pág. 73: «y— “Bueno…” —lo quitó»)
    tag = row.text[:1] in DASHES and row.text[1:2].islower() and not indented and not spaced
    if tag or row.text[:1].islower() and (not ended or SPEECH_TAG.search(previous)):
        # «extraor-» y «dinario»: el guion queda en los motivos, la línea siguiente empieza a media palabra
        return Decision(False, float("-inf"), ("minúscula",) + (("guion",) if LINE_HYPHEN.search(previous) else ()))
    if row.text[:1] in CLOSING_SIGNS:
        return Decision(False, float("-inf"), ("signo de cierre",))
    if centered:
        return Decision(True, float("inf"), ("centrada",))
    hyphen = bool(LINE_HYPHEN.search(previous))
    fits = row.lead > 0 and room > row.lead + 0.3 * row.size
    wrap = row.lead > 0 and not fits and not ended and not hyphen
    # Una línea llena hasta el margen que corta la frase porque la palabra no cabía es un ajuste: un poco más de aire
    # ahí es el interlineado irregular de la página (una letra más alta), no un párrafo. Con hueco al final o un
    # diálogo delante o detrás, el aire sí separa (Roku 2: «…¡estás despedido! »» y «¡¿Eh?!»). También tras dos
    # puntos, punto y coma o una raya que deja la frase cortada (Kage 7 WP, pág. 12: «…lo que conjeturo:»; Strange
    # Grief 4, pág. 347: «…su cráneo—»), y antes de una línea en mayúsculas («COVER DESIGN: ARBATEL», Eminence 7)
    letters = [c for c in row.text if c.isalpha()]
    shout = len(letters) >= 4 and all(c.isupper() for c in letters)
    spaced = spaced and (wide or not (wrap and room < 0.5 * row.size and not row.text.startswith(DIALOGUE_OPEN)
                                      and not shout and not previous.rstrip().endswith(STOPS)))
    opens = row.text.startswith(DIALOGUE_OPEN)
    closes = ended and previous.endswith(DIALOGUE_CLOSE)
    # «Ella dijo:» al pie y «—Entra.» arriba abre; tras la página, «dijo: “…”» puede ser una cita en la frase
    dialogue = (opens and (ended or previous.endswith(':') and (not across or row.text[:1] in DASHES))
                # «¿Qué…?» y «¡No…!» tras cerrar un diálogo abren párrafo como una mayúscula
                or closes and (room > 0.3 * row.size or opens or row.text.lstrip('¡¿')[:1].isupper())
                ) and not (flush and (room <= row.size or row.lead > 0 and not fits))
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
    """La línea anterior acaba la frase lejos del margen y la que siguió empieza en mayúscula, cifra o diálogo."""
    para, room, size, ended, text = join[:5]
    head = text.lstrip(DOUBTFUL_OPEN + "".join(DIALOGUE_OPEN))[:1]
    return ended and room > 1.5 * size and not para.align and (head.isupper() or head.isdigit())


def _closing_score(decision):
    """Puntos del corte de la segunda pasada: la decisión de antes sin «no cabía» (en justificado no dice nada) y
    con el cierre de frase como un corte de siempre. El umbral del grupo de traducción también lo frena."""
    score, reasons = decision
    return score - (WRAP_WEIGHT if "no cabía" in reasons else 0) + CLOSING_WEIGHT


def resplit(blocks, joins, threshold=PARAGRAPH_SCORE):
    """Segunda pasada (Oukoku 1-4, Kage 7, Rendatsu): en un texto justificado sin sangría, una línea que acaba la
    frase lejos del margen cierra el párrafo aunque la palabra siguiente no cupiera: en justificado las líneas de
    en medio se estiran siempre hasta el margen. Parte esos párrafos por el principio de la línea siguiente; la
    que no se encuentra queda en Block.doubtful para el informe de calidad.
    joins: (párrafo, hueco de la línea anterior, tamaño, ¿acababa frase?, texto de la línea, página, n.º de
    esa línea en Block.lines).
    Devuelve los bloques y cuántos párrafos nuevos salieron."""
    if not _justified(joins):
        return blocks, 0
    wanted = {}
    for join in joins:
        para, line = join[0], join[6]
        if not _closing(join):
            continue
        decision = para.joins[line - 1] if 0 < line <= len(para.joins) else (0, ())
        if "cierra frase" not in decision[1]:  # ya sumado: la pasada puede repetirse sin sumar dos veces
            decision = (_closing_score(decision), decision[1] + ("cierra frase",))
        if 0 < line <= len(para.joins):  # la decisión de verdad, también sin cortar: de ella aprende el umbral
            para.joins = para.joins[:line - 1] + (decision,) + para.joins[line:]
        if decision[0] >= threshold:
            wanted.setdefault(id(para), []).append((*join[:7], decision))
    if not wanted:
        return blocks, 0
    out, added = [], 0
    for b in blocks:
        total = sum(n for *_, n in b.lines) + len(b.lines) - 1
        cuts = []
        for join in wanted.get(id(b), ()):
            # dónde se espera el corte (las letras de las líneas de antes): elige entre dos principios iguales
            near = (sum(n for *_, n in b.lines[:join[6]]) + join[6]) / total if total > 0 else None
            at = cut_before(b.html, join[4], near)
            if at is None:
                start = join[4].strip()[:40]
                b.doubtful += (start,) * (start not in b.doubtful)  # la pasada puede repetirse
            else:
                cuts.append((at, join[5], join[6], join[7]))
        cuts.sort()
        # cada corte después del anterior también en las líneas: si no, el sitio hallado no es el de la línea
        kept = []
        for cut in cuts:
            if kept and (cut[0] <= kept[-1][0] or cut[2] <= kept[-1][2]):
                start = " ".join(_plain(replace(b, html=b.html[cut[0]:])).split())[:40]
                b.doubtful += (start,) * (start not in b.doubtful)
                continue
            kept.append(cut)
        if not kept:
            out.append(b)
            continue
        # cada trozo con su página y sus líneas del PDF (la del corte abre el trozo siguiente)
        # de atrás adelante: lo que split_html añade al final no mueve los cortes de antes
        rest, pieces = b.html, []
        for at, *_ in reversed(kept):
            rest, tail = split_html(rest, at)
            pieces.insert(0, tail)
        pieces.insert(0, rest)
        firsts = [line for _, _, line, _ in kept] + [len(b.lines)]
        # joins[i] es el salto antes de lines[i + 1]: el del corte pasa a ser el porqué del trozo que abre
        out.append(replace(b, html=pieces[0], rect=(), lines=b.lines[:firsts[0]], joins=b.joins[:firsts[0] - 1]))
        for (at, page, line, decision), piece, last in zip(kept, pieces[1:], firsts[1:]):
            out.append(replace(b, page=page, html=piece, rect=(), doubtful=(), lines=b.lines[line:last],
                               why=decision, joins=b.joins[line:last - 1]))
            added += 1
    return out, added


# Aprender de las correcciones: el umbral que el perfil de un grupo de traducción puede mover, y cuántas
# correcciones hacen falta antes de moverlo (con menos, una sola edición rara cambiaría todos sus libros)
LEARN_RANGE, LEARN_MIN = range(1, 7), 5


def edit_samples(old, new):
    """Lo que una corrección del editor enseña del motor: [(puntos, ¿era corte?)] de cada decisión del análisis en
    los bloques old que la edición cambió por new. Solo si las palabras siguen iguales (partir o unir párrafos):
    con el texto cambiado no se sabe con seguridad dónde cae cada corte. Las notas no cuentan: no están en las
    líneas del PDF y moverían la palabra en la que cae cada salto."""
    old, new = [b for b in old if b.kind == "p"], [b for b in new if b.kind == "p"]
    if not old or [w for b in old for w in body_text(b).split()] != [w for b in new for w in body_text(b).split()]:
        return []
    starts, at = set(), 0
    for b in new:
        starts.add(at)
        at += len(body_text(b).split())
    samples, at = [], 0
    for b in old:
        whole = body_text(b)
        decisions = [(at, b.why)] if b.why else []
        if b.lines and len(b.joins) == len(b.lines) - 1:
            heads = [i for i, c in enumerate(whole) if c != " " and (i == 0 or whole[i - 1] == " ")]
            # dónde empieza cada línea, como en el «Original»: con el span y las letras que el guion se lleva
            lines_at, _, hyphen = _line_starts(b.lines, whole, b.joins, b.span)
            for n, join in enumerate(b.joins, 1):
                word = min(range(len(heads)), key=lambda i: abs(heads[i] - lines_at[n]), default=None)
                # la línea empieza en esa palabra; tras un guion de partición, la palabra sigue: no es un corte
                if word is not None and abs(heads[word] - lines_at[n]) <= 2 and n not in hyphen:
                    decisions.append((at + word, join))
        for spot, (score, reasons) in decisions:
            if abs(score) != float("inf"):
                samples.append((score, spot in starts))
        at += len(whole.split())
    return samples


def learned_threshold(samples, default=PARAGRAPH_SCORE, books=()):
    """El umbral con menos errores en las muestras (corte con menos puntos, o unión con los suficientes), si el de
    siempre falla al menos LEARN_MIN veces y el nuevo falla menos; si no, el de siempre. Además tiene que fallar menos en
    correcciones que no ha visto: las de cada libro (books: las muestras por libro) o, con uno solo, las de cada mitad."""
    default = default if default in LEARN_RANGE else PARAGRAPH_SCORE

    def errors(t, rows):
        return sum((score < t) == cut for score, cut in rows)

    def best(rows):
        return min(LEARN_RANGE, key=lambda t: (errors(t, rows), abs(t - default)))

    found, usual = best(samples), errors(default, samples)
    if usual < LEARN_MIN or errors(found, samples) >= usual:
        return default
    parts = [rows for rows in books if rows]
    if len(parts) < 2:
        parts = [samples[::2], samples[1::2]]
    unseen = sum(errors(best([s for other in parts if other is not rows for s in other]), rows) for rows in parts)
    return found if unseen < usual else default
