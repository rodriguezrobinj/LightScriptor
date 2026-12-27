"""Comprueba el informe, la limpieza y su revisión en la ventana."""

import json
import zipfile
from unittest.mock import patch

import pymupdf

from lnc.motor import convert
from tests.helpers import editor_book, visible_window


TMP = None
BASE = "Libro/"
PNG = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 4, 4), False).tobytes("png")
STYLE = BASE + "estilos/libro.css"
ORPHAN_IMAGE = BASE + "huérfana.png"
ORPHAN_FONT = BASE + "otra.woff2"
ORPHAN_CSS = BASE + "huérfana.css"
RULE = ".huérfana, #ausente"
CSS = (b'\xef\xbb\xbf/* cabecera */\r\n@import "extra.css";\r\n'
       b'@font-face { font-family: Libro; src: url("../libro.woff2") format("woff2"); }\r\n'
       b'.usada { content: "}"; color: red; }\r\n#id { color: green; }\r\n'
       b'.ausente, p { color: red; }\r\n:not(.ausente) { color: red; }\r\n'
       b'[aria-label="#ausente"] { color: red; }\r\n'
       b'@media (min-width: 1em) { @supports (display: grid) { .ausente { color: red; } } }\r\n'
       b'/* guardar este comentario */  ' + f"{RULE} {{ color: blue; }}".encode() + b'\r\n'
       b'.solo-en-apendice { color: red; }\r\n')


def _epub(path, active=False, reference=None):
    """El OPF y los enlaces cruzan directorios para comprobar sus rutas."""
    entries = [
        ("chapter", "cap.xhtml", "application/xhtml+xml", ""),
        ("nav", "nav.xhtml", "application/xhtml+xml", ' properties="nav"'),
        ("linked", "enlazado.xhtml", "application/xhtml+xml", ""),
        ("extra", "apendice.xhtml", "application/xhtml+xml", ""),
        ("cover", "cubierta.png", "image/png", ""),
        ("cover3", "cubierta3.png", "image/png", ' properties="cover-image"'),
        ("image", "usada.png", "image/png", ""),
        ("navImage", "mapa.png", "image/png", ""),
        ("linkedImage", "imagen%20enlace.png", "image/png", ""),
        ("inlineImage", "en%20linea.png", "image/png", ""),
        ("importedImage", "importada.png", "image/png", ""),
        ("guide", "guia.png", "image/png", ""),
        ("fallback", "respaldo.png", "image/png", ""),
        ("unusedImage", "huérfana.png", "image/png", ""),
        ("font", "libro.woff2", "font/woff2", ""),
        ("unusedFont", "otra.woff2", "font/woff2", ""),
        ("style", "estilos/libro.css", "text/css", ' fallback="fallback"'),
        ("import", "estilos/extra.css", "text/css", ""),
        ("unusedCss", "huérfana.css", "text/css", ""),
    ]
    manifest = "".join(f'<item id="{key}" href="{href}" media-type="{kind}"{attrs}/>'
                       for key, href, kind, attrs in entries)
    opf = f"""<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/" version="3.0">
    <metadata><dc:title>El libro de prueba</dc:title><meta name="cover" content="cover"/>
    <meta name="nota" content="unusedImage"/></metadata>
    <!-- <item id='unusedImage' href='huérfana.png' media-type='image/png'/> -->
    <manifest>{manifest}</manifest><spine><itemref idref="chapter"/></spine>
    <guide><reference type="other" title='A > B href="huérfana.png"' href="guia.png"/></guide></package>"""
    chapter = ('<link rel="stylesheet" href="estilos/libro.css"/>'
               '<p class="usada" id="id" style="background: url(en%20linea.png)">'
               'Texto<img src="usada.png"/></p><a href="enlazado.xhtml">Ir</a>')
    if active:
        chapter += '<p class="huérfana"><img src="huérfana.png"/></p>'
    if reference == "img-srcset":
        chapter += '<img srcset="usada.png 1x, huérfana.png 2x"/>'
    elif reference == "source-srcset":
        chapter += '<picture><source srcset="huérfana.png 1x"/></picture>'
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="Libro/paquete.opf"/>'
                                            '</rootfiles></container>')
        z.writestr(BASE + "paquete.opf", opf.replace("\n", "\r\n").encode("utf-8-sig"))
        for file, content in (
            ("cap.xhtml", chapter),
            ("nav.xhtml", '<nav><a href="cap.xhtml">Inicio</a></nav><img src="mapa.png"/>'),
            ("enlazado.xhtml", '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
                               '<image xlink:href="imagen%20enlace.png"/></svg>'),
            ("apendice.xhtml", '<p class="solo-en-apendice">Apéndice</p>'),
        ):
            z.writestr(BASE + file, f'<html xmlns="http://www.w3.org/1999/xhtml" lang="es">{content}</html>')
        for file in ("cubierta.png", "cubierta3.png", "usada.png", "mapa.png", "imagen enlace.png",
                     "en linea.png", "importada.png", "guia.png", "respaldo.png", "huérfana.png"):
            z.writestr(BASE + file, PNG)
        z.writestr(BASE + "libro.woff2", b"fuente")
        z.writestr(ORPHAN_FONT, b"otra fuente")
        css = CSS
        if reference in ("image-set", "-webkit-image-set"):
            css += f'body {{ background-image: {reference}("../usada.png" 1x, "../huérfana.png" 2x); }}'.encode()
        z.writestr(STYLE, css)
        z.writestr(BASE + "estilos/extra.css", 'body { background: url(../impor\\74 ada.png); }')
        z.writestr(ORPHAN_CSS, 'body { background: url(huérfana.png); }')


