"""Selector de color común a Color, Resaltado, recuadros y tablas: el desplegable por secciones (Recientes, los
del contexto y Básicos) y el diálogo «Más colores…» propio, en español, que sustituye al QColorDialog de Qt."""

import shiboken6
from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QRegularExpression, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor, QConicalGradient, QCursor, QFont, QGuiApplication, QIcon, QLinearGradient, QPainter, QPainterPath, QPen,
    QIntValidator, QPixmap, QRegularExpressionValidator,
)
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSlider, QToolButton,
    QVBoxLayout, QWidget, QWidgetAction,
)

from lnc.qt import theme
from lnc.qt.qtk import Dialog, after
from . import frames

COLUMNS = 8
CELL = 26  # la muestra; el botón es mayor para que quepa el anillo del color elegido
RING = 3
BASICS = [("#000000", "Negro"), ("#ffffff", "Blanco"), ("#c00000", "Rojo"), ("#c55a11", "Naranja"),
          ("#f2c200", "Amarillo"), ("#2e7d32", "Verde"), ("#1f5fbf", "Azul"), ("#7030a0", "Morado")]
# Resaltado: claros, con la letra oscura encima también en el tema oscuro
SOFT_TONES = [("#fff59d", "Amarillo"), ("#c8f7c5", "Verde menta"), ("#b3e5fc", "Celeste"), ("#f8bbd0", "Rosa"),
              ("#ffe0b2", "Melocotón"), ("#e1d5f5", "Lavanda"), ("#e0e0e0", "Gris claro"), ("#fffbe6", "Marfil")]
INKS = [("#1f1f1f", "Casi negro"), ("#5a5a5a", "Gris"), ("#7a3e1d", "Sepia"), ("#8b0000", "Granate"),
        ("#1a3e8c", "Azul tinta"), ("#2e5e2e", "Verde bosque"), ("#5b2a86", "Púrpura"), ("#c8a24a", "Dorado")]
# Los de los tipos de recuadro y de la Pantalla de juego (frames.SWATCHES que no están en Básicos)
FRAME_TONES = [("#00219b", "Azul marino"), ("#004fff", "Azul vivo"), ("#fbf6e9", "Marfil"), ("#b9a77f", "Arena"),
               ("#3a3226", "Café"), ("#f2f2f2", "Blanco roto"), ("#8a8a8a", "Gris")]
NAMES = {c: n for c, n in BASICS + SOFT_TONES + INKS + FRAME_TONES}


def _norm(color):
    """«#rrggbb» de color, o None si no es un color."""
    return QColor(color).name() if color and color != "none" and QColor(color).isValid() else None


def _icon(draw, size=16):
    pix = QPixmap(size * 2, size * 2)  # al doble: nítido con el zoom de Windows
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    draw(p, size)
    p.end()
    return QIcon(pix)


def none_icon(size=18):
    """Cuadro con aspa roja: sin color."""
    def draw(p, s):
        p.setPen(QPen(QColor("#9a9a9a"), 1.2))
        p.drawRoundedRect(QRectF(1, 1, s - 2, s - 2), 3, 3)
        p.setPen(QPen(QColor("#e06c6c"), 1.5))
        p.drawLine(QPointF(3, s - 3), QPointF(s - 3, 3))
    return _icon(draw, size)


def pencil_icon(color, size=14):
    def draw(p, s):
        k = s / 16
        p.setPen(QPen(QColor(color), 1.3))
        path = QPainterPath(QPointF(10.5 * k, 2.5 * k))
        for x, y in ((13.5, 5.5), (6, 13), (3, 13), (3, 10), (10.5, 2.5)):
            path.lineTo(x * k, y * k)
        p.drawPath(path)
    return _icon(draw, size)


def dropper_icon(color, size=16):
    def draw(p, s):
        k = s / 16
        p.setPen(QPen(QColor(color), 1.3))
        p.drawLine(QPointF(9.5 * k, 4 * k), QPointF(3 * k, 10.5 * k))
        p.drawLine(QPointF(3 * k, 10.5 * k), QPointF(3 * k, 13 * k))
        p.drawLine(QPointF(3 * k, 13 * k), QPointF(5.5 * k, 13 * k))
        p.drawLine(QPointF(5.5 * k, 13 * k), QPointF(12 * k, 6.5 * k))
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(9.5 * k, 1.5 * k, 5 * k, 5 * k), 1.5 * k, 1.5 * k)
    return _icon(draw, size)


