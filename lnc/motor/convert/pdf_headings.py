"""Detección de márgenes repetidos, títulos, etiquetas e índices impresos del PDF."""

import collections
import html
import re
from dataclasses import replace

import pymupdf

from .markup import _plain
from .model import Block
from .structure import HEADING_DECOR, KEYWORDS, LABEL_DECOR, SUBPART, _chapter_parts, _strip_accents, chapter_number, is_subpart


BAND = 0.12     # franja superior/inferior (fracción de la altura) donde viven encabezados y pies
REPEAT = 0.30   # fracción de páginas en que una línea debe repetirse para ser encabezado o pie
NUMBERED_CHAPTER = re.compile(r"(?:cap[ií]tulo|chapter)\s*\d+\b", re.I)
NUMBERED_OPENING = re.compile(r"(?:cap[ií]tulo|chapter|parte|part|episodio|acto)\s*\d+\b", re.I)
FOLIO = re.compile(r"^\s*\d+\s*[|·•\-–—]?\s+(?=\D)|\s+[|·•\-–—]?\s*\d+\s*$")  # «12 | Título», «Título  12»
TOC_TITLE = re.compile(r"(contenidos?|[ií]ndice|tabla de contenidos?|contents|table of contents):?", re.I)
# "..... 12", "---- Pág. 54", "..... - 20 -" (Mitsuha 7 y 11, Bell T), ". . . . 219" (el «Contenido» de write_pdf, Maryoku 1 A5)
DOT_LEADER = re.compile(r"(?:[.\-_·…]{4,}|…{2,}|(?:\. ){3,}\.?)\s*(?:p[áa]g\.?\s*)?(?:[-–—]\s*)?(\d+)\s*[-–—|]?$",
                        re.I)

CAP_DECOR = ' \t«»“”‘’"\'「」—–-'


def _initial(text):
    letters = text.strip(CAP_DECOR)
    # «幕間» (interludio) son dos letras y un título entero
    return 1 <= len(letters) <= 2 and letters.isalpha() and not (len(letters) == 2 and letters[0] >= "\u3000")


def _norm(text):
    return re.sub(r"\d+", "#", " ".join(text.lower().split()))


