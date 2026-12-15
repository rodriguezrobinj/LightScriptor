"""Pruebas de la ventana no modal de CSS (como los demás archivos del explorador) y su vista previa en vivo."""

import zipfile
from lnc.motor import convert
from tests.helpers import make_novel, sigil_epub, visible_window

TMP = None


def _epub_with_two_css(path):
    """Copia el EPUB de Sigil añadiendo una segunda hoja de estilo OEBPS/Styles/extra.css."""
    base = sigil_epub(TMP / f"base-{path.name}")
    with zipfile.ZipFile(base) as src, zipfile.ZipFile(path, "w") as out:
        for info in src.infolist():
            data = src.read(info)
            if info.filename == "OEBPS/content.opf":
                data = data.replace(
                    b"</manifest>",
                    b'<item id="extra_css" href="Styles/extra.css" media-type="text/css"/></manifest>',
                )
            out.writestr(info, data)
        out.writestr("OEBPS/Styles/extra.css", "p.extra { font-style: italic; }\n")
    return path


def test_css_panel_own_window_live_preview_cancel_and_save():
    """Un .css del explorador se edita en su propia ventana no modal (no en el divisor del editor), en una sola
    área; cambios válidos se aplican provisionalmente tras el temporizador (sin guardar revisión) y redibujan EPUB y
    Hoja web; errores no se aplican; Cancelar y la ✕ (descartando) restauran css_overrides y redibujan; Guardar
    persiste y guarda la revisión."""
    from lnc.editor import editor
    from lnc.ventana import app

    src = sigil_epub(TMP / "Sigil css panel.epub")
    root, window = visible_window()
    window.pdf = src
    window.show_book(convert.analyze(src))
    k = window.book.candidates[2]
    window.tree.selection_set(str(k))
    ed = app.TextEditor(window, str(k), *window.section_bounds(k))
    try:
        ed.toggle_files()
        dialogs_before = [w for w in ed.win.findChildren(app.Dialog) if w.isVisible()]
        ed.show_file("OEBPS/Styles/style.css")
        root.update()
        dialogs_after = [w for w in ed.win.findChildren(app.Dialog) if w.isVisible()]
        panel = ed.css_panel
        parts = panel.parts

        # Su ventana, no modal: fuera del divisor del editor, que sigue con la hoja y el panel lateral
        assert ed.css_window.isVisible() and ed.css_window.isAncestorOf(panel)
        assert ed.split.indexOf(panel) == -1 and ed.split.count() == 4
        assert not ed.css_window.isModal() and ed.sheet.isVisibleTo(ed.win)
        assert len(dialogs_after) == len(dialogs_before) + 1
        assert isinstance(parts["code"], editor.CssEdit) and "reference" not in parts
        assert "OEBPS/Styles/style.css" in parts["header"].text() and "·" in parts["header"].text()
        assert "CSS válido" in parts["status"].text()

        # Espía redibujos y guardado de revisión
        calls = {"draw_web": 0, "reload_web": 0, "save_review": 0, "update_preview": 0}
        orig_draw = ed.draw_web
        orig_reload = ed.reload_web_for_css
        orig_shown = ed.web_shown
        orig_save_review = window.save_review
        orig_update_preview = window.update_preview
        ed.web_shown = lambda: True
        ed.draw_web = lambda *a, **kw: calls.__setitem__("draw_web", calls["draw_web"] + 1)
        ed.reload_web_for_css = lambda: calls.__setitem__("reload_web", calls["reload_web"] + 1)
        window.save_review = lambda *a, **kw: calls.__setitem__("save_review", calls["save_review"] + 1)
        window.update_preview = lambda *a, **kw: calls.__setitem__("update_preview", calls["update_preview"] + 1)
        try:
            # CSS con error: el temporizador NO aplica ni redibuja
            orig_text = parts["code"].toPlainText()
            parts["code"].setPlainText(orig_text + "\n.roto {\n  color red\n}\n")
            applied_bad = parts["preview"]()
            assert not applied_bad
            assert "OEBPS/Styles/style.css" not in window.book.css_overrides
            assert calls["draw_web"] == 0 and calls["reload_web"] == 0

            # CSS válido: el temporizador aplica provisionalmente sin save_review y redibuja EPUB y Hoja web
            provisional = orig_text + "\n.en-vivo { color: green; }\n"
            parts["code"].setPlainText(provisional)
            applied_ok = parts["preview"]()
            assert applied_ok
            assert window.book.css_overrides.get("OEBPS/Styles/style.css") == provisional
            assert calls["save_review"] == 0
            assert calls["draw_web"] == 1 and calls["reload_web"] == 1
            # Otra acción que guarde la revisión ahora no lleva al disco el CSS sin guardar
            assert "OEBPS/Styles/style.css" not in window.review_state()["css_overrides"]

            # Cancelar restaura css_overrides (lo quita porque no existía al abrir) y redibuja
            parts["cancel"].click()
            assert panel.isHidden() and not ed.css_window.isVisible()
            assert "OEBPS/Styles/style.css" not in window.book.css_overrides
            assert calls["draw_web"] == 2 and calls["reload_web"] == 2
            assert calls["save_review"] == 0

            # Con un override previo, ✕ restaura exactamente el valor anterior
            window.book.css_overrides["OEBPS/Styles/style.css"] = orig_text + "\n.previo { color: blue; }\n"
            ed.show_file("OEBPS/Styles/style.css")
            parts = panel.parts
            parts["code"].setPlainText(orig_text + "\n.temporal { color: red; }\n")
            assert parts["preview"]()
            assert ".temporal" in window.book.css_overrides["OEBPS/Styles/style.css"]
            assert ".previo" in window.review_state()["css_overrides"]["OEBPS/Styles/style.css"]
            asked, ask = [], app.messagebox.askyesnocancel
            app.messagebox.askyesnocancel = lambda title, msg, **kw: asked.append(msg) or False  # «No»: descarta
            try:
                ed.css_window.close()
            finally:
                app.messagebox.askyesnocancel = ask
            assert panel.isHidden() and not ed.css_window.isVisible() and len(asked) == 1, asked
            assert ".previo" in window.book.css_overrides["OEBPS/Styles/style.css"]
            assert ".temporal" not in window.book.css_overrides["OEBPS/Styles/style.css"]

            # Guardar persiste, guarda la revisión y actualiza clases y vista previa
            ed.show_file("OEBPS/Styles/style.css")
            parts = panel.parts
            final_css = orig_text + "\n.guardada { color: purple; }\n"
            parts["code"].setPlainText(final_css)
            parts["save"].click()
            assert panel.isHidden()
            assert window.book.css_overrides["OEBPS/Styles/style.css"] == final_css
            assert calls["save_review"] == 1
            assert calls["update_preview"] == 1
            assert "guardada" in ed.code.classes
        finally:
            ed.draw_web = orig_draw
            ed.reload_web_for_css = orig_reload
            ed.web_shown = orig_shown
            window.save_review = orig_save_review
            window.update_preview = orig_update_preview
    finally:
        ed.win.done(0)
        window.close()