def wheel_icon(size=16):
    """Rueda de colores."""
    def draw(p, s):
        grad = QConicalGradient(s / 2, s / 2, 0)
        for i, c in enumerate(("#ff0000", "#ffff00", "#00ff00", "#00ffff", "#0000ff", "#ff00ff", "#ff0000")):
            grad.setColorAt(i / 6, QColor(c))
        p.setBrush(grad)
        p.setPen(QPen(QColor(128, 128, 128, 160), 1))
        p.drawEllipse(QRectF(1, 1, s - 2, s - 2))
    return _icon(draw, size)


class Swatch(QToolButton):
    """Muestra redondeada; la elegida lleva un anillo del acento separado por un hueco, y al pasar el ratón crece."""

    def __init__(self, parent, color, tip, checked=False, size=CELL):
        super().__init__(parent)
        self.color, self.size_ = QColor(color), size
        self.setObjectName("swatch")
        self.setFixedSize(size + 2 * RING, size + 2 * RING)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, _event):
        pal = theme.colors(self.palette().window().color().lightnessF() < 0.5)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        grow = 1.5 if self.underMouse() and not self.isChecked() else 0
        box = QRectF(RING - grow, RING - grow, self.size_ + 2 * grow, self.size_ + 2 * grow)
        p.setBrush(self.color)
        p.setPen(QPen(QColor(128, 128, 128, 120), 1))
        p.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)
        if self.isChecked() or self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(pal["acc"]), 2))
            p.drawRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2), 7, 7)
        p.end()


