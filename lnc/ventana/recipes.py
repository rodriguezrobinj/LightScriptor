"""«Recetas y automatización…»: la cola de recetas (lnc.sesion.recipes) y sus recetas vistas desde la ventana. La cola es una para toda la
aplicación y trabaja aunque esta ventana se cierre."""
import html
import threading
from pathlib import Path

import shiboken6
from PySide6.QtCore import QTime
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLineEdit, QMenu, QScrollArea, QTabWidget,
                               QTextBrowser, QTimeEdit, QVBoxLayout, QWidget)

from lnc.motor import convert, design, privacy, publication, translate
from lnc.motor.ocr import LANGUAGES
from lnc.motor.translate import money
from lnc.qt import qtk, theme
from lnc.qt.qtk import filedialog, messagebox
from lnc.sesion import recipes as engine
from lnc.sesion.recipes import model
from lnc.sesion.translation import store
from lnc.util import sidefiles
from lnc.ventana.translation.plan_view import Limits
from lnc.util.system import disk_reason

TITLE = "Recetas y automatización"
WAIT = 500  # ms entre dos vistazos a la cola
OWN_THEME, NO_THEME = "Tema propio (.lnstyle)…", "Sin cambiar"
LIVE = {}  # la cola abierta y la carpeta vigilada con receta, una para todas las pestañas


# La cola, sin ventana
def runs():
    """La cola de la aplicación. Lanza store.Busy si la tiene otra."""
    if LIVE.get("runs") is None:
        LIVE["runs"] = engine.Runs()
    return LIVE["runs"]


def busy():
    return bool(LIVE.get("runs") and LIVE["runs"].active)


def close():
    """Al salir de la aplicación: lo que esté en marcha se corta y sigue otro día."""
    if LIVE.get("runs"):
        LIVE["runs"].close()
    LIVE.clear()


def start(app):
    runs().start(dict(app.settings.get("translate") or {}))


def flow_of(app, recipe):
    """A dónde va el texto de los libros que traduce esa receta. BookError si le falta algo para traducir."""
    order, secret = engine.engine_for(app.settings.get("translate"), recipe)
    return privacy.for_order(order, secret)


def start_alone(app, queue):
    """Empieza sin nadie delante (horario o carpeta vigilada), salvo que el texto vaya a un destino que la persona no permitió: cambiar de
    motor en Opciones no basta para mandarle los libros a otro."""
    for item in queue.items:
        if item.state == engine.WAITING and "traducir" in item.recipe["stages"]:
            try:
                fine = app.allowed(flow_of(app, item.recipe))
            except convert.BookError:  # lo dirá la cola en ese libro
                continue
            if not fine:
                app.status.setText("La cola de recetas espera: traduce con un motor nuevo. Ábrela y pulsa «Empezar» para permitirlo")
                return
    start(app)


def watching(app):
    """(carpeta, receta) de «Carpeta vigilada con receta», o None."""
    saved = app.settings.get("recipe_watch")
    if isinstance(saved, dict) and isinstance(saved.get("folder"), str) and saved["folder"] and isinstance(saved.get("recipe"), str):
        return saved["folder"], saved["recipe"]
    return None


def watch(app, folder, name):
    """Vigila una carpeta con esa receta, o deja de hacerlo con folder vacío. Lo que ya hay en ella no se toca."""
    LIVE.pop("watcher", None)
    app.settings["recipe_watch"] = {"folder": str(folder), "recipe": name,
                                    "skip": [str(p) for p in engine.books(folder, runs())]} if folder else None
    app.save_settings()


def tick(app):
    """Cada pocos segundos, desde el reloj de la carpeta vigilada: mira la carpeta y el horario."""
    chosen = watching(app)
    if LIVE.get("runs") is None and not chosen and not (sidefiles.SETTINGS.parent / "recetas" / "cola.json").is_file():
        return
    try:
        queue = runs()
    except (store.Busy, OSError):  # la lleva otra ventana de la aplicación
        return
    if queue.due():
        start_alone(app, queue)
    if not chosen or not Path(chosen[0]).is_dir():
        return
    found = engine.load_recipes().get(chosen[1])
    if found is None:
        return
    watcher = LIVE.get("watcher")
    if watcher is None or (watcher.folder, watcher.name) != chosen:
        skip = app.settings["recipe_watch"].get("skip")
        watcher = LIVE["watcher"] = engine.Watcher(*chosen, found, skip if isinstance(skip, list) else ())
    watcher.recipe = found
    try:
        new = watcher.poll(queue)
    except OSError:  # la carpeta desapareció entre medias
        return
    if new:
        app.status.setText(f"Carpeta vigilada: {convert.counted(len(new), 'libro')} a la cola de recetas")
        if not queue.active and not queue.paused:
            start_alone(app, queue)


