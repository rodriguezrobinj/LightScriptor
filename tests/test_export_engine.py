"""Motor de exportación (lnc.motor.export): Word, Markdown, texto y página web con todo lo que lleva un libro."""

import base64
import hashlib
import io
import json
import re
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from time import time_ns
from unittest.mock import patch
from urllib.parse import unquote

from PIL import Image

from lnc.motor import convert, export
from lnc.motor.convert.docx_styles import W
from lnc.motor.convert.model import Block, Book
from lnc.motor.export import files

from tests.helpers import js, wait_for, with_chromium

TMP = None

STYLE = {"id": "est-carta-del-rey", "name": "Carta del rey", "props": {
    "font_family": "Georgia", "font_size": 1.2, "bold": True, "small_caps": True, "color": "#224466", "align": "center",
    "indent": 1.0, "space_before": 1.0}}
RAW_TABLE = ('<tr><th colspan="2" style="background-color: #112233; color: #ffffff">Unida</th></tr>'
             '<tr><td rowspan="2">Alta</td><td>1</td></tr><tr><td>2</td></tr>')


def _picture(color, kind="JPEG", size=(60, 90)):
    data = io.BytesIO()
    Image.new("RGB", size, color).save(data, kind)
    return data.getvalue()


PHOTO, COVER, ICON, ORNAMENT = _picture("navy", size=(120, 60)), _picture("darkred"), _picture("green", "PNG", (16, 16)), _picture("gray")


def _rich_book():
    """(libro, capítulos, descripciones) con cada cosa que admite el editor."""
    def p(text, align="", opening=""):
        return Block("p", 1, text, align=align, opening=opening)

    icon = f'<img class="icono" src="data:image/png;base64,{base64.b64encode(ICON).decode()}" alt=""/>'
    blocks = [
        Block("heading", 1, "Capítulo 1: El <i>alba</i>"),
        p('Va <b>negrita</b>, <i>cursiva</i>, <u>subraya</u>, <s>tacha</s>, <small class="sc">versal</small>, '
          "x<sup>2</sup> y H<sub>2</sub>O."),
        p('<code>x = 1</code> <span style="color: #cc0000">rojo</span> <a href="https://example.com/a?b=1&amp;c=2">web</a> '
          f'y <a href="lnc:cap:Capítulo 2">salto</a> {icon}.'),
        p('El <ruby>漢字<rt>かんじ</rt></ruby> se lee<span class="nota">Nota <i>una</i>, en '
          '<a href="https://example.org/n">fuente</a>.</span> así.'),
        p("Al centro", "center"),
        p("Cita larga.", opening="<blockquote>"),
        p("Con estilo", opening='<p class="est-carta-del-rey">'),
        p("Nivel: 10", "frame:juego"), p("Fuerza: 5", "frame-center:juego"),
        p("Aviso rojo", "frame:simple fondo-ffeeee borde-cc0000"),
        p("manzana", "list-disc"), p("pera", "list-disc"), p("primero", "list-decimal"), p("segundo", "list-decimal"),
        Block("break", 1, "* * *"), Block("break", 1, image=ORNAMENT),
        Block("heading", 1, "Apartado", tag="h2"),
        p("Clase | Nivel | Oro", "table-head:anchos-50-25-25 cebra"), p("Mago | 13", "table:unir-1-2 anchos-50-25-25 cebra"),
        p("Texto entre tablas."),
        Block("p", 1, RAW_TABLE, tag="table", opening='<table style="border-collapse: collapse; width: 60%">'),
        Block("image", 1, image=PHOTO), Block("break", 1, tag="hr"),
        Block("heading", 2, "Capítulo 2"),
        p('Fin * con _marcas_, &lt;b&gt; y a | b<span class="nota">Segunda.</span>'), p("- Diálogo con guion."),
        p("<i>Todo pensado, de principio a fin.</i>"),
    ]
    book = Book('Mi "Novela": parte #1', "Ána Ñu", COVER, blocks, [0, 23], series="Serie: X", volume="3",
                description="Línea 1\nLínea 2 <b>&", named_styles=[STYLE])
    return book, [(0, "Capítulo 1: El alba"), (23, "Capítulo 2")], {convert.image_key(PHOTO): 'Un "mapa" & su leyenda'}


