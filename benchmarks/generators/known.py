"""Un libro conocido, sin formato, y tres escritores propios que lo ponen en PDF, EPUB o Word. Ninguno usa el código de la
aplicación: si lo usaran, el motor evaluado decidiría la respuesta."""
import html
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

import pymupdf

from benchmarks.generators import text
from benchmarks.generators.paper import BOLD, Look, Paper, font_file, measure
from benchmarks.generators.text import Prose

CJK = ("ja", "zh", "ko")
# Piezas de frase de cada idioma: sujeto, acción, final. Inventadas aquí
WORDS = {
    "en": (("the traveller", "an old clockmaker", "Mira", "the captain", "nobody in the village", "the lamplighter's daughter"),
           ("crossed the bridge", "opened the letter", "counted the coins", "lit the lantern", "closed the window", "kept the promise"),
           ("before nightfall", "without a word", "while the rain fell", "for the last time", "beside the harbour")),
    "ja": (("旅人は", "ミラは", "古い時計屋が", "村の誰もが", "若い騎士は"), ("橋を渡って", "手紙を開いて", "灯りをともして", "窓を閉めて", "地図を見つめて"),
           ("静かに笑った", "空を見上げた", "約束を思い出した", "港へ急いだ", "何も言わなかった")),
    "zh": (("旅人", "米拉", "年老的钟表匠", "村里的每个人", "年轻的骑士"), ("走过那座桥", "打开了那封信", "点亮了灯笼", "关上窗户", "看着旧地图"),
           ("然后安静地笑了", "抬头望向天空", "想起了那个约定", "赶往港口", "什么也没有说")),
    "ko": (("여행자는", "미라는", "늙은 시계공이", "마을의 모두가", "젊은 기사는"), ("다리를 건너", "편지를 열고", "등불을 켜고", "창문을 닫고", "지도를 바라보며"),
           ("조용히 웃었다", "하늘을 올려다보았다", "약속을 떠올렸다", "항구로 서둘렀다", "아무 말도 하지 않았다")),
}
TITLE = {"es": "Capítulo {}: {}", "en": "Chapter {}: {}", "ja": "第{}章 {}", "zh": "第{}章 {}", "ko": "제{}장 {}"}
NAMES = {"en": ("The Broken Bridge", "Silver Key", "Ashes in the Snow", "Last Train"), "ja": ("壊れた橋", "銀の鍵", "雪の中の灰", "最後の列車"),
         "zh": ("断桥", "银钥匙", "雪中的灰烬", "末班车"), "ko": ("부서진 다리", "은 열쇠", "눈 속의 재", "마지막 기차")}
NOTE = {"es": ("Festival de la cosecha que se celebra en el norte.", "Moneda de plata; equivale a doce cobres.", "Juego de palabras intraducible con «sal» y «adiós».", "Título de los escribanos del archivo real."),
        "en": ("A harvest festival held in the north.", "Silver coin, worth twelve coppers.", "An untranslatable pun on salt and farewell.", "Rank given to royal archivists."),
        "ja": ("北部で行われる収穫祭のこと。", "銀貨一枚は銅貨十二枚に相当する。", "塩と別れをかけた言葉遊び。"), "zh": ("北方举行的丰收节。", "一枚银币相当于十二枚铜币。", "关于盐与告别的双关语。"),
        "ko": ("북쪽에서 열리는 추수 축제.", "은화 한 닢은 동화 열두 닢과 같다.", "소금과 작별을 이용한 말장난.")}


@dataclass
class Piece:
    kind: str                                  # heading, p, image, table, break
    runs: list = field(default_factory=list)   # [(texto, "", "i" o "b")]
    note: str = ""                             # nota al pie que se llama al final
    link: str = ""                             # dirección del último tramo
    image: bytes = b""
    cells: tuple = ()                          # filas de una tabla
    drop: bool = False                         # empieza con capitular

    @property
    def text(self):
        return "".join(t for t, _ in self.runs)


