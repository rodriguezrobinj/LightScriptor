"""«Centro de publicación»: qué falta antes de generar y cómo quedó el archivo, con perfiles por formato, lector y exigencia."""
from contextvars import ContextVar
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QHeaderView, QLineEdit, QMenu, QSpinBox, QTreeWidget,
                               QTreeWidgetItem)

from lnc.motor import convert, publication as engine, translate
from lnc.motor.publication import FORMATS
from lnc.motor.translate.conditions import publication_notice
from lnc.qt import qtk, theme
from lnc.qt.qtk import filedialog, messagebox
from lnc.sesion import translation
from lnc.sesion.rows import CUT, plan
from lnc.ventana.report import issue_key

_active = ContextVar("publishing", default=None)
SCOPES = (("En este libro", "book"), ("En este perfil", "profile"), ("Siempre", "always"))
COLORS = {"Error": "Grave", "Aviso": "Revisar", "Información": "Menor", "No comprobado": "Revisar"}
ROLE = Qt.ItemDataRole.UserRole


def saved_profiles(app):
    return engine.profiles(app.settings.get("publication_profiles"))


def check_book(app, profile):
    """engine.before con lo que la ventana sabe del libro abierto."""
    rows = app.rows()
    chapters, removed, _ = plan(app.book, rows)
    lines = convert.section_text(app.book, 0, len(app.book.blocks)).split("\n\n")
    try:
        pending = translation.unapplied(app.pdf, lines)
    except (OSError, translation.NewerFile):
        pending = 0
    book = app.book
    was = book.title, book.author
    book.title, book.author = app.title_var.get(), app.author_var.get()
    try:
        return engine.before(book, chapters, removed, profile, alts=app.alts, options=app.write_options(), pending=pending,
                             issues=[i for i in app.quality_report() if issue_key(i) not in app.ignored],
                             cover_lost=app.cover_lost, excluded=sum(r[0] == CUT for r in rows.values()),
                             dropped=[book.blocks[k].page for k in app.dropped_images()])
    finally:
        book.title, book.author = was


def review(app, ext=None):
    """La ventana de antes de generar. ext: la exportación que la pide; sin él, manda el formato del perfil. True si se
    sigue adelante."""
    names = saved_profiles(app)
    if ext:
        names = {n: p | {"format": ext} for n, p in names.items() if p["format"] == ext} or {
            f"{FORMATS[ext]}": engine.BASE | {"format": ext}}
    chosen = app.settings.get("publication_profile")
    win, column = app.dialog("Centro de publicación", modal=True)
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
    box = QComboBox()
    box.setAccessibleName("Perfil de publicación")
    box.addItems(list(names))
    box.setCurrentText(chosen if chosen in names else next(iter(names)))
    auto = QCheckBox("Mostrar esta revisión antes de cada exportación")
    auto.setChecked(bool(app.settings.get("preflight")))
    auto.toggled.connect(lambda on: app.settings.update(preflight=on))

    def profile():
        return names[box.currentText()]

    def edit():
        if name := edit_profile(app, box.currentText(), win):
            names.clear()
            names.update(saved_profiles(app))
            box.blockSignals(True)
            box.clear()
            box.addItems(list(names))
            box.setCurrentText(name)
            box.blockSignals(False)
            panel.refresh()

    column.addLayout(qtk.row(qtk.label("Perfil"), box, qtk.button("Editar perfil…", edit), 1, auto))
    panel = Panel(app, win, column, lambda: check_book(app, profile()), profile, box.currentText)
    box.currentIndexChanged.connect(panel.refresh)

    def go():
        app.settings["publication_profile"] = box.currentText()
        win.accept()

    column.addLayout(qtk.row(*panel.buttons, 1, qtk.button("Continuar" if ext else "Generar y comprobar…", go, "primary"),
                             qtk.button("Cancelar", win.reject)))
    panel.refresh()
    accepted = bool(win.exec())
    picked = profile()
    win.deleteLater()
    if accepted and ext is None:
        actions = {".epub": app.generate, ".pdf": lambda: app.generate_pdf(app.pdf_size_var.get()),
                   ".docx": app.export_docx, ".md": lambda: app.export_text(True),
                   ".txt": app.export_text, ".html": app.export_html}
        token = _active.set((app, picked))
        try:
            actions[picked["format"]]()
        finally:
            _active.reset(token)
    return accepted


