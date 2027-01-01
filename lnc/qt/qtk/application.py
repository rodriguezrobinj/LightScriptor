"""Inicio de Qt, temporizadores, registro de acciones y diálogos."""
import os
from pathlib import Path
import sys
import time

from PySide6.QtCore import QEvent, QLibraryInfo, QObject, QTimer, QTranslator, Qt
from PySide6.QtGui import QFont, QPixmap, QTextOption
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QDialog, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
    QMessageBox, QPlainTextEdit, QPushButton, QSizePolicy, QTabBar, QWidget,
)

from lnc.util import registro


class _Spanish(QTranslator):
    """La traducción de Qt, con las teclas como las nombra la app: «Ctrl+Mayús+Z», no «Control+Mayúsculas+Z»."""
    KEYS = {"Ctrl": "Ctrl", "Shift": "Mayús"}

    def translate(self, context, text, *rest):
        key = self.KEYS.get(text) if context == "QShortcut" else None
        return key or super().translate(context, text, *rest)


def app():
    """La QApplication única: la crea la primera ventana o la primera prueba."""
    if QApplication.instance():
        return QApplication.instance()
    from lnc.editor import webview
    webview.prepare()  # Chromium (la vista previa del EPUB) pide su esquema y OpenGL compartido antes que nada
    # Cada evento de Qt que llega a Python espera el turno del intérprete. Con otro hilo calculando (el informe de
    # calidad, la ortografía), Windows alarga los 5 ms de serie hasta 15 por evento, y pintar una lista paraba la
    # ventana más de 3 s. Por debajo de 1 ms no espera: el informe tarda algo más y la ventana responde
    sys.setswitchinterval(0.0005)
    qt = QApplication([])
    # Lo que escribe Qt («OK» y «Cancel» al pedir un nombre, «Copy» y «Paste» con el botón derecho), en español
    spanish = _Spanish(qt)
    if spanish.load("qtbase_es", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        qt.installTranslator(spanish)
    return qt


class ActionLog(QObject):
    """Apunta en el registro (registro.note_action) lo que hace quien usa la app: el botón, la opción del menú, la
    pestaña o la fila que pulsa, los atajos de teclado y las ventanas que se abren. Lo que escribe no: solo las
    teclas con Ctrl o Alt y las F. Así un fallo o una congelación dicen tras qué pasaron. Un atajo de menú no llega
    como KeyPress (Qt lo resuelve antes, en ShortcutOverride) y lo que el widget no acepta sube a sus padres: la misma
    acción seguida se apunta una vez."""
    KINDS = (QEvent.Type.MouseButtonRelease, QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride, QEvent.Type.Show)
    last = ("", 0.0)

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind not in self.KINDS or not isinstance(obj, QWidget):  # lo demás (mover el ratón, pintar), sin coste
            return False
        try:
            text = self.describe(obj, event, kind)
        except Exception:  # apuntar nunca rompe el clic
            text = None
        if text:
            import time
            now = time.monotonic()
            if text != self.last[0] or now - self.last[1] > 0.5:
                registro.note_action(text)
            self.last = (text, now)
        return False

    @staticmethod
    def describe(obj, event, kind):
        if kind == QEvent.Type.Show:
            return f"Abre «{obj.windowTitle()}»" if obj.isWindow() and obj.windowTitle() else None
        window = obj.window().windowTitle()
        where = f" ({window})" if window else ""
        if kind in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride):
            mods = event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
            key = event.key()
            if event.isAutoRepeat() or not (mods or Qt.Key.Key_F1 <= key <= Qt.Key.Key_F12 or key == Qt.Key.Key_Escape):
                return None
            from PySide6.QtGui import QKeySequence
            return f"Tecla {QKeySequence(event.keyCombination()).toString()}{where}"
        if event.button() != Qt.MouseButton.LeftButton and event.button() != Qt.MouseButton.RightButton:
            return None
        side = " (derecho)" if event.button() == Qt.MouseButton.RightButton else ""
        from PySide6.QtWidgets import QAbstractButton, QMenu
        if isinstance(obj, QMenu):
            action = obj.actionAt(event.position().toPoint())
            return f"Menú «{action.text().replace('&', '')}»{where}" if action and action.text() else None
        if isinstance(obj, QAbstractButton):
            # un botón solo con icono salía «Clic «»» en el registro: sin pista de qué se pulsó
            name = (obj.text().replace("&", "").strip() or obj.toolTip().split("\n")[0] or obj.accessibleName()
                    or obj.objectName() or type(obj).__name__)
            state = (" → no" if obj.isChecked() else " → sí") if obj.isCheckable() else ""  # cambia tras soltar
            return f"Clic{side} «{name}»{state}{where}"
        if isinstance(obj, QTabBar):
            tab = obj.tabAt(event.position().toPoint())
            return f"Pestaña «{obj.tabText(tab)}»{where}" if tab >= 0 else None
        view = obj.parent() if obj.objectName() == "qt_scrollarea_viewport" else None
        if isinstance(view, QAbstractItemView):
            index = view.indexAt(event.position().toPoint())
            return f"Clic{side} en la fila {index.row()} de {type(view).__name__}{where}" if index.isValid() else None
        return None


