"""Cómo parte las líneas el programa que hizo el modelo: si junta las parejas de letras (kerning), cuánto encoge los
espacios para meter una palabra más y dónde acaba de verdad la columna. Con eso, el PDF nuevo corta casi donde el modelo."""
from collections import defaultdict
import re
from statistics import median

ENOUGH = 20      # líneas con las que ya se puede decidir
# Word llega al 25 %; si redondeó el tamaño de la letra a puntos de pantalla, a algo más
SHRINK = (0, .02, .04, .06, .08, .1, .125, .15, .175, .2, .225, .25, .275, .3, .35, .4)
TRACKING = range(-5, 6)
SLACK = tuple(n / 2 for n in range(17))  # puntos de más a la derecha de un texto sin justificar
PART = re.compile(r"[^\u2014\u2013/-]*[\u2014\u2013/-]*")  # lo que cabe antes de un corte dentro de una palabra


def _pairs(lines):
    """(letra, cara) -> {letra siguiente: [avance en partes del tamaño]}."""
    out = defaultdict(lambda: defaultdict(list))
    for line in lines:
        for (face, size, char, x), (after, size2, following, x2) in zip(line.chars, line.chars[1:]):
            if face == after and size == size2 and " " not in (char, following):
                out[face, char][following].append((x2 - x) / size)
    return out


def _kerned(pairs):
    """¿El avance de una letra cambia según la que la sigue?"""
    moved = total = 0
    for followers in pairs.values():
        usual = [median(v) for v in followers.values() if len(v) > 1]
        if len(usual) > 2:
            total += 1
            moved += max(usual) - min(usual) > .02
    return moved > .1 * total if total else False


def letter_spacing(lines, family, bold, italic, least=.01):
    """{"tracking"}: lo que se separan de más las letras de unas líneas sin justificar, en partes de su tamaño. Menos de least es
    redondeo del programa, que cambia de una línea a otra. Lo dice la más larga: con más, un título que cabía se partiría."""
    from lnc.motor.typeset.tight import faces_of, pick
    face, means, lengths = pick(faces_of(family), bold, italic), [], []
    for line in lines if face else ():
        chars = line.chars
        if chars[-1][2] == " ":
            chars = chars[:-1]
        if len(chars) > 4 and len({c[:2] for c in chars}) == 1 and None not in (wide := [face.width(c[2]) for c in chars]):
            lengths.append(line.rect.width)
            # con el hueco de detrás de la última letra, que MuPDF también cuenta para saber si cabe; un tercio de punto menos, o uno
            # que llenaba la columna se parte por el redondeo
            mean = ((chars[-1][3] - chars[0][3] - .3) / chars[0][1] - sum(wide[:-1])) / len(wide)
            apart = [(b[3] - a[3]) / a[1] - w for a, b, w in zip(chars, chars[1:], wide) if a[2] != " "] or [mean]
            # si solo se separan las palabras, la línea está justificada
            means.append(mean if abs(mean - sum(apart) / len(apart)) < .01 else sum(apart) / len(apart))
    mean = means[max(range(len(means)), key=lengths.__getitem__)] if means else 0
    return {"tracking": mean} if least < abs(mean) < .6 else {}


def line_habits(body, sides, size, justified, face, points):
    """{"kern", "shrink", "tracking"} y los puntos que la columna sigue a la derecha de lo medido: lo que hace que el papel, con la letra
    face de points puntos, corte donde cortó el modelo. body: [(párrafo, líneas)]; sides: [(página par, izquierda, derecha)]."""
    lines = [line for _, rows in body for line in rows if line.props["size"] == size]
    pairs = _pairs(lines)
    out = {"kern": _kerned(pairs)} if pairs else {}
    space, ends = face and face.width(" "), {parity: right for parity, _, right in sides}
    if not space:
        return out, 0
    rows, spread = [], []  # (ancho de cada línea, letras, espacios, ancho de lo que no cupo, letras, columna); separación de más
    for block, found in body:
        if block.align.startswith(("center", "right", "frame", "list")):
            continue
        for line, below in zip(found, [*found[1:], None]):
            chars = line.chars[:-1] if line.chars[-1][2] == " " else line.chars
            wide = face.width([c[2] for c in chars])
            if not wide or line.props["size"] != size or line.page % 2 not in ends:
                continue
            if not below:  # la última de un párrafo no va estirada
                if len(chars) > 20:
                    spread.append((chars[-1][3] - chars[0][3] - points * face.width([c[2] for c in chars[:-1]])) / points / (len(chars) - 1))
            elif line.page == below.page and below.props["size"] == size:
                first = PART.match("".join(char for _, _, char, _ in below.chars).split(" ")[0])[0]
                if (extra := face.width(first)) is not None:
                    rows.append((wide * points, len(chars), sum(c[2] == " " for c in chars), extra * points, len(first),
                                 ends[line.page % 2] - line.rect.x0))
    if len(rows) < ENOUGH:
        return out, 0
    rows = rows[::len(rows) // 400 + 1]

    def right(tracking, shrink, slack):
        """Cortes del modelo que se explican así."""
        more, tight = tracking * points, (space + tracking) * points * (1 - shrink)
        saved = (space + tracking) * points - tight
        return sum(wide + n * more - gaps * saved <= column + slack + .1 < wide + n * more + tight - gaps * saved + extra + m * more
                   for wide, n, gaps, extra, m, column in rows)

    usual = median(spread) if spread else 0
    options = [(right(t, s, 0), t, s, 0) for t in (0, *(usual + n * .004 for n in TRACKING)) for s in SHRINK] if justified else [
        (right(t, 0, s), t, 0, s) for t in (0, *(usual + n * .004 for n in TRACKING)) for s in SLACK]
    # de entre los casi igual de buenos, el más sencillo: sin separar letras y encogiendo poco
    best = max(options)[0]
    _, tracking, shrink, slack = min((o for o in options if o[0] >= best - .015 * len(rows)), key=lambda o: (abs(o[1]) > .002, o[2] + o[3], abs(o[1])))
    out |= {"shrink": shrink} if shrink else {}
    out |= {"tracking": tracking} if abs(tracking) > .002 else {}
    return out, slack
