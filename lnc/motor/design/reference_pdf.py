"""Mide en un PDF el aspecto de sus páginas: papel, márgenes, letra, interlineado, títulos, cabeceras, pies y dibujos.

Qué líneas son párrafo, título o cabecera lo decide convert.analyze, el mismo motor que lee los libros."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
import re
from statistics import median
import tempfile
import unicodedata

import pymupdf

from .reference import PICTURE, band_picture, stage
from .reference_fonts import like_drawing, like_letters
from .reference_lines import letter_spacing, line_habits
from .reference_scan import as_text, is_scan
from .reference_titles import promote_titles
from .reference_marks import Marks, line_runs

SAMPLE = 80    # páginas que se analizan: con menos, hay libros sin un solo capítulo dentro
MEASURED = 40  # páginas de texto que se miden
INDEX_PAGES = 12  # el índice va en las primeras, o antes del primer capítulo
LEADERS = re.compile(r"(?:[.·…‥]\s?){6,}\s*\d{1,4}$")  # «Capítulo 1 ......... 9»
EDGE = .2      # parte de la hoja, arriba y abajo, donde puede haber una cabecera o un pie
FIELD = re.compile(r"\{\w+\}")
# MuPDF corta los nombres largos: «TimesNewRomanPS-BoldItal»
_STYLE = re.compile(r"(?:[-,][A-Za-z0-9]*|PSMT|MT|PS|Bold|Italic|Oblique|Regular|Roman|Book)$", re.I)
_TEXT = rb"(?:\((?:[^()\\]|\\.|\((?:[^()\\]|\\.)*\))*\)|<[0-9A-Fa-f\s]*>)"
# una matriz que inclina el texto sin girarlo: «1 0 .333 1 x y Tm»
_SLANTED = re.compile(rb"\s0 0?\.[1-5]\d* [\d.]+ [-\d.]+ [-\d.]+ (?:Tm|cm)\b")
_SHOW = re.compile(rb"\[(?:" + _TEXT + rb"|[^\[\]()<>])*\]\s*TJ|" + _TEXT + rb"\s*(?:Tj|'|\")", re.S)  # órdenes de escribir de un PDF
# Las letras base de los PDF, con las del equipo que tienen sus mismas medidas
_BASE = {"times": "Times New Roman", "timesnew": "Times New Roman", "helvetica": "Arial", "courier": "Courier New"}


@dataclass
class Line:
    page: int
    text: str
    props: dict
    rect: object
    y: float      # línea base
    chars: tuple = ()  # (letra del PDF, tamaño, carácter, x) de cada carácter
    spans: tuple = ()  # (texto, aspecto) de cada trozo
    used: str = ""  # papel que le dio el análisis


@lru_cache(maxsize=1)
def _inner_names():
    """{nombre que una letra lleva dentro de un PDF: su familia}. El de algunas no se parece: «CalisMTBol» es Calisto MT."""
    from fontTools.ttLib import TTFont, TTLibError
    from lnc.motor.convert.fonts import _system_font_index
    out = {}
    for family, faces in _system_font_index().items():
        for path, face, *_ in faces:
            try:
                with TTFont(path, fontNumber=face, lazy=True) as font:
                    out.setdefault((font["name"].getDebugName(6) or "").casefold(), family)
            except (OSError, KeyError, TTLibError):
                continue
    return out


@lru_cache(maxsize=512)
def family_name(name):
    """La familia del equipo que corresponde al nombre de una letra dentro del PDF, que va sin espacios."""
    from lnc.motor.convert.fonts import _system_font_index
    index = {re.sub("[ -]", "", family): family for family in _system_font_index()}
    whole = name = name.split("+")[-1]
    while True:
        if family := index.get(re.sub("[ -]", "", name.casefold())):  # «CopperplateGothic-Bold» es Copperplate Gothic Bold
            return " ".join(w.upper() if len(w) == 2 else w.capitalize() for w in family.split())
        short = _STYLE.sub("", name).strip()  # «Merienda Bold»
        if not short or short == name:
            if name.casefold() in _BASE or whole.casefold() not in _inner_names():
                return _BASE.get(name.casefold(), name)
            short = _inner_names()[whole.casefold()]
        name = short


def _span_props(span):
    return {"size": round(span["size"], 1), "color": f"#{span['color']:06x}", "family": family_name(span["font"]),
            "bold": bool(span["flags"] & 16), "italic": bool(span["flags"] & 2)}


def _slants(page):
    """[(rectángulo, inclinación)] de los caracteres que el programa torció porque su letra no trae cursiva."""
    if not _SLANTED.search(page.read_contents()):
        return []
    out, text = [], page.get_textpage(flags=0)  # con nombre: recorrerla no la retiene, y MuPDF leería memoria ya libre
    for block in text.this:
        for line in block if block.m_internal.type == pymupdf.mupdf.FZ_STEXT_BLOCK_TEXT else ():
            for char in line:
                quad = char.m_internal.quad
                tall = quad.ll.y - quad.ul.y
                if tall > 0 and .05 < (ratio := (quad.ul.x - quad.ll.x) / tall) < .6:
                    out.append((pymupdf.Rect(quad.ll.x, quad.ul.y, quad.lr.x, quad.ll.y), ratio))
    return out


def _join_letters(spans):
    """Quita los espacios que MuPDF imagina entre las letras de un título muy espaciado: «C A P Í T U L O»."""
    wide = lambda c: c["bbox"][2] - c["bbox"][0]
    chars = [c for span in spans for c in span["chars"]]
    made = [wide(c) for c in chars if c["synthetic"]]
    if len(made) < 3 or len(made) < .4 * sum(not c["c"].isspace() for c in chars):
        return
    for span in spans:
        span["chars"] = [c for c in span["chars"] if not c["synthetic"] or wide(c) > 1.5 * median(made)]  # los otros separan palabras


def page_lines(page):
    """Las líneas de la página de arriba abajo. MuPDF parte las justificadas: sus trozos vuelven a ser una."""
    rules = [d["rect"] for d in page.get_drawings() if d["rect"].height < 2.5]
    # Word engorda una letra que no tiene negrita trazando también su borde
    thick = [pymupdf.Rect(t["bbox"]) for t in page.get_texttrace() if t["type"] == 1 and t["linewidth"] > .015 * t["size"]]
    slants = _slants(page)
    pieces = []
    flags = pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    for block in page.get_text("rawdict", flags=flags)["blocks"]:
        for line in block.get("lines", []):
            rect, spans = pymupdf.Rect(), []
            _join_letters(line["spans"])
            for span in line["spans"]:
                span["text"] = "".join(c["c"] for c in span["chars"])
                for char in span["chars"]:
                    if not char["c"].isspace():  # el espacio del final de una línea se sale del margen
                        rect |= char["bbox"]
                spans.append(span)
            if not rect.is_empty and abs(line["dir"][1]) < .1:
                pieces.append((next(s for s in spans if s["text"].strip())["origin"][1], rect, spans))
    pieces.sort(key=lambda p: (round(p[0]), p[1].x0))
    rows = []
    for y, rect, spans in pieces:
        last, size = rows[-1] if rows else None, spans[0]["size"]
        gap = rect.x0 - last[1].x1 if last and abs(last[0] - y) < 1 else float("inf")  # otra línea, por grande que sea la letra
        # en una cabecera, dos textos vecinos de otra letra o color son dos cosas
        alike = last and all(last[2][-1][k] == spans[0][k] for k in ("font", "color", "size"))
        if -1 <= gap < (1.8 if alike else .9) * size:
            # la primera mitad puede traer ya su espacio
            space = [{**spans[0], "text": " ", "chars": [{"c": " ", "origin": (last[1].x1, y)}]}] if (
                gap > .1 * size and not last[2][-1]["text"].endswith(" ") and not spans[0]["text"].startswith(" ")) else []
            rows[-1] = last[0], last[1] | rect, last[2] + space + spans
        else:
            rows.append((y, rect, spans))
    out = []
    for y, rect, spans in rows:
        main = max(spans, key=lambda s: len(s["text"].strip()))
        props, size = _span_props(main), main["size"]
        if any((rect & t).get_area() > .3 * rect.get_area() for t in thick):
            props["bold"] = props["thick"] = True
        if len(bent := [ratio for box, ratio in slants if box.x0 < rect.x1 and box.x1 > rect.x0 and box.y0 < y < box.y1]) * 2 > len(main["text"]):
            props["italic"], props["slant"] = True, bent[0]
        props["underline"] = any(-.5 <= r.y0 - y <= size * .25 and
                                 min(r.x1, rect.x1) - max(r.x0, rect.x0) >= rect.width * .65 for r in rules)
        for r in rules:  # la raya corta sobre el número de página
            if size * .7 < y - r.y0 < size * 1.5 and r.x0 <= rect.x0 and r.x1 >= rect.x1 and r.width < page.rect.width * .3:
                props["rule"] = (r.x0 + r.x1) / 2, r.width
                break
        chars = tuple((s["font"], round(s["size"], 1), c["c"], c["origin"][0]) for s in spans for c in s.get("chars", ()))
        out.append(Line(page.number, " ".join("".join(s["text"] for s in spans).split()), props, rect, y, chars,
                        tuple((s["text"], _span_props(s) | {"underline": props["underline"]}) for s in spans)))
    return out


def common(rows):
    """De cada propiedad, el valor que más pesa. rows: [(propiedades, peso)]."""
    counts, whole = defaultdict(Counter), sum(weight for _, weight in rows)
    for props, weight in rows:
        for key, value in props.items():
            if isinstance(value, (str, bool, int, float)):
                counts[key][value] += weight
    out = {key: c.most_common(1)[0] for key, c in counts.items()}
    # lo que solo dicen unas pocas líneas, como un trazo más grueso, no es del papel
    return {key: value if value is not True else weight * 2 >= whole for key, (value, weight) in out.items()}


def typical(values, spread=.3):
    """El valor más repetido, afinado con sus vecinos: Word reparte décimas de punto entre líneas iguales."""
    if not values:
        return None
    top = Counter(round(v / spread) for v in values).most_common(1)[0][0] * spread
    return round(median(v for v in values if abs(v - top) <= spread * 1.5), 2)


def middle(values, default):
    """La separación habitual: la que se repite o, si ninguna lo hace, la de en medio."""
    values = [v for v in values if v is not None]
    if not values:
        return default
    usual = typical(values, 2)
    return max(0, usual if sum(abs(v - usual) <= 3 for v in values) > 1 else median(values))


def line_box(line, leading):
    """(alto de la caja sobre la línea base, alto bajo ella) con ese interlineado en puntos. MuPDF, que maqueta el PDF,
    da a cualquier letra 0,8 de su tamaño por encima y 0,2 por debajo."""
    size = line.props["size"]
    spare = (leading - size) / 2
    return .8 * size + spare, .2 * size + spare


def _letters(text):
    """Solo letras y cifras, sin tildes ni mayúsculas: «Kōshi» y «Koshi» son el mismo título."""
    return "".join(c for c in unicodedata.normalize("NFKD", text).casefold() if c.isalnum())


def _title_parts(lines, title):
    """Las líneas del número y las del nombre. Sin nombre aparte, todo es número."""
    from lnc.motor.convert.epub_render import chapter_parts
    parts = chapter_parts(title)
    if parts:
        wanted, seen = _letters(parts[0]), ""
        for n, line in enumerate(lines[:-1], 1):
            seen += _letters(line.text)
            if seen == wanted:
                return lines[:n], lines[n:]
    return lines, []


class _Reader(Marks):
    def __init__(self, doc, total, book, labels, name, progress=None):
        self.doc, self.total, self.book = doc, total, book
        self.names = [_letters(n) for n in (name, book and book.title, doc.metadata.get("title")) if n]
        self.pages, self.body, self.titles, self.heads = {}, [], [], []
        self.openings, self.chapter = set(), {}
        self.sides, self.top, self.drawn, self.others = [], None, [], {}
        self.sheets = {}
        self.fonts, self.falls = {}, {}  # letra que no se puede usar -> su parecida; página de un título -> lo que baja en la hoja
        if book:
            promote_titles(book, self.lines_of)
        self.choose_pages(progress)
        self.assign(labels or {})

    def choose_pages(self, progress=None):
        """Las páginas de texto del tamaño normal: láminas, desplegables, créditos e índice no enseñan el estilo."""
        from lnc.motor.convert.structure import is_subpart
        blocks = self.book.blocks if self.book else []
        chars = Counter()
        for block in blocks:
            for line in block.lines if block.kind == "p" else ():
                chars[line[0] - 1] += line[5] or 0
        candidates = [i for i in (self.book.candidates if self.book else []) if not is_subpart(blocks[i].html)]
        self.openings = {blocks[i].page - 1 for i in candidates if blocks[i].rect}
        filled = [n for n in sorted(chars) if chars[n] >= 60] or list(range(len(self.doc)))
        self.width, self.height = Counter(tuple(self.doc[n].rect.br) for n in filled).most_common(1)[0][0]
        regular = {n for n in range(len(self.doc)) if abs(self.doc[n].rect.width / self.width - 1) < .015
                   and abs(self.doc[n].rect.height / self.height - 1) < .015}
        same = [n for n in filled if n in regular]
        # antes del primer capítulo hay portadilla, créditos e índice
        inside = [n for n in same if not self.openings or n >= min(self.openings)] or same
        # los principios de capítulo se miden todos: son pocos y los únicos con título
        keep = sorted(set(inside[:MEASURED]) | self.openings & regular)
        for count, n in enumerate(keep, 1):  # lo lento de medir
            self.pages[n] = self.lines_of(n)
            if progress:
                progress(count, len(keep))
        self.titled = [blocks[i] for i in candidates if blocks[i].rect and blocks[i].page - 1 in self.pages]
        title = ""
        starts = {blocks[i].page - 1: blocks[i].html for i in candidates if blocks[i].rect}
        for n in range(len(self.doc)):
            title = starts.get(n, title)
            self.chapter[n] = title

    def lines_of(self, page):
        """Las líneas de una página cualquiera del modelo, también de las que no se miden enteras."""
        if page not in self.pages and page not in self.others:
            self.others[page] = page_lines(self.doc[page]) if page < len(self.doc) else []
        return self.pages.get(page) or self.others.get(page, [])

    def side_of(self, rect):
        """Hacia qué lado de la columna cae algo."""
        center = (rect[0] + rect[2]) / 2
        _, x0, x1 = self.sides[0]
        middle = (x0 + x1) / 2
        return "center" if abs(center - middle) < .08 * (x1 - x0) else "left" if center < middle else "right"

    def box(self, row):
        """(sobre la línea base, bajo ella) de una línea con el tamaño y el interlineado de una fila."""
        size = row["size"]
        spare = (row["leading"] - 1) * size / 2
        return .8 * size + spare, .2 * size + spare

    def fit_font(self, row, lines, body=False):
        """La fila con la letra más parecida del equipo, si la suya no se puede usar. wanted: la del modelo, para decirlo."""
        from lnc.motor.typeset.reference import _face
        key = row.get("family", ""), bool(row.get("bold")), bool(row.get("italic"))
        if key not in self.fonts:
            self.fonts[key] = None if not key[0] or _face(*key)[1] else like_letters(self.doc, lines, body)
        if key[0] and not self.fonts[key]:
            row |= {} if body else letter_spacing(lines, *key)
        if found := self.fonts[key]:
            family, bold, italic, scale = found
            row |= {"family": family, "wanted": key[0], "size": round(row["size"] * scale, 1)}
            row |= {} if body else {"bold": bold, "italic": italic}
            row.pop("thick", None)  # la comparó con el trazo puesto
            if "leading" in row:  # en puntos, la misma
                row["leading"] = row["leading"] / scale
        return row

    def inside(self, page, rect):
        x0, y0, x1, y1 = rect
        return [ln for ln in self.pages.get(page, ()) if not ln.used and y0 - 1 <= (ln.rect.y0 + ln.rect.y1) / 2 <= y1 + 1
                and min(ln.rect.x1, x1) - max(ln.rect.x0, x0) > .5 * min(ln.rect.width, x1 - x0)]

    def assign(self, labels):
        from lnc.motor.convert.markup import _plain
        for block in self.titled:
            lines = self.inside(block.page - 1, block.rect)
            if lines:
                number, name = _title_parts(lines, _plain(block))
                for line in lines:
                    line.used = "h1"
                self.titles.append((number, name))
            else:
                self.drawn.append(block)
        titled, last = {id(block) for block in self.titled}, None
        breaks = {text for block in (self.book.blocks if self.book else ()) if block.kind == "break" and (text := _plain(block).strip())}
        for n, lines in self.pages.items():  # uno que cae siempre arriba de la hoja parece una cabecera
            for line in lines:
                if line.text in breaks and n not in self.openings:
                    line.used = "break"
        for block in self.book.blocks if self.book else []:
            if block.kind == "heading" and block.rect and id(block) not in titled:
                for line in self.inside(block.page - 1, block.rect):
                    line.used = "h2"
                    self.heads.append(line)
            elif block.kind == "p" and block.lines:
                rows = []
                for page, *rect, _ in block.lines:
                    for line in self.inside(page - 1, rect):
                        line.used = "p"
                        rows.append(line)
                if rows:
                    self.body.append((block, rows))
            elif block.kind == "break" and block.rect and last and last.kind == "p":  # bajo un título es su adorno
                for line in self.inside(block.page - 1, block.rect):
                    line.used = "break"
            last = block
        for lines in self.pages.values() if labels else ():  # el Word del mismo libro dice qué es título
            for line in lines:
                role = labels.get(line.text.casefold())
                if role == "h2" and line.used != "h1":
                    line.used = "h2"
                    self.heads.append(line)
                elif role == "h1" and not self.titled:
                    line.used = "h1"
                    self.titles.append(([line], []))
        self.body = [(b, kept) for b, rows in self.body if (kept := [ln for ln in rows if ln.used == "p"])]

    # --- texto ---

    def measure_body(self):
        rows = [ln for _, lines in self.body for ln in lines]
        if not rows:
            return {}
        size = common([({"size": ln.props["size"]}, len(ln.text)) for ln in rows])["size"]
        rows = [ln for ln in rows if ln.props["size"] == size]
        # el cuerpo no va subrayado entero, y la negrita o la cursiva de una línea son del texto, no del estilo
        out = common([(ln.props, len(ln.text)) for ln in rows])
        out.update(size=size, underline=False)
        out.pop("rule", None)
        self.sample = rows[0]
        steps, breaks, indents, left, right, ends = [], [], [], [[], []], [[], []], []
        previous, firsts = None, []
        blocks = self.book.blocks
        opened = {id(b) for a, b in zip(blocks, blocks[1:]) if a.kind in ("heading", "break")}
        for block, lines in self.body:
            lines = [ln for ln in lines if ln.props["size"] == size]
            if not lines or block.align.startswith(("center", "right", "frame", "list")):
                previous = None
                continue
            for a, b in zip(lines, lines[1:]):
                if a.page == b.page and 0 < b.y - a.y < 4 * size:
                    steps.append(b.y - a.y)
            if previous and previous.page == lines[0].page and 0 < lines[0].y - previous.y < 5 * size:
                breaks.append(lines[0].y - previous.y)
            previous = lines[-1]
            for ln in lines[1:]:
                left[ln.page % 2].append(ln.rect.x0)
            for ln in lines[:-1]:
                right[ln.page % 2].append(ln.rect.x1)
            if len(lines) > 1 and lines[0].page == lines[1].page:
                (firsts if id(block) in opened else indents).append(lines[0].rect.x0 - lines[1].rect.x0)
        if len(steps) < 3:  # párrafos de una línea: no se distingue el interlineado de la separación
            steps, breaks = steps + breaks, []
        for parity in (0, 1):
            left[parity] = left[parity] or [ln.rect.x0 for ln in rows if ln.page % 2 == parity]
            right[parity] = right[parity] or [ln.rect.x1 for ln in rows if ln.page % 2 == parity]
        self.leading = typical(steps) or size * 1.3
        self.body_box = line_box(self.sample, self.leading)
        out["leading"] = self.leading / size
        # las líneas en blanco sueltas son del texto; la separación del estilo es la menor de las habituales
        usual = [b for b in sorted(breaks) if sum(abs(b - other) < .5 for other in breaks) >= .25 * len(breaks)]
        gap = (typical([b for b in usual if b < usual[0] + 1]) if usual else self.leading) - self.leading
        out["space_after"] = gap if gap >= .8 else 0
        out["space_before"] = 0
        indent, first = typical(indents or firsts, .5), typical(firsts, .5)
        out["indent"] = indent if indent and indent > 2 else 0
        if len(firsts) > 1 and abs(max(first, 0) - out["indent"]) > 2:
            out["first_indent"] = first if first > 2 else 0
        for parity in (0, 1):
            if not left[parity]:
                continue
            x0, edge = typical(left[parity], .5), max(right[parity])
            common_edge = typical(right[parity], .5)
            full = [x for x in right[parity] if x >= edge - 2 * size]
            flush = sum(abs(x - common_edge) < 1.2 for x in full)
            ends.append(flush / max(1, len(full)))
            self.sides.append((parity, x0, common_edge if ends[-1] > .6 else edge))
        out["align"] = "justify" if ends and max(ends) > .6 else "left"
        out = self.fit_font(out, rows, body=True)
        from lnc.motor.typeset.tight import faces_of, pick
        face = pick(faces_of(out.get("family", "")), False, False)
        habits, slack = line_habits(self.body, self.sides, size, out["align"] == "justify", face, out["size"])
        out |= habits
        self.sides = [(parity, x0, x1 + slack) for parity, x0, x1 in self.sides]
        self.measure_page(out, size)
        return out

    def measure_page(self, out, size):
        """Papel y márgenes, en parte de la hoja: valen también para otro tamaño de papel."""
        sides = {parity: (x0, x1) for parity, x0, x1 in self.sides}
        odd = sides.get(0) or sides[1]
        even = sides.get(1) or odd
        if odd[1] - odd[0] < self.width * .3:
            return
        out["paper_width"], out["paper_height"] = self.width, self.height
        out["left"] = odd[0] / self.width
        if abs(even[0] - odd[0]) > .02 * self.width:  # espejo: el margen de fuera de una es el de dentro de la otra
            out["even_left"], out["right"] = even[0] / self.width, even[0] / self.width
        else:
            out["right"] = 1 - odd[1] / self.width
        # la primera línea de una página va pegada al borde de la caja, sin su medio interlineado
        above, below = line_box(self.sample, size)
        tops, bottoms = [], []
        for n, lines in self.pages.items():
            text = [ln for ln in lines if ln.used == "p" and ln.props["size"] == size]
            if len(text) < 3:
                continue
            first = min(lines, key=lambda ln: ln.y if ln.used else self.height)
            if first.used == "p" and n not in self.openings:
                tops.append(first.y)
            bottoms.append(max(ln.y for ln in text))
        self.few_tops = len(tops) < 3
        tops = tops or [min(ln.y for ln in lines if ln.used) for lines in self.pages.values() if any(ln.used for ln in lines)]
        if tops:
            # la más alta que se repite: por debajo hay páginas que empiezan tras un separador o un dibujo
            usual = [y for y in sorted(tops) if sum(abs(y - other) <= 1 for other in tops) >= max(2, .15 * len(tops))] or tops
            self.top = max(typical([y for y in usual if y <= usual[0] + 1], 1) - above, 0)
            out["top"] = self.top / self.height
        # la última línea de las páginas llenas; medio punto de holgura para que quepa también en la nueva
        last = max(bottoms, default=0)
        if sum(last - y < self.leading for y in bottoms) > 1:
            out["bottom"] = 1 - (last + below + .5) / self.height
        elif "top" in out:
            out["bottom"] = out["top"]

    # --- títulos ---

    def _heading(self, lines, others=()):
        """Aspecto de unas líneas de título: letra, alineación e interlineado."""
        out = common([(ln.props, len(ln.text)) for ln in lines])
        out.pop("rule", None)
        _, x0, x1 = self.sides[0] if self.sides else (0, .1 * self.width, .9 * self.width)
        votes = Counter()
        for ln in lines:
            start, end = next(((a, b) for parity, a, b in self.sides if parity == ln.page % 2), (x0, x1))
            center, tolerance = (ln.rect.x0 + ln.rect.x1) / 2, .03 * self.width
            full = ln.rect.width > .85 * (end - start)
            side = ("center" if abs(center - (start + end) / 2) < tolerance else
                    "left" if abs(ln.rect.x0 - start) < tolerance else
                    "right" if abs(ln.rect.x1 - end) < tolerance else "center" if abs(center - self.width / 2) < tolerance else "left")
            votes[side] += .1 if full else 1  # una línea que ocupa el ancho no enseña su alineación
        out["align"] = votes.most_common(1)[0][0]
        same = [ln for ln in lines if ln.props["size"] == out["size"]]
        steps = [b.y - a.y for a, b in zip(same, same[1:]) if a.page == b.page and 0 < b.y - a.y < 2.5 * out["size"]]
        out["leading"] = min(max((typical(steps) or 1.2 * out["size"]) / out["size"], .8), 4)
        words = "".join(ln.text for ln in lines)
        if sum(c.isalpha() for c in words) > 5 and words == words.upper():
            out["caps"] = True
        out |= self.shading(lines)
        return self.fit_font(out, lines)

    def _drawn_title(self, body):
        """Un título que es un dibujo: el tamaño, el sitio y el color que se ven, con la letra del texto."""
        block = self.drawn[0]
        rect = pymupdf.Rect(block.rect)
        rows = max(1, round((.5 * len(block.html) * rect.height / (1.2 * rect.width)) ** .5))
        center = (rect.x0 + rect.x1) / 2
        out = {"size": round(rect.height / rows / 1.2, 1), "leading": 1.2, "bold": False, "italic": False,
               "align": "center" if abs(center - self.width / 2) < .06 * self.width else
                        "left" if center < self.width / 2 else "right"}
        same = [(b.page - 1, pymupdf.Rect(b.rect), re.sub(r"<[^>]+>", "", b.html)) for b in self.drawn
                if abs(b.rect[3] - b.rect[1] - rect.height) < 2][:3]
        if rows == 1 and (found := like_drawing(self.doc, same, out["size"])):
            out["family"], out["bold"], out["italic"], scale = found
            out["size"], out["leading"] = round(out["size"] * scale, 1), 1.2 / scale
        elif "family" in body:
            out["family"] = body["family"]
        pix = self.doc[block.page - 1].get_pixmap(clip=rect, dpi=72)
        inks = Counter(pix.pixel(x, y) for x in range(pix.width) for y in range(pix.height))
        paper = inks.most_common(1)[0][0]
        if ink := next((c for c, _ in inks.most_common() if sum(abs(a - b) for a, b in zip(c, paper)) > 200), None):
            out["color"] = "#%02x%02x%02x" % ink
        return out

    def _gap(self, above, below, first, second):
        """Lo que separa dos líneas seguidas más allá de sus propias cajas; None si entre ellas hay otra cosa."""
        gap = second.y - first.y - line_box(first, above)[1] - line_box(second, below)[0]
        return max(0, gap) if gap < 6 * self.leading else None

    def measure_titles(self, body):
        out = {}
        split = [(a, b) for a, b in self.titles if b]
        if split and len(split) * 2 >= len(self.titles) - 1:
            out["h1"] = self._heading([ln for a, _ in split for ln in a])
            out["name"] = self._heading([ln for _, b in split for ln in b])
            out["name"] |= self.title_inset([b for _, b in split], out["name"]["align"]) if self.sides else {}
            out["h1"]["colon"] = sum(a[-1].text.rstrip().endswith(":") for a, _ in split) * 2 > len(split)
        elif self.titles:
            out["h1"] = self._heading([ln for a, b in self.titles for ln in a + b])
            out["h1"] |= self.title_inset([a + b for a, b in self.titles], out["h1"]["align"]) if self.sides else {}
        elif self.drawn:
            out["h1"] = self._drawn_title(body)
        if self.heads:
            out["h2"] = self._heading(self.heads)
        if not body:
            return out
        size = {key: row["leading"] * row["size"] for key, row in out.items()}
        before, between, after = [], [], []
        for number, name in split if "name" in out else self.titles:
            lines = number + name
            page = [ln for ln in self.pages[lines[0].page] if ln.used]
            tail = size["name"] if "name" in out else size["h1"]
            if min(page, key=lambda ln: ln.y).used == "h1" and self.top is not None:
                before.append(lines[0].y - line_box(lines[0], size["h1"])[0] - self.top)
                self.falls[lines[0].page] = before[-1]
            if name:
                between.append(self._gap(size["h1"], tail, number[-1], name[0]))
            following = [ln for ln in page if ln.y > lines[-1].y and ln.used in ("p", "h2")]
            if following:
                step = self.leading if following[0].used == "p" else size["h2"]
                after.append(self._gap(tail, step, lines[-1], following[0]))
        for block in self.drawn if not self.titles else ():
            below = [ln for ln in self.pages[block.page - 1] if ln.used == "p" and ln.y > block.rect[3]]
            before.append(max(0, block.rect[1] - (self.top or 0)))
            self.falls[block.page - 1] = before[-1]
            after += [below[0].y - block.rect[3] - line_box(below[0], self.leading)[0]] if below else []
        if before and median(before) < 0 and self.few_tops:
            # un documento corto casi no tiene páginas que empiecen con texto: el borde lo marcan sus títulos
            top = self.top + median(before)
            if body["bottom"] == body["top"]:
                body["bottom"] = top / self.height
            body["top"] = top / self.height
        if "h1" in out:
            out["h1"]["space_before"] = middle(before, 0)
            if before and median(before) < -.3:  # más alto que la primera línea de un texto: la caja de su página sube
                out["h1"]["lift"] = -median(before)
            alone = [name or number for number, name in self.titles if not any(ln.used == "p" for ln in self.pages[number[0].page])]
            out["h1"]["alone"] = len(alone) * 2 > len(self.titles) > 0
            self.falls = {page: abs(fall - out["h1"]["space_before"]) for page, fall in self.falls.items()}
            out["h1"]["space_after"] = middle(after, out["h1"]["size"] / 2)
        if "name" in out:
            out["name"]["space_before"] = middle(between, 0)
        if "h2" in out:
            before, after = [], []
            for ln in self.heads:  # solo con texto justo encima o debajo: una tabla o un dibujo no enseñan la separación
                page = [other for other in self.pages[ln.page] if other is not ln]
                above = max((other for other in page if other.y < ln.y), key=lambda other: other.y, default=None)
                below = min((other for other in page if other.y > ln.y), key=lambda other: other.y, default=None)
                if above and above.used == "p":
                    before.append(self._gap(self.leading, size["h2"], above, ln))
                if below and below.used == "p":
                    after.append(self._gap(size["h2"], self.leading, ln, below))
            out["h2"]["space_before"] = middle(before, self.leading)
            out["h2"]["space_after"] = middle(after, self.leading / 2)
        return out

    # --- cabeceras y pies ---

    def zone(self, rect, limit=EDGE):
        if rect.y1 <= self.height * limit:
            return "header"
        return "footer" if rect.y0 >= self.height * (1 - limit) else ""

    def _fielded(self, line):
        """El texto con lo que cambia de un libro a otro escrito como campo: el capítulo y el título del modelo."""
        text, chapter = line.text, self.chapter.get(line.page, "")
        plain = re.sub(r"<[^>]+>", "", chapter)
        if len(plain) > 3 and _letters(plain) == _letters(text):
            return "{chapter}"
        mine = _letters(text)
        if len(mine) > 8:
            series = _letters(self.book.series) if self.book else ""
            alike = max((SequenceMatcher(None, mine, name).ratio() for name in self.names), default=0)
            if series and SequenceMatcher(None, mine, series).ratio() > max(.85, alike):
                return "{series}"
            if alike > .85:
                return "{title}"
        return text

    def measure_bands(self):
        groups = defaultdict(list)
        for lines in self.pages.values():
            for ln in lines:
                if not ln.used and len(ln.text) < 90 and (side := self.zone(ln.rect)):  # un renglón entero es texto
                    text = self._fielded(ln)
                    groups[side, re.sub(r"\b\d+\b", "#", text)].append((ln, text))
        found = defaultdict(list)
        for (side, key), hits in groups.items():
            numeric = re.fullmatch(r"(?:p[aá]g(?:ina)?\.?|page)?\s*[-–— ]*#(?:\s*(?:de|of|/)\s*#)?[-–— ]*", key, re.I)
            level = typical([ln.y for ln, _ in hits], 3)
            hits = [hit for hit in hits if abs(hit[0].y - level) <= 6]
            seen = {ln.page for ln, _ in hits}
            if len(seen) < (1 if numeric else max(2, min(4, len(self.pages) // 6))):
                continue
            text = page_fields([(ln.page, text) for ln, text in hits], self.total)
            place = "folio" if side == "footer" and text == "{page}" else side
            for parity in (0, 1):
                rows = [ln for ln, _ in hits if ln.page % 2 == parity]
                if rows:
                    found[("even_" if parity else "") + place].append((len(rows), self._band(rows, text, seen, parity)))
        ref = {}
        for name, rows in found.items():
            strongest = []
            for _, row in sorted(rows, key=lambda pair: -pair[0]):
                if len(strongest) < (1 if "folio" in name else 3) and not any(
                        abs(row["x"] - other["x"]) < .035 and abs(row["baseline"] - other["baseline"]) < .012
                        for other in strongest):
                    strongest.append(row)
            for n, row in enumerate(sorted(strongest, key=lambda r: (round(r["baseline"], 2), r["x"])), 1):
                ref[name + ("" if n == 1 else str(n))] = row
        if not self.sheets:  # el fondo de la hoja ya trae los dibujos de sus cabeceras
            self.measure_art(ref)
        for key in [k for k in ref if k.startswith("even_")]:
            odd, even = ref.get(key[5:]), ref[key]
            if odd and all(abs(odd[k] - even[k]) < .004 if k in ("x", "baseline", "rule") and k in odd and k in even else
                           odd.get(k) == even.get(k) for k in odd.keys() | even.keys()):
                del ref[key]
        return ref

    def _band(self, rows, text, seen, parity):
        row = common([(ln.props, 1) for ln in rows])
        points = {"left": [ln.rect.x0 for ln in rows], "center": [(ln.rect.x0 + ln.rect.x1) / 2 for ln in rows],
                  "right": [ln.rect.x1 for ln in rows]}
        center = median(points["center"])
        # lo fijo es lo que menos se mueve al cambiar el número; si nada se mueve, lo dice su sitio en la hoja
        spread = {side: max(p) - min(p) for side, p in points.items()}
        left, right = next(((a, b) for p, a, b in self.sides if p == parity), (.12 * self.width, .88 * self.width))
        place = ("left" if points["left"][0] < left + 4 else "right" if points["right"][0] > right - 4 else
                 "center" if .35 < center / self.width < .65 else "left" if center < self.width / 2 else "right")
        anchor = min(spread, key=lambda side: (max(spread[side] - min(spread.values()), 1.5), side != place))
        x = median(points[anchor])
        if rule := next((ln.props["rule"] for ln in rows if "rule" in ln.props), None):
            anchor, x = "center", rule[0]
            row["rule"] = rule[1] / self.width
        row.update(text=text, anchor=anchor, x=x / self.width, baseline=median(ln.y for ln in rows) / self.height)
        if runs := line_runs(rows[0], text):
            row["runs"] = [self.fit_font(run, rows) for run in runs]
        if FIELD.search(text) and sum(c.isalpha() for c in rows[0].text) > 5 and rows[0].text == rows[0].text.upper():
            row["caps"] = True
        row.pop("align", None)
        row = self.fit_font(row, rows)
        openings = {n for n in self.openings if n in self.pages and n % 2 == parity}
        if openings and not openings & seen:
            row["opening"] = False
        return row

    def measure_art(self, ref):
        """Imágenes, franjas de color y rayas que se repiten arriba o abajo, como un solo dibujo por lado."""
        hits = defaultdict(lambda: defaultdict(list))
        for n in self.pages:
            page = self.doc[n]
            for info in page.get_image_info(hashes=True):
                rect = pymupdf.Rect(info["bbox"]) & page.rect
                if not rect.is_empty and (side := self.zone(rect, .3)):
                    hits[side, info["digest"]][n].append(rect)
            titles = [ln for ln in self.pages[n] if ln.used == "h1"]
            for drawing in page.get_drawings():
                rect = drawing["rect"]
                if any(rect.y0 < (ln.rect.y0 + ln.rect.y1) / 2 < rect.y1 for ln in titles):
                    continue  # el fondo de un título, que ya mide shading
                block = drawing["fill"] and min(drawing["fill"]) < .97 and rect.width > 10 and rect.height > 6
                if (block or rect.width >= self.width * .3 and (drawing["fill"] or drawing["color"])) and (
                        side := self.zone(rect, .3)):
                    hits[side, tuple(round(v) for v in rect), drawing["fill"] or drawing["color"]][n].append(rect)
        art = defaultdict(lambda: defaultdict(list))
        for (side, *_), pages in hits.items():
            if len(pages) >= min(len(self.pages), max(2, len(self.pages) * .3)):
                for n, rects in pages.items():
                    art["even_" * (n % 2) + side][n] += rects
        for name, pages in art.items():
            side = name.removeprefix("even_")
            n = max(pages, key=lambda i: (i not in self.openings, len(pages[i]), -i))
            rects = [r for found in pages.values() for r in found]
            reach = max(r.y1 for r in rects) if side == "header" else self.height - min(r.y0 for r in rects)
            depth = min(max(.03, (reach + 2) / self.height), .3)
            if image := _strip(self.doc[n], side, depth):
                row = ref.setdefault(name, {})
                row.update(image=image, artwork=True, depth=depth)
                row.pop("rule", None)
                odd = {k for k in self.openings if k in self.pages and k % 2 == n % 2}
                if "text" not in row and odd and not odd & pages.keys():
                    row["opening"] = False

    def read(self):
        body = self.measure_body()
        ref = {"p": body} if body else {}
        ref.update(self.measure_titles(body))
        for key in {"left", "right", "even_left", "top", "bottom"} & body.keys():  # clean_reference tira el que se sale, y con él la hoja
            body[key] = min(max(body[key], .01), .35)
        if body:
            ref.update(self.measure_break())
            ref.update(self.measure_initial())
            ref.update(self.measure_ornament(ref))
            ref.update(self.measure_contents())
        return ref | self.measure_sheets() | self.measure_bands()

    def measure_contents(self):
        """Las líneas del índice del modelo, las que acaban en puntos guía y un número: su letra y su interlineado."""
        rows = [(n, ln) for n in range(min(len(self.doc), max(INDEX_PAGES, *self.openings, 0)))
                for ln in self.lines_of(n) if LEADERS.search(ln.text)]
        if len(rows) < 3:
            return {}
        lines = [ln for _, ln in rows]
        found = common([(ln.props, len(ln.text)) for ln in lines])
        row = {key: found[key] for key in ("size", "family", "bold", "italic", "color", "thick") if key in found}
        gaps = [b.y - a.y for (n, a), (m, b) in zip(rows, rows[1:]) if n == m and 0 < b.y - a.y < 4 * row["size"]]
        if gaps:
            row["leading"] = typical(gaps) / row["size"]
        return {"toc": self.fit_font(row, lines)}

    def samples(self):
        """Páginas del modelo para compararlas: principio de capítulo, una par y una impar, desde 0."""
        # mejor un principio con texto debajo que una portadilla dibujada, y con su título a la altura de los demás
        starts = sorted((n for n in self.pages if n in self.openings),
                        key=lambda n: (sum(ln.used == "p" for ln in self.pages[n]) < 5, self.falls.get(n, 99) > 4, n)) or list(self.pages)[:1]
        full = {parity: max((n for n in self.pages if n % 2 != parity and n not in self.openings),
                            key=lambda n: (len([ln for ln in self.pages[n] if ln.used == "p"]) // 5, -n), default=None)
                for parity in (0, 1)}
        return {"start": starts[0] if starts else 0, "even": full[0], "odd": full[1]}


def page_fields(hits, total):
    """El número que avanza con la página pasa a campo, aunque el libro empiece en otro folio. hits: [(página, texto)]."""
    numbers = re.compile(r"\b\d{1,6}\b")
    hits = sorted(hits)
    values = [(i, numbers.findall(t)) for i, t in hits]
    n, first = values[0]
    if len(first) == 2 and len(values) >= 3 and all(len(nums) == 2 and int(nums[1]) == int(nums[0]) + 1
                                                    and int(nums[0]) - int(first[0]) == 2 * ((i + 1) // 2 - (n + 1) // 2)
                                                    for i, nums in values) and len({nums[0] for _, nums in values}) > 1:
        fields = iter(("{spread_left}", "{spread_right}"))
        return numbers.sub(lambda m: next(fields), hits[0][1])
    slots = {}
    for index, number in enumerate(first):
        if "{page}" in slots.values() and int(number) == total:
            slots[index] = "{pages}"
        elif (len(values) > 1 or len(first) <= 2) and all(
                index < len(nums) and int(nums[index]) == int(number) + i - n for i, nums in values):
            slots[index] = "{page}"
    indexes = iter(range(len(first)))
    text = numbers.sub(lambda m: slots.get(next(indexes), m[0]), hits[0][1])
    return re.sub(r"(?i)\b(cap[ií]tulo|chapter)\s+\d+", r"\1 {chapter_number}", text) if "{page}" in text else text


def _strip(page, side, depth):
    """La franja como imagen, sin su texto."""
    w, h = page.rect.width, page.rect.height
    start = 0 if side == "header" else (1 - depth) * h
    return textless(page, pymupdf.Rect(0, start, w, start + depth * h), (1200, 390), PICTURE)


def textless(page, area, box, limit):
    """Un trozo de página como imagen, sin su texto: conserva máscaras, rayas y fondos sin dejar fijos los números."""
    with pymupdf.open() as scratch:
        scratch.insert_pdf(page.parent, from_page=page.number, to_page=page.number, annots=False, links=False)
        copy = scratch[0]
        # Se quitan las órdenes de escribir y no se tacha: apply_redactions rehace la página y cambia colores de trazo
        first, *_ = copy.get_contents() or [0]
        if first:
            scratch.update_stream(first, _SHOW.sub(b"", copy.read_contents()))
            copy.set_contents(first)
        for xref, *_ in copy.get_xobjects():
            scratch.update_stream(xref, _SHOW.sub(b"", scratch.xref_stream(xref)))
        scale = min(box[0] / area.width, box[1] / area.height)
        # sin transparencia: va detrás del texto, y al reducir los colores una raya blanca translúcida salía gris
        return band_picture(copy.get_pixmap(clip=area, matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes("png"), box, limit)


def read_pdf(path, labels=None, progress=None):
    """(estilo medido, páginas de muestra) de un PDF. Las páginas, desde 0: principio de capítulo, par e impar."""
    path = Path(path)
    with tempfile.TemporaryDirectory(prefix="lnepub-modelo-") as scan:
        with pymupdf.open(path) as doc:
            if doc.needs_pass:
                raise ValueError("El PDF está protegido con contraseña.")
            readable = True
            if is_scan([*doc.pages(0, min(len(doc), SAMPLE))]):
                if readable := as_text(doc, Path(scan) / path.name, stage(progress, 0, 70)):
                    path = Path(scan) / path.name
                progress = stage(progress, 70, 100)
        return _read(path, labels, readable, progress)


def _read(path, labels, readable=True, progress=None):
    """readable: False en un escaneo del que el OCR no sacó texto; analizarlo sería leerlo otra vez."""
    from lnc.motor import convert
    with pymupdf.open(path) as doc, tempfile.TemporaryDirectory(prefix="lnepub-modelo-") as folder:
        total = len(doc)
        part = path
        if total > SAMPLE:
            part = Path(folder) / path.name  # con su nombre: de él sale el título si el PDF no lo trae
            with pymupdf.open() as piece:  # copiadas: quitar las demás y guardar deja ilegible un PDF algo dañado
                piece.insert_pdf(doc, to_page=SAMPLE - 1)
                piece.set_metadata(doc.metadata)
                try:
                    piece.set_toc([row for row in doc.get_toc() if row[2] <= SAMPLE])
                except ValueError:  # un índice sin su primer nivel
                    pass
                piece.save(part)
            doc.select(range(SAMPLE))
        try:
            book = convert.analyze(part, stage(progress, 0, 45)) if readable else None
        except convert.BookError:  # sin texto: quedan sus dibujos
            book = None
        reader = _Reader(doc, total, book, labels, path.stem, stage(progress, 45, 90))
        return reader.read(), reader.samples()
