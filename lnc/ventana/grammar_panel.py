"""«Gramática avanzada»: los avisos de LanguageTool con todas sus alternativas, las reglas propias y de la serie, y lo que no
se debe avisar."""
import html

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QMenu, QTabWidget,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from lnc.motor import convert, grammar, grammar_rules
from lnc.qt import qtk, theme
from lnc.qt.qtk import messagebox
from lnc.ventana.report import issue_key

ROLE = Qt.ItemDataRole.UserRole
SCOPES = ("Todos mis libros", "Esta serie")


def _stored(app, scope):
    return grammar_rules.clean(app.settings.get("grammar_rules")) if scope == SCOPES[0] else app.grammar_rules


def _store(app, scope, rules):
    """Guarda las reglas y rehace el informe: valen para lo ya revisado."""
    if scope == SCOPES[0]:
        app.settings["grammar_rules"] = rules
        app.save_settings()
    else:
        app.grammar_rules = rules
    app.save_review()
    app.update_quality()


def show(app):
    win, column = app.dialog("Gramática avanzada", modal=True)
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
    win.resize(*theme.DIALOG["l"])
    tabs = QTabWidget()
    column.addWidget(tabs, 1)
    refresh = _issues_tab(app, win, tabs)
    _rules_tab(app, win, tabs)
    tabs.currentChanged.connect(lambda n: n == 0 and refresh())
    column.addLayout(qtk.row(1, qtk.button("Cerrar", win.reject)))
    win.exec()
    win.deleteLater()


def _page(tabs, name):
    page = QWidget()
    layout = QVBoxLayout(page)
    tabs.addTab(page, name)
    return layout


def _issues_tab(app, win, tabs):
    layout, rows = _page(tabs, "Avisos"), []
    layout.addWidget(qtk.label(grammar.ENGINES[app.grammar_engine()[0]], "muted"))
    picky = QCheckBox("Revisión intensiva: más sugerencias de estilo")
    picky.setChecked(bool(app.settings.get("grammar_picky")))
    names = QCheckBox("No avisar de los nombres del glosario y los personajes")
    names.setChecked(app.settings.get("grammar_names") is not False)
    kind = QComboBox()
    kind.setAccessibleName("Tipo de aviso")
    kind.addItems(["Todos", "Gramática", "Estilo y puntuación"])
    layout.addLayout(qtk.row(kind, 1, names, picky))
    listing = QListWidget()
    listing.setAccessibleName("Avisos")
    layout.addWidget(listing, 1)
    detail = QLabel()
    detail.setTextFormat(Qt.TextFormat.RichText)
    detail.setWordWrap(True)
    detail.setMinimumHeight(84)
    detail.setAlignment(Qt.AlignmentFlag.AlignTop)
    layout.addWidget(detail)
    options = QComboBox()
    options.setAccessibleName("Alternativas")

    def selected():
        n = listing.currentRow()
        return rows[n] if 0 <= n < len(rows) else None

    def preview():
        """La frase de ahora y cómo quedaría con la alternativa elegida."""
        row = selected()
        if not row:
            return
        issue, rule, variants = row
        lines = [f"<b>{html.escape(issue.problem)}</b>", html.escape(issue.before)]
        if variants and options.currentIndex() >= 0:
            after = convert.line_text(list(variants.values())[options.currentIndex()][2])
            wrong, at = issue.title.partition("«")[2].rstrip("»"), issue.span[0]
            option = list(variants)[options.currentIndex()]
            start = max(0, at - 50)
            tags = theme.diff_tags(app.dark)["new"]
            lines.append("Quedaría: " + ("…" if start else "") + html.escape(after[start:at]) +
                         f'<span style="background-color: {tags["background"]}; color: {tags["foreground"]};">'
                         f'{html.escape(option) or "&nbsp;"}</span>' + html.escape(after[at + len(option):at + len(option) + 50]))
            if not option:
                lines.append(f"Se quita «{html.escape(wrong)}».")
        elif not variants:
            lines.append("No hay un cambio seguro que hacer solo: revísalo en el texto.")
        detail.setText("<br>".join(lines) + f'<br><span style="color: {theme.colors(app.dark)["muted"]};">Regla {html.escape(rule)}</span>')

    def describe(*_):
        row = selected()
        options.blockSignals(True)
        options.clear()
        if row:
            options.addItems([o or "Quitar lo señalado" for o in row[2]])
        options.blockSignals(False)
        apply.setEnabled(options.count() > 0)
        edit.setEnabled(bool(row))
        mute.setEnabled(bool(row) and row[1] != "PROPIA")
        preview()

    def refresh(*_):
        keep = max(0, listing.currentRow())
        rows.clear()
        listing.clear()
        for row in grammar.issues(app.book.blocks, grammar.load(*app.grammar_source()), variants=True, rules=app.grammar_rule_set()):
            issue = row[0]
            if issue_key(issue) in app.ignored or (kind.currentIndex() and issue.kind != grammar.KINDS[kind.currentIndex() - 1][0]):
                continue
            rows.append(row)
            listing.addItem(f"Pág. {issue.page} · {issue.title} · {issue.problem}")
        listing.setCurrentRow(min(keep, len(rows) - 1))
        describe()
        if not rows:
            detail.setText("Sin avisos guardados para este filtro. Pulsa «Revisar» para analizar los párrafos pendientes.")

    def setting(name, on):
        app.settings[name] = on
        app.update_quality()
        refresh()

    def change():
        if row := selected():
            app.apply_fixes([list(row[2].values())[options.currentIndex()]], "Corrección aplicada · Ctrl+Z para deshacer")
            refresh()

    def open_text():
        if row := selected():
            win.reject()
            app.edit_issue(row[0])

    def run():
        win.accept()
        app.check_grammar(then=lambda: show(app), bounds=(0, len(app.book.blocks)))

    def silence(scope, where):
        if row := selected():
            _store(app, scope, [*_stored(app, scope), {"rule": row[1], "where": where}])
            refresh()

    def ignore():
        if row := selected():
            app.ignored.append(issue_key(row[0]))
            app.save_review()
            app.update_quality()
            refresh()
    apply, edit = qtk.button("Aplicar", change), qtk.button("Ir al texto", open_text)
    menu = QMenu(win)
    menu.addAction("Este aviso", ignore)
    for scope in SCOPES:
        sub = menu.addMenu(f"Esta regla · {scope.lower()}")
        for where, text in zip(grammar_rules.WHERE, ("En todo el texto", "En los diálogos", "En la narración")):
            sub.addAction(text, lambda s=scope, w=where: silence(s, w))
    mute = qtk.menu_button("No avisar", menu)
    layout.addLayout(qtk.row(options, apply, edit, mute, 1, qtk.button("Revisar", run, "primary")))
    picky.toggled.connect(lambda on: setting("grammar_picky", on))
    names.toggled.connect(lambda on: setting("grammar_names", on))
    kind.currentIndexChanged.connect(refresh)
    listing.currentRowChanged.connect(describe)
    options.currentIndexChanged.connect(preview)
    refresh()
    return refresh


