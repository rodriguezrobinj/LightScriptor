import zipfile
import pymupdf

from lnc.motor import convert, design
from lnc.motor.convert.docx_styles import W_NS, R_NS, A_NS, REL_NS
from lnc.motor.design.import_reference import import_reference
from tests.helpers import jpeg

TMP = None


def _docx():
    path = TMP / "estilos.docx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", f'''<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}"><w:body>
        <w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>Segundo</w:t></w:r></w:p>
        <w:p><w:pPr><w:spacing w:line="360"/><w:ind w:firstLine="240"/></w:pPr>
        <w:r><w:rPr><w:sz w:val="24"/></w:rPr><w:t>Una novela</w:t></w:r></w:p>
        <w:sectPr><w:headerReference w:type="default" r:id="h"/><w:footerReference w:type="default" r:id="f"/>
        </w:sectPr></w:body></w:document>''')
        z.writestr("word/styles.xml", f'''<w:styles xmlns:w="{W_NS}"><w:style w:styleId="Heading2">
        <w:name w:val="Heading 2"/><w:rPr><w:u/><w:sz w:val="30"/></w:rPr></w:style></w:styles>''')
        z.writestr("word/_rels/document.xml.rels", f'''<Relationships xmlns="{REL_NS}">
        <Relationship Id="h" Target="header1.xml"/><Relationship Id="f" Target="footer1.xml"/></Relationships>''')
        z.writestr("word/header1.xml", f'''<w:hdr xmlns:w="{W_NS}" xmlns:r="{R_NS}" xmlns:a="{A_NS}">
        <w:p><w:r><a:blip r:embed="logo"/><w:t>Editorial</w:t></w:r></w:p></w:hdr>''')
        z.writestr("word/_rels/header1.xml.rels", f'''<Relationships xmlns="{REL_NS}">
        <Relationship Id="logo" Target="media/logo.jpg"/></Relationships>''')
        z.writestr("word/media/logo.jpg", jpeg(50, 20))
        z.writestr("word/footer1.xml", f'''<w:ftr xmlns:w="{W_NS}"><w:p>
        <w:r><w:t>Hoja </w:t><w:instrText> PAGE </w:instrText><w:t>7</w:t><w:fldChar w:fldCharType="end"/>
        <w:t> de </w:t></w:r><w:fldSimple w:instr="NUMPAGES"/></w:p></w:ftr>''')
    return path


def test_reference_word_pdf_and_theme():
    ref = import_reference(_docx())
    assert ref["p"]["leading"] == 1.5 and ref["p"]["indent"] == 12
    assert ref["h2"]["underline"] and ref["header"]["image"]
    assert ref["footer"]["text"] == "Hoja {page} de {pages}", ref
    template = {"reference": ref}
    theme = design.theme_from_options({"template": template})
    design.export_theme(theme, TMP / "modelo.lnstyle")
    assert design.import_theme(TMP / "modelo.lnstyle").theme.reference == ref
    assert design.theme_to_options(design.theme_from_dict(design.theme_to_dict(theme)))["template"] == template
    assert "text-decoration: underline" in design.compile_css(theme)
    blocks = [convert.Block("heading", 1, "Inicio")] + [convert.Block("p", 1, "Un pasillo. " * 25) for _ in range(15)]
    book = convert.Book("Libro", "", b"", blocks, [0])
    word = TMP / "salida.docx"
    convert.write_docx(book, [(0, "Inicio")], word, template=template)
    restored = import_reference(word)
    assert restored["footer"]["text"] == ref["footer"]["text"] and restored["header"]["image"]
    assert restored["p"]["leading"] == 1.5
    path = TMP / "paginado.pdf"
    convert.write_pdf(book, [(0, "Inicio")], path, template=template, contents=False)
    with pymupdf.open(path) as doc:
        assert len(doc) > 1
        for page in doc:
            text = page.get_text()
            assert "Editorial" in text and f"Hoja {page.number+1} de {len(doc)}" in text, text
            assert page.get_images()