def _texts(node):
    """Los párrafos de un nodo, con lo que lleve dentro."""
    if isinstance(node, export.TableNode):
        return [p for row in node.rows for cell in row for p in cell.paragraphs]
    return getattr(node, "paragraphs", None) or getattr(node, "items", None) or ([node] if hasattr(node, "runs") else [])


def test_export_document_keeps_every_part_of_the_book():
    """El documento intermedio agrupa recuadros, listas y tablas, aplica los reemplazos y no pierde texto."""
    book, chapters, alts = _rich_book()
    doc = export.build_document(book, chapters, replacements=[("Mago", "Bruja")], alts=alts)
    kinds = [type(n).__name__.removesuffix("Node") for n in doc.nodes]
    assert kinds == ["Heading", *["Paragraph"] * 6, "Frame", "Frame", "List", "List", "Break", "Break", "Heading",
                     "Table", "Paragraph", "Table", "Image", "Break", "Heading", *["Paragraph"] * 3], kinds
    read = " ".join(export.plain_text(p.runs) for n in doc.nodes for p in _texts(n)).split()
    read += " ".join(export.plain_text(note.runs) for note in doc.notes).split()
    wanted = re.sub(r"<rt>.*?</rt>|<[^>]+>", " ", " ".join(b.html for b in book.blocks).replace("Mago", "Bruja"))
    letters = [sorted(re.sub(r"[\W\d]|lt|gt", "", "".join(words))) for words in (read, wanted.split())]
    assert letters[0] == letters[1], "se perdió texto"
    runs = {r.text: r for n in doc.nodes for p in _texts(n) for r in p.runs}
    assert runs["negrita"].bold and runs["cursiva"].italic and runs["subraya"].underline and runs["tacha"].strike
    assert runs["versal"].small_caps and runs["x = 1"].mono and runs["rojo"].color == "#cc0000"
    assert runs["漢字"].ruby == ("漢字", "かんじ") and runs["salto"].href == f"#{doc.nodes[-4].anchor}"
    frame, native, raw = doc.nodes[7], doc.nodes[14], doc.nodes[16]
    assert frame.kind == "juego" and [p.align for p in frame.paragraphs] == ["", "center"]
    assert native.rows[1][1].colspan == 2 and native.col_widths == [50, 25, 25] and native.table_style == "cebra"
    assert raw.rows[0][0].colspan == 2 and raw.rows[0][0].background == "#112233" and raw.rows[1][0].rowspan == 2
    assert doc.styles[0].name == "Carta del rey" and doc.nodes[6].style_id == doc.styles[0].id


