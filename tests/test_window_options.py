import json
from pathlib import Path
import pymupdf
from lnc.motor import convert

from tests.helpers import JPEG, add_page, editor_book, jpeg, make_novel, sigil_epub, time_ns, versioned_window, visible_window

TMP = None


def test_options_editor_page_shapes_the_editor():
    """Opciones → La aplicación → «Editor»: lo elegido se guarda en los ajustes al aceptar y el editor lo usa al
    abrir: tamaño de la hoja, Mostrar cambios, sin «Lo dejaste en…», sin corrector y la pestaña EPUB del panel."""
    from lnc.ventana import app
    from lnc.editor import editor
    root, window = visible_window()
    editor_book(window)
    window.open_options("Editor")
    root.update()
    dialog = window.options_window
    widgets = dialog.parts["widgets"]
    shown = sorted(widgets)
    widgets["editor_zoom"].setValue(140)
    widgets["editor_changes"].setChecked(True)
    widgets["editor_resume"].setChecked(False)
    widgets["editor_spell"].setChecked(False)
    dialog.put("editor_side", "Original")
    dialog.put("editor_undo", "Todo el libro")
    dialog.parts["accept"]()
    root.update()
    saved = {k: window.settings.get(k) for k in ("editor_zoom", "editor_changes", "editor_resume", "editor_spell",
                                                 "editor_side", "editor_undo")}
    window.editor_at = 6  # «Lo dejaste en…» saldría
    started = []
    real, editor.start_spell_process = editor.start_spell_process, lambda: started.append(1)
    try:
        ed = app.TextEditor(window, "0", *window.section_bounds(0))
        root.update()
        used = (ed.text_zoom.value(), ed.show_changes_action.isChecked(), ed.resume_frame.isHidden(), started,
                ed.side_tabs.currentIndex(), ed.book_wide())
        ed.win.done(0)
    finally:
        editor.start_spell_process = real
        window.close()
    assert {"editor_undo", "editor_side", "editor_zoom", "editor_changes", "editor_nav", "editor_dark",
            "editor_spell", "editor_resume"} <= set(shown), shown
    assert saved == {"editor_zoom": 140, "editor_changes": True, "editor_resume": False, "editor_spell": False,
                     "editor_side": "Original", "editor_undo": "Todo el libro"}, saved
    assert used == (140, True, True, [], 0, True), used


def test_options_table_and_search():
    """Cada opción está una vez, en una categoría que existe; buscar «guion» lleva a Texto y a PDF, sin tildes ni
    mayúsculas; y las claves de libro son las que se guardan por libro."""
    from lnc.ventana import options
    keys = [o.key for o in options.OPTIONS if o.kind != options.SECTION]  # los títulos de sección no son opciones
    categories = {c for group in options.CATEGORIES.values() for c in group}
    found = sorted({o.category for o in options.find("GUIÓN")})
    assert len(keys) == len(set(keys)), keys
    assert all(o.category in categories for o in options.OPTIONS)
    assert found == ["PDF", "Texto"], found
    assert options.find("zzz") == []
    assert "font_file" in options.BOOK_KEYS and "theme" not in options.BOOK_KEYS
    assert options.fold("Tipografía ÚNICA") == "tipografia unica"


def test_window_new_books_use_saved_defaults():
    """Libros nuevos: un ajustes.json antiguo (opciones en la raíz, sin «defaults») pasa a «Libros nuevos» sin cambiar
    nada. Un libro sin revisión ni serie abre con esos valores, no con los del libro anterior; uno con revisión, con
    la suya. Un valor mal escrito a mano se ignora."""
    import json
    from lnc.ventana import options
    settings = TMP / f"ajustes-viejos-{time_ns()}.json"
    settings.write_text(json.dumps({"gray": True, "style": "Novela ligera", "credits": "sí", "translate": [],
                                    "options_page": ["mal"]}), encoding="utf-8")
    root, window = visible_window(settings)
    migrated = dict(window.settings["defaults"])
    folder = TMP / f"libros-{time_ns()}"
    folder.mkdir()
    books = {}
    for name in ("con-revision", "nuevo"):
        doc = pymupdf.open()
        add_page(doc, 1, [(72, 100, "Capitulo 1: Uno", 20, "helv"), (72, 150, "Texto.", 11, "cour")])
        doc.save(folder / f"{name}.pdf")
        books[name] = folder / f"{name}.pdf"
    book = lambda: convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1: Uno"),
                                                  convert.Block("p", 1, "Texto.")], [0])
    window.pdf = books["con-revision"]
    window.show_book(book())
    page = window.open_options().category  # última página mal escrita a mano: abre en la primera
    window.options_window.parts["cancel"]()
    window.gray_var.set(False)  # este libro, sin gris
    window.save_review()
    window.pdf = books["nuevo"]
    window.show_book(book())  # sin revisión ni serie: «Libros nuevos», no lo del libro anterior
    fresh = (window.gray_var.get(), window.style_var.get(), window.credits_var.get())
    window.pdf = books["con-revision"]
    window.show_book(book())
    reviewed = window.gray_var.get()
    defaults = window.new_book_options()
    translation = window.settings["translate"]
    window.close()
    assert migrated["gray"] is True and migrated["style"] == "Novela ligera" and "credits" not in migrated, migrated
    assert fresh == (True, "Novela ligera", False), fresh
    assert reviewed is False
    assert defaults["gray"] is True and set(defaults) == set(options.BOOK_KEYS), defaults
    assert translation == {} and page == "Perfil y formato", (translation, page)


def test_window_options_this_book_live_and_cancel():
    """Opciones en «Este libro»: la limpieza tipográfica cambia el libro y la vista previa al momento; Cancelar lo
    deja todo como estaba. Aceptar lo guarda en la revisión."""
    import json
    from lnc.ventana import app
    root, window = visible_window()
    window.pdf = TMP / f"opciones-{time_ns()}.pdf"
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo 1: Uno", 20, "helv")])
    doc.save(window.pdf)
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1: Uno"),
                                                    convert.Block("p", 1, "Texto.")], [0]))
    redrawn = []
    window.update_preview = lambda _=None: redrawn.append(window.typography_var.get())
    before = window.typography_var.get()
    dialog = window.open_options()
    first = dialog.scope
    dialog.parts["show"]("Texto")
    dialog.parts["put"]("typography", not before)
    live = window.typography_var.get()
    dialog.parts["cancel"]()
    cancelled, redrawn_after_cancel = window.typography_var.get(), redrawn[-1]
    dialog = window.open_options()
    dialog.parts["show"]("Texto")
    dialog.parts["put"]("typography", not before)
    dialog.parts["accept"]()
    saved = json.loads(app._review_path(window.pdf).read_text(encoding="utf-8"))["typography"]
    window.close()
    assert first == "book" and live is not before and redrawn_after_cancel == before, (first, live, redrawn)
    assert cancelled == before and saved is not before, (cancelled, saved)


def test_window_options_list_that_redraws_its_page_survives_its_own_click():
    """Elegir «Diseño de EPUB importados» en Opciones rehace la página: la lista pulsada se borraba con su clic a
    medias y la aplicación se cerraba sin aviso."""
    import shiboken6
    src = sigil_epub(TMP / f"diseño-{time_ns()}.epub")
    root, window = visible_window()
    try:
        window.pdf = src
        window.show_book(convert.analyze(src))
        dialog = window.open_options()
        dialog.parts["show"]("Aspecto")
        box = dialog.parts["widgets"]["epub_style"]
        chosen = next(n for n in range(box.count()) if n != box.currentIndex())
        box.setCurrentIndex(chosen)
        box.activated.emit(chosen)
        alive, redrawn = shiboken6.isValid(box), dialog.parts["widgets"]["epub_style"] is not box
        root.update()
        value = window.epub_style_var.get()
        dialog.parts["cancel"]()
    finally:
        window.close()
    assert redrawn and value, (redrawn, value)
    assert alive, "la lista se borró dentro de su propia señal"


def test_window_options_new_books_without_book():
    """Sin libro abierto, Opciones sigue visible y accesible en Herramientas (en «Libros nuevos» y «La aplicación»);
    «Vigilar una carpeta…» elige la carpeta directamente. Con libro abierto, «Libros nuevos» guarda en defaults
    solo al Aceptar."""
    import json
    from lnc.ventana import app
    from lnc.util import sidefiles
    root, window = visible_window()
    visible_before = window.options_action.isVisible()
    no_book_dialog = window.open_options()
    no_book_state = (no_book_dialog.scope, no_book_dialog.category, no_book_dialog.parts["this_book"].isEnabled())
    no_book_dialog.parts["cancel"]()
    folder = TMP / f"vigilar-inicio-{time_ns()}"
    folder.mkdir()
    window.ask_folder = lambda: str(folder)
    shown_info, orig_info, orig_yesno = [], app.messagebox.showinfo, app.messagebox.askyesno
    app.messagebox.showinfo = lambda *a, **kw: shown_info.append(a)
    app.messagebox.askyesno = lambda *a, **kw: True
    try:
        window.watch_folder()
        watching_after = window.watch
        saved_watch = json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8")).get("watch")
        window.watch_folder()
        stopped_watch = window.watch
    finally:
        app.messagebox.showinfo, app.messagebox.askyesno = orig_info, orig_yesno
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("p", 1, "Texto.")], []))
    visible_after = window.options_action.isVisible()
    dialog = window.open_options("Ilustraciones", "new")
    scope = dialog.scope
    dialog.parts["put"]("gray", True)
    dialog.parts["cancel"]()
    after_cancel = window.settings["defaults"].get("gray")
    dialog = window.open_options("Ilustraciones", "new")
    dialog.parts["put"]("gray", True)
    dialog.parts["accept"]()
    stored = json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8"))["defaults"]["gray"]
    window.close()
    assert visible_before and no_book_state == ("new", "Apariencia", False), (visible_before, no_book_state)
    assert watching_after == str(folder) and saved_watch == str(folder) and stopped_watch == "", (
        watching_after, saved_watch, stopped_watch)
    assert shown_info and visible_after, (shown_info, visible_after)
    assert scope == "new" and after_cancel in (None, False) and stored is True, (scope, after_cancel, stored)


def test_window_options_search_profile_and_missing_font():
    """Buscar «guion» deja Texto y PDF y resalta la opción; sin coincidencias, un aviso. El perfil Kindle marca los
    guiones con su nota; desmarcarlos pasa a «Personalizado». «Copiar esta página a «Libros nuevos»» copia la página."""
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("p", 1, "Texto.")], []))
    dialog = window.open_options("Perfil y formato", "book")
    dialog.parts["search"].setText("guion")
    listing = dialog.parts["list"]
    shown = [listing.item(n).text().strip() for n in range(listing.count()) if not listing.item(n).isHidden()]
    page = dialog.category
    dialog.parts["search"].setText("zzz")
    empty = not dialog.parts["empty"].isHidden()
    dialog.parts["search"].clear()
    dialog.parts["show"]("Perfil y formato")
    lang = dialog.parts["widgets"]["lang"]  # el idioma por su nombre, en una lista que no se escribe
    lang_shown, lang_editable = lang.currentText(), lang.isEditable()
    lang.setCurrentIndex(lang.findText("Inglés"))
    lang.activated.emit(lang.currentIndex())
    lang_put = dialog.get("lang")
    window.update_header()
    header = window.book_line.text()  # la cabecera del libro dice el idioma por su nombre
    dialog.parts["put"]("profile", "Kindle")
    dialog.parts["show"]("Texto")
    note = dialog.parts["notes"]["hyphenate"].text()
    dialog.parts["put"]("hyphenate", False)
    profile = window.profile_var.get()
    dialog.parts["copy"].click()
    copied = dialog.defaults["hyphenate"]
    dialog.parts["cancel"]()
    window.close()
    assert shown == ["El libro", "Texto", "PDF"] and page == "Texto", (shown, page)
    assert empty and "Del perfil Kindle" in note and profile == "Personalizado", (empty, note, profile)
    assert copied is False, copied
    assert (lang_shown, lang_editable, lang_put) == ("Español", False, "en"), (lang_shown, lang_editable, lang_put)
    assert header.endswith("Español") or header.endswith("Inglés"), header


