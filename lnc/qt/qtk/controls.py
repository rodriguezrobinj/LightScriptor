"""Edición de texto, variables enlazadas y controles de interfaz."""
import bisect
import re
import time
from contextlib import contextmanager

import shiboken6

from PySide6.QtCore import QEvent, QObject, QPoint, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QTextCharFormat, QTextCursor, QTextFormat
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy, QTextEdit, QToolButton, QWidget,
)

SRC = QTextFormat.Property.UserProperty + 1  # carácter -> tag src<k> (bloque del que viene)


def u16(text, i):
    """Posición de Qt del carácter i (de Python) de text: Qt cuenta en UTF-16 y un emoji ocupa dos."""
    return len(text[:i].encode("utf-16-le")) // 2


def from_u16(text, n):
    """Al revés que u16: el carácter de Python de la posición n de Qt o Chromium (UTF-16) en text."""
    return len(text.encode("utf-16-le")[:2 * n].decode("utf-16-le", "ignore"))


class Var:
    """tk.StringVar/BooleanVar/IntVar: un valor con get/set que mantiene al día los controles enlazados.
    set con un valor del tipo que no toca (ajustes.json escrito a mano) da ValueError o TypeError."""

    def __init__(self, value=""):
        self.value, self.type = value, type(value)
        self.setters = []    # (control, función que le pone el valor)
        self.listeners = []  # funciones a llamar tras cada cambio

    def get(self):
        return self.value

    def set(self, value, origin=None):
        if self.type is bool:
            if not isinstance(value, (bool, int)):
                raise TypeError(f"se esperaba sí o no: {value!r}")
            value = bool(value)
        else:
            value = self.type(value)
        if value == self.value:
            return
        self.value = value
        for widget, setter in self.setters:
            if widget is not origin:  # al control que escribe no se le devuelve: movería su cursor
                widget.blockSignals(True)
                setter(value)
                widget.blockSignals(False)
        for listener in self.listeners:
            listener()

    def entry(self, widget):
        widget.setText(str(self.value))
        self.setters.append((widget, lambda v: widget.setText(str(v))))
        widget.textChanged.connect(lambda text: self.set(text, widget))
        return widget

    def combo(self, widget, own=False):
        """own: un valor que no está en la lista (uno propio de «Otro…») se añade antes de «Otro…» (set_choice)."""
        put = (lambda v: set_choice(widget, str(v))) if own else (lambda v: widget.setCurrentText(str(v)))
        put(self.value)
        self.setters.append((widget, put))
        widget.currentTextChanged.connect(lambda text: self.set(text, widget))
        return widget

    def check(self, widget):
        """QCheckBox o QAction marcable."""
        widget.setChecked(self.value)
        self.setters.append((widget, widget.setChecked))
        widget.toggled.connect(lambda on: self.set(on, widget))
        return widget


def set_choice(box, text):
    """Elige text en un desplegable que no se escribe; si no está (uno propio, de «Otro…»), lo pone antes de
    «Otro…». Vacío: nada elegido (se ve su placeholderText)."""
    n = box.findText(text) if text else -1
    if n < 0 and text:
        n = box.count() - 1 if box.count() and box.itemText(box.count() - 1).endswith("…") else box.count()
        box.insertItem(n, text)
    box.setCurrentIndex(n)
    box.setProperty("chosen", text)  # al que vuelve «Otro…» si se cancela, también con las señales paradas


def fill_choices(box, items, current, other="Otro…"):
    """items y, al final, other (ask_other), con current elegido aunque no esté entre ellos."""
    box.clear()
    box.addItems([i for i in items if i] + [other])
    set_choice(box, current)


def ask_other(box, ask):
    """El último elemento del desplegable («Otro…») pide el texto propio: ask(el de antes) -> texto, o None si se
    cancela (vuelve el de antes). Un desplegable que se escribe parecía una caja de texto. Conectar antes que los
    demás activated, que así ven ya lo elegido."""
    box.setProperty("chosen", box.currentText())
    box.currentTextChanged.connect(lambda text: text != box.itemText(box.count() - 1) and box.setProperty("chosen", text))

    def picked(n):
        if n == box.count() - 1:
            before = box.property("chosen") or ""
            set_choice(box, (ask(before) or "").strip() or before)
    box.activated.connect(picked)


