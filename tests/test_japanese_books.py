"""Un EPUB japonés en PDF y en Word: su letra, sus espacios, su índice, sus rótulos y su diseño de plantilla."""

import base64
import io
import xml.etree.ElementTree as ET
import zipfile
from functools import lru_cache

import pymupdf
from PIL import Image

from lnc.motor import convert
from lnc.motor.convert.docx_styles import W
from lnc.motor.design.import_reference import import_reference

TMP = None

def _png(width, height):
    data = io.BytesIO()
    Image.new("RGB", (width, height), "#224466").save(data, "PNG")
    return data.getvalue()


LONG = "薄暗い廊下の先には古い扉があり、彼女はためらいながらもその冷たい取っ手に指をかけて、ゆっくりと息を吐いた。"
SHOUT = "「待って！　まだ何も話していないのに、どうしてそんなに急いで行ってしまうの？　お願いだからもう少しだけここにいて」"
TITLES = ("第一章 春", "第二章 夏")
MODEL = {"page": {"image": base64.b64encode(_png(306, 396)).decode()},
         "p": {"size": 12, "leading": 1.32, "indent": 24, "space_after": 12, "space_before": 0, "align": "justify",
               "family": "Times New Roman", "color": "#000000", "paper_width": 612, "paper_height": 792,
               "left": .139, "right": .139, "top": .09, "bottom": .09},
         "toc": {"size": 15, "leading": 1.8, "family": "Times New Roman", "color": "#aa0000"}}


@lru_cache(None)
def _book(folder):
    """Un EPUB como los de las editoriales japonesas: la hoja principal solo importa las demás, la sangría va en el texto, el rótulo
    de cada capítulo es un dibujo alto y estrecho, y el índice nombra cada archivo dos veces."""
    path = folder / "japones.epub"
    page = lambda body: (f'<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub='
                                f'"http://www.idpf.org/2007/ops" xml:lang="ja" class="hltr"><head><title>春の本</title><link rel='
                                f'"stylesheet" type="text/css" href="../style/book.css"/></head><body>{body}</body></html>')
    # el <title> de cada página es el del libro, como en los de verdad
    files = {"style/book.css": '@charset "utf-8";\n@import "reset.css";\n@import url(look.css);',
             "style/reset.css": "body > p, div > p { text-indent: inherit; margin: 0 }",
             "style/look.css": "img.logo { height: 4em } .hltr img.logo { vertical-align: middle } .hltr .deep { margin-left: 3em }",
             "image/strip.png": _png(68, 1000), "image/logo.png": _png(1200, 320),
             "text/cover.xhtml": page('<p><img src="../image/cover.png" alt=""/></p>'), "image/cover.png": _png(612, 792)}
    links = ""
    for n, title in enumerate(TITLES, 1):
        prose = "".join(f"<p>　{LONG * 3}</p><p>{SHOUT}</p>" for _ in range(6))
        files[f"text/t{n}.xhtml"] = page(f'<div id="a{n}"><p><img src="../image/strip.png" alt=""/></p></div>')
        files[f"text/c{n}.xhtml"] = page(f'<div>{prose}<p>　　　■</p>{prose}<p class="deep">終わり</p></div>')
        links += f'<li><a href="text/t{n}.xhtml">{title}</a></li><li><a href="text/t{n}.xhtml#a{n}">{title}</a></li>'
    files["text/end.xhtml"] = page('<div><p>発行<img class="logo" src="../image/logo.png" alt=""/></p><p>東京都中野区の会社です</p></div>')
    files["nav.xhtml"] = page(f'<nav epub:type="toc"><ol>{links}<li><a href="text/end.xhtml">奥付</a></li></ol></nav>')
    names = [n for n in files if n.startswith("text/")]
    kinds = {"css": "text/css", "png": "image/png", "xhtml": "application/xhtml+xml"}
    items = "".join(f'<item id="i{n}" href="{name}" media-type="{kinds[name.rpartition(".")[2]]}"'
                    f'{" properties=" + chr(34) + "nav" + chr(34) if name == "nav.xhtml" else ""}/>' for n, name in enumerate(files))
    spine = "".join(f'<itemref idref="i{list(files).index(name)}"/>' for name in names)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                   '<rootfile full-path="item/book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        z.writestr("item/book.opf", '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="u"><metadata '
                   'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="u">x</dc:identifier><dc:title>春の本</dc:title>'
                   f'<dc:language>ja</dc:language></metadata><manifest>{items}</manifest><spine>{spine}</spine></package>')
        for name, data in files.items():
            z.writestr(f"item/{name}", data)
    book = convert.analyze(path)
    return book, [(k, book.blocks[k].title or convert._plain(book.blocks[k])) for k in book.candidates]


