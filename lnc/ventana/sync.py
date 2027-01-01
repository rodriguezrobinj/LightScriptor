"""«Sincronización (WebDAV)…» y lo que la ventana hace sola: subir lo que cambió y avisar de lo que hay nuevo. Todo lo de la red va en
hilos; bajar algo encima de un libro lo pide siempre la persona."""
import logging
import queue
import shutil
import tempfile
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

import shiboken6
from PySide6.QtWidgets import QApplication, QCheckBox, QFileDialog, QFormLayout, QLineEdit, QTabWidget, QVBoxLayout, QWidget

from lnc.qt import qtk, theme
from lnc.qt.qtk import messagebox
from lnc.sesion import backups, projects, sync
from lnc.util import sidefiles
from lnc.ventana.projects import _errors
from lnc.util.system import disk_reason

LOG = logging.getLogger("sync")
TITLE = "Sincronización (WebDAV)"
RUN = {"thread": None}  # uno para todas las pestañas


def running():
    return bool(RUN["thread"] and RUN["thread"].is_alive())


def ask(win, work, done, *args):
    """work(*args) en un hilo; done(resultado, error) en la ventana, si sigue ahí."""
    out = queue.SimpleQueue()

    def go():
        try:
            out.put((work(*args), ""))
        except (OSError, ValueError, zipfile.BadZipFile) as e:
            out.put((None, disk_reason(e)))
        except Exception as e:  # un fallo del programa no deja la ventana esperando
            LOG.exception("Fallo en la sincronización")
            out.put((None, f"Algo falló: {type(e).__name__}. El detalle queda en el registro."))

    def look():
        if not shiboken6.isValid(win):
            return
        try:
            found = out.get_nowait()
        except queue.Empty:
            qtk.after(100, look)
            return
        done(*found)
    threading.Thread(target=go, daemon=True, name="webdav").start()
    look()


# Lo que hace sola
def key_of(app):
    """El libro abierto, si se sincroniza."""
    where = str(app.pdf.resolve()) if app.pdf and app.book else ""
    return next((k for k, b in sync.books().items() if b["source"] == where), None) if where else None


def pump():
    """Sube lo pendiente en un hilo que lo acaba aunque se cierre la ventana."""
    if running() or not sync.due():
        return

    def work():
        while keys := sync.due():
            for key in keys:
                sync.sync(key)
    RUN["thread"] = threading.Thread(target=work, name="sincronizar")
    RUN["thread"].start()


def changed(app):
    """El libro abierto cambió desde la última vez: a la cola."""
    state = app.backup_state()
    if state != app.sync_seen[0] and sync.account() and app.pdf:
        sync.touch(app.pdf)
    app.sync_seen = state, time.monotonic()


def beat(app):
    """Cada minuto: lo que falló y toca reintentar, y lo abierto, cada tanto como las copias."""
    if app.done or not sync.account():
        return
    if time.monotonic() - app.sync_seen[1] >= 60 * backups.clean(app.settings.get("backups"))["every"]:
        changed(app)
    pump()


def leave(app):
    if app.book and sync.account():
        changed(app)
        pump()


def opened(app):
    """Al abrir un libro que se sincroniza, mira si en otro equipo se siguió con él."""
    app.sync_seen = app.backup_state(), time.monotonic()
    key = sync.account() and key_of(app)
    if not key:
        return
    book = app.book

    def told(state, _):
        if app.book is not book or app.closed or state not in (sync.NEWER, sync.CONFLICT):
            return
        if state == sync.NEWER and not app.done and not QApplication.activeModalWidget() and messagebox.askyesno(
                TITLE, "En otro equipo se siguió con este libro. ¿Traer esa versión? Antes se guarda una copia de lo que hay aquí."):
            bring(app, key)
        else:
            app.status.setText(f"Sincronización: {sync.STATES[state][0].lower()}{sync.STATES[state][1:]}. Está en Publicación y proyectos.")
    ask(app.root, sync.sync, told, key)