def test_epub_unused_report_and_cleanup():
    path = TMP / "informe.epub"
    _epub(path)
    report = convert.unused_files(path)
    assert report == {"images": [ORPHAN_IMAGE], "fonts": [ORPHAN_FONT], "styles": [ORPHAN_CSS],
                      "rules": [(STYLE, RULE)]}
    with zipfile.ZipFile(path) as z:
        before = {name: z.read(name) for name in z.namelist()}
    removed = convert.remove_unused(
        path, [ORPHAN_IMAGE, ORPHAN_FONT, ORPHAN_CSS, BASE + "cubierta.png", BASE + "nav.xhtml"],
        [(STYLE, RULE), (STYLE, ".usada"), (STYLE, "#id")],
    )
    files, rules = removed
    assert set(files) == {ORPHAN_IMAGE, ORPHAN_FONT, ORPHAN_CSS}
    assert rules == [(STYLE, RULE)]
    assert not convert.check_epub(path)
    assert not any(convert.unused_files(path).values())
    with zipfile.ZipFile(path) as z:
        assert z.namelist()[0] == "mimetype"
        assert z.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
        assert not (set(files) & set(z.namelist()))
        assert z.read(STYLE) == CSS.replace(f"{RULE} {{ color: blue; }}".encode(), b"")
        opf = z.read(BASE + "paquete.opf")
        assert b"<dc:title" in opf and b"ns0:" not in opf
        assert b'name="cover" content="cover"' in opf
        expected = before[BASE + "paquete.opf"]
        for entry in ('<item id="unusedImage" href="huérfana.png" media-type="image/png"/>',
                      '<item id="unusedFont" href="otra.woff2" media-type="font/woff2"/>',
                      '<item id="unusedCss" href="huérfana.css" media-type="text/css"/>'):
            expected = expected.replace(entry.encode(), b"")
        assert opf == expected
        for name in set(before) - set(files) - {STYLE, BASE + "paquete.opf"}:
            assert z.read(name) == before[name]


