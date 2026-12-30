"""Marcadores «por revisar» del editor: poner y quitar, su nota, ir al siguiente y la ventana con todos."""

import re

import shiboken6
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHeaderView,
    QStyledItemDelegate,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from lnc.editor import editor
from lnc.qt import qtk, theme
from lnc.qt.qtk import Dialog, messagebox
from lnc.qt.qtk import button as _button, label as _label, row as _row
from lnc.ventana.report import MARK_KINDS


def breakable(text):
    """text con un espacio de ancho cero cada 20 letras seguidas: la lista solo parte líneas en los espacios, y una
    palabra muy larga («IDKCMKDMKC…») se salía por el borde."""
    return re.sub(r"(\S{20})(?=\S)", "\\1\u200b", text)


class WrapDelegate(QStyledItemDelegate):
    """Alto de cada fila con su texto partido al ancho de la columna: QTreeView lo mide en una sola línea."""

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        tree = self.parent()
        if not index.parent().isValid():  # el título del capítulo: ocupa toda la fila, en una línea
            return size
        width = max(tree.columnWidth(index.column()) - 12, 20)
        text = index.data(Qt.ItemDataRole.DisplayRole) or ""
        box = option.fontMetrics.boundingRect(QRect(0, 0, width, 10 ** 6), Qt.TextFlag.TextWordWrap, text)
        return QSize(size.width(), max(size.height(), box.height() + 8))


NOT_HERE = "Los marcadores van en bloques del libro: en uno nuevo, acepta antes los cambios"