def bring(app, key, version=None, panel=None):
    """Pone en el libro abierto la versión del servidor: la actual, o una anterior, que pasará a ser la nueva. panel: la ventana de
    sincronizar, si se pide desde ella."""
    if app.done or not app.save_review():
        return
    source, copy = app.pdf, Path(tempfile.mkdtemp(prefix="lnepub-nube-")) / "libro.lncproj"
    book = app.book

    def tell(text):
        if panel and shiboken6.isValid(panel.win):
            panel.wait(text)
        else:
            app.status.setText(text)
    tell("Bajando de la nube…")

    def got(name, why):
        if why or app.book is not book or app.done:
            shutil.rmtree(copy.parent, ignore_errors=True)
            tell(f"No se trajo nada: {why or 'el libro ya no está abierto'}")
            return
        tell("")
        app.release_book()
        app.run(_errors, (sync.adopt, source, name, copy, app.settings.get("backups"), bool(version)),
                lambda _: (shutil.rmtree(copy.parent, ignore_errors=True), app.open_path(str(source))), busy="Poniendo la versión de la nube…",
                partial=[copy.parent], parent=panel and panel.win)

    def work():
        now = sync.current(key)
        sync.download(key, copy, version or now)
        return now
    ask(app.root, work, got)


def _arrive(copy, folder, original, version, progress=None):
    """Un libro de la nube en un equipo que no lo tiene."""
    book = projects.unpack(copy, folder, original, progress)
    return sync.adopt(book, version)


def show(app):
    if app.raise_tool("sync_window"):
        return app.sync_window
    view = View(app)
    app.sync_window = view.win
    view.win.view = view
    view.win.show()
    return view.win


