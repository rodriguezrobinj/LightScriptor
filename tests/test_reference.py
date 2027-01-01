import base64
import io
import re
import shutil
import subprocess
import zipfile
from dataclasses import replace
from functools import lru_cache
from types import SimpleNamespace
from unittest.mock import patch

import pymupdf
from PIL import Image, ImageChops

from lnc.motor import convert, design
from lnc.motor.convert.docx_styles import W_NS, R_NS, REL_NS, STRICT_NS
from lnc.motor.convert import fonts
from lnc.motor.convert.fonts import FONT_DIR, font_data, line_metrics, model_font_dir
from lnc.motor.design import model_fonts, reference_fonts, reference_pdf, reference_scan, word_pages
from lnc.motor.design.import_reference import import_reference
from lnc.motor.design.reference import reference_css
from lnc.motor.design.reference_pdf import page_lines
from lnc.motor.typeset.glyphs import adapted
from lnc.motor.typeset.reference import unusable_fonts
from lnc.motor.typeset.tight import tighten

TMP = None
V = 'xmlns:v="urn:schemas-microsoft-com:vml" xmlns:w10="urn:schemas-microsoft-com:office:word"'


def _book(paragraphs=40):
    blocks = [convert.Block("heading", 1, "Capítulo 1: Inicio")]
    blocks += [convert.Block("p", 1, "Un pasillo largo con muchas ventanas y puertas. " * 6) for _ in range(paragraphs)]
    return convert.Book("Libro", "", b"", blocks, [0])


