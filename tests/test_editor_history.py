import json
import sys
import zipfile
from unittest import mock

import pymupdf
from lnc.motor import convert

from tests.helpers import (
    add_page, editor_book, editor_on, epub_file, epub_text, make_novel, stretched_times, time_ns, visible_window,
    visual_sheet, wait_for,
)

TMP = None


def _editor_snapshot(ed):
    """Estado de la sesión y de los controles después de mostrar la ventana."""
    from PySide6.QtWidgets import QAbstractButton, QAbstractSlider, QComboBox, QLineEdit, QTabBar, QWidget

    scalars = {name: value for name, value in vars(ed).items()
               if type(value) in (int, float, str, bool, type(None), tuple)
               # El reloj y la clave de la ventana reutilizable no son estado del capítulo.
               and name not in ("opened", "reuse_key")}
    anchors = {widget: name for name, widget in vars(ed).items() if isinstance(widget, QWidget)}
    widgets = {}
    for widget in ed.win.findChildren(QWidget):
        parent = widget
        while parent not in anchors:
            parent = parent.parentWidget()
        # Mover los botones de capítulo entre barras cambia su orden entre los hijos de Qt.
        key = anchors[parent], type(widget).__name__, widget.objectName()
        state = [widget.isVisible()]
        if isinstance(widget, QAbstractButton):
            state.append(widget.isChecked())
        if isinstance(widget, (QTabBar, QComboBox)):
            state.append(widget.currentIndex())
        if isinstance(widget, QAbstractSlider):
            state.append(widget.value())
        if isinstance(widget, QLineEdit):
            state.append(widget.text())
        widgets.setdefault(key, []).append(tuple(state))
    return scalars, widgets, ed.sheet.content()


def _assert_reopened_editor_parity(accept):
    from unittest.mock import patch
    from PySide6.QtGui import QTextCursor
    from lnc.editor import speech
    from lnc.editor.texteditor import TextEditor
    from lnc.qt.qtk import messagebox
    from lnc.util import sidefiles

    root, window = visible_window()
    editor_book(window)
    window.settings["speech_voice"] = "Microsoft Helena Desktop"
    window.tree.selection_set("0")
    ed = window.edit_text()
    try:
        root.update()
        win = ed.win
        tabs = ed.ribbon_tabs
        with patch.object(speech, "installed_voices", return_value=(("Microsoft Helena Desktop", "es-ES"),)):
            tabs.setCurrentIndex(next(n for n in range(tabs.count()) if tabs.tabText(n) == "Revisar"))
            assert wait_for(lambda: ed.voice_box.currentIndex() == 1, 3)
        ed.sheet.goto_source(1)
        ed.sheet.moveCursor(QTextCursor.MoveOperation.EndOfBlock)
        ed.sheet.insertPlainText(" Cambio de sesión.")
        ed.write_draft()
        draft = sidefiles.draft_path(window.pdf)
        assert draft.exists()
        ed.view_tabs.setCurrentIndex(1)
        assert ed.code.isVisible()
        ed.show_find_bar(True)
        ed.find_entry.setText("Uno")
        ed.replace_entry.setText("Dos")
        for box in (ed.whole_box, ed.case_box, ed.regex_box):
            box.setChecked(True)
        ed.step_section(1)
        assert ed.current == (3, 6)
        ed.set_side_zoom(175)
        ed.side_zoom.setValue(175)
        ed.scroll.verticalScrollBar().setValue(ed.scroll.verticalScrollBar().maximum())
        ed.text_zoom.setValue(130)
        ed.family_box.setCurrentIndex(0)
        ed.ribbon_tabs.setCurrentIndex(ed.ribbon_tabs.count() - 1)
        ed.pin_ribbon(False)
        ed.toggle_side()
        ed.arm_painter("locked")
        if accept:
            ed.save()
        else:
            ed.toggle_focus()
            assert ed.focused
            ask = messagebox.askyesno
            try:
                messagebox.askyesno = lambda *args, **kwargs: True
                ed.cancel()
            finally:
                messagebox.askyesno = ask
        assert ed.closed and not win.isVisible() and not draft.exists()
        assert ("Cambio de sesión." in window.book.blocks[1].html) == accept
        review = json.loads(sidefiles.path(window.pdf, ".lnepub.json").read_text(encoding="utf-8"))
        assert ("Cambio de sesión." in str(review["edits"])) == accept
        assert bool(window.editor_history) == accept

        window.tree.selection_set("6")
        reused = window.edit_text()
        assert reused is ed and reused.win is win
        layout_jobs = {"maximize", "center", "ribbon", "panel", "source"}
        assert wait_for(lambda: not layout_jobs.intersection(reused.pending), 3)
        reused_state = _editor_snapshot(reused)
        assert reused.tabs_row.indexOf(reused.chapter_btn) >= 0
        fresh = TextEditor(window, "6", *window.section_bounds(6))
        assert wait_for(lambda: not layout_jobs.intersection(fresh.pending), 3)
        fresh_state = _editor_snapshot(fresh)
        for name in sorted(reused_state[0].keys() | fresh_state[0].keys()):
            assert name in reused_state[0] and name in fresh_state[0], name
            assert reused_state[0][name] == fresh_state[0][name], (name, reused_state[0][name], fresh_state[0][name])
        for key in sorted(reused_state[1].keys() | fresh_state[1].keys()):
            assert key in reused_state[1] and key in fresh_state[1], key
            assert reused_state[1][key] == fresh_state[1][key], (key, reused_state[1][key], fresh_state[1][key])
        assert reused_state[2] == fresh_state[2]
        fresh.win.done(0)
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_editor_made_in_advance_opens_like_a_new_one():
    """La ventana hecha por partes en ratos libres, terminada o a medias, abre igual que una hecha al pedirla."""
    from unittest.mock import patch
    from lnc.editor.texteditor import TextEditor
    from lnc.ventana.app import editing

    root, window = visible_window()
    editor_book(window)
    window.tree.selection_set("0")
    calm = {"maximize", "center", "ribbon", "panel", "source"}
    try:
        fresh = TextEditor(window, "0", *window.section_bounds(0))
        assert wait_for(lambda: not calm.intersection(fresh.pending), 3)
        expected = _editor_snapshot(fresh)
        fresh.win.done(0)
        for parts in (2, 100):
            window.discard_spare_editor()
            with patch.object(editing.qtk, "after", lambda *_: None):  # sin reloj: las partes, aquí
                for _ in range(parts):
                    window.prepare_editor(window.book)
            made = window.spare_editor
            assert made is not None and bool(window.editor_steps) == (parts == 2) and window.text_editor is None
            ed = window.edit_text()
            assert ed is made and wait_for(lambda ed=ed: not calm.intersection(ed.pending), 3)
            found = _editor_snapshot(ed)
            for wanted, seen in zip(expected[:2], found[:2]):
                assert wanted.keys() == seen.keys(), wanted.keys() ^ seen.keys()
                assert not [(key, wanted[key], seen[key]) for key in wanted if wanted[key] != seen[key]]
            assert found[2] == expected[2]
            ed.win.done(0)
    finally:
        window.close()


def test_editor_reuses_window_with_a_fresh_session_after_accepting():
    _assert_reopened_editor_parity(accept=True)


def test_editor_reuses_window_with_a_fresh_session_after_canceling():
    _assert_reopened_editor_parity(accept=False)


def test_named_styles_update_all_paragraphs_and_export():
    from unittest.mock import patch
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialog, QPushButton, QTreeWidget
    from lnc.editor import editor, websheet

    root, window = visible_window()
    editor_book(window)
    window.tree.selection_set("0")
    ed = window.edit_text()
    out = TMP / "estilos-editor.epub"
    try:
        root.update()
        sheet = ed.sheet
        sheet.goto_source(1)
        sheet.set_paragraph_css("text-align", "right")
        with patch("lnc.qt.qtk.ask_line", return_value="Lectura íntima"):
            ed.new_named_style()
        key = "est-lectura-intima"
        assert sheet.paragraph_style() == key
        assert ed.named_styles()[0]["props"]["align"] == "right"
        assert ed.style.currentData() == key
        ed.step_section(1)
        sheet.goto_source(4)
        sheet.set_opening('<p class="otra">')
        ed.style.activated.emit(ed.style.findData(key))
        assert sheet.paragraph_style() == key
        assert ed.style_counts()[key] == 2

        ed.change_named_style(key, name="Lectura", props={"align": "center", "bold": True, "color": "#912345",
                                                         "font_size": 1.25, "space_before": 1, "indent": 1})
        assert ed.style.currentText() == "Lectura"
        for start in (0, 3):
            page = ed.pages[(start, start + 3)]
            block = page["doc"].firstBlock().next()
            assert editor.named_style_id(block.blockFormat().property(editor.OPENING)) == key
            assert block.blockFormat().alignment() == Qt.AlignmentFlag.AlignHCenter
            assert block.blockFormat().topMargin() > 0 and block.blockFormat().textIndent() > 0
            assert block.begin().fragment().charFormat().foreground().color().name() == "#912345"
            assert any(f.format.fontPointSize() == 1.25 * page["doc"].defaultFont().pointSizeF()
                       for f in block.layout().formats())
            assert f'est-lectura-intima">' in editor.dump(page["doc"])
            assert "<b>" not in editor.dump(page["doc"])
        assert ed.do("undo")
        assert ed.style.currentText() == "Lectura íntima"
        assert ed.sheet.textCursor().blockFormat().alignment() == Qt.AlignmentFlag.AlignRight
        assert ed.do("redo")
        assert ed.style.currentText() == "Lectura"

        files, _, _, _, _ = websheet.sources(window.book, *ed.current, sheet.dumped().split("\n\n"), {})
        assert b"p.est-lectura-intima, .est-lectura-intima" in files["lnc/estilo.css"]
        ed.save()
        convert.write_epub(window.book, [], out, contents=False)
        with zipfile.ZipFile(out) as z:
            assert "color: #912345" in z.read("OEBPS/style.css").decode()
            assert sum(z.read(n).count(b'est-lectura-intima"') for n in z.namelist() if n.endswith(".xhtml")) == 2
        assert not convert.check_epub(out), convert.check_epub(out)

        window.tree.selection_set("3")
        ed = window.edit_text()
        assert (0, 3) not in ed.pages

        def manage(dialog):
            tree = dialog.findChild(QTreeWidget)
            buttons = {w.text(): w for w in dialog.findChildren(QPushButton)}
            assert tree.topLevelItem(0).text(1) == "2"
            buttons["Renombrar…"].click()
            item = tree.topLevelItem(0)
            assert item.text(0) == "Lectura nocturna"
            assert item.data(0, Qt.ItemDataRole.UserRole) == key
            assert item.text(1) == "2"
            buttons["Borrar…"].click()
            assert tree.topLevelItemCount() == 0

        with (patch.object(QDialog, "exec", manage),
              patch("lnc.qt.qtk.ask_line", return_value="Lectura nocturna"),
              patch("lnc.qt.qtk.messagebox.askyesno", return_value=True)):
            ed.manage_named_styles()
        assert not ed.named_styles()
        assert all(key not in editor.dump(p["doc"]) for p in ed.pages.values())
        assert 'class="otra"' in ed.sheet.dumped()
        assert ed.do("undo")
        assert ed.style_counts()[key] == 2
        assert ed.do("redo")
        assert not ed.named_styles()
        ed.save()
        assert all(key not in block.opening for block in window.book.blocks)
    finally:
        if ed and not ed.closed:
            ed.win.done(0)
        window.close()


def test_named_styles_undo_anywhere_keep_imported_classes_and_failed_save():
    from unittest.mock import patch
    from lnc.editor import editor
    from lnc.util import sidefiles
    from lnc.ventana.app import review as app_review

    root, window = visible_window()
    editor_book(window)
    window.tree.selection_set("0")
    ed = window.edit_text()
    try:
        root.update()
        sheet = ed.sheet
        sheet.goto_source(1)
        sheet.set_opening('<p class="est-importado">')  # clase del EPUB de origen, no de la revisión
        sheet.set_paragraph_css("text-align", "right")
        with patch("lnc.qt.qtk.ask_line", return_value="Importado"):
            ed.new_named_style()
        key = sheet.paragraph_style()
        assert key.startswith("est-importado-"), key  # no toma el nombre de la clase de origen
        assert f'class="est-importado {key}"' in editor.dump(sheet.document())
        ed.step_section(1)
        sheet.goto_source(4)
        ed.style.activated.emit(ed.style.findData(key))
        ed.change_named_style(key, props={"align": "right", "color": "#912345"})
        # Ctrl+Z desde el otro capítulo deshace el paso entero: la definición y las dos hojas
        ed.step_section(-1)
        assert ed.do("undo")
        assert "color" not in ed.named_styles()[0]["props"]
        assert ed.do("redo")
        assert ed.named_styles()[0]["props"]["color"] == "#912345"

        ed.save()
        window.tree.selection_set("0")
        ed = window.edit_text()
        ed.delete_named_style(key)  # el estilo ya estaba en el libro al abrir el editor
        assert 'class="est-importado"' in editor.dump(ed.pages[(0, 3)]["doc"])
        ed.save()
        assert window.book.named_styles == []
        window.undo()  # Ctrl+Z en la ventana principal: vuelven los párrafos con su clase y la definición
        assert [s["id"] for s in window.book.named_styles] == [key]
        assert sum(key in b.opening for b in window.book.blocks) == 2

        window.tree.selection_set("0")
        ed = window.edit_text()
        ed.change_named_style(key, props={"bold": True})
        ed.write_draft()
        with (patch.object(app_review.ReviewMixin, "save_review", return_value=False),
              patch("lnc.qt.qtk.messagebox.showwarning") as warned):
            ed.save()
        assert warned.called and ed.closed
        assert window.book.named_styles[0]["props"] == {"bold": True}
        assert sidefiles.draft_path(window.pdf).exists()  # el borrador se queda hasta que se pueda guardar
    finally:
        if ed and not ed.closed:
            ed.win.done(0)
        window.close()


def test_named_styles_save_and_reopen_review():
    from unittest.mock import patch
    from lnc.editor import editor
    from lnc.util import sidefiles

    source = TMP / "persistencia-estilos.md"
    source.write_text("# Capítulo de prueba\n\nUn párrafo que conserva su estilo.\n\nEl siguiente queda normal.\n",
                      encoding="utf-8")
    key = "est-recuerdo"
    styles = [{"id": key, "name": "Recuerdo", "props": {"bold": True, "color": "#912345"}}]
    review = sidefiles.path(source, ".lnepub.json")
    _, window = visible_window()
    try:
        window.pdf = source
        window.show_book(convert.analyze(source))
        window.tree.selection_set("0")
        ed = window.edit_text()
        ed.sheet.goto_source(1)
        with patch("lnc.qt.qtk.ask_line", return_value="Recuerdo"):
            ed.new_named_style()
        ed.change_named_style(key, props=styles[0]["props"])
        assert window.save_review()
        assert json.loads(review.read_text(encoding="utf-8"))["named_styles"] == []
        ed.save()
        assert json.loads(review.read_text(encoding="utf-8"))["named_styles"] == styles
    finally:
        window.close()

    for extra in (0, 1):
        _, window = visible_window()
        try:
            window.pdf = source
            book = convert.analyze(source)
            if extra:
                book.blocks.insert(0, convert.Block("p", 1, "Un párrafo nuevo del análisis."))
                book.candidates = [k + extra for k in book.candidates]
            window.show_book(book)
            if extra:
                assert "trasladada" in window.status.text()
                assert json.loads(review.read_text(encoding="utf-8"))["named_styles"] == styles
            assert window.book.named_styles == styles
            assert window.book.blocks[1 + extra].opening == f'<p class="{key}">'
            window.tree.selection_set(str(extra))
            ed = window.edit_text()
            ed.sheet.goto_source(1 + extra)
            assert ed.style.currentData() == key
            assert f'<p class="{key}">' in editor.dump(ed.sheet.document())
            assert ed.sheet.currentCharFormat().foreground().color().name() == "#912345"
            ed.win.done(0)
        finally:
            window.close()


def test_named_styles_picker_and_capture_local_and_mono_fonts():
    """«Estilos con nombre» captura fuentes locales y monoespaciadas desde el párrafo, ofrece genéricas + OFL +
    fuentes del equipo en «Modificar estilo…», conserva fuentes de otro equipo y no captura la letra del body."""
    from unittest.mock import patch
    from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox
    from lnc.editor import editor
    from lnc.editor.texteditor.named_styles import _style_properties

    root, window = visible_window()
    editor_book(window)
    window.tree.selection_set("0")
    ed = window.edit_text()
    try:
        root.update()
        sheet = ed.sheet
        # 1. Párrafo monoespaciado (<code>) -> captura font_family="monospace" y limpia <code>
        sheet.goto_source(1)
        cursor = sheet.textCursor()
        cursor.select(cursor.SelectionType.BlockUnderCursor)
        sheet.setTextCursor(cursor)
        sheet.toggle_mono()
        with patch("lnc.qt.qtk.ask_line", return_value="Sistema"):
            ed.new_named_style()
        sys_style = next(s for s in ed.named_styles() if s["id"] == "est-sistema")
        assert sys_style["props"].get("font_family") == "monospace", sys_style
        assert "<code>" not in editor.dump(sheet.document())

        # 2. Párrafo con fuente local (<span style="font-family: …">) -> la captura y limpia el span
        sheet.goto_source(2)
        cursor = sheet.textCursor()
        cursor.select(cursor.SelectionType.BlockUnderCursor)
        sheet.setTextCursor(cursor)
        sheet.set_family("Mi Consola")
        with patch("lnc.qt.qtk.ask_line", return_value="Chat"):
            ed.new_named_style()
        chat_style = next(s for s in ed.named_styles() if s["id"] == "est-chat")
        assert chat_style["props"].get("font_family") == "Mi Consola", chat_style
        assert "font-family" not in editor.dump(sheet.document())

        # 3. «Modificar estilo…» lista genéricas, OFL y sistema, y conserva una fuente ausente de Qt
        seen_data = []

        def inspect_and_switch(dialog):
            font_box = dialog.findChildren(QComboBox)[0]
            seen_data.extend(font_box.itemData(i) for i in range(font_box.count()))
            assert font_box.currentData() == "Mi Consola"
            font_box.setCurrentIndex(font_box.findData("monospace"))
            dialog.findChild(QDialogButtonBox).accepted.emit()
            return QDialog.DialogCode.Accepted

        with patch.object(QDialog, "exec", inspect_and_switch):
            updated = _style_properties(ed.win, chat_style)
        assert updated is not None and updated.get("font_family") == "monospace", updated
        for expected in (None, "monospace", "sans-serif", "serif", "Literata", "Bitter",
                         "Liberation Serif", "Eagle Lake"):
            assert expected in seen_data, (expected, seen_data)
        for sys_fam in editor.system_families()[:3]:
            assert any(isinstance(v, str) and v.casefold() == sys_fam.casefold() for v in seen_data), (sys_fam, seen_data)

        # 4. En un EPUB con body { font-family: … }, un párrafo normal no graba la fuente del body en el estilo
        from lnc.motor import faithful
        body_epub = TMP / "body-font.epub"
        convert.write_epub(window.book, [(0, "Capítulo 1")], body_epub, font="Literata", contents=False)
        body_css = faithful.BookStyle(body_epub)
        assert "Literata" in body_css.props("body", {}).get("font-family", "")
        with patch.object(editor.formats, "CSS", body_css):
            sheet.goto_source(1)
            sheet.set_paragraph_style("Normal")
            ed.sheet._restyle(sheet.textCursor().block(), sheet.textCursor().blockFormat().property(editor.OPENING) or "", "<p>")
            body_props, _ = sheet.paragraph_style_source()
        assert not body_props.get("font_family"), body_props
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_editor_discards_spare_when_its_configuration_or_book_changes():
    import shiboken6
    from PySide6.QtCore import QCoreApplication, QEvent
    from lnc.editor.texteditor import TextEditor

    _, window = visible_window()
    editor_book(window)
    window.tree.selection_set("0")

    def closed_editor():
        ed = window.edit_text()
        assert ed.win.close()
        assert window.spare_editor is ed
        return ed

    def deleted(ed):
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not shiboken6.isValid(ed.win)

    try:
        direct = TextEditor(window, "0", *window.section_bounds(0))
        direct.win.done(0)
        assert window.spare_editor is None
        deleted(direct)

        original = closed_editor()
        window.apply_theme()
        assert window.spare_editor is original
        window.settings["editor_zoom"] = 150
        themed = closed_editor()
        assert themed is not original
        deleted(original)

        window.theme_var.set("Oscuro")
        window.apply_theme()
        assert window.spare_editor is None
        deleted(themed)
        previous_book = closed_editor()

        window.show_book(convert.Book("Otro libro", "", b"", [convert.Block("heading", 1, "Otro capítulo")], [0]))
        assert window.spare_editor is None
        deleted(previous_book)
        next_book = closed_editor()
        assert next_book is not previous_book
    finally:
        window.close()
    deleted(next_book)


