"""Ventanas de los proyectos portátiles: elegir qué se guarda, abrir uno, y las copias automáticas."""
import zipfile
import zlib
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QFileDialog, QHeaderView, QInputDialog, QSpinBox, QTreeWidget, QTreeWidgetItem

from lnc.motor import convert
from lnc.qt import qtk, theme
from lnc.qt.qtk import messagebox
from lnc.sesion import backups, projects
from lnc.util import association, sidefiles
from lnc.util.system import disk_reason

FILTER = "Proyecto LightScriptor (*.lncproj)"
ROLE = Qt.ItemDataRole.UserRole


def _errors(work, *args):
    """work(*args) en el proceso de trabajo, con sus errores de formato dichos como los de un libro."""
    try:
        return work(*args)
    except ValueError as e:
        raise convert.BookError(str(e)) from e
    except (zipfile.BadZipFile, zlib.error, EOFError) as e:  # su texto va en inglés
        raise convert.BookError("El proyecto está dañado o no es un proyecto.") from e


def save(app):
    """«Guardar copia portátil…»: primero mira qué hay y qué queda fuera, y deja elegir."""
    if app.save_review():
        app.run(_errors, (projects.survey, app.pdf), lambda found: choose_parts(app, found), busy="Mirando qué se puede guardar…")


def choose_parts(app, found):
    win, column = app.dialog("Guardar copia portátil", modal=True)
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
    column.addWidget(qtk.label("Qué se guarda", "section"))
    boxes = {}
    for part, name in projects.PARTS.items():
        files = found.files[part]
        if not files:
            continue
        box = boxes[part] = QCheckBox(f"{name} · {sidefiles.file_size(found.size(part))}")
        box.setChecked(True)
        if part == "source":  # sin el original no se podría abrir en otro equipo
            box.setEnabled(False)
        column.addWidget(box)
    column.addWidget(qtk.label("La revisión va siempre. Las claves y las rutas de este equipo no se guardan.", "muted"))
    if found.left:
        column.addWidget(qtk.label("Queda fuera", "section"))
        listing = QTreeWidget()
        listing.setAccessibleName("Lo que queda fuera")
        listing.setHeaderLabels(("Recurso", "Motivo"))
        listing.setRootIsDecorated(False)
        for what, why in found.left:
            QTreeWidgetItem(listing, [what, why])
        listing.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        listing.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        listing.header().setStretchLastSection(False)
        listing.setMinimumSize(520, 120)
        column.addWidget(listing, 1)
    column.addLayout(qtk.row(1, qtk.button("Guardar…", win.accept, "primary"), qtk.button("Cancelar", win.reject)))
    accepted = win.exec()
    parts = [part for part, box in boxes.items() if box.isChecked()]
    win.deleteLater()
    if not accepted:
        return
    target, _ = QFileDialog.getSaveFileName(app.root, "Guardar copia portátil", str(app.pdf.with_suffix(".lncproj")), FILTER)
    if not target:
        return
    if not target.lower().endswith(".lncproj"):
        if not qtk.confirm_name(target, target + ".lncproj"):
            return
        target += ".lncproj"
    app.run(_pack, (app.pdf, target, parts), lambda path: app.status.setText(f"Proyecto guardado en {path}"), report=True,
            busy="Empaquetando proyecto…")


def _pack(source, target, parts, progress=None):
    return _errors(projects.pack, source, target, parts, False, progress)


def _unpack(path, folder, source=None, progress=None):
    return _errors(projects.unpack, path, folder, source, progress)


def restore(app):
    path, _ = QFileDialog.getOpenFileName(app.root, "Abrir proyecto portátil", app.settings.get("folder") or "", FILTER)
    if path:
        open_project(app, path)


def open_project(app, path, source=None):
    """Recupera un proyecto en una carpeta nueva y abre su libro."""
    folder = QFileDialog.getExistingDirectory(app.root, f"Elige dónde crear la carpeta de «{Path(path).stem}»",
                                              str(Path(source or path).parent))
    if folder:
        app.run(_unpack, (path, folder, source), app.open_path, report=True, busy="Recuperando proyecto…")


def stage(app):
    selected, ok = QInputDialog.getItem(app.root, "Estado editorial", app.pdf.name, projects.STAGES,
                                        projects.STAGES.index(app.stage), False)
    if ok:
        app.stage = selected
        if app.save_review():
            app.status.setText(f"Estado editorial · {selected}")


def associate(app, on):
    """Que un doble clic en un .lncproj abra LightScriptor, o dejarlo como estaba."""
    try:
        association.register() if on else association.unregister()
    except OSError as e:
        messagebox.showerror("Asociar proyectos", f"Windows no dejó cambiarlo: {disk_reason(e)}")
    else:
        app.status.setText("Los .lncproj se abren con LightScriptor" if on else "Los .lncproj ya no se abren con LightScriptor")


