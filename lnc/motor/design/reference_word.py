"""Lee en un Word el aspecto de sus páginas: papel, márgenes, letra, interlineado, títulos, cabeceras y pies.

Todo se pasa a los puntos que ocuparía en la hoja. Las cabeceras y los pies los coloca word_bands."""
from collections import Counter, defaultdict
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from zipfile import BadZipFile

from lnc.motor.convert.docx_styles import (
    HEADING_ID,
    OLE2_MAGIC,
    DocxZip,
    R,
    W,
    _bool_prop,
    _media_path,
    _read_rels,
    _read_theme,
    _StyleBook,
    _wattr,
)
from lnc.motor.convert.fonts import line_metrics
from lnc.motor.convert.pdf_headings import CHAPTER_LABEL

from .reference_pdf import _letters, common, typical
from .word_bands import read_bands, text_width
from .word_marks import frame_lines, is_break, lacks_bold, sheet, title_rule

MAX_XML = 64_000_000
PLAIN = {"bold": False, "italic": False, "underline": False, "color": "#000000", "size": 10.0, "family": "Times New Roman"}
# La hoja con la que Word abre un documento que no dice la suya: carta, 3 cm a los lados y 2,5 arriba y abajo
SHEET = {"width": 612, "height": 792, "left": 85.05, "right": 85.05, "top": 70.85, "bottom": 70.85, "header": 35.4, "footer": 35.4}
PARAGRAPH = {"align": "left", "indent": 0, "space_before": 0, "space_after": 0, "leading": 1, "fixed": False, "ind_left": 0,
             "ind_right": 0}


def twips(el, name, default=None):
    """Una medida de Word (vigésimos de punto) en puntos."""
    try:
        return int(_wattr(el, name)) / 20
    except ValueError:
        return default


class WordFile:
    """El documento abierto, con lo que comparten el texto y las cabeceras."""

    def __init__(self, z):
        self.zip, self.names = z, set(z.namelist())
        if sum(i.file_size for i in z.infolist() if i.filename.endswith((".xml", ".rels"))) > MAX_XML:
            raise ValueError("El XML del documento supera los 64 MB.")
        if "word/document.xml" not in self.names:
            raise ValueError("El archivo no es un documento de Word (.docx) válido.")
        self.styles = _StyleBook(z, _read_theme(z))
        # Lo que no nombra su estilo lleva el normal
        normal = next((sid for sid, st in self.styles.styles.items() if st["name"].lower() == "normal"), "Normal")
        for style in self.styles._chain(normal):
            self.styles.default_ppr.update(style["ppr"])
            self.styles.default_rpr.update(style["rpr"])
        self.document = self.xml("word/document.xml")
        self.body = self.document.find(W + "body")
        if self.body is None:
            raise ValueError("El archivo no es un documento de Word (.docx) válido.")
        settings = self.xml("word/settings.xml")
        on = lambda tag: settings is not None and next((_bool_prop(el) for el in settings.iter(W + tag)), False)
        self.background = on("displayBackgroundShape")
        modes = [_wattr(el, "val") for el in settings.iter(W + "compatSetting") if _wattr(el, "name") == "compatibilityMode"] if settings is not None else []
        self.modern = bool(modes) and modes[0].isdecimal() and int(modes[0]) >= 15  # desde Word 2013
        self.mirror, self.even, self.adds = on("mirrorMargins"), on("evenAndOddHeaders"), on("doNotUseHTMLParagraphAutoSpacing")

    def xml(self, name):
        if name not in self.names:
            return None
        try:
            return ET.fromstring(self.zip.read(name))
        except ET.ParseError as e:
            raise ValueError(f"El documento de Word está dañado ({name}).") from e

    def rels(self, part):
        folder, _, name = part.rpartition("/")
        return {rid: "" if mode == "External" else _media_path(target, folder)
                for rid, (target, mode) in _read_rels(self.zip, f"{folder}/_rels/{name}.rels").items()}

    def look(self, p):
        """(párrafo, letra de base, nivel de título) de un <w:p>, con todo lo que Word da por sabido."""
        para, base, level = self.styles.para_props(p.find(W + "pPr"))
        return para, PLAIN | base, level

    def run(self, r, base):
        return PLAIN | self.styles.run_props(r.find(W + "rPr"), base)

    def pitch(self, para, size, family):
        """(alto de línea, lo que queda sobre la línea base) en puntos. «Múltiple» multiplica el alto natural de la letra
        y deja lo que añade por debajo."""
        rise, fall, natural = (m * size for m in line_metrics(family))
        if para.get("fixed"):
            exact = para["leading"]
            if para.get("rule") == "atleast" and exact < natural:
                return natural, rise
            return exact, exact - fall
        return para.get("leading", 1) * natural, rise


