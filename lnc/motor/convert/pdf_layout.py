"""Geometría del PDF y extracción de filas, notas, glifos e ilustraciones."""

import base64
import collections
import functools
import html
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path

import pymupdf

from .images import _jpeg, _rgb
from .language import HONORIFICS, SOFT_HYPHEN
from .markup import BAD_XML, BORDER_PRESETS, TABLE_NEW, TAGS, _letters, table_align
from .markup_tables import align_options, rowspans_options, spans_options
from .model import Block, Row
from .sections import SUBPART


BAND = 0.12     # franja superior/inferior (fracción de la altura) donde viven encabezados y pies
REPEAT = 0.30   # fracción de páginas en que una línea debe repetirse para ser encabezado o pie
KEYWORDS = re.compile(
    r"(cap[ií]tulo|pr[oó]logo|ep[ií]logo|interludio|historia paralela|palabras (?:de cierre|del autor)"
    r"|extra|parte|chapter|prologue|epilogue|afterword|interlude)\b", re.I)
TOC_TITLE = re.compile(r"(contenidos?|[ií]ndice|tabla de contenidos?|contents|table of contents):?", re.I)
# "..... 12", "---- Pág. 54", "..... - 20 -" (Mitsuha 7 y 11, Bell T), ". . . . 219" (el «Contenido» de write_pdf, Maryoku 1 A5)
DOT_LEADER = re.compile(r"(?:[.\-_·…]{4,}|…{2,}|(?:\. ){3,}\.?)\s*(?:p[áa]g\.?\s*)?(?:[-–—]\s*)?(\d+)\s*[-–—|]?$",
                        re.I)

# Fuente Symbol sin tabla Unicode: PyMuPDF da el código de la fuente (Mitsuha 6 [Bell T]: 0xAA es ♠, sale «ª»)
SYMBOL_FONT = str.maketrans({"\xa7": "♣", "\xa8": "♦", "\xa9": "♥", "\xaa": "♠", "\xb7": "•", "\xe0": "◊",
                             "\xb4": "×", "\xa5": "∞", "\xae": "→", "\xac": "←"})

def _bold(s):
    return bool(s["flags"] & pymupdf.TEXT_FONT_BOLD) or "bold" in s["font"].lower()


def _italic(s):
    font = s["font"].lower()
    return bool(s["flags"] & pymupdf.TEXT_FONT_ITALIC) or "italic" in font or "oblique" in font


REF = re.compile(r"\d{1,3}|\*{1,3}|[†‡]")  # llamada de nota: número o asterisco en letra pequeña
REF_MARK = re.compile(r'<sup class="ref">([^<]+)</sup>')  # llamada en una fila, hasta saber si hay nota
# Cifra pegada al final de una palabra, también tras sus etiquetas de cierre: «Lunaria</i>1,», «Ataque</b>2 »
GLUED_CALL = re.compile(r'([^\W\d_](?:</(?:i|b|u|s|span)>)*)\d{1,3}(?=[\s,.;:)!?]|$)')

def _ref(s, spans):
    """Llamada de nota: span de cifras pegado a una palabra en letra mayor y elevado sobre su línea.
    Toma la línea base de esa palabra, porque elevado caería en otra fila. Si no lo es, s tal cual."""
    near = [t for t in spans if t is not s and t["size"] >= s["size"] * 1.25
            and -1 <= t["origin"][1] - s["origin"][1] <= t["size"] * 0.6
            and min(abs(s["bbox"][0] - t["bbox"][2]), abs(t["bbox"][0] - s["bbox"][2])) < t["size"]]
    if not near:
        return s
    t = min(near, key=lambda t: abs(t["origin"][1] - s["origin"][1]))
    return {**s, "origin": (s["origin"][0], t["origin"][1]), "ref": True}


STRIKE, UNDERLINE, HIGHLIGHT = (pymupdf.mupdf.FZ_STEXT_STRIKEOUT, pymupdf.mupdf.FZ_STEXT_UNDERLINE,
                                 pymupdf.mupdf.FZ_STEXT_HIGHLIGHT)


def _ink(color, ink, light):
    """Color propio de un tramo: distinto del de la página y no casi blanco, que sobre el papel del lector no se vería
    (salvo en una celda con fondo). El gris oscuro de un texto «negro» no cuenta."""
    if ink is None or color == ink:
        return None
    channels = [(color >> k) & 255 for k in (16, 8, 0)]
    if not light and min(channels) > 215:
        return None
    if max(abs(a - ((ink >> k) & 255)) for a, k in zip(channels, (16, 8, 0))) <= 0x40:
        return None
    return f"#{color:06x}"


def _decorate(part, s, size, ink, light):
    """Etiquetas del aspecto de un tramo, por fuera de sus espacios: «<u>a</u> » y no «<u>a </u>», que al unir
    líneas dejaba dos espacios (la carta del Archivista de Lunaria)."""
    core = part.strip()
    if not core:
        return part
    lead, trail = part[:len(part) - len(part.lstrip())], part[len(part.rstrip()):]
    flags = s.get("char_flags", 0)
    letters = [c for c in s["text"] if c.isalpha()]
    # Versalitas de Word: mayúsculas en letra menor sobre la línea de la frase (el Archivista de Lunaria)
    if len(letters) >= 2 and all(c.isupper() for c in letters) and 0.65 * size <= s["size"] <= 0.9 * size:
        core = f'<small class="sc">{core.lower()}</small>'
    if _italic(s):
        core = f"<i>{core}</i>"
    if _bold(s):
        core = f"<b>{core}</b>"
    if flags & UNDERLINE:
        core = f"<u>{core}</u>"
    if flags & STRIKE:
        core = f"<s>{core}</s>"
    if s["flags"] & pymupdf.TEXT_FONT_SUPERSCRIPT and s["size"] < 0.85 * size:
        core = f"<sup>{core}</sup>"
    styles = [f"color: {color}"] if (color := _ink(s.get("color", 0), ink, light)) else []
    if flags & HIGHLIGHT:
        styles.append(f"background-color: {s.get('mark', '#ffff00')}")
    if styles:
        core = f'<span style="{"; ".join(styles)}">{core}</span>'
    return lead + core + trail


def _check_decorations(spans, drawings):
    """MuPDF marca subrayado, tachado o resaltado con cualquier raya o fondo cerca del texto, también el borde o el
    fondo de una celda. Solo valen los que no pasan del texto de su línea, como los traza Word por tramo: raya fina
    bajo la línea base (subrayado) o a media altura (tachado), fondo de una línea de alto (resaltado)."""
    bars, fills = [], []
    for d in drawings:
        for kind, *points in d["items"]:
            if kind == "re" and d.get("fill") is not None:
                r = points[0]
                (bars if r.height <= 1.5 else fills).append((pymupdf.Rect(r), d["fill"]))
            elif kind == "l" and abs(points[0].y - points[1].y) < 0.5:
                a, b = points
                bars.append((pymupdf.Rect(min(a.x, b.x), a.y, max(a.x, b.x), a.y), d.get("color")))
    lines = collections.defaultdict(list)
    for s in spans:
        lines[round(s["origin"][1])].append(s)
    for line in lines.values():
        left, right = min(s["bbox"][0] for s in line), max(s["bbox"][2] for s in line)
        for s in line:
            flags, size, base = s.get("char_flags", 0), s["size"], s["origin"][1]
            if not flags & (UNDERLINE | STRIKE | HIGHLIGHT):
                continue
            x0, x1 = s["bbox"][0], s["bbox"][2]

            def fits(r):  # cubre el tramo, no solo lo roza: el subrayado del enlace de al lado no cuenta
                return (min(r.x1, x1) - max(r.x0, x0) > (x1 - x0) * 0.5
                        and r.x0 >= left - size * 0.5 and r.x1 <= right + size * 0.5)

            if flags & UNDERLINE and not any(fits(r) and -0.05 * size <= r.y0 - base <= 0.3 * size for r, _ in bars):
                flags &= ~UNDERLINE
            if flags & STRIKE and not any(fits(r) and 0.1 * size <= base - r.y1 <= 0.5 * size for r, _ in bars):
                flags &= ~STRIKE
            if flags & HIGHLIGHT:
                under = [(abs(r), rgb) for r, rgb in fills if fits(r) and r.height <= 1.4 * size
                         and r.y0 <= base <= r.y1 and rgb and min(rgb) < 0.97]
                if under:
                    s["mark"] = "#" + "".join(f"{round(c * 255):02x}" for c in min(under, key=lambda u: u[0])[1])
                else:
                    flags &= ~HIGHLIGHT
            s["char_flags"] = flags


