"""Pruebas de los marcadores «por revisar» del editor (bandera, Ctrl+F2, F2, ventana «Marcadores», revisión) y de la
ventana «Diccionario»."""

from lnc.motor import convert
from tests.helpers import editor_on, jpeg

TMP = None


def _book():
    B = convert.Block
    return [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("image", 1, image=jpeg(20, 30)),
            B("break", 1, "* * *"), B("p", 1, "Tabla", align="table-head"), B("p", 1, "En recuadro.", align="frame"),
            B("heading", 2, "Capítulo 2"), B("p", 2, "Dos."), B("p", 2, "Tres veces lo dije.")]


def _sheet_block(editor, k):
    from lnc.editor import editor as sheet_mod

    block = editor.sheet.document().firstBlock()
    while block.isValid() and sheet_mod.source_of(block) != k:
        block = block.next()
    return block


def test_mark_block_follows_the_book():
    """El marcador sigue a su bloque aunque se inserten otros antes y aunque se retoque su texto; entre separadores
    iguales, el suyo; si desaparece, None. Cada tipo se nombra."""
    from lnc.ventana.report import mark_block, mark_kind, mark_print

    blocks = _book()
    marks = [{"k": k, "text": mark_print(blocks[k]), "page": blocks[k].page, "note": ""} for k in (1, 2, 3, 8)]
    kinds = [mark_kind(b) for b in blocks[:6]]
    B = convert.Block
    moved = [B("p", 1, "Nuevo.")] + blocks
    moved[9] = B("p", 2, "Tres veces lo dije yo.")
    prints = [mark_print(b) for b in moved]
    found = [mark_block(moved, prints, m) for m in marks]
    twins = blocks[:5] + [B("break", 1, "* * *")] + blocks[5:]
    second = {"k": 5, "text": "* * *", "page": 1, "note": ""}
    twin = mark_block(twins, [mark_print(b) for b in twins], second)
    gone = blocks[:2] + blocks[3:]
    lost = mark_block(gone, [mark_print(b) for b in gone], marks[1])
    assert kinds == ["Título", "Párrafo", "Ilustración", "Separador", "Tabla", "Recuadro"], kinds
    assert found == [2, 3, 4, 9] and twin == 5, (found, twin)
    assert lost is None, lost