@dataclass
class Known:
    pieces: list
    lang: str = "es"
    title: str = "El faro de sal"
    author: str = "Autora Inventada"

    @property
    def paragraphs(self):
        """Lo que se lee, en orden, sin las notas ni los separadores."""
        out = []
        for p in self.pieces:
            out += [c for row in p.cells for c in row] if p.kind == "table" else [p.text] if p.kind in ("heading", "p") else []
        return out

    @property
    def headings(self):
        return [p.text for p in self.pieces if p.kind == "heading"]

    @property
    def notes(self):
        return [p.note for p in self.pieces if p.note]

    @property
    def links(self):
        return [p.link for p in self.pieces if p.link]

    @property
    def images(self):
        return [p.image for p in self.pieces if p.kind == "image"]

    def marked(self, style):
        return [t.strip() for p in self.pieces if p.kind == "p" for t, s in p.runs if s == style]


def _sentence(rng, lang):
    who, does, end = (rng.choice(part) for part in WORDS[lang])
    if lang in ("ja", "zh"):
        return f"{who}{does}{end}。"
    line = f"{who} {does} {end}."
    return line[0].upper() + line[1:]


def _story(rng, lang, count):
    if lang == "es":
        return Prose(rng).story(count)
    glue = "" if lang in ("ja", "zh") else " "
    return [glue.join(_sentence(rng, lang) for _ in range(rng.randrange(2, 6))) for _ in range(count)]


def known(rng, picture, lang="es", chapters=3, paragraphs=6, notes=False, table=False, drop=False, links=False, marks=True, pictures=True):
    pieces = []
    names = rng.sample(text.TITLES if lang == "es" else NAMES[lang], min(chapters, 4)) * chapters
    for c in range(1, chapters + 1):
        pieces.append(Piece("heading", [(TITLE[lang].format(c, names[c - 1]), "")]))
        for n, line in enumerate(_story(rng, lang, paragraphs)):
            piece, words = Piece("p", [(line, "")]), line.split(" ")
            if n == 0 and drop:
                line = _sentence(rng, lang) if lang != "es" else Prose(rng).paragraph(4)
                piece = Piece("p", [(line, "")], drop=line[0].isalpha())
            elif marks and lang not in CJK and len(words) > 7 and n % 2:
                style = "i" if n % 4 == 1 else "b"
                piece.runs = [(" ".join(words[:2]) + " ", ""), (" ".join(words[2:4]), style), (" " + " ".join(words[4:]), "")]
            if notes and n == 2:
                piece.note = NOTE[lang][(c - 1) % len(NOTE[lang])]
            if links and n == 3:
                piece.link = f"https://example.org/capitulo-{c}"
                piece.runs = [*piece.runs, (" ", ""), (f"Más en la página {c}", "")]
            pieces.append(piece)
            if n == 3 and c == 1:
                pieces.append(Piece("break"))
        if table and c == 2:
            pieces.append(Piece("table", cells=(("Rango", "Nivel", "Fuerza"), ("Escudero", "12", "340"), ("Capitana", "47", "9210"))))
        if pictures:
            pieces.append(Piece("image", image=picture(rng, c)))
    return Known(pieces, lang)


# PDF