def copies(app):
    """«Copias automáticas…»: cada cuánto, cuántas, y volver a una."""
    options = backups.clean(app.settings.get("backups"))
    win, column = app.dialog("Copias automáticas")
    win.resize(*theme.DIALOG["m"])
    on = QCheckBox("Guardar copias de la revisión mientras trabajo")
    on.setChecked(options["on"])
    column.addWidget(on)
    fields = {}
    for name, text, suffix in (("every", "Cada", " min"), ("keep", "Guardar", " copias por libro"), ("days", "Borrar tras", " días")):
        box = fields[name] = QSpinBox()
        box.setRange(*backups.LIMITS[name])
        box.setSuffix(suffix)
        if name == "days":
            box.setSpecialValueText("Nunca")
        box.setAccessibleName(text)
        box.setValue(options[name])
    column.addLayout(qtk.row(*(w for n, t in (("every", "Cada"), ("keep", "Guardar"), ("days", "Borrar tras"))
                               for w in (qtk.label(t), fields[n])), 1))

    def keep(*_):
        app.settings["backups"] = {"on": on.isChecked()} | {n: b.value() for n, b in fields.items()}
    on.toggled.connect(keep)
    for box in fields.values():
        box.valueChanged.connect(keep)
    scope = QComboBox()
    scope.setAccessibleName("Libros")
    scope.addItems(["Este libro", "Todos los libros"] if app.book else ["Todos los libros"])
    column.addLayout(qtk.row(qtk.label("Mostrar"), scope, 1))
    tree = QTreeWidget()
    tree.setAccessibleName("Copias")
    tree.setRootIsDecorated(False)
    tree.setHeaderLabels(("Fecha", "Libro", "Estado", "Tamaño"))
    tree.header().setStretchLastSection(False)
    for n in range(4):
        tree.header().setSectionResizeMode(n, QHeaderView.ResizeMode.Stretch if n == 1 else QHeaderView.ResizeMode.ResizeToContents)
    column.addWidget(tree, 1)
    column.addWidget(qtk.label("No llevan el original: se busca donde estaba. Se guardan en la carpeta de datos de la aplicación.", "muted"))

    def fill(*_):
        tree.clear()
        for copy in backups.listing(app.pdf if scope.currentText() == "Este libro" else None):
            item = QTreeWidgetItem(tree, [f"{datetime.fromtimestamp(copy['at']):%d/%m/%Y %H:%M}", copy["title"] or copy["name"],
                                          copy["stage"], sidefiles.file_size(copy["size"])])
            item.setData(0, ROLE, copy)
            item.setToolTip(1, copy.get("origin", ""))
        choose()

    def picked():
        return tree.currentItem().data(0, ROLE) if tree.currentItem() else None

    def choose(*_):
        copy = picked()
        back.setEnabled(bool(copy and app.book and copy.get("origin") == str(app.pdf.resolve())))
        apart.setEnabled(bool(copy))
        drop.setEnabled(bool(copy))

    def go_back():
        copy = picked()
        if not copy or app.done or not messagebox.askyesno(
                "Volver a esta copia", "Se cambia la revisión, la traducción y el borrador de este libro por los de la copia. "
                "Antes se guarda otra copia de lo que hay ahora.", parent=win):
            return
        if app.save_review():
            win.close()
            recover(app, copy["path"])

    def go_apart():
        if copy := picked():
            win.close()
            open_project(app, str(copy["path"]), copy.get("origin"))

    def remove():
        copy = picked()
        if copy and messagebox.askyesno("Borrar copia", "¿Borrar esta copia? No se puede deshacer.", parent=win):
            copy["path"].unlink(missing_ok=True)
            fill()
    back, apart, drop = (qtk.button("Volver a esta copia", go_back), qtk.button("Abrir aparte…", go_apart), qtk.button("Borrar", remove))
    column.addLayout(qtk.row(back, apart, drop, 1, qtk.button("Cerrar", win.close)))
    tree.currentItemChanged.connect(choose)
    scope.currentIndexChanged.connect(fill)
    fill()
    win.show()
    app.copies_window = win


def recover(app, copy):
    """Pone la copia en el libro abierto y lo vuelve a abrir. La ventana suelta antes el libro: si no, guardaría encima lo
    que tiene en memoria."""
    source = app.pdf
    app.release_book()
    app.run(_errors, (backups.restore, copy, source, app.settings.get("backups")), lambda _: app.open_path(str(source)),
            busy="Recuperando la copia…")
