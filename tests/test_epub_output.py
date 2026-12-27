import html
import io
import json
import posixpath
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from unittest.mock import patch
import pymupdf
from lnc.motor import convert

from tests.helpers import (
    JPEG,
    PAGE_MARK,
    add_page,
    epub_file,
    epub_text,
    framed_pdf,
    stretched_times,
    jpeg,
    line,
    make_covers,
    make_novel,
    plain,
    sectioned_book,
    styled_book,
    time_ns,
    visible_window,
)

TMP = None


def test_epub_groups_table_blocks_and_keeps_row_marks():
    """La tabla comparte columnas y cada fila conserva su posición en el libro."""
    blocks = [
        convert.Block("heading", 1, "Entrada"),
        convert.Block("p", 2, "Campo | Nivel | Valor", align="table-head:anchos-20-30-50"),
        convert.Block("p", 3, "Estado | 5", align="table:unir-2-1"),
        convert.Block("p", 4, "Vacío", align="table"),
        convert.Block("p", 5, "Otra cabecera", align="table-head"),
        convert.Block("p", 5, "Fin de la entrada."),
        convert.Block("heading", 6, "Salida"),
        convert.Block("p", 7, "Final", align="table"),
        convert.Block("p", 7, "Fin de la salida."),
    ]
    book = convert.Book("Tablas", "", b"", blocks, [0, 6])
    ns = {"h": "http://www.w3.org/1999/xhtml"}
    for epub2 in (False, True):
        out = TMP / f"tablas-{2 if epub2 else 3}.epub"
        convert.write_epub(book, [(0, "Entrada"), (6, "Salida")], out, epub2=epub2, stamp=not epub2, contents=False)
        page = epub_file(out, "OEBPS/sec001.xhtml", marks=True)
        first, second = ET.fromstring(page).findall(".//h:table", ns)
        assert first.attrib["class"] == second.attrib["class"] == "tabla"
        assert "</table><table" not in page
        cols = first.findall("h:colgroup/h:col", ns)
        assert [col.get("style") for col in cols] == ["width: 20%", "width: 30%", "width: 50%"]
        head = first.find("h:thead/h:tr", ns)
        merged, short = first.findall("h:tbody/h:tr", ns)
        assert len(head) == len(short) == 3 and short[1].text is None and short[2].text is None
        assert merged[0].attrib == {"colspan": "2"} and len(merged) == 2
        if epub2:
            assert second.find("h:tbody/h:tr/h:th", ns).text == "Otra cabecera"
        else:
            assert [node.get("data-lnc") for node in (first, merged, short, second)] == ["1", "2", "3", "4"]
            tail = second.find("h:thead/h:tr", ns)
            for page_no, row in enumerate((head, merged, short, tail), 2):
                mark = row[0].find("h:span", ns)
                assert mark is not None and mark.get("id") == f"pg{page_no}"
                assert mark.get("{http://www.idpf.org/2007/ops}type") == "pagebreak"
        chapter2 = ET.fromstring(epub_file(out, "OEBPS/sec002.xhtml"))
        assert len(chapter2.findall(".//h:table/h:tbody/h:tr", ns)) == 1
        assert not convert.check_epub(out), convert.check_epub(out)


def test_named_styles_css_and_epub():
    styles = [
        {"id": "est-sueno", "name": "Sueño", "props": {
            "font_family": "Literata", "font_size": 1.25, "align": "justify", "bold": False, "italic": True,
            "small_caps": True, "color": "#012ABC", "indent": -0.5, "space_before": 0.75, "space_after": 1,
        }},
        {"id": "est-raro", "name": "Raro", "props": {
            "font_family": 'foo"; }', "font_size": float("nan"), "align": [], "bold": "sí",
            "italic": 1, "color": "#000; }", "indent": float("inf"), "space_before": -1, "space_after": True,
        }},
        {"id": "est-x {} body", "name": "Inválido", "props": {"bold": True}},
        None,
    ]
    css = convert.named_styles_css(styles)
    assert css == ('p.est-sueno, .est-sueno { font-family: "Literata", serif; text-align: justify; color: #012abc; '
                   'font-size: 1.25em; text-indent: -0.5em; margin-top: 0.75em; margin-bottom: 1em; '
                   'font-weight: normal; font-style: italic; font-variant: small-caps; }\n'
                   'p.est-raro, .est-raro { }\n')
    assert convert.named_styles_css({"id": "est-suelto"}) == ""
    book = convert.Book("Estilos", "", b"", [convert.Block("p", 0, "El sueño.", opening='<p class="carta est-sueno">')],
                        [], css_overrides={"OEBPS/style.css": "p.carta { color: red; }"}, named_styles=styles)
    out = TMP / "estilos-con-nombre.epub"
    convert.write_epub(book, [], out, contents=False)
    page = ET.fromstring(epub_file(out, "OEBPS/sec001.xhtml"))
    paragraph = page.find('.//{http://www.w3.org/1999/xhtml}p[@class="carta est-sueno"]')
    assert paragraph is not None and "".join(paragraph.itertext()) == "El sueño."
    css_path = "OEBPS/style.css"
    with zipfile.ZipFile(out) as z:
        sheet = z.read(css_path).decode()
        assert css in sheet
        urls = re.findall(r'@font-face\s*\{[^}]*font-family: "Literata"[^}]*url\("([^"]+)"\)', sheet)
        assert len(urls) == 4 and all(posixpath.normpath(posixpath.join(posixpath.dirname(css_path), url))
                                      in z.namelist() for url in urls)
    assert not convert.check_epub(out), convert.check_epub(out)


def test_named_styles_combine_remaps_clashing_ids():
    def tome(title, props):
        styles = [{"id": "est-voz", "name": "Voz", "props": props}]
        blocks = [convert.Block("heading", 1, "Uno"), convert.Block("p", 1, title, opening='<p class="x est-voz">')]
        return convert.Book(title, "", b"", blocks, [0], named_styles=styles), [(0, "Uno")], [], []

    same = {"italic": True}
    merged, *_ = convert.combine([tome("A", same), tome("B", same), tome("C", {"bold": True})], "Todo")
    ids = [s["id"] for s in merged.named_styles]
    assert ids[0] == "est-voz" and len(ids) == 2 and ids[1] != "est-voz"  # igual definición: un solo estilo
    classes = [b.opening for b in merged.blocks if b.opening]
    assert classes == ['<p class="x est-voz">'] * 2 + [f'<p class="x {ids[1]}">']


def test_epub_table_styles_follow_the_first_row():
    """La primera fila elige el estilo y las franjas cuentan solo las filas del cuerpo."""
    for style in convert.TABLE_STYLES:
        prefix = f"<tabla cabecera {style}>"
        align = convert.prefix_align(prefix)
        assert convert.align_prefix(align) == prefix
        assert convert.table_kept(convert.table_options(align)[1]) == [style]
    blocks = [convert.Block("p", 1, "Uno", align="table:compacta"),
              convert.Block("p", 1, "Cabecera", align="table-head:cebra"),
              convert.Block("p", 1, "Dos", align="table:juego"),
              convert.Block("p", 1, "Tres", align="table"),
              convert.Block("p", 1, "Cuatro", align="table"),
              convert.Block("p", 1, "Pantalla", align="table-head:juego")]
    out = TMP / "estilos-tabla.epub"
    convert.write_epub(convert.Book("Tablas", "", b"", blocks, []), [], out, contents=False)
    page = epub_file(out, "OEBPS/sec001.xhtml")
    assert re.findall(r'<table class="([^"]+)"', page) == ["tabla compacta", "tabla cebra", "tabla juego"]
    assert page.count('class="par"') == 1 and '<tr class="par"><td>Tres</td></tr>' in page
    css = epub_file(out, "OEBPS/style.css")
    assert "table.tabla th { background-color: rgba(128, 128, 128, 0.16);" in css
    assert "table.tabla.compacta th { font-size: 0.85em; padding: 0.1em 0.25em;" in css
    assert "table.tabla.cebra tr.par td { background-color: rgba(128, 128, 128, 0.07);" in css
    assert "table.tabla.juego th { border-color: #00219b; color: #ffffff;" in css
    assert not convert.check_epub(out), convert.check_epub(out)


def test_epub_table_rowspans_clip_and_keep_columns_and_borders():
    book = convert.Book("Tablas", "", b"", [convert.Block("p", 1, "Texto.")], [])
    text = ("<tabla alto-2>A | B\n<tabla>C\nSeparación.\n"
            "<tabla unir-2 alto-9 sin-abajo sin-derecha>Todo\n<tabla>\nSeparación.\n"
            "<tabla cabecera alto-2 sin-izquierda sin-verticales anchos-30-70>D | E\n<tabla>F")
    convert.edit_section(book, 0, 1, text, exact=True)
    out = TMP / "tablas-altas.epub"
    convert.write_epub(book, [], out, contents=False)
    ns = {"h": "http://www.w3.org/1999/xhtml"}
    first, full, head = ET.fromstring(epub_file(out, "OEBPS/sec001.xhtml")).findall(".//h:table", ns)
    row, below = first.findall("h:tbody/h:tr", ns)
    assert [(cell.text, cell.attrib) for cell in row] == [("A", {"rowspan": "2"}), ("B", {})]
    assert len(below) == 1 and below[0].text == "C"
    assert len(full.findall("h:colgroup/h:col", ns)) == 2
    row, empty = full.findall("h:tbody/h:tr", ns)
    assert len(empty) == 0 and row[0].attrib == {"colspan": "2", "rowspan": "2",
                                               "style": "border-bottom: 0; border-right: 0"}
    row, below = head.findall("h:tbody/h:tr", ns)
    assert row[0].tag == f"{{{ns['h']}}}th" and row[0].get("rowspan") == "2"
    assert below[0].attrib == {"style": "border-left: 0"}
    assert [col.get("style") for col in head.findall("h:colgroup/h:col", ns)] == ["width: 30%", "width: 70%"]
    assert not convert.check_epub(out), convert.check_epub(out)
    prefix = "<tabla unir-2 alto-2 sin-abajo>"
    assert convert.align_prefix(convert.prefix_align("<tabla alto-2 alto-3 sin-abajo unir-2>")) == prefix


def test_epub_has_series_metadata():
    ns = {"o": "http://www.idpf.org/2007/opf"}
    book = convert.analyze(make_novel())
    book.series, book.volume = "Mi Serie", "3"
    out = TMP / "serie.epub"
    convert.write_epub(book, [], out)
    with zipfile.ZipFile(out) as z:
        opf = ET.fromstring(z.read("OEBPS/content.opf"))
    metas = opf.findall("o:metadata/o:meta", ns)
    collection = [m for m in metas if m.get("property") == "belongs-to-collection"]
    assert len(collection) == 1 and collection[0].text == "Mi Serie", [(m.attrib, m.text) for m in metas]
    refined = {m.get("property"): m.text for m in metas if m.get("refines") == "#" + collection[0].get("id")}
    assert refined.pop("dcterms:identifier").startswith("urn:uuid:"), refined  # el mismo en todos los tomos
    assert refined == {"collection-type": "series", "group-position": "3"}, refined
    calibre = {m.get("name"): m.get("content") for m in metas if m.get("name", "").startswith("calibre:")}
    assert calibre == {"calibre:series": "Mi Serie", "calibre:series_index": "3"}, calibre
    book.series = ""
    convert.write_epub(book, [], out)
    with zipfile.ZipFile(out) as z:
        assert b"belongs-to-collection" not in z.read("OEBPS/content.opf")  # sin serie, nada


def test_epub_says_which_app_made_it():
    from lnc.util import updater
    mark = f'<meta name="generator" content="LightScriptor {updater.APP_VERSION}"/>'
    book = convert.analyze(make_novel())
    for epub2 in (False, True):
        out = TMP / f"generador{int(epub2)}.epub"
        convert.write_epub(book, [], out, epub2=epub2)
        with zipfile.ZipFile(out) as z:
            pages = [n for n in z.namelist() if n.endswith(".xhtml")]
            assert mark in z.read("OEBPS/content.opf").decode(), epub2
            missing = [n for n in pages if mark not in z.read(n).decode()]
            assert pages and not missing, (epub2, missing)  # en el <head>: ningún lector lo enseña
        assert not convert.check_epub(out), convert.check_epub(out)


def test_counted_uses_singular_for_one():
    """«1 capítulo detectado», no «1 capítulos detectados»."""
    assert convert.counted(1, "capítulo detectado", "capítulos detectados") == "1 capítulo detectado"
    assert convert.counted(3, "capítulo detectado", "capítulos detectados") == "3 capítulos detectados"
    assert (convert.counted(0, "aviso"), convert.counted(1, "vez", "veces")) == ("0 avisos", "1 vez")


def test_typography_rae_style():
    cases = [
        ('Dijo "hola" y se fue...', "Dijo «hola» y se fue…"),
        ('“Hola" , dijo', "«Hola», dijo"),                      # comillas mezcladas y espacio antes de coma
        ('<i>"Hola</i>"', "<i>«Hola</i>»"),                     # la posición se mira a través de etiquetas
        ('"Ella dijo "ven" ayer"', "«Ella dijo “ven” ayer»"),   # comillas dentro de comillas
        ("Tom's 'casa'", "Tom’s ‘casa’"),                       # apóstrofo y comillas simples
        ("Espera─dijo  él .", "Espera—dijo él."),               # raya de caja, espacio doble y antes de punto
        ('"...Bueno"', "«…Bueno»"),
        ("«Ya» lo sé", "«Ya» lo sé"),                           # ya correcto: no cambia
        ("“Hola.”“Adiós.”", "«Hola.»«Adiós.»"),                 # cierre y apertura pegados
        ("Tom &amp; Jerry &lt;3", "Tom &amp; Jerry &lt;3"),     # no toca entidades
    ]
    for source, expected in cases:
        assert convert._typography(source) == expected, (source, convert._typography(source))


def test_write_epub_applies_typography_only_when_asked():
    book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Cap 1"),
                                           convert.Block("p", 1, 'Dijo "hola"...')], [0])
    out = TMP / "tipografia.epub"
    convert.write_epub(book, [(0, "Cap 1")], out, typography=True)
    assert "Dijo «hola»…" in epub_text(out)
    convert.write_epub(book, [(0, "Cap 1")], out)
    assert 'Dijo "hola"...' in epub_text(out)


def test_epub_styles_and_print_typography():
    signatures = {"Clásico": ("serif", "justify"), "Moderno": ("sans-serif",), "Novela ligera": ("small-caps",)}
    for style, marks in signatures.items():
        out = TMP / f"estilo-{style}.epub"
        convert.write_epub(styled_book(), [(0, "Capítulo 3: La Guarida"), (4, "Epílogo")], out, style=style)
        css, text = epub_file(out, "OEBPS/style.css"), epub_text(out)
        assert all(m in css for m in marks), (style, css)
        for rule in ("hyphens: auto", "orphans", "widows", "p { text-indent: 0; }"):  # tipografía de libro, en todos
            assert rule in css, (style, rule)  # sin sangría: ya no hace falta quitarla tras un título (h1 + p)
        separator = "❖" if style == "Novela ligera" else "* * *"
        assert f'<p class="brk">{separator}</p>' in text, (style, separator)


def test_epub_indent_all_paragraphs():
    """«Sangría en todos» (editor): también el primer párrafo tras un título, separador o ilustración, y en el estilo
    Moderno, que no sangra; sin ella, ninguno sangra. Centrados, recuadros, notas y tablas siguen sin sangría: su regla con clase gana a «p»."""
    for style in ("Clásico", "Moderno"):
        out = TMP / f"sangria-{style}.epub"
        convert.write_epub(styled_book(), [(0, "Capítulo 3: La Guarida")], out, style=style, indent_all=True)
        css = epub_file(out, "OEBPS/style.css")
        assert "h1 + p" not in css and css.rindex("p { text-indent: 1.5em; }") > css.index(convert.STYLES[style]), css
        for rule in ("p.center { text-indent: 0;", "div.marco p { text-indent: 0;", ".nota p { text-indent: 0;"):
            assert rule in css, (style, rule)
    # por defecto, ningún párrafo sangra (un style="text-indent: …" propio sí)
    plain = TMP / "sangria-no.epub"
    convert.write_epub(styled_book(), [(0, "Capítulo 3: La Guarida")], plain)
    css = epub_file(plain, "OEBPS/style.css")
    assert "h1 + p" not in css and css.rindex("p { text-indent: 0; }") > css.index(convert.STYLES["Clásico"]), css
    assert convert.paragraph_indent(css) == ("0", False), convert.paragraph_indent(css)
    assert convert.paragraph_indent(css + "p { text-indent: 2em; }") == ("2em", False)


