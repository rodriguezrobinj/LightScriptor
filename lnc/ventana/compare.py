"""«Comparar ediciones…»: dos libros en cualquier formato, por su contenido y su estructura, y sus páginas si las tienen."""
import shutil
import tempfile
from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QComboBox, QHeaderView, QLineEdit, QListWidget, QSpinBox, QTreeWidget,
                               QTreeWidgetItem)

from lnc.motor import convert
from lnc.motor.compare import pages, report
from lnc.qt import qtk, theme
from lnc.qt.qtk import filedialog
from lnc.ventana import fidelity

TYPES = [("Libros", "*.epub *.pdf *.docx *.html *.htm *.md *.txt")]


def choose(app, right=""):
    """Pide las dos ediciones. Con un libro abierto, el original es el suyo."""
    win, column = app.dialog("Comparar ediciones")
    win.setMinimumWidth(theme.DIALOG["s"][0])
    fields = []
    for title, value in (("Original", str(app.pdf) if app.book and app.pdf else ""), ("Resultado", str(right))):
        field = QLineEdit(value)
        field.setAccessibleName(title)

        def pick(field=field, title=title):
            if path := filedialog.askopenfilename(TYPES, title=title, parent=win):
                field.setText(path)
        fields.append(field)
        column.addWidget(qtk.label(title, "section"))
        column.addLayout(qtk.row(field, qtk.button("Elegir…", pick)))
    visual = QCheckBox("Comparar también sus páginas")
    visual.setChecked(True)
    screen, size = QComboBox(), QSpinBox()
    screen.addItems(list(pages.SCREENS))
    screen.setCurrentIndex(1)
    screen.setAccessibleName("Pantalla para los EPUB")
    size.setRange(6, 24)
    size.setValue(pages.FONT)
    size.setSuffix(" pt")
    size.setAccessibleName("Letra para los EPUB")
    column.addWidget(visual)
    column.addLayout(qtk.row(qtk.label("Pantalla y letra de los EPUB"), screen, size, 1))
    status = qtk.label("", "warn")
    column.addWidget(status)

    def start():
        paths = [f.text().strip() for f in fields]
        if any(not Path(p).is_file() for p in paths):
            status.setText("Elige dos archivos que existan.")
            return
        folder = tempfile.mkdtemp(prefix="lnepub-comparar-")
        args = (*paths, visual.isChecked(), pages.SCREENS[screen.currentText()], size.value(), folder)
        if app.run(pages.audit, args, lambda data: show(app, paths, folder, *data), report=True, busy="Comparando ediciones…", partial=[folder]):
            win.close()

    column.addLayout(qtk.row(1, qtk.button("Comparar", start, "primary"), qtk.button("Cancelar", win.close)))
    win.show()
    return win


def show(app, paths, folder, result, paged, editions):
    win, column = app.dialog(f"Ediciones · {Path(paths[0]).name} → {Path(paths[1]).name}")
    win.resize(*theme.DIALOG["l"])
    win.destroyed.connect(lambda: shutil.rmtree(folder, ignore_errors=True))
    scores = QTreeWidget()
    scores.setAccessibleName("Notas por aspecto")
    scores.setHeaderLabels(("Aspecto", "Nota", "Cobertura", "Confianza", "Cómo se calcula"))
    scores.setRootIsDecorated(False)
    scores.setFixedHeight(190)
    for s in result.scores:
        item = QTreeWidgetItem(scores, [s.name, "No medible" if s.value is None else f"{s.value:.1f}".replace(".", ","),
                                        "—" if s.value is None else f"{100 * s.coverage:.0f} %", s.confidence or "—",
                                        s.reason or s.formula])
        item.setToolTip(4, s.formula)
    scores.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    column.addWidget(scores)
    for note in result.notes:
        line = qtk.label(note, "muted")
        line.setWordWrap(True)
        column.addWidget(line)
    counts = {k: sum(d.kind == k for d in result.differences) for k in report.KINDS}
    kinds = [k for k, n in counts.items() if n]
    only = QComboBox()
    only.setAccessibleName("Tipo de diferencia")
    only.addItems([f"Todas las diferencias ({len(result.differences)})", *(f"{report.KINDS[k]} ({counts[k]})" for k in kinds)])
    column.addLayout(qtk.row(only, 1))
    listing = QListWidget()
    listing.setAccessibleName("Diferencias")
    listing.setWordWrap(True)
    column.addWidget(listing, 1)

    def fill(*_):
        listing.clear()
        shown = [d for d in result.differences if not only.currentIndex() or d.kind == kinds[only.currentIndex() - 1]]
        for d in shown:
            place = " → ".join(filter(None, (d.left, d.right)))
            listing.addItem(f"{d.title} · {place}\n{d.text}" + (f" {d.detail}" if d.detail else ""))
        if not shown:
            listing.addItem("No hay diferencias.")

    def save():
        path = filedialog.asksaveasfilename(filetypes=[("Página web", "*.html"), ("JSON", "*.json")],
                                            initialfile="Comparación.html", parent=win)
        if path:
            report.export(result, path)
            app.status.setText(f"Comparación guardada en {path}")

    def adjust():
        win.close()
        app.design_template()

    only.currentIndexChanged.connect(fill)
    fill()
    left = [qtk.button("Exportar…", save)]
    if paged:
        left.append(qtk.button("Ver páginas…", lambda: fidelity.display(app, *(e.path for e in editions), paged)))
    if app.book and any(s.name in ("Tipografía", "Márgenes") and s.value is not None and s.value < 100 for s in result.scores):
        tune = qtk.button("Ajustar la plantilla…", adjust)
        tune.setToolTip("Abre «Diseñar plantilla…». En «PDF y Word» se mide un modelo, se ve el resultado y se acepta o se cancela")
        left.append(tune)
    column.addLayout(qtk.row(*left, 1, qtk.button("Cerrar", win.close)))
    win.show()
    app.status.setText(convert.counted(len(result.differences), "diferencia") + " entre las dos ediciones")
    return win