def _rows(page):
    """[(x0, x1, base, letra, tamaño, color, texto)] de los renglones de una página, de arriba abajo."""
    rows = {}
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", ()):
            for s in line["spans"]:
                if s["text"].strip():
                    rows.setdefault(round(s["origin"][1]), []).append(s)
    return [(min(s["bbox"][0] for s in row), max(s["bbox"][2] for s in row), base, row[0]["font"], round(row[0]["size"], 1),
             row[0]["color"], "".join(s["text"] for s in row)) for base, row in sorted(rows.items())]


def test_japanese_epub_to_pdf_with_a_model():
    """Al PDF: letra con remates, una sola sangría, renglones hasta el margen, el separador centrado, el rótulo en una hoja entera, cada
    capítulo una vez en el índice, con la letra del índice del modelo, y el logotipo en su línea sin pisar la siguiente."""
    book, chapters = _book(TMP)
    out = TMP / "japones.pdf"
    convert.write_pdf(book, chapters, out, convert.MODEL_SIZE, contents=True, template={"reference": MODEL})
    with pymupdf.open(out) as pdf:
        toc = [title for _, title, _ in pdf.get_toc()]
        pages = [_rows(page) for page in pdf]
        art = [[pymupdf.Rect(i["bbox"]) for i in page.get_image_info()] for page in pdf]
    left, right = 612 * .139, 612 * (1 - .139)
    assert [toc.count(title) for title in TITLES] == [1, 1], toc
    strips = [box for boxes in art for box in boxes if box.height > 8 * box.width]
    assert [round(box.height) for box in strips] == [792, 792], strips  # el rótulo, del alto de la hoja
    body = [row for rows in pages for row in rows if "廊下" in row[6] or "取っ手" in row[6]]
    assert all("Mincho" in row[3] for row in body), {row[3] for row in body}
    inner = [row for rows in pages for row, below in zip(rows, rows[1:]) if row[6][-1] not in "。」" and 10 < below[2] - row[2] < 18 and len(row[6]) > 20]
    assert len(inner) > 30 and all(abs(row[1] - right) < 1.5 for row in inner), [(round(row[1]), row[6][-5:]) for row in inner]
    starts = {round(row[0] - left) for row in body if row[6].startswith("薄暗い廊下") and row[0] > left + 2}
    assert starts == {24}, starts
    signs = [row for rows in pages for row in rows if row[6] == "■"]
    assert len(signs) == 2 and all(abs((row[0] + row[1]) / 2 - 306) < 2 for row in signs), signs
    ends = {round(row[0] - left) for rows in pages for row in rows if row[6] == "終わり"}
    assert ends == {36 + 24}, ends  # una regla de una hoja importada que cuenta con la clase de <html>
    index = [row for row in pages[1] if "章" in row[6]]
    assert len(index) == 2 and all(row[4:6] == (15, 0xaa0000) for row in index), pages[1]
    last = next(n for n, rows in enumerate(pages) if any("中野区" in row[6] for row in rows))
    logo, below = min(art[last], key=lambda r: r.height), next(row for row in pages[last] if "中野区" in row[6])
    assert abs(logo.height - 48) < 1 and logo.y1 <= below[2] - 10, (logo, below)