def _row(spans, ink=None, light=False):
    spans.sort(key=lambda s: s["origin"][0])
    # El subrayado parte «There’s» en «T», «h» y «ere’s» (Eminence 7): la «h» de la ligadura no tiene ancho y empata
    # con lo que sigue. Con el mismo x manda el orden de MuPDF
    for k in range(1, len(spans)):
        while (k and spans[k]["origin"][0] - spans[k - 1]["origin"][0] < 0.5
               and spans[k].get("seq", 0) < spans[k - 1].get("seq", 0)):
            spans[k - 1], spans[k] = spans[k], spans[k - 1]
            k -= 1
    texts, parts = [], []
    italic, native_word = True, None
    size = max(s["size"] for s in spans)
    for k, (prev, s) in enumerate(zip([None] + spans, spans)):
        t = BAD_XML.sub("", s["text"])
        if s.get("ref"):  # fuera del texto plano: no cuenta para títulos ni párrafos
            # «10» llega en dos tramos si una cifra va subrayada: una sola llamada
            if parts and prev.get("ref") and s["bbox"][0] - prev["bbox"][2] < 1:
                parts[-1] = parts[-1].replace("</sup>", html.escape(t.strip()) + "</sup>")
            else:
                parts.append(f'<sup class="ref">{html.escape(t.strip())}</sup>')
            continue
        if k == len(spans) - 1 and t.rstrip().endswith(SOFT_HYPHEN):
            t = t.rstrip()[:-1] + "-"
        t = t.replace(SOFT_HYPHEN, "")
        if not texts:
            native_word = s.get("lead_word")
        # Espacio solo si hay hueco visible: un cambio de fuente dentro de "<i>hola</i>," no lo lleva.
        if (texts and not texts[-1][0].endswith(" ") and not t.startswith(" ")
                and s["bbox"][0] - prev["bbox"][2] > s["size"] * 0.15):
            texts.append((" ", s["bbox"][0] - prev["bbox"][2]))
            parts.append(" ")
        texts.append((t, s["bbox"][2] - s["bbox"][0]))
        if s.get("icon"):
            parts.append(_decorate(s["icon"], s, size, None, light))
            continue
        if not _italic(s):
            italic = False
        if prev is not None and s["bbox"][2] - s["bbox"][0] < 0.3:  # la «h» sin ancho va subrayada con su «T»
            s = {**s, "char_flags": prev.get("char_flags", 0)}
        parts.append(_decorate(html.escape(t, quote=False), s, size, ink, light))
    main = max(spans, key=lambda s: len(s["text"].strip()))
    raw = "".join(t for t, _ in texts)
    # Calibri (Megami 1): «Demonio» es más ancho que el promedio del span.
    word = re.match(r'\s*[—–«“"「]*\s*\S+', raw)
    lead, offset = 0.0, 0
    if word and native_word and word[0].strip() == native_word[4]:
        lead = native_word[2] - native_word[0]
    elif word:  # un cambio de fuente puede partir la palabra en dos líneas de MuPDF
        for t, width in texts:
            if t:
                lead += width * min(len(t), word.end() - offset) / len(t)
            offset += len(t)
            if offset >= word.end():
                break
    # Tramos seguidos con la misma raya: un solo <u> o <s>
    return Row(" ".join(raw.split()), re.sub(r"</([us])><\1>", "", "".join(parts).strip()),
               spans[0]["bbox"][0], spans[-1]["bbox"][2], spans[0]["origin"][1],
               round(main["size"], 1), all(_bold(s) for s in spans), lead=lead, italic=bool(raw) and italic,
               typeface=(main["font"], main.get("color", 0), main["flags"] & 18))


CAP_DECOR = ' \t«»“”‘’"\'「」—–-'


def _initial(text):
    letters = text.strip(CAP_DECOR)
    return 1 <= len(letters) <= 2 and letters.isalpha()


def _beside_initial(cap_right, left, size):
    return -0.2 * size <= left - cap_right <= size


def _append_rows(rows, group, cap_spans, fragments, ink=None, light=False):
    row = _row(group, ink, light)
    rows.append(row)
    if fragments is not None and len(group) > 1:
        # En Farming Life 2 la justificación deja huecos de hasta 19 pt, y el canal mide 33 pt.
        cuts = [i for i, (a, b) in enumerate(zip(group, group[1:]), 1)
                if b["bbox"][0] - a["bbox"][2] >= 2 * min(a["size"], b["size"])]
        if cuts:
            # Retiene la fila aunque se quite como pie: su id no debe pasar a una fila del OCR.
            fragments[id(row)] = (row, [_row(group[a:b], ink, light) for a, b in zip([0, *cuts], [*cuts, len(group)])])
    if cap_spans is not None and len(group) > 1:
        first, second = group[:2]
        # Mitsuha: conserva la fila completa hasta comprobar que la letra grande acompaña al cuerpo.
        if (first["size"] >= 1.8 * second["size"] and _initial(first["text"])
                and _beside_initial(first["bbox"][2], second["bbox"][0], second["size"])):
            cap_spans[id(row)] = group


def _rows(page, infos, cap_spans=None, fragments=None, *, clip=None, exclude=(), ink=None, light=False):
    """Agrupa los spans por línea base: el texto justificado parte una línea en varios spans.
    Las líneas que no van en horizontal se saltan: son el encabezado y el pie de una página girada
    para una ilustración apaisada (Re Zero 6), que quedarían en mitad de la página como títulos.
    Sin TEXT_PRESERVE_IMAGES: el dict copiaba los bytes de cada imagen y aquí solo cuenta el texto (Maryoku 1: 1,5 s).
    TEXT_COLLECT_STYLES marca el subrayado, el tachado y el resaltado que el PDF dibuja aparte del texto.
    ink: color del texto normal (por defecto, el que más letras pinta); light: hay fondo, el blanco se ve."""
    flags = (pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES) | pymupdf.TEXT_COLLECT_STYLES
    textpage = page.get_textpage(flags=flags, clip=clip)
    first_words = {(w[5], w[6]): w for w in textpage.extractWORDS() if w[7] == 0}
    spans = []
    for block in textpage.extractDICT()["blocks"]:
        for i, line in enumerate(block.get("lines", [])):
            if abs(line["dir"][0]) <= 0.9:
                continue
            line_spans = [s for s in line["spans"] if BAD_XML.sub("", s["text"]).strip()]
            for k, s in enumerate(line_spans):
                s["seq"] = len(spans) + k  # orden de lectura de MuPDF, para los empates de _row
            if line_spans:
                line_spans[0]["lead_word"] = first_words.get((block["number"], i))
                spans.extend(line_spans)
    if exclude:
        outside = []
        for span in spans:
            x0, _, x1, _ = span["bbox"]
            y = span["origin"][1] - span["size"] * 0.35
            if not any(b.x0 <= (x0 + x1) / 2 <= b.x1 and b.y0 <= y <= b.y1 for b in exclude):
                outside.append(span)
        spans = outside
    if ink is None and spans:
        weight = collections.Counter()
        for s in spans:
            weight[s.get("color", 0)] += len(s["text"].strip())
        ink = weight.most_common(1)[0][0]
    if any(s.get("char_flags", 0) & (UNDERLINE | STRIKE | HIGHLIGHT) for s in spans):
        _check_decorations(spans, page.get_drawings())
    spans = [_ref(s, spans) if REF.fullmatch(s["text"].strip()) else s for s in spans]
    for s in spans:
        if "symbol" in s["font"].lower():
            s["text"] = s["text"].translate(SYMBOL_FONT)
    _inline_glyphs(page, spans, infos)
    rows, group = [], []
    largest = 0
    for s in sorted(spans, key=lambda s: s["origin"][1]):
        # Una línea de letra grande tolera más desnivel sin arrastrar llamadas ni filas pequeñas.
        tolerance = max(1.5, min(6, 0.25 * min(largest, s["size"])))
        if group and s["origin"][1] - group[0]["origin"][1] > tolerance:
            _append_rows(rows, group, cap_spans, fragments, ink, light)
            group = []
        largest = max(largest, s["size"]) if group else s["size"]
        group.append(s)
    if group:
        _append_rows(rows, group, cap_spans, fragments, ink, light)
    return rows


COLUMN_TOLERANCE = 4  # Un mismo inicio puede desplazarse unos puntos entre filas o páginas.


