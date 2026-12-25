"""Edición de los estilos de párrafo del libro."""

import re
from collections import Counter
from contextlib import contextmanager

from PySide6.QtCore import QEventLoop, QSignalBlocker, Qt
from PySide6.QtGui import QDoubleValidator, QTextCursor
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLineEdit, QPushButton,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

from lnc.editor import editor
from lnc.motor import convert
from lnc.qt import qtk

from .ribbon_widgets import _FontPreviewDelegate
from .settings import STYLES

_GENERIC_STYLE_FONTS = (
    ("Monoespaciada (del lector)", "monospace", "Usa la letra monoespaciada del lector sin incrustar archivos"),
    ("Sans-serif (del lector)", "sans-serif", "Usa la letra sin remates del lector sin incrustar archivos"),
    ("Serif (del lector)", "serif", "Usa la letra con remates del lector sin incrustar archivos"),
)


def _font_family_combo(parent, current_value):
    """Desplegable de fuente para un estilo con nombre: heredado, genéricas, OFL empaquetadas y fuentes del equipo."""
    widget = QComboBox(parent)
    widget.addItem("Heredado", None)
    for text, value, tip in _GENERIC_STYLE_FONTS:
        widget.addItem(text, value)
        widget.setItemData(widget.count() - 1, tip, Qt.ItemDataRole.ToolTipRole)
    widget.insertSeparator(widget.count())
    bundled = (*convert.FONTS, *convert.HEADING_FONTS)
    for family in bundled:
        widget.addItem(family, family)
        widget.setItemData(widget.count() - 1, "Fuente libre (OFL) incluida en la app", Qt.ItemDataRole.ToolTipRole)
    seen = {name.casefold() for name in bundled}
    system = editor.system_families()
    system_low = {name.casefold() for name in system}
    local = sorted({f for f in (*system, *editor.FAMILIES) if f and f.casefold() not in seen}, key=str.casefold)
    if local:
        widget.insertSeparator(widget.count())
        for family in local:
            widget.addItem(family, family)
            tip = ("Fuente del equipo: se incrustará reducida en el EPUB"
                   if family.casefold() in system_low else "Fuente del EPUB abierto")
            widget.setItemData(widget.count() - 1, tip, Qt.ItemDataRole.ToolTipRole)
    idx = 0
    if isinstance(current_value, str) and current_value:
        idx = widget.findData(current_value)
        if idx < 0:
            low = current_value.casefold()
            idx = next((i for i in range(widget.count())
                        if isinstance(widget.itemData(i), str) and widget.itemData(i).casefold() == low), -1)
        if idx < 0:
            widget.insertSeparator(widget.count())
            widget.addItem(current_value, current_value)
            idx = widget.count() - 1
    widget.setCurrentIndex(max(0, idx))
    widget.setMaxVisibleItems(16)
    widget.setMinimumWidth(200)
    widget.setItemDelegate(_FontPreviewDelegate(widget))
    widget.view().setMinimumWidth(260)
    return widget


def _style_properties(parent, style):
    dialog = QDialog(parent)
    dialog.setWindowTitle(f"Modificar estilo · {style['name']}")
    form = QFormLayout(dialog)
    current = style["props"]
    fields = {}

    def combo(key, label, choices):
        widget = QComboBox(dialog)
        widget.addItem("Heredado", None)
        for text, value in choices:
            widget.addItem(text, value)
        widget.setCurrentIndex(max(0, widget.findData(current.get(key))))
        form.addRow(label, widget)
        fields[key] = widget

    font_widget = _font_family_combo(dialog, current.get("font_family"))
    form.addRow("Letra", font_widget)
    fields["font_family"] = font_widget
    combo("align", "Alineación", [("Izquierda", "left"), ("Centro", "center"),
                                 ("Derecha", "right"), ("Justificada", "justify")])
    for key, label in (("bold", "Negrita"), ("italic", "Cursiva"), ("small_caps", "Versalitas")):
        combo(key, label, [("Sí", True), ("No", False)])
    for key, label in (("font_size", "Tamaño (em)"), ("indent", "Sangría (em)"),
                       ("space_before", "Espacio anterior (em)"), ("space_after", "Espacio posterior (em)"),
                       ("color", "Color")):
        value = current.get(key, "")
        widget = QLineEdit(str(value), dialog)
        if key in convert.STYLE_LENGTHS:
            _, low, high = convert.STYLE_LENGTHS[key]
            validator = QDoubleValidator(low, high, 6, widget)
            widget.setValidator(validator)
            if value != "":
                widget.setText(validator.locale().toString(float(value), "g", 10))
        widget.setPlaceholderText("Heredado" if key != "color" else "#rrggbb o heredado")
        fields[key] = widget
        form.addRow(label, widget)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, dialog)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Aceptar")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
    form.addRow(buttons)
    props = {}

    def accept():
        props.clear()
        for key, widget in fields.items():
            if isinstance(widget, QComboBox):
                value = widget.currentData()
                if value is not None:
                    props[key] = value
            elif value := widget.text().strip():
                if key in convert.STYLE_LENGTHS:
                    value, ok = widget.validator().locale().toDouble(value)
                    if not ok:
                        widget.setFocus()
                        return
                props[key] = value
        clean = convert.clean_named_styles([dict(style, props=props)])[0]["props"]
        if len(clean) != len(props):
            qtk.messagebox.showwarning("Modificar estilo", "Comprueba el color y los valores en em.", parent=dialog)
            return
        dialog.accept()

    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)
    return props if dialog.exec() else None