def test_css_panel_prompts_on_file_switch_and_editor_close():
    """Cambiar a otro .css o cerrar el editor con cambios sin guardar pregunta (askyesnocancel)."""
    from lnc.ventana import app

    src = _epub_with_two_css(TMP / "Sigil dos css.epub")
    root, window = visible_window()
    window.pdf = src
    window.show_book(convert.analyze(src))
    k = window.book.candidates[2]
    window.tree.selection_set(str(k))
    ed = app.TextEditor(window, str(k), *window.section_bounds(k))
    orig_ask = app.messagebox.askyesnocancel
    asked = []
    answer = [None]
    app.messagebox.askyesnocancel = lambda title, msg, **kw: asked.append(msg) or answer[0]
    try:
        ed.toggle_files()
        ed.show_file("OEBPS/Styles/style.css")
        orig_style = ed.css_panel.parts["code"].toPlainText()
        ed.css_panel.parts["code"].setPlainText(orig_style + "\n.uno { color: red; }\n")
        ed.css_panel.parts["preview"]()

        # 1) Cambiar a otro .css y pulsar Cancelar (None): se queda en style.css
        answer[0] = None
        ed.show_file("OEBPS/Styles/extra.css")
        assert len(asked) == 1 and "style.css" in asked[-1], asked
        assert ed._css_path == "OEBPS/Styles/style.css"
        assert ".uno" in ed.css_panel.parts["code"].toPlainText()

        # 2) Cambiar a otro .css y pulsar No (False): descarta cambios de style.css y abre extra.css
        answer[0] = False
        ed.show_file("OEBPS/Styles/extra.css")
        assert len(asked) == 2 and "style.css" in asked[-1], asked
        assert ed._css_path == "OEBPS/Styles/extra.css"
        assert "OEBPS/Styles/style.css" not in window.book.css_overrides

        # 3) Editar extra.css, cambiar a style.css y pulsar Sí (True): guarda extra.css y abre style.css
        orig_extra = ed.css_panel.parts["code"].toPlainText()
        ed.css_panel.parts["code"].setPlainText(orig_extra + "\n.dos { color: navy; }\n")
        answer[0] = True
        ed.show_file("OEBPS/Styles/style.css")
        assert len(asked) == 3 and "extra.css" in asked[-1], asked
        assert ed._css_path == "OEBPS/Styles/style.css"
        assert ".dos" in window.book.css_overrides.get("OEBPS/Styles/extra.css", "")

        # 4) Cerrar el editor con cambios sin guardar en el panel: Cancelar mantiene abierto; No descarta y cierra
        ed.css_panel.parts["code"].setPlainText(orig_style + "\n.sin-guardar { color: teal; }\n")
        ed.css_panel.parts["preview"]()
        answer[0] = None
        ed.cancel()
        assert len(asked) == 4 and "style.css" in asked[-1], asked
        assert ed.win.isVisible()

        answer[0] = False
        ed.cancel()
        assert len(asked) == 5
        assert not ed.win.isVisible()
        assert "OEBPS/Styles/style.css" not in window.book.css_overrides
    finally:
        app.messagebox.askyesnocancel = orig_ask
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_css_panel_reload_flushes_active_websheet_before_loading():
    """Si la hoja web está activa (web_on), recargarla por vista previa de CSS hace flush_web antes de load_web."""
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    k = window.book.candidates[0]
    window.tree.selection_set(str(k))
    ed = app.TextEditor(window, str(k), *window.section_bounds(k))
    try:
        events = []

        class FakeWeb:
            loaded = True

        ed.web = FakeWeb()
        ed.web_on = True
        ed.web_tab = lambda: True
        ed.css_panel_focused = lambda: False
        ed.flush_web = lambda then: (events.append("flush"), then())
        ed.load_web = lambda active=True: events.append(("load", active))
        ed.reload_web_for_css()
        assert events == ["flush", ("load", True)], events
    finally:
        ed.web = None
        ed.web_on = False
        ed.win.done(0)
        window.close()