def show(app, paths=()):
    """La ventana; con paths, esos libros quedan elegidos para añadirlos."""
    try:
        queue = runs()
    except store.Busy:
        messagebox.showerror(TITLE, "La cola de recetas está abierta en otra ventana de LightScriptor.")
        return None
    except OSError as e:
        messagebox.showerror(TITLE, f"No se pudo leer la cola: {disk_reason(e)}.")
        return None
    if app.raise_tool("recipes_window"):
        return app.recipes_window
    view = View(app, queue)
    app.recipes_window = view.win
    view.win.view = view
    view.win.show()
    if paths:
        view.add(paths)
    return view.win


class View:
    def __init__(self, app, queue):
        self.app, self.queue, self.recipes = app, queue, engine.load_recipes()
        self.win, column = app.dialog(TITLE)
        self.win.resize(*theme.DIALOG["l"])
        self.tabs = QTabWidget()
        column.addWidget(self.tabs, 1)
        for title, build in (("Cola", self._queue_page), ("Recetas", self._recipe_page), ("Automatizar", self._auto_page)):
            page = QWidget()
            build(QVBoxLayout(page))
            self.tabs.addTab(page, title)
        self.names()
        self.renew()
        self.beat()

    # Cola
    def _queue_page(self, column):
        about = qtk.label("Cada libro pasa por las etapas de su receta. Los cambios van a los archivos que salen: ni el original ni tu "
                          "revisión se tocan. La cola sigue aunque cierres esta ventana, y tras cerrar la aplicación continúa donde quedó.",
                          "muted")
        about.setWordWrap(True)
        column.addWidget(about)
        self.which = QComboBox()
        self.which.setAccessibleName("Receta para los libros que se añadan")
        menu = QMenu(self.win)
        menu.addAction("Libros…", self.add_files)
        menu.addAction("Una carpeta…", self.add_folder)
        self.open_action = menu.addAction("El libro abierto", lambda: self.add([self.app.pdf]))
        menu.aboutToShow.connect(lambda: self.open_action.setEnabled(bool(self.app.pdf)))
        self.add_btn = qtk.menu_button("Añadir", menu)
        column.addLayout(qtk.row(qtk.label("Receta:"), self.which, self.add_btn, 1))
        self.table = qtk.RowList(("name", "recipe", "state", "spent"), {"name": "Libro", "recipe": "Receta", "state": "Estado",
                                 "spent": "Gastado"}, {"recipe": 170, "state": 190, "spent": 150}, stretch="name")
        self.table.setAccessibleName("Libros de la cola, en su orden")
        self.table.selected.connect(self.look)
        column.addWidget(self.table, 3)
        self.detail = QTextBrowser()
        self.detail.setAccessibleName("Detalle del libro elegido")
        self.detail.setOpenLinks(False)
        column.addWidget(self.detail, 2)
        self.simulate_btn = qtk.button("Simular", self.simulate)
        self.simulate_btn.setToolTip("Qué cambiaría, qué costaría y dónde saldría, sin escribir nada")
        self.approve_btn = qtk.button("Dar por revisado", lambda: self.act(self.queue.approve))
        self.hold_btn = qtk.button("Pausar este libro", lambda: self.act(lambda i: self.queue.hold(i, i.state != engine.PAUSED)))
        self.again_btn = qtk.button("Repetir", lambda: self.act(self.queue.again))
        self.again_btn.setToolTip("Vuelve a pasarlo por su receta: solo se reescribe lo que haya cambiado")
        more = QMenu(self.win)
        more.addAction("Subir", lambda: self.act(lambda i: self.queue.move(i, -1)))
        more.addAction("Bajar", lambda: self.act(lambda i: self.queue.move(i, 1)))
        more.addAction("Abrir en LightScriptor", self.open_book)
        more.addAction("Abrir la carpeta de salida", self.open_folder)
        more.addAction("Quitar de la cola", lambda: self.act(self.queue.remove))
        more.addSeparator()
        more.addAction("Quitar los terminados", self.sweep)
        more.addAction("Poner a cero lo gastado por esta receta", self.forget)
        self.more_btn = qtk.menu_button("Más", more)
        self.run_btn = qtk.button("Empezar", self.toggle, "primary")
        column.addLayout(qtk.row(self.simulate_btn, self.approve_btn, self.hold_btn, self.again_btn, self.more_btn, 1,
                                 qtk.button("Informe por serie…", self.report), self.run_btn))
        self.alert = qtk.label("", "warn")
        self.alert.setWordWrap(True)
        column.addWidget(self.alert)

    def item(self):
        picked = self.table.selection()
        return next((i for i in self.queue.items if picked and i.id == picked[0]), None)

    def act(self, action):
        if item := self.item():
            action(item)
            self.renew()

    def cells(self, item):
        state = f"{item.state.capitalize()} · {model.STAGES[item.stage].lower()}" if item.state == engine.RUNNING and item.stage else item.state.capitalize()
        spent = item.spent
        return (Path(item.path).name, item.name, state, f"{spent['requests']} pet. · {money(spent.get('usd') or 0)} USD" if spent.get("requests") else "")

    def renew(self):
        """La lista al día, sin perder la fila elegida."""
        ids = [i.id for i in self.queue.items]
        if list(self.table.get_children()) != ids:
            before = self.table.selection()
            self.table.delete(*self.table.get_children())
            self.table.insert_batch("", [(i.id, self.cells(i), ()) for i in self.queue.items])
            if ids:
                self.table.selection_set(before[0] if before and before[0] in ids else ids[0])
        for item in self.queue.items:
            for name, text in zip(self.table.columns, self.cells(item)):
                if self.table.set(item.id, name) != text:
                    self.table.set(item.id, name, text)
        self.look()

    def look(self):
        item, working = self.item(), self.queue.active
        still = bool(item) and item.state != engine.RUNNING
        self.simulate_btn.setEnabled(still and not self.app.done)
        self.approve_btn.setEnabled(still and item.state == engine.REVIEW)
        self.hold_btn.setEnabled(still and item.state in (engine.WAITING, engine.PAUSED))
        self.hold_btn.setText("Seguir con este libro" if item and item.state == engine.PAUSED else "Pausar este libro")
        self.again_btn.setEnabled(still and item.state not in (engine.WAITING, engine.PAUSED))
        self.run_btn.setText("Pausando…" if working and self.queue.paused else "Pausar la cola" if working else "Empezar")
        self.run_btn.setEnabled(not (working and self.queue.paused) and (working or any(i.state == engine.WAITING for i in self.queue.items)))
        self.alert.setText(f"▲ {self.queue.error}" if self.queue.error else "")
        self.alert.setVisible(bool(self.queue.error))
        text = self.told(item) if item else "<p>Elige una receta y añade libros.</p>"
        if text != getattr(self, "said", None):
            self.said = text
            self.detail.setHtml(text)

    def told(self, item):
        """Lo que se sabe del libro elegido, en HTML."""
        say = html.escape
        out = [f"<p><b>{say(item.title or Path(item.path).name)}</b> · {say(item.state)}{f': {say(item.why)}' if item.why else ''}</p>"]
        if item.seen and item.state in (engine.REVIEW, engine.WAITING, engine.PAUSED):
            seen = item.seen
            out.append(f"<p>{say(seen['verdict'])}</p><ul>")
            if seen["fixes"]:
                names = {**engine.CLEAN, **engine.FIX}
                out.append("<li>Arreglos: " + ", ".join(f"{say(names[k][0].lower())} ({n})" for k, n in seen["fixes"].items() if k in names) + "</li>")
            if seen.get("cost"):
                out.append(f"<li>Traducir: {say(seen['cost'])}</li>")
            out += [f"<li>{'Reemplaza' if o['replaces'] else 'Sale en'}: {say(o['path'])}</li>" for o in seen["outputs"]]
            out += [f"<li>{say(r['level'])}: {say(r['title'])}</li>" for r in seen["checks"] if r["level"] != "Información"]
            out += [f"<li>«{say(a)}» → «{say(b)}»</li>" if b else f"<li>Se quita: «{say(a)}»</li>" for a, b in seen["changes"][:40]]
            out.append("</ul>")
        rows = [(f, r) for f, found in item.checks.items() for r in found if r["level"] in ("Error", "Aviso", "No comprobado")]
        if rows:
            out.append("<ul>" + "".join(f"<li>{say(engine.FORMATS.get(f, 'Antes de exportar'))} · {say(r['level'])}: {say(r['title'])}</li>"
                                        for f, r in rows[:60]) + "</ul>")
        out.append("".join(f"<div>{say(at[11:16])} · {say(text)}</div>" for at, text in reversed(item.log)))
        return "".join(out)

    def beat(self):
        if shiboken6.isValid(self.win):
            self.renew()
            qtk.after(WAIT, self.beat)

    def add_files(self):
        found = filedialog.askopenfilenames(filetypes=[("Libros compatibles", " ".join(
            "*" + e for e in (".pdf", ".epub", ".docx", *convert.MOBI_EXTS, *convert.FB2_EXTS, *convert.TEXT_EXTS)))],
            initialdir=self.app.settings.get("folder"), title="Libros para la cola")
        self.add(found)

    def add_folder(self):
        folder = filedialog.askdirectory(initialdir=self.app.settings.get("folder"))
        if folder:
            found = engine.books(folder, self.queue)
            if not found:
                messagebox.showinfo(TITLE, "No hay libros compatibles en esa carpeta.", parent=self.win)
            self.add(found)

    def add(self, paths):
        name = self.which.currentText()
        recipe = self.recipes[name]
        if wrong := engine.problems(recipe):
            messagebox.showwarning(TITLE, "\n".join(wrong), parent=self.win)
            return
        if paths:
            self.app.save_review()  # el libro abierto pasa con lo revisado hasta ahora
            added = self.queue.add(paths, name, recipe)
            self.renew()
            self.table.selection_set(added[0].id)

    def toggle(self):
        if self.queue.active:
            self.queue.pause()
            self.look()
            return
        waiting = [i for i in self.queue.items if i.state == engine.WAITING]
        paid = []
        for item in waiting:
            if "traducir" in item.recipe["stages"]:
                try:
                    order, secret = engine.engine_for(self.app.settings.get("translate"), item.recipe)
                except convert.BookError as e:
                    messagebox.showerror(TITLE, f"«{item.name}»: {e}", parent=self.win)
                    return
                paid.append((item.name, order, item.recipe, secret))
        if paid:
            lines, flows = [], {}
            for name, order, recipe, secret in paid:
                caps = [f"{recipe[k][kind]:g} {unit}" for k in ("limits", "total") for kind, unit in (
                    ("requests", "peticiones"), ("tokens", "tokens"), ("usd", "USD")) if recipe[k].get(kind)]
                lines.append(f"«{name}» traduce con {order.engine}{f' · {order.model}' if order.model else ''}."
                             f" Topes: {', '.join(caps) or 'ninguno'}.")
                flow = privacy.for_order(order, secret)
                flows[flow.key] = flow
            question = "\n\n".join([*lines, *(flow.notice for flow in flows.values()), "¿Empezar?"])
            if not messagebox.askyesno(TITLE, question, parent=self.win, careful=True):
                return
            for flow in flows.values():
                self.app.allow(flow)
        self.app.save_review()
        start(self.app)
        self.look()

    def simulate(self):
        """Qué haría la receta con el libro elegido, en el proceso de trabajo de la ventana."""
        item = self.item()
        if not item or self.app.done:
            return
        prefs, recipe = dict(self.app.settings.get("translate") or {}), item.recipe

        def shown(seen):
            self.app.progress.setValue(0)
            if seen["waiting"] is not None:
                try:
                    seen["cost"] = engine.cost(seen["waiting"], recipe, prefs)
                except convert.BookError as e:
                    seen["cost"] = str(e)
            seen["waiting"] = None  # el texto del libro no hace falta en la cola
            item.seen = seen
            self.queue.save()
            self.app.status.setText(f"Simulación de «{Path(item.path).name}» lista: no se ha escrito nada")
            if shiboken6.isValid(self.win):
                self.renew()
        self.app.run(engine.look, (item.path, recipe, item.folder, None, self.queue._taken(item), item.outputs), shown, busy="Simulando la receta…")
        self.look()

    def open_book(self):
        if item := self.item():
            self.app.open_path(item.path)

    def open_folder(self):
        if item := self.item():
            made = next(iter(item.outputs.values()), None)
            self.app.open_external(made["path"] if made else item.path, folder=True)

    def sweep(self):
        for item in [i for i in self.queue.items if i.state == engine.DONE]:
            self.queue.remove(item)
        self.renew()

    def forget(self):
        item = self.item()
        if item and not self.queue.active and messagebox.askyesno(
                TITLE, f"El tope de «{item.name}» para todos sus libros volverá a contar desde cero. ¿Seguir?", parent=self.win):
            self.queue.forget_spent(item.name)
            self.renew()

    def report(self):
        if not self.queue.items:
            messagebox.showinfo(TITLE, "La cola está vacía.", parent=self.win)
            return
        out = filedialog.asksaveasfilename(defaultextension=".html", filetypes=[("Página web", "*.html"), ("JSON", "*.json")],
                                           initialfile="Informe de recetas.html", initialdir=self.app.settings.get("folder"))
        if not out:
            return
        failed = []

        def work():
            try:
                engine.write(list(self.queue.items), out)
                self.queue.wrote(out)
            except (OSError, convert.BookError) as e:
                failed.append(disk_reason(e))
        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        self.app.status.setText("Preparando el informe…")

        def wait():
            if thread.is_alive():
                qtk.after(200, wait)
            elif failed:
                messagebox.showerror(TITLE, f"No se pudo guardar el informe: {failed[0]}")
            else:
                self.app.status.setText(f"Informe guardado: {Path(out).name}")
                self.app.open_external(out)
        qtk.after(200, wait)

    # Recetas
    def _recipe_page(self, column):
        self.edited = QComboBox()
        self.edited.setAccessibleName("Receta que se edita")
        self.edited.currentTextChanged.connect(lambda name: name and self.fill(self.recipes[name]))
        menu = QMenu(self.win)
        menu.addAction("Duplicar…", self.duplicate)
        self.delete_action = menu.addAction("Eliminar", self.delete)
        menu.addSeparator()
        menu.addAction("Importar un archivo…", self.import_file)
        menu.addAction("Guardar en un archivo…", self.export_file)
        column.addLayout(qtk.row(qtk.label("Receta:"), self.edited, qtk.menu_button("Receta", menu), 1))
        body, area = QWidget(), QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(body)
        form = QVBoxLayout(body)
        column.addWidget(area, 1)
        self.steps, self.gates = {}, {}

        def section(stage, *lines):
            box = QGroupBox(model.STAGES[stage])
            if stage not in model.ALWAYS:
                box.setCheckable(True)
                self.steps[stage] = box
            inner = QVBoxLayout(box)
            for line in lines:
                (inner.addLayout if isinstance(line, (QHBoxLayout, QGridLayout, QFormLayout)) else inner.addWidget)(line)
            form.addWidget(box)

        def checks(options):
            grid, found = QGridLayout(), {}
            for n, (k, (title, _)) in enumerate(options.items()):
                found[k] = QCheckBox(title)
                grid.addWidget(found[k], n // 2, n % 2)
            return grid, found

        def combo(name, pairs):
            box = QComboBox()
            box.setAccessibleName(name)
            for text, value in pairs:
                box.addItem(text, value)
            return box

        def gate(stage):
            self.gates[stage] = QCheckBox("Parar aquí hasta que lo revise: " + model.GATES[stage].split(": ")[1])
            return self.gates[stage]
        self.langs = [combo(f"Idioma {n + 1} del escaneado", ([] if not n else [("—", "")]) + [
            (title, k) for k, title in LANGUAGES.items()]) for n in range(3)]
        section("reconocer", qtk.row(qtk.label("Idiomas del escaneado:"), *self.langs, 1),
                note("Solo para PDF sin texto. Lo corregido en «Escaneo y texto…» manda."))
        clean_grid, self.clean = checks(model.CLEAN)
        section("limpiar", clean_grid, gate("limpiar"))
        self.engine = combo("Motor de traducción", [("El de Opciones", "")] + [(n, n) for n in translate.ENGINES])
        self.model = QLineEdit(placeholderText="El de Opciones")
        self.model.setAccessibleName("Modelo")
        self.src, self.dst = (combo(t, [(v, k) for k, v in translate.LANGS.items() if k != skip]) for t, skip in (
            ("Idioma de origen", ""), ("Idioma de destino", "auto")))
        self.limits, self.total = Limits(), Limits()
        caps = QFormLayout()
        for title, limits in (("Tope por libro:", self.limits), ("Tope de todos los libros de la receta:", self.total)):
            line = []
            for text, field in limits.fields:
                field.setAccessibleName(f"{text}, {title[:-1].lower()}")
                line += [qtk.label(text, "muted"), field]
            caps.addRow(title, qtk.row(*line, 1))
        section("traducir", qtk.row(qtk.label("Motor:"), self.engine, qtk.label("Modelo:"), self.model, 1),
                qtk.row(qtk.label("De:"), self.src, qtk.label("a:"), self.dst, 1), caps, gate("traducir"))
        fix_grid, self.fix = checks(model.FIX)
        section("corregir", fix_grid)
        self.theme = combo("Tema", [(NO_THEME, "")] + [(n, n) for n in design.GALLERY] + [(OWN_THEME, "*")])
        self.theme.activated.connect(self.pick_theme)
        self.reader = combo("Lector", [("El de cada libro", "")] + [(r, r) for r in model.READERS if r])
        section("maquetar", qtk.row(qtk.label("Tema:"), self.theme, qtk.label("Lector:"), self.reader, 1))
        self.strict = combo("Exigencia", [(s, s) for s in publication.STRICT])
        self.stop, self.epubcheck = QCheckBox("No exportar si hay errores"), QCheckBox("Pasar EPUBCheck (necesita Java)")
        section("validar", qtk.row(qtk.label("Exigencia:"), self.strict, self.stop, self.epubcheck, 1))
        formats = QHBoxLayout()
        self.formats = {}
        for fmt, title in model.FORMATS.items():
            self.formats[fmt] = QCheckBox(title)
            formats.addWidget(self.formats[fmt])
        formats.addStretch(1)
        self.pdf_size = combo("Tamaño del PDF", [(s, s) for s in convert.PDF_SIZES])
        self.out = QLineEdit(placeholderText="Junto a cada libro")
        self.out.setAccessibleName("Carpeta de salida")
        section("exportar", formats, qtk.row(qtk.label("Tamaño del PDF:"), self.pdf_size, 1),
                qtk.row(qtk.label("Carpeta:"), self.out, qtk.button("Elegir…", self.pick_out)), gate("exportar"))
        self.wrong = qtk.label("", "warn")
        self.wrong.setWordWrap(True)
        column.addWidget(self.wrong)
        column.addLayout(qtk.row(1, qtk.button("Guardar receta", self.save, "primary")))

    def names(self, chosen=""):
        """Las recetas de hoy en sus tres listas."""
        for box in (self.which, self.edited, self.watch_recipe):
            now = chosen or box.currentText()
            box.blockSignals(True)
            box.clear()
            box.addItems(list(self.recipes))
            box.setCurrentText(now if now in self.recipes else next(iter(self.recipes)))
            box.blockSignals(False)
        self.fill(self.recipes[self.edited.currentText()])

    def fill(self, recipe):
        for stage, box in self.steps.items():
            box.setChecked(stage in recipe["stages"])
        for n, box in enumerate(self.langs):
            box.setCurrentIndex(max(0, box.findData(recipe["langs"][n] if n < len(recipe["langs"]) else "")))
        for boxes, name in ((self.clean, "clean"), (self.fix, "fix"), (self.gates, "review"), (self.formats, "formats")):
            for k, box in boxes.items():
                box.setChecked(k in recipe[name])
        if recipe["theme"] and self.theme.findData(recipe["theme"]) < 0:
            self.theme.insertItem(self.theme.count() - 1, Path(recipe["theme"]).stem, recipe["theme"])
        for box, name in ((self.engine, "engine"), (self.src, "src"), (self.dst, "dst"), (self.theme, "theme"), (self.reader, "reader"),
                          (self.strict, "strict"), (self.pdf_size, "pdf_size")):
            box.setCurrentIndex(max(0, box.findData(recipe[name])))
        self.picked = self.theme.currentIndex()
        self.model.setText(recipe["model"])
        self.out.setText(recipe["out"])
        self.limits.show(recipe["limits"])
        self.total.show(recipe["total"])
        self.stop.setChecked(recipe["stop"])
        self.epubcheck.setChecked(recipe["epubcheck"])
        self.wrong.setText("\n".join(engine.problems(recipe)))
        self.wrong.setVisible(bool(self.wrong.text()))
        self.delete_action.setEnabled(self.edited.currentText() not in model.BUILTIN)

    def written(self):
        """La receta tal como está en los campos."""
        on = lambda boxes: [k for k, box in boxes.items() if box.isChecked()]  # noqa: E731
        return engine.clean({
            "stages": on(self.steps), "langs": [box.currentData() for box in self.langs if box.currentData()], "clean": on(self.clean),
            "fix": on(self.fix), "engine": self.engine.currentData(), "model": self.model.text(), "src": self.src.currentData(),
            "dst": self.dst.currentData(), "limits": self.limits.chosen(), "total": self.total.chosen(), "theme": self.theme.currentData(),
            "reader": self.reader.currentData(), "formats": on(self.formats), "pdf_size": self.pdf_size.currentData(),
            "strict": self.strict.currentData(), "epubcheck": self.epubcheck.isChecked(), "stop": self.stop.isChecked(), "review": on(self.gates),
            "out": self.out.text()})

    def save(self):
        if not any(box.isChecked() for box in self.formats.values()):
            messagebox.showwarning(TITLE, "Elige al menos un formato de salida.", parent=self.win)
            return
        self.keep(self.edited.currentText(), self.written())
        self.app.status.setText(f"Receta «{self.edited.currentText()}» guardada. Los libros que ya están en la cola siguen con la de antes: "
                                "añádelos otra vez para usar esta.")

    def keep(self, name, recipe):
        self.recipes[name] = recipe
        try:
            engine.save_recipes(self.recipes)
        except OSError as e:
            messagebox.showerror(TITLE, f"No se pudo guardar la receta: {disk_reason(e)}.", parent=self.win)
        self.names(name)

    def duplicate(self):
        name = (qtk.ask_line(self.win, "Duplicar receta", "Nombre de la receta nueva:", f"{self.edited.currentText()} (copia)") or "").strip()[:80]
        if name and (name not in self.recipes or messagebox.askyesno(TITLE, f"Ya hay una receta «{name}». ¿Reemplazarla?", parent=self.win)):
            self.keep(name, self.written())

    def delete(self):
        name = self.edited.currentText()
        if name not in model.BUILTIN and messagebox.askyesno(TITLE, f"¿Eliminar la receta «{name}»?", parent=self.win):
            del self.recipes[name]
            engine.save_recipes(self.recipes)
            self.names()

    def import_file(self):
        path = filedialog.askopenfilename(filetypes=[("Receta de LightScriptor", "*" + model.EXT)])
        if not path:
            return
        try:
            name, recipe = engine.import_recipe(path)
        except (convert.BookError, OSError) as e:
            messagebox.showerror(TITLE, str(e), parent=self.win)
            return
        if name not in self.recipes or messagebox.askyesno(TITLE, f"Ya hay una receta «{name}». ¿Reemplazarla?", parent=self.win):
            self.keep(name, recipe)

    def export_file(self):
        name = self.edited.currentText()
        path = filedialog.asksaveasfilename(defaultextension=model.EXT, filetypes=[("Receta de LightScriptor", "*" + model.EXT)], initialfile=name + model.EXT)
        if path:
            try:
                engine.export_recipe(name, self.written(), path)
            except OSError as e:
                messagebox.showerror(TITLE, f"No se pudo guardar: {disk_reason(e)}.", parent=self.win)

    def pick_theme(self, n):
        if self.theme.itemData(n) == "*":
            path = filedialog.askopenfilename(filetypes=[("Tema de LightScriptor", "*.lnstyle")])
            if path:
                self.theme.insertItem(n, Path(path).stem, str(path))
            self.theme.setCurrentIndex(n if path else self.picked)
        self.picked = self.theme.currentIndex()

    def pick_out(self):
        if folder := filedialog.askdirectory(initialdir=self.out.text() or self.app.settings.get("folder")):
            self.out.setText(folder)

    # Automatizar
    def _auto_page(self, column):
        chosen = watching(self.app)
        box = QGroupBox("Carpeta vigilada con receta")
        inner = QVBoxLayout(box)
        self.watch_recipe = QComboBox()
        self.watch_recipe.setAccessibleName("Receta de la carpeta vigilada")
        self.watch_recipe.addItems(list(self.recipes))
        if chosen:
            self.watch_recipe.setCurrentText(chosen[1])
        self.watch_recipe.activated.connect(lambda _: watching(self.app) and self.set_watch(watching(self.app)[0]))
        self.watch_folder = qtk.label("", "muted")
        self.watch_folder.setWordWrap(True)
        self.unwatch_btn = qtk.button("Dejar de vigilar", lambda: self.set_watch(""))
        inner.addWidget(note("Mientras la aplicación esté abierta, cada libro nuevo de la carpeta entra en la cola con esta receta. Lo que ya "
                             "hay no se toca, y lo que escriben las recetas nunca vuelve a entrar."))
        inner.addLayout(qtk.row(qtk.label("Receta:"), self.watch_recipe, qtk.button("Elegir carpeta…", self.pick_watch), self.unwatch_btn, 1))
        inner.addWidget(self.watch_folder)
        column.addWidget(box)
        box = QGroupBox("Horario")
        inner = QVBoxLayout(box)
        self.at = QTimeEdit(QTime(3, 0))
        self.at.setDisplayFormat("HH:mm")
        self.at.setAccessibleName("Hora de empezar")
        self.daily = QCheckBox("Cada día")
        self.daily.setChecked(self.queue.daily)
        self.clock = qtk.label("", "muted")
        self.clear_btn = qtk.button("Quitar horario", lambda: self.set_time(""))
        inner.addWidget(note("Empieza la cola sola a esa hora, con la aplicación abierta. Cada día repasa también lo terminado y solo reescribe lo "
                             "que haya cambiado. Con la aplicación cerrada, usa el Programador de tareas de Windows con la orden "
                             "«LightScriptor.exe receta»."))
        inner.addLayout(qtk.row(qtk.label("A las"), self.at, self.daily, qtk.button("Programar", lambda: self.set_time(
            self.at.time().toString("HH:mm"))), self.clear_btn, 1))
        inner.addWidget(self.clock)
        column.addWidget(box)
        column.addStretch(1)
        self.tell()

    def tell(self):
        chosen, when = watching(self.app), self.queue.when
        self.watch_folder.setText(f"Se vigila {chosen[0]}" if chosen else "No se vigila ninguna carpeta.")
        self.unwatch_btn.setEnabled(bool(chosen))
        self.clock.setText(f"Empezará el {when[8:10]}/{when[5:7]} a las {when[11:16]}{' y cada día a esa hora' if self.queue.daily else ''}."
                           if when else "Sin horario.")
        self.clear_btn.setEnabled(bool(when))

    def pick_watch(self):
        folder = filedialog.askdirectory(initialdir=self.app.settings.get("folder"))
        if not folder:
            return
        recipe = self.recipes[self.watch_recipe.currentText()]
        if self.app.watch and Path(self.app.watch) == Path(folder):
            messagebox.showwarning(TITLE, "Esa carpeta ya se vigila con «Vigilar una carpeta…»: déjala de vigilar allí o elige otra.", parent=self.win)
            return
        if "traducir" in recipe["stages"]:
            try:
                flow = flow_of(self.app, recipe)
            except convert.BookError as e:
                messagebox.showerror(TITLE, str(e), parent=self.win)
                return
            if not messagebox.askyesno(
                    TITLE, "Esta receta traduce: cada libro que llegue a la carpeta se enviará sin preguntar, hasta agotar los topes de la receta."
                           f"\n\n{flow.notice}\n\n¿Vigilarla?", parent=self.win, careful=True):
                return
            self.app.allow(flow)
        self.set_watch(folder)

    def set_watch(self, folder):
        watch(self.app, folder, self.watch_recipe.currentText() if folder else "")
        self.tell()

    def set_time(self, text):
        self.queue.schedule(text, self.daily.isChecked())
        self.tell()


def note(text):
    label = qtk.label(text, "muted")
    label.setWordWrap(True)
    return label