def test_editor_discards_spare_when_saved_originals_appear():
    import shiboken6
    from PySide6.QtCore import QCoreApplication, QEvent
    from lnc.ventana.translation import storage

    _, window = visible_window()
    editor_book(window)
    pdf = window.pdf.with_name(f"originales-{time_ns()}.pdf")
    pdf.write_bytes(window.pdf.read_bytes())
    window.pdf = pdf
    try:
        first = window.edit_text()
        assert first.text_tab is None
        first.win.done(0)
        storage.path(pdf).write_text(json.dumps({"done": {"uno": {"source": "One.", "text": "Uno del 1."}}}),
                                     encoding="utf-8")
        reopened = window.edit_text()
        assert reopened is not first and reopened.text_tab is not None
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not shiboken6.isValid(first.win)
    finally:
        window.close()


def test_editor_reused_web_panel_ignores_responses_from_the_closed_session():
    from unittest.mock import patch
    from PySide6.QtCore import Signal
    from PySide6.QtWidgets import QScrollBar, QWidget
    from lnc.editor import webview

    class WebPane(QWidget):
        """Controles y respuestas pendientes de Chromium, sin iniciar su proceso."""
        ready, failed, died, moved = Signal(), Signal(), Signal(), Signal()
        menu_at, paged = Signal(object), Signal(int)
        clicked, picked, lined = Signal(str), Signal(int), Signal(int)

        def __init__(self, parent=None):
            super().__init__(parent)
            self.bar = QScrollBar()
            self.closing, self.loaded, self.initial_dump = False, False, None
            self.waiting = {}

        def page(self):
            return self

        def recovering(self):
            return False

        def load_sheet(self, files, path, text):
            self.loaded = True

        def stop(self):
            pass

        def fit(self):
            pass

    with (patch.object(webview, "available", return_value=True),
          patch.object(webview, "WebSheet", WebPane), patch.object(webview, "EpubView", WebPane)):
        _, window = visible_window()
        try:
            editor_book(window)
            window.settings["editor_side"] = "Hoja web"
            window.tree.selection_set("0")
            ed = window.edit_text()
            assert ed.web.loaded
            old_view = ed.web
            ed.set_side_zoom(175)
            old_view.waiting[1] = lambda text: ed.take_web(text)
            ed.win.done(0)

            window.tree.selection_set("3")
            reopened = window.edit_text()
            assert reopened is ed and reopened.web is not old_view
            assert reopened.web.loaded and not reopened.web_on
            assert old_view.closing and not old_view.waiting
            assert reopened.side_zoom.value() == 100
            assert "Uno del 2." in reopened.web_lines and "Uno del 1." not in reopened.web_lines
        finally:
            window.close()


def _navigation_editor():
    blocks = [("heading", "Capítulo uno"), ("p", "Párrafo A1."), ("break", "* * *"),
              ("p", "Párrafo A2."), ("p", "Párrafo A3."), ("heading", "Capítulo dos"),
              ("p", "Párrafo B1."), ("p", "Palabra exclusiva."), ("heading", "Capítulo tres"), ("p", "Final.")]
    return editor_on([convert.Block(kind, 1, text) for kind, text in blocks], [0, 5, 8])


def test_editor_navigation_history_restores_the_cursor_and_clears_forward():
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest

    root, window, ed = _navigation_editor()
    try:
        root.update()
        assert not ed.back_btn.isEnabled() and not ed.forward_btn.isEnabled()
        ed.sheet.goto_source(4)
        ed.sheet.moveCursor(QTextCursor.MoveOperation.Right)
        original_position = ed.sheet.textCursor().position()
        assert ed.sheet.paragraphs()[1] == 3
        ed.mark_changed()
        ed.pick_chapter(ed.chapter_list.item(2))
        assert ed.current == (5, 8) and ed.back_btn.isEnabled()
        ed.sheet.goto_source(6)
        second_position = ed.sheet.textCursor().position()
        QTest.keyClick(ed.sheet, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
        assert ed.current == (0, 5) and ed.sheet.textCursor().position() == original_position
        assert not ed.back_btn.isEnabled() and ed.forward_btn.isEnabled()
        QTest.keyClick(ed.sheet, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
        assert ed.current == (5, 8) and ed.sheet.textCursor().position() == second_position
        ed.toggle_focus()
        root.update()
        assert ed.status_row.indexOf(ed.forward_btn) + 1 == ed.status_row.indexOf(ed.chapter_btn)
        assert ed.back_btn.isVisible() and ed.forward_btn.isVisible()
        ed.back_btn.click()
        assert ed.current == (0, 5) and ed.forward_btn.isEnabled()
        assert ed.find_term("exclusiva") and ed.current == (5, 8)
        assert not ed.forward_btn.isEnabled()
        ed.toggle_focus()
        root.update()
        assert ed.tabs_row.indexOf(ed.forward_btn) + 1 == ed.tabs_row.indexOf(ed.chapter_btn)
        ed.open_section(8, 10)
        ed.sections = [section for section in ed.sections if section[1] != 5]
        ed.back_btn.click()
        assert ed.current == (0, 5) and ed.sheet.textCursor().position() == original_position
        assert not ed.back_btn.isEnabled()
    finally:
        ed.win.done(0)
        window.close()


def test_editor_navigation_history_ignores_replace_all():
    root, window, ed = _navigation_editor()
    try:
        ed.sheet.goto_source(4)
        ed.open_section(5, 8)
        ed.find_entry.setText("Párrafo A")
        ed.replace_entry.setText("Texto A")
        ed.replace_everywhere()
        assert ed.current == (5, 8) and ed.find_info.text() == "3 reemplazos"
        ed.step_navigation(-1)
        assert ed.sheet.textCursor().block().text() == "Texto A3."
        ed.find_entry.setText("Párrafo B")
        ed.replace_entry.setText("Texto")
        ed.replace_everywhere()
        assert ed.current == (0, 5) and ed.find_info.text() == "1 reemplazo"
        assert not ed.back_btn.isEnabled() and ed.forward_btn.isEnabled()
        ed.forward_btn.click()
        assert ed.current == (5, 8) and "Texto1." in ed.sheet.toPlainText()
    finally:
        ed.win.done(0)
        window.close()


def test_editor_goto_paragraph_uses_the_status_numbering():
    from unittest.mock import patch
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from lnc.qt import qtk

    root, window, ed = _navigation_editor()
    try:
        root.update()
        answers = iter(("2", "2:1", "3.1", "1:99"))
        with patch.object(qtk, "ask_line", side_effect=lambda *_: next(answers)):
            QTest.keyClick(ed.sheet, Qt.Key.Key_G, Qt.KeyboardModifier.ControlModifier)
            assert ed.sheet.textCursor().block().text() == "Párrafo A2."
            assert "párrafo 2 de 3" in ed.status.text()
            ed.goto_position()
            assert ed.current == (5, 8) and ed.sheet.textCursor().block().text() == "Párrafo B1."
            ed.goto_position()
            assert ed.current == (8, 10) and ed.sheet.textCursor().block().text() == "Final."
            ed.goto_position()
            assert ed.current == (8, 10) and ed.note.text() == "Párrafo fuera de rango"
        ed.step_navigation(-1)
        assert ed.current == (5, 8) and ed.sheet.textCursor().block().text() == "Párrafo B1."
        ed.step_navigation(-1)
        assert ed.current == (0, 5) and ed.sheet.textCursor().block().text() == "Párrafo A2."
        ed.step_navigation(-1)
        assert ed.sheet.textCursor().position() == 0 and not ed.back_btn.isEnabled()
    finally:
        ed.win.done(0)
        window.close()


def test_editor_goto_code_line_and_status_follow_html_and_css():
    from unittest.mock import patch
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    from lnc.qt import qtk
    from lnc.ventana import app
    from tests.helpers import sigil_epub

    root, window = visible_window()
    try:
        window.pdf = sigil_epub(TMP / "Líneas de código.epub")
        window.show_book(convert.analyze(window.pdf))
        start = window.book.candidates[2]
        ed = app.TextEditor(window, str(start), *window.section_bounds(start))
        root.update()
        ed.toggle_code()
        ed.code.goto_line(1)
        ed.code.moveCursor(QTextCursor.MoveOperation.Right)
        assert ed.status.text() == "Línea 1, columna 2"
        with patch.object(qtk, "ask_line", return_value="3"):
            QTest.keyClick(ed.code, Qt.Key.Key_G, Qt.KeyboardModifier.ControlModifier)
        assert ed.code.textCursor().blockNumber() == 2 and ed.status.text() == "Línea 3, columna 1"
        QTest.keyClick(ed.code, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
        assert ed.status.text() == "Línea 1, columna 2"
        QTest.keyClick(ed.code, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
        assert ed.status.text() == "Línea 3, columna 1"
        with patch.object(qtk, "ask_line", return_value="999"):
            ed.goto_position()
        assert ed.status.text() == "Línea 3, columna 1" and ed.note.text() == "Línea fuera de rango"
        assert ed.open_css_panel("OEBPS/Styles/style.css")
        root.update()
        css = ed._css_code
        css.setFocus()
        assert ed.css_panel_focused()
        css.goto_line(1)
        with patch.object(qtk, "ask_line", return_value="2"):
            QTest.keyClick(css, Qt.Key.Key_G, Qt.KeyboardModifier.ControlModifier)
        assert css.textCursor().blockNumber() == 1 and ed.status.text() == "Línea 2, columna 1"
        ed.win.activateWindow()  # el CSS va en su ventana: se vuelve a la del editor como con un clic
        ed.code.setFocus()
        root.update()
        assert ed.status.text() == "Línea 3, columna 1"
        ed.toggle_code()
        assert "párrafo" in ed.status.text()
        ed.toggle_focus()
        ed.back_btn.click()
        root.update()
        assert not ed.focused and ed.css_panel_focused()
        assert ed.status.text() == "Línea 1, columna 1"
    finally:
        if window.text_editor is not None:
            window.text_editor.win.done(0)
        window.close()


def test_editor_undo_of_the_whole_book():
    """Opciones → Editor → «Deshacer y rehacer»: «Todo el libro» deshace el último cambio en el capítulo que sea y lo
    abre (Ctrl+Z también); Rehacer vuelve por el mismo camino. «Por capítulo» (como antes) solo deshace el suyo."""
    from lnc.ventana import app
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    root, window = visible_window()
    editor_book(window)

    def write(ed, text):
        ed.sheet.moveCursor(QTextCursor.MoveOperation.End)
        ed.sheet.insertPlainText(text)
        root.update()

    def other(ed, k):  # al capítulo que empieza en el bloque k
        ed.open_section(*window.section_bounds(k))
        root.update()
    window.settings["editor_undo"] = "Por capítulo"
    ed = app.TextEditor(window, "0", *window.section_bounds(0))
    write(ed, " uno")
    other(ed, 3)
    by_chapter = ed.undo_btn.isEnabled()
    ed.win.done(0)
    window.settings["editor_undo"] = "Todo el libro"
    ed = app.TextEditor(window, "0", *window.section_bounds(0))
    try:
        write(ed, " uno")
        other(ed, 3)
        write(ed, " dos")
        other(ed, 6)
        ready = ed.undo_btn.isEnabled()
        QTest.keyClick(ed.sheet, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)  # deshace « dos», en el 2
        root.update()
        first = ed.current, "dos" in ed.sheet.toPlainText()
        ed.do("undo")  # deshace « uno», en el 1
        root.update()
        second = ed.current, "uno" in ed.sheet.toPlainText(), ed.undo_btn.isEnabled(), ed.redo_btn.isEnabled()
        ed.do("redo")
        ed.do("redo")
        root.update()
        again = ed.current, "dos" in ed.sheet.toPlainText(), ed.redo_btn.isEnabled()
    finally:
        ed.win.done(0)
        window.close()
    assert not by_chapter
    assert ready
    assert first == ((3, 6), False), first
    assert second == ((0, 3), False, False, True), second
    assert again == ((3, 6), True, False), again


def test_window_reviewer_comments():
    """Un comentario puesto con clic derecho en el editor: fondo amarillo, aviso «Comentario del revisor» en el
    informe, guardado en la revisión y no en el EPUB; sobrevive a reabrir y a editar un poco el párrafo; «Quitar
    comentario» lo borra."""
    from lnc.ventana import app
    from lnc.editor import texteditor

    original = texteditor.reviews._ask_note
    texteditor.reviews._ask_note = lambda parent, note: "Revisar con el traductor: ¿«Tino» o «Tiño»?"
    try:
        root, window = visible_window()
        window.pdf = make_novel()
        window.show_book(convert.analyze(window.pdf))
        window.tree.selection_set([i for i in window.tree.get_children() if window.tree.set(i, "inc") == app.ON][0])
        editor = window.edit_text()
        root.update()
        sheet = editor.sheet
        block = sheet.document().firstBlock().next()
        k = app.editor.source_of(block)
        menu = editor.mark_menu(sheet.cursorRect(texteditor.QTextCursor(block)).center())
        [add] = [a for a in menu.actions() if a.text() == "Comentario…"]
        title = editor.mark_menu(sheet.cursorRect(texteditor.QTextCursor(sheet.document().firstBlock())).center())
        on_title = [a.text() for a in title.actions() if "omentario" in a.text()]  # Re Zero: «Parte 1» fallaba
        add.trigger()
        marked = [s for s in sheet.extraSelections() if s.format.background().color().name() ==
                  app.theme.mark_colors(False)["comment"]]
        editor.save()
        report = [i for i in window.quality_report() if i.kind == "comment"]
        state = window.review_state()
        epub = TMP / "comentario.epub"
        chapters, removed, breaks = app._plan(window.book, window.rows())
        convert.write_epub(window.book, chapters, epub, removed=removed)
        in_epub = "traductor" in epub_text(epub)
        window.save_review()
        # El párrafo cambia un poco (otra edición): el comentario sigue con él
        b = window.book.blocks[k]
        window.book.blocks[k] = convert.Block(b.kind, b.page, b.html.replace("relleno", "Relleno", 1))
        kept = [i.block for i in window.comment_issues()]
        window.show_book(convert.analyze(window.pdf))  # reabrir: la revisión guardada trae el comentario
        reopened = [i.block for i in window.comment_issues()]
        window.remove_comment(window.comment_issues()[0])
        left = window.comments
        window.close()
    finally:
        texteditor.reviews._ask_note = original
    assert marked, "sin fondo amarillo en el párrafo comentado"
    assert on_title == [], on_title
    assert [(i.block, i.level, i.problem) for i in report] == [
        (k, "Revisar", "Revisar con el traductor: ¿«Tino» o «Tiño»?")], report
    assert state["comments"][0]["note"].startswith("Revisar con el traductor") and not in_epub, state["comments"]
    assert kept == [k] and reopened == [k], (kept, reopened, k)
    assert left == [], left


def test_window_editor_hidden_chapter_title():
    """Insertar → «Título oculto»: un capítulo nuevo antes del párrafo del cursor, en la lista y en el índice del
    EPUB, pero sin verse en su página. El párrafo de abajo queda como estaba (sin cambios) y Ctrl+Z lo quita. Con el
    cursor en el título del capítulo se oculta ese, sin otro capítulo vacío delante."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 2, "Dos.")], [0])
    sheet = editor.sheet
    before = sheet.content()
    sheet.setTextCursor(QTextCursor(sheet.document().firstBlock()))
    sheet.insert_hidden_title("Uno")
    own = sheet.content()
    sheet.undo()
    own_undone = sheet.content()
    sheet.setTextCursor(QTextCursor(sheet.document().findBlockByNumber(2)))
    sheet.insert_hidden_title("Contenido")
    changed = [b.text() for b in sheet.changed_blocks()]
    sheet.undo()
    undone = sheet.content()
    sheet.redo()
    editor.save()
    root.update()
    rows = [(window.tree.set(i, "title"), window.tree.set(i, "inc")) for i in window.tree.get_children()]
    epub = TMP / "titulo-oculto.epub"
    chapters, removed, _ = app._plan(window.book, window.rows())
    convert.write_epub(window.book, chapters, epub, removed=removed)
    window.close()
    names = zipfile.ZipFile(epub).namelist()
    second = next(epub_file(epub, n) for n in names if n.endswith("sec002.xhtml"))
    nav = next(epub_file(epub, n) for n in names if n.endswith("nav.xhtml"))
    assert own == before.replace("# Capítulo 1", f"{convert.HIDDEN_TITLE}Uno") and own_undone == before, own
    assert changed == ["Contenido"] and undone == before, (changed, undone)
    assert ("Contenido", app.ON) in rows, rows
    assert '<h1 id="titulo" class="oculto" style="display: none">Contenido</h1>' in second, second
    assert "Dos." in second and "Contenido" in nav, nav
    assert not convert.check_epub(epub), convert.check_epub(epub)


def test_window_editor_marks_titles_that_do_not_show():
    """Un título que no se ve como texto en el EPUB (oculto, o dibujado: se ve su imagen) lleva su marca en el margen
    de la hoja, con su nombre al pasar el ratón, y en Navegación → Títulos; un párrafo o un título normal, no."""
    import sys
    from lnc.editor import editor
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    picture = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 80, 30), 0).tobytes("png")
    root, window, ed = editor_on([B("heading", 1, "Capítulo dibujado", image=picture), B("p", 1, "Uno."),
                                  B("p", 2, "Dos.")], [0])
    sheet = ed.sheet
    doc = sheet.document()
    sheet.setTextCursor(QTextCursor(doc.findBlockByNumber(2)))
    sheet.insert_hidden_title("Mapa")
    root.update()
    kinds = [editor.hidden_title(doc.findBlockByNumber(n)) for n in range(4)]
    errors, hook = [], sys.excepthook
    sys.excepthook = lambda *exc: errors.append(repr(exc[1]))
    try:
        sheet.viewport().grab()  # pinta las marcas sin fallar
    finally:
        sys.excepthook = hook
    y = [sheet.cursorRect(QTextCursor(doc.findBlockByNumber(n))).center().y() for n in range(4)]
    tips = [sheet.hidden_title_at(QPoint(10, y[n])) for n in range(4)]
    on_text = sheet.hidden_title_at(QPoint(sheet.viewport().width() // 2, y[2]))
    ed.refresh_marks()
    titles = [label for _, label in ed.nav_entries["Títulos"]]
    ed.save()
    root.update()
    window.close()
    assert kinds == [("dibujado", "Capítulo dibujado"), None, ("oculto", "Mapa"), None], kinds
    assert errors == [], errors
    assert "Capítulo dibujado" in tips[0] and "Mapa" in tips[2] and not tips[1] and not tips[3], tips
    assert on_text == "", on_text
    assert titles == [f"{editor.HIDDEN_MARK} Capítulo dibujado", f"{editor.HIDDEN_MARK} Mapa"], titles


def test_window_editor_undo_survives_accept():
    """Lo aceptado en el editor se deshace al reabrirlo: la hoja abre como el libro (sin cambios), Ctrl+Z vuelve a lo
    de antes de aceptar, Ctrl+Y lo rehace, y aceptar lo deshecho deja el libro como estaba (y al reabrir, por
    rehacer)."""
    from lnc.ventana import app
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 2, "Dos.")], [0])
    cursor = QTextCursor(editor.sheet.document().findBlockByNumber(1))
    cursor.insertText("Primero: ")
    editor.save()
    root.update()
    edited = [b.html for b in window.book.blocks]
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    clean = not editor.dirty() and editor.undo_btn.isEnabled()
    editor.sheet.undo()
    undone = editor.sheet.document().findBlockByNumber(1).text()
    editor.sheet.redo()
    redone = editor.sheet.document().findBlockByNumber(1).text()
    editor.sheet.undo()
    editor.save()
    root.update()
    back = [b.html for b in window.book.blocks]
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    editor.sheet.redo()  # lo deshecho la otra vez sigue por rehacer: vuelve «Primero:»
    again = editor.sheet.document().findBlockByNumber(1).text()
    # «Ver todos los cambios»: lo aceptado y lo de ahora, frente al principio; «Ir» lleva la hoja al párrafo
    cursor = QTextCursor(editor.sheet.document().findBlockByNumber(2))
    cursor.insertText("Y ")
    editor.show_all_changes()
    view = editor.changes_window.findChild(app.QTextBrowser)
    listed = view.toPlainText()
    editor.sheet.moveCursor(QTextCursor.MoveOperation.Start)
    view.anchorClicked.emit(QUrl(f"{editor.current[0]}-{editor.current[1]}-2"))
    went = editor.sheet.textCursor().block().text()
    editor.changes_window.close()
    editor.win.done(0)
    window.close()
    assert "2 cambios" in listed and "Primero:" in listed and "Y" in listed and "−" in listed, listed
    assert went == "Y Dos.", went
    assert edited[1] == "Primero: Uno.", edited
    assert clean and undone == "Uno." and redone == "Primero: Uno.", (clean, undone, redone)
    assert back[1] == "Uno." and again == "Primero: Uno.", (back, again)


def test_window_editor_reopens_an_accepted_table_whole():
    """Aceptar una tabla nueva (con anchos de columna) y reabrir el editor: rehacer su deshacer (replay_history)
    cambiaba los párrafos desde dentro de una celda y la tabla salía rota, todo metido en una celda (sin anchos,
    IndexError). Ahora sale igual, y Ctrl+Z la quita y Ctrl+Y la devuelve."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 1, "Dos.")], [0])
    editor.sheet.setTextCursor(QTextCursor(editor.sheet.document().findBlockByNumber(1)))
    editor.sheet.set_table([["Atributo", "Valor"], ["Nivel", "1"]], head=True, options=["anchos-30-70"])
    accepted = editor.sheet.content()
    editor.save()
    root.update()
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    reopened = editor.sheet.content()
    editor.sheet.undo()
    undone = editor.sheet.content()
    editor.sheet.redo()
    redone = editor.sheet.content()
    editor.win.done(0)
    window.close()
    assert "<tabla cabecera anchos-30-70>Atributo | Valor" in accepted, accepted
    assert reopened == accepted, reopened
    assert "tabla" not in undone and redone == accepted, (undone, redone)


def test_window_all_changes_shows_a_new_table_as_a_table():
    """«Ver todos los cambios» con una tabla puesta: sus filas salían en un renglón, «Columna 1 | Columna 2
    <tabla>Celda 1 | …». Ahora van en una tabla, cada celda en su casilla, y una celda cambiada se tinta sola."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 2, "Dos.")], [0])
    editor.sheet.setTextCursor(QTextCursor(editor.sheet.document().findBlockByNumber(1)))
    editor.sheet.set_table([["Columna 1", "Columna 2"], ["Celda 1", "Celda 2"], ["ABC", "CDF"]], head=True)
    editor.show_all_changes()
    view = editor.changes_window.findChild(app.QTextBrowser)
    shown, page = view.toPlainText(), view.toHtml()
    editor.changes_window.close()
    editor.win.done(0)
    window.close()
    assert "<tabla" not in shown and "|" not in shown, shown
    assert "Celda 1\nCelda 2" in shown or "Celda 1\tCelda 2" in shown, repr(shown)
    assert page.count("<table") >= 2, page  # la de los cambios y, dentro, la de la tabla puesta
    from lnc.editor.texteditor import reviews
    from lnc.ventana import versions
    before, after = "<tabla>Nivel | 1\nDos.", "<tabla>Nivel | 2\nDos."
    pieces = versions.word_diff(reviews._shown(before), reviews._shown(after))
    tint = {"old": "#f00", "new": "#0f0"}
    new = reviews._change_html(pieces, after, "old", tint)
    assert new == ('<table width="100%" cellspacing="0" cellpadding="3" border="1" style="border-collapse: collapse; '
                   'border-color: #888888"><tr><td>Nivel</td><td><span style="background-color:#0f0">2</span></td>'
                   '</tr></table><div>Dos.</div>'), new


def test_window_editor_title_format_reaches_the_epub():
    """Cursiva o versalitas puestas en el título de un capítulo en el editor llegan al <h1> del EPUB, siguen al
    reabrir el editor y vuelven con la revisión. La fila y el índice, sin formato. Antes se perdían al aceptar: la
    fila solo guarda texto."""
    from lnc.ventana import app
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCharFormat, QTextCursor
    B = convert.Block
    book = [B("heading", 1, "Capítulo 1: El viaje"), B("p", 1, "Uno."), B("heading", 2, "Capítulo 2: La vuelta"),
            B("p", 2, "Dos.")]
    root, window, editor = editor_on([convert.replace(b) for b in book], [0, 2])
    doc = editor.sheet.document()
    c = QTextCursor(doc.findBlockByNumber(0))
    c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    c.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.KeepAnchor, 5)
    italic = QTextCharFormat()
    italic.setFontItalic(True)
    c.mergeCharFormat(italic)
    root.update()
    editor.save()
    root.update()
    saved, row, edits = window.book.blocks[0].html, window.tree.set("0", "title"), [list(e) for e in window.edits]
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    again = ed.dump(editor.sheet.document()).split("\n\n")[0]
    editor.win.done(0)
    window.close()
    replayed = convert.Book("Libro", "", b"", [convert.replace(b) for b in book], [0, 2])
    app._replay(replayed, {"edits": edits})
    out = TMP / "titulo con formato.epub"
    convert.write_epub(replayed, [(0, "Capítulo 1: El viaje"), (2, "Capítulo 2: La vuelta")], out)
    first = epub_file(out, "OEBPS/sec001.xhtml")
    nav = epub_file(out, "OEBPS/nav.xhtml")
    assert saved == "Capítulo 1: El <i>viaje</i>" and row == "Capítulo 1: El viaje", (saved, row)
    assert again == "# Capítulo 1: El <i>viaje</i>", again
    assert ["title", 0, "Capítulo 1: El <i>viaje</i>"] in edits, edits
    assert replayed.blocks[0].html == saved, replayed.blocks[0]
    assert "<i>viaje</i>" in first and "<i>" not in nav, (first, nav)
    assert not convert.check_epub(out), convert.check_epub(out)


def test_window_editor_undo_after_reopen_goes_to_the_change():
    """Tras aceptar y reabrir el editor, Ctrl+Z deshace el último cambio con el cursor en su párrafo, y en pocos
    pasos. Antes el historial repuesto rehacía la hoja entera en un paso: el cursor saltaba al final del capítulo
    (en el .exe, la página 111 por un cambio de la 13); con un cambio lejos del cursor, no se veía nada."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1")] + [B("p", 1, f"Párrafo {n}.") for n in range(60)]
    root, window, editor = editor_on(blocks, [0])
    doc = editor.sheet.document()
    QTextCursor(doc.findBlockByNumber(3)).insertText("hola ")
    root.update()
    QTextCursor(doc.findBlockByNumber(5)).insertText("adiós ")
    root.update()
    editor.save()
    root.update()
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    root.update()
    doc = editor.sheet.document()
    steps = doc.availableUndoSteps()
    at = []
    for _ in range(2):
        editor.sheet.undo()
        root.update()
        cursor = editor.sheet.textCursor()
        at.append((cursor.blockNumber(), cursor.block().text()))
    editor.win.done(0)
    window.close()
    assert steps < 20, steps
    assert [n for n, _ in at] == [5, 3], at
    assert at[0][1] == "Párrafo 4." and at[1][1] == "Párrafo 2.", at


def test_window_editor_undo_survives_restart():
    """Lo aceptado en el editor se deshace también tras cerrar la aplicación: el historial va en la revisión. Un
    <hr> escrito vuelve como «<hr/>» (antes «[Separador N]», y el historial ya no casaba con el capítulo)."""
    from lnc.ventana import app
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 2, "Dos.")], [0])
    cursor = QTextCursor(editor.sheet.document().findBlockByNumber(1))
    cursor.insertText("Primero: ")
    editor.sheet.set_text(ed.dump(editor.sheet.document()) + "\n\n<hr/>")
    editor.save()
    root.update()
    saved = json.loads(json.dumps(window.review_state()))  # como en el .lnepub.json
    window.editor_history = {}  # aplicación cerrada: el libro, como recién leído
    window.book.blocks, window.book.candidates = list(window.pristine[0]), list(window.pristine[1])
    window.load_review(saved)
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    shown = ed.dump(editor.sheet.document())
    editor.sheet.undo()
    undone = ed.dump(editor.sheet.document())
    editor.sheet.undo()
    undone_both = ed.dump(editor.sheet.document())
    editor.win.done(0)
    window.close()
    assert shown == "# Capítulo 1\n\nPrimero: Uno.\n\nDos.\n\n<hr/>", shown
    assert undone == "# Capítulo 1\n\nPrimero: Uno.\n\nDos.", undone  # cambio a cambio
    assert undone_both == "# Capítulo 1\n\nUno.\n\nDos.", undone_both
    assert len(json.dumps(saved["editor_history"])) < 300, saved["editor_history"]  # solo lo cambiado