def _strip_margins(pages, heights):
    """Quita encabezados y pies: líneas de las franjas que se repiten en muchas páginas."""
    usual = collections.Counter(map(round, heights)).most_common(1)[0][0] if heights else 0

    def in_band(r, h):
        # Megami 2: en una lámina apaisada el número va a la misma distancia del borde que en las demás páginas, y en
        # proporción a su altura quedaba fuera de la franja: salía como subtítulo «3»
        return r.y < h * BAND or r.y > h - max(h, min(usual, 1.5 * h)) * BAND

    def loose(text):  # "Einherjar Project Prólogo | 11" y "… Capítulo 3 | 25" -> "einherjar project"
        return " ".join(re.sub(r"[\W\d_]+", " ", KEYWORDS.sub(" ", _norm(text).replace("#", " "))).split())

    counts, loose_counts = collections.Counter(), collections.Counter()
    chapters, body_sizes = collections.Counter(), collections.Counter()
    sizes = collections.defaultdict(collections.Counter)  # texto -> tamaños con que sale en las franjas
    numbers = collections.Counter()  # franja (True: la de arriba) -> páginas con un número suelto en ella
    for rows, h in zip(pages, heights):
        band = [r for r in rows if in_band(r, h)]
        for r in rows:
            if not in_band(r, h):
                body_sizes[r.size] += len(r.text)
        chapters.update(_key(m[0]) for r in band if r.y < h / 2 and (m := NUMBERED_OPENING.match(r.text)))
        counts.update({_norm(r.text) for r in band})
        numbers.update({r.y < h / 2 for r in band if _norm(r.text) == "#"})
        loose_counts.update({loose(r.text) for r in band})
        for r in band:
            sizes[_norm(r.text)][round(r.size)] += 1
    least = max(2, REPEAT * len(pages))
    repeated = {k for k, n in counts.items() if n >= least}
    body = body_sizes.most_common(1)[0][0] if body_sizes else float("inf")

    def big(r):
        # El título del capítulo en la franja, mucho mayor que el encabezado pequeño que repite su texto
        # (no un tamaño algo distinto: Mitsuha 6 numera algunas páginas en otra letra)
        return r.size >= 1.3 * sizes[_norm(r.text)].most_common(1)[0][0]
    # Encabezados que cambian con el capítulo: la variante del prólogo o de las palabras del autor
    # ("Einherjar Project Palabras del autor | 230") sale en pocas páginas, pero empieza igual.
    loose_repeated = tuple(k for k, n in loose_counts.items() if n >= least and len(k) >= 6)

    grand = collections.defaultdict(float)  # título -> la letra más grande con que sale
    for rows in pages:
        for r in rows:
            if r.size >= 1.3 * body - 0.05 and len(r.text) <= 120:
                grand[_key(r.text)] = max(grand[_key(r.text)], r.size)

    def _running_title(r):
        if r.text.rstrip().endswith((".", ",", "”", '"', "»")):  # la última línea de un párrafo: «…tuyas, Lady / Mitsuha.”»
            return False
        key = _key(FOLIO.sub("", r.text))
        return len(key) >= 4 and r.size <= 1.05 * body and grand.get(key, 0) >= 1.3 * r.size and id(r) not in listed

    listed = set()  # filas del índice impreso: también repiten los títulos en letra pequeña
    for rows in pages:
        same = [r for r in rows if r.size <= 1.05 * body and _key(FOLIO.sub("", r.text)) in grand]
        if len(same) > 2:
            listed.update(map(id, same))

    def page_number(r, h):
        # Oukoku 1, págs. 26 y 146: el apartado «3» cae arriba, en la franja, y la página se numera abajo
        top = r.y < h / 2
        return _norm(r.text) == "#" and not (numbers[top] < least <= numbers[not top])

    def margin(r, h):
        if not in_band(r, h):
            return False
        # _norm iguala todos los números. Conserva solo aperturas grandes y de número único arriba.
        if _running_title(r):  # en letra pequeña, el mismo título que abre el capítulo
            return True
        # El redondeo: 1,3 veces 11 puntos son 14,3, que el PDF guarda como 14,299999. En negrita del tamaño del
        # texto, dos capítulos con el mismo nombre también eran un encabezado repetido
        if (r.y < h / 2 and (r.bold or r.size >= 1.3 * body - 0.05) and (m := NUMBERED_OPENING.match(r.text))
                and (chapters[_key(m[0])] == 1 or r.size >= 1.3 * min(sizes[_norm(r.text)]))):
            return False
        # La clave suelta solo para líneas con número de página que no abren con "Capítulo…": un título
        # de capítulo en la franja superior también se queda en pocas palabras repetidas
        footer = re.search(r"\d", r.text) and not KEYWORDS.match(r.text.strip(LABEL_DECOR))
        return (page_number(r, h) or (_norm(r.text) in repeated - {"#"} and not big(r))
                or bool(footer and loose_repeated and loose(r.text).startswith(loose_repeated)))

    # Isekai Relaxed Island 1: el título del libro en cinco líneas; la última cae fuera de la franja y salía 279 veces en
    # el texto. Sigue a lo quitado (no a un número de página) la línea bajo ello que se repite igual y en el mismo sitio
    spots = collections.Counter()
    for rows, h in zip(pages, heights):
        spots.update({(r.text, round(r.y)) for r in rows if not in_band(r, h) and not KEYWORDS.match(r.text)})

    def body_rows(rows, h):
        gone = {id(r) for r in rows if margin(r, h)}
        for down in (True, False):
            side = sorted((r for r in rows if (r.y < h / 2) == down), key=lambda r: r.y, reverse=not down)
            edge = None
            for r in side:
                if id(r) in gone:
                    edge = r if _norm(r.text) != "#" else edge
                elif edge is not None and not (abs(r.y - edge.y) < 2 * r.size and r.x0 < edge.x1 and edge.x0 < r.x1
                                               and spots[r.text, round(r.y)] >= least):
                    break
                elif edge is not None:
                    gone.add(id(r))
                    edge = r
        return [r for r in rows if id(r) not in gone]

    return [body_rows(rows, h) for rows, h in zip(pages, heights)]


def _is_heading(r, body):
    if len(r.text) > 120:
        return False
    return r.size >= body * 1.3 or (r.bold and (r.size >= body * 1.1 or bool(KEYWORDS.match(r.text))))


