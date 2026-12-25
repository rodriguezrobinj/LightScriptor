"""Entrada Kindle y FictionBook, con exportación y apertura desde la ventana."""

import base64
import io
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from lnc.motor import convert
from lnc.util import sidefiles

TMP = None
DATA = Path(__file__).with_name("datos")
TITLES = ["Capítulo 1: La puerta", "Capítulo 2: El archivo"]


def _fb2():
    def image(color):
        out = io.BytesIO()
        Image.new("RGBA", (32, 48), color).save(out, "PNG")
        return base64.b64encode(out.getvalue()).decode("ascii")

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0" xmlns:l="http://www.w3.org/1999/xlink">
  <description><title-info>
    <author><first-name>Autora</first-name><last-name>de Prueba</last-name></author>
    <book-title>El Archivista de Lunaria</book-title>
    <annotation><p>Una anotación.</p><p>Dos párrafos.</p></annotation>
    <coverpage><image l:href="#portada"/></coverpage><lang>es-CO</lang>
  </title-info></description>
  <body>
    <section><title><p>{TITLES[0]}</p></title><p>Tomó <emphasis>la linterna</emphasis> con <strong>cuidado</strong>.</p>
      <empty-line/><empty-line/>
      <section><title><p>El pasillo</p></title>
        <epigraph><p>Comienza aquí.</p><text-author>Alguien</text-author></epigraph>
        <cite><p>Una cita.</p></cite>
        <p>Antes <image l:href="#mapa"/> después.</p>
        <poem><stanza><v>Primera línea</v><v>Segunda línea</v></stanza></poem>
        <table>
          <tr><th>Capítulo</th><th>Sección</th></tr>
          <tr><td>La puerta</td><td>Mapa &amp; <strong>linterna</strong></td></tr>
        </table>
      </section>
    </section>
    <section><title><p>{TITLES[1]}</p></title><p>Nadie respondió.</p></section>
  </body>
  <binary content-type="image/png" id="portada">{image((255, 0, 0, 0))}</binary>
  <binary content-type="image/png" id="mapa">{image((0, 0, 255, 128))}</binary>