def test_window_editor_deleted_picture_back_by_undo():
    """Una ilustración quitada con Supr o Retroceso y vuelta con Ctrl+Z deja de salir tachada en el párrafo de al
    lado (los números de párrafo se corrían y se repintaba otro). Quitada, aceptada y vuelta con Ctrl+Z al reabrir
    el editor, es otra vez su imagen (antes, el texto «[Ilustración N]»: su bloque ya no estaba en el libro); el
    separador igual. «Código HTML» la enseña como <img>."""
    from lnc.ventana import app
    from lnc.editor import editor as ed
    from PySide6.QtCore import Qt, QUrl
    from PySide6.QtGui import QTextCursor, QTextDocument
    from PySide6.QtTest import QTest
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), False)
    pix.clear_with(90)
    png = pix.tobytes("png")
    B = convert.Block
    book = [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("image", 1, image=png), B("p", 1, "Dos."),
            B("break", 1, "", image=png), B("p", 1, "Tres.")]

    def marks(doc):
        out, block = [], doc.firstBlock()
        while block.isValid():
            data = block.userData()
            if isinstance(data, ed.Changes) and (data.gone or data.above):
                out.append(block.text())
            block = block.next()
        return out
    stale = []
    for key, n in ((Qt.Key.Key_Delete, 1), (Qt.Key.Key_Backspace, 3)):  # Supr al final de «Uno.», Retroceso dos veces
        root, window, editor = editor_on(book, [0])
        editor.show_changes_action.setChecked(True)
        root.update()
        sheet, doc = editor.sheet, editor.sheet.document()
        cursor = QTextCursor(doc.findBlockByNumber(n))
        if n == 1:
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        sheet.setTextCursor(cursor)
        QTest.keyClick(sheet, key)
        if n == 3:
            QTest.keyClick(sheet, key)
        root.update()
        for _ in range(2):  # Retroceso dos veces: dos pasos
            QTest.keyClick(sheet, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
            root.update()
            root.update()
        stale.append((ed.dump(doc) == convert.section_text(window.book, 0, 6), marks(doc)))
        editor.win.done(0)
        window.close()
    reopened = {}
    for n in (2, 4):  # la ilustración, el separador
        root, window, editor = editor_on(book, [0])
        doc = editor.sheet.document()
        cursor = QTextCursor(doc.findBlockByNumber(n))
        cursor.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        editor.save()
        root.update()
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        editor.show_changes_action.setChecked(True)
        doc = editor.sheet.document()
        editor.sheet.undo()
        root.update()
        root.update()
        block = doc.findBlockByNumber(n)
        cursor = QTextCursor(block)
        cursor.movePosition(QTextCursor.MoveOperation.NextCharacter)
        name = cursor.charFormat().toImageFormat().name()
        image = doc.resource(QTextDocument.ResourceType.ImageResource, QUrl(name))
        shown = (ed.objects_of(block), image.width() if image is not None else 0, marks(doc), ed.to_code(ed.dump(doc)))
        editor.save()
        root.update()
        reopened[n] = (*shown, [b.kind for b in window.book.blocks])
        window.close()
    assert stale == [(True, []), (True, [])], stale
    objects, width, marked, code, kinds = reopened[2]
    assert objects and objects[0].startswith("Imagen") and width == 40 and marked == [], reopened[2]
    assert '<img src="' in code and "<!--" not in code, code
    assert kinds == ["heading", "p", "image", "p", "break", "p"], kinds
    objects, width, marked, code, kinds = reopened[4]  # el separador dibujado vuelve como separador
    assert objects and objects[0].startswith("Separador") and width == 40 and marked == [], reopened[4]
    assert '<img class="separador" src="' in code, code
    assert kinds == ["heading", "p", "image", "p", "break", "p"], kinds


def test_window_editor_moved_or_copied_picture_survives_accept():
    """Una ilustración movida dentro del capítulo (cortar y pegar) sigue siendo una ilustración al aceptar: se quedaba
    como un párrafo con el texto «[Ilustración N]» y la imagen se perdía. Al reabrir, deshacer el movimiento la
    devuelve a su sitio como imagen. Copiada y pegada donde ya está, no se repite."""
    from lnc.ventana import app
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCursor
    from PySide6.QtWidgets import QApplication
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), False)
    pix.clear_with(90)
    png = pix.tobytes("png")
    B = convert.Block
    book = [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("image", 1, image=png), B("p", 1, "Dos."),
            B("p", 1, "Tres.")]
    out = {}
    for how in ("mover", "copiar"):
        root, window, editor = editor_on(book, [0])
        sheet, doc = editor.sheet, editor.sheet.document()
        c = QTextCursor(doc.findBlockByNumber(2))
        c.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
        sheet.setTextCursor(c)
        sheet.cut() if how == "mover" else sheet.copy()
        c = QTextCursor(doc.lastBlock())
        c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        c.insertBlock()
        sheet.setTextCursor(c)
        sheet.paste()
        root.update()
        editor.save()
        root.update()
        kinds = [(b.kind, b.image == png) for b in window.book.blocks]
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        for _ in range(3 if how == "mover" else 0):  # pegar, el Intro de antes y cortar
            editor.sheet.undo()
        root.update()
        doc = editor.sheet.document()
        out[how] = (kinds, [o for i in range(doc.blockCount()) for o in ed.objects_of(doc.findBlockByNumber(i))])
        editor.win.done(0)
        window.close()
    QApplication.clipboard().clear()  # con la imagen dentro, el Qt de pruebas (offscreen) se cae al salir
    assert out["mover"][0] == [("heading", False), ("p", False), ("p", False), ("p", False), ("image", True)], out
    assert out["mover"][1] and out["mover"][1][0].startswith("Imagen"), out
    # copiada y pegada donde ya está: no se repite (test_window_editor_copies_picture_for_other_programs)
    assert out["copiar"][0] == [("heading", False), ("p", False), ("image", True), ("p", False), ("p", False)], out