def test_japanese_epub_to_word_with_a_model():
    """Al Word: letra japonesa de verdad, los espacios anchos, las reglas de corte, el número de cada página del índice puesto por Word, el
    rótulo con su título en una hoja del tamaño del libro y el logotipo en su línea, no en una hoja."""
    book, chapters = _book(TMP)
    out = TMP / "japones.docx"
    convert.write_docx(book, chapters, out, pdf_options={"size": convert.MODEL_SIZE, "contents": True}, template={"reference": MODEL})
    with zipfile.ZipFile(out) as z:
        links = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("word/_rels/document.xml.rels"))}
        bands = {name: b"<wp:anchor" in z.read(f"word/{name}") for name in links.values() if "header" in name}
        document, styles, settings = (ET.fromstring(z.read(f"word/{name}.xml")) for name in ("document", "styles", "settings"))
    text = lambda node: "".join(t.text or "" for t in node.iter(W + "t"))
    paragraphs = [p for p in document.iter(W + "p") if "取っ手" in text(p)]
    default = styles.find(f".//{W}docDefaults//{W}rFonts")
    faces = {(f if f is not None else default).get(W + "eastAsia") for p in paragraphs for f in [p.find(f".//{W}rFonts")]}
    assert len(paragraphs) == 24 and faces <= {"MS Mincho", None} and default.get(W + "eastAsia") == "MS Mincho", faces
    normal = styles.find(f"{W}style[@{W}styleId='Normal']")
    step = int(normal.find(f".//{W}spacing").get(W + "line")) / 240 * 1.3 * 12  # Word da 1,3 em a un renglón sencillo de MS Mincho
    assert abs(step - 1.32 * 12) < .1, step
    assert sum("待って！　まだ" in text(p) for p in document.iter(W + "p")) == 24
    assert settings.find(W + "updateFields") is not None and settings.find(W + "strictFirstAndLastChars") is not None
    fields = [p for p in document.iter(W + "p") if any("PAGEREF" in (i.text or "") for i in p.iter(W + "instrText"))]
    assert [text(p) for p in fields][:2] == list(TITLES), [text(p) for p in fields]  # sin un «1» falso en cada línea
    sheets = [(s.find(W + "pgSz").get(W + "w"), s.find(W + "pgSz").get(W + "h")) for s in document.iter(W + "sectPr")]
    assert set(sheets) == {("12240", "15840")}, sheets
    R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
    first = next(s for s in document.iter(W + "sectPr") if s.find(W + "pgMar").get(W + "left") != "0")
    assert [bands[links[h.get(R)]] for h in first.iter(W + "headerReference")] == [True], "el índice, sin el fondo del modelo"
    lonely = [text(p) for p in document.iter(W + "p") if text(p) in TITLES and p not in fields and p.find(f".//{W}vanish") is None
              and p.find(f".//{W}drawing") is None]
    assert not lonely, lonely  # el título que solo está en el índice ya lo dice su rótulo: no abre una página vacía
    logo = next(p for p in document.iter(W + "p") if "発行" in text(p))
    size = logo.find(".//{*}inline/{*}extent")
    assert size is not None and abs(int(size.get("cy")) / 12700 - 48) < 1, ET.tostring(logo)[:900]


def test_model_gives_the_look_of_its_contents():
    """Las líneas con puntos guía y un número del modelo dan la letra de «Contenido»."""
    path = TMP / "modelo-con-indice.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=440, height=640)
        for n in range(6):
            page.insert_text((60, 120 + 27 * n), f"Capítulo {n + 1}: Viaje {'.' * 40} {9 + n}", fontsize=15, color=(.6, 0, 0))
        for n in range(4):
            page = doc.new_page(width=440, height=640)
            for row in range(25):
                page.insert_text((60, 90 + 17 * row), "Un pasillo largo con muchas ventanas y tres puertas", fontsize=12)
        doc.save(path)
    toc = import_reference(path).get("toc", {})
    assert (toc.get("size"), toc.get("color")) == (15, "#990000") and abs(toc["leading"] * 15 - 27) < .3, toc
