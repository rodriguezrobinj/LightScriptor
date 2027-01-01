"""«Comparar dos PDF…»: las dos ediciones emparejadas por contenido, sin guardar copias de sus páginas."""
from pathlib import Path

import shiboken6
from PySide6.QtCore import QEvent, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGraphicsScene, QGraphicsView, QHeaderView, QListWidget, QPlainTextEdit,
                               QSlider, QTabWidget, QToolTip, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from lnc.motor import convert, fidelity
from lnc.qt import qtk, theme
from lnc.sesion.render import Renderer

ORDERS = ("Por gravedad", "Por orden del libro")
FILTERS = ("Todas las páginas", "Solo con diferencias", "Solo graves", "Solo por revisar", "Solo menores")
EVERY = "Todas las categorías"
MODE_TIPS = {fidelity.TOLERANT: "Tolerante: no cuenta el suavizado de las letras, la resolución ni desplazamientos de hasta 3 pt",
             fidelity.STRICT: "Estricta: cuenta cualquier cambio, también los que no se ven a simple vista"}


def choose(app, result=None, parent=None):
    original = str(app.pdf) if result and app.pdf and str(app.pdf).lower().endswith(".pdf") else ""
    original = original or qtk.filedialog.askopenfilename([("PDF", "*.pdf")], title="PDF original")
    if not original:
        return
    result = result or qtk.filedialog.askopenfilename([("PDF", "*.pdf")], title="PDF resultante")
    if result:
        app.run(fidelity.audit, (original, str(result)), lambda data: display(app, original, str(result), data),
                report=True, busy="Comparando páginas…", parent=parent)


def summary(report):
    """Lo primero que se lee: la nota, qué se perdió y qué es solo aspecto."""
    whole = fidelity.overall(fidelity.scores(report))
    count = [sum(p.level == level for p in report.pages) for level in fidelity.LEVELS]
    loss = sum(f.loss for p in report.pages for f in p.seen)
    look = sum(not f.loss for p in report.pages for f in p.seen)
    said = f"Nota global · {fidelity.shown(whole.value)} de 100" if whole.value is not None else whole.reason
    return "\n".join((f"{said} · {convert.counted(len(report.pages), 'página')}: {convert.counted(count[0], 'grave')}, {count[1]} por revisar, "
                      f"{convert.counted(count[2], 'menor', 'menores')} y {convert.counted(count[3], 'igual', 'iguales')}",
                      f"Pérdidas o cambios de contenido: {loss} · Cambios de aspecto y de paginación: {look}"))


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

    def mark(self, box, color):
        """Rodea una zona y la trae a la vista."""
        rect = QRectF(box[0], box[1], box[2] - box[0], box[3] - box[1])
        pen = QPen(QColor(color), 2)
        pen.setCosmetic(True)
        self.scene().addRect(rect, pen)
        self.ensureVisible(rect, 40, 40)

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom.setValue(self.zoom.value() + (25 if event.angleDelta().y() > 0 else -25))
        else:
            super().wheelEvent(event)


class _BookMap(QWidget):
    """El libro entero en una franja: cada página, del color de su gravedad. Un clic la abre. La lista dice lo mismo en palabras."""
    picked = Signal(int)

    def __init__(self, pages, dark):
        super().__init__()
        self.pages, self.dark, self.at = pages, dark, -1
        self.setFixedHeight(18)
        self.setAccessibleName("Mapa del libro por gravedad")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def page_at(self, x):
        return max(0, min(len(self.pages) - 1, int(x * len(self.pages) / max(1, self.width()))))

    def paintEvent(self, event):
        painter = QPainter(self)
        colors, levels = theme.colors(self.dark), theme.mark_colors(self.dark)
        painter.fillRect(self.rect(), QColor(colors["line"]))
        step = self.width() / max(1, len(self.pages))
        # del más leve al más grave: en un libro largo varias páginas caen en el mismo píxel
        for level in fidelity.LEVELS[-2::-1]:
            for n, page in enumerate(self.pages):
                if page.level == level:
                    painter.fillRect(QRectF(n * step, 0, max(1.5, step), self.height()), QColor(levels[level]))
        if self.at >= 0:
            painter.setPen(QPen(QColor(colors["ink"]), 2))
            painter.drawRect(QRectF(self.at * step, 1, max(4.0, step), self.height() - 2))
        painter.end()

    def mousePressEvent(self, event):
        self.picked.emit(self.page_at(event.position().x()))

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip and self.pages:
            page = self.pages[self.page_at(event.pos().x())]
            QToolTip.showText(event.globalPos(), f"{page.label} · {page.level}", self)
            return True
        return super().event(event)