def test_window_editor_shows_format_changes():
    """«Mostrar cambios» marca una palabra puesta en cursiva (el texto sigue igual): antes solo se encendía la barra
    del margen y no se sabía qué había cambiado."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "El gato negro duerme.")], [0])
    editor.show_changes_action.setChecked(True)
    root.update()
    sheet = editor.sheet
    block = sheet.document().findBlockByNumber(1)
    c = QTextCursor(block)
    c.setPosition(block.position() + 3)
    c.setPosition(block.position() + 7, QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(c)
    sheet.toggle_italic()
    root.update()
    sheet.look.rehighlight()
    green = sorted({i for r in block.layout().formats() if r.format.background().style() != Qt.BrushStyle.NoBrush
                    for i in range(r.start, r.start + r.length)})
    editor.win.done(0)
    window.close()
    assert green == [3, 4, 5, 6], green


def test_window_editor_contents_rename_reaches_the_chapter_page():
    """Un título renombrado en «Contenido» sale así en la hoja de su capítulo (ya abierta o no), como un paso de
    deshacer de esa hoja; y uno renombrado en su capítulo sale así en «Contenido». Gana el último nombre escrito.
    Antes el capítulo seguía con el nombre viejo hasta aceptar. Lo cargado no cambia: el historial sigue al reabrir."""
    from lnc.ventana import app
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCharFormat, QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("heading", 1, "Capítulo 2"),
                                      B("p", 1, "Dos.")], [0, 2])

    def retitle(n, text):
        c = QTextCursor(editor.sheet.document().findBlockByNumber(n))
        c.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        c.insertText(text)
        root.update()

    def lines():
        return ed.dump(editor.sheet.document()).split("\n\n")

    retitle(0, "Capítulo 1: el viaje")  # en su capítulo
    editor.open_section(-1, -1)
    root.update()
    toc = lines()
    retitle(1, "Capítulo 2: la vuelta")  # en «Contenido»
    retitle(0, "Capítulo 1: la ida")
    editor.open_section(*window.section_bounds(2))
    root.update()
    second, second_undo = lines(), editor.sheet.document().isUndoAvailable()
    editor.sheet.undo()
    root.update()
    undone = lines()
    editor.sheet.redo()
    editor.open_section(*window.section_bounds(0))
    root.update()
    first = lines()
    c = QTextCursor(editor.sheet.document().findBlockByNumber(0))  # con cursiva: el título de la fila va sin ella
    c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    c.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.KeepAnchor, 3)
    italic = QTextCharFormat()
    italic.setFontItalic(True)
    c.mergeCharFormat(italic)
    root.update()
    editor.save()
    root.update()
    titles = [window.tree.set("0", "title"), window.tree.set("2", "title")]
    editor = app.TextEditor(window, "2", *window.section_bounds(2))
    root.update()
    again, again_undo = ed.dump(editor.sheet.document()).split("\n\n"), editor.sheet.document().isUndoAvailable()
    editor.win.done(0)
    window.close()
    assert toc[0] == "# Capítulo 1: el viaje", toc
    assert second[0] == "# Capítulo 2: la vuelta" and second_undo, second
    assert undone[0] == "# Capítulo 2", undone
    assert first[0] == "# Capítulo 1: la ida", first
    assert titles == ["Capítulo 1: la ida", "Capítulo 2: la vuelta"], titles
    assert again[0] == "# Capítulo 2: la vuelta" and again_undo, again


def test_window_editor_backspace_and_delete_next_to_a_picture():
    """Retroceso al principio del párrafo de tras una ilustración la quita entera (Supr al final del de antes de un
    separador, igual), en un deshacer. Antes el párrafo se unía a ella: el texto salía centrado con la imagen y
    «Mostrar cambios» lo tachaba como quitado en el párrafo siguiente. Desde la ilustración hacia el texto, solo se
    mueve el cursor."""
    from lnc.editor import editor as ed
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), False)
    pix.clear_with(90)
    png = pix.tobytes("png")
    B = convert.Block
    book = [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("image", 1, image=png), B("p", 1, "Dos."),
            B("break", 1, "", image=png), B("p", 1, "Tres.")]
    root, window, editor = editor_on(book, [0])
    editor.show_changes_action.setChecked(True)
    root.update()
    sheet, doc = editor.sheet, editor.sheet.document()
    loaded = ed.dump(doc)

    def key(n, k, end=False):
        c = QTextCursor(doc.findBlockByNumber(n))
        if end:
            c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        sheet.setTextCursor(c)
        QTest.keyClick(sheet, k)
        root.update()
    key(3, Qt.Key.Key_Backspace)  # tras la ilustración
    after_back = ed.dump(doc)
    root.update()
    sheet.look.rehighlight()
    marks = {}
    block = doc.firstBlock()
    while block.isValid():
        data = block.userData()
        if isinstance(data, ed.Changes) and (data.above or data.gone):
            marks[block.text()] = [a[3] for a in data.above] + [g[3] for g in data.gone]
        block = block.next()
    sheet.undo()
    root.update()
    undone = ed.dump(doc)
    key(3, Qt.Key.Key_Delete, end=True)  # antes del separador
    after_delete = ed.dump(doc)
    sheet.undo()
    key(2, Qt.Key.Key_Backspace)  # desde la ilustración: al final de «Uno.», sin cambiar nada
    moved = (ed.dump(doc), sheet.textCursor().block().text(), sheet.textCursor().atBlockEnd())
    # tras la imagen, Retroceso la borra y queda su párrafo vacío; lo escrito en él es nuevo, no la ilustración
    # cambiada (se tachaba el texto «[Ilustración 2]» y no se contaba como quitada)
    key(2, Qt.Key.Key_Backspace, end=True)
    QTest.keyClicks(sheet, "hola")
    root.update()
    root.update()
    sheet.look.rehighlight()
    data = doc.findBlockByNumber(2).userData()
    typed = ([a[3] for a in data.above], [g[3] for g in data.gone]) if isinstance(data, ed.Changes) else None
    editor.win.done(0)
    window.close()
    assert after_back == "# Capítulo 1\n\nUno.\n\nDos.\n\n[Separador 4]\n\nTres.", after_back
    assert marks == {"Dos.": ["[Ilustración]"]}, marks
    assert undone == loaded, undone
    assert after_delete == "# Capítulo 1\n\nUno.\n\n[Ilustración 2]\n\nDos.\n\nTres.", after_delete
    assert moved == (loaded, "Uno.", True), moved
    assert typed == (["[Ilustración]"], []), typed


def test_window_editor_whole_removals_in_every_view():
    """Lo quitado entero va con lo que lo seguía: delante de una ilustración, con ella (no con el texto de tras
    ella); tras el último párrafo, debajo de él; el capítulo entero quitado, debajo de lo que queda; un párrafo
    vaciado (queda su línea vacía), también. «Código HTML» y
    la hoja web lo enseñan también (antes solo la hoja)."""
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCursor
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), False)
    pix.clear_with(90)
    B = convert.Block
    book = [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno dos."), B("p", 1, "Tres cuatro."),
            B("image", 1, image=pix.tobytes("png")), B("p", 1, "Cinco seis."), B("p", 1, "Siete.")]

    def marks(doc):
        out, block = {}, doc.firstBlock()
        while block.isValid():
            data = block.userData()
            if isinstance(data, ed.Changes) and (data.above or data.below):
                out[block.text().replace("￼", "OBJ")] = ([a[3] for a in data.above], data.below)
            block = block.next()
        return out

    def run(action, code=False, late=False):
        root, window, editor = editor_on(book, [0])
        editor.show_changes_action.setChecked(not late)
        root.update()
        doc = editor.sheet.document()
        action(doc)
        for _ in range(2):
            root.update()
        editor.sheet.look.rehighlight()
        out = [marks(doc), editor.web_changes()[2]]
        if code:
            editor.toggle_code()
            root.update()
            editor.show_changes_action.setChecked(True)  # con late, se enciende ya en el código
            root.update()
            out.append(marks(editor.code.document()))
            # vuelto a escribir en el código: deja de estar quitado también allí
            line = next(b for b in (editor.code.document().findBlockByNumber(i)
                                    for i in range(editor.code.document().blockCount())) if "<img" in b.text())
            QTextCursor(line).insertText("<p>Tres cuatro.</p>\n")
            editor.apply_code_live()
            root.update()
            out.append(marks(editor.code.document()))
        editor.win.done(0)
        window.close()
        return out

    def remove(n):
        def go(doc):
            c = QTextCursor(doc.findBlockByNumber(n))
            c.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
            c.removeSelectedText()
        return go

    def last(doc):
        c = QTextCursor(doc.lastBlock().previous())
        c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        c.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        c.removeSelectedText()

    def everything(doc):
        c = QTextCursor(doc)
        c.select(QTextCursor.SelectionType.Document)
        c.removeSelectedText()
    def emptied(doc):  # su texto borrado, la línea vacía queda: está quitado (no se guarda), no sin cambios
        c = QTextCursor(doc.findBlockByNumber(4))
        c.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        c.removeSelectedText()
    sheet, web, code, retyped = run(remove(2), code=True)
    late = run(remove(2), code=True, late=True)[2]
    empty, _ = run(emptied)
    end, _ = run(last)
    gone, _ = run(everything)
    assert sheet == {"OBJ": (["Tres cuatro."], "")}, sheet
    assert web == [[2, "Tres cuatro.", 2, ""]], web
    # la línea de la ilustración, como en el EPUB (en sub-líneas: solo lleva etiquetas)
    assert code == {'<div class="img">\u2028      <img src="img/b00002.png" alt=""/>\u2028</div>':
                    (["<p>Tres cuatro.</p>"], "")}, code
    assert retyped == {}, retyped
    assert late == code, late
    assert empty == {"Siete.": (["Cinco seis."], "")}, empty
    assert end == {"Cinco seis.": ([], "Siete.")}, end
    assert gone == {"": ([], "Capítulo 1 ¶ Uno dos. ¶ Tres cuatro. ¶ [Ilustración] ¶ Cinco seis. ¶ Siete.")}, gone


def test_window_editor_original_box_of_paragraph_back_by_undo():
    """Un párrafo quitado, aceptado y vuelto con Ctrl+Z al reabrir el editor ya no está en el libro: el panel
    «Original» lo busca en la página por su texto. Antes recuadraba el párrafo de antes."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    texts = ["Capitulo uno", "Maestro Light pasa algo pregunto Mei.", "No no es un problema serio pero me detuve.",
             "Un excedente de cartas Normales."]
    root, window = visible_window()
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100 + 30 * i, t, 11, "helv") for i, t in enumerate(texts)])
    window.pdf = TMP / f"original-{time_ns()}.pdf"
    doc.save(window.pdf)
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, texts[0])]
                                  + [convert.Block("p", 1, t) for t in texts[1:]], [0]))
    window.tree.selection_set("0")
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    cursor = QTextCursor(editor.sheet.document().findBlockByNumber(2))
    cursor.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
    cursor.removeSelectedText()
    editor.save()
    root.update()
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    editor.sheet.undo()
    editor.sheet.setTextCursor(QTextCursor(editor.sheet.document().findBlockByNumber(2)))
    root.update()
    editor.drawn = None
    editor.draw_source()
    boxed = window.pdf_doc[0].get_text("text", clip=editor.box).split()[:3] if editor.box else None
    editor.win.done(0)
    window.close()
    assert boxed == ["No", "no", "es"], boxed


def test_window_editor_keys_with_focus_on_the_original():
    """Tras un clic en el panel «Original» (el foco en él), Ctrl+Z, Ctrl+Y y los demás atajos de la hoja siguen
    yendo a la hoja: antes no hacían nada hasta volver a pulsar en la hoja."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno.")], [0])
    cursor = QTextCursor(editor.sheet.document().findBlockByNumber(1))
    cursor.insertText("Nuevo ")
    editor.win.activateWindow()
    editor.canvas.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
    editor.canvas.setFocus()
    root.update()
    focus = QApplication.focusWidget()
    QTest.keyClick(focus, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    undone = editor.sheet.document().findBlockByNumber(1).text()
    QTest.keyClick(focus, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    redone = editor.sheet.document().findBlockByNumber(1).text()
    editor.win.done(0)
    window.close()
    assert focus is not None and editor.side.isAncestorOf(focus), focus
    assert undone == "Uno." and redone == "Nuevo Uno.", (undone, redone)


def test_window_editor_undo_redo_each_step_after_restart():
    """Tras aceptar y cerrar la aplicación, el deshacer del editor va cambio a cambio (antes todo lo de una vez en un
    solo paso), el rehacer llega hasta el último, lo que quedó por rehacer se sigue pudiendo rehacer y «Mostrar
    cambios» marca lo cambiado otras veces frente al principio."""
    from lnc.ventana import app
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 2, "Dos."),
                                      B("p", 2, "Tres.")], [0])

    def type_at(n, text):
        cursor = QTextCursor(editor.sheet.document().findBlockByNumber(n))
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        cursor.insertText(text)
        root.update()

    def restart():  # aceptar, cerrar la aplicación (la revisión en disco) y volver a abrir el editor
        editor.save()
        root.update()
        saved = json.loads(json.dumps(window.review_state()))
        window.editor_history = {}
        window.book.blocks, window.book.candidates = list(window.pristine[0]), list(window.pristine[1])
        window.load_review(saved)
        return app.TextEditor(window, "0", *window.section_bounds(0))

    def walk(step, can):
        out = []
        while can():
            step()
            root.update()
            out.append(ed.dump(editor.sheet.document()).split("\n\n")[1:])
        return out
    type_at(1, " a")
    type_at(2, " b")
    type_at(3, " c")
    editor = restart()
    editor.show_changes_action.setChecked(True)
    root.update()
    marked = [b.text() for b in editor.sheet.changed_blocks()]
    doc = editor.sheet.document()
    undone = walk(editor.sheet.undo, doc.isUndoAvailable)
    redone = walk(editor.sheet.redo, doc.isRedoAvailable)
    editor.sheet.undo()  # se deja uno por rehacer
    editor = restart()
    doc = editor.sheet.document()
    shown = ed.dump(doc).split("\n\n")[1:]
    redo_after = walk(editor.sheet.redo, doc.isRedoAvailable)
    editor.win.done(0)
    window.close()
    assert marked == ["Uno. a", "Dos. b", "Tres. c"], marked
    assert undone == [["Uno. a", "Dos. b", "Tres."], ["Uno. a", "Dos.", "Tres."], ["Uno.", "Dos.", "Tres."]], undone
    assert redone == [["Uno. a", "Dos.", "Tres."], ["Uno. a", "Dos. b", "Tres."], ["Uno. a", "Dos. b", "Tres. c"]], \
        redone
    assert shown == ["Uno. a", "Dos. b", "Tres."], shown
    assert redo_after == [["Uno. a", "Dos. b", "Tres. c"]], redo_after


def test_window_editor_text_written_over_a_removed_picture_is_new_after_accepting():
    """Un párrafo escrito donde había una ilustración o un separador, aceptado: al reabrir, «Mostrar cambios» lo
    daba por ella cambiada, con «[Ilustración 2]» (o el nombre del archivo) tachado dentro del texto. Con un
    separador en su sitio, la ilustración quitada no constaba en ninguna parte."""
    from lnc.ventana import app
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    png = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 80), False)
    png.clear_with(90)
    picture, scene = B("image", 1, "", png.tobytes("png")), B("break", 1, "* * *", title="Interludio")
    for old, text, now, gone in ((picture, "Escrito a mano.", "Escrito a mano.", "[Ilustración]"),
                                 (scene, "Escrito a mano.", "Escrito a mano.", "* * *"),
                                 (picture, "", "[Separador 2]", "[Ilustración]"),
                                 (B("break", 1, "* * *"), None, '<separador subtitulo="Interludio">[Separador 2]', None)):
        root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), old, B("p", 2, "Dos.")], [0])
        cursor = QTextCursor(editor.sheet.document().findBlockByNumber(2))  # el objeto, quitado entero
        cursor.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
        if gone:
            cursor.removeSelectedText()
        else:  # o el mismo, con subtítulo: no se quitó nada
            editor.sheet.set_separator_subtitle("Interludio", editor.sheet.document().findBlockByNumber(2))
        cursor = QTextCursor(editor.sheet.document().findBlockByNumber(1))
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        editor.sheet.setTextCursor(cursor)
        if text:
            cursor.insertBlock()
            cursor.insertText(text)
        elif gone:
            editor.sheet.insert_break()
        root.update()
        editor.save()
        root.update()
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        editor.show_changes_action.setChecked(True)
        root.update()
        lines = ed.dump(editor.sheet.document()).split("\n\n")
        written = editor.sheet.document().findBlockByNumber(2)
        inside = [g[3] for g in written.userData().gone] if text else []
        whole = [line for parts in editor.sheet.look.deleted.values() for part in parts for line in part]
        editor.win.done(0)
        window.close()
        assert lines[1:] == ["Uno.", now, "Dos."], lines
        assert inside == [] and [ed.removed_text(x) for x in whole] == ([gone] if gone else []), (gone, inside, whole)


def test_window_editor_accept_with_steps_that_change_nothing():
    """Aceptar con pasos del deshacer que no cambian el texto (insertar una imagen deja varios) antes y después de uno
    que sí: daba «Algo falló» (IndexError en history_add, la posición de ahora salía de la lista) y no se cerraba."""
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextBlockFormat, QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 2, "Dos.")], [0])
    doc = editor.sheet.document()

    def nothing():  # un paso del deshacer que no cambia lo que se guarda: una propiedad que no se vuelca
        f = QTextBlockFormat()
        f.setProperty(QTextBlockFormat.Property.UserProperty + 90, doc.availableUndoSteps())
        QTextCursor(doc.findBlockByNumber(2)).mergeBlockFormat(f)
    nothing()
    nothing()
    cursor = QTextCursor(doc.findBlockByNumber(1))
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    cursor.insertText(" a")
    nothing()
    root.update()
    errors = []
    try:
        editor.save()
    except IndexError as e:
        errors.append(e)
    root.update()
    saved = window.book.blocks[1].html
    editor = window.text_editor or sys.modules["lnc.ventana.app"].TextEditor(window, "0", *window.section_bounds(0))
    editor.sheet.undo()
    root.update()
    undone = ed.dump(editor.sheet.document()).split("\n\n")[1:]
    editor.win.done(0)
    window.close()
    assert not errors, errors
    assert saved == "Uno. a", saved
    assert undone == ["Uno.", "Dos."], undone


def test_window_editor_noop_format_adds_no_undo():
    """Una orden de formato que no cambia nada (alinear a la izquierda lo que ya está a la izquierda, centrar dos
    veces, quitar recuadro/lista inexistente, etc.) no crea un paso de deshacer: un solo Ctrl+Z deshace el cambio real anterior."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Párrafo uno."), B("p", 2, "Párrafo dos.")], [0])
    doc = editor.sheet.document()
    block = doc.findBlockByNumber(1)

    # 1. Cambio real de texto
    cursor = QTextCursor(block)
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    cursor.insertText(" Editado.")
    root.update()
    assert block.text() == "Párrafo uno. Editado."

    # 2. Alinear a la izquierda un párrafo que ya está a la izquierda (no-op)
    editor.sheet.setTextCursor(QTextCursor(block))
    editor.do("set_align", None)
    root.update()

    # Un solo Ctrl+Z / undo debe deshacer el cambio real de texto
    editor.do("undo")
    root.update()
    assert block.text() == "Párrafo uno."

    # 3. Rehacer el cambio de texto para probar con formato centrado
    editor.do("redo")
    root.update()
    assert block.text() == "Párrafo uno. Editado."

    # 4. Centrar el párrafo (cambio real de formato: 1 paso de deshacer)
    editor.do("set_align", "center")
    root.update()
    assert editor.sheet.is_centered()

    # 5. Centrarlo otra vez (orden no-op: ya está centrado)
    editor.do("set_align", "center")
    root.update()
    assert editor.sheet.is_centered()

    # 6. Otras órdenes no-op sobre el mismo párrafo para verificar que tampoco añaden pasos
    editor.do("set_frame", None)  # ya está fuera de recuadro
    editor.do("set_list", None)   # ya está fuera de lista
    root.update()

    # Un solo deshacer revierte el centrado real (vuelve a la izquierda)
    editor.do("undo")
    root.update()
    assert not editor.sheet.is_centered()

    # El siguiente deshacer revierte el texto real
    editor.do("undo")
    root.update()
    assert block.text() == "Párrafo uno."

    # 7. Selección múltiple: alinear a la izquierda dos párrafos que ya están a la izquierda no añade pasos
    b2 = doc.findBlockByNumber(2)
    cur = QTextCursor(doc)
    cur.setPosition(block.position())
    cur.setPosition(b2.position() + b2.length() - 1, QTextCursor.MoveMode.KeepAnchor)
    editor.sheet.setTextCursor(cur)
    editor.do("set_align", None)
    root.update()
    # Rehacer debe seguir disponible para rehacer el texto real si no se introdujo ningún paso no-op
    assert editor.redo_btn.isEnabled()
    editor.do("redo")
    root.update()
    assert block.text() == "Párrafo uno. Editado."

    editor.win.done(0)
    window.close()