</FictionBook>"""


def _chapters(book):
    return [(k, book.blocks[k].title or convert._plain(book.blocks[k])) for k in book.candidates]


def _assert_book(book, language):
    assert book.title == "El Archivista de Lunaria"
    assert book.author == "Autora de Prueba"
    assert book.language == language
    assert [title for _, title in _chapters(book)] == TITLES
    assert any(re.search(r"<i\b[^>]*>la linterna</i>", b.html) for b in book.blocks)


def _export(book, name):
    out = TMP / name
    convert.write_epub(book, _chapters(book), out)
    assert not convert.check_epub(out), convert.check_epub(out)
    with zipfile.ZipFile(out) as archive:
        opf = next(name for name in archive.namelist() if name.endswith(".opf"))
        assert f"<dc:language>{book.language}</dc:language>".encode() in archive.read(opf)


def test_ebook_input_mobi_azw3_azw():
    from loguru import logger

    data_dir = TMP / "acerca"
    azw = TMP / "copia.AZW"
    shutil.copyfile(DATA / "demo.azw3", azw)
    with patch.object(sidefiles, "data_dir", return_value=data_dir):
        messages = []
        with patch.object(sys, "stderr", None):
            logger.add(messages.append)
            mobi = convert.analyze(DATA / "demo.mobi")
            azw3 = convert.analyze(DATA / "demo.azw3")
        assert not messages
        again = convert.analyze(azw)

    for book in (mobi, azw3, again):
        _assert_book(book, "es")
    assert Path(azw3.origin).is_relative_to(data_dir)
    assert Path(azw3.origin).is_file() and azw3.origin == again.origin
    _export(mobi, "mobi.epub")
    _export(azw3, "azw3.epub")


def test_ebook_input_mobi_with_unmatched_printed_toc():
    from lnc.motor.convert.mobi_input import _read_html

    folder = TMP / "mobi7"
    folder.mkdir()
    path = folder / "book.html"
    path.write_text('<p>Prólogo.</p><a id="indice"></a><p>Índice impreso</p>'
                    '<p><a href="#capitulo">Ir al capítulo</a></p><p>Para Ana.</p>'
                    '<h1 id="capitulo">Capítulo 1</h1><p>La novela continúa aquí.</p>', encoding="utf-8")
    (folder / "content.opf").write_text(
        '<package xmlns="http://www.idpf.org/2007/opf"><metadata/><guide>'
        '<reference type="toc" href="book.html#indice"/></guide></package>', encoding="utf-8")
    for anchor in (None, "ausente", "capitulo"):
        if anchor:
            (folder / "toc.ncx").write_text(
                '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"><navMap><navPoint>'
                '<navLabel><text>Capítulo 1</text></navLabel>'
                f'<content src="book.html#{anchor}"/></navPoint></navMap></ncx>', encoding="utf-8")
        book = _read_html(path, folder / "libro.mobi")
        paragraphs = [convert._plain(block) for block in book.blocks if block.kind == "p"]
        assert paragraphs[0] == "Prólogo." and paragraphs[-1] == "La novela continúa aquí."
        assert ("Índice impreso" in paragraphs) == (anchor != "capitulo")
        assert ("Ir al capítulo" in paragraphs) == (anchor != "capitulo")
        assert "Para Ana." in paragraphs


def test_ebook_input_fb2_and_zip():
    path = TMP / "novela.fb2"
    path.write_text(_fb2(), encoding="utf-8")
    compressed = TMP / "novela.FB2.ZIP"
    with zipfile.ZipFile(compressed, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("LEEME.txt", "Novela")
        archive.write(path, "interior/novela.fb2")

    for source in (path, compressed):
        book = convert.analyze(source)
        _assert_book(book, "es-CO")
        assert book.description == "Una anotación.\nDos párrafos."
        assert book.cover.startswith(b"\xff\xd8")
        images = [b.image for b in book.blocks if b.kind == "image"]
        assert len(images) == 1 and images[0].startswith(b"\x89PNG")
        assert Image.open(io.BytesIO(images[0])).getpixel((0, 0)) == (0, 0, 255, 128)
        assert min(Image.open(io.BytesIO(book.cover)).getpixel((0, 0))) >= 250
        assert any(b.opening == "<h2>" and b.html == "El pasillo" for b in book.blocks)
        assert any("<b>cuidado</b>" in b.html for b in book.blocks)
        assert sum(b.kind == "break" for b in book.blocks) == 1
        assert any(b.html == "Una cita." and 'class="cita"' in b.opening for b in book.blocks)
        assert any(b.html == "Primera línea<br/>Segunda línea" for b in book.blocks)
        rows = [b.html for b in book.blocks if b.kind == "p" and " · " in b.html]
        assert rows == ["Capítulo · Sección", "La puerta · Mapa &amp; linterna"]
        _export(book, source.name + ".epub")


def test_ebook_input_fb2_size_limit():
    from lnc.motor.convert import fb2_input

    path = TMP / "límite.fb2"
    path.write_text(_fb2(), encoding="utf-8")
    size = path.stat().st_size
    with patch.object(fb2_input, "MAX_ZIP_ENTRY_BYTES", size):
        assert convert.analyze(path).title == "El Archivista de Lunaria"
    with patch.object(fb2_input, "MAX_ZIP_ENTRY_BYTES", size - 1), patch.object(fb2_input.ET, "parse") as parse:
        try:
            convert.analyze(path)
        except convert.BookError as error:
            assert "supera los 300 MB" in str(error)
        else:
            raise AssertionError("Se aceptó un FB2 por encima del límite.")
        parse.assert_not_called()


def test_ebook_input_mobi_size_limit():
    """Un MOBI con más texto del que cabe en un EPUB no se desempaqueta; uno que crece demasiado al hacerlo, no se
    lee (el temporal se borra igual)."""
    import tempfile
    from lnc.motor.convert import mobi_input

    source = DATA / "demo.mobi"
    with patch.object(sidefiles, "data_dir", return_value=TMP / "límite-mobi"):
        with patch.object(mobi_input, "MAX_ZIP_ENTRY_BYTES", 100), \
                patch("mobi.kindleunpack.unpackBook") as unpack:
            try:
                convert.analyze(source)
            except convert.BookError as error:
                assert "su texto supera los 300 MB" in str(error), error
            else:
                raise AssertionError("Se aceptó un MOBI por encima del límite.")
            unpack.assert_not_called()
        before = set(Path(tempfile.gettempdir()).glob("lnc-mobi-*"))
        # la cabecera puede mentir: lo desempaquetado se mide antes de leerlo (su book.html tiene 1034 bytes)
        with patch.object(mobi_input, "_check_header"), patch.object(mobi_input, "MAX_ZIP_ENTRY_BYTES", 1000):
            try:
                convert.analyze(source)
            except convert.BookError as error:
                assert "su texto supera los 300 MB" in str(error), error
            else:
                raise AssertionError("Se aceptó un MOBI que crece por encima del límite.")
        assert set(Path(tempfile.gettempdir()).glob("lnc-mobi-*")) == before
        assert convert.analyze(source).title  # sin los topes de prueba, se abre


def test_ebook_input_mobi_without_cover_view_and_epub():
    """Un MOBI sin imagen de portada: su vista del original empieza en el texto (no en «[image]») y cada capítulo
    en su página; su EPUB, con la portada del título, es válido."""
    with patch.object(sidefiles, "data_dir", return_value=TMP / "sin-portada"):
        book = convert.analyze(DATA / "demo.mobi")
        doc = convert.open_pdf(DATA / "demo.mobi")
    assert not book.cover
    assert "[image]" not in doc[0].get_text() and TITLES[0] in doc[0].get_text()
    for k, page in doc.docx_pages:
        assert convert._plain(book.blocks[k]) in doc[page].get_text(), (k, page)
    out = TMP / "sin-portada.epub"
    convert.write_epub(book, _chapters(book), out)
    assert not convert.check_epub(out)


def test_ebook_input_damaged_and_drm():
    from mobi.kindleunpack import unpackException

    for suffix, label in ((".fb2", "FB2"), (".fb2.zip", "FB2"), (".mobi", "MOBI")):
        path = TMP / f"roto{suffix}"
        path.write_bytes(b"<libro>")
        try:
            convert.analyze(path)
        except convert.BookError as e:
            assert str(e).startswith(f"No se pudo leer el {label}:")
        else:
            raise AssertionError(f"Se aceptó un archivo dañado: {path}")
    with patch("mobi.kindleunpack.unpackBook", side_effect=unpackException("Book is encrypted")):
        try:
            convert.analyze(TMP / "roto.mobi")
        except convert.BookError as e:
            assert str(e) == "El libro tiene DRM: LightScriptor no puede abrirlo"
        else:
            raise AssertionError("Se aceptó el libro protegido.")


def test_ebook_input_window_and_batch():
    from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDropEvent

    from lnc.ventana.app import files
    from lnc.ventana.app.input_formats import ready_books, sources
    from tests import helpers

    folder = TMP / "lote"
    folder.mkdir()
    extensions = (".mobi", ".azw3", ".azw", ".fb2", ".fb2.zip")
    paths = [folder / f"libro-{i}{ext}" for i, ext in enumerate(extensions)]
    shutil.copyfile(DATA / "demo.mobi", paths[0])
    for path in paths[1:3]:
        shutil.copyfile(DATA / "demo.azw3", path)
    paths[3].write_text(_fb2(), encoding="utf-8")
    with zipfile.ZipFile(paths[4], "w") as archive:
        archive.write(paths[3], "libro.fb2")

    assert sources(folder) == paths
    _, sizes = ready_books(folder, {}, set())
    assert set(ready_books(folder, sizes, set())[0]) == set(map(str, paths))
    with patch.object(files.filedialog, "askopenfilename", return_value="") as picker:
        files.FilesMixin.open_pdf(type("Ventana", (), {"settings": {}})())
    filters = picker.call_args.kwargs["filetypes"][0][1].split()
    assert all("*" + ext in filters for ext in extensions)

    root, win = helpers.visible_window()
    try:
        opened = []
        win.root.on_drop = opened.append
        for path in paths:
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(path))])
            args = (Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            enter = QDragEnterEvent(QPoint(20, 20), *args)
            drop = QDropEvent(QPointF(20, 20), *args)
            win.root.dragEnterEvent(enter)
            win.root.dropEvent(drop)
            assert enter.isAccepted() and drop.isAccepted()
        assert [Path(path) for path in opened] == paths

        win.open_path(str(paths[4]))
        assert helpers.wait_for(lambda: win.book is not None and not win.done, 20.0)
        assert win.source_kind() == "FB2" and win.lang_var.get() == "es-CO"
        assert win.pdf_doc is not None and win.pdf_doc.page_count >= 1
        assert "La puerta" in "".join(page.get_text() for page in win.pdf_doc)

        with patch.object(files.filedialog, "askdirectory", return_value=folder), patch.object(win, "run") as run:
            win.convert_folder()
        work, args, _ = run.call_args.args
        assert work is files._batch and [Path(path) for path in args[0]] == paths
        with patch.object(sidefiles, "data_dir", return_value=TMP / "cache-lote"):
            results = work(*args)
        assert len(results) == len(paths) and not any(error or problems for _, error, problems in results), results
        assert sources(folder) == paths
        # el lote toma el idioma del libro, como la ventana (el FB2 dice es-CO; las opciones, es)
        from lnc.sesion import conversion
        from lnc.sesion.paths import _epub_name, _out
        with zipfile.ZipFile(_epub_name(_out(paths[3]), False)) as archive:
            opf = next(name for name in archive.namelist() if name.endswith(".opf"))
            assert b"<dc:language>es-CO</dc:language>" in archive.read(opf)
        # y vuelve a quitar lo quitado con «Archivos sin uso» que guarda la revisión
        prepare, cleaned = conversion._prepare, []

        def reviewed(pdf, options):
            book, chapters, removed, state = prepare(pdf, options)
            return book, chapters, removed, {**state, "unused_removed": [
                "OEBPS/images/x.png", {"path": "OEBPS/style.css", "css_selector": ".viejo"}, {"path": 3}]}
        with (patch.object(sidefiles, "data_dir", return_value=TMP / "cache-lote"),
              patch.object(conversion, "_prepare", reviewed),
              patch.object(convert, "remove_unused", side_effect=lambda out, f, r: cleaned.append((f, r)) or ([], []))):
            work([str(paths[3])], args[1])
        assert cleaned == [(["OEBPS/images/x.png"], [("OEBPS/style.css", ".viejo")])], cleaned
    finally:
        root.destroy()


def test_ebook_input_batch_collisions_and_existing_epub():
    from lnc.motor import series
    from lnc.sesion.conversion import _batch_sources
    from lnc.ventana.app import files
    from lnc.ventana.app.input_formats import sources
    from tests import helpers

    # el Word exportado junto a su PDF ya revisado no lo deja fuera, con lo corregido en él
    exported = TMP / "colisiones-word"
    exported.mkdir()
    for name in ("Tomo.docx", "Tomo.pdf", "Tomo.lnepub.json"):
        (exported / name).write_bytes(b"{}")
    assert _batch_sources([exported / "Tomo.docx", exported / "Tomo.pdf"])[0] == [exported / "Tomo.pdf"]

    folder = TMP / "colisiones"
    folder.mkdir()
    mobi, fb2, pdf, epub = (folder / f"Demo{ext}" for ext in (".mobi", ".fb2", ".pdf", ".epub"))
    shutil.copyfile(DATA / "demo.mobi", mobi)
    fb2.write_text(_fb2().replace("El Archivista de Lunaria", "El libro del EPUB"), encoding="utf-8")
    pdf.write_bytes(b"PDF de prueba que debe omitirse")

    root, win = helpers.visible_window()
    try:
        with (patch.object(files.filedialog, "askdirectory", return_value=folder),
              patch.object(win, "run") as run, patch.object(win, "result_dialog"),
              patch.object(files.messagebox, "showwarning") as warning):
            win.convert_folder()
            work, args, done = run.call_args.args
            assert args[0] == [str(mobi)]
            results = work(*args)
            assert results == [(mobi.name, "", [])], results
            assert convert.analyze(epub).title == "El Archivista de Lunaria"
            done(results)
            summary = warning.call_args.args[1]
            assert "Omitidos por compartir la salida EPUB" in summary
            assert f"{fb2.name} (se eligió {mobi.name})" in summary
            assert f"{pdf.name} (se eligió {mobi.name})" in summary

            book = convert.analyze(fb2)
            convert.write_epub(book, _chapters(book), epub)
            original = epub.read_bytes()
            (folder / "Demo (LNC).pdf").write_bytes(b"Debe ganar el EPUB de entrada")
            with patch.object(files.messagebox, "askyesnocancel", return_value=False):
                win.convert_folder()
            work, args, _ = run.call_args.args
            assert args[0] == [str(epub)]
            results = work(*args)
            assert results == [(epub.name, "", [])], results
            assert epub.read_bytes() == original
            assert convert.analyze(folder / "Demo (LNC).epub").title == "El libro del EPUB"

            run.reset_mock()
            with (patch.object(files.messagebox, "askyesnocancel", return_value=False),
                  patch.object(files.messagebox, "showinfo")):
                win.convert_folder()
            run.assert_not_called()

            # el Word exportado de un EPUB no sale en su lugar: su salida era ese EPUB, el original, y lo pisaba
            own = TMP / "colisiones-epub"
            own.mkdir()
            source, word = own / "Tomo.epub", own / "Tomo.docx"
            source.write_bytes(original)
            convert.write_docx(book, _chapters(book), word)
            with (patch.object(files.filedialog, "askdirectory", return_value=own),
                  patch.object(files.messagebox, "askyesnocancel", return_value=True)):
                win.convert_folder()
            work, args, _ = run.call_args.args
            assert args[0] == [str(source)], args[0]
            assert work(*args) == [(source.name, "", [])] and source.read_bytes() == original
            series.review_path(word).write_text("{}", encoding="utf-8")  # revisado en la app: ya es un libro
            assert word in sources(own, include_outputs=True)
    finally:
        root.destroy()


def test_book_language_is_the_one_of_its_text():
    """Una traducción que conserva el «en» del original sale como española, y un PDF inglés no sale como español
    aunque el tomo de al lado, ya traducido, lo sea."""
    from lnc.sesion.conversion import _prepare, _write_options
    from lnc.sesion.review import _review_path

    folder = TMP / "idiomas"
    folder.mkdir()
    spanish = "El rey y los suyos habían salido del castillo, pero la reina no estaba con ellos por una razón. "
    english = "The king and the men that followed him were not in the castle, and it was dark for them. "

    def text(name, line):
        path = folder / f"{name}.txt"
        path.write_text("Capítulo 1\n\n" + "\n\n".join(f"{line * 3}" for _ in range(20)), encoding="utf-8")
        return path

    def language(path):
        return _write_options(_prepare(path, {"lang": "es-MX"})[3])["lang"]

    english_text = text("Serie - Volumen 02", english)
    _review_path(english_text.with_name("Serie - Volumen 01.txt")).write_text(
        json.dumps({"series": "Serie", "volume": "1", "lang": "es"}), encoding="utf-8")
    assert language(english_text) == "en"
    spanish_text = text("Otra - Volumen 01", spanish)
    assert language(spanish_text) == "es-MX"  # sin idioma propio: el de las opciones, con su región
    epub = folder / "declara-en.epub"
    book = convert.analyze(spanish_text)
    convert.write_epub(book, [(k, "Capítulo") for k in book.candidates], epub, lang="en")
    assert language(epub) == "es"
    portuguese = "Acho que era o que ela queria que eu fizesse, por isso que fui. "
    assert convert.source_language("pt-BR", [convert.Block("p", 1, portuguese)] * 30) == "pt-BR"