def _column_layout(rows, fragments, width, height, previous=None):
    """Devuelve el canal y los grupos de lectura si hay dos bloques de prosa paralelos."""
    # La p. 317 de Farming Life 2 acaba en la segunda columna, con solo cinco líneas en ese lado.
    if len(rows) < 10:
        return None
    parts = [p for r in rows for p in fragments.get(id(r), (None, (r,)))[1]] if fragments else rows
    # El canal de las fichas cae cerca del centro y la columna derecha repite su inicio en varias líneas largas.
    starts = collections.Counter(round(p.x0) for p in parts if width * 0.35 < p.x0 < width * 0.65
                                 and p.x1 - p.x0 >= width * 0.12)
    for x, _ in starts.most_common():
        if sum(starts[k] for k in range(x - COLUMN_TOLERANCE, x + COLUMN_TOLERANCE + 1)) < 3:
            continue
        gutter = x - COLUMN_TOLERANCE
        left, right, crossing = [], [], []
        for r in rows:
            split = fragments.get(id(r), (None, ()))[1]
            if split:
                lo = [p for p in split if p.x1 <= gutter]
                hi = [p for p in split if p.x0 >= gutter]
                if lo and hi and len(lo) + len(hi) == len(split):
                    left.append(_merge_fragments(lo))
                    right.append(_merge_fragments(hi))
                    continue
            (left if r.x1 <= gutter else right if r.x0 >= gutter else crossing).append(r)
        if len(left) < 5 or len(right) < 5:
            continue
        top, bottom = min(left[0].y, right[0].y), max(left[-1].y, right[-1].y)
        if any(top <= r.y <= bottom for r in crossing):
            continue
        # Una lista de celdas cortas no ocupa el ancho que usan las descripciones de personajes.
        if any(sum(r.x1 - r.x0 >= width * 0.20 for r in col) < 2 for col in (left, right)):
            continue
        step = max(left[0].size, right[0].size)
        gap = min(r.x0 for r in right) - max(r.x1 for r in left)
        overlap = min(left[-1].y, right[-1].y) - max(left[0].y, right[0].y)
        # Las fichas suelen compartir casi toda la altura. El último folio conserva el canal y arranca a la par.
        continuing = previous is not None and abs(x - previous) <= COLUMN_TOLERANCE
        if (gap < step or bottom - top < 0.45 * height
                or overlap < (0.12 if continuing else 0.40) * height
                or abs(left[0].y - right[0].y) > 2 * step):
            continue
        return x, [[r for r in crossing if r.y < top], left, right,
                   [r for r in crossing if r.y > bottom]]
    return None


def _merge_fragments(rows):
    if len(rows) == 1:
        return rows[0]
    return replace(rows[0], text=" ".join(r.text for r in rows), html=" ".join(r.html for r in rows),
                   x1=rows[-1].x1, bold=all(r.bold for r in rows), italic=all(r.italic for r in rows))


def _join_drop_caps(rows, body, cap_spans):
    """La línea base de la capitular puede quedar debajo de la primera línea del párrafo."""
    removed = set()
    for i, row in enumerate(rows):
        group = cap_spans.pop(id(row), None)
        if group and group[0]["size"] >= 1.8 * body:
            cap, suffix = _row(group[:1]), _row(group[1:])
            if abs(suffix.size - body) >= 0.5 or not suffix.text:
                continue
        elif row.size >= 1.8 * body and _initial(row.text):
            cap, suffix = row, None
        else:
            continue
        nearby = rows[max(0, i - 4):i] + ([suffix] if suffix else []) + rows[i + 1:i + 5]
        inset = [r for r in nearby if (abs(r.size - body) < 0.5 and not r.drop_cap and r.text
                 and _beside_initial(cap.x1, r.x0, body) and cap.y - cap.size <= r.y <= cap.y + body * 0.4)]
        if not inset:
            continue
        first, *rest = sorted(inset, key=lambda r: r.y)
        # El hueco junto a la capitular distingue «E» + «ra» de una inicial que va sola.
        gap = first.x0 - cap.x1
        word_continues = gap < body * (0.5 if first.text[:1].islower() else 0.1)
        space = "" if word_continues else " "
        cap_box = _rect([cap, first])
        first.text = cap.text + space + first.text
        first.html = cap.html + space + first.html
        first.lead = first.x0 - cap.x0 + first.lead if word_continues else cap.x1 - cap.x0
        first.box = cap_box
        first.x0 = cap.x0
        first.drop_cap = True
        for r in rest:
            r.cap_inset = True
        if suffix is None:
            removed.add(i)
        else:
            rows[i] = suffix
    return [r for i, r in enumerate(rows) if i not in removed] if removed else rows


def _note_rule(drawings, rows, height):
    """Raya corta del pie: fina, al margen izquierdo, de un sexto a la mitad del ancho del texto y en la parte baja,
    con pocas líneas debajo y ninguna cruzándola. Word la pone sobre las notas aunque vayan en la letra del cuerpo
    (el Archivista de Lunaria). Devuelve el dibujo o None."""
    if not rows:
        return None
    left, right = min(r.x0 for r in rows), max(r.x1 for r in rows)
    for d in drawings:
        r = pymupdf.Rect(d["rect"])
        below = [row for row in rows if row.y > r.y1]
        if (r.height <= 1.5 and abs(r.x0 - left) <= 3 and 0.15 <= r.width / max(right - left, 1) <= 0.5
                and r.y0 > height * 0.55 and 1 <= len(below) <= 6
                and not any(row.y - row.size < r.y1 < row.y for row in rows)
                # el subrayado de un enlace a la izquierda (créditos de World Project) va pegado bajo su línea
                and not any(-1 <= r.y0 - row.y <= row.size * 0.4 for row in rows)):
            return d
    return None


def _footnotes(rows, body, height, rule=None):
    """Separa las notas al pie de una página: filas de la mitad inferior, en letra menor que el cuerpo,
    que empiezan por una llamada; las filas siguientes en esa letra las continúan. El número puede venir
    en el mismo span que la nota («5 Los tics…», Re Zero 3): vale si la página tiene esa llamada.
    Bajo la raya del pie (rule, su y) todo es nota, en cualquier letra; sin número va con la clave "".
    Devuelve (filas del cuerpo, {número: html de la nota})."""
    refs = {n for r in rows for n in REF_MARK.findall(r.html)}
    kept, notes, current = [], {}, None
    for r in rows:
        m = REF_MARK.match(r.html) or re.match(r"(\d{1,3}|\*{1,3}|[†‡])\s+", r.html)
        small = not r.heading and r.size < body - 0.5 and r.y > height / 2
        if rule is not None and r.y > rule:
            # shortcut: las notas sin número de una página se juntan en una; separarlas pediría su sangría
            current = m[1] if m and (m[0].startswith("<") or m[1] in refs) else current or ""
            text = r.html[m.end():].strip() if m and current == m[1] else r.html
            notes[current] = _join(notes[current], text) if current in notes else text
        elif small and m and (m[0].startswith("<") or m[1] in refs):
            current = m[1]
            notes[current] = r.html[m.end():].strip()
        elif small and current is not None:
            notes[current] = _join(notes[current], r.html)
        else:
            current = None
            kept.append(r)
    return kept, notes


def _attach_notes(blocks, notes):
    """Cambia cada llamada de los bloques por su nota (dentro del párrafo, así sobrevive a editar y
    mover secciones). Una llamada sin nota queda elevada, como exponente («m²», «2¹⁰»); una nota sin llamada va al final
    del último párrafo, para no perderla. Sin párrafo (página de título), devuelve esas notas para
    que vayan en uno propio."""
    used = set()

    def note(m):
        if m[1] not in notes or m[1] in used:  # cada nota, una vez: el segundo «2» es un exponente
            return f"<sup>{m[1]}</sup>"
        used.add(m[1])
        return f'<span class="nota">{notes[m[1]]}</span>'

    for b in blocks:
        b.html = REF_MARK.sub(note, b.html)
    if "" in notes:  # nota sin número: su llamada es la única cifra pegada a una palabra («Lunaria1,»)
        calls = [(b, m) for b in blocks if b.kind == "p" for m in GLUED_CALL.finditer(b.html)]
        if len(calls) == 1:
            (b, m), = calls
            b.html = f'{b.html[:m.end(1)]}<span class="nota">{notes[""]}</span>{b.html[m.end():]}'
            used.add("")
    rest = "".join(f'<span class="nota">{text}</span>' for num, text in notes.items() if num not in used)
    last = next((b for b in reversed(blocks) if b.kind == "p" and not b.align.startswith("table")), None)
    if last is None:
        return rest
    last.html += rest
    return ""


def _norm(text):
    return re.sub(r"\d+", "#", " ".join(text.lower().split()))