def test_window_close_button_closes_at_first_click():
    """La X de la barra de título cierra la ventana (QWidget.close, no App.close) con un clic: antes App.close
    limpiaba y su root.close() de dentro no cerraba, y hacía falta un segundo clic."""
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("p", 1, "Texto.")], []))
    window.root.close()
    assert window.closed and not window.root.isVisible(), (window.closed, window.root.isVisible())


def test_dialog_close_button_closes_at_first_click():
    """La ✕ de la barra de título de un diálogo (Opciones, que cancela en on_reject) lo cierra con un clic: su
    close() de dentro no cerraba (Qt no cierra dos veces a la vez) y hacía falta un segundo clic."""
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("p", 1, "Texto.")], []))
    dialog = window.open_options()
    dialog.win.close()  # lo que hace la ✕ de qtk.Caption
    shown = dialog.win.isVisible()
    window.close()
    assert not shown


def test_window_options_app_pages():
    """Tema: se ve al momento y Cancelar lo devuelve. Aceptar guarda dispositivo, modo oscuro y ecos, que la ventana
    usa al abrir la próxima vez. Carpeta vigilada: elegir y aceptar la vigila; una que ya no existe avisa en rojo."""
    from lnc.ventana import app
    from lnc.util import sidefiles
    from PySide6.QtWidgets import QPushButton
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("p", 1, "Texto.")], []))
    dialog = window.open_options("Apariencia")
    dialog.parts["put"]("theme", "Oscuro")
    live = window.dark
    dialog.parts["cancel"]()
    back = window.dark
    from lnc.qt import qtk
    from lnc.qt import theme
    dialog = window.open_options("Apariencia")  # el acento y la letra también se ven al elegirlos
    dialog.parts["put"]("accent", "Verde")
    dialog.parts["put"]("ui_font", "11 pt")
    live_look = (theme.colors(False)["acc"], qtk.app().font().pointSize())
    dialog.parts["cancel"]()
    back_look = (theme.colors(False)["acc"], qtk.app().font().pointSize())
    folder = TMP / f"vigilada-{time_ns()}"
    folder.mkdir()
    window.ask_folder = lambda: str(folder)
    dialog = window.open_options("Carpeta vigilada")
    next(b for b in dialog.win.findChildren(QPushButton) if b.text() == "Elegir…").click()
    dialog.parts["put"]("device", "Tablet")
    dialog.parts["put"]("dark", True)
    dialog.parts["put"]("echoes", True)
    dialog.parts["accept"]()
    watching, echoes = window.watch, window.echoes_var.get()
    folder.rmdir()
    dialog = window.open_options("Carpeta vigilada")
    lost = dialog.parts["watch_error"]
    lost_text = lost.text() if lost else ""
    dialog.parts["cancel"]()
    window.set_watch("")  # que la ventana siguiente no vigile una carpeta borrada
    window.save_settings()
    settings = sidefiles.SETTINGS
    window.close()
    root, again = visible_window(settings)
    reopened = (again.device_var.get(), again.dark_var.get(), again.echoes_var.get())
    again.close()
    theme.apply(qtk.app(), "Claro")  # las demás pruebas, en claro
    assert live and not back and watching == str(folder) and echoes, (live, back, watching, echoes)
    assert live_look == (theme.ACCENTS["Verde"][False]["acc"], 11), live_look
    assert back_look == (theme.LIGHT["acc"], 9), back_look
    assert "ya no existe" in lost_text, lost_text
    assert reopened == ("Tablet", True, True), reopened


def test_window_options_translation_page():
    """Traducción en Opciones: clave oculta con 👁; al Aceptar, Traducir abierto usa el motor y la clave nuevos, y
    al cerrarse no los pisa con los de antes."""
    from lnc.motor import translate
    from PySide6.QtWidgets import QLineEdit
    root, window = versioned_window()
    tr = window.translate_book().parts
    dialog = window.open_options("Traducción")
    parts = dialog.parts
    parts["engine"].setCurrentIndex(parts["engine"].findText("DeepSeek"))
    parts["engine"].activated.emit(parts["engine"].currentIndex())
    hidden = parts["key"].echoMode() == QLineEdit.EchoMode.Password
    parts["key"].setText("sk-nueva")
    parts["eye"].click()
    shown = parts["key"].echoMode() == QLineEdit.EchoMode.Normal
    parts["accept"]()
    root.update()
    summary, used = tr["summary"].text(), (tr["engine"].currentText(), tr["key"].text())
    tr["close"]()
    root.update()
    stored = translate.unprotect(window.settings["translate"]["keys"]["DeepSeek"])
    window.close()
    assert hidden and shown, (hidden, shown)
    assert "DeepSeek" in summary and used == ("DeepSeek", "sk-nueva") and stored == "sk-nueva", (summary, used, stored)


def test_window_bar_style_changes_preview_at_once():
    """Estilo y Separador de la barra de abajo cambian el libro y rehacen la vista previa, sin abrir Opciones."""
    from PySide6.QtWidgets import QComboBox
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Cap 1"),
                                                    convert.Block("p", 1, "Texto.")], [0]))
    redrawn = []
    window.draw_pdf = lambda: redrawn.append((window.style_var.get(), window.separator_var.get()))  # la llama update_preview
    style, separator = window.options_row.findChildren(QComboBox)[1:3]
    other = next(n for n in range(style.count()) if style.itemText(n) != window.style_var.get())
    style.setCurrentIndex(other)
    style.activated.emit(other)
    last = separator.count() - 2  # el último es «Otro…», que pide uno escrito
    separator.setCurrentIndex(last)
    separator.activated.emit(last)
    got = (window.style_var.get(), window.separator_var.get())
    window.close()
    assert got == (style.itemText(other), separator.itemText(last)) and redrawn[-1] == got, (got, redrawn)


def test_window_opens_on_first_chapter_and_edits_without_choosing():
    """Al abrir un libro la lista ya tiene elegido el primer capítulo y las vistas previas lo muestran, sin
    «Selecciona un título». «Editar texto…» sin fila elegida abre ese capítulo en vez de no hacer nada. Un libro sin
    títulos ni ilustraciones no tiene filas: se ve entero, al pasar página el original va detrás, y se edita."""
    root, window = visible_window()
    window.pdf = TMP / f"primero-{time_ns()}.pdf"
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo 1: Uno", 20, "helv")])
    doc.save(window.pdf)
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("p", 1, "Prólogo."),
                                                    convert.Block("heading", 1, "Capítulo 1: Uno"),
                                                    convert.Block("p", 1, "Texto.")], [1]))
    root.update()
    selected, message = window.tree.selection(), window.pdf_view.message
    window.tree.clearSelection()
    editor = window.edit_text()
    opened = editor and editor.item

    def shown():
        return "".join(page.get_text() for page in window.preview_doc[1])
    window.apply_edits([(1, 3, "Texto.")], opened, follow=True)  # el título, quitado en el editor: seguía a la vista
    without = shown()
    editor and editor.win.done(0)
    window.pdf = TMP / f"sin-titulos-{time_ns()}.pdf"
    doc = pymupdf.open()
    for n in (1, 2):
        add_page(doc, n, [(72, 100, f"Texto de la pagina {n}", 12, "helv")])
    doc.save(window.pdf)
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("p", 1, "Una frase cualquiera. " * 60),
                                                    convert.Block("p", 2, "Y otra que la sigue. " * 60)], []))
    root.update()
    untitled = window.pdf_view.message, window.epub_view.message, window.epub_page, window.pdf_page
    for _ in range(window.epub_pages):
        window.epub_step(1)
    turned = window.epub_page, window.pdf_page
    window.tree.setCurrentItem(window.tree.topLevelItem(0))  # la fila fija «Portada»
    cover = window.epub_caption.text()
    window.epub_step(1)
    back = window.epub_caption.text()
    editor = window.edit_text()
    editor.sheet.insertPlainText("Palabra nueva. ")
    editor.save()
    edited = shown()
    window.undo()
    undone = shown()
    window.apply_edits([(0, 2, "")], "0", follow=True)  # todo el texto borrado en el editor: no queda nada que enseñar
    emptied = len(window.book.blocks)
    window.undo()
    restored = len(window.book.blocks)
    window.close()
    assert selected == ("1",) and message == "", (selected, message)
    assert "Prólogo" in without and "Capítulo" not in without, without
    assert "Palabra nueva" in edited and "Palabra nueva" not in undone, (edited[:80], undone[:80])
    assert (emptied, restored) == (0, 2), (emptied, restored)
    assert untitled == ("", "", 0, 0) and turned[0] > 0 and turned[1] == 1, (untitled, turned)
    assert "portada" in cover and " 1/" in back, (cover, back)
    assert opened == "1", opened


def test_window_opening_another_book_clears_the_old_one():
    """Abrir otro libro con uno abierto (Recientes): bajo el esqueleto quedaban las miniaturas, la leyenda del EPUB
    («1/5») y el recuento de revisados del anterior."""
    import time
    root, window = visible_window()
    first = TMP / f"uno-{time_ns()}.pdf"
    make_novel().replace(first)
    window.open_path(str(first))
    deadline = time.time() + 60
    while window.done and time.time() < deadline:
        root.update()
        time.sleep(0.05)
    while window.thumb_job and not window.strip.labels and time.time() < deadline:
        root.update()
    had = bool(window.strip.labels)
    window.open_path(str(make_novel()))
    root.update()
    window.redraw()  # como al cambiar de tamaño: los rectángulos tenues de la tira vacía salían bajo el esqueleto
    during = (len(window.strip.labels) + len(window.strip.blanks), window.epub_caption.text(),
              window.tree.headerItem().text(window.tree.columns.index("ok")))
    while window.done and time.time() < deadline:
        root.update()
        time.sleep(0.05)
    window.close()
    assert had and during == (0, "EPUB", "✓"), (had, during)


def test_window_pdf_menu_puts_preferred_size_first():
    """El tamaño preferido en Opciones sale primero en «PDF ▾», con «(preferido)»."""
    root, window = visible_window()
    window.pdf_size_var.set("A4")
    window.fill_pdf_menu()
    first = window.pdf_btn.menu().actions()[0].text()
    window.close()
    assert first.startswith("Generar PDF (A4") and "(preferido)" in first, first