def test_window_editor_undo_after_accepting_a_scene_break_or_picture():
    """Tras poner un separador de escena o una imagen nueva y aceptar, al reabrir el editor Ctrl+Z los quita: la hoja
    los enseña como [Separador N] e [Ilustración N], no como se escribieron («* * *», [Imagen x.jpg]), y el deshacer
    guardado no se encontraba (Deshacer apagado). También con subtítulo o con la imagen a un lado."""
    from lnc.ventana import app
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 30), False)
    pix.clear_with(90)
    out = {}
    mark = {"separador": "[Separador]", "subtítulo": '<separador subtitulo="Interludio">[Separador]',
            "imagen": "[Ilustración]", "derecha": f"{convert.IMAGE_ALIGNS['right']}[Ilustración]"}
    for kind in mark:
        root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 2, "Dos.")], [0])
        editor.sheet.setTextCursor(QTextCursor(editor.sheet.document().findBlockByNumber(1)))
        if kind in ("separador", "subtítulo"):
            editor.sheet.insert_break("Interludio" if kind == "subtítulo" else "")
        else:
            editor.sheet.insert_picture(pix.tobytes("jpg"))
        if kind == "derecha":
            cursor = QTextCursor(editor.sheet.document().findBlockByNumber(2))
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
            editor.sheet.setTextCursor(cursor)
            editor.sheet.set_align("right")
        root.update()
        editor.save()
        root.update()
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        doc = editor.sheet.document()
        shown = convert.TOKEN.sub(r"[\1]", ed.dump(doc)).split("\n\n")[1:]
        can_undo = doc.isUndoAvailable()
        while doc.isUndoAvailable():
            editor.sheet.undo()
        root.update()
        out[kind] = (shown, can_undo, ed.dump(doc).split("\n\n")[1:])
        editor.win.done(0)
        window.close()
    for kind, (shown, can_undo, undone) in out.items():
        assert shown == ["Uno.", mark[kind], "Dos."], (kind, shown)
        assert can_undo, kind
        assert undone == ["Uno.", "Dos."], (kind, undone)


def test_window_editor_reopened_paragraphs_keep_their_blocks():
    """Al reabrir el editor con el deshacer de otra vez, la hoja se rehace versión a versión y un párrafo heredaba el
    bloque del libro de otro: el panel «Original» enseñaba la página de otro párrafo. Cada uno, el suyo."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 2, "Dos."),
                                      B("p", 3, "Tres.")], [0])
    doc = editor.sheet.document()
    cursor = QTextCursor(doc.findBlockByNumber(1))
    cursor.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
    cursor.removeSelectedText()  # «Uno.» fuera
    cursor = QTextCursor(doc.lastBlock())
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    cursor.insertBlock()
    cursor.insertText("Nuevo.")
    root.update()
    editor.save()
    root.update()
    blocks = [b.html for b in window.book.blocks]
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    doc = editor.sheet.document()
    sources, block = {}, doc.firstBlock()
    while block.isValid():
        sources[block.text()] = editor.sheet.current_source(block)
        block = block.next()
    undo = doc.isUndoAvailable()
    editor.win.done(0)
    window.close()
    assert undo
    assert {text: blocks[k] for text, k in sources.items() if k is not None} == {
        "Capítulo 1": "Capítulo 1", "Dos.": "Dos.", "Tres.": "Tres.", "Nuevo.": "Nuevo."}, (sources, blocks)


def test_editor_draft_recovers_after_crash():
    """El editor escribe un borrador con lo cambiado; si la aplicación se cerró sin aceptar, al abrirlo otra vez
    ofrece recuperarlo: vuelve el texto, el cambio se ve como cambio (F7) y el párrafo igual conserva su página.
    Con el libro cambiado desde entonces, esa sección no se recupera y se avisa. Aceptar borra el borrador, y sin
    cambios no se deja ninguno."""
    from lnc.ventana import app
    from lnc.util import sidefiles
    from PySide6.QtGui import QTextCursor

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Primer párrafo."), B("p", 2, "Segundo párrafo.")]
    root, window, editor = editor_on(blocks, [0])
    path = sidefiles.draft_path(window.pdf)
    editor.write_draft()
    none_clean = not path.exists()
    c = editor.sheet.textCursor()
    c.setPosition(editor.sheet.document().findBlockByNumber(2).position())
    c.insertText("Nuevo. ")
    editor.write_draft()
    draft = path.read_text(encoding="utf-8")
    editor.win.done(0)  # cerrar sin aceptar: el borrador se va
    closed_drops = not path.exists()
    asked, infos = [], []
    saved = app.messagebox.askyesno, app.messagebox.showinfo
    app.messagebox.askyesno = lambda title, message, **kw: asked.append(message) or True
    app.messagebox.showinfo = lambda title, message, **kw: infos.append(message)
    try:
        path.write_text(draft, encoding="utf-8")  # como si la aplicación se hubiera cerrado de golpe
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        recovered = editor.sheet.content().split("\n\n")
        changed = [b.blockNumber() for b in editor.sheet.changed_blocks()]
        dirty = editor.dirty()
        editor.save()
        saved_text = [convert._plain(b) for b in window.book.blocks]
        kept_page = window.book.blocks[1].page
        accept_drops = not path.exists()
        path.write_text(draft.replace("Primer párrafo.", "Otro texto."), encoding="utf-8")
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        stale = editor.sheet.content()
        editor.win.done(0)
    finally:
        app.messagebox.askyesno, app.messagebox.showinfo = saved
        window.close()
    assert none_clean and closed_drops, (none_clean, closed_drops)
    assert len(asked) == 2 and "¿Recuperarlos?" in asked[0], asked
    assert recovered == ["# Capítulo 1", "Primer párrafo.", "Nuevo. Segundo párrafo."], recovered
    assert changed == [2] and dirty, (changed, dirty)
    assert saved_text == ["Capítulo 1", "Primer párrafo.", "Nuevo. Segundo párrafo."] and kept_page == 1, saved_text
    assert accept_drops
    assert "Otro texto." not in stale and infos and "el libro cambió" in infos[0], (stale, infos)


def test_editor_draft_keeps_the_undo_of_its_chapter():
    """Tras un cierre de golpe, lo recuperado llegaba sin nada que deshacer, y Aceptar borraba de la revisión el
    Ctrl+Z que el capítulo traía de otras veces. Lo recuperado es ahora un paso más, encima de los de antes."""
    from lnc.editor.editor import original_of
    from lnc.ventana import app
    from lnc.util import sidefiles
    from PySide6.QtGui import QTextCursor

    B = convert.Block
    odd = '<span style="font-size:1.2.3em">Uno.</span>'  # de un EPUB mal hecho: no debe impedir abrir el capítulo
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, odd), B("p", 2, "Dos.")], [0])
    path = sidefiles.draft_path(window.pdf)
    saved = app.messagebox.askyesno
    app.messagebox.askyesno = lambda title, message, **kw: True

    def texts():
        return [convert.TAGS.sub("", line) for line in editor.sheet.content().split("\n\n")[1:]]

    def write(n, text):
        cursor = QTextCursor(editor.sheet.document().findBlockByNumber(n))
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        cursor.insertText(text)

    def undone():
        out = [texts()]
        while editor.undo_btn.isEnabled() and len(out) < 9:
            editor.do("undo")
            out.append(texts())
        return out
    try:
        write(1, " aceptado")
        editor.save()
        root.update()
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        write(2, " sin aceptar")
        editor.write_draft()
        draft = path.read_text(encoding="utf-8")
        editor.win.done(0)
        path.write_text(draft, encoding="utf-8")  # como si la aplicación se hubiera cerrado de golpe
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        recovered = undone()
        while editor.redo_btn.isEnabled():
            editor.do("redo")
        editor.save()
        root.update()
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        reopened = undone()
        editor.win.done(0)
    finally:
        app.messagebox.askyesno = saved
        window.close()
    steps = [["Uno. aceptado", "Dos. sin aceptar"], ["Uno. aceptado", "Dos."], ["Uno.", "Dos."]]
    assert recovered == steps and reopened == steps, (recovered, reopened)
    rows = [(0, "# Capítulo 1"), (1, "<tabla>Uno | Dos")]  # una fila de tabla recuerda la suya: «nuevo» es lo cambiado
    sheet = visual_sheet(rows)
    sheet.set_draft(rows, "# Capítulo 1\n\n<tabla>Uno nuevo | Dos", {})
    was = original_of(sheet.document().find("nuevo").block())
    text = sheet.content()
    sheet.close()
    assert was == "<tabla>Uno | Dos" and text.endswith("Uno nuevo | Dos"), (was, text)


def test_undo_of_a_chapter_survives_a_new_name():
    """Un capítulo renombrado fuera de su hoja («Contenido», la lista) perdía el Ctrl+Z de otras veces: se guardaba
    por su texto, con el título."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor

    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Alfa"), B("p", 1, "Uno."), B("heading", 2, "Beta"),
                                      B("p", 2, "Dos.")], [0, 2])

    def write(n, text):
        cursor = QTextCursor(editor.sheet.document().findBlockByNumber(n))
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        cursor.insertText(text)
    try:
        write(1, " más")
        editor.open_section(-1, -1)
        write(0, " 1")
        editor.save()
        root.update()
        window.retitle(lambda title: title.replace("Alfa 1", "Alfa 2"), "")
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        opened, can = editor.sheet.content(), editor.undo_btn.isEnabled()
        editor.do("undo")
        undone = editor.sheet.content()
        editor.win.done(0)
        next(iter(window.editor_history.values()))["row"] = 2  # como con un capítulo quitado delante: sigue siendo suyo
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        moved = editor.undo_btn.isEnabled()
        editor.win.done(0)
        # Un capítulo que dice lo mismo, en la fila que tenía aquel (como si se hubiera añadido delante): no es el suyo
        window.book.blocks[3] = B("p", 2, "Uno. más")
        editor = app.TextEditor(window, "2", *window.section_bounds(2))
        other = editor.undo_btn.isEnabled()
        editor.win.done(0)
    finally:
        window.close()
    assert opened == "# Alfa 2\n\nUno. más" and can and undone == "# Alfa 2\n\nUno.", (opened, can, undone)
    assert moved and not other, (moved, other)


def test_editor_draft_keeps_types_contents_and_page_header():
    """El borrador solo guardaba el texto de los capítulos: un Capítulo → Subtítulo, un renombrado en «Contenido» y
    la cabecera editada en «Código HTML» se perdían si la aplicación se cerraba sin aceptar. Ahora vuelven, y con
    «Deshacer de todo el libro» lo recuperado se deshace como lo demás."""
    from lnc.ventana import app
    from lnc.util import sidefiles
    from PySide6.QtGui import QTextCursor

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("heading", 2, "Parte dos"), B("p", 2, "Dos.")]
    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0, 2]))
    path = sidefiles.draft_path(window.pdf)
    asked = []
    saved = app.messagebox.askyesno
    app.messagebox.askyesno = lambda title, message, **kw: asked.append(message) or True
    try:
        editor = app.TextEditor(window, "2", *window.section_bounds(2))
        editor.sheet.setTextCursor(QTextCursor(editor.sheet.document().firstBlock()))
        editor.sheet.set_heading("Subtítulo")  # solo el tipo
        editor.show_view(1)  # la cabecera de la página: otro <title>
        root.update()
        code = editor.code.toPlainText()
        cursor = editor.code.document().find("Parte dos</title>")
        cursor.insertText("Parte 2</title>")
        waiting = "draft" in editor.pending  # la cabecera no pasa a la hoja: el código también pide el borrador
        editor.write_draft()
        typing = path.read_text(encoding="utf-8")
        editor.show_view(0)
        root.update()
        editor.open_section(-1, -1)  # «Contenido»: renombrar el capítulo 1
        cursor = QTextCursor(editor.sheet.document().firstBlock())
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        cursor.insertText(" bis")
        editor.write_draft()
        written = path.exists()
        draft = path.read_text(encoding="utf-8") if written else ""
        editor.win.done(0)
        path.write_text(draft, encoding="utf-8")  # como si la aplicación se hubiera cerrado de golpe
        window.settings["editor_undo"] = app.UNDO_SCOPES[1]
        editor = app.TextEditor(window, "2", *window.section_bounds(2))
        level = editor.sheet.heading_level()
        shell = editor.shells.get(window.section_bounds(2))
        toc = editor.sheet.dumped(editor.pages[(-1, -1)]["doc"]) if (-1, -1) in editor.pages else ""
        editor.sheet.setTextCursor(QTextCursor(editor.sheet.document().lastBlock()))
        editor.sheet.textCursor().insertText(" más")
        steps = list(editor.book_undo)
        editor.open_section(0, 2)  # el renombrado en «Contenido» se ve ya en su capítulo, sin esperar a Aceptar
        chapter = editor.sheet.content()
        editor.save()
        rows = {window.tree.set(i, "title"): window.tree.set(i, "inc") for i in window.tree.get_children()}
        head = window.book.blocks[2].shell
    finally:
        app.messagebox.askyesno = saved
        window.close()
    assert "<title>Parte dos</title>" in code, code[:300]
    assert waiting and "Parte 2</title>" in typing, (waiting, typing)  # aún en el código, sin volver a la hoja
    assert written and asked, (written, asked)
    assert level == "Subtítulo" and shell and "Parte 2" in shell[1], (level, shell)
    assert "Capítulo 1 bis" in toc and chapter == "# Capítulo 1 bis\n\nUno.", (toc, chapter)
    assert steps[-1:] == [(2, 4)], steps  # lo escrito en lo recuperado, en «Deshacer de todo el libro»
    assert rows.get("Parte dos") == app.OFF and "Capítulo 1 bis" in rows, rows
    assert head and "Parte 2" in head[1], head


def test_book_wide_undo_redoes_what_was_accepted_before():
    """Deshacer de todo el libro, tras aceptar un capítulo y reabrir el editor: Ctrl+Z hasta el principio y Ctrl+Y hasta
    el final dejaban sin rehacer lo de la otra vez, porque lo último rehecho era de otro capítulo."""
    from PySide6.QtGui import QTextCursor
    from lnc.ventana import app
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("heading", 2, "Capítulo 2"),
                                      B("p", 2, "Dos.")], [0, 2])

    def write(words):
        for word in words:  # cada una, un paso del deshacer
            cursor = QTextCursor(editor.sheet.document().lastBlock())
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            cursor.insertText(word)

    def texts():
        return [editor.sheet.dumped(page["doc"]) for _, page in sorted(editor.pages.items())]
    try:
        window.settings["editor_undo"] = app.UNDO_SCOPES[1]
        write((" a", " b"))
        editor.save()
        root.update()
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        write((" c",))
        editor.open_section(*window.section_bounds(2))
        write((" d",))
        edited, start = texts(), None
        for name, button in (("undo", editor.undo_btn), ("redo", editor.redo_btn)):
            for _ in range(20):
                if button.isEnabled():
                    editor.do(name)
            start = start or texts()
        again = texts()
        editor.win.done(0)
    finally:
        window.close()
    assert start[0].endswith("Uno.") and start[1].endswith("Dos."), start
    assert edited[0].endswith("Uno. a b c") and edited[1].endswith("Dos. d") and again == edited, (edited, again)