class View:
    def __init__(self, app):
        self.app = app
        self.win, column = app.dialog(TITLE)
        self.win.resize(*theme.DIALOG["m"])
        self.form, self.panel = QWidget(), QWidget()
        column.addWidget(self.form, 1)
        column.addWidget(self.panel, 1)
        self._account()
        self._books()
        self.status = qtk.label("", "muted")
        self.status.setWordWrap(True)
        column.addWidget(self.status)
        self.busy = False
        self.renew()
        self.beat()

    def _account(self):
        column = QVBoxLayout(self.form)
        column.setContentsMargins(0, 0, 0, 0)
        about = qtk.label("Sigue con un libro en otro equipo a través de una carpeta tuya: Nextcloud, ownCloud, un NAS o cualquier servidor "
                          "WebDAV. Solo se suben los libros que añadas. La contraseña se guarda en el almacén seguro del sistema.", "muted")
        about.setWordWrap(True)
        column.addWidget(about)
        fields = QFormLayout()
        self.url, self.user, self.password = QLineEdit(), QLineEdit(), QLineEdit()
        self.url.setPlaceholderText("https://nube.ejemplo.org/remote.php/dav/files/usuario")
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setToolTip("Mejor una contraseña de aplicación, que se puede anular sin cambiar la tuya.")
        for text, box in (("Dirección", self.url), ("Usuario", self.user), ("Contraseña", self.password)):
            box.setAccessibleName(text)
            fields.addRow(text, box)
        column.addLayout(fields)
        self.original = QCheckBox("Subir también el libro original")
        self.original.setToolTip("Sin él, en un equipo nuevo hay que tener el archivo original. Con él, una copia completa queda en tu servidor.")
        column.addWidget(self.original)
        self.connect_btn = qtk.button("Conectar", self.connect, "primary")
        self.password.returnPressed.connect(self.connect)
        column.addLayout(qtk.row(1, self.connect_btn))
        column.addStretch(1)

    def _books(self):
        column = QVBoxLayout(self.panel)
        column.setContentsMargins(0, 0, 0, 0)
        self.who = qtk.label("")
        column.addLayout(qtk.row(self.who, 1, qtk.button("Desconectar…", self.disconnect)))
        self.tabs = QTabWidget()
        column.addWidget(self.tabs, 1)
        page = QWidget()
        inside = QVBoxLayout(page)
        self.mine = qtk.RowList(("title", "state"), {"title": "Libro", "state": "Estado"}, {"state": 290})
        self.mine.setAccessibleName("Libros que se sincronizan")
        self.mine.selected.connect(self.enable)
        self.mine.double_clicked.connect(lambda _: self.open())
        inside.addWidget(self.mine, 1)
        self.add_btn = qtk.button("Añadir el libro abierto", self.add)
        self.now_btn = qtk.button("Sincronizar ahora", self.now)
        self.drop_btn = qtk.button("Dejar de sincronizar", self.drop)
        self.drop_btn.setToolTip("No borra nada, ni aquí ni en el servidor.")
        inside.addLayout(qtk.row(self.add_btn, self.now_btn, self.drop_btn, 1))
        self.here_btn = qtk.button("Vale lo de aquí", self.here)
        self.there_btn = qtk.button("Traer lo de la nube", self.there)
        self.old_btn = qtk.button("Versiones anteriores…", self.history)
        self.open_btn = qtk.button("Abrir libro", self.open)
        inside.addLayout(qtk.row(self.open_btn, self.here_btn, self.there_btn, self.old_btn, 1))
        self.tabs.addTab(page, "En este equipo")
        page = QWidget()
        inside = QVBoxLayout(page)
        self.cloud = qtk.RowList(("title", "at", "original"), {"title": "Libro", "at": "Subido", "original": "Original"}, {"at": 150, "original": 90})
        self.cloud.setAccessibleName("Libros en la nube")
        self.cloud.selected.connect(self.enable)
        inside.addWidget(self.cloud, 1)
        self.fetch_btn = qtk.button("Traer a este equipo…", self.fetch)
        inside.addLayout(qtk.row(qtk.button("Actualizar", self.look), 1, self.fetch_btn))
        self.tabs.addTab(page, "En la nube")
        self.tabs.currentChanged.connect(lambda n: n == 1 and self.look())
        self.remote = {}

    # Cuenta
    def connect(self):
        if self.busy:
            return
        self.wait("Comprobando la carpeta…")
        ask(self.win, sync.connect, self.connected, self.url.text(), self.user.text().strip(), self.password.text(), self.original.isChecked())

    def connected(self, _, why):
        self.wait("")
        if why:
            messagebox.showerror(TITLE, why, parent=self.win)
            return
        self.password.clear()
        self.app.sync_seen = self.app.backup_state(), time.monotonic()
        self.renew()

    def disconnect(self):
        if self.busy or running():
            self.status.setText("Espera a que acabe lo que se está subiendo.")
        elif messagebox.askyesno(TITLE, "Se olvidan la cuenta y la contraseña en este equipo. Tus libros se quedan como están, aquí y en el "
                                 "servidor.", parent=self.win):
            sync.disconnect()
            self.renew()

    # Libros
    def picked(self):
        return next(iter(self.mine.selection()), None)

    def add(self):
        if self.app.book and self.app.save_review():
            try:
                key = sync.track(self.app.pdf, self.app.book.title)
            except OSError as e:
                messagebox.showerror(TITLE, f"No se pudo leer el libro: {disk_reason(e)}", parent=self.win)
                return
            self.renew()
            self.mine.selection_set(key)
            self.now()

    def now(self):
        key = self.picked()
        if key and not self.busy:
            if key == key_of(self.app):
                self.app.save_review()
            self.wait("Sincronizando…")
            ask(self.win, sync.sync, self.synced, key)

    def here(self):
        key = self.picked()
        if key and not self.busy and messagebox.askyesno(TITLE, "La versión de este equipo pasa a ser la actual. La del otro equipo se queda "
                                                         "entre las versiones anteriores.", parent=self.win):
            self.app.save_review()
            self.wait("Subiendo…")
            ask(self.win, sync.sync, self.synced, key, None, True)

    def synced(self, _, why):
        self.wait(why)
        self.renew()

    def there(self):
        if self.picked() and not self.busy and messagebox.askyesno(
                TITLE, "Se cambia lo de este equipo por lo de la nube. Antes se guarda una copia, en «Copias automáticas…».", parent=self.win):
            bring(self.app, self.picked(), panel=self)

    def drop(self):
        if self.picked() and not self.busy:
            sync.untrack(self.picked())
            self.renew()

    def open(self):
        if (book := sync.books().get(self.picked())) and not self.app.done:
            self.app.open_path(book["source"])

    def history(self):
        key = self.picked()
        if key and not self.busy:
            self.wait("Mirando las versiones…")
            ask(self.win, sync.versions, lambda found, why: (self.wait(why), found and self.choose_version(key, found)), key)

    def choose_version(self, key, found):
        win, column = self.app.dialog("Versiones anteriores", modal=True, parent=self.win)
        table = qtk.RowList(("title", "size"), {"title": "Subida", "size": "Tamaño"}, {"size": 100})
        table.setAccessibleName("Versiones en la nube")
        for item in found:
            stamp = datetime.strptime(item.name[:15] + "+0000", "%Y%m%d-%H%M%S%z").astimezone()
            table.insert("", "end", item.name, (f"{stamp:%d/%m/%Y %H:%M}", sidefiles.file_size(item.size)))
        table.selection_set(found[0].name)
        column.addWidget(table, 1)
        column.addWidget(qtk.label("La que elijas pasa a ser la actual. Ninguna se borra.", "muted"))

        def go():
            chosen = next(iter(table.selection()), None)
            win.close()
            if chosen:
                bring(self.app, key, chosen, self)
        column.addLayout(qtk.row(1, qtk.button("Cancelar", win.close), qtk.button("Volver a esta versión", go, "primary")))
        win.resize(*theme.DIALOG["s"])
        win.show()

    # La nube
    def look(self):
        if self.busy:
            return
        self.wait("Mirando la nube…")
        ask(self.win, sync.remote_books, self.seen)

    def seen(self, found, why):
        self.wait(why)
        self.remote = dict(found or [])
        self.cloud.delete(*self.cloud.get_children())
        for key, facts in self.remote.items():
            at = facts.get("at")
            self.cloud.insert("", "end", key, (str(facts.get("title") or facts.get("name") or "Sin título"),
                                               f"{datetime.fromtimestamp(at):%d/%m/%Y %H:%M}" if type(at) is int and 0 < at < 2 ** 33 else "",
                                               "Sí" if facts.get("original") else "No"))
        if not why and not self.remote:
            self.status.setText("Todavía no hay libros en la nube.")
        self.enable()

    def fetch(self):
        key = next(iter(self.cloud.selection()), None)
        if not key or self.busy or self.app.done:
            return
        original = None
        if not self.remote[key].get("original"):
            original, _ = QFileDialog.getOpenFileName(self.win, f"Elige el original: {self.remote[key].get('name', '')}", self.app.settings.get("folder") or "")
            if not original:
                return
        folder = QFileDialog.getExistingDirectory(self.win, "Elige dónde crear la carpeta del libro", str(Path(original).parent) if original else
                                                  self.app.settings.get("folder") or "")
        if not folder:
            return
        copy = Path(tempfile.mkdtemp(prefix="lnepub-nube-")) / "libro.lncproj"
        self.wait("Bajando…")

        def got(version, why):
            self.wait(why)
            if version and not self.app.done:
                self.app.run(_errors, (_arrive, copy, folder, original, version),
                             lambda path: (shutil.rmtree(copy.parent, ignore_errors=True), self.app.open_path(path)), busy="Preparando el libro…",
                             partial=[copy.parent], parent=self.win)
        ask(self.win, sync.download, got, key, copy)

    # Lo que se ve
    def wait(self, text):
        """Mientras se habla con el servidor no se piden dos cosas; al acabar, text es lo que falló o nada."""
        self.busy = text.endswith("…")
        self.status.setText(text)
        self.connect_btn.setEnabled(not self.busy)
        self.enable()

    def renew(self):
        known = sync.account()
        self.form.setVisible(not known)
        self.panel.setVisible(bool(known))
        if known:
            self.who.setText(f"{known['user']} · {known['url'].partition('://')[2].partition('/')[0]}" + (" · con originales" if known["original"] else ""))
        books, chosen = sync.books() if known else {}, self.picked()
        shown = {k: (b.get("title") or Path(b["source"]).stem, sync.STATES.get(b.get("state"), "") + (f": {b['why']}" if b.get("why") else ""))
                 for k, b in books.items()}
        if shown != getattr(self, "shown", None):
            self.shown = shown
            self.mine.delete(*self.mine.get_children())
            for key, values in shown.items():
                self.mine.insert("", "end", key, values)
                self.mine.tip(key, "title", books[key]["source"])
            if chosen in shown or shown:
                self.mine.selection_set(chosen if chosen in shown else next(iter(shown)))
        self.enable()

    def enable(self):
        key, free = self.picked(), not self.busy
        here, state = key_of(self.app), sync.books().get(key, {}).get("state")
        self.add_btn.setEnabled(bool(self.app.book and not here and free))
        for button in (self.now_btn, self.drop_btn):
            button.setEnabled(bool(key and free))
        self.open_btn.setEnabled(bool(key and key != here))
        for button in (self.there_btn, self.old_btn):
            button.setEnabled(bool(key and key == here and free))
            button.setToolTip("" if key == here else "Abre antes el libro.")
        self.here_btn.setEnabled(bool(key and free and state == sync.CONFLICT))
        self.fetch_btn.setEnabled(bool(free and self.cloud.selection()))

    def beat(self):
        """Lo que se sube solo también cambia la lista."""
        if shiboken6.isValid(self.win):
            if self.win.isVisible() and not self.busy:
                self.renew()
            qtk.after(1500, self.beat)
