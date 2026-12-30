"""Segunda lectura de LanguageTool, con alternativas aplicables de una en una."""
from PySide6.QtWidgets import QDialog, QVBoxLayout, QCheckBox, QListWidget, QPlainTextEdit, QComboBox, QLabel
from lnc.motor import grammar
from lnc.qt import qtk
from lnc.ventana.report import issue_key


def show(app):
    win = QDialog(app.root)
    win.setWindowTitle("Corrección gramatical avanzada")
    win.resize(720, 510)
    layout = QVBoxLayout(win)
    layout.addWidget(QLabel(grammar.ENGINES[app.grammar_engine()[0]]))
    picky = QCheckBox("Revisión intensiva · solicitar más sugerencias de estilo a LanguageTool")
    picky.setChecked(bool(app.settings.get("grammar_picky")))
    layout.addWidget(picky)
    kind = QComboBox()
    kind.addItems(["Todos", "Gramática", "Estilo y puntuación"])
    layout.addWidget(kind)
    listing = QListWidget()
    layout.addWidget(listing, 1)
    detail = QPlainTextEdit(readOnly=True)
    detail.setMaximumHeight(116)
    layout.addWidget(detail)
    options = QComboBox()
    rows = []

    def selected():
        n = listing.currentRow()
        return rows[n] if 0 <= n < len(rows) else None

    def describe():
        options.clear()
        detail.clear()
        if row := selected():
            issue, rule, variants = row
            detail.setPlainText(f"{rule} · {issue.problem}\n{issue.before}\n{issue.solution}")
            options.addItems([o or "Eliminar fragmento" for o in variants])
        apply.setEnabled(options.count() > 0)
        edit.setEnabled(bool(selected()))

    def refresh():
        rows.clear()
        listing.clear()
        found = grammar.load(*app.grammar_source())
        for row in grammar.issues(app.book.blocks, found, variants=True):
            issue = row[0]
            if issue_key(issue) in app.ignored or (kind.currentIndex() and issue.kind != grammar.KINDS[kind.currentIndex()-1][0]):
                continue
            rows.append(row)
            listing.addItem(f"Pág. {issue.page} · {issue.title} · {issue.problem}")
        listing.setCurrentRow(0)
        describe()
        if not rows:
            detail.setPlainText("Sin avisos guardados para este filtro. Pulsa Revisar para analizar los párrafos pendientes.")

    def intensity(on):
        app.settings["grammar_picky"] = on
        app.update_quality()
        refresh()

    def change():
        if row := selected():
            edit = list(row[2].values())[options.currentIndex()]
            app.apply_fixes([edit], "Corrección aplicada · Ctrl+Z para deshacer")
            refresh()

    def open_text():
        if row := selected():
            win.reject()
            app.edit_issue(row[0])

    def run():
        win.accept()
        app.check_grammar(then=lambda: show(app), bounds=(0, len(app.book.blocks)))

    apply = qtk.button("Aplicar", change)
    edit = qtk.button("Ir al texto", open_text)
    layout.addLayout(qtk.row(options, apply, edit, 1, qtk.button("Revisar", run), qtk.button("Cerrar", win.reject)))
    picky.toggled.connect(intensity)
    kind.currentIndexChanged.connect(refresh)
    listing.currentRowChanged.connect(describe)
    refresh()
    win.exec()
    win.deleteLater()
