"""«Tamaños de lector…»: aparatos propios para la vista previa, junto a los de fábrica (pages.DEVICES)."""

from PySide6.QtWidgets import QDoubleSpinBox, QFormLayout, QLineEdit, QListWidget, QSpinBox

from lnc.qt import qtk, theme
from lnc.qt.qtk import messagebox
from lnc.ventana.pages import DEVICES

FACTORY = dict(DEVICES)
LIMITS = (200, 1600)  # puntos de ancho o de alto: menos no deja una línea; más, la página no se lee en la vista
PER_INCH = 420 / 3.6  # el e-reader de 6", de 3,6 × 4,8 pulgadas, es una página de 420 × 560


def clean(value):
    """{nombre: (ancho, alto)} de los ajustes, sin lo que no valga."""
    found = {}
    for name, size in (value.items() if isinstance(value, dict) else ()):
        if (isinstance(name, str) and name.strip() and name not in FACTORY and isinstance(size, list) and len(size) == 2
                and all(isinstance(v, int) and not isinstance(v, bool) and LIMITS[0] <= v <= LIMITS[1] for v in size)):
            found[name.strip()[:30]] = tuple(size)
    return found


def use(value):
    """Pone en DEVICES, el dict que leen la vista previa y el editor, los aparatos de los ajustes."""
    DEVICES.clear()
    DEVICES.update(FACTORY)
    DEVICES.update(clean(value))


def from_screen(inches, across, down):
    """Página de una pantalla de esa diagonal y esa resolución, a la misma escala que las de fábrica."""
    diagonal = (across ** 2 + down ** 2) ** 0.5
    return tuple(max(LIMITS[0], min(LIMITS[1], round(PER_INCH * inches * side / diagonal))) for side in (across, down))


def show(app):
    """Cuadro con los aparatos propios: añadir, cambiar y quitar."""
    win, column = app.dialog("Tamaños de lector", modal=True)
    sizes = clean(app.settings.get("devices"))
    listing = QListWidget()
    listing.setAccessibleName("Lectores propios")
    column.addWidget(listing, 1)
    name = QLineEdit(placeholderText="Por ejemplo, Kobo Clara")
    inches = QDoubleSpinBox(minimum=3, maximum=15, value=6, singleStep=0.1, decimals=1, suffix=" pulgadas")
    across, down = (QSpinBox(minimum=200, maximum=5000, value=v, suffix=" px") for v in (1072, 1448))
    width, height = (QSpinBox(minimum=LIMITS[0], maximum=LIMITS[1], value=v, suffix=" pt") for v in FACTORY['E-reader 6"'])
    form = QFormLayout()
    form.addRow("Nombre:", name)
    form.addRow("Pantalla:", qtk.row(inches, across, qtk.label("×"), down, qtk.button("Calcular la página", lambda: fit()), 1))
    form.addRow("Página:", qtk.row(width, qtk.label("×"), height, 1))
    column.addLayout(form)
    for widget, text in ((name, "Nombre del lector"), (inches, "Diagonal"), (across, "Píxeles de ancho"),
                         (down, "Píxeles de alto"), (width, "Ancho de la página"), (height, "Alto de la página")):
        widget.setAccessibleName(text)

    def fit():
        for box, value in zip((width, height), from_screen(inches.value(), across.value(), down.value())):
            box.setValue(value)

    def fill(chosen=""):
        listing.clear()
        for n, (label, (w, h)) in enumerate(sizes.items()):
            listing.addItem(f"{label} · {w} × {h} pt")
            if label == chosen:
                listing.setCurrentRow(n)

    def pick(n):
        if 0 <= n < len(sizes):
            label = list(sizes)[n]
            name.setText(label)
            for box, value in zip((width, height), sizes[label]):
                box.setValue(value)

    def put():
        label = name.text().strip()[:30]
        if not label or label in FACTORY:
            messagebox.showwarning("Tamaños de lector", "Escribe un nombre que no sea el de un lector de fábrica.", parent=win)
            return
        sizes[label] = (width.value(), height.value())
        fill(label)

    def drop():
        if 0 <= listing.currentRow() < len(sizes):
            del sizes[list(sizes)[listing.currentRow()]]
            fill()

    def accept():
        app.settings["devices"] = {label: list(size) for label, size in sizes.items()}
        app.save_settings()
        app.use_devices()
        win.close()
    listing.currentRowChanged.connect(pick)
    column.addLayout(qtk.row(qtk.button("Añadir o cambiar", put), qtk.button("Quitar", drop), 1,
                             qtk.button("Aceptar", accept, "primary"), qtk.button("Cancelar", win.close)))
    fill()
    win.parts = {"name": name, "width": width, "height": height, "put": put, "drop": drop, "accept": accept, "fit": fit,
                 "inches": inches, "across": across, "down": down}
    win.resize(*theme.DIALOG["s"])
    win.show()
    return win