# Mitsuha 7, pág. 54: «¡BOOOOOOM!» en negrita entre dos párrafos.
SHOUT = re.compile(r'^["“«—¡¿!?]*[^\W\d_]*([^\W\d_])\1{2,}[^\W\d_]*[!?…]+["”»]*$', re.I)


CHAPTER_LABEL = re.compile(
    r"(?:cap[ií]tulo|chapter|pr[oó]logo|prologue|ep[ií]logo|epilogue|interludio|interlude|anexo|parte|part"
    r"|volumen|historia\b[^:]*)(?: [\w.]+|\d+(?:[.,]\d+)?\b|\b)", re.I)  # «Capítulo4»: número pegado


def starts_numbered_chapter(text):
    """También separa «Capítulo II» y «Capítulo dos» de la etiqueta anterior."""
    if NUMBERED_CHAPTER.match(text):
        return True
    parsed = chapter_number(text) if KEYWORDS.match(text) else None
    return bool(parsed and parsed[0] == "chapter" and parsed[1] is not None)


def named_after_the_book(titles):
    """Los títulos con el nombre de la obra delante de su etiqueta («Novel The Greatest Estate Developer Chapter 101»):
    el mismo comienzo en tres o más. Solo si ninguno empieza por la etiqueta: «Fin del capítulo 3» no abre nada."""
    titles = {t.strip(LABEL_DECOR) for t in titles}
    if any(KEYWORDS.match(t) for t in titles):
        return set()
    leads = collections.defaultdict(set)
    for title in titles:
        if m := re.match(r"(\S.+?)\W+(?:cap[ií]tulo|chapter)\s*\d+\b", title, re.I):
            leads[m[1].lower()].add(title)
    return set().union(*(found for found in leads.values() if len(found) >= 3))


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


def _join_labels(rows, toc_sub=()):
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
                    or nxt.subtitle or SHOUT.fullmatch(nxt.text) or starts_numbered_chapter(nxt.text.strip(LABEL_DECOR))
                    or SUBPART.fullmatch(nxt.text.strip()) or (toc_sub and _key(nxt.text) in toc_sub)
                    or nxt.y - last.y >= 2.2 * max(last.size, nxt.size)
                    or (names and abs(nxt.size - names[0].size) >= 0.5)):
                break
            names.append(nxt)
            j += 1
        if not names and row.text.rstrip().endswith(".") and not CHAPTER_LABEL.fullmatch(label):
            joined.append(row)  # la puntuación permite reconocer una frase de anuncio
            i += 1
            continue
        # Azure Sword 2, pág. 111: «Capítulo4», errata del PDF; el índice lo mostraba distinto de los demás
        label = re.sub(r"^([^\W\d_]+)(?=\d)", r"\1 ", label) if CHAPTER_LABEL.fullmatch(label) else label
        text = f"{label}: {' '.join(n.text for n in names)}" if names else label
        group = [row] + names
        joined.append(replace(row, text=text, html=html.escape(text), heading=True, box=_rect(group),
                              x0=min(r.x0 for r in group), x1=max(r.x1 for r in group),
                              from_ocr=any(r.from_ocr for r in group)))
        i = j
    return joined


def _is_toc(rows):
    """Página de índice del PDF: título "Contenido" en sus primeras líneas (puede haber créditos
    encima) o al menos tres líneas con puntos o guiones hasta el número de página."""
    return (any(TOC_TITLE.fullmatch(r.text) for r in rows[:3])
            or sum(bool(DOT_LEADER.search(r.text)) for r in rows) >= 3)