def _strip_margins(pages, heights):
    """Quita encabezados y pies: líneas de las franjas que se repiten en muchas páginas."""
    def in_band(r, h):
        return r.y < h * BAND or r.y > h * (1 - BAND)

    def loose(text):  # "Einherjar Project Prólogo | 11" y "… Capítulo 3 | 25" -> "einherjar project"
        return " ".join(re.sub(r"[\W\d_]+", " ", KEYWORDS.sub(" ", _norm(text).replace("#", " "))).split())

    counts, loose_counts = collections.Counter(), collections.Counter()
    sizes = collections.defaultdict(collections.Counter)  # texto -> tamaños con que sale en las franjas
    numbers = collections.Counter()  # franja (True: la de arriba) -> páginas con un número suelto en ella
    for rows, h in zip(pages, heights):
        band = [r for r in rows if in_band(r, h)]
        counts.update({_norm(r.text) for r in band})
        numbers.update({r.y < h / 2 for r in band if _norm(r.text) == "#"})
        loose_counts.update({loose(r.text) for r in band})
        for r in band:
            sizes[_norm(r.text)][round(r.size)] += 1
    least = max(2, REPEAT * len(pages))
    repeated = {k for k, n in counts.items() if n >= least}

    def big(r):
        # El título del capítulo en la franja, mucho mayor que el encabezado pequeño que repite su texto
        # (no un tamaño algo distinto: Mitsuha 6 numera algunas páginas en otra letra)
        return r.size >= 1.3 * sizes[_norm(r.text)].most_common(1)[0][0]
    # Encabezados que cambian con el capítulo: la variante del prólogo o de las palabras del autor
    # ("Einherjar Project Palabras del autor | 230") sale en pocas páginas, pero empieza igual.
    loose_repeated = tuple(k for k, n in loose_counts.items() if n >= least and len(k) >= 6)

    def page_number(r, h):
        # Oukoku 1, págs. 26 y 146: el apartado «3» cae arriba, en la franja, y la página se numera abajo
        top = r.y < h / 2
        return _norm(r.text) == "#" and not (numbers[top] < least <= numbers[not top])

    def margin(r, h):
        if not in_band(r, h):
            return False
        # La clave suelta solo para líneas con número de página que no abren con "Capítulo…": un título
        # de capítulo en la franja superior también se queda en pocas palabras repetidas
        footer = re.search(r"\d", r.text) and not KEYWORDS.match(r.text.strip(LABEL_DECOR))
        return (page_number(r, h) or (_norm(r.text) in repeated - {"#"} and not big(r))
                or bool(footer and loose_repeated and loose(r.text).startswith(loose_repeated)))

    return [[r for r in rows if not margin(r, h)] for rows, h in zip(pages, heights)]


def _is_heading(r, body):
    if len(r.text) > 120:
        return False
    return r.size >= body * 1.3 or (r.bold and (r.size >= body * 1.1 or bool(KEYWORDS.match(r.text))))


# Mitsuha 7, pág. 54: «¡BOOOOOOM!» en negrita entre dos párrafos.
SHOUT = re.compile(r'^["“«—¡¿!?]*[^\W\d_]*([^\W\d_])\1{2,}[^\W\d_]*[!?…]+["”»]*$', re.I)


LABEL_DECOR = "»«-–—|·*~ "  # adornos alrededor de una etiqueta de capítulo: "» Capítulo 1 «", "«Prólogo»"
HEADING_DECOR = "◆◇♦■□●○◈❖✦✧★☆ "  # símbolos que adornan un título por delante o detrás: «◆Prólogo»
CHAPTER_LABEL = re.compile(
    r"(?:cap[ií]tulo|chapter|pr[oó]logo|prologue|ep[ií]logo|epilogue|interludio|interlude|anexo|parte|part"
    r"|volumen|historia\b[^:]*)(?: [\w.]+)?", re.I)


def _label(row):
    """Texto de una etiqueta de capítulo sola ("» Capítulo 1 «", "«Prólogo»", "CAPITULO UNO:"), sin
    adornos; None si la línea es otra cosa."""
    text, raw = row.text.strip(LABEL_DECOR).rstrip(":.").strip(), row.text.strip()
    # Con adorno a los dos lados: «Shadow»» es el final de un título partido («… «Absolute» + «Shadow»», Strange
    # Grief 2), no una etiqueta; quitarle el » lo dejaba sin cerrar
    marked = raw.endswith((":", ".")) or (raw[:1] in LABEL_DECOR and raw[-1:] in LABEL_DECOR)  # «Bonus Story:»
    if text and (CHAPTER_LABEL.fullmatch(text) or (marked and text != raw and len(text) <= 40)):
        return text
    return None


def _join_labels(rows):
    """Algunos PDF ponen la etiqueta del capítulo en una línea y el nombre debajo, en negrita y a
    veces más pequeño que un título: se unen en un solo título "Capítulo 1: Nombre"."""
    joined, i = [], 0
    while i < len(rows):
        row = rows[i]
        label = _label(row)
        # Sin ser título, solo si encima de un título: el número de capítulo pequeño y sin negrita de un EPUB
        if not row.heading and not (label and CHAPTER_LABEL.fullmatch(label) and i + 1 < len(rows)
                                    and rows[i + 1].heading):
            label = None
        if label is None:
            joined.append(row)
            i += 1
            continue
        names, j = [], i + 1
        while j < len(rows) and len(names) < 3:
            nxt, last = rows[j], (names[-1] if names else row)
            # Un marcador abre un título nuevo, salvo en la primera línea bajo la etiqueta: hay PDF que
            # marcan "Capitulo 1" y, en el nivel 2, su nombre (Re Zero 3). "Parte 1" no es un nombre.
            # El hueco se mide con la letra mayor: entre líneas base crece con la de abajo (Making Magic: «Chapter 3»
            # en 11 pt y el nombre en 16,5, 27 pt más abajo)
            if (len(nxt.text) > 120 or _initial(nxt.text) or not (nxt.bold or nxt.heading) or (nxt.starts and names)
                    or nxt.subtitle or SHOUT.fullmatch(nxt.text)
                    or SUBPART.fullmatch(nxt.text.strip())
                    or nxt.y - last.y >= 2.2 * max(last.size, nxt.size)
                    or (names and abs(nxt.size - names[0].size) >= 0.5)):
                break
            names.append(nxt)
            j += 1
        text = f"{label}: {' '.join(n.text for n in names)}" if names else label
        group = [row] + names
        joined.append(replace(row, text=text, html=html.escape(text), heading=True, box=_rect(group),
                              x0=min(r.x0 for r in group), x1=max(r.x1 for r in group)))
        i = j
    return joined


def _is_toc(rows):
    """Página de índice del PDF: título "Contenido" en sus primeras líneas (puede haber créditos
    encima) o al menos tres líneas con puntos o guiones hasta el número de página."""
    return (any(TOC_TITLE.fullmatch(r.text) for r in rows[:3])
            or sum(bool(DOT_LEADER.search(r.text)) for r in rows) >= 3)


def _toc_entries(rows):
    """Títulos de una página de índice: [(título, página o None)]. Un título largo sigue en la línea de abajo
    hasta la que acaba en puntos y número; una línea que empieza por palabra clave («Capítulo 11») abre otro
    aunque el de antes acabe en un número sin puntos («… mundo . 36»). Sin puntos en la página, sin páginas."""
    start = next((n + 1 for n, r in enumerate(rows[:3]) if TOC_TITLE.fullmatch(r.text.strip())), 0)  # tras «Contenido»
    leaders = any(DOT_LEADER.search(r.text) for r in rows)
    entries, text = [], ""

    def flush():
        m = re.search(r"[\s.…·]+(\d+)$", text) if leaders else None
        entries.append(((text[:m.start()] if m else text).strip(LABEL_DECOR), int(m[1]) if m else None))

    for r in rows[start:]:
        line = r.text.strip(LABEL_DECOR)  # "| Prólogo | ...... 15"
        if text and KEYWORDS.match(line):
            flush()
            text = ""
        text = f"{text} {line}".strip()
        m = DOT_LEADER.search(text)
        if m:
            entries.append((text[:m.start()].strip(LABEL_DECOR), int(m[1])))
            text = ""
    if text:
        flush()
    return [(title, page) for title, page in entries if title]


TOC_LABEL = re.compile(r"(cap[ií]tulo|chapter|pr[oó]logo|prologue|ep[ií]logo|epilogue|interludio|interlude)\d*")