def remember_translations(app, entries):
    """Solo al aplicar. Las propuestas sin usar y el motor seleccionado no son créditos del libro."""
    for name, text in entries:
        if text:
            app.translation_origins.setdefault(name, set()).add(translate.key(translate.flat(text)))
    app.autosave()


def applied_engines(app):
    """Si se deshizo la traducción, su texto ya no está en la edición que se exporta."""
    origins = app.translation_origins
    lettering = set()
    if app.art_recipes:
        for block in app.book.blocks:
            if block.kind != "image" or not block.image:
                continue
            recipe = app.art_recipes.get(convert.image_key(block.image), {}).get("recipe", [])
            for step in recipe:
                if isinstance(step, (list, tuple)) and len(step) == 2 and step[0] == "lettering" and isinstance(step[1], dict):
                    from lnc.motor.artwork.lettering import clean
                    lettering.update(z["engine"] for z in clean(step[1].get("zones")) if z["text"] and z["engine"])
    if not origins:
        return lettering
    current = {translate.key(translate.flat(t)) for _, _, t in translate.units(app.book, 0, len(app.book.blocks))}
    current.add(translate.key(translate.flat(app.description)))
    return lettering | {name for name, keys in origins.items() if not keys.isdisjoint(current)}


def ready(app, ext):
    """Antes de cada exportación: con la revisión previa encendida, la enseña. False si se cancela."""
    ours = _active.get()
    app.publish_profile = ours[1] if ours and ours[0] is app else None
    if not (app.publish_profile or not app.settings.get("preflight") or review(app, ext)):
        return False
    notice = publication_notice(applied_engines(app))
    return not notice or messagebox.askyesno("Créditos de la traducción", notice + "\n\n¿Continuar con la exportación?", careful=True)


def validate(app, out, profile=None, parent=None):
    """Comprueba el archivo ya escrito, en el proceso de trabajo, y enseña el resultado. parent: la ventana que lo pide."""
    if app.done:
        app.status.setText("Espera a que termine el trabajo en curso")
        return
    ext = Path(out).suffix.lower()
    names = saved_profiles(app)
    name = app.settings.get("publication_profile")
    profile = profile or (names[name] if name in names and names[name]["format"] == ext else engine.BASE | {"format": ext})
    chapters, removed, breaks = plan(app.book, app.rows())
    source = (app.book, chapters, removed, app.write_options(breaks))

    def show(found):
        win, column = app.dialog(f"Comprobación · {Path(out).name}")
        panel = Panel(app, win, column, lambda: found, lambda: profile, lambda: name or FORMATS[ext])

        def again():
            win.close()
            validate(app, out, profile)
        column.addLayout(qtk.row(*panel.buttons, 1, qtk.button("Volver a comprobar", again), qtk.button("Cerrar", win.close)))
        panel.refresh()
        win.show()
        app.publication_window = win

    app.run(engine.after, (str(out), profile, source), show, report=True, busy="Comprobando el archivo…", parent=parent)