def _combo(names, title):
    box = QComboBox()
    box.addItems(names)
    box.setAccessibleName(title)
    box.setToolTip(title)
    return box


def _slider(name, low, high, value):
    slider = QSlider(Qt.Orientation.Horizontal)
    slider.setRange(low, high)
    slider.setValue(value)
    slider.setAccessibleName(name)
    slider.setToolTip(name)
    slider.setMaximumWidth(130)
    return slider


def display(app, original, result, report):
    win, column = app.dialog(f"Fidelidad de PDF · {Path(original).name} → {Path(result).name}")
    area = app.root.screen().availableGeometry()
    win.resize(max(theme.DIALOG["l"][0], area.width() * 4 // 5), max(theme.DIALOG["l"][1], area.height() * 4 // 5))
    head = qtk.label("")
    head.setTextFormat(Qt.TextFormat.PlainText)
    head.setWordWrap(True)
    mode = _combo(fidelity.MODES, "Tipo de comparación")
    mode.setCurrentText(report.mode)
    top = qtk.row(head, qtk.label("Comparación"), mode)
    top.setStretch(0, 1)
    column.addLayout(top)
    book = _BookMap(report.pages, app.dark)
    column.addWidget(book)
    tabs = QTabWidget()
    column.addWidget(tabs, 1)

    # Páginas
    pages = QWidget()
    inside = QVBoxLayout(pages)
    order, only, kind = _combo(ORDERS, "Orden de las páginas"), _combo(FILTERS, "Páginas mostradas"), _combo(
        (EVERY, *fidelity.CATEGORIES), "Categoría de las diferencias")
    look = _combo(fidelity.VIEWS, "Vista")
    zoom, blend = _slider("Ampliación", 100, 400, 100), _slider("Peso del resultado", 0, 100, 50)
    back = QCheckBox("Encajar el resultado")
    back.setToolTip("Quita el desplazamiento y el cambio de tamaño del resultado antes de compararlo")
    back.setChecked(True)
    inside.addLayout(qtk.row(only, kind, order, 1))
    inside.addLayout(qtk.row(look, back, 1, qtk.label("Mezcla"), blend, qtk.label("Zoom"), zoom))
    listing = QListWidget()
    listing.setAccessibleName("Páginas emparejadas")
    listing.setFixedWidth(210)
    views = [_View(zoom, "Página del original"), _View(zoom, "Página del resultado")]
    inside.addLayout(qtk.row(listing, *views), 1)
    info = QPlainTextEdit(readOnly=True)
    info.setAccessibleName("Diferencias de la página")
    info.setMaximumHeight(90)
    inside.addWidget(info)
    tabs.addTab(pages, "Páginas")

    # Resumen
    table = QTreeWidget()
    table.setAccessibleName("Notas por aspecto")
    table.setHeaderLabels(("Aspecto", "Nota", "Se midió en", "Confianza", "Cómo se calcula"))
    table.setRootIsDecorated(False)
    table.setWordWrap(True)
    table.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.header().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)  # la explicación, en las líneas que pida
    notes = qtk.label("", "muted")
    notes.setWordWrap(True)
    box = QWidget()
    lines = QVBoxLayout(box)
    lines.addWidget(table, 1)
    lines.addWidget(notes)
    tabs.addTab(box, "Resumen")

    status = qtk.label("", "muted")
    rows, drawer, spot = [], Renderer(), {"zone": -1, "last": False}

    def tell():
        """Lo que depende del modo: la nota, el mapa y las notas por aspecto."""
        head.setText(summary(report))
        mode.setToolTip(MODE_TIPS[report.mode])
        table.clear()
        scores = fidelity.scores(report)
        for s in (fidelity.overall(scores), *scores):
            item = QTreeWidgetItem(table, [s.name, "No medible" if s.value is None else fidelity.shown(s.value),
                                           "—" if s.value is None else f"{100 * s.coverage:.0f} %", s.confidence or "—",
                                           s.reason or s.formula])
            item.setToolTip(4, s.formula)
        p, count = report.pictures, report.words
        said = [f"Palabras · {count[0]} en el original y {count[1]} en el resultado"]
        if p.get("todas"):
            said.append(f"Ilustraciones · siguen {p['siguen']} de {p['todas']}, {p['menos resolución']} con menos resolución")
        notes.setText("\n".join(said + report.pairs))
        book.update()

    def fill(*_):
        keep = page()
        wanted = {2: "Grave", 3: "Revisar", 4: "Menor"}.get(only.currentIndex())
        shown = [p for p in report.pages if only.currentIndex() == 0 or (p.level == wanted if wanted else p.level != "Igual")]
        if kind.currentIndex():
            shown = [p for p in shown if any(f.category == kind.currentText() for f in p.seen)]
        rows[:] = fidelity.by_severity(shown) if order.currentIndex() == 0 else shown
        listing.blockSignals(True)
        listing.clear()
        listing.addItems([f"{p.label} · {fidelity.STATUS[p.status]}" + (f" · {p.level}" if p.level != "Igual" else "")
                          for p in rows])
        listing.setCurrentRow(next((n for n, p in enumerate(rows) if p is keep), 0) if rows else -1)
        listing.blockSignals(False)
        turn()
        if not rows:
            info.setPlainText("Ninguna página cumple el filtro." if kind.currentIndex() or wanted else "No hay diferencias.")
            for view in views:
                view.scene().clear()

    def page():
        n = listing.currentRow()
        return rows[n] if 0 <= n < len(rows) else None

    def zones(p):
        """Las zonas de la página que el filtro deja ver, de arriba abajo."""
        return sorted((b for f in p.seen for b in f.boxes if kind.currentIndex() in (0, 1 + fidelity.CATEGORIES.index(f.category))),
                      key=lambda b: (b[1], b[0]))

    def turn(*_):
        p = page()
        spot["zone"] = len(zones(p)) - 1 if p and spot["last"] else -1
        spot["last"] = False
        ask()

    def ask(*_):
        p, name = page(), look.currentText()
        blend.setEnabled(name == fidelity.VIEWS[3])
        views[1].setVisible(name == fidelity.VIEWS[0])
        book.at = next((n for n, other in enumerate(report.pages) if other is p), -1)
        book.update()
        if p is None:
            return
        moved = (p.scale, *p.shift) != (1, 0, 0) and p.tolerant is not None
        back.setEnabled(moved)
        seen = [f for f in p.seen if kind.currentIndex() in (0, 1 + fidelity.CATEGORIES.index(f.category))]
        info.setPlainText("\n".join(f"{f.level} · {f.category} · {f.text}" + ("" if f.sure else " (estimado)") for f in seen)
                          or "Mismo texto, hoja, fuentes, imágenes y aspecto.")
        room = max(min(views[0].viewport().width(), views[0].viewport().height()), 200)
        width = min(2400, round(room * zoom.value() / 100 * win.devicePixelRatioF()))
        sides = [tuple(filter(None, (first, *more))) for first, more in ((p.left, p.more_left), (p.right, p.more_right))]
        drawer.ask(fidelity.view, original, result, *sides, name, width, blend.value() / 100,
                   (p.scale, *p.shift) if moved and back.isChecked() else (1, 0, 0))
        spot["width"], spot["page"] = width, p
        status.setText("Dibujando…")

    def outline():
        """Rodea en las dos páginas la zona elegida con «Siguiente»."""
        p = spot.get("page")
        found = zones(p) if p else []
        if not 0 <= spot["zone"] < len(found) or not p.size:
            return
        point, area = spot["width"] / p.size, found[spot["zone"]]
        color = theme.mark_colors(False)[p.level] if p.level != "Igual" else "#d32f2f"  # las páginas se ven siempre claras
        views[0].mark([v * point for v in area], color)
        if look.currentIndex() == 0:
            views[1].mark([(v * p.scale + p.shift[n % 2]) * point for n, v in enumerate(area)], color)
        status.setText(f"Diferencia {spot['zone'] + 1} de {len(found)} en la página")

    def poll():
        if not shiboken6.isValid(win):
            drawer.close()
            return
        if answer := drawer.poll():
            pictures, error = answer
            status.setText(error)
            for view, picture in zip(views, pictures or ()):
                view.paint(picture, 1 / win.devicePixelRatioF())
            if not error:
                outline()
        qtk.after(30, poll)

    def step(by):
        """La diferencia siguiente o anterior: dentro de la página y, al acabarlas, en la página que toque."""
        p = page()
        if p is None:
            return
        at, there = spot["zone"] + by, len(zones(p))
        if 0 <= at < there:
            spot["zone"] = at
            ask()
        elif 0 <= listing.currentRow() + by < listing.count():
            spot["last"] = by < 0
            listing.setCurrentRow(listing.currentRow() + by)
        else:
            status.setText("No hay más diferencias")

    def leap(by):
        listing.setCurrentRow(max(0, min(listing.count() - 1, listing.currentRow() + by)))

    def pick(n):
        wanted = report.pages[n]
        if not any(p is wanted for p in rows):
            kind.setCurrentIndex(0)
            only.setCurrentIndex(0)
        tabs.setCurrentIndex(0)
        listing.setCurrentRow(next(k for k, p in enumerate(rows) if p is wanted))

    def change_mode(*_):
        fidelity.grade(report, mode.currentText())
        tell()
        fill()

    def save():
        path = qtk.filedialog.asksaveasfilename(filetypes=[("Página web", "*.html"), ("JSON", "*.json")],
                                                initialfile=f"Fidelidad - {Path(result).stem}.html", parent=win)
        if path and not app.run(fidelity.export, (report, path, original, result),
                                lambda where: app.status.setText(f"Informe guardado en {where}"), report=True,
                                busy="Guardando el informe…", parent=win):
            status.setText("Espera a que termine el trabajo en curso")

    for one, other in (views, views[::-1]):
        for bar in ("horizontalScrollBar", "verticalScrollBar"):
            getattr(one, bar)().valueChanged.connect(getattr(other, bar)().setValue)
    only.setCurrentIndex(1 if any(p.level != "Igual" for p in report.pages) else 0)
    for each in (order, only, kind):
        each.currentIndexChanged.connect(fill)
    mode.currentIndexChanged.connect(change_mode)
    listing.currentRowChanged.connect(turn)
    look.currentIndexChanged.connect(ask)
    zoom.valueChanged.connect(ask)
    blend.valueChanged.connect(ask)
    back.toggled.connect(ask)
    book.picked.connect(pick)
    qtk.watch(views[0].viewport(), lambda event: ask() if event.type() == QEvent.Type.Resize else None)
    for keys, run in (("Ctrl+Down", lambda: leap(1)), ("Ctrl+Up", lambda: leap(-1)), ("F3", lambda: step(1)),
                      ("Shift+F3", lambda: step(-1))):
        QShortcut(QKeySequence(keys), win, activated=run)
    before, after = qtk.button("Diferencia anterior", lambda: step(-1)), qtk.button("Diferencia siguiente", lambda: step(1))
    before.setToolTip("Mayús+F3. Ctrl+↑ cambia de página")
    after.setToolTip("F3. Ctrl+↓ cambia de página")
    column.addLayout(qtk.row(qtk.button("Exportar informe…", save), status, 1, before, after, qtk.button("Cerrar", win.close)))
    tell()
    fill()
    poll()
    win.show()
    return win