def _toc_match(a, b):
    """Dos títulos son el mismo (claves de _key): iguales; uno empieza como el otro (el índice dice solo
    «Capítulo 1», o la página corta el título), sin confundir «Capítulo 1» con «Capítulo 10»; o la misma
    etiqueta («Capítulo 4: Thousand Tricks» y «Capítulo 4: Mil trucos», traducidos distinto)."""
    short, long_ = sorted((a, b), key=len)
    if len(short) < 4:
        return short == long_ and bool(short)
    if long_.startswith(short) and (len(short) >= 10 or short == long_ or not long_[len(short)].isdigit()):
        return True
    la, lb = TOC_LABEL.match(a), TOC_LABEL.match(b)
    return bool(la and lb and la[0] == lb[0] and (la[0][-1].isdigit() or not la[0].startswith(("cap", "chap"))))


def _links_only(page, rows):
    """Página cuyas líneas son casi todas enlaces a otras páginas del libro: la continuación de un índice
    (un EPUB compuesto por PyMuPDF reparte el suyo en varias páginas, y solo la primera dice «Contenido»)."""
    links = [link["from"] for link in page.get_links() if link["kind"] == pymupdf.LINK_GOTO]
    inside = sum(any(pymupdf.Point(r.x0 + 1, r.y - r.size / 3) in rect for rect in links) for r in rows)
    return bool(rows) and inside >= 0.8 * len(rows)


def _first_group(rows):
    """Primer título de una página que solo tiene títulos (el resto son duplicados decorativos)."""
    group = [rows[0]]
    for r in rows[1:]:
        if abs(r.size - rows[0].size) >= 0.5:
            break
        group.append(r)
    return group


def _key(text):
    """Clave para comparar títulos: solo letras y números (una repetición puede perder el "!")."""
    return re.sub(r"[\W_]+", "", text.lower())


def _rect(rows):
    """Rectángulo que abarca unas líneas: la caja del span no sirve (Cambria la estira), así que
    se calcula desde la línea base y el tamaño de letra. Un Block aporta su rect: así crece línea a línea."""
    boxes = [r.rect if isinstance(r, Block) else r.box or (r.x0, r.y - r.size, r.x1, r.y + r.size * 0.3) for r in rows]
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def _title(rows):
    """Clave del primer título de la página, para comparar páginas."""
    heads = [r for r in rows if r.heading]
    return _key(" ".join(r.text for r in _first_group(heads))) if heads else ""


def _frames(page, drawings):
    """Recuadros dibujados alrededor de un texto: The World's Strongest Witch 1 pone las ventanas de estado en una
    doble línea hecha de tiras finas. Un marco son tiras que se tocan con lados a izquierda y derecha y algún borde
    arriba o abajo (partido entre páginas le falta uno); también vale un rectángulo trazado de una vez."""
    pieces, boxes = [], []
    for d in drawings:
        r = pymupdf.Rect(d["rect"])
        # 12: Word parte el lado de un párrafo con borde en un trozo por línea (14 pt, el Archivista de Lunaria)
        if min(r.width, r.height) <= 4 and max(r.width, r.height) >= 12:
            pieces.append(r)
        elif ("s" in (d.get("type") or "") and r.width >= 40 and r.height >= 20
              and any(item[0] == "re" for item in d["items"])):
            boxes.append(r)
    groups = []
    for p in pieces:
        near = [g for g in groups if any((p + (-3, -3, 3, 3)).intersects(q) for q in g)]
        groups = [g for g in groups if all(g is not h for h in near)] + [[p] + [q for g in near for q in g]]
    for g in groups:
        box = pymupdf.Rect(g[0])
        for q in g[1:]:
            box |= q
        flat, tall = [q for q in g if q.width > q.height], [q for q in g if q.width <= q.height]
        if (any(abs(q.x0 - box.x0) < 6 for q in tall) and any(abs(q.x1 - box.x1) < 6 for q in tall)
                and any(abs(q.y0 - box.y0) < 6 or abs(q.y1 - box.y1) < 6 for q in flat)):
            boxes.append(box)
    area = page.rect.width * page.rect.height
    return [b for b in boxes if b.height >= 20 and b.width * b.height < 0.85 * area]


from .pdf_tables import (
    _Table,
    _TableRow,
    _cell_background,
    _cell_grid_boxes,
    _grid_edges,
    _has_grid,
    _tile_strokes,
    _table_borders,
    _table_header,
)

def _grid_tables(page, drawings, rows, infos=()):
    """Solo pide a MuPDF las mallas que pueden encerrar más de una fila y columna. infos: imágenes de la página,
    por los bordes discontinuos hechos de piezas."""
    drawings = [*drawings, *_tile_strokes(infos)]
    if not drawings:
        return []
    horizontal, vertical, fills = _grid_edges(drawings)
    fill_boxes = _cell_grid_boxes(fills)
    if not (fill_boxes or _has_grid(horizontal, vertical)) or _is_toc(rows):
        return []
    lines = [((a, y), (b, y)) for y, a, b in horizontal] + [((x, a), (x, b)) for x, a, b in vertical]
    tables, page_rows = [], rows
    for grid in page.find_tables(paths=[], add_lines=lines, add_boxes=fill_boxes, use_layout=False).tables:
        if min(grid.row_count, grid.col_count) < 2:
            continue
        box = pymupdf.Rect(grid.bbox)
        rows = _grid_rows(page, grid, fills, box)
        filled = [sum(bool(cell) for cell in row.cells) for row in rows]
        # Strange Grief 5: el pie editorial y su número caen en celdas diagonales de un dibujo.
        if not rows or max(filled) < 2 or sum(n > 0 for n in filled) < 2:
            continue
        columns = tuple(sorted({c[0] for c in grid.cells}))
        tables.append(_Table(box, columns, rows, _table_header(rows), _table_borders(box, horizontal, vertical),
                             _table_place(box, page_rows) + _table_outline(box, drawings)))
    return sorted(tables, key=lambda t: t.box.y0)


def _grid_rows(page, grid, fills, box):
    """Filas de la malla de MuPDF con sus celdas unidas: None es una celda tapada por la de su izquierda (unida a lo
    ancho) o la de arriba (a lo alto). Quita la fila o columna estrecha y vacía que deja la doble raya de Word."""
    boxes = [[pymupdf.Rect(c) if c is not None else None for c in row.cells] for row in grid.rows]
    backs = [[_cell_background(c, fills, box) if c is not None else None for c in row] for row in boxes]
    # El recorte de MuPDF toma la letra que asoma de la celda vecina («A» de «Aguja Glacial»): se estrecha
    texts = [[_rows(page, (), clip=c + (1.5, 0, -1.5, 0), ink=0, light=bg is not None) if c is not None else []
              for c, bg in zip(row, back)] for row, back in zip(boxes, backs)]
    count = len(boxes[0])
    left = [min((row[j].x0 for row in boxes if row[j] is not None), default=None) for j in range(count)]
    narrow = [min((row[j].width for row in boxes if row[j] is not None), default=0) for j in range(count)]
    keep_rows = [i for i, row in enumerate(grid.rows) if any(texts[i]) or row.bbox[3] - row.bbox[1] >= 6]
    keep_cols = [j for j in range(count) if any(texts[i][j] for i in keep_rows) or narrow[j] >= 6]
    covered, rows = set(), []
    for a, i in enumerate(keep_rows):
        cells, spans, heights, backgrounds, codes = [], [], [], [], ""
        for b, j in enumerate(keep_cols):
            c = boxes[i][j]
            if c is None and (i, j) in covered:
                continue
            span = height = 1
            if c is not None:
                for k in keep_cols[b + 1:]:
                    if boxes[i][k] is not None or left[k] is None or left[k] >= c.x1 - 1:
                        break
                    span += 1
                for k in keep_rows[a + 1:]:
                    if boxes[k][j] is not None or grid.rows[k].bbox[1] >= c.y1 - 1:
                        break
                    height += 1
                covered.update((y, x) for y in keep_rows[a:a + height] for x in keep_cols[b:b + span])
            cell = texts[i][j]
            cells.append(cell)
            spans.append(span)
            heights.append(height)
            backgrounds.append(backs[i][j])
            codes += _cell_align(c, cell)
        options = tuple(spans_options(spans) + rowspans_options(heights) + [o for o in align_options(codes) if o])
        rows.append(_TableRow(cells, grid.rows[i].bbox, tuple(backgrounds), options))
    return rows


def _cell_align(box, cell):
    """Letra de alineación de una celda por el aire a cada lado de su texto: centrada si es parejo y amplio, a la
    derecha si el texto llega al borde derecho («Recompensa» del Archivista de Lunaria)."""
    if box is None or not cell:
        return "i"
    before, after = min(r.x0 for r in cell) - box.x0, box.x1 - max(r.x1 for r in cell)
    if abs(before - after) <= 3 and min(before, after) > 8:
        return "c"
    return "d" if after <= 6 and before > after + 8 else "i"


