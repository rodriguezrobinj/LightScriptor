import io
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
import pymupdf
from PIL import Image
from lnc.motor import convert

from tests.helpers import (
    epub_file,
    epub_text,
    faithful_chapters,
    jpeg,
    js,
    kadokawa_epub,
    make_novel,
    sigil_epub,
    time_ns,
    visible_window,
    wait_for,
    web_editor,
    with_chromium,
)

TMP = None


def minimal_faithful_epub(path, body, *, version="3.0", html_prefix="", nav="", chapter_id="c"):
    """Un capítulo sin dependencias para probar los parches del EPUB original."""
    namespace = f"xmlns:{html_prefix[:-1]}" if html_prefix else "xmlns"
    page = (f'<{html_prefix}html {namespace}="http://www.w3.org/1999/xhtml">'
            f'<{html_prefix}head><{html_prefix}title>Libro</{html_prefix}title></{html_prefix}head>'
            f'<{html_prefix}body>{body}</{html_prefix}body></{html_prefix}html>')
    nav_item = '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>' if nav else ""
    opf = (f'<package xmlns="http://www.idpf.org/2007/opf" version="{version}" unique-identifier="lnc-2">'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
           '<dc:identifier id="lnc-2">libro</dc:identifier><dc:title>Libro</dc:title><dc:language>es</dc:language>'
           f'</metadata><manifest><item id="{chapter_id}" href="c.xhtml" media-type="application/xhtml+xml"/>'
           f'{nav_item}</manifest><spine><itemref idref="{chapter_id}"/></spine></package>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml",
                   '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0"><rootfiles>'
                   '<rootfile full-path="book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        z.writestr("book.opf", opf)
        z.writestr("c.xhtml", page)
        if nav:
            z.writestr("nav.xhtml", '<html xmlns="http://www.w3.org/1999/xhtml" '
                       'xmlns:epub="http://www.idpf.org/2007/ops"><head><title>Índice</title></head>'
                       f'<body><nav epub:type="toc"><ol>{nav}</ol></nav></body></html>')
    return path


def test_sheet_shows_what_the_body_says_for_its_paragraphs():
    """Sangría y alineación puestas en el <body> o en un <div> (EPUB de editorial): la hoja no las dibujaba y el libro
    se veía distinto que en «EPUB». También en un párrafo nuevo; quitarlas en uno se escribe; sin tocar, nada cambia."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    from lnc.ventana import app

    src = minimal_faithful_epub(TMP / "cuerpo.epub", (
        '<h1>Uno</h1><p>Hereda.</p><p class="x">También.</p><p style="text-indent: 0; text-align: left">Lo suyo.</p>'
        '<div style="text-align: center; text-indent: 0"><h2 class="y">Parte</h2><p>Cartel.</p></div><p>Final.</p>'))
    with zipfile.ZipFile(src) as z:
        files = {n: z.read(n) for n in z.namelist()}
    files["c.xhtml"] = files["c.xhtml"].replace(b"<body>", b'<body class="todo">')
    files["e.css"] = b'@charset "UTF-8";\n.todo { text-align: justify; text-indent: 2em }'
    files["book.opf"] = files["book.opf"].replace(b"</manifest>", b'<item id="e" href="e.css" media-type="text/css"/></manifest>')
    with zipfile.ZipFile(src, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    root, window = visible_window()
    try:
        window.pdf = src
        window.show_book(convert.analyze(src))
        ed = app.TextEditor(window, "0", 0, len(window.book.blocks))
        sheet, loaded = ed.sheet, ed.sheet.content()

        def shown():
            out, block = {}, sheet.document().firstBlock()
            while block.isValid():
                f = block.blockFormat()
                out[block.text()] = (f.alignment().name, round(f.textIndent()))
                block = block.next()
            return out

        def at(n):
            cursor = QTextCursor(sheet.document().findBlockByNumber(n))
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            sheet.setTextCursor(cursor)
        first, changed = shown(), sheet.changed_blocks()
        at(1)
        pressed = sheet.is_justified(), sheet.has_indent(*ed.indent_rule())
        sheet.toggle_justify()
        ragged = shown()["Hereda."], sheet.content().split("\n\n")[1]
        sheet.undo()
        undone = shown() == first and sheet.content() == loaded
        at(6)  # el último, en el <body>
        QTest.keyClick(sheet, Qt.Key.Key_Return)
        QTest.keyClicks(sheet, "Nuevo")
        new = shown()["Nuevo"]
        at(5)
        centered = sheet.is_centered()
        sheet.toggle_center()
        left = shown()["Cartel."], sheet.content().split("\n\n")[5]
        window.text_editor = ed
        window.epub_style_var.set(app.EPUB_STYLE_APP)  # rehecho, el <body> del original ya no cuenta
        rebuilt = shown()["Final."][1]
        ed.win.done(0)
    finally:
        window.close()
    body, div = ("AlignJustify", 32), ("AlignHCenter", 0)
    assert first == {"Uno": body, "Hereda.": body, "También.": body, "Lo suyo.": ("AlignLeft", 0), "Parte": div,
                     "Cartel.": div, "Final.": body}, first
    assert not changed and pressed == (True, True), (changed, pressed)
    assert ragged == (("AlignLeft", 32), '<p style="text-align: left">Hereda.') and undone, (ragged, undone)
    assert new == body and centered, (new, centered)
    assert left == (("AlignLeft", 0), '<p style="text-align: left">Cartel.'), left
    assert rebuilt == 0, rebuilt


def write_minimal_faithful(book, path, **options):
    convert.write_epub(book, faithful_chapters(book), path, style=convert.ORIGINAL, title_cover=False,
                       **{"contents": False, **options})
    return path


def test_faithful_notes_declare_ops():
    src = minimal_faithful_epub(TMP / "sin-ops.epub", '<p>Texto.</p>')
    book = convert.analyze(src)
    book.blocks[-1].html += '<span class="nota">Una nota.</span>'
    for endnotes in (False, True):
        out = write_minimal_faithful(book, TMP / "con-nota.epub", endnotes=endnotes)
        page = ET.fromstring(epub_file(out, "c.xhtml"))
        ops = "{http://www.idpf.org/2007/ops}type"
        ref, = (e for e in page.iter() if e.get(ops) == "noteref")
        assert ref.get("href") == ("lnc/notas.xhtml" if endnotes else "") + "#lnc-nota1"
        if endnotes:
            page = ET.fromstring(epub_file(out, "lnc/notas.xhtml"))
        note, = (e for e in page.iter() if e.get("id") == "lnc-nota1")
        assert "Una nota." in "".join(note.itertext())


def test_faithful_center_keeps_single_quoted_style():
    src = minimal_faithful_epub(TMP / "style-simple.epub", "<p style='color: red'>Texto.</p>")
    book = convert.analyze(src)
    book.blocks[-1].align = "center"
    out = write_minimal_faithful(book, TMP / "centrado.epub")
    page = ET.fromstring(epub_file(out, "c.xhtml"))
    p, = page.findall(".//{http://www.w3.org/1999/xhtml}p")
    assert p.text == "Texto." and p.get("style") == "color: red; text-align: center; text-indent: 0"


def test_faithful_contents_reexport_has_unique_entries():
    src = minimal_faithful_epub(TMP / "sin-contenido.epub", "<h1>Capítulo</h1><p>Texto.</p>", chapter_id="lnc-1")
    first = write_minimal_faithful(convert.analyze(src), TMP / "primer-contenido.epub", contents=True)
    second = write_minimal_faithful(convert.analyze(first), TMP / "segundo-contenido.epub",
                                    contents=True, toc_title="Índice revisado")
    ns = "{http://www.idpf.org/2007/opf}"
    with zipfile.ZipFile(src) as original, zipfile.ZipFile(second) as z:
        assert len(z.namelist()) == len(set(z.namelist()))
        opf = ET.fromstring(z.read("book.opf"))
        items = opf.findall(f"{ns}manifest/{ns}item")
        hrefs = [item.get("href") for item in items]
        ids = [item.get("id") for item in items]
        all_ids = [e.get("id") for e in opf.iter() if e.get("id")]
        assert len(all_ids) == len(set(all_ids)) and len(hrefs) == len(set(hrefs))
        refs = [item.get("idref") for item in opf.findall(f"{ns}spine/{ns}itemref")]
        assert len(refs) == len(set(refs)) and set(refs) <= set(ids)
        assert z.read("c.xhtml") == original.read("c.xhtml")
        contents = [z.read(path).decode() for path in hrefs if path.startswith("lnc/") and path.endswith(".xhtml")]
        updated, = (page for page in contents if "Índice revisado" in page)
        assert ">Capítulo</a>" in updated and 'href="contenido.xhtml"' not in updated


def test_faithful_reads_and_patches_prefixed_xhtml():
    src = minimal_faithful_epub(TMP / "x-prefijo.epub", "<!-- </x:body> --><x:p>Texto.</x:p>", html_prefix="x:")
    book = convert.analyze(src)
    assert book.blocks[-1].html == "Texto."
    book.blocks[-1].html = "Texto editado."
    out = write_minimal_faithful(book, TMP / "x-editado.epub")
    page = ET.fromstring(epub_file(out, "c.xhtml"))
    assert page.findtext(".//{http://www.w3.org/1999/xhtml}p") == "Texto editado."
    convert.write_epub(book, faithful_chapters(book), out, style="Moderno")  # el estilo elegido también llega
    page = ET.fromstring(epub_file(out, "c.xhtml"))
    assert page.find("{http://www.w3.org/1999/xhtml}head/{http://www.w3.org/1999/xhtml}link") is not None


def test_faithful_preserves_inline_svg_between_paragraphs():
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20">\n<circle r="7"/>\n</svg>'
    src = minimal_faithful_epub(TMP / "dibujo.epub", f"<p>Uno.</p>{svg}<p>Dos.</p>")
    book = convert.analyze(src)
    unchanged = write_minimal_faithful(book, TMP / "dibujo-intacto.epub")
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(unchanged) as b:
        assert {n: a.read(n) for n in a.namelist()} == {n: b.read(n) for n in b.namelist()}
    book.blocks[-1].html = "Dos revisado."
    out = write_minimal_faithful(book, TMP / "dibujo-editado.epub")
    assert f"<p>Uno.</p>{svg}<p>Dos revisado.</p>" in epub_file(out, "c.xhtml")


def test_faithful_move_and_copy_keep_only_original_ids():
    src = minimal_faithful_epub(TMP / "anclas.epub",
                                "<p id='afuera'>Uno <i id='dentro'>aquí</i>.</p><p>Dos.</p>")
    book = convert.analyze(src)
    convert.move_section(book, 1, 2, 3)
    line = convert.section_text(book, 2, 3)
    convert.edit_section(book, 2, 3, f"{line}\n\n{line}", exact=True)
    out = write_minimal_faithful(book, TMP / "anclas-movidas.epub")
    page = ET.fromstring(epub_file(out, "c.xhtml"))
    paragraphs = page.findall(".//{http://www.w3.org/1999/xhtml}p")
    assert ["".join(p.itertext()) for p in paragraphs] == ["Dos.", "Uno aquí.", "Uno aquí."]
    assert [(p.get("id"), [e.get("id") for e in p]) for p in paragraphs] == [
        (None, []), ("afuera", ["dentro"]), (None, [None])]


def test_faithful_body_unlinks_deleted_anchor():
    src = minimal_faithful_epub(TMP / "enlace-local.epub",
                                '<p id="borrar">Fuera.</p><p><a href="#borrar"><i>Referencia</i></a> '
                                '<a href="#seguir">Vigente</a><span id="seguir">.</span></p>')
    book = convert.analyze(src)
    convert.edit_section(book, 1, 2, "", exact=True)
    out = write_minimal_faithful(book, TMP / "enlace-sin-destino.epub")
    page = ET.fromstring(epub_file(out, "c.xhtml"))
    ns = "{http://www.w3.org/1999/xhtml}"
    p, = page.findall(f".//{ns}p")
    assert "".join(p.itertext()) == "Referencia Vigente."
    assert [a.get("href") for a in p.findall(f"{ns}a")] == ["#seguir"]
    assert p.findtext(f"{ns}i") == "Referencia"


def test_faithful_index_keeps_percent_encoded_anchor():
    """También con una consulta en el enlace: con «c.xhtml?v=1» el archivo se quedaba sin su nombre en el índice."""
    for query in ("", "?v=1"):
        src = minimal_faithful_epub(TMP / "indice-codificado.epub",
                                    '<h1>Capítulo</h1><p id="niño">* * *</p><p>Texto.</p>',
                                    nav=f'<li><a href="c.xhtml{query}">Capítulo</a><ol>'
                                        f'<li><a href="c.xhtml{query}#ni%C3%B1o">Subtítulo</a></li></ol></li>')
        book = convert.analyze(src)
        subtitle = next(b for b in book.blocks if b.kind == "break").title
        book.blocks[-1].html = "Texto editado."
        out = write_minimal_faithful(book, TMP / "indice-conservado.epub")
        page = ET.fromstring(epub_file(out, "nav.xhtml"))
        links = [(a.get("href"), a.text) for a in page.findall(".//{http://www.w3.org/1999/xhtml}a")]
        assert (subtitle, links) == ("Subtítulo", [(f"c.xhtml{query}", "Capítulo"), (f"c.xhtml{query}#ni%C3%B1o", "Subtítulo")])


def test_faithful_rename_keeps_epub2_metadata():
    src = minimal_faithful_epub(TMP / "titulo-epub2.epub", "<p>Texto.</p>", version="2.0")
    book = convert.analyze(src)
    book.title, book.author = "Otro título", "Una autora"
    out = write_minimal_faithful(book, TMP / "renombrado-epub2.epub")
    opf = ET.fromstring(epub_file(out, "book.opf"))
    ns = "{http://www.idpf.org/2007/opf}"
    dc = "{http://purl.org/dc/elements/1.1/}"
    metadata = opf.find(f"{ns}metadata")
    assert opf.get("version") == "2.0" and metadata.findtext(f"{dc}title") == "Otro título"
    assert all(meta.get("property") is None for meta in metadata.findall(f"{ns}meta"))
    creator = metadata.find(f"{dc}creator")
    assert creator.text == "Una autora" and creator.get(f"{ns}role") == "aut"


def test_faithful_tables_group_new_rows_and_keep_source_anchors():
    """Las filas nuevas se agrupan y las que conservan su origen llevan el ancla a la celda."""
    src = sigil_epub(TMP / "sigil-tablas.epub")
    book = convert.analyze(src)
    existing = next(k for k, b in enumerate(book.blocks) if b.html == "Quinto párrafo.")
    origin = book.blocks[existing].src
    convert.edit_section(book, existing, existing + 1, "<tabla>Valor | 10", exact=True)
    assert book.blocks[existing].src == origin
    convert.edit_section(book, existing + 1, existing + 1, "<tabla>Otro | 20\n<tabla cabecera juego>Fin | 30", exact=True)
    # Las filas quedan seguidas en el libro aunque sus archivos sean distintos.
    start = existing - 1
    assert book.blocks[start].kind == "heading" and book.blocks[start - 1].src[0] != origin[0]
    convert.edit_section(book, start, existing, "", exact=True)
    convert.edit_section(book, start, start, "<tabla cabecera cebra>Campo | Valor\n<tabla>Nivel | 5\n<tabla>Fuerza | 8",
                         exact=True)
    out = TMP / "sigil-tablas-editadas.epub"
    convert.write_epub(book, faithful_chapters(book), out, style=convert.ORIGINAL, contents=False, stamp=True)
    ns = {"h": "http://www.w3.org/1999/xhtml"}
    page = ET.fromstring(epub_file(out, "OEBPS/Text/capitulo01.xhtml"))
    table, = page.findall(".//h:table", ns)
    head = table.find("h:thead/h:tr", ns)
    first, second = table.findall("h:tbody/h:tr", ns)
    assert table.attrib == {"class": "tabla cebra", "data-lnc": str(start)}
    assert head[0].text == "Campo" and first.get("data-lnc") == str(start + 1)
    assert second.attrib == {"class": "par", "data-lnc": str(start + 2)}
    page = ET.fromstring(epub_file(out, "OEBPS/Text/capitulo02.xhtml", marks=True))
    table, game = page.findall(".//h:table", ns)
    row, new = table.findall("h:tbody/h:tr", ns)
    mark = row[0].find("h:span", ns)
    assert mark is not None and mark.get("id") == "pg9" and mark.tail == "Valor"
    assert new[0].text == "Otro" and game.find("h:thead/h:tr/h:th", ns).text == "Fin"
    assert not page.findall(".//h:p", ns)
    css = epub_file(out, "OEBPS/lnc/estilo.css")
    assert "table.tabla.compacta" in css and "table.tabla.cebra tr.par" in css and "table.tabla.juego" in css
    assert not convert.check_epub(out), convert.check_epub(out)


def test_faithful_table_rowspan_keeps_the_anchor_on_its_own_row():
    src = sigil_epub(TMP / "sigil-tabla-alta.epub")
    book = convert.analyze(src)
    k = next(k for k, b in enumerate(book.blocks) if b.html == "Quinto párrafo.")
    convert.edit_section(book, k, k, "<tabla alto-2>A | B", exact=True)
    convert.edit_section(book, k + 1, k + 2, "<tabla>C", exact=True)
    out = TMP / "sigil-tabla-alta-editada.epub"
    convert.write_epub(book, faithful_chapters(book), out, style=convert.ORIGINAL, contents=False)
    ns = {"h": "http://www.w3.org/1999/xhtml"}
    root = ET.fromstring(epub_file(out, "OEBPS/Text/capitulo02.xhtml", marks=True))
    first, second = root.findall(".//h:table/h:tbody/h:tr", ns)
    assert [(cell.text, cell.get("rowspan")) for cell in first] == [("A", "2"), ("B", None)]
    assert len(second) == 1
    mark = second[0].find("h:span", ns)
    assert mark is not None and mark.get("id") == "pg9" and mark.tail == "C"
    assert not convert.check_epub(out), convert.check_epub(out)


def test_faithful_table_in_a_list_item_and_marks_with_their_namespace():
    """Una fila que era un <li> va dentro de un <li> (un <ul> solo admite <li>), y la marca de página que se lleva a
    la celda conserva el xmlns de su elemento: sin él, el XHTML no se podía leer."""
    src = sigil_epub(TMP / "sigil-tabla-lista.epub")
    with zipfile.ZipFile(src) as z:
        files = {n: z.read(n) for n in z.namelist()}
    page = files["OEBPS/Text/capitulo02.xhtml"].decode()
    page = page.replace('<p><span epub:type="pagebreak" id="pg9" title="9"></span>Quinto párrafo.</p>',
                        '<ul><li>Uno</li><li>Dos</li></ul>\n'
                        '  <p xmlns:y="urn:y"><span y:kind="page" id="pg7"></span>Sexto.</p>')
    files["OEBPS/Text/capitulo02.xhtml"] = page.encode()
    with zipfile.ZipFile(src, "w") as z:
        for n, data in files.items():
            z.writestr(n, data, compress_type=zipfile.ZIP_STORED if n == "mimetype" else zipfile.ZIP_DEFLATED)
    book = convert.analyze(src)
    one = next(k for k, b in enumerate(book.blocks) if b.html == "Uno")
    sixth = next(k for k, b in enumerate(book.blocks) if b.html == "Sexto.")
    convert.edit_section(book, one, one + 1, "<tabla>Uno | 1", exact=True)
    convert.edit_section(book, sixth, sixth + 1, "<tabla>Sexto | 6", exact=True)
    out = TMP / "sigil-tabla-lista-editada.epub"
    convert.write_epub(book, faithful_chapters(book), out, style=convert.ORIGINAL, contents=False)
    text = epub_file(out, "OEBPS/Text/capitulo02.xhtml")
    ns = {"h": "http://www.w3.org/1999/xhtml"}
    root = ET.fromstring(text)  # sin el xmlns:y en la celda, falla aquí
    items = root.findall(".//h:ul/h:li", ns)
    assert len(items) == 2 and items[0].find("h:table", ns) is not None, text
    assert not root.findall(".//h:ul/h:table", ns)
    mark = next(e for e in root.iter() if e.get("id") == "pg7")
    assert mark.get("{urn:y}kind") == "page"
    assert not convert.check_epub(out), convert.check_epub(out)


def test_faithful_index_drops_links_to_removed_anchors():
    """Un párrafo borrado en el editor se lleva su marca de página (<span epub:type="pagebreak" id="pg9">): su
    entrada de la lista de páginas del nav se quita, y la de un subtítulo borrado también (y su lista, vacía). Antes quedaban como
    enlaces rotos (check_epub, Eminence 7: 26). Las demás entradas siguen."""
    src = sigil_epub(TMP / "Sigil paginas.epub")
    with zipfile.ZipFile(src) as z:
        files = {n: z.read(n) for n in z.namelist()}
    nav = files["OEBPS/Text/nav.xhtml"].decode()
    nav = nav.replace("</body>", '<nav epub:type="page-list" hidden=""><ol><li><a href="capitulo02.xhtml#pg9">9</a>'
                                 '</li><li><a href="capitulo01.xhtml#encabezado">1</a></li></ol></nav>\n</body>')
    files["OEBPS/Text/nav.xhtml"] = nav.encode()
    with zipfile.ZipFile(src, "w") as z:
        for n, data in files.items():
            z.writestr(n, data, compress_type=zipfile.ZIP_STORED if n == "mimetype" else zipfile.ZIP_DEFLATED)
    book = convert.analyze(src)
    k = next(n for n, b in enumerate(book.blocks) if "Quinto" in b.html)
    convert.edit_section(book, k, k + 1, "")
    h = next(n for n, b in enumerate(book.blocks) if b.kind == "heading" and "Parte uno" in b.html)
    convert.edit_section(book, h, h + 1, "")
    out = TMP / "Sigil paginas (LNC).epub"
    chapters = [(c, book.blocks[c].title) for c in book.candidates if book.blocks[c].kind == "heading"]
    convert.write_epub(book, chapters, out, style=convert.ORIGINAL, typography=False, contents=False,
                       separator="Imagen del original")
    written = epub_file(out, "OEBPS/Text/nav.xhtml")
    problems = [p for p in convert.check_epub(out) if "enlace roto" in p]
    assert not problems, problems
    assert not re.search(r"<ol>\s*</ol>", written), written  # sin entradas, sin su lista
    assert "#pg9" not in written and "#p1" not in written, written
    assert 'href="capitulo01.xhtml#encabezado">1<' in written and 'href="capitulo02.xhtml">Capítulo 2' in written, written


def test_faithful_epub_pages_without_index_entry_continue_their_chapter():
    """Un EPUB japonés de Kadokawa (陰の実力者になりたくて！ 07): cada página es un archivo con el nombre del libro
    como <title>, y salían 44 «capítulos» con ese nombre. Los del índice son los capítulos (con su nombre) y la
    página siguiente, sin entrada ni título propio, es su texto. El dibujo repetido (区切り) es un separador, no una
    ilustración. El EPUB que sale lo deja todo en su sitio."""
    src = kadokawa_epub(TMP / "Kadokawa.epub")
    book = convert.analyze(src)
    titles = [book.blocks[c].title for c in book.candidates]
    kinds = [b.kind for b in book.blocks]
    out = TMP / "Kadokawa (LNC).epub"
    convert.write_epub(book, [(c, book.blocks[c].title) for c in book.candidates], out, style=convert.ORIGINAL,
                       separator="Imagen del original", typography=False, contents=False)
    assert titles == ["序章 春", "一章 夏"], titles
    assert kinds.count("break") == 3 and kinds.count("image") == 2, kinds
    assert book.candidates[1] > kinds.index("break"), book.candidates  # el texto de p-002 va en el primer capítulo
    assert not convert.check_epub(out), convert.check_epub(out)
    assert epub_file(out, "item/xhtml/p-002.xhtml").count("kugiri.jpg") == 2
    # en vertical (de derecha a izquierda): sale en horizontal, con las páginas de izquierda a derecha y el
    # separador (una raya vertical) girado; sin la opción, como el original
    with zipfile.ZipFile(out) as z:
        opf, css = z.read("item/standard.opf").decode(), z.read("item/lnc/estilo.css").decode()
        cut = pymupdf.Pixmap(z.read("item/image/kugiri.jpg"))
    kept = TMP / "Kadokawa vertical.epub"
    convert.write_epub(book, [(c, book.blocks[c].title) for c in book.candidates], kept, style=convert.ORIGINAL,
                       separator="Imagen del original", typography=False, contents=False, horizontal=False)
    with zipfile.ZipFile(kept) as z:
        vertical_opf = z.read("item/standard.opf").decode()
    assert book.vertical and 'page-progression-direction="ltr"' in opf and "horizontal-tb" in css, opf
    assert cut.width > cut.height, (cut.width, cut.height)
    assert 'page-progression-direction="rtl"' in vertical_opf, vertical_opf


def kadokawa_fixed_epub(path):
    """kadokawa_epub con su primera página de maquetación fija: la ilustración en un <svg width="100%"> con viewBox
    y un viewport de 1441×2048."""
    src = kadokawa_epub(path.with_name(path.stem + " base.epub"))
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" version="1.1" xmlns:xlink="http://www.w3.org/1999/xlink" '
           'width="100%" height="100%" viewBox="0 0 1441 2048"><image width="1441" height="2048" '
           'xlink:href="../image/t1.jpg"/></svg>')
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(path, "w") as out:
        for info in z.infolist():
            data = z.read(info)
            if info.filename.endswith("p-001.xhtml"):
                data = re.sub(rb"<p><img[^>]*/></p>", svg.encode(), data).replace(
                    b"</head>", b'<meta name="viewport" content="width=1441, height=2048"/></head>')
            out.writestr(info, data)
    return path


def test_window_fixed_layout_epub_preview_matches_original_and_device():
    """Re Zero 1 (Kadokawa): la sección que empieza en la primera página del EPUB perdía esa página en la vista
    previa (se saltaba como si fuera la portada de la app) y el original iba una página por detrás; y la página de
    maquetación fija salía a su tamaño (716×1024, la ilustración pequeña en una esquina), no en la pantalla del
    celular. Ahora la primera página es la ilustración, el original la acompaña y se ve encajada en el celular."""
    from lnc.ventana import app
    from PySide6.QtGui import QColor
    root, window = visible_window()
    window.pdf = kadokawa_fixed_epub(TMP / "Kadokawa movil.epub")
    window.device_var.set("Móvil")
    window.show_book(convert.analyze(window.pdf))
    window.tree.selection_set("0")
    root.update()
    first = window.epub_load(0)
    pictured = bool(first.get_image_info()) and not first.get_text().strip()
    shot = window.device_image(first, False)
    width, height = app.DEVICES["Móvil"]
    middle = QColor(shot.pixel(shot.width() // 2, shot.height() // 2)).lightness()
    pages = [(window.epub_page, window.pdf_page)]
    while window.epub_page < window.epub_pages - 1:
        window.epub_step(1)
        pages.append((window.epub_page, window.pdf_page))
    window.close()
    assert pictured, first.get_text()
    assert abs(shot.width() / shot.height() - width / height) < 0.02, (shot.width(), shot.height())
    assert middle < 100, middle  # la ilustración (gris oscuro) llena el centro, no una esquina
    assert pages[0] == (0, 0) and pages[1][1] == 1, pages


def test_window_epub_illustration_preview_skips_app_cover():
    """Ilustración de un libro leído de un EPUB: la vista previa la escribe sin el EPUB de origen (portada de la app
    en cover.xhtml) y solo saltaba la portada de la copia fiel (lnc/portada.xhtml): salía «1/2», la portada antes de
    la ilustración. Ahora es «1/1», la ilustración."""
    root, window = visible_window()
    window.pdf = kadokawa_epub(TMP / "Kadokawa ilustración.epub")
    window.show_book(convert.analyze(window.pdf))
    image = next(str(n) for n, b in enumerate(window.book.blocks) if b.kind == "image" and window.tree.exists(str(n)))
    window.tree.selection_set(image)
    root.update()
    pages = window.epub_pages
    first = window.epub_load(0)
    text = first.get_text().strip()
    pictured = bool(first.get_image_info()) and not text
    window.close()
    assert pages == 1 and pictured, (pages, text)


def test_editor_original_marks_japanese_paragraphs():
    """«Editar texto…» de un EPUB japonés (陰の実力者 07): el panel Original no recuadraba uno de cada cuatro
    párrafos. Sin espacios, el párrafo entero era una «palabra» y search_for no la halla si cruza de línea; con
    el furigana en línea («溢あふれ») igual. Ahora se recuadra entero, en todas sus líneas; «「ん？」», que sale
    en cualquier página, ya no lleva el párrafo a otra."""
    from lnc.ventana import app
    long = "体の中の血が<ruby>全<rt>すべ</rt></ruby>て<ruby>溢<rt>あふ</rt></ruby>れてしまったような錯覚に陥る。" * 6
    src = kadokawa_epub(TMP / "Kadokawa largo base.epub")
    out = TMP / "Kadokawa largo.epub"
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(out, "w") as copy:
        for info in z.infolist():
            data = z.read(info)
            if info.filename.endswith("p-004.xhtml"):
                data = re.sub(rb"<p>.*</p>", f"<p>「ん？」</p><p>{long}</p><p>次の段落はここから。</p>".encode(), data)
            copy.writestr(info, data)
    book = convert.analyze(out)
    with convert.open_pdf(out) as doc:
        k = next(k for k, b in enumerate(book.blocks) if "錯覚" in b.html)
        page = app._epub_block_page(book, doc, k - 1)  # «「ん？」»: la página del párrafo largo que le sigue
        box = app.TextEditor.find_box(doc[page], book.blocks[k])
        line = doc[page].search_for("次の段落")[0].height
    assert box is not None and box.height > 3 * line, (box, line)


def test_window_original_page_with_a_sentence_of_the_next_chapter_goes_to_its_own():
    """Re:Zero 1 (EPUB japonés): con el capítulo 1 elegido, ◀ del original a una página del prólogo con una frase
    que también está en el capítulo 1 dejaba la fila en el capítulo 1 y el EPUB en su final. Un párrafo solo cuenta
    en las páginas de su archivo: la fila pasa al prólogo."""
    src = kadokawa_epub(TMP / "Kadokawa frase base.epub")
    out = TMP / "Kadokawa frase.epub"
    same = "<p>同じ一文がどちらの章にも出てくる。</p>"
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(out, "w") as copy:
        for info in z.infolist():
            data = z.read(info)
            if info.filename.endswith(("p-002.xhtml", "p-004.xhtml")):
                data = data.replace(b'<div class="main">', b'<div class="main">' + same.encode())
            copy.writestr(info, data)
    root, window = visible_window()
    window.pdf = out
    window.show_book(convert.analyze(out))
    blocks = window.book.blocks
    second = str(window.book.candidates[1])
    window.tree.selection_set(second)
    root.update()
    page = next(b.page - 1 for b in blocks if b.src and b.src[0].endswith("p-002.xhtml"))  # texto del prólogo
    window.pdf_page = page
    window.follow_original()
    chosen = window.tree.selection()[0]
    window.close()
    assert chosen == str(window.book.candidates[0]), (chosen, page)


def test_window_repeated_paragraph_in_a_file_keeps_original_and_epub_together():
    """Re:Zero 1, 奥付: «Ｒｅ：ゼロ…１» abre la sección y vuelve a salir en su 2.ª página. Esa página del original
    llevaba el EPUB a su página 1 (se tomaba la primera aparición) y la página del EPUB que la tiene empezaba en el
    párrafo de después. Cada aparición cuenta en su sitio."""
    src = kadokawa_epub(TMP / "Kadokawa repetido base.epub")
    out = TMP / "Kadokawa repetido.epub"
    same = "<p>同じ題名がもう一度ここに出てくる</p>"
    filler = [f"<p>{n}番目の段落はこのページを埋めるための長い文章です。</p>" for n in range(60)]
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(out, "w") as copy:
        for info in z.infolist():
            data = z.read(info)
            if info.filename.endswith("p-004.xhtml"):
                # 21 párrafos llenan la página: la repetición abre la siguiente
                data = re.sub(rb"<p>.*</p>", (same + "".join(filler[:21]) + same + "".join(filler[21:])).encode(), data)
            copy.writestr(info, data)
    from lnc.ventana import app
    root, window = visible_window()
    window.pdf = out
    window.show_book(convert.analyze(out))
    blocks = window.book.blocks
    first, second = [k for k, b in enumerate(blocks) if "同じ題名" in b.html]
    window.tree.selection_set(str(window.book.candidates[1]))
    root.update()
    key = app._match_key(convert._plain(blocks[second]))
    pages = [n for n in range(window.pdf_doc.page_count) if key in app._match_key(window.pdf_doc[n].get_text())]
    at = window.block_at_original(pages[-1])
    firsts = window.epub_firsts()
    window.close()
    assert len(pages) == 2 and at == second, (at, first, second, pages)
    assert second in firsts or any(a < second < b for a, b in zip(firsts, firsts[1:])), firsts
    assert sorted(firsts) == firsts and firsts.count(first) <= 1, firsts


def test_translated_japanese_epub_keeps_original_page():
    """陰の実力者 07: traducido del japonés, el original (en japonés) ya no tenía el texto de los párrafos y el
    editor y las vistas previas iban a la primera página del archivo. Se busca el texto que se leyó (Block.orig)."""
    src = kadokawa_epub(TMP / "Kadokawa traducido base.epub")
    out = TMP / "Kadokawa traducido.epub"
    filler = [f"<p>{n}番目の段落はこのページを埋めるための長い文章です。</p>" for n in range(60)]
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(out, "w") as copy:
        for info in z.infolist():
            data = z.read(info)
            if info.filename.endswith("p-004.xhtml"):
                data = re.sub(rb"<p>.*</p>", "".join(filler).encode(), data)
            copy.writestr(info, data)
    from lnc.ventana import app
    root, window = visible_window()
    window.pdf = out
    book = convert.analyze(out)
    k = next(k for k, b in enumerate(book.blocks) if "40番目" in b.html)
    start = max(c for c in book.candidates if c <= k)
    end = next((c for c in book.candidates if c > k), len(book.blocks))
    lines = convert.section_text(book, start, end).split("\n\n")
    convert.edit_section(book, start, end, "\n\n".join(
        f"Párrafo {n} traducido al español." if "番目" in line else line for n, line in enumerate(lines)))
    window.show_book(book)
    window.tree.selection_set(str(start))
    root.update()
    doc = window.pdf_doc
    page = next(n for n in range(doc.page_count) if "40番目" in doc[n].get_text())
    found = app._epub_block_page(book, doc, k)
    box = app.TextEditor.find_box(doc[page], book.blocks[k])
    at = window.block_at_original(page)
    window.close()
    assert "español" in book.blocks[k].html and found == page, (found, page)
    assert box is not None
    assert at is not None and start < at <= k and "español" in book.blocks[at].html, at


def test_fixed_layout_illustration_fills_its_original_page():
    """Página de maquetación fija (Kadokawa): la ilustración es un <svg width="100%" height="100%"> con su viewBox.
    En la vista «Original» MuPDF la dibujaba pequeña en la esquina de arriba de una página grande; ahora la llena."""
    fixed = kadokawa_fixed_epub(TMP / "Kadokawa fija con svg.epub")
    with convert.open_pdf(fixed) as doc:
        page = doc[0].rect
        box = pymupdf.Rect(doc[0].get_image_info()[0]["bbox"])
    assert box.width > 0.9 * page.width and box.height > 0.9 * page.height, (box, page)


def test_faithful_single_quoted_attributes_are_tags():
    """Un EPUB con atributos entre comillas simples (<p class='no-indent'>, válidos en XHTML): el editor enseñaba la
    etiqueta como texto, la escrita a mano en «Código HTML» tampoco valía y write_epub fallaba (TypeError) con un
    párrafo así. Ahora se leen como las de comillas dobles; lo no tocado sigue igual en el EPUB."""
    from lnc.editor import editor
    src = sigil_epub(TMP / "Sigil comillas base.epub")
    quoted = TMP / "Sigil comillas.epub"
    with zipfile.ZipFile(src) as zi, zipfile.ZipFile(quoted, "w") as zo:
        for info in zi.infolist():
            data = zi.read(info)
            if info.filename.endswith("capitulo01.xhtml"):
                data = re.sub(rb'<(p|i|span) class="([^"]*)"', rb"<\1 class='\2'", data)
            zo.writestr(info, data)
    book = convert.analyze(quoted)
    k = next(n for n, b in enumerate(book.blocks) if b.src and b.src[0].endswith("capitulo01.xhtml")
             and b.opening.startswith("<p class"))
    end = next(c for c in book.candidates if c > k)
    lines = convert.section_text(book, k, end).split("\n\n")
    out = TMP / "Sigil comillas (LNC).epub"
    convert.write_epub(book, [(c, book.blocks[c].title) for c in book.candidates], out, style=convert.ORIGINAL)
    with zipfile.ZipFile(quoted) as z:
        before = z.read("OEBPS/Text/capitulo01.xhtml")
    with zipfile.ZipFile(out) as z:
        after = z.read("OEBPS/Text/capitulo01.xhtml")
    plain = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1"), convert.Block("p", 1, "Hola.")], [0])
    plain.blocks[1].opening = "<p class='x'>"
    convert.write_epub(plain, [(0, "Capítulo 1")], TMP / "comillas simples.epub")
    with zipfile.ZipFile(TMP / "comillas simples.epub") as z:
        written = "".join(z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith(".xhtml"))
    assert book.blocks[k].opening == '<p class="no-indent">', book.blocks[k].opening
    assert not any("class='" in line for line in lines), lines[:3]
    assert editor.from_code("<p><span class='nota'>hola</span></p>") == "[Nota: hola]"
    assert after == before  # sin tocar nada, el archivo sale igual
    assert re.search(r'<p class="x">(<span[^>]*></span>)?Hola\.</p>', written), written[-300:]
    assert editor.NOTE.search("Texto [Nota: del arco [Arco 2] aquí] fin")[0].endswith("aquí]")


def test_faithful_ribbon_list_frame_and_center_reach_the_epub():
    """EPUB de entrada: lista, recuadro o centrado puestos con la cinta en un párrafo que ya estaba se veían en el
    editor, pero el EPUB salía con el elemento de siempre (<p>): se perdían. Ahora la lista es una sola <ul> con sus
    <li> (conservan la clase del párrafo), y el recuadro y el centrado van en su style."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    src = sigil_epub(TMP / "Sigil cinta.epub")
    root, window = visible_window()
    window.pdf = src
    window.show_book(convert.analyze(src))
    k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
    try:
        ed = app.TextEditor(window, str(k), *window.section_bounds(k))
        sheet, doc = ed.sheet, ed.sheet.document()

        def at(text):
            block = doc.firstBlock()
            while not block.text().startswith(text):
                block = block.next()
            return block
        cursor = QTextCursor(at("Las leyendas"))
        cursor.setPosition(at("Segundo").position(), QTextCursor.MoveMode.KeepAnchor)
        sheet.setTextCursor(cursor)
        sheet.set_list("decimal")
        sheet.setTextCursor(QTextCursor(at("— ¡")))
        sheet.set_frame("")
        sheet.setTextCursor(QTextCursor(at("Tercero")))
        sheet.set_align("center")
        ed.save()
        out = TMP / "Sigil cinta (LNC).epub"
        convert.write_epub(window.book, [(c, window.book.blocks[c].title) for c in window.book.candidates], out,
                           style=convert.ORIGINAL)
    finally:
        window.close()
    with zipfile.ZipFile(out) as z:
        body = z.read("OEBPS/Text/capitulo01.xhtml").decode()
    with zipfile.ZipFile(src) as z:
        before = z.read("OEBPS/Text/capitulo01.xhtml").decode()
    lists = re.findall(r'<ol class="lista" style="list-style-type: decimal">(.*?)</ol>', body, re.S)
    assert len(lists) == 1 and lists[0].count("<li") == 2 and '<li class="no-indent">' in lists[0], body
    assert "lnc-lista" not in body
    assert re.search(r'<p style="[^"]*border[^"]*">— ¡', body), body
    assert re.search(r'<p style="text-align: center; text-indent: 0">Tercero', body), body
    assert "<h3>Subparte</h3>" in body and "<h3>Subparte</h3>" in before  # lo no tocado, igual


def test_faithful_keeps_the_apps_svg_separator_icon():
    """Un EPUB hecho por la app con «Icono propio» lleva cada separador como <p class="brk"><svg …></svg></p>: al
    abrirlo no era un bloque (un dibujo sin imagen que leer) y al guardarlo otra vez el separador salía vacío. Ahora
    es un separador: se conserva tal cual y otra opción de separador lo cambia entero."""
    svg = ('<p class="brk"><svg class="brk-icono" width="0.74em" height="1.3em" role="img" aria-label="* * *" '
           'xmlns="http://www.w3.org/2000/svg" viewBox="0 0 73 128"><path fill="currentColor" d="M31 0L35 4.5Z"/>'
           '</svg></p>')
    src = sigil_epub(TMP / "Sigil icono base.epub")
    iconed = TMP / "Sigil icono.epub"
    with zipfile.ZipFile(src) as zi, zipfile.ZipFile(iconed, "w") as zo:
        for info in zi.infolist():
            data = zi.read(info)
            if info.filename.endswith("capitulo01.xhtml"):
                data = data.replace('<p class="text align-center"><b>※ ・ ※ ・ ※</b></p>'.encode(), svg.encode())
                assert svg.encode() in data
            zo.writestr(info, data)
    book = convert.analyze(iconed)
    breaks = [b for b in book.blocks if b.kind == "break" and b.src and b.src[0].endswith("capitulo01.xhtml")]
    chapters = [(c, book.blocks[c].title) for c in book.candidates]
    same, star = TMP / "Sigil icono (igual).epub", TMP / "Sigil icono (estrellas).epub"
    convert.write_epub(book, chapters, same, style=convert.ORIGINAL)
    convert.write_epub(book, chapters, star, style=convert.ORIGINAL, separator="✦ ✦ ✦")
    with zipfile.ZipFile(iconed) as z:
        before = z.read("OEBPS/Text/capitulo01.xhtml")
    with zipfile.ZipFile(same) as z:
        kept = z.read("OEBPS/Text/capitulo01.xhtml")
    with zipfile.ZipFile(star) as z:
        changed = z.read("OEBPS/Text/capitulo01.xhtml").decode()
    assert len(breaks) == 1 and not convert.is_rule(breaks[0]), breaks
    assert kept == before
    assert "✦ ✦ ✦" in changed and "brk-icono" not in changed and '<p class="brk"><p' not in changed, changed


def test_faithful_preview_of_a_section_is_light():
    """Vista previa de una sección de un EPUB: sin las imágenes del resto del libro (copiaba 14 MB en cada fila) y,
    si empieza a mitad de archivo, sin las líneas en blanco de lo quitado delante (salía una página en blanco)."""
    src = kadokawa_epub(TMP / "Kadokawa vista.epub")
    book = convert.analyze(src)
    k = next(n for n, b in enumerate(book.blocks) if b.kind == "break" and b.src[0].endswith("p-002.xhtml"))
    end = book.candidates[1]
    part = convert.Book(book.title, "", book.cover, book.blocks[k:end], [], origin=book.origin, vertical=book.vertical)
    out = TMP / "Kadokawa vista (LNC).epub"
    convert.write_epub(part, [], out, style=convert.ORIGINAL, separator="Imagen del original", typography=False,
                       contents=False, preview=True)
    with zipfile.ZipFile(out) as z:
        files = z.namelist()
        body = z.read("item/xhtml/p-002.xhtml").decode()
    body = body[body.index("<body"):]
    assert "item/image/t2.jpg" not in files and "item/image/kugiri.jpg" in files, files
    assert "<br" not in body.split("kugiri", 1)[0], body[:300]


def test_faithful_preview_puts_each_illustration_on_its_own_page():
    """Vista previa de un capítulo de un EPUB: la ilustración del final iba en la misma página que el texto (Date A
    Live 14). En la vista es o texto o ilustración; el EPUB que sale sigue como el original."""
    src = sigil_epub(TMP / "Sigil láminas.epub")
    book = convert.analyze(src)
    start = next(k for k, b in enumerate(book.blocks) if b.kind == "heading" and "Templo" in b.title)
    end = next(k for k, b in enumerate(book.blocks) if k > start and b.kind == "heading" and "Héroe" in b.title)
    part = convert.Book(book.title, "", book.cover, book.blocks[start:end], [], origin=book.origin)
    out = TMP / "Sigil láminas (LNC).epub"
    convert.write_epub(part, [(0, "Capítulo 1")], out, style=convert.ORIGINAL, separator="Imagen del original",
                       typography=False, contents=False, preview=True)
    with pymupdf.open(out) as epub:
        epub.layout(width=360, height=640, fontsize=11)
        pages = [(bool(p.get_text().strip()), bool(p.get_image_info())) for p in epub if p.get_image_info()
                 or p.get_text().strip()]
    whole = TMP / "Sigil láminas completo (LNC).epub"
    convert.write_epub(book, [(c, book.blocks[c].title) for c in book.candidates], whole, style=convert.ORIGINAL,
                       separator="Imagen del original", typography=False, contents=False)
    assert (False, True) in pages and (True, True) not in pages, pages
    assert "page-break" not in epub_file(whole, "OEBPS/Text/capitulo01.xhtml")


def test_faithful_preview_leaves_out_the_book_index():
    """Vista previa de una sección de un EPUB con su índice en el spine (linear="no", Date A Live 14): MuPDF lo
    dibujaba como página tras cada sección, «Índice de contenido» en todas. El EPUB completo lo conserva."""
    src = sigil_epub(TMP / "Sigil índice.epub")
    with zipfile.ZipFile(src) as z:
        files = {n: z.read(n) for n in z.namelist()}
    files["OEBPS/content.opf"] = files["OEBPS/content.opf"].replace(
        b"\n  </spine>", b'\n    <itemref idref="nav" linear="no"/>\n  </spine>')
    with zipfile.ZipFile(src, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    book = convert.analyze(src)
    k = next(c for c in book.candidates if book.blocks[c].title.startswith("Capítulo 2"))
    part = convert.Book(book.title, "", book.cover, book.blocks[k:k + 2], [], origin=book.origin)
    out, whole = TMP / "Sigil índice vista.epub", TMP / "Sigil índice (LNC).epub"
    convert.write_epub(part, [(0, "Capítulo 2: Héroe")], out, style=convert.ORIGINAL, separator="Imagen del original",
                       typography=False, contents=False, preview=True)
    convert.write_epub(book, [(c, book.blocks[c].title) for c in book.candidates], whole, style=convert.ORIGINAL,
                       separator="Imagen del original", typography=False)
    with pymupdf.open(out) as doc:
        text = "".join(page.get_text() for page in doc)
    with zipfile.ZipFile(whole) as z:
        opf = z.read("OEBPS/content.opf").decode()
    assert "Quinto párrafo" in text and "Índice" not in text, text
    assert 'idref="nav"' in opf, opf


def test_page_pixmap_dark_keeps_illustrations():
    """Modo oscuro de las vistas (ventana y panel del original del editor): papel y letra invertidos, la ilustración
    tal cual."""
    from lnc.ventana import app
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=200)
    page.insert_text((20, 40), "Texto", fontsize=20)
    pic = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
    pic.clear_with(255)
    page.insert_image(pymupdf.Rect(100, 100, 180, 180), pixmap=pic)
    dark = app._page_pixmap(page, pymupdf.Matrix(1, 1), True)
    assert dark.pixel(5, 5)[:3] == (0x1a, 0x1a, 0x1a), dark.pixel(5, 5)  # el papel, del gris de la hoja (no negro)
    assert dark.pixel(140, 140)[:3] == (255, 255, 255), dark.pixel(140, 140)  # la ilustración blanca, igual


def test_faithful_epub_read_blocks_titles_and_metadata():
    """Un EPUB de Sigil se lee por su HTML: un capítulo por archivo con el nombre del índice (la portada sin título
    visible también), h2/h3 como subtítulos, furigana, enlaces y notas tal cual, <em>/<strong> como <i>/<b>, el
    separador «※ ・ ※ ・ ※», las ilustraciones de <img> y del <svg> de la portada, la marca de página fuera del
    texto, y los datos del OPF."""
    book = convert.analyze(sigil_epub(TMP / "Sigil - Volumen 14.epub"))
    titles = [book.blocks[k].title for k in book.candidates]
    assert titles == ["Cubierta", "Página de título", "Capítulo 1: El Templo", "Capítulo 2: Héroe", "Notas"], titles
    kinds = [(b.kind, b.tag) for b in book.blocks]
    assert kinds[:2] == [("heading", "h1"), ("image", "svg")] and ("heading", "h3") in kinds, kinds
    by_html = {b.html: b for b in book.blocks}
    assert '<b>Autor:</b> <ruby>橘 公司<rp>(</rp><rt>Koushi Tachibana</rt><rp>)</rp></ruby>' in by_html, list(by_html)
    assert ('Las <i>leyendas</i> dicen<a href="notas.xhtml#nt1" id="rf1" epub:type="noteref"><sup>❮01❯</sup></a> que '
            'el <b>cielo</b> es azul.') in by_html
    assert "Quinto párrafo." in by_html and by_html["<b>※ ・ ※ ・ ※</b>"].kind == "break"
    assert by_html["—…"].kind == by_html["— ¡...!"].kind == "p", "un diálogo sin letras no es un separador"
    synthetic = book.blocks[book.candidates[1]]
    assert synthetic.src[1] == -1 and synthetic.html == "Página de título"
    assert sum(b.kind == "image" for b in book.blocks) == 3
    assert (book.title, book.author, book.translator, book.publisher) == ("Date A Live 14", "Koushi Tachibana",
                                                                          "Jorelex & AddLu", "DALT"), book
    assert (book.series, book.volume, book.original_title, book.description) == ("Date A Live", "14", "デート・ア・ライブ",
                                                                                 "**¡Hola!**\nMás."), book
    assert book.cover and book.origin.endswith("Sigil - Volumen 14.epub")


def test_named_styles_faithful_epub():
    from lnc.editor import websheet

    src = sigil_epub(TMP / "Sigil con estilos.epub")
    book = convert.analyze(src)
    start, end = book.candidates[2:4]
    text = convert.section_text(book, start, end)
    lines = [line for line in text.split("\n\n") if line]
    n = next(n for n, line in enumerate(lines) if "Tercero." in line)
    opening = convert.OPENING.match(lines[n])
    lines[n] = '<p class="otra est-memoria">' + (lines[n][opening.end():] if opening else lines[n])
    convert.edit_section(book, start, end, "\n\n".join(lines))
    book.named_styles = [{"id": "est-memoria", "name": "Memoria", "props": {"font_family": "Bitter", "italic": True}}]
    out = TMP / "Sigil con estilos (LNC).epub"
    convert.write_epub(book, faithful_chapters(book), out, style=convert.ORIGINAL, contents=False)
    css_path = "OEBPS/lnc/estilo.css"
    with zipfile.ZipFile(out) as z:
        css = z.read(css_path).decode()
        urls = re.findall(r'@font-face\s*\{[^}]*font-family: "Bitter"[^}]*url\("([^"]+)"\)', css)
        assert len(urls) == 4 and all(posixpath.normpath(posixpath.join(posixpath.dirname(css_path), url))
                                      in z.namelist() for url in urls)
        chapter = z.read("OEBPS/Text/capitulo01.xhtml").decode()
    assert '<p class="otra est-memoria">Tercero.</p>' in chapter and "../lnc/estilo.css" in chapter
    rule = 'p.est-memoria, .est-memoria { font-family: "Bitter", serif; font-style: italic; }'
    assert rule in css
    assert not convert.check_epub(out), convert.check_epub(out)
    _, objects, path, head, body = websheet.sources(book, start, end, lines, {})
    assert path == "OEBPS/Text/capitulo01.xhtml"
    assert rule in head
    assert '<p class="otra est-memoria">Tercero.</p>' in websheet.page(lines, objects, head, body, path)
    # EPUB 2 rehecho desde el original: el párrafo conserva su estilo, no las clases del original
    from lnc.motor import faithful

    flat = faithful.flattened(book)
    assert any(b.opening == '<p class="est-memoria">' for b in flat.blocks)


def test_named_styles_system_font_faithful_epub():
    """En copia fiel, un estilo con nombre que usa una fuente del equipo la incrusta reducida en lnc/fonts/,
    la hoja web la sirve sin error y embedded_system_fonts no confunde las fuentes propias del EPUB original."""
    import sys
    from lnc.editor import websheet

    src = sigil_epub(TMP / "Sigil estilo local.epub")
    book = convert.analyze(src)
    start, end = book.candidates[2:4]
    text = convert.section_text(book, start, end)
    lines = [line for line in text.split("\n\n") if line]
    n = next(n for n, line in enumerate(lines) if "Tercero." in line)
    opening = convert.OPENING.match(lines[n])
    lines[n] = '<p class="est-sistema">' + (lines[n][opening.end():] if opening else lines[n])
    convert.edit_section(book, start, end, "\n\n".join(lines))
    book.named_styles = [{"id": "est-sistema", "name": "Sistema", "props": {"font_family": "Mi Consola"}}]

    local_path = convert.FONT_DIR / "liberation-400-normal.ttf"
    fonts_mod = sys.modules[convert.find_system_font.__module__]
    before = fonts_mod._SYSTEM_INDEX
    fonts_mod._SYSTEM_INDEX = {"mi consola": [(local_path, 0, 400, False)]}
    try:
        out = TMP / "Sigil estilo local (LNC).epub"
        convert.write_epub(book, faithful_chapters(book), out, style=convert.ORIGINAL, contents=False)
        files, _, _, head, _ = websheet.sources(book, start, end, lines, {})
    finally:
        fonts_mod._SYSTEM_INDEX = before

    assert not convert.check_epub(out), convert.check_epub(out)
    embedded = convert.embedded_system_fonts(out)
    assert [f.family for f in embedded] == ["Mi Consola"], embedded  # Lucida del original no entra
    assert 0 < embedded[0].size < local_path.stat().st_size
    assert any(name.endswith(".ttf") and "est0" in name for name in files), list(files)
    assert "lnc-estilos/fuentes.css" in head


def test_faithful_epub_small_caps_from_the_editor_get_their_css():
    """Versalitas puestas en el editor (<small class="sc">) en un EPUB con su aspecto original: el original no trae
    esa regla, así que el escritor fiel añade la hoja de la app con las de sus marcas, enlazada desde las páginas; y
    solo entonces (sin cambios sale igual, lo mira la prueba de abajo). Pasa check_epub."""
    src = sigil_epub(TMP / "Sigil versalitas.epub")
    book = convert.analyze(src)
    start, end = book.candidates[2], book.candidates[3]
    text = convert.section_text(book, start, end).replace("Tercero.", '<small class="sc">Tercero</small>.')
    convert.edit_section(book, start, end, text)
    out = TMP / "Sigil versalitas (LNC).epub"
    convert.write_epub(book, faithful_chapters(book), out, typography=False, style=convert.ORIGINAL,
                       separator="Imagen del original", contents=False)
    with zipfile.ZipFile(out) as z:
        sheets = [n for n in z.namelist() if n.endswith("lnc/estilo.css")]
        css = z.read(sheets[0]).decode() if sheets else ""
        chapter = z.read("OEBPS/Text/capitulo01.xhtml").decode()
    assert "small.sc" in css and "font-variant: small-caps" in css, sheets
    assert '<small class="sc">Tercero</small>' in chapter and "estilo.css" in chapter, chapter
    assert not convert.check_epub(out), convert.check_epub(out)


def test_faithful_epub_unchanged_is_identical_and_changes_are_patched():
    """Sin cambios, cada archivo sale con los mismos bytes. Con cambios solo cambia lo tocado: un párrafo editado en el
    editor (con su furigana y su enlace), un capítulo renombrado (índice y título de dos líneas), una sección quitada
    (fuera del spine, del manifiesto y del índice), una ilustración descartada, un párrafo duplicado (sin repetir su
    id), la portada nueva y los datos cambiados (lo demás del OPF se queda). Todo pasa check_epub."""
    src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
    book = convert.analyze(src)
    out = TMP / "Sigil - Volumen 14 (LNC).epub"
    options = {"typography": False, "style": convert.ORIGINAL, "separator": "Imagen del original", "contents": False}
    convert.write_epub(book, faithful_chapters(book), out, **options)
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(out) as b:
        assert a.namelist() == b.namelist() or sorted(a.namelist()) == sorted(b.namelist())
        assert [n for n in a.namelist() if a.read(n) != b.read(n)] == [], "sin cambios debía salir igual"
    # editor: el párrafo de la portada de título con furigana, cambiado; otro duplicado
    k = next(k for k, b in enumerate(book.blocks) if "<ruby>" in b.html)
    end = book.candidates[2]
    text = convert.section_text(book, book.candidates[1], end)
    assert "<ruby>橘 公司<rp>(</rp><rt>Koushi Tachibana</rt><rp>)</rp></ruby>" in text, text
    lines = text.split("\n\n")
    lines[lines.index(next(line for line in lines if "ruby" in line))] = lines[2].replace("Autor:", "Autora:")
    lines.append(lines[-1])  # el enlace dos veces
    convert.edit_section(book, book.candidates[1], end, "\n\n".join(lines))
    dropped = next(k for k, b in enumerate(book.blocks) if b.kind == "image" and b.ref.endswith("lamina 1.jpg"))
    book.blocks[dropped].keep = False
    book.cover = jpeg(70, 100)
    book.translator, book.publisher = "Jorelex & Neo", "DALT & EHJR"
    chapters = [(k, "Capítulo 1: El Santuario" if t.startswith("Capítulo 1") else t) for k, t in faithful_chapters(book)]
    notes = next(k for k, t in chapters if t == "Notas")
    convert.write_epub(book, chapters, out, removed=[notes], **options)
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(out) as b:
        changed = sorted(n for n in a.namelist() if n in b.namelist() and a.read(n) != b.read(n))
        missing = sorted(set(a.namelist()) - set(b.namelist()))
        title = b.read("OEBPS/Text/titulo.xhtml").decode()
        chapter = b.read("OEBPS/Text/capitulo01.xhtml").decode()
        nav = b.read("OEBPS/Text/nav.xhtml").decode()
        opf = b.read("OEBPS/content.opf").decode()
    assert missing == ["OEBPS/Text/notas.xhtml"], missing
    assert changed == ["OEBPS/Images/cover.jpg", "OEBPS/Text/capitulo01.xhtml", "OEBPS/Text/nav.xhtml",
                       "OEBPS/Text/titulo.xhtml", "OEBPS/content.opf"], changed
    assert '<p class="space-1"><b>Autora:</b> <ruby>橘 公司<rp>(</rp><rt>Koushi Tachibana</rt><rp>)</rp></ruby></p>' in title
    assert title.count('href="https://ejemplo.com/?a=1&amp;b=2"') == 2, title
    assert ('<h1 title="Capítulo 1: El Santuario" class="lucida" id="encabezado"><i>Capítulo 1</i><br/> <span class="small">'
            '<i>El Santuario</i></span></h1>') in chapter, chapter
    assert "lamina%201.jpg" not in chapter and "<p>Segundo párrafo &amp; más.</p>" in chapter
    assert ">Capítulo 1: El Santuario</a>" in nav and "notas.xhtml" not in opf, (nav, opf)
    assert ("<dc:contributor id=\"trl2\">Neo</dc:contributor>" in opf and "<dc:publisher>EHJR</dc:publisher>" in opf
            and "Sigil version" in opf and "Hecho a mano." in opf and "AddLu" not in opf), opf
    assert opf.count("<dc:identifier") == 1 and "urn:uuid:019f0f81" in opf, opf
    assert not convert.check_epub(out), convert.check_epub(out)


def test_faithful_epub_keeps_the_opf_edited_in_the_file_window():
    """El content.opf de un EPUB de entrada editado a mano en el explorador del editor va al EPUB (antes se tiraba y
    salía el que parchea la app), con lo que la app cambia en él (los datos) también."""
    src = sigil_epub(TMP / "Sigil - Volumen 14 opf.epub")
    book = convert.analyze(src)
    with zipfile.ZipFile(src) as z:
        opf_path = next(n for n in z.namelist() if n.endswith(".opf"))
        base = z.read(opf_path).decode("utf-8")
    book.css_overrides = {opf_path: base.replace("Hecho a mano.", "Editado en el explorador."),
                          opf_path + "#base": base}
    book.publisher = "Otra editorial"
    out = TMP / "Sigil - Volumen 14 opf (LNC).epub"
    convert.write_epub(book, faithful_chapters(book), out, typography=False, style=convert.ORIGINAL, contents=False)
    opf = epub_file(out, opf_path)
    assert "Editado en el explorador." in opf and "Hecho a mano." not in opf, opf
    assert "<dc:publisher>Otra editorial</dc:publisher>" in opf, opf


def test_faithful_epub_title_joined_with_its_first_paragraph_stays_in_its_chapter():
    """Retroceso al principio del primer párrafo lo une al título (como Word). Ese título ya no es el elemento de
    antes: iba al final del archivo anterior (la página de título), y con él el ancla de la nota: «enlace roto» en
    las notas (caos del editor, semilla 23). Ahora va al principio de su capítulo."""
    src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
    out = TMP / "Sigil - Volumen 14 (LNC).epub"
    book = convert.analyze(src)
    chapters = faithful_chapters(book)
    n, start = next((n, k) for n, (k, t) in enumerate(chapters) if t.startswith("Capítulo 1"))
    end = book.candidates[book.candidates.index(start) + 1]
    lines = convert.section_text(book, start, end).split("\n\n")
    lines[0:2] = [lines[0] + lines[1][lines[1].index(">") + 1:]]  # el título y el primer párrafo, en uno
    mapping = convert.edit_section(book, start, end, "\n\n".join(lines))
    # como la lista de la ventana: el título escrito sigue siendo el capítulo
    chapters = [(start, t) if j == n else (mapping[k], t) for j, (k, t) in enumerate(chapters)]
    convert.write_epub(book, chapters, out, typography=False, style=convert.ORIGINAL, contents=False)
    with zipfile.ZipFile(out) as z:
        title, chapter = (z.read(f"OEBPS/Text/{n}.xhtml").decode() for n in ("titulo", "capitulo01"))
    assert "leyendas" not in title, title
    assert chapter.index('id="rf1"') < chapter.index("Segundo párrafo"), chapter
    assert not convert.check_epub(out), convert.check_epub(out)


def test_epub_rebuilt_keeps_italics_verses_and_foreign_images():
    """EPUB 2 y el recopilatorio rehacen el libro: una cursiva con clase no deja un cierre suelto, la que solo está en el
    CSS del original no se pierde (tampoco en Word), un verso conserva su salto y un adorno SVG, una lámina WebP o una dañada no detienen la conversión ni salen con otro formato."""
    webp = io.BytesIO()
    Image.new("RGB", (40, 60), "navy").save(webp, "WEBP")
    svg = (b'<svg xmlns="http://www.w3.org/2000/svg" width="40" height="8" viewBox="0 0 40 8">'
           b'<path d="M0 4 L40 4 L20 0 Z" fill="#c00"/></svg>')
    pictures = {"adorno.svg": (svg, "image/svg+xml"), "lamina.webp": (webp.getvalue(), "image/webp"),
                "rota.png": (b"\x89PNG\r\n\x1a\nrota", "image/png")}
    separator = '<div class="sep"><img src="../Images/adorno.svg" alt=""/></div>'
    body = ('<p><i class="calibre3">La placa,</i> pensó <span class="x">Ana</span>.<br/>Otro verso.</p>'
            '<p class="pensado">Un <span class="fuerte">gran <span class="x">día</span></span> hoy.</p>'
            + "".join(f"{separator}<p>Escena {n}.</p>" for n in range(4))
            + "".join(f'<p><img src="../Images/{name}" alt=""/></p>' for name in ("lamina.webp", "rota.png")))
    base, src = sigil_epub(TMP / "imagenes ajenas base.epub"), TMP / "imagenes ajenas.epub"
    with zipfile.ZipFile(base) as old, zipfile.ZipFile(src, "w") as new:
        for name in old.namelist():
            data = old.read(name)
            if name.endswith("capitulo02.xhtml"):
                data = re.sub(rb"</h1>.*?</section>", lambda m: b"</h1>" + body.encode() + b"</section>", data, flags=re.S)
            elif name.endswith(".opf"):
                data = data.replace(b"</manifest>", "".join(
                    f'<item id="{file}" href="Images/{file}" media-type="{kind}"/>'
                    for file, (_, kind) in pictures.items()).encode() + b"</manifest>")
            elif name.endswith("style.css"):
                data += b"\n.pensado { font-style: italic; text-align: center } span.fuerte { font-weight: 700; }"
            new.writestr(name, data)
        for file, (data, _) in pictures.items():
            new.writestr(f"OEBPS/Images/{file}", data)
    book = convert.analyze(src)
    chapters = [(k, convert._plain(book.blocks[k])) for k in book.candidates]
    assert sum(b.kind == "break" and b.image == svg for b in book.blocks) == 4
    joined, marks, *_ = convert.combine([(book, chapters, (), ())] * 2, "Todo")
    for rebuilt, starts, options in ((book, chapters, {"epub2": True, "shrink": True}), (joined, marks, {})):
        out = TMP / "imagenes ajenas rehecho.epub"
        convert.write_epub(rebuilt, starts, out, separator="Imagen del original", **options)
        problems = [p for p in convert.check_epub(out) if "b000" not in p]
        assert not problems, problems
        with zipfile.ZipFile(out) as z:
            text = "".join(z.read(n).decode() for n in z.namelist() if "/sec" in n)
            assert "<i>La placa,</i> pensó Ana.<br/>Otro verso." in text, text
            assert '<p class="center"><i>Un <b>gran día</b> hoy.</i></p>' in text, text
            for src_name in re.findall(r'<img src="(img/[^"]+)"', text):
                data = z.read(f"OEBPS/{src_name}")
                assert data.startswith(b"\x89PNG" if src_name.endswith("png") else b"\xff\xd8"), src_name
    word = TMP / "imagenes ajenas.docx"
    convert.write_docx(book, chapters, word)
    with zipfile.ZipFile(word) as z:
        assert not [n for n in z.namelist() if "/media/" in n and z.read(n)[:4] not in (b"\x89PNG", b"\xff\xd8\xff\xe0")]
        paragraph = next(p for p in re.findall(r"<w:p>.*?</w:p>", z.read("word/document.xml").decode()) if "gran " in p)
        run = next(run for run in re.findall(r"<w:r>.*?</w:r>", paragraph) if "gran " in run)
        assert "<w:i/>" in run and "<w:b/>" in run and '<w:jc w:val="center"/>' in paragraph, paragraph


def test_faithful_epub_move_options_pages_and_epub2():
    """Mover un capítulo cambia el spine; otro estilo, otra letra o la fuente de títulos se añaden en una hoja propia
    sin tocar la del libro; la página de título, la sinopsis y la portada de la app (si se quita la del libro) van en
    lnc/; KEPUB envuelve las frases. EPUB 2 no puede ser fiel: se rehace con el furigana como «base (lectura)»."""
    src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
    book = convert.analyze(src)
    two, notes = book.candidates[3], book.candidates[4]
    convert.move_section(book, two, notes, book.candidates[2])  # el capítulo 2 antes del 1
    out = TMP / "Sigil movido.epub"
    cover = book.candidates[0]
    convert.write_epub(book, faithful_chapters(book), out, removed=[cover], style="Clásico", font="Literata",
                       heading_font="Eagle Lake", credits=True, synopsis=True, contents=False, typography=False,
                       separator="❖", kepub=True)
    with zipfile.ZipFile(out) as z:
        opf = z.read("OEBPS/content.opf").decode()
        spine = re.findall(r'<itemref idref="([^"]+)"', opf)
        chapter = z.read("OEBPS/Text/capitulo01.xhtml").decode()
        css = z.read("OEBPS/lnc/estilo.css").decode()
        names = z.namelist()
        original_css = z.read("OEBPS/Styles/style.css").decode()
    ids = {i: h for i, h in re.findall(r'<item id="([^"]+)" href="([^"]+)"', opf)}
    assert [ids[i] for i in spine] == ["lnc/portada.xhtml", "lnc/sinopsis.xhtml", "lnc/titulo.xhtml", "Text/titulo.xhtml",
                                       "Text/capitulo02.xhtml", "Text/capitulo01.xhtml", "Text/notas.xhtml"], spine
    assert '<link href="../lnc/estilo.css" rel="stylesheet" type="text/css"/></head>' in chapter
    assert 'font-family: "Literata"' in css and '"Titulos"' in css and "OEBPS/lnc/fonts/eaglelake.ttf" in names
    assert original_css.startswith('@font-face { font-family: "Lucida"')  # la del libro, intacta
    assert "koboSpan" in chapter and "❖" in chapter and "※ ・ ※ ・ ※" not in chapter, chapter
    assert not convert.check_epub(out), convert.check_epub(out)
    old = TMP / "Sigil EPUB 2.epub"
    convert.write_epub(convert.analyze(src), faithful_chapters(convert.analyze(src)), old, epub2=True)
    text = epub_text(old)
    assert "Koushi Tachibana (橘 公司)" not in text and "橘 公司 (Koushi Tachibana)" in text, text[:400]
    assert "<ruby>" not in text and "epub:type" not in text and not convert.check_epub(old), convert.check_epub(old)


def test_epub_rebuilt_with_the_app_style():
    """rebuild_epub rehace un EPUB como si fuera un libro de la app: sale su hoja y no la del original, y siguen el
    furigana, las negritas, las láminas, las notas enlazadas y los colores y tamaños puestos en el texto, con una sola
    portada. El libro abierto queda como estaba: se puede volver."""
    src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
    styled = TMP / "Sigil con colores.epub"
    with zipfile.ZipFile(src) as old, zipfile.ZipFile(styled, "w") as new:
        for item in old.infolist():
            data = old.read(item)
            if item.filename.endswith("capitulo02.xhtml"):
                data = data.replace("Quinto párrafo.</p>".encode(), (
                    'Quinto <span style="color: #c00000; font-family: Arial; font-size: 14px">rojo</span> y '
                    '<span style="font-size: 1.4em; color: black">grande</span>.</p>\n  <p style="color: teal; '
                    'margin: 3em">Sistema.</p>').encode())
            new.writestr(item, data)
    book = convert.analyze(styled)
    out = TMP / "Sigil rehecho.epub"
    k = next(k for k, b in enumerate(book.blocks) if "Segundo" in b.html)
    book.blocks[k].html += ' <small class="sc">Versalitas</small> <span style="font-size: 14pt">editado</span>'
    book.css_overrides = {"OEBPS/style.css": "p.mio { color: red; }"}
    before = repr((book.origin, book.blocks, book.css_overrides))
    convert.write_epub(book, faithful_chapters(book), out, rebuild_epub=True, style="Original", indent_all=True,
                       full_page=True, contents=False)
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        css = z.read("OEBPS/style.css").decode()
        pages = "".join(z.read(n).decode() for n in names if n.endswith(".xhtml"))
    assert not [n for n in names if "Styles/" in n or "Fonts/" in n or "Text/" in n], names
    # el título que solo está en el índice del original no aparece ahora en la página
    assert re.search(r'<h1[^>]*display: none">Página de título</h1>', pages), pages[:3000]
    assert "Lucida" not in css and convert.paragraph_indent(css)[0] != "0", convert.paragraph_indent(css)  # indent_all
    assert re.search(r"<ruby>橘 公司<rp>\(</rp><rt>Koushi Tachibana</rt><rp>\)</rp></ruby>", pages), pages[:3000]
    assert "<b>cielo</b>" in pages and "<i>leyendas</i>" in pages and 'class="lucida"' not in pages
    assert '<small class="sc">Versalitas</small>' in pages
    note = re.search(r'<a href="([^"#]*)#([^"]+)"[^>]*><sup>❮01❯</sup></a>', pages)  # la llamada llega a su nota
    assert note and f'id="{note[2]}"' in pages, note
    assert pages.count('<body class="pagina"') == 2, pages  # full_page: las láminas; la cubierta es la de la app
    assert pages.count(">Cubierta</a>") == 1, pages  # en el índice, solo la de la app
    assert '<span style="color: #c00000">rojo</span>' in pages and '<span style="font-size: 1.4em">grande</span>' in pages
    assert '<span style="color: teal">Sistema.</span>' in pages and "3em" not in pages  # su maqueta no
    assert '<span style="font-size: 14pt">editado</span>' in pages and "p.mio" in css  # lo puesto en el editor, entero
    assert not convert.check_epub(out), convert.check_epub(out)
    assert repr((book.origin, book.blocks, book.css_overrides)) == before


def test_window_epub_style_switches_and_comes_back():
    """«Diseño de EPUB importados»: con «Estilo de la aplicación» en «Libros nuevos» un EPUB abre con las opciones de
    siempre y se genera sin su CSS; «Original del EPUB» y «Original» en «Estilo» van juntos, volver devuelve el estilo,
    el separador, las páginas y el CSS que tenía cada uno, y queda en la revisión, también lo del otro."""
    import json
    import time

    from lnc.editor import websheet
    from lnc.sesion.review import _series_path
    from lnc.ventana import app

    folder = TMP / f"diseno-epub-{time_ns()}"  # aparte: las revisiones de al lado son de la misma serie
    folder.mkdir()
    src = sigil_epub(folder / "Sigil - Volumen 14.epub")
    out = folder / "Sigil con el estilo de la app.epub"
    review = app._review_path(src)
    root, window = visible_window()
    series_store = _series_path()
    originals = app.filedialog.asksaveasfilename, app.messagebox.showinfo
    app.filedialog.asksaveasfilename = lambda **kwargs: str(out)
    app.messagebox.showinfo = lambda *args: None

    def look():
        return window.epub_style_var.get(), window.style_var.get()

    def rest():
        return (window.separator_var.get(), window.typography_var.get(), window.contents_var.get(),
                "".join(window.own_files().values()))

    try:
        window.settings["defaults"] = {"epub_style": app.EPUB_STYLE_APP, "style": "Moderno", "contents": True,
                                       "separator": "❖"}
        window.pdf = src
        neighbour = folder / "Sigil - Volumen 13.lnepub.json"  # la serie los quiere como son: gana a «Libros nuevos»
        neighbour.write_text(json.dumps({"series": "Date A Live", "volume": "13", "faithful": True,
                                         "epub_style": app.EPUB_STYLE_ORIGINAL}), encoding="utf-8")
        window.show_book(convert.analyze(src))
        by_series = look(), window.contents_var.get()
        neighbour.unlink()
        window.show_book(convert.analyze(src))
        opened = look(), window.contents_var.get(), window.separator_var.get(), window.typography_var.get()
        faithful_preview = window.preview_faithful
        blocks = list(window.book.blocks)
        window.generate()
        deadline = time.time() + 60
        while window.done and time.time() < deadline:
            root.update()
            time.sleep(0.05)
        first = window.book.candidates[2]
        window.tree.selection_set(str(first))
        root.update()
        window.book.css_overrides = {"OEBPS/style.css": "p.app { color: red; }"}
        window.separator_var.set("◆")  # a mano, con el libro abierto
        window.epub_style_var.set(app.EPUB_STYLE_ORIGINAL)
        root.update()
        back, back_preview, back_rebuilt = look(), window.preview_faithful, window.epub_rebuilt()
        plain = rest()
        window.book.css_overrides = {"OEBPS/Styles/style.css": "p.suyo { color: red; }"}
        window.style_var.set("Clásico")  # el del EPUB con lo de «Clásico» encima, como siempre
        kept = look()
        window.epub_style_var.set(app.EPUB_STYLE_APP)
        again, full = look(), rest()
        window.epub_style_var.set(app.EPUB_STYLE_ORIGINAL)
        round_trip = look()
        window.epub_style_var.set(app.EPUB_STYLE_APP)
        window.style_var.set(convert.ORIGINAL)  # elegir «Original» en «Estilo» es querer el EPUB como es
        by_style = look()
        window.epub_style_var.set(app.EPUB_STYLE_APP)
        dialog = window.open_options("Aspecto", "book")
        dialog.put("epub_style", app.EPUB_STYLE_ORIGINAL)
        in_dialog = look()
        dialog.cancel()
        cancelled, cancelled_rest = look(), rest()
        window.save_review()
        saved = json.loads(review.read_text(encoding="utf-8"))
        same = window.book.origin and all(a is b for a, b in zip(blocks, window.book.blocks, strict=True))
        window.show_book(convert.analyze(src))  # cerrar y abrir: siguen los dos
        reopened = rest()
        window.epub_style_var.set(app.EPUB_STYLE_ORIGINAL)
        reopened_original = rest()
        lines = ["Hola"]
        sheets = [websheet.sources(window.book, first, first + 3, lines, {}, use_origin_css=use) for use in (True, False)]
    finally:
        app.filedialog.asksaveasfilename, app.messagebox.showinfo = originals
        window.close()
        series_store.unlink(missing_ok=True)  # la serie recordaría «Estilo de la aplicación» para las demás pruebas
    assert by_series == ((app.EPUB_STYLE_ORIGINAL, convert.ORIGINAL), False), by_series
    assert opened == ((app.EPUB_STYLE_APP, "Moderno"), True, "❖", True), opened
    assert not faithful_preview and back_preview and not back_rebuilt
    with zipfile.ZipFile(out) as z:
        assert "OEBPS/style.css" in z.namelist() and "OEBPS/Styles/style.css" not in z.namelist(), z.namelist()
    assert not convert.check_epub(out), convert.check_epub(out)
    assert back == (app.EPUB_STYLE_ORIGINAL, convert.ORIGINAL), back
    assert kept == round_trip == (app.EPUB_STYLE_ORIGINAL, "Clásico"), (kept, round_trip)
    assert again == (app.EPUB_STYLE_APP, "Moderno"), again
    assert by_style == in_dialog == (app.EPUB_STYLE_ORIGINAL, convert.ORIGINAL), (by_style, in_dialog)
    assert cancelled == (app.EPUB_STYLE_APP, "Moderno"), cancelled
    assert full == cancelled_rest == reopened == ("◆", True, True, "p.app { color: red; }"), (full, cancelled_rest, reopened)
    assert plain[1:] == (False, False, ""), plain  # como abre un EPUB que se queda como es
    assert reopened_original[1:] == (False, False, "p.suyo { color: red; }"), reopened_original
    assert (saved["epub_style"], saved["style"]) == cancelled and same
    (files, _, _, head, _), (own_files, _, _, own_head, _) = sheets
    assert "Styles/style.css" in head and "OEBPS/Styles/style.css" in files
    assert "lnc/estilo.css" in own_head and "OEBPS/Styles/style.css" not in own_files, own_head


def test_editor_shows_the_epub_as_it_will_be_rebuilt():
    """Con «Estilo de la aplicación», la hoja y la pestaña «EPUB» llevan el estilo de la app, la sangría se puede cambiar
    y la llamada llega a su nota; «Código HTML» sigue siendo el del original: editarlo no pierde sus clases. El explorador
    de archivos y la ventana CSS trabajan con los del libro que saldrá."""
    from lnc.editor import editor as sheets
    from lnc.sesion.review import _series_path
    from lnc.ventana import app

    folder = TMP / f"vista-editor-{time_ns()}"  # aparte: su revisión la heredarían los demás libros de la serie
    folder.mkdir()
    src = sigil_epub(folder / "Sigil - Volumen 14.epub")
    out = folder / "Sigil vista del editor.epub"
    root, window = visible_window()
    series_store = _series_path()
    seen, bases = {}, {}
    try:
        window.pdf = src
        window.show_book(convert.analyze(src))
        first = window.book.candidates[2]
        for style in (app.EPUB_STYLE_ORIGINAL, app.EPUB_STYLE_APP):
            window.epub_style_var.set(style)
            window.tree.selection_set(str(first))
            ed = window.edit_text()
            text = "\n\n".join(x for lines in ed.sheet.all_lines() for x in lines)
            data, path, override = ed.chapter_epub(text, out)
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                styles = [ed.design_style_box.itemText(i) for i in range(ed.design_style_box.count())]
                seen[style] = (((override or {}).get(path) or z.read(path)).decode(), z.namelist(),
                               "\n".join(ed.render_code()[0]), ed.indent_all_box.isEnabled(), sheets.formats.CSS, styles)
            sheet = "OEBPS/Styles/style.css" if style == app.EPUB_STYLE_ORIGINAL else "OEBPS/style.css"
            ed.fill_files()
            bases[style] = ed.app_file(sheet).decode()
            ed.win.done(0)
    finally:
        window.close()
        series_store.unlink(missing_ok=True)  # la heredarían las pruebas sin ventana
    page, names, code, indent, css, styles = seen[app.EPUB_STYLE_ORIGINAL]
    assert "Styles/style.css" in page and not indent and css is not None and convert.ORIGINAL in styles
    page, names, own_code, indent, css, styles = seen[app.EPUB_STYLE_APP]
    assert "Styles/style.css" not in page and "OEBPS/style.css" in names and indent and css is None
    assert convert.ORIGINAL not in styles, styles
    target = re.search(r'<a href="([^"#]+)#([^"]+)"[^>]*><sup>❮01❯', page)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert target and f'id="{target[2]}"' in z.read(f"OEBPS/{target[1]}").decode(), page
    assert own_code == code and 'class="lucida"' in code, own_code
    assert "Lucida" in bases[app.EPUB_STYLE_ORIGINAL] and "Lucida" not in bases[app.EPUB_STYLE_APP], bases


def test_window_opens_epub_as_original():
    """La ventana abre un EPUB con su aspecto: estilo «Original» (que solo se ofrece con un EPUB), sin limpieza
    tipográfica ni páginas de la app, la lista con los nombres del índice, y generar sin tocar nada da el mismo libro."""
    import time

    from lnc.ventana import app

    src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
    root, window = visible_window()
    out = TMP / "Sigil desde la ventana.epub"
    originals = app.filedialog.asksaveasfilename, app.messagebox.showinfo
    app.filedialog.asksaveasfilename = lambda **kwargs: str(out)
    app.messagebox.showinfo = lambda *args: None
    try:
        window.pdf = src
        window.show_book(convert.analyze(src))
        state = (window.style_var.get(), window.style_box.currentText(), window.typography_var.get(),
                 window.contents_var.get(), window.credits_var.get())
        titles = [window.tree.set(i, "title") for i in window.tree.get_children() if window.is_title(i)]
        window.generate()
        deadline = time.time() + 60
        while window.done and time.time() < deadline:
            root.update()
            time.sleep(0.05)
        window.pdf = make_novel()
        window.show_book(convert.analyze(window.pdf))
        pdf_styles = [window.style_box.itemText(i) for i in range(window.style_box.count())]
    finally:
        app.filedialog.asksaveasfilename, app.messagebox.showinfo = originals
        window.close()
    assert state == ("Original", "Original", False, False, False), state
    assert titles[:3] == ["Cubierta", "Página de título", "Capítulo 1: El Templo"], titles
    assert "Original" not in pdf_styles, pdf_styles
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(out) as b:
        differ = [n for n in a.namelist() if a.read(n) != b.read(n)]
    assert differ == [], differ


def test_window_epub_ignores_review_from_the_old_reading():
    """Date A Live 14: la revisión guardada cuando un EPUB se leía como PDF ponía su estilo, su limpieza tipográfica y
    el autor «橘 公司(Koushi Tachibana)» sobre el libro fiel. Ahora se aparta (también si por casualidad tiene los mismos
    bloques) y solo pasan el glosario y los reemplazos; una revisión del libro fiel sí se recupera."""
    from lnc.ventana import app
    from lnc.util import sidefiles

    src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
    count = len(convert.analyze(src).blocks)
    root, window = visible_window()
    seen = []
    try:
        for blocks in (count, count + 7):
            old = {"pdf": app._fingerprint(src), "blocks": blocks, "rows": {}, "edits": [], "style": "Novela ligera",
                   "typography": True, "author": "橘 公司(Koushi Tachibana)", "glossary": ["Tohka"],
                   "replacements": [["Shidou", "Shido"]]}
            sidefiles.write_json(app._review_path(src), old)
            window.pdf = src
            window.show_book(convert.analyze(src))
            seen.append((window.style_var.get(), window.typography_var.get(), window.author_var.get(), window.glossary,
                         window.replacements, window.status.text()[:40]))
        window.save_review()
        window.show_book(convert.analyze(src))
        again = window.status.text()
    finally:
        window.close()
    for style, typography, author, glossary, replacements, status in seen:
        assert (style, typography, author) == ("Original", False, "Koushi Tachibana"), seen
        assert glossary == ["Tohka"] and replacements == [["Shidou", "Shido"]], seen
        assert status.startswith("La revisión guardada era de la lectura"), seen
    assert again == "Revisión anterior recuperada", again


def test_analyze_external_epub_long_toc_and_inline_image():
    """EPUB de otro programa (EPUB 2, OPF en la raíz, sin nav): su índice es una sección más, con sus enlaces; cada
    capítulo, la suya con su título; una imagen sola en un párrafo es una ilustración, sin restos (U+FFFC) en el texto."""
    import zipfile

    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 60), False)
    pix.clear_with(120)
    chapters = 60
    places = ["bosque", "río", "ciudad", "torre", "puerto", "castillo", "mercado", "jardín", "desierto", "montaña"]
    heads = {n: f"Capítulo {n}: El {places[n % 10]} y la {places[n // 10]}" for n in range(1, chapters + 1)}
    toc = "".join(f'<p><a href="c{n}.xhtml">{heads[n]}</a></p>' for n in heads)
    page = '<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml"><body>{}</body></html>'
    files = {"toc.xhtml": page.format("<h1>Contenido</h1>" + toc)}
    for n in range(1, chapters + 1):
        files[f"c{n}.xhtml"] = page.format(f'<h1>{heads[n]}</h1>'
                                           f'<p><img src="a.png" alt=""/></p>'
                                           f'<p>{"Texto del capítulo con varias palabras. " * 20}</p>')
    manifest = "".join(f'<item id="{name[:-6]}" href="{name}" media-type="application/xhtml+xml"/>' for name in files)
    spine = "".join(f'<itemref idref="{name[:-6]}"/>' for name in files)
    opf = ('<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0" '
           'unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Externo</dc:title>'
           '<dc:identifier id="id">x</dc:identifier><dc:language>es</dc:language></metadata><manifest>'
           f'{manifest}<item id="a" href="a.png" media-type="image/png"/></manifest><spine>{spine}</spine></package>')
    epub = TMP / "Externo - Volumen 3.epub"
    with zipfile.ZipFile(epub, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" '
                   'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                   '<rootfile full-path="content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        z.writestr("content.opf", opf)
        z.writestr("a.png", pix.tobytes("png"))
        for name, text in files.items():
            z.writestr(name, text)
    assert pymupdf.open(epub)[1].get_text().startswith("Capítulo"), "el índice debía ocupar más de una página"
    book = convert.analyze(epub)
    titles = [book.blocks[k].title for k in book.candidates]
    assert titles == ["Contenido"] + list(heads.values()), titles[:3]
    assert sum(b.kind == "image" for b in book.blocks) == chapters
    assert not any("￼" in b.html or (b.kind == "p" and not convert._plain(b)) for b in book.blocks)
    assert book.blocks[1].html == f'<a href="c1.xhtml">{heads[1]}</a>', book.blocks[1].html


def test_epub_sources_and_output_name():
    """Un EPUB de entrada no se pisa: su salida lleva «(LNC)». En una carpeta, un EPUB que es la salida de
    otro archivo (mismo nombre que un PDF, «(LNC)» o .kepub.epub) no es una entrada, ni los PDF que la app hace de un
    libro, ni el Word exportado con otro nombre junto a su tomo: el panel de serie los contaba como tomos y la carpeta
    vigilada los convertía. Corregido y guardado en Word, sí es una entrada."""
    from lnc.ventana import app

    folder = TMP / f"fuentes-{time_ns()}"
    folder.mkdir()
    for name in ("A.pdf", "A.epub", "B.epub", "B (LNC).epub", "C.kepub.epub", "D.EPUB", "notas.txt", "A (A5).pdf",
                 "A (e-reader 6″).pdf", "A (correcciones).pdf", "B (LNC) (A5).pdf", "E (A5).pdf", "F.docx", "F (LNC).docx"):
        (folder / name).write_bytes(b"x")
    assert [p.name for p in app._sources(folder)] == ["A.pdf", "B.epub", "D.EPUB", "E (A5).pdf",
                                                         "F.docx"], app._sources(folder)
    (folder / "G - Volumen 02.pdf").write_bytes(b"x")
    for volume, name in (("2", "copia.docx"), ("3", "sola.docx"), ("2", "corregida.docx")):
        book = convert.Book("G", "", b"", [convert.Block("p", 1, "Texto.")], [], series="Gé", volume=volume)
        convert.write_docx(book, [], folder / name)
    with zipfile.ZipFile(folder / "corregida.docx") as z:
        parts = {name: z.read(name).replace(b"<cp:lastModifiedBy>LightScriptor<", b"<cp:lastModifiedBy>Ana<")
                 for name in z.namelist()}
    with zipfile.ZipFile(folder / "corregida.docx", "w") as z:
        for name, data in parts.items():
            z.writestr(name, data)
    words = {p.name for p in app._sources(folder) if p.suffix == ".docx"}
    assert words == {"F.docx", "corregida.docx", "sola.docx"}, words
    assert app._out(folder / "A.pdf") == folder / "A" and app._out(folder / "B.epub") == folder / "B (LNC)"
    assert app._has_epub(folder / "B.epub") and app._has_epub(folder / "A.pdf") and not app._has_epub(folder / "D.EPUB")


def test_faithful_epub_encoding_cp1252_latin1_and_utf16():
    """Un EPUB con XHTML en windows-1252, OPF en iso-8859-1 o XHTML en UTF-16 con BOM se lee
    sin perder caracteres (tildes, comillas angulares) y al escribir se guarda en UTF-8 con
    su cabecera actualizada."""
    cont = '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'
    def opf_doc(enc="utf-8", title="Título"):
        return (f'<?xml version="1.0" encoding="{enc}"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
                f'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{title}</dc:title><dc:identifier id="id">x</dc:identifier><dc:language>es</dc:language></metadata>'
                f'<manifest><item id="c" href="c.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="c"/></spine></package>')
    def xhtml_doc(body, enc="utf-8"):
        return f'<?xml version="1.0" encoding="{enc}"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>c</title></head><body>{body}</body></html>'

    # Caso windows-1252: sin cambios se conserva idéntico byte a byte; con cambios se reescribe en UTF-8
    p_1252 = TMP / "cp1252.epub"
    raw_original = xhtml_doc("<h1>Capítulo</h1><p>Él dijo: «¿Qué?»</p>", "windows-1252").encode("cp1252")
    with zipfile.ZipFile(p_1252, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", cont)
        z.writestr("OEBPS/content.opf", opf_doc().encode("utf-8"))
        z.writestr("OEBPS/c.xhtml", raw_original)
    b_1252 = convert.analyze(p_1252)
    assert any("Capítulo" in bl.html for bl in b_1252.blocks)
    assert any("«¿Qué?»" in bl.html for bl in b_1252.blocks)
    # Sin cambios: archivo no cambiado sigue byte a byte idéntico
    out_1252_same = TMP / "cp1252-same.epub"
    convert.write_epub(b_1252, [(c, b_1252.blocks[c].title) for c in b_1252.candidates], out_1252_same, style=convert.ORIGINAL)
    with zipfile.ZipFile(out_1252_same) as z:
        assert z.read("OEBPS/c.xhtml") == raw_original
    # Con cambios: archivo cambiado se reescribe en UTF-8 con encoding="utf-8"
    p_block = next(b for b in b_1252.blocks if b.kind == "p")
    p_block.html = "<p>Él dijo: «¡Modificado!»</p>"
    out_1252_changed = TMP / "cp1252-changed.epub"
    convert.write_epub(b_1252, [(c, b_1252.blocks[c].title) for c in b_1252.candidates], out_1252_changed, style=convert.ORIGINAL)
    with zipfile.ZipFile(out_1252_changed) as z:
        raw_changed = z.read("OEBPS/c.xhtml")
        assert b"Cap\xc3\xadtulo" in raw_changed
        assert b"\xc2\xab\xc2\xa1Modificado!\xc2\xbb" in raw_changed
        assert b'encoding="utf-8"' in raw_changed

    # Caso OPF iso-8859-1
    p_latin1 = TMP / "latin1.epub"
    with zipfile.ZipFile(p_latin1, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", cont)
        z.writestr("OEBPS/content.opf", opf_doc(enc="iso-8859-1", title="Canción").encode("latin-1"))
        z.writestr("OEBPS/c.xhtml", xhtml_doc("<h1>A</h1><p>b</p>").encode("utf-8"))
    b_latin1 = convert.analyze(p_latin1)
    assert b_latin1.title == "Canción"
    out_latin1 = TMP / "latin1-out.epub"
    convert.write_epub(b_latin1, [(c, b_latin1.blocks[c].title) for c in b_latin1.candidates], out_latin1, style=convert.ORIGINAL)
    with zipfile.ZipFile(out_latin1) as z:
        raw_opf = z.read("OEBPS/content.opf")
        assert b"Canci\xc3\xb3n" in raw_opf and b'encoding="utf-8"' in raw_opf

    # Caso UTF-16 con BOM
    p_u16 = TMP / "u16.epub"
    with zipfile.ZipFile(p_u16, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", cont)
        z.writestr("OEBPS/content.opf", opf_doc().encode("utf-8"))
        z.writestr("OEBPS/c.xhtml", xhtml_doc("<h1>Capítulo</h1><p>Hola mundo</p>", "utf-16").encode("utf-16"))
    b_u16 = convert.analyze(p_u16)
    assert any("Capítulo" in bl.html for bl in b_u16.blocks)


def test_faithful_parse_redos_linear_time():
    """faithful.TOKEN no sufre de retroceso catastrófico cuando hay atributos repetidos sin cerrar:
    parsear 8000 repeticiones tarda menos de 0.5 s."""
    from lnc.motor import faithful
    import time
    t0 = time.perf_counter()
    faithful.parse("<html><body>" + "<b x " * 8000)
    dt = time.perf_counter() - t0
    assert dt < 0.5, f"faithful.parse tardó demasiado ({dt:.3f} s)"


def test_epub_rebuilt_keeps_pictures_in_the_text_and_its_links():
    """EPUB 2 y Word de un EPUB: el icono de «♥ Vida» sigue en su línea (salía «image Vida» o nada), la lámina que Google
    Docs deja junto a un carácter invisible no se pierde, y la llamada a una nota sigue llevando a ella."""
    def drawing(width, height):
        out = io.BytesIO()
        Image.new("RGB", (width, height), "navy").save(out, "PNG")
        return out.getvalue()
    src = minimal_faithful_epub(TMP / "iconos.epub",
                                '<h1>Capítulo 1: Uno</h1><p><img src="icono.png" alt="image"/> Vida<a href="#n1">1</a></p>'
                                '<p><span>\ufffc</span><span><img src="lamina.png" alt="Image 1"/></span></p>'
                                '<p>Mapa <img src="mapa.png" alt=""/></p><div id="n1"><p>La nota.</p></div>'
                                '<p><a href="#nada">Perdida</a></p><p>Dos <img src="lamina.png" alt=""/>'
                                '<img src="mapa.png" alt=""/></p><p>Ver <a href="#uno">el principio</a></p>'
                                .replace("<h1>", '<h1 id="uno">', 1), nav='<li><a href="c.xhtml">CAPÍTULO 1: UNO</a></li>')
    with zipfile.ZipFile(src, "a") as z:
        for name, size in (("icono", (30, 32)), ("lamina", (300, 400)), ("mapa", (301, 400))):
            z.writestr(f"{name}.png", drawing(*size))
    book = convert.analyze(src)
    assert [b.kind for b in book.blocks] == ["heading", "p", "image", "p", "p", "p", "p", "p"]
    out, word = TMP / "iconos-2.epub", TMP / "iconos.docx"
    write_minimal_faithful(book, out, epub2=True)
    problems = convert.check_epub(out)
    assert not problems, problems
    with zipfile.ZipFile(out) as z:
        text = "".join(z.read(n).decode() for n in z.namelist() if "/sec" in n)
        sizes = {Image.open(io.BytesIO(z.read(f"OEBPS/{name}"))).size for name in re.findall(r'src="(img/[^"]+)"', text)}
    assert sizes == {(30, 32), (300, 400), (301, 400), (301, 800)}, sizes  # dos en un párrafo: una debajo de otra
    start = re.search(r'Ver <a href="#([^"]+)">', text)  # el título es el del índice, y el enlace sigue llevando a él
    assert start and re.search(rf'<h1[^>]*><span id="{start[1]}"></span><span class="num">CAPÍTULO 1</span> <span class="name">'
                               'UNO</span></h1>', text), text  # con su ancla, también en dos líneas
    call, note = re.search(r'class="icono"[^>]*/> Vida<a href="#([^"]+)">1</a>', text), text.index("La nota.")
    assert call and 0 < note - text.index(f'id="{call[1]}"') < 80, text
    assert "<a >Perdida</a>" in text or "<p>Perdida</p>" in text, text
    convert.write_docx(book, faithful_chapters(book), word)
    with zipfile.ZipFile(word) as z:
        body = re.sub(r"<[^>]+>", "", z.read("word/document.xml").decode())
        assert "image" not in body and sum("/media/" in n for n in z.namelist()) == 4, body
    from lnc.motor.faithful import markup
    limit, markup.MAX_IMAGE_PIXELS = markup.MAX_IMAGE_PIXELS, 60_000
    try:  # dos láminas enormes: juntas pasaban del máximo que la app puede abrir
        joined = Image.open(io.BytesIO(markup._stacked([drawing(300, 400)] * 2)))
    finally:
        markup.MAX_IMAGE_PIXELS = limit
    assert 30_000 < joined.width * joined.height <= 60_000 and joined.mode == "RGB", joined
    tall = Image.open(io.BytesIO(markup._stacked([drawing(2, 33_000)] * 2)))  # más alta de lo que admite un JPEG
    assert tall.size == (2, 66_000), tall


def test_scene_break_in_a_heading_or_in_the_index_is_not_a_chapter():
    """Un «※» en un <h2>, o en su propio archivo y con ese nombre en el índice, es un corte de escena: salían ocho
    capítulos llamados «※»."""
    src = minimal_faithful_epub(TMP / "asteriscos.epub", "<h1>Uno</h1><p>A.</p><h2>※</h2><p>B.</p>",
                                nav='<li><a href="c.xhtml">Uno</a></li><li><a href="d.xhtml">※</a></li>')
    with zipfile.ZipFile(src) as z:
        files = {n: z.read(n).decode() for n in z.namelist()}
    files["d.xhtml"] = files["c.xhtml"].replace("<h1>Uno</h1><p>A.</p>", "")
    files["book.opf"] = files["book.opf"].replace("</manifest>", '<item id="d" href="d.xhtml" media-type="application/xhtml+xml"/></manifest>').replace(
        "</spine>", '<itemref idref="d"/></spine>')
    with zipfile.ZipFile(src, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    book = convert.analyze(src)
    assert [book.blocks[k].title for k in book.candidates] == ["Uno"]
    assert [b.kind for b in book.blocks] == ["heading", "p", "break", "p", "break", "p"]


def test_heading_that_is_not_its_index_name_reaches_every_format():
    """La cita de «Frase Final», entera en un <h2>, no se pierde en Word, texto ni EPUB 2; el EPUB fiel no cambia."""
    src = minimal_faithful_epub(TMP / "cita.epub", "<h2>Todo llega.<br/>ANÓNIMO</h2>",
                                nav='<li><a href="c.xhtml">Frase Final</a></li>')
    book = convert.analyze(src)
    assert [(k, book.blocks[k].title) for k in book.candidates] == [(0, "Frase Final")]
    text, second, same = TMP / "cita.txt", TMP / "cita-2.epub", TMP / "cita-fiel.epub"
    convert.write_text(book, faithful_chapters(book), text)
    write_minimal_faithful(book, second, epub2=True)
    write_minimal_faithful(book, same)
    for found in (text.read_text(encoding="utf-8"), epub_text(second)):
        assert "Frase Final" in found and "Todo llega." in found and "ANÓNIMO" in found, found
    with zipfile.ZipFile(src) as old, zipfile.ZipFile(same) as new:
        assert new.read("c.xhtml") == old.read("c.xhtml")
    # el mismo título, partido por sus etiquetas, no se duplica
    src = minimal_faithful_epub(TMP / "versalitas.epub", "<h2>C<small>APÍTULO</small> 1</h2><p>Texto.</p>",
                                nav='<li><a href="c.xhtml">Capítulo 1</a></li>')
    assert [b.kind for b in convert.analyze(src).blocks] == ["heading", "p"]
    # «Arco» no está dicho en «Marco»
    src = minimal_faithful_epub(TMP / "parecidos.epub", "<h2>Arco</h2><p>Texto.</p>",
                                nav='<li><a href="c.xhtml">Marco</a></li>')
    assert [b.html for b in convert.analyze(src).blocks] == ["Marco", "Arco", "Texto."]


def test_additions_to_an_epub2_are_valid_epub2():
    """Portada, sinopsis, índice, notas y separadores que se añaden a un EPUB 2 van sin lo que solo admite EPUB 3, y el
    separador que reemplaza a un dibujo de dentro de un párrafo no mete otro párrafo ahí."""
    drawing = io.BytesIO()
    Image.new("L", (90, 30), 0).save(drawing, "PNG")
    src = minimal_faithful_epub(TMP / "antiguo.epub", "<h1>Uno</h1>" + '<p>Escena.</p><p class="o"><img src="o.png" alt=""/></p>' * 3
                                + "<p>Fin.</p>", version="2.0")
    with zipfile.ZipFile(src, "a") as z:
        z.writestr("o.png", drawing.getvalue())
    for separator in ("Icono del original", "Línea", "* * *"):
        for endnotes in (False, True):
            book = convert.analyze(src)
            assert sum(b.kind == "break" for b in book.blocks) == 3
            book.description = "Una sinopsis."
            book.blocks[-1].html += '<span class="nota">Una nota.</span>'
            out = TMP / "antiguo-nuevo.epub"
            convert.write_epub(book, faithful_chapters(book), out, style=convert.ORIGINAL, separator=separator,
                               endnotes=endnotes, contents=True, synopsis=True, credits=True)
            pages = epub_text(out)
            assert "Una nota." in pages and "Una sinopsis." in pages and "Contenido" in pages
            assert not re.search(r'epub:type|role=|aria-|<section|<aside|<p class="o">\s*<(?:p|hr)\b', pages), pages
            assert endnotes or '<div id="lnc-nota1" class="nota">' in pages  # así va al pie en el PDF


def test_faithful_rewrites_only_the_data_that_changed():
    """Cambiar el volumen no quita la segunda sinopsis, las otras fechas, el subtítulo ni lo de Calibre."""
    from lnc.sesion.conversion import _prepare, _write_checked, _write_options

    src = minimal_faithful_epub(TMP / "datos-ajenos.epub", "<p>Texto.</p>", version="2.0")
    kept = ("<dc:title>Libro</dc:title>", "<dc:title>Subtítulo</dc:title>", "<dc:language>es-VE</dc:language>",
            '<dc:creator opf:file-as="Autora, Una" opf:role="aut">Una Autora</dc:creator>',
            "<dc:description>Uno</dc:description>", "<dc:description>Dos</dc:description>",
            '<dc:date opf:event="publication">2015-03-01</dc:date>', '<dc:date opf:event="modification">2016</dc:date>',
            '<dc:identifier opf:scheme="calibre">0a1b</dc:identifier>',
            '<meta name="calibre:timestamp" content="2016-01-01"/>')
    data = ("\n    ".join(kept) + '\n    <meta name="calibre:series" content="Serie"/>'
            '<meta name="calibre:series_index" content="1"/>')
    with zipfile.ZipFile(src) as z:
        files = {n: z.read(n).decode() for n in z.namelist()}
    files["book.opf"] = (files["book.opf"].replace("<dc:title>Libro</dc:title><dc:language>es</dc:language>", data)
                         .replace("<metadata ", '<metadata xmlns:opf="http://www.idpf.org/2007/opf" '))
    with zipfile.ZipFile(src, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    book, chapters, removed, state = _prepare(src, {"lang": "es"})
    same, moved = TMP / "datos-iguales.epub", TMP / "datos-volumen.epub"
    _write_checked(book, chapters, same, removed, _write_options(state))
    book.volume = "2"
    _write_checked(book, chapters, moved, removed, _write_options(state))
    with zipfile.ZipFile(same) as z:
        assert data in z.read("book.opf").decode()  # sin tocar nada, ni la región del idioma
    with zipfile.ZipFile(moved) as z:
        opf = z.read("book.opf").decode()
    assert [line for line in kept if line not in opf] == []
    assert 'content="2"' in opf and opf.count("calibre:series_index") == 1


def test_faithful_new_title_and_author_keep_the_other_ones():
    """Al cambiar el título, el subtítulo ocupaba su sitio al reabrir el EPUB; al cambiar el autor se iba el narrador, y
    un id de la app ya usado por otro elemento se repetía."""
    src = minimal_faithful_epub(TMP / "creditos.epub", "<p>Texto.</p>")
    data = ('<dc:title id="t">Libro</dc:title><dc:title id="lnc-title">Subtítulo</dc:title>'
            '<dc:language>es</dc:language><dc:creator id="a">Ana</dc:creator>'
            '<meta refines="#a" property="role" scheme="marc:relators">aut</meta>'
            '<dc:contributor id="n">Narradora</dc:contributor>'
            '<meta refines="#n" property="role" scheme="marc:relators">nrt</meta><dc:source id="title2">x</dc:source>')
    with zipfile.ZipFile(src) as z:
        files = {n: z.read(n).decode() for n in z.namelist()}
    files["book.opf"] = files["book.opf"].replace("<dc:title>Libro</dc:title><dc:language>es</dc:language>", data).replace(
        "</manifest>", '<item id = "title" href="d.css" media-type="text/css"/></manifest>')
    files["d.css"] = ""
    with zipfile.ZipFile(src, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    book = convert.analyze(src)
    book.title, book.author, book.original_title = "Libro nuevo", "Eva", "本"
    out = write_minimal_faithful(book, TMP / "creditos-nuevos.epub")
    opf = epub_file(out, "book.opf")
    opf = opf.decode() if isinstance(opf, bytes) else opf
    again = convert.analyze(out)
    assert (again.title, again.author, again.original_title) == ("Libro nuevo", "Eva", "本"), opf
    assert "Subtítulo" in opf and "Narradora" in opf and ">nrt<" in opf and "Ana" not in opf, opf
    ids = re.findall(r'\bid ?= ?"([^"]+)"', opf)
    assert len(ids) == len(set(ids)), ids


def test_cover_in_a_format_word_does_not_read_is_still_the_cover():
    """Una portada declarada en WebP: el libro tomaba otra lámina."""
    webp, plate = io.BytesIO(), io.BytesIO()
    Image.new("RGB", (60, 90), "red").save(webp, "WEBP")
    Image.new("RGB", (60, 90), "blue").save(plate, "PNG")
    src = minimal_faithful_epub(TMP / "portada-webp.epub", '<h1>Uno</h1><p><img src="l.png" alt=""/></p><p>Texto.</p>')
    with zipfile.ZipFile(src) as z:
        files = {n: z.read(n) for n in z.namelist()}
    files["book.opf"] = files["book.opf"].replace(
        b"</manifest>", b'<item id="p" href="p.webp" media-type="image/webp" properties="cover-image"/></manifest>')
    with zipfile.ZipFile(src, "w") as z:
        for name, data in {**files, "p.webp": webp.getvalue(), "l.png": plate.getvalue()}.items():
            z.writestr(name, data)
    book = convert.analyze(src)
    red, _, blue = Image.open(io.BytesIO(book.cover)).convert("RGB").getpixel((30, 45))
    assert book.cover_src == "p.webp" and red > 200 > blue


def test_faithful_opf_namespace_prefix_and_single_quotes():
    """Un OPF con prefijos de namespace (<opf:package>, <opf:manifest>, <opf:item>, <opf:spine>,
    <opf:itemref>) y comillas simples se lee y parchea correctamente conservando el prefijo al
    añadir páginas (como contenido.xhtml)."""
    from lnc.motor import faithful
    cont = '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'
    o = ("<?xml version='1.0' encoding='utf-8'?>"
         "<opf:package xmlns:opf='http://www.idpf.org/2007/opf' xmlns:dc='http://purl.org/dc/elements/1.1/' version='2.0' unique-identifier='id'>"
         "<opf:metadata><dc:title>Prefijo</dc:title><dc:identifier id='id'>x</dc:identifier><dc:language>es</dc:language></opf:metadata>"
         "<opf:manifest>"
         "<opf:item id='a' href='a.xhtml' media-type='application/xhtml+xml'/>"
         "<opf:item id='b' href='b.xhtml' media-type='application/xhtml+xml'/>"
         "</opf:manifest>"
         "<opf:spine><opf:itemref idref='a'/><opf:itemref idref='b'/></opf:spine></opf:package>")
    p = TMP / "prefijo.epub"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", cont)
        z.writestr("OEBPS/content.opf", o)
        z.writestr("OEBPS/a.xhtml", '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><body><h1>A</h1><p>a</p></body></html>')
        z.writestr("OEBPS/b.xhtml", '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><body><h1>B</h1><p>b</p></body></html>')
    book = convert.analyze(p)
    out = TMP / "prefijo-out.epub"
    faithful.write_faithful(book, [(c, book.blocks[c].title) for c in book.candidates], out, contents=True)
    with zipfile.ZipFile(out) as z:
        opf_str = z.read("OEBPS/content.opf").decode()
        assert "lnc/contenido.xhtml" in opf_str, opf_str
        assert "<opf:item " in opf_str
    probs = convert.check_epub(out)
    assert not probs, probs

    book.title, book.series = "Prefijo editado", "Serie"
    faithful.write_faithful(book, faithful_chapters(book), out, title_cover=False)
    opf = ET.fromstring(epub_file(out, "OEBPS/content.opf"))
    ns = "{http://www.idpf.org/2007/opf}"
    dc = "{http://purl.org/dc/elements/1.1/}"
    assert opf.findtext(f"{ns}metadata/{dc}title") == "Prefijo editado"
    series = opf.find(f"{ns}metadata/{ns}meta[@name='calibre:series']")
    assert series.get("content") == "Serie"


def test_faithful_read_epub_missing_ncx_and_zip_errors():
    """read_epub tolera NCX ausente o roto ignorando la tabla sin fallar, y convierte fallos de zip
    (BadZipFile, cifrado) en BookError con mensaje en español."""
    from lnc.motor import faithful
    cont = '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'
    opf_ncx = ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="id">'
               '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>T</dc:title><dc:identifier id="id">x</dc:identifier><dc:language>es</dc:language></metadata>'
               '<manifest><item id="c" href="c.xhtml" media-type="application/xhtml+xml"/><item id="n" href="toc.ncx" media-type="application/x-dtbncx+xml"/></manifest>'
               '<spine toc="n"><itemref idref="c"/></spine></package>')
    # NCX ausente del zip
    p_ncx = TMP / "ncx_ausente.epub"
    with zipfile.ZipFile(p_ncx, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", cont)
        z.writestr("OEBPS/content.opf", opf_ncx)
        z.writestr("OEBPS/c.xhtml", '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><body><h1>Título</h1><p>Texto</p></body></html>')
    book = faithful.read_epub(p_ncx)
    assert book.blocks

    # Archivo que no es zip / corrupto
    p_bad = TMP / "corrupto.epub"
    p_bad.write_bytes(b"PK\x03\x04este archivo esta truncado")
    try:
        faithful.read_epub(p_bad)
        assert False, "debió lanzar BookError"
    except convert.BookError as e:
        assert "no es un EPUB o está dañado" in str(e)


def test_faithful_epub_duplicate_zip_entries():
    """Un EPUB con entradas de zip duplicadas (mismo nombre dos veces) no revienta en write_faithful
    por colisión de CRC, y check_epub avisa de la entrada duplicada."""
    from lnc.motor import faithful
    cont = '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'
    opf = ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>T</dc:title><dc:identifier id="id">x</dc:identifier><dc:language>es</dc:language></metadata>'
           '<manifest><item id="c" href="c.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="c"/></spine></package>')
    p = TMP / "dup.epub"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", cont)
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/c.xhtml", '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><body><h1>Uno</h1><p>primero</p></body></html>')
        z.writestr("OEBPS/c.xhtml", '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><body><h1>Dos</h1><p>segundo</p></body></html>')
    probs = convert.check_epub(p)
    assert any("Entrada duplicada en el zip: OEBPS/c.xhtml" in pr for pr in probs), probs
    book = faithful.read_epub(p)
    out = TMP / "dup-out.epub"
    faithful.write_faithful(book, [(c, book.blocks[c].title) for c in book.candidates], out)
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        assert len(names) == len(set(names)), f"El archivo de salida tiene duplicados: {names}"
    probs_out = convert.check_epub(out)
    assert not any("Entrada duplicada" in pr for pr in probs_out), probs_out


def test_faithful_read_epub_zip_bomb_rejection():
    """read_epub rechaza con BookError en español si una entrada individual supera 300 MB
    o si la suma de entradas descomprimidas supera 1 GB."""
    from lnc.motor import faithful
    cont = '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'
    opf = ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>T</dc:title><dc:identifier id="id">x</dc:identifier><dc:language>es</dc:language></metadata>'
           '<manifest><item id="c" href="c.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="c"/></spine></package>')
    p = TMP / "bomba_zip.epub"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", cont)
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/c.xhtml", '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><body><h1>A</h1><p>b</p></body></html>')
    # Añadir entrada de 301 MB de ceros muy comprimida
    with zipfile.ZipFile(p, "a", zipfile.ZIP_DEFLATED) as z, z.open("OEBPS/huge.bin", "w") as f:
        f.write(b"\0" * (301 * 1024 * 1024))
    try:
        faithful.read_epub(p)
        assert False, "debió rechazar la bomba zip"
    except convert.BookError as e:
        assert "supera el tamaño máximo permitido (300 MB)" in str(e)


def test_epub_of_a_book_without_cover_opens_again():
    """Un libro sin portada (Markdown, Word sin imagen) sale con la que anuncia la ventana, una con su título: cover.jpg
    iba vacío y check_epub callaba. Un EPUB con la portada vacía (los de antes), dañada o cortada se abre y se vuelve a
    escribir con una que se ve, su primera ilustración o la del título: fallaba con «No se pudo abrir la imagen»."""
    from lnc.motor import faithful

    B = convert.Block
    text = [B("heading", 1, "Capítulo 1"), B("p", 1, "Un párrafo.")]
    out, broken, written = (TMP / f"{name}.epub" for name in ("sin-portada", "portada-danada", "portada-salida"))
    book = convert.Book("Sin portada", "", b"", text, [0])
    convert.write_epub(book, [(0, "Capítulo 1")], out)
    titled = convert.text_cover(book)
    assert faithful.cover_data(out) == titled and convert.check_epub(out) == []

    picture = jpeg(80, 120)
    for blocks, expected in ((text, titled), ([*text, B("image", 1, image=picture)], picture)):
        convert.write_epub(convert.Book("Sin portada", "", jpeg(60, 80), blocks, [0]), [(0, "Capítulo 1")], out)
        for bad in (b"", b"no es una imagen", 100, 0):
            if isinstance(bad, int):  # una descarga cortada: el CRC mal o, con el primer byte cambiado, datos que no se descomprimen
                data = bytearray(out.read_bytes())
                with zipfile.ZipFile(out) as z:
                    info = next(i for i in z.infolist() if i.filename.endswith("cover.jpg"))
                data[info.header_offset + 30 + len(info.filename.encode()) + len(info.extra) + bad] = 0xFF
                broken.write_bytes(bytes(data))
            else:
                with zipfile.ZipFile(out) as src, zipfile.ZipFile(broken, "w") as dst:
                    for item in src.infolist():
                        dst.writestr(item, bad if item.filename.endswith("cover.jpg") else src.read(item))
                assert any("cover.jpg" in problem for problem in convert.check_epub(broken)), bad
            again = convert.analyze(str(broken))
            assert any(b.html == "Un párrafo." for b in again.blocks), again.blocks
            convert.write_epub(again, faithful_chapters(again), written)
            assert faithful.cover_data(written) == expected and convert.check_epub(written) == [], (bad, expected[:20])


def test_faithful_epub_without_a_declared_cover_takes_the_chosen_one():
    """Un EPUB de entrada que no declara portada sale con la elegida en la ventana, en la primera página y declarada para
    la biblioteca del lector: se perdía sin avisar. Sin ninguna imagen, con la del título. Sin elegir nada, igual que entró."""
    from lnc.motor import faithful

    B, chosen = convert.Block, jpeg(80, 120)
    out = TMP / "sin-declarar-salida.epub"
    plain = {"typography": False, "style": convert.ORIGINAL, "separator": "Imagen del original", "contents": False}
    for epub2 in (False, True):
        made, bare = TMP / "sin-declarar-antes.epub", TMP / "sin-declarar.epub"
        convert.write_epub(convert.Book("Libro", "", jpeg(60, 90), [B("heading", 1, "Uno"), B("p", 1, "Hola.")], [0]),
                           [(0, "Uno")], made, epub2=epub2)
        with zipfile.ZipFile(made) as src, zipfile.ZipFile(bare, "w") as dst:
            for item in src.infolist():
                data = src.read(item)
                if item.filename.endswith(".opf"):
                    data = re.sub(rb' properties="cover-image"|<meta name="cover"[^>]*/>', b"", data)
                dst.writestr(item, data)
        book = convert.analyze(str(bare))
        convert.write_epub(book, faithful_chapters(book), out, **plain)
        with zipfile.ZipFile(bare) as a, zipfile.ZipFile(out) as b:
            assert all(a.read(n) == b.read(n) for n in b.namelist()), "sin elegir portada debía salir igual"
        book.cover = chosen
        convert.write_epub(book, faithful_chapters(book), out, **plain)
        with zipfile.ZipFile(out) as z:
            _, _, items, order, _ = faithful.package(z)
            assert b'src="portada.jpg"' in z.read(items[order[0]][0]), items[order[0]]
        opf = epub_file(out, "OEBPS/content.opf")
        assert faithful.cover_data(out) == chosen and ('properties="cover-image"' in opf) is not epub2, opf
        assert convert.check_epub(out) == [], convert.check_epub(out)
    source = TMP / "solo-texto.epub"
    cont = '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="a.opf"/></rootfiles></container>'
    with zipfile.ZipFile(source, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", cont)
        z.writestr("a.opf", '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="i"><metadata '
                   'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Solo texto</dc:title><dc:identifier id="i">x'
                   '</dc:identifier><dc:language>es</dc:language></metadata><manifest><item id="c" href="c.xhtml" '
                   'media-type="application/xhtml+xml"/></manifest><spine><itemref idref="c"/></spine></package>')
        z.writestr("c.xhtml", '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>c</title></head><body><h1>Uno</h1>'
                   '<p>Hola.</p></body></html>')
    book = convert.analyze(str(source))
    convert.write_epub(book, faithful_chapters(book), out, **plain)
    assert faithful.cover_data(out) == convert.text_cover(book)
    # el PDF la pide sin la del título: quitada la primera página, no lleva una portada de 0 bytes
    two = TMP / "dos-paginas.epub"
    with zipfile.ZipFile(source) as a, zipfile.ZipFile(two, "w") as b:
        for name in a.namelist():
            data = a.read(name)
            if name == "a.opf":
                data = (data.replace(b"</manifest>", b'<item id="d" href="d.xhtml" media-type="application/xhtml+xml"/></manifest>')
                        .replace(b"</spine>", b'<itemref idref="d"/></spine>'))
            b.writestr(name, data)
        b.writestr("d.xhtml", a.read("c.xhtml").replace(b"Uno", b"Dos"))
    book = convert.analyze(str(two))
    convert.write_epub(book, faithful_chapters(book)[1:], out, removed=[0], title_cover=False, **plain)
    with zipfile.ZipFile(out) as z:
        assert "d.xhtml" in z.namelist() and not [n for n in z.namelist() if "portada" in n], z.namelist()
    assert convert.check_epub(out) == [], convert.check_epub(out)


def test_faithful_separator_subtitle_round_trip_without_duplicates():
    """Un EPUB hecho por la app con un separador como subtítulo, vuelto a abrir: el separador vuelve con su nombre,
    al exportar no se duplica en nav ni en toc.ncx (aunque el separador se rehaga con otro símbolo y conserve su id),
    renombrarlo cambia la entrada y quitarle el nombre la quita."""
    blocks = [convert.Block("heading", 1, "Capítulo 1"), convert.Block("p", 1, "Uno."),
              convert.Block("break", 1, "* * *", title="El encuentro"), convert.Block("p", 1, "Dos."),
              convert.Block("heading", 2, "Capítulo 2"), convert.Block("p", 2, "Tres.")]
    source = TMP / "separador_subtitulo_origen.epub"
    convert.write_epub(convert.Book("Libro", "Autor", jpeg(60, 90), blocks, [0, 4]), [(0, "Capítulo 1"), (4, "Capítulo 2")],
                       source, contents=True)
    book = convert.analyze(source)
    k = next(k for k, b in enumerate(book.blocks) if b.kind == "break")
    assert book.blocks[k].title == "El encuentro"

    def index_of(path):
        nav, ncx, sec = (epub_file(path, f"OEBPS/{name}") for name in ("nav.xhtml", "toc.ncx", "sec001.xhtml"))
        return re.findall(r'<a href="([^"]+)">([^<]+)</a>', nav), re.findall(r"<text>([^<]+)</text>", ncx), sec

    for n, (title, separator) in enumerate([("El encuentro", "Según el estilo"), ("El encuentro", "❖"),
                                            ("Otro nombre", "❖"), ("", "❖")]):
        book.blocks[k].title = title
        out = TMP / f"separador_subtitulo_vuelta_{n}.epub"
        convert.write_epub(book, faithful_chapters(book), out, contents=True, separator=separator)
        nav, ncx, sec = index_of(out)
        assert [label for href, label in nav if "#t2" in href] == ([title] if title else []), nav
        assert [x for x in ncx if x in ("El encuentro", "Otro nombre")] == ([title] if title else []), ncx
        assert 'id="t2"' in sec, sec  # rehecho con otro símbolo, con el id del original
        with zipfile.ZipFile(out) as z:
            page = z.read(next(n for n in z.namelist() if n.endswith("contenido.xhtml"))).decode("utf-8")
        chapter_one = page.split("Capítulo 2")[0]  # el subtítulo, bajo su capítulo y solo bajo él
        assert (title in chapter_one if title else "El encuentro" not in page), page
        assert convert.check_epub(out) == [], convert.check_epub(out)


def classed_title_epub(path, body='<h1 class="t">Chapter 1: A Topic</h1><p>Uno.</p><p>Dos.</p>',
                       css=".t { text-align: left; text-indent: 0; font-weight: bold; font-size: 1.2em }"):
    """EPUB de un capítulo con el título con su propia clase: a la izquierda, sangrado y en negrita."""
    minimal_faithful_epub(path, body)
    with zipfile.ZipFile(path) as z:
        files = {n: z.read(n) for n in z.namelist()}
    files["e.css"] = css.encode()
    files["book.opf"] = files["book.opf"].replace(
        b"</manifest>", b'<item id="e" href="e.css" media-type="text/css"/></manifest>')
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return path


def test_window_sheet_draws_titles_as_the_rebuilt_epub():
    """Con «Estilo de la aplicación» el EPUB escribe los títulos sin su clase, con el estilo del libro: «Hoja» los seguía
    dibujando con la del original (a la izquierda, sin adornos). El número y el nombre van en dos líneas, cada uno con
    su letra, como en el EPUB. Con «Diseño original», y al volver a él, manda la suya. Abrir y cambiar de estilo no
    cuenta como cambio del texto."""
    from PySide6.QtCore import Qt
    from lnc.ventana import app

    src = classed_title_epub(TMP / "titulo-con-clase.epub")
    root, window = visible_window()
    try:
        window.pdf = src
        window.show_book(convert.analyze(src))
        window.style_var.set("Novela ligera")
        ed = app.TextEditor(window, "0", 0, len(window.book.blocks))
        window.text_editor = ed
        sheet, loaded = ed.sheet, ed.sheet.content()

        def shown():
            block = sheet.document().firstBlock()
            lines = [block.layout().lineAt(n) for n in range(block.layout().lineCount())]
            families = {r.format.fontFamilies()[0] for r in block.layout().formats() if r.format.fontFamilies()}
            return (bool(block.blockFormat().alignment() & Qt.AlignmentFlag.AlignHCenter), families,
                    [(block.text()[at:at + n.textLength()], round(n.ascent())) for n in lines
                     for at in (n.textStart(),)])
        original = shown()
        window.epub_style_var.set(app.EPUB_STYLE_APP)
        rebuilt = shown()
        same = sheet.content() == loaded and not sheet.changed_blocks()
        window.epub_style_var.set(app.EPUB_STYLE_ORIGINAL)
        back = shown()
        ed.win.done(0)
    finally:
        window.close()
    assert not original[0] and back == original, (original, back)
    assert len(original[2]) == 1 and original[1] == {"Times New Roman"}, original  # sin letra propia, la del lector
    (number, small), (name, big) = rebuilt[2]
    assert rebuilt[0] and (number, name) == ("Chapter 1: ", "A Topic") and small < big, rebuilt
    assert rebuilt[1] == {"Times New Roman"} and same, rebuilt


def test_window_sheet_changes_design_as_if_opened_with_it():
    """Cambiar de diseño con el editor abierto: el título se quedaba con la letra, el color, la cursiva y el tamaño del
    otro diseño, y la cursiva de su clase pasaba al texto como si alguien la hubiera puesto (<i>). Ahora se ve igual que
    al abrirlo ya con ese diseño, y el texto no cambia."""
    from lnc.ventana import app

    css = (".t { font-weight: 400; font-style: italic; color: #cc0000; font-size: 1.2em; font-family: Georgia }"
           ".c { font-style: italic }")
    src = classed_title_epub(TMP / "titulo-cambia-de-diseño.epub",
                             '<h1 class="t">Chapter 1: A Topic</h1><p class="c">Uno.</p>', css)
    designs = app.EPUB_STYLE_ORIGINAL, app.EPUB_STYLE_APP
    live, fresh, texts, changed = {}, {}, set(), []
    root, window = visible_window()

    def shown(sheet):
        texts.add(sheet.content())
        changed.extend(b.text() for b in sheet.changed_blocks())
        return [(r.start, r.length, round(f.fontPointSize(), 2), f.fontItalic(), f.fontWeight(), f.fontFamilies(),
                 f.foreground().color().name()) for r in sheet.document().firstBlock().layout().formats()
                for f in (r.format,)]
    try:
        window.pdf = src
        window.show_book(convert.analyze(src))
        for first, second in (designs, designs[::-1]):
            window.epub_style_var.set(first)
            window.style_var.set("Novela ligera")
            ed = window.text_editor = app.TextEditor(window, "0", 0, len(window.book.blocks))
            fresh[first] = shown(ed.sheet)
            window.epub_style_var.set(second)
            window.style_var.set("Novela ligera")
            ed.apply_heading_style()
            live[second] = shown(ed.sheet)
            ed.win.done(0)
    finally:
        window.epub_style_var.set(app.EPUB_STYLE_ORIGINAL)  # la serie recordaría el otro para las demás pruebas
        window.close()
    assert live == fresh and fresh[designs[0]] != fresh[designs[1]], (live, fresh)
    assert len(texts) == 1 and not changed, (texts, changed)


def test_window_sheet_draws_each_title_with_the_tag_of_the_epub():
    """En un EPUB con su diseño, un <h5> y un subtítulo nuevo se dibujaban como el título del capítulo. La hoja (y la
    hoja web, que usa lo mismo) toma la etiqueta con la que sale en el EPUB, también tras guardar y volver a abrir."""
    from lnc.editor import editor
    from lnc.ventana import app
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest

    src = classed_title_epub(TMP / "etiquetas-de-titulos.epub",
                             "<h1>Uno</h1><p>Texto.</p><h5>Cinco</h5><p>Más.</p><h1>Dos</h1><p>Final.</p>",
                             "h1 { color: #cc0000 } h5 { color: #0000cc }")
    root, window = visible_window()

    def tags(ed):
        """({título: etiqueta en la hoja}, {título: etiqueta en el EPUB}, color con que se dibuja el <h5>)."""
        sheet, ink = {}, None
        for block in ed.blocks():
            if block.blockFormat().property(editor.HEADING):
                sheet[block.text()] = editor.title_tag(block)[0]
                if block.text() == "Cinco":
                    ink = [r.format.foreground().color().name() for r in block.layout().formats()][0]
        data, path, _ = ed.chapter_epub(ed.sheet.content(), TMP / "etiquetas-vista.epub", stamp=False)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return sheet, {m[2]: m[1] for m in re.finditer(r"<(h\d)[^>]*>([^<]*)</h\d>", z.read(path).decode())}, ink
    try:
        window.pdf = src
        window.show_book(convert.analyze(src))
        ed = app.TextEditor(window, "0", 0, len(window.book.blocks))
        for after, text in (("Dos", "Parte"), ("Final.", "Otra")):  # detrás de un <h1> y de un párrafo
            block = next(b for b in ed.blocks() if b.text() == after)
            cursor = QTextCursor(block)
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            ed.sheet.setTextCursor(cursor)
            QTest.keyClick(ed.sheet, Qt.Key.Key_Return)
            QTest.keyClicks(ed.sheet, text)
            ed.sheet.set_heading("Subtítulo")
        before = tags(ed)
        ed.save()
        root.update()
        ed = app.TextEditor(window, "0", 0, len(window.book.blocks))
        again, dirty = tags(ed), ed.dirty()  # el tipo de «Parte» se perdía: abría con cambios y Aceptar la hacía capítulo
        ed.win.done(0)
    finally:
        window.close()
    assert before[0] == before[1] == {"Uno": "h1", "Cinco": "h5", "Dos": "h1", "Parte": "h2", "Otra": "h2"}, before
    assert before[2] == "#0000cc" and again == before and not dirty, (before, again, dirty)


def css_in_the_editor(ed, text):
    """Escribe text en el CSS del EPUB desde el editor y lo aplica sin guardar («Vista previa»)."""
    ed.show_file("e.css")
    ed.css_panel.parts["code"].setPlainText(text)
    assert ed.css_panel.parts["preview"]()


def letters_shown(block):
    """[(texto, grosor, cursiva, color, tamaño)] de un párrafo de «Hoja», con lo que solo está pintado."""
    from lnc.editor.editor.formats import size_of

    out, it = [], block.begin()
    while not it.atEnd():
        piece, f = it.fragment(), it.fragment().charFormat()
        size, at = size_of(f), piece.position() - block.position()
        for drawn in block.layout().formats():
            if drawn.start <= at < drawn.start + drawn.length:
                f.merge(drawn.format)
        out.append((piece.text(), f.fontWeight(), f.fontItalic(), f.foreground().color().name(), size))
        it += 1
    return out


CLASSED = ('<h1 class="t">Chapter 1: A Topic</h1><p class="c">Uno <span class="c">dos</span>.</p>'
           '<p>Tres <span class="c">cuatro</span>.</p><div><p>Cinco <b class="c">seis</b>.</p></div>')


def test_window_sheet_follows_the_edited_css():
    """El CSS del EPUB cambiado en la ventana CSS, con el editor abierto: los títulos, los párrafos, sus letras y lo que
    reciben de «p», <body> o un <div> se ven en «Hoja» como al volver a abrirlo, y Cancelar lo deshace. El texto no cambia: la negrita
    que una clase deja de tener no la quitó nadie. Al guardar, la lista marca el título que ya no se ve."""
    from PySide6.QtCore import Qt

    from lnc.ventana import app

    css = (".t { color: #cc0000; text-align: center } .c { text-align: center; text-indent: 2em; font-weight: bold }"
           " p { text-indent: 1em } div { text-align: center }")
    edited = (".t { color: #0000cc; text-align: right; font-style: italic } .c { text-align: right; margin-left: 2em;"
              " font-style: normal; color: #00aa00 } p { text-indent: 3em; text-align: justify; font-weight: bold }"
              " div { text-align: right; color: #7700aa } body { font-style: italic; color: #aa0000 }")
    src = classed_title_epub(TMP / "css-cambiado.epub", CLASSED, css)
    root, window = visible_window()
    texts, dirty = set(), []

    def shown(ed):
        texts.add(ed.sheet.content())
        dirty.append(ed.dirty())
        ink = [(f.foreground().color().name(), f.fontItalic()) for r in ed.sheet.document().firstBlock().layout().formats()
               for f in (r.format,)][0]
        return *ink, [(f.alignment(), round(f.textIndent()), round(f.leftMargin()), letters_shown(b))
                      for b in ed.blocks() for f in (b.blockFormat(),)]

    def opened():
        return app.TextEditor(window, "0", 0, len(window.book.blocks))
    try:
        window.pdf = src
        window.show_book(convert.analyze(src))
        ed = opened()
        first = shown(ed)
        css_in_the_editor(ed, edited)
        live = shown(ed)
        ed.css_panel.parts["cancel"].click()
        cancelled = shown(ed)
        css_in_the_editor(ed, edited)
        ed.css_panel.parts["save"].click()
        saved = shown(ed)
        ed.win.done(0)
        ed = opened()
        again = shown(ed)
        css_in_the_editor(ed, ".t { display: none }")  # ya no se hereda nada
        plain = shown(ed)[2][1:]
        ed.css_panel.parts["save"].click()
        hidden = "hidden" in window.tree.item("0")["tags"]
        ed.win.done(0)
        ed = opened()
        reopened = shown(ed)[2][1:]
        ed.win.done(0)
    finally:
        window.close()
    assert first[0] == "#cc0000" and again[0] == "#0000cc" and first[2] != again[2], (first, again)
    assert live == saved == again and cancelled == first, (first, live, cancelled, saved, again)
    seen = [[letter[1:4] for letter in letters[:2]] for *_, letters in again[2][1:]]
    red, purple, green = (700, True, "#aa0000"), (700, True, "#7700aa"), (700, False, "#00aa00")
    assert seen == [[green, green], [red, green], [purple, green]], seen
    sides = [[where for where, *_ in look[2][1:]] for look in (first, again)]
    left, right, center, justify = (Qt.AlignmentFlag[f"Align{name}"] for name in ("Left", "Right", "HCenter", "Justify"))
    assert sides == [[center, left, center], [right, justify, justify]], sides
    assert plain == reopened, (plain, reopened)
    assert len(texts) == 1 and not any(dirty) and hidden, (texts, dirty, hidden)


def test_window_sheet_css_change_keeps_edits_and_undo():
    """Con cambios hechos, otro CSS con el editor abierto no toca lo puesto con la cinta ni ningún paso de Ctrl+Z y
    Ctrl+Y: cada letra se lee con el CSS con que se puso. Tras deshacer, la siguiente edición pone el CSS de ahora."""
    from lnc.ventana import app

    src = classed_title_epub(TMP / "css-deshacer.epub", CLASSED, ".c { font-weight: bold }")
    root, window = visible_window()
    try:
        window.pdf = src
        window.show_book(convert.analyze(src))
        ed = app.TextEditor(window, "0", 0, len(window.book.blocks))
        sheet = ed.sheet

        def at(word):
            cursor = sheet.textCursor()
            cursor.setPosition(sheet.toPlainText().index(word))
            cursor.movePosition(cursor.MoveOperation.EndOfWord, cursor.MoveMode.KeepAnchor)
            sheet.setTextCursor(cursor)

        steps = [sheet.content()]
        at("cuatro")
        sheet.toggle_bold()  # quita la negrita de la clase: <span style="font-weight: normal">
        steps.append(sheet.content())
        at("Tres")
        sheet.toggle_italic()
        steps.append(sheet.content())
        css_in_the_editor(ed, ".c { color: #00aa00; font-style: italic }")
        seen = [sheet.content()]
        colors = [letters_shown(b)[-2][3] for b in list(ed.blocks())[1:]]
        for step in (sheet.undo, sheet.undo, sheet.redo, sheet.redo, sheet.undo, sheet.undo):
            step()
            seen.append(sheet.content())
        at("Uno")
        sheet.insertPlainText("Un")
        colors += [letters_shown(b)[-2][3] for b in list(ed.blocks())[1:]]
        last = sheet.content()
        ed.win.done(0)
    finally:
        window.close()
    zero, one, two = steps
    assert len(set(steps)) == 3 and seen == [two, one, zero, one, two, one, zero], (steps, seen)
    assert colors == ["#00aa00"] * 6 and last == zero.replace("Uno", "Un"), (colors, last)


TABLED = ('<h1>Cap</h1><p>Uno</p><p><a href="#x">Ver</a></p><a class="k" href="c.xhtml">Enlace</a><table class="tabla">'
          '<!-- rejilla --><thead><tr><th>Objeto</th><th>Efecto</th></tr></thead><tbody><tr><td id="x">Poción</td><td/></tr>'
          '</tbody></table><table><tr><td><p>Mixta</p></td><td>Celda</td></tr></table>'
          '<figure><figcaption class="k">Pie</figcaption></figure><p>Fin</p>')


def test_window_sheet_draws_and_edits_the_tables_of_an_epub():
    """«Hoja» enseñaba cada celda de un EPUB como un párrafo con su etiqueta («<td>Poción»), y al cambiarla el libro
    llevaba «&lt;td&gt;» escrito. Ahora la tabla es una tabla; una celda suelta o un pie de foto, solo su texto; y lo
    cambiado se escribe en su elemento, también el enlace que no va en un párrafo (se anidaba). Al reabrir el editor, las
    celdas siguen sin sangría. Rehecho («Estilo de la aplicación», EPUB 2), la tabla sigue y sus enlaces también."""
    from lnc.ventana import app

    src = classed_title_epub(TMP / "tabla-hoja.epub", TABLED, ".k { color: #cc0000 } p { text-indent: 2em }")
    root, window = visible_window()
    try:
        window.pdf = src
        window.show_book(convert.analyze(src))
        ed = app.TextEditor(window, "0", 0, len(window.book.blocks))
        sheet = ed.sheet
        shown, clean = sheet.toPlainText(), not ed.dirty()
        for word in ("Enlace", "Celda", "Pie", "Objeto", "Poción"):  # la tabla, lo último
            cursor = sheet.textCursor()
            cursor.setPosition(sheet.toPlainText().index(word) + len(word))
            sheet.setTextCursor(cursor)
            sheet.insertPlainText("s")
        ed.save()
        book = window.book
        ed = app.TextEditor(window, "0", 0, len(book.blocks))
        indents = {b.text(): b.blockFormat().textIndent() > 0 for b in ed.blocks()}
        ed.win.done(0)
    finally:
        window.close()
    assert clean and "<" not in shown, shown
    assert indents["Uno"] and not indents["Objetos"] and not indents["Pocións"], indents
    out = TMP / "tabla-hoja-editada.epub"
    convert.write_epub(book, faithful_chapters(book), out, style=convert.ORIGINAL, contents=False)
    wanted = TABLED.replace("<!-- rejilla -->", "").replace("<td/>", "<td></td>")
    for word in ("Enlace<", "Objeto<", "Poción<", "Celda<", "Pie<"):
        wanted = wanted.replace(word, word[:-1] + "s<")
    page = epub_file(out, "c.xhtml")
    assert wanted in page and not convert.check_epub(out), (page, convert.check_epub(out))
    for options in ({"rebuild_epub": True}, {"epub2": True}):
        convert.write_epub(book, faithful_chapters(book), out, contents=False, **options)
        with zipfile.ZipFile(out) as z:
            page = next(z.read(n).decode() for n in z.namelist() if n.endswith(".xhtml") and "Pocións" in z.read(n).decode())
        target = re.search(r'<a href="#([^"]+)">Ver</a>', page)
        assert re.search(r'<table class="tabla">.*Objetos</th><th>Efecto</th>.*<td>Pocións</td><td></td></tr>', page), page
        assert target and f'id="{target[1]}"' in page and not convert.check_epub(out), (page, convert.check_epub(out))


FICHA = ('<h1>Cap</h1><p>Uno</p><table class="ficha"><tr class="par"><th>Nombre</th><td><p class="c" id="q">Kai</p><p>Mago</p>'
         '</td></tr><tr><th>Nivel</th><td>5 <img src="i.png" alt=""/></td></tr></table><p>Fin</p>')


def test_window_sheet_draws_an_epub_table_as_its_css():
    """Una tabla de un EPUB se ve en «Hoja» con el CSS de su clase, sus filas y sus celdas («.ficha tr.par td»), también al
    cambiarlo con el editor abierto, y con los párrafos y las imágenes de las celdas, que antes la deshacían en párrafos
    sueltos. Escribir en ella cambia solo ese párrafo, uno nuevo repite la etiqueta del suyo, y los botones de la tabla
    ganan al CSS sin perder las clases ni los <th>."""
    from PySide6.QtCore import Qt

    from lnc.ventana import app

    css = ("p { text-indent: 2em; text-align: justify } table.ficha { width: 60%; margin: 0 auto; background: #102030; color: #ffffff }"
           " .ficha td, .ficha th { border: 2px solid #ff0000 } .ficha .c { font-weight: bold; text-align: center }"
           " .ficha > tr.par > td { background-color: #004400; border-color: #0000ff; text-align: right }")
    src = classed_title_epub(TMP / "ficha.epub", FICHA, css)
    picture = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(picture, "PNG")
    with zipfile.ZipFile(src, "a") as z:
        z.writestr("i.png", picture.getvalue())
    root, window = visible_window()

    def opened():
        return app.TextEditor(window, "0", 0, len(window.book.blocks))

    def table_of(ed):
        return next(t for t in ed.sheet.document().rootFrame().childFrames() if hasattr(t, "cellAt"))

    def shown(ed):
        """[(fondo, borde, [(alineación, sangrado, letras)])] de cada celda, y el ancho de la tabla."""
        table, out = table_of(ed), []
        for n in range(table.rows() * 2):
            cell, lines = table.cellAt(n // 2, n % 2), []
            f, b = cell.format().toTableCellFormat(), cell.firstCursorPosition().block()
            while b.position() <= cell.lastPosition():
                lines.append((b.blockFormat().alignment(), b.blockFormat().textIndent() > 0, letters_shown(b)))
                b = b.next()
            out.append((f.background().color().name(), (f.leftBorder(), f.leftBorderBrush().color().name()), lines))
        return out, table.format().width().rawValue()

    def write(ed, after, text):
        cursor = ed.sheet.textCursor()
        cursor.setPosition(ed.sheet.toPlainText().index(after) + len(after))
        ed.sheet.setTextCursor(cursor)
        for n, line in enumerate(text.split("\n")):
            if n:
                ed.sheet.textCursor().insertBlock()
            ed.sheet.insertPlainText(line)
    try:
        window.pdf = src
        window.show_book(convert.analyze(src))
        ed = opened()
        first, text = shown(ed), ed.sheet.content()
        css_in_the_editor(ed, css.replace("#ff0000", "#00ff00").replace("60%", "80%").replace("bold", "normal"))
        live, same = shown(ed), ed.sheet.content() == text and not ed.dirty()
        ed.css_panel.parts["save"].click()
        ed.win.done(0)
        ed = opened()
        again = shown(ed)
        write(ed, "Kai", "")
        cursor = ed.sheet.textCursor()
        cursor.movePosition(cursor.MoveOperation.StartOfBlock, cursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()  # vacía, la celda conserva las letras de su párrafo
        ed.sheet.insertPlainText("Kais")
        write(ed, "Mago", "\nElfo")
        typed = ed.sheet.content()
        write(ed, "Nivel", "")
        ed.sheet.insert_row()
        write(ed, "Elfo", "")
        ed.sheet.align_cells("i")
        tools, line = shown(ed)[0], ed.sheet.content().split("\n\n")[2]
        ed.save()
        book = window.book
    finally:
        window.close()
    left, center, justify = (Qt.AlignmentFlag[f"Align{name}"] for name in ("Left", "HCenter", "Justify"))
    (name, kai, level, five), width = first
    assert width == 60 and [cell[0] for cell in first[0]] == ["#102030", "#004400", "#102030", "#102030"], first
    assert [cell[1] for cell in first[0]] == [(2, "#ff0000"), (2, "#0000ff"), (2, "#ff0000"), (2, "#ff0000")], first
    assert name[2] == [(center, False, [("Nombre", 700, False, "#ffffff", 1.0)])], name
    assert kai[2] == [(center, True, [("Kai", 700, False, "#ffffff", 1.0)]),
                      (justify, True, [("Mago", 400, False, "#ffffff", 1.0)])], kai
    assert [piece[0] for piece in five[2][0][2]] == ["5 ", "\ufffc"], five
    assert same and live == again != first and again[1] == 80 and again[0][0][1] == (2, "#00ff00"), (same, live, again)
    edited = FICHA[FICHA.index("<table"):FICHA.index("<p>Fin")].replace("Kai", "Kais").replace(
        "<p>Mago</p>", "<p>Mago</p><p>Elfo</p>")
    assert typed.split("\n\n")[2] + "</table>" == edited, typed
    assert line.count('<tr class="par">') == 1 and line.count("<th>") == 3, line
    # la fila nueva rehace la tabla: sus celdas no toman la alineación de los párrafos de alrededor
    assert [[side for side, *_ in cell[2]] for cell in tools] == [
        [center], [left] * 3, [center], [left], [center], [left]], tools
    out = TMP / "ficha-editada.epub"
    convert.write_epub(book, faithful_chapters(book), out, style=convert.ORIGINAL, contents=False)
    assert line in epub_file(out, "c.xhtml") and '<img src="i.png" alt=""/>' in line, (line, epub_file(out, "c.xhtml"))


def test_review_from_before_whole_tables_is_carried_over():
    """Una revisión de cuando cada celda de un EPUB era un bloque: lo cambiado fuera de las tablas pasa a los bloques de
    ahora; si cambió una celda, el libro conserva sus celdas sueltas, y la celda, que llevaba su etiqueta escrita, se
    cura."""
    from lnc.sesion import migrate, review
    from lnc.sesion.conversion import _prepare
    from lnc.util import sidefiles

    cells = ('Nuevo\n\n<a href="#x">Ver</a>\n\n<a class="k" href="c.xhtml">Enlace\n\n<th>Objeto\n\n<th>Efecto\n\n'
             '<td id="x">Poción\n\nMixta\n\n<td>Celda\n\n<figcaption class="k">Pie')
    pages = {}
    for name, edits in (("fuera", [[10, 11, "Final", "exacto"], [1, 2, "Primero", "exacto"]]),
                        ("celda", [[10, 11, "Final", "exacto"], [6, 7, '<td id="x">Pócima', "exacto"]]),
                        ("abarca", [[2, 10, cells, "exacto"]])):
        src = classed_title_epub(TMP / f"tabla-revision-{name}.epub", TABLED, "")
        old, rows = convert.analyze(src), {"0": ["Capítulo", "Cap", ""]}
        loose = old.blocks = convert.uncredited(old)[0]
        for start, end, text, _ in edits:
            convert.edit_section(old, start, end, text, exact=True)
        sidefiles.write_json(review._review_path(src), {
            "pdf": review._fingerprint(src), "faithful": True, "blocks": 11, "edits": edits, "rows": rows,
            "anchors": migrate.build_anchors(old, loose, rows, edits, None)})
        book, chapters, _, state = _prepare(src, {})
        assert not state.get("_stale") and len(chapters) == 1, (name, state)
        out = TMP / f"tabla-revision-{name}-out.epub"
        convert.write_epub(book, chapters, out, style=convert.ORIGINAL, contents=False)
        pages[name] = epub_file(out, "c.xhtml")
    assert TABLED.replace("Uno", "Primero").replace("Fin<", "Final<") in pages["fuera"], pages["fuera"]
    assert TABLED.replace("Poción", "Pócima").replace("Fin<", "Final<") in pages["celda"], pages["celda"]
    assert TABLED[TABLED.index("<p><a"):] in pages["abarca"] and "<p>Nuevo</p>" in pages["abarca"], pages["abarca"]


def test_websheet_draws_titles_as_the_epub():
    """«Hoja web» llevaba siempre el estilo «Clásico», con el título en una línea: ahora, el estilo, la letra y las dos
    líneas del EPUB que sale. Escribir en el título, partirlo con Intro o borrar entre el número y el nombre cambia solo
    eso, sin dejar en el texto lo puesto para dibujarlo."""
    from lnc.ventana import app

    src = classed_title_epub(TMP / "titulo-hoja-web.epub")
    with with_chromium():
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            window.epub_style_var.set(app.EPUB_STYLE_APP)
            window.style_var.set("Novela ligera")
            window.heading_font_var.set("Eagle Lake")
            ed = web_editor(window, 0)
            text = ed.web_base
            shown = js(ed.web, "(function(){var h=document.querySelector('#lnc-sheet h1'),n=h.querySelector('.num'),"
                               "m=h.querySelector('.name'),c=getComputedStyle(n);return [h.innerText,c.fontVariantCaps,"
                               "getComputedStyle(m).fontFamily,n.getBoundingClientRect().bottom<="
                               "m.getBoundingClientRect().top,document.fonts.check('16px Titulos')].join('|');})()")
            js(ed.web, "(function(){lnc.select(0, 11, 11);document.execCommand('insertText',false,'New ');return 1;})()")
            wait_for(lambda: "New" in ed.sheet.dumped(), 3)
            typed = ed.sheet.dumped()
            js(ed.web, "(function(){lnc.select(0, 15, 15);document.execCommand('insertParagraph');"
                       "lnc.select(0, 11, 11);document.execCommand('delete');return 1;})()")
            wait_for(lambda: "1:New" in ed.sheet.dumped(), 3)
            split = ed.sheet.dumped()
            # Intro con el cursor puesto sobre el bloque del nombre y no en su texto, como lo deja Chromium a veces
            js(ed.web, "(function(){var t=document.querySelector('#lnc-sheet h1');t.innerHTML='<span class=\"num\" "
                       "data-lnc-part=\"true\">Chapter 1</span><span class=\"lnc-gap\" data-lnc-part=\"true\">: </span>"
                       "<span class=\"name\" data-lnc-part=\"true\">Before</span>';var n=t.querySelector('.name');"
                       "getSelection().setBaseAndExtent(n,1,n,1);document.execCommand('insertText',false,' after');"
                       "getSelection().setBaseAndExtent(n,0,n,0);document.execCommand('insertParagraph');return 1;})()")
            wait_for(lambda: "Before after" in ed.sheet.dumped(), 3)
            on_span = ed.sheet.dumped()
            ed.win.done(0)
        finally:
            window.epub_style_var.set(app.EPUB_STYLE_ORIGINAL)  # la serie recordaría el otro para las demás pruebas
            window.close()
    assert text.split("\n\n")[0] == '<h1 class="t">Chapter 1: A Topic', text
    assert shown == "Chapter 1\nA Topic|small-caps|Titulos, serif|true|true", shown
    assert typed == text.replace("A Topic", "New A Topic"), typed
    assert split.split("\n\n")[:2] == ['<h1 class="t">Chapter 1:New', '<h1 class="t">A Topic'], split
    assert on_span.split("\n\n")[:2] == ['<h1 class="t">Chapter 1:', '<h1 class="t">Before after'], on_span


def test_window_code_view_of_a_new_chapter_in_an_epub():
    """«Código HTML» de un EPUB con toda la página en una línea, y de un capítulo añadido a él (sin archivo en el
    original, acaba en «</h1></body>»): el texto se tomaba por la cabecera o el pie y la vista fallaba con «list index
    out of range». Se ve entero y lo cambiado en el código llega a la hoja."""
    from lnc.ventana import app

    src = classed_title_epub(TMP / "capitulo-nuevo.epub")
    root, window = visible_window()

    def code_edit(ed, old, new):
        ed.show_view(1)
        code = ed.code.toPlainText()
        ed.code.setPlainText(code.replace(old, new))
        ed.show_view(0)
        return code, ed.sheet.content()
    try:
        window.pdf = src
        window.show_book(convert.analyze(src))
        ed = app.TextEditor(window, "0", 0, len(window.book.blocks))
        whole = code_edit(ed, "Uno.", "Primero.")
        ed.sheet.moveCursor(ed.sheet.textCursor().MoveOperation.End)
        ed.sheet.insert_hidden_title("Mapa")  # un capítulo delante de «Dos.»
        ed.save()
        root.update()
        k = next(n for n, b in enumerate(window.book.blocks) if b.html == "Mapa")
        ed = app.TextEditor(window, str(k), *window.section_bounds(k))
        new = code_edit(ed, "Mapa", "Plano")
        ed.save()
    finally:
        window.close()
    assert "Uno." in whole[0] and "Dos." in whole[0], whole
    assert whole[1].split("\n\n")[1:] == ["Primero.", "Dos."], whole
    assert "Mapa" in new[0] and "Dos." in new[0], new
    assert new[1] == f"{convert.HIDDEN_TITLE}Plano\n\nDos.", new


def said(book):
    return [convert._plain(b) for b in book.blocks if b.kind in ("p", "heading") and b.src[3:4] != (-1,)]


def test_epub_text_outside_a_paragraph_is_not_lost():
    """El laboratorio encontró párrafos que desaparecían sin aviso al abrir: sin cerrar, sueltos junto a una lista, sueltos
    en la página y en un CDATA."""
    cases = {
        "sin-cerrar": ("<h1>Uno</h1><p>Primero.<p>Segundo.<div><p>Tercero.</div>",
                       ["Uno", "Primero.", "Segundo.", "Tercero."]),
        "lista": ("<ul><li>Uno <b>más</b><ul><li>Dos</li></ul>Tres</li></ul>", ["Uno más", "Dos", "Tres"]),
        "suelto": ("Antes.<br/>Sigue.<p>Dentro.</p>Después.", ["Antes. Sigue.", "Dentro.", "Después."]),
        "cdata": ("<p>Uno.</p><p><![CDATA[Dos & tres.]]></p>", ["Uno.", "Dos & tres."]),
    }
    for name, (body, expected) in cases.items():
        src = minimal_faithful_epub(TMP / f"{name}.epub", body)
        book = convert.analyze(src)
        assert said(book) == expected, (name, said(book))
        same = write_minimal_faithful(book, TMP / f"{name}-igual.epub")
        assert epub_file(same, "c.xhtml") == epub_file(src, "c.xhtml"), name
        block = next(b for b in book.blocks if convert._plain(b) == expected[-1])
        block.html = "Cambiado."
        again = convert.analyze(write_minimal_faithful(book, TMP / f"{name}-otro.epub"))
        assert said(again) == [*expected[:-1], "Cambiado."], (name, said(again))
        rebuilt = TMP / f"{name}-rehecho.epub"
        convert.write_epub(book, faithful_chapters(book), rebuilt, rebuild_epub=True, title_cover=False, contents=False)
        text = " ".join(said(convert.analyze(rebuilt)))
        assert all(line in text for line in expected[:-1]), (name, text)


def test_faithful_edit_keeps_the_class_of_an_emphasis():
    src = minimal_faithful_epub(TMP / "énfasis.epub", '<p>Dijo <em class="voz">adiós</em> y <strong>calló</strong>.</p>')
    book = convert.analyze(src)
    book.blocks[-1].html = book.blocks[-1].html.replace("Dijo", "Gritó")
    page = str(epub_file(write_minimal_faithful(book, TMP / "énfasis-2.epub"), "c.xhtml"))
    assert '<em class="voz">adiós</em> y <strong>calló</strong>' in page, page


def test_faithful_spine_with_a_repeated_file_can_be_saved():
    src = minimal_faithful_epub(TMP / "repetido.epub", "<h1>Uno</h1><p>Texto.</p>")
    twice = TMP / "repetido-2.epub"
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(twice, "w") as out:
        for info in z.infolist():
            data = z.read(info)
            if info.filename == "book.opf":
                data = data.replace(b'<itemref idref="c"/>', b'<itemref idref="c"/><itemref idref="c"/>')
            out.writestr(info, data)
    book = convert.analyze(twice)
    assert said(book) == ["Uno", "Texto."], said(book)
    book.blocks[-1].html = "Otro."
    assert said(convert.analyze(write_minimal_faithful(book, TMP / "repetido-3.epub")))[-1] == "Otro."


def test_rebuilt_epub_does_not_stack_the_pages_of_the_app():
    book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Uno", title="Uno"), convert.Block("p", 1, "Texto.")],
                        [0], description="Una sinopsis.")
    for n in range(3):
        out = TMP / f"vuelta-{n}.epub"
        convert.write_epub(book, faithful_chapters(book) if n else [(0, "Uno")], out, contents=True, synopsis=True,
                           credits=True, rebuild_epub=True)
        book = convert.analyze(out)
        titles = [convert._plain(b) for b in book.blocks if b.kind == "heading"]
        assert titles == ["Cubierta", "Sinopsis", "Página de título", "Libro", "Contenido", "Uno"], (n, titles)