def test_epub_unused_removes_items_with_closing_tag():
    """Un <item …></item> con cierre explícito (Sigil, a mano) se quita entero; el resto del OPF, igual."""
    path = TMP / "cierre.epub"
    _epub(path)
    with zipfile.ZipFile(path) as z:
        files = {name: z.read(name) for name in z.namelist()}
    entry = '<item id="unusedImage" href="huérfana.png" media-type="image/png"/>'.encode()
    closed = '<item id="unusedImage" href="huérfana.png" media-type="image/png">\r\n</item>'.encode()
    files[BASE + "paquete.opf"] = files[BASE + "paquete.opf"].replace(entry, closed)
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data, compress_type=zipfile.ZIP_STORED if name == "mimetype" else zipfile.ZIP_DEFLATED)
    assert convert.remove_unused(path, [ORPHAN_IMAGE]) == ([ORPHAN_IMAGE], [])
    with zipfile.ZipFile(path) as z:
        assert z.read(BASE + "paquete.opf") == files[BASE + "paquete.opf"].replace(closed, b"")
    assert ORPHAN_IMAGE not in convert.unused_files(path)["images"]


def test_epub_unused_keeps_images_referenced_by_candidates():
    for reference in ("img-srcset", "source-srcset", "image-set", "-webkit-image-set"):
        path = TMP / f"referencia-{reference}.epub"
        _epub(path, reference=reference)
        assert ORPHAN_IMAGE not in convert.unused_files(path)["images"]
        removed, _ = convert.remove_unused(path, [ORPHAN_IMAGE])
        assert ORPHAN_IMAGE not in removed
        with zipfile.ZipFile(path) as z:
            assert ORPHAN_IMAGE in z.namelist()


def test_epub_unused_revalidates_and_keeps_original_if_replace_fails():
    path = TMP / "revalidar.epub"
    _epub(path, active=True)
    before = path.read_bytes()
    assert convert.remove_unused(path, [ORPHAN_IMAGE], [(STYLE, RULE)]) == ([], [])
    assert path.read_bytes() == before
    with patch("lnc.motor.convert.epub_checks.os.replace", side_effect=OSError("Sin permiso")):
        try:
            convert.remove_unused(path, [ORPHAN_FONT])
        except OSError:
            pass
        else:
            assert False, "El reemplazo fallido debe informarse"
    assert path.read_bytes() == before
    assert not list(path.parent.glob(".lnc-unused-*.tmp"))


