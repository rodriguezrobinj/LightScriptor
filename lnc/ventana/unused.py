"""Muestra los recursos sin uso y permite limpiar el EPUB de salida."""

from pathlib import Path

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHeaderView, QTreeWidget, QTreeWidgetItem

from lnc.qt import qtk, theme
from lnc.qt.qtk import messagebox
from lnc.sesion.conversion import UNUSED_ERRORS as READ_ERRORS, _unused_listing
from lnc.util import sidefiles


GROUPS = (("images", "Imágenes"), ("fonts", "Fuentes"), ("styles", "Hojas de estilo"), ("rules", "Reglas CSS"))
TITLE = "Archivos sin uso"


def show(owner):
    """Abre el informe sobre el mismo EPUB que se entregó al guardar. Leerlo y limpiarlo van en el proceso de
    trabajo: con un EPUB grande, la ventana no se congela."""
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

    def opened(result):
        _, report, sizes, error = result
        if report is None:
            messagebox.showerror(TITLE, f"No se pudo leer el EPUB de salida.\n\n{error}")
            return
        if owner.book and Path(owner.epub_output) == path:  # sigue siendo el libro que lo pidió
            _window(owner, path, report, sizes)

    owner.run(_unused_listing, (str(path),), opened, busy="Buscando archivos sin uso…")


def _window(owner, path, report, sizes):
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

    def fill(report, sizes):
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

    def cleaned(result):
        removed, report, sizes, _ = result
        if any(removed):  # el EPUB ya cambió: se recuerda aunque el diálogo se haya cerrado o falle la relectura
            owner.remember_unused(*removed)
        if not shiboken6.isValid(win):
            return
        listing.setEnabled(True)
        if report is None:
            update_button()
            messagebox.showerror(TITLE, "No se pudo limpiar o volver a leer el EPUB de salida.")
            return
        fill(report, sizes)

    def clean():
        selected = [(key, entry) for item, key, entry in rows if item.checkState(0) == Qt.CheckState.Checked]
        files = [entry for key, entry in selected if key != "rules"]
        rules = [entry for key, entry in selected if key == "rules"]
        remove.setEnabled(False)  # hasta que vuelva la lista nueva: un segundo clic no repite la limpieza
        listing.setEnabled(False)

        def again():
            if shiboken6.isValid(win):
                listing.setEnabled(True)
                update_button()
        if not owner.run(_unused_listing, (str(path), files, rules), cleaned, busy="Quitando archivos sin uso…", stopped=again):
            again()

    remove = qtk.button("Quitar seleccionados", clean, "primary")
    listing.itemChanged.connect(update_button)
    column.addLayout(qtk.row(1, remove, qtk.button("Cerrar", win.close)))
    fill(report, sizes)
    owner.unused_window = win
    win.show()
