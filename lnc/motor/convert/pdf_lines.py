"""Lo que un PDF no dice de sus líneas y hay que deducir: guiones de compuesto, versos, letras espaciadas, columnas en
vertical y marcas de agua."""

import collections
import functools
import re
import unicodedata

import pymupdf

from .markup import TAGS
from .pdf_paragraphs import DIALOGUE_OPEN


# Van unidos a su palabra aunque el diccionario no la traiga: «hipersexualidad», «semihumana»
PREFIXES = frozenset("""ante anti archi auto bio contra entre extra foto hiper infra inter intra macro mega micro mini mono multi neo
    para poli pos post pre pro proto pseudo semi seudo sobre sub super súper tele tras trans ultra vice""".split())


class Hyphens:
    """¿Qué era el guion del final de una línea? Partición («inespe-» / «rada») o el de un compuesto («medio-» / «elfo»)."""

    def __init__(self, pages):
        self.pages = pages
        self.asked = {}  # cada par se pregunta muchas veces y consultar el diccionario cuesta

    @functools.cached_property
    def seen(self):
        """Las palabras del libro que van enteras dentro de una línea, con sus guiones."""
        found = set()
        for rows in self.pages:
            for row in rows:
                found.update(re.findall(r"[^\W\d_]+(?:-[^\W\d_]+)*", row.text.rstrip("-").lower())[1 if row.text[:1].islower() else 0:])
        return found

    def compound(self, head, tail):
        """¿Conserva su guion head-tail? Primero, como lo escriba el libro en otra parte; si no sale, por el diccionario: la
        unión no es una palabra y las dos mitades sí."""
        pair = head.lower(), tail.lower()
        if pair not in self.asked:
            self.asked[pair] = self._compound(*pair)
        return self.asked[pair]

    def _compound(self, head, tail):
        if head + tail in self.seen:
            return False
        if f"{head}-{tail}" in self.seen:
            return True
        if min(len(head), len(tail)) < 3 or head in PREFIXES:
            return False
        from lnc.motor.quality.lexicon import known, words  # quality importa este paquete
        lexicon = words()
        return bool(lexicon) and not known(head + tail, lexicon) and known(head, lexicon) and known(tail, lexicon)

    def between(self, a, b):
        head = re.search(r"([^\W\d_]+)-$", TAGS.sub("", a))
        tail = re.match(r"[^\W\d_]+", TAGS.sub("", b))
        return bool(head and tail) and self.compound(head[1], tail[0])


MANGLED = re.compile(r"[\ufffd_`\[\]{}|\\^~<>=$]|(?<=\w)[?@#%&](?=\w)")


def unreadable(pages):
    """¿Es el texto del PDF un galimatías? Una fuente incrustada sin su mapa de letras («?kVqr_c» o «&DS¯WXOR» por
    «Capítulo») se ve bien en la página, pero su texto no lo es: hay que leerlo con OCR, como un escaneado."""
    text = "".join(row.text for rows in pages for row in rows if any(map(str.isalpha, row.text)))
    text = re.sub(r"(.)\1{2,}", r"\1", text)  # «____» y «~~~» son adornos, no letras rotas
    if len(text) >= 200 and len(MANGLED.findall(text)) > 0.06 * len(text):
        return True
    # el número de cada letra en la fuente en vez de la letra: apenas salen vocales (16 %; en 110 libros, de 40 a 48 %)
    letters = re.findall("[a-z]", unicodedata.normalize("NFD", text.lower()))
    return len(letters) >= 200 and sum(letter in "aeiouy" for letter in letters) < 0.25 * len(letters)


def verses(rows, right, size):
    """ids de las líneas de un poema: cuatro o más seguidas en las que casi siempre cabía la palabra siguiente dentro
    del ancho que ellas mismas ocupan. En un párrafo, por estrecho que sea, no cabe nunca: por eso saltó de línea."""
    found, run = set(), []

    def close():
        if len(run) >= 4:
            widest = max(r.x1 - r.x0 for r in run)
            fits = [r.x1 - r.x0 + after.lead + 0.3 * r.size <= widest for r, after in zip(run, run[1:]) if after.lead]
            if len(fits) >= 3 and sum(fits) >= 0.4 * len(fits):
                # entre réplicas cortas, una línea en minúscula no es un verso: sigue la frase («“¿Qué…?”» / «murmuró…»)
                talk = any(r.text.startswith(DIALOGUE_OPEN) for r in run)
                found.update(id(after) for r, after in zip(run, run[1:]) if right - r.x1 > after.lead + 0.3 * r.size
                             and not (talk and after.text[:1].islower()))
        run.clear()

    for r in rows:
        # el hueco de verdad: una línea que casi llega al margen es prosa
        if r.heading or abs(r.size - size) >= 0.5 or right - r.x1 < 4 * r.size or r.text.endswith("-") or (
                run and r.y - run[-1].y > 2.2 * r.size):
            close()
            if r.heading or abs(r.size - size) >= 0.5 or right - r.x1 < 4 * r.size or r.text.endswith("-"):
                continue
        run.append(r)
    close()
    return found