def _swatch_grid(parent, items, on_click, size=CELL):
    """Rejilla de Swatch de COLUMNS columnas, juntas a la izquierda; items: [(color, tip, elegido)]."""
    grid = QGridLayout()
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(6 - 2 * RING + 2)
    grid.setVerticalSpacing(6 - 2 * RING + 2)
    for i, (color, tip, checked) in enumerate(items):
        cell = Swatch(parent, color, tip, checked, size)
        cell.clicked.connect(lambda _=False, c=color: on_click(c))
        grid.addWidget(cell, i // COLUMNS, i % COLUMNS)
    grid.setColumnStretch(COLUMNS, 1)
    return grid


def _heading(text, app):
    head = QLabel(text)
    head.setStyleSheet(f"font-size: 9pt; font-weight: 600; color: {theme.colors(app.dark)['muted']};")
    return head


def fill_menu(menu, parent, app, on_pick, *, reset_label, title, current=None, groups=(), names=None, extras=()):
    """Llena menu: quitar el color (reset_label, on_pick(None)), extras [(texto, valor)], las secciones
    «Recientes» (la paleta guardada, con «Vaciar»), groups [(título, [(color, nombre)])] y «Básicos», y abajo el
    color actual con su código y «Más colores…» (ask_color). Un color elegido entra primero en Recientes."""
    pal = theme.colors(app.dark)
    names = {**NAMES, **{_norm(k): v for k, v in (names or {}).items() if _norm(k)}}
    current = _norm(current)

    def choose(color):
        menu.close()
        frames.remember_color(app, color)
        on_pick(color)

    menu.addAction(none_icon(), reset_label, lambda: on_pick(None))
    for text, value in extras:
        menu.addAction(text, lambda v=value: on_pick(v))
    menu.addSeparator()
    box = QWidget(menu)
    lay = QVBoxLayout(box)
    lay.setContentsMargins(12, 2, 12, 4)
    lay.setSpacing(4)
    shown = {_norm(c) for _, colors in groups for c, _ in colors}
    sections = [("Recientes", frames.saved_palette(app), True)]
    sections += [(t, [_norm(c) for c, _ in cs], False) for t, cs in groups]
    sections.append(("Básicos", [c for c, _ in BASICS if c not in shown], False))
    empty = None
    for heading, colors, recent in sections:
        if not colors:
            continue
        head = QHBoxLayout()
        head.addWidget(_heading(heading, app))
        head.addStretch(1)
        lay.addLayout(head)
        items = []
        for color in colors:
            label = names.get(color, color)
            tip = f"{label} (guardado)" if recent else (f"{label} · {color.upper()}" if label != color else color)
            items.append((color, tip, color == current))
        lay.addLayout(_swatch_grid(box, items, choose))
        lay.addSpacing(6)
        if recent:  # «Vaciar» junto a lo que vacía; hecho tras las muestras: van primero entre los hijos
            empty = QPushButton("Vaciar", box)
            empty.setFlat(True)
            empty.setCursor(Qt.CursorShape.PointingHandCursor)
            empty.setToolTip("Vaciar los colores recientes (son los mismos en todos los libros)")
            empty.setStyleSheet(f"QPushButton {{ border: 0; background: transparent; padding: 0 2px; min-height: 0;"
                                f" font-size: 9pt; color: {pal['acc']}; }} QPushButton:hover {{ text-decoration: underline; }}")
            empty.clicked.connect(lambda: (app.settings.pop(frames.PALETTE_KEY, None), app.save_settings(), menu.close()))
            head.addWidget(empty)
    rule = QFrame(box)
    rule.setFixedHeight(1)
    rule.setStyleSheet(f"background: {pal['line']};")
    lay.addWidget(rule)
    # Pie: el color de lo elegido con su código y «Más colores…», como en la propuesta A
    foot = QHBoxLayout()
    foot.setContentsMargins(0, 6, 0, 2)
    foot.setSpacing(8)
    chip = QLabel(box)
    chip.setFixedSize(18, 18)
    chip.setStyleSheet(f"border: 1px solid rgba(128,128,128,150); border-radius: 4px; background: {current};"
                       if current else "border: 0;")
    if not current:
        chip.setPixmap(none_icon().pixmap(18, 18))
    foot.addWidget(chip)
    code = QLabel(current.upper() if current else "Ninguno", box)
    code.setFont(QFont("Consolas", 9))
    code.setStyleSheet(f"color: {pal['muted']};")
    code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    code.setToolTip(names.get(current, "") if current else "")
    foot.addWidget(code, 1)
    more_btn = QToolButton(box)
    more_btn.setObjectName("more_colors")
    more_btn.setText("Más colores…")
    more_btn.setIcon(pencil_icon(pal["ink"]))
    more_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    more_btn.setStyleSheet(f"QToolButton {{ border: 1px solid {pal['edge']}; border-radius: 5px; background: {pal['press']};"
                           f" padding: 5px 10px; color: {pal['ink']}; }}"
                           f"QToolButton:hover {{ background: {pal['hover']}; border-color: {pal['acc']}; }}")
    foot.addWidget(more_btn)
    lay.addLayout(foot)
    holder = QWidgetAction(menu)
    holder.setDefaultWidget(box)
    menu.addAction(holder)

    def more():
        if shiboken6.isValid(parent):
            color = ask_color(parent, app, title, current)
            if color:
                frames.remember_color(app, color)
                on_pick(color)

    # tras cerrarse el menú: un modal abierto desde su acción cerraba la app (qtk.after)
    more_btn.clicked.connect(lambda: (menu.close(), after(0, more)))


class _ColorBar(QObject):
    """Raya con el color actual bajo el texto de un botón de la cinta («Resaltado», «Color»)."""

    def __init__(self, button, current):
        super().__init__(button)
        self.button, self.current = button, current
        self.bar = QFrame(button)
        self.bar.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        button.installEventFilter(self)
        self.refresh()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.FontChange):
            self.place()
        return False

    def place(self):
        b = self.button
        text = b.fontMetrics().horizontalAdvance(b.text())
        arrow = 16 if b.menu() else 0  # la flecha del desplegable, a la derecha del texto
        x = max(2, (b.width() - arrow - text) // 2)
        self.bar.setGeometry(x, b.height() - 6, min(text, b.width() - 4), 3)

    def refresh(self):
        if not shiboken6.isValid(self.bar):
            return
        color = _norm(self.current())
        self.bar.setVisible(bool(color))
        if color:
            self.bar.setStyleSheet(f"background: {color}; border-radius: 1px;")
        self.place()


def color_bar(button, current):
    """Pone bajo el texto de button la raya del color que da current(); devuelve la función que la repinta."""
    return _ColorBar(button, current).refresh


class _SVSquare(QWidget):
    """Cuadro de saturación (horizontal) y brillo (vertical) del tono elegido."""
    changed = Signal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.hue, self.sat, self.val = 0.0, 1.0, 1.0
        self.setFixedSize(300, 230)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Saturación y brillo")
        self.setToolTip("Saturación (izquierda a derecha) y brillo (abajo a arriba); también con las flechas")

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(r, 8, 8)
        p.setClipPath(clip)
        p.fillRect(r, QColor.fromHsvF(self.hue / 360, 1, 1))
        across = QLinearGradient(r.topLeft(), r.topRight())
        across.setColorAt(0, QColor(255, 255, 255))
        across.setColorAt(1, QColor(255, 255, 255, 0))
        p.fillRect(r, across)
        down = QLinearGradient(r.topLeft(), r.bottomLeft())
        down.setColorAt(0, QColor(0, 0, 0, 0))
        down.setColorAt(1, QColor(0, 0, 0))
        p.fillRect(r, down)
        p.setClipping(False)
        at = QPointF(r.left() + self.sat * r.width(), r.top() + (1 - self.val) * r.height())
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(0, 0, 0, 200), 3))
        p.drawEllipse(at, 7, 7)
        p.setPen(QPen(QColor(255, 255, 255), 2))
        p.drawEllipse(at, 7, 7)
        p.end()

    def _pick(self, pos):
        r = self.rect()
        self.sat = min(1.0, max(0.0, pos.x() / max(1, r.width() - 1)))
        self.val = min(1.0, max(0.0, 1 - pos.y() / max(1, r.height() - 1)))
        self.update()
        self.changed.emit(self.sat, self.val)

    def mousePressEvent(self, event):
        self._pick(event.position())

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._pick(event.position())

    def keyPressEvent(self, event):
        step = {Qt.Key.Key_Left: (-0.02, 0), Qt.Key.Key_Right: (0.02, 0), Qt.Key.Key_Up: (0, 0.02),
                Qt.Key.Key_Down: (0, -0.02)}.get(event.key())
        if not step:
            return super().keyPressEvent(event)
        self.sat = min(1.0, max(0.0, self.sat + step[0]))
        self.val = min(1.0, max(0.0, self.val + step[1]))
        self.update()
        self.changed.emit(self.sat, self.val)


