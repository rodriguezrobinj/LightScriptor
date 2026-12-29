import io
import zipfile
from unittest.mock import patch

import pymupdf
from PIL import Image, ImageChops

from lnc.motor import convert, design
from lnc.motor.convert.docx_styles import W_NS, R_NS, REL_NS
from lnc.motor.convert.fonts import line_metrics
from lnc.motor.design import reference_fonts
from lnc.motor.design.import_reference import import_reference
from lnc.motor.design.reference import reference_css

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


def test_reference_reads_a_scan():
    """Un escaneo torcido y con papel amarillento: las hojas son fotos y el OCR dice dónde está cada palabra."""
    clean, path = TMP / "limpio.pdf", TMP / "escaneo.pdf"
    with pymupdf.open() as doc, pymupdf.open() as scan:
        for n in range(2):
            page = doc.new_page(width=440, height=300)
            for k in range(9):
                page.insert_text((60, 90 + 18 * k), ("El viento empujaba la lluvia contra las ventanas del edificio.",
                                 "Nadie quiso salir hasta bien entrada la noche cuando callaron.")[(n + k) % 2], fontsize=12, fontname="tiro")
            pix = page.get_pixmap(dpi=200)
            image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).rotate(.6, Image.Resampling.BICUBIC, fillcolor="white")
            data = io.BytesIO()
            ImageChops.multiply(image, Image.new("RGB", image.size, (250, 244, 228))).save(data, "JPEG")
            scan.new_page(width=440, height=300).insert_image((0, 0, 440, 300), stream=data.getvalue())
        doc.save(clean)
        scan.save(path)
    known = [face for face in reference_fonts._candidates() if face[0] in ("times new roman", "arial", "mongolian baiti", "georgia")]
    with patch.object(reference_fonts, "_candidates", lambda: known):  # con todas las del equipo, cuatro segundos más
        ref, real = import_reference(path), import_reference(clean)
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
        window.run = lambda work, args, done, **_: qtk.after(0, lambda: done(work(*args))) or True  # sin otro proceso
        dlg = window.design_template()
        panel = dlg.reference
        dlg.tabs.setCurrentWidget(panel.tab)
        with patch.object(reference_panel.filedialog, "askopenfilename", return_value=str(path)):
            panel.read(False)
        wait_for(lambda: not panel.busy)
        assert not panel.model_page.pixmap().isNull() and not panel.result_page.pixmap().isNull(), panel.note.text()
        before = panel.result["odd"]
        panel.edit_band("header", "Página {page}")
        panel.refresh()
        wait_for(lambda: not panel.busy)
        assert panel.result["odd"] != before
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


def test_reference_spreads():
    from lnc.motor.design.reference_pdf import page_fields
    hits = [(i, f"Libro {i//2*2:03} - {i//2*2+1:03}") for i in range(2, 10)]
    assert page_fields([(i-1, t) for i, t in hits], 20) == "Libro {spread_left} - {spread_right}"