class NamedStylesMixin:
    def named_styles(self):
        return convert.clean_named_styles(self.app.book.named_styles)

    def fill_named_styles(self):
        with QSignalBlocker(self.style):
            self.style.clear()
            for name in STYLES:
                self.style.addItem(name, name)
            styles = self.named_styles()
            if styles:
                self.style.insertSeparator(self.style.count())
                for style in styles:
                    self.style.addItem(style["name"], style["id"])

    def new_named_style(self):
        if self.named_style_sheet():
            self.ask_on_sheet(self._ask_new_named_style)

    def named_style_sheet(self):
        """Vuelca los cambios de código antes de tocar los párrafos."""
        if self.code.isVisible():
            self.toggle_code()
        return not self.code.isVisible()

    def _ask_new_named_style(self):
        source = self.sheet.paragraph_style_source()
        if source is None or not self.current or self.current[0] < 0:
            self.tell("Coloca el cursor en un párrafo de texto.")
            return None
        name = self.ask_style_name(self.win, "Nuevo estilo desde el párrafo…")
        return (lambda: self.create_named_style(name, source)) if name else None

    def ask_style_name(self, parent, title, style=None):
        name = qtk.ask_line(parent, title, "Nombre del estilo", style["name"] if style else "")
        if name is None:
            return None
        name = name.strip()
        others = [s["name"] for s in self.named_styles() if not style or s["id"] != style["id"]]
        if not name or name.casefold() in {s.casefold() for s in [*STYLES, *others]}:
            qtk.messagebox.showwarning(title, "Escribe un nombre distinto de los estilos existentes.", parent=parent)
            return None
        return name

    def create_named_style(self, name, source):
        props, capture = source
        styles = self.named_styles()
        used = {s["id"] for s in styles} | self.used_style_ids()
        key = convert.new_style_id(name, used)
        style = {"id": key, "name": name, "props": props}
        with self.named_style_edit():
            self.set_named_styles([*styles, style])
            self.sheet.apply_named_style(key, current_only=True, capture=capture)
        self.update_tools()
        return key

    def modify_named_style(self):
        if self.named_style_sheet():
            self.ask_on_sheet(self._ask_modify_named_style)

    def _ask_modify_named_style(self):
        key = self.sheet.paragraph_style()
        style = next((s for s in self.named_styles() if s["id"] == key), None)
        if style is None:
            self.tell("Coloca el cursor en un párrafo con un estilo propio.")
            return None
        props = _style_properties(self.win, style)
        return (lambda: self.change_named_style(key, props=props)) if props is not None else None

    def change_named_style(self, key, *, name=None, props=None):
        changes = {k: v for k, v in (("name", name), ("props", props)) if v is not None}
        with self.named_style_edit():
            self.set_named_styles([s | changes if s["id"] == key else s for s in self.named_styles()])

    @contextmanager
    def named_style_edit(self):
        before = self.named_styles()
        doc = self.sheet.document()
        steps = {p["doc"]: p["doc"].availableUndoSteps() for p in self.pages.values()}
        self.named_style_busy = True
        try:
            yield
        finally:
            self.named_style_busy = False
        after = self.named_styles()
        if after != before:
            edges = [(d, n, d.availableUndoSteps()) for d, n in steps.items() if d.availableUndoSteps() != n]
            self.named_style_undo.append((before, after, edges, doc, doc.availableUndoSteps(), len(self.book_undo)))
            self.named_style_redo.clear()
            self.sync_undo()
            self.schedule_named_style_draft()

    def schedule_named_style_draft(self):
        self.later("draft", 0, self.write_draft)

    def undo_named_style(self, redo):
        stack, other = ((self.named_style_redo, self.named_style_undo) if redo
                        else (self.named_style_undo, self.named_style_redo))
        if not stack:
            return False
        before, after, edges, original_doc, steps, book_steps = stack[-1]
        doc = self.sheet.document()
        available = doc.isRedoAvailable() if redo else doc.isUndoAvailable()
        if self.book_wide():
            if len(self.book_undo) != book_steps:
                return False
        elif available:
            # el paso global va primero si está arriba en esta hoja: en la que se hizo o en otra que cambió con él
            here = next(((a, b) for d, a, b in edges if d is doc), None)
            on_top = ((doc == original_doc and doc.availableUndoSteps() == steps)
                      or (here is not None and doc.availableUndoSteps() == here[0 if redo else 1]))
            if not on_top:
                return False
        if any(d.availableUndoSteps() != (a if redo else b) or not (d.isRedoAvailable() if redo else d.isUndoAvailable())
               for d, a, b in edges):
            return False
        stack.pop()
        self.app.book.named_styles = after if redo else before
        editor.use_named_styles(self.app.book.named_styles)
        self.sheet.relinking = True  # como Sheet._step
        try:
            for d, _, _ in edges:
                (d.redo if redo else d.undo)()
        finally:
            self.sheet.relinking = False
        other.append((before, after, edges, doc, doc.availableUndoSteps(), len(self.book_undo)))
        self.refresh_named_styles()
        self.sync_undo()
        self.schedule_named_style_draft()
        return True

    def set_named_styles(self, styles):
        styles = convert.clean_named_styles(styles)
        old = {s["id"]: s["props"] for s in self.named_styles()}
        new = {s["id"]: s["props"] for s in styles}
        if styles == self.named_styles():
            return
        changed = {key for key in old if old[key] != new.get(key)}
        repaint = []
        for page in self.pages.values():
            blocks = []
            block = page["doc"].firstBlock()
            while block.isValid():
                opening = block.blockFormat().property(editor.OPENING) or ""
                if (key := editor.named_style_id(opening)) in changed:
                    blocks.append((block, opening, key, editor.block_look(block)[0]))
                block = block.next()
            if blocks:
                repaint.append((page, blocks))
        self.app.book.named_styles = styles
        editor.use_named_styles(styles)
        for page, blocks in repaint:
            cursor = QTextCursor(page["doc"])
            cursor.beginEditBlock()
            for block, opening, key, old_look in blocks:
                # el id se toma antes de cambiar NAMED_LOOK: uno borrado ya no se reconoce como estilo
                new_opening = opening if key in new else convert.change_style_classes(opening, {key: ""})
                self.sheet._restyle(block, opening, new_opening, old_look)
            cursor.endEditBlock()  # el resaltado rehace solo los párrafos tocados: no hace falta todo
            if len(repaint) > 1:
                self.breathe()
        self.refresh_named_styles()

    def without_gone_styles(self, text):
        """Para el historial: text sin las clases de los estilos creados o borrados aquí que el libro ya no tiene. Al
        reabrir y rehacer (o deshacer) volvía la clase sin su definición."""
        had = [self.opened_named_styles]
        for before, after, *_ in self.named_style_undo + self.named_style_redo:
            had += [before, after]
        gone = {s["id"] for styles in had for s in styles} - {s["id"] for s in self.named_styles()}
        if not any(key in text for key in gone):
            return text

        def clean(m):
            opening = convert.change_style_classes(m[0], dict.fromkeys(gone, ""))
            return "" if opening == "<p>" and not self.app.book.origin else opening
        return re.sub(r"<(?:p|h[1-6])\b[^>]*>", clean, text)

    def refresh_named_styles(self):
        self.fill_named_styles()
        self.update_tools()
        self.code.classes = self.book_classes()
        self.files_written = False
        self.web_rev = None
        self.epub_lines = None
        if not self.files.isHidden():
            self.fill_files()
        if not self.web_on:
            # la regla de sangría del libro no cambia con un estilo: cada hoja ya rehízo la de sus párrafos
            self._redraw_css_previews(indents=False)

    def used_style_ids(self):
        """Incluye los ids aún usados al abrir el libro o en las hojas editadas."""
        # también las clases est-* del EPUB de origen: un estilo nuevo no puede tomar su nombre
        openings = [block.opening for block in self.app.book.blocks]
        openings += [m[0] for page in self.pages.values() for lines in self.sheet.all_lines(page["doc"])
                     for line in lines if (m := convert.OPENING.match(line))]
        return set(self.style_counts()) | {key for opening in openings for key in convert.named_style_ids(opening)}

    def style_counts(self):
        counts = Counter()
        for _, start, end, _ in self.sections:
            if start < 0:
                continue
            page = self.pages.get((start, end))
            if page is None:
                openings = (b.opening for b in self.app.book.blocks[start:end])
            else:
                openings = (m[0] for lines in self.sheet.all_lines(page["doc"]) for line in lines
                            if (m := convert.OPENING.match(line)))
            counts.update(key for opening in openings if (key := editor.named_style_id(opening)))
        return counts

    def breathe(self):
        """Entre capítulo y capítulo de un trabajo largo, la ventana pinta y late (sin congelarse); sin clics ni
        teclas, que llegarían a medio cambio."""
        QApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)

    def delete_named_style(self, key):
        """Carga las secciones afectadas para quitar la clase en la edición del libro."""
        current, selection = self.current, self.sheet.textCursor()
        web_on, self.web_on = self.web_on, False
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for _, start, end, _ in self.sections:
                if start >= 0 and (start, end) not in self.pages and any(
                        editor.named_style_id(b.opening) == key for b in self.app.book.blocks[start:end]):
                    self.open_section(start, end, quiet=True)
                    # de vuelta al de antes antes de pintar: la hoja no enseña los otros capítulos de paso
                    self.open_section(*current, quiet=True)
                    self.sheet.setTextCursor(selection)
                    self.breathe()
            with self.named_style_edit():
                self.set_named_styles([s for s in self.named_styles() if s["id"] != key])
        finally:
            self.web_on = web_on
            QApplication.restoreOverrideCursor()

    def manage_named_styles(self):
        if self.named_style_sheet():
            self.on_sheet(self._manage_named_styles)

    def _manage_named_styles(self):
        dialog = QDialog(self.win)
        dialog.setWindowTitle("Administrar estilos…")
        layout = QVBoxLayout(dialog)
        tree = QTreeWidget(dialog)
        tree.setHeaderLabels(["Estilo", "Párrafos"])
        tree.setRootIsDecorated(False)
        layout.addWidget(tree)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)

        def refill(selected=None):
            tree.clear()
            counts = self.style_counts()
            for style in self.named_styles():
                key = style["id"]
                item = QTreeWidgetItem(tree, [style["name"], str(counts[key])])
                item.setData(0, Qt.ItemDataRole.UserRole, key)
                if key == selected:
                    tree.setCurrentItem(item)
            if tree.currentItem() is None:
                tree.setCurrentItem(tree.topLevelItem(0))
            selected_style()

        def selected_style():
            item = tree.currentItem()
            key = item.data(0, Qt.ItemDataRole.UserRole) if item else None
            for button in (modify, rename, remove):
                button.setEnabled(bool(key))
            return next((s for s in self.named_styles() if s["id"] == key), None)

        def edit():
            style = selected_style()
            props = _style_properties(dialog, style)
            if props is not None:
                self.change_named_style(style["id"], props=props)

        def renaming():
            style = selected_style()
            name = self.ask_style_name(dialog, "Renombrar estilo", style)
            if name:
                self.change_named_style(style["id"], name=name)
                refill(style["id"])

        def deleting():
            style = selected_style()
            if qtk.messagebox.askyesno("Borrar estilo", f"¿Borrar «{style['name']}»? Sus párrafos volverán a Normal.",
                                       parent=dialog):
                self.delete_named_style(style["id"])
                refill()

        modify, rename, remove, close = (QPushButton(label, dialog) for label in
                                         ("Modificar…", "Renombrar…", "Borrar…", "Cerrar"))
        for button, action in ((modify, edit), (rename, renaming), (remove, deleting), (close, dialog.accept)):
            button.clicked.connect(action)
            buttons.addWidget(button)
        tree.itemSelectionChanged.connect(selected_style)
        refill(self.sheet.paragraph_style())
        dialog.exec()
