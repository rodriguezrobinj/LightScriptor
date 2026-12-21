"""Metas de escritura, progreso del libro e historial del editor."""

from datetime import date
from itertools import accumulate
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFormLayout, QProgressBar, QSpinBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from lnc.editor import editor
from lnc.motor import convert
from lnc.qt.qtk import Dialog, button, label, messagebox, row
from lnc.util.writing_log import add_words, recent_days, streak


_CELL_END = re.compile(r"</(?:td|th|caption|p|div|li)\s*>", re.IGNORECASE)


def _number(value):
    return f"{value:,}".replace(",", ".")


def _goal(value):
    return min(value, 2_147_483_647) if type(value) is int and value > 0 else 0


def _block_words(block):
    if block.kind != "p":
        return 0
    if convert.is_raw_table(block):  # cada celda es un párrafo en la hoja
        return sum(convert.word_count(convert._unhtml(cell)) for cell in _CELL_END.split(block.html))
    if block.align.startswith("table"):
        return sum(convert.word_count(convert._unhtml(cell)) for cell in convert.TABLE_CELL.split(block.html))
    return convert.word_count(convert._plain(block))


class WritingGoalsMixin:
    def saved_word_counts(self):
        """Suma acumulada para consultar el recuento original de cada sección."""
        return tuple(accumulate(map(_block_words, self.app.book.blocks), initial=0))

    def current_book_words(self):
        saved = self.writing_book_words
        total = saved[-1]
        for (start, end), page in self.pages.items():
            if start < 0:
                continue
            doc = page["doc"]
            revision = doc.revision()
            cached = page.get("writing_words")
            if cached is None or cached[0] != revision:
                count, block = 0, doc.firstBlock()
                while block.isValid():
                    if editor._is_text(block):
                        count += convert.word_count(block.text())
                    block = block.next()
                cached = page["writing_words"] = (revision, count)
            total += cached[1] - (saved[end] - saved[start])
        return total

    def update_writing_status(self):
        delta = self.current_book_words() - self.writing_initial_words
        goal = _goal(self.app.settings.get("writing_goal_session"))
        target = f" / {_number(goal)}" if goal else ""
        signed = f"{delta:+,}".replace(",", ".")
        self.writing_status.setText(f"Sesión: {signed}{target} palabras")

    def record_saved_writing(self):
        total = self.saved_word_counts()[-1]
        today = date.today()
        current = self.app.settings.get("writing_log")
        updated = add_words(current, today, total - self.writing_initial_words)
        if updated != (current or {}):
            self.app.settings["writing_log"] = updated
            self.app.save_settings()

    def show_writing_goals(self):
        if self.web_on:
            self.flush_web(lambda: (self.web_done(), self.show_writing_goals()))
            return
        win = Dialog(self.win)
        win.setWindowTitle("Metas y estadísticas")
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        column = QVBoxLayout(win)
        form = QFormLayout()
        session, book = QSpinBox(), QSpinBox()
        old_book_goal = self.app.word_goal
        for field, value in ((session, self.app.settings.get("writing_goal_session")),
                             (book, old_book_goal)):
            field.setRange(0, 2_147_483_647)
            field.setSpecialValueText("Sin meta")
            field.setGroupSeparatorShown(True)
            field.setValue(_goal(value))
        form.addRow("Meta de la sesión (palabras)", session)
        form.addRow("Meta del libro (palabras)", book)
        progress = QProgressBar()
        progress.setRange(0, 100)
        form.addRow("Progreso del libro", progress)
        today, total = date.today(), self.current_book_words()
        log = add_words(self.app.settings.get("writing_log"), today, total - self.writing_initial_words)
        days = list(recent_days(log, today, 14))
        form.addRow("Palabras de hoy", label(_number(days[0][1])))
        form.addRow("Racha", label(convert.counted(streak(log, today), "día")))
        column.addLayout(form)
        history = QTreeWidget()
        history.setHeaderLabels(["Fecha", "Palabras netas"])
        history.setRootIsDecorated(False)
        history.setUniformRowHeights(True)
        for day, words in days:
            item = QTreeWidgetItem(history, [day, _number(words)])
            item.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        column.addWidget(history)

        def update_progress():
            goal = book.value()
            progress.setValue(min(100, 100 * total // goal) if goal else 0)
            progress.setFormat(f"{_number(total)} / {_number(goal)} palabras" if goal else f"{_number(total)} palabras")

        def save_goals():
            if book.value() != _goal(old_book_goal):
                self.app.word_goal = book.value()
                if not self.app.save_review():
                    self.app.word_goal = old_book_goal
                    messagebox.showerror("Meta del libro", self.app.status.text(), parent=win)
                    return
            if session.value() != _goal(self.app.settings.get("writing_goal_session")):
                self.app.settings["writing_goal_session"] = session.value()
                self.app.save_settings()
            self.update_writing_status()
            win.accept()

        book.valueChanged.connect(update_progress)
        update_progress()
        column.addLayout(row(1, button("Guardar metas", save_goals, "primary"), button("Cerrar", win.close)))
        win.open()