def _table_place(box, rows):
    """Ancho y posición de una tabla más estrecha que el texto de su página («ancho-55 pos-derecha»)."""
    others = [r for r in rows if not (box.x0 - 2 <= (r.x0 + r.x1) / 2 <= box.x1 + 2 and box.y0 - 2 <= r.y <= box.y1 + 2)]
    if not others:
        return ()
    left, right = min(r.x0 for r in others), max(r.x1 for r in others)
    share = round(100 * box.width / max(right - left, 1))
    if not 20 <= share <= 95:
        return ()
    if abs((box.x0 + box.x1 - left - right) / 2) <= (right - left) * 0.05:
        return (f"ancho-{share}", "pos-centro")
    return (f"ancho-{share}", "pos-derecha") if box.x1 >= right - 6 else (f"ancho-{share}",)


def _table_outline(box, drawings):
    """Color y doble raya del borde exterior, por las rayas junto al lado izquierdo: tiras rellenas (Word) o
    rectángulos y líneas trazados. El negro o gris es el de siempre: no se anota."""
    left = []
    for d in drawings:
        stroke = "s" in (d.get("type") or "")
        for kind, *points in d["items"]:
            if kind == "re":
                r = pymupdf.Rect(points[0])
                if d.get("fill") is not None and r.width <= 3 < r.height:
                    left.append(((r.x0 + r.x1) / 2, r, d["fill"]))
                if stroke and r.height > 3:
                    left.append((r.x0, r, d.get("color")))
            elif kind == "l" and stroke and abs(points[0].x - points[1].x) < 1:
                left.append((points[0].x, pymupdf.Rect(points[0], points[1]).normalize(), d.get("color")))
    near = [(x, rgb) for x, r, rgb in left if rgb and abs(x - box.x0) <= 7 and r.y0 < box.y1 and r.y1 > box.y0]
    if not near:
        return ()
    xs = sorted({round(x) for x, _ in near})
    style = ("borde-doble",) if any(b - a >= 2.5 for a, b in zip(xs, xs[1:])) else ()
    rgb = collections.Counter(tuple(near_rgb) for _, near_rgb in near).most_common(1)[0][0]
    if max(rgb) - min(rgb) >= 0.12:
        style += ("borde-" + "".join(f"{round(c * 255):02x}" for c in rgb),)
    return style


def _borderless_tables(rows, fragments, width, body, frames):
    """Admite solo celdas breves y alineadas, separadas de la prosa por espacio."""
    tables, consumed = [], set()
    if len(fragments) < 3:
        return tables, consumed
    i = 0
    while i < len(rows):
        first = fragments.get(id(rows[i]), (None, ()))[1]
        if not first:
            i += 1
            continue
        j = i + 1
        while j < len(rows):
            current = fragments.get(id(rows[j]), (None, ()))[1]
            if (not current or len(current) != len(first) or rows[j].y - rows[j - 1].y > 3 * body
                    or any(abs(a.x0 - b.x0) > COLUMN_TOLERANCE for a, b in zip(first, current))):
                break
            j += 1
        if j - i >= 3:
            group = rows[i:j]
            cells = [fragments[id(r)][1] for r in group]
            box = pymupdf.Rect(_rect(group))
            before = rows[i - 1] if i else None
            after = rows[j] if j < len(rows) else None
            # El inventario sintético tiene rótulos breves y aire respecto a la prosa; dos párrafos llenan sus cajas.
            prose = any(r and r.x1 - r.x0 > width * 0.45 and _letters(r.text) >= 40 for r in (before, after))
            separated = (not before or group[0].y - before.y > 1.4 * body) and (
                not after or after.y - group[-1].y > 1.4 * body)
            short = all(len(c.text.split()) <= 5 and c.x1 - c.x0 < width * 0.25 and not c.text.endswith(('.', ';'))
                        for row in cells for c in row)
            started = all(max(c.x0 for c in col) - min(c.x0 for c in col) <= COLUMN_TOLERANCE
                          for col in zip(*cells))
            if prose and separated and short and started and not any(f.intersects(box) for f in frames):
                table_rows = [_TableRow([[c] for c in row], _rect(row)) for row in cells]
                tables.append(_Table(box, (), table_rows, _table_header(table_rows), BORDER_PRESETS["Ninguno"]))
                consumed.update(map(id, group))
        i = j
    return tables, consumed


LIST_MARK = re.compile(r"(?:\d{1,3}|[a-zA-Z])[.)]|[" + "■◆●▪•◇□▶►◼" + r"\-–—*]")


def _list_item(entry):
    """(html, alineación «list-…») de una fila que es elemento de lista: un número, letra o viñeta y, tras el hueco
    del tabulador de Word, su texto (el Archivista de Lunaria). entry: la de fragments; None si no lo es."""
    if entry is None or len(entry[1]) != 2 or not LIST_MARK.fullmatch(mark := entry[1][0].text):
        return None
    kind = ("decimal" if mark[0].isdigit() else "lower-alpha" if mark[0].islower() and mark[0].isalpha()
            else "upper-alpha" if mark[0].isalpha() else "disc")
    return entry[1][1].html, f"list-{kind}"


def _word_tables(page, rows, body, frames):
    """Tabla de Word sin bordes y con poco aire entre columnas (11 pt en el Archivista de Lunaria): tres o más filas
    cortas y seguidas que se parten, por huecos de más de media letra, en las mismas columnas de celdas breves,
    alineadas a la izquierda, al centro o a la derecha. MuPDF junta «puro 4» en un tramo: se parte por palabras.
    Una lista (número o viñeta y su texto) no es tabla. Devuelve (tablas, ids de las filas usadas)."""
    lines = [r for r in rows if not r.heading]
    if len(lines) < 3:
        return [], set()
    left, right = min(r.x0 for r in lines), max(r.x1 for r in lines)
    short = [r for r in lines if r.x1 - r.x0 < (right - left) * 0.7 and abs(r.size - body) < 1
             and not any(f.contains(pymupdf.Point((r.x0 + r.x1) / 2, r.y - r.size * 0.35)) for f in frames)]
    if len(short) < 3:
        return [], set()
    words = page.get_text("words")
    pieces = {}
    for r in short:
        mine = sorted((w for w in words if r.y - r.size <= (w[1] + w[3]) / 2 <= r.y + r.size * 0.3
                       and r.x0 - 1 <= w[0] and w[2] <= r.x1 + 1), key=lambda w: w[0])
        cut = [[mine[0]]] if mine else []
        for w in mine[1:]:
            if w[0] - cut[-1][-1][2] >= 0.6 * r.size:
                cut.append([w])
            else:
                cut[-1].append(w)
        if len(cut) >= 2 and all(len(c) <= 5 for c in cut) and not LIST_MARK.fullmatch(cut[0][0][4]):
            pieces[id(r)] = [Row(text := " ".join(w[4] for w in c), html.escape(text, quote=False), c[0][0],
                                 c[-1][2], r.y, r.size, r.bold) for c in cut]
    tables, consumed, i = [], set(), 0
    while i < len(lines):
        j = i
        while (j < len(lines) and id(lines[j]) in pieces
               and len(pieces[id(lines[j])]) == len(pieces[id(lines[i])])
               and (j == i or lines[j].y - lines[j - 1].y <= 2.5 * body)):
            j += 1
        group = lines[i:j]
        codes = ""
        for col in zip(*(pieces[id(r)] for r in group)) if len(group) >= 3 else ():
            for code, edge in (("i", lambda c: c.x0), ("d", lambda c: c.x1), ("c", lambda c: (c.x0 + c.x1) / 2)):
                if max(map(edge, col)) - min(map(edge, col)) <= 2:
                    codes += code
                    break
            else:
                codes = ""
                break
        if codes:
            table_rows = [_TableRow([[c] for c in pieces[id(r)]], _rect([r]), (),
                                    tuple(o for o in align_options(codes) if o)) for r in group]
            tables.append(_Table(pymupdf.Rect(_rect(group)), (), table_rows, _table_header(table_rows),
                                 BORDER_PRESETS["Ninguno"]))
            consumed.update(map(id, group))
        i = max(j, i + 1)
    return tables, consumed


from .pdf_glyphs import (
    GLYPHS,
    SYMBOLS_TTF,
    _classify,
    _glyph,
    _glyph_shapes,
    _icon,
    _inline_glyphs,
    _shape,
    _split_span,
)