def _docx():
    """Dos secciones: la segunda, con el texto, no nombra su cabecera ni su pie y lleva los de la primera. La cabecera es
    una banda azul con un cuadro de texto, como las que deja un PDF pasado a Word."""
    path = TMP / "estilos.docx"
    page = ('<w:pgSz w:w="10000" w:h="14000"/><w:pgMar w:top="1400" w:right="1000" w:bottom="1200" w:left="{}" '
            'w:header="500" w:footer="600" w:gutter="0"/>')
    para = lambda text, props="": f"<w:p><w:pPr>{props}</w:pPr><w:r><w:t>{text}</w:t></w:r></w:p>"
    text = "La lámpara del faro giró despacio mientras el viento empujaba la lluvia. " * 4
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", f'''<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}"><w:body>
        <w:p><w:pPr><w:sectPr><w:headerReference w:type="default" r:id="h"/><w:footerReference w:type="default" r:id="f"/>
        {page.format(3000)}</w:sectPr></w:pPr><w:r><w:t>Portadilla</w:t></w:r></w:p>
        {para("Capítulo 1: La luz", '<w:pStyle w:val="Heading1"/>')}{para("")}{para(text) * 6}
        {para("Al otro lado", '<w:pStyle w:val="Heading2"/>')}{para(text) * 6}
        <w:tbl><w:tr><w:tc>{para("Celda con otra sangría. " * 60, '<w:ind w:left="2000"/>')}</w:tc></w:tr></w:tbl>
        <w:sectPr>{page.format(1200)}</w:sectPr></w:body></w:document>''')
        z.writestr("word/styles.xml", f'''<w:styles xmlns:w="{W_NS}"><w:style w:type="paragraph" w:default="1" w:styleId="Normal">
        <w:name w:val="Normal"/><w:pPr><w:spacing w:after="160" w:line="360" w:lineRule="auto"/><w:ind w:firstLine="240"/></w:pPr>
        <w:rPr><w:rFonts w:ascii="Literata"/><w:sz w:val="24"/></w:rPr></w:style>
        <w:style w:styleId="Heading1"><w:name w:val="heading 1"/><w:rPr><w:sz w:val="40"/><w:color w:val="FFFFFF"/></w:rPr></w:style>
        <w:style w:styleId="Heading2"><w:name w:val="heading 2"/><w:rPr><w:u w:val="single"/><w:sz w:val="30"/></w:rPr></w:style>
        </w:styles>''')
        z.writestr("word/_rels/document.xml.rels", f'''<Relationships xmlns="{REL_NS}">
        <Relationship Id="h" Target="header1.xml"/><Relationship Id="f" Target="footer1.xml"/></Relationships>''')
        z.writestr("word/header1.xml", f'''<w:hdr xmlns:w="{W_NS}" xmlns:r="{R_NS}" {V}><w:p><w:r><w:pict>
        <v:rect style="position:absolute;margin-left:0;margin-top:20pt;width:500pt;height:30pt;mso-position-horizontal-relative:page;mso-position-vertical-relative:page" fillcolor="#0040c0" stroked="f"/></w:pict></w:r>
        <w:r><w:pict><v:shape style="position:absolute;margin-left:40pt;margin-top:25pt;width:200pt;height:20pt;mso-position-horizontal-relative:page;mso-position-vertical-relative:page" filled="f" stroked="f"><v:textbox inset="0,0,0,0"><w:txbxContent>
        <w:p><w:pPr><w:spacing w:after="0" w:line="240" w:lineRule="auto"/><w:ind w:firstLine="0"/></w:pPr><w:r><w:rPr><w:color w:val="FFFFFF"/><w:sz w:val="20"/></w:rPr><w:t>Editorial</w:t></w:r></w:p>
        </w:txbxContent></v:textbox></v:shape></w:pict></w:r></w:p></w:hdr>''')
        z.writestr("word/footer1.xml", f'''<w:ftr xmlns:w="{W_NS}"><w:p><w:pPr><w:jc w:val="right"/></w:pPr>
        <w:r><w:t xml:space="preserve">Hoja </w:t></w:r><w:r><w:fldChar w:fldCharType="begin"/></w:r>
        <w:r><w:instrText> PAGE </w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>7</w:t></w:r>
        <w:r><w:fldChar w:fldCharType="end"/></w:r><w:r><w:t xml:space="preserve"> de </w:t></w:r>
        <w:fldSimple w:instr="NUMPAGES"/></w:p></w:ftr>''')
    return path


def test_reference_word_page_bands_and_theme():
    ref = import_reference(_docx())
    body = ref["p"]
    assert (body["paper_width"], body["paper_height"]) == (500, 700) and body["left"] == .12 and body["right"] == .1, body
    # «1,5 líneas» de Word es vez y media el alto de la letra, no su tamaño
    assert abs(body["leading"] - 1.5 * line_metrics("Literata")[2]) < .01 and body["indent"] == 12 and body["space_after"] == 8
    assert ref["h1"]["space_after"] > 20  # el renglón en blanco que hay detrás del título
    assert ref["h2"]["underline"] and ref["footer"]["text"] == "Hoja {page} de {pages}" and ref["footer"]["anchor"] == "right"
    assert ref["header"]["text"] == "Editorial" and abs(ref["header"]["x"] * 500 - 40) < 1 and ref["header"]["artwork"]
    template = {"reference": ref}
    theme = design.theme_from_options({"template": template})
    design.export_theme(theme, TMP / "modelo.lnstyle")
    assert design.import_theme(TMP / "modelo.lnstyle").theme.reference == ref
    title, subtitle = (reference_css(ref).split(f"\n{tag} {{")[1].split("}")[0] for tag in ("h1", "h2"))
    assert ref["h1"]["color"].lower() == "#ffffff" and " color:" not in title and "text-decoration: underline" in subtitle
    word = TMP / "salida.docx"
    convert.write_docx(_book(), [(0, "Capítulo 1: Inicio")], word, template=template)
    again = import_reference(word)
    assert again["footer"]["text"] == ref["footer"]["text"] and again["header"]["artwork"]
    for side, key in (("header", "x"), ("header", "baseline"), ("footer", "baseline"), ("p", "leading")):
        assert abs(again[side][key] - ref[side][key]) < .003, (side, key, again[side][key], ref[side][key])


def test_reference_pdf_comes_out_like_the_model():
    path = TMP / "estilos.pdf"
    with pymupdf.open() as doc:
        for n in range(1, 9):
            page = doc.new_page(width=440, height=640)
            page.draw_rect((0, 0, 440, 40), color=None, fill=(.1, .3, .6))
            page.insert_text((60, 26), "Editorial", fontsize=9, color=(1, 1, 1))
            page.insert_text((215, 615), str(n), fontsize=9)
            y = 90
            if n % 4 == 1:
                page.insert_text((150, 100), f"Capítulo {n // 4 + 1}", fontsize=26)
                page.insert_text((160, 132), ("La luz", "La marea")[n // 4], fontsize=16)
                y = 180
            while y < 560:  # párrafos de tres renglones: 17 puntos entre renglones y 26 entre párrafos
                for line, x in (("Un pasillo largo con muchas ventanas y tres puertas", 74), ("que daban al patio de la casa vieja donde "
                                "vivieron", 60), ("sus abuelos.", 60)):
                    page.insert_text((x, y), line, fontsize=12)
                    y += 17
                y += 9
        doc.save(path)
    ref = import_reference(path)
    body = ref["p"]
    assert (body["paper_width"], body["paper_height"]) == (440, 640), body
    assert abs(body["leading"] * 12 - 17) < .3 and abs(body["space_after"] - 9) < .5 and abs(body["indent"] - 14) < .5, body
    assert ref["h1"]["size"] == 26 and ref["name"]["size"] == 16, ref
    output = TMP / "resultado.pdf"
    convert.write_pdf(_book(), [(0, "Capítulo 1: Inicio")], output, convert.MODEL_SIZE, contents=False, template={"reference": ref})
    with pymupdf.open(output) as doc:
        lines = [(round(span["size"]), span["origin"], span["text"]) for block in doc[1].get_text("dict")["blocks"]
                 for line in block.get("lines", []) for span in line["spans"]]
        assert tuple(doc[1].rect.br) == (440, 640) and doc[1].get_pixmap().pixel(300, 20)[2] > 120
        text = [origin for size, origin, _ in lines if size == 12]
        steps = {round(b[1] - a[1]) for a, b in zip(text, text[1:]) if b[1] - a[1] > 1}
        assert steps == {17, 26} and abs(min(x for x, _ in text) - 60) < 1, (steps, text[:4])
        assert abs(text[0][1] - 90) < 2 and any(label == "2" and abs(at[1] - 615) < 1 for _, at, label in lines), lines[:4]
        title = {line["spans"][0]["text"].strip(): round(line["spans"][0]["size"]) for block in doc[0].get_text("dict")["blocks"]
                 for line in block.get("lines", [])}
        assert title["Capítulo 1"] == 26 and title["Inicio"] == 16, title


def _prose(page, y, size=12):
    """Llena la hoja desde y con párrafos de texto variado: sin repetir, para que ninguna línea parezca una cabecera."""
    words = ("la lámpara del faro giró despacio mientras el viento empujaba lluvia contra las ventanas de aquel viejo edificio y nadie "
             "quiso salir hasta bien entrada noche cuando por fin callaron").split()
    at = 11 * page.number
    while y < 560:
        text = " ".join(words[(at := at + 7) % len(words)] for _ in range(24)).capitalize() + "."
        x = 74
        while text and y < 560:
            cut = len(text)
            while pymupdf.get_text_length(text[:cut], "helv", size) > 380 - x:
                cut = text.rfind(" ", 0, cut)
            page.insert_text((x, y), text[:cut], fontsize=size)
            text, x, y = text[cut:].strip(), 60, y + 16


def test_reference_copies_decorated_titles_and_initials():
    """Un título espaciado sobre una franja de color, su nombre en letra torcida y la letra capital, del modelo al PDF nuevo."""
    path = TMP / "adornado.pdf"
    with pymupdf.open() as doc:
        for n in range(6):
            page = doc.new_page(width=440, height=640)
            if n % 3:
                _prose(page, 90)
                continue
            page.draw_rect((60, 80, 380, 112), color=None, fill=(.1, .2, .4))
            x = 150
            for char in f"CAPÍTULO {n // 3 + 1}":
                page.insert_text((x, 104), char, fontsize=20, color=(1, 1, 1), fontname="hebo")
                x += pymupdf.get_text_length(char, "hebo", 20) + 3
            at = pymupdf.Point(170, 140)
            page.insert_text(at, ("La luz del faro", "La marea alta")[n // 3], fontsize=15,
                             morph=(at, pymupdf.Matrix(1, 0, .25, 1, 0, 0)))
            page.insert_text((60, 205), "L", fontsize=50)
            for k, line in enumerate(("a lámpara del faro giró despacio mientras", "el viento empujaba la lluvia contra las",
                                      "ventanas del viejo edificio de piedra.")):
                page.insert_text((92, 173 + 16 * k), line, fontsize=12)
            _prose(page, 221)
        doc.save(path)
    ref = import_reference(path)
    number, name, cap = ref["h1"], ref["name"], ref["cap"]
    assert .12 < number["tracking"] < .16 and number["background"] == "#1a3366" and number["color"] == "#ffffff", number
    assert abs(name["slant"] - .25) < .01 and name["size"] == 15 and cap["lines"] == 3 and cap["size"] == 50, (name, cap)
    assert not ref.keys() & {"header", "footer"}, ref.keys()  # la franja es del título, no de la hoja
    output = TMP / "adornado-nuevo.pdf"
    book = _book()
    book.blocks[0].html = "Capítulo 1: La luz"
    convert.write_pdf(book, [(0, "Capítulo 1: La luz")], output, convert.MODEL_SIZE, contents=False, template={"reference": ref})
    with pymupdf.open(output) as doc:
        chars = [(c["c"], round(span["size"]), c["origin"]) for block in doc[0].get_text("rawdict")["blocks"] for line in block.get("lines", [])
                 for span in line["spans"] for c in span["chars"]]
        assert doc[0].get_pixmap().pixel(70, 96)[2] > 80 and doc[1].get_pixmap().pixel(70, 96)[2] > 200  # la franja, solo en el título
        spread = [at[0] for char, size, at in chars if size == 20 and char.isalnum()]
        assert abs(spread[1] - spread[0] - pymupdf.get_text_length("C", "hebo", 20) - 3) < .6, spread
        initial = next(at for char, size, at in chars if size == 50)
        beside = {round(at[1]): at[0] for char, size, at in reversed(chars) if size == 12}
        assert sum(x > initial[0] + 20 for y, x in beside.items() if y < initial[1] + 2) == 3, (initial, beside)


def test_reference_reads_a_page_that_opens_with_a_huge_letter():
    """Una letra de más de 110 pt (un título enorme, o una mancha que el OCR lee como letra) paraba la lectura del modelo."""
    with pymupdf.open() as doc:
        page = doc.new_page(width=440, height=640)
        page.insert_text((60, 200), "Re", fontsize=150)
        page.insert_text((60, 300), "El viento empujaba la lluvia.", fontsize=12)
        assert [line.text for line in reference_pdf.page_lines(page)] == ["Re", "El viento empujaba la lluvia."]


def test_reference_reads_a_scan():
    """Un escaneo torcido y con papel amarillento: las hojas son fotos y el OCR dice dónde está cada palabra, y cuál va en negrita."""
    clean, path = TMP / "limpio.pdf", TMP / "escaneo.pdf"
    with pymupdf.open() as doc, pymupdf.open() as scan:
        for n in range(2):
            page = doc.new_page(width=440, height=300)
            for k in range(9):
                page.insert_text((60, 90 + 18 * k), ("El viento empujaba la lluvia contra las ventanas del edificio.",
                                 "Nadie quiso salir hasta bien entrada la noche cuando callaron.")[(n + k) % 2], fontsize=12, fontname="tiro")
            page.insert_text((60, 252), "La puerta del faro", fontsize=12, fontname="tibo")  # un título del tamaño del texto
            page.insert_text((200, 252), "y nadie", fontsize=12, fontname="tiro")
            page.insert_text((250, 252), "contestaba.", fontsize=12, fontname="tibo")
            pix = page.get_pixmap(dpi=200)
            image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).rotate(.6, Image.Resampling.BICUBIC, fillcolor="white")
            data = io.BytesIO()
            ImageChops.multiply(image, Image.new("RGB", image.size, (250, 244, 228))).save(data, "JPEG")
            scan.new_page(width=440, height=300).insert_image((0, 0, 440, 300), stream=data.getvalue())
        doc.save(clean)
        scan.save(path)
    known = [face for face in reference_fonts._candidates() if face[0] in ("times new roman", "arial", "mongolian baiti", "georgia")]
    bold, as_text = [], reference_pdf.as_text

    def read(doc, target, progress):
        done = as_text(doc, target, progress)
        with pymupdf.open(target) as out:
            bold.extend(s["text"].split() for page in out for b in page.get_text("dict")["blocks"] for line in b.get("lines", ())
                        for s in line["spans"] if "Bold" in s["font"])
        return done
    with patch.object(reference_fonts, "_candidates", lru_cache(lambda: known)), patch.object(reference_pdf, "as_text", read):  # con todas, cuatro segundos más
        ref, real = import_reference(path), import_reference(clean)
    assert sorted(sum(bold, [])) == sorted(["La", "puerta", "del", "faro", "contestaba."] * 2), bold
    body, wanted = ref["p"], real["p"]
    assert abs(body["size"] - 12) <= .5 and abs(body["leading"] * body["size"] - 18) < .4, body
    assert abs(body["left"] - wanted["left"]) * 440 < 4 and abs(body["top"] - wanted["top"]) * 300 < 5, (body, wanted)
    assert body["family"] == "Times New Roman" and body["color"] == "#000000", body


def test_reference_word_decorations_and_export():
    """Lo que Word dibuja con sus marcas (borde, capital, separador, espaciado) se importa, y al exportar a Word sale en la hoja del
    modelo con el título en dos renglones. Ese Word, abierto otra vez, es el mismo libro."""
    path = TMP / "marcas.docx"
    para = lambda text, props="", look="": f'<w:p><w:pPr>{props}</w:pPr><w:r><w:rPr>{look}</w:rPr><w:t xml:space="preserve">{text}</w:t></w:r></w:p>'
    text = "La lámpara del faro giró despacio mientras el viento empujaba la lluvia. " * 4
    drop = '<w:keepNext/><w:framePr w:dropCap="drop" w:lines="3" w:wrap="around" w:vAnchor="text" w:hAnchor="text"/>'
    border = '<w:pBdr><w:bottom w:val="single" w:sz="12" w:space="4" w:color="C45911"/></w:pBdr><w:jc w:val="center"/>'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", f'''<w:document xmlns:w="{W_NS}"><w:body>
        {para("Capítulo 1", '<w:pStyle w:val="Heading1"/>')}{para("La luz del faro", border, '<w:color w:val="1F3864"/><w:sz w:val="32"/>')}
        {para("L", drop, '<w:sz w:val="110"/>')}{para(text[1:])}{para(text) * 4}{para("◆", '<w:jc w:val="center"/>')}{para(text) * 4}
        <w:sectPr><w:pgSz w:w="8400" w:h="11900"/><w:pgMar w:top="1300" w:right="900" w:bottom="1200" w:left="1100" w:header="500" w:footer="500" w:gutter="0"/></w:sectPr>
        </w:body></w:document>''')
        z.writestr("word/styles.xml", f'''<w:styles xmlns:w="{W_NS}"><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/>
        <w:pPr><w:spacing w:after="80" w:line="300" w:lineRule="auto"/></w:pPr><w:rPr><w:rFonts w:ascii="Literata"/><w:sz w:val="22"/></w:rPr></w:style>
        <w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:pPr><w:jc w:val="center"/></w:pPr>
        <w:rPr><w:caps/><w:spacing w:val="60"/><w:color w:val="5B3A8E"/><w:sz w:val="40"/></w:rPr></w:style></w:styles>''')
    ref = import_reference(path)
    assert ref["h1"]["caps"] and abs(ref["h1"]["tracking"] - .15) < .001 and ref["name"]["size"] == 16, ref
    assert ref["cap"]["lines"] == 3 and ref["break"]["text"] == "◆" and ref["ornament"]["height"] == 1.5, ref.keys()
    word = TMP / "marcas-nuevo.docx"
    book = _book(4)
    book.blocks.insert(3, convert.Block("break", 1, "* * *"))
    convert.write_docx(book, [(0, "Capítulo 1: Inicio")], word, template={"reference": ref})
    again, blocks = import_reference(word), convert.analyze(word).blocks
    for key in ("paper_width", "paper_height", "left", "right", "top", "bottom"):
        assert abs(again["p"][key] - ref["p"][key]) < .004, (key, again["p"][key], ref["p"][key])
    assert again["name"]["size"] == 16 and again["cap"]["size"] == 55 and again["break"]["text"] == "◆", again
    assert [b.kind for b in blocks] == [b.kind for b in book.blocks] and blocks[0].html == "Capítulo 1: Inicio", [b.html[:30] for b in blocks]
    assert blocks[1].html == book.blocks[1].html.strip(), blocks[1].html  # con su inicial


def test_reference_rejects_unsafe_styles():
    assert not convert.clean_template({"reference": {"p": {"family": 'x";{}', "leading": 500},
                                                       "footer": {"image": "file:///bad"}}})


def test_reference_mirrored_pages_and_separate_folio():
    path = TMP / "espejo.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=425, height=595)
        page.insert_text((50, 80), "Contenido", fontsize=24)
        page.insert_text((50, 130), "Inicio", fontsize=16)
        for n in range(2, 7):
            page = doc.new_page(width=425, height=595)
            left = 85 if n % 2 else 57
            page.insert_text((left, 46), "Nombre del libro", fontsize=10)
            page.insert_text((85, 563), "Editorial", fontsize=11)
            page.draw_line((85, 564), (145, 564))
            page.insert_text((380, 564), str(n), fontsize=10)
            page.draw_line((369, 552), (397, 552))
            if n == 2:
                page.insert_text((left, 85), "Capitulo 1: Inicio", fontsize=18)
            for i in range(12):
                page.insert_text((left, 115 + 14*i), "El camino estaba cubierto de hojas al amanecer.", fontsize=12)
        doc.save(path)
    ref = import_reference(path)
    assert ref["h1"]["size"] == 18 and ref["p"]["indent"] == 0
    assert ref["p"]["align"] == "justify" and ref["p"]["left"] > ref["p"]["even_left"]
    assert ref["footer"]["text"] == "Editorial" and ref["footer"]["underline"]
    assert ref["folio"]["text"] == "{page}" and ref["folio"]["rule"] > 0
    blocks = [convert.Block("heading", 1, "Capitulo 1: Inicio"), convert.Block("p", 1, "Una tarde de lluvia.")]
    book = convert.Book("Libro", "", b"", blocks, [0])
    output = TMP / "modelo.pdf"
    convert.write_pdf(book, [(0, blocks[0].html)], output, contents=False, template={"reference": ref})
    with pymupdf.open(output) as doc:
        assert "Capitulo 1: Inicio" in doc[0].get_text()
        assert any(w[4] == "1" and w[0] > 340 and w[1] > 520 for w in doc[0].get_text("words"))


def test_reference_dialog():
    """Importar compara el modelo con el libro abierto, y al aplicar «PDF ▾» ofrece primero la hoja del modelo."""
    from lnc.ventana import reference_panel
    from lnc.qt import qtk
    from tests.helpers import visible_window, wait_for
    path = TMP / "modelo.pdf"
    with pymupdf.open() as doc:
        for n in range(1, 5):
            page = doc.new_page(width=440, height=640)
            page.insert_text((60, 30), "Editorial", fontsize=9)
            for i in range(24):
                page.insert_text((60, 90 + 18 * i), "Un pasillo largo con muchas ventanas y puertas.", fontsize=12)
        doc.save(path)
    root, window = visible_window()
    try:
        window.pdf = path
        window.show_book(_book())
        steps = []
        window.run = lambda work, args, done, **_: qtk.after(  # sin otro proceso
            0, lambda: done(work(*args, progress=lambda done, total: steps.append(done / total)))) or True
        dlg = window.design_template()
        panel = dlg.reference
        dlg.tabs.setCurrentWidget(panel.tab)
        with patch.object(reference_panel.filedialog, "askopenfilename", return_value=str(path)):
            panel.read(False)
        wait_for(lambda: not panel.busy)
        assert not panel.model_page.pixmap().isNull() and not panel.result_page.pixmap().isNull(), panel.note.text()
        # la barra dice cuánto falta: avanza mientras se lee el modelo, sin retroceder, y acaba llena
        assert steps == sorted(steps) and steps[-1] == 1 and sum(0 < step < .85 for step in steps) > 4, steps
        before = panel.result["odd"]
        panel.edit_band("header", "Página {page}")
        panel.refresh()
        wait_for(lambda: not panel.busy)
        assert panel.result["odd"] != before
        asked = []
        panel.show_missing(["Letra Rara (sale Arial)"])
        with patch.object(reference_panel.jobs, "download", asked.append):  # la busca y vuelve a leer el modelo
            panel.get_fonts.click()
            wait_for(lambda: not panel.busy)
        assert asked == [["Letra Rara"]] and panel.ref["header"]["text"] == "Editorial", (asked, panel.ref)
        panel.edit_band("header", "Página {page}")
        dlg.accept()
        sizes = lambda: (window.fill_pdf_menu(), [action.text() for action in window.pdf_menu.actions()])[1]
        assert window.template["reference"]["header"]["text"] == "Página {page}"
        assert "Como el modelo" in sizes()[0], sizes()
        dlg = window.design_template()
        dlg.reference.clear()
        dlg.accept()
        assert "A5" in sizes()[0] and not any("Como el modelo" in text for text in sizes()), sizes()
    finally:
        window.close()


def test_reference_variable_paper_and_multiple_running_elements():
    path = TMP / "formatos.pdf"
    with pymupdf.open() as doc:
        for n in range(1, 9):
            h = 420 if n in (1, 4) else 600
            page = doc.new_page(width=420, height=h)
            page.draw_rect((0, 15, 420, 42), fill=(0, .4, .8))
            for x, label in [(20, "Serie"), (300, "Editorial")]:
                page.insert_text((x, 33), label, fontsize=10, color=(1, 1, 1))
            page.insert_text((30, h - 24), "Crédito", fontsize=10)
            page.insert_text((300, h - 24), f"Capítulo 1 | {n}", fontsize=10)
            if n == 2:
                page.insert_text((45, 100), "Capítulo 1", fontsize=30)
                page.insert_text((45, 132), "El jardín", fontsize=18)
            for i in range(9):
                page.insert_text((45, 170 + 15*i), "Cruzaron las puertas de la ciudad.", fontsize=12)
        doc.save(path)
    ref = import_reference(path)
    assert ref["header"]["text"] == "Serie" and ref["header"]["artwork"]
    assert ref["header2"]["text"] == "Editorial"
    assert ref["footer"]["text"] == "Crédito"
    assert ref["footer2"]["text"] == "Capítulo {chapter_number} | {page}"
    assert ref["h1"]["size"] == 30 and ref["name"]["size"] == 18  # número y nombre, cada uno con su letra
    blocks = [convert.Block("heading", 1, "Prólogo: Llueve"), convert.Block("p", 1, "Llovía."),
              convert.Block("heading", 2, "Capítulo 1: Amanece"), convert.Block("p", 2, "Amaneció.")]
    book = convert.Book("Libro", "", b"", blocks, [0, 2])
    output = TMP / "cabeceras.pdf"
    convert.write_pdf(book, [(0, "Prólogo: Llueve"), (2, "Capítulo 1: Amanece")], output, contents=True,
                      template={"reference": ref})
    with pymupdf.open(output) as doc:
        index, first, text = (doc[n].get_text() for n in range(3))
        assert "Crédito" in index and "|" not in index, index  # el índice aún no es de ningún capítulo
        assert "Prólogo | 2" in first and "Capítulo 1 | 3" in text, (first, text)  # el número del título, no su orden
        assert "Serie" in text and "Editorial" in text, text
        assert doc[2].get_pixmap().pixel(200, 22)[2] > 150


def test_reference_uses_the_letters_of_its_model():
    """La letra que falta en el equipo se toma del modelo que la trae entera, se busca en Google Fonts si se pide y va dentro del Word
    exportado. La recortada o sin permiso de instalarse no se guarda."""
    from fontTools.ttLib import TTFont

    def letter(name, rights=0, chars=None):
        with TTFont(io.BytesIO(font_data(FONT_DIR / "liberation-400-normal.ttf", 0, chars))) as font:
            for row in font["name"].names:
                if row.nameID in (1, 4, 6, 16):
                    row.string = name if row.nameID != 6 else name.replace(" ", "")
            font["OS/2"].fsType = rights
            font.save(data := io.BytesIO())
        return data.getvalue()

    def model(name, data):
        path = TMP / f"{name}.pdf"
        with pymupdf.open() as doc:
            for _ in range(2):
                page = doc.new_page(width=440, height=640)
                page.insert_font("F9", fontbuffer=data)
                for i in range(24):
                    page.insert_text((60, 90 + 18 * i), "Un pasillo largo con muchas ventanas y puertas.", fontsize=12, fontname="F9")
            doc.save(path)
        return path

    assert reference_pdf.family_name("Letra Rara Bold") == "Letra Rara"  # con su espacio del final, Google no la encontraba
    kept = lambda: sorted(convert.find_system_font(name) != [] for name in ("Letra Suelta", "Letra Cerrada", "Letra Corta", "EB Prueba"))
    fonts._SYSTEM_INDEX = None
    alone = patch.object(fonts, "_system_font_paths", list)  # abrir todas las del equipo, tres segundos
    alone.start()
    try:
        model_fonts.keep_fonts(model("cerrada", letter("Letra Cerrada", 2)))
        model_fonts.keep_fonts(model("corta", letter("Letra Corta", 0, set("Un pasilorgcmuhvety."))))
        assert not any(kept()), kept()
        ref = import_reference(model("suelta", letter("Letra Suelta")))
        assert ref["p"]["family"] == "Letra Suelta" and "wanted" not in ref["p"] and not unusable_fonts(ref), ref
        out = TMP / "con letra.docx"
        convert.write_docx(_book(3), [(0, "Capítulo 1: Inicio")], out, template={"reference": ref})
        shutil.rmtree(model_font_dir())
        fonts._SYSTEM_INDEX = None
        assert not any(kept())
        assert import_reference(out)["p"]["family"] == "Letra Suelta" and sum(kept()) == 1
        asked = []

        def get(url):  # dentro del PDF va sin espacios
            asked.append(url)
            if "EB+Prueba" in url:
                return b"src: url(https://fonts.gstatic.com/s/a.ttf) url(https://otro.example/b.ttf)"
            return letter("EB Prueba")
        with patch.object(model_fonts, "_get", get):
            model_fonts.download(["EBPrueba"])
        model_fonts.keep_fonts(out)
        assert sum(kept()) == 2 and [url.split("/")[2] for url in asked] == ["fonts.googleapis.com", "fonts.gstatic.com"], asked
    finally:
        alone.stop()
        shutil.rmtree(model_font_dir(), ignore_errors=True)
        fonts._SYSTEM_INDEX = None
        model_fonts.keep_fonts("")  # olvida los nombres de las que ya no están


def test_reference_spreads():
    from lnc.motor.design.reference_pdf import page_fields
    hits = [(i, f"Libro {i//2*2:03} - {i//2*2+1:03}") for i in range(2, 10)]
    assert page_fields([(i-1, t) for i, t in hits], 20) == "Libro {spread_left} - {spread_right}"

def test_reference_model_without_kerning_keeps_small_caps():
    """Un modelo que no junta parejas (los de Word): tampoco une «ffi», pero sus versalitas siguen saliendo. Y una letra inclinada
    declara lo que de verdad ocupa: con las medidas de la recta, un visor puede cortarle la punta."""
    from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.t2CharStringPen import T2CharStringPen
    from fontTools.ttLib import TTFont
    with TTFont(convert.FONT_DIR / "literata-400-normal.ttf") as font:  # ninguna letra incluida trae versalitas
        o, f, i, c, e, *big = map(font.getBestCmap().get, map(ord, "oficeOFICE"))
        addOpenTypeFeaturesFromString(font, f"feature smcp {{ sub [{o} {f} {i} {c} {e}] by [{' '.join(big)}]; }} smcp;"
                                            f"feature liga {{ sub {f} {f} by {c}; }} liga;", tables=["GSUB"])
        font.save(out := io.BytesIO())
    data = out.getvalue()

    def drawn(font, css=""):
        archive, out = pymupdf.Archive(), io.BytesIO()
        archive.add(font, "letra.ttf")
        story = pymupdf.Story("<p>AVATo office</p>", archive=archive, user_css="@font-face { font-family: L; src: url(letra.ttf); }"
                              f"p {{ font-family: L; font-size: 30pt; {css} }}")
        writer = pymupdf.DocumentWriter(out)
        device = writer.begin_page(pymupdf.Rect(0, 0, 400, 100))
        story.place(pymupdf.Rect(0, 0, 400, 100))
        story.draw(device)
        writer.end_page()
        writer.close()
        with pymupdf.open("pdf", out.getvalue()) as doc:
            return [(char[1], char[2][0]) for span in doc[0].get_texttrace() for char in span["chars"]]
    plain, caps = drawn(adapted(data, kern=False)), drawn(adapted(data, kern=False), "font-variant: small-caps;")
    assert len(plain) == 12 and plain[1][1] > drawn(data)[1][1] + 1, plain  # cada letra suelta y la V sin arrimar a la A
    assert [g for g, _ in caps[:3]] == [g for g, _ in plain[:3]] and all(a[0] != b[0] for a, b in zip(caps[7:], plain[7:])), (plain, caps)
    with TTFont(io.BytesIO(adapted(data, slant=.3)), recalcBBoxes=False) as font:
        for char in "Hgñ":
            name = font.getBestCmap()[ord(char)]
            glyph = font["glyf"][name]
            xs = [x for x, _ in glyph.getCoordinates(font["glyf"])[0]]
            assert (glyph.xMin, glyph.xMax) == (min(xs), max(xs)) and font["hmtx"][name][1] == glyph.xMin, char
    # una de curvas CFF (.otf) también se inclina, sin cambiar lo que avanza
    build = FontBuilder(1000, isTTF=False)
    build.setupGlyphOrder([".notdef", "l"])
    build.setupCharacterMap({ord("l"): "l"})
    pen = T2CharStringPen(400, None)
    for step, spot in ((pen.moveTo, (100, 0)), (pen.lineTo, (200, 0)), (pen.lineTo, (200, 700)), (pen.lineTo, (100, 700))):
        step(spot)
    pen.closePath()
    build.setupCFF("Curvas", {}, {".notdef": T2CharStringPen(500, None).getCharString(), "l": pen.getCharString()}, {})
    build.setupHorizontalMetrics({".notdef": (500, 0), "l": (400, 100)})
    build.setupHorizontalHeader(ascent=800, descent=-200)
    build.setupNameTable({"familyName": "Curvas", "styleName": "Regular"})
    build.setupOS2()
    build.setupPost()
    build.save(out := io.BytesIO())
    leaning = pymupdf.Font(fontbuffer=adapted(out.getvalue(), slant=.3))
    box = leaning.glyph_bbox(ord("l"))
    assert abs(box.x0 - .1) < .01 and abs(box.x1 - .41) < .01 and abs(leaning.glyph_advance(ord("l")) - .4) < .001, box


def test_reference_first_paragraph_breaks_with_its_own_indent():
    """El párrafo que sigue a un título puede llevar otra sangría: sus líneas se cortan con la suya."""
    text = f"<p>{'La lámpara del faro giró despacio mientras el viento empujaba la lluvia contra las ventanas. ' * 4}</p>"
    fit = lambda body, indent, first=None: tighten(body, "Literata", 11, 300, indent, .25, 0, first)
    one, other = fit(text, 0), fit(text, 60)
    assert one != other
    assert fit(f'<h1>Uno</h1>{text}{text}<p class="brk">*</p>{text}', 60, 0) == f'<h1>Uno</h1>{one}{other}<p class="brk">*</p>{one}'


def test_reference_pdf_with_uneven_pages():
    """Renglones que MuPDF parte en dos, raya sobre el número solo en las hojas impares y un margen enorme: se importa todo."""
    path = TMP / "desigual.pdf"
    with pymupdf.open() as doc:
        for n in range(1, 9):
            page = doc.new_page(width=440, height=640)
            for i in range(14):
                page.insert_text((60, 270 + 18 * i), "Un pasillo largo con muchas", fontsize=12)
                page.insert_text((222, 270 + 18 * i), "ventanas y puertas.", fontsize=12)
            page.insert_text((217, 600), str(n), fontsize=10)
            if n % 2:
                page.draw_line((210, 588), (230, 588))
        line = page_lines(doc[0])[0]
        assert "".join(char for _, _, char, _ in line.chars) == line.text == "Un pasillo largo con muchas ventanas y puertas.", line
        doc.save(path)
    ref = import_reference(path)
    assert ref["folio"]["rule"] and "rule" not in ref["even_folio"], ref
    assert ref["p"]["top"] == .35 and {"left", "right", "bottom"} <= ref["p"].keys(), ref["p"]  # sin uno, la hoja sale en A4


def test_reference_word_opens_only_a_safe_copy():
    """La copia que abre Word no trae nada de fuera: ni campos que leen archivos o lanzan programas ni recursos enlazados."""
    def copy(body, rels="", name="word/document.xml", ns=W_NS):
        path, target = TMP / "sospechoso.docx", TMP / "copia.docx"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr(name, f'<w:document xmlns:w="{ns}" xmlns:x="{ns}" xmlns:sin="usar"><w:body>{body}</w:body></w:document>')
            z.writestr("word/_rels/document.xml.rels", f'<Relationships xmlns="{REL_NS}">{rels}</Relationships>')
        assert word_pages._own_copy(path, target)
        with zipfile.ZipFile(target) as z:
            return z.read(name).decode(), z.read("word/_rels/document.xml.rels").decode()
    code = lambda text: f'<w:p><w:r><w:instrText xml:space="preserve">{text}</w:instrText></w:r><w:r><w:t>visto</w:t></w:r></w:p>'
    for bad in (' INCLUDEPICTURE "http://malo/a.png" ', " DDEAUTO cmd ", "&#68;DEAUTO cmd", "&#xfeff;DDEAUTO cmd", "\u200bDDEAUTO cmd"):  # Word escribe el espacio de delante
        for field in (code(bad), f'<w:fldSimple w:instr="{bad.replace(chr(34), "&quot;")}"><w:r><w:t>visto</w:t></w:r></w:fldSimple>'):
            body = copy(field)[0]
            assert "visto" in body and "malo" not in body and "cmd" not in body, body
    assert " PAGE " in copy(code(" PAGE "))[0]
    # una orden partida se lee entera
    char = lambda kind: f'<w:r><w:fldChar w:fldCharType="{kind}"/></w:r>'
    run = lambda text, tag="instrText": f'<w:r><w:{tag} xml:space="preserve">{text}</w:{tag}></w:r>'
    field = lambda *inner: f'{char("begin")}{"".join(inner)}{char("separate")}{run("visto", "t")}{char("end")}'
    whole = lambda *inner: copy(f"<w:p>{field(*inner)}</w:p>")
    inner = f'{char("begin")}{run("PAGE")}{char("separate")}{run("7")}{char("end")}'  # así escribe Word lo que dio el campo de dentro
    for good in ([run("STYLEREF "), run("Heading 1")], [run("= "), inner, run(" - 1")]):
        assert "".join(good) in whole(*good)[0], good
    assert "cmd" not in whole(run("DDE"), run("AUTO "), run("cmd"))[0]
    # Word también lee como orden el texto corriente, y se salta lo borrado y las alternativas que no entiende
    gone, new = lambda *inner: f'<w:del w:id="1">{"".join(inner)}</w:del>', lambda *inner: f'<w:ins w:id="2">{"".join(inner)}</w:ins>'
    skipped = (gone(run("PAGE ", "delInstrText"), run("x", "delText")), f'<m:AlternateContent xmlns:m="urn:m"><m:Choice>{run("PAGE ")}</m:Choice></m:AlternateContent>')
    for bad in ([run("DDEAUTO cmd", "t")], [run("<w:b/>DDEAUTO cmd", "t")], [run('QUOTE "cmd '), inner, run('"')], *([first, run("DDEAUTO cmd")] for first in skipped)):
        body = whole(*bad)[0]  # se va el campo entero, con los de dentro, y queda lo que enseñaba
        assert "visto" in body and "cmd" not in body and "fldChar" not in body and 'xmlns:sin="usar"' in body, body
    # con cambios sin aceptar: un campo editado y uno borrado, como los escribe Word
    old = run("PAGE", "delInstrText")
    for good in (field(run(" "), new(run("NUMPAGES")), gone(old), run(" \\* MERGEFORMAT ")), gone(char("begin"), old, char("separate"), run("1", "delText"), char("end"))):
        assert good in copy(f"<w:p>{good}</w:p>")[0], good
    assert "cmd" not in whole(gone(old), new(run("DDEAUTO cmd")))[0] and "cmd" not in whole(gone(run("DDEAUTO cmd", "delInstrText")), run("PAGE"))[0]
    assert "cmd" not in copy(f'<w:p>{gone(char("begin"), old, run("DDEAUTO cmd", "t"), char("end"))}</w:p>')[0]
    assert "fldChar" not in copy(f'<w:p>{char("begin")}</w:p><w:p>{run("DDEAUTO cmd", "t")}{char("end")}</w:p>')[0]
    # con otro prefijo, en un Word «estricto», en una parte con otro nombre o incluyendo otro documento
    assert "cmd" not in copy(code(" DDEAUTO cmd ").replace("w:instrText", "x:instrText"))[0] and "altChunk" not in copy("<x:altChunk/>")[0]
    assert "cmd" not in copy(f'<w:p>{field(run("DDEAUTO cmd", "t"))}</w:p>', name="word/document.dat", ns=STRICT_NS)[0]
    rel = lambda kind, target: f"<Relationship Id='r' TargetMode='External' Type='http://o/{kind}' Target='{target}'/>"
    assert "malo" not in copy("", rel("image", "http://malo/hyperlink"))[1] and "bueno" in copy("", rel("hyperlink", "http://bueno"))[1]


def test_reference_word_from_other_programs():
    """Un Word de otro programa puede dejar vacías o sin escribir las medidas de sus dibujos: se importa lo demás."""
    path, target = _docx(), TMP / "ajeno.docx"
    ns = ('xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
          'xmlns:s="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" xmlns:g="http://schemas.microsoft.com/office/word/2010/wordprocessingGroup"')
    shape = lambda fill: f'<s:wsp><s:spPr><a:xfrm><a:off x="0" y="0"/></a:xfrm>{fill}</s:spPr></s:wsp>'
    group = '<g:wgp><g:grpSpPr><a:xfrm><a:chOff/><a:chExt cx="10" cy="10"/></a:xfrm></g:grpSpPr>{}</g:wgp>'
    drawing = lambda place, size, inner: (f'<w:r><w:drawing {ns}><wp:{place}><wp:positionH relativeFrom="page"><wp:posOffset/></wp:positionH>'
                                          f'<wp:positionV relativeFrom="page"><wp:posOffset>nada</wp:posOffset></wp:positionV>{size}'
                                          f'<a:graphic><a:graphicData>{inner}</a:graphicData></a:graphic></wp:{place}></w:drawing></w:r>')
    size = '<wp:extent cx="900000" cy="300000"/>'
    odd = (drawing("anchor", "", shape("")) + drawing("inline", "", shape("")) + drawing("anchor", size, group.format(shape("")))
           + drawing("anchor", size, shape("<a:gradFill><a:gsLst/></a:gradFill>"))
           + drawing("anchor", size, shape('<a:solidFill><a:srgbClr val="auto"/></a:solidFill>'))
           + "".join(f'<w:r><w:pict><v:group style="width:90pt;height:30pt" coordsize="{units}"><v:rect style="width:9;height:9"/></v:group>'
                     '<v:line from="0" to="9pt 9pt"/></w:pict></w:r>' for units in ("0,0", "1000 1000", "1000")))
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(target, "w") as copy:
        for info in source.infolist():
            copy.writestr(info, source.read(info).replace(b"</w:p></w:hdr>", odd.encode() + b"</w:p></w:hdr>"))
    ref = import_reference(target)
    assert ref["header"]["text"] == "Editorial" and ref["header"]["artwork"] and ref["footer"]["text"] == "Hoja {page} de {pages}", ref
    # y con una hoja o una letra de tamaño imposible
    for part, was, odd in (("document", b'w:w="10000"', b'w:w="-5"'), ("document", b'w:h="14000"', b'w:h="99999999999"'), ("styles", b'<w:sz w:val="24"/>', b'<w:sz w:val="0"/>')):
        with zipfile.ZipFile(path) as source, zipfile.ZipFile(target, "w") as copy:
            for info in source.infolist():
                data = source.read(info)
                assert part not in info.filename or info.filename.endswith(".rels") or was in data, info.filename
                copy.writestr(info, data.replace(was, odd) if part in info.filename else data)
        assert import_reference(target)["p"]["size"] > 0, odd


def test_reference_word_export_after_a_lone_title():
    """Un título solo en su página: lo que sigue empieza en la siguiente, sea lo que sea, y la letra capital es del párrafo que va
    justo detrás. Las hojas pares llevan su fondo, y el nombre blanco de una lámina no sale invisible."""
    data = io.BytesIO()
    Image.new("RGB", (60, 40), "navy").save(data, "PNG")
    sheets = [base64.b64encode(data.getvalue()).decode()]
    Image.new("RGB", (60, 40), "olive").save(data := io.BytesIO(), "PNG")
    sheets.append(base64.b64encode(data.getvalue()).decode())
    ref = {"p": {"size": 11}, "h1": {"size": 20, "alone": True}, "name": {"size": 16, "color": "#ffffff"}, "cap": {"size": 40, "lines": 3},
           "page": {"image": sheets[0]}, "even_page": {"image": sheets[1]}}
    text, picture = convert.Block("p", 1, "Un pasillo largo."), convert.Block("image", 1, image=data.getvalue())
    title, path = convert.Block("heading", 1, "Capítulo 1: Inicio"), TMP / "solo.docx"

    def body(*blocks, hidden=False):
        book = convert.Book("Libro", "", b"", [replace(title, opening=convert.HIDDEN_TITLE if hidden else ""), *blocks], [0])
        convert.write_docx(book, [(0, "Capítulo 1: Inicio")], path, template={"reference": ref})
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml").decode()
            pictures = {z.read(name) for name in z.namelist() if name.startswith("word/media/")}
        return [("pageBreakBefore" in p, "framePr" in p, "<w:drawing>" in p) for p in re.findall(r"<w:p>.*?</w:p>", xml, re.S)[1:]], xml, pictures
    assert body(text, text)[0] == [(True, True, False), (False, False, False), (False, False, False)]
    assert body(picture, text)[0] == [(False, False, True), (False, False, False)]  # la sección ya empieza página
    assert body(replace(text, align="frame"), text)[0] == [(True, False, False), (False, False, False)]
    assert body(picture, text, hidden=True)[0] == [(False, False, True), (False, False, False)]  # la lámina es el título
    # el adorno de encima del título empieza la página, y el título va en ella
    ref["ornament"] = {"image": sheets[0], "height": 10, "above": True}
    second = replace(title, html="Capítulo 2: Final")
    book = convert.Book("Libro", "", b"", [title, second, text], [0, 1])
    convert.write_docx(book, [(0, "Capítulo 1: Inicio"), (1, "Capítulo 2: Final")], path, template={"reference": ref})
    with zipfile.ZipFile(path) as z:
        found = re.findall(r"<w:p>.*?</w:p>", z.read("word/document.xml").decode(), re.S)
    assert [("<w:drawing>" in p, re.findall(r"<w:pageBreakBefore[^>]*>", p)) for p in found[:4]] == [
        (True, ["<w:pageBreakBefore/>"]), (False, ['<w:pageBreakBefore w:val="0"/>'])] * 2, found[:4]
    del ref["ornament"]
    _, xml, pictures = body(text)
    assert "FFFFFF" not in xml.upper() and {base64.b64decode(sheet) for sheet in sheets} <= pictures, len(pictures)


def test_reference_pdf_after_a_lone_title():
    """Un título solo en su página: el texto empieza en la siguiente, con la sangría que el modelo da al primer párrafo."""
    blocks = [convert.Block("heading", 1, "Capítulo 1: Inicio"), convert.Block("p", 1, "Primero."), convert.Block("p", 1, "Segundo.")]

    def starts(**p):
        ref = {"p": {"size": 11, "indent": 40, **p}, "h1": {"size": 20, "alone": True}}
        convert.write_pdf(convert.Book("Libro", "", b"", blocks, [0]), [(0, "Capítulo 1: Inicio")], TMP / "solo.pdf", contents=False,
                          template={"reference": ref})
        with pymupdf.open(TMP / "solo.pdf") as pdf:
            return {word[4]: (page.number, word[0]) for page in pdf for word in page.get_text("words")}
    words = starts(first_indent=5)
    assert words["Inicio"][0] < words["Primero."][0] == words["Segundo."][0], words
    assert abs(words["Segundo."][1] - words["Primero."][1] - 35) < 1, words


def test_reference_scan_with_text_only_far_away():
    """Un escaneo largo con texto de verdad solo al final (los créditos de la editorial): se lee como escaneo, no como un libro vacío."""
    data = io.BytesIO()
    Image.new("RGB", (20, 30), "white").save(data, "PNG")
    path = TMP / "largo.pdf"
    with pymupdf.open() as doc:
        for n in range(reference_pdf.SAMPLE + 1):
            doc.new_page(width=300, height=450).insert_image((0, 0, 300, 450), stream=data.getvalue())
        doc[-1].insert_textbox((20, 20, 280, 430), "Créditos de la editorial. " * 20)
        doc.save(path)
    with patch.object(reference_pdf, "as_text", return_value=False) as as_text, patch.object(reference_pdf, "_read"):
        reference_pdf.read_pdf(path)
    assert as_text.called


def test_reference_cancel_survives_a_stuck_taskkill():
    """Al cancelar, si Windows no responde al cerrar el Word oculto, la app sigue."""
    def stuck(order, **options):
        raise subprocess.TimeoutExpired(order, options["timeout"])  # sin límite, KeyError
    note = word_pages._note("prueba")
    note.write_text("1")
    with patch.object(word_pages.subprocess, "run", stuck):
        word_pages.close_word("prueba")
    assert not note.exists()


def test_reference_strict_word():
    """Un Word guardado como «Documento Open XML estricto» se importa y se convierte igual que el corriente."""
    path, target = _docx(), TMP / "estricto" / "estilos.docx"
    target.parent.mkdir()
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(target, "w") as copy:
        for info in source.infolist():
            text = source.read(info).decode("latin-1").replace(W_NS, STRICT_NS).replace(R_NS, "http://purl.oclc.org/ooxml/officeDocument/relationships")
            copy.writestr(info, re.sub(r' (w:(?:w|h|top|right|bottom|left|header|footer|before|after|firstLine))="(\d+)"',
                                       lambda m: f' {m[1]}="{int(m[2]) / 20:.2f}pt"', text).encode("latin-1"))
    assert import_reference(target) == import_reference(path)
    assert [b.html for b in convert.analyze(target).blocks] == [b.html for b in convert.analyze(path).blocks]


def test_reference_scan_whose_first_chapter_starts_late():
    """Un escaneo con muchas láminas y créditos delante: se sigue leyendo hasta tener hojas de su primer capítulo, sin pasar de 40."""
    def read(*titles):
        seen = []

        def rows(number, *_):
            seen.append(number)
            return [SimpleNamespace(text=f"Capítulo {n}") for n in range(titles.count(number))]
        with pymupdf.open() as doc, patch.multiple(
                reference_scan, _rows=rows, _draw=lambda *_: None, _straight=lambda im: im, _paper=lambda im: (255, 255, 255)):
            for _ in range(45):
                doc.new_page(width=60, height=90)
            assert not reference_scan.as_text(doc, TMP / "nada.pdf")
        return len(seen)
    assert (read(3), read(3, 3, 25), read()) == (20, 35, 40)  # en la 3, dos: es el índice