def test_window_indent_button_shows_and_toggles_the_real_indent():
    """«Sangría» (Formato) marcada si el párrafo del cursor sale con sangría en el EPUB: por defecto ninguno la lleva.
    Un clic hace lo contrario de lo que se ve y el segundo vuelve a lo del libro (sin style). La hoja la dibuja igual.
    «Sangría en todos» está en «Diseño», no al lado, y la pone en todos menos en el título."""
    from tests.helpers import editor_book, editor_dump

    root, window = visible_window()
    editor_book(window)
    ed = window.edit_text()
    root.update()
    sheet = ed.sheet

    def at(n):
        cursor = sheet.textCursor()
        cursor.setPosition(sheet.document().findBlockByNumber(n).position())
        sheet.setTextCursor(cursor)
        ed.update_tools()
        return ed.indent_btn.isChecked()

    def click(n):
        at(n)
        ed.indent_btn.click()
        root.update()
        return editor_dump(ed).split("\n\n")[n], ed.indent_btn.isChecked()

    def drawn():
        return [sheet.document().findBlockByNumber(n).blockFormat().textIndent() > 0 for n in range(3)]

    states, shown = (at(0), at(1), at(2)), drawn()
    first = click(1), click(1)
    second = click(2), click(2)
    sheet.undo()
    undone = editor_dump(ed).split("\n\n")[2], drawn()[2]
    ed.indent_all_box.click()
    everywhere, shown_all = at(1), drawn()
    sheet.textCursor().insertText("x")
    sheet.undo()
    kept = drawn()
    in_design = ed.indent_all_box.parentWidget() is not ed.indent_btn.parentWidget()
    ed.win.done(0)
    window.close()
    assert states == (False, False, False), states
    assert first == (('<p style="text-indent: 1.5em">Uno del 1.', True), ("Uno del 1.", False)), first
    assert second == (('<p style="text-indent: 1.5em">Dos del 1.', True), ("Dos del 1.", False)), second
    assert everywhere and in_design
    assert shown == [False, False, False] and shown_all == [False, True, True] == kept, (shown, shown_all, kept)
    assert undone == ('<p style="text-indent: 1.5em">Dos del 1.', True), undone