def _toc_entries(rows, split_indent=False):
    """Títulos de una página de índice: [(título, página o None)]. Un título largo sigue en la línea de abajo
    hasta la que acaba en puntos y número; una línea que empieza por palabra clave («Capítulo 11») abre otro
    aunque el de antes acabe en un número sin puntos («… mundo . 36»). Sin puntos en la página, sin páginas.
    split_indent: página de continuación de solo enlaces, donde cada cambio de sangría abre otra entrada."""
    start = next((n + 1 for n, r in enumerate(rows[:3]) if TOC_TITLE.fullmatch(r.text.strip())), 0)  # tras «Contenido»
    leaders = any(DOT_LEADER.search(r.text) for r in rows)
    entries, text, prev_x0 = [], "", None

    def flush():
        m = re.search(r"[\s.…·]+(\d+)$", text) if leaders else None
        entries.append(((text[:m.start()] if m else text).strip(LABEL_DECOR), int(m[1]) if m else None))

    for r in rows[start:]:
        line = r.text.strip(LABEL_DECOR)  # "| Prólogo | ...... 15"
        # Solo en la continuación de solo enlaces la sangría separa un subtítulo: en un índice normal la segunda
        # línea de un título largo también va sangrada (Eminence 7: «Through My Disguise!» salía como entrada)
        indented = (split_indent and not leaders and prev_x0 is not None
                    and abs(r.x0 - prev_x0) > max(2.0, r.size * 0.8))
        if text and (KEYWORDS.match(line) or indented):
            flush()
            text = ""
        text = f"{text} {line}".strip()
        prev_x0 = r.x0 if split_indent else None
        m = DOT_LEADER.search(text)
        if m:
            entries.append((text[:m.start()].strip(LABEL_DECOR), int(m[1])))
            text = ""
            prev_x0 = None
    if text:
        flush()
    return [(title, page) for title, page in entries if title]


TOC_LABEL = re.compile(r"(cap[ií]tulo|chapter|pr[oó]logo|prologue|ep[ií]logo|epilogue|interludio|interlude)"
                       r"(?:\d+(?:\.\d+)?)?")
MAX_TOC_PREFIX = 256  # las líneas de prosa enormes solo necesitan la clave exacta y los prefijos de título


def _prefix_boundary(key, size):
    return (key[size] != "." and (not key[size].isdigit() or size >= 10 and not key[size - 1].isdigit()
                                  and key[size - 1] != "."))


def _title_prefix(short, long_):
    """Un prefijo de título no puede cortar un número, aunque la clave ya tenga diez caracteres."""
    return long_.startswith(short) and (short == long_ or _prefix_boundary(long_, len(short)))


def _toc_match(a, b):
    """Dos títulos son el mismo (claves de _key): iguales; uno empieza como el otro (el índice dice solo
    «Capítulo 1», o la página corta el título), sin confundir «Capítulo 1» con «Capítulo 10»; o la misma
    etiqueta («Capítulo 4: Thousand Tricks» y «Capítulo 4: Mil trucos», traducidos distinto)."""
    short, long_ = sorted((a, b), key=len)
    if len(short) < 4:
        return short == long_ and bool(short)
    if _title_prefix(short, long_):
        return True
    la, lb = TOC_LABEL.match(a), TOC_LABEL.match(b)
    # Solo etiquetas numeradas («Capítulo 4: …») empatan subtítulos distintos; dos «Interludio: …» sin número no.
    return bool(la and lb and la[0] == lb[0] and la[0][-1].isdigit())


class _TocIndex:
    """Primera coincidencia de _toc_match en orden de lectura, sin recorrer todos los títulos."""

    def __init__(self):
        self.exact, self.longer, self.labels, self.numbers = {}, {}, {}, {}
        self.loose = {}  # etiqueta sin número («prólogo») -> [entrada, veces que sale]
        self.ambiguous_labels = set()
        self.count = 0

    @staticmethod
    def _prefixes(key):
        for size in range(4, min(len(key), MAX_TOC_PREFIX + 1)):
            if _prefix_boundary(key, size):
                yield key[:size]

    @staticmethod
    def _label(key):
        m = TOC_LABEL.match(key)
        if m and m[0][-1].isdigit():
            return m[0]

    @staticmethod
    def _loose_label(key):
        m = TOC_LABEL.match(key)
        if m and not m[0][-1].isdigit() and not m[0].startswith(("cap", "chap")):
            return m[0]

    def add(self, key, value=True, text=None):
        if not key:
            return
        entry = self.count, value
        self.count += 1
        self.exact.setdefault(key, entry)
        for prefix in self._prefixes(key):
            self.longer.setdefault(prefix, entry)
        if label := self._label(key):
            self.labels.setdefault(label, entry)
        elif label := self._loose_label(key):
            self.loose.setdefault(label, [entry, 0])[1] += 1
        if text and (number := chapter_number(text)) and number[1] is not None:
            self.numbers.setdefault(number, entry)

    def ambiguous(self, keys):
        """Las etiquetas sin número que salen varias veces en keys (el otro lado de la comparación) no casan solas."""
        seen = collections.Counter(filter(None, map(self._loose_label, keys)))
        # La primera aparición puede llegar después, durante la recuperación de portadillas.
        self.ambiguous_labels.update(label for label, times in seen.items() if times > 1)

    def find(self, key, text=None):
        if not self.count or not key:
            return None
        if key in self.exact:
            return self.exact[key][1]
        hits = [self.longer.get(key), self.labels.get(self._label(key))]
        # «Prólogo: The Beginning» / «Prólogo: El comienzo» (traducidos distinto): solo si el índice tiene uno
        label = self._loose_label(key)
        if label not in self.ambiguous_labels and (loose := self.loose.get(label)) and loose[1] == 1:
            hits.append(loose[0])
        hits.extend(self.exact[p] for p in self._prefixes(key) if p in self.exact)
        if text:
            hits.append(self.numbers.get(chapter_number(text)))
        return min((h for h in hits if h), default=(0, None))[1]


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