class _Chip(QFrame):
    """Mitad de la vista «Antes | Nuevo»: el color con su nombre en una píldora abajo a la izquierda."""

    def __init__(self, text, radius, parent=None):
        super().__init__(parent)
        self.radius = radius
        self.setMinimumHeight(64)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.addStretch(1)
        pill = QLabel(text, self)
        pill.setStyleSheet("background: rgba(0,0,0,140); color: #ffffff; border-radius: 3px; padding: 1px 6px;"
                           " font-size: 8pt;")
        lay.addWidget(pill, 0, Qt.AlignmentFlag.AlignLeft)

    def paint(self, color):
        self.setStyleSheet(f"_Chip {{ background: {color.name()}; border: 1px solid rgba(128,128,128,150);"
                           f" border-radius: 0; {self.radius} }}")


class _Byte(QLineEdit):
    """Campo de 0 a 255 sin flechas (el QSpinBox del tema les deja sitio aunque no estén)."""
    changed = Signal()

    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.setValidator(QIntValidator(0, 255, self))
        self.setAccessibleName(name)
        self.textEdited.connect(lambda _t: self.changed.emit())

    def value(self):
        return min(255, int(self.text() or 0))

    def setValue(self, value):
        self.setText(str(value))
        self.changed.emit()


class ColorDialog(Dialog):
    """«Más colores…»: cuadro y tono, antes y nuevo, HEX y RGB, cuentagotas y los recientes de todos los libros."""

    def __init__(self, parent, app, title, current=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        pal = theme.colors(app.dark)
        self.before = QColor(_norm(current) or "#ffffff")
        self.square = _SVSquare(self)
        self.hue = QSlider(Qt.Orientation.Horizontal, self)
        self.hue.setRange(0, 359)
        self.hue.setAccessibleName("Tono")
        self.hue.setFixedWidth(300)
        self.hue.setStyleSheet(
            "QSlider { min-height: 22px; background: transparent; }"
            "QSlider::groove:horizontal { height: 12px; border-radius: 6px; background: qlineargradient(x1:0, y1:0,"
            " x2:1, y2:0, stop:0 #f00, stop:0.17 #ff0, stop:0.33 #0f0, stop:0.5 #0ff, stop:0.67 #00f, stop:0.83 #f0f,"
            " stop:1 #f00); }"
            "QSlider::sub-page:horizontal, QSlider::add-page:horizontal { background: transparent; }"
            "QSlider::handle:horizontal { width: 14px; height: 14px; margin: -4px 0; border-radius: 9px;"
            " background: #ffffff; border: 2px solid #222222; }")
        self.old_chip = _Chip("Antes", "border-top-left-radius: 8px; border-bottom-left-radius: 8px;", self)
        self.new_chip = _Chip("Nuevo", "border-left: 0; border-top-right-radius: 8px; border-bottom-right-radius: 8px;",
                              self)
        self.old_chip.paint(self.before)
        self.old_chip.setToolTip("Pulsa para volver al color de antes")
        self.old_chip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.old_chip.mousePressEvent = lambda _e: self.set_color(self.before)
        mono = QFont("Consolas", 10)
        self.hex = QLineEdit(self)
        self.hex.setFont(mono)
        self.hex.setMinimumHeight(32)
        self.hex.setValidator(QRegularExpressionValidator(QRegularExpression("#?[0-9a-fA-F]{0,6}"), self.hex))
        self.hex.setAccessibleName("Código HEX")
        self.rgb = []
        for name in ("Rojo", "Verde", "Azul"):
            field = _Byte(name, self)
            field.setFont(mono)
            field.setMinimumHeight(32)
            field.changed.connect(self._from_rgb)
            self.rgb.append(field)
        self.dropper = QToolButton(self)
        self.dropper.setIcon(dropper_icon(pal["ink"]))
        self.dropper.setAccessibleName("Cuentagotas")
        self.dropper.setToolTip("Cuentagotas: mantén pulsado y suelta sobre cualquier punto de la pantalla")
        self.dropper.setMinimumHeight(32)
        self.dropper.setSizePolicy(self.hex.sizePolicy())
        self.dropper.installEventFilter(self)

        left = QVBoxLayout()
        left.setSpacing(8)
        left.addWidget(self.square)
        left.addSpacing(6)
        left.addWidget(_heading("Tono", app))
        left.addWidget(self.hue)
        left.addStretch(1)
        chips = QHBoxLayout()
        chips.setSpacing(0)
        chips.addWidget(self.old_chip, 1)
        chips.addWidget(self.new_chip, 1)
        fields = QGridLayout()
        fields.setHorizontalSpacing(8)
        fields.setVerticalSpacing(4)
        fields.addWidget(_heading("Código HEX", app), 0, 0, 1, 4)
        fields.addWidget(self.hex, 1, 0, 1, 4)
        fields.setRowMinimumHeight(2, 6)
        for col, (letter, spin) in enumerate(zip("RGB", self.rgb)):
            fields.addWidget(_heading(letter, app), 3, col)
            fields.addWidget(spin, 4, col)
        fields.addWidget(self.dropper, 4, 3)
        right = QVBoxLayout()
        right.setSpacing(14)
        right.addLayout(chips)
        right.addLayout(fields)
        saved = frames.saved_palette(app)
        if saved:
            recent = QVBoxLayout()
            recent.setSpacing(6)
            recent.addWidget(_heading("Recientes (todos los libros)", app))
            recent.addLayout(_swatch_grid(self, [(c, NAMES.get(c, c.upper()), False) for c in saved],
                                          lambda c: self.set_color(QColor(c)), size=24))
            right.addLayout(recent)
        right.addStretch(1)
        body = QHBoxLayout()
        body.setContentsMargins(20, 20, 20, 20)
        body.setSpacing(24)
        body.addLayout(left)
        body.addLayout(right, 1)
        # Pie aparte, como en la propuesta D: Cancelar y Aceptar (el principal, en azul) a la derecha
        foot = QFrame(self)
        foot.setObjectName("foot")
        foot.setStyleSheet(f"QFrame#foot {{ background: {pal['base']}; border-top: 1px solid {pal['line']}; }}")
        self.setStyleSheet(f"ColorDialog {{ background: {pal['card']}; }}")
        buttons = QHBoxLayout(foot)
        buttons.setContentsMargins(20, 14, 20, 14)
        buttons.addStretch(1)
        self.cancel_btn = QPushButton("Cancelar", foot)
        self.ok_btn = QPushButton("Aceptar", foot)
        self.ok_btn.setObjectName("primary")
        self.ok_btn.setDefault(True)
        for b in (self.cancel_btn, self.ok_btn):
            b.setMinimumSize(96, 32)
            buttons.addWidget(b)
        self.cancel_btn.clicked.connect(self.reject)
        self.ok_btn.clicked.connect(self.accept)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addLayout(body)
        outer.addWidget(foot)

        self.square.changed.connect(lambda s, v: self.set_color(QColor.fromHsvF(self.square.hue / 360, s, v), keep_hue=True))
        self.hue.valueChanged.connect(self._from_hue)
        self.hex.textEdited.connect(self._from_hex)
        self.set_color(self.before)
        self.setFixedWidth(700)

    def set_color(self, color, keep_hue=False):
        """Pone color en todas las vistas; keep_hue: no mover el tono ni el punto del cuadro (ya están)."""
        self.color = QColor(color)
        hue, sat, val, _ = self.color.getHsvF()
        if not keep_hue:
            if hue >= 0:  # un gris no tiene tono: se queda el de antes
                self.square.hue = hue * 360
            self.square.sat, self.square.val = sat, val
        self.square.update()
        with QSignalBlocker(self.hue):
            self.hue.setValue(round(self.square.hue) % 360)
        if self.hex.text().lstrip("#").lower() != self.color.name()[1:]:
            self.hex.setText(self.color.name().upper())
        for field, value in zip(self.rgb, (self.color.red(), self.color.green(), self.color.blue())):
            if field.text() != str(value):  # el que se escribe no se toca: no salta el cursor
                field.setText(str(value))
        self.new_chip.paint(self.color)

    def _from_hue(self, value):
        self.square.hue = float(value)
        self.set_color(QColor.fromHsvF(value / 360, self.square.sat, self.square.val), keep_hue=True)

    def _from_hex(self, text):
        text = text.strip().lstrip("#")
        if len(text) == 6:
            self.set_color(QColor("#" + text))

    def _from_rgb(self):
        self.set_color(QColor(*(field.value() for field in self.rgb)))

    def _screen_color(self):
        pos = QCursor.pos()
        screen = QGuiApplication.screenAt(pos)
        if screen is None:
            return None
        geo = screen.geometry()
        image = screen.grabWindow(0, pos.x() - geo.x(), pos.y() - geo.y(), 1, 1).toImage()
        return image.pixelColor(0, 0) if not image.isNull() else None

    def eventFilter(self, obj, event):
        # cuentagotas: mientras se mantiene pulsado, Qt manda el ratón al botón aunque salga de la ventana
        if obj is self.dropper and event.type() in (QEvent.Type.MouseMove, QEvent.Type.MouseButtonRelease):
            held = event.buttons() & Qt.MouseButton.LeftButton or event.type() == QEvent.Type.MouseButtonRelease
            if held and not self.dropper.rect().contains(event.position().toPoint()):
                color = self._screen_color()
                if color is not None:
                    self.set_color(color)
        return super().eventFilter(obj, event)

    def sizeHint(self):
        return QSize(700, 420)


def ask_color(parent, app, title, current=None):
    """Abre «Más colores…» y devuelve «#rrggbb», o None si se cancela."""
    dlg = ColorDialog(parent, app, title, current)
    try:
        return dlg.color.name() if dlg.exec() else None
    finally:
        dlg.deleteLater()