def _lines(word, p, base):
    """Las líneas escritas a mano de un párrafo (Mayús+Intro): [(texto, [(propiedades, letras)])]."""
    lines = [["", []]]
    for run in p.iter(W + "r"):
        props = word.run(run, base)
        for node in run:
            if node.tag == W + "br":
                lines.append(["", []])
            elif node.tag == W + "t" and node.text:
                lines[-1][0] += node.text
                lines[-1][1].append((props, len(node.text.strip())))
    return [(text, runs) for text, runs in lines if text.strip()]


def _titles(path):
    """{letras de un título: papel}, según el mismo motor que abre los libros: muchos Word no usan estilos de título."""
    from lnc.motor import convert
    from lnc.motor.convert.epub_render import chapter_parts
    from lnc.motor.convert.markup import _plain
    try:
        book = convert.analyze(path)
    except convert.BookError:
        return {}
    roles = {}
    for n, block in enumerate(book.blocks):
        if block.kind != "heading":
            continue
        title = _plain(block)
        if n not in book.candidates or convert.is_subpart(title):
            roles.setdefault(_letters(title), "h2")
            continue
        roles[_letters(title)] = "h1"
        if parts := chapter_parts(title):
            roles.setdefault(_letters(parts[0]), "h1")
            roles.setdefault(_letters(parts[2]), "name")
    return roles


def _sections(word):
    """[(propiedades de sección, letras que tiene, {tipo de cabecera: parte})]. Una sección sin cabecera propia lleva la
    de la anterior."""
    rels, inherited = word.rels("word/document.xml"), {}
    out, letters = [], 0

    def close(sect):
        nonlocal letters
        for kind in ("header", "footer"):
            for ref in sect.findall(W + kind + "Reference"):
                inherited[_wattr(ref, "type", "default") or "default", kind] = rels.get(ref.get(R + "id"), "")
        out.append((sect, letters, dict(inherited)))
        letters = 0

    for node in word.body:
        letters += sum(len(t.text or "") for t in node.iter(W + "t"))
        if node.tag == W + "sectPr":
            close(node)
        elif (sect := node.find(f"{W}pPr/{W}sectPr")) is not None:
            close(sect)
    return out


def _page(word, sections):
    """(medidas de la hoja, cabeceras) de la sección con más texto entre las del tamaño habitual."""
    papers, rows = Counter(), []
    for sect, letters, refs in sections:
        size, margin = sect.find(W + "pgSz"), sect.find(W + "pgMar")
        w, h = twips(size, "w"), twips(size, "h")
        if not w or not h or min(w, h) < 72 or max(w, h) > 1600 or margin is None:  # Word no pasa de 1584
            continue
        if _wattr(size, "orient") == "landscape" and w < h:
            w, h = h, w
        papers[w, h] += letters + 1
        rows.append(((w, h), letters, {
            "width": w, "height": h, "left": twips(margin, "left", 0) + twips(margin, "gutter", 0),
            "right": twips(margin, "right", 0), "top": abs(twips(margin, "top", 0)), "bottom": abs(twips(margin, "bottom", 0)),
            "header": twips(margin, "header", 35.4), "footer": twips(margin, "footer", 35.4)}, refs))
    if not rows:
        return SHEET, sections[-1][2] if sections else {}
    paper = papers.most_common(1)[0][0]
    # la portadilla y las láminas casi no tienen texto; un Word sacado de un PDF trae una sección por página
    _, _, page, refs = max((row for row in rows if row[0] == paper), key=lambda row: (bool(row[3]), row[1]))
    usual = {}
    for key in ("left", "right", "top", "bottom"):
        votes = Counter()
        for size, letters, measures, _ in rows:
            if size == paper:
                votes[measures[key]] += letters + 1
        usual[key] = votes.most_common(1)[0][0]
    if len(rows) > 20 and usual["bottom"] < usual["top"] / 2:
        # un Word sacado de un PDF pone una sección por página y un margen de abajo de relleno
        usual["bottom"] = usual["top"]
    return page | usual, refs