def test_undo_next_to_a_moved_paragraph_keeps_the_redo():
    """Un párrafo repetido más abajo y borrado de su sitio, y algo escrito en él. Al deshacer, la hoja le devolvía su
    bloque del libro como un cambio nuevo: Ctrl+Y ya no rehacía nada y «Aceptar», que recorre el deshacer para
    guardarlo, perdía lo escrito."""
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 1, "Dos."),
                                      B("p", 1, "Tres.")], [0])
    try:
        doc = editor.sheet.document()
        end = QTextCursor(doc)
        end.movePosition(QTextCursor.MoveOperation.End)
        end.insertBlock()
        end.insertText("Dos.")
        gone = QTextCursor(doc.find("Uno."))
        gone.setPosition(gone.selectionEnd())
        gone.setPosition(doc.find("Dos.").selectionEnd(), QTextCursor.MoveMode.KeepAnchor)
        gone.removeSelectedText()
        end.movePosition(QTextCursor.MoveOperation.End)
        end.insertText(" escrito")
        written = editor.sheet.dumped(doc)
        editor.do("undo")
        undone, more = editor.sheet.dumped(doc), doc.isRedoAvailable()
        editor.do("redo")
        again = editor.sheet.dumped(doc)
        end.movePosition(QTextCursor.MoveOperation.End)
        end.insertText(" más")
        editor.save()
        saved = [b.html for b in window.book.blocks]
    finally:
        window.close()
    assert written.endswith("Tres.\n\nDos. escrito") and undone.endswith("Tres.\n\nDos."), (written, undone)
    assert saved[-1].startswith("Dos. escrito") and saved[-1].endswith("más"), saved
    assert more and again == written, (more, again)


def test_an_illustration_mark_written_by_hand_stays_as_text():
    """«[Ilustración 1]» escrito en un párrafo, sin ser el bloque 1 una ilustración: al aceptar salía un separador con
    el texto de ese bloque."""
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 1, "Dos."),
                                      B("p", 1, "Tres.")], [0])
    try:
        cursor = QTextCursor(editor.sheet.document().lastBlock())
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        cursor.insertBlock()
        cursor.insertText("[Ilustración 1]")
        editor.save()
        saved = [(b.kind, b.html) for b in window.book.blocks]
    finally:
        window.close()
    assert saved[-2:] == [("p", "Tres."), ("p", "[Ilustración 1]")], saved


def test_redo_survives_zoom_and_other_chapters():
    """Deshacer y cambiar el tamaño de la letra, o pasar a un capítulo deshecho, ponía el margen de sus títulos como
    un paso nuevo: Ctrl+Y ya no rehacía nada (ni lo de los otros capítulos, con «Todo el libro»), y tras escribir y
    cambiar el tamaño, el primer Ctrl+Z no hacía nada a la vista."""
    from unittest.mock import patch
    from PySide6.QtGui import QTextCursor
    from lnc.ventana import app
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("heading", 2, "Capítulo 2"),
                                      B("p", 2, "Dos.")], [0, 2])
    try:
        window.settings["editor_undo"] = app.UNDO_SCOPES[1]
        for start, word in ((0, " a"), (2, " b"), (0, " c")):
            editor.open_section(*window.section_bounds(start))
            cursor = QTextCursor(editor.sheet.document().lastBlock())
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            cursor.insertText(word)
            editor.sheet.set_zoom(100 if word == " b" else 170)
        noted = len(editor.book_undo)
        for name, zoom in (("undo", 130), ("redo", 100)):
            for _ in range(3):
                editor.do(name)
            texts = [editor.sheet.dumped(page["doc"]) for _, page in sorted(editor.pages.items())]
            if name == "undo":
                undone = texts
                editor.sheet.set_zoom(zoom)
        styled = []  # un estilo propio nuevo, el tamaño y Ctrl+Z: el estilo se quedaba en el libro sin su párrafo
        window.settings["editor_undo"] = app.UNDO_SCOPES[0]
        with patch("lnc.qt.qtk.ask_line", return_value="Propio"):
            editor.new_named_style()
        editor.sheet.set_zoom(170)
        for name in ("undo", "redo", "undo"):
            editor.do(name)
            styled.append((len(editor.named_styles()), "est-propio" in editor.sheet.dumped(editor.sheet.document())))
        editor.win.done(0)
    finally:
        window.close()
    assert noted == 3, noted  # el margen va en el paso de la edición, no es otro
    assert undone[0].endswith("Uno.") and undone[1].endswith("Dos."), undone
    assert texts[0].endswith("Uno. a c") and texts[1].endswith("Dos. b"), texts
    assert styled == [(0, False), (1, True), (0, False)], styled


def test_undo_takes_the_last_letter_before_a_renamed_style():
    """Cambiar el nombre de un estilo propio y escribir: Ctrl+Z quita antes lo escrito."""
    from PySide6.QtGui import QTextCursor
    from lnc.ventana import app
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno.")], [0])
    try:
        editor.win.done(0)
        window.book.named_styles = convert.clean_named_styles([{"id": "est-propio", "name": "Propio", "props": {}}])
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        editor.change_named_style("est-propio", name="Otro")
        QTextCursor(editor.sheet.document().lastBlock()).insertText("x")
        editor.do("undo")
        left = editor.sheet.document().lastBlock().text(), editor.named_styles()[0]["name"]
        editor.win.done(0)
    finally:
        window.close()
    assert left == ("Uno.", "Otro"), left


def test_accept_keeps_the_only_step_left_to_redo():
    """Escribir una vez, deshacerlo y aceptar: al reabrir, Ctrl+Y no lo recuperaba (Qt da 0 pasos por rehacer con uno
    solo). Rehacer un estilo propio deshecho devolvía el párrafo con una clase sin definir. Y deshacer lo de otra vez
    y escribir otra cosa no se guardaba en el historial, por dejar los mismos pasos."""
    from unittest.mock import patch
    from PySide6.QtGui import QTextCursor
    from lnc.ventana import app
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "* * *", opening="<p>"),
                                      B("p", 1, "* * *", opening="<p>"), B("p", 1, "Dos."),
                                      B("heading", 2, "Capítulo 2"), B("p", 2, "Otro.")], [0, 4])

    def again():
        editor.save()
        root.update()
        return app.TextEditor(window, "0", *window.section_bounds(0))
    redone = []
    try:
        for style in (False, True):
            sheet = editor.sheet
            cursor = QTextCursor(sheet.document().lastBlock())
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            if style:
                cursor.setPosition(sheet.document().findBlockByNumber(1).position())
                sheet.setTextCursor(cursor)
                with patch("lnc.qt.qtk.ask_line", return_value="Propio"):
                    editor.new_named_style()
                assert "est-propio" in sheet.dumped(sheet.document())
            else:
                cursor.insertText(" escrito")
            editor.do("undo")
            if style:  # escribir en otro capítulo quita el estilo de lo que se puede rehacer
                editor.open_section(*window.section_bounds(4))
                QTextCursor(editor.sheet.document().lastBlock()).insertText("Y ")
            editor = again()
            assert style or editor.redo_btn.isEnabled()
            editor.do("redo")
            redone.append(editor.sheet.dumped(editor.sheet.document()))
        first = editor.sheet.dumped(editor.sheet.document())
        for word in (" A", " B"):
            editor.sheet.set_text(first + word)
        editor = again()
        editor.do("undo")
        editor.sheet.set_text(first)
        editor = again()
        editor.do("undo")
        back = editor.sheet.dumped(editor.sheet.document())
        editor.win.done(0)
    finally:
        window.close()
    assert redone[0].endswith("Dos. escrito") and "est-" not in redone[1], redone
    assert redone[1].count("\n<p>* * *") == 2, redone  # unos asteriscos que son texto no pasan a separador
    assert back.endswith("A"), back


def test_editor_draft_written_while_spelling_repaints():
    """La ortografía repinta la hoja y avisa de cambios sin parar mientras revisa el libro: el borrador se escribe
    igual a los 5 s del primer cambio, no espera a que la hoja se quede quieta (con ella, nunca se escribía)."""
    from PySide6.QtTest import QTest
    from lnc.ventana import app
    from lnc.editor import texteditor
    from lnc.util import sidefiles

    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno.")], [0])
    draft_ms, texteditor.window.DRAFT_MS = texteditor.window.DRAFT_MS, 500  # con la espera real (5 s) la prueba tardaba 6 s
    try:
        QTest.keyClicks(editor.sheet, "hola ")
        for _ in range(15):  # 1,5 s de repintados, uno cada 100 ms: más que la espera del borrador
            editor.sheet.textChanged.emit()
            QTest.qWait(100)
    finally:
        texteditor.window.DRAFT_MS = draft_ms
    written = sidefiles.draft_path(window.pdf).exists()
    editor.win.done(0)
    window.close()
    assert written, "el borrador no se escribió mientras la hoja avisaba de cambios"


def test_editor_resume_bar_goes_where_you_left():
    """Al cerrar el editor se recuerda el párrafo del cursor, también en la revisión; abrirlo en otro capítulo
    ofrece «Lo dejaste en «Capítulo 2»» e «Ir allí» lleva a ese párrafo. En el mismo capítulo no sale la barra."""
    from PySide6.QtGui import QTextCursor
    from lnc.ventana import app

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("heading", 2, "Capítulo 2"), B("p", 2, "Dos."),
              B("p", 2, "Tres.")]
    root, window, editor = editor_on(blocks, [0, 2])
    editor.open_section(*window.section_bounds(2), 4)
    editor.win.done(0)
    remembered = window.editor_at
    saved = window.review_state()["editor_at"]
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    shown = not editor.resume_frame.isHidden() and "«Capítulo 2»" in editor.resume_label.text()
    editor.resume_go.click()
    went = editor.current == window.section_bounds(2) and editor.sheet.current_source() == 4
    hidden_after = editor.resume_frame.isHidden()
    editor.win.done(0)
    editor = app.TextEditor(window, "2", *window.section_bounds(2))
    same_chapter = editor.resume_frame.isHidden()
    editor.win.done(0)
    window.close()
    assert remembered == 4 and saved == 4, (remembered, saved)
    assert shown and went and hidden_after and same_chapter, (shown, went, hidden_after, same_chapter)


def test_window_editor_split_back_keeps_paragraph_source():
    """Unir dos párrafos (Retroceso) y volver a partirlos (Intro) donde estaban: el segundo recupera su origen, la
    vista del PDF lo recuadra a él y no al primero, y se guarda como estaba (sin cambios). Ctrl+Z deshace todo."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    from lnc.editor import editor as ed

    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Primer párrafo."),
                                      B("p", 2, "Segundo párrafo."), B("p", 3, "Tercero.")], [0])
    sheet = editor.sheet
    before = sheet.content()
    second = sheet.document().findBlockByNumber(2)
    cursor = QTextCursor(second)
    sheet.setTextCursor(cursor)
    QTest.keyClick(sheet, Qt.Key.Key_Backspace)  # une «Segundo» al primero
    root.update()
    joined = sheet.document().blockCount()
    QTest.keyClick(sheet, Qt.Key.Key_Return)  # lo vuelve a partir en el mismo sitio
    root.update()
    block = sheet.textCursor().block()
    source, shown = ed.source_of(block), editor.source_block()
    changed = [b.text() for b in sheet.changed_blocks()]
    after = sheet.content()
    for _ in range(2):
        QTest.keyClick(sheet, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    undone = sheet.content()
    editor.win.done(0)
    window.close()
    assert joined == 3 and block.text() == "Segundo párrafo.", (joined, block.text())
    assert source == 2 and shown == 2, (source, shown)
    assert changed == [] and after == before, (changed, after)
    assert undone == before, undone


def test_window_editor_joined_paragraphs_box_both():
    """Dos párrafos unidos en el editor: la vista del PDF recuadra los dos originales, no solo el primero. Un
    párrafo borrado no entra en el recuadro del anterior."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest

    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"),
                                      B("p", 1, "Primer párrafo.", rect=(72, 100, 300, 120)),
                                      B("p", 1, "Segundo párrafo.", rect=(80, 130, 320, 150)),
                                      B("p", 1, "Tercero.", rect=(72, 160, 200, 180)),
                                      B("p", 1, "Cuarto.", rect=(72, 190, 200, 210))], [0])
    sheet = editor.sheet
    sheet.setTextCursor(QTextCursor(sheet.document().findBlockByNumber(2)))
    QTest.keyClick(sheet, Qt.Key.Key_Backspace)  # «Segundo» se une a «Primer»
    root.update()
    editor.draw_source()
    joined = tuple(editor.box) if editor.box else None
    cursor = QTextCursor(sheet.document().findBlockByNumber(2))  # «Tercero»: se borra entero
    cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
    cursor.removeSelectedText()
    sheet.setTextCursor(QTextCursor(sheet.document().findBlockByNumber(1)))
    root.update()
    editor.draw_source()
    after_delete = tuple(editor.box) if editor.box else None
    editor.win.done(0)
    window.close()
    assert joined == (72, 100, 320, 150), joined
    assert after_delete == (72, 100, 320, 150), after_delete


def test_window_editor_joined_paragraphs_box_their_lines():
    """Con las líneas del PDF de cada párrafo (Farming Life 1, pág. 32): unir dos recuadra justo las líneas de los
    dos; partir el unido recuadra las del trozo; unir uno partido por un salto de página recuadra su línea y su
    trozo de la página siguiente. Antes se recuadraban líneas de los párrafos vecinos."""
    from PySide6.QtGui import QTextCursor

    B = convert.Block
    first, second = "Uno dos tres cuatro cinco seis siete ocho.", "Nueve diez once doce trece catorce."
    root, window, editor = editor_on([
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Antes del todo.", lines=((1, 30, 80, 500, 95, 15),)),
        B("p", 1, first, lines=((1, 30, 100, 500, 115, 24), (1, 30, 120, 300, 135, 17))),
        B("p", 1, second, lines=((1, 30, 150, 500, 165, 35),)),
        B("p", 1, "Partido por la", lines=((1, 30, 700, 200, 715, 14),)),
        B("p", 2, "página siguiente.", lines=((2, 30, 50, 300, 65, 17),)),
        B("p", 2, "Después.", lines=((2, 30, 80, 200, 95, 8),))], [0])
    sheet = editor.sheet

    def box_at(n, at=0):
        cursor = QTextCursor(sheet.document().findBlockByNumber(n))
        cursor.setPosition(cursor.position() + at)
        sheet.setTextCursor(cursor)
        root.update()
        editor.draw_source()
        return (tuple(editor.box) if editor.box else None), (tuple(editor.more[1]) if editor.more else None)

    sheet.setTextCursor(QTextCursor(sheet.document().findBlockByNumber(2)))
    sheet.join_next()
    joined = box_at(2)
    block = sheet.document().findBlockByNumber(2)
    cursor = QTextCursor(block)
    cursor.setPosition(block.position() + block.text().index("Nueve"))
    sheet.setTextCursor(cursor)
    sheet.split_here()
    tail = box_at(3)
    sheet.setTextCursor(QTextCursor(sheet.document().findBlockByNumber(4)))
    sheet.join_next()
    pages = box_at(4)
    editor.win.done(0)
    window.close()
    assert joined == ((30, 100, 500, 165), None), joined
    assert tail == ((30, 150, 500, 165), None), tail
    assert pages == ((30, 700, 200, 715), (30, 50, 300, 65)), pages


def test_text_editor_find_box_keeps_to_lines_of_a_stretched_font():
    """Una fuente que estira su caja (Cambria con /Ascent 3117 /Descent -2464, Farming Life 1, pág. 32): search_for
    da cajas que abarcan tres líneas. El recuadro del párrafo va de su primera a su última línea, sin los vecinos."""
    from lnc.ventana import app

    doc = pymupdf.open()
    page = doc.new_page()
    for y, text in ((100, "Antes del todo y algo mas aqui."), (121, "He logrado hacer fuego, pero he escuchado"),
                    (142, "que los animales no le temen nada."), (163, "Despues viene otro parrafo largo.")):
        page.insert_text((72, y), text, fontname="tiro", fontsize=12)
    page = stretched_times(doc)[0]
    tall = page.search_for("He logrado")[0].height
    box = app.TextEditor.find_box(page, convert.Block(
        "p", 1, "He logrado hacer fuego, pero he escuchado que los animales no le temen nada."))
    assert tall > 40, tall  # la fuente sí estira la caja: si no, la prueba no prueba nada
    assert box and 121 - 12 - 1 <= box.y0 <= 121 - 8 and 142 <= box.y1 <= 142 + 5 and box.x1 > 250, box


def test_window_editor_joined_and_rewritten_or_repeated_box_their_lines():
    """Un párrafo unido y muy reescrito sigue recuadrando las líneas de los dos; un bloque partido en dos trozos
    iguales («Sí, claro. Sí, claro.») recuadra en cada trozo su línea, no se rinde."""
    from PySide6.QtGui import QTextCursor

    B = convert.Block
    root, window, editor = editor_on([
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Uno dos tres cuatro.", lines=((1, 30, 100, 500, 115, 20),)),
        B("p", 1, "Cinco seis siete ocho nueve diez once doce.", lines=((1, 30, 120, 500, 135, 43),)),
        B("p", 1, "Sí, claro. Sí, claro.", lines=((1, 30, 160, 200, 175, 10), (1, 30, 180, 200, 195, 10))),
        B("p", 1, "Fin.", lines=((1, 30, 220, 100, 235, 4),))], [0])
    sheet = editor.sheet

    def box_at(n):
        sheet.setTextCursor(QTextCursor(sheet.document().findBlockByNumber(n)))
        root.update()
        editor.draw_source()
        return tuple(editor.box) if editor.box else None

    sheet.setTextCursor(QTextCursor(sheet.document().findBlockByNumber(1)))
    sheet.join_next()
    cursor = QTextCursor(sheet.document().findBlockByNumber(1))
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
    # empieza aún como el segundo (así se sabe unido), pero se parece a los dos menos de la mitad
    cursor.insertText("Algo distinto por completo y largo de verdad hoy. Cinco seis siete ocho nueve, luego otra cosa.")
    rewritten = box_at(1)
    block = sheet.document().findBlockByNumber(2)
    cursor = QTextCursor(block)
    cursor.setPosition(block.position() + block.text().rindex("Sí"))
    sheet.setTextCursor(cursor)
    sheet.split_here()
    first, second = box_at(2), box_at(3)
    editor.win.done(0)
    window.close()
    assert rewritten == (30, 100, 500, 135), rewritten
    assert (first, second) == ((30, 160, 200, 175), (30, 180, 200, 195)), (first, second)