def _image_info(page, digests, infos=None):
    """Imágenes dibujadas en la página, con su xref y el bbox en coordenadas de la página girada.
    La xref sale del tamaño en píxeles y los bits por componente, que no obligan a decodificar. Si dos imágenes
    de la página coinciden en eso (tiras de Re Zero 8), de la huella MD5, como get_image_info(xrefs=True):
    decodificarlas todas era un tercio del análisis de Kage 6. digests (xref -> huella) vale para todo el PDF.
    infos: page.get_image_info(), ya pedido al leer el texto de la página."""
    sizes = collections.defaultdict(list)
    for xref, _, width, height, bpc, *_ in page.get_images():
        sizes[(width, height, bpc)].append(xref)
    if all(len(xrefs) == 1 for xrefs in sizes.values()):
        # shortcut: una imagen incrustada en el contenido (sin xref) del mismo tamaño que otra de la página
        # tomaría su xref; con huella saldría 0. No se ha visto en ningún PDF.
        return [dict(info, bbox=tuple(_shown(page, info)),
                     xref=sizes.get((info["width"], info["height"], info["bpc"]), [0])[0])
                for info in (page.get_image_info() if infos is None else infos)]
    by_digest = {}
    for xref, *_ in page.get_images():
        if xref not in digests:
            digests[xref] = pymupdf.Pixmap(page.parent, xref).digest
        by_digest[digests[xref]] = xref
    return [dict(info, bbox=tuple(_shown(page, info)), xref=by_digest.get(info["digest"], 0))
            for info in page.get_image_info(hashes=True)]


def _shown(page, info):
    """bbox de una imagen tal como se ve: get_image_info lo da sin girar y page.rect va girado (Re Zero 8)."""
    return pymupdf.Rect(info["bbox"]) * page.rotation_matrix


class _ImageClips(pymupdf.mupdf.FzDevice2):
    """Lee los recortes activos sin rasterizar. MuPDF da el bbox entero en get_image_info()."""

    def __init__(self):
        super().__init__()
        self.boxes = collections.defaultdict(collections.deque)
        self.shapes = []
        self.use_virtual_fill_image()
        self.use_virtual_fill_image_mask()
        self.use_virtual_clip_path()
        self.use_virtual_pop_clip()

    def clip_path(self, ctx, path, even_odd, ctm, scissor):
        if not pymupdf.mupdf.ll_fz_path_is_rect(path, ctm):
            self.shapes.append(self.m_internal.container_len)

    def pop_clip(self, ctx):
        if self.shapes and self.shapes[-1] > self.m_internal.container_len:
            self.shapes.pop()

    def fill_image(self, ctx, image, ctm, alpha, params):
        matrix = pymupdf.Matrix(ctm.a, ctm.b, ctm.c, ctm.d, ctm.e, ctm.f)
        box = pymupdf.Rect(0, 0, 1, 1) * matrix
        clip = self.fz_device_current_scissor().internal()
        self.boxes[self.key(box)].append((pymupdf.Rect(clip.x0, clip.y0, clip.x1, clip.y1), bool(self.shapes)))

    def fill_image_mask(self, ctx, image, ctm, colorspace, color, alpha, params):
        self.fill_image(ctx, image, ctm, alpha, params)

    @staticmethod
    def key(box):
        return tuple(round(v, 2) for v in box)


@dataclass
class _Picture:
    box: pymupdf.Rect
    xrefs: frozenset
    raw_xref: int
    repeated: bool
    share: float


def _touching_strips(a, b):
    # Re Zero 7–8: la junta puede solaparse un poco por el redondeo; los otros dos bordes se alinean.
    return ((min(abs(a.y1 - b.y0), abs(b.y1 - a.y0)) < 2 and abs(a.x0 - b.x0) < 2 and abs(a.x1 - b.x1) < 2)
            or (min(abs(a.x1 - b.x0), abs(b.x1 - a.x0)) < 2 and abs(a.y0 - b.y0) < 2 and abs(a.y1 - b.y1) < 2))


def _images(page, infos, uses):
    """Regiones visibles, de mayor a menor. Junta las tiras antes de medirlas (Re Zero 7–8)."""
    area, pictures = abs(page.rect), []
    if not any(abs(pymupdf.Rect(info["bbox"]) & page.rect) >= 0.002 * area for info in infos):
        return pictures  # en páginas de prosa solo hay glifos y adornos
    device = _ImageClips()
    mupdf = pymupdf.mupdf
    mupdf.fz_run_page_contents(page.this, device, mupdf.FzMatrix(), mupdf.FzCookie())
    for info in infos:
        original = pymupdf.Rect(info["bbox"])
        clips = device.boxes.get(device.key(original))
        clip, shaped = clips.popleft() if clips else (page.rect, False)
        shown = original & page.rect
        box = shown & clip
        if box.is_empty:
            continue
        matrix = pymupdf.Matrix(*info["transform"]) * page.rotation_matrix
        rotated = matrix.a <= 0 or matrix.d <= 0 or abs(matrix.b) > 0.001 or abs(matrix.c) > 0.001
        xref = info["xref"]
        # Maryoku 5: el borde de la hoja corta menos de un píxel a 150 ppp. Se conserva la lámina sin la prosa.
        clipped = (shaped or any(abs(a - b) > 0.01 for a, b in zip(box, shown))
                   or any(abs(a - b) > 0.48 for a, b in zip(shown, original)))
        raw = xref if not (clipped or rotated) else 0
        repeated = uses.get(xref, 0) > 2
        xrefs = frozenset((xref,)) if xref else frozenset()
        while hit := next((p for p in pictures if p.repeated == repeated and _touching_strips(p.box, box)), None):
            pictures.remove(hit)
            box |= hit.box
            xrefs |= hit.xrefs
            raw = 0
        pictures.append(_Picture(box, xrefs, raw, repeated, abs(box) / area))
    return sorted(pictures, key=lambda p: -p.share)


def _image_coverage(page, boxes):
    """Área de las cajas, sin sumar dos veces un solape de la sobrecubierta de Eminence 7."""
    if len(boxes) < 2:
        return abs(boxes[0]) / abs(page.rect) if boxes else 0
    edges = sorted({x for box in boxes for x in (box.x0, box.x1)})
    area = 0
    for left, right in zip(edges, edges[1:]):
        end = height = 0
        for y0, y1 in sorted((b.y0, b.y1) for b in boxes if b.x0 < right and b.x1 > left):
            height += max(0, y1 - max(y0, end))
            end = max(end, y1)
        area += (right - left) * height
    return area / abs(page.rect)


def _ornaments(page, rows, infos, before=()):
    """Posición vertical de los adornos que hacen de separador de escena (Kage, Nageki): imágenes
    pequeñas, centradas, con texto debajo y solas en su altura; con texto encima, fuera de los márgenes. before:
    los bbox de las imágenes de la página anterior."""
    width, height = page.rect.width, page.rect.height
    found = []
    for info in infos:
        x0, y0, x1, y1 = info["bbox"]
        below = [r for r in rows if r.y > y1]
        # The World's Strongest Witch 86 y 144, Nageki, Megami, Kage: la escena cambia con la página y el adorno la
        # abre, sin texto encima. No lo es: lo que sigue a un título (decoración del capítulo), la misma imagen en
        # el mismo sitio de la página anterior (cabecera), una imagen ancha (título hecho imagen de Mitsuha, logo
        # de J-Novel: los adornos son de ancho/alto ≤ 1,22) ni otra con una imagen entre ella y el texto
        first = min(below, key=lambda r: r.y) if below else None
        top = (first and not first.heading and not any(r.y < y0 for r in rows) and x1 - x0 <= 1.5 * (y1 - y0)
               and not any(other is not info and y1 - 1 <= other["bbox"][1] < first.y for other in infos)
               and not any(all(abs(a - b) < 1 for a, b in zip(info["bbox"], box)) for box in before))
        above = max((r for r in rows if r.y < y0), key=lambda r: r.y, default=None)
        # Eminence 7: el adorno puede cerrar la página (la escena sigue en la siguiente, pág. 58); la raya justo
        # bajo un título («Afterword», pág. 246) o pegada bajo su línea (el enlace de los créditos de Re Zero 6)
        # es su subrayado
        underline = above and (above.heading or y0 - above.y < 0.5 * above.size)
        # Mitsuha 4, pág. 190: «Ilustrador», título dorado hecho imagen, ancho. Los adornos son grises o negros
        title = x1 - x0 >= 2.5 * (y1 - y0) and info["xref"] and _colorful(page.parent, info["xref"])
        if (x1 - x0 < 0.3 * width and y1 - y0 < 0.1 * height and abs((x0 + x1) / 2 - width / 2) < 0.15 * width
                and not title
                and (top or BAND * height < (y0 + y1) / 2 < (1 - BAND) * height and above and not underline)
                # The World's Strongest Witch: la flecha de «Lv. 2 → Lv. 3» y el ♡ o ♪ al final de una línea corta son
                # imágenes en la línea (una línea base cruza su altura); la línea que empieza justo debajo de un adorno
                # (Kage 5, pág. 99) no cuenta
                and not any(y0 < r.y < y1 + 0.3 * r.size for r in rows)):
            found.append(((y0 + y1) / 2, info))
    return sorted(found, key=lambda f: f[0])  # [(posición vertical, info)], de arriba abajo