def log_actions():
    """Instala ActionLog en toda la app (una vez)."""
    if getattr(log_actions, "done", None) is None:
        log_actions.done = ActionLog()
        app().installEventFilter(log_actions.done)


_timers = set()  # referencias: un QTimer sin dueño que se recoge no dispara


BEAT_MS, LATE = 15, 0.04  # cada cuánto late la ventana mientras trabaja un hilo, y con qué retraso (s) está ocupada


class Dropped(Exception):
    """El trabajo de un hilo ya no hace falta (Pace.dropped)."""


class Pace:
    """El paso de un hilo de cálculo largo, que la llama a menudo: se para mientras la ventana está ocupada. Si no, cada llamada a Qt
    suelta el GIL, lo toma el hilo, y abrir el editor o deshacer tardaba el doble. Se crea en el hilo de la ventana; done la acaba."""
    alive = set()  # hasta que la ventana para su reloj: si la suelta el hilo al acabar, Qt lo destruye fuera de su hilo y se cierra la app

    def __init__(self):
        self.dropped = self.done = False
        self.last = time.perf_counter()
        self.timer = QTimer()
        self.timer.timeout.connect(self.beat)
        self.timer.start(BEAT_MS)
        self.alive.add(self)

    def beat(self):
        self.last = time.perf_counter()
        if self.done:
            self.timer.stop()
            self.alive.discard(self)

    def __call__(self):
        while not self.dropped and time.perf_counter() - self.last > LATE:
            time.sleep(0.01)
        if self.dropped:
            raise Dropped


def after(ms, fn, *args):
    """root.after de Tk: fn(*args) una vez dentro de ms milisegundos. Devuelve el temporizador."""
    timer = QTimer()
    timer.setSingleShot(True)

    def fire():
        _timers.discard(timer)
        fn(*args)

    timer.timeout.connect(fire)
    _timers.add(timer)
    timer.start(ms)
    return timer


def cancel(timer):
    timer.stop()
    _timers.discard(timer)


def pump():
    """root.update de Tk: procesa lo pendiente (pintar, temporizadores vencidos, señales en cola)."""
    app().processEvents()


def filters(filetypes):
    """[("PDF", "*.pdf")] de Tk -> "PDF (*.pdf)" de QFileDialog."""
    return ";;".join(f"{name} ({pattern})" for name, pattern in filetypes)