def test_window_editor_original_boxes_changed_paragraphs_when_showing_changes():
    """«Mostrar cambios» encendido: el original recuadra también los otros párrafos cambiados de su página y sus
    palabras cambiadas (no solo el del cursor). Apagado, solo el del cursor."""
    from lnc.ventana import app

    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Uno dos tres cuatro.", 11, "helv"), (72, 130, "Cinco seis siete ocho.", 11, "helv"),
                      (72, 160, "Nueve diez once.", 11, "helv")])
    root, window = visible_window()
    window.pdf = TMP / f"cambios-{time_ns()}.pdf"
    doc.save(window.pdf)
    B = convert.Block
    window.show_book(convert.Book("Libro", "", b"", [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Uno dos tres cuatro.", lines=((1, 72, 89, 300, 104, 20),)),
        B("p", 1, "Cinco seis siete ocho.", lines=((1, 72, 119, 300, 134, 22),)),
        B("p", 1, "Nueve diez once.", lines=((1, 72, 149, 300, 164, 16),))], [0]))
    window.tree.selection_set("0")
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    sheet = editor.sheet
    sheet.goto_source(2)
    cursor = sheet.textCursor()
    block = cursor.block()
    cursor.setPosition(block.position() + block.text().index("seis"))
    cursor.setPosition(block.position() + block.text().index("seis") + 4, cursor.MoveMode.KeepAnchor)
    cursor.insertText("cien")
    sheet.goto_source(1)
    root.update()
    editor.draw_source()
    off = list(editor.source_changes)
    editor.show_changes_action.setChecked(True)
    root.update()
    on = [(n, tuple(round(v) for v in r)) for n, r in editor.source_changes]
    marks = len(editor.canvas.marks)
    seis = window.pdf_doc[0].search_for("seis")[0] & pymupdf.Rect(72, 119, 300, 134)  # la palabra, en su línea
    seis = tuple(round(v) for v in seis)
    editor.show_changes_action.setChecked(False)
    root.update()
    after = list(editor.source_changes)
    editor.win.done(0)
    window.close()
    assert off == [] and after == [], (off, after)
    assert on == [(0, (72, 119, 300, 134)), (0, seis)], (on, seis)
    assert marks == 3, marks  # el del cursor, el párrafo cambiado y su palabra


def test_history_and_draft_from_before_escaped_attributes_still_match():
    """Hasta PR #58 section_text daba los atributos sin escapar («?a=1&b=2»); ahora «&amp;». El deshacer guardado
    entonces y un borrador de entonces siguen encajando con el capítulo de ahora."""
    from lnc.editor.texteditor import history
    old = 'Ver <a href="https://e.com/?a=1&b=2">web</a>.\n\nOtro párrafo.'
    new = 'Ver <a href="https://e.com/?a=1&amp;b=2">web</a>.\n\nOtro párrafo.'
    assert history._history_key(old) == history._history_key(new)
    assert history.same_tags('<span title="La &quot;A&quot;">x</span> &lt;b> y &amp;') == \
        '<span title="La "A"">x</span> &lt;b> y &amp;'  # el texto fuera de las etiquetas, igual
    stored = {}
    history.history_add(stored, [old, old + "\n\nNuevo."], 1, old)
    entry = history.history_entry(stored, new + "\n\nNuevo.")
    assert entry is not None and entry[1] == 1, entry


def test_editor_says_once_when_a_chapter_has_scripts():
    """La vista no ejecuta el JavaScript del libro: si el capítulo lo trae, la barra lo dice una vez por capítulo
    (el EPUB lo conserva); sin <script>, nada."""
    from types import SimpleNamespace
    from lnc.editor.texteditor.side_panel import SidePanelMixin
    said = []
    ed = SimpleNamespace(current=(3, 9), tell=said.append)
    SidePanelMixin.note_scripts(ed, b"<html><body><p>Hola</p></body></html>")
    SidePanelMixin.note_scripts(ed, b"<html><head><SCRIPT src='a.js'/></head></html>")
    SidePanelMixin.note_scripts(ed, b"<script>x()</script>")
    ed.current = (9, 12)
    SidePanelMixin.note_scripts(ed, b"<script>x()</script>")
    SidePanelMixin.note_scripts(ed, None)
    assert len(said) == 2 and "JavaScript" in said[0], said


def test_old_history_shows_untouched_link_as_unchanged():
    """El deshacer guardado antes de PR #58 trae los atributos sin escapar («?a=1&b=2»). Al reabrir, sus versiones
    pasan al formato de ahora («&amp;b=2»): «Mostrar cambios» ya no marca como cambiado el párrafo del enlace, que no
    se tocó, y sí el que cambió. Un borrador de entonces igual."""
    from lnc.ventana import app
    from lnc.editor.texteditor import history
    from lnc.editor import editor as ed
    B = convert.Block
    link = 'Ver <a href="https://e.com/?a=1&amp;b=2">web</a>.'
    # el libro de ahora: el enlace se quitó en una sesión de antes, que guardó su deshacer
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Ver web."), B("p", 1, "Uno.")], [0])
    try:
        editor.win.done(0)
        now = convert.section_text(window.book, 0, 3)
        old_first = now.replace("Ver web.", history.same_tags(link))  # como lo guardaba la versión de antes
        history.history_add(window.editor_history, [old_first, now], 1, old_first)
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        editor.sheet.undo()  # Ctrl+Z hasta el principio: la hoja vuelve a tener el enlace
        root.update()
        back = [x for x in ed.dump(editor.sheet.document()).split("\n\n") if x.strip()]
        baseline = editor.sheet.look.baseline
        editor.win.done(0)
    finally:
        window.close()
    assert link in back, back
    # «Mostrar cambios» compara con el principio: el enlace es igual, no un cambio
    assert [x for x in back if x not in baseline] == [], (back, baseline)
    assert history.escaped_tags('<a href="?a=1&b=2" title="x &amp; y">a & b</a>') == \
        '<a href="?a=1&amp;b=2" title="x &amp; y">a & b</a>'  # solo dentro de etiquetas, y sin escapar dos veces


def test_window_all_changes_shows_a_table_apart_from_the_paragraph_above():
    """«Ver todos los cambios» con un párrafo cambiado y una tabla nueva debajo: salía un solo cambio, el párrafo de
    antes frente a la tabla y el párrafo de ahora. Ahora son dos: el párrafo con su cambio y la tabla puesta sola."""
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "La historia comenzó."),
                                      B("p", 1, "Dos.")], [0])
    block = editor.sheet.document().findBlockByNumber(1)
    cursor = QTextCursor(block)
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    cursor.insertText(" kkk")
    editor.sheet.setTextCursor(QTextCursor(block))
    editor.sheet.set_table([["Columna 1", "Columna 2"], ["Celda 1", "Celda 2"]], head=True)
    found = editor.all_changes()
    editor.win.done(0)
    window.close()
    diffs = found[0][3]
    assert [(before, after.split("\n")[0]) for before, after, _ in diffs] == [
        ("La historia comenzó.", "La historia comenzó. kkk"), ("", "<tabla cabecera>Columna 1 | Columna 2")], diffs
    assert diffs[1][1].count("<tabla") == 2 and diffs[1][2] == diffs[0][2] + 1, diffs


def test_window_web_sheet_menu_offers_the_table_actions():
    """Clic derecho en una tabla de la hoja web: «Editar tabla…», «Quitar tabla» y el submenú «Tabla», como en la
    hoja de Qt; antes solo los tenía la cinta. «Quitar tabla» quita la del cursor (el de la web, que on_sheet trae)."""
    from PySide6.QtGui import QTextCursor
    from PySide6.QtWidgets import QMenu
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 1, "Dos.")], [0])
    editor.sheet.setTextCursor(QTextCursor(editor.sheet.document().findBlockByNumber(1)))
    editor.sheet.set_table([["A", "B"], ["C", "D"]], head=False)
    menu = QMenu(editor.win)
    editor.web_menu_more(menu, {"home": 2}, "A", "")
    names = [a.text() for a in menu.actions()]
    sub = next((a.menu() for a in menu.actions() if a.text() == "Tabla"), None)
    inner = [a.text() for a in sub.actions()] if sub else []
    plain = QMenu(editor.win)
    editor.web_menu_more(plain, {"home": 1}, "Uno", "")
    outside = [a.text() for a in plain.actions()]
    next(a for a in menu.actions() if a.text() == "Quitar tabla").trigger()
    after = editor.sheet.content()
    editor.win.done(0)
    window.close()
    assert "Editar tabla…" in names and "Quitar tabla" in names and "Insertar fila abajo" in inner, (names, inner)
    assert "Quitar tabla" not in outside, outside
    assert "tabla" not in after and "Uno." in after and "Dos." in after, after


def test_reopened_editor_backspace_and_delete_still_work():
    """Reabierto (ventana reutilizada), Retroceso y Supr en la hoja funcionan: el reinicio de la sesión ponía
    sheet.table_key = None, que tapaba el método y cada tecla daba «'NoneType' object is not callable»."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest

    _, window = visible_window()
    editor_book(window)
    window.tree.selection_set("0")
    ed = window.edit_text()
    try:
        assert ed.win.close()
        again = window.edit_text()
        assert again is ed
        doc = ed.sheet.document()
        block = doc.findBlockByNumber(1)
        before = block.text()
        cursor = QTextCursor(block)
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        ed.sheet.setTextCursor(cursor)
        QTest.keyClick(ed.sheet, Qt.Key.Key_Backspace)
        assert doc.findBlockByNumber(1).text() == before[:-1]
        ed.sheet.setTextCursor(QTextCursor(doc.findBlockByNumber(1)))
        QTest.keyClick(ed.sheet, Qt.Key.Key_Delete)
        assert doc.findBlockByNumber(1).text() == before[1:-1]
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_window_all_changes_shows_format_returns_and_frames():
    """«Ver todos los cambios»: poner negrita o color no salía (el texto era igual); volver a un párrafo tras cambiar
    otro contaba un solo cambio; y un recuadro salía como texto suelto. Ahora el formato se ve y se nombra, cada
    vuelta a un párrafo es otro cambio y el recuadro sale en su caja con sus colores."""
    from lnc.ventana import app
    from lnc.qt import theme
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno dos tres."),
                                      B("p", 1, "Cuatro cinco."), B("p", 1, "Seis.")], [0])
    sheet = editor.sheet

    def pick(n, start, end):
        block = sheet.document().findBlockByNumber(n)
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + start)
        cursor.setPosition(block.position() + end, QTextCursor.MoveMode.KeepAnchor)
        sheet.setTextCursor(cursor)

    pick(1, 4, 7)
    sheet.toggle_bold()
    pick(2, 0, 0)
    sheet.textCursor().insertText("Hola ")
    pick(1, 0, 3)
    sheet.set_color("#c00000")
    pick(3, 0, 2)
    sheet.set_frame("carta")
    found = editor.all_changes()
    editor.show_all_changes()
    view = editor.changes_window.findChild(app.QTextBrowser)
    shown, page = view.toPlainText(), view.toHtml()
    editor.changes_window.close()
    editor.win.done(0)
    window.close()
    diffs = found[0][3]
    assert [(before, after) for before, after, _ in diffs] == [
        ("Uno dos tres.", "Uno <b>dos</b> tres."),
        ("Uno <b>dos</b> tres.", '<span style="color: #c00000">Uno</span> <b>dos</b> tres.'),
        ("Cuatro cinco.", "Hola Cuatro cinco."), ("Seis.", "<marco carta>Seis.")], diffs
    assert "4 cambios" in shown and "negrita" in shown and "color de letra" in shown, shown
    assert "<marco" not in shown and "<b>" not in shown, shown
    assert "font-weight:700" in page.replace(" ", "") and "#c00000" in page, page
    assert theme.frame_colors(False)["carta"]["bg"] in page, page  # la caja de la carta, con su fondo
    from lnc.editor.texteditor import reviews
    nota, cita, bare = (reviews._frame_table(p) for p in ("<marco nota>", "<marco cita>", "<marco carta sin-borde>"))
    assert "border-left: 4px" in nota and "border-top" not in nota, nota  # la raya de la izquierda, como en la hoja
    assert "border-top" in cita and "border-bottom" in cita and "border-left" not in cita, cita
    assert "border" not in bare.split("<td")[1], bare


def test_window_editor_original_box_covers_only_the_split_piece():
    """Un párrafo unido del PDF partido en la hoja (sin guardar): el panel «Original» recuadra solo las líneas del
    trozo del cursor, por las líneas que el análisis guardó (Block.lines). Antes buscaba el texto en la página y,
    si ya salía en un párrafo anterior, recuadraba ese."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    rows = ["Me dio dos abrigos de lana gruesa.", "A primera vista eran iguales y", "Naturalmente no lo eran."]
    root, window = visible_window()
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo uno", 11, "helv"), (72, 115, rows[2], 11, "helv")]
             + [(72, 145 + 14 * i, t, 11, "helv") for i, t in enumerate(rows)])
    window.pdf = TMP / f"lineas-{time_ns()}.pdf"
    doc.save(window.pdf)
    page = doc[0]
    lines = tuple((1, *page.search_for(t)[-1], len(t)) for t in rows)
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capitulo uno"),
                                                     convert.Block("p", 1, rows[2]),
                                                     convert.Block("p", 1, " ".join(rows), lines=lines)], [0]))
    window.tree.selection_set("0")
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    cursor = QTextCursor(editor.sheet.document().findBlockByNumber(2))
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    cursor.movePosition(QTextCursor.MoveOperation.PreviousWord, n=4)
    cursor.insertBlock()
    editor.sheet.setTextCursor(cursor)
    root.update()
    editor.drawn = None
    editor.draw_source()
    boxed = tuple(editor.box) if editor.box else None
    editor.win.done(0)
    window.close()
    assert boxed == lines[2][1:5], (boxed, lines)