def _rules_tab(app, win, tabs):
    layout = _page(tabs, "Reglas y excepciones")
    layout.addWidget(qtk.label("Las reglas propias valen al momento, también sin LanguageTool. Las de la serie llegan a sus demás tomos.", "muted"))
    tree = QTreeWidget()
    tree.setAccessibleName("Reglas y excepciones")
    tree.setRootIsDecorated(False)
    tree.setHeaderLabels(("Regla", "Cambio", "Dónde", "Para"))
    tree.header().setStretchLastSection(False)
    for n in range(4):
        tree.header().setSectionResizeMode(n, QHeaderView.ResizeMode.Stretch if n < 2 else QHeaderView.ResizeMode.ResizeToContents)
    layout.addWidget(tree, 1)

    def fill():
        tree.clear()
        for scope in SCOPES:
            for rule in _stored(app, scope):
                own = "find" in rule
                item = QTreeWidgetItem(tree, [rule["find"] if own else f"Sin avisos de {rule['rule']}",
                                              (rule["replace"] or "Solo avisa") if own else "Excepción", rule["where"].capitalize(), scope])
                item.setData(0, ROLE, (scope, rule))
        choose()

    def picked():
        return tree.currentItem().data(0, ROLE) if tree.currentItem() else (None, None)

    def choose(*_):
        change.setEnabled(bool(picked()[1]) and "find" in picked()[1])
        drop.setEnabled(bool(picked()[1]))

    def remove(scope, rule):
        _store(app, scope, [r for r in _stored(app, scope) if r != rule])

    def edit(scope=SCOPES[1], rule=None):
        found = rule_dialog(app, win, scope, rule)
        if found:
            if rule:
                remove(scope, rule)
            _store(app, found[0], [*_stored(app, found[0]), found[1]])
            fill()
    change = qtk.button("Editar…", lambda: edit(*picked()))
    drop = qtk.button("Quitar", lambda: (remove(*picked()), fill()))
    layout.addLayout(qtk.row(qtk.button("Nueva regla…", lambda: edit()), change, drop, 1))
    tree.currentItemChanged.connect(choose)
    tree.itemDoubleClicked.connect(lambda *_: change.isEnabled() and edit(*picked()))
    fill()


def rule_dialog(app, parent, scope, rule=None):
    """Escribe o cambia una regla propia. Devuelve (para quién, regla), o None si se cancela."""
    rule = rule or {}
    win, column = app.dialog("Regla de gramática", modal=True, parent=parent)
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
    form = QFormLayout()
    find, replace, why = QLineEdit(rule.get("find", "")), QLineEdit(rule.get("replace", "")), QLineEdit(rule.get("why", ""))
    replace.setPlaceholderText("Vacío: solo avisa")
    why.setPlaceholderText("Lo que dirá el aviso")
    where, whom = QComboBox(), QComboBox()
    where.addItems([w.capitalize() for w in grammar_rules.WHERE])
    where.setCurrentIndex(grammar_rules.WHERE.index(rule.get("where", "todo")))
    whom.addItems(SCOPES)
    whom.setCurrentText(scope)
    for text, field in (("Buscar", find), ("Cambiar por", replace), ("Explicación", why), ("Dónde", where), ("Para", whom)):
        field.setAccessibleName(text)
        form.addRow(text, field)
    regex, case = QCheckBox("Es una expresión regular"), QCheckBox("Distinguir mayúsculas")
    regex.setChecked(bool(rule.get("regex")))
    case.setChecked(bool(rule.get("case")))
    form.addRow(regex)
    form.addRow(case)
    column.addLayout(form)
    column.addLayout(qtk.row(1, qtk.button("Guardar", win.accept, "primary"), qtk.button("Cancelar", win.reject)))
    out = None
    while win.exec():
        new = {"find": find.text(), "replace": replace.text(), "why": why.text(), "where": grammar_rules.WHERE[where.currentIndex()],
               "regex": regex.isChecked(), "case": case.isChecked()}
        try:
            grammar_rules.pattern_of(new)
        except ValueError as e:
            messagebox.showinfo("Regla de gramática", str(e), parent=win)
            continue
        out = whom.currentText(), new
        break
    win.deleteLater()
    return out