class BookmarksMixin:
    """Marcadores del libro (App.marks) desde la hoja: bandera en el margen, Ctrl+F2, F2 y su ventana."""

    def mark_target(self, block):
        """Bloque del libro que se marca desde block (en una tabla, la tabla), o None si es nuevo."""
        table = self.sheet.table_at(block)
        if table:
            block = table[0]
        k = editor.source_of(block)
        start, end = self.current or (0, 0)
        if k is None or not start <= k < end:
            return None
        # uno nuevo (Intro) hereda el origen del de arriba: su marca iría al de arriba
        if not table and block.previous().isValid() and editor.source_of(block.previous()) == k:
            return None
        return k

    def flag_blocks(self):
        """[(bloque de la hoja, marcador)]: el primer bloque de la hoja de cada bloque del libro marcado."""
        if not self.app.marks or not self.current:
            return []
        start, end = self.current
        marked = {k: m for k, *_, m in self.app.mark_rows() if k is not None and start <= k < end}
        found, block = [], self.sheet.document().firstBlock()
        while block.isValid() and marked:
            mark = marked.pop(editor.source_of(block), None)
            if mark is not None:
                found.append((block, mark))
            block = block.next()
        return found

    def show_flags(self, nav):
        """Pinta las banderas y llena el grupo «Marcadores» del navegador (refresh_marks)."""
        flags = self.flag_blocks()
        self.sheet.set_flags([b for b, _ in flags], theme.mark_colors(self.app.dark)["bookmark"])
        if flags:  # como los demás grupos: sin marcadores, no sale
            nav["Marcadores"] = [(b, m["note"] or b.text() or "Ilustración") for b, m in flags]

    def on_sheet_block(self, run):
        """run(bloque del cursor) en la hoja de Qt: desde la web, tras pasar lo escrito a la hoja."""
        if self.web_on:
            self.flush_web(lambda: (self.web_done(), run(self.sheet.textCursor().block())))
            return
        run(self.sheet.textCursor().block())

    def toggle_bookmark(self, block=None):
        """Ctrl+F2: marca «por revisar» el bloque del cursor o, si ya lo está, le quita la marca."""
        if block is None:
            self.on_sheet_block(self.toggle_bookmark)
            return
        k = self.mark_target(block)
        if k is None:
            QApplication.beep()
            self.tell(NOT_HERE)
            return
        mark = self.app.mark_of(k)
        if mark:
            self.app.drop_mark(mark)
            self.tell("Marcador quitado")
        else:
            self.app.set_mark(k)
            self.tell("Marcado para revisar · F2 va al siguiente marcador")
        self.marks_changed()

    def bookmark_note(self, block=None):
        """«Marcar para revisar…» o «Editar nota del marcador…»: la marca con su nota (vacía vale)."""
        if block is None:
            self.on_sheet_block(self.bookmark_note)
            return
        k = self.mark_target(block)
        if k is None:
            QApplication.beep()
            self.tell(NOT_HERE)
            return
        mark = self.app.mark_of(k)
        note = qtk.ask_text(self.win, "Marcador", "Qué hay que revisar aquí (opcional, no sale en el EPUB):",
                            mark["note"] if mark else "")
        if note is None:
            return
        self.app.set_mark(k, note)
        self.tell("Marcador guardado")
        self.marks_changed()

    def remove_bookmark(self, block):
        mark = self.app.mark_of(self.mark_target(block))
        if mark:
            self.app.drop_mark(mark)
            self.tell("Marcador quitado")
            self.marks_changed()

    def bookmark_menu(self, menu, block):
        """Lo del marcador y la biblia de serie en el clic derecho de la hoja."""
        chosen = self.web.page().selectedText() if self.web_on else self.sheet.textCursor().selectedText()
        if chosen.strip():
            menu.addAction("Añadir a la biblia de serie…", lambda: self.add_fact(chosen))
        k = self.mark_target(block)
        if k is None:
            return
        if self.app.mark_of(k):
            menu.addAction("Editar nota del marcador…", lambda: self.bookmark_note(block))
            menu.addAction("Quitar marcador\tCtrl+F2", lambda: self.remove_bookmark(block))
        else:
            menu.addAction("Marcar para revisar…", lambda: self.bookmark_note(block))

    def add_fact(self, fragment):
        from lnc.ventana import bible_panel
        title = next((s[0] for s in self.sections if s[1:3] == self.current), "")
        if bible_panel.add_fact(self.app, self.win, fragment, title):
            self.tell("Añadido a la biblia de serie")

    def next_bookmark(self):
        """F2: el siguiente marcador desde el cursor, también en los capítulos siguientes; al acabar, el primero."""
        if self.web_on:
            self.flush_web(lambda: (self.web_done(), self.next_bookmark()))
            return
        rows = [r for r in self.app.mark_rows() if r[0] is not None]
        if not rows:
            self.tell("No hay marcadores en el libro: Ctrl+F2 marca el bloque del cursor")
            return
        block, here = self.sheet.textCursor().block(), None
        while block.isValid() and here is None:  # uno nuevo, sin origen: cuenta el de arriba
            here = editor.source_of(block)
            block = block.previous()
        here = (self.current or (0, 0))[0] - 1 if here is None else here
        self.goto_mark(next((r[0] for r in rows if r[0] > here), rows[0][0]))

    def goto_mark(self, k):
        """Lleva el cursor al bloque k del libro, abriendo su capítulo. False si no está en el editor."""
        bounds = next((s[1:3] for s in self.sections if s[1] <= k < s[2]), None)
        if bounds is None:
            self.tell("Ese bloque no está en ningún capítulo del editor")
            return False
        if bounds != self.current:
            self.open_section(*bounds)
        block = self.sheet.document().firstBlock()
        while block.isValid() and editor.source_of(block) != k:
            block = block.next()
        if not block.isValid():
            self.tell("Ese bloque ya no está en la hoja")
            return False
        self.goto_block(block)
        mark = self.app.mark_of(k)
        self.tell(f"Marcador: {mark['note']}" if mark and mark["note"] else "Marcador")
        return True

    def marks_changed(self):
        self.refresh_marks()
        if self.bookmarks_window is not None and shiboken6.isValid(self.bookmarks_window):
            self.bookmarks_window.fill()

    def bookmarks_dialog(self):
        """Revisar → Marcador → «Ver todos…»: ventana no modal con los marcadores del libro por capítulo."""
        if self.bookmarks_window is not None and shiboken6.isValid(self.bookmarks_window):
            self.bookmarks_window.fill()
        else:
            self.bookmarks_window = BookmarksWindow(self)
        self.bookmarks_window.show()
        self.bookmarks_window.raise_()
        self.bookmarks_window.activateWindow()