class _Sheet(Paper):
    """Paper con tramos en cursiva y negrita, notas al pie, capitulares, columnas y tablas."""

    def __init__(self, look, columns=1, lang="es"):
        super().__init__(look)
        self.columns, self.column, self.first, self.lang = columns, 0, look.top, lang
        self.feet, self.low, self.count = [], 0.0, 0

    @property
    def span(self):
        k = self.look
        return (k.width - k.left - k.right - 24 * (self.columns - 1)) / self.columns

    @property
    def x0(self):
        return self.look.left + self.column * (self.span + 24)

    def new_page(self):
        self.foot()
        self.column, self.first = 0, self.look.top
        return super().new_page()

    def foot(self):
        """Las notas de la página, abajo, con su filete."""
        if self.page is None or not self.feet:
            return
        k, y = self.look, self.look.height - self.look.bottom - self.low + 10
        self.page.draw_line((k.left, y - 4), (k.left + 120, y - 4), width=0.5)
        for number, line in self.feet:
            y += k.size * 1.1
            self.put(k.left, y, f"{number} {line}", k.size * 0.75, k.font)
        self.feet, self.low = [], 0.0

    def fits(self, height):
        return self.y + height <= self.look.height - self.look.bottom - self.low

    def step(self, height):
        """Baja una línea; al final de la columna, pasa a la siguiente."""
        if not self.fits(height):
            if self.column + 1 < self.columns:
                self.column += 1
                self.y = self.first
            else:
                self.new_page()
        self.y += height

    def rich(self, piece):
        k, size = self.look, self.look.size
        fonts = {"": k.font, "i": "italic" if k.font == "serif" else k.font, "b": BOLD.get(k.font, k.font)}
        if self.page is None:
            self.new_page()
        solid = self.lang in ("ja", "zh")
        words = [(w, fonts[s]) for t, s in piece.runs for w in (t if solid else t.split())]
        linked = len(piece.runs[-1][0] if solid else piece.runs[-1][0].split()) if piece.link else 0
        space, line, width = 0 if solid else measure(k.font, " ", size), [], 0.0
        lines, inset = [], 0.0
        cap = words[0][0][0] if piece.drop else ""
        if cap:
            words[0] = words[0][0][1:], words[0][1]
            inset = measure(k.font, cap, size * 3) + 3
            words = [w for w in words if w[0]]
        limit = lambda n: self.span - (inset if n < 3 else 0) - (k.indent if not n and not cap else 0)
        for word, font in words:
            wide = measure(font, word, size)
            if line and width + space + wide > limit(len(lines)):
                lines.append(line)
                line, width = [], 0.0
            width += wide + (space if line else 0)
            line.append((word, font, wide))
        lines.append(line)
        if cap and not self.fits(size * k.leading * max(3, len(lines))):
            self.new_page()
        for n, line in enumerate(lines):
            if piece.note and n == len(lines) - 1:
                self.low += size * 1.1 + (14 if not self.feet else 0)  # la nota cabe en la página de su llamada
            self.step(size * k.leading)
            x = self.x0 + (inset if n < 3 else 0) + (k.indent if not n and not cap else 0)
            if cap and not n:
                self.put(self.x0, self.y + size * k.leading * 2, cap, size * 3, k.font)
            for m, (word, font, wide) in enumerate(line):
                self.put(x, self.y, word + (" " if space and m < len(line) - 1 else ""), size, font)
                x += wide + space
        if cap and len(lines) < 3:
            self.y += size * k.leading * (3 - len(lines))
        if piece.note:
            self.count += 1
            self.put(x - space, self.y - size * 0.35, str(self.count), size * 0.6, k.font)
            self.feet.append((self.count, piece.note))
        if piece.link:
            tail = lines[-1][-linked:]  # si parte la línea, el enlace va solo en la última
            start = x - sum(w + space for _, _, w in tail)
            self.page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(start - 1, self.y - size, x - space + 1, self.y + 3), "uri": piece.link})
        self.y += k.gap

    def table(self, piece):
        k, wide, tall = self.look, self.span / len(piece.cells[0]), self.look.size * 2
        if not self.fits(tall * len(piece.cells) + 20):
            self.new_page()
        self.y += 10
        for row in piece.cells:
            for n, cell in enumerate(row):
                box = pymupdf.Rect(self.x0 + n * wide, self.y, self.x0 + (n + 1) * wide, self.y + tall)
                self.page.draw_rect(box, width=0.7)
                self.put(box.x0 + 5, box.y1 - k.size * 0.65, cell, k.size, k.font)
            self.y += tall
        self.y += 14