def repeats_title(title, rows):
    """¿Dicen rows otra vez el título, sin nada más (en otro tamaño o en mayúsculas)? Si no, son texto de la página."""
    words = lambda group: re.findall(r"\w+", _strip_accents(" ".join(r.text for r in group)).lower())
    said, again = words(title), words(rows)
    joined = {"".join(said[a:b]) for a in range(len(said)) for b in range(a + 1, len(said) + 1)}
    return set(again) <= set(said) or "".join(again) in joined  # «CAPITULO1» es «Capítulo 1»; «Ida» no es «Despedida»


def printed_contents(blocks):
    """Pasa a texto los títulos que son líneas de un índice escrito a mano («Contenido» y la lista de capítulos), que
    salían como capítulos vacíos, y devuelve sus posiciones. Son los títulos seguidos tras el rótulo, hasta el que ya
    salió (el capítulo de verdad): al menos tres, y la mitad se repite después."""
    at = next((k for k, b in enumerate(blocks)
               if b.kind in ("p", "heading") and TOC_TITLE.fullmatch(_plain(b).strip())), None)
    if at is None:
        return []
    key = lambda k: " ".join(_plain(blocks[k]).split()).lower()
    run, seen = [], set()
    for k in range(at + 1, len(blocks)):
        if blocks[k].kind == "break":
            continue
        if blocks[k].kind != "heading" or key(k) in seen:
            break
        run.append(k)
        seen.add(key(k))
    later = {key(k) for k in range(run[-1] + 1, len(blocks)) if blocks[k].kind == "heading"} if run else set()
    while run and key(run[-1]) not in later:  # la portadilla que sigue al índice no es una línea suya
        run.pop()
    if len(run) < 3 or sum(key(k) in later for k in run) * 2 < len(run):
        return []
    for k in run:
        blocks[k].kind, blocks[k].tag, blocks[k].opening = "p", "", ""
    return run


def _key(text):
    """Normaliza el número antes de borrar la puntuación para distinguir I/II y 1.5/15."""
    if KEYWORDS.match(text.strip(LABEL_DECOR + HEADING_DECOR)):
        parts = _chapter_parts(text)
        if parts and parts[1] is not None:
            _, value, label, rest = parts
            number = str(int(value)) if value.is_integer() else str(value)
            name = re.sub(r"[\W_]+", "", rest.lower())
            # «Capítulo 1: 5 caminos» no es el capítulo 15.
            return label.lower().replace(" ", "") + number + ("|" if name[:1].isdigit() else "") + name
    return re.sub(r"[\W_]+", "", text.lower())


def repeated_subparts(titles):
    """Posiciones de «Parte 1», «Acto 2»… sin nombre cuya numeración se repite en su familia: son apartados que
    vuelven a empezar en cada capítulo (Re Zero). Que «Acto 1» se repita no rebaja «Parte 1» y «Parte 2».
    titles: [(posición, texto plano)]."""
    families = collections.defaultdict(dict)
    for k, name in titles:
        name = name.strip()
        if is_subpart(name):
            match = SUBPART.fullmatch(name)
            # Sin tildes: «Sección 1» y «Seccion 1» son la misma familia y el mismo número.
            families[_strip_accents(match[1]).casefold() if match else ""][k] = _strip_accents(_key(name))
    return {k for group in families.values() if len(set(group.values())) < len(group) for k in group}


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