def _drawn(page, drawings=None):
    """Dibujos de trazos de la página agrupados en cajas, como las imágenes de _image_info ({"bbox", "xref": 0}):
    Eminence 7 dibuja su separador de escena (dos barras y una raya) sin imagen ni texto. El fondo de página
    no cuenta. drawings: page.get_drawings(), compartido con _frames."""
    drawings = page.get_drawings() if drawings is None else drawings
    if len(drawings) > 300:
        # shortcut: agrupar es cuadrático (2000 trazos, 22 s); una página así es una ilustración vectorial, no
        # un separador. Si un PDF dibuja su separador en una página tan cargada, agrupar con una rejilla
        return []
    boxes = []
    for d in drawings:
        r = pymupdf.Rect(d["rect"]) + (-1, -1, 1, 1)  # una línea recta no tiene alto: sin margen no se toca con nada
        if abs(r) > 0.05 * abs(page.rect):
            continue
        while hit := next((b for b in boxes if b.intersects(r)), None):
            boxes.remove(hit)
            r |= hit
        boxes.append(r)
    return [{"bbox": tuple(b), "xref": 0, "drawn": True} for b in boxes]


def _colorful(doc, xref):
    """¿Imagen de color? Media de saturación de la tinta (lo que no es fondo claro): los adornos-separador
    medidos van de 0 a 9 (negros o grises); el título dorado «Ilustrador» de Mitsuha 4, 183."""
    try:
        pix = _rgb(pymupdf.Pixmap(doc, xref), alpha=False)
    except Exception:
        return False
    if pix.n != 3:  # en gris: sin color
        return False
    pix = pymupdf.Pixmap(pix, 40, 40, None)  # muestra pequeña: basta para el color
    data = pix.samples
    ink = [data[i:i + 3] for i in range(0, len(data), 3) if min(data[i:i + 3]) < 230]
    return bool(ink) and sum(max(p) - min(p) for p in ink) / len(ink) > 60


def _ornament_image(doc, page, info):
    """La imagen de un adorno-separador, por si se quiere el original: la incrustada o, si va dibujado, su dibujo."""
    if info["xref"]:
        return _extract(doc, info["xref"])
    return page.get_pixmap(dpi=200, clip=info["bbox"], alpha=True).tobytes("png") if info.get("drawn") else b""



def _with_mask(pix, mask):
    """Aplica una máscara de transparencia. PyMuPDF a veces entrega la imagen con un canal alfa
    opaco y la forma en la máscara aparte: ese alfa se descarta y manda la máscara."""
    if pix.alpha:
        pix = pymupdf.Pixmap(pix, 0)
    return pymupdf.Pixmap(pix, mask)


def _extract(doc, xref):
    """Imagen incrustada tal como está en el PDF, sin el texto que tenga encima. Con transparencia
    (logos), en PNG para conservarla: sin el canal alfa, un logo negro con la forma en la
    transparencia quedaría como un rectángulo negro. Sin transparencia, en JPEG."""
    pix = pymupdf.Pixmap(doc, xref)
    smask = doc.extract_image(xref).get("smask")
    if smask:  # la forma está en la máscara: se aplica siempre, aunque la imagen ya traiga un alfa
        mask = pymupdf.Pixmap(doc, smask)
        if (mask.width, mask.height) == (pix.width, pix.height):
            pix = _with_mask(pix, mask)
    pix = _rgb(pix)
    if pix.alpha:
        return pix.tobytes("png")
    return _jpeg(pix, 85)


def _illustration(page, images, rows):
    """Ilustraciones entre líneas (Re Zero 7–8) y la que lleva prosa encima (Maryoku 5)."""
    figures, overlay = [], None
    for picture in images:
        if picture.share < 0.15:
            break
        if picture.repeated:
            continue
        box = picture.box
        overlap = next((r for r in rows if box.y0 + 0.3 * r.size < r.y < box.y1 + 0.65 * r.size), None)
        if overlap:
            # Re Zero 6: el margen blanco de la última tira llega hasta la prosa. El blanco separa la figura.
            top = overlap.y - overlap.size
            band = pymupdf.Rect(box.x0, top - 2, box.x1, top)
            if top > box.y0 + box.height * 0.8 and min(page.get_pixmap(clip=band, colorspace=pymupdf.csGRAY).samples) >= 245:
                picture.box = pymupdf.Rect(box.x0, box.y0, box.x1, top)
                picture.raw_xref = 0
            else:
                if picture is images[0] and picture.share >= 0.5:
                    overlay = picture  # la prosa sigue abierta al cambiar de página
                continue
        # Las piezas superpuestas de la sobrecubierta de Eminence 7 no son ilustraciones sueltas.
        if any(other is not picture and not other.repeated and abs(other.box & box) > 0.1 * abs(box)
               for other in images):
            continue
        figures.append(picture)
    return sorted(figures, key=lambda p: p.box.y1), overlay


def _caption(row, box, right):
    """Pie corto y próximo al borde de la ilustración, centrado o en cursiva."""
    # Re Zero 7: una línea que llena la caja de prosa puede parecer centrada bajo una ilustración ancha.
    full_line = right - row.x1 < 0.5 * row.size and row.x1 - row.x0 > 0.65 * box.width
    if (row.starts or KEYWORDS.match(row.text) or len(row.text) > 90 or full_line
            or not 0 < row.y - box.y1 < 2.2 * row.size):
        return None
    centered = abs((row.x0 + row.x1 - box.x0 - box.x1) / 2) < 0.06 * box.width
    if row.x0 >= box.x0 - row.size and row.x1 <= box.x1 + row.size and (centered or row.italic):
        return "center" if centered else ""
    return None


def _picture_image(doc, page, picture):
    if picture.raw_xref:
        return _extract(doc, picture.raw_xref)
    return _render(page, clip=picture.box)


def _render(page, crop=False, clip=None, images=None):
    """La página como JPEG. Con crop, solo la zona de la ilustración: rara vez llega al borde exacto
    de la página (medido: 0,2 a 2,8 pt) y el blanco del papel se veía como un marco. El recorte entra
    1 pt para no dejar píxeles a medias con el blanco."""
    if crop:
        art = pymupdf.Rect()
        for info in page.get_image_info():
            art |= _shown(page, info) & page.rect
        if abs(art) >= 0.5 * abs(page.rect):
            clip = art + (1, 1, -1, -1)
            if images is not None:
                visible = pymupdf.Rect()
                for picture in images:
                    visible |= picture.box
                clip &= visible  # Strange Grief 8: el margen de 1 pt ya quita el recorte del borde
    return _jpeg(page.get_pixmap(dpi=150, clip=clip), 85)



def _join(a, b):
    """Une dos líneas de un párrafo; una palabra partida con guion se junta aunque haya etiquetas.
    Un honorífico tras el guion ("Gilbert-" / "kun") no es una palabra partida: conserva el guion."""
    if re.search(r"\w-$", TAGS.sub("", a)) and TAGS.sub("", b)[:1].islower():
        if re.search(r"(?:^|\s)-[^\s-][^-]*\w-$", TAGS.sub("", a)):  # cierra un inciso: «-dijo Subaru-»
            return f"{a} {b}"
        if re.match(r"[^\W\d_]*", TAGS.sub("", b)).group().lower() in HONORIFICS:
            return a + b
        i = a.rindex("-")  # el guion final; detrás solo puede haber etiquetas de cierre
        return a[:i] + a[i + 1:] + b
    # «Adobe-» / «InDesign», «Jean-» / «Pierre»: compuesto partido por su guion, que se queda sin espacio
    if (re.search(r"\w-$", TAGS.sub("", a)) and TAGS.sub("", b)[:1].isupper()
            and not re.search(r"(?:^|\s)-[^\s-][^-]*\w-$", TAGS.sub("", a))):
        return a + b
    return f"{a} {b}"