def test_window_options_are_only_in_options():
    """La barra deja Perfil, Estilo, Separador y Letra (se cambian mirando la vista previa), PDF y Generar; Opciones
    solo en Herramientas, sin «Opciones del libro…», y con su página Aspecto, que cambia lo mismo que la barra; ni
    Tema en Herramientas, ni idioma en «Editar datos». El informe lleva a sus opciones."""
    from PySide6.QtWidgets import QAbstractButton, QComboBox, QPushButton, QToolButton
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("p", 1, "Texto.")], []))
    bar = [b.text() for b in window.options_row.findChildren(QAbstractButton)]
    combos = [c.currentText() for c in window.options_row.findChildren(QComboBox)]
    dialog = window.open_options()
    pages = [dialog.parts["list"].item(n).text().strip() for n in range(dialog.parts["list"].count())]
    dialog.parts["show"]("Aspecto")
    style_shown = dialog.parts["widgets"]["style"].currentText()
    dialog.parts["put"]("style", "Moderno")
    from_options = window.style_box.currentText()
    dialog.parts["cancel"]()
    menus = [a.text() for b in window.root.findChildren(QToolButton) if b.menu() for a in b.menu().actions()]
    data_combos = window.data_panel.findChildren(QComboBox)
    window.quality()
    report = root.dialogs()[-1]
    link = [b.text() for b in report.findChildren(QPushButton) if b.text() == "Opciones del informe…"]
    window.close()
    assert "Opciones ▾" not in bar and "Opciones del libro…" not in bar and len(combos) == 4, (bar, combos)
    assert window.style_var.get() in combos and "Aspecto" in pages and style_shown == combos[1], (combos, pages)
    assert from_options == "Moderno", from_options
    assert "Tema" not in menus and "Opciones…\tCtrl+," in menus, menus
    assert not data_combos and link, (data_combos, link)


def test_window_support_menu_opens_donation_pages():
    """«Apoyar el proyecto» abre GitHub Sponsors y Ko-fi en el navegador, sin libro abierto, y con libro los menús de la
    barra caben en un portátil de 768 px: estaba al final de Herramientas, tapado por la barra de tareas."""
    import webbrowser
    from PySide6.QtWidgets import QToolButton
    root, window = visible_window()
    menus = {b.text(): b.menu() for b in window.root.findChildren(QToolButton) if b.menu()}
    support = next(a.menu() for menu in menus.values() for a in menu.actions() if a.text() == "Apoyar el proyecto")
    opened, real = [], webbrowser.open
    webbrowser.open = opened.append
    try:
        for action in support.actions():
            action.trigger()
        window.show_book(convert.Book("Libro", "", b"", [convert.Block("p", 1, "Texto.")], []))
        root.update()
        heights = {name: menu.sizeHint().height() for name, menu in menus.items()}
    finally:
        webbrowser.open = real
        window.close()
    assert opened == ["https://github.com/sponsors/rodriguezrobinj", "https://ko-fi.com/rodriguezrobinj"], opened
    # Bajo la barra de título y la superior (72 px) y sobre la de tareas (40)
    assert max(heights.values()) <= 768 - 72 - 40, heights


def test_window_options_new_pages_and_effects():
    """Las opciones nuevas hacen lo que dicen: apagar un tipo de aviso lo quita del informe y cambiar su gravedad la
    cambia; el nombre de salida propone «Serie - Volumen N»; quitar una palabra del diccionario la quita del libro;
    «Restablecer» vuelve la página a como viene de fábrica; el acento y la letra se ponen al Aceptar; la
    ortografía revisa también las mayúsculas si se pide."""
    from lnc.ventana import app
    from lnc.qt import qtk
    from lnc.qt import theme

    B = convert.Block
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Que haces?"),
                                                     B("p", 1, "12")], [0]))
    window.series_var.set("Re:Zero")
    window.volume_var.set("3")
    window.words = ["golem", "rimuru"]
    kinds = lambda: sorted(i.kind for i in window.quality_report())
    before = kinds()
    dialog = window.open_options("Informe de calidad")
    rows = dialog.parts["widgets"]["quality"]
    assert len(rows) == len(window.quality_kinds())  # dos avisos con la misma clave pisaban sus filas
    rows["number"][0].setChecked(False)  # «Número suelto», fuera
    levels = rows["opening"][1].menu().actions()
    marked = [a.text() for a in levels if a.isChecked()]
    next(a for a in levels if a.text() == "Grave").trigger()
    assert len(marked) == 1 and marked != ["Grave"], marked  # la de ahora, con su marca
    assert [a.text() for a in levels if a.isChecked()] == ["Grave"]
    dialog.parts["show"]("Ortografía")
    words = dialog.parts["widgets"]["words"]
    words.setCurrentRow([words.item(n).text() for n in range(words.count())].index("golem"))
    next(b for b in dialog.win.findChildren(app.QPushButton) if b.text() == "Quitar").click()
    dialog.parts["put"]("spell_caps", True)
    dialog.parts["show"]("Salida")
    dialog.parts["put"]("out_name", "Serie - Volumen N")
    dialog.parts["show"]("Apariencia")
    dialog.parts["put"]("accent", "Verde")
    dialog.parts["put"]("ui_font", "10 pt")
    dialog.parts["show"]("Inicio")
    dialog.parts["put"]("recent_max", 3)
    dialog.parts["accept"]()
    after = kinds()
    levels = {i.kind: i.level for i in window.quality_report()}
    look = (theme.colors(False)["acc"], qtk.app().font().pointSize())
    name, words_now = window.out_name(), list(window.words)
    dialog = window.open_options("Apariencia")
    asked, orig_ask = [], qtk.messagebox.askyesno
    try:
        # Al cancelar la confirmación de «Restablecer» no se pierden los cambios
        qtk.messagebox.askyesno = lambda *a, **kw: (asked.append(a), False)[1]
        dialog.parts["reset"].click()
        kept = (dialog.get("accent"), dialog.get("ui_font"))
        qtk.messagebox.askyesno = lambda *a, **kw: (asked.append(a), True)[1]
        dialog.parts["reset"].click()
    finally:
        qtk.messagebox.askyesno = orig_ask
    reset = (dialog.get("accent"), dialog.get("ui_font"))
    dialog.parts["accept"]()
    back = (theme.colors(False)["acc"], qtk.app().font().pointSize())
    window.close()
    from lnc.motor import convert as cv
    caps = [w for w, _, _ in cv.unknown_words(["Ella vio a Zzyzx en la plaza."], caps=True)]
    plain = [w for w, _, _ in cv.unknown_words(["Ella vio a Zzyzx en la plaza."])]
    assert len(asked) == 2 and kept == ("Verde", "10 pt"), (asked, kept)
    assert "number" in before and "number" not in after and levels["opening"] == "Grave", (before, after, levels)
    assert name == "ReZero - Volumen 3", name  # sin «:», que Windows no deja en un nombre
    assert words_now == ["rimuru"], words_now
    assert look == (theme.ACCENTS["Verde"][False]["acc"], 10), look
    assert reset == ("Azul", "9 pt") and back == (theme.LIGHT["acc"], 9), (reset, back)
    assert caps == ["Zzyzx"] and plain == [], (caps, plain)


def test_window_kindle_profile_hyphenates():
    root, window = visible_window()
    window.profile_var.set("Kindle")
    window.apply_profile()
    kindle = window.write_options()["hyphenate"]
    kindle_device = window.device_var.get()
    window.profile_var.set("Móvil")
    window.apply_profile()
    phone = window.write_options()["hyphenate"]
    phone_device = window.device_var.get()  # la vista previa sigue al perfil
    window.close()
    assert kindle and not phone, (kindle, phone)
    assert (kindle_device, phone_device) == ('E-reader 6"', "Móvil"), (kindle_device, phone_device)


def test_window_remembers_settings_and_recent_pdfs():
    import time

    from lnc.ventana import app
    from lnc.util import sidefiles

    root, window = visible_window()
    settings = sidefiles.SETTINGS
    window.settings["defaults"].update(style="Moderno", gray=True)  # «Libros nuevos», no lo del último libro
    pdf = make_novel()
    window.open_path(str(pdf))  # como un PDF arrastrado sobre el .exe
    deadline = time.time() + 60
    while window.done and time.time() < deadline:
        root.update()
        time.sleep(0.05)
    loaded = window.book is not None
    window.theme_var.set("Oscuro")
    window.close()
    sidefiles.SETTINGS = settings
    window = app.App(app.Window())
    got = (window.style_var.get(), window.gray_var.get(), window.recent_menu.actions()[0].text(),
           window.settings["folder"], window.theme_var.get(), window.dark)
    recent = card_text(window, 0)  # pantalla vacía: el tomo y su estado
    window.root.on_close = None
    window.close()
    from lnc.qt import qtk
    from lnc.qt import theme
    theme.apply(qtk.app(), "Claro")  # las demás pruebas, en claro
    assert loaded
    assert got == ("Moderno", True, "novela.pdf", str(pdf.parent.resolve()), "Oscuro", True), got
    assert "novela" in recent and ("Revisado" in recent or "EPUB" in recent), recent


def test_window_starts_maximized():
    """La ventana se abre maximizada, no en una ventana más pequeña que la pantalla."""
    from lnc.ventana import app
    from lnc.util import sidefiles
    from PySide6.QtCore import Qt

    sidefiles.SETTINGS = TMP / f"ajustes-{time_ns()}.json"
    root = app.Window()
    window = app.App(root)
    root.show()
    maximized = bool(root.windowState() & Qt.WindowState.WindowMaximized)
    window.close()
    assert maximized


def test_window_long_book_title_does_not_widen_the_window():
    """Un título de 2000 letras (o con HTML y emoji) en los datos del libro: la tarjeta lo recorta con «…» y lo da
    entero al pasar el ratón. Antes la ventana crecía a 16 000 px de ancho (saboteador)."""
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", JPEG, [convert.Block("heading", 1, "Capítulo 1"),
                                                      convert.Block("p", 1, "Uno.")], [0]))
    root.update()
    base = window.root.minimumSizeHint().width()
    long = "<b>Título</b> & 📚 " + "x" * 2000
    window.title_var.set(long)
    window.author_var.set("Autor " * 300)
    window.update_header()
    root.update()
    hint, tip = window.root.minimumSizeHint().width(), window.book_title.toolTip()
    shown = window.book_title.width()  # recortado, pero a la vista: con el hueco elástico quedaba en 0 px
    window.close()
    assert hint <= base, (hint, base)
    assert tip == long and shown > 300, (tip, shown)