def test_indent_all_box_is_a_book_option_saved_in_the_review():
    """«Sangría en todos» de la cinta (Formato → Sangría y saltos): opción del libro, no del párrafo. Marcada va a
    write_epub y a la revisión, y otro editor la enseña marcada; la hoja no cambia. Un EPUB de entrada conserva su
    CSS: la casilla no se puede usar."""
    import json
    from lnc.ventana import app
    from lnc.util import sidefiles
    from tests.helpers import editor_book, editor_dump

    root, window = visible_window()
    editor_book(window)
    ed = window.edit_text()
    root.update()
    lines = editor_dump(ed)
    assert ed.indent_all_box.isEnabled() and not ed.indent_all_box.isChecked()
    ed.indent_all_box.click()
    saved = json.loads(sidefiles.path(window.pdf, ".lnepub.json").read_text(encoding="utf-8"))
    assert window.indent_all_var.get() and window.write_options()["indent_all"] and saved["indent_all"], saved
    assert editor_dump(ed) == lines
    assert ed.win.close()
    again = window.edit_text()
    root.update()
    assert again.indent_all_box.isChecked()
    assert again.win.close()
    src = sigil_epub(TMP / "Sigil sangria.epub")
    window.pdf = src
    window.show_book(convert.analyze(src))
    k = window.book.candidates[0]
    epub_editor = app.TextEditor(window, str(k), *window.section_bounds(k))
    assert not epub_editor.indent_all_box.isEnabled()
    assert epub_editor.win.close()
    window.close()


def _real_epub(window, name):
    """El EPUB que genera la ventana con el libro de ahora: {ruta: texto} de sus archivos de texto."""
    from lnc.ventana import app

    out = TMP / name
    chapters, removed, breaks = app._plan(window.book, window.rows())
    convert.write_epub(window.book, chapters, out, removed=removed, **window.write_options(breaks))
    with zipfile.ZipFile(out) as z:
        return {n: z.read(n).decode("utf-8") for n in z.namelist() if n.endswith((".xhtml", ".css", ".opf"))}


def test_css_window_shows_the_whole_css_of_a_pdf_book():
    """Con un PDF, la ventana de CSS enseña todo el CSS del libro en una sola área editable: lo añadido al final va
    detrás del de la app (que sigue cambiando con Estilo); cambiar o quitar una regla de la app guarda la hoja
    entera, que el EPUB usa tal cual; «Restablecer» vuelve a la de la app."""
    from tests.helpers import editor_book

    root, window = visible_window()
    editor_book(window)
    ed = window.edit_text()
    root.update()
    try:
        ed.toggle_files()
        ed.show_file("OEBPS/style.css")
        parts = ed.css_panel.parts
        app_css = parts["code"].toPlainText()
        assert "line-height: 1.5" in app_css and "reference" not in parts, app_css[:200]
        parts["code"].setPlainText(app_css + "\n.extra { color: red; }\n")
        assert parts["preview"]()
        layered = window.book.css_overrides.get("OEBPS/style.css")
        whole = app_css.replace("line-height: 1.5", "line-height: 2")
        parts["code"].setPlainText(whole)
        parts["save"].click()
        saved = window.book.css_overrides.get("OEBPS/style.css", "")
        written = _real_epub(window, "css-entero.epub")["OEBPS/style.css"]
        ed.show_file("OEBPS/style.css")
        reopened = ed.css_panel.parts["code"].toPlainText()
        ed.css_panel.parts["reset"].click()
        reset_text = ed.css_panel.parts["code"].toPlainText()
        ed.css_panel.parts["save"].click()
        after_reset = "OEBPS/style.css" in window.book.css_overrides
    finally:
        ed.win.done(0)
        window.close()
    assert layered == "\n.extra { color: red; }\n", layered
    assert saved == convert.FULL_CSS + whole and written == whole, (saved[:80], written[:80])
    assert reopened == whole and reset_text == app_css and not after_reset