class Box(QWidget):
    """QWidget que avisa al cambiar de tamaño (el <Configure> de Tk)."""
    resized = Signal()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()


BASE = re.compile(r"(\d+)\.(\d+|end)|insert|end|sel\.first|sel\.last")
ASTRAL = re.compile("[\U00010000-\U0010ffff]")  # un carácter de Python, dos posiciones de Qt (un emoji)
STEP = re.compile(r"\s*([+-])\s*(\d+)\s*c|\s*(linestart|lineend)")


class TextBox(QPlainTextEdit):
    """tk.Text sobre QPlainTextEdit: índices "línea.columna" con sus sufijos, tags y deshacer.
    "sel" es la selección; src<k> va en el formato de los caracteres y se mueve con el texto, como un tag de
    Tk; los demás tags son ExtraSelection sobre QTextCursor: siguen al texto y no entran en deshacer."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ranges = {}  # tag -> [QTextCursor]
        self.styles = {}  # tag -> QTextCharFormat, en orden de prioridad (el último manda)
        self.painting = None
        self.astral = None  # (índices de Python, posiciones de Qt) de los emojis del texto; None: hay que mirarlo
        self.document().contentsChanged.connect(lambda: setattr(self, "astral", None))

    def _end(self):
        return self.document().characterCount() - 1  # sin el separador final de Qt

    def _py(self, pos):
        """Posición de Qt -> índice en el texto de Python, que es como cuenta Tk: un emoji es un carácter."""
        if self.astral is None:
            found = [m.start() for m in ASTRAL.finditer(self.toPlainText())]
            self.astral = found, [i + n for n, i in enumerate(found)]
        return pos - bisect.bisect_left(self.astral[1], pos)

    def _qt(self, i):
        """Índice en el texto de Python -> posición de Qt."""
        self._py(0)
        return i + bisect.bisect_left(self.astral[0], i)

    def _span(self, first, last):
        """Posiciones de Qt de first a last; sin last, el carácter de first (dos posiciones si es un emoji)."""
        a = self._pos(first)
        return a, self._qt(self._py(a) + 1) if last is None else self._pos(last)

    def _pos(self, index):
        doc, end = self.document(), self._end()
        m = BASE.match(index)
        if not m:
            raise ValueError(f"índice no válido: {index!r}")
        if m.group(1):
            block = doc.findBlockByNumber(int(m.group(1)) - 1)
            if not block.isValid():
                pos = end + 1
            else:
                room = block.length() - 1
                column = room if m.group(2) == "end" else u16(block.text(), int(m.group(2)))
                pos = block.position() + min(column, room)
        elif m.group(0) == "insert":
            pos = self.textCursor().position()
        elif m.group(0) == "end":
            pos = end + 1  # tras el salto final que Tk tiene siempre
        else:
            cursor = self.textCursor()
            if not cursor.hasSelection():
                raise ValueError("no hay texto seleccionado")
            pos = cursor.selectionStart() if m.group(0) == "sel.first" else cursor.selectionEnd()
        rest = index[m.end():]
        while rest.strip():
            s = STEP.match(rest)
            if not s:
                raise ValueError(f"índice no válido: {index!r}")
            if s.group(3):
                block = doc.findBlock(min(pos, end))
                pos = block.position() + (0 if s.group(3) == "linestart" else block.length() - 1)
            else:
                pos = self._qt(self._py(pos) + int(s.group(2)) * (1 if s.group(1) == "+" else -1))
            pos = max(0, min(pos, end + 1))
            rest = rest[s.end():]
        return pos

    def index(self, index):
        pos = self._pos(index)
        if pos > self._end():
            return f"{self.document().blockCount() + 1}.0"
        block = self.document().findBlock(pos)
        return f"{block.blockNumber() + 1}.{self._py(pos) - self._py(block.position())}"

    def get(self, first, last=None):
        text = self.toPlainText() + "\n"
        a, b = map(self._py, self._span(first, last))
        return text[a:b] if b > a else ""

    def _cursor(self, a, b=None):
        cursor = QTextCursor(self.document())
        end = self._end()
        cursor.setPosition(min(a, end))
        if b is not None:
            cursor.setPosition(min(b, end), QTextCursor.MoveMode.KeepAnchor)
        return cursor

    def insert(self, index, text, tags=()):
        cursor = self._cursor(self._pos(index))
        source = next((t for t in tags if t.startswith("src")), None)
        if source:
            look = QTextCharFormat()
            look.setProperty(SRC, source)
            cursor.insertText(text, look)
        else:  # como Tk sin tags: el texto nuevo hereda el bloque del de antes
            cursor.insertText(text)

    def delete(self, first, last=None):
        a, b = self._span(first, last)
        if b > a:
            self._cursor(a, b).removeSelectedText()

    def mark_set(self, mark, index):
        cursor = self.textCursor()
        cursor.setPosition(min(self._pos(index), self._end()))
        self.setTextCursor(cursor)

    def search(self, needle, start):
        text = self.toPlainText()
        pos = text.find(needle, self._py(self._pos(start)))
        if pos < 0:
            pos = text.find(needle)  # Tk da la vuelta al principio
        return self.index(f"1.0+{pos}c") if pos >= 0 else ""

    @contextmanager
    def group(self):
        """Lo que se haga dentro es un solo paso de deshacer."""
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        try:
            yield
        finally:
            cursor.endEditBlock()

    def edit_undo(self):
        self.undo()

    def tag_configure(self, tag, foreground=None, background=None, underline=False, overstrike=False,
                      weight=None, italic=False, size=None):
        look = QTextCharFormat()
        if foreground:
            look.setForeground(QColor(foreground))
        if background:
            look.setBackground(QColor(background))
        look.setFontUnderline(underline)
        look.setFontStrikeOut(overstrike)
        if weight == "bold":
            look.setFontWeight(QFont.Weight.Bold)
        if italic:
            look.setFontItalic(True)
        if size:
            look.setFontPointSize(size)
        self.styles[tag] = look
        self._repaint()

    def tag_add(self, tag, first, last=None):
        a, b = self._span(first, last)
        if tag == "sel":
            self.setTextCursor(self._cursor(a, b))
        elif tag.startswith("src"):
            look = QTextCharFormat()
            look.setProperty(SRC, tag)
            self._cursor(a, b).mergeCharFormat(look)
        else:
            self.ranges.setdefault(tag, []).append(self._cursor(a, b))
            self._repaint()

    def tag_remove(self, tag, first, last=None):
        if tag == "sel":
            cursor = self.textCursor()
            cursor.clearSelection()
            self.setTextCursor(cursor)
            return
        a, b = self._span(first, last)
        # shortcut: quita solo los tramos enteros dentro de [a, b]; app.py siempre quita de "1.0" a "end"
        self.ranges[tag] = [c for c in self.ranges.get(tag, []) if not (a <= c.selectionStart() and c.selectionEnd() <= b)]
        self._repaint()

    def _source(self, pos):
        block = self.document().findBlock(pos)
        it = block.begin()
        while not it.atEnd():
            fragment = it.fragment()
            if fragment.contains(pos):
                return fragment.charFormat().property(SRC)
            it += 1
        return None

    def tag_names(self, index):
        pos = self._pos(index)
        names = [tag for tag, cursors in self.ranges.items()
                 if any(c.selectionStart() <= pos < c.selectionEnd() for c in cursors)]
        source = self._source(pos)
        if source:
            names.append(source)
        cursor = self.textCursor()
        if cursor.hasSelection() and cursor.selectionStart() <= pos < cursor.selectionEnd():
            names.append("sel")
        return tuple(names)

    def tag_ranges(self, tag):
        if tag == "sel":
            cursor = self.textCursor()
            if not cursor.hasSelection():
                return ()
            return tuple(self.index(f"1.0+{self._py(p)}c") for p in (cursor.selectionStart(), cursor.selectionEnd()))
        return tuple(self.index(f"1.0+{self._py(p)}c") for c in self.ranges.get(tag, [])
                     for p in (c.selectionStart(), c.selectionEnd()))

    def _repaint(self):
        """Pinta los tags una vez al volver al bucle: highlight añade cientos seguidos."""
        if self.painting is None:
            self.painting = True
            QTimer.singleShot(0, self, self._paint)  # con dueño: si la caja se cierra antes, no corre

    def _paint(self):
        self.painting = None
        selections = []
        for tag, look in self.styles.items():
            for cursor in self.ranges.get(tag, []):
                selection = QTextEdit.ExtraSelection()
                selection.cursor, selection.format = cursor, look
                selections.append(selection)
        self.setExtraSelections(selections)


def label(text="", name=None):
    w = QLabel(text)
    if name:
        w.setObjectName(name)
    return w


def button(text, command, name=None):
    w = QPushButton(text)
    w.clicked.connect(lambda: command())
    if name:
        w.setObjectName(name)
    return w


def row(*widgets, margins=(0, 0, 0, 0), spacing=6):
    """Fila horizontal; un número en widgets es un hueco elástico con ese peso."""
    box = QHBoxLayout()
    box.setContentsMargins(*margins)
    box.setSpacing(spacing)
    for widget in widgets:
        if isinstance(widget, int):
            box.addStretch(widget)
        elif isinstance(widget, QWidget):
            box.addWidget(widget)
        else:
            box.addLayout(widget)
    return box


def lock(splitter):
    """Divisor fijo: las listas tienen su tamaño y no se arrastran (el reparto lo dan los factores de estiramiento)."""
    for n in range(1, splitter.count()):
        splitter.handle(n).setEnabled(False)
        splitter.handle(n).setCursor(Qt.CursorShape.ArrowCursor)


class _Filter(QObject):
    def __init__(self, parent, handler):
        super().__init__(parent)
        self.handler = handler

    def eventFilter(self, obj, event):
        return bool(self.handler(event))


def watch(widget, handler):
    """handler(evento) para cada evento de widget; True lo consume (Ctrl+rueda, cambio de tamaño)."""
    widget.installEventFilter(_Filter(widget, handler))


def menu_button(text, menu):
    w = QToolButton(objectName="menu")  # con la flecha de las listas (QSS), no «▾» de texto
    w.setText(text)
    w.setMenu(menu)
    w.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    attach(w, menu)
    return w


def _set_prop(widget, name, value):
    """Actualiza una propiedad dinámica que consulta el QSS y repule solo si cambió."""
    if shiboken6.isValid(widget) and widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def attach(button, menu):
    """El menú sale estrictamente bajo el botón (o encima si no cabe, nunca tapándolo), al menos de su ancho y con
    esquinas redondeadas; mientras está abierto el botón queda marcado (menuopen) y volver a pulsarlo lo cierra."""
    gap = 2

    def bounds():
        area = button.screen().availableGeometry()
        top = button.mapToGlobal(QPoint(0, 0)).y()
        bottom = button.mapToGlobal(button.rect().bottomLeft()).y()
        return area, top, bottom, max(0, area.bottom() - bottom - gap), max(0, top - area.top() - gap)

    def prepare():
        menu.setMinimumWidth(button.width())
        menu.setMaximumHeight(16777215)
        _, _, _, below, above = bounds()
        natural_h = menu.sizeHint().height()
        up = natural_h > below and above > below
        avail = max(80, above if up else below)
        if natural_h > avail:
            menu.setMaximumHeight(avail)
        _set_prop(menu, "up", up)
        _set_prop(button, "up", up)
        _set_prop(button, "menuopen", True)

    menu.aboutToShow.connect(prepare)

    def place(event):
        if event.type() in (QEvent.Type.Show, QEvent.Type.Resize):
            area, top, bottom, below, above = bounds()
            up = bool(menu.property("up"))
            avail = max(80, above if up else below)
            h = min(menu.height(), avail)
            if menu.height() > avail:
                menu.setMaximumHeight(avail)
                menu.resize(menu.width(), avail)
                h = menu.height()
            y = max(area.top(), top - gap - h) if up else bottom + gap
            x = max(area.left(), min(menu.x(), area.right() - menu.width() + 1))
            if (x, y) != (menu.x(), menu.y()):
                menu.move(x, y)
        return False

    watch(menu, place)
    # El clic en el botón que cierra el menú no lo vuelve a abrir: tras cerrar otra lista con Esc, Qt repetía ese
    # clic sobre el botón, ya en otra vuelta de eventos (de ahí el plazo y no un aviso inmediato)
    closed = [0.0]

    def on_hide():
        closed[0] = time.monotonic()
        menu.setMaximumHeight(16777215)
        _set_prop(button, "menuopen", False)

    menu.aboutToHide.connect(on_hide)
    watch(button, lambda event: event.type() == QEvent.Type.MouseButtonPress
          and time.monotonic() - closed[0] < 0.25)


class StatusLabel(QLabel):
    """Línea de estado: si no cabe acaba en «…», y el texto entero sale al pasar el ratón. text() sigue
    siendo el texto entero."""
    elide = Qt.TextElideMode.ElideRight  # una ruta, mejor por el medio: ElideMiddle

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         self.fontMetrics().elidedText(self.text(), self.elide, self.width()))


class WorkBar(QWidget):
    """Progreso en el hueco elástico de la fila de botones, sin cambiar el tamaño de ningún control."""

    def __init__(self, window, text):
        super().__init__(window)
        self.window_ = window
        self.action = text.strip().partition(" ")[0].rstrip("…:.") or "Trabajando"
        self.percent = ""
        self.compact = False
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        self.bar.setAccessibleName("Progreso")
        self.bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.text = StatusLabel(objectName="muted")
        line = row(self.bar, self.text, spacing=8)
        line.setSizeConstraint(line.SizeConstraint.SetNoConstraint)
        self.setLayout(line)
        self.setToolTip(text)
        self.host = self.title = None
        self.reposition = QTimer(self, singleShot=True)
        self.reposition.timeout.connect(self._place)
        window.installEventFilter(self)
        self._place()
        self.show()

    def _gap(self):
        """De las filas visibles, también dentro de pestañas, la más baja que tenga sitio."""
        window = self.window_
        best = None
        for line in window.findChildren(QHBoxLayout):
            parent = line.parentWidget()
            if not parent or not parent.isVisible() or parent.window() != window.window():
                continue
            items = [line.itemAt(i) for i in range(line.count())]
            if not any(isinstance(w := item.widget(), (QPushButton, QToolButton)) and w.isVisible() for item in items):
                continue
            for i, item in enumerate(items):
                if not item.spacerItem() or not line.stretch(i):
                    continue
                rect = item.geometry().translated(parent.mapTo(window, QPoint()))
                if rect.width() < 44 or rect.height() < self.text.fontMetrics().height() or not window.rect().contains(rect):
                    continue
                if not best or rect.bottom() > best[1].bottom():
                    best = parent, rect
        return best

    def _place(self):
        window = self.window_
        if not window.isVisible():
            return
        gap = self._gap()
        parent = gap[0] if gap else window
        if self.host != parent:
            if self.host and self.host != window and shiboken6.isValid(self.host):
                self.host.removeEventFilter(self)
            self.host = parent
            if parent != window:
                parent.installEventFilter(self)
        if not gap:
            # Sin hueco ni siquiera para el porcentaje, usar el título sin tapar botones.
            self.resize(0, 0)
            if self.title is None:
                self.title = window.windowTitle()
            self._show_title()
            return
        self._restore_title()
        rect = gap[1]
        metrics = self.text.fontMetrics()
        width = metrics.horizontalAdvance(self.action + " 100 %") + 2
        self.compact = rect.width() < width + 36
        if self.compact and self.percent:
            width = metrics.horizontalAdvance("100 %") + 2
        self.text.setText(self._label())
        self.text.setFixedWidth(min(width, rect.width()))
        self.bar.setVisible(rect.width() >= width + 24)
        center = rect.center()
        rect.setWidth(min(rect.width(), 160 + 8 + width))
        rect.moveCenter(center)
        self.setGeometry(rect)
        self.raise_()

    def _show_title(self):
        window = self.window_
        status = self.percent or self.action + "…"
        title = f"{status} · {self.title}"
        if window.caption:
            label = window.caption.title
            title = label.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, label.width())
        window.setWindowTitle(title)

    def _label(self):
        if self.compact and self.percent:
            return self.percent
        return f"{self.action} {self.percent}" if self.percent else self.action + "…"

    def _restore_title(self):
        if self.title is not None:
            self.window_.setWindowTitle(self.title)
            self.title = None

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.Resize, QEvent.Type.Hide):
            self.reposition.start(0)  # medir cuando Qt haya colocado los botones
        return False

    def step(self, done, total):
        self.bar.setRange(0, total)
        self.bar.setValue(done)
        first = not self.percent
        self.percent = f"{done * 100 // total} %"
        if self.title is not None:
            self._show_title()
        elif first:
            self._place()
        else:
            self.text.setText(self._label())

    def finish(self):
        self.reposition.stop()
        self.window_.removeEventFilter(self)
        if self.host and shiboken6.isValid(self.host):
            self.host.removeEventFilter(self)
        self._restore_title()
        self.hide()
        self.setParent(None)
        self.deleteLater()