def test_window_dialogs_fit_the_screen():
    """Con el zoom de Windows a 125 % en 1366x768 quedan 1093x582: el informe de calidad (1060x600) salía
    más alto que la pantalla, con sus botones fuera. Cada diálogo se encoge y se coloca dentro. Uno de tamaño automático
    crece lo que mide la barra de título propia: en «Sincronizar diseño» un texto de dos líneas perdía la segunda."""
    from unittest.mock import patch
    from lnc.qt import qtk
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1"),
                                                     convert.Block("p", 1, "Texto.")], [0]))
    window.quality()
    root.update()
    report = root.dialogs()[-1]
    narrowest = report.minimumSizeHint().width() + report.frameGeometry().width() - report.width()
    report.close()
    least = {}
    for open_it in (window.configure_toc, window.design_template):  # con «Aplicar» fuera de la pantalla no había salida
        open_it()
        root.update()
        dialog = root.dialogs()[-1]
        least[dialog.windowTitle()] = dialog.minimumSizeHint().height()
        dialog.close()
    tall, _ = window.dialog("Alto")
    tall.resize(600, 2000)
    tall.move(50, 300)
    tall.show()
    root.update()
    screen = tall.screen().availableGeometry()
    inside = screen.contains(tall.frameGeometry())
    sizes = (tall.frameGeometry().getRect(), screen.getRect())
    told, column = window.dialog("Texto largo")
    text = qtk.label("El estilo, el separador, las letras y el CSS de un tomo pasan a los demás tomos de la serie. " * 2)
    text.setWordWrap(True)
    column.addWidget(text)
    # sin pantalla no se pone la barra propia, que en Windows llega cuando Qt ya ha medido el diálogo
    with patch.object(qtk.application, "use_caption", lambda win: setattr(win, "caption", qtk.application.Caption(win))):
        told.show()
        root.update()
    room, need = text.height(), text.heightForWidth(text.width())
    window.close()
    assert inside, sizes
    assert narrowest <= 1093, narrowest
    assert len(least) == 2 and max(least.values()) + qtk.application.CAPTION <= 582, least
    assert room >= need, (room, need)


def test_window_tools_close_when_another_pdf_opens_and_spelling_waits():
    """Ortografía, «Añadir página», Versiones, el informe de calidad, Ilustraciones, la portada, Reemplazos, Glosario,
    «Más datos…» (Aceptar guardaba el autor y el ISBN del libro anterior en el nuevo) y Personajes abren una sola ventana aunque se pidan dos veces, y se cierran al abrir otro PDF (si no, cambiarían el libro nuevo: «Borrar» de Versiones escribía las del libro anterior en el nuevo);
    con un trabajo en curso, «Ortografía…» lo dice en vez de no hacer nada."""
    import time

    pdf = TMP / "Otra - Volumen 1.pdf"
    make_novel().replace(pdf)
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1"),
                                                     convert.Block("p", 1, "Ella dijó que sí."),
                                                     convert.Block("image", 1, image=jpeg(40, 60))], [0]))
    window.done = lambda result: None  # un trabajo en curso
    window.spelling()
    busy = window.status.text()
    window.done = None
    window.pdf = pdf  # Versiones pide un PDF
    for _ in range(2):  # un doble clic abría dos, y al abrir otro libro solo se cerraba la última (caos semilla 7)
        window.spelling_dialog([("dijó", 1, ["dijo"])])
        window.add_page()
        window.versions()
        window.quality()
        window.images_dialog()
        window.choose_cover()
        window.edit_replacements()
        window.edit_glossary()
        window.edit_more_data()
        window.character_dialog([("Tom", "MAIN")])
    root.update()
    opened = len(root.dialogs())
    window.open_path(str(pdf))
    root.update()
    left = len(root.dialogs())
    deadline = time.time() + 60
    while window.done and time.time() < deadline:
        root.update()
        time.sleep(0.05)
    window.close()
    assert busy == "Espera a que termine el trabajo en curso", busy
    assert (opened, left) == (10, 0), (opened, left)


def test_window_refuses_a_book_open_in_another_window():
    """Dos ventanas con el mismo libro guardarían su revisión una encima de la otra: la segunda no lo abre y lo
    dice; al cerrar la primera, ya se puede. Volver a abrirlo en su misma ventana sí vale."""
    import time

    from lnc.ventana import app

    def wait(window):
        deadline = time.time() + 60
        while window.done and time.time() < deadline:
            window.root.repaint()
            app.qtk.pump()
            time.sleep(0.05)

    pdf = TMP / "Candado - Volumen 1.pdf"
    make_novel().replace(pdf)
    settings = TMP / f"ajustes-candado-{time.time_ns()}.json"  # las dos ventanas, con la misma carpeta de ajustes
    root, first = visible_window(settings)
    first.open_path(str(pdf))
    wait(first)
    first.open_path(str(pdf))  # el mismo libro en su ventana: se vuelve a abrir
    reopened = first.done is not None
    wait(first)
    shown, original = [], app.messagebox.showerror
    app.messagebox.showerror = lambda title, message, **_: shown.append(message)
    try:
        root2, second = visible_window(settings)
        second.open_path(str(pdf))
        refused = second.done is None and second.book is None
        first.close()
        second.open_path(str(pdf))
        accepted = second.done is not None
        wait(second)
    finally:
        app.messagebox.showerror = original
    second.close()
    assert reopened, "no se pudo volver a abrir el libro en su ventana"
    assert refused and len(shown) == 1 and "ya está abierto en otra ventana" in shown[0], (refused, shown)
    assert accepted, "tras cerrar la primera ventana el libro seguía bloqueado"


def card_text(window, n):
    """Texto del elemento n de la biblioteca: el de la lista, su resumen y sus tomos."""
    from PySide6.QtWidgets import QLabel

    window.recent_list.setCurrentRow(n)
    window.show_group(n)
    parts = [window.recent_list.itemWidget(window.recent_list.item(n)), window.library_info.itemAt(0).widget(),
             *window.library_shelf.tiles]
    return " ".join(label.text() for part in parts for label in part.findChildren(QLabel))


def test_window_start_screen_shows_only_what_needs_no_book():
    """Sin libro abierto: ni las opciones del EPUB, ni Generar, Calidad, Buscar, «Ningún archivo» o el botón
    Recientes; las herramientas del libro, en gris. Con el libro, todo vuelve. Los recientes son tarjetas con PDF o
    EPUB, estado, portada guardada al abrir y «Quitar de recientes»."""
    from lnc.ventana import app

    root, window = visible_window()
    hidden = [w.isVisible() for w in (window.bottom, window.options_row, window.gen_btn, window.quality_btn,
                                      window.find_btn, window.recent_btn, window.open_btn, window.batch_btn)]
    tools_off = [a.isVisible() for a in window.book_actions]  # ocultas: en gris parecían activas (tema oscuro)
    top_options = [b for b in window.root.findChildren(app.QPushButton) if b.text() == "Opciones…"]
    pdf = TMP / "inicio.pdf"  # copia propia: otras pruebas dejan revisión y EPUB junto a novela.pdf
    pdf.write_bytes(make_novel().read_bytes())
    gone = TMP / "perdido.epub"
    window.settings["recent"] = [str(pdf), str(gone)]
    window.fill_recent()
    cards = [card_text(window, 0), card_text(window, 1)]
    window.pdf = pdf
    window.show_book(convert.Book("Libro", "", jpeg(300, 420), [convert.Block("heading", 1, "Capítulo 1"),
                                                                 convert.Block("p", 1, "Texto.")], [0]))
    shown = [w.isVisible() for w in (window.bottom, window.options_row, window.gen_btn, window.quality_btn,
                                     window.find_btn, window.recent_btn, window.open_btn, window.batch_btn)]
    tools_on = [a.isVisible() for a in window.book_actions]
    top_options += [b for b in window.root.findChildren(app.QPushButton) if b.text() == "Opciones…" and b.isVisible()]
    thumb = app._thumb_path(pdf).is_file()
    card = window.recent_tile(str(pdf), None)
    with_cover = any(not label.pixmap().isNull() for label in card.findChildren(app.QLabel))
    window.forget_recent(str(gone))
    left = window.settings["recent"], window.recent_list.count()
    # Un tomo nunca abierto: su miniatura es la primera página (la portada en las novelas); un archivo roto, nada
    never = TMP / "nunca-abierto.pdf"
    never.write_bytes(make_novel().read_bytes())
    broken = TMP / "roto.pdf"
    broken.write_bytes(b"no es un pdf")
    app._render_thumbs([(str(never), str(app._thumb_path(never))), (str(broken), str(app._thumb_path(broken)))])
    first_page = app.QPixmap(str(app._thumb_path(never)))
    # Con miniaturas de páginas en la tira (otro atributo que el proceso de recientes), un reciente nuevo pide la suya
    window.thumbs = {0: (40, 60)}
    later = TMP / "sin-miniatura.pdf"
    later.write_bytes(make_novel().read_bytes())
    started, start = [], app.files._start_thumbs
    app.files._start_thumbs = lambda jobs: started.append(jobs)  # None: como si no arrancara
    try:
        window.settings["recent"] = [str(later)]
        window.fill_recent()
    finally:
        app.files._start_thumbs = start
    window.close()
    assert started and started[0][0][0] == str(later), started
    assert hidden == [False] * 8 and not any(tools_off), (hidden, tools_off)
    assert shown == [True] * 8 and all(tools_on), (shown, tools_on)
    assert not top_options, top_options  # «Opciones…» solo en Herramientas, ni en la bienvenida ni con libro
    assert "inicio" in cards[0] and "PDF" in cards[0] and "Sin empezar" in cards[0], cards[0]
    assert "perdido" in cards[1] and "EPUB" in cards[1] and "No se encuentra" in cards[1], cards[1]
    assert thumb and with_cover, (thumb, with_cover)
    assert left == ([str(pdf)], 1), left
    assert first_page.height() == app.workers.THUMB_H and not app._thumb_path(broken).exists(), first_page.size()