def test_epub_landmarks_guide_and_contents_page():
    """Puntos de referencia del lector (portada, índice, inicio de la lectura), <guide> para Kindle y
    una página "Contenido" tras la portada con enlaces a capítulos y subtítulos."""
    ops, opf_ns = "{http://www.idpf.org/2007/ops}type", {"o": "http://www.idpf.org/2007/opf"}
    book = convert.analyze(make_novel())  # tiene "Inicio" (ilustración) antes del primer capítulo
    out = TMP / "navegacion.epub"
    convert.write_epub(book, [(book.candidates[0], "Capitulo 1: Inicio")], out)
    with zipfile.ZipFile(out) as z:
        nav = ET.fromstring(z.read("OEBPS/nav.xhtml"))
        opf = ET.fromstring(z.read("OEBPS/content.opf"))
        contents = z.read("OEBPS/contents.xhtml").decode()
        first_chapter = next(n for n in sorted(z.namelist()) if re.fullmatch(r"OEBPS/sec\d+\.xhtml", n)
                             and '<h1 id="titulo">' in z.read(n).decode())
    landmarks = next(e for e in nav.iter() if e.get(ops) == "landmarks")
    marks = {a.get(ops): a.get("href") for a in landmarks.iter() if a.get("href")}
    assert marks == {"cover": "cover.xhtml", "toc": "contents.xhtml",
                     "bodymatter": first_chapter.split("/")[-1]}, marks  # el primer capítulo, no "Inicio"
    guide = {r.get("type"): r.get("href") for r in opf.findall("o:guide/o:reference", opf_ns)}
    assert guide == {"cover": "cover.xhtml", "toc": "contents.xhtml", "text": marks["bodymatter"]}, guide
    spine = [r.get("idref") for r in opf.findall("o:spine/o:itemref", opf_ns)]
    assert spine[:3] == ["cover", "s0", "contents"], spine  # las láminas del principio, antes del índice
    assert 'href="' + marks["bodymatter"] + '"' in contents and "Capitulo 2: Final" in contents
    assert re.search(r'href="sec\d+\.xhtml#t\d+"', contents), contents  # subtítulos enlazados


def test_write_epub():
    book = convert.analyze(make_novel())
    chapters = [(i, plain(book.blocks[i].html)) for i in book.candidates]
    out = TMP / "novela.epub"
    convert.write_epub(book, chapters, out)
    with zipfile.ZipFile(out) as z:
        first = z.infolist()[0]
        assert first.filename == "mimetype" and first.compress_type == zipfile.ZIP_STORED
        assert z.read("mimetype") == b"application/epub+zip"
        names = z.namelist()
        assert "OEBPS/nav.xhtml" in names and "OEBPS/cover.jpg" in names
        sections = sorted(n for n in names if re.fullmatch(r"OEBPS/sec\d+\.xhtml", n))
        assert len(sections) == 3, sections  # Inicio (ilustración) + 2 capítulos
        for name in names:
            if name.endswith((".xhtml", ".opf", ".ncx", ".xml")):
                ET.fromstring(z.read(name))  # XML bien formado
        assert "Capitulo 1: Inicio" in z.read("OEBPS/nav.xhtml").decode()
        assert '<span class="num">Capitulo 2</span> <span class="name">Final</span>' in z.read(sections[2]).decode()
    assert not Path(f"{out}.tmp").exists()


def test_failed_epub_write_keeps_the_previous_one():
    """Si el disco se llena a mitad o un lector tiene abierto el EPUB, el de antes sigue entero y no queda ningún .tmp,
    tanto si el libro viene de un PDF como de otro EPUB."""
    import os
    from unittest.mock import patch

    folder = TMP / f"a-medias-{time_ns()}"
    folder.mkdir()
    source = folder / "origen.epub"
    convert.write_epub(sectioned_book(), [(0, "Cap 1"), (6, "Cap 2")], source)
    real, calls = zipfile.ZipFile.writestr, []

    def full_disk(self, *args, **kwargs):
        calls.append(args[0])
        if len(calls) > 2:  # con parte del archivo ya escrita
            raise OSError(28, "No queda espacio en el dispositivo")
        return real(self, *args, **kwargs)

    for name, book in (("pdf", sectioned_book()), ("epub", convert.analyze(source))):
        out = folder / f"salida-{name}.epub"
        chapters = [(k, plain(book.blocks[k].html)) for k in book.candidates]
        convert.write_epub(book, chapters, out)
        before = out.read_bytes()
        for failure in (patch.object(zipfile.ZipFile, "writestr", full_disk),
                        patch.object(os, "replace", side_effect=PermissionError(13, "Archivo en uso"))):
            calls.clear()
            with failure:
                try:
                    convert.write_epub(book, chapters, out)
                except OSError:
                    pass
                else:
                    raise AssertionError(f"{name}: el fallo al escribir no se informó")
            assert out.read_bytes() == before, name
            assert not list(folder.glob("*.tmp")), (name, list(folder.iterdir()))


def test_removed_subtitle_leaves_out_only_its_part():
    out = TMP / "quitar-subtitulo.epub"
    convert.write_epub(sectioned_book(), [(0, "Cap 1"), (6, "Cap 2")], out, removed=[2])
    text = epub_text(out)
    assert "Lado A" not in text and "Texto A." not in text, text
    assert all(x in text for x in ("Uno.", "Lado B", "Texto B.", "Cap 2", "Dos.")), text


def test_removed_chapter_takes_its_subtitles_and_index_entry():
    out = TMP / "quitar-capitulo.epub"
    convert.write_epub(sectioned_book(), [(6, "Cap 2")], out, removed=[0])
    text = epub_text(out)  # incluye nav.xhtml: tampoco debe estar en el índice
    assert not any(x in text for x in ("Cap 1", "Uno.", "Lado A", "Texto A.", "Lado B", "Texto B.")), text
    assert "Cap 2" in text and "Dos." in text, text


def test_epub_metadata_group_translator_synopsis():
    book = sectioned_book()
    book.publisher, book.translator, book.description = "Grupo & Co", "Ana", "Una bruja <muy> fuerte."
    out = TMP / "metadatos.epub"
    convert.write_epub(book, [(0, "Cap 1")], out)
    opf = epub_file(out, "OEBPS/content.opf")
    ET.fromstring(opf.encode())  # sigue siendo XML válido con & y <>
    assert "<dc:publisher>Grupo</dc:publisher>\n<dc:publisher>Co</dc:publisher>" in opf, opf  # uno por grupo
    assert '<dc:contributor id="trl">Ana</dc:contributor>' in opf and ">trl</meta>" in opf, opf
    assert "<dc:description>Una bruja &lt;muy&gt; fuerte.</dc:description>" in opf, opf


def full_book():
    """Libro con todo lo del EPUB de referencia (Date A Live 14, ZeePubs): láminas, prólogo con nota, capítulo con
    recuadro, palabras del autor y todos los datos de «Más datos…»."""
    B = convert.Block
    blocks = [B("image", 1, image=jpeg(300, 400)), B("heading", 2, "Prólogo: Estrellas"),
              B("p", 2, 'Texto<span class="nota">Una nota</span>.'), B("heading", 3, "Capítulo 1: Templo"),
              B("p", 3, "Más."), B("break", 3, "* * *"), B("p", 3, "① Opción", align="frame"),
              B("heading", 4, "Palabras del autor"), B("p", 4, 'Gracias<span class="nota">Otra</span>.')]
    book = convert.Book("Date A Live", "Koushi Tachibana", jpeg(300, 400), blocks, [1, 3, 7], series="Date A Live",
                        volume="14", translator="Jorelex & AddLu y Neo", publisher="DALT, EHJR",
                        description="**¿¡Haz que se enamore!?**\nSegundo *párrafo* con 3 * 4 y <etiqueta> & más.",
                        illustrator="Tsunako", original_title="デート・ア・ライブ")
    for name, value in (("subtitle", "Planet Mukuro"), ("franchise", "Date A Live Universo"), ("rating", "4,5"),
                        ("romaji_title", "Deeto a Raibu"), ("author_native", "橘 公司"), ("illustrator_native", "つなこ"),
                        ("epub_by", "Zhi"), ("distributor", "ZeePubs"), ("relay", "chn-ing: Inverse ★ Kurumi"),
                        ("isbn", "978-40-4070-695-5"), ("asin", "B01CZALD9Y"),
                        ("source_url", "https://datealivetranslation.blogspot.com/"),
                        ("links", "Date A Live Translations = https://datealivetranslation.blogspot.com/\n"
                                  "mal = ftp://algo\nhttps://yenpress.com"),
                        ("revised", "08.04.2026")):
        setattr(book, name, value)
    chapters = [(1, "Prólogo: Estrellas"), (3, "Capítulo 1: Templo"), (7, "Palabras del autor")]
    return book, chapters


def test_epub_metadata_complete():
    """Metadatos como el EPUB de referencia: una persona por nombre, títulos y autor en japonés, identificadores,
    colección dentro de colección, tipo, valoración y sinopsis con formato (escapada, sin perder lo suelto)."""
    book, chapters = full_book()
    out = TMP / "metadatos-completos.epub"
    convert.write_epub(book, chapters, out)
    opf = epub_file(out, "OEBPS/content.opf")
    ET.fromstring(opf.encode())
    for line in ('<dc:contributor id="trl">Jorelex</dc:contributor>', '<dc:contributor id="trl2">AddLu</dc:contributor>',  # noqa: F402 (tapa la ayuda line solo aquí)
                 '<dc:contributor id="trl3">Neo</dc:contributor>', '<meta refines="#mrk" property="role" '
                 'scheme="marc:relators">mrk</meta>', '<meta refines="#dst" property="role" scheme="marc:relators">dst',
                 "<dc:publisher>DALT</dc:publisher>\n<dc:publisher>EHJR</dc:publisher>",
                 '<meta refines="#title" property="alternate-script" xml:lang="ja">デート・ア・ライブ</meta>',
                 '<meta refines="#title" property="alternate-script" xml:lang="ja-Latn">Deeto a Raibu</meta>',
                 '<meta refines="#aut" property="alternate-script" xml:lang="ja">橘 公司</meta>',
                 '<meta refines="#ill" property="alternate-script" xml:lang="ja">つなこ</meta>',
                 '<dc:identifier id="isbn">urn:isbn:9784040706955</dc:identifier>',
                 'scheme="onix:codelist5">15</meta>', "urn:amazon:B01CZALD9Y",
                 '<dc:identifier id="fuente">https://datealivetranslation.blogspot.com/</dc:identifier>',
                 '<meta property="belongs-to-collection" id="coleccion" refines="#serie">Date A Live Universo</meta>',
                 "<dc:type>Novela ligera</dc:type>", '<meta name="calibre:rating" content="9"/>'):
        assert line in opf, (line, opf)
    description = re.search(r"<dc:description>(.*)</dc:description>", opf)[1]
    assert html.unescape(description) == ("<b>¿¡Haz que se enamore!?</b><br/>Segundo <i>párrafo</i> con 3 * 4 y "
                                          "&lt;etiqueta&gt; &amp; más."), description
    book.isbn, book.rating, book.book_type = "12345", "seis", "Manga"  # mal escritos: no salen
    convert.write_epub(book, chapters, out)
    opf = epub_file(out, "OEBPS/content.opf")
    assert "isbn" not in opf and "calibre:rating" not in opf and "<dc:type>Manga</dc:type>" in opf, opf
    assert convert._isbn("40-4070-695-x") == "404070695X" and convert._people(" , Ana ;") == ["Ana"]
    old = TMP / "metadatos-completos-epub2.epub"
    book.isbn = "9784040706955"
    convert.write_epub(book, chapters, old, epub2=True)
    opf = epub_file(old, "OEBPS/content.opf")
    assert '<dc:identifier opf:scheme="ISBN">9784040706955</dc:identifier>' in opf and "refines" not in opf, opf
    assert not convert.check_epub(old), convert.check_epub(old)


def test_epub_semantics_sections_and_landmarks():
    """Cada página dice qué es (epub:type y role): láminas como preliminares, prólogo, capítulo, palabras del autor
    como finales; los puntos de referencia y el índice del lector llevan todo. Apple Books usa las fuentes."""
    book, chapters = full_book()
    out = TMP / "semantica.epub"
    convert.write_epub(book, chapters, out, synopsis=True)
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        pages = {n: z.read(n).decode() for n in names if n.endswith(".xhtml")}
        apple = z.read("META-INF/com.apple.ibooks.display-options.xml").decode()
    assert '<option name="specified-fonts">true</option>' in apple
    expected = {"sec001.xhtml": ('<body epub:type="frontmatter">', '<section aria-label="Ilustraciones">'),
                "sec002.xhtml": ('<body epub:type="bodymatter">', '<section epub:type="prologue" role="doc-prologue" '
                                 'aria-labelledby="titulo">'),
                "sec003.xhtml": ('<body epub:type="bodymatter">', 'epub:type="chapter" role="doc-chapter"'),
                "sec004.xhtml": ('<body epub:type="backmatter">', 'epub:type="afterword" role="doc-afterword"'),
                "sinopsis.xhtml": ('epub:type="abstract" role="doc-abstract"', "<p><b>¿¡Haz que se enamore!?</b></p>"),
                "cover.xhtml": ('epub:type="cover"', 'role="doc-cover"')}
    for name, parts in expected.items():
        for part in parts:
            assert part in pages["OEBPS/" + name], (name, part, pages["OEBPS/" + name])
    nav = pages["OEBPS/nav.xhtml"]
    order = re.findall(r'<li><a href="([^"#]+)">', nav.split("landmarks")[0])
    assert order == ["cover.xhtml", "sinopsis.xhtml", "sec001.xhtml", "contents.xhtml", "sec002.xhtml", "sec003.xhtml",
                     "sec004.xhtml"], order
    marks = dict(re.findall(r'<a epub:type="(\w+)" href="([^"]+)"', nav))
    assert marks == {"cover": "cover.xhtml", "toc": "contents.xhtml", "bodymatter": "sec002.xhtml",
                     "prologue": "sec002.xhtml", "afterword": "sec004.xhtml"}, marks
    spine = re.findall(r'<itemref idref="([^"]+)"', epub_file(out, "OEBPS/content.opf"))
    assert spine == ["cover", "synopsis", "s0", "contents", "s1", "s2", "s3"], spine
    assert "Cubierta" not in epub_file(out, "OEBPS/toc.ncx")  # el índice del PDF sigue siendo solo la lectura
    assert not convert.check_epub(out), convert.check_epub(out)
    kobo = TMP / "semantica.kepub.epub"
    convert.write_epub(book, chapters, kobo, kepub=True)
    assert '<body epub:type="bodymatter">\n<div id="book-columns">' in epub_file(kobo, "OEBPS/sec002.xhtml")
    old = TMP / "semantica-epub2.epub"
    convert.write_epub(book, chapters, old, epub2=True, synopsis=True)
    with zipfile.ZipFile(old) as z:
        assert not any("epub:type" in z.read(n).decode() or "<section" in z.read(n).decode()
                       for n in z.namelist() if n.endswith(".xhtml")), "EPUB 2 con semántica de EPUB 3"
    assert not convert.check_epub(old), convert.check_epub(old)
    book.description = ""
    convert.write_epub(book, chapters, out, synopsis=True)
    assert "sinopsis.xhtml" not in zipfile.ZipFile(out).namelist()  # sin sinopsis, sin página


