"""«Comparar dos PDF…»: las dos ediciones emparejadas por contenido, sin guardar copias de sus páginas."""
from pathlib import Path

import shiboken6
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import QCheckBox, QComboBox, QGraphicsScene, QGraphicsView, QListWidget, QPlainTextEdit, QSlider

from lnc.motor import convert, fidelity
from lnc.qt import qtk, theme
from lnc.sesion.render import Renderer

ORDERS = ("Por gravedad", "Por orden del libro")
FILTERS = ("Todas las páginas", "Solo con diferencias")


def choose(app, result=None):
    original = str(app.pdf) if result and app.pdf and str(app.pdf).lower().endswith(".pdf") else ""
    original = original or qtk.filedialog.askopenfilename([("PDF", "*.pdf")], title="PDF original")
    if not original:
        return
    result = result or qtk.filedialog.askopenfilename([("PDF", "*.pdf")], title="PDF resultante")
    if result:
        app.run(fidelity.audit, (original, str(result)), lambda data: display(app, original, str(result), data),
                report=True, busy="Comparando páginas…")


def summary(report):
    """Lo primero que se lee: qué está comprobado y qué es una estimación."""
    count = [sum(p.level == level for p in report.pages) for level in fidelity.LEVELS]
    lines = [f"{convert.counted(len(report.pages), 'página')} · {count[0]} graves · {count[1]} por revisar · "
             f"{count[2]} menores · {count[3]} iguales"]
    if report.text_score is None:
        lines.append("Comprobado · sin texto que comparar.")
    else:
        lost = sum(len(t.split()) for _, t in report.missing)
        lines.append(f"Comprobado en el texto extraíble · {convert.counted(lost, 'palabra')} del original sin aparecer en el "
                     f"resultado, {sum(len(t.split()) for _, t in report.added)} añadidas y "
                     f"{convert.counted(len(report.moved), 'fragmento')} en otra página.")
    lines.append("Estimado · la coincidencia de tinta mide el aspecto. No demuestra que el texto esté completo.")
    return "\n".join(lines + report.pairs)


class _View(QGraphicsView):
    """Una página. Ctrl y rueda amplían las dos a la vez."""

    def __init__(self, zoom, name):
        super().__init__()
        self.setScene(QGraphicsScene(self))  # con dueño: sin él, Python la recogía y la vista quedaba vacía
        self.setAccessibleName(name)
        self.zoom = zoom
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setMinimumSize(120, 120)

    def paint(self, picture, scale):
        width, height, data = picture
        self.scene().clear()
        self.scene().addPixmap(QPixmap.fromImage(QImage(data, width, height, width * 3, QImage.Format.Format_RGB888)))
        self.setSceneRect(0, 0, width, height)
        self.resetTransform()
        self.scale(scale, scale)

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom.setValue(self.zoom.value() + (25 if event.angleDelta().y() > 0 else -25))
        else:
            super().wheelEvent(event)