# «C a pítulo»: una consonante sola delante de una minúscula no es una palabra
STRAY_LETTER = re.compile(r"(?:^|\s)[b-df-hj-np-tv-xzñB-DF-HJ-NP-TV-XZÑ]\s[a-záéíóúñü]")


def lay_columns(page):
    """Japonés o chino escrito en vertical: acuesta la hoja, y cada columna, de derecha a izquierda, queda como un renglón de
    arriba abajo, con su sangría. Sin esto la página parecía sin texto y se leía con OCR en español. ¿La acostó?"""
    down = across = 0
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines", ()):
            letters = sum(len(span["text"].strip()) for span in line["spans"])
            if line["wmode"] and line["dir"][1] > 0.9:
                down += letters
            else:
                across += letters
    if page.rotation or down <= across:
        return False
    page.set_rotation(270)
    page.remove_rotation()
    laid(page).add(page.number)
    return True


def laid(page):
    """Los números de las páginas del documento que se acostaron: sus ilustraciones se dibujan derechas (_render)."""
    return page.parent.__dict__.setdefault("laid", set())


ASIAN = re.compile(r"[\u3005\u3040-\u30ff\u3400-\u9fff]+")


def furigana(spans):
    """La lectura en letra pequeña que va sobre un kanji pasa detrás de él, 鐘（かね）, como se escribe sin <ruby>: suelta
    era otra línea en mitad de la frase. Devuelve los spans sin ellas."""
    asian = [s for s in spans if ASIAN.search(s["text"])]
    if not asian:
        return spans
    weight = collections.Counter()
    for s in asian:
        weight[s["size"]] += len(s["text"])
    size = weight.most_common(1)[0][0]
    groups = []
    for s in sorted((s for s in asian if s["size"] <= 0.65 * size and ASIAN.fullmatch(s["text"].strip())),
                    key=lambda s: (round(s["origin"][1]), s["bbox"][0])):
        last = groups[-1][-1] if groups else None
        if last and abs(last["origin"][1] - s["origin"][1]) < 1 and s["bbox"][0] - last["bbox"][2] < 0.5 * s["size"]:
            groups[-1].append(s)
        else:
            groups.append([s])
    notes, gone = {}, set()
    for group in groups:
        x0, x1, y = group[0]["bbox"][0], group[-1]["bbox"][2], group[0]["origin"][1]
        for s in asian:
            wide = (s["bbox"][2] - s["bbox"][0]) / len(s["text"])
            if s["size"] > 0.65 * size and 0.5 * size < s["origin"][1] - y < 1.6 * size:
                under = [k for k, c in enumerate(s["text"]) if ASIAN.match(c)
                         and x0 - 0.3 * size <= s["bbox"][0] + (k + 0.5) * wide <= x1 + 0.3 * size]
                if under:  # el último: la lectura de 時計 va detrás de las dos
                    notes[y, x0] = s, under[-1], "".join(g["text"].strip() for g in group)
        if (y, x0) in notes:
            gone.update(id(g) for g in group)
    for s, k, reading in sorted(notes.values(), key=lambda note: -note[1]):  # de atrás adelante: no mueve los de antes
        s["text"] = f"{s['text'][:k + 1]}（{reading}）{s['text'][k + 1:]}"
    return [s for s in spans if id(s) not in gone]


WEB_LINK = re.compile(r"(?:https?://|mailto:)[^\s<>\"]+", re.I)
SAME_LINK = re.compile(r'(<a href="([^"]*)">(?:(?!</a>).)*)</a>(\s*)<a href="\2">')


def one_link(text):
    """El mismo enlace en tramos o líneas seguidas, en uno solo."""
    while (joined := SAME_LINK.sub(r"\1\3", text)) != text:
        text = joined
    return text


