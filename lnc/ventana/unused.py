"""Muestra los recursos sin uso y permite limpiar el EPUB de salida."""

import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHeaderView, QTreeWidget, QTreeWidgetItem

from lnc.motor import convert
from lnc.qt import qtk, theme
from lnc.qt.qtk import messagebox
from lnc.util import sidefiles


GROUPS = (("images", "Imágenes"), ("fonts", "Fuentes"), ("styles", "Hojas de estilo"), ("rules", "Reglas CSS"))
TITLE = "Archivos sin uso"
READ_ERRORS = (OSError, zipfile.BadZipFile, ET.ParseError, KeyError, StopIteration, ValueError,
               NotImplementedError, RuntimeError)


def show(owner):
    """Abre el informe sobre el mismo EPUB que se entregó al guardar."""
    if owner.raise_tool("unused_window"):
        return
    if owner.done:
        owner.status.setText("Espera a que termine el trabajo en curso")
        return
    path = Path(owner.epub_output)
    if (not owner.book or not owner.pdf or not owner.epub_output
            or not path.is_file() or path.resolve() == Path(owner.pdf).resolve()):
        messagebox.showinfo(TITLE, "Primero genera el EPUB de salida del libro abierto.")
        return
    win, column = owner.dialog(TITLE, modal=True)
    win.resize(*theme.DIALOG["m"])
    name = qtk.label(path.name, "muted")
    name.setTextFormat(Qt.TextFormat.PlainText)
    name.setToolTip(str(path))
    column.addWidget(name)
    empty = qtk.label("No hay archivos ni reglas sin uso.")
    column.addWidget(empty)
    listing = QTreeWidget()
    listing.setHeaderLabels(("Archivo o regla", "Tamaño del archivo"))
    listing.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    listing.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
    column.addWidget(listing, 1)
    rows = []

    def update_button():
        remove.setEnabled(any(item.checkState(0) == Qt.CheckState.Checked for item, _, _ in rows))

    def fill():
        report = convert.unused_files(path)
        with zipfile.ZipFile(path) as z:
            sizes = {info.filename: info.file_size for info in z.infolist()}
        unchecked = {(key, entry) for item, key, entry in rows if item.checkState(0) == Qt.CheckState.Unchecked}
        rows.clear()
        listing.clear()
        for key, label in GROUPS:
            if not report[key]:
                continue
            group = QTreeWidgetItem(listing, [label])
            for entry in report[key]:
                file, selector = entry if key == "rules" else (entry, "")
                caption = f"{selector} — {file}" if selector else file
                item = QTreeWidgetItem(group, [caption, sidefiles.size_text(sizes.get(file, 0))])
                item.setToolTip(0, caption)
                item.setCheckState(0, Qt.CheckState.Unchecked if (key, entry) in unchecked else Qt.CheckState.Checked)
                rows.append((item, key, entry))
        listing.expandAll()
        listing.setVisible(bool(rows))
        empty.setVisible(not rows)
        update_button()

    def clean():
        selected = [(key, entry) for item, key, entry in rows if item.checkState(0) == Qt.CheckState.Checked]
        files = [entry for key, entry in selected if key != "rules"]
        rules = [entry for key, entry in selected if key == "rules"]
        try:
            removed = convert.remove_unused(path, files, rules)
            if any(removed):
                owner.remember_unused(*removed)
            fill()
        except READ_ERRORS:
            messagebox.showerror(TITLE, "No se pudo limpiar o volver a leer el EPUB de salida.")

    remove = qtk.button("Quitar seleccionados", clean, "primary")
    listing.itemChanged.connect(update_button)
    column.addLayout(qtk.row(1, remove, qtk.button("Cerrar", win.close)))
    try:
        fill()
    except READ_ERRORS:
        win.close()
        messagebox.showerror(TITLE, "No se pudo leer el EPUB de salida.")
        return
    owner.unused_window = win
    win.show()