def test_file_window_edits_a_chapter_xhtml_into_the_sheet():
    """Un XHTML de capítulo del explorador se edita en su ventana (con su vista previa al lado si hay Chromium):
    «Guardar» pasa a la hoja solo lo cambiado (un párrafo cambiado, uno quitado y uno nuevo, el título intacto) y
    Ctrl+Z en la hoja lo deshace. El archivo se escribe desde la hoja: al volver a abrirlo, ya con lo cambiado, y
    se sigue editando."""
    from tests.helpers import editor_book, editor_dump

    root, window = visible_window()
    editor_book(window)
    window.tree.selection_set("0")
    ed = window.edit_text()
    root.update()
    try:
        ed.toggle_files()
        before = editor_dump(ed)
        path = next(p for p, k in ed.file_sections.items() if k == ed.current[0])
        ed.show_file(path)
        win = ed.file_view
        assert win.parts["chapter"] is not None and not win.parts["code"].isReadOnly()
        lines = win.parts["code"].code().split("\n")
        edited = []
        for line in lines:
            if "Uno del 1." in line:
                edited.append(line.replace("Uno del 1.", "Uno CAMBIADO."))
            elif "Dos del 1." in line:
                edited.append("<p>Nuevo <i>párrafo</i>.</p>")
            else:
                edited.append(line)
        win.parts["code"].setPlainText("\n".join(edited))
        assert win.parts["save"]()
        after = editor_dump(ed)
        again = ed.file_view  # la misma ventana, otra vez desde la hoja: con lo cambiado y editable
        reopened = (again is win and "Uno CAMBIADO." in again.parts["code"].code()
                    and not again.parts["code"].isReadOnly() and again.parts["chapter"] is not None)
        ed.file_view.close()
        ed.sheet.undo()
        undone = editor_dump(ed)
    finally:
        ed.win.done(0)
        window.close()
    assert after.split("\n\n") == ["# Capítulo 1", "Uno CAMBIADO.", "Nuevo <i>párrafo</i>."], after
    assert reopened
    assert undone == before, (undone, before)


def test_file_window_saves_a_generated_file_as_is_while_the_app_writes_the_same():
    """Un archivo que escribe la app (la portada) se edita en su ventana y va tal cual al EPUB; si la app pasa a
    escribir otra cosa en ese nombre (otro capítulo), se usa el suyo y no el editado; «Restablecer» lo quita."""
    from tests.helpers import editor_book

    root, window = visible_window()
    editor_book(window)
    ed = window.edit_text()
    root.update()
    try:
        ed.toggle_files()
        ed.show_file("OEBPS/cover.xhtml")
        win = ed.file_view
        assert win.parts["chapter"] is None
        text = win.parts["code"].code()
        win.parts["code"].setPlainText(text.replace("</body>", '<p class="extra">Hola</p></body>'))
        assert win.parts["save"]()
        overrides = window.book.css_overrides
        kept = '<p class="extra">Hola</p>' in _real_epub(window, "portada-editada.epub")["OEBPS/cover.xhtml"]
        base = overrides.get("OEBPS/cover.xhtml#base")
        overrides["OEBPS/cover.xhtml#base"] = "otra"  # la app escribe ya otra cosa ahí
        stale = '<p class="extra">' in _real_epub(window, "portada-vieja.epub")["OEBPS/cover.xhtml"]
        overrides["OEBPS/cover.xhtml#base"] = base
        ed.show_file("OEBPS/cover.xhtml")
        win = ed.file_view
        win.parts["reset"]()
        reset = win.parts["code"].code() == text
        assert win.parts["save"]()
        left = [k for k in overrides if k.startswith("OEBPS/cover.xhtml")]
    finally:
        ed.win.done(0)
        window.close()
    assert kept and base and not stale and reset and not left, (kept, base, stale, reset, left)