class Panel:
    """La lista de comprobaciones con lo que se puede hacer con cada una. La comparten la revisión previa y la del archivo."""

    def __init__(self, app, win, column, find, profile, name):
        self.app, self.win, self.find, self.profile, self.name = app, win, find, profile, name
        self.checks, self.ignored = [], []
        win.resize(*theme.DIALOG["l"])
        self.head = qtk.label("", "title")
        self.head.setTextFormat(Qt.TextFormat.PlainText)
        self.head.setWordWrap(True)
        column.addWidget(self.head)
        self.level = QComboBox()
        self.level.setAccessibleName("Nivel")
        self.level.addItems(["Todos los niveles", *engine.LEVELS, "Ignorados"])
        self.level.currentIndexChanged.connect(self.fill)
        column.addLayout(qtk.row(self.level, 1))
        self.tree = QTreeWidget()
        self.tree.setAccessibleName("Comprobaciones")
        self.tree.setHeaderLabels(("Comprobación", "Nivel", "Pág."))
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for n in (1, 2):
            header.setSectionResizeMode(n, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.currentItemChanged.connect(self.selected)
        self.tree.itemDoubleClicked.connect(lambda *_: self.go())
        column.addWidget(self.tree, 1)
        self.detail = qtk.label("", "muted")
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setWordWrap(True)
        self.detail.setMinimumHeight(48)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignTop)
        column.addWidget(self.detail)
        menu = QMenu(win)
        for text, scope in SCOPES:
            menu.addAction(text, lambda scope=scope: self.ignore(scope))
        self.menu = menu
        self.open, self.fix, self.skip = (qtk.button("Ir al problema", self.go), qtk.button("Corregir", self.correct),
                                          qtk.menu_button("Ignorar", menu))
        self.buttons = [self.open, self.fix, self.skip, qtk.button("Exportar informe…", self.export)]

    def refresh(self, *_):
        self.found = self.find()
        self.sort()

    def sort(self):
        always = self.app.settings.get("publication_ignored") or []
        self.checks, self.ignored = engine.split(self.found, always, self.profile()["ignored"], self.app.publication_ignored)
        self.head.setText(engine.verdict(self.checks))
        self.fill()

    def fill(self, *_):
        pick = self.level.currentText()
        rows = self.ignored if pick == "Ignorados" else [c for c in self.checks if not self.level.currentIndex() or c.level == pick]
        colors = theme.level_colors(self.app.dark)
        self.tree.clear()
        groups = {}
        for c in rows:
            if c.area not in groups:
                groups[c.area] = QTreeWidgetItem(self.tree, [c.area])
                groups[c.area].setFirstColumnSpanned(True)
            item = QTreeWidgetItem(groups[c.area], [c.title, c.level, str(c.page or "")])
            item.setData(0, ROLE, c)
            item.setForeground(1, QColor(colors[COLORS[c.level]]) if c.level != "Información" else item.foreground(0))
        for area, group in groups.items():
            group.setText(0, f"{area} ({group.childCount()})")
        self.tree.expandAll()
        self.selected()

    def current(self):
        item = self.tree.currentItem()
        return item.data(0, ROLE) if item else None

    def selected(self, *_):
        c = self.current()
        self.detail.setText("" if c is None else c.detail or c.title)
        self.open.setEnabled(bool(c and c.action))
        self.fix.setEnabled(bool(c and c.issue and c.issue.edit))
        self.skip.setEnabled(bool(c))
        restore = self.level.currentText() == "Ignorados"
        self.skip.setText("Dejar de ignorar" if restore else "Ignorar")

    def go(self):
        c, app = self.current(), self.app
        if c is None or not c.action:
            return
        commands = {"issue": lambda: app.edit_issue(c.issue), "images": app.images_dialog, "dropped": app.show_dropped, "translate": app.translate_book,
                    "options": app.open_options, "template": app.design_template, "chapters": app.configure_toc,
                    "epubcheck": lambda: app.validate_epub(app.epub_output),
                    "metadata": lambda: app.data_panel.isHidden() and app.toggle_data()}
        self.win.reject()
        qtk.after(0, commands[c.action])

    def correct(self):
        c = self.current()
        if c and c.issue and c.issue.edit:
            self.app.apply_fixes([c.issue.edit], "Corrección aplicada · Ctrl+Z para deshacer")
            self.refresh()

    def ignore(self, scope):
        c, app = self.current(), self.app
        if c is None:
            return
        profile, settings = self.profile(), app.settings
        lists = {"book": app.publication_ignored, "profile": profile["ignored"],
                 "always": settings.setdefault("publication_ignored", [])}
        if self.level.currentText() == "Ignorados":
            for keys in lists.values():
                while c.key in keys:
                    keys.remove(c.key)
        else:
            lists[scope].append(c.key)
        if self.name() in saved_profiles(app):
            settings.setdefault("publication_profiles", {})[self.name()] = profile
        app.save_review()
        self.sort()

    def export(self):
        path = filedialog.asksaveasfilename(filetypes=[("Página web", "*.html"), ("JSON", "*.json")],
                                            initialfile="Informe de publicación.html", parent=self.win)
        if path:
            engine.export(self.checks, self.ignored, path, self.app.title_var.get().strip() or self.app.pdf.stem, self.name(),
                          self.profile())
            self.app.status.setText(f"Informe guardado en {path}")


