from datetime import date, timedelta
import json

from lnc.util.writing_log import add_words, recent_days, streak, trim_log
from tests.helpers import editor_book, visible_window, wait_for


TMP = None


def test_writing_log_adds_net_words_by_day():
    today = date(2026, 12, 20)
    yesterday = today - timedelta(days=1)
    first = add_words({}, yesterday, 8)
    log = add_words(add_words(first, today, 10), today, -12)
    assert first == {"2026-12-19": 8}
    assert list(recent_days(log, today, 3)) == [("2026-12-20", -2), ("2026-12-19", 8), ("2026-12-18", 0)]
    assert add_words(log, today, 2) == first


def test_writing_log_retains_365_calendar_days():
    today = date(2026, 12, 20)
    keys = [(today - timedelta(days=offset)).isoformat() for offset in (-1, 0, 364, 365)]
    log = dict.fromkeys(keys, 10) | {"2026-12-19": "7", "fecha inválida": 3}
    assert trim_log(log, today) == {keys[1]: 10, keys[2]: 10}


def test_writing_streak_breaks_on_nonpositive_or_missing_days():
    today = date(2026, 12, 20)
    log = {"2026-12-20": 3, "2026-12-19": 1, "2026-12-18": -1, "2026-12-17": 10}
    assert streak(log, today) == 2
    assert streak(log, today + timedelta(days=1)) == 2
    assert streak(log, today + timedelta(days=2)) == 0
    assert streak({"2026-12-20": 0, "2026-12-19": -1}, today) == 0


def test_editor_writing_goals_show_progress_and_log_saved_words():
    from dataclasses import replace
    from unittest.mock import patch

    from PySide6.QtGui import QTextCursor
    from PySide6.QtWidgets import QDialog, QProgressBar, QPushButton, QSpinBox, QTreeWidget

    from lnc.qt.qtk import messagebox
    from lnc.util import sidefiles
    from lnc.ventana import palette

    _, window = visible_window()
    editor_book(window)
    window.tree.selection_set("0")
    ed = window.edit_text()
    today = date.today().isoformat()
    try:
        assert ed.writing_status.text() == "Sesión: +0 palabras"
        ed.sheet.goto_source(1)
        ed.sheet.moveCursor(QTextCursor.MoveOperation.EndOfBlock)
        ed.sheet.insertPlainText(" Dos nuevas.")
        assert wait_for(lambda: ed.writing_status.text() == "Sesión: +2 palabras", 3)
        ed.step_section(1)
        ed.sheet.goto_source(4)
        ed.sheet.moveCursor(QTextCursor.MoveOperation.EndOfBlock)
        ed.sheet.insertPlainText(" Otra.")
        assert wait_for(lambda: ed.writing_status.text() == "Sesión: +3 palabras", 3)

        command = next(c for c in palette.commands(ed) if c.name == "Metas y estadísticas")
        command.run()
        dialog = next(d for d in ed.win.findChildren(QDialog) if d.windowTitle() == "Metas y estadísticas")
        assert dialog.isVisible()
        history = dialog.findChild(QTreeWidget)
        assert history.topLevelItemCount() == 14
        assert [history.topLevelItem(0).text(col) for col in (0, 1)] == [today, "3"]
        session_goal, book_goal = dialog.findChildren(QSpinBox)
        session_goal.setValue(10)
        book_goal.setValue(42)
        progress = dialog.findChild(QProgressBar)
        assert progress.format() == "21 / 42 palabras" and progress.value() == 50
        next(b for b in dialog.findChildren(QPushButton) if b.text() == "Guardar metas").click()
        assert ed.writing_status.text() == "Sesión: +3 / 10 palabras"
        ed.write_draft()
        ed.save(lambda: ed.reload_book("0"), stay=True)
        # reload_book borra el borrador: lo aceptado ya tiene que estar en la revisión
        assert " Dos nuevas." in sidefiles.path(window.pdf, ".lnepub.json").read_text(encoding="utf-8")
        assert not ed.closed and "writing_log" not in window.settings
        ed.save()
        assert window.settings["writing_log"] == {today: 3}
        settings = json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8"))
        assert settings["writing_log"] == {today: 3} and settings["writing_goal_session"] == 10
        review = json.loads(sidefiles.path(window.pdf, ".lnepub.json").read_text(encoding="utf-8"))
        assert review["word_goal"] == 42

        reopened = window.edit_text()
        assert reopened is ed and reopened.writing_status.text() == "Sesión: +0 / 10 palabras"
        assert window.word_goal == 42
        reopened.open_section(0, 3, 1)
        reopened.sheet.moveCursor(QTextCursor.MoveOperation.EndOfBlock)
        cursor = reopened.sheet.textCursor()
        cursor.setPosition(cursor.position() - len(" Dos nuevas."), QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        assert wait_for(lambda: reopened.writing_status.text() == "Sesión: -2 / 10 palabras", 3)
        with patch.object(messagebox, "askyesno", return_value=True):
            reopened.cancel()
        assert window.settings["writing_log"] == {today: 3}

        blocks, candidates, cover = window.pristine
        window.word_goal = 0
        window.show_book(replace(window.book, blocks=list(blocks), candidates=list(candidates), cover=cover))
        assert window.word_goal == 42
        other_pdf = window.pdf.with_name("otro-libro.pdf")
        other_pdf.write_bytes(window.pdf.read_bytes())
        window.pdf = other_pdf
        window.show_book(replace(window.book, blocks=list(blocks), candidates=list(candidates), cover=cover))
        assert window.word_goal == 0
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_editor_writing_session_ignores_sheet_markup_and_says_one_word():
    from PySide6.QtGui import QTextCursor

    from lnc.motor import convert
    from tests.helpers import make_novel

    _, window = visible_window()
    window.pdf = make_novel()
    blocks = [convert.Block("heading", 1, "Capítulo 1"), convert.Block("p", 1, 'uno <a id="marca"></a> dos'),
              convert.Block("p", 1, "Tres cuatro.")]
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    window.tree.selection_set("0")
    ed = window.edit_text()
    try:
        # el ancla no es palabra en el libro pero sí en la hoja: abrir el capítulo no suma nada
        assert wait_for(lambda: ed.writing_status.text() == "Sesión: +0 palabras", 3)
        ed.sheet.goto_source(2)
        ed.sheet.moveCursor(QTextCursor.MoveOperation.EndOfBlock)
        ed.sheet.insertPlainText(" Cinco.")
        assert wait_for(lambda: ed.writing_status.text() == "Sesión: +1 palabra", 3)
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()