def test_window_empty_screen_and_dropped_pdf():
    """Sin PDF: la pantalla vacía con los recientes; sin ninguno, un aviso centrado que nombra PDF y EPUB en vez de
    una línea suelta arriba de la lista, y las tarjetas de abajo no tocan el borde. Soltar archivos sobre la ventana abre
    el primer .pdf y no hace nada si no hay ninguno."""
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent

    from lnc.ventana import app

    root, window = visible_window()
    from PySide6.QtWidgets import QLabel, QWidget
    root.update()
    margin = window.home_content.height() - window.home_content.findChild(QWidget, "homeCard").geometry().bottom()
    hint = " ".join(label.text() for label in window.recent_empty.findChildren(QLabel))
    empty = (window.stack.currentIndex(), window.recent_list.isVisible(), window.recent_empty.isVisible(),
             "PDF" in hint and "EPUB" in hint)
    notes = TMP / "notas.txt"
    notes.write_text("no es un pdf", encoding="utf-8")
    pdf = make_novel()

    def mime(*paths):
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
        return data

    picked = (app._dropped_pdf(mime(notes)), app._dropped_pdf(mime(notes, pdf)))
    opened = []
    window.root.on_drop = opened.append
    for data in (mime(notes), mime(notes, pdf)):
        window.root.dropEvent(QDropEvent(QPointF(20, 20), Qt.DropAction.CopyAction, data,
                                         Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    window.pdf = pdf
    window.show_book(convert.analyze(pdf))
    book_page = window.stack.currentIndex()
    window.close()
    assert empty == (0, False, True, True), (empty, hint)
    assert margin >= 8, margin
    assert picked == (None, str(pdf).replace("\\", "/")) or picked == (None, str(pdf)), picked
    assert len(opened) == 1 and Path(opened[0]) == pdf, opened
    assert book_page == 1


def test_window_start_screen_continues_the_last_book_and_lists_the_rest():
    """Inicio: el último libro que sigue en su sitio, en grande, con sus capítulos revisados y el botón para seguir;
    debajo, las acciones para empezar otro y los demás recientes con su portada, solo los que caben. «Ver todos» lleva
    a la biblioteca y Esc vuelve. Rehacer la pantalla no deja tarjetas sueltas en su propia ventana."""
    import json

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel, QPushButton

    from lnc.ventana import app
    from lnc.ventana.rows import ON

    def texts(widget):
        return [label.text() for label in widget.findChildren(QLabel)]

    folder = TMP / f"inicio-{time_ns()}"
    folder.mkdir()
    books = [folder / f"Tomo {n}.pdf" for n in range(1, 9)]
    for pdf in books:
        pdf.write_bytes(make_novel().read_bytes())
    app._review_path(books[0]).write_text(json.dumps({
        "pdf": app.review._fingerprint(books[0]), "blocks": 0, "series": "Lunaria & cía.", "volume": "3", "score": 91,
        "rows": {"0": [ON, "Uno", "✓"], "1": [ON, "Dos", ""], "2": [ON, "Tres", ""]}}), encoding="utf-8")
    gone = folder / "Perdido.epub"
    root, window = visible_window()
    try:
        opened = []
        window.open_path = lambda path=None: opened.append(path)
        window.settings["recent"] = [str(gone), *map(str, books)]
        window.root.resize(1000, 700)
        tops = set(QApplication.topLevelWidgets())
        for _ in range(3):  # sin dejar pasar los avisos de Qt entre una y otra
            window.fill_recent()
        root.update()
        orphans = [w for w in QApplication.topLevelWidgets() if w not in tops and w.isVisible()]
        hero, tiles = texts(window.home_hero), window.home_shelf.tiles
        go = next(b for b in window.home_hero.findChildren(QPushButton) if b.text() == "Seguir revisando")
        go.click()
        names, missing = [t.text() for t in tiles], texts(tiles[0])
        wide = [t.isVisible() for t in tiles]
        small = tiles[0].cover.height(), window.home_cover.height()
        inside = all(t.geometry().right() < window.home_shelf.width() for t in tiles if t.isVisible())
        tiles[1].setFocus()
        QTest.keyClick(tiles[1], Qt.Key.Key_Space)
        QTest.mouseClick(tiles[0].findChildren(QLabel)[0], Qt.MouseButton.LeftButton)  # sobre la portada
        QTest.mouseClick(tiles[0], Qt.MouseButton.LeftButton)
        window.root.resize(780, 700)
        root.update()
        narrow = sum(t.isVisible() for t in tiles)
        actions = [b.text() for b in window.home_stack.findChildren(QPushButton) if b.objectName() == "homeCard"]
        window.root.resize(1366, 1000)  # más ventana: portadas y letra más grandes, sin barra
        root.update()
        grown = (tiles[0].cover.height(), window.home_cover.height(), window.home_zoom[0],
                 window.home_scroll.verticalScrollBar().maximum())
        window.home_all.click()
        library = window.home_stack.currentIndex(), window.recent_list.isVisible(), window.recent_list.count()
        QTest.keyClick(window.recent_list, Qt.Key.Key_Escape)
        back = window.home_stack.currentIndex()
        window.settings["recent"] = [str(gone)]  # ninguno en su sitio: la bienvenida, con la fila de recientes
        window.fill_recent()
        lost = window.home_hero.isVisible(), window.recent_empty.isVisible(), window.home_recent.isVisible()
        window.show_library(True)
        window.forget_recent(str(gone))
        emptied = window.home_stack.currentIndex(), window.recent_empty.isVisible(), window.home_recent.isVisible()
    finally:
        window.close()
    assert not orphans, orphans
    assert "Lunaria & cía." in hero and "Sigue donde lo dejaste" in hero and "1 de 3 capítulos revisados" in hero, hero
    assert any(t.startswith("Volumen 3 · PDF · revisado el") and t.endswith("nota 91") for t in hero), hero
    assert names == ["Perdido", *(b.stem for b in books[1:])] and "No se encuentra" in missing, (names, missing)
    assert wide == [True] * sum(wide) + [False] * (8 - sum(wide)) and inside and 3 < narrow <= sum(wide) < 8, (wide, narrow)
    assert opened[0] == str(books[0]) and opened[1] == str(books[1]) and str(gone) in opened[2:], opened
    assert actions == ["Abrir libro…", "Convertir carpeta…", "Nuevo libro desde cero…", "Carpeta de capítulos…"], actions
    assert small[0] < grown[0] and small[1] < grown[1] and grown[2] > 1 and grown[3] == 0, (small, grown)
    assert library == (1, True, 9) and back == 0, (library, back)
    assert lost == (False, True, True) and emptied == (0, True, False), (lost, emptied)


def test_window_renews_small_saved_covers_but_not_chosen_ones():
    """Las portadas guardadas antes (124 px) salen borrosas en el inicio: se renuevan, salvo la elegida a mano."""
    from PySide6.QtGui import QImage

    from lnc.ventana import app

    path = str(TMP / f"portada-{time_ns()}.pdf")
    saved = app._thumb_path(path)
    root, window = visible_window()
    try:
        found = [window.needs_thumb(path, {"cover": False})]
        saved.parent.mkdir(parents=True, exist_ok=True)
        for height, chosen in ((124, False), (124, True), (340, False)):
            image = QImage(80, height, QImage.Format.Format_RGB32)
            image.fill(0)
            assert image.save(str(saved), "JPG")
            found.append(window.needs_thumb(path, {"cover": chosen}))
    finally:
        window.close()
    assert found == [True, True, False, False], found


def test_window_recent_long_title_keeps_format_badge_inside():
    """En Recientes, un título muy largo se recorta con «…» para que PDF/EPUB nunca cruce el borde ni saque scroll
    horizontal."""
    from lnc.ventana import app
    from PySide6.QtCore import Qt

    root, window = visible_window()
    long_epub = TMP / ("陰の実力者になりたくて 07 (逢沢 大介, 東西) " + "x" * 90 + ".epub")
    short_pdf = TMP / "Corto.pdf"
    try:
        window.settings["recent"] = [str(short_pdf), str(long_epub)]
        window.fill_recent()
        window.home_all.click()
        app.qtk.app().processEvents()
        assert window.recent_list.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        viewport_w = window.recent_list.viewport().width()
        for idx, expected in ((0, "PDF"), (1, "EPUB")):
            card = window.recent_list.itemWidget(window.recent_list.item(idx))
            assert card.width() <= viewport_w, (idx, card.width(), viewport_w)
            window.recent_list.setCurrentRow(idx)
            app.qtk.app().processEvents()
            tile = window.library_shelf.tiles[0]
            badge = next(lbl for lbl in tile.findChildren(app.QLabel) if lbl.text() == expected)
            assert badge.geometry().right() < tile.width() <= window.library_shelf.width(), (idx, tile.width())
        assert long_epub.stem in card_text(window, 1)
    finally:
        window.close()


def test_window_top_bar_buttons_same_height_and_strip_no_flicker():
    """Los botones de la barra superior (Abrir, Convertir, Recientes, Herramientas, Ayuda) tienen exactamente el mismo alto;
    la tira de miniaturas solo marca/desplaza una vez su página actual y no parpadea al añadir tandas siguientes."""
    from lnc.ventana import app

    root, window = visible_window()
    try:
        window.pdf = make_novel()
        window.show_book(convert.analyze(window.pdf))
        app.qtk.app().processEvents()
        heights = {b.text(): b.height() for b in (window.open_btn, window.batch_btn, window.tools_btn, window.recent_btn,
                                                      window.help_btn)}
        assert len(set(heights.values())) == 1, heights
        assert window.pdf_btn.height() == window.gen_btn.height(), (
            window.pdf_btn.height(), window.gen_btn.height())

        # Tira con varias tandas: ensureWidgetVisible no se dispara de nuevo tras marcar la página actual
        calls = []
        orig_ensure = window.strip.ensureWidgetVisible
        window.strip.ensureWidgetVisible = lambda w, *a, **kw: (calls.append(w), orig_ensure(w, *a, **kw))
        window.pdf_page = 0
        window.strip.mark(0)
        calls.clear()
        for n in range(1, 5):
            window.strip.add(n, app.qtk.qimage(window.pdf_doc[n].get_pixmap(matrix=pymupdf.Matrix(0.1, 0.1))), "")
            window.strip.mark(0)
        assert calls == [], calls
    finally:
        window.close()


def test_window_options_copy_to_new_books_label_and_tooltip():
    """I4: en Opciones con libro abierto, el botón de copiar a «Libros nuevos» aclara que copia una vez esta página
    (sin parecer un duplicado de «Aplicar a»), lleva su ayuda emergente y sigue copiando con confirmación."""
    from PySide6.QtWidgets import QLabel

    root, window = visible_window()
    try:
        window.show_book(convert.Book("Libro", "", b"", [convert.Block("p", 1, "Texto.")], []))
        dialog = window.open_options("Texto", "book")
        root.update()
        btn = dialog.parts["copy"]
        text, tip = btn.text(), btn.toolTip()
        want = not dialog.defaults.get("hyphenate", False)
        dialog.parts["put"]("hyphenate", want)
        btn.click()
        root.update()
        copied = dialog.defaults["hyphenate"]
        ok_notes = [lbl.text() for lbl in dialog.win.findChildren(QLabel)
                    if lbl.objectName() == "ok" and lbl.isVisible()]
        dialog.set_scope("new")
        copy_in_new = dialog.parts["copy"]
        dialog.parts["cancel"]()
    finally:
        window.close()
    assert text == "Copiar esta página a «Libros nuevos»", text
    assert tip == ("Copia una vez los valores de esta página a los de «Libros nuevos». "
                   "Para editarlos directamente, elige «Libros nuevos» arriba."), tip
    assert copied is want and any("Copiado a «Libros nuevos»" in n for n in ok_notes), (copied, want, ok_notes)
    assert copy_in_new is None, copy_in_new


def test_two_windows_keep_each_others_settings():
    """Con dos ventanas, la que guardaba escribía todas sus preferencias leídas al abrir: lo que la otra había
    cambiado (Recientes, carpeta vigilada) se perdía. De lo guardado se toma lo que esta no tocó, tampoco al aceptar
    unas «Opciones» que se abrieron antes de ese cambio."""
    settings = TMP / "ajustes-dos-ventanas.json"
    settings.write_text("{}", encoding="utf-8")
    _, first = visible_window(settings)
    _, second = visible_window(settings)
    try:
        first.settings["watch"] = "C:/vigilada"
        first.save_settings()
        second.settings["out_folder"] = "C:/salida"
        shown = second.app_values()
        first.settings["web_software"] = True
        first.save_settings()
        second.accept_options(second.settings["defaults"], shown)
        saved = json.loads(settings.read_text(encoding="utf-8"))
    finally:
        second.close()
        first.close()
    assert saved.get("watch") == "C:/vigilada" and saved.get("out_folder") == "C:/salida", saved
    assert saved.get("web_software") is True, saved
    assert not list(settings.parent.glob("ajustes-dos-ventanas.json*.tmp")), "quedó un temporal"


def test_window_toc_config_dialog_and_options_category():
    """Diálogo «Configurar índice de contenido» y categoría «Índice» en Opciones: controles dependientes, vista previa
    en vivo (página + árbol del lector), cancelar sin tocar el libro, aceptar y guardar para libros nuevos."""
    from lnc.ventana import app

    root, window = visible_window()
    try:
        window.pdf = TMP / f"indice-cfg-{time_ns()}.pdf"
        doc = pymupdf.open()
        add_page(doc, 1, [(72, 100, "Capitulo 1: Uno", 20, "helv"), (72, 140, "Texto de prueba.", 11, "cour")])
        doc.save(window.pdf)
        long_p = " ".join(["palabra"] * 300)
        book = convert.Book(
            "Libro índice", "Autor", JPEG, [
                convert.Block("heading", 1, "Capítulo 1: Comienzo"),
                convert.Block("p", 1, long_p),
                convert.Block("heading", 1, "Escena primera"),
                convert.Block("p", 1, long_p),
                convert.Block("heading", 1, "Capítulo 2: Desenlace"),
                convert.Block("p", 1, long_p),
            ], [0, 2, 4], description="Una sinopsis.",
        )
        window.show_book(book)
        window.set_kind("2", "Subtítulo")
        root.update()

        # 1) Categoría «Índice» en Opciones con título editable y todas las claves
        opt = window.open_options("Índice", "book")
        root.update()
        opt_keys = set(opt.parts["widgets"])
        assert {"contents", "toc_title", "toc_subtitles", "toc_nav_subtitles", "toc_style",
                "toc_heading_align", "toc_sub_layout", "toc_sub_style", "reading",
                "toc_reading_format", "toc_reading_total"} <= opt_keys, opt_keys
        assert opt.parts["widgets"]["toc_title"].isEditable()
        opt.parts["cancel"]()

        # 2) Diálogo dedicado «Configurar índice de contenido»: cancelar no cambia nada
        dlg = window.configure_toc()
        root.update()
        p = dlg.parts
        assert p["preview_label"].pixmap() is not None and not p["preview_label"].pixmap().isNull()
        assert p["nav_tree"].topLevelItemCount() >= 3

        # Desactivar página deshabilita controles de página pero mantiene índice del lector
        p["contents"].setChecked(False)
        root.update()
        assert not p["toc_style"].isEnabled() and not p["toc_sub_layout"].isEnabled()
        assert p["toc_nav_subtitles"].isEnabled()
        p["contents"].setChecked(True)
        # «Solo capítulos» en página deshabilita controles de subtítulos; lector sigue pudiendo llevar subtítulos
        p["page_levels"].setCurrentIndex(0)
        p["toc_nav_subtitles"].setCurrentText("Capítulos y subtítulos")
        root.update()
        assert not p["toc_sub_layout"].isEnabled() and not p["toc_sub_style"].isEnabled()
        # Árbol del lector incluye el subtítulo porque toc_nav_subtitles == "Capítulos y subtítulos"
        nav_texts = []
        for idx in range(p["nav_tree"].topLevelItemCount()):
            top = p["nav_tree"].topLevelItem(idx)
            nav_texts.append(top.text(0))
            for c in range(top.childCount()):
                nav_texts.append(top.child(c).text(0))
        assert "Escena primera" in nav_texts, nav_texts
        p["cancel"]()
        assert window.toc_subtitles_var.get() is True

        # 3) Aceptar con «Guardar también para libros nuevos» persiste en revisión y en defaults
        dlg = window.configure_toc()
        root.update()
        p = dlg.parts
        p["toc_title"].setCurrentText("Índice de prueba")
        p["toc_style"].setCurrentText("Editorial")
        p["toc_sub_layout"].setCurrentText("En línea (·)")
        p["toc_sub_style"].setCurrentText("Cursiva y tenue")
        p["reading"].setChecked(True)
        p["toc_reading_format"].setCurrentText("Alineado a la derecha")
        p["toc_reading_total"].setChecked(True)
        p["toc_inc_synopsis"].setChecked(True)
        p["save_defaults"].setChecked(True)
        p["refresh"]()
        p["accept"]()
        root.update()

        assert window.toc_title_var.get() == "Índice de prueba"
        assert window.toc_style_var.get() == "Editorial"
        assert window.toc_sub_layout_var.get() == "En línea (·)"
        assert window.toc_reading_format_var.get() == "Alineado a la derecha"
        assert window.toc_reading_total_var.get() is True
        assert window.toc_inc_synopsis_var.get() is True
        saved_rev = json.loads(app._review_path(window.pdf).read_text(encoding="utf-8"))
        assert saved_rev["toc_title"] == "Índice de prueba" and saved_rev["toc_sub_layout"] == "En línea (·)"
        assert window.settings["defaults"]["toc_title"] == "Índice de prueba"

        # 4) La vista previa de la fila «Contenido» en la ventana principal refleja los minutos y el título
        window.tree.selection_set(app.CONTENTS)
        window.show_contents()
        root.update()
        import zipfile
        with zipfile.ZipFile(window.preview_path) as z:
            toc_html = z.read("OEBPS/contents.xhtml").decode("utf-8")
        assert "Índice de prueba" in toc_html and "min-right" in toc_html and "Lectura estimada:" in toc_html, toc_html
    finally:
        window.close()


def test_window_separator_subtitle_naming_and_contents_preview():
    """Pasar un separador a «Sep. + Subtítulo» desde la lista pide su nombre (Esc lo deja como estaba, sin paso de
    deshacer), y la vista previa de «Contenido» se dibuja con láminas al principio e «Imágenes en gris» (la lámina
    mínima no se decodifica) y cuenta los minutos de todo el capítulo, también lo de después del separador."""
    import zipfile
    from lnc.ventana import app
    from lnc.ventana.rows import SEP, SEP_SUB

    root, window = visible_window()
    try:
        window.pdf = TMP / f"sep-sub-{time_ns()}.pdf"
        doc = pymupdf.open()
        add_page(doc, 1, [(72, 100, "Capitulo 1", 20, "helv")])
        doc.save(window.pdf)
        long_p = " ".join(["palabra"] * 460)  # 2 min cada uno
        window.show_book(convert.Book("Libro", "Autor", JPEG, [
            convert.Block("image", 1, "", image=JPEG, keep=True),
            convert.Block("heading", 2, "Capítulo 1"),
            convert.Block("p", 2, long_p),
            convert.Block("break", 2, "* * *"),
            convert.Block("p", 2, long_p),
            convert.Block("heading", 3, "Capítulo 2"),
            convert.Block("p", 3, long_p),
        ], [1, 5]))
        root.update()
        label = window.tree.set("3", "title")
        steps = len(window.history)

        # Pasar a «Sep. + Subtítulo» usa automáticamente el símbolo del separador sin obligar a renombrar
        window.set_kind("3", SEP_SUB)
        root.update()
        assert getattr(window, "title_entry", None) is None
        assert window.tree.set("3", "inc") == SEP_SUB and window.tree.set("3", "title") == "* * *"
        assert len(window.history) == steps + 1

        # En «Contenido» entra ya el propio separador como subtítulo sin haber escrito nombre
        window.gray_var.set(True)
        window.reading_var.set(True)
        window.tree.selection_set(app.CONTENTS)
        window.show_contents()
        root.update()
        assert window.epub_pages != -1
        with zipfile.ZipFile(window.preview_path) as z:
            toc_html = z.read("OEBPS/contents.xhtml").decode("utf-8")
        assert "* * *" in toc_html and "Ilustraciones" in toc_html, toc_html
        assert "4 min" in toc_html, toc_html  # 920 palabras del capítulo 1, no solo las de antes del separador

        # Renombrar manualmente sigue disponible y la caja ocupa exactamente el alto de su fila
        window.edit_title("3")
        root.update()
        _, _, _, row_h = window.tree.bbox("3", "title")
        assert window.title_entry is not None and window.title_entry.height() == row_h, (
            window.title_entry.height(), row_h)
        window.title_entry.setText("Segunda escena")
        qtk_key(window.title_entry, "Return")
        root.update()
        assert window.tree.set("3", "inc") == SEP_SUB and window.tree.set("3", "title") == "Segunda escena"

        window.show_contents()
        root.update()
        with zipfile.ZipFile(window.preview_path) as z:
            toc_html = z.read("OEBPS/contents.xhtml").decode("utf-8")
        assert "Segunda escena" in toc_html and "Ilustraciones" in toc_html, toc_html

        # Dos pasos de deshacer: volver al símbolo automático y luego a «Separador»
        window.undo()
        assert window.tree.set("3", "inc") == SEP_SUB and window.tree.set("3", "title") == "* * *"
        window.undo()
        assert window.tree.set("3", "inc") == SEP and window.tree.set("3", "title") == label

        # Reabrir la revisión conserva el subtítulo sin abrir cuadro alguno
        state = window.review_state()
        state["rows"]["3"][:2] = [SEP_SUB, "Segunda escena"]
        window.load_review(state)
        root.update()
        assert getattr(window, "title_entry", None) is None
        assert window.tree.set("3", "inc") == SEP_SUB and window.tree.set("3", "title") == "Segunda escena"
    finally:
        window.close()


def test_window_options_quality_layers_profile():
    """Opciones → Informe de calidad muestra las casillas de lengua y estilo, las nuevas kinds de estilo en el
    selector, guarda quality_language en ajustes y pasa layers explícito a convert.quality_report."""
    from lnc.util import sidefiles

    B = convert.Block
    root, window = visible_window()
    try:
        window.show_book(convert.Book("Libro", "", b"", [
            B("heading", 1, "Capítulo 1"),
            B("p", 1, "42"),  # core: number
            B("p", 1, "Haber si llegas pronto."),  # language: aver
            B("p", 1, "De repente corrió y de repente frenó."),  # style: crutch
            B("p", 1, "El delmundo volvió aquella noche sin avisar a nadie."),  # pegadas: depende del diccionario
        ], [0]))

        # Por defecto: core + language, sin style
        assert window.quality_language_var.get() is True and window.echoes_var.get() is False
        assert window.quality_layers() == frozenset({"core", "language"})
        default_kinds = {i.kind for i in window.quality_report()}
        assert "number" in default_kinds and "aver" in default_kinds and "crutch" not in default_kinds, default_kinds

        # Otro diccionario en Opciones: el informe guardado era del de antes y seguía saliendo hasta editar algo
        assert "glued" in default_kinds, default_kinds
        custom = TMP / "propio"
        custom.with_suffix(".aff").write_text("SET UTF-8\n", encoding="utf-8")
        custom.with_suffix(".dic").write_text("2\nnoche\nnadie\n", encoding="utf-8")
        window.accept_options(window.settings["defaults"], window.app_values() | {"spell_dict": f"{custom}.dic"})
        assert "glued" not in {i.kind for i in window.quality_report()}
        window.accept_options(window.settings["defaults"], window.app_values() | {"spell_dict": ""})
        assert "glued" in {i.kind for i in window.quality_report()}

        # En Opciones: nueva casilla quality_language, etiqueta actualizada de echoes y las nuevas kinds en el selector
        dialog = window.open_options("Informe de calidad")
        widgets = dialog.parts["widgets"]
        assert "quality_language" in widgets and "echoes" in widgets, widgets.keys()
        assert widgets["quality_language"].isChecked() is True
        assert "Avisos de estilo" in widgets["echoes"].text(), widgets["echoes"].text()
        assert {"echo", "crutch", "mente", "same-start", "long-sentence", "address", "units", "variant"} <= set(
            widgets["quality"]
        )

        # Apagar lengua y encender estilo pasa layers={"core", "style"} a convert.quality_report
        seen_layers = []
        real_report = convert.quality_report

        def spy(*args, **kwargs):
            seen_layers.append(kwargs.get("layers"))
            return real_report(*args, **kwargs)

        convert.quality_report = spy
        try:
            widgets["quality_language"].setChecked(False)
            widgets["echoes"].setChecked(True)
            dialog.parts["accept"]()
            after_kinds = {i.kind for i in window.quality_report()}
        finally:
            convert.quality_report = real_report

        assert seen_layers and seen_layers[-1] == frozenset({"core", "style"}), seen_layers
        assert "number" in after_kinds and "crutch" in after_kinds and "aver" not in after_kinds, after_kinds
        assert window.settings.get("quality_language") is False and window.settings.get("echoes") is True

        # El informe del proceso de trabajo (core+language) no se reutiliza con quality_language apagado
        book2 = convert.Book("Libro 2", "", b"", [B("heading", 1, "Cap 1"), B("p", 1, "Haber si llegas.")], [0])
        window.reports.clear()
        sentinel = [convert.Issue("aver", 1, 1, "Menor", "t", "p", "s")]
        window.show_book(book2, report=sentinel)
        assert window.reports.get(window.report_key()) is not sentinel
        assert "aver" not in {i.kind for i in window.quality_report()}

        # Al reabrir la ventana se recuerda quality_language=False
        settings_path = sidefiles.SETTINGS
    finally:
        convert.set_dictionary("")
        window.close()
    root2, again = visible_window(settings_path)
    try:
        assert again.quality_language_var.get() is False and again.echoes_var.get() is True
    finally:
        again.close()


def qtk_key(widget, name):
    """Pulsa una tecla (Escape, Return) en widget, como el teclado."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    QTest.keyClick(widget, getattr(Qt.Key, f"Key_{name}"))


def test_window_design_template_dialog_saves_applies_and_cancels():
    """«Diseñar plantilla…»: Cancelar no toca el libro; Aplicar lleva plantilla y letras a la revisión y al EPUB; las
    plantillas con nombre van a los ajustes y se vuelven a cargar; la muestra se escribe con o sin libro."""
    import json
    from unittest.mock import patch

    from lnc.ventana import app, template_designer
    from tests.helpers import epub_file

    root, window = visible_window()
    try:
        window.pdf = TMP / f"plantilla-{time_ns()}.pdf"
        window.pdf.write_bytes(make_novel().read_bytes())
        window.show_book(convert.Book("Libro", "", JPEG, [convert.Block("heading", 1, "Capítulo 1: Uno"),
                                                          convert.Block("p", 1, "Primer párrafo.")], [0]))
        dlg = window.design_template()
        dlg.set("ornament", "✦")
        dlg.cancel()
        assert window.template == {} and window.write_options()["template"] == {}

        dlg = window.design_template()
        for key, value in (("number", "Grande"), ("opening", "Capitular"), ("color", "#336699"),
                           ("heading_font", convert.HEADING_FONT_CHOICES[1]), ("font", "Bitter")):
            dlg.set(key, value)
        for book in (window.book, None):  # la muestra: el primer capítulo del libro, o una inventada
            out = TMP / f"muestra-{time_ns()}.epub"
            convert.write_epub(template_designer.sample_book(book), [(0, "Muestra")], out, **dlg.options())
            assert "h1 + p::first-letter" in epub_file(out, "OEBPS/style.css")
        with patch.object(app.qtk, "ask_line", return_value="Mi serie"):
            dlg.save_as()
        assert window.settings["design_templates"]["Mi serie"]["number"] == "Grande"
        dlg.accept()
        saved = json.loads(app._review_path(window.pdf).read_text(encoding="utf-8"))
        assert saved["template"] == {"number": "Grande", "opening": "Capitular", "color": "#336699"}, saved["template"]
        assert (saved["font"], saved["heading_font"]) == ("Bitter", convert.HEADING_FONT_CHOICES[1])
        assert window.write_options()["template"] == saved["template"]

        window.template = {}
        dlg = window.design_template()
        dlg.load_saved("Mi serie")
        assert dlg.template() == saved["template"] and dlg.state["font"] == "Bitter"
        dlg.cancel()
    finally:
        window.close()


def test_separator_subtitle_shows_novel_separator_icon_in_tree():
    """Al marcar un separador dibujado de la novela como «Sep. + Subtítulo» con «Icono del original» o «Imagen del
    original», la columna Título muestra el icono separador real (pixmap) en vez del glifo genérico, lo limpia al
    renombrar a mano o volver a Separador, lo restaura con Ctrl+Z y escribe el icono SVG en Contenido."""
    import zipfile
    from lnc.ventana import app
    from lnc.ventana.rows import SEP, SEP_SUB

    # Adorno dibujado sintético (rombo negro sobre fondo blanco) para que trace_svg genere un icono SVG real
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 48, 24), False)
    pix.clear_with(255)
    for y in range(4, 20):
        half = 12 - abs(y - 12)
        for x in range(24 - half, 24 + half):
            pix.set_pixel(x, y, (20, 20, 20))
    ornament = pix.tobytes("png")
    assert convert.trace_svg(ornament).startswith("<svg")

    root, window = visible_window()
    try:
        window.pdf = TMP / f"sep-icono-{time_ns()}.pdf"
        doc = pymupdf.open()
        add_page(doc, 1, [(72, 100, "Capitulo 1", 20, "helv")])
        doc.save(window.pdf)
        window.show_book(convert.Book("Novela", "Autor", JPEG, [
            convert.Block("heading", 1, "Capítulo 1"),
            convert.Block("p", 1, "Antes del adorno."),
            convert.Block("break", 1, "", image=ornament),
            convert.Block("p", 1, "Después del adorno."),
        ], [0]))
        window.style_var.set("Novela ligera")
        window.separator_var.set("Icono del original")
        root.update()

        # En Separador normal no lleva pixmap en Título
        assert window.tree.pixmap("2", "title") is None

        # Al pasar a «Sep. + Subtítulo», Título muestra el icono separador real de la novela
        window.set_kind("2", SEP_SUB)
        root.update()
        icon_pix = window.tree.pixmap("2", "title")
        assert icon_pix is not None and not icon_pix.isNull()

        # En «Contenido» del EPUB va el icono SVG de la novela y el manifiesto declara properties="svg"
        window.tree.selection_set(app.CONTENTS)
        window.show_contents()
        root.update()
        with zipfile.ZipFile(window.preview_path) as z:
            toc_html = z.read("OEBPS/contents.xhtml").decode("utf-8")
            opf = z.read("OEBPS/content.opf").decode("utf-8")
        assert '<svg class="brk-icono"' in toc_html, toc_html
        assert 'href="contents.xhtml" media-type="application/xhtml+xml" properties="svg"' in opf, opf

        # Cambiar a separador de texto quita el pixmap y actualiza el símbolo
        window.separator_var.set("* * *")
        root.update()
        assert window.tree.pixmap("2", "title") is None and window.tree.set("2", "title") == "* * *"

        # Volver a «Icono del original» recupera el icono separador de la novela
        window.separator_var.set("Icono del original")
        root.update()
        assert window.tree.pixmap("2", "title") is not None

        # Renombrar a mano quita el icono y muestra el texto personalizado; vaciarlo devuelve el icono
        window.edit_title("2")
        root.update()
        assert window.title_entry.text() == ""
        window.title_entry.setText("Escena del gremio")
        qtk_key(window.title_entry, "Return")
        root.update()
        assert window.tree.set("2", "title") == "Escena del gremio" and window.tree.pixmap("2", "title") is None

        # Deshacer devuelve el icono separador
        window.undo()
        root.update()
        assert window.tree.pixmap("2", "title") is not None

        # Volver a Separador quita el icono
        window.set_kind("2", SEP)
        root.update()
        assert window.tree.pixmap("2", "title") is None
    finally:
        window.close()


def test_window_design_gallery_shows_previews_and_applies_a_preset():
    """La tarjeta cambia la muestra y los controles; Aplicar guarda el diseño y sus letras en la revisión."""
    from io import BytesIO
    from unittest.mock import Mock, patch
    from zipfile import ZipFile

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QPushButton, QTabWidget, QWidget

    from lnc.editor import webview
    from lnc.ventana import app, template_designer
    from tests.helpers import wait_for

    root, window = visible_window()
    try:
        window.pdf = TMP / f"galería-{time_ns()}.pdf"
        window.pdf.write_bytes(make_novel().read_bytes())
        window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1: Uno"),
                                                         convert.Block("p", 1, "Primer párrafo.")], [0]))
        view = QWidget()
        view.show_file = Mock()
        with patch.object(webview, "available", return_value=True), patch.object(webview, "EpubView", return_value=view):
            dlg = window.design_template()
        tabs = dlg.win.findChild(QTabWidget)
        assert tabs.tabText(tabs.currentIndex()) == "Galería"
        assert set(dlg.gallery_cards) == set(convert.GALLERY)
        assert all(thumb.pixmap().isNull() for _, thumb, _ in dlg.gallery_cards.values())
        assert wait_for(lambda: all(not thumb.pixmap().isNull() for _, thumb, _ in dlg.gallery_cards.values()))
        assert all(card.rect().contains(thumb.geometry()) for card, thumb, _ in dlg.gallery_cards.values())
        assert wait_for(lambda: view.show_file.called)
        view.show_file.reset_mock()

        preset = convert.GALLERY["Pergamino"]
        card, _, _ = dlg.gallery_cards["Pergamino"]
        QTest.mouseClick(card, Qt.MouseButton.LeftButton)
        assert card.isChecked()
        assert dlg.template() == preset["template"]
        assert window.template == {}
        expected = {**convert.TEMPLATE_DEFAULTS, **preset["template"],
                    "font": preset["font"], "heading_font": preset["heading_font"]}
        assert {key: box.currentText() for key, box in dlg.boxes.items()} == {
            key: expected[key] for key in dlg.boxes}
        assert wait_for(lambda: view.show_file.called)
        with ZipFile(BytesIO(view.show_file.call_args.args[0])) as epub:
            assert convert.template_css(preset["template"]) in epub.read("OEBPS/style.css").decode()

        apply = next(button for button in dlg.win.findChildren(QPushButton) if button.text() == "Aplicar al libro")
        QTest.mouseClick(apply, Qt.MouseButton.LeftButton)
        saved = json.loads(app._review_path(window.pdf).read_text(encoding="utf-8"))
        assert saved["template"] == window.template == preset["template"]
        assert (saved["font"], saved["heading_font"]) == (preset["font"], preset["heading_font"])

        thumbnails = template_designer.gallery_thumbnail.cache_info().misses
        dlg = window.design_template()
        assert wait_for(lambda: all(not thumb.pixmap().isNull() for _, thumb, _ in dlg.gallery_cards.values()))
        assert template_designer.gallery_thumbnail.cache_info().misses == thumbnails
        dlg.cancel()
    finally:
        window.close()


def test_options_reset_leaves_the_profile_that_matches():
    """«Restablecer» una página que cambia algo del perfil dejaba «E-reader de tinta gris» con los grises apagados."""
    from unittest.mock import patch

    root, window = versioned_window()
    try:
        dialog = window.open_options("Ilustraciones")
        name = next(n for n, fixed in dialog.profiles.items() if fixed.get("gray"))
        dialog.put("profile", name)
        with patch("lnc.qt.qtk.messagebox.askyesno", return_value=True):
            dialog.reset_page()
        after = window.gray_var.get(), window.profile_var.get()
        dialog.cancel()
    finally:
        window.close()
    assert after == (False, "Personalizado"), after


def test_home_shows_a_folder_of_chapters():
    """Una carpeta de capítulos se abre como libro, pero en el inicio salía «No se encuentra»."""
    from PySide6.QtWidgets import QLabel

    folder = TMP / f"Novela web {time_ns()}"
    folder.mkdir()
    (folder / "1.txt").write_text("Capítulo 1\n\nHola.", "utf-8")
    settings = TMP / f"ajustes-carpeta-{time_ns()}.json"
    settings.write_text(json.dumps({"recent": [str(folder)]}), "utf-8")
    root, window = visible_window(settings)
    try:
        root.update()
        texts = [label.text() for label in window.root.findChildren(QLabel)]
    finally:
        window.close()
    assert any(folder.name in t for t in texts) and not any("No se encuentra" in t for t in texts), texts


def test_window_options_opencode():
    """Descubre un modelo gratuito sin pedir clave y prueba con una frase ajena al libro."""
    from unittest.mock import patch
    from tests.helpers import wait_for
    from lnc.motor import translate
    root, window = versioned_window()
    try:
        parts = window.open_options("Traducción").parts
        engine = parts["engine"]
        engine.setCurrentText("OpenCode (gratuitos)")
        engine.activated.emit(engine.currentIndex())
        root.update()
        assert parts["probe"].isVisible() and not parts["key"].isVisible()
        with patch.object(translate, "models", return_value=["opencode/demo-free", "opencode/second-free"]):
            parts["models"]()
            assert wait_for(lambda: parts["model"].currentText() == "opencode/demo-free")
        with patch.object(translate, "translate", return_value=["La luna brilla."]) as ask:
            parts["probe"].click()
            assert wait_for(lambda: "Conexión correcta" in parts["status"].text())
            ask.assert_called_once_with("OpenCode (gratuitos)", ["The moon shines."], "en", "es", model="opencode/demo-free",
                                        api_key="", base="")
        parts["accept"]()
        assert window.settings["translate"]["models"]["OpenCode (gratuitos)"] == "opencode/demo-free"
        from lnc.util import sidefiles
        settings = sidefiles.SETTINGS
        window.close()
        root, window = visible_window(settings)
        parts = window.open_options("Traducción").parts
        box = parts["model"]
        assert box.currentText() == "opencode/demo-free" and "Gratis · Activo" in parts["detail"].text()
        assert box.itemText(1) == "opencode/second-free" and "Sin probar" in box.itemData(1)
        with patch.object(translate, "models", side_effect=AssertionError), patch.object(translate, "translate", side_effect=AssertionError):
            parts["only"].click()
            assert box.count() == 1 and box.currentText() == "opencode/demo-free"
            parts["only"].click()
            assert box.itemText(1) == "opencode/second-free"
        with patch.object(translate, "models", side_effect=translate.TranslateError("Sin conexión")):
            parts["models"]()
            assert wait_for(lambda: "Sin conexión" in parts["status"].text())
            assert box.itemText(1) == "opencode/second-free"
        engine = parts["engine"]
        engine.setCurrentText("OpenRouter")
        engine.activated.emit(engine.currentIndex())
        parts["key"].setText("clave-ficticia")
        with patch.object(translate, "models", return_value=["otro:free", "otro"]):
            parts["models"]()
            assert wait_for(lambda: box.findText("otro:free") >= 0)
        assert "Gratis" in box.itemData(box.findText("otro:free"))
        assert box.findText("opencode/second-free") == -1
        parts["only"].click()
        assert box.count() == 0 and "Sin coincidencias" in parts["detail"].text()
        parts["only"].click()
        parts["key"].setText("otra-clave")
        assert box.findText("otro:free") == -1
        engine.setCurrentText("OpenCode (gratuitos)")
        engine.activated.emit(engine.currentIndex())
        assert box.itemText(1) == "opencode/second-free"
    finally:
        window.close()


def test_free_active_filter_keeps_only_confirmed_matches():
    """Un modelo de pago que responde y uno gratis sin cuota quedan fuera. Filtrar no cambia la selección."""
    root, window = visible_window()
    try:
        name = "OpenRouter"
        window.settings["translate"] = {"engine": name, "models": {name: "premium"},
            "catalogs": {name: {"ids": ["premium", "ok:free", "limit:free", "new:free"],
                                "rates": {"premium": "De pago"},
                                "checks": {"premium": "Activo · ayer", "ok:free": "Activo · ayer", "limit:free": "Sin cuota · hoy"}}}}
        parts = window.open_options("Traducción").parts
        box = parts["model"]
        parts["only"].click()
        assert box.count() == 1 and box.itemText(0) == "ok:free" and box.currentIndex() == -1
        parts["only"].click()
        assert box.currentText() == "premium"
        parts["only"].click()
        box.setCurrentIndex(0)
        box.activated.emit(0)
        parts["accept"]()
        assert window.settings["translate"]["models"][name] == "ok:free"
        root.update()
        parts = window.open_options("Traducción").parts
        assert parts["only"].isChecked() and parts["model"].count() == 1 and parts["model"].currentText() == "ok:free"
    finally:
        window.close()


def test_probe_all_free_models():
    """Con filtro activo descubre los gratuitos aún sin probar. Una falta de cuota deja pendientes los demás."""
    from unittest.mock import patch
    from tests.helpers import wait_for
    from lnc.motor import translate
    from lnc.motor.translate.transport import failure
    root, window = visible_window()
    try:
        name = "OpenCode (gratuitos)"
        last = "opencode/d-free"
        window.settings["translate"] = {"engine": name, "free_active": {name: True},
                                        "catalogs": {name: {"ids": [last], "checks": {last: "Activo · ayer"}}}}
        parts = window.open_options("Traducción").parts
        box, button = parts["model"], parts["batch"]
        offered = ["opencode/paid", "opencode/a-free", "opencode/b-free", "opencode/c-free", "opencode/d-free"]
        import time
        quota = failure("Sin cuota", "cuota", 429)
        quota.retry_at = time.time() + 4080
        responses = [failure("No disponible", "modelo"), ["La luna brilla."], quota]
        with patch.object(translate, "models", return_value=offered), patch.object(translate, "translate", side_effect=responses) as ask:
            button.click()
            assert wait_for(lambda: "Sin cuota" in parts["status"].text()), parts["status"].text()
            assert [call.kwargs["model"] for call in ask.call_args_list] == offered[1:4]
            assert all(call.args[1] == ["The moon shines."] for call in ask.call_args_list)
        assert box.count() == 1 and box.itemText(0) == offered[2]
        assert "Probados: 3 de 4. Activos: 1" in parts["status"].text()
        parts["only"].click()
        assert "Pendiente" in box.itemData(4) and "ayer" in box.itemData(4)
        assert "Pendientes: 1" in parts["status"].text()
        button.click()
        assert not button.timer.isActive() and "a partir" in parts["status"].text()
        parts["accept"]()
        assert "Activo" in window.settings["translate"]["catalogs"][name]["checks"][offered[2]]
    finally:
        window.close()


def test_cancel_free_model_probes():
    """Al cancelar se guarda la primera respuesta y no se envía otra frase."""
    from unittest.mock import patch
    from tests.helpers import wait_for
    from lnc.motor import translate
    root, window = visible_window()
    try:
        name = "OpenCode (gratuitos)"
        window.settings["translate"] = {"engine": name}
        parts = window.open_options("Traducción").parts
        button, box = parts["batch"], parts["model"]
        with patch.object(translate, "models", return_value=["opencode/a-free", "opencode/b-free"]), \
                patch.object(translate, "translate", return_value=["La luna brilla."]) as ask:
            button.click()
            assert wait_for(lambda: "Activo" in (box.itemData(0) or ""))
            button.click()
            assert wait_for(lambda: "canceladas" in parts["status"].text())
            assert ask.call_count == 1 and "Sin probar" in box.itemData(1)
            assert parts["engine"].isEnabled()
    finally:
        window.close()


def test_openrouter_rate_limit_during_model_checks():
    """Un 429 de una ruta permite probar otra. El tope diario o dos 429 ambiguos pausan la ronda."""
    import io
    import queue
    import threading
    import urllib.error
    from unittest.mock import patch
    from lnc.motor import translate
    from lnc.ventana.model_catalog import _check_free

    def limited(message, headers=None):
        return urllib.error.HTTPError("https://example.org", 429, "", headers or {}, io.BytesIO(message.encode()))

    def check(replies):
        events, stop = queue.Queue(), threading.Event()
        with patch.object(translate, "models", return_value=["one:free", "two:free", "three:free"]), \
                patch.object(translate.transport, "_post", side_effect=replies) as post, patch.object(stop, "wait", return_value=False):
            _check_free("OpenRouter", "dummy", "", events, stop, ["two:free"])
        assert post.call_args_list[0].args[2]["model"] == "two:free"
        return list(events.queue)

    good = {"choices": [{"message": {"content": '{"1":"La luna brilla."}'}}]}
    events = check([{"choices": [{"finish_reason": "content_filter", "message": {"content": ""}}]}, good, good])
    assert [k for k, _ in events].count("start") == 1 and "políticas" in events[-1][1]
    events = check([limited("temporarily rate-limited upstream"), good, good])
    assert [value[1] is None for kind, value in events if kind == "check"] == [False, True, True]
    events = check([limited("free-models-per-day", {"Retry-After": "3600"})])
    assert [k for k, _ in events] == ["list", "start", "check", "pause", "end"]
    events = check([limited("429"), limited("429")])
    assert [k for k, _ in events].count("start") == 2 and events[-2][0] == "pause"


def test_options_cli_accounts():
    """Los motores de la cuenta local no piden clave ni ofrecen pruebas gratuitas en masa."""
    root, window = visible_window()
    try:
        parts = window.open_options("Traducción").parts
        for name in ("Antigravity (CLI)", "Claude Code (CLI)", "Codex (CLI)"):
            parts["engine"].setCurrentText(name)
            parts["engine"].activated.emit(parts["engine"].currentIndex())
            root.update()
            assert parts["model"].currentText() == "Predeterminado"
            assert "Según tu plan" in parts["detail"].text()
            assert parts["probe"].isVisible()
            assert not any(parts[k].isVisible() for k in ("key", "only", "batch"))
        parts["accept"]()
        assert window.settings["translate"]["engine"] == "Codex (CLI)"
    finally:
        window.close()