class _MessageBox:
    """tkinter.messagebox sobre QMessageBox, con los botones en español."""

    @staticmethod
    def _show(icon, title, message, buttons, parent, first=None):
        box = QMessageBox(icon, title, message, parent=parent or QApplication.activeWindow())
        answers = {}
        for answer, text, role in buttons:
            answers[box.addButton(text, role)] = answer
        if first is not None:
            box.setDefaultButton(list(answers)[first])
        box.exec()
        return answers.get(box.clickedButton())

    def showinfo(self, title, message, parent=None):
        self._show(QMessageBox.Icon.Information, title, message, [(None, "Aceptar", QMessageBox.ButtonRole.AcceptRole)],
                   parent)

    def showwarning(self, title, message, parent=None):
        self._show(QMessageBox.Icon.Warning, title, message, [(None, "Aceptar", QMessageBox.ButtonRole.AcceptRole)],
                   parent)

    def showerror(self, title, message, parent=None):
        self._show(QMessageBox.Icon.Critical, title, message, [(None, "Aceptar", QMessageBox.ButtonRole.AcceptRole)],
                   parent)

    def askyesno(self, title, message, parent=None, careful=False):
        """careful: Intro contesta «No»; para lo que no se debe aceptar sin leer."""
        return self._show(QMessageBox.Icon.Question, title, message,
                          [(True, "Sí", QMessageBox.ButtonRole.YesRole), (False, "No", QMessageBox.ButtonRole.NoRole)],
                          parent, 1 if careful else None) is True

    def askyesnocancel(self, title, message, parent=None):
        return self._show(QMessageBox.Icon.Question, title, message,
                          [(True, "Sí", QMessageBox.ButtonRole.YesRole), (False, "No", QMessageBox.ButtonRole.NoRole),
                           (None, "Cancelar", QMessageBox.ButtonRole.RejectRole)], parent)


class _FileDialog:
    """tkinter.filedialog sobre QFileDialog: "" o () al cancelar, como Tk. El diálogo de Windows no deja latir a la
    ventana: registro.waiting() para que no salga en el registro como congelada."""

    @staticmethod
    def askopenfilename(filetypes=(), initialdir=None, title="Abrir", parent=None):
        with registro.waiting():
            return QFileDialog.getOpenFileName(parent or QApplication.activeWindow(), title, initialdir or "",
                                               filters(filetypes))[0]

    @staticmethod
    def askopenfilenames(filetypes=(), initialdir=None, title="Abrir", parent=None):
        with registro.waiting():
            return tuple(QFileDialog.getOpenFileNames(parent or QApplication.activeWindow(), title, initialdir or "",
                                                      filters(filetypes))[0])

    @staticmethod
    def asksaveasfilename(defaultextension="", filetypes=(), initialdir=None, initialfile="", title="Guardar como",
                          parent=None):
        start = os.path.join(initialdir or "", initialfile or "")
        with registro.waiting():
            path = QFileDialog.getSaveFileName(parent or QApplication.activeWindow(), title, start,
                                               filters(filetypes))[0]
        if path and defaultextension and not os.path.splitext(path)[1]:
            path += defaultextension
        return path

    @staticmethod
    def askdirectory(initialdir=None, title="Elegir carpeta", parent=None):
        with registro.waiting():
            return QFileDialog.getExistingDirectory(parent or QApplication.activeWindow(), title, initialdir or "")


messagebox, filedialog = _MessageBox(), _FileDialog()


# Barra de título propia (Windows). La de Windows 10 solo sabe ser negra o blanca: no casaba con el gris del tema
CAPTION = 32  # alto de la barra, en píxeles lógicos
_HT = {"caption": 2, "top": 12, "topleft": 13, "topright": 14}  # respuestas a WM_NCHITTEST