class _Flow:
    """Lo que Word deja entre un párrafo y el siguiente, contando los renglones en blanco. gaps: {(papel, papel): puntos}."""

    def __init__(self, word):
        self.word, self.gaps = word, defaultdict(list)
        self.restart("top")

    def restart(self, start=None, drops=False):
        """Empieza página ("top") o hay algo que no es texto en medio (None). drops: la página nueva se come el espacio de antes de su
        primer párrafo; la primera de una sección no."""
        self.last, self.space, self.after, self.style, self.drops = start, 0, 0, None, drops

    def step(self, para):
        """Baja hasta el principio de este párrafo."""
        before, after = para["space_before"], self.after
        if para.get("contextual") and self.style == para.get("pstyle", ""):
            before = after = 0
        if self.drops:
            before, self.drops = 0, False
        self.space += after + before if self.word.adds else max(after, before)
        self.after, self.style = para["space_after"], para.get("pstyle", "")

    def blank(self, para, look):
        self.step(para)
        self.space += self.word.pitch(para, look["size"], look["family"])[0]

    def text(self, para, first, last):
        """Un párrafo con texto: el papel de su primera línea y el de la última."""
        self.step(para)
        if self.last:
            self.gaps[self.last, first].append(self.space)
        self.last, self.space = last, 0


def _place(text, look, para, page):
    """La alineación que se ve en un título de una línea: un Word sacado de un PDF centra con sangrías."""
    align = "left" if para["align"] == "justify" else para["align"]
    if align != "left" or para["ind_left"] < 12:
        return align
    start, width = page["left"] + para["ind_left"] + para["indent"], text_width(text, look)
    if abs(start + width / 2 - (page["left"] + page["width"] - page["right"]) / 2) < 8:
        return "center"
    return "right" if abs(start + width - page["width"] + page["right"]) < 8 else align


