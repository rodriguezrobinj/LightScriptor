"""Cinta de herramientas y selector de capítulos."""

from pathlib import Path
import re
import threading
import time

import shiboken6
from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import (
    QAction, QActionGroup, QColor, QFont, QFontDatabase, QFontInfo, QIcon, QKeySequence, QPainter, QPainterPath,
    QPen, QPixmap, QShortcut,
)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLayout,
    QMenu, QSizePolicy, QStackedWidget, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTabBar, QToolButton,
    QVBoxLayout, QWidget,
)

from lnc.motor import convert
from lnc.editor import editor, speech
from lnc.editor.speech import RATES
from lnc.ventana import palette
from lnc.qt import qtk
from lnc.qt import theme
from lnc.qt.qtk import attach as _attach, label as _label, row as _row

from . import color_picker
from .settings import CHAPTER_WIDTHS, GLYPH, SMALL_GLYPH, WEB_TAGS
from .reviews import ECHO_KINDS, NAME_KINDS


# Rayas de los iconos de alineación: (inicio, largo) de cada una, en fracción del ancho
ALIGN_LINES = {theme.ICONS["left"]: [(0, 1), (0, 0.6), (0, 1), (0, 0.6)],
               theme.ICONS["center"]: [(0, 1), (0.2, 0.6), (0, 1), (0.2, 0.6)],
               theme.ICONS["right"]: [(0, 1), (0.4, 0.6), (0, 1), (0.4, 0.6)],
               theme.ICONS["justify"]: [(0, 1), (0, 1), (0, 1), (0, 1)]}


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