def edit_profile(app, name, parent):
    """Cambia un perfil o guarda otro con distinto nombre. Devuelve el nombre, o None si se cancela."""
    profile = saved_profiles(app).get(name, dict(engine.BASE))
    own = app.settings.get("publication_profiles") or {}
    win, column = app.dialog("Perfil de publicación", modal=True, parent=parent)
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
    form = QFormLayout()
    title, kind, reader, strict = QLineEdit(name), QComboBox(), QComboBox(), QComboBox()
    kind.addItems(list(FORMATS.values()))
    kind.setCurrentText(FORMATS[profile["format"]])
    reader.addItems(["Cualquiera", *convert.OUTPUT_PROFILES])
    reader.setCurrentText(profile["reader"] or "Cualquiera")
    strict.addItems(list(engine.STRICT))
    strict.setCurrentText(profile["strict"])
    weight, side = QSpinBox(), QSpinBox()
    weight.setRange(0, 2000)
    weight.setSuffix(" MB")
    weight.setSpecialValueText("Sin límite")
    weight.setValue(profile["max_mb"])
    side.setRange(0, 10_000)
    side.setSuffix(" px")
    side.setSpecialValueText("Sin mínimo")
    side.setValue(profile["min_side"])
    content, check = QCheckBox("Buscar en el archivo todo el texto del libro"), QCheckBox("Validar con EPUBCheck si está instalado")
    content.setChecked(profile["content"])
    check.setChecked(profile["epubcheck"])
    for text, field in (("Nombre", title), ("Formato", kind), ("Lector", reader), ("Exigencia", strict), ("Peso máximo", weight),
                        ("Lado corto mínimo de las ilustraciones", side)):
        field.setAccessibleName(text)
        form.addRow(text, field)
    form.addRow(content)
    form.addRow(check)
    column.addLayout(form)
    column.addWidget(qtk.label("Áreas que se comprueban", "section"))
    areas = [QCheckBox(a) for a in engine.AREAS]
    for n in range(0, len(areas), 4):
        column.addLayout(qtk.row(*areas[n:n + 4], 1))
    for box in areas:
        box.setChecked(box.text() not in profile["off"])

    def drop():
        own.pop(name, None)
        app.settings["publication_profiles"] = own
        title.setText(next(iter(engine.BUILTIN)) if name not in engine.BUILTIN else name)
        win.done(2)

    remove = qtk.button("Valores de fábrica" if name in engine.BUILTIN else "Borrar perfil", drop)
    remove.setEnabled(name in own)
    column.addLayout(qtk.row(remove, 1, qtk.button("Guardar", win.accept, "primary"), qtk.button("Cancelar", win.reject)))
    while result := win.exec():
        if result == 2:
            break
        if not title.text().strip():
            messagebox.showinfo("Perfil de publicación", "Escribe un nombre para el perfil.", parent=win)
            continue
        new = profile | {"format": next(e for e, n in FORMATS.items() if n == kind.currentText()),
                         "reader": "" if reader.currentIndex() == 0 else reader.currentText(), "strict": strict.currentText(),
                         "max_mb": weight.value(), "min_side": side.value(), "content": content.isChecked(),
                         "epubcheck": check.isChecked(), "off": [b.text() for b in areas if not b.isChecked()]}
        app.settings["publication_profiles"] = own | {title.text().strip(): new}
        break
    name = title.text().strip()
    win.deleteLater()
    return name if result else None
