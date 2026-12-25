"""Piezas de la cinta: iconos, rejilla, lista de letras, casilla de voces y menú centrado."""

import threading

import shiboken6
from PySide6.QtCore import QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QGridLayout, QMenu, QScrollArea, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
)

from lnc.editor import speech
from lnc.qt import theme

from .settings import GLYPH


# Rayas de los iconos de alineación: (inicio, largo) de cada una, en fracción del ancho
ALIGN_LINES = {theme.ICONS["left"]: [(0, 1), (0, 0.6), (0, 1), (0, 0.6)],
               theme.ICONS["center"]: [(0, 1), (0.2, 0.6), (0, 1), (0.2, 0.6)],
               theme.ICONS["right"]: [(0, 1), (0.4, 0.6), (0, 1), (0.4, 0.6)],
               theme.ICONS["justify"]: [(0, 1), (0, 1), (0, 1), (0, 1)]}


class _RibbonPage(QScrollArea):
    """Una pestaña de la cinta. Si ni con los botones encogidos cabe (1366 px con el zoom de Windows al 150 %), se
    desplaza a los lados: antes «Diseño» montaba unos controles sobre otros."""

    def __init__(self, page):
        super().__init__()
        self.setWidget(page)
        self.setWidgetResizable(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for widget in (page, self.viewport()):  # el fondo, el de la cinta
            widget.setAutoFillBackground(False)

    def sizeHint(self):
        page, room = self.widget(), (self.parentWidget() or self).width()  # la pestaña oculta guarda su ancho de antes
        bar = self.horizontalScrollBar().sizeHint().height() if page.minimumSizeHint().width() > room else 0
        return page.sizeHint() + QSize(0, bar)

    def minimumSizeHint(self):
        return QSize(0, self.sizeHint().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.updateGeometry()  # el sitio de la barra, según quepa ahora

    def wheelEvent(self, event):
        bar, turn = self.horizontalScrollBar(), event.angleDelta()
        bar.setValue(bar.value() - (turn.x() or turn.y()) // 2)  # x: dos dedos de lado en el panel táctil


class _FontPreviewDelegate(QStyledItemDelegate):
    """Dibuja cada fuente del desplegable con su propia tipografía, como Word."""

    _GENERIC_PREVIEW = {
        "monospace": ("Consolas", QFont.StyleHint.Monospace),
        "sans-serif": ("Segoe UI", QFont.StyleHint.SansSerif),
        "serif": ("Georgia", QFont.StyleHint.Serif),
        "cursive": ("Segoe Script", QFont.StyleHint.Cursive),
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self._symbol_only = {}

    def _is_symbol_only(self, family):
        cached = self._symbol_only.get(family)
        if cached is None:
            systems = QFontDatabase.writingSystems(family)
            cached = (QFontDatabase.WritingSystem.Symbol in systems
                      and QFontDatabase.WritingSystem.Latin not in systems)
            self._symbol_only[family] = cached
        return cached

    def sizeHint(self, option, index):
        if index.data(Qt.ItemDataRole.AccessibleDescriptionRole) == "separator":
            return QSize(option.rect.width(), 9)
        return QSize(option.rect.width(), 28)

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        if index.data(Qt.ItemDataRole.AccessibleDescriptionRole) == "separator":
            painter.save()
            painter.setPen(opt.palette.color(opt.palette.ColorRole.Mid))
            y = opt.rect.center().y()
            painter.drawLine(opt.rect.left() + 8, y, opt.rect.right() - 8, y)
            painter.restore()
            return
        style = opt.widget.style() if opt.widget else QApplication.style()
        display = index.data(Qt.ItemDataRole.DisplayRole) or ""
        data = index.data(Qt.ItemDataRole.UserRole)
        if index.row() == 0 or not display:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
            return
        pt = max(10, opt.font.pointSize() + 1)
        if isinstance(data, str) and data in self._GENERIC_PREVIEW:
            preview_name, hint = self._GENERIC_PREVIEW[data]
            font = QFont(preview_name, pt)
            font.setStyleHint(hint)
            opt.font = font
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
            return
        family = data if isinstance(data, str) and data else display
        if self._is_symbol_only(family):
            # Fuentes de símbolos (Wingdings, Symbol…): nombre legible a la izquierda y muestra a la derecha, como Word
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
            painter.save()
            painter.setFont(QFont(family, pt))
            role = (opt.palette.ColorRole.HighlightedText if opt.state & QStyle.StateFlag.State_Selected
                    else opt.palette.ColorRole.Text)
            painter.setPen(opt.palette.color(role))
            sample_rect = QRect(opt.rect).adjusted(0, 0, -10, 0)
            painter.drawText(sample_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, "Abc")
            painter.restore()
            return
        opt.font = QFont(family, pt)
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)


class _VoiceBox(QComboBox):
    voices_ready = Signal(object, object)

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.request = None
        self.setAccessibleName("Voz")
        self.addItem("Automática", "")
        self.setToolTip("Voz de «Leer»: «Automática» elige una del idioma del libro")
        self.setItemData(0, self.toolTip(), Qt.ItemDataRole.ToolTipRole)
        self.setMinimumWidth(self.sizeHint().width())
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.voices_ready.connect(self.add_voices)

    def showEvent(self, event):
        super().showEvent(event)
        if self.request is None:
            self.request = object()
            threading.Thread(target=self.load_voices, args=(self.request,), daemon=True).start()

    def reset(self):
        if self.request is None:
            return
        self.request = None
        while self.count() > 1:
            self.removeItem(self.count() - 1)
        self.setCurrentIndex(0)
        self.view().setMinimumWidth(0)

    def load_voices(self, request):
        voices = speech.installed_voices()
        if shiboken6.isValid(self):
            try:
                self.voices_ready.emit(request, voices)
            except RuntimeError:
                pass  # la ventana se cerró durante la consulta

    def add_voices(self, request, voices):
        if request is not self.request:  # la consulta puede terminar después de cerrar la sesión
            return
        popup = self.view().isVisible()
        if popup:
            self.hidePopup()
        for name, culture in voices:
            short = name.removeprefix("Microsoft ").removesuffix(" Desktop")
            label = f"{short} ({culture})" if culture else short
            self.addItem(label, name)
            self.setItemData(self.count() - 1, label, Qt.ItemDataRole.ToolTipRole)
        if voices:
            labels = (self.itemText(n) for n in range(self.count()))
            self.view().setMinimumWidth(max(self.fontMetrics().horizontalAdvance(label) for label in labels) + 24)
        self.setCurrentIndex(max(0, self.findData(self.settings.get("speech_voice", ""))))
        if popup:
            self.showPopup()


def _glyph_icon(glyph, color, size=GLYPH):
    """Glifo de theme.ICONS dibujado como icono monocromo de size px, con el color del texto del tema. Se escala
    a la caja: a tamaño de letra, «±» salía diminuto y «▲» enorme al lado. Incluye estado desactivado atenuado."""
    ratio = QApplication.primaryScreen().devicePixelRatio()

    def render(tint):
        pixmap = QPixmap(round(size * ratio), round(size * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        lines = ALIGN_LINES.get(glyph)
        if lines:  # alineación: cuatro rayas como en Word; los glifos «⇤ ≡ ⇥ ≣» no se parecían entre sí
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            thick, left, width = max(1.5, size / 9), size * 0.12, size * 0.76
            for n, (start, length) in enumerate(lines):
                top = size * 0.2 + n * (size * 0.6 - thick) / 3
                painter.fillRect(QRectF(left + start * width, top, length * width, thick), tint)
            painter.end()
            return pixmap
        path = QPainterPath()
        path.addText(0, 0, QFont("Segoe UI", 40), glyph)
        box = path.boundingRect()
        if box.isEmpty():  # sin fuentes (pruebas sin pantalla): icono vacío
            return pixmap
        scale = min(size * 0.85 / box.width(), size * 0.8 / box.height())
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(size / 2, size / 2)
        painter.scale(scale, scale)
        painter.translate(-box.center())
        painter.fillPath(path, tint)
        painter.end()
        return pixmap

    normal_color = QColor(color)
    disabled_color = QColor(normal_color)
    disabled_color.setAlpha(round(normal_color.alpha() * 0.4))
    icon = QIcon(render(normal_color))
    icon.addPixmap(render(disabled_color), QIcon.Mode.Disabled)
    return icon


class _CenteredMenu(QMenu):
    """Submenú de símbolos cortos: pinta cada fila centrada horizontalmente en todo su ancho."""

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = theme.colors(bool(QApplication.instance().property("theme_dark")))
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor(c["edge"]), 1))
        painter.setBrush(QColor(c["card"]))
        painter.drawRoundedRect(box, 8, 8)
        active = self.activeAction()
        painter.setFont(self.font())
        pad = 5
        for action in self.actions():
            if not action.isVisible():
                continue
            rect = self.actionGeometry(action)
            row = QRect(pad, rect.top(), max(0, self.width() - 2 * pad), rect.height())
            if action.isSeparator():
                painter.fillRect(QRectF(row.left() + 6, row.center().y(), max(0, row.width() - 12), 1), QColor(c["line"]))
                continue
            if action is active and action.isEnabled():
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(c["sel"]))
                painter.drawRoundedRect(QRectF(row), 4, 4)
            painter.setPen(QColor(c["ink"] if action.isEnabled() else c["hint"]))
            painter.drawText(row, Qt.AlignmentFlag.AlignCenter, action.text())
        painter.end()


def grid(h=4, v=4):
    """Rejilla de botones de un grupo, sin márgenes."""
    g = QGridLayout()
    g.setContentsMargins(0, 0, 0, 0)
    g.setHorizontalSpacing(h)
    g.setVerticalSpacing(v)
    return g
