"""Pruebas de lectura de Word (.docx), tablas híbridas (nativas y HTML/CSS preservadas) y apertura en ventana."""

import io
import json
import zipfile
from pathlib import Path

import pymupdf
from PIL import Image
from PySide6.QtCore import QPointF
from PySide6.QtGui import QTextCursor

from lnc.editor import editor, websheet
from lnc.motor import convert
from lnc.ventana import app, pages
from lnc.ventana.rows import ON
from tests import helpers

TMP = None

_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Default Extension="jpg" ContentType="image/jpeg"/>
  <Default Extension="png" ContentType="image/png"/>
  <Override PartName="/word/document.xml"
            ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""

_W_DECL = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"'
)


def _sample_jpg(color=(120, 40, 180), size=(80, 120)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _make_docx(path, body_xml, *, styles_xml="", theme_xml="", footnotes_xml="", numbering_xml="",
               core_xml="", rels=(), media=()):
    """Crea un .docx sintético mínimo válido con los XML y recursos dados."""
    path = Path(path)
    doc_xml = f'<?xml version="1.0" encoding="UTF-8"?><w:document {_W_DECL}><w:body>{body_xml}</w:body></w:document>'
    rel_items = "".join(
        f'<Relationship Id="{rid}" Type="{rtype}" Target="{target}"'
        + (f' TargetMode="{mode}"' if mode else "") + "/>"
        for rid, rtype, target, mode in rels
    )
    rels_xml = ('<?xml version="1.0" encoding="UTF-8"?>'
                f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{rel_items}</Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CONTENT_TYPES)
        z.writestr("word/document.xml", doc_xml)
        z.writestr("word/_rels/document.xml.rels", rels_xml)
        if styles_xml:
            z.writestr("word/styles.xml", styles_xml)
        if theme_xml:
            z.writestr("word/theme/theme1.xml", theme_xml)
        if footnotes_xml:
            z.writestr("word/footnotes.xml", footnotes_xml)
        if numbering_xml:
            z.writestr("word/numbering.xml", numbering_xml)
        if core_xml:
            z.writestr("docProps/core.xml", core_xml)
        for name, data in media:
            z.writestr(name, data)
    return path


def test_docx_basic_structure_notes_changes_and_epub():
    """Un .docx con portada, capítulos, formato en línea, notas al pie, control de cambios y listas genera EPUB válido."""
    cover_bytes = _sample_jpg((30, 80, 160), (200, 300))
    illus_bytes = _sample_jpg((180, 90, 40), (160, 120))
    styles_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <w:styles {_W_DECL}>
      <w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:pPr><w:outlineLvl w:val="0"/></w:pPr></w:style>
      <w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:pPr><w:outlineLvl w:val="1"/></w:pPr></w:style>
    </w:styles>"""
    footnotes_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <w:footnotes {_W_DECL}>
      <w:footnote w:type="separator" w:id="-1"><w:p/></w:footnote>
      <w:footnote w:id="1"><w:p><w:r><w:t>Aclaración del traductor.</w:t></w:r></w:p></w:footnote>
    </w:footnotes>"""
    numbering_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <w:numbering {_W_DECL}>
      <w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/></w:lvl></w:abstractNum>
      <w:abstractNum w:abstractNumId="1"><w:lvl w:ilvl="0"><w:numFmt w:val="decimal"/></w:lvl></w:abstractNum>
      <w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>
      <w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>
    </w:numbering>"""
    core_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
                       xmlns:dc="http://purl.org/dc/elements/1.1/">
      <dc:title>Crónica de Prueba</dc:title>
      <dc:creator>Autor Ejemplo</dc:creator>
    </cp:coreProperties>"""
    body = """
      <w:p><w:r><w:drawing><a:blip r:embed="rIdCover"/></w:drawing></w:r></w:p>
      <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Capítulo 1: El comienzo</w:t></w:r></w:p>
      <w:p>
        <w:r><w:t xml:space="preserve">Texto en </w:t></w:r>
        <w:r><w:rPr><w:b/></w:rPr><w:t>negrita</w:t></w:r>
        <w:r><w:t xml:space="preserve"> y </w:t></w:r>
        <w:r><w:rPr><w:i/></w:rPr><w:t>cursiva</w:t></w:r>
        <w:del w:id="1"><w:r><w:delText>BORRADO</w:delText></w:r></w:del>
        <w:ins w:id="2"><w:r><w:t xml:space="preserve"> añadido</w:t></w:r></w:ins>
        <w:r><w:footnoteReference w:id="1"/></w:r>
        <w:r><w:t>.</w:t></w:r>
      </w:p>
      <w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr><w:r><w:t>Objeto mágico</w:t></w:r></w:p>
      <w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="2"/></w:numPr></w:pPr><w:r><w:t>Primer paso</w:t></w:r></w:p>
      <w:p><w:r><w:t xml:space="preserve">Volumen </w:t></w:r><w:fldSimple w:instr=" SEQ Tomo "><w:r><w:t>siete</w:t></w:r></w:fldSimple></w:p>
      <w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:t>* * *</w:t></w:r></w:p>
      <w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>Escena 2</w:t></w:r></w:p>
      <w:p><w:r><w:drawing><a:blip r:embed="rIdIllus"/></w:drawing></w:r></w:p>
      <w:p><w:r><w:t>Párrafo final tras la lámina.</w:t></w:r></w:p>
    """
    docx = _make_docx(
        TMP / "Crónica de Prueba - Volumen 01.docx",
        body,
        styles_xml=styles_xml,
        footnotes_xml=footnotes_xml,
        numbering_xml=numbering_xml,
        core_xml=core_xml,
        rels=[
            ("rIdCover", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image", "media/cover.jpg", ""),
            ("rIdIllus", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image", "media/illus.jpg", ""),
        ],
        media=[("word/media/cover.jpg", cover_bytes), ("word/media/illus.jpg", illus_bytes)],
    )

    book = convert.analyze(docx)
    assert book.title == "Crónica de Prueba"
    assert book.author == "Autor Ejemplo"
    assert book.series == "Crónica de Prueba" and book.volume == "1"
    assert book.cover, "La primera imagen debe tomarse como portada"
    assert len(book.candidates) == 1
    assert convert._plain(book.blocks[book.candidates[0]]) == "Capítulo 1: El comienzo"

    para_html = book.blocks[book.candidates[0] + 1].html
    assert "<b>negrita</b>" in para_html and "<i>cursiva</i>" in para_html
    assert "añadido" in para_html and "BORRADO" not in para_html
    assert '<span class="nota">Aclaración del traductor.</span>' in para_html
    lists = [(convert._plain(b), b.align) for b in book.blocks if b.align.startswith("list-")]
    assert lists == [("Objeto mágico", "list-disc"), ("Primer paso", "list-decimal")], lists
    assert "Volumen siete" in [convert._plain(b) for b in book.blocks], "falta el texto de un campo de Word"
    assert any(b.kind == "break" for b in book.blocks)
    assert any(b.kind == "heading" and b.tag == "h2" for b in book.blocks)
    assert sum(b.kind == "image" for b in book.blocks) == 1  # la portada no se duplica

    out = TMP / "cronica.epub"
    chapters = [(k, convert._plain(book.blocks[k])) for k in book.candidates]
    convert.write_epub(book, chapters, out)
    assert convert.check_epub(out) == []


def test_docx_links_resolve_only_used_word_bookmarks():
    import re

    path = _make_docx(TMP / "marcadores.docx", """
        <w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>Capítulo 1</w:t></w:r></w:p>
        <w:p><w:hyperlink w:anchor="dest"><w:r><w:t>Ir al destino</w:t></w:r></w:hyperlink>
             <w:hyperlink w:anchor="celda"><w:r><w:t>Ir a la celda</w:t></w:r></w:hyperlink></w:p>
        <w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>Capítulo 2</w:t></w:r></w:p>
        <w:p><w:bookmarkStart w:id="1" w:name="dest"/><w:r><w:t>Destino.</w:t></w:r>
             <w:bookmarkEnd w:id="1"/><w:bookmarkStart w:id="2" w:name="_GoBack"/><w:bookmarkEnd w:id="2"/></w:p>
        <w:tbl><w:tblPr/><w:tblGrid><w:gridCol w:w="2000"/></w:tblGrid><w:tr><w:tc><w:tcPr/>
            <w:p><w:bookmarkStart w:id="3" w:name="celda"/><w:r><w:t>Celda.</w:t></w:r><w:bookmarkEnd w:id="3"/></w:p>
        </w:tc></w:tr></w:tbl>
    """)
    book = convert.analyze(path)
    markup = "\n".join(b.html for b in book.blocks)
    for label, text in (("destino", "Destino."), ("la celda", "Celda.")):
        link = re.search(rf'<a href="#([^"]+)">Ir a(?:l)? {label}</a>', markup)
        assert link and f'id="{link[1]}"></span>{text}' in markup, markup
    assert "_GoBack" not in markup and markup.count(' id="') == 2
    out = TMP / "marcadores.epub"
    convert.write_epub(book, [(k, convert._plain(book.blocks[k])) for k in book.candidates], out)
    assert helpers.epub_file(out, "OEBPS/sec001.xhtml").count('href="sec002.xhtml#') == 2
    assert not convert.check_epub(out), convert.check_epub(out)
    broken = [i.text for i in convert.quality_report(book) if i.kind == "broken-link"]
    assert not broken, broken  # llevan a otro capítulo, y write_epub les pone su archivo


def test_docx_body_size_subtitles_need_spacing_and_are_not_chapters():
    """El aire separa los subtítulos en negrita de Maryoku 1 y los centrados de Easygoing 1."""
    prose = "<w:p><w:r><w:t>La historia continúa durante nuestro viaje a la aldea.</w:t></w:r></w:p>"
    spacing = '<w:spacing w:before="140" w:after="120"/>'
    bold = "<w:rPr><w:b/></w:rPr>"
    path = _make_docx(TMP / "subtitulos-del-tamano-del-cuerpo.docx", f"""
      <w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>Capítulo 1: Inicio</w:t></w:r></w:p>
      {prose}
      <w:p><w:pPr>{spacing}</w:pPr><w:r>{bold}<w:t>El lado de la bruja</w:t></w:r></w:p>
      {prose}
      <w:p><w:pPr>{spacing}<w:jc w:val="center"/></w:pPr><w:r><w:t>Desde la fortaleza</w:t></w:r></w:p>
      {prose}
      <w:p><w:r>{bold}<w:t>Solo un énfasis</w:t></w:r></w:p>
      {prose}
    """)
    book = convert.analyze(path)
    heads = [(convert._plain(b), b.tag) for b in book.blocks if b.kind == "heading"]
    assert heads == [("Capítulo 1: Inicio", "h1"), ("El lado de la bruja", "h2"), ("Desde la fortaleza", "h2")]
    assert [convert._plain(book.blocks[k]) for k in book.candidates] == ["Capítulo 1: Inicio"]
    path = _make_docx(TMP / "subtitulo-bajo-tercer-nivel.docx", f"""
      <w:p><w:pPr><w:outlineLvl w:val="2"/></w:pPr><w:r><w:t>Inicio</w:t></w:r></w:p>
      {prose}
      <w:p><w:pPr>{spacing}</w:pPr><w:r>{bold}<w:t>El lado de la bruja</w:t></w:r></w:p>
      {prose}
    """)
    book = convert.analyze(path)
    assert [convert._plain(book.blocks[k]) for k in book.candidates] == ["Inicio"]
    assert any(b.tag == "h2" and convert._plain(b) == "El lado de la bruja" for b in book.blocks)


def test_docx_errors_for_legacy_doc_and_corrupt_files():
    """Un .doc antiguo, un archivo vacío o uno dañado dan BookError claro en español."""
    old = TMP / "viejo.doc"
    old.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64)
    try:
        convert.analyze(old)
        assert False, "Debió fallar con .doc"
    except convert.BookError as e:
        assert ".docx" in str(e)

    empty = TMP / "vacio.docx"
    empty.write_bytes(b"")
    try:
        convert.analyze(empty)
        assert False, "Debió fallar con archivo vacío"
    except convert.BookError as e:
        assert "vacío" in str(e)

    bad = TMP / "roto.docx"
    bad.write_bytes(b"no soy un zip")
    try:
        convert.analyze(bad)
        assert False, "Debió fallar con zip roto"
    except convert.BookError as e:
        assert "válido" in str(e) or "dañado" in str(e)


def test_docx_hybrid_tables_simple_native_and_styled_html():
    """Una tabla simple de Word pasa a <tabla> nativa; una diseñada con colores/bordes/brillo/posición se preserva en HTML/CSS."""
    body = """
      <w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>Capítulo 1: Tablas</w:t></w:r></w:p>
      <w:tbl>
        <w:tblGrid><w:gridCol w:w="3000"/><w:gridCol w:w="7000"/></w:tblGrid>
        <w:tr>
          <w:trPr><w:tblHeader/></w:trPr>
          <w:tc><w:p><w:r><w:t>Atributo</w:t></w:r></w:p></w:tc>
          <w:tc><w:p><w:r><w:t>Valor</w:t></w:r></w:p></w:tc>
        </w:tr>
        <w:tr>
          <w:tc><w:p><w:r><w:t>Nivel</w:t></w:r></w:p></w:tc>
          <w:tc><w:p><w:pPr><w:jc w:val="right"/></w:pPr><w:r><w:t>12</w:t></w:r></w:p></w:tc>
        </w:tr>
      </w:tbl>
      <w:p><w:r><w:t>Entre tablas.</w:t></w:r></w:p>
      <w:tbl>
        <w:tblPr>
          <w:tblW w:w="4000" w:type="pct"/>
          <w:jc w:val="center"/>
          <w:tblBorders>
            <w:top w:val="double" w:sz="12" w:color="004FFF"/>
            <w:bottom w:val="double" w:sz="12" w:color="004FFF"/>
            <w:left w:val="double" w:sz="12" w:color="004FFF"/>
            <w:right w:val="double" w:sz="12" w:color="004FFF"/>
            <w:insideH w:val="dashed" w:sz="6" w:color="3366CC"/>
            <w:insideV w:val="none"/>
          </w:tblBorders>
        </w:tblPr>
        <w:tblGrid><w:gridCol w:w="4000"/><w:gridCol w:w="6000"/></w:tblGrid>
        <w:tr>
          <w:trPr><w:tblHeader/></w:trPr>
          <w:tc>
            <w:tcPr><w:gridSpan w:val="2"/><w:shd w:val="clear" w:fill="001248"/></w:tcPr>
            <w:p><w:pPr><w:jc w:val="center"/></w:pPr>
              <w:r><w:rPr><w:b/><w:color w:val="FFFFFF"/><w14:glow w14:rad="76200"><w14:srgbClr w14:val="00AFFF"/></w14:glow></w:rPr>
              <w:t>VENTANA DE ESTADO</w:t></w:r>
            </w:p>
          </w:tc>
        </w:tr>
        <w:tr>
          <w:tc>
            <w:tcPr><w:shd w:val="clear" w:fill="101820"/></w:tcPr>
            <w:p><w:r><w:rPr><w:color w:val="80D8FF"/></w:rPr><w:t>Nombre</w:t></w:r></w:p>
          </w:tc>
          <w:tc>
            <w:tcPr><w:shd w:val="clear" w:fill="1A2433"/></w:tcPr>
            <w:p><w:r><w:rPr><w:color w:val="FFFFFF"/></w:rPr><w:t>Kaito</w:t></w:r></w:p>
            <w:p><w:r><w:rPr><w:i/><w:color w:val="CCCCCC"/></w:rPr><w:t>Espadachín</w:t></w:r></w:p>
          </w:tc>
        </w:tr>
      </w:tbl>
    """
    docx = _make_docx(TMP / "Tablas.docx", body)
    book = convert.analyze(docx)

    native_rows = [b for b in book.blocks if b.align.startswith("table")]
    raw_tables = [b for b in book.blocks if convert.is_raw_table(b)]
    assert len(native_rows) == 2, f"La tabla simple debe ir como <tabla> nativa: {native_rows}"
    assert native_rows[0].align.startswith("table-head")
    assert "anchos-30-70" in native_rows[0].align
    assert len(raw_tables) == 1, "La tabla diseñada debe preservarse como <table ...>"

    raw = raw_tables[0]
    assert "width: 80%" in raw.opening
    assert "margin: 0.8em auto" in raw.opening
    assert "box-shadow:" in raw.opening
    assert "background-color: #001248" in raw.html
    assert "background-color: #101820" in raw.html
    assert "background-color: #1a2433" in raw.html
    assert "double #004fff" in raw.html
    assert "dashed #3366cc" in raw.html
    assert "text-shadow:" in raw.html
    assert 'colspan="2"' in raw.html
    assert "Espadachín" in raw.html

    # El EPUB generado pasa todas las comprobaciones y conserva los estilos de la tabla
    out = TMP / "tablas.epub"
    convert.write_epub(book, [(0, "Capítulo 1: Tablas")], out)
    assert convert.check_epub(out) == []
    with zipfile.ZipFile(out) as z:
        xhtml = "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith(".xhtml"))
    assert 'class="lnc-word"' in xhtml
    assert "background-color: #1a2433" in xhtml
    assert "double #004fff" in xhtml
    assert "box-shadow:" in xhtml


def test_raw_table_roundtrip_sheet_code_and_websheet():
    """Una tabla HTML/CSS preservada se ve en la hoja Qt, sobrevive a Código HTML/Hoja web y deja editar texto sin perder estilos."""
    line = (
        '<table class="lnc-word" style="border-collapse: collapse; width: 80%; margin: 0.8em auto; box-shadow: 0 0 10px 1px #004fff">'
        '<tbody><tr>'
        '<td style="padding: 4px 6px; background-color: #101820; border: 2px double #004fff">Nombre</td>'
        '<td style="padding: 4px 6px; background-color: #1a2433; border: 2px double #004fff">Kaito</td>'
        '</tr></tbody>'
    )
    # 1. Código HTML ida y vuelta
    code = editor.to_code(f"# Capítulo 1\n\n{line}")
    assert code.splitlines()[1].startswith('<table class="lnc-word"') and code.splitlines()[1].endswith("</table>")
    back = editor.from_code(code)
    assert back.split("\n\n")[1] == line

    # 2. Hoja Qt: carga visual como QTextTable, volcado intacto, y edición de celda preservando CSS
    sheet = helpers.visual_sheet([(0, "# Capítulo 1"), (1, line)])
    assert sheet.content().split("\n\n")[1] == line

    # Localizar la QTextTable creada y verificar sus colores y marca RAW_TABLE
    tbl = None
    b = sheet.document().firstBlock()
    while b.isValid():
        t = editor.table_of(b)
        if t is not None:
            tbl = t
            break
        b = b.next()
    assert tbl is not None and editor.is_raw_table(tbl)
    found = sheet.table_at(tbl.cellAt(0, 0).firstCursorPosition().block())
    assert found is not None and found[2] == [["Nombre", "Kaito"]]
    assert "ancho-80" in found[4] and "pos-centro" in found[4] and "brillo-004fff" in found[4]
    assert editor.table_cell_bgs(tbl) == [["#101820", "#1a2433"]]
    assert tbl.cellAt(0, 0).format().background().color().name() == "#101820"
    assert tbl.cellAt(0, 1).format().background().color().name() == "#1a2433"

    # Editar el texto de la segunda celda y comprobar que se conserva el CSS de tabla y celdas
    cell = tbl.cellAt(0, 1)
    cur = cell.firstCursorPosition()
    cur.setPosition(cell.lastPosition(), QTextCursor.MoveMode.KeepAnchor)
    cur.insertText("Ren")
    edited = sheet.content().split("\n\n")[1]
    assert "Ren</td>" in edited and "Kaito" not in edited
    assert "background-color: #1a2433" in edited
    assert "box-shadow: 0 0 10px 1px #004fff" in edited

    # 3. Hoja web: lines_of conserva <p> internos y estilos dentro de <table>
    dumped = json.dumps([
        {"tag": "h1", "attrs": {}, "html": "Capítulo 1", "token": ""},
        {"tag": "table", "attrs": {"class": "lnc-word", "style": "width: 80%; box-shadow: 0 0 8px #004fff"},
         "html": '<tbody><tr><td style="background-color: #101820"><p>Línea 1</p><p>Línea 2</p></td></tr></tbody>',
         "token": ""},
    ])
    web_back = websheet.lines_of(dumped)
    assert "<p>Línea 1</p><p>Línea 2</p>" in web_back
    assert "background-color: #101820" in web_back


def test_window_opens_docx_and_sources_include_docx():
    """La ventana abre un .docx con vista previa real en A4, sin botones fantasma en pestañas, y _sources incluye .docx."""
    body = """
      <w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>Capítulo 1</w:t></w:r></w:p>
      <w:p><w:r><w:t>Había una vez una novela ligera escrita en Word.</w:t></w:r></w:p>
    """
    folder = TMP / "carpeta_word"
    folder.mkdir(exist_ok=True)
    docx = _make_docx(folder / "Novela - Volumen 02.docx", body)
    assert docx in app._sources(folder)

    # La vista previa se escribe en el proceso de trabajo: la ventana solo la abre, sin volver a leer el Word
    *_, shown = app._analyze(str(docx))
    assert shown["docx"][0][:2] == b"PK", shown

    def reread(*_args, **_kwargs):
        raise AssertionError("la ventana vuelve a leer el Word")

    real, convert.docx_input.read_docx = convert.docx_input.read_docx, reread
    try:
        doc = convert.open_pdf(docx, preview=shown["docx"])
        assert doc is not None and doc.docx_pages and doc.docx_pages[0][0] == 0, getattr(doc, "docx_pages", None)
    finally:
        convert.docx_input.read_docx = real

    root, win = helpers.visible_window()
    try:
        assert not win.tabs.usesScrollButtons(), "QTabBar no debe sacar botones fantasma al cambiar PDF -> Word"
        win.open_path(str(docx))
        assert helpers.wait_for(lambda: win.book is not None and not win.done, 15.0)
        names = [win.tabs.tabText(n) for n in range(win.tabs.count())]
        assert names == ["Original", "EPUB", "Word", "Original y EPUB", "Todas"], names  # no dos «Word»
        assert win.pdf_doc is not None and win.pdf_doc.page_count >= 1
        assert getattr(win.pdf_doc, "docx_pages", None) is not None
        assert win.book.series == "Novela" and win.book.volume == "2"
        assert len(win.book.candidates) == 1
        # Comprobar que BASE_CSS envuelve palabras largas sin espacio en párrafos para no desbordar el EPUB
        assert "overflow-wrap: break-word" in convert.BASE_CSS.splitlines()[1]
    finally:
        root.destroy()


def test_word_with_page_breaks_goes_to_the_page_of_its_preview():
    """Un Word con más saltos de página que páginas tiene su vista previa (aquí, párrafos vacíos con salto): el editor
    daba «Algo falló: page 41 not in document» al abrir el último capítulo, el clic en una miniatura elegía otro
    capítulo y la 2.ª ilustración de una sección enseñaba la página de la 1.ª. Tampoco buscar, la portada elegida de
    una ilustración ni ◀ ▶ y el clic en la página del editor llegaban a una que no existe."""
    jump = '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'
    title = '<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>Capítulo {}</w:t></w:r></w:p>'
    text = "<w:p><w:r><w:t>La parte {} de una novela ligera escrita en Word.</w:t></w:r></w:p>"
    picture = '<w:p><w:r><w:drawing><a:blip r:embed="{}"/></w:drawing></w:r></w:p>'
    icon = ('<w:p><w:r><w:t>Un icono </w:t></w:r><w:r><w:drawing><wp:docPr xmlns:wp="wp" name="icono"/>'
            '<a:blip r:embed="rId3"/></w:drawing></w:r></w:p>')
    body = "".join([title.format(1), text.format(1), icon, picture.format("rId1"), text.format(2), picture.format("rId2"),
                    jump * 40, title.format(2), text.format(3), title.format(3), *map(text.format, range(4, 90))])
    image, png = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image", io.BytesIO()
    Image.new("RGB", (20, 20), (200, 30, 30)).save(png, format="PNG")
    path = _make_docx(TMP / "saltos.docx", body,
                      rels=[*((f"rId{n}", image, f"media/{n}.jpg", None) for n in (1, 2)),
                            ("rId3", image, "media/3.png", None)],
                      media=[*((f"word/media/{n}.jpg", _sample_jpg((90 * n, 80, 40), (600, 800))) for n in (1, 2)),
                             ("word/media/3.png", png.getvalue())])
    root, window = helpers.visible_window()
    try:
        window.open_path(str(path))
        assert helpers.wait_for(lambda: window.book is not None and not window.done, 15.0)
        blocks, doc = window.book.blocks, window.pdf_doc
        chapters = [k for k, b in enumerate(blocks) if b.kind == "heading"]
        assert blocks[chapters[-1]].page > doc.page_count, (blocks[chapters[-1]].page, doc.page_count)
        plates = [window.original_page(k) for k, b in enumerate(blocks) if b.kind == "image"]
        assert len(set(plates)) == 2 and all(any(i["height"] == 800 for i in doc[n].get_image_info())
                                             for n in plates), plates
        window.set_cover(("image", next(k for k, b in enumerate(blocks) if b.kind == "image")))
        assert window.cover_page() == plates[0], (window.cover_page(), plates)
        window.find_entry.setText("parte 89 de")
        window.search_book()
        window.pick_found(0)
        root.update()
        assert doc[window.pdf_page].search_for("parte 89 de"), (window.pdf_page, doc.page_count)
        for k in chapters:
            page = next(n for n in range(doc.page_count) if doc[n].search_for(convert._plain(blocks[k])))
            window.jump(page)
            assert window.tree.current() == str(k) and window.pdf_page == page, (k, page, window.tree.current())
        item = str(chapters[-1])
        ed = app.TextEditor(window, item, *window.section_bounds(int(item)))
        ed.side_tabs.setCurrentIndex(0)
        root.update()
        status, first = ed.status.text(), ed.page
        turned = [first]
        while ed.next_page.isEnabled() and len(turned) < 9:
            ed.next_page.click()
            turned.append(ed.page)
        words = doc[ed.page].search_for("parte 89 de")[0]
        ed.pick_source(QPointF(words.x0 * ed.page_zoom + 2, (words.y0 + words.y1) / 2 * ed.page_zoom))
        picked = ed.sheet.textCursor().block().text()
        ed.prev_page.click()
        back = ed.page
        ed.win.done(0)
        assert status.startswith(f"Página {first + 1} del original") and first < doc.page_count - 1, (status, first)
        assert turned == list(range(first, doc.page_count)) and back == turned[-2], (turned, back)
        assert picked.startswith("La parte 89 "), picked
    finally:
        window.close()


def test_word_preview_follows_repeated_text_and_edited_chapters():
    """Dos párrafos que empiezan igual: al elegir el segundo en la búsqueda, el original y el EPUB iban a la página del
    primero. Tras quitar párrafos de un capítulo, la fila del siguiente enseñaba el que se había recortado, y la portada
    de una lámina ya quitada del texto, una página que no existe. En el editor, ▶ seguía encendido sin avanzar en un
    último párrafo de varias páginas, y pulsar en el original el segundo de dos párrafos iguales llevaba al primero."""
    title = '<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>Capítulo {}</w:t></w:r></w:p>'
    para = "<w:p><w:r><w:t>{}</w:t></w:r></w:p>"
    twin = para.format("La campana sonó otra vez.")
    filler = "".join(para.format(f"Relleno {n}, una frase cualquiera de la novela.") for n in range(60))
    same = "Estas seis palabras siempre se repiten"
    picture = '<w:p><w:r><w:br w:type="page"/></w:r></w:p>' * 40 + '<w:p><w:r><w:drawing><a:blip r:embed="rId1"/></w:drawing></w:r></w:p>'
    body = "".join([title.format(1), para.format(f"{same} al abrir."), filler, para.format(f"{same} con el Zafiro."), filler,
                    twin, filler, twin, title.format(2), para.format("Dos."), title.format(3), para.format("Tres."), picture,
                    title.format(4), para.format("Las palabras de un párrafo que no acaba. " * 400)])
    path = _make_docx(TMP / "repetidos.docx", body,
                      rels=[("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image",
                             "media/1.jpg", None)],
                      media=[("word/media/1.jpg", _sample_jpg((90, 80, 40), (600, 800)))])
    root, window = helpers.visible_window()
    try:
        window.open_path(str(path))
        assert helpers.wait_for(lambda: window.book is not None and not window.done, 15.0)
        doc = window.pdf_doc
        window.find_entry.setText(same)
        window.search_book()
        window.pick_found(1)
        root.update()
        found = doc[window.pdf_page].search_for("Zafiro"), window.epub_load(window.epub_page).search_for("Zafiro")
        last = max(window.book.candidates)
        ed = app.TextEditor(window, str(last), *window.section_bounds(last))
        ed.side_tabs.setCurrentIndex(0)
        ed.go_block(last + 1)
        root.update()
        stuck = ed.next_page.isEnabled(), ed.page, doc.page_count
        ed.win.done(0)

        twins = [k for k, b in enumerate(window.book.blocks) if "La campana" in b.html]
        chimes = [window.original_page(k) for k in twins]
        start, end = window.section_bounds(twins[0])
        ed = app.TextEditor(window, str(start), start, end)
        ed.side_tabs.setCurrentIndex(0)
        ed.go_block(twins[1] - 1)
        while ed.page < chimes[1]:
            ed.next_page.click()
        root.update()
        words = doc[chimes[1]].search_for("La campana sonó")[0]
        ed.pick_source(QPointF(words.x0 * ed.page_zoom + 2, (words.y0 + words.y1) / 2 * ed.page_zoom))
        picked = editor.source_of(ed.sheet.textCursor().block())
        ed.win.done(0)

        text = convert.section_text(window.book, start, end).split("\n\n")
        text.insert(1, "La campana sonó otra vez.")  # otra copia delante: las dos de antes siguen en su página
        convert.edit_section(window.book, start, end, "\n\n".join(text), exact=True)
        copied = [window.original_page(k) for k, b in enumerate(window.book.blocks) if "La campana" in b.html][1:]
        text = convert.section_text(window.book, start, end + 1).split("\n\n")
        for _ in range(2):
            text.remove("La campana sonó otra vez.")
        convert.edit_section(window.book, start, end + 1, "\n\n".join(text), exact=True)
        left = window.original_page(next(k for k, b in enumerate(window.book.blocks) if "La campana" in b.html))

        plate = next(k for k, b in enumerate(window.book.blocks) if b.kind == "image")
        key, plate_page = convert.image_key(window.book.blocks[plate].image), window.original_page(plate)
        for heading in (3, 1):  # el 3 sin su lámina, el 1 casi vacío
            at = next(k for k, b in enumerate(window.book.blocks) if convert._plain(b) == f"Capítulo {heading}")
            end = next(k for k, b in enumerate(window.book.blocks) if convert._plain(b) == f"Capítulo {heading + 1}")
            convert.edit_section(window.book, at, end, f"# Capítulo {heading}\n\nSolo queda esto.", exact=True)
        window.fill_tree({str(k): (ON, convert._plain(b)) for k, b in enumerate(window.book.blocks) if b.kind == "heading"})
        window.move_row(window.tree.get_children()[-1], 0)  # el 4, delante de todos y editado allí
        convert.edit_section(window.book, 0, 2, "# Capítulo 4\n\nDe otra manera.", exact=True)
        window.jump(chimes[0])
        row = window.tree.set(window.tree.current(), "title")
        heads = {convert._plain(b): window.original_page(k) for k, b in enumerate(window.book.blocks) if b.kind == "heading"}
        window.set_cover(("image", key))
        cover = window.cover_page()
    finally:
        window.close()
    assert all(found), found
    assert stuck[2] - stuck[1] > 2 and not stuck[0], stuck
    with convert.open_pdf(path) as doc:
        real = {name: next(n for n in range(doc.page_count) if name in doc[n].get_text()) for name in heads}
    assert len(heads) == 4 and heads == real, (heads, real)
    assert chimes[0] < chimes[1] and left == chimes[1] and row == "Capítulo 1", (chimes, left, row)
    assert picked == twins[1] and copied == chimes, (picked, twins, copied, chimes)
    # «…a Lu. Nadia…» no es «luna», ni «tan Ana» tiene solo una «ana»: buscarlas llevaba a la página de antes
    for word, *texts in (("luna", "Saludó a Lu.", "Nadia vio la luna."), ("ana", "Lo vio tan", "Ana le respondió.")):
        with pymupdf.open() as doc:
            for text in texts:
                doc.new_page().insert_text((72, 72), text)
            assert pages.Section(doc.load_page, range(2), texts).page(1, word) == 1, word
    B = convert.Block  # dos copias al lado de un párrafo que se repite más allá, y ese con otro aspecto
    book = convert.Book("", "", None, [B("p", 1, "Eco."), B("p", 2, "Una frase distinta."), B("p", 3, "Eco.")], [])
    convert.edit_section(book, 0, 3, "Eco.\n\nEco.\n\nEco.\n\nUna frase distinta.\n\n<i>Eco.</i>", exact=True)
    assert [b.page for b in book.blocks] == [1, 1, 1, 2, 3], book.blocks
    book = convert.Book("", "", None, [B("p", 1, "Eco."), B("p", 2, "Otra."), B("p", 3, "Eco."),
                                          B("p", 4, "Final.")], [])
    convert.edit_section(book, 0, 4, "Eco.\n\nEco.\n\nEco.\n\nEco.\n\nFinal.", exact=True)  # entre dos: la más cercana
    assert [b.page for b in book.blocks] == [1, 1, 3, 3, 4], book.blocks
    assert cover == plate_page, (cover, plate_page)


def test_native_table_colors_glow_borders_layout_and_cell_bgs():
    """Las tablas nativas <tabla> admiten colores, brillo, estilo de borde, ancho/posición y color por celda en hoja, código, web y EPUB."""
    opts = ["juego", "borde-doble", "ancho-80", "pos-centro", "fondo-050a18", "borde-004fff",
            "texto-e8f4ff", "brillo-00afff", "fondos-001248-1a2433"]
    head_line = convert.align_prefix(convert.table_align(True, opts)) + "Atributo | Valor"
    body_opts = ["juego", "borde-doble", "ancho-80", "pos-centro", "fondo-050a18", "borde-004fff",
                 "texto-e8f4ff", "brillo-00afff", "fondos-_-102030"]
    body_line = convert.align_prefix(convert.table_align(False, body_opts)) + "Nivel | 99"

    # 1. Ida y vuelta en hoja Qt + métodos de edición visual
    sheet = helpers.visual_sheet([(0, "# Capítulo 1"), (1, head_line), (2, body_line)])
    dumped = sheet.content().split("\n\n")
    assert dumped[1] == head_line and dumped[2] == body_line

    tbl = editor.table_of(sheet.document().findBlockByNumber(1))
    if tbl is None:
        b = sheet.document().firstBlock()
        while b.isValid() and tbl is None:
            tbl = editor.table_of(b)
            b = b.next()
    assert tbl is not None and not editor.is_raw_table(tbl)
    assert editor.table_cell_bgs(tbl) == [["#001248", "#1a2433"], ["", "#102030"]]
    assert tbl.cellAt(0, 0).format().background().color().name() == "#001248"
    assert tbl.cellAt(1, 1).format().background().color().name() == "#102030"

    # Cambiar color de celda, estilo de borde, colores de tabla y ancho desde la hoja
    cur = tbl.cellAt(1, 0).firstCursorPosition()
    sheet.setTextCursor(cur)
    sheet.set_cell_bg("#223344")
    sheet.set_table_border_style("borde-discontinuo")
    sheet.set_table_layout(60, "pos-derecha")
    sheet.set_table_colors({"fondo": "#111111", "borde": "#ff5500", "texto": "#ffffff", "brillo": "none"})
    updated = sheet.content().split("\n\n")
    assert "borde-discontinuo" in updated[1]
    assert "ancho-60" in updated[1] and "pos-derecha" in updated[1]
    assert "sin-brillo" in updated[1] and "borde-ff5500" in updated[1]
    assert "fondos-223344-102030" in updated[2]

    # 2. Ida y vuelta en Código HTML y Hoja web
    code = editor.to_code(sheet.content())
    assert editor.from_code(code) == sheet.content()
    html_page = websheet.page([head_line, body_line], {})
    assert "background-color: #001248" in html_page
    assert "box-shadow: 0 0 10px 1px #00afff" in html_page
    assert "width: 80%" in html_page

    # 3. Generación de EPUB válido con todos los estilos aplicados
    book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1")], [0])
    convert.edit_section(book, 0, 1, f"# Capítulo 1\n\n{head_line}\n\n{body_line}", exact=True)
    out = TMP / "tabla_nativa_diseno.epub"
    convert.write_epub(book, [(0, "Capítulo 1")], out)
    assert convert.check_epub(out) == []
    with zipfile.ZipFile(out) as z:
        xhtml = "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith(".xhtml"))
    assert "width: 80%" in xhtml and "margin: 0.8em auto" in xhtml
    assert "box-shadow: 0 0 10px 1px #00afff" in xhtml
    assert "border-style: double" in xhtml and "border-color: #004fff" in xhtml
    assert "background-color: #001248" in xhtml and "background-color: #102030" in xhtml


def test_dark_mode_keeps_styled_tables_and_raw_tables_are_fully_editable():
    """En modo oscuro se conservan los diseños de tablas y las tablas importadas de Word se editan completas (filas, columnas, colores, bordes, posición y diálogo)."""
    from lnc.editor import webview

    # 1. Modo oscuro: EPUB (DARK) y Hoja web (SHEET_DARK) protegen tablas diseñadas de Word y tablas nativas con color
    assert ":not(table.lnc-word)" in webview.DARK and ":not(table.lnc-word *)" in webview.DARK
    assert ":not(table.tabla.juego)" in webview.DARK and ":not(table.tabla[style])" in webview.DARK
    assert ":not(table.lnc-word)" in webview.SHEET_DARK and ":not(p.tabla.juego)" in webview.SHEET_DARK
    assert "table.lnc-word { color: #1a1a1a; }" in webview.DARK

    # 2. Edición completa de una tabla de Word (RAW_TABLE) desde la hoja Qt
    line = (
        '<table class="lnc-word" style="border-collapse: collapse; width: 80%; margin: 0.8em auto; box-shadow: 0 0 10px 1px #004fff">'
        '<tbody><tr>'
        '<td style="padding: 4px 6px; background-color: #101820; border: 2px double #004fff">Nombre</td>'
        '<td style="padding: 4px 6px; background-color: #1a2433; border: 2px double #004fff">Kaito</td>'
        '</tr></tbody>'
    )
    sheet = helpers.visual_sheet([(0, "# Capítulo 1"), (1, line), (2, "Párrafo final.")])

    def find_table():
        b = sheet.document().firstBlock()
        while b.isValid():
            if (t := editor.table_of(b)) is not None:
                return t
            b = b.next()
        return None

    tbl = find_table()
    assert tbl is not None and editor.is_raw_table(tbl)
    sheet.setTextCursor(tbl.cellAt(0, 0).firstCursorPosition())

    # Insertar fila abajo (clona estilos de celda) y deshacer
    assert sheet.insert_row(False)
    tbl = find_table()
    assert tbl.rows() == 2 and tbl.columns() == 2
    assert "background-color: #101820" in sheet.content()
    sheet.undo()
    assert find_table().rows() == 1

    # Volver a insertar fila y columna, cambiar color de celda, borde, posición y brillo
    tbl = find_table()
    sheet.setTextCursor(tbl.cellAt(0, 0).firstCursorPosition())
    assert sheet.insert_row(False)
    assert sheet.insert_column(False)
    tbl = find_table()
    assert tbl.rows() == 2 and tbl.columns() == 3

    sheet.setTextCursor(tbl.cellAt(0, 1).firstCursorPosition())
    sheet.set_cell_bg("#5c1a1a")
    sheet.set_table_layout(60, "pos-derecha")
    sheet.set_table_border_style("borde-punteado")
    sheet.set_table_colors({"brillo": "#00ffaa"})
    assert sheet.toggle_head()
    dumped = sheet.content().split("\n\n")[1]
    assert "background-color: #5c1a1a" in dumped
    assert "width: 60%" in dumped and "margin: 0.8em 0 0.8em auto" in dumped
    assert "dotted" in dumped
    assert "box-shadow: 0 0 10px 1px #00ffaa" in dumped
    assert "<thead>" in dumped

    # Eliminar fila y columna
    tbl = find_table()
    sheet.setTextCursor(tbl.cellAt(1, 2).firstCursorPosition())
    assert sheet.delete_column()
    assert sheet.delete_row()
    tbl = find_table()
    assert tbl.rows() == 1 and tbl.columns() == 2

    # Unir y separar celdas
    tbl = find_table()
    cur = tbl.cellAt(0, 0).firstCursorPosition()
    cur.setPosition(tbl.cellAt(0, 1).lastPosition(), QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(cur)
    assert sheet.merge_cells()
    assert 'colspan="2"' in sheet.content()
    tbl = find_table()
    sheet.setTextCursor(tbl.cellAt(0, 0).firstCursorPosition())
    assert sheet.split_cell()
    assert 'colspan="2"' not in sheet.content()

    # Editar mediante set_table (como hace el diálogo «Editar tabla…»)
    found = sheet.table_at()
    assert found is not None
    sheet.set_table(
        [["Atributo", "Valor"], ["Nivel", "50"]],
        head=True, replace=found[:2],
        options=["ancho-70", "pos-centro", "borde-doble", "borde-d4af37", "brillo-ffd54f"],
        aligns=["cc", "id"], valigns=["mm", "aa"],
        cell_bgs=[["#2b2111", "#2b2111"], ["#101820", "#174527"]],
    )
    after_dialog = sheet.content().split("\n\n")[1]
    assert 'class="lnc-word"' in after_dialog
    assert "width: 70%" in after_dialog and "margin: 0.8em auto" in after_dialog
    assert "double #d4af37" in after_dialog and "box-shadow: 0 0 10px 1px #ffd54f" in after_dialog
    assert "background-color: #174527" in after_dialog
    assert "Párrafo final." in sheet.content()

    # 3. En el editor de texto real, entrar en la tabla Word muestra la pestaña contextual «Tabla»
    blocks = [
        convert.Block("heading", 1, "Capítulo 1"),
        convert.Block("p", 1, line.split(">", 1)[1].removesuffix("</table>"), tag="table", opening=line.split(">", 1)[0] + ">"),
    ]
    root, win, ed = helpers.editor_on(blocks, [0])
    try:
        t = None
        b = ed.sheet.document().firstBlock()
        while b.isValid() and t is None:
            t = editor.table_of(b)
            b = b.next()
        assert t is not None and editor.is_raw_table(t)
        ed.sheet.setTextCursor(t.cellAt(0, 0).firstCursorPosition())
        ed.update_tools()
        assert ed.ribbon_tabs.isTabVisible(ed.table_tab)

        # 4. Escribir directamente en la tabla NO debe llamar a side_web.patch con HTML roto, sino marcar epub_stale y programar draw_web
        patched_calls = []

        class _FakeWeb:
            def patch(self, k, h, on_miss=None):
                patched_calls.append((k, h))

        ed.side_web = _FakeWeb()
        ed.web_shown = lambda: True
        ed.epub_lines = ed.sheet.all_lines()
        ed.epub_stale = False
        cur = t.cellAt(0, 1).firstCursorPosition()
        cur.insertText("X")
        ed.patch_epub()
        assert patched_calls == [], f"patch_epub no debe parchear innerHTML de una RAW_TABLE: {patched_calls}"
        assert ed.epub_stale is True
        assert "web" in ed.pending
        ed.sheet.undo()
    finally:
        ed.win.close()
        root.destroy()


def test_table_mark_epub_hr_invisible_and_image_alignment():
    """mark_epub señala y mantiene la vista EPUB en cualquier celda de tabla; <hr/> no enseña texto HTML en Hoja; las imágenes se alinean (izq, centro, der, justificado)."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QTextCursor

    # 1. <hr/> en Hoja Qt: sin texto HTML literal visible, pero se vuelca como <hr/>
    sheet_hr = helpers.visual_sheet([(0, "Antes de la raya"), (1, "<hr/>"), (2, "Después de la raya")])
    hr_block = sheet_hr.document().findBlockByNumber(1)
    assert hr_block.text() == editor.VOID_CHAR, f"<hr/> no debe mostrar texto literal: {hr_block.text()!r}"
    assert sheet_hr.content() == "Antes de la raya\n\n<hr/>\n\nDespués de la raya"

    # 2. mark_epub en tabla Word (RAW_TABLE) y tabla nativa: cualquier celda resuelve el data-lnc real de la tabla
    raw_line = (
        '<table class="lnc-word" style="width: 80%; margin: 0.8em auto; border-collapse: collapse">'
        '<tbody><tr><td>A1</td><td>B1</td></tr><tr><td>A2</td><td>B2</td></tr></tbody></table>'
    )
    img_bytes = _sample_jpg((60, 40, 110), (120, 80))
    blocks = [
        convert.Block("heading", 1, "Capítulo 1"),
        convert.Block("p", 1, "Introducción."),
        convert.Block("p", 1, raw_line.split(">", 1)[1].removesuffix("</table>"), tag="table", opening=raw_line.split(">", 1)[0] + ">"),
        convert.Block("p", 1, "Col 1 | Col 2", align="table-head"),
        convert.Block("p", 1, "Val 1 | Val 2", align="table"),
        convert.Block("image", 1, image=img_bytes),
    ]
    # Comprobar sellado en write_epub(stamp=True)
    stamped_out = TMP / "stamped_tables.epub"
    convert.write_epub(convert.Book("Libro", "", b"", list(blocks), [0]), [(0, "Capítulo 1")], stamped_out, stamp=True)
    with zipfile.ZipFile(stamped_out) as z:
        xhtml = "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith(".xhtml"))
    assert '<table data-lnc="2" class="lnc-word"' in xhtml
    assert '<tr data-lnc="4">' in xhtml

    root, win, ed = helpers.editor_on(blocks, [0])
    side_web, web_shown = ed.side_web, ed.web_shown
    try:
        marks = []

        class _CaptureWeb:
            def mark(self, text, color, nth=0, image=-1, line=-1):
                marks.append((text, nth, image, line))

        ed.side_web = _CaptureWeb()
        ed.web_shown = lambda: True

        # Buscar la tabla Word (RAW_TABLE) y la tabla nativa en la hoja
        tables = []
        b = ed.sheet.document().firstBlock()
        while b.isValid():
            t = editor.table_of(b)
            if t is not None and t not in tables:
                tables.append(t)
            b = b.next()
        assert len(tables) == 2 and editor.is_raw_table(tables[0]) and not editor.is_raw_table(tables[1])

        # Celda (1, 1) de la tabla Word -> debe resolver line=2 (no -1)
        ed.sheet.setTextCursor(tables[0].cellAt(1, 1).firstCursorPosition())
        marks.clear()
        ed.mark_epub()
        assert marks and marks[-1][3] == 2, f"mark_epub en RAW_TABLE (1,1) debe devolver line=2: {marks}"

        # Celda (1, 1) de la tabla nativa -> debe resolver line=4 (no -1)
        ed.sheet.setTextCursor(tables[1].cellAt(1, 1).firstCursorPosition())
        marks.clear()
        ed.mark_epub()
        assert marks and marks[-1][3] == 4, f"mark_epub en tabla nativa (1,1) debe devolver line=4: {marks}"

        # 3. Alineación de imagen desde la hoja y reflejo en los botones de la cinta
        img_block = None
        b = ed.sheet.document().firstBlock()
        while b.isValid():
            if any(name.startswith("Ilustración ") for name in editor.objects_of(b)):
                img_block = b
                break
            b = b.next()
        assert img_block is not None
        ed.sheet.setTextCursor(QTextCursor(img_block))
        ed.update_tools()
        assert ed.center_btn.isChecked() and not ed.left_btn.isChecked() and not ed.right_btn.isChecked() and not ed.justify_btn.isChecked()

        # Izquierda
        ed.sheet.set_align(None)
        ed.update_tools()
        assert ed.left_btn.isChecked() and not ed.center_btn.isChecked()
        assert img_block.blockFormat().alignment() == Qt.AlignmentFlag.AlignLeft
        assert "<izquierda>[Ilustración 5]" in ed.sheet.content()

        # Derecha
        ed.sheet.set_align("right")
        ed.update_tools()
        assert ed.right_btn.isChecked() and not ed.left_btn.isChecked()
        assert img_block.blockFormat().alignment() == Qt.AlignmentFlag.AlignRight
        assert "<derecha>[Ilustración 5]" in ed.sheet.content()

        # Justificado (ancho completo de hoja: 420 px)
        ed.sheet.toggle_justify()
        ed.update_tools()
        assert ed.justify_btn.isChecked() and not ed.right_btn.isChecked()
        assert "<justificado>[Ilustración 5]" in ed.sheet.content()
        img_fmt = img_block.begin().fragment().charFormat().toImageFormat()
        assert abs(img_fmt.width() - 420.0) < 1.0

        # Deshacer vuelve a Derecha
        ed.sheet.undo()
        assert "<derecha>[Ilustración 5]" in ed.sheet.content()

        # Centro conserva la elección incluso si el original tenía otra alineación.
        ed.sheet.set_align("center")
        ed.update_tools()
        assert ed.center_btn.isChecked()
        assert "\n\n<center>[Ilustración 5]" in ed.sheet.content()
    finally:
        ed.side_web, ed.web_shown = side_web, web_shown
        ed.win.done(0)
        win.close()

    # 4. Ida y vuelta en Código HTML, Hoja web y EPUB válido para las 4 alineaciones de imagen
    for align_code, prefix, expected_cls in (
        ("left", "<izquierda>", 'img-left'),
        ("center", "<center>", 'img-center'),
        ("right", "<derecha>", 'img-right'),
        ("justify", "<justificado>", 'img-justify'),
        ("", "", ""),
    ):
        line = f"{prefix}[Ilustración 1]"
        code = editor.to_code(f"# Capítulo 1\n\n{line}")
        if expected_cls:
            assert f'class="{expected_cls}"' in code
        assert editor.from_code(code) == f"# Capítulo 1\n\n{line}"

        book = convert.Book("Libro", "", b"", [
            convert.Block("heading", 1, "Capítulo 1"),
            convert.Block("image", 1, image=img_bytes),
        ], [0])
        convert.edit_section(book, 0, 2, f"# Capítulo 1\n\n{line}", exact=True)
        assert book.blocks[1].align == align_code

        # Hoja web
        files, objs, path, head, body_attrs = websheet.sources(book, 0, 2, ["# Capítulo 1", line], {})
        page_html = websheet.page(["# Capítulo 1", line], objs, head, body_attrs, path)
        if expected_cls:
            assert f'class="lnc-obj {expected_cls}"' in page_html
        dumped_web = json.dumps([
            {"tag": "h1", "attrs": {}, "html": "Capítulo 1", "token": ""},
            {"tag": "figure", "attrs": {"class": f"lnc-obj {expected_cls}".strip()}, "html": "", "token": line},
        ])
        assert websheet.lines_of(dumped_web) == f"# Capítulo 1\n\n{line}"

        # EPUB
        out = TMP / f"img_align_{align_code or 'original'}.epub"
        convert.write_epub(book, [(0, "Capítulo 1")], out)
        assert convert.check_epub(out) == []
        with zipfile.ZipFile(out) as z:
            sec = "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith(".xhtml"))
        if expected_cls:
            assert f'<div class="img {expected_cls}">' in sec
        else:
            assert '<div class="img">' in sec


def test_changes_styled_tables_dialog_row_heights_and_dark_highlights():
    """Historial muestra tablas con estilos (no HTML crudo); «Editar tabla» ajusta altura de filas multilínea; modo oscuro conserva resaltados y colores de texto."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QTextBrowser
    from lnc.editor import webview
    from lnc.editor.texteditor import reviews, tables

    # 1. «Todos los cambios» con tabla Word (RAW_TABLE): sin HTML crudo, con estilos y diff por celda
    raw_before = (
        '<table class="lnc-word" style="width: 90%; margin: 0.8em auto; border-collapse: collapse">'
        '<colgroup><col style="width: 22%"/><col style="width: 26%"/><col style="width: 52%"/></colgroup>'
        '<thead><tr><th style="background-color: #1e293b; color: #ffffff">Rama</th>'
        '<th style="background-color: #991b1b; color: #ffffff">Fuego</th>'
        '<th style="background-color: #1d4ed8; color: #ffffff">Detalle</th></tr></thead>'
        '<tbody><tr><td style="background-color: #e2e8f0">Ataque</td>'
        '<td style="background-color: #fee2e2">Lanza Solar</td>'
        '<td style="background-color: #dbeafe"><p>Línea uno</p><p>Línea dos</p></td></tr></tbody></table>'
    )
    raw_after = (
        raw_before.replace('width: 26%', 'width: 34%').replace('width: 52%', 'width: 44%')
        .replace('Lanza Solar', 'Lanza Estelar')
    )
    tint = {"old": "#5a2020", "new": "#205a20"}
    old_h, new_h = reviews._diff_sides(raw_before, raw_after, tint)
    for fragment in (old_h, new_h):
        assert "<colgroup>" not in fragment and "&lt;td" not in fragment and "&lt;colgroup" not in fragment
        assert 'bgcolor="#1e293b"' in fragment and 'bgcolor="#991b1b"' in fragment and 'bgcolor="#fee2e2"' in fragment
        assert "Anchos:" in fragment
    assert f'<span style="background-color:{tint["old"]}">Solar</span>' in old_h
    assert f'<span style="background-color:{tint["new"]}">Estelar</span>' in new_h

    # En la ventana real «Todos los cambios» (QTextBrowser), el texto visible no contiene etiquetas HTML
    blocks = [
        convert.Block("heading", 1, "Capítulo 1"),
        convert.Block("p", 1, raw_before.split(">", 1)[1].removesuffix("</table>"),
                      tag="table", opening=raw_before.split(">", 1)[0] + ">"),
    ]
    root, win, ed = helpers.editor_on(blocks, [0])
    try:
        t = None
        b = ed.sheet.document().firstBlock()
        while b.isValid() and t is None:
            t = editor.table_of(b)
            b = b.next()
        assert t is not None
        cur = t.cellAt(1, 1).firstCursorPosition()
        cur.insertText("Nueva ")
        ed.show_all_changes()
        browser = ed.changes_window.findChild(QTextBrowser)
        plain = browser.toPlainText()
        html_out = browser.toHtml()
        ed.changes_window.close()
        assert "<colgroup>" not in plain and "<td" not in plain and "border-top:" not in plain, plain
        assert "Lanza Solar" in plain and "Nueva" in plain
        assert "#1e293b" in html_out and "#fee2e2" in html_out

        # 2. Diálogo «Editar tabla»: filas con varias líneas y texto largo se muestran completas (sin recortarse a 30 px)
        long_cell = (
            "<b>◆ Lectura Instantánea (Rango S)</b><br/>"
            "◆ Barrera de Tinta Astral (Nv. 8)<br/>"
            "◆ <i>Invocación de Códice Sellado con descripción extensa que ocupa varias líneas en la celda</i>"
        )
        ed.sheet.setTextCursor(QTextCursor(ed.sheet.document().firstBlock()))
        ed.sheet.set_table([["Atributo", "Valor"], ["Nombre", "Kaito"], ["Habilidades", long_cell]], head=True)
        t2 = None
        b = ed.sheet.document().firstBlock()
        while b.isValid():
            cand = editor.table_of(b)
            if cand is not None and not editor.is_raw_table(cand):
                t2 = cand
                break
            b = b.next()
        assert t2 is not None
        ed.sheet.setTextCursor(t2.cellAt(0, 0).firstCursorPosition())
        measured = {}

        def inspect_dialog():
            dlg = getattr(ed, "table_window", None)
            if dlg is not None:
                dlg.parts["fit_rows"]()
                g = dlg.parts["table"]
                measured["short"] = g.rowHeight(1)
                measured["tall"] = g.rowHeight(2)
                dlg.reject()

        QTimer.singleShot(80, inspect_dialog)
        tables.show(ed, ed.sheet.table_at())
        assert measured.get("tall", 0) > measured.get("short", 0) + 30, f"La fila multilínea debe crecer: {measured}"
        assert measured["tall"] >= 65, f"La fila multilínea quedó demasiado baja: {measured}"
    finally:
        ed.win.done(0)
        root.destroy()

    # 3. Modo oscuro conserva resaltados (<mark>, background-color) y colores de texto (color) en EPUB y Hoja web
    for css in (webview.DARK, webview.SHEET_DARK):
        assert ":not(mark):not(mark *)" in css
        assert ':not(span[style*="background"]):not(span[style*="background"] *)' in css
        assert ':not(span[style*="color"]):not(span[style*="color"] *)' in css
        assert "color: #1a1a1a !important;" in css


def test_individual_table_borders_markup_sheet_dialog_raw_and_epub():
    """Los bordes individuales por celda y lado se editan desde el diálogo «Editar tabla» y desde la hoja, sincronizan
    el lado vecino en border-collapse y se conservan en hoja Qt, código HTML, hoja web, tablas Word y EPUB."""
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QTextCursor, QTextFrameFormat
    from PySide6.QtWidgets import QTableWidgetSelectionRange
    from lnc.editor import websheet
    from lnc.editor.texteditor import tables

    # 1. Codificación y decodificación canónica (incluidos colores que empiezan por 1-4 sin grosor)
    spec_row = [
        {"top": {"style": "none"}, "bottom": {"style": "double", "width": 3, "color": "#ffd700"}},
        {"left": {"style": "dashed", "width": 2, "color": "#112233"}, "right": {"style": "solid", "color": "#223344"}},
    ]
    opts = convert.cell_borders_options(spec_row)
    assert opts == ["bordes-t0_bd3ffd700-lg2112233_rs223344"]
    decoded = convert.cell_borders(opts, 2)
    assert decoded[0]["top"] == {"style": "none", "width": 0, "color": ""}
    assert decoded[0]["bottom"] == {"style": "double", "width": 3, "color": "#ffd700"}
    assert decoded[1]["left"] == {"style": "dashed", "width": 2, "color": "#112233"}
    assert decoded[1]["right"] == {"style": "solid", "width": 0, "color": "#223344"}

    # 2. Edición directa desde la hoja Qt (sincronización del lado compartido y deshacer)
    sheet = helpers.visual_sheet([
        (0, "# Capítulo 1"),
        (1, "<tabla cabecera juego>Atributo | Valor"),
        (2, "<tabla juego>Nombre | Kaito"),
        (3, "<tabla juego>Nivel | 42"),
    ])
    tbl = editor.table_of(sheet.document().findBlockByNumber(1))
    assert tbl is not None
    sheet.setTextCursor(tbl.cellAt(0, 0).firstCursorPosition())
    assert sheet.set_cell_borders("bottom", {"style": "double", "width": 3, "color": "#ffd700"})
    cf00 = tbl.cellAt(0, 0).format().toTableCellFormat()
    cf10 = tbl.cellAt(1, 0).format().toTableCellFormat()
    cf01 = tbl.cellAt(0, 1).format().toTableCellFormat()
    assert cf00.bottomBorderStyle() == QTextFrameFormat.BorderStyle.BorderStyle_Double
    assert cf00.bottomBorderBrush().color().name() == "#ffd700"
    assert cf10.topBorderStyle() == QTextFrameFormat.BorderStyle.BorderStyle_Double
    assert cf10.topBorderBrush().color().name() == "#ffd700"
    assert cf01.bottomBorderStyle() == QTextFrameFormat.BorderStyle.BorderStyle_Solid

    dumped = sheet.content()
    assert "bordes-bd3ffd700" in dumped and "bordes-td3ffd700" in dumped
    assert editor.from_code(editor.to_code(dumped)) == dumped
    ws_html = websheet.page(dumped.split("\n\n"), {})
    assert "border-bottom: 3px double #ffd700" in ws_html and "border-top: 3px double #ffd700" in ws_html

    # Deshacer devuelve el borde anterior
    sheet.undo()
    assert tbl.cellAt(0, 0).format().toTableCellFormat().bottomBorderStyle() == QTextFrameFormat.BorderStyle.BorderStyle_Solid

    # 3. Diálogo «Editar tabla» -> pestaña «Bordes» -> «Celdas elegidas» (selección múltiple, ocultar un lado, EPUB)
    blocks = [
        convert.Block("heading", 1, "Capítulo 1"),
        convert.Block("p", 1, "Atributo | Valor", align="table-head:juego"),
        convert.Block("p", 1, "Nombre | Kaito", align="table:juego"),
        convert.Block("p", 1, "Nivel | 42", align="table:juego"),
    ]
    root, _win, ed = helpers.editor_on(blocks, [0])
    try:
        t = editor.table_of(ed.sheet.document().findBlockByNumber(1))
        assert t is not None
        ed.sheet.setTextCursor(t.cellAt(0, 0).firstCursorPosition())

        def edit_borders():
            dlg = ed.table_window
            p = dlg.parts
            p["props_tabs"].setCurrentIndex(1)
            p["set_border_scope"](1)
            g = p["table"]
            # Fila 0 entera -> borde inferior doble dorado
            g.setCurrentCell(0, 0)
            g.setRangeSelected(QTableWidgetSelectionRange(0, 0, 0, 1), True)
            assert p["border_edge_btns"]["inner_v"].isEnabled()
            assert not p["border_edge_btns"]["inner_h"].isEnabled()
            p["cell_border_style"].setCurrentIndex(p["cell_border_style"].findData("double"))
            p["pick_cell_border_color"]("#ffd700")
            p["apply_cell_border"]("bottom")
            # Solo celda (2, 0) -> ocultar borde derecho (también oculta el izquierdo de (2, 1))
            g.clearSelection()
            g.setCurrentCell(2, 0)
            p["apply_cell_border"]("right", {"style": "none"})
            dlg.accept()

        QTimer.singleShot(60, edit_borders)
        tables.show(ed, ed.sheet.table_at(), start_tab=1, start_border_scope=1)
        out_text = ed.sheet.content()
        assert "bordes-bd3ffd700-bd3ffd700" in out_text
        assert "bordes-td3ffd700-td3ffd700" in out_text
        assert "bordes-r0-l0" in out_text

        # Exportar a EPUB válido con los bordes individuales en el XHTML
        book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1")], [0])
        convert.edit_section(book, 0, 1, out_text, exact=True)
        out_epub = TMP / "tabla_bordes_individuales.epub"
        convert.write_epub(book, [(0, "Capítulo 1")], out_epub)
        assert convert.check_epub(out_epub) == []
        with zipfile.ZipFile(out_epub) as z:
            xhtml = "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith(".xhtml"))
        assert "border-bottom: 3px double #ffd700" in xhtml
        assert "border-top: 3px double #ffd700" in xhtml
        assert "border-right: 0" in xhtml and "border-left: 0" in xhtml

        # 4. RAW_TABLE (Word HTML) conserva y edita bordes individuales desde el diálogo
        raw_line = (
            '<table class="lnc-word" style="border-collapse: collapse; width: 100%">'
            '<tbody><tr>'
            '<td style="padding: 4px; border: 1px solid #888888; border-bottom: 2px dashed #cc3333">A</td>'
            '<td style="padding: 4px; border: 1px solid #888888">B</td>'
            '</tr><tr>'
            '<td style="padding: 4px; border: 1px solid #888888; border-top: 2px dashed #cc3333">C</td>'
            '<td style="padding: 4px; border: 1px solid #888888">D</td>'
            '</tr></tbody>'
        )
        ed.sheet.set_content([(0, "# Capítulo 1"), (1, raw_line)], {})
        rt = editor.table_of(ed.sheet.document().findBlockByNumber(1))
        assert rt is not None and editor.is_raw_table(rt)
        cbs = editor.table_cell_borders(rt)
        assert cbs[0][0]["bottom"] == {"style": "dashed", "width": 2, "color": "#cc3333"}
        assert cbs[1][0]["top"] == {"style": "dashed", "width": 2, "color": "#cc3333"}
        ed.sheet.setTextCursor(rt.cellAt(0, 1).firstCursorPosition())
        assert ed.sheet.set_cell_borders("left", {"style": "none"})
        raw_after = ed.sheet.content()
        assert "border-left: 0" in raw_after and "border-right: 0" in raw_after
        assert "border-bottom: 2px dashed #cc3333" in raw_after
    finally:
        ed.win.done(0)
        root.destroy()


def test_table_borders_up_to_10px_reopen_state_cell_bg_history_and_sheet_glow():
    """Trazo hasta 10 px, estado activo de botones de borde y color de celda al reabrir, historial efímero
    de deshacer/rehacer en «Editar tabla» y brillo difuminado de tablas en la hoja Qt."""
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtTest import QTest
    from lnc.editor.texteditor import tables

    # 1. Codificación/decodificación de grosores 1..10 px (incluyendo color que empieza por «10» sin grosor)
    row_spec = [
        {"top": {"style": "solid", "width": 10, "color": "#d96b18"},
         "bottom": {"style": "dashed", "width": 8, "color": "#112233"}},
        {"left": {"style": "solid", "color": "#102233"},
         "right": {"style": "double", "width": 10}},
    ]
    opts = convert.cell_borders_options(row_spec)
    assert opts == ["bordes-ts10d96b18_bg8112233-ls102233_rd10"], opts
    dec = convert.cell_borders(opts, 2)
    assert dec[0]["top"] == {"style": "solid", "width": 10, "color": "#d96b18"}
    assert dec[0]["bottom"] == {"style": "dashed", "width": 8, "color": "#112233"}
    assert dec[1]["left"] == {"style": "solid", "width": 0, "color": "#102233"}
    assert dec[1]["right"] == {"style": "double", "width": 10, "color": ""}

    # 2. Diálogo «Editar tabla»: 1..10 px, botones de borde activos, color de celda, historial efímero y reapertura
    blocks = [
        convert.Block("heading", 1, "Capítulo 1"),
        convert.Block("p", 1, "Resistencias del Anillo", align="table-head:unir-2 fondos-3b2e13 borde-c5a059"),
        convert.Block("p", 1, "Fuego +45 % | Hielo +60 %", align="table:fondos-5c1a1a-1a325c borde-c5a059"),
        convert.Block("p", 1, "Veneno +80 % | Sombra +30 %", align="table:fondos-1a4a2a-3a1a5c borde-c5a059"),
    ]
    root, _win, ed = helpers.editor_on(blocks, [0], dark=True)
    try:
        tbl = editor.table_of(ed.sheet.document().findBlockByNumber(1))
        assert tbl is not None
        ed.sheet.setTextCursor(tbl.cellAt(0, 0).firstCursorPosition())
        seen = {}

        def first_open():
            dlg = ed.table_window
            p = dlg.parts
            try:
                # Anchos de 1 a 10 px
                widths = [p["cell_border_width"].itemData(i) for i in range(p["cell_border_width"].count())]
                assert widths == list(range(1, 11)), widths
                # Historial empieza vacío
                assert not p["undo_btn"].isEnabled() and not p["redo_btn"].isEnabled()
                # Color de celda refleja el de la celda seleccionada (0,0 -> #3b2e13; 1,0 -> #5c1a1a)
                assert "#3b2e13" in p["cell_bg"].toolTip(), p["cell_bg"].toolTip()
                p["table"].setCurrentCell(1, 0)
                assert "#5c1a1a" in p["cell_bg"].toolTip(), p["cell_bg"].toolTip()
                p["table"].setCurrentCell(0, 0)
                assert "#3b2e13" in p["cell_bg"].toolTip()

                # Botones de borde muestran bordes activos
                p["props_tabs"].setCurrentIndex(1)
                p["set_border_scope"](1)
                for k in ("top", "bottom", "left", "right", "outer", "all"):
                    assert p["border_edge_btns"][k].isChecked(), k

                # Aplicar borde de 8 px naranja al exterior y probar deshacer/rehacer local (incl. Ctrl+Z/Ctrl+Y)
                p["cell_border_style"].setCurrentIndex(p["cell_border_style"].findData("solid"))
                p["cell_border_width"].setCurrentIndex(p["cell_border_width"].findData(8))
                p["pick_cell_border_color"]("#d96b18")
                p["apply_cell_border"]("outer")
                assert p["undo_btn"].isEnabled() and not p["redo_btn"].isEnabled()
                assert p["read_cell_borders"]()[0][0]["top"] == {"style": "solid", "width": 8, "color": "#d96b18"}

                # Quitar borde superior -> botón Arriba y Exterior pasan a inactivos
                p["apply_cell_border"]("top", {"style": "none"})
                assert not p["border_edge_btns"]["top"].isChecked()
                assert not p["border_edge_btns"]["outer"].isChecked()
                assert p["border_edge_btns"]["bottom"].isChecked()

                # Deshacer con Ctrl+Z recupera el borde superior de 8 px; rehacer con Ctrl+Y lo vuelve a quitar
                QTest.keyClick(dlg, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
                assert p["border_edge_btns"]["top"].isChecked()
                assert p["redo_btn"].isEnabled()
                QTest.keyClick(dlg, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
                assert not p["border_edge_btns"]["top"].isChecked()
                # Deshacer una vez para guardar con los 4 bordes exteriores a 8 px naranja
                p["undo"]()
                assert p["border_edge_btns"]["outer"].isChecked()
                dlg.accept()
            except Exception as exc:
                seen["err1"] = exc
                dlg.reject()

        QTimer.singleShot(60, first_open)
        tables.show(ed, ed.sheet.table_at(), start_tab=1, start_border_scope=1)
        assert "err1" not in seen, seen.get("err1")

        # Reabrir el diálogo: debe recordar 8 px naranja en los controles, botones activos e historial vacío
        t_after = editor.table_of(ed.sheet.document().findBlockByNumber(1))
        ed.sheet.setTextCursor(t_after.cellAt(0, 0).firstCursorPosition())

        def second_open():
            dlg = ed.table_window
            p = dlg.parts
            try:
                assert not p["undo_btn"].isEnabled() and not p["redo_btn"].isEnabled()
                assert p["cell_border_style"].currentData() == "solid"
                assert p["cell_border_width"].currentData() == 8
                assert "#d96b18" in p["cell_border_color"].toolTip(), p["cell_border_color"].toolTip()
                for k in ("top", "bottom", "left", "right", "outer", "all"):
                    assert p["border_edge_btns"][k].isChecked(), k
                # Modo inspector antes de tocar el pincel: (2,0) no comparte borde con (0,0) y muestra 1 px
                p["table"].clearSelection()
                p["table"].setCurrentCell(2, 0)
                assert p["cell_border_width"].currentData() == 1, p["cell_border_width"].currentData()
                # En cuanto el usuario configura un pincel propio, moverse a otra celda (incluso con 8 px) lo conserva
                p["cell_border_style"].setCurrentIndex(p["cell_border_style"].findData("dashed"))
                p["cell_border_width"].setCurrentIndex(p["cell_border_width"].findData(4))
                p["pick_cell_border_color"]("#228833")
                p["table"].clearSelection()
                p["table"].setCurrentCell(1, 0)
                assert p["cell_border_style"].currentData() == "dashed"
                assert p["cell_border_width"].currentData() == 4
                assert "#228833" in p["cell_border_color"].toolTip(), p["cell_border_color"].toolTip()
                p["table"].clearSelection()
                p["table"].setCurrentCell(2, 1)
                p["apply_cell_border"]("bottom")
                assert p["read_cell_borders"]()[2][1]["bottom"] == {"style": "dashed", "width": 4, "color": "#228833"}
                # Restablecer devuelve el pincel al modo inspector
                p["apply_cell_border"]("reset")
                assert p["cell_border_width"].currentData() == 1, p["cell_border_width"].currentData()
                dlg.reject()
            except Exception as exc:
                seen["err2"] = exc
                dlg.reject()

        QTimer.singleShot(60, second_open)
        tables.show(ed, ed.sheet.table_at(), start_tab=1, start_border_scope=1)
        assert "err2" not in seen, seen.get("err2")

        # 3. RAW_TABLE conserva grosores de hasta 10 px al guardar y reabrir
        raw_10 = (
            '<table class="lnc-word" style="border-collapse: collapse; width: 80%; margin: 0.8em auto; '
            'box-shadow: 0 0 12px 2px #004fff">'
            '<tbody><tr>'
            '<td style="padding: 4px; background-color: #001248; color: #ffffff; border: 10px solid #004fff">A</td>'
            '<td style="padding: 4px; background-color: #000000; color: #ffffff; border: 1px solid #004fff">B</td>'
            '</tr></tbody>'
        )
        ed.sheet.set_content([(0, "# Capítulo 1"), (1, raw_10)], {})
        rt = editor.table_of(ed.sheet.document().findBlockByNumber(1))
        assert editor.table_cell_borders(rt)[0][0]["top"]["width"] == 10

        # 4. Hoja Qt pinta el brillo difuminado exterior en tablas nativas y en tablas HTML (RAW_TABLE)
        for sample in (
            [(0, "Antes"), (1, "<tabla cabecera juego ancho-80 pos-centro borde-doble borde-004fff brillo-004fff>A | B"),
             (2, "<tabla juego>Nombre | Kaito"), (3, "Después")],
            [(0, "Antes"), (1, raw_10), (2, "Después")],
        ):
            sheet = helpers.visual_sheet(sample)
            sheet.dark = True
            sheet.resize(620, 420)
            sheet.show()
            sheet.settle_shown()
            img = sheet.viewport().grab().toImage()
            t_node = editor.table_of(sheet.document().findBlockByNumber(1))
            rect = editor.table_outer_rect(t_node)
            mid_x = int(rect.center().x())
            above_y = max(2, int(rect.top()) - 5)
            glow_px = [img.pixelColor(mid_x, y) for y in range(max(0, above_y - 3), int(rect.top()) - 1)]
            sheet.close()
            assert any(c.blue() > c.red() + 25 for c in glow_px), [(c.red(), c.green(), c.blue()) for c in glow_px]
    finally:
        ed.win.done(0)
        root.destroy()


def test_docx_visual_only_separated_labels_subtitles_and_front_matter():
    """Un .docx sin estilos Heading (solo tamaño/negrita/centrado) une etiquetas separadas del nombre,
    mantiene subtítulos como h2 y deja fuera preliminares ('Sinopsis', 'Personajes', 'Créditos')."""
    prose = "<w:p><w:r><w:rPr><w:sz w:val=\"22\"/></w:rPr><w:t>La viajera caminó largo rato por el sendero nevado hasta divisar las luces cálidas de la aldea lejana.</w:t></w:r></w:p>"
    big_center = '<w:pPr><w:jc w:val="center"/></w:pPr>'
    sz20_bold = '<w:rPr><w:b/><w:sz w:val="40"/></w:rPr>'
    sz16_bold = '<w:rPr><w:b/><w:sz w:val="32"/></w:rPr>'
    sz14_bold = '<w:rPr><w:b/><w:sz w:val="28"/></w:rPr>'
    spacing = '<w:spacing w:before="160" w:after="140"/>'
    body = f"""
      <w:p>{big_center}<w:r>{sz20_bold}<w:t>Sinopsis</w:t></w:r></w:p>
      {prose}
      <w:p>{big_center}<w:r>{sz20_bold}<w:t>Personajes</w:t></w:r></w:p>
      {prose}
      <w:p>{big_center}<w:r>{sz20_bold}<w:t>Créditos</w:t></w:r></w:p>
      <w:p><w:r><w:rPr><w:sz w:val="22"/></w:rPr><w:t>Autor: Elena Vidal</w:t></w:r></w:p>
      <w:p><w:pPr><w:pageBreakBefore/><w:jc w:val="center"/></w:pPr><w:r>{sz20_bold}<w:t>Prólogo</w:t></w:r></w:p>
      <w:p>{big_center}<w:r>{sz16_bold}<w:t>El umbral de invierno</w:t></w:r></w:p>
      {prose}
      <w:p><w:pPr><w:pageBreakBefore/><w:jc w:val="center"/></w:pPr><w:r>{sz20_bold}<w:t>» Capítulo 1 «</w:t></w:r></w:p>
      <w:p>{big_center}<w:r>{sz20_bold}<w:t>La torre del norte</w:t></w:r></w:p>
      {prose}
      <w:p><w:pPr>{spacing}</w:pPr><w:r><w:rPr><w:b/><w:sz w:val="22"/></w:rPr><w:t>El lado de Beretta</w:t></w:r></w:p>
      {prose}
      <w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r>{sz14_bold}<w:t>Parte 1</w:t></w:r></w:p>
      {prose}
      <w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r>{sz14_bold}<w:t>Parte 2</w:t></w:r></w:p>
      {prose}
      <w:p><w:pPr><w:pageBreakBefore/><w:jc w:val="center"/></w:pPr><w:r>{sz20_bold}<w:t>CAPÍTULO UNO:</w:t></w:r></w:p>
      <w:p>{big_center}<w:r>{sz16_bold}<w:t>Recuerdo perdido</w:t></w:r></w:p>
      {prose}
      <w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r>{sz14_bold}<w:t>Parte 1</w:t></w:r></w:p>
      {prose}
      <w:p><w:pPr><w:pageBreakBefore/><w:jc w:val="center"/></w:pPr><w:r>{sz20_bold}<w:t>Capítulo 2</w:t></w:r></w:p>
      <w:p>{big_center}<w:r>{sz20_bold}<w:t>El pacto final</w:t></w:r></w:p>
      {prose}
      <w:p><w:pPr><w:pageBreakBefore/><w:jc w:val="center"/></w:pPr><w:r>{sz20_bold}<w:t>Epílogo</w:t></w:r></w:p>
      {prose}
    """
    docx = _make_docx(TMP / "sin-estilos-heading-hostil.docx", body)
    book = convert.analyze(docx)
    titles = [convert._plain(book.blocks[k]) for k in book.candidates]
    assert titles == [
        "Prólogo: El umbral de invierno",
        "Capítulo 1: La torre del norte",
        "CAPÍTULO UNO: Recuerdo perdido",
        "Capítulo 2: El pacto final",
        "Epílogo",
    ], titles
    subs = [convert._plain(b) for k, b in enumerate(book.blocks) if b.kind == "heading" and k not in book.candidates]
    for s in ("Sinopsis", "Personajes", "Créditos", "El lado de Beretta", "Parte 1", "Parte 2"):
        assert s in subs, (s, subs)
    assert book.author == "Elena Vidal", book.author



def test_regression_docx_repeated_subparts_only_demote_their_family():
    def heading(title):
        return ('<w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:rPr><w:b/><w:sz w:val="40"/></w:rPr>'
                f'<w:t>{title}</w:t></w:r></w:p>')

    prose = '<w:p><w:r><w:rPr><w:sz w:val="22"/></w:rPr><w:t>' + "El camino era muy largo. " * 12 + '</w:t></w:r></w:p>'
    for labels, expected in ((["Parte 1", "Acto 1", "Acto 1", "Parte 2"], ["Parte 1", "Parte 2"]),
                             (["Capitulo 1", "Parte1", "Capitulo 2", "Parte1"], ["Capitulo 1", "Capitulo 2"])):
        body = heading(labels[0]) + heading(labels[1]) + prose + heading(labels[2]) + prose + heading(labels[3]) + prose
        book = convert.analyze(_make_docx(TMP / f"familias-{labels[0]}.docx", body))
        assert [convert._plain(book.blocks[k]) for k in book.candidates] == expected
        assert [(convert._plain(b), b.tag) for b in book.blocks if b.kind == "heading"] == [
            (label, "h1" if label in expected else "h2") for label in labels]


def test_regression_docx_label_join_does_not_cross_page_break():
    prose = '<w:p><w:r><w:rPr><w:sz w:val="22"/></w:rPr><w:t>La viajera caminó largo rato por el sendero nevado.</w:t></w:r></w:p>'
    body = (
        '<w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:rPr><w:b/><w:sz w:val="40"/></w:rPr><w:t>Capítulo 1</w:t></w:r></w:p>'
        f'{prose}'
        '<w:p><w:pPr><w:pageBreakBefore/><w:jc w:val="center"/></w:pPr><w:r><w:rPr><w:b/><w:sz w:val="40"/></w:rPr><w:t>Capítulo 2</w:t></w:r></w:p>'
        '<w:p><w:pPr><w:pageBreakBefore/><w:jc w:val="center"/></w:pPr><w:r><w:rPr><w:b/><w:sz w:val="40"/></w:rPr><w:t>Un despertar distinto</w:t></w:r></w:p>'
        f'{prose}'
    )
    book = convert.analyze(_make_docx(TMP / "salto-etiqueta.docx", body))
    assert [convert._plain(book.blocks[k]) for k in book.candidates] == [
        "Capítulo 1", "Capítulo 2", "Un despertar distinto",
    ]


def test_docx_and_text_contents_list_and_book_title_do_not_open_chapters():
    """Nageki 1 y Volumen 1 World Project: la lista de «Contenido» daba un capítulo vacío por línea, el título del
    libro encima de cada lámina otro, y «CAPÍTULO 2:» quedaba suelto de su nombre en Título 2."""
    def line(text, level=0):
        style = f'<w:pPr><w:pStyle w:val="Heading{level}"/></w:pPr>' if level else ""
        return f"<w:p>{style}<w:r><w:t>{text}</w:t></w:r></w:p>"

    prose = line("La viajera caminó largo rato por el sendero nevado. " * 4)
    contents = ["Prólogo", "Capítulo 1: Alba", "Epílogo"]
    body = (line("Mi novela", 1) + line("Contenido") + "".join(line(t, 1) for t in contents)
            + "".join(line(t, 1) + prose + line("Mi novela", 1) + prose for t in contents[:2])
            + line("CAPÍTULO 2:", 1) + line("Noche", 2) + prose + line("Epílogo", 1) + prose)
    styles = "".join(f'<w:style w:type="paragraph" w:styleId="Heading{n}"><w:name w:val="heading {n}"/><w:pPr>'
                     f'<w:outlineLvl w:val="{n - 1}"/></w:pPr></w:style>' for n in (1, 2))
    book = convert.analyze(_make_docx(TMP / "indice-escrito.docx", body, styles_xml=f"<w:styles {_W_DECL}>{styles}</w:styles>"))
    chapters = ["Prólogo", "Capítulo 1: Alba", "CAPÍTULO 2: Noche", "Epílogo"]
    assert [convert._plain(book.blocks[k]) for k in book.candidates] == chapters
    assert sum(convert._plain(b) in contents for b in book.blocks) == 6  # las líneas del índice siguen, como texto
    # tres capítulos con el mismo nombre y prosa debajo sí lo son
    long = line("La viajera caminó largo rato por el sendero nevado. " * 8)
    same = _make_docx(TMP / "mananas.docx", (line("Mañana", 1) + long) * 3 + line("Capítulo 1", 1) + long,
                      styles_xml=f"<w:styles {_W_DECL}>{styles}</w:styles>")
    assert len(convert.analyze(same).candidates) == 4
    ends = _make_docx(TMP / "acaba-en-titulo.docx", "".join(line(t, 1) + line("Breve.") for t in (
        "La torre", "Capítulo 1: Alba", "La torre")) + line("La torre", 1), styles_xml=f"<w:styles {_W_DECL}>{styles}</w:styles>")
    assert convert.analyze(ends).candidates  # el último bloque es uno de esos títulos: no se abría

    source = TMP / "indice-escrito.txt"
    source.write_text("Contenido\n\n" + "\n".join(contents) + "\n\n"
                      + "\n\n".join(f"{t}\n\nTexto largo de {t}." for t in contents), encoding="utf-8")
    book = convert.analyze(source)
    assert [(convert._plain(book.blocks[k]), book.blocks[k + 1].kind) for k in book.candidates] == [
        (t, "p") for t in contents]
    source = TMP / "indice-escrito.md"
    source.write_text("## Contenido\n\n" + "\n\n".join(f"## {t}" for t in contents) + "\n\n"
                      + "\n\n".join(f"## {t}\n\nTexto largo de {t}." for t in contents), encoding="utf-8")
    book, out = convert.analyze(source), TMP / "indice-escrito.epub"
    convert.write_epub(book, [(k, convert._plain(book.blocks[k])) for k in book.candidates], out)
    with zipfile.ZipFile(out) as z:
        assert sum(z.read(n).count(b"Alba</h") for n in z.namelist() if "/sec" in n) == 1


def test_word_written_by_the_app_keeps_its_chapters():
    """Un Word de la app, abierto otra vez: solo sus títulos con estilo lo son. Las líneas de un índice en negrita o
    centradas se tomaban por capítulos (102 pasaban a 126)."""
    B = convert.Block
    blocks = [B("p", 1, "<b>Prólogo ...... 5</b>", align="center"), B("p", 1, "<b>Capítulo 1 ...... 9</b>"),
              B("heading", 2, "Prólogo"), B("p", 2, "Texto."), B("heading", 3, "Capítulo 1"),
              B("p", 3, "<b>Capítulo 0, el de antes</b>"), B("p", 3, "Más.")]
    out = TMP / "de-la-app.docx"
    convert.write_docx(convert.Book("Libro", "", b"", blocks, [2, 4]), [(2, "Prólogo"), (4, "Capítulo 1")], out)
    again = convert.analyze(out)
    assert [convert._plain(again.blocks[k]) for k in again.candidates] == ["Prólogo", "Capítulo 1"]
    assert sum(b.kind == "heading" for b in again.blocks) == 2


def test_docx_charts_and_smartart_are_reported_as_missing():
    """Un gráfico o un SmartArt no trae imagen: el libro sale sin él, y el informe dice en qué página. Una imagen no avisa."""
    draw = lambda kind, inner="": (f'<w:p><w:r><w:drawing><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/{kind}">'
                                   f"{inner}</a:graphicData></a:graphic></w:drawing></w:r></w:p>")
    write = lambda text: f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"
    body = (write("Antes.") + draw("picture", '<a:blip r:embed="rId1"/>') + draw("chart") + '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'
            + draw("diagram") + draw("chart") + write("Después."))
    path = TMP / "graficos.docx"
    _make_docx(path, body, rels=[("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image", "media/a.jpg", "")],
               media=[("word/media/a.jpg", _sample_jpg())])
    book = convert.read_docx(path)
    assert [b.html if b.kind == "p" else b.kind for b in book.blocks] == ["Antes.", "image", "Después."]
    found = [(i.page, i.level) for i in convert.quality_report(book) if i.kind == "skipped"]
    assert found == [(1, "Grave"), (2, "Grave")], found


def test_docx_text_boxes_are_read_once_after_their_paragraph():
    """El texto de un cuadro de texto no se pierde ni sale dos veces, y la imagen de una forma tampoco."""
    write = lambda text: f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"
    box = f"<w:txbxContent>{write('Cartel de la posada.')}</w:txbxContent>"
    blip = '<w:drawing><a:blip r:embed="rId1"/></w:drawing>'
    shape = lambda now, old: f"<mc:AlternateContent><mc:Choice Requires='wps'>{now}</mc:Choice><mc:Fallback>{old}</mc:Fallback></mc:AlternateContent>"
    body = f"""{write('Antes.')}
      <w:p><w:r><w:t>Llegaron al pueblo.</w:t></w:r>
        <w:r>{shape(f"<w:drawing>{box}</w:drawing>", f"<w:pict><v:rect><v:textbox>{box}</v:textbox></v:rect></w:pict>")}</w:r></w:p>
      <w:p><w:r><w:pict><v:rect><v:textbox><w:txbxContent>{write('Nota antigua.')}</w:txbxContent></v:textbox></v:rect></w:pict></w:r></w:p>
      <w:p><w:r>{shape(blip, '<w:pict><v:shape><v:imagedata r:id="rId1"/></v:shape></w:pict>')}</w:r></w:p>
      {write('Después.')}"""
    body = body.replace("<w:p>", '<w:p xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" xmlns:v="urn:schemas-microsoft-com:vml">')
    path = TMP / "cuadros.docx"
    _make_docx(path, body, rels=[("rId1", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image", "media/a.jpg", "")],
               media=[("word/media/a.jpg", _sample_jpg())])
    book = convert.read_docx(path)
    assert [b.html if b.kind == "p" else b.kind for b in book.blocks] == [
        "Antes.", "Llegaron al pueblo.", "Cartel de la posada.", "Nota antigua.", "image", "Después."]