def test_epub_unused_window_remembers_selection():
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel, QPushButton, QTreeWidget
    from lnc.sesion import conversion
    from lnc.ventana.app import _review_path

    root, window = visible_window()
    try:
        editor_book(window, chapters=1)

        def generate(path, active=False):
            def run(work, args, done, **_):
                with patch.object(convert, "write_epub", side_effect=lambda *_, **__: _epub(path, active)):
                    result = work(*args)
                with patch.object(convert, "unused_files", side_effect=AssertionError("Informe en la ventana")):
                    done(result)
                return True

            with patch("lnc.ventana.app.files.filedialog.asksaveasfilename", return_value=str(path)), \
                    patch.object(window, "run", side_effect=run):
                window.generate()

        action = next(a for a in window.tools_btn.menu().actions() if a.text() == "Archivos sin uso…")
        with patch("lnc.ventana.unused.messagebox.showinfo") as notice:
            action.trigger()
            assert "Primero genera el EPUB" in notice.call_args.args[1]
        path = TMP / "salida personalizada.epub"
        generate(path)
        # de un PDF, las reglas son las de la app y no cuentan; las que escribió el usuario, sí
        assert any("3 archivos o reglas sin uso" in label.text()
                   for label in window.result_window.findChildren(QLabel))
        window.book.css_overrides = {"OEBPS/style.css": convert.unused_files(path)["rules"][0][1] + " { color: red }"}
        generate(path)
        assert any("4 archivos o reglas sin uso" in label.text()
                   for label in window.result_window.findChildren(QLabel))
        # con una regla de la app cambiada se guarda la hoja entera: las demás siguen siendo de la app
        rule = convert.unused_files(path)["rules"][0][1]
        window.book.css_overrides = {"OEBPS/style.css": f"{convert.FULL_CSS}{rule} {{ color: red }}"}
        generate(path)
        assert any("3 archivos o reglas sin uso" in label.text()
                   for label in window.result_window.findChildren(QLabel))
        works = []

        def sync(work, args, done, **_):  # el proceso de trabajo, aquí mismo: la ventana no lee el EPUB
            works.append(work)
            done(work(*args))
            return True

        window.run = sync
        next(b for b in window.result_window.findChildren(QPushButton) if b.text() == "Ver archivos").click()
        opened = window.unused_window
        assert opened.isVisible() and works, works
        opened.close()
        window.result_window.close()
        works.clear()
        action.trigger()
        dialog = window.unused_window
        listing = dialog.findChild(QTreeWidget)
        groups = {listing.topLevelItem(i).text(0): listing.topLevelItem(i)
                  for i in range(listing.topLevelItemCount())}
        assert set(groups) == {"Imágenes", "Fuentes", "Hojas de estilo", "Reglas CSS"}
        assert all(group.child(0).checkState(0) == Qt.CheckState.Checked and group.child(0).text(1)
                   for group in groups.values())
        groups["Fuentes"].child(0).setCheckState(0, Qt.CheckState.Unchecked)
        next(b for b in dialog.findChildren(QPushButton) if b.text() == "Quitar seleccionados").click()
        assert works == [conversion._unused_listing] * 2
        assert listing.isEnabled() and [listing.topLevelItem(i).text(0)
                                        for i in range(listing.topLevelItemCount())] == ["Fuentes"]
        assert convert.unused_files(path)["fonts"] == [ORPHAN_FONT]
        assert not convert.unused_files(path)["rules"]
        state = json.loads(_review_path(window.pdf).read_text(encoding="utf-8"))
        assert state["unused_removed"] == [ORPHAN_CSS, ORPHAN_IMAGE, {"path": STYLE, "css_selector": RULE}]
        dialog.close()
        del window.run
        window.unused_removed = []
        assert window.load_review()
        rewritten = TMP / "otra salida.epub"
        generate(rewritten, active=True)
        assert convert.unused_files(rewritten) == {"images": [], "fonts": [ORPHAN_FONT], "styles": [], "rules": []}
        with zipfile.ZipFile(rewritten) as z:
            assert ORPHAN_IMAGE in z.namelist()
            assert RULE.encode() in z.read(STYLE)
        generate(rewritten)
        assert convert.unused_files(rewritten) == {"images": [], "fonts": [ORPHAN_FONT], "styles": [], "rules": []}
        with zipfile.ZipFile(rewritten) as z:
            assert ORPHAN_IMAGE not in z.namelist()
            assert RULE.encode() not in z.read(STYLE)
    finally:
        root.destroy()


def test_epub_unused_output_follows_a_copied_book_folder():
    """La revisión guarda el EPUB de salida relativo a la carpeta del libro: en una copia de la carpeta,
    «Archivos sin uso» abre el EPUB de la copia, no el de la carpeta vieja. Fuera de la carpeta, la ruta entera."""
    import shutil
    from pathlib import Path
    from lnc.ventana.app import _review_path

    root, window = visible_window()
    try:
        editor_book(window, chapters=1)
        old = Path(window.pdf)
        out = old.parent / "salida copiada.epub"
        _epub(out)
        window.epub_output = str(out.resolve())
        assert window.save_review()
        assert json.loads(_review_path(old).read_text(encoding="utf-8"))["epub_output"] == out.name
        copy = TMP / "copia de la carpeta"
        copy.mkdir()
        for path in (old, _review_path(old), out):
            shutil.copy2(path, copy / path.name)
        window.pdf = copy / old.name
        window.epub_output = ""
        window.load_review()
        assert window.epub_output == str((copy / out.name).resolve()), window.epub_output

        outside = TMP.parent / f"fuera-{TMP.name}.epub"
        window.epub_output = str(outside)
        assert window.save_review()
        assert json.loads(_review_path(window.pdf).read_text(encoding="utf-8"))["epub_output"] == str(outside)
    finally:
        root.destroy()
