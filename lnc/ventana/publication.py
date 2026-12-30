"""Revisión de la edición actual antes de elegir el destino."""
from contextvars import ContextVar
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QVBoxLayout, QComboBox, QListWidget, QLabel, QCheckBox
from lnc.motor.typeset import unusable_fonts
from lnc.motor import convert
from lnc.qt import qtk
from lnc.sesion.rows import CUT, DROPPED, ON
from lnc.ventana.report import issue_key

FORMATS = {".epub": "EPUB", ".pdf": "PDF", ".docx": "Word", ".html": "Web", ".md": "Markdown", ".txt": "Texto"}
_active = ContextVar("publishing", default=None)


def warnings(app, ext):
    rows = app.rows()
    if not app.title_var.get().strip():
        yield "Falta el título. Se usará el nombre del archivo."
    if not any(row[0] == ON for row in rows.values()):
        yield "No hay capítulos seleccionados."
    excluded = sum(r[0] in (CUT, DROPPED) for r in rows.values())
    if excluded:
        yield f"Filas excluidas de la edición · {excluded}"
    if app.cover_lost:
        yield "No se encontró la portada elegida."
    if ext in (".epub", ".html", ".docx", ".md"):
        missing = [b.page for i, b in enumerate(app.book.blocks) if b.kind == "image" and b.image
                   and rows.get(str(i), ("",))[0] not in (CUT, DROPPED) and not app.alts.get(convert.image_key(b.image))]
        if missing:
            pages = ", ".join(map(str, missing[:8]))
            yield f"Ilustraciones sin descripción propia · {len(missing)} (pág. {pages}). Comprueba si son decorativas."
    if ext == ".pdf":
        fonts = unusable_fonts(app.template.get("reference", {}))
        if fonts:
            yield "Fuentes del modelo que se sustituirán · " + ", ".join(fonts)
    if ext == ".txt":
        yield "El texto plano pierde el formato y las ilustraciones incrustadas."
    if ext == ".md":
        yield "Mantén la carpeta de imágenes junto al Markdown. La paginación y la tipografía pueden cambiar."
    if ext == ".epub":
        yield "Después de generar, revisa la estructura y accesibilidad del archivo en el resumen de salida."
    elif app.book.origin:
        yield "Al convertir el EPUB se reconstruye el diseño. Comprueba sus estilos y enlaces."


def review(app, ext=None):
    win = QDialog(app.root)
    win.setWindowTitle("Centro de publicación")
    win.resize(680, 500)
    layout = QVBoxLayout(win)
    target = QComboBox()
    target.addItems(list(FORMATS.values()))
    target.setCurrentText(FORMATS.get(ext, "EPUB"))
    target.setEnabled(ext is None)
    profile = QComboBox()
    profile.addItems(["Todos los avisos", "Graves y por revisar", "Solo graves"])
    layout.addLayout(qtk.row(target, profile))
    auto = QCheckBox("Mostrar esta revisión antes de cada exportación individual")
    auto.setChecked(bool(app.settings.get("preflight")))
    auto.toggled.connect(lambda on: app.settings.update(preflight=on))
    layout.addWidget(auto)
    summary = QLabel()
    summary.setTextFormat(Qt.PlainText)
    summary.setWordWrap(True)
    layout.addWidget(summary)
    listing = QListWidget()
    layout.addWidget(listing)
    visible = []
    issues = [i for i in app.quality_report() if issue_key(i) not in app.ignored]

    def refresh():
        listing.clear()
        levels = ("Grave", "Revisar", "Menor")[:3-profile.currentIndex()]
        visible[:] = [i for level in levels for i in issues if i.level == level]
        notes = list(warnings(app, list(FORMATS)[target.currentIndex()]))
        summary.setText(f"{len(visible)} avisos visibles de {len(issues)} · Doble clic para ir al texto.\n"
                        + "\n".join(notes))
        listing.addItems([f"{i.level} · p. {i.page} · {i.title} · {i.problem}" for i in visible])

    def open_issue():
        if listing.currentRow() >= 0:
            win.reject()
            app.edit_issue(visible[listing.currentRow()])

    def report():
        win.reject()
        app.quality()

    target.currentIndexChanged.connect(refresh)
    profile.currentIndexChanged.connect(refresh)
    listing.itemDoubleClicked.connect(open_issue)
    refresh()
    layout.addLayout(qtk.row(qtk.button("Informe y correcciones…", report), 1,
                             qtk.button("Cancelar", win.reject),
                             qtk.button("Continuar" if ext else "Exportar…", win.accept)))
    accepted = win.exec() == QDialog.Accepted
    selected = list(FORMATS)[target.currentIndex()]
    win.deleteLater()
    if accepted and ext is None:
        actions = {".epub": app.generate, ".pdf": lambda: app.generate_pdf(app.pdf_size_var.get()),
                   ".docx": app.export_docx, ".md": lambda: app.export_text(True),
                   ".txt": app.export_text, ".html": app.export_html}
        token = _active.set(app)
        try:
            actions[selected]()
        finally:
            _active.reset(token)
    return accepted


def ready(app, ext):
    return not app.settings.get("preflight") or _active.get() is app or review(app, ext)