class Caption(QWidget):
    """Icono, título y minimizar, maximizar y cerrar con los colores del tema, encima de la ventana. El marco sigue
    siendo de Windows (caption_event): arrastrar, ajustar a los bordes, doble clic, el menú del sistema, la sombra
    y los bordes para cambiar el tamaño son los suyos."""

    def __init__(self, window):
        super().__init__(window)
        self.setObjectName("caption")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.window_ = window
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 0, 0, 0)
        row.setSpacing(8)
        self.icon = QLabel()
        self.title = QLabel(window.windowTitle(), objectName="captionTitle")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)  # largo: se recorta
        row.addWidget(self.icon)
        row.addWidget(self.title, 1)
        flags = window.windowFlags()
        self.buttons = {}
        for name, glyph, tip, action, shown in (
                ("dock", "\ue718", "Acoplar a la ventana principal", lambda: window.dock_action(),
                 getattr(window, "dock_action", None)),
                ("min", "", "Minimizar", window.showMinimized, flags & Qt.WindowType.WindowMinimizeButtonHint),
                ("max", "", "Maximizar", self.toggle, flags & Qt.WindowType.WindowMaximizeButtonHint),
                ("close", "", "Cerrar", window.close, True)):
            button = QPushButton(glyph, objectName="captionClose" if name == "close" else "captionButton")
            button.setFont(QFont("Segoe MDL2 Assets", 8))  # los glifos de Windows 10 y 11
            button.setFixedSize(46, CAPTION)
            button.setToolTip(tip)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.clicked.connect(action)
            row.addWidget(button)
            # después de addWidget: sin padre aún, Windows abría cada botón un instante como ventana suelta
            button.setVisible(bool(shown))
            self.buttons[name] = button
        window.windowTitleChanged.connect(self.title.setText)
        window.windowIconChanged.connect(self.set_icon)
        self.set_icon(window.windowIcon())
        window.installEventFilter(self)
        margins = window.contentsMargins()
        window.setContentsMargins(margins.left(), margins.top() + CAPTION, margins.right(), margins.bottom())
        self.setGeometry(0, 0, window.width(), CAPTION)
        self.sync_frame()
        self.raise_()
        self.show()  # creada al mostrarse la ventana: un hijo nuevo de una ventana visible nace oculto

    def sync_frame(self):
        """Borde superior de 1 px mientras la ventana no esté maximizada ni a pantalla completa: WM_NCCALCSIZE quita
        la barra de Windows y con ella su borde de arriba, dejando solo los otros tres."""
        framed = not (self.window_.isMaximized() or self.window_.isFullScreen())
        if self.property("framed") != framed:
            self.setProperty("framed", framed)
            self.style().unpolish(self)
            self.style().polish(self)
        top = 1 if framed else 0
        self.layout().setContentsMargins(10, top, 0, 0)
        for button in self.buttons.values():
            button.setFixedSize(46, CAPTION - top)

    def set_icon(self, icon):
        self.icon.setPixmap(icon.pixmap(16, 16) if not icon.isNull() else QPixmap())

    def toggle(self):
        self.window_.showNormal() if self.window_.isMaximized() else self.window_.showMaximized()

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Type.Resize:
            self.setGeometry(0, 0, obj.width(), CAPTION)
            self.sync_frame()
            self.raise_()
        elif kind == QEvent.Type.WindowStateChange:
            full = obj.isFullScreen()
            if full != self.isHidden():  # a pantalla completa, sin barra ni su sitio
                margins = obj.contentsMargins()
                obj.setContentsMargins(margins.left(), margins.top() + (-CAPTION if full else CAPTION),
                                       margins.right(), margins.bottom())
                self.setVisible(not full)
            maximized = obj.isMaximized()
            action = "Restaurar" if maximized else "Maximizar"
            self.buttons["max"].setText("" if maximized else "")
            self.buttons["max"].setToolTip(action)
            self.buttons["max"].setAccessibleName(action)
            self.sync_frame()
        elif kind == QEvent.Type.ActivationChange:  # inactiva, el título en gris, como Windows
            self.title.setEnabled(obj.isActiveWindow())
        return False