class BookmarksWindow(Dialog):
    """Todos los marcadores del libro: tipo, texto y nota, por capítulo; ir, editar la nota y quitar."""

    def __init__(self, ed):
        super().__init__(ed.win)
        self.ed = ed
        self.setWindowTitle("Marcadores")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(760, 480)
        column = QVBoxLayout(self)
        self.kind = QComboBox()
        self.kind.addItem("Todos los tipos", "")
        for kind in (*MARK_KINDS, "Ya no está"):
            self.kind.addItem(kind, kind)
        self.kind.currentIndexChanged.connect(lambda _: self.fill())
        self.count = _label("", "muted")
        column.addLayout(_row(_label("Mostrar:"), self.kind, self.count, 1))
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Tipo", "Texto", "Nota"])
        # el párrafo y la nota enteros, partidos en líneas: sin barra horizontal ni «…»
        self.tree.setWordWrap(True)
        self.tree.setItemDelegate(WrapDelegate(self.tree))
        self.tree.setUniformRowHeights(False)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.tree.setColumnWidth(0, self.tree.fontMetrics().horizontalAdvance("Ilustración") + 48)
        header.sectionResized.connect(lambda *_: self.tree.doItemsLayout())  # más ancha o estrecha: otras líneas
        self.tree.itemDoubleClicked.connect(lambda item, _: self.go(item))
        self.tree.currentItemChanged.connect(lambda *_: self.update_buttons())
        column.addWidget(self.tree, 1)
        self.go_btn = _button("Ir", lambda: self.go(self.tree.currentItem()), "primary")
        self.note_btn = _button("Editar nota…", self.edit_note)
        self.drop_btn = _button("Quitar", self.drop)
        column.addLayout(_row(self.go_btn, self.note_btn, self.drop_btn, _button("Quitar todos…", self.drop_all), 1,
                              _button("Cerrar", self.close)))
        self.fill()

    def selected(self):
        item = self.tree.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None

    def update_buttons(self):
        row = self.selected()
        for button in (self.go_btn, self.note_btn, self.drop_btn):
            button.setEnabled(row is not None)
        self.go_btn.setEnabled(row is not None and row[0] is not None)

    def fill(self):
        """Rehace la lista: un grupo por capítulo (y «Fuera de los capítulos» o «Ya no está» para el resto)."""
        ed, wanted = self.ed, self.kind.currentData()
        rows = ed.app.mark_rows()
        shown = [r for r in rows if not wanted or r[1] == wanted]
        self.tree.clear()
        groups = {}
        for row in shown:
            k = row[0]
            title = ("Ya no está en el libro" if k is None else
                     next((s[0] for s in ed.sections if s[1] <= k < s[2]), "Fuera de los capítulos"))
            if title not in groups:
                groups[title] = QTreeWidgetItem(self.tree, [title])
                groups[title].setFirstColumnSpanned(True)
                groups[title].setExpanded(True)
            text = " ".join(row[2].split())
            QTreeWidgetItem(groups[title], [row[1], breakable(text), breakable(row[3])]).setData(
                0, Qt.ItemDataRole.UserRole, row)
        self.count.setText(f"{len(shown)} de {len(rows)}" if wanted else
                           f"{len(rows)} marcador{'es' if len(rows) != 1 else ''}")
        if not rows:
            empty = QTreeWidgetItem(self.tree, ["No hay marcadores: Ctrl+F2 o clic derecho → «Marcar para revisar…»"])
            empty.setFirstColumnSpanned(True)
            empty.setDisabled(True)
        elif groups:  # el primero elegido: Intro o «Ir» sin tener que pulsar antes una fila
            self.tree.setCurrentItem(next(iter(groups.values())).child(0))
        self.update_buttons()

    def go(self, item):
        row = item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None
        if row is None:
            return
        if row[0] is None:
            QApplication.beep()
            return
        if self.ed.goto_mark(row[0]):
            self.ed.win.activateWindow()
            self.ed.sheet.setFocus()

    def edit_note(self):
        row = self.selected()
        if row is None:
            return
        note = qtk.ask_text(self, "Marcador", "Qué hay que revisar aquí (opcional):", row[3])
        if note is not None:
            row[4]["note"] = note.strip()
            self.ed.app.autosave()
            self.ed.marks_changed()

    def drop(self):
        row = self.selected()
        if row is not None:
            self.ed.app.drop_mark(row[4])
            self.ed.marks_changed()

    def drop_all(self):
        if self.ed.app.marks and messagebox.askyesno("Quitar todos los marcadores",
                                                     f"¿Quitar los {len(self.ed.app.marks)} marcadores del libro?",
                                                     parent=self):
            self.ed.app.marks = []
            self.ed.app.autosave()
            self.ed.marks_changed()