def test_editor_bookmarks():
    """Ctrl+F2 marca y desmarca el bloque del cursor; «Marcar para revisar…» pone nota también en una ilustración;
    la hoja pinta banderas y el navegador las agrupa; F2 va al siguiente, también en otro capítulo, y vuelve al
    primero; un párrafo nuevo no se marca; la ventana los lista por capítulo y quita; van en la revisión."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeyEvent, QTextCursor
    from PySide6.QtCore import QEvent

    from lnc.editor.texteditor import bookmarks

    original = bookmarks.qtk.ask_text
    bookmarks.qtk.ask_text = lambda *a, **k: "Mejorar la imagen"
    try:
        root, window, editor = editor_on(_book(), [0, 6])
        sheet = editor.sheet
        sheet.setTextCursor(QTextCursor(_sheet_block(editor, 1)))
        sheet.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F2, Qt.KeyboardModifier.ControlModifier))
        on = [m["note"] for m in window.marks]
        sheet.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F2, Qt.KeyboardModifier.ControlModifier))
        off = list(window.marks)
        editor.toggle_bookmark(_sheet_block(editor, 1))
        editor.bookmark_note(_sheet_block(editor, 2))
        flags = [b.blockNumber() for b in sheet.flags]
        nav = [text for _, text in editor.nav_entries["Marcadores"]]
        cursor = QTextCursor(sheet.document().lastBlock())
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        cursor.insertBlock()
        cursor.insertText("Nuevo.")
        before = len(window.marks)
        editor.toggle_bookmark(cursor.block())
        new_marked = len(window.marks) - before
        editor.open_section(*window.section_bounds(6))
        editor.toggle_bookmark(_sheet_block(editor, 8))
        editor.open_section(*window.section_bounds(0))
        sheet = editor.sheet
        sheet.setTextCursor(QTextCursor(_sheet_block(editor, 1)))
        trail = []
        for _ in range(3):
            editor.next_bookmark()
            trail.append((editor.current, bookmarks.editor.source_of(editor.sheet.textCursor().block())))
        editor.bookmarks_dialog()
        win = editor.bookmarks_window
        top = [win.tree.topLevelItem(i) for i in range(win.tree.topLevelItemCount())]
        listed = [(t.text(0), [(t.child(j).text(0), t.child(j).text(2)) for j in range(t.childCount())]) for t in top]
        win.tree.setCurrentItem(top[0].child(0))
        win.drop()
        after_drop = [m["k"] for m in window.marks]
        state = window.review_state()
        window.marks = []
        window.load_review(state)
        reloaded = [(m["k"], m["note"]) for m in window.marks]
        win.close()
        editor.win.done(0)
        window.close()
    finally:
        bookmarks.qtk.ask_text = original
    assert on == [""] and off == [], (on, off)
    assert len(flags) == 2 and nav == ["Uno.", "Mejorar la imagen"], (flags, nav)
    assert new_marked == 0, new_marked
    assert [k for _, k in trail] == [2, 8, 1], trail
    assert listed == [("Capítulo 1", [("Párrafo", ""), ("Ilustración", "Mejorar la imagen")]),
                      ("Capítulo 2", [("Párrafo", "")])], listed
    assert after_drop == [2, 8], after_drop
    assert reloaded == [(2, "Mejorar la imagen"), (8, "")], reloaded


def test_editor_dictionary_window():
    """Revisar → «Diccionario…»: añadir deja de subrayar la palabra (también con mayúscula), quitar la devuelve a
    revisar, importar un .txt añade las nuevas y exportar escribe la lista."""
    from lnc.editor import texteditor

    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Una palabrq aquí.")], [0])
    editor.unknown.add("palabrq")
    editor.update_unknown({"palabrq"})
    underlined = editor.sheet.misspelled()
    editor.dictionary_dialog()
    win = editor.dictionary_window
    win.new.setText("Palabrq")
    win.add()
    added = list(window.words), editor.sheet.misspelled(), win.listing.count()
    win.new.setText("palabrq")
    win.add()
    twice = list(window.words)
    win.listing.setCurrentRow(0)
    win.drop()
    removed = list(window.words), editor.sheet.misspelled(), "palabrq" in editor.ignored_words
    source = TMP / "palabras.txt"
    source.write_text("# mis nombres\nKazuma\n\nAqua Darkness\nkazuma\n", encoding="utf-8")
    target = TMP / "exportado.txt"
    original = texteditor.dictionary.filedialog
    texteditor.dictionary.filedialog = type("F", (), {"askopenfilename": staticmethod(lambda **k: str(source)),
                                                      "asksaveasfilename": staticmethod(lambda **k: str(target))})
    try:
        win.import_words()
        win.export_words()
    finally:
        texteditor.dictionary.filedialog = original
    imported, exported = list(window.words), target.read_text(encoding="utf-8").split()
    win.find.setText("aq")
    found = [win.listing.item(i).text() for i in range(win.listing.count())]
    win.close()
    editor.win.done(0)
    window.close()
    assert underlined == ["palabrq"], underlined
    assert added == (["Palabrq"], [], 1), added
    assert twice == ["Palabrq"], twice
    assert removed == ([], ["palabrq"], False), removed
    assert imported == ["Kazuma", "Aqua", "Darkness"], imported
    assert exported == ["Aqua", "Darkness", "Kazuma"], exported
    assert found == ["Aqua"], found


def test_note_box_wraps_long_lines():
    """La nota del marcador (y del comentario y la nota al pie) sigue en la línea de abajo al llegar al borde, también
    una palabra sin espacios: antes se iba de lado con una barra horizontal."""
    from PySide6.QtGui import QTextOption
    from PySide6.QtWidgets import QInputDialog, QPlainTextEdit

    from lnc.qt import qtk

    qtk.app()
    seen, original = [], QInputDialog.exec

    def fake_exec(dialog):
        edit = dialog.findChild(QPlainTextEdit)
        seen.append((edit.lineWrapMode(), edit.wordWrapMode(), dialog.textValue()))
        dialog.setTextValue("Nueva")
        return 1

    QInputDialog.exec = fake_exec
    try:
        got = qtk.ask_text(None, "Marcador", "Nota:", "IDKCMKDM" * 10)
    finally:
        QInputDialog.exec = original
    assert got == "Nueva", got
    assert seen == [(QPlainTextEdit.LineWrapMode.WidgetWidth, QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere,
                     "IDKCMKDM" * 10)], seen


def test_bookmarks_window_shows_whole_paragraph_and_note():
    """La ventana «Marcadores» enseña el párrafo y la nota enteros, partidos en líneas, sin barra horizontal; una
    palabra larguísima de la nota también se parte."""
    from lnc.editor.texteditor import bookmarks

    B = convert.Block
    long = "Me di cuenta de que me estaba pasando de la raya. " * 6
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, long.strip())], [0])
    window.set_mark(1, "IDKCMKDM" * 12)
    editor.bookmarks_dialog()
    win = editor.bookmarks_window
    win.resize(700, 400)
    root.update()
    item = win.tree.topLevelItem(0).child(0)
    text, note = item.text(1), item.text(2)
    tall = win.tree.visualItemRect(item).height() > 3 * win.tree.fontMetrics().height()
    bar = win.tree.horizontalScrollBar().isVisible()
    win.close()
    editor.win.done(0)
    window.close()
    assert text == long.strip(), text
    assert note.replace("\u200b", "") == "IDKCMKDM" * 12 and "\u200b" in note, note
    assert tall and not bar, (tall, bar)
    assert bookmarks.breakable("corto y normal") == "corto y normal"


def test_sheet_menu_adds_a_capitalized_word_to_the_dictionary():
    """El libro tiene «squish» y «Squish»: la hoja subraya las dos. El clic derecho en «Squish» ofrece sus
    sugerencias, «Ignorar» y «Añadir al diccionario de la serie»; añadirla deja las dos sin subrayar."""
    from PySide6.QtGui import QTextCursor

    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Squish."),
                                      B("p", 1, "Hizo squish otra vez.")], [0])
    editor.unknown.add("squish")
    editor.suggestions["squish"] = ["squash"]
    editor.update_unknown({"squish"})
    before = editor.sheet.misspelled()
    sheet = editor.sheet
    block = sheet.document().findBlockByNumber(1)
    pos = sheet.cursorRect(QTextCursor(block)).center()
    pos.setX(pos.x() + 8)
    editor.context_menu(pos)
    labels = [a.text() for a in editor.context.actions()]
    add = next(a for a in editor.context.actions() if a.text() == "Añadir al diccionario de la serie")
    editor.context.close()
    add.trigger()
    after = editor.sheet.misspelled(), list(window.words)
    editor.win.done(0)
    window.close()
    assert sorted(before) == ["Squish", "squish"], before
    assert labels[:3] == ["Squash", "Ignorar", "Añadir al diccionario de la serie"], labels
    assert after == ([], ["Squish"]), after