def pdf(book, path, columns=1, scan=False, **look):
    look = Look(**{"font": "cjk" if book.lang in CJK else "serif", **look})
    paper = _Sheet(look, columns, book.lang)
    for p in book.pieces:
        item = text.Item(p.kind, p.text or "* * *", data={"image": p.image})
        if p.kind == "heading":
            paper.heading(item)
            paper.first = paper.y
        elif p.kind == "p":
            paper.rich(p)
        elif p.kind == "table":
            paper.table(p)
        elif p.kind == "image":
            paper.new_page()
            paper.picture(item)
        else:  # en el centro de su columna
            paper.step(look.size * 2)
            paper.put(paper.x0 + paper.span / 2 - 15, paper.y, item.text, look.size, look.font)
            paper.y += look.size
    paper.foot()
    if scan:
        flat = pymupdf.open()
        for page in paper.doc:
            photo = page.get_pixmap(dpi=200, alpha=False).tobytes("jpeg", jpg_quality=80)
            flat.new_page(width=page.rect.width, height=page.rect.height).insert_image(page.rect, stream=photo)
        path.write_bytes(flat.tobytes(deflate=True))
    else:
        paper.save(path, toc=True)
    return path


# EPUB

def epub(book, path, version=3, font=False):
    from benchmarks.evaluation.epub import CONTAINER, XHTML, pack
    files, items, points, bodies, notes = {"META-INF/container.xml": CONTAINER.format("OPS/libro.opf")}, [], [], [], []
    css = "p { text-indent: 1.2em; margin: 0 }\n.capitular { float: left; font-size: 3em; line-height: 0.9 }\ntd { border: 1px solid }\n"
    if font:
        css = '@font-face { font-family: "Propia"; src: url(../fuentes/propia.ttf) }\nbody { font-family: "Propia", serif }\n' + css
        with open(font_file("bitter"), "rb") as f:
            files["OPS/fuentes/propia.ttf"] = f.read()
        items.append(("propia", "fuentes/propia.ttf", "font/ttf" if version == 3 else "application/x-font-ttf"))
    files["OPS/css/libro.css"] = css
    items.append(("css", "css/libro.css", "text/css"))
    plates = 0
    for p in book.pieces:
        if p.kind == "heading":
            points.append((p.text, f"texto/cap{len(points) + 1}.xhtml"))
            bodies.append([f"<h1>{html.escape(p.text)}</h1>"])
        elif p.kind == "p":
            parts = [f"<{s}>{html.escape(t, quote=False)}</{s}>" if s else html.escape(t, quote=False) for t, s in p.runs]
            if p.drop:
                parts[0] = f'<span class="capitular">{p.text[0]}</span>' + html.escape(p.runs[0][0][1:], quote=False)
            if p.link:
                parts[-1] = f'<a href="{p.link}">{parts[-1]}</a>'
            if p.note:
                notes.append(p.note)
                mark = ' epub:type="noteref"' if version == 3 else ""
                parts.append(f'<a{mark} href="notas.xhtml#n{len(notes)}" id="r{len(notes)}"><sup>{len(notes)}</sup></a>')
            bodies[-1].append(f"<p>{''.join(parts)}</p>")
        elif p.kind == "table":
            bodies[-1].append("<table>" + "".join("<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in row) + "</tr>" for row in p.cells) + "</table>")
        elif p.kind == "image":
            plates += 1
            files[f"OPS/img/lamina{plates}.jpg"] = p.image
            items.append((f"lamina{plates}", f"img/lamina{plates}.jpg", "image/jpeg"))
            bodies[-1].append(f'<p><img src="../img/lamina{plates}.jpg" alt="Lámina {plates}"/></p>')
        else:
            bodies[-1].append("<p>* * *</p>")
    link = '<link rel="stylesheet" type="text/css" href="../css/libro.css"/>'
    if notes:
        points.append(("Notas", "texto/notas.xhtml"))
        kind = ' epub:type="footnote"' if version == 3 else ""
        bodies.append(["<h1>Notas</h1>"] + [f'<div{kind} id="n{n}"><p><a href="cap{n}.xhtml#r{n}">{n}</a> {html.escape(t)}</p></div>' for n, t in enumerate(notes, 1)])
    page = XHTML if version == 3 else XHTML.replace("<!DOCTYPE html>", '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">').replace(' xmlns:epub="http://www.idpf.org/2007/ops"', "")
    for n, ((title, name), body) in enumerate(zip(points, bodies), 1):
        files[f"OPS/{name}"] = page.replace('lang="es"', f'lang="{book.lang}"').format(html.escape(title), link, "\n".join(body))
        items.append((f"c{n}", name, "application/xhtml+xml"))
    if version == 3:
        files["OPS/nav.xhtml"] = XHTML.format("Índice", "", '<nav epub:type="toc"><ol>' + "".join(f'<li><a href="{h}">{html.escape(t)}</a></li>' for t, h in points) + "</ol></nav>")
        last, toc = '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>', ""
    else:
        files["OPS/toc.ncx"] = ('<?xml version="1.0" encoding="utf-8"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><head/><docTitle><text>L</text></docTitle><navMap>'
                                + "".join(f'<navPoint id="p{n}" playOrder="{n}"><navLabel><text>{html.escape(t)}</text></navLabel><content src="{h}"/></navPoint>' for n, (t, h) in enumerate(points, 1)) + "</navMap></ncx>")
        last, toc = '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>', ' toc="ncx"'
    files["OPS/libro.opf"] = (
        f'<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf" version="{version}.0" unique-identifier="uid"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f'<dc:identifier id="uid">urn:uuid:7d1e0c3a-1111-4222-8333-0123456789ab</dc:identifier><dc:title>{book.title}</dc:title><dc:language>{book.lang}</dc:language><dc:creator>{book.author}</dc:creator>'
        + ('<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>' if version == 3 else "") + "</metadata><manifest>"
        + "".join(f'<item id="{i}" href="{h}" media-type="{k}"/>' for i, h, k in items) + last + f"</manifest><spine{toc}>"
        + "".join(f'<itemref idref="{i}"/>' for i, _, k in items if k == "application/xhtml+xml") + "</spine></package>")
    path.write_bytes(pack({n: d.encode("utf-8") if isinstance(d, str) else d for n, d in files.items()}))
    return path


# Word

W = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
     'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
     'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"')
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _run(words, style="", extra=""):
    marks = extra + ("<w:i/>" if style == "i" else "<w:b/>" if style == "b" else "")
    return f'<w:r>{f"<w:rPr>{marks}</w:rPr>" if marks else ""}<w:t xml:space="preserve">{escape(words)}</w:t></w:r>'


def docx(book, path, columns=1, header="", font=""):
    import zipfile
    body, rels, media, notes = [], [], {}, []

    def relation(kind, target, outside=False):
        rels.append(f'<Relationship Id="rId{len(rels) + 1}" Type="{REL}/{kind}" Target="{escape(target)}"{" TargetMode=\"External\"" if outside else ""}/>')
        return f"rId{len(rels)}"
    relation("styles", "styles.xml")
    for p in book.pieces:
        if p.kind == "heading":
            body.append(f'<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>{_run(p.text)}</w:p>')
        elif p.kind == "p":
            runs = p.runs
            if p.drop:  # así lo guarda Word: la letra, en un marco propio, y el resto en otro párrafo
                body.append(f'<w:p><w:pPr><w:keepNext/><w:framePr w:dropCap="drop" w:lines="3" w:wrap="around" w:vAnchor="text" w:hAnchor="text"/></w:pPr>{_run(p.text[0], extra="<w:sz w:val=\"72\"/>")}</w:p>')
                runs = [(runs[0][0][1:], runs[0][1]), *runs[1:]]
            parts = [_run(t, s) for t, s in runs]
            if p.link:
                parts[-1] = f'<w:hyperlink r:id="{relation("hyperlink", p.link, True)}">{parts[-1]}</w:hyperlink>'
            if p.note:
                notes.append(p.note)
                parts.append(f'<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:footnoteReference w:id="{len(notes) + 1}"/></w:r>')
            body.append(f"<w:p>{''.join(parts)}</w:p>")
        elif p.kind == "table":
            grid = "<w:tblGrid>" + '<w:gridCol w:w="3000"/>' * len(p.cells[0]) + "</w:tblGrid>"
            body.append("<w:tbl><w:tblPr><w:tblW w:w=\"0\" w:type=\"auto\"/></w:tblPr>" + grid + "".join(
                "<w:tr>" + "".join(f'<w:tc><w:tcPr><w:tcW w:w="3000" w:type="dxa"/></w:tcPr><w:p>{_run(c)}</w:p></w:tc>' for c in row) + "</w:tr>" for row in p.cells) + "</w:tbl>")
        elif p.kind == "image":
            n = len(media) + 1
            media[f"word/media/lamina{n}.jpg"] = p.image
            place = relation("image", f"media/lamina{n}.jpg")
            size = 'cx="3048000" cy="4000500"'
            body.append(f'<w:p><w:r><w:drawing><wp:inline><wp:extent {size}/><wp:docPr id="{n}" name="Lámina {n}"/><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
                        f'<pic:pic><pic:nvPicPr><pic:cNvPr id="{n}" name="lamina{n}.jpg"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="{place}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
                        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext {size}/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>')
        else:
            body.append(f'<w:p><w:pPr><w:jc w:val="center"/></w:pPr>{_run("* * *")}</w:p>')
    files, kinds, section = {}, "", ""
    if notes:
        relation("footnotes", "footnotes.xml")
        kinds += '<Override PartName="/word/footnotes.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"/>'
        files["word/footnotes.xml"] = (f'{HEAD}<w:footnotes {W}><w:footnote w:type="separator" w:id="0"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>'
                                       '<w:footnote w:type="continuationSeparator" w:id="1"><w:p><w:r><w:continuationSeparator/></w:r></w:p></w:footnote>'
                                       + "".join(f'<w:footnote w:id="{n}"><w:p><w:r><w:footnoteRef/></w:r>{_run(" " + t)}</w:p></w:footnote>' for n, t in enumerate(notes, 2)) + "</w:footnotes>")
    if header:
        section = f'<w:headerReference w:type="default" r:id="{relation("header", "header1.xml")}"/>'
        kinds += '<Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>'
        files["word/header1.xml"] = f"{HEAD}<w:hdr {W}><w:p>{_run(header)}</w:p></w:hdr>"
    fonts = f'<w:rFonts w:ascii="{font}" w:hAnsi="{font}"/>' if font else ""
    files |= {
        "[Content_Types].xml": f'{HEAD}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                               '<Default Extension="xml" ContentType="application/xml"/><Default Extension="jpg" ContentType="image/jpeg"/>'
                               '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                               '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
                               f'<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>{kinds}</Types>',
        "_rels/.rels": f'{HEAD}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="{REL}/officeDocument" Target="word/document.xml"/>'
                       '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/></Relationships>',
        "docProps/core.xml": f'{HEAD}<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/">'
                             f"<dc:title>{book.title}</dc:title><dc:creator>{book.author}</dc:creator><dc:language>{book.lang}</dc:language></cp:coreProperties>",
        "word/styles.xml": f'{HEAD}<w:styles {W}><w:docDefaults><w:rPrDefault><w:rPr>{fonts}<w:sz w:val="22"/></w:rPr></w:rPrDefault></w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
                           '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:rPr><w:b/><w:sz w:val="36"/></w:rPr></w:style></w:styles>',
        "word/_rels/document.xml.rels": f'{HEAD}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{"".join(rels)}</Relationships>',
        "word/document.xml": f'{HEAD}<w:document {W}><w:body>{"".join(body)}<w:sectPr>{section}<w:pgSz w:w="11906" w:h="16838"/><w:cols w:num="{columns}"/></w:sectPr></w:body></w:document>'}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in {**files, **media}.items():
            z.writestr(zipfile.ZipInfo(name), data, zipfile.ZIP_DEFLATED)
    return path


__all__ = ["CJK", "Known", "Piece", "docx", "epub", "known", "pdf"]
