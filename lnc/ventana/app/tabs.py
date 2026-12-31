"""Pestañas: varios libros en la misma ventana. Cada una lleva su propia App, con su sesión, su historial, su candado y su
proceso de trabajo; solo comparten los ajustes, la carpeta vigilada y LanguageTool, que van con la que está a la vista."""

import multiprocessing
import sys
import traceback
from pathlib import Path

from PySide6.QtCore import QRect, QTimer, Qt
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QStackedWidget, QTabBar, QVBoxLayout, QWidget
from lnc.qt import qtk
from lnc.qt.qtk import messagebox
from lnc.util import registro, sidefiles, updater
from lnc.util.sidefiles import APP_NAME
from lnc.ventana import tour
from lnc.ventana.series_check import book_lock_key

from .constants import LOG
from .core import App, Window
from .start import _check_chromium, _log_start, _self_check

EMPTY = "Sin libro"


class Page:
    """Una pestaña. path: el libro de la sesión anterior, que se abre la primera vez que se va a ella."""

    def __init__(self, app=None, path=""):
        self.app, self.path = app, path


class Shell(Window):
    """La ventana con sus pestañas. Con una sola no se ve la fila: es la ventana de siempre."""

    def __init__(self):
        super().__init__()
        self.pages, self.active, self.marked = [], None, []  # marked: lo apuntado por si se cierra sola
        central = QWidget()
        self.setCentralWidget(central)
        column = QVBoxLayout(central)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.bar = QTabBar()
        self.bar.setAccessibleName("Libros abiertos")
        self.bar.setExpanding(False)
        self.bar.setElideMode(Qt.TextElideMode.ElideMiddle)
        self.bar.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.bar.currentChanged.connect(lambda n: 0 <= n < len(self.pages) and self.select(self.pages[n]))
        plus = qtk.button("+", lambda: self.new(), "tabButton")
        plus.setToolTip("Nueva pestaña (Ctrl+T)")
        plus.setAccessibleName("Nueva pestaña")
        plus.setFixedSize(26, 24)
        self.strip = QWidget(objectName="topBar")
        line = QHBoxLayout(self.strip)
        line.setContentsMargins(10, 4, 10, 0)
        line.addWidget(self.bar, 0)
        line.addWidget(plus, 0)
        line.addStretch(1)
        self.strip.hide()
        column.addWidget(self.strip)
        self.stack = QStackedWidget()
        column.addWidget(self.stack, 1)
        for keys, action in (("Ctrl+T", self.new), ("Ctrl+W", lambda: self.close_page(self.active)),
                             ("Ctrl+Tab", lambda: self.step(1)), ("Ctrl+Shift+Tab", lambda: self.step(-1))):
            QShortcut(QKeySequence(keys), self, action)
        self.on_close = self.close_all
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.name_tabs)
        first = self.new()
        frame = first.root
        self.setWindowIcon(frame.windowIcon())
        self.setGeometry(self.first_geometry)
        self.setWindowState(Qt.WindowState.WindowMaximized)
        box = first.settings.get("window")  # como quedó al cerrar, si no ocupaba la pantalla
        if isinstance(box, list) and len(box) == 4 and all(type(n) is int and abs(n) < 20000 for n in box):
            screen = QGuiApplication.screenAt(QRect(*box).center())
            if screen and box[2] >= 400 and box[3] >= 300:  # el monitor donde estaba puede no estar ya
                self.setWindowState(Qt.WindowState.WindowNoState)
                self.setGeometry(QRect(*box).intersected(screen.availableGeometry()))

    @property
    def app(self):
        return self.active.app

    def new(self, path=""):
        """Otra pestaña, a la vista, con el libro path si se da."""
        page = Page(path=path)
        self.pages.append(page)
        self._tab(page, EMPTY)
        self.select(page)
        return page.app

    def _tab(self, page, name):
        n = self.bar.addTab(name)
        close = qtk.button("×", lambda: self.close_page(page), "tabButton")
        close.setToolTip("Cerrar la pestaña (Ctrl+W)")
        close.setAccessibleName(f"Cerrar {name}")
        close.setFixedSize(20, 20)
        close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.bar.setTabButton(n, QTabBar.ButtonPosition.RightSide, close)

    def _fill(self, page):
        if self.app_before is not None:
            self.app_before.save_settings()  # la nueva los lee del archivo
        window = Window()
        page.app = App(window, self)
        self.first_geometry = window.geometry()
        window.setWindowFlags(Qt.WindowType.Widget)  # era una ventana: ahora, una página de esta
        window.setWindowState(Qt.WindowState.WindowNoState)
        window.windowTitleChanged.connect(lambda _: self.name_tabs())
        self.stack.addWidget(window)

    def select(self, page):
        """Pasa a page. Con el editor de texto abierto no se llega aquí: su ventana es modal."""
        if page is self.active:
            return
        self.app_before = self.active.app if self.active else None
        if page.app is None:
            self._fill(page)
        if self.app_before is not None:
            self.app_before.rest()
        self.active = page
        self.stack.setCurrentWidget(page.app.root)
        self.bar.setCurrentIndex(self.pages.index(page))
        page.app.wake(self.app_before)
        self.name_tabs()
        path, page.path = page.path, ""
        if path:
            qtk.after(0, page.app.open_path, path)

    def step(self, delta):
        self.select(self.pages[(self.pages.index(self.active) + delta) % len(self.pages)])

    def reveal(self, path):
        """Pasa a la pestaña que tiene abierto el libro path. False si no hay ninguna."""
        key = book_lock_key(path)
        page = next((p for p in self.pages if p is not self.active
                     and (p.app.lock_key == key if p.app else p.path and book_lock_key(p.path) == key)), None)
        if page:
            self.select(page)
        return page is not None

    def name_tabs(self):
        """Nombre de cada pestaña y cómo va su trabajo, que sigue aunque no se vea."""
        for n, page in enumerate(self.pages):
            app, name = page.app, Path(page.path).name
            if app:
                name = app.pdf.name if app.pdf else EMPTY
                if page is not self.active and (app.done or app.held):
                    total = app.progress.maximum()
                    name = f"✓ {name}" if app.held else f"{100 * app.progress.value() // total} % · {name}" if total else f"… {name}"
            if self.bar.tabText(n) != name:
                self.bar.setTabText(n, name)
                self.bar.setTabToolTip(n, str(app.pdf) if app and app.pdf else page.path or EMPTY)
        self.strip.setVisible(len(self.pages) > 1)
        if len(self.pages) > 1 and not self.timer.isActive():
            self.timer.start(500)
        elif len(self.pages) < 2:
            self.timer.stop()
        opened = [str(page.app.pdf) if page.app and page.app.pdf else page.path for page in self.pages]
        if opened != self.marked:
            self.marked = opened
            sidefiles.mark_open([p for p in opened if p])
        if self.active and self.active.app:
            self.setWindowTitle(self.active.app.root.windowTitle() or APP_NAME)

    def _drop(self, page):
        """Quita una pestaña ya cerrada."""
        n = self.pages.index(page)
        self.pages.pop(n)
        self.bar.blockSignals(True)
        self.bar.removeTab(n)
        self.bar.blockSignals(False)

    def close_page(self, page):
        """Cierra una pestaña con lo que pregunte su libro. La última deja la ventana con el inicio."""
        if page.app is not None:
            self.select(page)  # a la vista: sus preguntas son de este libro
            if not page.app.close():
                return False
            self.stack.removeWidget(page.app.root)
        self._drop(page)
        if page is self.active:
            self.active = None
            if self.pages:
                last = page.app
                self.select(self.pages[max(0, min(self.bar.currentIndex(), len(self.pages) - 1))])
                self.active.app.wake(last)
            else:
                self.new()
        self.name_tabs()
        return True

    def close_all(self):
        """Al cerrar la ventana. Si un libro se queda (Cancelar en su pregunta), la ventana también, con los que faltan."""
        shown = self.active
        paths = [str(p.app.pdf) if p.app and p.app.pdf else p.path for p in self.pages]
        self.active.app.settings["tabs"] = [path for path in paths if path] if len(self.pages) > 1 else []
        full = self.windowState() & Qt.WindowState.WindowMaximized
        box = self.normalGeometry() if self.isMinimized() else self.geometry()
        self.active.app.settings["window"] = [] if full else [box.x(), box.y(), box.width(), box.height()]
        for page in [p for p in self.pages if p is not shown] + [shown]:
            if page.app is None:
                self._drop(page)
                continue
            self.select(page)
            if not page.app.close():
                self.name_tabs()
                return False
            if len(self.pages) > 1:
                self.stack.removeWidget(page.app.root)
                self._drop(page)
        self.timer.stop()
        sidefiles.mark_open([])
        return True

    def restore(self, paths):
        """Las pestañas de la sesión anterior: la primera se abre ya; las otras, al ir a ellas."""
        for path in paths[1:]:
            self.pages.append(Page(path=path))
            self.bar.blockSignals(True)
            self._tab(self.pages[-1], Path(path).name)
            self.bar.blockSignals(False)
        self.name_tabs()
        self.app.open_path(paths[0])


    def offer(self, paths):
        """Lo que estaba abierto cuando la aplicación se cerró sola. Se pregunta: si fue un libro el que la cerró, reabrirlo sin más
        sería no salir de ahí."""
        names = "\n".join(f"· {Path(p).name}" for p in paths[:8]) + (f"\n… y {len(paths) - 8} más" if len(paths) > 8 else "")
        if messagebox.askyesno("Recuperar la sesión", "La última vez la aplicación se cerró de forma inesperada. ¿Volver a abrir lo que había?"
                               f"\n\n{names}\n\nLas correcciones guardadas siguen junto a cada libro.", parent=self):
            self.restore(paths)