def web_links(page, spans, flags, clip=None):
    """Apunta en cada tramo («uri») el enlace web que el PDF le pone encima; uno que solo cubre parte del tramo lo divide."""
    links = [(link["from"], link["uri"]) for link in page.get_links()
             if link["kind"] == pymupdf.LINK_URI and WEB_LINK.fullmatch(link.get("uri") or "")]
    if not links:
        return spans
    out, chars = [], None
    for s in spans:
        x0, y0, x1, y1 = s["bbox"]
        over = [(r, uri) for r, uri in links if r.y0 <= (y0 + y1) / 2 <= r.y1 and min(r.x1, x1) - max(r.x0, x0) > 0.5]
        if not over or s.get("ref") or s.get("icon"):
            out.append(s)
            continue
        if len(over) == 1 and over[0][0].x0 <= x0 + 0.5 * s["size"] and over[0][0].x1 >= x1 - 0.5 * s["size"]:
            out.append({**s, "uri": over[0][1]})
            continue
        if chars is None:
            chars = {(round(c["bbox"][0], 1), round(t["origin"][1], 1)): t["chars"]
                     for b in page.get_textpage(flags=flags, clip=clip).extractRAWDICT()["blocks"]
                     for line in b.get("lines", ()) for t in line["spans"] for c in t["chars"][:1]}
        letters = chars.get((round(x0, 1), round(s["origin"][1], 1)))
        if not letters or "".join(c["c"] for c in letters) != s["text"]:  # el tramo ya se retocó: sin enlace, pero entero
            out.append(s)
            continue
        whose = [next((uri for r, uri in over if r.x0 <= (c["bbox"][0] + c["bbox"][2]) / 2 <= r.x1), "") for c in letters]
        start = 0
        for n in range(1, len(letters) + 1):
            if n == len(letters) or whose[n] != whose[start]:
                a, b = letters[start]["bbox"], letters[n - 1]["bbox"]
                piece = {**s, "text": s["text"][start:n], "bbox": (a[0], y0, b[2], y1), "origin": (a[0], s["origin"][1])}
                out.append({**piece, "uri": whose[start]} if whose[start] else piece)
                start = n
    return out


def close_tracked(page, blocks, flags, clip=None):
    """Quita de las líneas con las letras espaciadas los espacios que MuPDF inventa donde el hueco entre dos letras es un
    poco mayor que los demás. blocks: el dict de la página, cuyas líneas se cambian en su sitio."""
    wanted = [(b, n, line) for b in blocks for n, line in enumerate(b.get("lines", []))
              if any(STRAY_LETTER.search(s["text"]) for s in line["spans"])]
    if not wanted:
        return
    raw = {b["number"]: b for b in page.get_textpage(flags=flags, clip=clip).extractRAWDICT()["blocks"]}
    for block, n, line in wanted:
        full = [(k, c) for k, span in enumerate(raw[block["number"]]["lines"][n]["spans"]) for c in span["chars"]]
        size = max(s["size"] for s in line["spans"])
        letters = [i for i, (_, c) in enumerate(full) if not c["c"].isspace()]
        gaps = {(i, j): full[j][1]["bbox"][0] - full[i][1]["bbox"][2] for i, j in zip(letters, letters[1:])
                if all(c["synthetic"] for _, c in full[i + 1:j])}
        if len(gaps) < 3 or (usual := sorted(gaps.values())[len(gaps) // 3]) < 0.04 * size:
            continue
        invented = {k for (i, j), gap in gaps.items() if gap <= 1.7 * usual for k in range(i + 1, j)}
        texts = ["" for _ in line["spans"]]
        for i, (k, c) in enumerate(full):
            texts[k] += "" if i in invented else c["c"]
        spans, touching = [], False  # los tramos que solo separaba un espacio inventado vuelven a ser uno
        for span, text in zip(line["spans"], texts):
            if not text:
                touching = bool(spans)
                continue
            if touching and all(span[key] == spans[-1][key] for key in ("font", "size", "flags", "color")):
                box = spans[-1]["bbox"]
                spans[-1].update(text=spans[-1]["text"] + text, bbox=(box[0], min(box[1], span["bbox"][1]), span["bbox"][2],
                                                                     max(box[3], span["bbox"][3])))
            else:
                spans.append({**span, "text": text})
            touching = False
        line["spans"] = spans


def _light(color):
    return 0.299 * (color >> 16 & 255) + 0.587 * (color >> 8 & 255) + 0.114 * (color & 255)


class Stamps:
    """Marca de agua: el mismo texto, más claro que la prosa, en el mismo sitio de más de la mitad de las páginas y lejos
    de sus bordes. A la altura de una línea se metía en ella («limpió la hoja lunaria.example con un paño»)."""

    def __init__(self):
        self.places, self.pages, self.inks = collections.defaultdict(list), 0, collections.Counter()
        self.marks = set()  # lo que ya se sabe que lo es

    @staticmethod
    def _key(span):
        return span["text"].strip(), round(span["bbox"][0]), round(span["bbox"][1]), span.get("color", 0)

    def prose(self, page, spans, height):
        """spans sin las marcas; mientras no se conocen, apunta dónde va cada tramo."""
        if self.marks:
            return [s for s in spans if self._key(s) not in self.marks]
        self.pages += 1
        for s in spans:
            self.inks[s.get("color", 0)] += len(s["text"])
            if len(s["text"].strip()) >= 4 and 0.12 * height < s["origin"][1] < 0.88 * height:
                self.places[self._key(s)].append(page)
        return spans

    def find(self):
        """Las páginas que llevan marcas, que desde ahora se conocen."""
        if self.pages < 5:
            return []
        ink = _light(self.inks.most_common(1)[0][0]) if self.inks else 0
        self.marks = {key for key, pages in self.places.items()
                      if len(pages) > 0.5 * self.pages and _light(key[3]) > ink + 80}
        return sorted({page for key in self.marks for page in self.places[key]})
