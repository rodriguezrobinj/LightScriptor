"""Geometría del PDF y extracción de filas, columnas, notas, marcos y tablas."""

import collections
import html
import re
import statistics
import unicodedata
from dataclasses import replace

import pymupdf

from .language import HONORIFICS, SOFT_HYPHEN
from .markup import BAD_XML, BORDER_PRESETS, TAGS, _letters
from .markup_tables import align_options, rowspans_options, spans_options
from .model import Row
from .pdf_glyphs import _inline_glyphs
from .pdf_headings import _initial, _is_toc, _rect
from .pdf_lines import close_tracked, furigana, one_link, web_links
from .pdf_tables import (
    _Table,
    _TableRow,
    _cell_background,
    _cell_grid_boxes,
    _grid_edges,
    _has_grid,
    _table_borders,
    _table_header,
    _tile_strokes,
)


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
    # 1,1: la <sup> de los PDF que hace la app mide el 83 % de su texto; ahí basta que MuPDF la dé por elevada
    smaller = 1.1 if s["flags"] & pymupdf.TEXT_FONT_SUPERSCRIPT else 1.25
    near = [t for t in spans if t is not s and t["size"] >= s["size"] * smaller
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
    if s.get("uri"):
        core = f'<a href="{html.escape(s["uri"])}">{core}</a>'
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
    # La sangría japonesa es un espacio ancho escrito: «　彼は…»
    inset = (len(raw) - len(raw.lstrip("\u3000"))) * spans[0]["size"]
    # Tramos seguidos con la misma raya: un solo <u> o <s>
    return Row(" ".join(raw.split()), one_link(re.sub(r"</([us])><\1>", "", "".join(parts).strip())),
               spans[0]["bbox"][0] + inset, spans[-1]["bbox"][2], spans[0]["origin"][1],
               round(main["size"], 1), all(_bold(s) for s in spans), lead=lead, italic=bool(raw) and italic,
               typeface=(main["font"], main.get("color", 0), main["flags"] & 18))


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


def _rows(page, infos, cap_spans=None, fragments=None, *, clip=None, exclude=(), ink=None, light=False,
          stamps=None):
    """Agrupa los spans por línea base: el texto justificado parte una línea en varios spans.
    Las líneas que no van en horizontal se saltan: son el encabezado y el pie de una página girada
    para una ilustración apaisada (Re Zero 6), que quedarían en mitad de la página como títulos.
    Sin TEXT_PRESERVE_IMAGES: el dict copiaba los bytes de cada imagen y aquí solo cuenta el texto (Maryoku 1: 1,5 s).
    TEXT_COLLECT_STYLES marca el subrayado, el tachado y el resaltado que el PDF dibuja aparte del texto.
    stamps: quita las marcas de agua o apunta lo que puede serlo (pdf_lines.Stamps).
    ink: color del texto normal (por defecto, el que más letras pinta); light: hay fondo, el blanco se ve."""
    # sin TEXT_PRESERVE_LIGATURES: «ﬁn» no casa con «fin» al buscar, corregir ni partir palabras
    flags = (pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES & ~pymupdf.TEXT_PRESERVE_LIGATURES
             ) | pymupdf.TEXT_COLLECT_STYLES
    textpage = page.get_textpage(flags=flags, clip=clip)
    first_words = {(w[5], w[6]): w for w in textpage.extractWORDS() if w[7] == 0}
    spans, page_blocks = [], textpage.extractDICT()["blocks"]
    close_tracked(page, page_blocks, flags, clip)
    for block in page_blocks:
        for i, line in enumerate(block.get("lines", [])):
            if abs(line["dir"][0]) <= 0.9:
                continue
            line_spans = [s for s in line["spans"] if BAD_XML.sub("", s["text"]).strip()]
            for k, s in enumerate(line_spans):
                s["text"] = unicodedata.normalize("NFC", s["text"])  # «é» en dos piezas: la letra y su tilde
                s["seq"] = len(spans) + k  # orden de lectura de MuPDF, para los empates de _row
            if line_spans:
                line_spans[0]["lead_word"] = first_words.get((block["number"], i))
                spans.extend(line_spans)
    spans = furigana(spans)
    if stamps is not None:
        spans = stamps.prose(page.number, spans, page.rect.height)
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
    spans = web_links(page, spans, flags, clip)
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


def _column_layout(rows, fragments, width, height, previous=None, known=()):
    """Devuelve el canal y los grupos de lectura si hay dos bloques de prosa paralelos. known: los canales de otras páginas
    del libro; con uno de esos vale una columna derecha de pocas líneas, que se mezclaba renglón a renglón con la izquierda."""
    # La p. 317 de Farming Life 2 acaba en la segunda columna, con solo cinco líneas en ese lado.
    if len(rows) < 10:
        return None
    parts = [p for r in rows for p in fragments.get(id(r), (None, (r,)))[1]] if fragments else rows
    # El canal de las fichas cae cerca del centro y la columna derecha repite su inicio en varias líneas largas.
    starts = collections.Counter(round(p.x0) for p in parts if width * 0.35 < p.x0 < width * 0.65
                                 and p.x1 - p.x0 >= width * 0.12)
    likely = [x for x, _ in starts.most_common() if sum(starts[k] for k in range(x - COLUMN_TOLERANCE, x + COLUMN_TOLERANCE + 1)) >= 3]
    # Veinte renglones seguidos que no pasan de media hoja son la columna de una novela: basta un comienzo de la derecha
    lines = [p.x1 - p.x0 for p in parts if p.x0 < width * 0.35]
    solid = len(lines) >= 20 and statistics.median(lines) >= 0.3 * width
    if solid and starts:
        likely.append(min(starts))
    for x in known or likely:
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
        # El último folio conserva el canal y acaba donde sea: tres líneas bastan
        continuing = previous is not None and abs(x - previous) <= COLUMN_TOLERANCE
        if len(left) < 5 or len(right) < (1 if known else 3 if continuing or solid else 5):
            continue
        # Un título corto no pasa del canal, pero va encima de las dos: cuenta como los que lo cruzan
        while len(left) > 5 and left[0].size > left[-1].size + 0.5 and left[0].y < right[0].y - 2 * right[0].size:
            crossing.insert(0, left.pop(0))
        top, bottom = min(left[0].y, right[0].y), max(left[-1].y, right[-1].y)
        if any(top <= r.y <= bottom for r in crossing):
            continue
        # Una lista de celdas cortas no ocupa el ancho que usan las descripciones de personajes.
        if any(sum(r.x1 - r.x0 >= width * 0.20 for r in col) < (1 if known and col is right else 2) for col in (left, right)):
            continue
        step = max(left[0].size, right[0].size)
        gap = min(r.x0 for r in right) - max(r.x1 for r in left)
        overlap = min(left[-1].y, right[-1].y) - max(left[0].y, right[0].y)
        # Las fichas suelen compartir casi toda la altura. La última hoja de una novela, no: la derecha se queda a medias,
        # pero sus renglones son tan largos como los de la izquierda
        long = all(statistics.median(r.x1 - r.x0 for r in col) >= 0.3 * width for col in (left, right))
        if (gap < step or bottom - top < 0.45 * height
                or overlap < (0 if continuing or known or solid else 0.12 if long else 0.40) * height
                or abs(left[0].y - right[0].y) > 2 * step):
            continue
        return x, [sorted((r for r in crossing if r.y < top), key=lambda r: r.y), left, right,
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
        level = [r for r in nearby if (abs(r.size - body) < 0.5 and not r.drop_cap and r.text and r.x0 >= cap.x1 - 0.2 * body
                 and cap.y - cap.size <= r.y <= cap.y + body * 0.4)]
        inset = [r for r in level if _beside_initial(cap.x1, r.x0, body)]
        if not inset:
            continue
        # Word guarda la sangría del párrafo: su primera línea empieza más allá que las otras pegadas a la capitular.
        above = [r for r in level if r.y < min(o.y for o in inset) and r.x0 - cap.x1 < 5 * body][-1:]
        first, *rest = above + sorted(inset, key=lambda r: r.y)
        # El hueco junto a la capitular distingue «E» + «ra» de una inicial que va sola.
        gap = inset[0].x0 - cap.x1 if above else first.x0 - cap.x1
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


def _stroke_groups(pieces):
    """Las tiras que se tocan con 3 pt de tolerancia, por grupos. Barre la página en una dirección y compara cada tira solo
    con las que siguen a su altura: antes cada una volvía a mirar al mismo vecino cada 3 pt, y 2.000 trazos cruzados
    tardaban 7 s."""
    parents = list(range(len(pieces)))

    def root(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    spans = [(p.x0, p.x1, p.y0, p.y1) for p in pieces]
    if sum(x1 - x0 - y1 + y0 for x0, x1, y0, y1 in spans) > 0:  # casi todas tumbadas: de arriba abajo coinciden menos
        spans = [(y0, y1, x0, x1) for x0, x1, y0, y1 in spans]
    full = [not p.is_empty for p in pieces]
    near = []
    for i in sorted(range(len(pieces)), key=spans.__getitem__):
        a0, a1, b0, b1 = spans[i]
        a0, b0, b1 = a0 - 3, b0 - 3, b1 + 3
        near = [q for q in near if q[0] > a0]
        # Un segmento sin área solo se une a una tira anterior que sí la tiene
        touching = {parents[j] for _, q0, q1, j in near if q0 < b1 and q1 > b0 and full[j if j < i else i]}
        tops = {i, *map(root, touching)}
        for top in tops:
            parents[top] = max(tops)
        near.append((a1, b0 + 3, b1 - 3, i))
    groups = collections.defaultdict(list)
    for i, p in enumerate(pieces):
        groups[root(i)].append(p)
    for i in sorted(groups):  # mismo orden que al añadir cada grupo por su última tira
        yield groups[i]


def _frames(page, drawings):
    """Recuadros dibujados alrededor de un texto: The World's Strongest Witch 1 pone las ventanas de estado en una
    doble línea hecha de tiras finas. Un marco son tiras que se tocan con lados a izquierda y derecha y algún borde
    arriba o abajo (partido entre páginas le falta uno); también vale un rectángulo trazado de una vez."""
    pieces, boxes = [], []
    for d in drawings:
        r = d["rect"] if isinstance(d["rect"], pymupdf.Rect) else pymupdf.Rect(d["rect"])
        # 12: Word parte el lado de un párrafo con borde en un trozo por línea (14 pt, el Archivista de Lunaria)
        if min(r.width, r.height) <= 4 and max(r.width, r.height) >= 12:
            pieces.append(r)
        elif ("s" in (d.get("type") or "") and r.width >= 40 and r.height >= 20
              and any(item[0] == "re" for item in d["items"])):
            boxes.append(r)
    for g in _stroke_groups(pieces):
        if len(g) == 1:
            continue
        box = pymupdf.Rect(g[0])
        for q in g[1:]:
            box |= q
        flat, tall = [q for q in g if q.width > q.height], [q for q in g if q.width <= q.height]
        if (any(abs(q.x0 - box.x0) < 6 for q in tall) and any(abs(q.x1 - box.x1) < 6 for q in tall)
                and any(abs(q.y0 - box.y0) < 6 or abs(q.y1 - box.y1) < 6 for q in flat)):
            boxes.append(box)
    area = page.rect.width * page.rect.height
    return [b for b in boxes if b.height >= 20 and b.width * b.height < 0.85 * area]


def _grid_tables(page, drawings, rows, infos=(), joins=None):
    """Solo pide a MuPDF las mallas que pueden encerrar más de una fila y columna. infos: imágenes de la página,
    por los bordes discontinuos hechos de piezas. joins(tabla): ¿sigue en la página de al lado? Solo entonces vale una
    tabla de una fila: suelta, es un recuadro partido en columnas."""
    drawings = [*drawings, *_tile_strokes(infos)]
    if not drawings:
        return []
    horizontal, vertical, fills = _grid_edges(drawings)
    fill_boxes = _cell_grid_boxes(fills)
    if not (fill_boxes or _has_grid(horizontal, vertical) or joins and len(vertical) >= 3) or _is_toc(rows):
        return []
    lines = [((a, y), (b, y)) for y, a, b in horizontal] + [((x, a), (x, b)) for x, a, b in vertical]
    tables, page_rows = [], rows
    for grid in page.find_tables(paths=[], add_lines=lines, add_boxes=fill_boxes, use_layout=False).tables:
        if grid.col_count < 2 or grid.row_count < 2 and not joins:
            continue
        box = pymupdf.Rect(grid.bbox)
        rows = _grid_rows(page, grid, fills, box)
        filled = [sum(bool(cell) for cell in row.cells) for row in rows]
        # Strange Grief 5: el pie editorial y su número caen en celdas diagonales de un dibujo.
        if not rows or max(filled) < 2:
            continue
        columns = tuple(sorted({c[0] for c in grid.cells}))
        table = _Table(box, columns, rows, _table_header(rows), _table_borders(box, horizontal, vertical),
                       _table_place(box, page_rows) + _table_outline(box, drawings))
        if sum(n > 0 for n in filled) >= 2 or joins and joins(table):
            tables.append(table)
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


UNSPACED = re.compile("[\u3000-\u30ff\u3400-\u9fff\uf900-\ufaff\uff00-\uffef]")


def _join(a, b, hyphens=None):
    """Une dos líneas de un párrafo; una palabra partida con guion se junta aunque haya etiquetas.
    Un honorífico tras el guion ("Gilbert-" / "kun") no es una palabra partida: conserva el guion."""
    if re.search(r"\w-$", TAGS.sub("", a)) and TAGS.sub("", b)[:1].islower():
        if re.search(r"(?:^|\s)-[^\s-][^-]*\w-$", TAGS.sub("", a)):  # cierra un inciso: «-dijo Subaru-»
            return f"{a} {b}"
        if re.match(r"[^\W\d_]*", TAGS.sub("", b)).group().lower() in HONORIFICS:
            return a + b
        if hyphens and hyphens.between(a, b):  # «medio-» / «elfo»
            return a + b
        i = a.rindex("-")  # el guion final; detrás solo puede haber etiquetas de cierre
        return a[:i] + a[i + 1:] + b
    # «Adobe-» / «InDesign», «Jean-» / «Pierre»: compuesto partido por su guion, que se queda sin espacio
    if (re.search(r"\w-$", TAGS.sub("", a)) and TAGS.sub("", b)[:1].isupper()
            and not re.search(r"(?:^|\s)-[^\s-][^-]*\w-$", TAGS.sub("", a))):
        return a + b
    if b.startswith("<a ") and a.endswith("</a>"):  # un enlace que sigue en la otra línea
        return one_link(f"{a} {b}")
    ends, starts = TAGS.sub("", a)[-1:], TAGS.sub("", b)[:1]
    if ends and starts and UNSPACED.match(ends) and UNSPACED.match(starts):  # japonés y chino no separan palabras
        return a + b
    return f"{a} {b}"


