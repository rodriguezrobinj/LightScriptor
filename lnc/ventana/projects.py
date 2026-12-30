from pathlib import Path
from PySide6.QtWidgets import QFileDialog, QInputDialog
from lnc.sesion import projects

FILTER = "Proyecto LightScriptor (*.lncproj)"


def save(app):
    if not app.save_review():
        return
    target, _ = QFileDialog.getSaveFileName(app.root, "Guardar copia portátil",
                                            str(app.pdf.with_suffix(".lncproj")), FILTER)
    if not target:
        return
    if not target.lower().endswith(".lncproj"):
        from lnc.qt import qtk
        if not qtk.confirm_name(target, target + ".lncproj"):
            return
        target += ".lncproj"
    app.run(projects.pack, (app.pdf, target), lambda path: app.status.setText(f"Proyecto guardado en {path}"),
            busy="Empaquetando proyecto…")


def restore(app):
    path, _ = QFileDialog.getOpenFileName(app.root, "Abrir proyecto portátil", "", FILTER)
    if path:
        folder = QFileDialog.getExistingDirectory(app.root, "Crear una copia en una subcarpeta nueva", str(Path(path).parent))
        if folder:
            app.run(projects.unpack, (path, folder), app.open_path, busy="Recuperando proyecto…")


def stage(app):
    selected, ok = QInputDialog.getItem(app.root, "Estado editorial", app.pdf.name, projects.STAGES,
                                        projects.STAGES.index(app.stage), False)
    if ok:
        app.stage = selected
        if app.save_review():
            app.status.setText(f"Estado editorial · {selected}")