def test_epub_title_page_logo_and_endnotes():
    """Página de título con ilustración, subtítulo, volumen, furigana, enlaces y fechas; logo en su página; notas al
    final con su vuelta y la llamada «❮01❯». Un enlace mal escrito sale como texto y un logo borrado no sale."""
    book, chapters = full_book()
    logo = TMP / "logo.png"
    pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), 1).save(logo)
    out = TMP / "pagina-de-titulo.epub"
    convert.write_epub(book, chapters, out, credits=True, title_image=convert.image_key(book.blocks[0].image),
                       logo=str(logo), endnotes=True,
                       note_style="❮01❯")
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        title = z.read("OEBPS/credits.xhtml").decode()
        notes = z.read("OEBPS/notas.xhtml").decode()
        prologue = z.read("OEBPS/sec002.xhtml").decode()
        nav = z.read("OEBPS/nav.xhtml").decode()
        opf = z.read("OEBPS/content.opf").decode()
    for part in ('<div class="tp-img"><img src="img/titulo.jpg" alt=""/></div>', '<section epub:type="titlepage"',
                 '>Date A Live<br/><span class="tp-sub">Planet Mukuro</span></h1>',
                 "Volumen 14<br/><small>[Novela ligera]</small>",
                 "<b>Autor:</b> <ruby>橘 公司<rp>(</rp><rt>Koushi Tachibana</rt><rp>)</rp></ruby>",
                 "<b>Traducción intermedia:</b> chn-ing: Inverse ★ Kurumi", "<b>Maquetación EPUB:</b> Zhi",
                 '<a href="https://datealivetranslation.blogspot.com/">Date A Live Translations</a>', "<p>mal</p>",
                 '<a href="https://yenpress.com">https://yenpress.com</a>', "<b>Última corrección:</b> 08.04.2026",
                 "EPUB creado el "):
        assert part in title, (part, title)
    assert "OEBPS/img/logo.png" in names and 'epub:type="colophon"' in epub_file(out, "OEBPS/logo.xhtml")
    assert '<li id="nota1"><p><a href="sec002.xhtml#ref1" role="doc-backlink">❮01❯</a> Una nota</p></li>' in notes
    assert '<li id="nota2"><p><a href="sec004.xhtml#ref2"' in notes and 'epub:type="endnotes"' in notes, notes
    assert 'href="notas.xhtml#nota1" id="ref1">❮01❯</a>' in prologue and "<aside" not in prologue, prologue
    assert '<a epub:type="endnotes" href="notas.xhtml">' in nav and '<a epub:type="titlepage"' in nav, nav
    spine = re.findall(r'<itemref idref="([^"]+)"', opf)
    assert spine == ["cover", "s0", "credits", "logo", "contents", "s1", "s2", "s3", "notas"], spine
    assert not convert.check_epub(out), convert.check_epub(out)
    logo.unlink()
    old = TMP / "pagina-de-titulo-epub2.epub"
    convert.write_epub(book, chapters, old, epub2=True, credits=True, logo=str(logo), endnotes=True)
    title = epub_file(old, "OEBPS/credits.xhtml")
    assert "<b>Autor:</b> Koushi Tachibana (橘 公司)" in title and "<ruby>" not in title, title
    assert "logo.xhtml" not in zipfile.ZipFile(old).namelist()  # el logo ya no está: sin página, sin error
    assert not convert.check_epub(old), convert.check_epub(old)


def test_epub_heading_font_separator_and_game_box():
    """Fuente de títulos aparte (Eagle Lake o un archivo propio, que si se borró no sale), Liberation Serif para el
    texto, separador escrito a mano y recuadros «Pantalla de juego»."""
    book, chapters = full_book()
    out = TMP / "estilo-referencia.epub"
    convert.write_epub(book, chapters, out, heading_font="Eagle Lake", font="Liberation Serif",
                       separator="※ ・ ※ ・ ※", box_style="Pantalla de juego")
    with zipfile.ZipFile(out) as z:
        names, css = z.namelist(), z.read("OEBPS/style.css").decode()
        chapter = z.read("OEBPS/sec003.xhtml").decode()
    assert "OEBPS/fonts/eaglelake.ttf" in names and "OEBPS/fonts/liberation-700-italic.ttf" in names, names
    assert 'font-family: "Titulos"' in css and 'src: url("fonts/eaglelake.ttf")' in css, css
    assert "box-shadow: 0 0 10px 1px #00219b" in css and "@media amzn-kf8" in css
    assert '<p class="brk">※ ・ ※ ・ ※</p>' in chapter and '<div class="marco">' in chapter, chapter
    convert.write_epub(book, chapters, out, heading_font="Lo que sea", separator="<b>~ ~</b>")
    with zipfile.ZipFile(out) as z:
        assert not any("fonts/" in n for n in z.namelist()) and "Titulos" not in z.read("OEBPS/style.css").decode()
        assert '<p class="brk">&lt;b&gt;~ ~&lt;/b&gt;</p>' in z.read("OEBPS/sec003.xhtml").decode()
    own = TMP / "Mi letra.ttf"
    own.write_bytes((convert.FONT_DIR / "eaglelake.ttf").read_bytes())
    convert.write_epub(book, chapters, out, heading_font=str(own))
    assert "OEBPS/fonts/titulos.ttf" in zipfile.ZipFile(out).namelist()
    assert not convert.check_epub(out), convert.check_epub(out)


def test_write_epub_reduces_embedded_fonts():
    """Las fuentes del EPUB se incrustan reducidas: pesan menos y conservan el cmap de los caracteres que aparecen
    en el texto, el índice, el título y las notas (incluidas mayúsculas, minúsculas y la puntuación del libro)."""
    text = 'Árbol niño «cita» — fin… ¡¿“”‘’ Última'
    book = convert.Book(text, text, b"", [convert.Block(0, 1, "Árbol niño «cita»"),
                                         convert.Block(1, 1, f'<p>{text} <span class="nota">Nota «final»…</span></p>')],
                        [0])
    out = TMP / "fuentes-reducidas.epub"
    convert.write_epub(book, [(0, text)], out, font="Liberation Serif", heading_font="Eagle Lake",
                       credits=True, synopsis=True, endnotes=True)
    with zipfile.ZipFile(out) as z:
        names, pages = z.namelist(), "".join(z.read(n).decode() for n in z.namelist() if n.endswith(".xhtml"))
        assert 'Nota «final»…' in pages and "OEBPS/notas.xhtml" in names, pages  # la nota se escribe
        for path in ("OEBPS/fonts/liberation-400-normal.ttf", "OEBPS/fonts/liberation-400-italic.ttf",
                     "OEBPS/fonts/eaglelake.ttf"):
            original = (convert.FONT_DIR / path.rsplit("/", 1)[1]).read_bytes()
            reduced = z.read(path)
            assert len(reduced) < len(original), (path, len(original), len(reduced))
            before, after = pymupdf.Font(fontbuffer=original), pymupdf.Font(fontbuffer=reduced)
            for ch in text + '«»—–…¡¿“”‘’ ':
                if before.has_glyph(ord(ch)):
                    assert after.has_glyph(ord(ch)), (path, ch)
        # interletraje y ligaduras siguen: GPOS/GSUB y la tabla kern que leen Kindle y Adobe
        from fontTools.ttLib import TTFont
        tables = TTFont(io.BytesIO(z.read("OEBPS/fonts/liberation-400-normal.ttf"))).keys()
        assert {"GPOS", "GSUB", "kern", "cmap"} <= set(tables), sorted(tables)
    assert not convert.check_epub(out), convert.check_epub(out)


def test_subset_font_keeps_rendered_pixels():
    """Reducir la fuente no cambia un píxel del texto dibujado, en redonda ni en cursiva."""
    text = 'Árbol niño «cita» — fin… ¡¿“”‘’'
    chars = convert._needed_chars([text])

    def render(data):
        doc = pymupdf.open()
        page = doc.new_page(width=300, height=100)
        page.insert_font(fontname="F0", fontbuffer=data)
        page.insert_text((10, 50), text, fontsize=20, fontname="F0")
        pix = page.get_pixmap(dpi=100, colorspace=pymupdf.csRGB, alpha=False)
        samples = pix.samples
        doc.close()
        return samples

    for name in ("liberation-400-normal.ttf", "liberation-400-italic.ttf"):
        original = (convert.FONT_DIR / name).read_bytes()
        reduced = convert._subset_font(original, chars)
        assert len(reduced) < len(original), name
        assert render(reduced) == render(original), name


def test_variable_font_instance_is_embedded_static():
    """Una instancia de una fuente variable («Prueba Condensed») va en el EPUB ya fijada: un lector que no entiende
    fuentes variables la dibujaba con el ancho por defecto."""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib import TTFont
    from fontTools.ttLib.tables.TupleVariation import TupleVariation

    pen = TTGlyphPen(None)
    for step, point in enumerate(((0, 0), (0, 700), (500, 700), (500, 0))):
        (pen.lineTo if step else pen.moveTo)(point)
    pen.closePath()
    glyph = pen.glyph()
    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder([".notdef", "a"])
    fb.setupCharacterMap({ord("a"): "a"})
    fb.setupGlyf({".notdef": glyph, "a": glyph})
    fb.setupHorizontalMetrics({".notdef": (600, 0), "a": (600, 0)})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({"familyName": "Prueba", "styleName": "Regular"})
    fb.setupOS2()
    fb.setupPost()
    fb.setupFvar([("wdth", 75, 100, 100, "Width")], [{"location": {"wdth": 100}, "stylename": "Regular"},
                                                      {"location": {"wdth": 75}, "stylename": "Condensed"}])
    # A 75 de ancho: el lado derecho y el avance (cuatro puntos fantasma) entran 200
    narrow = [(0, 0), (0, 0), (-200, 0), (-200, 0), (0, 0), (-200, 0), (0, 0), (0, 0)]
    fb.setupGvar({"a": [TupleVariation({"wdth": (-1.0, -1.0, 0.0)}, narrow)], ".notdef": []})
    path = TMP / "prueba-variable.ttf"
    fb.save(path)

    fonts = sys.modules[convert.find_system_font.__module__]
    before, fonts._SYSTEM_INDEX = fonts._SYSTEM_INDEX, {"prueba": [(path, 0, 400, False)]}
    try:
        faces = {name: convert.find_system_font(name) for name in ("Prueba", "Prueba Condensed", "Prueba Rara")}
    finally:
        fonts._SYSTEM_INDEX = before

    def width(name, chars):
        _, _, file, index = faces[name][0]
        font = TTFont(io.BytesIO(convert.font_data(file, index, chars)))
        return "fvar" in font, font["hmtx"]["a"][0]

    for chars in (None, {"a"}):  # vista previa (entera) y EPUB (reducida)
        assert width("Prueba Condensed", chars) == (False, 400), width("Prueba Condensed", chars)
        assert width("Prueba", chars) == width("Prueba Rara", chars) == (True, 600)


def test_broken_subset_keeps_original_font():
    """Una fuente propia que fontTools no sabe reducir (rota) se escribe entera y se registra por qué: el EPUB se
    abre igual, solo ocupa un poco más."""
    import logging

    broken = TMP / "rota.ttf"
    broken.write_bytes((convert.FONT_DIR / "literata-400-normal.ttf").read_bytes()[:4000])  # cortada a medias
    records = []

    class Capture(logging.Handler):
        def emit(self, record):
            records.append(record)

    handler, logger = Capture(), convert.logger
    handler.setLevel(logging.INFO)
    logger.addHandler(handler)
    level = logger.level
    logger.setLevel(logging.INFO)
    try:
        out = TMP / "fuente-rota.epub"
        convert.write_epub(sectioned_book(), [(0, "Cap 1"), (6, "Cap 2")], out, font=str(broken))
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)
    assert zipfile.ZipFile(out).read("OEBPS/fonts/propia.ttf") == broken.read_bytes()
    assert any("Fuente sin reducir" in r.getMessage() for r in records), records


def test_epub_accessibility_metadata_and_alt_text():
    """EPUB 3 accesible: metadatos schema.org (modo visual y texto alternativo solo con ilustraciones) y cada
    ilustración con la descripción del usuario; las demás, sin descripción (alt vacío, decorativas): por defecto
    ninguna lleva texto, y sin ninguna descrita no se anuncia texto alternativo. En EPUB 2, sin metadatos."""
    pic = jpeg(300, 400)
    other = jpeg(320, 400)
    B = convert.Block
    book = convert.Book("Libro", "", pic, [B("image", 1, image=other), B("heading", 2, "Cap 1"), B("p", 2, "Texto."),
                                           B("image", 3, image=pic)], [1])
    out = TMP / "accesible.epub"
    convert.write_epub(book, [(1, "Cap <1>")], out, alts={convert.image_key(other): "Emilia & Subaru en el mercado"})
    opf = epub_file(out, "OEBPS/content.opf")
    ET.fromstring(opf.encode())
    pages = " ".join(epub_file(out, f"OEBPS/{n}") for n in ("sec001.xhtml", "sec002.xhtml"))
    plain = TMP / "sin-ilustraciones.epub"
    convert.write_epub(convert.Book("Libro", "", pic, book.blocks[1:3], [0]), [(0, "Cap 1")], plain)
    plain_opf = epub_file(plain, "OEBPS/content.opf")
    old = TMP / "epub2.epub"
    convert.write_epub(book, [(1, "Cap 1")], old, epub2=True)
    assert '<meta property="schema:accessMode">visual</meta>' in opf and "alternativeText" in opf, opf
    assert '<meta property="schema:accessibilityHazard">none</meta>' in opf and "conformsTo" not in opf
    assert 'alt="Emilia &amp; Subaru en el mercado"' in pages and 'alt=""' in pages and "Ilustración de" not in pages
    bare = TMP / "sin-describir.epub"
    convert.write_epub(book, [(1, "Cap 1")], bare, full_page=True)
    with zipfile.ZipFile(bare) as z:
        bare_pages = " ".join(z.read(n).decode() for n in z.namelist() if n.endswith(".xhtml"))
        bare_opf = z.read("OEBPS/content.opf").decode()
    assert "<svg" in bare_pages and "<title>Ilustración" not in bare_pages and "Ilustración de" not in bare_pages
    assert "alternativeText" not in bare_opf and "visual" in bare_opf, bare_opf
    assert "visual" not in plain_opf and "alternativeText" not in plain_opf and "tableOfContents" in plain_opf
    assert "schema:" not in epub_file(old, "OEBPS/content.opf")
    assert not convert.check_epub(out), convert.check_epub(out)


def test_epubcheck_messages_in_spanish():
    """El informe JSON de EPUBCheck se lee como (gravedad, dónde, mensaje) en español."""
    from lnc.ventana import app

    data = {"messages": [{"severity": "ERROR", "message": "Falta el atributo «alt». ",
                          "locations": [{"path": "OEBPS/sec001.xhtml", "line": 12}]},
                         {"severity": "WARNING", "message": "Aviso", "locations": [{"path": "OEBPS/content.opf",
                                                                                     "line": -1}]},
                         {"severity": "FATAL", "message": "Roto"}]}
    assert app._epubcheck_messages(data) == [("Error", "OEBPS/sec001.xhtml, línea 12", "Falta el atributo «alt»."),
                                             ("Advertencia", "OEBPS/content.opf", "Aviso"), ("Error grave", "", "Roto")]


def test_epubcheck_reads_a_book_with_a_japanese_name():
    """Java no abre un nombre fuera de la página de códigos de Windows, y su informe vacío se tomaba por un libro sin
    errores: «cumple el estándar» sin haberlo leído. Tampoco con un usuario de Windows de nombre japonés, que está en
    la ruta de la carpeta temporal y en la del .jar."""
    from lnc.ventana import app

    epub = TMP / "小説 1.epub"
    epub.write_bytes(b"libro")
    jar = TMP / "ユーザー" / "epubcheck.jar"
    jar.parent.mkdir()
    jar.write_bytes(b"jar")

    def java(args, cwd=None, **_):  # como Java en Windows: lo que no está en su página de códigos es «?»
        program, path, report = (Path(cwd or ".", args[n].encode("cp1252", "replace").decode("cp1252").replace("?", "_"))
                                 for n in (2, 3, args.index("--json") + 1))
        if not program.is_file():
            return subprocess.CompletedProcess(args, 1, b"", b"Unable to access jarfile")
        found = [{"severity": "ERROR", "message": "Mal"}] if path.is_file() and path.read_bytes() == b"libro" else []
        report.write_text(json.dumps({"messages": found}), encoding="utf-8")
        return subprocess.CompletedProcess(args, 1, b"No se encuentra el archivo", b"")
    with patch.object(app.epubcheck.shutil, "which", return_value="java"), \
            patch.object(app.epubcheck.subprocess, "run", java):
        assert app._epubcheck(str(jar), epub, jar.with_name("copia.epub")) == [("Error", "", "Mal")]
        try:
            app._epubcheck(str(jar), TMP / "no-esta.epub", jar.with_name("copia.epub"))
        except RuntimeError as e:
            assert "No se encuentra" in str(e), e
        else:
            raise AssertionError("un libro que no se pudo leer no cumple el estándar")
    assert [p.name for p in jar.parent.iterdir()] == ["epubcheck.jar"]  # ni copia del libro ni informe