def test_file_window_edits_the_page_of_a_full_page_illustration():
    """La página de una ilustración a página completa (sec001-1.xhtml) no tiene líneas de la hoja: antes se abría
    solo para mirar. Ahora se edita como un archivo que escribe la app y va así al EPUB; guardar deja la ventana
    abierta en la misma línea, y cerrarla con cambios sin guardar pregunta."""
    import re
    import shiboken6
    from lnc.editor.texteditor import file_editor
    from tests.helpers import jpeg

    B = convert.Block
    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Antes."),
                                                     B("image", 2, image=jpeg(30, 40)), B("p", 2, "Después.")], [0]))
    window.full_page_var.set(True)
    window.tree.selection_set("0")
    ed = window.edit_text()
    root.update()
    asked, ask = [], file_editor.messagebox.askyesnocancel
    try:
        ed.toggle_files()
        with zipfile.ZipFile(ed.files_path) as z:
            page = next(n for n in z.namelist() if re.search(r"/sec\d{3}-\d+\.xhtml$", n))
        ed.show_file(page)
        win = ed.file_view
        code = win.parts["code"]
        editable = not code.isReadOnly()
        code.setPlainText(code.code().replace('<body class="pagina"', '<body class="pagina mia"'))
        code.goto_line(3)
        assert win.parts["save"]()
        kept = ed.file_view is win and win.isVisible() and code.textCursor().blockNumber() == 2
        exported = 'class="pagina mia"' in _real_epub(window, "pagina-ilustracion.epub")[page]
        code.setPlainText(code.code().replace("pagina mia", "pagina otra"))
        file_editor.messagebox.askyesnocancel = lambda *a, **k: asked.append(a) or None  # Cancelar: sigue abierta
        win.close()
        stays = win.isVisible()
        file_editor.messagebox.askyesnocancel = lambda *a, **k: asked.append(a) or False  # No: se cierra sin guardar
        win.close()
        closed = (not shiboken6.isValid(win) or not win.isVisible()) and "pagina mia" in window.book.css_overrides[page]
    finally:
        file_editor.messagebox.askyesnocancel = ask
        ed.win.done(0)
        window.close()
    assert editable and kept and exported, (editable, kept, exported)
    assert stays and closed and len(asked) == 2, (stays, closed, asked)


def test_file_window_edits_a_chapter_of_an_epub_book():
    """Con un EPUB de entrada, el XHTML del capítulo abierto también se edita en su ventana (antes solo se miraba):
    el código es el del archivo, con sus etiquetas (<em>, sus clases), y lo cambiado pasa a su línea de la hoja."""
    from lnc.ventana import app

    src = sigil_epub(TMP / "Sigil - Volumen 14 capitulo editable.epub")
    root, window = visible_window()
    window.pdf = src
    window.show_book(convert.analyze(src))
    k = window.book.candidates[2]
    window.tree.selection_set(str(k))
    ed = app.TextEditor(window, str(k), *window.section_bounds(k))
    try:
        ed.toggle_files()
        path = next(p for p in ed.file_sections if p.endswith("capitulo01.xhtml"))
        ed.show_file(path)
        win = ed.file_view
        code = win.parts["code"].code()
        editable = win.parts["chapter"] is not None and not win.parts["code"].isReadOnly()
        win.parts["code"].setPlainText(code.replace("Segundo párrafo &amp; más.", "Segundo párrafo cambiado.")
                                       .replace("<p>Tercero.</p>", "<p>Tercero.</p>\n<p>Nuevo aquí.</p>"))
        assert win.parts["save"]()
        lines = [x for xs in ed.sheet.all_lines() for x in xs]
    finally:
        ed.win.done(0)
        window.close()
    assert editable and "<em>leyendas</em>" in code, code
    assert "Segundo párrafo cambiado." in lines and lines[lines.index("Tercero.") + 1] == "Nuevo aquí.", lines
    assert lines[1].startswith('<p class="no-indent">Las <i>leyendas</i>'), lines