def caption_event(window, kind, message):
    """nativeEvent de una ventana con Caption: (atendido, resultado). Quita la barra de Windows (WM_NCCALCSIZE) sin
    quitar el marco, y dice a Windows qué es la barra propia y el borde de arriba (WM_NCHITTEST)."""
    caption = getattr(window, "caption", None)
    if kind != b"windows_generic_MSG" or caption is None:
        return False, 0
    import ctypes
    from ctypes import wintypes
    msg = wintypes.MSG.from_address(int(message))
    user32 = ctypes.windll.user32
    if msg.message == 0x0083:  # WM_NCCALCSIZE: el área de la ventana menos los bordes, sin barra
        # También sin wParam (lParam es entonces el RECT): sin atenderlo, Windows calculaba su marco con barra de
        # título y la dibujaba encima de la propia (una barra fantasma). A pantalla completa, todo es ventana
        if window.isFullScreen():
            return True, 0
        dpi = user32.GetDpiForWindow(msg.hWnd)
        pad = user32.GetSystemMetricsForDpi(92, dpi)  # SM_CXPADDEDBORDER
        side, foot = user32.GetSystemMetricsForDpi(32, dpi) + pad, user32.GetSystemMetricsForDpi(33, dpi) + pad
        rect = ctypes.cast(msg.lParam, ctypes.POINTER(wintypes.RECT)).contents  # el RECT o NCCALCSIZE_PARAMS.rgrc[0]
        rect.left += side
        rect.right -= side
        rect.bottom -= foot
        # Maximizada, Windows la saca un borde de la pantalla también por arriba. Lo dice Windows (IsZoomed), no
        # Qt: al arrastrarla desde maximizada, Qt aún la creía maximizada, quedaba un borde arriba fuera del área de
        # la ventana y Windows dibujaba en él su barra con sus botones (la barra fantasma)
        if user32.IsZoomed(msg.hWnd):
            rect.top += foot
        return True, 0
    if msg.message == 0x0084:  # WM_NCHITTEST
        from PySide6.QtGui import QCursor
        pos = window.mapFromGlobal(QCursor.pos())
        if not window.isMaximized() and pos.y() < 5 and window.minimumSize() != window.maximumSize():
            return True, _HT["topleft" if pos.x() < 16 else "topright" if pos.x() > window.width() - 16 else "top"]
        if 0 <= pos.y() < CAPTION and not isinstance(caption.childAt(caption.mapFrom(window, pos)), QPushButton):
            return True, _HT["caption"]
    return False, 0


def use_caption(window):
    """Pone la barra propia a window (en Windows; sin pantalla, en las pruebas, sigue la del sistema)."""
    if window.isWindow() and QApplication.platformName() == "windows" and getattr(window, "caption", None) is None:
        window.caption = Caption(window)
        if window.testAttribute(Qt.WidgetAttribute.WA_WState_Created):
            # Un diálogo ya creado tiene el marco calculado con la barra de Windows: se veían las dos. FRAMECHANGED
            # hace que Windows lo vuelva a pedir (WM_NCCALCSIZE, caption_event) sin moverlo ni cambiar su tamaño
            import ctypes
            ctypes.windll.user32.SetWindowPos(int(window.winId()), 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)


def drop_caption(window):
    """Quita la barra propia: la ventana pasa a ser una pieza de otra (un panel). Al volver a ser ventana sale otra."""
    caption, window.caption = getattr(window, "caption", None), None
    if caption is not None:
        window.removeEventFilter(caption)
        margins = window.contentsMargins()
        window.setContentsMargins(margins.left(), max(0, margins.top() - CAPTION), margins.right(), margins.bottom())
        caption.hide()
        caption.deleteLater()


def ask_line(parent, title, label, text):
    """Una línea de texto pedida al usuario, o None si cancela."""
    value, ok = QInputDialog.getText(parent, title, label, text=text)
    return value if ok else None


def ask_text(parent, title, label, text=""):
    """Texto de varias líneas pedido al usuario, o None si cancela. Al llegar al borde sigue en la línea de abajo:
    QInputDialog.getMultiLineText no parte las líneas y lo largo se iba de lado con una barra horizontal."""
    dialog = QInputDialog(parent)
    dialog.setWindowTitle(title)
    dialog.setLabelText(label)
    dialog.setOption(QInputDialog.InputDialogOption.UsePlainTextEditForTextInput)
    dialog.setTextValue(text)
    edit = dialog.findChild(QPlainTextEdit)
    edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
    edit.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)  # también una palabra sin espacios
    dialog.resize(max(dialog.sizeHint().width(), 440), 260)
    return dialog.textValue() if dialog.exec() == QDialog.DialogCode.Accepted else None


def confirm_name(chosen, final, parent=None):
    """El diálogo de guardar solo pregunta antes de pisar el nombre elegido; si luego cambia (la extensión o el
    .kepub.epub del Kobo se añaden después), un archivo con el nombre final se reemplaza solo si el usuario quiere."""
    return (os.path.normcase(chosen) == os.path.normcase(final) or not Path(final).exists()
            or messagebox.askyesno("Reemplazar", f"Ya existe «{Path(final).name}».\n\n¿Reemplazarlo?", parent=parent))