def test_window_epubcheck_asks_before_downloading():
    """Sin Java, un aviso dice cómo instalarlo; sin EPUBCheck, pregunta antes de descargar nada; el resultado se
    muestra en una lista o como «cumple el estándar»."""
    from lnc.ventana import app

    root, window = visible_window()
    told, asked, ran = [], [], []
    saved = app.shutil.which, app.messagebox.showinfo, app.messagebox.askyesno, window.run
    app.messagebox.showinfo = lambda title, message, **_: told.append(message)
    app.messagebox.askyesno = lambda title, message, **_: asked.append(message) or False
    window.run = lambda work, args, done, **options: ran.append(work) or True
    try:
        app.shutil.which = lambda name: None
        window.validate_epub(TMP / "libro.epub")
        app.shutil.which = lambda name: "java.exe"
        window.validate_epub(TMP / "libro.epub")  # sin el .jar: pregunta, y con «No» no descarga
        window.show_epubcheck(TMP / "libro.epub", [])
        clean = root.dialogs()[-1].findChildren(app.QLabel)[1].text()
        window.show_epubcheck(TMP / "libro.epub", [("Error", "OEBPS/sec001.xhtml", "Mal"), ("Advertencia", "", "Ojo")])
        status = window.status.text()
    finally:
        app.shutil.which, app.messagebox.showinfo, app.messagebox.askyesno, window.run = saved
        window.close()
    assert "Java" in told[0] and "33 MB" in asked[0] and ran == [], (told, asked, ran)
    assert clean == "Sin errores ni advertencias: el EPUB cumple el estándar.", clean
    assert status == "EPUBCheck: 1 error, 1 advertencia", status


def test_epubcheck_download_is_checked_and_replaced_whole():
    """La descarga de EPUBCheck se compara con el resumen del oficial antes de descomprimirla (Java ejecutaría lo
    que traiga), y se pone en su sitio de una vez: un corte a mitad dejaba el .jar sin sus bibliotecas."""
    import io

    from lnc.ventana import app

    inside = f"epubcheck-{app.EPUBCHECK_VERSION}/"
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr(inside + "epubcheck.jar", b"jar")
        z.writestr(inside + "lib/otra.jar", b"lib")
    folder = TMP / "epubcheck-descarga"
    (folder / inside).mkdir(parents=True, exist_ok=True)
    (folder / inside / "epubcheck.jar").write_bytes(b"a medias")  # un corte anterior: sin lib/
    saved = app.urllib.request.urlopen, app.epubcheck.EPUBCHECK_SHA256
    app.urllib.request.urlopen = lambda url, timeout: io.BytesIO(data.getvalue())
    try:
        try:
            app._download_epubcheck(folder)
            refused = ""
        except RuntimeError as e:
            refused = str(e)
        kept = (folder / inside / "epubcheck.jar").read_bytes()
        app.epubcheck.EPUBCHECK_SHA256 = app._epubcheck_digest(zipfile.ZipFile(io.BytesIO(data.getvalue())))
        jar = app._download_epubcheck(folder)
    finally:
        app.urllib.request.urlopen, app.epubcheck.EPUBCHECK_SHA256 = saved
    assert "no coincide" in refused and kept == b"a medias", (refused, kept)
    assert Path(jar).read_bytes() == b"jar" and (folder / inside / "lib" / "otra.jar").is_file(), jar
    assert sorted(p.name for p in folder.iterdir()) == [inside.rstrip("/")], list(folder.iterdir())  # sin restos


def test_epub_png_cover_is_jpeg_and_identifier_is_stable():
    """Una portada PNG (ilustración con transparencia) se guarda como JPEG de verdad en cover.jpg; exportar
    el mismo libro dos veces da el mismo identificador, y otro libro, otro."""
    png = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 60), True).tobytes("png")
    book = convert.Book("Libro", "Autora", png, [convert.Block("heading", 1, "Cap 1"), convert.Block("p", 1, "Uno.")],
                        [0], series="Serie", volume="1")
    uids = []
    for name, title in (("uno", "Libro"), ("dos", "Libro"), ("tres", "Otro libro")):
        book.title = title
        out = TMP / f"portada-{name}.epub"
        convert.write_epub(book, [(0, "Cap 1")], out)
        with zipfile.ZipFile(out) as z:
            assert z.read("OEBPS/cover.jpg")[:3] == b"\xff\xd8\xff"
        uids.append(re.search(r'<dc:identifier id="uid">([^<]+)<', epub_file(out, "OEBPS/content.opf"))[1])
    assert uids[0] == uids[1] != uids[2] and uids[0].startswith("urn:uuid:"), uids


def test_kepub_wraps_sentences_and_keeps_text():
    src, compact_kobo = TMP / "compacto.epub", TMP / "compacto.kepub.epub"
    accessibility_epub(src, "3.0", "<p>Texto.</p>", lang="es")
    compact_book = convert.analyze(src)
    convert.write_epub(compact_book, [(0, "Libro")], compact_kobo, style=convert.ORIGINAL, contents=False,
                       title_cover=False, kepub=True)
    ns = "{http://www.w3.org/1999/xhtml}"
    with zipfile.ZipFile(compact_kobo) as z:
        compact = ET.fromstring(z.read("OEBPS/sec001.xhtml"))
    span = compact.find(f"{ns}body/{ns}div/{ns}div/{ns}p/{ns}span")
    assert span.text == "Texto." and span.get("class") == "koboSpan"

    book = convert.Book("Libro", "", jpeg(60, 80), [
        convert.Block("heading", 1, "Capítulo 1: Inicio"),
        convert.Block("p", 1, "Hola. ¿Vienes? Tom &amp; Jerry <i>dijo algo. Y más</i> fin"),
        convert.Block("p", 1, "Sin punto final")], [0])
    plain, kobo = TMP / "normal.epub", TMP / "kobo.kepub.epub"
    convert.write_epub(book, [(0, "Capítulo 1: Inicio")], plain)
    convert.write_epub(book, [(0, "Capítulo 1: Inicio")], kobo, kepub=True)
    assert convert.check_epub(kobo) == [], convert.check_epub(kobo)
    with zipfile.ZipFile(plain) as a, zipfile.ZipFile(kobo) as b:
        before, after = a.read("OEBPS/sec001.xhtml").decode(), b.read("OEBPS/sec001.xhtml").decode()
    text = lambda s: " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s)).split())
    assert text(before) == text(after), (before, after)
    ids = re.findall(r'class="koboSpan" id="(kobo\.\d+\.\d+)"', after)
    assert len(ids) == len(set(ids)) >= 6, ids
    assert '<span class="koboSpan" id="kobo.2.1">Hola. </span>' in after, after
    assert re.search(r'<i><span class="koboSpan" id="kobo\.2\.\d+">dijo algo\. </span>', after), after
    assert 'id="book-columns"' in after and 'id="book-inner"' in after, after
    assert all("koboSpan" in p for p in re.findall(r"<p[^>]*>.*?</p>", after)), after
    assert convert._sentences("Uno. Dos... ¿Tres? «Cuatro.» cinco") == ["Uno. ", "Dos... ", "¿Tres? ",
                                                                        "«Cuatro.» ", "cinco"]


def test_check_epub_reports_problems():
    out = TMP / "revisar.epub"
    convert.write_epub(sectioned_book(), [(0, "Cap 1"), (6, "Cap 2")], out)
    assert convert.check_epub(out) == []
    broken = TMP / "roto.epub"
    with zipfile.ZipFile(out) as src, zipfile.ZipFile(broken, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            if name == "OEBPS/sec001.xhtml":
                data = PAGE_MARK.sub("", data.decode()).encode()
                data = data.replace(b"<p>Uno.</p>", b'<p>Uno &amp; <img src="img/no.jpg" alt=""/></p><p>sin cerrar')
            if name == "OEBPS/sec002.xhtml":
                data = re.sub(rb"<p>.*?</p>", b"", data)
            dst.writestr(name, data)
    problems = convert.check_epub(broken)
    assert any("sec001.xhtml: XML no válido" in p for p in problems), problems
    assert "Capítulo vacío: Cap 2" in problems, problems
    empty_part = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Parte uno"),
                                                 convert.Block("heading", 1, "Cap 1"), convert.Block("p", 1, "Ya.")], [0, 1])
    convert.write_epub(empty_part, [(0, "Parte uno"), (1, "Cap 1")], out)
    assert convert.check_epub(out) == []  # una portadilla vacía es a propósito
    # «Frase Final» y su lámina, que va en la página de al lado, tampoco está vacía
    drawn = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Frase Final"),
                                            convert.Block("image", 1, image=jpeg(300, 400))], [0])
    convert.write_epub(drawn, [(0, "Frase Final")], out, full_page=True)
    assert convert.check_epub(out) == []


def test_check_epub_finds_wrong_image_type_local_anchor_and_mimetype():
    """Un PNG guardado como .jpg, un enlace «#ancla» a nada en el mismo archivo y un mimetype comprimido
    que no va el primero: problemas que los lectores no perdonan."""
    blocks = [convert.Block("heading", 1, "Cap 1"), convert.Block("p", 1, "Uno."),
              convert.Block("image", 1, image=jpeg(10, 10))]
    out = TMP / "revisar-tipos.epub"
    convert.write_epub(convert.Book("Libro", "", jpeg(10, 10), blocks, [0]), [(0, "Cap 1")], out)
    assert convert.check_epub(out) == [], convert.check_epub(out)
    png = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 4, 4), False).tobytes("png")
    broken = TMP / "revisar-tipos-roto.epub"
    with zipfile.ZipFile(out) as src, zipfile.ZipFile(broken, "w", zipfile.ZIP_DEFLATED) as dst:
        for name in sorted(src.namelist(), key=lambda n: n == "mimetype"):  # mimetype al final
            data = src.read(name)
            if name == "OEBPS/img/b00002.jpg":
                data = png
            if name == "OEBPS/sec001.xhtml":
                data = data.replace(b"Uno.</p>", b'<a href="#nada">Uno.</a></p>')
            dst.writestr(name, data)
    problems = convert.check_epub(broken)
    assert "img/b00002.jpg no es una imagen JPEG, aunque así se declara" in problems, problems
    assert "sec001.xhtml: enlace roto a #nada" in problems, problems
    assert any(p.startswith("El archivo mimetype no va el primero") for p in problems), problems


def test_epub_links_mean_the_same_to_every_part_of_the_app():
    """La consulta («?v=1») no es parte del nombre del archivo, «//sitio» no está en el libro y cada parte se decodifica
    una vez: la revisión daba por roto «#caf%C3%A9», y el PDF perdía los estilos de «style.css?v=1»."""
    from lnc.motor import faithful
    from lnc.motor.convert.epub_checks import _zip_path
    from lnc.motor.typeset.composer import resolve

    page = "OPS/pag.xhtml"
    table = {"#café": (page, "café"), "#caf%C3%A9": (page, "café"), "#nota%2520a": (page, "nota%20a"), "#": (page, ""),
             "?v=1": (page, ""), "style.css?v=1": ("OPS/style.css", ""), "otra.xhtml?v=1#x": ("OPS/otra.xhtml", "x"),
             "../img/a%20b.png": ("img/a b.png", ""), "a%23b%3Fc.png": ("OPS/a#b?c.png", ""),
             "x.xhtml#a?b": ("OPS/x.xhtml", "a?b"), "/OPS/x.css": ("OPS/x.css", ""), "//example.org/a": None,
             "https://example.org/a": None, "data:image/png;base64,AA#x": None}
    assert {href: resolve(page, href) for href in table} == table
    for href, target in table.items():
        found = {_zip_path(page, href), faithful._resolve(page, href)}
        assert found == {target[0] if target else href}, (href, found)

    out, linked = TMP / "enlaces.epub", TMP / "enlaces-raros.epub"
    convert.write_epub(sectioned_book(), [(0, "Cap 1"), (6, "Cap 2")], out)
    good = ("#café", "#caf%C3%A9", "#c100%25", "?v=1#café", "sec002.xhtml?v=1", "sec002.xhtml?v=1#titulo", "//example.org/a")
    bad = ("#cafe", "#caf%25C3%25A9", "sec009.xhtml?v=1", "sec002.xhtml?v=1#nada")
    with zipfile.ZipFile(out) as src, zipfile.ZipFile(linked, "w") as dst:
        for info in src.infolist():
            data = src.read(info)
            if info.filename == "OEBPS/sec001.xhtml":
                more = '<p id="café">A</p><p id="c100%">B</p>' + "".join(f'<p><a href="{h}">C</a></p>' for h in good + bad)
                data = data.replace(b"</body>", more.encode() + b"</body>")
            dst.writestr(info, data)
    problems = convert.check_epub(linked)
    assert problems == [f"sec001.xhtml: enlace roto a {href}" for href in bad], problems


def accessibility_epub(path, version, body, lang="", metadata=""):
    """EPUB mínimo de un solo XHTML para las pruebas de check_accessibility."""
    lang_attr = f' lang="{lang}" xml:lang="{lang}"' if lang else ""
    page = ('<?xml version="1.0" encoding="utf-8"?>\n'
            f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"{lang_attr}>'
            f'<head><title>Libro</title></head><body>{body}</body></html>')
    opf = ('<?xml version="1.0" encoding="utf-8"?>\n'
           f'<package xmlns="http://www.idpf.org/2007/opf" version="{version}" unique-identifier="id">\n'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
           '<dc:identifier id="id">x</dc:identifier><dc:title>Libro</dc:title><dc:language>es</dc:language>'
           f'{metadata}</metadata>\n'
           '<manifest><item id="sec" href="sec001.xhtml" media-type="application/xhtml+xml"/></manifest>\n'
           '<spine><itemref idref="sec"/></spine></package>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:'
                   'tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type='
                   '"application/oebps-package+xml"/></rootfiles></container>')
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/sec001.xhtml", page)


def test_check_accessibility_reports_problems():
    """Los cinco avisos de accesibilidad de un EPUB 3: sin idioma, un título que salta de h1 a h3, una imagen sin
    alt, notas e índice sin role (uno por archivo y tipo, no por elemento) y sin schema:accessMode."""
    out = TMP / "accesibilidad-avisos.epub"
    accessibility_epub(out, "3.0", '<h1>Cap 1</h1><h3>Sub</h3><img src="img/foto.jpg"/>'
                        '<p><a epub:type="noteref" href="#n1">1</a> y <a epub:type="noteref" href="#n2">2</a></p>'
                        '<aside epub:type="footnote" id="n1">Nota</aside>')
    assert convert.check_accessibility(out) == [
        "sec001.xhtml: sin idioma (lang)",
        "sec001.xhtml: el título salta de h1 a h3",
        "sec001.xhtml: imagen sin texto alternativo (img/foto.jpg)",
        'sec001.xhtml: epub:type="noteref" sin role (los lectores de pantalla usan role)',
        'sec001.xhtml: epub:type="footnote" sin role (los lectores de pantalla usan role)',
        "Faltan los metadatos de accesibilidad (schema:accessMode)"], convert.check_accessibility(out)


def test_check_accessibility_accepts_correct_epub():
    """Un EPUB 3 correcto no da avisos: idioma, alt (aunque sea vacío, decorativo), h1 seguido de h2, role en las
    notas y schema:accessMode."""
    out = TMP / "accesibilidad-correcta.epub"
    accessibility_epub(out, "3.0", '<h1>Cap 1</h1><h2>Sub</h2><img src="img/foto.jpg" alt=""/>'
                        '<p><a epub:type="noteref" role="doc-noteref" href="#n1">1</a></p>'
                        '<aside epub:type="footnote" role="doc-footnote" id="n1">Nota</aside>',
                        lang="es", metadata='<meta property="schema:accessMode">textual</meta>')
    assert convert.check_accessibility(out) == []


def test_check_accessibility_reads_epub_type_as_tokens():
    """epub:type puede ser una lista («footnote rearnote»): se compara por tokens y el aviso nombra el token."""
    out = TMP / "accesibilidad-tokens.epub"
    accessibility_epub(out, "3.0", '<h1>Cap 1</h1><h2>Sub</h2>'
                        '<aside epub:type="footnote rearnote" id="n1">Nota</aside>',
                        lang="es", metadata='<meta property="schema:accessMode">textual</meta>')
    assert convert.check_accessibility(out) == [
        'sec001.xhtml: epub:type="footnote" sin role (los lectores de pantalla usan role)']