def _measure_text(word, path, page):
    """(las propiedades más usadas de cada papel, tal como las escribe Word; las separaciones entre papeles; los textos
    con su papel; lo que solo se ve en las marcas: bordes de los títulos, letra capital, separador y si el título va solo)."""
    titles, rows, labels, flow = _titles(path), defaultdict(list), {}, _Flow(word)
    marks, breaks_seen, alone, label = {}, Counter(), 0, False  # label: el título de antes es solo «Capítulo 2»
    boxed = {p for tag in ("tbl", "txbxContent") for box in word.body.iter(W + tag) for p in box.iter(W + "p")}
    read, letters = [], Counter()
    of = lambda look: tuple(look[key] for key in ("size", "family", "bold"))
    for p in word.body.iter(W + "p"):
        if p in boxed:  # tablas y cuadros llevan su propia letra
            continue
        para, base, level = word.look(p)
        para = PARAGRAPH | para
        name = word.styles.name(para.get("pstyle", "")).lower()
        lines = [] if name.startswith(("toc", "tdc", "table of")) else _lines(word, p, base)
        read.append((p, para, base, level, name, lines))
        for _, runs in lines:
            for look, size in runs:
                letters[of(look)] += size
    body = letters.most_common(1)[0][0] if letters else None
    for p, para, base, level, name, lines in read:
        # True por cada salto de página y None por cada trozo de texto, en orden
        breaks = [el.tag == W + "br" or None for el in p.iter()
                  if el.tag == W + "t" and el.text or el.tag == W + "br" and _wattr(el, "type") == "page"]
        if para.get("page_break_before") or breaks[:1] == [True]:
            alone += flow.last in ("h1", "name")
            flow.restart("top", word.modern)
        if lines and (deep := frame_lines(p)):
            marks.setdefault("cap", common(lines[0][1]) | {"lines": deep, "gap": 0, "indent": 0})
            continue
        if not lines:
            if any(el.tag in (W + "drawing", W + "pict") for el in p.iter()):
                flow.restart()
            elif not breaks:
                mark = p.find(W + "pPr")
                flow.blank(para, word.run(mark, base) if mark is not None else base)
        else:
            whole = _letters("".join(text for text, _ in lines))
            role = titles.get(whole) or ("h1" if level == 1 and name != "title" else "h2" if level and level > 1 else "p")
            if role in ("p", "h2") and label and flow.last == "h1" and len(whole) < 120 and of(common(lines[0][1])) != body:
                role = "name"  # su estilo no se llama título, pero va debajo y con otra letra
            label = role == "h1" and bool(CHAPTER_LABEL.fullmatch(lines[0][0].strip().rstrip(":.")))
            if role == "p" and len(lines) == 1 and is_break(lines[0][0], para):
                role = "break"
                breaks_seen[" ".join(lines[0][0].split())] += 1
            if role == "name" and flow.last not in ("h1", "name"):  # un renglón que repite el nombre de un capítulo
                role = "p"
            parts = []
            for n, (text, runs) in enumerate(lines):
                part = role
                if role == "h1" and len(lines) > 1:  # número y nombre en el mismo párrafo
                    part = titles.get(_letters(text), "h1" if n == 0 else "name")
                look, seen = common(runs), {}
                if part == "break":
                    seen = {"align": "center"}
                elif part != "p":
                    seen = {"align": _place(text.strip(), look, para, page), "bg": para.get("bg", "")}
                    if para.get("borders"):
                        marks.setdefault("borders", {}).setdefault(part, para["borders"])
                    labels[text.strip().casefold()] = part
                rows[part].append((para | look | seen, len(text) if part == "p" else 1))
                parts.append(part)
            flow.text(para, parts[0], parts[-1])
            for pair in zip(parts, parts[1:]):
                flow.gaps[pair].append(0)
        section = p.find(f"{W}pPr/{W}sectPr") is not None
        if breaks[-1:] == [True] or section:
            alone += flow.last in ("h1", "name")
            flow.restart("top", not section)
    # Una plantilla puede definir títulos sin usarlos en su texto de muestra
    for sid, style in word.styles.styles.items():
        if (m := HEADING_ID.match(style["name"]) or HEADING_ID.match(sid)) and int(m[1]) < 3 and f"h{m[1]}" not in rows:
            p = ET.Element(W + "p")
            ET.SubElement(ET.SubElement(p, W + "pPr"), W + "pStyle", {W + "val": sid})
            para, base, _ = word.look(p)
            rows[f"h{m[1]}"].append((PARAGRAPH | para | base, 1))
    if "p" not in rows and word.styles.styles:
        rows["p"].append((PARAGRAPH | word.styles.default_ppr | PLAIN | word.styles.default_rpr, 1))
    raw = {role: common(found) for role, found in rows.items()}
    if "p" in rows:  # las sangrías de un Word sacado de un PDF cambian unas décimas en cada párrafo
        for key in ("ind_left", "ind_right"):
            spread = sorted((row[key], weight) for row, weight in rows["p"])
            half, seen = sum(weight for _, weight in spread) / 2, 0
            raw["p"][key] = next(value for value, weight in spread if (seen := seen + weight) >= half)
    if len(flow.gaps["top", "p"]) < 20:  # Word quita el espacio de antes al empezar página, salvo tras un salto
        del flow.gaps["top", "p"]
    starts = sum(first == "top" and second == "h1" for first, second in flow.gaps for _ in flow.gaps[first, second])
    marks["alone"] = alone * 2 > starts > 0
    if breaks_seen:
        marks["break"] = breaks_seen.most_common(1)[0][0]
    return raw, {pair: typical(found) for pair, found in flow.gaps.items()}, labels, marks