def display(app, original, result, report):
    win, column = app.dialog(f"Fidelidad de PDF · {Path(original).name} → {Path(result).name}")
    win.resize(*theme.DIALOG["l"])
    head = qtk.label(summary(report))
    head.setTextFormat(Qt.TextFormat.PlainText)
    head.setWordWrap(True)
    column.addWidget(head)
    order, only, mode = QComboBox(), QComboBox(), QComboBox()
    order.addItems(ORDERS)
    only.addItems(FILTERS)
    only.setCurrentIndex(1 if any(p.level != "Igual" for p in report.pages) else 0)
    mode.addItems(fidelity.VIEWS)
    for box, name in ((order, "Orden de las páginas"), (only, "Páginas mostradas"), (mode, "Vista")):
        box.setAccessibleName(name)
        box.setToolTip(name)
    zoom, blend = (QSlider(Qt.Orientation.Horizontal) for _ in range(2))
    for slider, name, low, high, value in ((zoom, "Ampliación", 100, 400, 100), (blend, "Peso del resultado", 0, 100, 50)):
        slider.setRange(low, high)
        slider.setValue(value)
        slider.setAccessibleName(name)
        slider.setToolTip(name)
        slider.setMaximumWidth(130)
    back = QCheckBox("Corregir el desplazamiento")
    column.addLayout(qtk.row(order, only, mode, 1, back, qtk.label("Mezcla"), blend, qtk.label("Zoom"), zoom))
    listing = QListWidget()
    listing.setAccessibleName("Páginas emparejadas")
    listing.setFixedWidth(210)
    views = [_View(zoom, "Página del original"), _View(zoom, "Página del resultado")]
    column.addLayout(qtk.row(listing, *views), 1)
    info = QPlainTextEdit(readOnly=True)
    info.setAccessibleName("Diferencias de la página")
    info.setMaximumHeight(120)
    column.addWidget(info)
    status = qtk.label("", "muted")
    rows, drawer = [], Renderer()

    def fill(*_):
        shown = [p for p in report.pages if only.currentIndex() == 0 or p.level != "Igual"]
        rows[:] = fidelity.by_severity(shown) if order.currentIndex() == 0 else shown
        listing.blockSignals(True)
        listing.clear()
        listing.addItems([f"{p.label} · {fidelity.STATUS[p.status]}" + (f" · {p.level}" if p.level != "Igual" else "")
                          for p in rows])
        listing.blockSignals(False)
        listing.setCurrentRow(0 if rows else -1)
        if not rows:
            info.setPlainText("No hay diferencias.")

    def page():
        n = listing.currentRow()
        return rows[n] if 0 <= n < len(rows) else None

    def ask(*_):
        p, name = page(), mode.currentText()
        blend.setEnabled(name == fidelity.VIEWS[2])
        views[1].setVisible(name == fidelity.VIEWS[0])
        if p is None:
            return
        back.setEnabled(p.shift != (0, 0))
        parts = [("Comprobado", p.facts), ("Estimado", p.estimates)]
        info.setPlainText("\n".join(f"{title} · {text}" for title, texts in parts for text in texts)
                          or "Mismo texto, hoja, fuentes e imágenes.")
        room = max(min(views[0].viewport().width(), views[0].viewport().height()), 200)
        width = min(2400, round(room * zoom.value() / 100 * win.devicePixelRatioF()))
        drawer.ask(fidelity.view, original, result, p.left, p.right, name, width, blend.value() / 100,
                   p.shift if back.isChecked() and back.isEnabled() else (0, 0))
        status.setText("Dibujando…")

    def poll():
        if not shiboken6.isValid(win):
            drawer.close()
            return
        if answer := drawer.poll():
            pictures, error = answer
            status.setText(error)
            for view, picture in zip(views, pictures or ()):
                view.paint(picture, 1 / win.devicePixelRatioF())
        qtk.after(30, poll)

    def step(by):
        listing.setCurrentRow(max(0, min(listing.count() - 1, listing.currentRow() + by)))

    for one, other in (views, views[::-1]):
        for bar in ("horizontalScrollBar", "verticalScrollBar"):
            getattr(one, bar)().valueChanged.connect(getattr(other, bar)().setValue)
    for box in (order, only):
        box.currentIndexChanged.connect(fill)
    listing.currentRowChanged.connect(ask)
    mode.currentIndexChanged.connect(ask)
    zoom.valueChanged.connect(ask)
    blend.valueChanged.connect(ask)
    back.toggled.connect(ask)
    qtk.watch(views[0].viewport(), lambda event: ask() if event.type() == QEvent.Type.Resize else None)
    for key, by in (("Ctrl+Down", 1), ("Ctrl+Up", -1)):
        QShortcut(QKeySequence(key), win, activated=lambda by=by: step(by))
    column.addLayout(qtk.row(status, 1, qtk.button("Anterior", lambda: step(-1)), qtk.button("Siguiente", lambda: step(1)),
                             qtk.button("Cerrar", win.close)))
    fill()
    poll()
    win.show()
    return win
