"""Ventana «Diccionario» del editor, como los diccionarios personalizados de Word: las palabras que la ortografía
da por buenas en el libro y su serie (App.words, el mismo de «Ortografía…» y de Opciones)."""

from pathlib import Path

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit, QListWidget, QVBoxLayout

from lnc.qt.qtk import Dialog, filedialog, messagebox
from lnc.qt.qtk import button as _button, label as _label, row as _row
from lnc.ventana.options import fold
from lnc.util.system import disk_reason


class DictionaryMixin:
    """Añade y quita palabras del diccionario de la serie y lo refleja al momento en el subrayado de la hoja."""

    def add_words(self, words):
        """Añade las palabras nuevas (sin espacios) y deja de subrayarlas, también con otras mayúsculas. Devuelve
        cuántas eran nuevas."""
        known = {w.lower() for w in self.app.words}
        new = []
        for word in " ".join(words).split():
            if word.lower() not in known:
                known.add(word.lower())
                new.append(word)
        if not new:
            return 0
        self.app.words.extend(new)
        lows = {w.lower() for w in new}
        self.ignored_words |= {w for w in self.unknown if w.lower() in lows}
        self.update_unknown({w for w in self.unknown if w.lower() in lows})
        self.app.autosave()
        return len(new)

    def remove_word(self, word):
        """Quita word del diccionario: la hoja la vuelve a revisar y, si no está en el de español, la subraya."""
        low = word.lower()
        self.app.words = [w for w in self.app.words if w.lower() != low]
        again = {w for w in self.unknown | self.checked if w.lower() == low}
        self.ignored_words -= again
        self.checked -= again
        self.update_unknown(again)
        self.check_new_words()
        self.app.autosave()

    def dictionary_dialog(self):
        if self.dictionary_window is not None and shiboken6.isValid(self.dictionary_window):
            self.dictionary_window.fill()
        else:
            self.dictionary_window = DictionaryWindow(self)
        self.dictionary_window.show()
        self.dictionary_window.raise_()
        self.dictionary_window.activateWindow()


class DictionaryWindow(Dialog):
    """Lista del diccionario con buscador, «Añadir», «Quitar», «Importar…» y «Exportar…» (.txt, una por línea)."""

    def __init__(self, ed):
        super().__init__(ed.win)
        self.ed = ed
        self.setWindowTitle("Diccionario")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(440, 520)
        column = QVBoxLayout(self)
        intro = _label("Palabras que la ortografía da por buenas en este libro y en los demás tomos de su serie: "
                       "nombres, términos inventados, onomatopeyas…", "muted")
        intro.setWordWrap(True)
        column.addWidget(intro)
        self.find = QLineEdit(placeholderText="Buscar")
        self.find.setClearButtonEnabled(True)
        self.find.textChanged.connect(lambda _: self.fill())
        column.addWidget(self.find)
        self.listing = QListWidget()
        self.listing.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.listing.itemSelectionChanged.connect(self.update_buttons)
        column.addWidget(self.listing, 1)
        self.count = _label("", "muted")
        column.addWidget(self.count)
        self.new = QLineEdit(placeholderText="Palabra nueva")
        self.new.returnPressed.connect(self.add)
        self.add_btn = _button("Añadir", self.add, "primary")
        self.drop_btn = _button("Quitar", self.drop)
        column.addLayout(_row(self.new, self.add_btn, self.drop_btn))
        column.addLayout(_row(_button("Importar…", self.import_words), _button("Exportar…", self.export_words), 1,
                              _button("Cerrar", self.close)))
        self.new.textChanged.connect(lambda _: self.update_buttons())
        self.fill()

    def fill(self):
        wanted = fold(self.find.text().strip())
        words = sorted(self.ed.app.words, key=fold)
        shown = [w for w in words if wanted in fold(w)]
        self.listing.clear()
        self.listing.addItems(shown)
        self.count.setText(f"{len(shown)} de {len(words)} palabras" if wanted else
                           "Aún no hay ninguna" if not words else f"{len(words)} palabra{'s' if len(words) != 1 else ''}")
        self.update_buttons()

    def update_buttons(self):
        self.add_btn.setEnabled(bool(self.new.text().strip()))
        self.drop_btn.setEnabled(bool(self.listing.selectedItems()))

    def add(self):
        text = self.new.text().strip()
        if not text:
            return
        added = self.ed.add_words([text])
        self.new.clear()
        self.fill()
        self.ed.tell(f"«{text}» añadida al diccionario de la serie" if added else f"«{text}» ya estaba en el diccionario")

    def drop(self):
        for item in self.listing.selectedItems():
            self.ed.remove_word(item.text())
        self.fill()

    def import_words(self):
        path = filedialog.askopenfilename(filetypes=[("Lista de palabras", "*.txt")], title="Importar palabras",
                                          parent=self)
        if not path:
            return
        try:
            lines = Path(path).read_text(encoding="utf-8-sig", errors="replace").splitlines()
        except OSError as e:
            messagebox.showerror("Importar palabras", f"No se pudo leer el archivo:\n{disk_reason(e)}", parent=self)
            return
        added = self.ed.add_words([line for line in lines if not line.lstrip().startswith("#")])
        self.fill()
        self.ed.tell(f"{added} palabra{'s' if added != 1 else ''} nueva{'s' if added != 1 else ''} en el diccionario")

    def export_words(self):
        path = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=[("Lista de palabras", "*.txt")],
                                            initialfile="diccionario.txt", title="Exportar palabras", parent=self)
        if not path:
            return
        try:
            Path(path).write_text("\n".join(sorted(self.ed.app.words, key=fold)) + "\n", encoding="utf-8")
        except OSError as e:
            messagebox.showerror("Exportar palabras", f"No se pudo guardar el archivo:\n{disk_reason(e)}", parent=self)
            return
        self.ed.tell(f"Diccionario exportado: {len(self.ed.app.words)} palabras")
