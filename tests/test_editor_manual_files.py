"""Pruebas de archivos añadidos manualmente desde el explorador «Archivos» del editor."""

import io
import json
import zipfile

from PIL import Image

from lnc.motor import convert, faithful
from lnc.util import sidefiles
from lnc.ventana.rows import plan as _plan
from tests.helpers import jpeg, make_novel, sigil_epub, visible_window

TMP = None


def _png(width=40, height=30, color=(20, 120, 210, 200)):
    buf = io.BytesIO()
    Image.new("RGBA", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


def _spine_paths(epub_path):
    with zipfile.ZipFile(epub_path) as z:
        _, _, items, order, _ = faithful.package(z)
        return [items[i][0] for i in order]


def _manifest_map(epub_path):
    with zipfile.ZipFile(epub_path) as z:
        _, _, items, _, _ = faithful.package(z)
        return {path: kind for path, kind, _ in items.values()}


def _tree_groups(tree):
    out = {}
    for g in range(tree.topLevelItemCount()):
        group = tree.topLevelItem(g)
        out[group.text(0)] = [group.child(c).text(0) for c in range(group.childCount())]
    return out


def test_manual_files_export_and_spine_placement_pdf():
    """Los archivos manuales (XHTML en cualquier posición del spine o fuera de él, CSS enlazado o manual, PNG/JPG
    sin recomprimir, fuentes y miscelánea) salen en un EPUB válido con su manifiesto y orden exacto."""
    B = convert.Block
    book = convert.Book(
        "Libro Manual", "Autor", jpeg(120, 180),
        [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."),
         B("heading", 2, "Capítulo 2"), B("p", 2, "Dos.")],
        [0, 2],
    )
    png_bytes = _png()
    jpg_bytes = jpeg(80, 60)
    stored_png = sidefiles.store_extra(png_bytes, ".png")
    stored_jpg = sidefiles.store_extra(jpg_bytes, ".jpg")
    book.extra_files = {
        "OEBPS/intro.xhtml": {
            "text": convert.default_extra_content("OEBPS/intro.xhtml", css_paths=["OEBPS/style.css"]),
            "spine": "start",
        },
        "OEBPS/interludio.xhtml": {
            "text": convert.default_extra_content("OEBPS/interludio.xhtml", css_paths=["OEBPS/style.css"]),
            "spine": "after:OEBPS/sec001.xhtml",
        },
        "OEBPS/epilogo_extra.xhtml": {
            "text": convert.default_extra_content("OEBPS/epilogo_extra.xhtml", css_paths=["OEBPS/style.css"]),
            "spine": "end",
        },
        "OEBPS/oculta.xhtml": {
            "text": convert.default_extra_content("OEBPS/oculta.xhtml", css_paths=["OEBPS/style.css"]),
            "spine": "none",
        },
        "OEBPS/Styles/enlazado.css": {"text": "p.especial { color: #336699; }\n", "link": True},
        "OEBPS/Styles/suelto.css": {"text": "p.suelto { letter-spacing: 0.1em; }\n", "link": False},
        "OEBPS/img/sello.png": {"file": stored_png},
        "OEBPS/img/banner.jpg": {"file": stored_jpg},
        "OEBPS/misc/datos.json": {"text": '{"nota": true}\n'},
    }
    out = TMP / "manual-pdf.epub"
    convert.write_epub(book, [(0, "Capítulo 1"), (2, "Capítulo 2")], out, contents=False, gray=True, shrink=True)
    assert convert.check_epub(out) == []

    spine = _spine_paths(out)
    assert spine == [
        "OEBPS/intro.xhtml",
        "OEBPS/cover.xhtml",
        "OEBPS/sec001.xhtml",
        "OEBPS/interludio.xhtml",
        "OEBPS/sec002.xhtml",
        "OEBPS/epilogo_extra.xhtml",
    ], spine
    manifest = _manifest_map(out)
    assert manifest["OEBPS/oculta.xhtml"] == "application/xhtml+xml"
    assert manifest["OEBPS/Styles/enlazado.css"] == "text/css"
    assert manifest["OEBPS/Styles/suelto.css"] == "text/css"
    assert manifest["OEBPS/img/sello.png"] == "image/png"
    assert manifest["OEBPS/img/banner.jpg"] == "image/jpeg"
    assert manifest["OEBPS/misc/datos.json"] == "application/json"

    with zipfile.ZipFile(out) as z:
        sec1 = z.read("OEBPS/sec001.xhtml").decode("utf-8")
        assert 'href="Styles/enlazado.css"' in sec1
        assert "suelto.css" not in sec1
        assert z.read("OEBPS/img/sello.png") == png_bytes  # intacto pese a gray=True y shrink=True
        assert z.read("OEBPS/img/banner.jpg") == jpg_bytes
        assert z.read("OEBPS/misc/datos.json") == b'{"nota": true}\n'


def test_manual_files_export_and_spine_placement_faithful_epub():
    """En un EPUB importado en modo fiel, los archivos manuales entran en el manifiesto, el spine en el sitio
    elegido y las hojas CSS enlazadas se añaden a los capítulos sin romper los archivos originales."""
    src = sigil_epub(TMP / "Sigil manual fiel.epub")
    book = convert.analyze(src)
    png_bytes = _png(24, 24)
    cap1 = next(b.src[0] for b in book.blocks if b.src and b.src[0].endswith("capitulo01.xhtml"))
    book.extra_files = {
        "OEBPS/Text/extra.xhtml": {
            "text": convert.default_extra_content("OEBPS/Text/extra.xhtml", css_paths=["OEBPS/Styles/style.css"]),
            "spine": f"after:{cap1}",
        },
        "OEBPS/Text/auxiliar.xhtml": {
            "text": convert.default_extra_content("OEBPS/Text/auxiliar.xhtml"),
            "spine": "none",
        },
        "OEBPS/Styles/extra.css": {"text": "p.manual { font-weight: bold; }\n", "link": True},
        "OEBPS/Styles/manual_solo.css": {"text": "body { margin: 0; }\n", "link": False},
        "OEBPS/Images/marca.png": {"file": sidefiles.store_extra(png_bytes, ".png")},
        "OEBPS/Misc/meta.json": {"text": '{"ok": 1}\n'},
    }
    chapters = [(k, convert._plain(book.blocks[k])) for k in book.candidates]
    out = TMP / "Sigil manual fiel salida.epub"
    convert.write_epub(book, chapters, out, style=convert.ORIGINAL)
    assert convert.check_epub(out) == []

    spine = _spine_paths(out)
    assert spine.index("OEBPS/Text/extra.xhtml") == spine.index(cap1) + 1, spine
    assert "OEBPS/Text/auxiliar.xhtml" not in spine
    manifest = _manifest_map(out)
    assert manifest["OEBPS/Text/auxiliar.xhtml"] == "application/xhtml+xml"
    assert manifest["OEBPS/Images/marca.png"] == "image/png"
    assert manifest["OEBPS/Misc/meta.json"] == "application/json"

    with zipfile.ZipFile(out) as z:
        cap_html = z.read(cap1).decode("utf-8")
        assert "../Styles/extra.css" in cap_html
        assert "manual_solo.css" not in cap_html
        assert z.read("OEBPS/Images/marca.png") == png_bytes


def test_editor_add_edit_rename_move_delete_manual_files_pdf():
    """Flujo completo en el editor (libro PDF): añadir XHTML, CSS (eligiendo enlace), PNG y miscelánea; editar
    código y CSS; renombrar todos los archivos creados (incluso cambiando carpeta y conservando anclas); mover
    XHTML en el spine; guardar y recargar revisión (rechazando rutas inseguras); y eliminar."""
    from PySide6.QtCore import Qt

    pdf = make_novel()
    root, window = visible_window()
    window.pdf = pdf
    window.show_book(convert.analyze(pdf))
    k = window.book.candidates[0]
    window.tree.selection_set(str(k))
    ed = window.edit_text()
    try:
        ed.toggle_files()
        root.update()
        assert ed.files_add_btn.isVisible() and ed.files_add_btn.text() == "Añadir archivo"

        # 1. Crear XHTML después de sec001.xhtml y editarlo en la ventana que se abre sola
        dlg = ed.open_add_file_dialog("Texto", default_spine="after:OEBPS/sec001.xhtml")
        dlg.parts["path"].setText("intermedio.xhtml")
        assert dlg.parts["accept"]()
        root.update()
        assert "OEBPS/intermedio.xhtml" in window.book.extra_files
        assert ed.file_view is not None and ed.file_view.property("path") == "OEBPS/intermedio.xhtml"
        code = ed.file_view.parts["code"]
        code.setPlainText(code.code().replace("<p></p>", "<p>Texto manual del lector.</p>"))
        assert ed.file_view.parts["save"]()
        ed.file_view.close()

        # Segundo XHTML anclado después del primero: al renombrar el primero debe actualizar su ancla
        dlg2 = ed.open_add_file_dialog("Texto", default_spine="after:OEBPS/intermedio.xhtml")
        dlg2.parts["path"].setText("segundo.xhtml")
        assert dlg2.parts["accept"]()
        ed.file_view.close()

        # 2. Crear CSS sin enlazar por defecto, probar vista previa/cancelación y luego activar enlace y guardar
        css_dlg = ed.open_add_file_dialog("Estilos")
        assert not css_dlg.parts["link"].isChecked()
        css_dlg.parts["path"].setText("propio.css")
        assert css_dlg.parts["accept"]()
        root.update()
        assert window.book.extra_files["OEBPS/propio.css"]["link"] is False
        assert ed.css_panel.isVisible() and ed._css_path == "OEBPS/propio.css"
        ed.css_panel.parts["code"].setPlainText("p.nota-propia { color: #123456; }\n")
        ed.css_panel.parts["link"].setChecked(True)
        ed.apply_css_preview()
        assert window.book.extra_files["OEBPS/propio.css"]["link"] is True
        # La revisión guardada a medias no persiste la vista previa provisional
        assert window.review_state()["extra_files"]["OEBPS/propio.css"]["link"] is False
        assert ed.save_css_panel()
        assert window.book.extra_files["OEBPS/propio.css"]["link"] is True

        # 3. Importar PNG y crear archivo de Miscelánea
        png_data = _png(32, 32)
        img_dlg = ed.open_add_file_dialog("Imágenes", source_name="sello.png", source_data=png_data)
        assert img_dlg.parts["accept"]()
        misc_dlg = ed.open_add_file_dialog("Miscelánea")
        misc_dlg.parts["path"].setText("notas.json")
        assert misc_dlg.parts["accept"]()
        ed.file_view.close()

        groups = _tree_groups(ed.files)
        assert "intermedio.xhtml" in groups["Texto"]
        assert "propio.css" in groups["Estilos"]
        assert "sello.png" in groups["Imágenes"]
        assert "notas.json" in groups["Miscelánea"]

        # 4. Renombrar TODOS los archivos creados (validación + cambio de carpeta + actualización de ancla)
        ren = ed.rename_extra_file_dialog("OEBPS/intermedio.xhtml")
        ren.parts["path"].setText("../escape.xhtml")
        assert not ren.parts["ok"].isEnabled()
        ren.parts["path"].setText("sec001.xhtml")
        assert not ren.parts["ok"].isEnabled()
        ren.parts["path"].setText("extras/colofon.xhtml")
        assert ren.parts["ok"].isEnabled()
        assert ren.parts["accept"]()
        assert "OEBPS/extras/colofon.xhtml" in window.book.extra_files
        assert "OEBPS/intermedio.xhtml" not in window.book.extra_files
        assert window.book.extra_files["OEBPS/segundo.xhtml"]["spine"] == "after:OEBPS/extras/colofon.xhtml"

        assert ed.rename_extra_file("OEBPS/propio.css", "OEBPS/Styles/tema_manual.css")
        assert ed.rename_extra_file("OEBPS/img/sello.png", "OEBPS/img/insignia.png")
        assert ed.rename_extra_file("OEBPS/notas.json", "OEBPS/misc/config.json")

        # 5. Reubicar XHTML al principio del libro y verificar menú contextual en el árbol
        move = ed.move_extra_xhtml_dialog("OEBPS/extras/colofon.xhtml")
        move.parts["spine"].setCurrentIndex(move.parts["spine"].findData("start"))
        assert move.parts["accept"]()
        assert window.book.extra_files["OEBPS/extras/colofon.xhtml"]["spine"] == "start"
        colofon_item = ed._select_file_item("OEBPS/extras/colofon.xhtml")
        assert colofon_item is not None and colofon_item.data(0, Qt.ItemDataRole.UserRole) == "OEBPS/extras/colofon.xhtml"
        menu_texts = [a.text() for a in ed.build_files_menu(colofon_item).actions() if a.text()]
        assert {"Renombrar…", "Cambiar ubicación en el libro…", "Eliminar"} <= set(menu_texts), menu_texts

        # 6. Eliminar un archivo manual y comprobar que limpia referencias
        assert ed.delete_extra_file("OEBPS/segundo.xhtml", confirm=False)
        assert "OEBPS/segundo.xhtml" not in window.book.extra_files

        # 7. Persistencia en la revisión y rechazo de rutas binarias ajenas a sidefiles.extra_files()
        assert window.save_review()
        ed.win.done(0)
        window.close()

        review_file = sidefiles.path(pdf, ".lnepub.json")
        saved = json.loads(review_file.read_text(encoding="utf-8"))
        saved["extra_files"]["OEBPS/img/hostil.png"] = {"file": str(pdf)}  # fuera de extra_files(): se descarta
        review_file.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")

        _, window2 = visible_window()
        try:
            window2.pdf = pdf
            window2.show_book(convert.analyze(pdf))
            assert window2.load_review()
            restored = window2.book.extra_files
            assert "OEBPS/extras/colofon.xhtml" in restored
            assert "Texto manual del lector." in restored["OEBPS/extras/colofon.xhtml"]["text"]
            assert restored["OEBPS/extras/colofon.xhtml"]["spine"] == "start"
            assert restored["OEBPS/Styles/tema_manual.css"]["link"] is True
            assert convert.extra_file_bytes(restored["OEBPS/img/insignia.png"]) == png_data
            assert "OEBPS/misc/config.json" in restored
            assert "OEBPS/img/hostil.png" not in restored

            out = TMP / "novela-manual-salida.epub"
            chapters, removed, breaks = _plan(window2.book, window2.rows())
            convert.write_epub(window2.book, chapters, out, removed=removed, **window2.write_options(breaks))
            assert convert.check_epub(out) == []
            assert _spine_paths(out)[0] == "OEBPS/extras/colofon.xhtml"
        finally:
            window2.close()
    finally:
        if not ed.closed:
            ed.win.done(0)
        if not window.closed:
            window.close()


def test_editor_manual_files_on_faithful_epub():
    """En un EPUB fiel el explorador lee el ZIP original del disco y muestra al momento los archivos añadidos
    manualmente (XHTML, CSS, imagen y miscelánea), permite abrirlos y renombrarlos sin tocar el EPUB original."""
    from lnc.ventana import app

    src = sigil_epub(TMP / "Sigil explorador manual.epub")
    original_bytes = src.read_bytes()
    root, window = visible_window()
    window.pdf = src
    window.show_book(convert.analyze(src))
    k = window.book.candidates[2]
    window.tree.selection_set(str(k))
    ed = app.TextEditor(window, str(k), *window.section_bounds(k))
    try:
        ed.toggle_files()
        root.update()
        cap1 = next(p for p in ed.file_sections if p.endswith("capitulo01.xhtml"))

        # Añadir XHTML después de capitulo01.xhtml, CSS manual, PNG y miscelánea
        dlg = ed.open_add_file_dialog("Texto", default_spine=f"after:{cap1}")
        dlg.parts["path"].setText("Text/anexo.xhtml")
        assert dlg.parts["accept"]()
        ed.file_view.close()

        css_dlg = ed.open_add_file_dialog("Estilos")
        css_dlg.parts["path"].setText("Styles/extra_fiel.css")
        css_dlg.parts["link"].setChecked(False)
        assert css_dlg.parts["accept"]()
        ed.cancel_css_panel()

        png_data = _png(16, 16)
        img_dlg = ed.open_add_file_dialog("Imágenes", source_name="emblema.png", source_data=png_data)
        assert img_dlg.parts["accept"]()

        misc_dlg = ed.open_add_file_dialog("Miscelánea")
        misc_dlg.parts["path"].setText("extra.txt")
        assert misc_dlg.parts["accept"]()
        ed.file_view.close()

        groups = _tree_groups(ed.files)
        assert groups["Texto"].index("anexo.xhtml") == groups["Texto"].index("capitulo01.xhtml") + 1, groups["Texto"]
        assert "extra_fiel.css" in groups["Estilos"]
        assert "emblema.png" in groups["Imágenes"]
        assert "extra.txt" in groups["Miscelánea"]

        # Abrir la imagen añadida y renombrarla a otro nombre
        ed.show_file("OEBPS/Images/emblema.png")
        assert ed.file_view is not None and ed.file_view.isVisible()
        assert ed.rename_extra_file("OEBPS/Images/emblema.png", "OEBPS/Images/escudo.png")
        assert ed.file_view is not None and ed.file_view.property("path") == "OEBPS/Images/escudo.png"
        ed.file_view.close()

        # El EPUB de entrada nunca se modifica y el exportado incluye todo y pasa check_epub
        assert src.read_bytes() == original_bytes
        out = TMP / "Sigil explorador manual salida.epub"
        chapters, removed, breaks = _plan(window.book, window.rows())
        convert.write_epub(window.book, chapters, out, removed=removed, **window.write_options(breaks))
        assert convert.check_epub(out) == []
        with zipfile.ZipFile(out) as z:
            assert z.read("OEBPS/Images/escudo.png") == png_data
            assert "OEBPS/Text/anexo.xhtml" in z.namelist()
            assert "OEBPS/Styles/extra_fiel.css" in z.namelist()
            assert "OEBPS/extra.txt" in z.namelist()
            # El CSS se dejó sin enlazar: el usuario decidió no enlazarlo automáticamente
            assert "extra_fiel.css" not in z.read(cap1).decode("utf-8")
    finally:
        ed.win.done(0)
        window.close()