def test_window_editor_status_says_why_the_paragraph_opened():
    """La barra del editor dice por qué el motor abrió el párrafo del cursor («corte: sangría, aire»), para saber si
    un párrafo mal partido es cosa del PDF o del motor. Editado en la hoja ya no es decisión del motor: no lo dice."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    root, window = visible_window()
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo uno", 11, "helv"), (72, 130, "Primero.", 11, "helv"),
                      (72, 150, "Segundo.", 11, "helv")])
    window.pdf = TMP / f"motivo-{time_ns()}.pdf"
    doc.save(window.pdf)
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capitulo uno"),
                                                     convert.Block("p", 1, "Primero.", why=(10, ("sangría", "aire"))),
                                                     convert.Block("p", 1, "Segundo.")], [0]))
    window.tree.selection_set("0")
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    cursor = QTextCursor(editor.sheet.document().findBlockByNumber(1))
    editor.sheet.setTextCursor(cursor)
    editor.update_status()
    first = editor.status.text()
    editor.sheet.setTextCursor(QTextCursor(editor.sheet.document().findBlockByNumber(2)))
    editor.update_status()
    second = editor.status.text()
    cursor.insertText("Ya ")
    editor.sheet.setTextCursor(cursor)
    editor.update_status()
    edited = editor.status.text()
    editor.win.done(0)
    window.close()
    assert first.endswith("· corte: sangría, aire (10 puntos)"), first
    assert "corte" not in second and "corte" not in edited, (second, edited)


def test_window_editor_click_on_original_line_goes_to_that_sentence():
    """Un clic en una línea del panel «Original» lleva el cursor de la hoja a esa línea del párrafo (al principio de
    su primera palabra), no solo al párrafo: con las líneas del PDF que guardó el análisis (Block.lines)."""
    from lnc.ventana import app
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QTextCursor
    rows = ["Me dio dos abrigos de lana gruesa.", "A primera vista eran iguales y", "Naturalmente no lo eran."]
    root, window = visible_window()
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo uno", 11, "helv")] + [(72, 130 + 14 * i, t, 11, "helv")
                                                                for i, t in enumerate(rows)])
    window.pdf = TMP / f"clic-linea-{time_ns()}.pdf"
    doc.save(window.pdf)
    lines = tuple((1, *doc[0].search_for(t)[0], len(t)) for t in rows)
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capitulo uno"),
                                                     convert.Block("p", 1, " ".join(rows), lines=lines)], [0]))
    window.tree.selection_set("0")
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    editor.sheet.setTextCursor(QTextCursor(editor.sheet.document().findBlockByNumber(1)))
    editor.drawn = None
    editor.draw_source()
    third = lines[2]
    editor.pick_source(QPoint(round((third[1] + 20) * editor.page_zoom), round((third[2] + 5) * editor.page_zoom)))
    cursor = editor.sheet.textCursor()
    after = cursor.block().text()[cursor.positionInBlock():]
    editor.win.done(0)
    window.close()
    assert after == rows[2], after


def test_window_editor_original_marks_words_changed_in_the_sheet():
    """El panel «Original» marca en otro color las palabras del PDF que el párrafo de la hoja cambió o quitó, y la
    etiqueta cuenta las cambiadas y las añadidas. Puntuación, mayúsculas y palabras partidas con guion no cuentan."""
    _word_edits = convert.word_edits
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    r = pymupdf.Rect(0, 0, 1, 1)
    words = [(0, r, w) for w in ["El", "bien-", "venido", "dijo:", "—Hola", "Aegil-sama-", "Por"]]
    assert _word_edits(words, "el bienvenido dijo «hola» Aegil-sama- Por") == ([], 0)
    changed, added = _word_edits(words, "El bienvenido gritó: —Hola, amigo Aegil-sama- Por")
    assert len(changed) == 1 and added == 1, (changed, added)
    rows = ["Me dio dos abrigos de lana gruesa.", "A primera vista eran iguales."]
    root, window = visible_window()
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo uno", 11, "helv")] + [(72, 130 + 14 * i, t, 11, "helv")
                                                                for i, t in enumerate(rows)])
    window.pdf = TMP / f"marcas-{time_ns()}.pdf"
    doc.save(window.pdf)
    lines = tuple((1, *doc[0].search_for(t)[0], len(t)) for t in rows)
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capitulo uno"),
                                                     convert.Block("p", 1, " ".join(rows), lines=lines)], [0]))
    window.tree.selection_set("0")
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    cursor = QTextCursor(editor.sheet.document().findBlockByNumber(1))
    editor.sheet.setTextCursor(cursor)
    editor.drawn = None
    editor.draw_source()
    clean = (editor.source_edits, editor.page_label.text())
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    cursor.movePosition(QTextCursor.MoveOperation.PreviousWord, QTextCursor.MoveMode.KeepAnchor, 2)
    cursor.insertText("distintos del todo.")
    editor.sheet.setTextCursor(cursor)
    editor.drawn = None
    editor.draw_source()
    edits, label = editor.source_edits, editor.page_label.text()
    editor.win.done(0)
    window.close()
    assert clean == (([], 0), "Página 1 de 1"), clean
    assert len(edits[0]) == 1 and edits[1] == 2, edits
    assert label == "Página 1 de 1 · 1 palabra cambiada · 2 palabras añadidas", label


def test_window_editor_original_follows_split_at_page_break_and_deleted_twin():
    """Partir justo en el salto de página: el trozo de después enseña la página siguiente con su línea recuadrada
    (se quedaba en la de antes, sin recuadro). Borrar uno de dos «—Sí.» iguales: el que queda recuadra solo su
    línea (el borrado se tomaba por unido a él)."""
    from PySide6.QtGui import QTextCursor

    B = convert.Block
    root, window, editor = editor_on([
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Empieza en una pagina y sigue en la pagina dos.",
          lines=((1, 30, 700, 500, 715, 21), (2, 30, 50, 300, 65, 25))),
        B("p", 2, "—Sí.", lines=((2, 30, 80, 100, 95, 4),)),
        B("p", 2, "—Sí.", lines=((2, 30, 100, 100, 115, 4),)),
        B("p", 2, "Fin.", lines=((2, 30, 130, 100, 145, 4),))], [0])
    sheet = editor.sheet

    def box_at(n):
        sheet.setTextCursor(QTextCursor(sheet.document().findBlockByNumber(n)))
        root.update()
        editor.draw_source()
        return editor.page, (tuple(editor.box) if editor.box else None), editor.more

    block = sheet.document().findBlockByNumber(1)
    cursor = QTextCursor(block)
    cursor.setPosition(block.position() + block.text().index("y sigue"))
    sheet.setTextCursor(cursor)
    sheet.split_here()
    tail = box_at(2)
    cursor = QTextCursor(sheet.document().findBlockByNumber(3))
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    cursor.setPosition(sheet.document().findBlockByNumber(4).position() + 4, QTextCursor.MoveMode.KeepAnchor)
    cursor.removeSelectedText()
    twin = box_at(3)
    editor.win.done(0)
    window.close()
    assert tail == (1, (30, 50, 300, 65), None), tail
    assert twin[1] == (30, 80, 100, 95), twin


def test_window_editor_split_twins_after_a_note_box_their_own_lines():
    """Tres «Igual.» en tres líneas, con una nota larga tras el primero, partidos en la hoja: el segundo trozo
    recuadra la segunda línea (la nota contaba en la distancia y elegía la tercera)."""
    from PySide6.QtGui import QTextCursor

    B = convert.Block
    note = '<span class="nota">Una nota bastante larga de cuarenta letras</span>'
    root, window, editor = editor_on([
        B("heading", 1, "Capítulo 1"),
        B("p", 1, f"Igual.{note} Igual. Igual.",
          lines=((1, 30, 100, 100, 115, 6), (1, 30, 120, 100, 135, 6), (1, 30, 140, 100, 155, 6)))], [0])
    sheet = editor.sheet
    for _ in range(2):  # antes del último «Igual.» del primer trozo, dos veces
        block = sheet.document().findBlockByNumber(1)
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + block.text().rindex("Igual."))
        sheet.setTextCursor(cursor)
        sheet.split_here()
    sheet.setTextCursor(QTextCursor(sheet.document().findBlockByNumber(2)))
    root.update()
    editor.draw_source()
    box = tuple(editor.box) if editor.box else None
    editor.win.done(0)
    window.close()
    assert box == (30, 120, 100, 135), box


def test_window_editor_showing_changes_marks_a_long_paragraph_from_pages_before():
    """«Mostrar cambios» en la página 4 marca la palabra cambiada de un párrafo que empezó en la 1 (se descartaba
    por la página de su bloque, antes de mirar sus líneas)."""
    from lnc.ventana import app

    doc = pymupdf.open()
    add_page(doc, 1, [(72, 700, "Uno dos", 11, "helv")])
    add_page(doc, 2, [(72, 100, "tres cuatro", 11, "helv")])
    add_page(doc, 3, [(72, 100, "cinco seis", 11, "helv")])
    add_page(doc, 4, [(72, 100, "siete ocho.", 11, "helv"), (72, 130, "Otro parrafo.", 11, "helv")])
    root, window = visible_window()
    window.pdf = TMP / f"cambios-largo-{time_ns()}.pdf"
    doc.save(window.pdf)
    B = convert.Block
    window.show_book(convert.Book("Libro", "", b"", [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Uno dos tres cuatro cinco seis siete ocho.",
          lines=((1, 72, 689, 300, 704, 7), (2, 72, 89, 300, 104, 11), (3, 72, 89, 300, 104, 10),
                 (4, 72, 89, 300, 104, 11))),
        B("p", 4, "Otro parrafo.", lines=((4, 72, 119, 300, 134, 13),))], [0]))
    window.tree.selection_set("0")
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    sheet = editor.sheet
    sheet.goto_source(1)
    cursor = sheet.textCursor()
    block = cursor.block()
    cursor.setPosition(block.position() + block.text().index("ocho"))
    cursor.setPosition(block.position() + block.text().index("ocho") + 4, cursor.MoveMode.KeepAnchor)
    cursor.insertText("nueve")
    sheet.goto_source(2)
    editor.show_changes_action.setChecked(True)
    root.update()
    editor.draw_source()
    pages = {n for n, _ in editor.source_changes}
    editor.show_changes_action.setChecked(False)
    editor.win.done(0)
    window.close()
    assert 3 in pages, editor.source_changes


def test_window_editor_showing_changes_marks_a_joined_paragraph_on_its_last_page():
    """Un párrafo de la página 1 unido en la hoja a otro que llega a la 3, con una palabra cambiada en la 3:
    «Mostrar cambios» la marca también al ver la página 3 (el filtro miraba solo las líneas del primer bloque)."""
    from lnc.ventana import app

    doc = pymupdf.open()
    add_page(doc, 1, [(72, 600, "Primero corto.", 11, "helv"), (72, 700, "Uno dos", 11, "helv")])
    add_page(doc, 2, [(72, 100, "tres cuatro", 11, "helv")])
    add_page(doc, 3, [(72, 100, "cinco seis.", 11, "helv"), (72, 130, "Otro parrafo.", 11, "helv")])
    root, window = visible_window()
    window.pdf = TMP / f"cambios-unido-{time_ns()}.pdf"
    doc.save(window.pdf)
    B = convert.Block
    window.show_book(convert.Book("Libro", "", b"", [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Primero corto.", lines=((1, 72, 589, 300, 604, 14),)),
        B("p", 1, "Uno dos tres cuatro cinco seis.",
          lines=((1, 72, 689, 300, 704, 7), (2, 72, 89, 300, 104, 11), (3, 72, 89, 300, 104, 11))),
        B("p", 3, "Otro parrafo.", lines=((3, 72, 119, 300, 134, 13),))], [0]))
    window.tree.selection_set("0")
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    sheet = editor.sheet
    sheet.goto_source(1)
    sheet.join_next()
    cursor = sheet.textCursor()
    block = cursor.block()
    cursor.setPosition(block.position() + block.text().index("seis"))
    cursor.setPosition(block.position() + block.text().index("seis") + 4, cursor.MoveMode.KeepAnchor)
    cursor.insertText("siete")
    sheet.goto_source(3)
    editor.show_changes_action.setChecked(True)
    root.update()
    editor.draw_source()
    index, pages = editor.page, {n for n, _ in editor.source_changes}
    editor.show_changes_action.setChecked(False)
    editor.win.done(0)
    window.close()
    assert index == 2 and 2 in pages, (index, editor.source_changes)


def test_window_editor_showing_changes_skips_far_paragraphs_without_walking_the_sheet():
    """«Mostrar cambios» con muchos párrafos cambiados en otras páginas no recorre la hoja por cada uno (con un
    capítulo traducido tardaba segundos): solo el que puede llegar a la página mira sus unidos."""
    from lnc.ventana import app

    doc = pymupdf.open()
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1")]
    for n in range(1, 31):
        add_page(doc, n, [(72, 100, f"Parrafo {n} de prueba.", 11, "helv")])
        blocks.append(B("p", n, f"Parrafo {n} de prueba.", lines=((n, 72, 89, 300, 104, 20),)))
    root, window = visible_window()
    window.pdf = TMP / f"cambios-lejos-{time_ns()}.pdf"
    doc.save(window.pdf)
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    window.tree.selection_set("0")
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    sheet = editor.sheet
    for n in range(1, 31):
        sheet.goto_source(n)
        cursor = sheet.textCursor()
        block = cursor.block()
        cursor.setPosition(block.position() + block.text().index("prueba"))
        cursor.setPosition(block.position() + block.text().index("prueba") + 6, cursor.MoveMode.KeepAnchor)
        cursor.insertText("cambio")
    for n in range(1, 21, 2):  # y unidos de dos en dos lejos de la página: sus unidos no llegan a ella
        sheet.goto_source(n)
        cursor = sheet.textCursor()
        cursor.movePosition(cursor.MoveOperation.EndOfBlock)
        cursor.deleteChar()
        cursor.insertText(" ")
    sheet.goto_source(30)
    root.update()
    calls = []
    walk = sheet.current_sources
    sheet.current_sources = lambda *a: calls.append(1) or walk(*a)
    pages = {n for n, _ in editor.changes_on_source(28)}
    editor.win.done(0)
    window.close()
    assert len(calls) <= 4, len(calls)  # los de las páginas 28 y 29, y el de antes
    assert pages == {28}, pages


def test_window_editor_showing_changes_marks_paragraph_coming_from_previous_page():
    """«Mostrar cambios» en la página 2 marca también el párrafo cambiado que empieza al pie de la página 1 (se
    miraba solo la página de su bloque)."""
    from lnc.ventana import app

    doc = pymupdf.open()
    add_page(doc, 1, [(72, 700, "Uno dos tres", 11, "helv")])
    add_page(doc, 2, [(72, 100, "cuatro cinco seis.", 11, "helv"), (72, 130, "Otro parrafo.", 11, "helv")])
    root, window = visible_window()
    window.pdf = TMP / f"cambios-cruza-{time_ns()}.pdf"
    doc.save(window.pdf)
    B = convert.Block
    window.show_book(convert.Book("Libro", "", b"", [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Uno dos tres cuatro cinco seis.", lines=((1, 72, 689, 300, 704, 12), (2, 72, 89, 300, 104, 18))),
        B("p", 2, "Otro parrafo.", lines=((2, 72, 119, 300, 134, 13),))], [0]))
    window.tree.selection_set("0")
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    sheet = editor.sheet
    sheet.goto_source(1)
    cursor = sheet.textCursor()
    block = cursor.block()
    cursor.setPosition(block.position() + block.text().index("cinco"))
    cursor.setPosition(block.position() + block.text().index("cinco") + 5, cursor.MoveMode.KeepAnchor)
    cursor.insertText("cien")
    sheet.goto_source(2)
    editor.show_changes_action.setChecked(True)
    root.update()
    editor.draw_source()
    pages = {n for n, _ in editor.source_changes}
    editor.show_changes_action.setChecked(False)
    editor.win.done(0)
    window.close()
    assert 1 in pages, editor.source_changes


def test_deleting_a_style_in_many_chapters_lets_the_window_breathe():
    """Borrar un estilo usado en muchos capítulos los carga uno a uno: entre ellos la ventana pinta (sin congelarse)
    y la hoja sigue en el capítulo de antes; al final ningún párrafo lleva la clase."""
    from unittest.mock import patch
    from lnc.editor import editor
    from lnc.editor.texteditor import named_styles

    root, window = visible_window()
    editor_book(window, chapters=6)
    key = "est-recuerdo"
    for block in window.book.blocks:
        if block.kind == "p":
            block.opening = f'<p class="{key}">'
    window.book.named_styles = [{"id": key, "name": "Recuerdo", "props": {"bold": True}}]
    window.tree.selection_set("0")
    ed = window.edit_text()
    try:
        root.update()
        shown = []
        breathe = named_styles.NamedStylesMixin.breathe
        with patch.object(named_styles.NamedStylesMixin, "breathe",
                          lambda self: (shown.append(self.sheet.document()), breathe(self))):
            ed.delete_named_style(key)
        here = ed.pages[ed.current]["doc"]
        assert len(shown) >= 5 and all(doc is here for doc in shown), len(shown)
        assert not ed.named_styles()
        assert all(key not in editor.dump(p["doc"]) for p in ed.pages.values())
        assert ed.do("undo") and ed.style_counts()[key] == 12
    finally:
        if ed and not ed.closed:
            ed.win.done(0)
        window.close()


def test_editor_draft_stays_when_the_review_cannot_be_saved():
    """Aceptar con la revisión bloqueada (OneDrive, disco lleno) borraba el borrador: si la aplicación se cerraba, lo
    escrito no estaba en ningún sitio. Ahora se avisa y el borrador se queda, con lo último, hasta que se guarde."""
    from lnc.ventana import app
    from lnc.util import sidefiles
    from PySide6.QtGui import QTextCursor

    B = convert.Block
    _, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno.")], [0])
    path, warned = sidefiles.draft_path(window.pdf), []
    save, warn = window.save_review, app.messagebox.showwarning
    app.messagebox.showwarning = lambda title, message, **kw: warned.append(message)
    try:
        window.save_review = lambda: False
        QTextCursor(editor.sheet.document().lastBlock()).insertText("Nuevo. ")
        # «Página nueva»: guarda, y el editor sigue con otras hojas; el borrador de lo que se escribe después no borra este
        editor.save(lambda: editor.reload_book(str(window.insert_page("Créditos", ["De todos."], at=2))), stay=True)
        QTextCursor(editor.sheet.document().lastBlock()).insertText("Gracias. ")
        editor.write_draft()
        both = json.loads(path.read_text(encoding="utf-8"))["pages"]
        editor.open_section(0, 2, 0)
        QTextCursor(editor.sheet.document().lastBlock()).insertText("Más. ")  # otra vez el primero
        editor.write_draft()
        again = json.loads(path.read_text(encoding="utf-8"))["pages"]
        editor.save()
        kept = path.read_text(encoding="utf-8") if path.exists() else ""
        in_book = convert._plain(window.book.blocks[1])
    finally:
        window.save_review, app.messagebox.showwarning = save, warn
        window.close()
    assert [p["text"].split("\n\n")[1] for p in both] == ["Gracias. De todos.", "Nuevo. Uno."], both
    first = next(p for p in again if "Capítulo 1" in p["text"])  # frente a lo que hay en la revisión
    assert first["text"].endswith("Más. Nuevo. Uno.") and first["lines"][1] == "Uno.", again
    assert "Más. Nuevo. Uno." in kept and in_book == "Más. Nuevo. Uno.", (kept, in_book)
    assert len(warned) == 2 and "borrador" in warned[0], warned


def test_editor_draft_keeps_two_chapters_that_end_up_equal():
    """Con la revisión bloqueada, dos «Interludio» que acaban diciendo lo mismo: el borrador siguiente solo guardaba uno."""
    from lnc.ventana import app
    from lnc.util import sidefiles
    from PySide6.QtGui import QTextCursor

    B = convert.Block
    # una página nueva detrás, o delante: esta los corre, y el primero queda donde estaba el segundo
    for at, edits, expected in ((4, [2], [(2, "ual.")]), (0, [2, 4], [(0, "al."), (2, "ual.")])):
        blocks = [B("heading", 1, "Interludio"), B("p", 1, "al."), B("heading", 2, "Interludio"), B("p", 2, "ual."),
                  B("heading", 3, "Interludio"), B("p", 3, "gual.")]
        _, window, editor = editor_on(blocks, [0, 2, 4])
        save, warn = window.save_review, app.messagebox.showwarning
        app.messagebox.showwarning = lambda *a, **kw: None
        try:
            window.save_review = lambda: False
            QTextCursor(editor.sheet.document().lastBlock()).insertText("Igu")
            editor.open_section(2, 4, 2)
            QTextCursor(editor.sheet.document().lastBlock()).insertText("Ig")
            editor.open_section(4, 6, 4)
            QTextCursor(editor.sheet.document().lastBlock()).insertText("I")
            editor.save(lambda: editor.reload_book(str(window.insert_page("Créditos", ["De todos."], at=at))), stay=True)
            editor.write_draft()
            saved = lambda: json.loads(sidefiles.draft_path(window.pdf).read_text(encoding="utf-8"))["pages"]
            pages = saved()
            for edited in edits:
                editor.open_section(edited, edited + 2, edited)
                QTextCursor(editor.sheet.document().lastBlock()).insertText("Otra vez: ")
            editor.write_draft()
            again = saved()
            editor.win.done(0)
        finally:
            window.save_review, app.messagebox.showwarning = save, warn
            window.close()
        assert sorted(p["lines"][1] for p in pages if p["text"].endswith("Igual.")) == ["al.", "gual.", "ual."], pages
        # y lo escrito después en uno es de ese, no del otro que dice lo mismo
        assert sorted((p["start"], p["lines"][1]) for p in again if p["text"].endswith("Otra vez: Igual.")) == expected, again


def test_reopened_undo_belongs_to_its_own_chapter():
    """El deshacer guardado se busca por el texto del capítulo: aceptado uno que acabó diciendo lo mismo que otro (dos
    «Interludio» iguales), el Ctrl+Z de aquel salía en este y metía su texto."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor

    B = convert.Block
    blocks = [B("heading", 1, "Interludio"), B("p", 1, "Fin de todo."), B("heading", 2, "Interludio"), B("p", 2, "Fin.")]
    _, window, editor = editor_on(blocks, [0, 2])
    try:
        cursor = QTextCursor(editor.sheet.document().lastBlock())
        cursor.setPosition(cursor.position() + 3)
        cursor.setPosition(cursor.position() + 8, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        editor.save()
        same = convert._plain(window.book.blocks[1]) == convert._plain(window.book.blocks[3]) == "Fin."
        editor = app.TextEditor(window, "2", *window.section_bounds(2))
        twin = editor.sheet.document().isUndoAvailable()
        editor.win.done(0)
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        editor.sheet.undo()
        own = editor.sheet.content()
        editor.win.done(0)
    finally:
        window.close()
    assert same and not twin and "Fin de todo." in own, (same, twin, own)


def test_reading_stopped_before_the_web_answers_stays_stopped():
    """«Parar» la lectura mientras la hoja web contestaba qué párrafo leer: la respuesta volvía a hablar."""
    from types import SimpleNamespace
    from lnc.editor.texteditor.language_tools import LanguageToolsMixin
    late, said = [], []
    ed = SimpleNamespace(web=SimpleNamespace(call=lambda *a, done=None: done and late.append(done)), web_on=True,
                         app=SimpleNamespace(dark=False), reading=None, refresh_marks=lambda: None,
                         read_btn=SimpleNamespace(setChecked=lambda on: None),
                         speaker=SimpleNamespace(say=said.append, stop=lambda: None))
    ed.stop_reading = lambda: LanguageToolsMixin.stop_reading(ed)
    LanguageToolsMixin.web_read(ed, 0)
    with mock.patch("lnc.editor.texteditor.language_tools.shiboken6.isValid", return_value=True):
        LanguageToolsMixin.stop_reading(ed)
    late.pop()('{"i": 0, "text": "Hola."}')
    assert said == [] and ed.reading is None, said