class RibbonMixin:
    """Muestra la cinta y ajusta sus controles al espacio."""

    def ribbon(self):
        """Cinta como la de Word: pestañas Inicio, Insertar, Revisar y Vista con sus grupos separados por una
        línea, botones grandes para lo principal y, a la derecha de las pestañas, siempre a la vista, en qué
        capítulo se está y a cuál ir. Repartida en pestañas cabe en 1366 px con el nombre de cada botón."""
        bar = self.ribbon_bar = QFrame(objectName="ribbon")
        column = QVBoxLayout(bar)
        column.setContentsMargins(10, 2, 10, 4)
        column.setSpacing(2)
        tabs, pages = self.ribbon_tabs, self.ribbon_pages = QTabBar(), QStackedWidget()
        tabs.setDrawBase(False)
        tabs.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # la hoja se queda con el foco al cambiar de pestaña
        tabs.currentChanged.connect(pages.setCurrentIndex)
        # Como Word: doble clic en una pestaña oculta la cinta (o la fija otra vez); oculta, un clic la muestra
        # encima de la hoja hasta un clic fuera o hasta usar uno de sus botones
        self.ribbon_pinned, self.pinned_at = True, 0.0
        self.ribbon_float = QFrame(self.win, objectName="ribbon")
        float_column = QVBoxLayout(self.ribbon_float)
        float_column.setContentsMargins(10, 2, 10, 4)
        self.ribbon_float.hide()
        tabs.tabBarDoubleClicked.connect(lambda _: self.pin_ribbon(not self.ribbon_pinned))
        tabs.tabBarClicked.connect(lambda _: self.ribbon_pinned or self.later("float_ribbon", 0, self.float_ribbon))
        # Solo mientras flota (float_ribbon): puesto siempre, miraba cada evento de la app, también los miles de
        # crear el editor
        self.ribbon_watch = qtk._Filter(self.win, self.outside_ribbon)
        # Botones que se quedan en su icono si la cinta no cabe (compact_to): (botón, texto, texto corto o None
        # si se queda en su glifo, nivel)
        self.compact, self.ribbon_level, self.ribbon_rows = [], 0, []
        self.glyphs = []  # (botón, glifo, tamaño): se vuelven a pintar al cambiar de tema (recolor)
        ink = self.colors["ink"]

        def big(button, icon):
            """Botón grande de Word: glifo arriba y nombre debajo."""
            self.glyphs.append((button, theme.ICONS[icon], GLYPH))
            button.setIcon(_glyph_icon(theme.ICONS[icon], self.glyph_color(theme.ICONS[icon])))
            button.setIconSize(QSize(GLYPH, GLYPH))
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)

        def tool(text, tip, action, checkable=False, font=None, short=None, level=1, icon=None, glyph=None):
            """Botón de la cinta: icon (clave de theme.ICONS) lo hace grande; glyph pone el glifo pequeño al lado
            del texto, dibujado como icono: como letra, «≡» o «⇥» apenas se veían."""
            button = QToolButton(objectName="tool")
            button.setText(text)
            button.setToolTip(tip)
            if short or (glyph and text):
                self.compact.append((button, text, short, level))
            if icon:
                big(button, icon)
            if glyph:
                self.glyphs.append((button, theme.ICONS[glyph], SMALL_GLYPH))
                button.setIcon(_glyph_icon(theme.ICONS[glyph], self.glyph_color(theme.ICONS[glyph]), SMALL_GLYPH))
                button.setIconSize(QSize(SMALL_GLYPH, SMALL_GLYPH))
                button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon if text
                                          else Qt.ToolButtonStyle.ToolButtonIconOnly)
            button.setCheckable(checkable)
            if font:
                button.setFont(font)
            button.clicked.connect(lambda: (self.drop_ribbon(), action(), self.focus_page(), self.update_tools()))
            return button

        def menu_tool(text, tip, items, icon=None):
            """Botón con menú («Símbolos»): items [(texto, acción)] y None para una línea separadora.
            Lleva el chevron vectorial del tema en lugar del triángulo «▾» de texto."""
            button = QToolButton(objectName="tool")
            button.setText(text.removesuffix(" ▾"))
            button.setToolTip(tip)
            button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            button.setProperty("drop", "big" if icon else "inline")
            if icon:
                big(button, icon)
            menu = QMenu(button)
            for item in items:
                if item is None:
                    menu.addSeparator()
                else:
                    menu.addAction(item[0], lambda fn=item[1]: (self.drop_ribbon(), fn(), self.focus_page(),
                                                                self.update_tools()))
            button.setMenu(menu)
            _attach(button, menu)
            return button, menu

        def page(name):
            widget = QWidget()
            row = QHBoxLayout(widget)
            row.setContentsMargins(0, 2, 0, 0)
            row.setSpacing(8)
            self.ribbon_rows.append(row)
            pages.addWidget(widget)
            tabs.addTab(name)

        def group(caption, *rows):
            """Grupo de la cinta: rejilla alineada (QLayout) o filas de botones con el nombre del grupo abajo y una
            línea vertical que lo separa del anterior."""
            row = self.ribbon_rows[-1]
            if row.count():
                line = QFrame(objectName="sep")
                line.setFixedWidth(1)
                row.addWidget(line)
            box = QVBoxLayout()
            box.setContentsMargins(2, 2, 2, 0)
            box.setSpacing(4)
            box.addStretch(1)
            if len(rows) == 1 and len(rows[0]) == 1 and isinstance(rows[0][0], QLayout):
                box.addLayout(rows[0][0])
            else:
                for widgets in rows:
                    line_box = QHBoxLayout()
                    line_box.setContentsMargins(0, 0, 0, 0)
                    line_box.setSpacing(4)
                    has_big = any(isinstance(w, QToolButton)
                                  and w.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextUnderIcon
                                  for w in widgets)
                    if has_big or len(rows) == 1:
                        line_box.addStretch(1)
                    for w in widgets:
                        if isinstance(w, QWidget):
                            line_box.addWidget(w, 0, Qt.AlignmentFlag.AlignTop if has_big
                                               else Qt.AlignmentFlag.AlignVCenter)
                        else:
                            line_box.addLayout(w)
                    line_box.addStretch(1)
                    box.addLayout(line_box)
            box.addStretch(1)
            label = _label(caption, "muted")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            box.addWidget(label)
            row.addLayout(box)
            return label

        def grid(h=4, v=4):
            g = QGridLayout()
            g.setContentsMargins(0, 0, 0, 0)
            g.setHorizontalSpacing(h)
            g.setVerticalSpacing(v)
            return g

        sheet = self.sheet
        bold_font, italic_font = QFont("Segoe UI", 11, QFont.Weight.Bold), QFont("Segoe UI", 11)
        italic_font.setItalic(True)
        underline_font, strike_font = QFont("Segoe UI", 11), QFont("Segoe UI", 10)
        underline_font.setUnderline(True)
        strike_font.setStrikeOut(True)

        page("Inicio")
        self.undo_btn = tool("Deshacer", "Deshacer (Ctrl+Z)", lambda: self.do("undo"), glyph="undo")
        self.redo_btn = tool("Rehacer", "Rehacer (Ctrl+Y)", lambda: self.do("redo"), glyph="redo")
        self.undo_btn.setEnabled(False)
        self.redo_btn.setEnabled(False)
        for button in (self.undo_btn, self.redo_btn):
            button.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        undo_col = QVBoxLayout()
        undo_col.setContentsMargins(0, 0, 0, 0)
        undo_col.setSpacing(4)
        undo_col.addStretch(1)
        undo_col.addWidget(self.undo_btn)
        undo_col.addWidget(self.redo_btn)
        undo_col.addStretch(1)
        self.find_btn = tool("Buscar", "Buscar y reemplazar en todos los capítulos (Ctrl+F, Ctrl+H)",
                             lambda: self.show_find_bar(False), icon="search")
        self.format_painter_btn = tool(
            "Copiar\nformato",
            "Copiar formato del cursor y aplicarlo a otro texto; doble clic lo deja fijo hasta Esc "
            "(Ctrl+Mayús+C, Ctrl+Mayús+V)",
            self.click_format_painter, True, icon="style")
        self._painter_dbl = False

        def painter_event(event):
            kind = event.type()
            if kind == QEvent.Type.MouseButtonDblClick and event.button() == Qt.MouseButton.LeftButton:
                self._painter_dbl = True
                self.drop_ribbon()
                self.double_click_format_painter()
                self.focus_page()
                self.update_tools()
                return True
            if kind == QEvent.Type.MouseButtonRelease and self._painter_dbl:
                self._painter_dbl = False
                return True
            return False

        qtk.watch(self.format_painter_btn, painter_event)
        paste_plain = tool("Sin\nformato", "Pegar sin formato: solo el texto, sin cursiva, colores ni enlaces "
                           "(Ctrl+Alt+V)", lambda: self.do("paste_plain"), icon="clear", short="Texto", level=1)
        paste_plain.setAccessibleName("Pegar sin formato")
        self.edit_group = group("Edición", [undo_col, self.find_btn, self.format_painter_btn, paste_plain])
        self.bold_btn = tool("N", "Negrita (Ctrl+N)", lambda: self.do("toggle_bold"), True, bold_font)
        self.italic_btn = tool("K", "Cursiva (Ctrl+K)", lambda: self.do("toggle_italic"), True, italic_font)
        self.case_btn = tool("Aa Mayúsculas", "Mayúsculas y minúsculas (Mayús+F3)", lambda: self.do("change_case"), short="Aa",
                             level=2)
        self.sup_btn = tool("x²", "Superíndice: 1.ᵉʳ, m² (Ctrl+Mayús+=)", lambda: self.do("toggle_sup"), True)
        self.caps_btn = tool("Vᴇʀs", "Versalitas: rangos, habilidades, sonidos en letra pequeña", lambda: self.do("toggle_small_caps"),
                             True)
        self.underline_btn = tool("S", "Subrayado (Ctrl+S)", lambda: self.do("toggle_underline"), True, underline_font)
        self.strike_btn = tool("abc", "Tachado", lambda: self.do("toggle_strike"), True, strike_font)
        self.sub_btn = tool("x₂", "Subíndice: H₂O (Ctrl+=)", lambda: self.do("toggle_sub"), True)
        # Misma rejilla para las dos filas de «Fuente»: la fila 2 arranca bajo «N» y con el mismo hueco entre botones
        font_grid = grid(h=3, v=4)
        for col, button in enumerate((self.bold_btn, self.italic_btn, self.underline_btn,
                                      self.strike_btn, self.sup_btn, self.sub_btn)):
            font_grid.addWidget(button, 0, col)
        font_grid.addLayout(_row(self.case_btn, self.caps_btn, 1, spacing=3), 1, 0, 1, 6)
        group("Fuente", [font_grid])
        def color_palette_tool(text, tip, reset_label, group, title, apply_color, current_color, fallback_color):
            """Botón con el selector de color común (color_picker): sigue el color/resaltado real en el cursor
            (marcado cuando hay color aplicado, sin colores fijos falsos en texto normal)."""
            button = QToolButton(objectName="tool")
            button.setText(text.removesuffix(" ▾"))
            button.setToolTip(tip)
            button.setCheckable(True)
            button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            button.setProperty("drop", "inline")
            menu = QMenu(button)
            button.setMenu(menu)
            _attach(button, menu)

            bar = color_picker.color_bar(button, lambda: current_color() or fallback_color())

            def sync():
                if not shiboken6.isValid(button):
                    return
                actual = current_color()
                button.setChecked(bool(actual))
                button.setToolTip(f"{tip} (actual: {actual})" if actual else f"{tip} ({reset_label})")
                bar()

            sheet.cursorPositionChanged.connect(sync)
            sheet.selectionChanged.connect(sync)

            def run(color):
                self.drop_ribbon()
                apply_color(color)
                self.focus_page()
                self.update_tools()
                sync()

            def rebuild():
                menu.clear()
                color_picker.fill_menu(menu, self.win, self.app, run, reset_label=reset_label, title=title,
                                       current=current_color(), groups=[group])
                sync()

            menu.aboutToShow.connect(rebuild)
            menu.aboutToHide.connect(sync)
            rebuild()
            return button, menu, sync

        # Letra, tamaño y color: como en Word, sobre lo elegido; salen en el libro como <span style>. En su pestaña:
        # en Inicio no cabían en 1366 px con el nombre de cada botón
        self.family_box = QComboBox()
        self.family_box.setToolTip("Tipo de letra de lo elegido (fuentes instaladas en el equipo)")
        self.family_box.setMinimumContentsLength(12)
        self.family_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.family_box.setMinimumWidth(135)
        self.family_box.setMaximumWidth(185)
        self.family_box.setMaxVisibleItems(16)
        self.family_box.setPlaceholderText("Letra")
        self.family_box.addItems(["(La del libro)"] + editor.system_families())
        self.family_box.setItemDelegate(_FontPreviewDelegate(self.family_box))
        self.family_box.view().setUniformItemSizes(True)
        self.family_box.view().setMinimumWidth(260)
        self.family_box.setCurrentIndex(-1)
        self.family_box.activated.connect(lambda n: (self.do("set_family", None if n == 0 else self.family_box.itemText(n)),
                                                     sheet.setFocus(), self.update_tools()))
        grow = tool("A⁺", "Agrandar la letra (Ctrl+Mayús+>)", lambda: self.do("grow_font", 1))
        shrink = tool("A⁻", "Reducir la letra (Ctrl+Mayús+<)", lambda: self.do("grow_font", -1))
        self.color_btn, _, self._sync_color = color_palette_tool(
            "Color ▾", "Color del texto elegido", "Automático", ("Tintas para texto", color_picker.INKS),
            "Color del texto", lambda c: self.do("set_color", c),
            self._cursor_color, lambda: self.colors["ink"])
        mono_font = QFont("Consolas", 10)
        self.mono_btn = tool("Mono", "Letra monoespaciada (<code>): pantallas de estado, mensajes de chat, texto del "
                             "sistema", lambda: self.do("toggle_mono"), True, mono_font)
        self.highlight_btn, _, self._sync_highlight = color_palette_tool(
            "Resaltado ▾", "Color de fondo del texto elegido, como un rotulador", "Sin resaltado",
            ("Tonos suaves", color_picker.SOFT_TONES), "Color de resaltado", lambda c: self.do("set_highlight", c),
            self._cursor_highlight, lambda: None)
        self.compact.append((self.highlight_btn, "Resaltado", "Fondo", 1))  # si la cinta no cabe
        self.family_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.mono_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        letter_grid = grid(h=4, v=4)
        letter_grid.addWidget(self.family_box, 0, 0, 1, 3)
        letter_grid.addWidget(self.mono_btn, 0, 3)
        letter_grid.addWidget(grow, 1, 0)
        letter_grid.addWidget(shrink, 1, 1)
        letter_grid.addWidget(self.color_btn, 1, 2)
        letter_grid.addWidget(self.highlight_btn, 1, 3)
        letter = ([letter_grid],)
        self.style = QComboBox()
        self.style.setToolTip("Estilo del párrafo")
        self.style.setMinimumWidth(92)
        self.style.activated.connect(lambda n: (self.do("set_paragraph_style", self.style.itemData(n)), sheet.setFocus(),
                                                self.update_tools()))
        # Las tres alineaciones, también dentro de un recuadro; sin texto: son tres y la cinta no da para más
        self.left_btn = tool("", "Alinear el párrafo a la izquierda", lambda: self.do("set_align", None), True,
                             glyph="left")
        self.center_btn = tool("", "Centrar el párrafo: cartas, carteles (Ctrl+E)", lambda: self.do("toggle_center"), True,
                               glyph="center")
        # Solo abre el editor de recuadros: tipo, borde y quitarlo están allí y en la pestaña «Recuadro»
        self.frame_btn = tool("Recuadro", "Editor de recuadros: crea uno nuevo (ventana de estado, carta, nota del "
                              "traductor, cita), mete en uno los párrafos seleccionados o edita el del cursor",
                              self.frame_dialog, True, glyph="frame")
        self.right_btn = tool("", "Alinear el párrafo a la derecha: firmas y fechas de cartas (Ctrl+D)",
                              lambda: self.do("toggle_right"), True, glyph="right")
        self.list_btn, _ = menu_tool("Lista ▾", "Lista de viñetas o numerada con los párrafos elegidos, como en Word. "
                                     "Intro en un elemento vacío sale de la lista", [
            ("●  Viñetas", lambda: self.do("set_list", "disc")), ("○  Viñetas huecas", lambda: self.do("set_list", "circle")),
            ("■  Viñetas cuadradas", lambda: self.do("set_list", "square")), None,
            ("1.  Numerada", lambda: self.do("set_list", "decimal")),
            ("a.  Letras minúsculas", lambda: self.do("set_list", "lower-alpha")),
            ("A.  Letras mayúsculas", lambda: self.do("set_list", "upper-alpha")),
            ("i.  Romanos en minúsculas", lambda: self.do("set_list", "lower-roman")),
            ("I.  Romanos", lambda: self.do("set_list", "upper-roman")), None,
            ("Quitar la lista", lambda: self.do("set_list", None))])
        self.justify_btn = tool("", "Justificar el párrafo: el texto llega a los dos márgenes", lambda: self.do("toggle_justify"),
                                True, glyph="justify")
        # Marcado si el párrafo del cursor sale con sangría en el EPUB; «Sangría en todos» es del libro: en «Diseño»
        self.indent_btn = tool("Sangría", "Pone o quita la sangría de la primera línea de los párrafos elegidos. "
                               "Marcado: el párrafo del cursor la lleva", lambda: self.do("toggle_indent", *self.indent_rule()),
                               True, icon="indent")
        para_grid = grid(h=3, v=4)
        para_grid.addWidget(self.style, 0, 0)
        for col, btn in enumerate((self.left_btn, self.center_btn, self.right_btn, self.justify_btn), 1):
            para_grid.addWidget(btn, 0, col)
        para_grid.addLayout(_row(self.frame_btn, self.list_btn,
                                 tool("Unir", "Une el párrafo con el siguiente: arregla uno partido por un salto de página (Ctrl+J)",
                                      lambda: self.do("join_next"), level=2, glyph="join"),
                                 1, spacing=3), 1, 0, 1, 5)
        group("Párrafo", [para_grid])

        page("Formato")
        group("Letra", *letter)
        styles, _ = menu_tool("Estilos ▾", "Estilos de párrafo del libro", [
            ("Nuevo estilo desde el párrafo…", self.new_named_style),
            ("Modificar estilo…", self.modify_named_style),
            ("Administrar estilos…", self.manage_named_styles),
        ])
        group("Estilos", [styles])
        group("Limpiar", [tool("Borrar\nformato", "Quita cursiva, negrita, subrayado, tamaño, color, resaltado y "
                               "monoespaciado de lo elegido; los enlaces y el furigana se quedan",
                               lambda: self.do("clear_format"), icon="clear", short="Borrar"),
                          tool("Párrafo\nnormal", "Restablece los párrafos elegidos a párrafo normal: sin recuadro, lista, "
                               "alineación, espaciado, clase del original ni formato de letra",
                               lambda: self.on_sheet(self.sheet.reset_paragraph), icon="reset", short="Normal")])
        spacing, _ = menu_tool("Espaciado", "Espacio arriba o abajo de los párrafos elegidos (dedicatorias, cartas, "
                               "cambios suaves de escena) sin meter párrafos vacíos", [
            ("Normal", lambda: self.on_sheet(lambda: self.sheet.set_spacing(False, False))),
            ("Espacio arriba", lambda: self.on_sheet(lambda: self.sheet.set_spacing(True, False))),
            ("Espacio abajo", lambda: self.on_sheet(lambda: self.sheet.set_spacing(False, True))),
            ("Espacio arriba y abajo", lambda: self.on_sheet(lambda: self.sheet.set_spacing(True, True)))],
            icon="spacing")
        group("Sangría y saltos", [self.indent_btn, spacing, tool("Salto de\nlínea", "Nueva línea dentro del mismo párrafo, como "
                                                         "en una carta o un poema (Mayús+Intro)",
                                                         lambda: self.do("insert_line_break"), icon="newline",
                                                         short="Salto")])
        group("Japonés", [tool("Furigana", "Lectura pequeña encima de un nombre o una palabra japonesa (<ruby>): "
                                           "elige el texto y escribe su lectura. Con el cursor en uno, cambia su "
                                           "lectura o, vacía, lo quita", lambda: self.add_ruby(), icon="ruby")])
        openings = self.book_openings()
        if openings:  # EPUB de entrada: sus clases de párrafo, para no escribir <p class="…"> en el código
            classes, _ = menu_tool("Estilo del\noriginal ▾", "Clases de párrafo que usa el libro (sin sangría, "
                                   "centrado, espacio arriba…): al párrafo del cursor o a los elegidos",
                                   [("Párrafo normal (sin clase)", lambda: self.on_sheet(lambda: self.sheet.set_opening("")))]
                                   + [None] + [(label, lambda o=opening: self.on_sheet(lambda: self.sheet.set_opening(o)))
                                               for label, opening in openings], icon="style")
            group("Original", [classes])

        self.design_tab(page, group, tool, menu_tool)

        page("Insertar")
        self.symbols_btn, _ = menu_tool("Símbolos", "Raya, comillas, signos de apertura y tipografía española", [
            ("— Raya\tCtrl+Alt+-", lambda: self.do("insert_symbol", "—")),
            ("… Puntos suspensivos\tCtrl+Alt+.", lambda: self.do("insert_symbol", "…")),
            ("« » Comillas\tCtrl+Alt+Q", lambda: self.do("wrap", "«", "»")),
            ("— — Inciso de diálogo\tCtrl+Alt+D", lambda: self.do("wrap", "—", "—")),
            ("¿ ? Pregunta", lambda: self.do("wrap", "¿", "?")), ("¡ ! Exclamación", lambda: self.do("wrap", "¡", "!")),
            ("– Semirraya, para rangos (10–20)", lambda: self.do("insert_symbol", "–")),
            ("Espacio duro: no parte «Capítulo 1» ni «100 %»\tCtrl+Mayús+Espacio",
             lambda: self.do("insert_symbol", "\u00a0")), None,
            ("Corregir tipografía del capítulo", lambda: self.on_sheet(self.fix_typography))], icon="symbols")
        # Los de habilidades, rangos y ventanas de sistema; los corchetes rodean lo elegido, como las comillas
        light = _CenteredMenu("Símbolos de novela ligera", self.symbols_btn.menu())
        light.setObjectName("centeredMenu")
        self.symbols_btn.menu().insertMenu(self.symbols_btn.menu().actions()[-1], light)
        for glyph in ("★", "☆", "♪", "♥", "♦", "♠", "♣", "※", "❖"):
            light.addAction(glyph, lambda g=glyph: (self.drop_ribbon(), self.do("insert_symbol", g), self.focus_page()))
        light.addSeparator()
        for opening, closing in (("【", "】"), ("『", "』"), ("「", "」")):
            light.addAction(f"{opening} {closing}", lambda a=opening, b=closing: (self.drop_ribbon(), self.do("wrap", a, b),
                                                                                  self.focus_page()))
        self.snippets_btn, self.snippets_menu = menu_tool(
            "Fragmentos", "Insertar fragmentos guardados de la serie o guardar la selección actual como fragmento",
            [], icon="files")
        self.snippets_menu.aboutToShow.connect(self.fill_snippets_menu)
        self.fill_snippets_menu()
        # «Enlace» con el texto: en «Estructura» (con los capítulos) no se buscaba ahí
        group("Texto y símbolos", [self.symbols_btn, self.snippets_btn,
                                   tool("Nota…", "Nota al pie: se escribe en un cuadro; en el EPUB sale al tocar su llamada. Con "
                                        "el cursor en una nota, la edita", self.note_dialog, icon="note"),
                                   tool("Enlace", "Enlace en el texto elegido: a una página web o a otro capítulo del libro "
                                        "(Ctrl+Alt+K)", self.show_link_bar, icon="link")])
        # Un botón con menú: dos botones grandes ensanchaban «Insertar» más que la pantalla de 1366 px
        self.picture_btn, _ = menu_tool("Imagen", "Imagen tras el párrafo del cursor; también se pega una copiada "
                                        "(Ctrl+V)", [
            ("Desde un archivo…", lambda: self.on_sheet(self.insert_image)),
            ("Página del original que se ve a la derecha", lambda: self.on_sheet(self.page_as_image))], icon="image")
        group("Ilustraciones y tabla", [self.picture_btn,
                                        tool("Tabla…", "Editor visual de tablas (pantallas de estado, fichas, listas de objetos): "
                                             "crea una tabla nueva o edita la del cursor", self.table_dialog, icon="table")])
        # un botón con menú: dos grandes ensanchaban «Insertar» más que la pantalla
        chapter_tools, _ = menu_tool("Capítulo", "Una página nueva, dividir el capítulo en el cursor, unirlo con el "
                                     "siguiente (su título queda como subtítulo: en la lista vuelve a ser capítulo) o un "
                                     "capítulo nuevo con el título oculto (en el índice, no en la página)", [
            ("Página nueva…   (créditos, nota del traductor: un capítulo propio)", self.new_page),
            ("Dividir el capítulo aquí", self.show_split_bar),
            ("Unir con el capítulo siguiente   (su título queda como subtítulo)", self.merge_next),
            ("Título oculto…   (capítulo de solo una ilustración: «Contenido», un mapa)", self.hidden_title_dialog)],
            icon="split")
        group("Estructura", [chapter_tools])

        page("Revisar")
        self.changes_btn, self.changes_menu = menu_tool("Cambios", "Párrafos que editaste en este capítulo", [
            ("Cambio siguiente\tF7", self.next_change),
            ("Ver todos los cambios…", self.show_all_changes),
            ("Volver al original", lambda: self.on_sheet(self.restore_current))],
            icon="changes")
        self.issues_btn, self.issues_menu = menu_tool("Avisos", "Avisos del informe de calidad en este capítulo", [
            ("Aviso siguiente\tF8", self.next_any_issue),
            ("Diálogos sospechosos (F8 para el siguiente)", self.next_dialog),
            ("Glosario y nombres (F8 para el siguiente)", lambda: self.next_of(NAME_KINDS)),
            ("Ecos y repeticiones (F8 para el siguiente)", lambda: self.next_of(ECHO_KINDS))], icon="warn")
        for menu in (self.changes_menu, self.issues_menu):  # primera línea: el recuento, que no se pulsa
            info = QAction("", menu)
            info.setEnabled(False)
            menu.insertAction(menu.actions()[0], info)
            menu.insertSeparator(menu.actions()[1])
        self.changes_menu.addSeparator()
        self.show_changes_action = self.changes_menu.addAction("Mostrar cambios")
        self.show_changes_action.setCheckable(True)
        self.show_changes_action.toggled.connect(self.set_show_changes)
        self.comments_btn, self.comments_menu = menu_tool("Comentario", "Comentarios del revisor en los párrafos: se ven "
                                                          "de fondo amarillo, salen en el informe y al exportarlo", [
            ("Añadir o editar comentario…", self.comment_here),
            ("Comentario siguiente", self.next_comment), None,
            ("Quitar los comentarios de este capítulo…", self.clear_comments)], icon="comment")
        info = QAction("", self.comments_menu)
        info.setEnabled(False)
        self.comments_menu.insertAction(self.comments_menu.actions()[0], info)
        self.comments_menu.insertSeparator(self.comments_menu.actions()[1])
        self.bookmarks_btn, _ = menu_tool("Marcador", "Marcadores «por revisar» en párrafos, ilustraciones, "
                                          "separadores, tablas y recuadros: bandera en el margen, no salen en el EPUB", [
            ("Marcar o desmarcar\tCtrl+F2", self.toggle_bookmark),
            ("Marcar con nota…", self.bookmark_note),
            ("Marcador siguiente\tF2", self.next_bookmark), None,
            ("Ver todos los marcadores…", self.bookmarks_dialog)], icon="bookmark")
        group("Revisión", [self.changes_btn, self.issues_btn, self.comments_btn, self.bookmarks_btn])
        self.grammar_btn, _ = menu_tool("Gramática", "LanguageTool revisa la gramática del capítulo abierto y F8 pasa "
                                        "por sus avisos (el motor se elige en Opciones → Ortografía)", [
            ("Revisar este capítulo", self.check_chapter_grammar),
            ("Aviso de gramática siguiente", self.next_grammar)])
        corr_grid = grid(h=4, v=4)
        corr_grid.addWidget(tool("Ortografía", "Siguiente palabra subrayada desde el cursor, con sus sugerencias "
                                 "(Alt+F7)", self.next_misspelling, glyph="spell", level=2),
                            0, 0, Qt.AlignmentFlag.AlignLeft)
        corr_grid.addWidget(tool("Diccionario…", "Las palabras que la ortografía da por buenas en este libro y su serie: "
                                 "añadir, quitar, importar y exportar", self.dictionary_dialog, glyph="spell", level=2),
                            0, 1, Qt.AlignmentFlag.AlignLeft)
        corr_grid.addWidget(self.grammar_btn, 1, 0, Qt.AlignmentFlag.AlignLeft)
        group("Corrección", [corr_grid])
        self.assistant_btn = QToolButton(objectName="tool")
        self.assistant_btn.setText("IA")
        self.assistant_btn.setToolTip("Asistente IA sobre la selección o el párrafo del cursor")
        self.assistant_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.assistant_btn.setProperty("drop", "big")
        big(self.assistant_btn, "scene")
        assistant_menu = self.build_assistant_menu()
        self.assistant_btn.setMenu(assistant_menu)
        _attach(self.assistant_btn, assistant_menu)
        group("Asistente", [self.assistant_btn])
        group("Estadísticas", [tool("Estadísticas…", "Palabras, párrafos, minutos de lectura y diálogo del capítulo y "
                                  "del libro", lambda: self.flush_web(self.show_stats) if self.web_on else self.show_stats(),
                                  icon="stats"),
                               tool("Metas y\nestadísticas…", "Metas de escritura y palabras escritas por día",
                                    self.show_writing_goals, icon="stats")])
        self.read_btn = tool("Leer", "Leer en voz alta desde el párrafo del cursor, para corregir de oído "
                             "(Esc, un clic o el mismo botón para parar)", self.toggle_reading, True, icon="read")
        self.rate_box = QComboBox()
        self.rate_box.addItems(list(RATES))
        self.rate_box.setToolTip("Velocidad de «Leer»: más lenta para corregir de oído, más rápida para repasar")
        saved = self.app.settings.get("speech_rate")
        self.rate_box.setCurrentText(saved if saved in RATES else "Normal")
        self.rate_box.activated.connect(lambda n: (self.set_speech_rate(self.rate_box.itemText(n)), sheet.setFocus()))
        self.voice_box = _VoiceBox(self.app.settings)
        self.voice_box.activated.connect(lambda n: (self.set_speech_voice(self.voice_box.itemData(n)), self.focus_page()))

        # en columna, sin rótulos al lado: con ellos la cinta no cabía en 800 px (el grupo ya se llama «Voz»)
        speech_controls = QVBoxLayout()
        speech_controls.setContentsMargins(0, 0, 0, 0)
        speech_controls.setSpacing(4)
        speech_controls.addStretch(1)
        speech_controls.addWidget(self.rate_box)
        speech_controls.addWidget(self.voice_box)
        speech_controls.addStretch(1)
        group("Voz", [self.read_btn, speech_controls])

        page("Vista")
        self.nav_btn = tool("Navegación", "Panel con la navegación del capítulo y el glosario de la serie (F9)",
                            self.toggle_nav, True, icon="nav")
        self.files_btn = tool("Archivos", "Explorador de archivos del EPUB, como el de Calibre: texto, estilos, imágenes, "
                              "tipos de letra y lo demás", self.toggle_files, True, icon="files")
        # Casillas apiladas en dos filas, como «Mostrar» en Word; van a la par con los menús y se recuerdan
        self.show_changes_box = QCheckBox("Mostrar cambios")
        self.show_changes_box.setToolTip("Marca en la hoja los párrafos que editaste")
        self.show_changes_box.toggled.connect(self.show_changes_action.setChecked)
        self.show_changes_action.toggled.connect(self.show_changes_box.setChecked)
        # Original, EPUB y hoja web con fondo oscuro y letra clara (las ilustraciones, tal cual): sigue «Vistas en oscuro»
        self.side_dark = bool(self.app.dark_var.get() or self.app.settings.get("editor_dark", False))
        self.dark_box = QCheckBox("Vistas en oscuro")
        self.dark_box.setToolTip("Original, EPUB y hoja web con fondo oscuro y letra clara, como el modo noche de los "
                                 "lectores; las ilustraciones no cambian. Con el tema oscuro, la hoja web ya lo está")
        self.dark_box.setChecked(self.side_dark)
        self.dark_box.toggled.connect(self.set_side_dark)
        checks = QVBoxLayout()
        checks.setContentsMargins(theme.SPACE["gap"], 0, 0, 0)
        checks.setSpacing(theme.SPACE["gap"])
        checks.addStretch(1)
        checks.addWidget(self.show_changes_box)
        checks.addWidget(self.dark_box)
        checks.addStretch(1)
        self.marks_btn = tool("Marcas", "Marcas de formato, como ¶ en Word: · espacios, ° espacios duros, ↵ saltos de "
                              "línea, ¶ fin de párrafo y # anclas", self.toggle_marks, True, icon="marks")
        group("Mostrar", [self.nav_btn, self.files_btn, self.marks_btn, checks])
        self.side_btn = tool("Panel\nlateral", "Muestra u oculta el panel de la derecha (original, EPUB, hoja web)",
                             self.toggle_side, True, icon="side")
        self.side_btn.setChecked(True)
        group("Ventana", [tool("Concentración", "Modo concentración: solo la hoja a pantalla completa (F11)",
                               self.toggle_focus, icon="focus"), self.side_btn])

        # Pestaña contextual: solo visible mientras el cursor esté dentro de una tabla (update_table_tab)
        self.table_tab = tabs.count()
        page("Tabla")
        rc_grid = grid(h=4, v=4)
        for col, w in enumerate((
            tool("Fila arriba", "Insertar una fila vacía encima de la del cursor",
                 lambda: self.on_sheet(lambda: self.sheet.insert_row(True)), glyph="menu_open", level=1),
            tool("Fila abajo", "Insertar una fila vacía debajo de la del cursor",
                 lambda: self.on_sheet(lambda: self.sheet.insert_row(False)), glyph="menu", level=1),
            tool("Eliminar fila", "Eliminar la fila del cursor (si es la última, quita la tabla)",
                 lambda: self.on_sheet(self.sheet.delete_row), glyph="minus", level=1),
        )):
            rc_grid.addWidget(w, 0, col, Qt.AlignmentFlag.AlignLeft)
        for col, w in enumerate((
            tool("Columna izq.", "Insertar una columna vacía a la izquierda de la del cursor",
                 lambda: self.on_sheet(lambda: self.sheet.insert_column(True)), glyph="prev", level=1),
            tool("Columna der.", "Insertar una columna vacía a la derecha de la del cursor",
                 lambda: self.on_sheet(lambda: self.sheet.insert_column(False)), glyph="next", level=1),
            tool("Eliminar col.", "Eliminar la columna del cursor (si es la última, quita la tabla)",
                 lambda: self.on_sheet(self.sheet.delete_column), glyph="minus", level=1),
        )):
            rc_grid.addWidget(w, 1, col, Qt.AlignmentFlag.AlignLeft)
        group("Filas y columnas", [rc_grid])
        self.table_merge_btn = tool("Unir celdas", "Unir las celdas elegidas en una: a lo ancho, a lo alto o un rectángulo",
                                    lambda: self.on_sheet(self.sheet.merge_cells), glyph="join", level=1)
        self.table_split_btn = tool("Separar celdas", "Separar la celda unida del cursor en sus celdas",
                                    lambda: self.on_sheet(self.sheet.split_cell), glyph="split", level=1)
        self.table_valign_btn, _ = menu_tool(
            "Alinear en la celda ▾", "Alineación vertical del texto dentro de la celda", [
                ("Arriba", lambda: self.on_sheet(lambda: self.sheet.valign_cells("a"))),
                ("En medio", lambda: self.on_sheet(lambda: self.sheet.valign_cells("m"))),
                ("Abajo", lambda: self.on_sheet(lambda: self.sheet.valign_cells("b"))),
                None,
                ("Centrado en medio (horizontal y vertical)", lambda: self.on_sheet(self.sheet.center_cells)),
            ])
        self.table_cell_bg_btn, self.table_cell_bg_menu = menu_tool(
            "Color celda ▾", "Color de fondo de las celdas seleccionadas", [])
        self.table_cell_bg_menu.addAction("Sin color", lambda: self.on_sheet(lambda: self.sheet.set_cell_bg(None)))
        self.table_cell_bg_menu.addSeparator()
        for label, hex_col in (("Azul noche", "#001248"), ("Pizarra", "#1a2433"), ("Crema", "#fbf6e9"),
                               ("Gris suave", "#ececec"), ("Verde suave", "#e8f5e9"), ("Rojo suave", "#fdecea")):
            self.table_cell_bg_menu.addAction(
                label, lambda c=hex_col: self.on_sheet(lambda: self.sheet.set_cell_bg(c)))
        cells_grid = grid(h=4, v=4)
        cells_grid.addWidget(self.table_merge_btn, 0, 0, Qt.AlignmentFlag.AlignLeft)
        cells_grid.addWidget(self.table_split_btn, 0, 1, Qt.AlignmentFlag.AlignLeft)
        cells_grid.addWidget(self.table_valign_btn, 1, 0, Qt.AlignmentFlag.AlignLeft)
        cells_grid.addWidget(self.table_cell_bg_btn, 1, 1, Qt.AlignmentFlag.AlignLeft)
        group("Celdas", [cells_grid])
        self.table_head_btn = tool("Cabecera", "Primera fila de cabecera (negrita y sombreada)",
                                   lambda: self.on_sheet(self.sheet.toggle_head), True, icon="files")
        self.table_borders_btn, borders_menu = menu_tool(
            "Bordes", "Bordes y estilo de borde de la tabla",
            [(name, lambda n=name: self.on_sheet(lambda: self.sheet.quick_borders(n)))
             for name in convert.BORDER_PRESETS],
            icon="frame")
        borders_menu.addSeparator()
        bstyle_menu = borders_menu.addMenu("Estilo de borde")
        for code, label in (("", "Sólido"), *convert.TABLE_BORDER_STYLES.items()):
            bstyle_menu.addAction(label, lambda b=code: self.on_sheet(lambda: self.sheet.set_table_border_style(b)))
        cell_b_menu = borders_menu.addMenu("Celdas elegidas")
        for label, edge, spec in (
            ("Sin borde arriba", "top", {"style": "none"}),
            ("Sin borde abajo", "bottom", {"style": "none"}),
            ("Sin borde izquierda", "left", {"style": "none"}),
            ("Sin borde derecha", "right", {"style": "none"}),
            ("Sin bordes (selección)", "all", {"style": "none"}),
        ):
            cell_b_menu.addAction(label, lambda e=edge, s=spec: self.on_sheet(lambda: self.sheet.set_cell_borders(e, s)))
        cell_b_menu.addSeparator()
        for label, edge, spec in (
            ("Borde arriba (sólido)", "top", {"style": "solid", "width": 1, "color": ""}),
            ("Borde abajo (sólido)", "bottom", {"style": "solid", "width": 1, "color": ""}),
            ("Borde abajo (doble)", "bottom", {"style": "double", "width": 3, "color": ""}),
            ("Borde exterior", "outer", {"style": "solid", "width": 1, "color": ""}),
            ("Todos los bordes", "all", {"style": "solid", "width": 1, "color": ""}),
        ):
            cell_b_menu.addAction(label, lambda e=edge, s=spec: self.on_sheet(lambda: self.sheet.set_cell_borders(e, s)))
        cell_b_menu.addSeparator()
        cell_b_menu.addAction("Restablecer bordes de la selección",
                              lambda: self.on_sheet(lambda: self.sheet.set_cell_borders("reset")))
        borders_menu.addSeparator()
        borders_menu.addAction("Bordes individuales…", lambda: self.table_dialog(borders_tab=True))
        self.table_style_btn, self.table_style_menu = menu_tool(
            "Estilo", "Aspecto visual, ancho y posición de la tabla en la hoja y en el EPUB", [], icon="style")
        style_group = QActionGroup(self.table_style_menu)
        style_group.setExclusive(True)
        self.table_style_actions = {}
        for code, label in (("", "Normal"), *convert.TABLE_STYLES.items()):
            action = self.table_style_menu.addAction(
                label, lambda s=code: (self.drop_ribbon(), self.on_sheet(lambda: self.sheet.set_table_style(s)),
                                       self.focus_page(), self.update_tools()))
            action.setCheckable(True)
            action.setChecked(code == "")
            style_group.addAction(action)
            self.table_style_actions[code] = action
        self.table_style_menu.addSeparator()
        layout_menu = self.table_style_menu.addMenu("Ancho y posición")
        for label, w, p in (("100 % (ancho completo)", 100, ""),
                            ("80 % centrada", 80, "pos-centro"),
                            ("60 % centrada", 60, "pos-centro"),
                            ("80 % a la derecha", 80, "pos-derecha")):
            layout_menu.addAction(label, lambda w=w, p=p: self.on_sheet(lambda w=w, p=p: self.sheet.set_table_layout(w, p)))
        group("Formato", [self.table_head_btn, self.table_borders_btn, self.table_style_btn])
        # pequeños, en dos filas: con botones grandes era la pestaña más ancha y la cinta no cabía en 1366 px
        self.table_to_frame_btn = tool(
            "Convertir a recuadro", "Convertir esta tabla en un recuadro",
            lambda: self.on_sheet(lambda: (self.sheet.table_to_frame(), self.update_tools())), glyph="frame", level=1)
        table_grid = grid(h=4, v=4)
        table_grid.addWidget(tool("Editar tabla…", "Editor visual de la tabla actual", self.table_dialog, glyph="table",
                                  level=1), 0, 0, Qt.AlignmentFlag.AlignLeft)
        table_grid.addWidget(self.table_to_frame_btn, 0, 1, Qt.AlignmentFlag.AlignLeft)
        table_grid.addWidget(tool("Quitar tabla", "Quitar la tabla entera del texto",
                                  lambda: self.on_sheet(self.sheet.delete_table), glyph="close", level=1),
                             1, 0, Qt.AlignmentFlag.AlignLeft)
        group("Tabla", [table_grid])
        tabs.setTabVisible(self.table_tab, False)

        # Pestaña contextual: solo visible mientras el cursor esté dentro de un recuadro (update_frame_tab)
        self.frame_tab = tabs.count()
        page("Recuadro")
        self.frame_kind_btn, self.frame_kind_menu = menu_tool(
            "Tipo", "Tipo de recuadro en el EPUB y en la hoja", [], icon="frame")
        kind_group = QActionGroup(self.frame_kind_menu)
        kind_group.setExclusive(True)
        self.frame_kind_actions = {}
        for code, label in (("", "Normal"), *convert.BOX_KINDS.items()):
            action = self.frame_kind_menu.addAction(
                label, lambda k=code: (self.drop_ribbon(), self.on_sheet(lambda: self.sheet.set_frame_kind(k)),
                                       self.focus_page(), self.update_tools()))
            action.setCheckable(True)
            action.setChecked(code == "")
            kind_group.addAction(action)
            self.frame_kind_actions[code] = action
        group("Tipo", [self.frame_kind_btn])
        self.frame_border_btn, self.frame_border_menu = menu_tool(
            "Borde", "Borde del recuadro en el EPUB y en la hoja", [], icon="style")
        border_group = QActionGroup(self.frame_border_menu)
        border_group.setExclusive(True)
        self.frame_border_actions = {}
        for code, label in (("", "De su tipo"), *convert.FRAME_BORDERS.items()):
            action = self.frame_border_menu.addAction(
                label, lambda b=code: (self.drop_ribbon(), self.on_sheet(lambda: self.sheet.set_frame_border(b)),
                                       self.focus_page(), self.update_tools()))
            action.setCheckable(True)
            action.setChecked(code == "")
            border_group.addAction(action)
            self.frame_border_actions[code] = action
        group("Borde", [self.frame_border_btn])
        self.frame_to_table_btn = tool(
            "Convertir a tabla", "Convertir este recuadro en una tabla",
            lambda: self.on_sheet(lambda: (self.sheet.frame_to_table(), self.update_tools())), glyph="table", level=1)
        frame_grid = grid(h=4, v=4)
        frame_grid.addWidget(tool("Editar recuadro…", "Editor visual del recuadro actual", self.frame_dialog, glyph="frame",
                                  level=1), 0, 0, Qt.AlignmentFlag.AlignLeft)
        frame_grid.addWidget(tool("Salir del recuadro", "Insertar un párrafo normal debajo del recuadro",
                                  self.exit_frame, glyph="newline", level=1), 0, 1, Qt.AlignmentFlag.AlignLeft)
        frame_grid.addWidget(self.frame_to_table_btn, 1, 0, Qt.AlignmentFlag.AlignLeft)
        frame_grid.addWidget(tool("Quitar recuadro", "Sacar todos los párrafos de este recuadro",
                                  lambda: self.on_sheet(self.sheet.unframe_box), glyph="close", level=1),
                             1, 1, Qt.AlignmentFlag.AlignLeft)
        group("Recuadro", [frame_grid])
        tabs.setTabVisible(self.frame_tab, False)

        for row in self.ribbon_rows:
            row.addStretch(1)

        # A la derecha de las pestañas, como «Compartir» en Word: dónde estás y a dónde ir, en cualquier pestaña.
        # Sin ◀ ▶: ya están bajo la página del PDF (◀◀ ▶▶) y con Ctrl+RePág y Ctrl+AvPág
        QShortcut(QKeySequence("Ctrl+PgUp"), self.win, lambda: self.step_section(-1))
        QShortcut(QKeySequence("Ctrl+PgDown"), self.win, lambda: self.step_section(1))
        self.chapter_btn = QToolButton(objectName="menu")  # ▾ como los demás botones con menú
        self.chapter_btn.setToolTip("Ir a otro capítulo")
        self.back_btn = self.history_button("←", "Atrás (Alt+←)", "Atrás", -1)
        self.forward_btn = self.history_button("→", "Adelante (Alt+→)", "Adelante", 1)
        self.review_btn = tool("✓", "Marca el capítulo como revisado y pasa al siguiente sin revisar (Ctrl+Intro)",
                               self.toggle_reviewed, True)
        # fijo: el tema solo nombra al mostrarse un botón sin letras, y este pasa de «✓ Revisado · 3/25» a «✓» al
        # compactarse la cinta (abierto ancho y luego estrechado, el lector leía «marca de verificación»)
        self.review_btn.setAccessibleName("Marca el capítulo como revisado y pasa al siguiente sin revisar")
        self.tabs_row = _row(tabs, 1, self.back_btn, self.forward_btn, self.chapter_btn, self.review_btn, spacing=6)
        column.addLayout(self.tabs_row)
        column.addWidget(pages)
        self.chapters_popup()
        if self.app.settings.get("editor_marks"):  # las marcas de formato, como se dejaron
            self.marks_btn.setChecked(True)
            sheet.show_marks(True)
        return bar

    def set_indent_all(self, on):
        """«Sangría en todos»: opción del libro (se guarda en la revisión); EPUB, hoja web y vista previa la toman."""
        if self.closed or bool(self.app.indent_all_var.get()) == on:
            return
        self.app.indent_all_var.set(on)
        self.files_written = False
        self.app.save_review()
        self._redraw_css_previews()
        self.app.update_preview()
        self.apply_indent_rule()

    def apply_indent_rule(self):
        """La hoja dibuja la sangría con la regla del libro de ahora («Sangría en todos», estilo): sus capítulos
        abiertos también."""
        self.sheet.indent_rule = self.indent_rule()
        for page in self.pages.values():
            self.sheet.refresh_indents(page["doc"])
        self.update_tools()

    def heading_style(self):
        """Especificación visual de los títulos en «Hoja» según el estilo, letra, plantilla y CSS del EPUB."""
        app = self.app
        book = app.book
        return editor.book_heading_style(
            style=app.style_var.get(),
            title_style=app.title_style_var.get(),
            font=app.font_var.get(),
            font_file=app.font_file_var.get(),
            heading_font=app.heading_font_var.get(),
            heading_font_file=app.heading_font_file_var.get(),
            template=app.template,
            css_override=(book.css_overrides or {}).get("OEBPS/style.css", ""),
            origin=bool(book.origin),
        )

    def apply_heading_style(self, force=False):
        """Aplica el estilo EPUB de los títulos a la hoja y a todos los capítulos ya abiertos del editor."""
        if self.closed or not hasattr(self, "sheet") or not shiboken6.isValid(self.sheet):
            return
        style = self.heading_style()
        if not force and style == self.sheet.heading_style:
            return
        self.sheet.heading_style = style
        seen = set()
        for page in self.pages.values():
            doc, look = page["doc"], page["look"]
            seen.add(id(look))
            look.heading_style = style
            self.sheet.refresh_headings(doc)
            look.rehighlight()
        if self.sheet.look is not None and id(self.sheet.look) not in seen:
            self.sheet.look.heading_style = style
            self.sheet.refresh_headings(self.sheet.document())
            self.sheet.look.rehighlight()
        self.sheet.settle_shown()
        self.sheet.viewport().update()

    def indent_rule(self):
        """(text-indent de un párrafo normal, ¿sin él tras un título?) con el CSS que llevará el libro: estilo,
        «Sangría en todos» y lo escrito en la pestaña CSS (convert.paragraph_indent). Un EPUB de entrada, su CSS."""
        book = self.app.book
        if book.origin:
            css = editor.formats.CSS
            return (css.props("p", []).get("text-indent", "0") if css else "0"), False
        app = self.app
        css = convert.indent_css(convert.BASE_CSS + convert.STYLES.get(app.style_var.get(), convert.STYLES["Clásico"])
                                 + convert.TITLE_STYLES.get(app.title_style_var.get(), "")
                                 + convert.TOC_STYLES.get(app.toc_style_var.get(), ""), app.indent_all_var.get())
        return convert.paragraph_indent(convert.own_css(css, (book.css_overrides or {}).get("OEBPS/style.css", "")))

    def sync_indent_all(self):
        """La casilla, con la opción del libro abierto; un EPUB de entrada conserva su CSS: no se puede usar."""
        self.sheet.indent_rule = self.indent_rule()
        with QSignalBlocker(self.indent_all_box):
            self.indent_all_box.setChecked(bool(self.app.indent_all_var.get()))
        self.indent_all_box.setEnabled(not self.app.book.origin)

    def recolor(self, dark):
        """Tema cambiado con el editor abierto: iconos de la cinta, colores de la hoja, código y panel de archivos."""
        self.colors = theme.colors(dark)
        editor.formats.LINK_COLOR = self.colors["acc"]
        self.sheet.tags = theme.editor_tags(dark)
        self.sheet.dark = bool(dark)
        seen = set()
        for page in self.pages.values():
            seen.add(id(page["look"]))
            page["look"].dark = bool(dark)
            page["look"].set_tags(self.sheet.tags)
        if id(self.sheet.look) not in seen:
            self.sheet.look.dark = bool(dark)
            self.sheet.look.set_tags(self.sheet.tags)
        self.sheet.viewport().update()
        self.code.set_colors(theme.code_colors(dark))
        self.recolor_css_panel(dark)
        if self.show_changes_action.isChecked():  # lo puesto y lo quitado, con los colores del tema
            self.set_show_changes(True)
        for n in range(self.files.topLevelItemCount()):
            group_item = self.files.topLevelItem(n)
            for m in range(group_item.childCount()):
                group_item.child(m).setForeground(1, QColor(self.colors["muted"]))
        if hasattr(self, "glossary_tree") and shiboken6.isValid(self.glossary_tree):
            muted = QColor(self.colors["muted"])
            for n in range(self.glossary_tree.topLevelItemCount()):
                group_item = self.glossary_tree.topLevelItem(n)
                for m in range(group_item.childCount()):
                    group_item.child(m).setForeground(1, muted)
        self.refresh_marks()
        if self.shown_issue is not None:
            self.issue_title.setStyleSheet(f"color: {theme.level_colors(dark)[self.shown_issue.level]};")
        if self.text_tab_shown():
            self.draw_source_text()
        for button, glyph, size in self.glyphs:
            if shiboken6.isValid(button):
                button.setIcon(_glyph_icon(glyph, self.glyph_color(glyph), size))
        if self.web is not None and self.web.dark != (self.side_dark or dark):
            self.web.set_dark(self.side_dark or dark)  # la hoja web sigue al tema, como la hoja de la izquierda
        pal = getattr(self.win, "_palette_window", None)
        if pal and shiboken6.isValid(pal) and hasattr(pal, "recolor"):
            pal.recolor(dark)
        if getattr(self, "assistant_window", None) is not None and shiboken6.isValid(self.assistant_window):
            self.assistant_window.recolor()
        self.update_tools()

    def glyph_color(self, glyph):
        """Color del glifo de un botón de la cinta: ▲ en el rojo de aviso, como en el resto de la app; lo demás, tinta."""
        return self.colors["warn"] if glyph == theme.ICONS["warn"] else self.colors["ink"]

    def pin_ribbon(self, on):
        """Fija la cinta (on) o la deja en solo la fila de pestañas."""
        self.ribbon_pinned, self.pinned_at = on, time.monotonic()
        self.drop_ribbon()

    def float_ribbon(self):
        """Con la cinta oculta, un clic en una pestaña la muestra encima de la hoja, sin moverla."""
        if self.ribbon_pinned or not shiboken6.isValid(self.ribbon_bar):
            return
        if time.monotonic() - self.pinned_at < QApplication.doubleClickInterval() / 1000:
            return  # el clic del propio doble clic que acaba de ocultarla
        frame, pages = self.ribbon_float, self.ribbon_pages
        frame.layout().addWidget(pages)  # pasa de la cinta al recuadro flotante
        pages.show()
        top = self.ribbon_bar.mapTo(self.win, QPoint(0, self.ribbon_bar.height()))
        frame.setGeometry(top.x(), top.y(), self.ribbon_bar.width(), frame.sizeHint().height())
        frame.show()
        frame.raise_()
        QApplication.instance().installEventFilter(self.ribbon_watch)

    def drop_ribbon(self):
        """La cinta vuelve a su sitio: visible si está fijada, oculta si no."""
        if not shiboken6.isValid(self.ribbon_float):
            return
        self.ribbon_float.hide()
        QApplication.instance().removeEventFilter(self.ribbon_watch)
        self.ribbon_bar.layout().addWidget(self.ribbon_pages)
        self.ribbon_pages.setVisible(self.ribbon_pinned and not self.focused)  # pantalla completa: sin cinta

    def outside_ribbon(self, event):
        """Un clic fuera de la cinta flotante (y de sus pestañas) la oculta; los menús de sus botones son otra
        ventana y no cuentan."""
        if (event.type() != QEvent.Type.MouseButtonPress or not shiboken6.isValid(self.ribbon_float)
                or not self.ribbon_float.isVisible()):
            return False
        widget = QApplication.widgetAt(event.globalPosition().toPoint())
        if widget is None or widget.window() is not self.win:
            return False
        if not (self.ribbon_float.isAncestorOf(widget) or widget is self.ribbon_float
                or self.ribbon_tabs.isAncestorOf(widget) or widget is self.ribbon_tabs):
            self.drop_ribbon()
        return False

    def fit_ribbon(self):
        """Si la cinta no cabe (1366 px, o 1093 con el zoom de Windows al 125 %), quedan solo con su icono
        primero deshacer, insertar y buscar, luego párrafo y revisar, y al final el botón de capítulo se
        estrecha y los grupos se juntan; el texto sigue en la ayuda."""
        if not shiboken6.isValid(self.ribbon_bar):
            return
        screen = self.win.screen().availableGeometry().width()
        room = min(self.win.width(), screen) if self.win.isVisible() else screen  # se abre maximizado
        if getattr(self, "fitted", None) == room:  # al maximizarla ya mostrada, el mismo ancho: medir no cambia nada
            return
        column = self.win.layout()
        # Al medir un nivel ancho, Qt agrandaba la ventana a su mínimo y luego no la estrechaba: sin restricción
        column.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        try:
            for level in range(len(CHAPTER_WIDTHS)):
                self.ribbon_level = level
                for row in self.ribbon_rows:  # grupos más juntos si no cabe
                    row.setSpacing({0: 8, 1: 6, 2: 6}.get(level, 4))
                self.compact_to(level)
                self.show_chapter(next((n for n, s in enumerate(self.sections) if s[1:3] == self.current), None))
                self.show_counts()
                # Los botones piden su tamaño nuevo más tarde (LayoutRequest): sin esto se medía el de antes
                QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest.value)
                # Fila de pestañas y cinta por separado (+20 de márgenes): con la ventana aún oculta, Qt no rehacía
                # la medida de ribbon_bar, todos los niveles medían como el primero y, si este no cabía, quedaba el
                # último (solo iconos). La cinta oculta tampoco está dentro de ribbon_bar
                self.tabs_row.invalidate()
                if max(self.tabs_row.sizeHint().width(), self.ribbon_pages.sizeHint().width()) + 20 <= room:
                    break
            self.fitted = room
        finally:
            column.setSizeConstraint(QLayout.SizeConstraint.SetDefaultConstraint)

    def compact_to(self, level):
        """Botones de la cinta en su forma corta desde su nivel: el texto corto, o solo el glifo."""
        for button, text, short, needs in self.compact:
            if short:
                button.setText(short if level >= needs else text)
            else:
                button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly if level >= needs
                                          else Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        # Las pestañas ocultas guardaban el ancho de antes en sus filas de botones: se medía el de otro nivel
        for row in self.ribbon_rows:
            for layout in [row] + row.parentWidget().findChildren(QLayout):
                layout.invalidate()

    def icon_separators(self):
        """Los separadores dibujados del libro, como icono (convert.trace_svg): la opción «Icono del original» de la
        ventana. La pestaña EPUB lo enseña ya."""
        self.app.separator_var.set("Icono del original")
        self.app.separator_changed()
        self.sync_design_controls()
        self.files_written = False
        self.app.save_review()
        self._redraw_css_previews()
        self.tell("Separadores dibujados como icono del color del texto (Separador: «Icono del original»)")

    def own_icon_separator(self):
        """Una imagen propia (PNG o JPG) hecha icono, para todos los separadores: la opción «Icono propio»."""
        self.app.separator_var.set("Icono propio")
        self.app.separator_changed(self.win)
        self.sync_design_controls()
        self.files_written = False
        self.app.save_review()
        self._redraw_css_previews()
        if self.app.separator_var.get() == "Icono propio":
            self.tell("Separadores con tu icono (Separador: «Icono propio»)")

    def open_palette(self):
        """Paleta de comandos del editor (Ctrl+Mayús+P): cinta y botones de la ventana."""
        extra = (palette.Command("Modo concentración", "Vista › Modo concentración", "F11",
                                 True, "", self.toggle_focus),)
        return palette.show(self, extra=extra)

    def _cursor_color(self):
        """Color explícito del texto en el cursor (hoja Qt u Hoja web), o None si usa el automático."""
        if getattr(self, "web_on", False):
            return self.web_state.get("color") or None
        return self.sheet.text_color() if shiboken6.isValid(self.sheet) else None

    def _cursor_highlight(self):
        """Color de resaltado en el cursor (hoja Qt u Hoja web), o None si no hay resaltado."""
        if getattr(self, "web_on", False):
            return self.web_state.get("bg") or None
        return self.sheet.highlight() if shiboken6.isValid(self.sheet) else None

    def _book_font(self, style_name):
        """Nombre de la fuente configurada para el libro (o para sus títulos), o '' si usa la del lector."""
        # La fuente de títulos solo llega a h1 y h2; en un EPUB de entrada, también a h3 (write_faithful)
        if style_name in ("Capítulo", "Subtítulo") or (style_name == "Título 3" and self.app.book.origin):
            hf = self.app.heading_font_var.get()
            if hf == "Archivo propio":
                path = self.app.heading_font_file_var.get()
                if path:
                    return Path(path).stem
            elif hf and hf != "La del texto":
                return hf
        font = self.app.font_var.get()
        if font and font not in ("Del lector", "Otra…"):
            return Path(font).stem if font.lower().endswith((".ttf", ".otf")) else font
        return ""

    def _sheet_rendered_font(self):
        """Nombre concreto de la fuente con la que se dibuja el carácter en el cursor dentro de la hoja."""
        base = self.sheet.font()
        resolved = self.sheet.currentCharFormat().font().resolve(base)
        return QFontInfo(resolved).family() or resolved.family() or base.family()

    def _sync_family(self, family, style_name, computed=""):
        """Actualiza el desplegable «Letra» mostrando siempre el nombre concreto de la fuente activa en el cursor."""
        if not shiboken6.isValid(self.family_box):
            return
        if family:
            shown, source = family, "cursor"
        else:
            book_font = self._book_font(style_name)
            if book_font:
                shown, source = book_font, "libro"
            else:
                shown, source = (computed or self._sheet_rendered_font()), "editor"
        with QSignalBlocker(self.family_box):
            if shown:
                low = shown.lower()
                idx = next((i for i in range(1, self.family_box.count())
                            if self.family_box.itemText(i).lower() == low), -1)
                if idx >= 0:
                    self.family_box.setCurrentIndex(idx)
                    self.family_box.setPlaceholderText("Letra")
                else:
                    self.family_box.setCurrentIndex(-1)
                    self.family_box.setPlaceholderText(shown)
                    self.family_box.update()
            else:
                self.family_box.setCurrentIndex(0)
                self.family_box.setPlaceholderText("Letra")
        if source == "cursor":
            self.family_box.setToolTip(f"Tipo de letra en el cursor: {shown}")
        elif source == "libro":
            self.family_box.setToolTip(f"Tipo de letra en el cursor: {shown} (del libro)")
        else:
            self.family_box.setToolTip(
                f"Tipo de letra en el cursor: {shown} (predeterminada del editor; en el EPUB usa la del lector)")

    def update_tools(self):
        """La cinta sigue al cursor, como en Word: N y K marcadas si lo están, y el estilo, letra, color y resaltado."""
        if not shiboken6.isValid(self.sheet) or not shiboken6.isValid(self.style):
            return
        self.update_table_tab()
        self.update_frame_tab()
        if getattr(self, "web_on", False):
            st = self.web_state
            for button, key in ((self.bold_btn, "bold"), (self.italic_btn, "italic"), (self.underline_btn, "underline"),
                                (self.strike_btn, "strike"), (self.sup_btn, "sup"), (self.sub_btn, "sub"),
                                (self.caps_btn, "sc"), (self.frame_btn, "frame"), (self.mono_btn, "mono")):
                button.setChecked(bool(st.get(key)))
            tag = st.get("tag", "p")
            style_name = next((c for c in st.get("namedStyles", []) if self.style.findData(c) >= 0), None)
            style_name = style_name or next((name for name, t in WEB_TAGS.items() if t == tag), "Normal")
            self.style.setCurrentIndex(max(0, self.style.findData(style_name)))
            align = st.get("align", "")
            self.left_btn.setChecked(align in ("left", "", "start"))
            self.center_btn.setChecked(align == "center")
            self.right_btn.setChecked(align == "right")
            self.justify_btn.setChecked(align == "justify")
            self.indent_btn.setChecked(not re.fullmatch(r"(0(\.0+)?px)?", st.get("indent") or ""))  # computado: «24px»
            self._sync_family(st.get("family", ""), style_name, st.get("computedFamily", ""))
            self._sync_color()
            self._sync_highlight()
            return
        f = self.sheet.currentCharFormat()
        self.bold_btn.setChecked(f.fontWeight() >= QFont.Weight.DemiBold)
        self.italic_btn.setChecked(f.fontItalic())
        style_name = self.sheet.paragraph_style()
        self.style.setCurrentIndex(max(0, self.style.findData(style_name)))
        self.underline_btn.setChecked(f.fontUnderline() and not f.isAnchor())
        self.strike_btn.setChecked(f.fontStrikeOut())
        self.sub_btn.setChecked(self.sheet.is_sub())
        justified = self.sheet.is_justified()
        self.justify_btn.setChecked(justified)
        self.sup_btn.setChecked(self.sheet.is_sup())
        self.caps_btn.setChecked(self.sheet.is_small_caps())
        self.mono_btn.setChecked(self.sheet.is_mono())
        # como en la hoja web: justificado no es también «Izquierda»
        self.left_btn.setChecked(not justified and not self.sheet.is_centered() and not self.sheet.is_right())
        self.center_btn.setChecked(self.sheet.is_centered())
        self.right_btn.setChecked(self.sheet.is_right())
        self.frame_btn.setChecked(self.sheet.is_framed())
        self.indent_btn.setChecked(self.sheet.has_indent(*self.indent_rule()))
        self._sync_family(self.sheet.font_family(), style_name)
        self._sync_color()
        self._sync_highlight()
