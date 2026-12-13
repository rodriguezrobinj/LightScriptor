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


def _row(spans):
    spans.sort(key=lambda s: s["origin"][0])
    texts, parts = [], []
    italic, native_word = True, None
    for k, (prev, s) in enumerate(zip([None] + spans, spans)):
        t = BAD_XML.sub("", s["text"])
        if s.get("ref"):  # fuera del texto plano: no cuenta para títulos ni párrafos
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
        part = s.get("icon") or html.escape(t, quote=False)
        if _italic(s):
            part = f"<i>{part}</i>"
        elif not s.get("icon"):
            italic = False
        if _bold(s):
            part = f"<b>{part}</b>"
        parts.append(part)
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
    return Row(" ".join(raw.split()), "".join(parts).strip(),
               spans[0]["bbox"][0], spans[-1]["bbox"][2], spans[0]["origin"][1],
               round(main["size"], 1), all(_bold(s) for s in spans), lead=lead, italic=bool(raw) and italic,
               typeface=(main["font"], main.get("color", 0), main["flags"] & 18))


CAP_DECOR = ' \t«»“”‘’"\'「」—–-'


def _initial(text):
    letters = text.strip(CAP_DECOR)
    return 1 <= len(letters) <= 2 and letters.isalpha()


def _beside_initial(cap_right, left, size):
    return -0.2 * size <= left - cap_right <= size


def _append_rows(rows, group, cap_spans, fragments):
    row = _row(group)
    rows.append(row)
    if fragments is not None and len(group) > 1:
        # En Farming Life 2 la justificación deja huecos de hasta 19 pt, y el canal mide 33 pt.
        cuts = [i for i, (a, b) in enumerate(zip(group, group[1:]), 1)
                if b["bbox"][0] - a["bbox"][2] >= 2 * min(a["size"], b["size"])]
        if cuts:
            # Retiene la fila aunque se quite como pie: su id no debe pasar a una fila del OCR.
            fragments[id(row)] = (row, [_row(group[a:b]) for a, b in zip([0, *cuts], [*cuts, len(group)])])
    if cap_spans is not None and len(group) > 1:
        first, second = group[:2]
        # Mitsuha: conserva la fila completa hasta comprobar que la letra grande acompaña al cuerpo.
        if (first["size"] >= 1.8 * second["size"] and _initial(first["text"])
                and _beside_initial(first["bbox"][2], second["bbox"][0], second["size"])):
            cap_spans[id(row)] = group


def _rows(page, infos, cap_spans=None, fragments=None, *, clip=None, exclude=()):
    """Agrupa los spans por línea base: el texto justificado parte una línea en varios spans.
    Las líneas que no van en horizontal se saltan: son el encabezado y el pie de una página girada
    para una ilustración apaisada (Re Zero 6), que quedarían en mitad de la página como títulos.
    Sin TEXT_PRESERVE_IMAGES: el dict copiaba los bytes de cada imagen y aquí solo cuenta el texto (Maryoku 1: 1,5 s)."""
    flags = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    textpage = page.get_textpage(flags=flags, clip=clip)
    first_words = {(w[5], w[6]): w for w in textpage.extractWORDS() if w[7] == 0}
    spans = []
    for block in textpage.extractDICT()["blocks"]:
        for i, line in enumerate(block.get("lines", [])):
            if abs(line["dir"][0]) <= 0.9:
                continue
            line_spans = [s for s in line["spans"] if BAD_XML.sub("", s["text"]).strip()]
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
            _append_rows(rows, group, cap_spans, fragments)
            group = []
        largest = max(largest, s["size"]) if group else s["size"]
        group.append(s)
    if group:
        _append_rows(rows, group, cap_spans, fragments)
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


def _footnotes(rows, body, height):
    """Separa las notas al pie de una página: filas de la mitad inferior, en letra menor que el cuerpo,
    que empiezan por una llamada; las filas siguientes en esa letra las continúan. El número puede venir
    en el mismo span que la nota («5 Los tics…», Re Zero 3): vale si la página tiene esa llamada.
    Devuelve (filas del cuerpo, {número: html de la nota})."""
    refs = {n for r in rows for n in REF_MARK.findall(r.html)}
    kept, notes, current = [], {}, None
    for r in rows:
        m = REF_MARK.match(r.html) or re.match(r"(\d{1,3}|\*{1,3}|[†‡])\s+", r.html)
        small = not r.heading and r.size < body - 0.5 and r.y > height / 2
        if small and m and (m[0].startswith("<") or m[1] in refs):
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
    mover secciones). Una llamada sin nota vuelve a ser texto («m²»); una nota sin llamada va al final
    del último párrafo, para no perderla. Sin párrafo (página de título), devuelve esas notas para
    que vayan en uno propio."""
    used = set()

    def note(m):
        if m[1] not in notes or m[1] in used:  # cada nota, una vez: el segundo «2» es un exponente
            return m[1]
        used.add(m[1])
        return f'<span class="nota">{notes[m[1]]}</span>'

    for b in blocks:
        b.html = REF_MARK.sub(note, b.html)
    rest = "".join(f'<span class="nota">{text}</span>' for num, text in notes.items() if num not in used)
    last = next((b for b in reversed(blocks) if b.kind == "p"), None)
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
        if min(r.width, r.height) <= 4 and max(r.width, r.height) >= 20:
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
    _table_borders,
    _table_header,
)

def _grid_tables(page, drawings, rows):
    """Solo pide a MuPDF las mallas que pueden encerrar más de una fila y columna."""
    if not drawings:
        return []
    horizontal, vertical, fills = _grid_edges(drawings)
    fill_boxes = _cell_grid_boxes(fills)
    if not (fill_boxes or _has_grid(horizontal, vertical)) or _is_toc(rows):
        return []
    lines = [((a, y), (b, y)) for y, a, b in horizontal] + [((x, a), (x, b)) for x, a, b in vertical]
    tables = []
    for grid in page.find_tables(paths=[], add_lines=lines, add_boxes=fill_boxes, use_layout=False).tables:
        if min(grid.row_count, grid.col_count) < 2:
            continue
        box = pymupdf.Rect(grid.bbox)
        rows = []
        for row in grid.rows:
            boxes = [pymupdf.Rect(c) if c is not None else None for c in row.cells]
            cells = [_rows(page, (), clip=c) if c is not None else [] for c in boxes]
            backgrounds = tuple(_cell_background(c, fills, box) if c is not None else None for c in boxes)
            rows.append(_TableRow(cells, row.bbox, backgrounds))
        filled = [sum(bool(cell) for cell in row.cells) for row in rows]
        # Strange Grief 5: el pie editorial y su número caen en celdas diagonales de un dibujo.
        if max(filled) < 2 or sum(n > 0 for n in filled) < 2:
            continue
        columns = tuple(sorted({c[0] for c in grid.cells}))
        tables.append(_Table(box, columns, rows, _table_header(rows), _table_borders(box, horizontal, vertical)))
    return sorted(tables, key=lambda t: t.box.y0)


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