def test_docx_picture_sheets_follow_pdf_width():
    blocks = [Block("p", 1, "Antes"), Block("image", 1, image=_picture("blue", size=(1600, 800))),
              Block("image", 1, image=_picture("green", size=(800, 1400))),
              Block("image", 1, image=_picture("purple", size=(400, 2400))), Block("p", 1, "Después")]
    path = TMP / "laminas.docx"
    convert.write_docx(Book("Libro", "", COVER, blocks, []), [], path, include_cover=True,
                       template={"reference": {"footer": {"text": "Pie {page}"}}}, pdf_options={"size": "A5"})
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
        rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("word/_rels/document.xml.rels"))}
        xmls = {n: z.read(n) for n in z.namelist() if n.endswith(".xml")}
    part_text = lambda rid: "".join(ET.fromstring(xmls["word/" + rels[rid]]).itertext()).strip()
    sections = list(root.iter(W + "sectPr"))
    assert len(sections) == 6
    # La tira extrema (400×2400) supera las 22" de Word (31680) y se acota conservando proporción.
    for section, height in zip(sections, (12600, 11900, 4200, 14700, 31680, 11900)):
        size = section.find(W + "pgSz")
        assert (size.get(W + "w"), size.get(W + "h")) == ("8400", str(height))
        ftrs = section.findall(W + "footerReference")
        if height == 11900:
            assert any("Pie" in part_text(f.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")) for f in ftrs)
        else:
            assert section.find(W + "titlePg") is not None
            assert set(section.find(W + "pgMar").attrib.values()) == {"0"}
            assert all(not part_text(f.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")) for f in ftrs)
    anchors = root.findall(".//{*}anchor")
    assert len(anchors) == 4
    for anchor, height in zip(anchors[:3], (12600, 4200, 14700)):
        for axis in ("H", "V"):
            pos = anchor.find("{*}position" + axis)
            assert pos.get("relativeFrom") == "page" and pos.findtext("{*}posOffset") == "0"
        assert anchor.find("{*}extent").attrib == {"cx": str(8400 * 635), "cy": str(height * 635)}
    # Tira extrema: alto tope 31680, ancho proporcional y centrada horizontalmente
    tall_ext = anchors[3].find("{*}extent").attrib
    assert int(tall_ext["cy"]) == 31680 * 635 and int(tall_ext["cx"]) < 8400 * 635
    assert int(anchors[3].find("{*}positionH").findtext("{*}posOffset")) > 0
    assert [t.text for t in root.iter(W + "t")] == ["Antes", "Después"]

    # Modo impresión (márgenes en espejo): todas las hojas conservan el alto del papel con la lámina centrada
    mirror_path = TMP / "laminas-espejo.docx"
    convert.write_docx(Book("Libro", "", COVER, [Block("image", 1, image=_picture("blue", size=(1600, 800))),
                                                 Block("p", 1, "Texto")], []), [], mirror_path, include_cover=True,
                       pdf_options={"size": "A5", "mirror_margins": True})
    with zipfile.ZipFile(mirror_path) as z:
        mroot = ET.fromstring(z.read("word/document.xml"))
    assert [(s.find(W + "pgSz").get(W + "w"), s.find(W + "pgSz").get(W + "h")) for s in mroot.iter(W + "sectPr")] == [
        ("8400", "11900")] * 3
    m_anchors = mroot.findall(".//{*}anchor")
    assert len(m_anchors) == 2 and int(m_anchors[1].find("{*}positionV").findtext("{*}posOffset")) > 0


def test_docx_matches_pdf_design_headers_toc_and_fonts():
    """El Word replica fuentes OFL incrustadas, títulos, adornos, capitular, cabeceras por capítulo, índice y notas finales."""
    blocks = [
        Block("heading", 1, "Capítulo 1: El amanecer"),
        Block("p", 1, "«Ella abrió la puerta» y siguió caminando.<span class=\"nota\">Nota uno.</span>"),
        Block("break", 1, "* * *"),
        Block("heading", 1, "Apartado", tag="h2"),
        Block("image", 1, image=_picture("navy", size=(1200, 600))),
        Block("p", 1, "Después de la lámina."),
        Block("heading", 2, "Capítulo 2: La noche"),
        Block("p", 2, "Texto final."),
    ]
    book = Book("Mi Novela", "Autora", COVER, blocks, [0, 6], description="Sinopsis breve.", series="Saga", volume="1")
    chapters = [(0, "Capítulo 1: El amanecer"), (6, "Capítulo 2: La noche")]
    out = TMP / f"pdf-paridad-{time_ns()}.docx"
    tpl = {"color": "#8b3a1a", "opening": "Capitular", "ornament": "✦", "line_height": "Amplio", "paragraph_gap": "Medio"}
    pdf_opts = dict(size="A5", style="Novela ligera", title_style="Ornamentado", font="Literata", heading_font="Eagle Lake",
                    separator="Según el estilo", separator_color="#335577", box_style="Pantalla de juego",
                    running_headers=True, chapter_start="recto", footnote_mode="end",
                    contents=True, synopsis=True, credits=True, template=tpl)
    convert.write_docx(book, chapters, out, include_cover=True, template=tpl, pdf_options=pdf_opts)
    with zipfile.ZipFile(out) as z:
        names = set(z.namelist())
        doc_xml = z.read("word/document.xml").decode()
        styles_xml = z.read("word/styles.xml").decode()
        settings_xml = z.read("word/settings.xml").decode()
        font_table = z.read("word/fontTable.xml").decode()
        endnotes_xml = z.read("word/endnotes.xml").decode()
        rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("word/_rels/document.xml.rels"))}
        xmls = {n: z.read(n) for n in z.namelist() if n.endswith(".xml")}
    part_text = lambda rid: "".join(ET.fromstring(xmls["word/" + rels[rid]]).itertext()).strip()
    assert "word/endnotes.xml" in names and "Nota uno." in endnotes_xml
    assert 'w:name="Literata"' in font_table and 'w:name="Eagle Lake"' in font_table
    assert any(n.startswith("word/fonts/") and n.endswith(".odttf") for n in names)
    assert "<w:embedTrueTypeFonts/>" in settings_xml and "<w:autoHyphenation/>" in settings_xml
    assert '<w:type w:val="oddPage"/>' in doc_xml
    assert "PAGEREF _cap1" in doc_xml and "Sinopsis breve." in doc_xml and "Autor" in doc_xml
    assert "«E" in doc_xml and "w:dropCap=\"drop\"" in doc_xml  # capitular con signo de apertura
    assert "335577" in doc_xml and "❖" in doc_xml  # separador coloreado de Novela ligera
    assert "✦" in doc_xml and 'w:val="AdornoTitulo"' in doc_xml  # adorno de plantilla
    assert 'w:fill="000000"' in styles_xml and 'w:color="00219b"' in styles_xml  # box_style Pantalla de juego
    root = ET.fromstring(doc_xml)
    chapter_sects = [s for s in root.iter(W + "sectPr") if s.find(W + "type") is not None]
    assert len(chapter_sects) == 2
    for sect in chapter_sects:
        assert sect.find(W + "titlePg") is not None
        first_hdrs = [h for h in sect.findall(W + "headerReference") if h.get(W + "type") == "first"]
        assert first_hdrs and all(not part_text(h.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")) for h in first_hdrs)
        def_hdrs = [h for h in sect.findall(W + "headerReference") if h.get(W + "type") == "default"]
        assert def_hdrs and any("Capítulo" in part_text(h.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")) for h in def_hdrs)

    # Reabrir un Word con adornos de título y capitular conserva los capítulos y no confunde el adorno con separador
    plain_out = TMP / f"adornos-vuelta-{time_ns()}.docx"
    convert.write_docx(book, chapters, plain_out, include_cover=True, template={"ornament": "✦", "opening": "Capitular"},
                       pdf_options={"size": "A5", "style": "Novela ligera", "title_style": "Línea corta"})
    back = convert.analyze(plain_out)
    assert [convert._plain(back.blocks[k]) for k in back.candidates] == ["Capítulo 1: El amanecer", "Capítulo 2: La noche"]
    assert sum(b.kind == "break" for b in back.blocks) == 1
    assert any("«Ella abrió la puerta»" in convert._plain(b) for b in back.blocks)


def test_docx_is_rich_and_comes_back_whole():
    """El Word lleva estilos, notas, furigana, tablas y descripciones de verdad; al reabrirlo el libro sigue entero."""
    book, chapters, alts = _rich_book()
    book.blocks[-1].html += " \x0b\x00"  # un carácter de control haría que Word rechazara el archivo
    out = TMP / f"rico-{time_ns()}.docx"
    convert.write_docx(book, chapters, out, alts=alts, include_cover=True)
    with zipfile.ZipFile(out) as z:
        parts = {n: ET.fromstring(z.read(n)) for n in z.namelist() if n.endswith((".xml", ".rels"))}
        media = {n for n in z.namelist() if n.startswith("word/media/")}
    document, notes = parts["word/document.xml"], parts["word/footnotes.xml"]
    assert not any(table.find(".//" + W + "sectPr") is not None for table in document.iter(W + "tbl"))
    style = next(s for s in parts["word/styles.xml"] if s.find(f"{W}name") is not None
                 and s.find(f"{W}name").get(f"{W}val") == "Carta del rey")
    look = {el.tag.removeprefix(W) for el in style.iter()}
    assert {"b", "smallCaps", "color", "sz", "rFonts", "jc", "ind", "spacing"} <= look, look
    assert style.get(f"{W}styleId") in {el.get(f"{W}val") for el in document.iter(f"{W}pStyle")}
    calls = [el.get(f"{W}id") for el in document.iter(f"{W}footnoteReference")]
    assert len(calls) == 2 and set(calls) < {el.get(f"{W}id") for el in notes}, calls
    for name in ("document", "footnotes"):  # cada r:id lleva a algo
        targets = {rel.get("Id"): rel.get("Target") for rel in parts[f"word/_rels/{name}.xml.rels"]}
        used = {v for el in parts[f"word/{name}.xml"].iter() for k, v in el.attrib.items()
                if k.endswith(("relationships}id", "relationships}embed"))}
        assert used and used <= set(targets), (name, used)
        assert all(f"word/{t}" in media for t in targets.values() if t.startswith("media/"))
    tags = [el.tag.removeprefix(W) for el in document.iter()]
    assert tags.count("tbl") == 2 and "gridSpan" in tags and tags.count("vMerge") == 2 and "ruby" in tags
    assert any(el.get("descr") == 'Un "mapa" & su leyenda' for el in document.iter() if el.tag.endswith("docPr"))
    shapes = {round(int(el.get("cx")) / int(el.get("cy")), 2) for el in document.iter() if el.tag.endswith("}extent")}
    assert shapes == {0.67, 1.0, 2.0}, f"cada imagen con sus proporciones, no estirada: {shapes}"

    back = convert.analyze(out)
    assert (back.title, back.author, back.series, back.volume) == (book.title, book.author, "Serie: X", "3")
    assert back.cover and [convert._plain(back.blocks[k]) for k in back.candidates] == [t for _, t in chapters]
    lines = [(b.kind, b.align, b.html) for b in back.blocks]
    for k in (1, 3, 4, 7, 8, 9, 10, 11, 12, 13, 19):  # vuelven letra por letra
        assert ("p", book.blocks[k].align, book.blocks[k].html) in lines, (book.blocks[k], lines)
    linked = next(text for _, _, text in lines if "x = 1" in text)
    assert "<code>x = 1</code>" in linked and "lnc:cap:Cap%C3%ADtulo%202" in linked and 'class="icono"' in linked, linked
    assert next(b for b in back.blocks if "Cita larga" in b.html).opening == "<blockquote>"
    assert ("p", "table-head:anchos-50-25-25 cebra", "Clase | Nivel | Oro") in lines
    assert ("p", "table:unir-1-2 anchos-50-25-25 cebra", "Mago | 13") in lines, lines
    raw = next(b for b in back.blocks if b.opening.startswith("<table"))
    assert 'colspan="2"' in raw.html and 'rowspan="2"' in raw.html and "#112233" in raw.html
    kinds = [(b.kind, bool(b.image)) for b in back.blocks if b.kind in ("break", "image")]
    assert kinds == [("break", False), ("break", True), ("image", True), ("break", False)], kinds


def test_epub_notes_become_word_footnotes_and_its_cover_is_not_a_chapter():
    """Un EPUB de la app a Word: la llamada salía pegada, «alba1», con la nota suelta al final, y «Cubierta» era un capítulo con la
    portada repetida."""
    blocks = [Block("heading", 1, "Capítulo 1"), Block("p", 1, 'Al alba<span class="nota">Hora del <i>canto</i>.</span> salieron.'), Block("p", 1, "Nadie habló."),
              Block("p", 1, 'Otra vez<span class="nota">La segunda.</span>')]
    with tempfile.TemporaryDirectory(prefix="lnepub-") as folder:
        source, out = Path(folder) / "libro.epub", Path(folder) / "libro.docx"
        convert.write_epub(Book("Libro", "Autora", COVER, blocks, [0]), [(0, "Capítulo 1")], source)
        book = convert.analyze(source)
        rows = [(k, book.blocks[k].title or convert._plain(book.blocks[k])) for k in book.candidates]
        export.write_docx(book, rows, out, include_cover=True)
        with zipfile.ZipFile(out) as z:
            document, notes = z.read("word/document.xml").decode(), z.read("word/footnotes.xml").decode()
            pictures = [n for n in z.namelist() if n.startswith("word/media/")]
        plain = lambda xml: re.sub(r"<[^>]+>", "", xml.replace("</w:p>", "\n"))
        assert document.count("<w:footnoteReference ") == 2 and "Hora del canto." in plain(notes) and "La segunda." in plain(notes), notes
        text = plain(document)
        assert "Al alba salieron." in text and "segunda" not in text and "Cubierta" not in text and len(pictures) == 1, (text, pictures)


def test_markdown_and_text_keep_structure():
    """Markdown: cabecera YAML segura, tablas, citas, listas, notas e ilustraciones, y se reabre igual. Texto: notas al
    final de su capítulo."""
    book, chapters, alts = _rich_book()
    out = TMP / f"rico {time_ns()}.md"
    convert.write_text(book, chapters, out, markdown=True, alts=alts, export_images=True)
    text = out.read_text(encoding="utf-8")
    for piece in ('title: "Mi \\"Novela\\": parte #1"\n', "author: Ána Ñu\n", 'volume: "3"\n',
                  'description: "Línea 1\\nLínea 2 <b>&"\n', "# Capítulo 1: El *alba*\n",
                  "Va **negrita**, *cursiva*, <u>subraya</u>, ~~tacha~~, versal,", "se lee[^1] así",
                  "\n[^1]: Nota *una*, en [fuente](https://example.org/n).\n", "[salto](#capítulo-2)", "> Cita larga.\n",
                  "> Nivel: 10\n>\n> Fuerza: 5\n", "- manzana\n- pera\n\n1. primero\n2. segundo\n",
                  "| Clase | Nivel | Oro |\n| --- | --- | --- |\n| Mago | 13 |  |\n", '![Un "mapa" & su leyenda]('):
        assert piece in text, (piece, text)
    assert (out.parent / f"{out.stem}_imagenes" / "ilustracion-001.jpg").read_bytes() == PHOTO
    back = convert.analyze(out)
    assert (back.title, back.author, back.description) == (book.title, book.author, book.description)
    lines = [(b.align, b.html) for b in back.blocks]
    # nota y furigana, caracteres de formato, diálogo con guion, un párrafo entero en cursiva (se perdía) y listas
    for k in (3, 24, 25, 26, 10, 12):
        assert (book.blocks[k].align, book.blocks[k].html) in lines, (book.blocks[k].html, lines)
    assert ("table-head", "Clase | Nivel | Oro") in lines and any(b.kind == "image" for b in back.blocks)

    plain = TMP / f"rico-{time_ns()}.txt"
    convert.write_text(book, chapters, plain)
    text = plain.read_text(encoding="utf-8")
    assert "漢字(かんじ) se lee[1] así." in text and "Mago | 13" in text and "web (https://example.com/a?b=1&c=2)" in text
    assert text.index("[1] Nota una") < text.index("Capítulo 2\n\nFin") < text.index("[2] Segunda."), text


def test_html_page_is_self_contained():
    """La página web: bien formada, con índice y notas que llevan a su sitio, el CSS del libro y las imágenes dentro."""
    book, chapters, alts = _rich_book()
    out = TMP / f"rico-{time_ns()}.html"
    convert.write_html(book, chapters, out, alts=alts, include_cover=True)
    source = out.read_text(encoding="utf-8")
    page = ET.fromstring(source)
    ids = [el.get("id") for el in page.iter() if el.get("id")]
    links = [el.get("href") for el in page.iter("a") if el.get("href").startswith("#")]
    assert len(ids) == len(set(ids)) and {link[1:] for link in links} <= set(ids), (ids, links)
    index = [" ".join(a.itertext()) for a in page.find(".//nav").iter("a")]
    assert index == ["Capítulo 1: El alba", "Apartado", "Capítulo 2"], index
    images = [el for el in page.iter("img")]
    assert len(images) == 4 and all(el.get("src").startswith("data:image/") for el in images)
    assert any(el.get("alt") == 'Un "mapa" & su leyenda' for el in images)
    assert ".est-carta-del-rey" in page.find(".//style").text and "http" not in page.find(".//style").text
    classes = {el.get("class") for el in page.iter() if el.get("class")}
    assert {"est-carta-del-rey", "marco juego", "tabla cebra", "lista", "nref"} <= classes, classes
    assert page.find(".//ruby/rt").text == "かんじ" and page.find(".//td[@rowspan='2']").text == "Alta"
    convert.write_html(book, chapters, out, embed_images=False, theme_toggle=False)
    page = ET.fromstring(out.read_text(encoding="utf-8"))
    assert all((out.parent / el.get("src")).is_file() for el in page.iter("img")) and page.find(".//label") is None


# El contraste de cada enlace con el primer fondo que tiene detrás: el peor de la página y dónde está
LINK_CONTRAST_JS = """(function (dark) {
  document.getElementById("oscuro").checked = dark;
  function rgba(c) { return c.match(/[\\d.]+/g).map(Number); }
  function light(c) {
    c = rgba(c).slice(0, 3).map(v => (v /= 255) <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
  }
  return JSON.stringify([...document.querySelectorAll("main a")].map(a => {
    let box = a, back;
    while (rgba(back = getComputedStyle(box).backgroundColor)[3] === 0) box = box.parentElement;
    const [low, high] = [light(back), light(getComputedStyle(a).color)].sort((x, y) => x - y);
    return [(high + 0.05) / (low + 0.05), (dark ? "oscuro" : "claro") + " " + box.tagName + "." + box.className];
  }).sort((x, y) => x[0] - y[0]));
})"""


def test_html_heading_ids_are_unique_when_a_title_matches_a_suffix():
    titles = ["A", "A", "A-1", "A-1-1", "A"]
    book = Book("Libro", "", b"", [Block("heading", 1, title) for title in titles], list(range(len(titles))))
    out = TMP / "anclas.html"
    convert.write_html(book, list(enumerate(titles)), out)
    markup = out.read_text(encoding="utf-8")
    ids = re.findall(r'<h1 id="([^"]+)">', markup)
    assert ids[:2] == ["a", "a-1"] and len(set(ids)) == len(ids) == len(titles), ids
    assert all(f'href="#{anchor}"' in markup for anchor in ids)


def test_html_links_stay_readable_on_coloured_boxes():
    """En claro y en oscuro, ningún enlace ni llamada de nota se pierde sobre el fondo de su recuadro (salían azul
    claro sobre azul claro, 1,8:1). Solo un navegador sabe qué regla de color gana."""
    from lnc.qt import qtk
    text = 'Va <a href="https://example.com/">enlace</a> y nota<span class="nota">Con <a href="https://example.org/">web</a>.</span>'
    looks = ["", "frame:juego", "frame:carta", "frame:nota", "frame:redondeado", "frame:sin-borde fondo-e8f0ff"]
    book = Book("Enlaces", "Autor", b"", [Block("heading", 1, "Uno")] + [Block("p", 1, text, align=a) for a in looks], [0])
    out = TMP / f"enlaces-{time_ns()}.html"
    convert.write_html(book, [(0, "Uno")], out)
    with with_chromium() as webview:
        qtk.app()
        view, loaded = webview.EpubView(), []
        view.loadFinished.connect(loaded.append)
        view.setHtml(out.read_text(encoding="utf-8"))
        assert wait_for(lambda: loaded) and loaded[0]
        seen = [json.loads(js(view, f"{LINK_CONTRAST_JS}({dark})")) for dark in ("false", "true")]
        view.close()
    assert all(len(links) > 2 * len(looks) for links in seen), seen
    assert min(seen[0][0][0], seen[1][0][0]) >= 4.5, [links[:3] for links in seen]


def test_failed_export_keeps_the_previous_file():
    """Si la exportación falla a medias, el archivo de antes sigue intacto y no queda ningún temporal."""
    book, chapters, _ = _rich_book()
    folder = TMP / f"fallo-{time_ns()}"
    folder.mkdir()
    for name, write in (("a.docx", convert.write_docx), ("a.html", convert.write_html), ("a.txt", convert.write_text)):
        out = folder / name
        out.write_bytes(b"antes")
        with patch("os.replace", side_effect=PermissionError("abierto en otro programa")):
            try:
                write(book, chapters, out)
            except PermissionError:
                pass
            else:
                raise AssertionError(f"{name}: no avisó del fallo")
        assert out.read_bytes() == b"antes"
    assert sorted(p.name for p in folder.iterdir()) == ["a.docx", "a.html", "a.txt"], list(folder.iterdir())


def _picture_book(*pictures):
    blocks = [Block("heading", 1, "Uno"), *(Block("image", 1, image=data) for data in pictures), Block("p", 1, "Fin.")]
    return Book("El libro", "Ana", b"", blocks, [0])


def test_failed_reexport_keeps_the_pictures_of_the_previous_one():
    """Las ilustraciones se escribían sobre las de la publicación anterior antes de sustituir el documento: si algo
    fallaba (disco lleno, archivo abierto), el documento viejo se quedaba con las imágenes del nuevo."""
    red, blue, green, gray = (_picture(color) for color in ("red", "blue", "green", "gray"))

    def shown(path):
        """Los bytes de cada ilustración que cita el documento, en orden."""
        found = re.findall(r'(?:src="|\]\()([^")]*_imagenes/[^")\s]+)', path.read_text(encoding="utf-8"))
        return [(path.parent / unquote(name)).read_bytes() for name in found]

    def html(book, out):
        convert.write_html(book, [(0, "Uno")], out, embed_images=False)

    def markdown(book, out):
        convert.write_text(book, [(0, "Uno")], out, markdown=True, export_images=True)

    for write, other, ext in ((html, markdown, ".html"), (markdown, html, ".md")):
        folder = TMP / f"publicar {ext[1:]} ñ"
        folder.mkdir()
        out, twin = folder / f"Año 1 (á&b){ext}", folder / ("Año 1 (á&b).md" if ext == ".html" else "Año 1 (á&b).html")
        write(_picture_book(red, green, red), out)
        other(_picture_book(red, green), twin)
        mine = folder / f"{out.stem}_imagenes" / "ilustracion-003.jpg"
        mine.write_bytes(b"la puso el usuario")
        before, real = out.read_bytes(), files.os.replace
        assert shown(out) == [red, green, red] and shown(twin) == [red, green]

        for bad in ("ilustracion-001", "ilustracion-002", out.name):  # la primera, la última y el documento
            def fail(source, target):
                if Path(target).name.startswith(bad):
                    raise PermissionError(13, "ocupado", str(target))
                return real(source, target)

            with patch.object(files.os, "replace", fail):
                try:
                    write(_picture_book(blue, gray), out)
                    raise AssertionError("no falló")
                except PermissionError:
                    pass
            assert out.read_bytes() == before and shown(out) == [red, green, red] and shown(twin) == [red, green], bad
            assert len(list(mine.parent.iterdir())) == 3, bad  # ni temporales ni ilustraciones del intento

        taken = mine.with_name(f"ilustracion-001-{hashlib.sha256(blue).hexdigest()[:16]}.jpg")  # el nombre que le toca
        taken.write_bytes(b"tambien del usuario")
        write(_picture_book(blue, gray, green), out)
        assert shown(out) == [blue, gray, green] and shown(twin) == [red, green]
        kept = shown(out)[1]
        name = next(f.name for f in mine.parent.iterdir() if f.read_bytes() == kept)
        (folder / "notas.htm").write_text(f'<img src="{mine.parent.name.upper()}/{name.upper()}">',
                                          encoding="utf-8" if ext == ".md" else "utf-16")  # como lo guarda el Bloc de notas
        write(_picture_book(green), out)  # con menos: se van las que ya nadie cita, no la que cita otro documento
        assert shown(out) == [green] and shown(twin) == [red, green]
        assert sorted(f.read_bytes() for f in mine.parent.iterdir()) == sorted(
            [red, green, green, gray, b"la puso el usuario", b"tambien del usuario"])


def test_two_exports_to_the_same_file_do_not_mix():
    out = TMP / "a la vez.md"
    convert.write_text(_picture_book(PHOTO), [(0, "Uno")], out, markdown=True, export_images=True)
    before = out.read_bytes()
    for held in (files._only_writer(out), files.ImageFolder(out)):
        with held:
            try:
                convert.write_text(_picture_book(COVER), [(0, "Uno")], out, markdown=True, export_images=True)
                raise AssertionError("dos escritores a la vez")
            except convert.BookError as e:
                assert "exportando" in str(e)
    assert out.read_bytes() == before
    convert.write_text(_picture_book(COVER), [(0, "Uno")], out, markdown=True, export_images=True)
    assert out.read_bytes() != before