def test_check_accessibility_accepts_generated_epub_and_epub2():
    """El EPUB 3 y el EPUB 2 que escribe la app, con ilustración y nota, no dan avisos: alt, idioma, títulos en
    orden, role en las notas y el índice, y los metadatos de accesibilidad del EPUB 3."""
    doc = pymupdf.open()
    cw = 11 * 0.6
    x = 92 + len("Primera linea del capitulo con su nota") * cw
    add_page(doc, 1, [
        (72, 100, "Capitulo 1: Inicio", 20, "helv"),
        (92, 140, line("Primera linea del capitulo con su nota", 57), 11, "cour"),
        (x, 137, "1", 7, "cour"),
        (x + 7 * 0.6, 140, ". Fin.", 11, "cour"),
        (72, 720, "1 Una nota al pie.", 9, "cour"),
    ])
    body = [(92, 150, line("Texto encima de la ilustracion", 57), 11, "cour"),
            (72, 164, line("que sigue en la segunda linea", 60), 11, "cour"),
            (72, 178, "fin.", 11, "cour")]
    page = add_page(doc, 2, body)
    art = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 85), False)
    art.clear_with(120)
    page.insert_image(page.rect, pixmap=art, keep_proportion=False, overlay=False)
    path = TMP / "accesibilidad.pdf"
    doc.save(path)
    book = convert.analyze(path)
    chapters = [(k, convert._plain(book.blocks[k])) for k in book.candidates]
    for epub2 in (False, True):
        out = TMP / ("accesibilidad-3.epub" if not epub2 else "accesibilidad-2.epub")
        convert.write_epub(book, chapters, out, epub2=epub2)
        text = epub_text(out)
        assert '<img src="img/' in text and 'id="ref1"' in text, (epub2, text)  # ilustración y nota de verdad
        assert convert.check_epub(out) == [], (epub2, convert.check_epub(out))
        assert convert.check_accessibility(out) == [], (epub2, convert.check_accessibility(out))
    final = TMP / "accesibilidad-3-notas-finales.epub"
    convert.write_epub(book, chapters, final, endnotes=True)
    assert "OEBPS/notas.xhtml" in zipfile.ZipFile(final).namelist(), zipfile.ZipFile(final).namelist()
    assert convert.check_accessibility(final) == [], convert.check_accessibility(final)


def test_epub_keeps_frame_alignment_and_lists():
    """Lo que el editor guarda como «<marco centro>» o «<lista decimal>» sale en el EPUB: el párrafo centrado dentro
    de su recuadro y los elementos seguidos del mismo estilo en una sola lista, y vuelve igual al texto del editor."""
    import zipfile

    book = convert.analyze(framed_pdf())
    start = book.candidates[0] + 1
    lines = convert.section_text(book, start, len(book.blocks)).split("\n\n")
    lines[2] = lines[2].replace("<marco>", "<marco centro>")
    lines[5:6] = ["<lista decimal>Primero", "<lista decimal>Segundo", "<lista circle>Suelto"]
    convert.edit_section(book, start, len(book.blocks), "\n\n".join(lines))
    assert [b.align for b in book.blocks[start + 1:start + 3]] == ["frame", "frame-center"]
    assert convert.section_text(book, start, len(book.blocks)).split("\n\n")[:8] == lines[:8]
    out = TMP / "recuadro-listas.epub"
    convert.write_epub(book, [(book.candidates[0], "Capitulo 1")], out)
    with zipfile.ZipFile(out) as z:
        page = next(z.read(n).decode() for n in z.namelist() if n.endswith(".xhtml") and b"Lorna" in z.read(n))
    assert '<p class="sub center">' in page and page.count('<div class="marco">') == 2, page
    assert ('<ol class="lista" style="list-style-type: decimal">\n<li>Primero</li>\n<li>Segundo</li>\n</ol>\n'
            '<ul class="lista" style="list-style-type: circle">\n<li>Suelto</li>\n</ul>') in page, page
    assert convert.check_epub(out) == [], convert.check_epub(out)


def test_epub_extras_pages_classes_fonts_metadata():
    blocks = [convert.Block("heading", 1, "Cap 1"), convert.Block("p", 1, "Uno."),
              convert.Block("p", 1, "Querida Ana:", align="center"), convert.Block("p", 2, "【Habilidad adquirida】"),
              convert.Block("heading", 2, "Parte 1"), convert.Block("p", 3, "Tres.")]
    book = convert.Book("Libro", "Tappei Nagatsuki", b"", blocks, [0], illustrator="Otsuka", proofreader="HaruK",
                        subjects="Fantasía, Isekai", date="2014", original_title="Re:Zero")
    out = TMP / "extras.epub"
    convert.write_epub(book, [(0, "Cap 1")], out, breaks=[4], font="Literata", reading=True)
    sec, nav = epub_file(out, "OEBPS/sec001.xhtml", marks=True), epub_file(out, "OEBPS/nav.xhtml")
    opf, css = epub_file(out, "OEBPS/content.opf"), epub_file(out, "OEBPS/style.css")
    # entre corchetes, un párrafo normal: la ventana de estado es un recuadro que se ve en la hoja
    assert '<p class="center">Querida Ana:</p>' in sec, sec
    assert re.search(r"<p>(<span [^>]*></span>)?【Habilidad adquirida】</p>", sec), sec
    assert "status" not in css, css
    assert "<h2" not in sec and "Parte 1" not in sec, sec  # el apartado va como separador
    assert 'id="pg1"' in sec and 'id="pg2"' in sec and 'id="pg3"' in sec, sec
    assert 'epub:type="page-list"' in nav and 'href="sec001.xhtml#pg3"' in nav, nav
    assert ">ill</meta>" in opf and ">pfr</meta>" in opf and "Nagatsuki, Tappei" in opf, opf
    assert "<dc:subject>Isekai</dc:subject>" in opf and "<dc:date>2014</dc:date>" in opf and "Re:Zero" in opf, opf
    assert '@font-face' in css and 'font-family: "Literata"' in css, css
    with zipfile.ZipFile(out) as z:
        assert sum(n.endswith(".ttf") for n in z.namelist()) == 4
    assert "min</span>" in epub_file(out, "OEBPS/contents.xhtml")
    assert convert.check_epub(out) == []
    old = TMP / "epub2.epub"
    convert.write_epub(book, [(0, "Cap 1")], old, epub2=True)
    opf2 = epub_file(old, "OEBPS/content.opf")
    assert 'version="2.0"' in opf2 and "refines" not in opf2 and 'opf:role="aut"' in opf2, opf2
    assert 'properties=' not in opf2 and "nav.xhtml" not in opf2  # EPUB 2: el índice es toc.ncx
    ET.fromstring(opf2.encode())


def test_epub2_files_are_xhtml_11_without_nav():
    """EPUBCheck daba unos 85 errores por libro con «EPUB 2»: DOCTYPE de HTML5 en vez del de XHTML 1.1,
    <meta charset> (no existe en XHTML 1.1) y nav.xhtml con <nav epub:type>, que EPUB 2 no tiene: su índice es toc.ncx."""
    B = convert.Block
    book = convert.Book("Libro", "Autora", jpeg(300, 400), [B("heading", 1, "Cap 1"), B("p", 1, 'Texto<span class="nota">una nota</span>.')], [0])
    for contents in (True, False):
        out = TMP / f"epub2-{contents}.epub"
        convert.write_epub(book, [(0, "Cap 1")], out, epub2=True, contents=contents, credits=True)
        with zipfile.ZipFile(out) as z:
            names = z.namelist()
            pages = {n: z.read(n).decode() for n in names if n.endswith(".xhtml")}
            opf = z.read("OEBPS/content.opf").decode()
        assert "OEBPS/nav.xhtml" not in names and "nav.xhtml" not in opf, (names, opf)
        for name, text in pages.items():
            assert ('<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">'
                    in text), (name, text[:200])
            assert "<meta charset" not in text and 'http-equiv="Content-Type"' in text and "epub:" not in text, name
            ET.fromstring(text.encode())
        toc = '<reference type="toc" title="Índice" href="contents.xhtml"/>'
        assert (toc in opf) == contents and ('type="toc"' in opf) == contents, opf
        assert not convert.check_epub(out), convert.check_epub(out)
    epub3 = TMP / "epub3.epub"
    convert.write_epub(book, [(0, "Cap 1")], epub3)
    assert "<!DOCTYPE html>" in epub_file(epub3, "OEBPS/sec001.xhtml") and "OEBPS/nav.xhtml" in zipfile.ZipFile(epub3).namelist()


def test_epub2_formats_inline_text_and_externalizes_separator_icons():
    from tests.test_design_engine import _sample_traced_svg

    B = convert.Block
    inline = ('<u>Subrayado</u> <s>Tachado</s> <mark>Resaltado</mark> <bdi>Aislado</bdi><wbr/>.'
              ' <ruby>Base<rp>(</rp><rt>lectura</rt><rp>)</rp></ruby>')
    separator = B("break", 1)
    separator.title = convert.separator_subtitle_label(separator, choice="Icono propio")
    blocks = [B("heading", 1, "<u>Inicio</u>"), B("p", 1, inline), separator,
              B("image", 1, image=jpeg(32, 48))]
    book = convert.Book("Libro", "", jpeg(32, 48), blocks, [0])
    out = TMP / "marcado-epub2.epub"
    convert.write_epub(book, [(0, "Inicio")], out, epub2=True, full_page=True,
                       separator="Icono propio", separator_icon=_sample_traced_svg())
    with zipfile.ZipFile(out) as z:
        ns = "{http://www.w3.org/1999/xhtml}"
        chapter = ET.fromstring(z.read("OEBPS/sec001.xhtml"))
        assert not {ns + tag for tag in ("u", "s", "mark", "bdi", "wbr")} & {el.tag for el in chapter.iter()}
        spans = {el.text: el.get("style", "") for el in chapter.iter(ns + "span")}
        assert "underline" in spans["Inicio"] and "underline" in spans["Subrayado"]
        assert "line-through" in spans["Tachado"] and "background" in spans["Resaltado"]
        icon = chapter.find(f'.//{ns}p[@class="brk"]/{ns}img')
        assert icon is not None and icon.get("alt") == ""
        src = icon.get("src")
        contents = ET.fromstring(z.read("OEBPS/contents.xhtml"))
        assert contents.find(f'.//{ns}img[@src="{src}"]').get("alt") == ""
        assert "Base (lectura)" in "".join(chapter.itertext())
        svg = "{http://www.w3.org/2000/svg}svg"
        assert ET.fromstring(z.read("OEBPS/" + src)).tag == svg
        assert f'href="{src}" media-type="image/svg+xml"' in z.read("OEBPS/content.opf").decode()
        for name in z.namelist():
            if name.endswith(".xhtml"):
                assert not list(ET.fromstring(z.read(name)).iter(svg)), name
    assert not convert.check_epub(out), convert.check_epub(out)

    out3 = TMP / "marcado-epub3.epub"
    convert.write_epub(book, [(0, "Inicio")], out3, separator="Icono propio", separator_icon=_sample_traced_svg())
    chapter3 = epub_file(out3, "OEBPS/sec001.xhtml")
    assert inline in chapter3 and "<svg" in chapter3


def test_epub2_keeps_gif_media_type_in_illustration_and_title_page():
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (16, 16), "blue").save(buf, "GIF")
    gif, png = buf.getvalue(), io.BytesIO()
    Image.new("RGB", (16, 16), "red").save(png, "PNG")
    B = convert.Block
    book = convert.Book("Libro", "", jpeg(32, 48), [B("heading", 1, "Inicio"), B("p", 1, "Texto."),
                                                    B("image", 1, image=png.getvalue())], [0])
    source = TMP / "fuente-gif.epub"
    original = io.BytesIO()
    convert.write_epub(book, [(0, "Inicio")], source)
    original.write(source.read_bytes())
    with zipfile.ZipFile(original) as zin, zipfile.ZipFile(source, "w") as zout:
        for entry in zin.infolist():
            name, data = entry.filename, zin.read(entry)
            if name == "OEBPS/img/b00002.png":
                name, data = name.replace(".png", ".gif"), gif
            elif name.endswith((".xhtml", ".opf")):
                data = data.replace(b"b00002.png", b"b00002.gif").replace(b"image/png", b"image/gif")
            zout.writestr(name, data)
    opened = convert.analyze(source)
    assert any(b.kind == "image" and b.image == gif for b in opened.blocks)
    out = TMP / "ilustracion-gif.epub"
    convert.write_epub(opened, [(opened.candidates[0], "Inicio")], out, epub2=True, credits=True,
                       title_image=convert.image_key(gif))
    with zipfile.ZipFile(out) as z:
        opf = z.read("OEBPS/content.opf").decode()
        gifs = [name for name in z.namelist() if name.endswith(".gif")]
        assert len(gifs) == 2 and "OEBPS/img/titulo.gif" in gifs
        for name in gifs:
            assert z.read(name) == gif and f'href="{name[6:]}" media-type="image/gif"' in opf
    assert not convert.check_epub(out), convert.check_epub(out)


def test_epub_does_not_embed_restricted_fonts():
    from unittest.mock import patch
    from lnc.sesion.conversion import _write_checked
    from tests.test_pdf_typeset import _variable_font

    font = TMP / "cerrada.ttf"
    _variable_font(font, "Mi Cerrada", rights=2)
    B = convert.Block
    style = {"id": "est-cer", "name": "Cerrada", "props": {"font_family": "Mi Cerrada"}}
    book = convert.Book("Libro", "", jpeg(32, 48), [B("heading", 1, "Inicio"),
                       B("p", 1, '<span style="font-family: Mi Cerrada">Texto.</span>', opening='<p class="est-cer">')],
                        [0], named_styles=[style])
    out = TMP / "fuente-restringida.epub"
    options = {"font": str(font), "heading_font": str(font), "subset_fonts": False}
    told = ["La fuente «Mi Cerrada» no permite ir dentro de un EPUB: lleva otra en su lugar."]
    with patch("lnc.motor.convert.fonts._SYSTEM_INDEX", {"mi cerrada": [(font, 0, 400, False)]}):
        assert _write_checked(book, [(0, "Inicio")], out, (), options) == told
    with zipfile.ZipFile(out) as z:
        assert not any("/fonts/" in name for name in z.namelist())
        assert b"@font-face" not in z.read("OEBPS/style.css")
    assert "Texto." in epub_file(out, "OEBPS/sec001.xhtml")

    opened = convert.analyze(out)
    reissued = TMP / "fuente-restringida-reeditada.epub"
    chapters = [(k, convert._plain(opened.blocks[k])) for k in opened.candidates]
    assert _write_checked(opened, chapters, reissued, (), options) == told
    with zipfile.ZipFile(reissued) as z:
        assert not any("/fonts/" in name for name in z.namelist())


def test_contents_subtitles_hang_from_chapter_and_sit_left():
    """En «Contenido» los subtítulos cuelgan de su capítulo con una raya a la izquierda, como las flechas de la
    lista de la ventana; en el texto van a la izquierda: centrados bajo un título centrado se confundían con él.
    Sin la opción «Índice», no hay página «Contenido» (el índice del lector, nav, sigue)."""
    B = convert.Block
    book = convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1: Uno"), B("p", 1, "Texto."),
                                          B("heading", 1, "Lado de la bruja"), B("p", 1, "Más.")], [0])
    out = TMP / "contenido-subtitulos.epub"
    convert.write_epub(book, [(0, "Capítulo 1: Uno")], out, style="Novela ligera")
    css, page = epub_file(out, "OEBPS/style.css"), epub_file(out, "OEBPS/contents.xhtml")
    bare = TMP / "sin-contenido.epub"
    convert.write_epub(book, [(0, "Capítulo 1: Uno")], bare, contents=False)
    with zipfile.ZipFile(bare) as z:
        names = z.namelist()
    assert re.search(r"ol\.toc ol \{[^}]*border-left", css) and re.search(r"\nh2 \{ text-align: left", css), css
    assert "<ol><li><a" in page and "Lado de la bruja" in page, page
    assert "OEBPS/contents.xhtml" not in names and "OEBPS/nav.xhtml" in names, names
    assert convert.check_epub(out) == [] and convert.check_epub(bare) == []


def test_window_cover_row_and_contents_option():
    """La lista empieza por «Portada»: elegirla muestra su página del PDF y la portada del EPUB, y no cuenta como
    fila del libro. La casilla «Índice» de la barra decide si el EPUB lleva la página «Contenido». Bajo la portada,
    la fila «Contenido»: muestra el índice impreso del PDF y la página del EPUB con los títulos de la lista, y un
    clic en su tipo la pone o la quita, como la casilla."""
    from lnc.ventana import app
    from PySide6.QtWidgets import QCheckBox
    root, window = visible_window()
    window.pdf = TMP / f"portada-{time_ns()}.pdf"
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo 1: Uno", 20, "helv")])
    add_page(doc, 2, [(72, 100, "Contents", 20, "helv"), (72, 140, "Capitulo 1: Uno ..... 1", 11, "helv")])
    doc.save(window.pdf)
    cover = pymupdf.open(window.pdf)[0].get_pixmap(dpi=30).tobytes("jpg")
    window.show_book(convert.Book("Libro", "", cover, [convert.Block("heading", 1, "Capítulo 1: Uno"),
                                                      convert.Block("p", 1, "Texto.")], [0]))
    window.tree.set("0", "title", "Capítulo 1: El comienzo")  # renombrado en la lista: así va al índice
    toc = window.tree.topLevelItem(1)
    toc_row = [toc.text(n) for n in range(4)]
    window.tree.setCurrentItem(toc)
    root.update()
    toc_shown = window.pdf_page, window.epub_caption.text()
    with pymupdf.open(window.preview_path) as epub:
        epub.layout(width=300, height=500)
        toc_text = epub.load_page((1, 0)).get_text()
    window.contents_var.set(False)  # la casilla: la fila pasa a «Quitar»
    root.update()
    toc_off, toc_epub = toc.text(0), window.epub_view.message
    window.contents_var.set(True)
    first = window.tree.topLevelItem(0)
    row = [first.text(n) for n in range(3)]
    children = window.tree.get_children()
    window.tree.setCurrentItem(first)
    root.update()
    shown = window.epub_caption.text(), window.pdf_page, window.tree.selection()
    box = next(b for b in window.options_row.findChildren(QCheckBox) if b.text() == "Índice")
    default = window.write_options()["contents"]
    box.click()
    off = window.write_options()["contents"]
    window.close()
    assert row == ["Portada", "Portada", ""] and app.COVER not in children and children[0] == "0", (row, children)
    assert shown == ("EPUB · portada", 0, ()), shown
    assert default is True and off is False, (default, off)
    assert toc_row == ["Índice", "Contenido", "", "2"] and app.CONTENTS not in children, toc_row
    assert toc_shown[0] == 1 and "Contenido" in toc_text and "El comienzo" in toc_text, (toc_shown, toc_text)
    assert toc_off == "Quitar" and "sin" in toc_epub, (toc_off, toc_epub)