def _to_css(word, raw, gaps, page, marks):
    """Las medidas de Word pasadas a las del maquetador: alto de línea sobre el tamaño de la letra y separaciones que no
    dependen de cuánto sube cada letra."""
    ref, boxes = {}, {}
    for role, row in raw.items():
        size = row["size"]
        pitch, rise = word.pitch(row, size, row["family"])
        above = (pitch - size) / 2 + .8 * size  # donde MuPDF pone la línea base
        boxes[role] = pitch, rise, above
        ref[role] = {key: row[key] for key in ("family", "size", "bold", "italic", "underline", "color", "align") if key in row}
        ref[role]["leading"] = pitch / size
        ref[role] |= {"tracking": row["spacing"] / size} if row.get("spacing") else {}
        if role != "p" and lacks_bold(row):
            ref[role]["thick"] = True
        if role in ("h1", "name", "h2"):
            ref[role] |= ({"caps": True} if row.get("caps") else {}) | ({"background": row["bg"]} if row.get("bg", "#ffffff") not in ("", "#ffffff") else {})

    def join(first, second):
        if (first, second) in gaps:
            return gaps[first, second]
        after, before = raw.get(first, {}).get("space_after", 0), raw.get(second, {}).get("space_before", 0)
        return after + before if word.adds else max(after, before)

    def gap(first, second):
        """Separación entre dos papeles: la de Word, corregida por el sitio de cada línea base."""
        shift = lambda role: boxes[role][1] - boxes[role][2] if role in boxes else 0
        return max(0, join(first, second) + shift(second) - shift(first))

    if "p" in ref:
        ref["p"].update(indent=max(0, raw["p"].get("indent", 0)), space_before=0, space_after=join("p", "p"), kern=False)
        if ref["p"].get("align") == "justify":  # Word mete una palabra más si basta con encoger así sus espacios
            ref["p"]["shrink"] = .25
    last = "name" if "name" in ref else "h1"
    if "h1" in ref:
        ref["h1"].update(space_before=join("top", "h1"), space_after=gap(last, "p"))
    if "name" in ref:
        ref["name"]["space_before"] = gap("h1", "name")
    if "h2" in ref:
        ref["h2"].update(space_before=gap("p", "h2"), space_after=gap("h2", "p"))
    if "break" in ref:
        ref["break"].update(text=marks["break"], space_before=gap("p", "break"), space_after=gap("break", "p"))
    if "h1" in ref and marks["alone"]:
        ref["h1"]["alone"] = True
    if "h1" in ref and (rule := title_rule({"borders": marks.get("borders", {}).get(last)}, page["width"] - page["left"] - page["right"])):
        space, above = rule.pop("space"), rule["above"]
        shift = boxes["h1" if above else last][2] - boxes["h1" if above else last][1]
        near, far = max(0, space - shift if above else space + shift), ref["h1"]["space_before" if above else "space_after"]
        ref["ornament"] = rule | {"align": "center", "space_before": far if above else near, "space_after": near if above else far + max(0, -shift)}
        ref["h1"]["space_before" if above else "space_after"] = near
    if "p" not in ref:
        return ref
    if "cap" in marks:
        cap = marks["cap"]
        ref["cap"] = {key: cap[key] for key in ("family", "size", "bold", "italic", "color", "lines", "gap")} | {"indent": ref["p"]["indent"]}
    size, (pitch, rise, _) = ref["p"]["size"], boxes["p"]
    width, height = page["width"], page["height"]
    left, right = page["left"] + raw["p"].get("ind_left", 0), page["right"] + raw["p"].get("ind_right", 0)
    top = page["top"] + gaps.get(("top", "p"), 0) + rise - .8 * size
    # las mismas líneas por página que caben en Word
    bottom = height - top - (height - page["top"] - page["bottom"] - pitch + size)
    ref["p"].update(paper_width=width, paper_height=height, left=left / width, right=right / width,
                    top=max(.01, top / height), bottom=min(max(.01, bottom / height), .35))
    if word.mirror and abs(left - right) > .02 * width:
        ref["p"]["even_left"] = right / width
    if "h1" in ref:
        ref["h1"]["space_before"] = max(0, page["top"] + join("top", "h1") + boxes["h1"][1] - top - boxes["h1"][2])
    return ref


def read_word(path):
    """(estilo medido, {texto de un título: papel}) de un .docx."""
    path = Path(path)
    with path.open("rb") as f:
        if f.read(8) == OLE2_MAGIC:
            raise ValueError("Es un documento de Word antiguo (.doc) o con contraseña. Guárdalo como .docx y vuelve a elegirlo.")
    try:
        with DocxZip(path) as z:
            word = WordFile(z)
            sections = _sections(word)
            page, refs = _page(word, sections)
            raw, gaps, labels, marks = _measure_text(word, path, page)
            ref = _to_css(word, raw, gaps, page, marks)
            if ground := sheet(word, next(iter(word.body.iter(W + "sectPr")), None), page):
                ref["page"] = ground
            # con «Primera página diferente» en cada capítulo, sus principios van sin la franja si la suya está vacía
            first = sum(_bool_prop(sect.find(W + "titlePg")) is True for sect, *_ in sections) > 1
            ref.update(read_bands(word, page, refs, first))
    except BadZipFile as e:
        raise ValueError("El archivo no es un documento de Word (.docx) válido.") from e
    return ref, labels