def test_reference_pdf_layout():
    path = TMP / "estilos.pdf"
    with pymupdf.open() as doc:
        for n in (1, 2, 3):
            page = doc.new_page()
            page.insert_image((50, 10, 100, 30), stream=jpeg(50, 20))
            page.insert_text((220, 40), "Editorial", fontsize=9)
            page.insert_text((270, 815), f"Hoja {n} de 3", fontsize=9)
            page.insert_text((72, 144), "Capitulo", fontsize=24)
            page.draw_line((72, 146), (165, 146))
            page.insert_text((72, 178), "Segundo", fontsize=16)
            for i in range(8):
                page.insert_text((72, 210 + i * 18), "Texto normal de varios parrafos", fontsize=12)
        doc.save(path)
    for word in (None, _docx()):
        ref = import_reference(path, word)
        assert ref["p"]["leading"] == 1.5 and ref["h1"]["underline"], ref
        assert ref["h2"]["size"] == 16 and ref["header"]["image"]
        assert ref["footer"]["text"] == "Hoja {page} de {pages}"
    assert ref["p"]["indent"] == 12


def test_reference_rejects_unsafe_styles():
    assert not convert.clean_template({"reference": {"p": {"family": 'x";{}', "leading": 500},
                                                       "footer": {"image": "file:///bad"}}})


def test_reference_fallback():
    from unittest.mock import patch
    from lnc.motor.design import import_reference as reader
    path = TMP / "simple.pdf"
    with pymupdf.open() as doc:
        for n in range(1, 4):
            page = doc.new_page()
            page.insert_text((72, 140), f"Capitulo {n}", fontsize=20)
            for i in range(12):
                page.insert_text((72, 180 + i * 15), "Un pasillo largo con muchas ventanas y puertas.", fontsize=10)
        doc.save(path)
    with patch.object(reader, "_structure", wraps=reader._structure) as fallback:
        ref = import_reference(path)
        fallback.assert_called_once()
    assert ref["h1"]["size"] == 20 and ref["p"]["leading"] == 1.5, ref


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
    from unittest.mock import patch
    from tests.helpers import visible_window
    from lnc.ventana import template_designer
    root, window = visible_window()
    try:
        window.pdf = _docx()
        window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Uno"),
                                                         convert.Block("p", 1, "Primer párrafo.")], [0]))
        dlg = window.design_template()
        with patch.object(template_designer.filedialog, "askopenfilename", return_value=str(_docx())):
            dlg.read_reference(False)
        assert not dlg.page_sample.pixmap().isNull(), dlg.page_sample.text()
        dlg.edit_band("footer", "Página {page}")
        assert dlg.options()["template"]["reference"]["footer"]["text"] == "Página {page}"
        dlg.cancel()
        assert not window.template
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
    assert ref["h2"]["size"] == 18
    blocks = [convert.Block("heading", 1, "Capítulo 1"), convert.Block("p", 1, "Llovía."),
              convert.Block("heading", 2, "Capítulo 2"), convert.Block("p", 2, "Amaneció.")]
    book = convert.Book("Libro", "", b"", blocks, [0, 2])
    output = TMP / "cabeceras.pdf"
    convert.write_pdf(book, [(0, "Capítulo 1"), (2, "Capítulo 2")], output, contents=False, template={"reference": ref})
    with pymupdf.open(output) as doc:
        text = doc[1].get_text()
        assert "Capítulo 2 | 2" in text and "Serie" in text and "Editorial" in text, text
        assert doc[1].get_pixmap().pixel(200, 22)[2] > 150


def test_reference_spreads():
    from lnc.motor.design.import_reference import _page_fields
    hits = [(i, f"Libro {i//2*2:03} - {i//2*2+1:03}") for i in range(2, 10)]
    assert _page_fields([(i-1, t) for i, t in hits], 20) == "Libro {spread_left} - {spread_right}"