def test_custom_font_is_embedded():
    """Una fuente propia (.ttf/.otf) va dentro del EPUB; si el archivo desaparece, la ventana vuelve a la del
    lector y lo dice."""
    import shutil
    font = TMP / "Mi Letra.ttf"
    shutil.copy(convert.FONT_DIR / "bitter-400-normal.ttf", font)
    book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Cap 1"), convert.Block("p", 1, "Uno.")], [0])
    out = TMP / "fuente.epub"
    convert.write_epub(book, [(0, "Cap 1")], out, font=str(font))
    css = epub_file(out, "OEBPS/style.css")
    with zipfile.ZipFile(out) as z:
        names = [n for n in z.namelist() if n.startswith("OEBPS/fonts/")]
    assert names == ["OEBPS/fonts/propia.ttf"] and css.count("@font-face") == 1, (names, css)
    assert 'font-family: "Mi Letra"' in css and convert.check_epub(out) == [], css
    root, window = visible_window()
    window.show_book(book)
    window.apply_state({"font": "Mi Letra.ttf", "font_file": str(font)})
    box = window.font_box  # la «Letra:» de la barra de abajo
    shown, option = box.currentText(), window.write_options()["font"]
    window.apply_state({"font": "Otra.ttf", "font_file": str(TMP / "Otra.ttf")})
    fallback, status = window.font_var.get(), window.status.text()
    picked = []
    for answer in (str(font), ""):  # elegir el archivo; después, cancelar: se queda la anterior
        window.ask_font_file = lambda a=answer: a
        box.setCurrentText("Otra…")
        box.activated.emit(box.currentIndex())
        picked.append((window.font_var.get(), box.currentText()))
    window.close()
    assert picked == [("Mi Letra.ttf", "Mi Letra.ttf")] * 2, picked
    assert shown == "Mi Letra.ttf" and option == str(font), (shown, option)
    assert fallback == "Del lector" and "Otra.ttf" in status, (fallback, status)


def test_text_cover():
    """Portada dibujada: JPEG de 1200×1800, otro color con otra serie, y un título larguísimo no falla."""
    book = convert.Book("Re:Zero", "Tappei Nagatsuki", b"", [], [], series="Re:Zero", volume="3")
    cover = convert.text_cover(book)
    pix = pymupdf.Pixmap(cover)
    other = convert.text_cover(convert.Book("Re:Zero", "Tappei Nagatsuki", b"", [], [], series="Otra", volume="3"))
    long = convert.text_cover(convert.Book("Título " * 45, "", b"", [], []))
    assert cover[:3] == b"\xff\xd8\xff" and (pix.width, pix.height) == (1200, 1800), (pix.width, pix.height)
    assert other != cover and long[:3] == b"\xff\xd8\xff"
    root, window = visible_window()
    window.pdf = make_covers()
    window.show_book(convert.analyze(window.pdf))
    window.set_cover(("text", ""))
    label, drawn = window.cover_label.text(), window.book.cover
    window.close()
    assert label == "Portada: con título" and drawn[:3] == b"\xff\xd8\xff", label


def test_kepub_option_profiles_and_names():
    from lnc.ventana import app

    assert app._epub_name("C:/x/Libro", True) == "C:/x/Libro.kepub.epub"
    assert app._epub_name("C:/x/Libro.epub", True) == "C:/x/Libro.kepub.epub"
    assert app._epub_name("C:/x/Libro.KEPUB.epub", False) == "C:/x/Libro.epub"
    assert app._epub_name("Vol. 1", False) == "Vol. 1.epub"
    assert app.PROFILES["Kobo"]["kepub"] and not app.PROFILES["Kindle"]["kepub"]
    assert app.PROFILES["Kindle"]["shrink_size"] == 1600 and not app.PROFILES["Kindle"]["gray"]
    assert all("kepub" in p for name, p in app.PROFILES.items() if name != "Personalizado")
    assert app._write_options({"kepub": True})["kepub"] and not app._write_options({})["kepub"]
    assert "kepub" in app.INHERITED and "kepub" in sys.modules["lnc.ventana.options"].BOOK_KEYS


def test_analyze_reads_epub():
    """Un EPUB se lee por su HTML (read_epub): cada archivo es una sección con el nombre de su índice, con la cursiva
    y la ilustración; la marca de página al principio del párrafo no entra en el texto editable."""
    pdf = TMP / "Ida y vuelta - Volumen 2.pdf"
    make_novel().replace(pdf)
    book = convert.analyze(pdf)
    epub = TMP / "Ida y vuelta - Volumen 2 (LNC).epub"
    convert.write_epub(book, [(k, convert._plain(book.blocks[k])) for k in book.candidates], epub)
    again = convert.analyze(epub)
    titles = [again.blocks[k].title for k in again.candidates]
    assert titles[-2:] == ["Capitulo 1: Inicio", "Capitulo 2: Final"], titles
    assert "Ella penso <i>que era tarde.</i>" in [b.html for b in again.blocks], [b.html for b in again.blocks][:8]
    assert any(b.kind == "image" for b in again.blocks)
    assert not any(convert._plain(b) == "Capitulo 1" for b in again.blocks), "el número quedó como párrafo"


def test_window_result_dialog_shows_accessibility_warnings():
    """«EPUB listo» cuenta los avisos de accesibilidad aparte (el libro abre igual) y «Ver» despliega la lista."""
    from PySide6.QtWidgets import QLabel, QPlainTextEdit, QPushButton

    out = TMP / "resultado-accesible.epub"
    accessibility_epub(out, "3.0", '<h1>Cap 1</h1><img src="img/foto.jpg"/>')
    root, window = visible_window()
    window.result_dialog(str(out))
    dialog = window.result_window
    listing = next(w for w in dialog.findChildren(QPlainTextEdit))
    hidden_before = listing.isHidden()
    next(b for b in dialog.findChildren(QPushButton) if b.text() == "Ver").click()
    labels = [w.text() for w in dialog.findChildren(QLabel)]
    shown, text = listing.isVisible(), listing.toPlainText()
    window.close()
    assert dialog.windowTitle() == "EPUB listo", dialog.windowTitle()
    assert any(t.startswith("Accesibilidad: 3 avisos") for t in labels), labels
    assert hidden_before and shown and "imagen sin texto alternativo" in text, text


def test_check_epub_validates_html_and_unmanifested_xhtml():
    """check_epub valida el XML de archivos .html/.htm declarados como application/xhtml+xml y avisa
    en español de archivos XHTML presentes en el zip que no están en el manifiesto."""
    cont = '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'
    opf = ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>T</dc:title><dc:identifier id="id">x</dc:identifier><dc:language>es</dc:language></metadata>'
           '<manifest><item id="c" href="c.html" media-type="application/xhtml+xml"/></manifest>'
           '<spine><itemref idref="c"/></spine></package>')
    # 1. c.html con XML roto
    p1 = TMP / "html_roto.epub"
    with zipfile.ZipFile(p1, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", cont)
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/c.html", "<html><body><p>sin cerrar<br></body></html>")
    probs1 = convert.check_epub(p1)
    assert any("c.html: XML no válido" in pr for pr in probs1), probs1

    # 2. archivo .xhtml huérfano en el zip no declarado en content.opf
    p2 = TMP / "xhtml_huerfano.epub"
    with zipfile.ZipFile(p2, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", cont)
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/c.html", '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><body><p>ok</p></body></html>')
        z.writestr("OEBPS/extra.xhtml", '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><body><p>huérfano</p></body></html>')
    probs2 = convert.check_epub(p2)
    assert any("OEBPS/extra.xhtml no está en el manifiesto" in pr for pr in probs2), probs2


def test_long_separators_stay_on_one_line():
    """Un separador largo del PDF (77 guiones bajos o 42 rombos) o escrito con saltos de línea nunca pasa de una
    línea en el EPUB, ni siquiera en pantalla estrecha de móvil, y no rompe la lectura fiel de vuelta."""
    doc = pymupdf.open()
    add_page(doc, 1, [
        (120, 90, "Capitulo 1: Estado", 24, "helv"),
        (72, 140, line("Como le indico la diosa, penso en Estado en su mente.", 52), 12, "cour"),
        (72, 160, "_" * 77, 10, "cour"),
        (72, 185, line("Nombre: Takumi Iruma. Raza humana. Edad: quince.", 52), 12, "cour"),
        (72, 210, "◇" * 42, 10, "helv"),
        (72, 235, line("Despues del segundo separador sigue la escena normal.", 52), 12, "cour"),
        (240, 260, "* * *", 12, "cour"),
        (72, 285, line("Y tras un separador corto continua el capitulo.", 52), 12, "cour"),
    ])
    pdf = TMP / "separadores-largos.pdf"
    doc.save(pdf)
    doc.close()

    book = convert.analyze(pdf)
    # También probamos el caso extremo de 42 rombos si la fuente del PDF no tuviera ese glifo
    if not any("◇" in b.html for b in book.blocks if b.kind == "break"):
        book.blocks.insert(-1, convert.Block("break", 1, "◇" * 42))
    out = TMP / "separadores-largos.epub"
    chapters = [(k, convert._plain(book.blocks[k])) for k in book.candidates]
    convert.write_epub(book, chapters, out, separator="Imagen del original", contents=False)

    css = epub_file(out, "OEBPS/style.css")
    sec = epub_text(out)
    assert re.search(r"p\.brk \{[^}]*white-space: nowrap;[^}]*overflow: hidden;[^}]*overflow-wrap: normal", css), css
    assert '<p class="brk">* * *</p>' in sec, sec  # los cortos siguen igual, sin tamaño en línea
    assert re.search(r'<p class="brk" style="font-size: 0\.\d+em">_{77}</p>', sec), sec
    assert re.search(r'<p class="brk" style="font-size: 0\.\d+em">◇{42}</p>', sec), sec
    assert convert.check_epub(out) == [], convert.check_epub(out)

    # En MuPDF a ancho de móvil (300 pt), cada separador ocupa exactamente 1 línea y cabe dentro de la página
    rendered = pymupdf.open(out)
    rendered.layout(rect=pymupdf.Rect(0, 0, 300, 560), fontsize=12)
    lines = [(ln["bbox"], "".join(s["text"] for s in ln["spans"]))
             for pg in rendered for bl in pg.get_text("dict")["blocks"]
             for ln in bl.get("lines", [])]
    rendered.close()
    u_lines = [(box, txt) for box, txt in lines if "___" in txt]
    d_lines = [(box, txt) for box, txt in lines if "◇◇◇" in txt]
    assert len(u_lines) == 1 and 0 <= u_lines[0][0][0] < u_lines[0][0][2] <= 300, u_lines
    assert len(d_lines) == 1 and 0 <= d_lines[0][0][0] < d_lines[0][0][2] <= 300, d_lines

    # Saltos explícitos (<br/> o \n) dentro de un separador también se reducen a una línea
    multiline = convert._separator(convert.Block("break", 1, "* * *<br/>* * *"), 0, "Clásico",
                                   "Imagen del original", {})
    custom = convert._separator(convert.Block("break", 1, "* * *"), 0, "Clásico",
                                "✦\n" + "_" * 60, {})
    assert "<br" not in multiline and "\n" not in multiline, multiline
    assert "\n" not in custom and "font-size:" in custom, custom

    # Ida y vuelta fiel: los separadores siguen leyéndose como break y un separador largo cambiado va en 1 línea
    again = convert.analyze(out)
    assert sum(1 for b in again.blocks if b.kind == "break") >= 3
    faithful_out = TMP / "separadores-largos-fiel.epub"
    convert.write_epub(again, [(c, again.blocks[c].title) for c in again.candidates], faithful_out,
                       style=convert.ORIGINAL, separator="_" * 70, contents=False)
    fbody = epub_text(faithful_out)
    assert "white-space: nowrap" in fbody and "font-size:" in fbody, fbody
    assert convert.check_epub(faithful_out) == [], convert.check_epub(faithful_out)


def test_page_words_keep_to_their_line_with_a_stretched_font():
    """Con una fuente que estira su caja (Cambria, Farming Life 1), MuPDF da a cada palabra el alto de tres líneas:
    el panel «Original» y el PDF anotado marcaban las vecinas. page_words la recorta a su línea (Block.lines)."""
    doc = pymupdf.open()
    page = doc.new_page()
    for y, text in ((100, "Antes de todo."), (121, "Palabra cambiada aqui."), (142, "Despues de todo.")):
        page.insert_text((72, y), text, fontname="tiro", fontsize=12)
    doc = stretched_times(doc)
    words = convert.page_words(doc, ((1, 72, 109, 300, 124.6, 22),))
    assert [w for *_, w in words] == ["Palabra", "cambiada", "aqui."], words
    assert all(109 <= r.y0 and r.y1 <= 124.6 for _, r, _ in words), words


def test_annotated_pdf_marks_corrections_on_the_original_pages():
    """«Exportar como → PDF anotado»: una copia del PDF con las palabras cambiadas subrayadas y una nota con el
    párrafo corregido; un párrafo añadido va como nota tras el anterior; lo que no cambió no lleva nada."""
    rows = ["Me dio dos abrigos de lana gruesa.", "A primera vista eran iguales.", "Nada mas que decir.",
            "Esto sobraba."]
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 130 + 14 * i, t, 11, "helv") for i, t in enumerate(rows)])
    src = TMP / "anotar.pdf"
    doc.save(src)
    line = lambda i: (1, *doc[0].search_for(rows[i])[0], len(rows[i]))
    blocks = [convert.Block("p", 1, "Me dio dos abrigos de seda fina.", lines=(line(0),)),
              convert.Block("p", 1, rows[1], lines=(line(1),)),
              convert.Block("p", 1, "Un párrafo que no estaba."),
              convert.Block("p", 1, rows[2], lines=(line(2),)),
              convert.Block("p", 1, "", lines=(line(3),))]
    out = TMP / "anotado.pdf"
    seen = []  # el proceso de trabajo da progress(hechos, total): con uno solo fallaba en el primer párrafo
    notes = convert.annotate_pdf(convert.Book("Libro", "", b"", blocks, []), src, out,
                                 progress=lambda done, total: seen.append(total))
    with pymupdf.open(out) as done:
        kinds = sorted((a.type[1], a.info["content"]) for a in done[0].annots())
    assert notes == 3 and seen and set(seen) == {len(blocks)}, (notes, seen)
    assert kinds == [("Highlight", "")] * 4 + [("Text", "Añadido: Un párrafo que no estaba."),
                     ("Text", "Corregido: Me dio dos abrigos de seda fina."), ("Text", "Párrafo eliminado")], kinds
    assert not Path(convert.partial_path(out)).exists()