class Dialog(QDialog):
    """QDialog que pregunta a on_reject antes de cerrarse con Esc o con la X de la ventana, y que al
    abrirse cabe en la pantalla (con el zoom de Windows a 125 % en 1366x768 solo quedan 1093x582). Quien lo usa no lo
    estira, salvo que tenga botón de maximizar («Editar texto…»); la aplicación sí, con resize."""
    fixed = False
    on_reject = None
    caption = None
    closing = asked = False  # dentro de closeEvent; on_reject pidió cerrar ahí dentro

    def close(self):
        if self.closing:  # Qt no cierra dos veces a la vez: lo acepta closeEvent (la ✕ pedía un segundo clic)
            self.asked = True
            return True
        return super().close()

    def closeEvent(self, event):
        self.closing, self.asked = True, False
        try:
            super().closeEvent(event)  # reject() -> on_reject
        finally:
            self.closing = False
        if self.asked:
            event.accept()

    def nativeEvent(self, kind, message):
        handled, result = caption_event(self, kind, message)
        return (handled, result) if handled else super().nativeEvent(kind, message)

    def resize(self, *size):
        self.setFixedSize(*size) if self.fixed else super().resize(*size)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.fixed and self.size() != self.maximumSize():  # Win+flecha: Windows le suma sus bordes invisibles (14 px)
            QTimer.singleShot(0, self, lambda: self.fixed and QDialog.resize(self, self.maximumSize()))

    def event(self, event):
        done = super().event(event)
        if self.fixed and event.type() == QEvent.Type.LayoutRequest and self.layout():
            size = self.maximumSize().expandedTo(self.layout().totalMinimumSize())  # un aviso que aparece dentro no se corta
            if size != self.maximumSize():
                self.resize(size)
        return done

    def hideEvent(self, event):
        super().hideEvent(event)
        if self.fixed:  # se mide otra vez al enseñarlo, o lo ajusta el panel donde se acopla
            self.fixed = False
            self.setMinimumSize(0, 0)
            self.setMaximumSize(16777215, 16777215)  # el de Qt: sin tope

    def showEvent(self, event):
        # Tamaño automático (sin resize() propio): Qt lo midió sin la barra. Al ponerla, la ventana solo crecía hasta su
        # mínimo, que cuenta una línea por texto, y a los de varias se les cortaba el final
        measured = self.caption is None and not self.testAttribute(Qt.WidgetAttribute.WA_Resized)
        height = self.height()
        use_caption(self)  # barra de título del tema, con los botones que tenga la ventana
        if measured and self.caption:
            self.resize(self.width(), height + CAPTION)
            self.setAttribute(Qt.WidgetAttribute.WA_Resized, False)  # sigue siendo automático si se vuelve a mostrar
        if self.layout():  # con el alto de la barra ya sumado: si no, se medía sin ella y luego crecía 32 px
            self.layout().activate()
        super().showEvent(event)
        if not self.isWindow():  # acoplada: su sitio lo pone el panel
            return
        if self.windowState() & Qt.WindowState.WindowMaximized:  # moverla la sacaría de maximizada
            return
        area = self.screen().availableGeometry()
        frame = self.frameGeometry().size() - self.size()  # barra de título y bordes
        width = max(self.minimumWidth(), min(self.width(), area.width() - frame.width()))
        height = max(self.minimumHeight(), min(self.height(), area.height() - frame.height()))
        if (width, height) != (self.width(), self.height()):
            self.resize(width, height)
        box = self.frameGeometry()
        # Si aun así no cabe, que se vea el principio: la barra de título y la esquina izquierda
        x = max(area.x(), min(box.x(), area.right() - box.width() + 1))
        y = max(area.y(), min(box.y(), area.bottom() - box.height() + 1))
        if (x, y) != (box.x(), box.y()):
            self.move(x, y)
        if not self.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint:
            self.fixed = True
            self.setFixedSize(self.size())

    def reject(self):
        if self.on_reject:
            self.on_reject()
        else:
            super().reject()
