"""«Lo aprendido de tus correcciones»: qué umbral de párrafo usa cada grupo de traducción, y desactivarlo, olvidarlo o
recuperarlo."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHeaderView, QTreeWidget, QTreeWidgetItem

from lnc.motor import convert
from lnc.qt import qtk, theme
from lnc.qt.qtk import messagebox
from lnc.sesion import profiles

TITLE = "Lo aprendido de tus correcciones"
HELP = ("Al partir o unir párrafos en el editor, LightScriptor aprende cómo separa los párrafos cada grupo de traducción. "
        "Solo se aplica a libros que abras por primera vez, y nada sale de tu equipo.")


def effect(row):
    """Qué cambia en los libros nuevos del grupo, en palabras."""
    if row["off"]:
        return "Desactivado: reglas de siempre"
    if not row["books"]:
        return "Olvidado: reglas de siempre"
    step = row["threshold"] - convert.PARAGRAPH_SCORE
    if not step:
        return "Reglas de siempre: faltan correcciones"
    return "Parte menos los párrafos" if step > 0 else "Parte más los párrafos"


def show(owner):
    if owner.raise_tool("learning_window"):
        return
    win, column = owner.dialog(TITLE)
    win.resize(*theme.DIALOG["m"])
    note = qtk.label(HELP, "muted")
    note.setWordWrap(True)
    column.addWidget(note)
    empty = qtk.label("Todavía no hay correcciones de párrafos guardadas.")
    column.addWidget(empty)
    listing = QTreeWidget()
    listing.setRootIsDecorated(False)
    listing.setHeaderLabels(("Grupo", "Libros", "Correcciones", "En los libros nuevos"))
    for n in range(3):
        listing.header().setSectionResizeMode(n, QHeaderView.ResizeMode.ResizeToContents)
    listing.header().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
    column.addWidget(listing, 1)

    def chosen():
        item = listing.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item else None

    def update_buttons():
        row = chosen()
        toggle.setEnabled(row is not None)
        toggle.setText("Volver a usar" if row and row["off"] else "Desactivar")
        forget.setEnabled(bool(row and row["books"]))
        recover.setEnabled(bool(row and row["forgotten"]))

    def fill(group=None):
        rows = profiles.learned()
        listing.clear()
        for row in rows:
            item = QTreeWidgetItem(listing, [row["group"], str(row["books"]), str(row["fixes"]), effect(row)])
            item.setData(0, Qt.ItemDataRole.UserRole, row)
            if row["group"] == group or listing.currentItem() is None:
                listing.setCurrentItem(item)
        listing.setVisible(bool(rows))
        empty.setVisible(not rows)
        update_buttons()

    def act(action):
        row = chosen()
        if row is None:
            return
        try:
            profiles.change(row["group"], action)
        except (OSError, ValueError) as e:
            messagebox.showerror(TITLE, f"No se pudo cambiar lo aprendido. Inténtalo de nuevo en unos segundos.\n\n{e}")
        fill(row["group"])

    toggle = qtk.button("Desactivar", lambda: act("off" if not chosen()["off"] else "on"))
    forget = qtk.button("Olvidar", lambda: act("forget"))
    recover = qtk.button("Recuperar lo olvidado", lambda: act("recover"))
    listing.currentItemChanged.connect(lambda *_: update_buttons())
    column.addLayout(qtk.row(toggle, forget, recover, 1, qtk.button("Cerrar", win.close)))
    fill()
    owner.learning_window = win
    win.show()