def test_epub_full_page_illustrations_get_their_own_page():
    """full_page: cada ilustración centrada va en su propio archivo del spine, a pantalla completa (SVG que la
    encaja y página fija en EPUB 3), y el capítulo sigue en otro archivo; el índice, las notas y la lista de páginas
    apuntan al archivo donde quedó su ancla. Sin la opción, o en la pestaña EPUB del editor (stamp), no se parte."""
    B = convert.Block
    blocks = [B("image", 1, image=jpeg(30, 40)),  # lámina a color del principio: «Ilustraciones»
              B("heading", 2, "Capítulo 1"), B("p", 2, "Antes de la ilustración."),
              B("image", 3, image=jpeg(30, 40)),
              B("heading", 4, "Escena dos"), B("p", 4, 'Después<span class="nota">Una nota.</span> de ella.'),
              B("image", 4, image=jpeg(20, 20), align="left"),  # colocada a mano junto al texto: se queda
              B("p", 5, "Fin.")]
    book = convert.Book("Prueba", "", jpeg(10, 10), blocks, [1, 4])
    chapters = [(1, "Capítulo 1")]
    plain_out = TMP / "pagina-completa-no.epub"
    convert.write_epub(book, chapters, plain_out)
    with zipfile.ZipFile(plain_out) as z:
        assert not [n for n in z.namelist() if "-" in Path(n).name and n.endswith(".xhtml")], z.namelist()

    out = TMP / "pagina-completa.epub"
    convert.write_epub(book, chapters, out, full_page=True, contents=True)
    assert convert.check_epub(out) == [], convert.check_epub(out)
    opf = epub_file(out, "OEBPS/content.opf")
    spine = re.findall(r'<itemref idref="([^"]+)"([^>]*)/>', opf)
    hrefs = dict(re.findall(r'<item id="([^"]+)" href="([^"]+)"', opf))
    order = [hrefs[i] for i, _ in spine]
    fixed = {hrefs[i] for i, props in spine if "rendition:layout-pre-paginated" in props}
    assert order[order.index("sec002.xhtml"):] == ["sec002.xhtml", "sec002-1.xhtml", "sec002-2.xhtml"], order
    assert fixed == {"sec001.xhtml", "sec002-1.xhtml"}, (fixed, order)
    for name in fixed:
        page = epub_file(out, f"OEBPS/{name}")
        assert 'viewBox="0 0 30 40"' in page and "<image" in page and 'name="viewport"' in page, page
        # un lector que no hace página fija (Readest) la centra en la página, no pegada arriba
        assert re.search(r"<style[^>]*>html, body, section \{ height: 100%", page), page
        assert ">" not in re.search(r"<style[^>]*>(.*?)</style>", page).group(1), page  # Readest lo escapa y la tira
        assert re.search(rf'<item id="[^"]+" href="{name}"[^>]*properties="svg"', opf), opf
    first, second = epub_file(out, "OEBPS/sec002.xhtml"), epub_file(out, "OEBPS/sec002-2.xhtml")
    assert "Antes de la ilustración." in first and "<img" not in first, first
    assert "Escena dos" in second and 'class="img img-left"' in second and "Fin." in second, second
    assert 'href="#nota1"' in second and 'id="nota1"' in second, second  # la llamada y su nota, juntas
    nav = epub_file(out, "OEBPS/nav.xhtml")
    assert re.search(r'href="sec002-2\.xhtml#t\d+"', nav) and 'href="sec002-2.xhtml#pg4"' in nav, nav

    old = TMP / "pagina-completa-epub2.epub"
    convert.write_epub(book, chapters, old, full_page=True, epub2=True)
    assert convert.check_epub(old) == [], convert.check_epub(old)
    assert "rendition:" not in epub_file(old, "OEBPS/content.opf")

    # La vista previa de la ventana (MuPDF, fit) escribe la misma página fija que el libro: preview.device_image la
    # encaja en la pantalla sin los márgenes de MuPDF (antes una <img> en una página del dispositivo, con ellos)
    shown = TMP / "pagina-completa-mupdf.epub"
    convert.write_epub(convert.Book("Prueba", "", jpeg(10, 10), [B("image", 1, image=jpeg(300, 400))], []), [],
                       shown, full_page=True, contents=False, fit=(360, 640), preview=True)
    with zipfile.ZipFile(shown) as z:
        pages = [z.read(n).decode() for n in z.namelist() if n.endswith(".xhtml")]
    page = next(text for text in pages if 'viewBox="0 0 300 400"' in text)
    assert "<img" not in page and 'name="viewport"' in page, page

    stamped = TMP / "pagina-completa-editor.epub"
    convert.write_epub(book, chapters, stamped, full_page=True, stamp=True, preview=True)
    with zipfile.ZipFile(stamped) as z:
        assert "OEBPS/sec002-1.xhtml" not in z.namelist(), z.namelist()
    # …pero la pestaña EPUB del editor la enseña igual: un bloque del tamaño de la vista, sellado con su bloque
    view = epub_file(stamped, "OEBPS/sec002.xhtml")
    whole = re.search(r'<div data-lnc="3" class="img pagina-completa" style="[^"]*100vh[^"]*">(.*?)</div>', view)
    assert whole and 'viewBox="0 0 30 40"' in whole[1], view
    assert 'data-lnc="6" class="img img-left"' in view, view  # la colocada a mano, como siempre


def test_epub_title_styles_and_toc_styles_and_subtitles():
    """«Estilo de los títulos» sobreescribe el h1 sin tocar el cuerpo, «Estilo del índice» da formato a contents.xhtml
    y toc_subtitles=False oculta los subtítulos tanto en Contenido como en nav.xhtml y toc.ncx."""
    B = convert.Block
    book = convert.Book("Prueba", "", b"", [
        B("heading", 1, "Capítulo 1: Comienzo"),
        B("p", 1, "Primer párrafo del capítulo."),
        B("heading", 1, "Escena primera"),
        B("p", 1, "Segundo párrafo."),
        B("heading", 2, "Capítulo 2: Desenlace"),
        B("p", 2, "Último párrafo."),
    ], [0, 2, 4])
    chapters = [(0, "Capítulo 1: Comienzo"), (4, "Capítulo 2: Desenlace")]

    out1 = TMP / "titulos-indice-1.epub"
    convert.write_epub(book, chapters, out1, style="Clásico", title_style="Doble línea",
                       toc_style="Novela ligera", toc_subtitles=True, contents=True)
    css1 = epub_file(out1, "OEBPS/style.css")
    toc1 = epub_file(out1, "OEBPS/contents.xhtml")
    nav1 = epub_file(out1, "OEBPS/nav.xhtml")
    assert "border-top: 1px solid #999999; border-bottom: 1px solid #999999" in css1, css1
    assert "ol.toc { text-align: center; }" in css1, css1
    assert "Escena primera" in toc1 and "Escena primera" in nav1, (toc1, nav1)
    assert convert.check_epub(out1) == [], convert.check_epub(out1)

    out2 = TMP / "titulos-indice-2.epub"
    convert.write_epub(book, chapters, out2, style="Novela ligera", title_style="Barra lateral",
                       toc_style="Con líneas", toc_subtitles=False, contents=True)
    css2 = epub_file(out2, "OEBPS/style.css")
    toc2 = epub_file(out2, "OEBPS/contents.xhtml")
    nav2 = epub_file(out2, "OEBPS/nav.xhtml")
    ncx2 = epub_file(out2, "OEBPS/toc.ncx")
    assert "border-left: 3px solid #777777" in css2, css2
    assert "ol.toc > li { margin: 0; padding: 0.45em 0; border-bottom: 1px solid #cccccc; }" in css2, css2
    assert "Capítulo 1: Comienzo" in toc2 and "Escena primera" not in toc2, toc2
    assert "Escena primera" not in nav2 and "Escena primera" not in ncx2, (nav2, ncx2)
    assert convert.check_epub(out2) == [], convert.check_epub(out2)

    # Todos los estilos de libro, de títulos y de índice generan CSS válido y EPUB sin errores
    from lnc.editor import editor as sheet_editor
    for style in convert.STYLES:
        assert sheet_editor.validate_css(convert.STYLES[style]) == [], style
    for ts in convert.TITLE_STYLE_CHOICES:
        assert sheet_editor.validate_css(convert.TITLE_STYLES[ts]) == [], ts
    for tcs in convert.TOC_STYLE_CHOICES:
        assert sheet_editor.validate_css(convert.TOC_STYLES[tcs]) == [], tcs
    out3 = TMP / "titulos-indice-3.epub"
    convert.write_epub(book, chapters, out3, style="Fantasía", title_style="Ornamentado",
                       toc_style="Tarjetas", separator="— ❖ —", contents=True)
    css3 = epub_file(out3, "OEBPS/style.css")
    assert 'content: "❖"' in css3 and "h1.toc::after { content: none; }" in css3, css3
    assert "rgba(128, 128, 128, 0.08)" in css3, css3
    assert convert.check_epub(out3) == [], convert.check_epub(out3)


def test_epub_toc_advanced_configuration():
    """Configuración completa del índice: título propio, separar subtítulos de la página y del lector, disposición y
    estilo de subtítulos, formatos de minutos y tiempo total, y páginas auxiliares en contents.xhtml."""
    from lnc.editor import editor as sheet_editor

    B = convert.Block
    long_text = " ".join(["palabra"] * 450)
    book = convert.Book(
        "Prueba índice", "Autor", JPEG, [
            B("image", 1, "", image=JPEG, keep=True),
            B("heading", 2, "Capítulo 1: Inicio"),
            B("p", 2, f'{long_text}<span class="nota">Aclaración al final.</span>'),
            B("heading", 2, "Escena A"),
            B("p", 2, "Segundo párrafo."),
            B("heading", 2, "Escena B"),
            B("p", 2, long_text),
            B("heading", 3, "Capítulo 2: Final"),
            B("p", 3, long_text),
        ], [1, 3, 5, 7], description="Sinopsis de prueba.",
    )
    chapters = [(1, "Capítulo 1: Inicio"), (7, "Capítulo 2: Final")]

    # 1) Página sin subtítulos pero lector con subtítulos, título propio, minutos alineados y total, con páginas auxiliares
    out1 = TMP / "toc-config-1.epub"
    convert.write_epub(
        book, chapters, out1, contents=True, synopsis=True, credits=True, endnotes=True,
        toc_title="Índice general", toc_subtitles=False, toc_nav_subtitles="Capítulos y subtítulos",
        toc_heading_align="Izquierda", reading=True, toc_reading_format="Alineado a la derecha",
        toc_reading_total=True, toc_inc_synopsis=True, toc_inc_credits=True,
        toc_inc_front_imgs=False, toc_inc_notes=True,
    )
    toc1 = epub_file(out1, "OEBPS/contents.xhtml")
    nav1 = epub_file(out1, "OEBPS/nav.xhtml")
    ncx1 = epub_file(out1, "OEBPS/toc.ncx")
    css1 = epub_file(out1, "OEBPS/style.css")
    assert convert.check_epub(out1) == [], convert.check_epub(out1)
    assert '<h1 class="toc" id="titulo">Índice general</h1>' in toc1, toc1
    assert "Índice general" in nav1, nav1
    assert "Escena A" not in toc1 and "Escena A" in nav1 and "Escena A" in ncx1, (toc1, nav1)
    assert "Sinopsis" in toc1 and "Página de título" in toc1 and "Notas" in toc1, toc1
    assert "Ilustraciones" not in toc1, toc1
    assert 'class="toc-total"' in toc1 and "Lectura estimada:" in toc1, toc1
    assert 'class="min min-right"' in toc1 and "span.min-right" in css1, (toc1, css1)

    # 2) Página con subtítulos en línea (·) pero lector solo capítulos, minutos entre paréntesis
    out2 = TMP / "toc-config-2.epub"
    convert.write_epub(
        book, chapters, out2, contents=True, toc_style="Editorial", toc_subtitles=True,
        toc_nav_subtitles="Solo capítulos", toc_sub_layout="En línea (·)", toc_sub_style="Cursiva y tenue",
        reading=True, toc_reading_format="Entre paréntesis", toc_inc_front_imgs=True,
    )
    toc2 = epub_file(out2, "OEBPS/contents.xhtml")
    nav2 = epub_file(out2, "OEBPS/nav.xhtml")
    ncx2 = epub_file(out2, "OEBPS/toc.ncx")
    assert convert.check_epub(out2) == [], convert.check_epub(out2)
    assert "Escena A" in toc2 and "Escena B" in toc2 and "toc-sep" in toc2, toc2
    assert "Escena A" not in nav2 and "Escena A" not in ncx2, (nav2, ncx2)
    assert "Ilustraciones" in toc2 and "min)" in toc2, toc2

    # 86: el primer capítulo ya se llama así: el nombre, una vez en cada índice
    convert.write_epub(book, [(1, "Ilustraciones"), (7, "Capítulo 2: Final")], out2, contents=True)
    assert convert.check_epub(out2) == [], convert.check_epub(out2)
    toc2, nav2 = epub_file(out2, "OEBPS/contents.xhtml"), epub_file(out2, "OEBPS/nav.xhtml")
    assert toc2.count(">Ilustraciones<") == nav2.count(">Ilustraciones</a>") == 1, (toc2, nav2)
    convert.write_epub(book, [(1, "Ilustraciones adicionales"), (7, "Capítulo 2: Final")], out2, contents=True)
    nav2 = epub_file(out2, "OEBPS/nav.xhtml")  # otro nombre: las láminas del principio siguen a mano
    assert ">Ilustraciones</a>" in nav2 and ">Ilustraciones adicionales</a>" in nav2, nav2

    # 3) Disposiciones con raya y viñeta, y validación CSS de todas las combinaciones de toc_css
    for layout, mark in (("Con raya (—)", "— "), ("Con viñeta (•)", "• ")):
        out = TMP / f"toc-layout-{len(mark)}-{layout[4]}.epub"
        convert.write_epub(book, chapters, out, contents=True, toc_subtitles=True, toc_sub_layout=layout)
        toc = epub_file(out, "OEBPS/contents.xhtml")
        assert mark in toc and convert.check_epub(out) == [], (layout, toc)
    for align in convert.TOC_ALIGN_CHOICES:
        for lay in convert.TOC_SUB_LAYOUT_CHOICES:
            for sub in convert.TOC_SUB_STYLE_CHOICES:
                for rfmt in convert.TOC_READING_FORMATS:
                    css = convert.toc_css("Con líneas", align, lay, sub, rfmt, reading_total=True)
                    assert sheet_editor.validate_css(css) == [], (align, lay, sub, rfmt)




def test_epub_without_contents_page_links_no_toc_outside_the_spine():
    # Con «Índice» apagado, el punto de referencia y el <guide> del índice iban a nav.xhtml, que no está en el
    # spine: epubcheck lo da por error (RSC-011)
    book = convert.Book("Sin índice", "", b"", [convert.Block("p", 1, "Texto.")], [])
    for epub2 in (False, True):
        out = TMP / f"sin-indice-{epub2}.epub"
        convert.write_epub(book, [], out, contents=False, epub2=epub2)
        assert convert.check_epub(out) == [], convert.check_epub(out)
        opf = epub_file(out, "OEBPS/content.opf")
        spine = set(re.findall(r'<itemref idref="([^"]+)"', opf))
        in_spine = {href for ident, href in re.findall(r'<item id="([^"]+)" href="([^"]+)"', opf) if ident in spine}
        linked = re.findall(r'<reference [^>]*href="([^"#]+)', opf)
        if not epub2:
            linked += re.findall(r'<a epub:type="[^"]+" href="([^"#]+)', epub_file(out, "OEBPS/nav.xhtml"))
        assert linked and set(linked) <= in_spine, (epub2, linked, in_spine)


