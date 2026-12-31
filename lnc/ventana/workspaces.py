"""Espacios de trabajo: qué se ve de la ventana para cada tarea, las herramientas acopladas a sus lados y la barra rápida.
Cada espacio recuerda cómo se dejó («spaces» en los ajustes, solo lo que cambia de fábrica) y se puede restablecer."""

import shiboken6
from PySide6.QtCore import QByteArray, QEvent, QSize, Qt
from PySide6.QtGui import QActionGroup, QShortcut, QKeySequence
from PySide6.QtWidgets import (QDockWidget, QHBoxLayout, QListWidget, QListWidgetItem, QMainWindow, QMenu, QPushButton,
                               QScrollArea, QSizePolicy, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from lnc.editor.texteditor.settings import RIBBON
from lnc.qt import qtk, theme
from lnc.qt.qtk import messagebox
from lnc.ventana import devices, tool_help
from lnc.ventana.options_table import FULL, LEVELS, SIMPLE  # noqa: F401
from lnc.ventana.palette import AWAY, fire

GENERAL = "General"
PDF, EPUB, BOTH, THREE = range(4)  # vistas previas: el orden de las pestañas de App.tabs
# view: vista previa; list y strip: ¿se ven la lista y las miniaturas?; docked: herramientas acopladas; actions: barra rápida
SPACES = {
    GENERAL: {"view": BOTH, "list": True, "strip": True, "docked": [], "actions": []},
    "Biblioteca": {"view": BOTH, "list": True, "strip": True, "docked": [],
                   "actions": ["Panel de serie", "Biblia de serie", "Estado editorial", "Volumen recopilatorio",
                               "Libros revisados con esta versión", "Abrir proyecto portátil"]},
    "Escritura": {"view": EPUB, "list": True, "strip": False, "docked": [],
                  "actions": ["Editar texto", "Reemplazos", "Glosario", "Página de personajes", "Historia y personajes"]},
    "Traducción": {"view": BOTH, "list": True, "strip": False, "docked": [],
                   "actions": ["Traducir", "Editor bilingüe", "Glosario", "Biblia de serie", "Historia y personajes"]},
    "Corrección": {"view": BOTH, "list": True, "strip": False, "docked": [],
                   "actions": ["Informe de calidad", "Ortografía", "Gramática avanzada", "Reemplazos", "Escaneo y texto",
                               "Editar texto"]},
    "Maquetación": {"view": THREE, "list": True, "strip": True, "docked": [],
                    "actions": ["Diseñar plantilla", "Configurar índice", "Ilustraciones", "Archivos sin uso",
                                "Tamaños de lector", "Opciones"]},
    "Lectura": {"view": EPUB, "list": False, "strip": False, "docked": [], "actions": ["Ir al capítulo", "Tamaños de lector"]},
    "Publicación": {"view": BOTH, "list": True, "strip": True, "docked": [],
                    "actions": ["Centro de publicación", "Comparar ediciones", "Estado editorial", "Versiones",
                                "Guardar copia portátil", "Generar EPUB"]},
}
# Lo que el modo sencillo quita de los menús: para quien solo convierte, corrige y genera. Sigue en la paleta de comandos
ADVANCED = {"Archivos sin uso", "Comparar ediciones", "Comparar dos PDF", "Estado editorial", "Gramática avanzada",
            "Biblia de serie", "Historia y personajes", "Editor bilingüe", "Escaneo y texto", "Página de personajes",
            "Libros revisados con esta versión", "Volumen recopilatorio", "Vigilar una carpeta", "Guardar copia portátil",
            "Abrir proyecto portátil", "Abrir los .lncproj con doble clic", "PDF anotado con las correcciones",
            "Recetas y automatización", "Sincronización (WebDAV)", "Compartir biblioteca (OPDS)", "Lo aprendido de tus correcciones"}
SHOW_ALL = "Mostrar todas las herramientas"  # en Herramientas, solo en el modo sencillo
LIST = 240  # px que conserva la lista con un panel al lado


def plain(text):
    """Nombre de una orden sin su atajo ni «…»: así se guarda."""
    return text.replace("&", "").split("\t")[0].strip().removesuffix("…").strip()


def remember_size(app, win):
    """La herramienta se abre con el tamaño que le dejó el usuario. El de fábrica no se guarda: puede cambiar de una versión a otra."""
    opened = []

    def seen(event):
        kind = event.type()
        if kind not in (QEvent.Type.Show, QEvent.Type.Hide) or not shiboken6.isValid(win):
            return False
        if not win.isWindow() or win.windowState() & Qt.WindowState.WindowMaximized:  # acoplada, o a toda pantalla
            return False
        sizes = app.settings.get("window_sizes")
        sizes = sizes if isinstance(sizes, dict) else {}
        key = plain(win.windowTitle().split(" · ")[0])
        if kind == QEvent.Type.Show and not opened:
            size = sizes.get(key)
            if isinstance(size, list) and len(size) == 2 and all(type(n) is int and 0 < n < 20000 for n in size):
                win.resize(*size)  # la ventana ya se encarga de caber en la pantalla
            opened.append(None)
            qtk.after(0, lambda: shiboken6.isValid(win) and opened.__setitem__(0, win.size()))
        elif kind == QEvent.Type.Hide and opened and opened[0] not in (None, win.size()):
            app.settings["window_sizes"] = {**sizes, key: [win.width(), win.height()]}
            app.save_settings()
        return False
    qtk.watch(win, seen)


def clean(value):
    """Lo guardado de un espacio, sin lo que esté mal escrito en el archivo."""
    if not isinstance(value, dict):
        return {}
    kinds = {"view": int, "list": bool, "strip": bool, "docked": list, "actions": list, "state": str}
    found = {key: value[key] for key, kind in kinds.items() if type(value.get(key)) is kind}
    if found.get("view", BOTH) not in range(4):
        del found["view"]
    for key in ("docked", "actions"):
        if key in found:
            found[key] = [name for name in found[key] if isinstance(name, str)]
    return found


class _Dock(QDockWidget):
    """Una herramienta acoplada. Cerrarla es cerrar la herramienta, que puede preguntar o quedarse."""

    def __init__(self, title, win):
        super().__init__(title)
        self.win = win
        self.setObjectName(title)  # con él guarda y repone Qt su sitio
        room = QScrollArea()  # las herramientas piden de 600 a 1250 px: sin él, la ventana crecía fuera de la pantalla
        room.setFrameShape(QScrollArea.Shape.NoFrame)
        room.setWidgetResizable(True)
        room.setWidget(win)
        self.setWidget(room)

    def closeEvent(self, event):
        if shiboken6.isValid(self.win) and self.win.close() is not False and shiboken6.isValid(self.win):
            event.setAccepted(self.win.isHidden())


class _Quick(QWidget):
    """Botones de la barra rápida: los que no caben enteros no se ven, en vez de ensanchar la ventana."""

    def __init__(self):
        super().__init__()
        self.buttons = []
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(6)
        line.addStretch(1)

    def fill(self, buttons):
        for old in self.buttons:
            old.hide()
            old.deleteLater()
        self.buttons = buttons
        for n, button in enumerate(buttons):
            self.layout().insertWidget(n, button)
        self.fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def fit(self):
        used = 0
        for button in self.buttons:
            used += button.sizeHint().width() + 6
            button.setVisible(used <= self.width() + 6)


class Desk:
    """El espacio de trabajo de una App: su menú, su barra rápida y los paneles de page, la QMainWindow con la lista y las
    vistas."""

    def __init__(self, app):
        self.app, self.page, self.docks, self.name = app, None, {}, GENERAL
        self.menu = QMenu(app.root)
        self.menu.aboutToShow.connect(self.fill_menu)
        self.button = qtk.menu_button("Espacio", self.menu)
        self.button.setToolTip("Espacio de trabajo: qué se ve y qué herramientas hay a mano para cada tarea")
        self.quick = _Quick()
        for n in range(1, 9):
            QShortcut(QKeySequence(f"Ctrl+Alt+{n}"), app.root, lambda n=n: self.go(n))

    def start(self, page):
        """Con la ventana hecha y los ajustes leídos: el espacio de la última vez."""
        self.page = page
        page.setDockOptions(QMainWindow.DockOption.AllowTabbedDocks | QMainWindow.DockOption.AllowNestedDocks)
        page.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.use(self.app.settings.get("space"), keep=False)
        self.fill_menu()

    # Lo guardado
    def names(self):
        """Los de fábrica y los hechos por el usuario."""
        saved = self.app.settings.get("spaces")
        return [*SPACES, *(name for name in saved if name not in SPACES)] if isinstance(saved, dict) else list(SPACES)

    def layout(self, name):
        saved = self.app.settings.get("spaces")
        return {**SPACES.get(name, SPACES[GENERAL]), **clean(saved.get(name) if isinstance(saved, dict) else None)}

    def _store(self, name, value):
        """Guarda solo lo que cambia de fábrica: lo demás sigue al programa si cambia en otra versión."""
        base = SPACES.get(name, {})
        spaces = self.app.settings.get("spaces")
        spaces = dict(spaces) if isinstance(spaces, dict) else {}  # otro dict: save_settings compara con el leído
        spaces[name] = {key: item for key, item in value.items() if base.get(key) != item}
        if name in SPACES and not spaces[name]:
            del spaces[name]
        self.app.settings["spaces"] = spaces

    def remember(self):
        """Guarda cómo está el espacio de ahora: paneles, vista previa, lista y miniaturas."""
        if not self.app.book:
            return
        docked = [key for key, dock in self.docks.items() if shiboken6.isValid(dock) and not dock.isHidden()]
        value = {**self.layout(self.name), "view": self.app.tabs.currentIndex(), "docked": docked,
                 "list": not self.app.left_pane.isHidden(), "strip": self.app.strip_on}
        value.pop("state", None)
        if docked:
            value["state"] = bytes(self.page.saveState().toBase64()).decode("ascii")
        self._store(self.name, value)

    # Cambiar de espacio
    def go(self, n):
        names = self.names()
        if n <= len(names):
            self.use(names[n - 1])

    def use(self, name, keep=True):
        """Pasa al espacio name. keep: antes guarda el que se deja."""
        if keep:
            self.remember()
        self.name = name if name in self.names() else GENERAL
        self.app.settings["space"] = self.name
        self.show()

    def show(self):
        """Pone la ventana como dice su espacio. Sin libro, solo la barra rápida: lo demás llega al abrirlo (show_book)."""
        app, layout = self.app, self.layout(self.name)
        self.button.setText("Espacio" if self.name == GENERAL else self.name)
        self.fill_quick()
        if self.name == "Biblioteca" and not app.book and app.stack.currentIndex() == 0:
            app.show_library(True)
        if not app.book:
            return
        app.strip_on = layout["strip"]
        if app.data_panel.isHidden():
            app.strip.setVisible(app.strip_on)
        app.left_pane.setVisible(layout["list"])
        if app.pdf_doc is not None or layout["view"] == EPUB:
            app.tabs.setCurrentIndex(layout["view"])
        for key, dock in list(self.docks.items()):
            if shiboken6.isValid(dock) and key not in layout["docked"]:
                dock.hide()
        commands = self.commands()
        for key in layout["docked"]:
            dock = self.docks.get(key)
            if dock is not None and shiboken6.isValid(dock):
                dock.show()
            elif key in commands:
                commands[key]()  # abre la herramienta y offer la acopla
        if layout.get("state"):
            self.page.restoreState(QByteArray.fromBase64(layout["state"].encode("ascii", "ignore")))

    def reset(self):
        """El espacio de ahora, como viene de fábrica (uno propio, como General)."""
        name = self.name
        self._store(name, dict(SPACES.get(name, SPACES[GENERAL])))
        for dock in list(self.docks.values()):
            if shiboken6.isValid(dock):
                dock.close()
        self.show()
        self.app.save_settings()

    def add(self):
        """«Guardar como espacio nuevo…»: lo que se ve ahora, con otro nombre."""
        name = (qtk.ask_line(self.app.root, "Espacio nuevo", "Nombre del espacio:", "") or "").strip()[:40]
        if not name:
            return
        if name in self.names():
            messagebox.showwarning("Espacio nuevo", f"Ya hay un espacio «{name}».", parent=self.app.root)
            return
        value = self.layout(self.name)
        self._store(name, value)
        self.name = name
        self.remember()
        self.use(name)
        self.app.save_settings()

    def remove(self):
        spaces = {k: v for k, v in (self.app.settings.get("spaces") or {}).items() if k != self.name}
        self.app.settings["spaces"] = spaces
        self.use(GENERAL, keep=False)
        self.app.save_settings()

    # Órdenes y barra rápida
    def commands(self):
        """{nombre: función} de lo que hay en los menús de la ventana, más sus botones principales."""
        app = self.app
        found = {"Editar texto": app.edit_text, "Buscar": app.find, "Generar EPUB": app.generate, "Abrir libro": app.open_pdf,
                 "Editar datos": app.toggle_data, "Tamaños de lector": lambda: devices.show(app)}

        def walk(menu):
            for action in menu.actions():
                if action.menu():
                    walk(action.menu())
                elif not action.isSeparator() and not action.isCheckable() and plain(action.text()):
                    found.setdefault(plain(action.text()), lambda a=action: fire(a))
        walk(app.tools_btn.menu())
        return found

    def needs_book(self):
        """Nombres de lo que solo vale con un libro abierto."""
        return {plain(action.text()) for action in self.app.book_actions} | {
            "Editar texto", "Buscar", "Generar EPUB", "Editar datos"}

    def fill_quick(self):
        commands, buttons, needy = self.commands(), [], () if self.app.book else self.needs_book()
        names = self.layout(self.name)["actions"]
        if self.simple and names == SPACES.get(self.name, {}).get("actions"):  # los elegidos por el usuario se quedan
            names = [name for name in names if name not in ADVANCED]
        for name in names:
            if name in commands and name not in needy:
                button = QPushButton(name)
                button.clicked.connect(lambda _=False, run=commands[name]: run())
                buttons.append(button)
        self.quick.fill(buttons)

    @property
    def simple(self):
        return self.app.settings.get("level") == SIMPLE

    def apply_level(self):
        """Modo sencillo o avanzado: qué órdenes salen en los menús."""
        needy = set(map(id, self.app.book_actions))

        def walk(menu):
            for action in menu.actions():
                if action.menu():
                    walk(action.menu())
                if plain(action.text()) in ADVANCED:
                    possible = id(action) not in needy or self.app.book is not None
                    action.setProperty(AWAY, self.simple and possible)
                    action.setVisible(possible and not self.simple)
        walk(self.app.tools_btn.menu())
        self.app.all_tools_action.setVisible(self.simple)
        tool_help.describe(self.app.tools_btn.menu())

    def set_level(self, level):
        self.app.settings["level"] = level
        self.level_changed()
        self.app.save_settings()

    def level_changed(self):
        """Con otro modo en los ajustes: los menús y la barra rápida, ya; la cinta, al abrir el editor."""
        self.app.discard_spare_editor()
        self.app.update_chrome()

    def fill_menu(self):
        menu = self.menu
        menu.clear()
        group = QActionGroup(menu)
        for n, name in enumerate(self.names(), 1):
            action = menu.addAction(name + (f"\tCtrl+Alt+{n}" if n < 9 else ""), lambda name=name: self.use(name))
            action.setCheckable(True)
            action.setChecked(name == self.name)
            group.addAction(action)
        menu.addSeparator()
        menu.addAction("Guardar como espacio nuevo…", self.add)
        menu.addAction("Restablecer este espacio", self.reset)
        if self.name not in SPACES:
            menu.addAction("Borrar este espacio", self.remove)
        menu.addSeparator()
        for label, attribute in (("Lista de capítulos", "left_pane"), ("Miniaturas", "strip")):
            action = menu.addAction(label, lambda name=attribute: self.toggle(name))
            action.setCheckable(True)
            action.setChecked(self.app.strip_on if attribute == "strip" else hasattr(self.app, "left_pane")
                              and not self.app.left_pane.isHidden())
            action.setEnabled(self.app.book is not None)
        action = menu.addAction("Acoplar las ventanas abiertas", self.dock_all)
        action.setEnabled(bool(self.app.book))
        menu.addSeparator()
        levels = QActionGroup(menu)
        for level, about in LEVELS.items():
            action = menu.addAction(f"Modo {level.lower()}", lambda level=level: self.set_level(level))
            action.setCheckable(True)
            action.setChecked(self.simple == (level == SIMPLE))
            action.setToolTip(about)
            levels.addAction(action)
        menu.addAction("Personalizar la barra y la cinta…", lambda: customize(self.app))
        menu.addAction("Tamaños de lector…", lambda: devices.show(self.app))
        if self.app.host:
            menu.addSeparator()
            menu.addAction("Nueva pestaña\tCtrl+T", self.app.host.new)
            menu.addAction("Cerrar pestaña\tCtrl+W", lambda: self.app.host.close_page(self.app.host.active))

    def toggle(self, name):
        app = self.app
        if name == "strip":
            app.strip_on = not app.strip_on
            app.strip.setVisible(app.strip_on and app.data_panel.isHidden())
        else:
            app.left_pane.setVisible(app.left_pane.isHidden())
        self.remember()

    # Paneles
    def offer(self, win):
        """Una herramienta que se está abriendo: se puede acoplar, y se acopla sola si su espacio la tiene a un lado."""
        win.dock_action = lambda: self.dock(win)

        def shown(event):
            if event.type() == QEvent.Type.Show and win.isWindow() and not getattr(win, "dock_asked", False):
                win.dock_asked = True  # una vez: si luego se saca del panel, se queda fuera
                if plain(win.windowTitle().split(" · ")[0]) in self.layout(self.name)["docked"]:
                    qtk.after(0, lambda: shiboken6.isValid(win) and win.isVisible() and self.dock(win))
            return False
        qtk.watch(win, shown)

    def dock(self, win):
        """Pone la ventana win a la derecha de la lista y las vistas; debajo, si no caben juntas."""
        if not self.app.book or not win.isWindow():
            return None
        key = plain(win.windowTitle().split(" · ")[0])
        wide = win.minimumSizeHint().width()
        area = Qt.DockWidgetArea
        left = self.app.left_pane
        room = self.page.width() - self.page.centralWidget().minimumSizeHint().width()
        room -= 0 if left.isHidden() else max(0, LIST - left.minimumSizeHint().width())
        side = area.RightDockWidgetArea if wide <= room else area.BottomDockWidgetArea
        if side == area.RightDockWidgetArea:
            left.setMinimumWidth(LIST)  # si no, el panel dejaba la lista en 80 px
        win.hide()
        qtk.drop_caption(win)
        old = self.docks.pop(key, None)
        if old is not None and shiboken6.isValid(old):
            old.deleteLater()
        dock = self.docks[key] = _Dock(key, win)
        others = [d for d in self.docks.values() if d is not dock and shiboken6.isValid(d) and not d.isHidden()]
        self.page.addDockWidget(side, dock)
        beside = next((d for d in others if self.page.dockWidgetArea(d) == side), None)
        if beside:  # la segunda, en pestaña con la primera: dos al lado no dejaban sitio a las vistas
            self.page.tabifyDockWidget(beside, dock)
        win.destroyed.connect(lambda: shiboken6.isValid(dock) and dock.deleteLater())

        def hidden(event):
            if event.type() == QEvent.Type.HideToParent and shiboken6.isValid(dock) and win.isHidden():
                dock.hide()  # cerrada desde su botón, o escondida mientras acaba
            elif event.type() == QEvent.Type.ShowToParent and shiboken6.isValid(dock):
                dock.show()
            return False
        qtk.watch(win, hidden)
        win.show()
        dock.show()
        dock.raise_()
        if side == area.RightDockWidgetArea:
            self.page.resizeDocks([dock], [wide + 20], Qt.Orientation.Horizontal)
        else:
            self.page.resizeDocks([dock], [self.page.height() // 2], Qt.Orientation.Vertical)
        return dock

    def dock_all(self):
        for win in self.app.root.findChildren(qtk.Dialog):
            if win.isWindow() and win.isVisible() and getattr(win, "dock_action", None):
                win.dock_action()

    def raise_docked(self, win):
        """True si win está en un panel: se trae delante aunque lo tape otra pestaña o esté escondido."""
        for dock in self.docks.values():
            if shiboken6.isValid(dock) and dock.win is win:
                win.show()
                dock.show()
                dock.raise_()
                return True
        return False


def customize(app):
    """«Personalizar…»: los botones de la barra rápida de este espacio y los grupos de la cinta de «Editar texto…»."""
    desk = app.desk
    win, column = app.dialog("Personalizar", modal=True)
    tabs = QTabWidget()
    column.addWidget(tabs, 1)

    bar = QListWidget()
    bar.setAccessibleName("Botones de la barra rápida")
    bar.setDragDropMode(QListWidget.DragDropMode.InternalMove)

    def fill_bar(chosen):
        bar.clear()
        for name in [*chosen, *sorted(set(desk.commands()) - set(chosen))]:
            item = QListWidgetItem(name, bar)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if name in chosen else Qt.CheckState.Unchecked)
    fill_bar(desk.layout(desk.name)["actions"])

    def move(delta):
        at = bar.currentRow()
        if at >= 0 and 0 <= at + delta < bar.count():
            item = bar.takeItem(at)
            bar.insertItem(at + delta, item)
            bar.setCurrentRow(at + delta)
    box = QWidget()
    inner = QVBoxLayout(box)
    inner.addWidget(qtk.label(f"Botones del espacio «{desk.name}», en este orden. Los que no caben no se ven.", "muted"))
    inner.addWidget(bar, 1)
    inner.addLayout(qtk.row(qtk.button("Subir", lambda: move(-1)), qtk.button("Bajar", lambda: move(1)), 1))
    tabs.addTab(box, "Barra rápida")

    ribbon = QTreeWidget()
    ribbon.setAccessibleName("Grupos de la cinta")
    ribbon.setHeaderHidden(True)

    def fill_ribbon(hidden):
        ribbon.clear()
        for tab, groups in RIBBON.items():
            top = QTreeWidgetItem(ribbon, [tab])
            top.setFlags(top.flags() | Qt.ItemFlag.ItemIsAutoTristate | Qt.ItemFlag.ItemIsUserCheckable)
            for group in groups:
                item = QTreeWidgetItem(top, [group])
                item.setCheckState(0, Qt.CheckState.Unchecked if f"{tab} · {group}" in hidden else Qt.CheckState.Checked)
        ribbon.expandAll()
    fill_ribbon(app.settings.get("ribbon_hidden") or [])
    page = QWidget()
    inner = QVBoxLayout(page)
    inner.addWidget(qtk.label("Lo que se ve en la cinta de «Editar texto…». Los atajos siguen valiendo.", "muted"))
    inner.addWidget(ribbon, 1)
    tabs.addTab(page, "Cinta del editor")

    def factory():
        fill_bar(SPACES.get(desk.name, SPACES[GENERAL])["actions"])
        fill_ribbon([])

    def accept():
        chosen = [bar.item(n).text() for n in range(bar.count()) if bar.item(n).checkState() == Qt.CheckState.Checked]
        desk._store(desk.name, {**desk.layout(desk.name), "actions": chosen})
        hidden = []
        for n in range(ribbon.topLevelItemCount()):
            top = ribbon.topLevelItem(n)
            hidden += [f"{top.text(0)} · {top.child(k).text(0)}" for k in range(top.childCount())
                       if top.child(k).checkState(0) != Qt.CheckState.Checked]
        if hidden != (app.settings.get("ribbon_hidden") or []):
            app.settings["ribbon_hidden"] = hidden
            app.discard_spare_editor()  # la cinta se arma al crear el editor
        desk.fill_quick()
        app.save_settings()
        win.close()
    column.addLayout(qtk.row(qtk.button("De fábrica", factory), 1, qtk.button("Aceptar", accept, "primary"),
                             qtk.button("Cancelar", win.close)))
    win.resize(theme.DIALOG["s"][0], theme.DIALOG["m"][1])
    win.parts = {"bar": bar, "ribbon": ribbon, "accept": accept}
    win.show()
    return win