def main():
    """Arranca la ventana; lo llama main.py, en la raíz."""
    multiprocessing.freeze_support()  # en el .exe, el proceso de trabajo vuelve a lanzar el ejecutable
    sys.excepthook = lambda kind, value, tb: sidefiles.log_error("".join(traceback.format_exception(kind, value, tb)), tb)
    registro.setup(sidefiles.SETTINGS.parent)
    qtk.app()
    _log_start()
    if sys.argv[1:2] == ["--comprobar-chromium"]:  # /build-exe: que el .exe trae Chromium entero y dibuja una página
        sys.exit(_check_chromium(sys.argv[2] if len(sys.argv) > 2 else "chromium.txt"))
    if sys.argv[1:2] == ["--comprobar"]:  # el instalador, antes de dar por buena una actualización
        sys.exit(_self_check())
    failed = "--actualizacion-fallida" in sys.argv  # el instalador, tras volver a la versión de antes
    if failed:
        sys.argv.remove("--actualizacion-fallida")
    shell = Shell()
    window = shell.app
    shell.show()
    if len(sys.argv) > 1:  # PDF arrastrado sobre el .exe o "Abrir con…"
        qtk.after(200, window.open_path, sys.argv[1])
    elif lost := sidefiles.crashed_books():
        qtk.after(200, shell.offer, lost)
    elif window.settings.get("reopen_last"):  # Opciones → Inicio
        def there(key):
            found = window.settings.get(key)
            return [p for p in found if isinstance(p, str) and Path(p).exists()] if isinstance(found, list) else []
        last = there("tabs") or there("recent")[:1]
        if last:
            qtk.after(200, shell.restore, last)
    else:
        qtk.after(600, tour.first_time, window)
    if failed:
        LOG.error("La actualización falló: sigue la versión %s", updater.APP_VERSION)
        qtk.after(800, messagebox.showwarning, "Actualizaciones", "La actualización no se pudo completar y se ha dejado la versión que ya "
                  f"funcionaba (v{updater.APP_VERSION}). Tus libros y ajustes están como estaban.")
    qtk.after(4000, window.maybe_check_updates)  # una vez al día en el .exe; nunca frena el arranque
    sys.exit(qtk.app().exec())