def test_epub_hand_edited_file_follows_what_the_app_writes_now():
    """Un archivo editado a mano en el explorador (la portada) guarda lo que la app escribía entonces: si la app
    escribe ahora otra cosa (otro título), lo editado se lleva a lo nuevo; si choca con lo cambiado, va el de la app.
    Las revisiones de antes (solo la huella) siguen como estaban. merge_edits hace lo mismo con texto."""
    B = convert.Block
    book = convert.Book("Libro", "", jpeg(60, 90), [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno.")], [0])
    out = TMP / "portada-base.epub"
    convert.write_epub(book, [(0, "Capítulo 1")], out)
    base = epub_file(out, "OEBPS/cover.xhtml")
    mine = base.replace("</body>", '<p class="extra">Hola</p>\n</body>')
    book.css_overrides = {"OEBPS/cover.xhtml": mine, "OEBPS/cover.xhtml#base": base}
    book.title = "Otro título"
    convert.write_epub(book, [(0, "Capítulo 1")], out)
    merged = epub_file(out, "OEBPS/cover.xhtml")
    book.css_overrides["OEBPS/cover.xhtml"] = base.replace("<title>Libro</title>", "<title>Mío</title>")
    convert.write_epub(book, [(0, "Capítulo 1")], out)
    clash = epub_file(out, "OEBPS/cover.xhtml")
    book.css_overrides = {"OEBPS/cover.xhtml": mine, "OEBPS/cover.xhtml#base": convert.file_key(base.encode())}
    convert.write_epub(book, [(0, "Capítulo 1")], out)
    legacy = epub_file(out, "OEBPS/cover.xhtml")
    assert "Otro título" in merged and '<p class="extra">Hola</p>' in merged, merged
    assert "Otro título" in clash and "Mío" not in clash, clash
    assert "Otro título" in legacy and "extra" not in legacy, legacy
    assert convert.merge_edits("abc def", "abc DEF", "xx abc def") == "xx abc DEF"
    assert convert.merge_edits(["a", "b"], ["a", "B"], ["a", "c"]) is None


def test_title_card_nests_its_episodes_in_the_toc():
    """Farming Life 1: una portadilla de capítulo (solo ilustración, título «Capítulo…») agrupa los episodios que
    la siguen en el índice del lector, en «Contenido» y en toc.ncx, hasta la siguiente portadilla. El prólogo
    (con texto) no agrupa nada y las palabras del autor salen del grupo."""
    para = lambda page: convert.Block("p", page, "Un parrafo cualquiera de la historia con bastante texto.")
    card = lambda page, title: [convert.Block("heading", page, title, opening=convert.HIDDEN_TITLE),
                                convert.Block("image", page, image=JPEG)]
    blocks = (card(1, "Prólogo: La llegada") + [para(2)] + card(3, "Capítulo 1: El viaje")
              + [convert.Block("heading", 4, "1 - Uno"), para(4), convert.Block("heading", 5, "2 - Dos"), para(5)]
              + card(6, "Capítulo final: El pueblo") + [convert.Block("heading", 7, "1 - Tres"), para(7),
                                                       convert.Block("heading", 8, "Palabras del autor"), para(8)])
    heads = [k for k, b in enumerate(blocks) if b.kind == "heading"]
    book = convert.Book("Libro", "", JPEG, blocks, heads)
    out = TMP / "portadillas-indice.epub"
    convert.write_epub(book, [(k, blocks[k].html) for k in heads], out)
    with zipfile.ZipFile(out) as z:
        nav, contents, ncx = (z.read(f"OEBPS/{n}").decode() for n in ("nav.xhtml", "contents.xhtml", "toc.ncx"))
    tree = lambda text: re.sub(r'<a href="[^"]*">|</a>|<span class="min">[^<]*</span>|\s+', "", text)
    toc = tree(nav[nav.index('<nav epub:type="toc"'):nav.index("</nav>")])
    assert ("<li>Prólogo:Lallegada</li><li>Capítulo1:Elviaje<ol><li>1-Uno</li><li>2-Dos</li></ol></li>"
            "<li>Capítulofinal:Elpueblo<ol><li>1-Tres</li></ol></li><li>Palabrasdelautor</li>") in toc, toc
    assert ("Capítulo1:Elviaje<ol><li>1-Uno</li><li>2-Dos</li></ol></li>") in tree(contents), contents
    points = re.findall(r"<navPoint|</navPoint>|<text>[^<]*</text>", ncx)
    labels = " ".join(p[6:-7] if p.startswith("<text>") else "/" if p.startswith("</") else "<" for p in points)
    assert "Capítulo 1: El viaje < 1 - Uno / < 2 - Dos / / < Capítulo final" in labels, labels


def test_design_template_css_goes_after_style_and_changes_only_what_it_sets():
    """«Diseñar plantilla…»: lo elegido sale en la hoja del EPUB, tras el estilo, los títulos y los recuadros (gana);
    una plantilla vacía o con valores que no conoce deja el EPUB como estaba."""
    book = convert.Book("Libro", "", JPEG, [convert.Block("heading", 1, "Capítulo 1"),
                                            convert.Block("p", 1, "Texto del capítulo."),
                                            convert.Block("p", 1, "HP 10/10", align="frame-left")], [0])
    plain, styled, junk = TMP / "plantilla-0.epub", TMP / "plantilla-1.epub", TMP / "plantilla-2.epub"
    convert.write_epub(book, [(0, "Capítulo 1")], plain)
    template = {"align": "Izquierda", "number": "Grande", "ornament": "❖", "band": "Cinta", "opening": "Capitular",
                "color": "#AA3300", "box": "Pergamino", "note": "Discretas", "size": "Grande"}
    convert.write_epub(book, [(0, "Capítulo 1")], styled, title_style="Recuadro", template=template)
    convert.write_epub(book, [(0, "Capítulo 1")], junk, template={"align": "Arriba", "color": "rojo", "x": 1})
    css = epub_file(styled, "OEBPS/style.css")
    assert "h1 { text-align: left; font-size: 1.6em; color: #aa3300;" in css, css
    assert css.index("border: 1px solid #888888; background-color: transparent") < css.index("background-color: rgba(170, 51, 0, 0.13)")
    assert 'content: "❖"' in css and "h1 + p::first-letter" in css and "#fbf6e9" in css
    assert epub_file(junk, "OEBPS/style.css") == epub_file(plain, "OEBPS/style.css")
    # la línea bajo el título sigue la alineación del título; sin alineación, centrada
    assert "margin: 0.55em 0 0;" in convert.template_css({"ornament": "Línea", "align": "Izquierda"})
    assert "margin: 0.55em 0 0 auto;" in convert.template_css({"ornament": "Línea", "align": "Derecha"})
    assert "margin: 0.55em auto 0;" in convert.template_css({"ornament": "Línea"})


def test_inline_selected_fonts_embedded_in_epub():
    """Las fuentes elegidas en el editor (<span style="font-family: …">) se incrustan con @font-face en el EPUB
    (también en copia fiel) para que MuPDF y cualquier lector las muestren, y la limpieza de la hoja web conserva
    las comillas escapadas en style."""
    from lnc.editor import websheet

    cleaned = websheet.markup.clean('<span style="font-family: &quot;Comic Sans MS&quot;">Hola</span>')
    assert cleaned == '<span style="font-family: &quot;Comic Sans MS&quot;">Hola</span>', cleaned

    B = convert.Block
    book = convert.Book("Fuentes", "Autor", JPEG, [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Párrafo normal."),
        B("p", 1, '<span style="font-family: &quot;Literata&quot;">Texto en Literata</span>'),
        B("p", 1, '<span style="font-family: &quot;Eagle Lake&quot;">Título decorativo</span>'),
    ], [0])
    out = TMP / "fuentes-en-linea.epub"
    convert.write_epub(book, [(0, "Capítulo 1")], out, contents=False)
    css = epub_file(out, "OEBPS/style.css")
    assert '@font-face' in css and 'font-family: "Literata"' in css and 'font-family: "Eagle Lake"' in css, css
    with zipfile.ZipFile(out) as z:
        fonts = [n for n in z.namelist() if n.startswith("OEBPS/fonts/")]
    assert len(fonts) >= 5, fonts  # 4 caras de Literata + 1 de Eagle Lake
    assert convert.check_epub(out) == [], convert.check_epub(out)
    # MuPDF dibuja cada span con su fuente incrustada y no con la de respaldo
    with pymupdf.open(out) as doc:
        doc.layout(rect=pymupdf.Rect(0, 0, 300, 500))
        spans = [(sp["text"], sp["font"]) for pg in doc for bl in pg.get_text("dict")["blocks"]
                 for ln in bl.get("lines", []) for sp in ln.get("spans", [])]
    lit_fonts = {f for t, f in spans if "Literata" in t}
    eagle_fonts = {f for t, f in spans if "decorativo" in t}
    assert any("Literata" in f for f in lit_fonts), spans
    assert any("Eagle" in f for f in eagle_fonts), spans

    # En una copia fiel, editar un párrafo añadiendo una fuente también la incrusta en el EPUB
    plain = TMP / "fuentes-fiel-origen.epub"
    convert.write_epub(convert.Book("Fiel", "Autor", JPEG, [B("heading", 1, "Capítulo 1"), B("p", 1, "Antes.")], [0]),
                       [(0, "Capítulo 1")], plain, contents=False)
    reopened = convert.analyze(plain)
    p_idx = next(k for k, b in enumerate(reopened.blocks) if b.kind == "p" and "Antes" in b.html)
    convert.edit_section(reopened, p_idx, p_idx + 1,
                         '<span style="font-family: &quot;Eagle Lake&quot;">Después.</span>')
    faithful_out = TMP / "fuentes-fiel-salida.epub"
    convert.write_epub(reopened, [(c, reopened.blocks[c].title) for c in reopened.candidates], faithful_out,
                       style=convert.ORIGINAL, contents=False)
    assert convert.check_epub(faithful_out) == [], convert.check_epub(faithful_out)
    with zipfile.ZipFile(faithful_out) as z:
        assert any(n.endswith(".ttf") for n in z.namelist()), z.namelist()
        assert any('font-family: "Eagle Lake"' in z.read(n).decode("utf-8", "ignore")
                   for n in z.namelist() if n.endswith(".css"))


def test_named_styles_local_generic_and_variable_fonts_in_epub():
    """Los estilos con nombre admiten genéricas (monospace…), fuentes OFL de títulos y cualquier fuente del equipo
    (incluso instancias variables), las incrustan reducidas sin duplicar las de inline y embedded_system_fonts solo
    informa de las fuentes del equipo con su peso tras reducirlas."""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib import TTFont
    from fontTools.ttLib.tables.TupleVariation import TupleVariation

    # Fuente variable sintética con instancia «Condensed»
    pen = TTGlyphPen(None)
    for step, point in enumerate(((0, 0), (0, 700), (500, 700), (500, 0))):
        (pen.lineTo if step else pen.moveTo)(point)
    pen.closePath()
    glyph = pen.glyph()
    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder([".notdef", "a"])
    fb.setupCharacterMap({ord("a"): "a"})
    fb.setupGlyf({".notdef": glyph, "a": glyph})
    fb.setupHorizontalMetrics({".notdef": (600, 0), "a": (600, 0)})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({"familyName": "VarPrueba", "styleName": "Regular"})
    fb.setupOS2()
    fb.setupPost()
    fb.setupFvar([("wdth", 75, 100, 100, "Width")], [{"location": {"wdth": 100}, "stylename": "Regular"},
                                                      {"location": {"wdth": 75}, "stylename": "Condensed"}])
    narrow = [(0, 0), (0, 0), (-200, 0), (-200, 0), (0, 0), (-200, 0), (0, 0), (0, 0)]
    fb.setupGvar({"a": [TupleVariation({"wdth": (-1.0, -1.0, 0.0)}, narrow)], ".notdef": []})
    var_path = TMP / "var-estilo.ttf"
    fb.save(var_path)
    local_path = convert.FONT_DIR / "liberation-400-normal.ttf"

    # Limpieza y CSS de genéricas, palabras clave rechazadas e inyección
    cleaned = convert.clean_named_styles([
        {"id": "est-sis", "name": "Sistema", "props": {"font_family": "Monospace"}},
        {"id": "est-chat", "name": "Chat", "props": {"font_family": "Mi Consola"}},
        {"id": "est-carta", "name": "Carta", "props": {"font_family": "VarPrueba Condensed"}},
        {"id": "est-titulo", "name": "Deco", "props": {"font_family": "Eagle Lake"}},
        {"id": "est-malo", "name": "Malo", "props": {"font_family": "inherit"}},
        {"id": "est-iny", "name": "Iny", "props": {"font_family": "lnc-mono"}},
    ])
    props_by_id = {s["id"]: s["props"] for s in cleaned}
    assert props_by_id["est-sis"] == {"font_family": "monospace"}
    assert props_by_id["est-chat"] == {"font_family": "Mi Consola"}
    assert props_by_id["est-carta"] == {"font_family": "VarPrueba Condensed"}
    assert props_by_id["est-titulo"] == {"font_family": "Eagle Lake"}
    assert "font_family" not in props_by_id["est-malo"] and "font_family" not in props_by_id["est-iny"]

    css = convert.named_styles_css(cleaned)
    assert "p.est-sis, .est-sis { font-family: monospace; }" in css
    assert 'p.est-chat, .est-chat { font-family: "Mi Consola", serif; }' in css
    assert 'p.est-carta, .est-carta { font-family: "VarPrueba Condensed", serif; }' in css

    fonts_mod = sys.modules[convert.find_system_font.__module__]
    before = fonts_mod._SYSTEM_INDEX
    fonts_mod._SYSTEM_INDEX = {
        "mi consola": [(local_path, 0, 400, False)],
        "varprueba": [(var_path, 0, 400, False)],
    }
    try:
        B = convert.Block
        book = convert.Book("Estilos locales", "Autor", JPEG, [
            B("heading", 1, "Capítulo 1"),
            B("p", 1, "Nivel 5.", opening='<p class="est-sis">'),
            B("p", 1, 'Mensaje de <span style="font-family: &quot;Mi Consola&quot;">chat</span>.',
              opening='<p class="est-chat">'),
            B("p", 1, "Carta aaa.", opening='<p class="est-carta">'),
            B("p", 1, '<span style="font-family: &quot;Literata&quot;">Cita libre</span>.',
              opening='<p class="est-titulo">'),
        ], [0], named_styles=cleaned)
        out = TMP / "estilos-locales.epub"
        convert.write_epub(book, [(0, "Capítulo 1")], out, font="Bitter", heading_font="Eagle Lake", contents=False)
    finally:
        fonts_mod._SYSTEM_INDEX = before

    assert convert.check_epub(out) == [], convert.check_epub(out)
    with zipfile.ZipFile(out) as z:
        sheet = z.read("OEBPS/style.css").decode()
        # Mi Consola declarada una sola vez (el estilo ya la cubre: inline no la duplica)
        assert sheet.count('font-family: "Mi Consola"') == 2, sheet  # 1 @font-face + 1 regla p.est-chat
        assert 'font-family: "VarPrueba Condensed"' in sheet
        assert 'font-family: "Eagle Lake"' in sheet
        # La fuente variable se incrustó ya fijada (sin tabla fvar y con avance estrecho 400)
        var_url = re.search(r'@font-face\s*\{[^}]*font-family: "VarPrueba Condensed"[^}]*url\("([^"]+)"\)', sheet)[1]
        var_font = TTFont(io.BytesIO(z.read(f"OEBPS/{var_url}")))
        assert "fvar" not in var_font and var_font["hmtx"]["a"][0] == 400
        # La fuente local se redujo respecto al archivo original
        cons_url = re.search(r'@font-face\s*\{[^}]*font-family: "Mi Consola"[^}]*url\("([^"]+)"\)', sheet)[1]
        cons_bytes = z.read(f"OEBPS/{cons_url}")
        assert len(cons_bytes) < local_path.stat().st_size

    # embedded_system_fonts informa solo de las fuentes del equipo (ni Bitter, ni Literata, ni Eagle Lake)
    embedded = convert.embedded_system_fonts(out)
    assert [f.family for f in embedded] == ["Mi Consola", "VarPrueba Condensed"], embedded
    assert embedded[0].size == len(cons_bytes) and embedded[0].files == (f"OEBPS/{cons_url}",)
    short, detail = convert.embedded_fonts_summary(embedded)
    assert "Fuentes del equipo incrustadas" in short and "Mi Consola" in short and "VarPrueba Condensed" in short
    assert "tras reducirlas" in short and "licencias" in short and short == detail

    # Resumen con 1 fuente y con más de 4 fuentes (recorta en el texto y detalla en el tooltip)
    one_short, _ = convert.embedded_fonts_summary(embedded[:1])
    assert one_short.startswith("Fuente del equipo incrustada: Mi Consola") and "tras reducirla" in one_short
    many = [convert.EmbeddedFont(f"F{n}", 1000 * (n + 1), (f"OEBPS/fonts/est{n}-0.ttf",)) for n in range(5)]
    many_short, many_tip = convert.embedded_fonts_summary(many)
    assert "y 2 más" in many_short and "F4" not in many_short and "F4" in many_tip

    # EPUB solo con fuentes OFL empaquetadas: sin aviso de fuentes del equipo
    ofl_out = TMP / "solo-ofl.epub"
    convert.write_epub(convert.Book("OFL", "Autor", JPEG, [B("heading", 1, "Cap"), B("p", 1, "Texto.")], [0]),
                       [(0, "Cap")], ofl_out, font="Literata", heading_font="Eagle Lake", contents=False)
    assert convert.embedded_system_fonts(ofl_out) == []


def test_design_gallery_presets_are_valid_and_distinct():
    assert 8 <= len(convert.GALLERY) <= 10
    styles = set()
    for name, preset in convert.GALLERY.items():
        assert name and preset["description"]
        template = preset["template"]
        assert template == convert.clean_template(template), name
        assert all(template[key] in choices for key, choices in convert.TEMPLATE_CHOICES.items() if key in template)
        assert preset["font"] in {"Del lector", *convert.FONTS}
        assert preset["heading_font"] in convert.HEADING_FONT_CHOICES
        css = convert.template_css(template)
        assert css and css not in styles, name
        styles.add(css)
