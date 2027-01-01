"""Aspecto Fluent claro y oscuro. Fusion dibuja todos los controles él mismo: así la ventana se ve igual en
Windows 10 y 11 (el estilo nativo de Qt en Windows 10 es el antiguo)."""
import ctypes
import re
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPalette, QPen, QTransform
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QAbstractSpinBox, QApplication, QBoxLayout, QComboBox, QDialog, QFormLayout,
                               QGridLayout, QLabel, QLayout, QLineEdit, QPlainTextEdit, QProxyStyle, QSlider, QStyle, QTextEdit, QWidget)

from lnc.util.row_colors import KINDS  # colores de fila fuera del tema, sin importar Qt

CHOICES = ("Sistema", "Claro", "Oscuro")

# Formato fijo de la interfaz (docs/ui-style-guide.md). El código nuevo usa estos valores, no números sueltos
SPACE = {"tight": 4, "gap": 6, "pad": 8, "section": 12}  # px: entre iconos y texto, entre controles, margen, entre bloques
FONT = {"body": 9, "title": 11, "big": 14}                # pt, los de QSS (cuerpo, QLabel#title, QLabel#big)
DIALOG = {"s": (560, 260), "m": (780, 440), "l": (980, 600)}  # tamaño mínimo de un cuadro: corto, mediano, de trabajo
# Un icono es un glifo de texto monocromo que toma el color del tema. Nunca un emoji: Windows 10 y 11 lo dibujan
# distinto y sale a color (Qt ignora U+FE0E). Un glifo = una acción en toda la app
ICONS = {"warn": "▲", "ok": "✓", "close": "✕", "menu": "▾", "menu_open": "▴", "prev": "◀", "next": "▶",
         "first": "◀◀", "last": "▶▶", "undo": "↶", "redo": "↷", "note": "✎", "split": "✂", "center": "≡", "left": "⇤",
         "frame": "▭", "right": "⇥", "join": "⤒", "scene": "❖", "nav": "☰", "search": "⌕", "read": "▷",
         "link": "↗", "doc": "🗎", "dot": "●", "minus": "−", "symbols": "Ω", "changes": "±", "stats": "Σ",
         "show": "◉", "image": "▣", "justify": "≣", "indent": "↦", "ruby": "ふ", "newline": "↵", "code": "</>", "clear": "⌫", "web": "◎",
         "style": "¶", "table": "▦", "inlink": "⤷", "files": "▤", "spell": "abc", "words": "AZ", "comment": "❝",
         "focus": "⛶", "side": "◫", "marks": "·¶", "spacing": "↕", "reset": "↺", "bookmark": "⚑"}

# Controles planos y limpios con borde uniforme en los 4 lados (edge). line: borde de tarjetas y separadores;
# win_edge: borde superior de 1 px de las ventanas con barra propia; ctrl: relleno de botones y desplegables
LIGHT = {"bg": "#f3f3f3", "card": "#ffffff", "base": "#ffffff", "line": "#e5e5e5", "edge": "#adadad",
         "win_edge": "#c0c0c0", "ctrl": "#fdfdfd",
         "ink": "#16181b", "muted": "#5c5c5c", "acc": "#0f5fc2", "acc_hover": "#0c4fa3", "acc_press": "#093f84",
         "acc_ink": "#ffffff", "sel": "#d6e6fb", "hover": "#f5f5f5", "press": "#ebebeb", "warn": "#c62828",
         "ok": "#2e7d32", "drop": "#f9fafc", "drop_line": "#9fb7dd", "sheet": "#ffffff", "sheet_line": "#c9cdd3",
         "hint": "#8a8a8a", "zebra": "#f7f7f7", "shine": "#f5f6f8", "close": "#c42b1c", "close_ink": "#ffffff",
         "scroll": "#c1c6ce", "scroll_hover": "#9aa1ab"}
DARK = {"bg": "#202020", "card": "#2b2b2b", "base": "#1f1f1f", "line": "#383838", "ink": "#ececec",
        "muted": "#a0a0a0", "acc": "#7099f5", "acc_hover": "#85a9f7", "acc_press": "#5b86ea", "acc_ink": "#111111",
        "sel": "#2f3d5c", "hover": "#3a3a3a", "press": "#272727", "warn": "#ff6b6b", "ok": "#7bc47f",
        "drop": "#262830", "drop_line": "#4a5a7a", "sheet": "#1a1a1a", "sheet_line": "#3d3d3d", "hint": "#7a7a7a",
        "zebra": "#313131", "shine": "#555555", "edge": "#3a3a3a", "win_edge": "#383838",
        "ctrl": "#303030", "close": "#c42b1c", "close_ink": "#ffffff", "scroll": "#555555", "scroll_hover": "#757575"}

# Estado de cada párrafo en «Traducir»: el punto y el texto de su columna
STATES = {False: {"Pendiente": "#6b6b6b", "Traducido": "#2e7d32", "Dudoso": "#b84300", "A mano": "#1f6fd1",
                  "Aplicado": "#546e7a", "De la serie": "#6a4fb3", "Con fallos": "#c62828", "Revisado": "#00796b"},
          True: {"Pendiente": "#a0a0a0", "Traducido": "#7bc47f", "Dudoso": "#ffa94d", "A mano": "#7aa7ff",
                 "Aplicado": "#9aaab4", "De la serie": "#b39ddb", "Con fallos": "#ff6b6b", "Revisado": "#4db6ac"}}
LEVELS = {False: {"Grave": "#c62828", "Revisar": "#b84300", "Menor": "#546e7a"},
          True: {"Grave": "#ff6b6b", "Revisar": "#ffa94d", "Menor": "#9aaab4"}}
# Aspecto de las marcas en el editor de texto, en orden de prioridad (si dos fijan lo mismo, manda el último)
EDITOR = {False: {"italic": {"italic": True}, "bold": {"weight": "bold"},
                  "bolditalic": {"italic": True, "weight": "bold"},
                  "heading": {"foreground": LIGHT["ink"], "weight": "semibold", "size": 14},  # tinta del tema, no azul de enlace
                  "subheading": {"foreground": "#7a3fb0"},  # subtítulo: otro color que el capítulo
                  "mark": {"foreground": "#737373"}, "token": {"background": "#e3efe5", "foreground": "#1b5e20"},
                  "scene": {"foreground": "#6d5c46"}, "broken": {"foreground": "#c62828", "underline": True},
                  "spell": {"background": "#fde2e1", "underline": True}},
          True: {"italic": {"italic": True}, "bold": {"weight": "bold"},
                 "bolditalic": {"italic": True, "weight": "bold"},
                 "heading": {"foreground": DARK["ink"], "weight": "semibold", "size": 14},
                 "subheading": {"foreground": "#c49bff"},
                 "mark": {"foreground": "#96969e"}, "token": {"background": "#24352a", "foreground": "#8fd694"},
                 "scene": {"foreground": "#c9b79c"}, "broken": {"foreground": "#ff6b6b", "underline": True},
                 "spell": {"background": "#4a1f24", "underline": True}}}
# Vista previa del informe de calidad y comparación de versiones: lo que se quita, lo que entra y los apartados
# (en color: un tag del TextBox no cambia el grosor de la letra)
DIFF = {False: {"old": {"background": "#f8d7da", "foreground": "#8a1c1c", "overstrike": True},
                "new": {"background": "#d4edda", "foreground": "#1b5e20"}, "note": {"foreground": "#6b6b6b"},
                "head": {"foreground": "#1f6fd1"}},
        True: {"old": {"background": "#4a1f24", "foreground": "#ffb3b8", "overstrike": True},
               "new": {"background": "#1f3d27", "foreground": "#a6e3b0"}, "note": {"foreground": "#8a8a8a"},
               "head": {"foreground": "#7aa7ff"}}}

# Bordes de las miniaturas, como los tipos de fila de la lista (ilustración en violeta); el naranja es lo que se
# ve ahora, también el recuadro del título en la vista del PDF y el párrafo en el editor
MARK_COLORS = {"title": "#1f6fd1", "image": "#7e57c2", "current": "#f08c00", "edited": "#d6336c"}

QSS = """
QWidget {{ font-family: "Segoe UI"; font-size: {size}pt; color: {ink}; }}
QWidget:disabled {{ color: {hint}; }}
QMainWindow, QDialog {{ background: {bg}; }}
QToolTip {{ background: {card}; color: {ink}; border: 1px solid {line}; border-radius: 4px; padding: 5px 8px; }}
QPushButton {{ border: 1px solid {edge}; border-radius: 5px; padding: 5px 12px; background: {ctrl}; }}
QToolButton {{ border: 1px solid {edge}; border-radius: 5px; padding: 2px 12px; background: {ctrl}; }}
QPushButton:hover, QToolButton:hover {{ background: {hover}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {press}; }}
QPushButton:checked, QToolButton:checked {{ background: {sel}; border-color: {acc}; }}
QPushButton[menuopen="true"], QToolButton[menuopen="true"] {{ background: {hover}; }}
QPushButton:focus[keyfocus="true"], QToolButton:focus[keyfocus="true"] {{ border-color: {acc}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {hint}; border-color: {line}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}
QToolButton#menu {{ padding: 2px 28px 2px 12px; min-height: 21px; }}
QToolButton#menu::menu-indicator {{ image: url("{chevron}"); subcontrol-origin: padding; subcontrol-position: center right;
    width: 12px; height: 12px; right: 9px; }}
QToolButton#menu::menu-indicator:disabled {{ image: url("{chevron_dim}"); }}
QPushButton#primary {{ background: {acc}; border-color: {acc}; color: {acc_ink}; font-weight: 600; padding: 5px 16px; }}
QPushButton#primary:hover {{ background: {acc_hover}; border-color: {acc_hover}; }}
QPushButton#primary:pressed {{ background: {acc_press}; border-color: {acc_press}; }}
QPushButton#primary:disabled {{ background: {line}; border-color: {line}; color: {hint}; }}
QPushButton#accent {{ background: {sel}; border-color: {acc}; color: {ink}; font-weight: 600; padding: 4px 12px; }}
QPushButton#accent:hover {{ background: {hover}; }}
QPushButton#accent:pressed {{ background: {press}; }}
QPushButton#accent:disabled {{ background: {card}; border-color: {line}; color: {hint}; }}
QPushButton#warn {{ color: {warn}; font-weight: 600; }}
QPushButton#ok {{ color: {ok}; }}
QPushButton#warn:disabled, QPushButton#ok:disabled {{ color: {hint}; font-weight: normal; }}
QPushButton#ok[flat="true"] {{ border: 0; background: transparent; padding: 2px 4px; }}
QPushButton#warn[flat="true"] {{ border: 0; background: transparent; padding: 2px 4px; }}
QPushButton#warn[flat="true"]:hover {{ background: {hover}; border-radius: 5px; }}
QPushButton#chip {{ border-radius: 12px; padding: 3px 12px; color: {muted}; }}
QPushButton#chip:checked {{ background: {sel}; border-color: {acc}; color: {ink}; }}
QPushButton#chip:checked:hover {{ background: {hover}; }}
QPushButton#primary:focus[keyfocus="true"], QPushButton#accent:focus[keyfocus="true"], QPushButton#chip:checked:focus[keyfocus="true"] {{
    border-color: {ink}; }}
QPushButton#chip:disabled {{ color: {hint}; border-color: {line}; background: transparent; }}
QPushButton#homeCard {{ background: {card}; border: 1px solid {line}; border-radius: 8px; }}
QPushButton#homeCard:hover {{ background: {hover}; border-color: {edge}; }}
QPushButton#homeCard:pressed, QPushButton#tile:pressed {{ background: {press}; }}
QPushButton#tile {{ background: transparent; border: 1px solid transparent; border-radius: 8px; }}
QPushButton#tile:hover {{ background: {card}; border-color: {line}; }}
QPushButton#homeCard:focus[keyfocus="true"], QPushButton#tile:focus[keyfocus="true"] {{ border: 1px solid {acc}; }}
QPushButton#link {{ border: 0; background: transparent; color: {acc}; text-decoration: underline; padding: 2px 4px; }}
QPushButton#link:hover {{ color: {acc_hover}; }}
QPushButton#link:disabled {{ color: {hint}; }}
QCheckBox:disabled, QRadioButton:disabled, QGroupBox:disabled {{ color: {hint}; }}
QCheckBox:focus[keyfocus="true"], QRadioButton:focus[keyfocus="true"] {{ color: {acc}; }}
QLineEdit, QComboBox, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QTimeEdit, QListWidget {{ border: 1px solid {edge}; border-radius: 5px;
    background: {base}; selection-background-color: {acc}; selection-color: {acc_ink}; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTimeEdit {{ padding: 3px 6px; }}
QLineEdit#inlineEdit {{ padding: 0px 4px; border-radius: 3px; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QAbstractSpinBox:disabled,
QPlainTextEdit:disabled, QTextEdit:disabled {{ background: {bg}; border-color: {line}; color: {hint}; }}
QAbstractSpinBox {{ padding: 3px 24px 3px 8px; min-width: 40px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ subcontrol-origin: border; width: 22px; border: 0;
    background: transparent; }}
QAbstractSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: 5px; }}
QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: 5px; }}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background: {hover}; }}
QAbstractSpinBox::up-arrow {{ image: url("{chevron_up}"); width: 10px; height: 10px; }}
QAbstractSpinBox::down-arrow {{ image: url("{chevron}"); width: 10px; height: 10px; }}
QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::up-arrow:off,
QAbstractSpinBox::down-arrow:disabled, QAbstractSpinBox::down-arrow:off {{ image: none; }}
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border: 1px solid {acc}; }}
QTextEdit#code, QTextEdit#code:focus {{ border: 0; border-radius: 0; background: {base}; selection-background-color: {acc};
    selection-color: {acc_ink}; font-family: "Cascadia Mono", "Consolas", monospace; }}
QComboBox {{ background: {ctrl}; combobox-popup: 0; }}
QComboBox:hover, QComboBox:on {{ background: {hover}; }}
QComboBox::drop-down {{ border: 0; background: transparent; width: 22px; }}
QComboBoxPrivateContainer {{ border: 0; padding: 0; margin: 0; background: transparent; }}
QComboBox::down-arrow {{ image: url("{chevron}"); width: 12px; height: 12px; }}
QComboBox::down-arrow:disabled {{ image: url("{chevron_dim}"); }}
QComboBox QAbstractItemView {{ background: {card}; border: 1px solid {edge}; border-radius: 8px; padding: 4px; outline: 0;
    selection-background-color: {sel}; selection-color: {ink}; }}
QComboBox QAbstractItemView::item {{ min-height: 24px; padding: 0 8px; border-radius: 4px; }}
QComboBox QAbstractItemView::item:hover {{ background: {hover}; color: {ink}; }}
QComboBox QAbstractItemView::item:selected {{ background: {sel}; color: {ink}; }}
QComboBox QAbstractItemView::item:disabled, QComboBox QAbstractItemView::item:disabled:selected {{ color: {hint};
    background: transparent; }}
QFrame#card {{ background: {card}; border: 1px solid {line}; border-radius: 8px; }}
QFrame#popup {{ background: transparent; border: 0; }}
QFrame#popupCard {{ background: {card}; border: 1px solid {edge}; border-radius: 8px; }}
QCalendarWidget #qt_calendar_navigationbar {{ background: {card}; }}
QCalendarWidget QToolButton {{ border: 1px solid transparent; border-radius: 5px; background: transparent; padding: 4px 6px; }}
QCalendarWidget QToolButton:hover, QCalendarWidget QToolButton:pressed {{ background: {hover}; border-color: {line}; }}
QCalendarWidget #qt_calendar_yearedit {{ padding: 2px 18px 2px 6px; min-width: 0; }}
QCalendarWidget #qt_calendar_yearedit::up-button, QCalendarWidget #qt_calendar_yearedit::down-button {{ width: 16px; }}
QCalendarWidget QAbstractItemView {{ border: 1px solid {line}; border-radius: 4px; outline: 0; }}
QCalendarWidget QAbstractItemView:disabled {{ color: {hint}; }}
QCalendarWidget #qt_calendar_prevmonth {{ qproperty-icon: url("{chevron_left}"); }}
QCalendarWidget #qt_calendar_nextmonth {{ qproperty-icon: url("{chevron_right}"); }}
QFrame#bar {{ background: {card}; border: 0; }}
QFrame#topBar {{ background: {card}; border: 0; border-bottom: 1px solid {line}; }}
QFrame#bottomBar {{ background: {card}; border: 0; border-top: 1px solid {line}; }}
QFrame#drop {{ background: {drop}; border: 2px dashed {drop_line}; border-radius: 12px; }}
QWidget#hit {{ background: {sel}; border-radius: 4px; }}
QTreeWidget {{ background: {card}; border: 1px solid {line}; border-radius: 8px; alternate-background-color: {card};
    selection-background-color: {sel}; selection-color: {ink}; outline: 0; }}
QTreeWidget::item {{ padding: 4px 0; }}
QTreeWidget::item:hover {{ background: {hover}; }}
QTreeWidget::item:selected {{ background: {sel}; color: {ink}; }}
QTreeWidget:disabled {{ background: {bg}; border-color: {line}; color: {hint}; }}
QTreeWidget::item:disabled {{ color: {hint}; background: transparent; }}
QTableWidget {{ background: {card}; border: 1px solid {line}; border-radius: 8px; alternate-background-color: {zebra};
    gridline-color: {card}; selection-background-color: {sel}; selection-color: {ink}; outline: 0; }}
QTableWidget::item {{ padding: 4px 6px; }}
QTableWidget::item:hover {{ background: {hover}; }}
QTableWidget::item:selected {{ background: {sel}; color: {ink}; }}
QTableWidget:disabled {{ background: {bg}; border-color: {line}; color: {hint}; }}
QTableWidget::item:disabled {{ color: {hint}; background: transparent; }}
QTabWidget::pane {{ border: 0; border-top: 1px solid {line}; }}
QListWidget {{ show-decoration-selected: 1; outline: 0; padding: 4px; }}
QListWidget::item {{ padding: 2px 4px; border-radius: 4px; }}
QListWidget::item:hover {{ background: {hover}; }}
QListWidget::item:selected {{ background: {sel}; color: {ink}; }}
QListWidget:disabled {{ background: {bg}; border-color: {line}; color: {hint}; }}
QListWidget::item:disabled {{ color: {hint}; background: transparent; }}
QHeaderView::section {{ background: {card}; border: 0; border-bottom: 1px solid {line}; padding: 4px 6px;
    color: {muted}; }}
QTabBar::tab {{ padding: 4px 12px; border: 0; border-bottom: 2px solid transparent; color: {muted};
    background: transparent; }}
QTabBar#narrowTabs::tab {{ padding: 4px 8px; }}
QTabBar::tab:hover {{ color: {ink}; }}
QTabBar::tab:selected {{ color: {acc}; border-bottom-color: {acc}; font-weight: 600; }}
QTabBar::tab:disabled {{ color: {hint}; border-bottom-color: transparent; }}
QMenu {{ background: {card}; border: 1px solid {edge}; border-radius: 8px; padding: 4px; menu-scrollable: 1; }}
QMenu::item {{ padding: 5px 24px 5px 18px; min-height: 16px; border-radius: 4px; }}
QMenu#centeredMenu::item {{ padding: 5px 20px; }}
QMenu::item:selected {{ background: {sel}; color: {ink}; }}
QMenu::item:disabled, QMenu::item:disabled:selected {{ color: {hint}; background: transparent; }}
QMenu::separator {{ height: 1px; background: {line}; margin: 3px 8px; }}
QProgressBar {{ border: 0; background: {line}; border-radius: 3px; max-height: 6px; min-height: 6px; }}
QProgressBar::chunk {{ background: {acc}; border-radius: 3px; }}
QLabel#muted {{ color: {muted}; }}
QLabel#warn {{ color: {warn}; font-weight: 600; }}
QLabel#ok {{ color: {ok}; }}
QLabel#section {{ font-weight: 600; }}
QLabel#title {{ font-size: {title_size}pt; font-weight: 600; }}
QLabel#big {{ font-size: {big_size}pt; font-weight: 600; }}
QLabel#key {{ border: 1px solid {edge}; border-bottom-width: 2px; border-radius: 4px; background: {card};
    padding: 1px 6px; font-weight: 600; min-width: 14px; qproperty-alignment: AlignCenter; }}
QLabel#key[sign="true"] {{ font-family: "Segoe UI Symbol"; font-size: {key_sign_size}pt; padding: 0px 6px; }}
QLabel:disabled, QLabel#muted:disabled, QLabel#warn:disabled, QLabel#ok:disabled, QLabel#section:disabled,
QLabel#title:disabled, QLabel#big:disabled, QLabel#key:disabled {{ color: {hint}; }}
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ width: 6px; }}
QSplitter::handle:vertical {{ height: 6px; }}
QSplitter::handle:hover {{ background: {line}; border-radius: 3px; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 6px 3px 6px 1px; }}
QScrollBar::handle:vertical {{ background: {scroll}; border-radius: 4px; min-height: 28px; }}
QScrollBar::handle:vertical:hover {{ background: {scroll_hover}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; height: 0; border: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 1px 6px 3px 6px; }}
QScrollBar::handle:horizontal {{ background: {scroll}; border-radius: 4px; min-width: 28px; }}
QScrollBar::handle:horizontal:hover {{ background: {scroll_hover}; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; width: 0; border: 0; }}
QScrollArea {{ border: 0; background: transparent; }}
QFrame#desk {{ background: {line}; }}
QWidget#caption {{ background: {bg}; }}
QWidget#caption[framed="true"] {{ border-top: 1px solid {win_edge}; }}
QLabel#captionTitle {{ color: {ink}; }}
QLabel#captionTitle:disabled {{ color: {muted}; }}
QPushButton#captionButton, QPushButton#captionClose {{ border: 0; border-radius: 0; background: transparent;
    color: {ink}; padding: 0; min-height: 0; }}
QPushButton#captionButton:hover {{ background: {hover}; }}
QPushButton#captionButton:pressed {{ background: {press}; }}
QPushButton#captionClose:hover, QPushButton#captionClose:pressed {{ background: {close}; color: {close_ink}; }}
QTextEdit#sheet {{ background: {sheet}; border: 1px solid {sheet_line}; selection-background-color: {acc};
    selection-color: {acc_ink}; }}
QTextEdit#sourceText {{ background: {card}; border: 1px solid {line}; border-radius: 4px; padding: 8px;
    selection-background-color: {acc}; selection-color: {acc_ink}; }}
QFrame#ribbon {{ background: {card}; border-bottom: 1px solid {line}; }}
QToolButton#tool {{ border: 1px solid transparent; border-radius: 5px; background: transparent; padding: 3px 8px 5px 8px; }}
QToolButton#tool:hover {{ background: {hover}; border-color: {line}; }}
QToolButton#tool:pressed {{ background: {press}; border-color: {edge}; }}
QToolButton#tool:checked {{ background: {sel}; border-color: {acc}; }}
QToolButton#tool:checked:hover {{ background: {sel}; border-color: {acc_hover}; }}
QToolButton#tool:disabled {{ color: {hint}; background: transparent; border-color: transparent; }}
QToolButton#tool:checked:disabled {{ color: {hint}; background: {line}; border-color: {line}; }}
QToolButton#tool[drop="inline"] {{ padding-right: 22px; }}
QToolButton#tool[drop="inline"]::menu-indicator {{ image: url("{chevron}"); subcontrol-origin: padding;
    subcontrol-position: center right; width: 10px; height: 10px; right: 6px; }}
QToolButton#tool[drop="inline"]::menu-indicator:disabled {{ image: url("{chevron_dim}"); }}
QToolButton#tool[drop="big"] {{ padding: 4px 12px 4px 8px; }}
QToolButton#tool[drop="big"]::menu-indicator {{ image: url("{chevron}"); subcontrol-origin: padding;
    subcontrol-position: bottom right; width: 10px; height: 10px; right: 2px; bottom: 5px; }}
QToolButton#tool[drop="big"]::menu-indicator:disabled {{ image: url("{chevron_dim}"); }}
QFrame#sep {{ background: {line}; border: 0; margin: 4px 0; }}
QPushButton#tabButton {{ border: 0; background: transparent; border-radius: 4px; padding: 0; font-size: 12pt; color: {muted}; }}
QPushButton#tabButton:hover {{ background: {hover}; color: {ink}; }}
QPushButton#edge {{ border: 0; background: transparent; border-radius: 8px; }}
QPushButton#edge:hover {{ background: {hover}; }}
QPushButton#edge:disabled {{ color: {hint}; background: transparent; }}
"""


# Colores de acento de Opciones → Apariencia: el principal, el de encima del ratón y el de lo elegido, en claro y en
# oscuro. «Azul» es el de siempre (LIGHT y DARK). Cada uno llega a 4,5:1 con su texto (test_theme_text_is_readable)
ACCENTS = {
    "Azul": None,
    "Verde": {False: {"acc": "#1b6e30", "acc_hover": "#155a26", "acc_press": "#0f471d", "sel": "#d7eedc"},
              True: {"acc": "#6ccf85", "acc_hover": "#86d99a", "acc_press": "#56bf71", "sel": "#24432c"}},
    "Morado": {False: {"acc": "#6a3db5", "acc_hover": "#57319a", "acc_press": "#462580", "sel": "#e9e0f8"},
               True: {"acc": "#b49af0", "acc_hover": "#c4aef3", "acc_press": "#9f82eb", "sel": "#3a3058"}},
    "Naranja": {False: {"acc": "#a8430a", "acc_hover": "#8a3708", "acc_press": "#6e2b06", "sel": "#fae3d3"},
                True: {"acc": "#f5a35c", "acc_hover": "#f7b57a", "acc_press": "#f0903e", "sel": "#4a3424"}},
    "Rosa": {False: {"acc": "#ad2e72", "acc_hover": "#90265f", "acc_press": "#741d4c", "sel": "#f8dfec"},
             True: {"acc": "#f08cc0", "acc_hover": "#f3a3cd", "acc_press": "#ea72b1", "sel": "#4a2a3c"}},
}
UI_SIZES = {"9 pt": 9, "10 pt": 10, "11 pt": 11}  # letra de la ventana (Opciones → Apariencia)
_accent, _size = "Azul", 9  # los de ahora: colors() los usa en toda la app


def colors(dark, accent=None):
    """Los colores del tema, con el acento elegido (o el de ahora)."""
    base = DARK if dark else LIGHT
    chosen = ACCENTS.get(accent or _accent)
    return {**base, **chosen[bool(dark)]} if chosen else base


def kind_colors(dark):
    return KINDS[bool(dark)]


# Marcas de la hoja del editor, como Word: ondulado rojo (Grave), naranja (Revisar) y azul (Menor, como la
# gramática de Word) bajo el problema; barrita verde en el margen de los párrafos cambiados
# reading: fondo del párrafo que se lee en voz alta; comment: el de un párrafo con comentario del revisor;
# glossary: fondo suave para resaltar términos del glosario de la serie en la hoja; bookmark: la bandera de un marcador
MARKS = {False: {"Grave": "#d32f2f", "Revisar": "#e07b00", "Menor": "#1f6fd1", "changed": "#2e9d4a",
                 "reading": "#cfe3fb", "comment": "#fff3b0", "glossary": "#dff3ec", "bookmark": "#8e44ad"},
         True: {"Grave": "#ff6b6b", "Revisar": "#ffa94d", "Menor": "#6ea8ff", "changed": "#5cc777",
                "reading": "#1f3a5c", "comment": "#4a4318", "glossary": "#1d3b34", "bookmark": "#c39bd3"}}
# «Mostrar cambios» como GitHub: fondo verde en lo puesto y rojo en lo quitado, y uno más claro en el párrafo
# cambiado. Con transparencia (#AARRGGBB): valen sobre la hoja clara y la oscura
for _marks in MARKS.values():
    _marks.update({"added": "#662ea043", "removed": "#66f85149", "added_line": "#1f2ea043", "removed_line": "#1ff85149"})


def mark_colors(dark):
    return MARKS[bool(dark)]


def css_color(color):
    """Un color de Qt (#AARRGGBB) en CSS, que lee #RRGGBBAA al revés."""
    c = QColor(color)
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, {c.alphaF():.2f})"


def state_colors(dark):
    return STATES[bool(dark)]


def level_colors(dark):
    return LEVELS[bool(dark)]


def editor_tags(dark):
    return EDITOR[bool(dark)]


# Colores de cada tipo de recuadro en la hoja, a la par con div.marco del EPUB (claro y oscuro)
FRAMES = {
    False: {
        "": {"border": "#777777"},
        "juego": {"bg": "#000000", "glow": "#00219b", "ink": "#ffffff"},
        "carta": {"bg": "#fbf6e9", "border": "#b9a77f", "ink": "#3a3226"},
        "nota": {"bg": "#f2f2f2", "border": "#8a8a8a", "ink": "#333333"},
        "cita": {"border": "#999999"},
    },
    True: {
        "": {"border": "#555555"},
        "juego": {"bg": "#000000", "glow": "#00219b", "ink": "#ffffff"},
        "carta": {"bg": "#fbf6e9", "border": "#b9a77f", "ink": "#3a3226"},
        "nota": {"bg": "#f2f2f2", "border": "#8a8a8a", "ink": "#333333"},
        "cita": {"border": "#999999"},
    },
}


def frame_colors(dark):
    return FRAMES[bool(dark)]


# Vista de código del editor: etiquetas, atributos, valores y comentarios (las ilustraciones). 4,5:1 sobre la hoja
# Colores de la vista «Código HTML» y «CSS», los de los editores de código (Light+ y Dark+ de VS Code)
CODE = {False: {"tag": "#800000", "punct": "#800000", "attr": "#e50000", "value": "#0000ff", "entity": "#a31515",
                "comment": "#008000", "gutter": "#f5f5f5", "number": "#237893", "number_on": "#0b216f",
                "guide": "#d3d3d3", "selector": "#800000", "prop": "#001080", "css_val": "#0451a5",
                "atrule": "#af00db", "error": "#c62828"},
        True: {"tag": "#569cd6", "punct": "#808080", "attr": "#9cdcfe", "value": "#ce9178", "entity": "#d7ba7d",
               "comment": "#6a9955", "gutter": "#1e1e1e", "number": "#858585", "number_on": "#c6c6c6",
               "guide": "#404040", "selector": "#d7ba7d", "prop": "#9cdcfe", "css_val": "#ce9178",
               "atrule": "#c586c0", "error": "#ff6b6b"}}  # guide: las guías de la sangría, como VS Code


# Colores de texto del editor (cinta → Formato → Color), como los de Word: (nombre, color o None = el del libro)
TEXT_COLORS = [("Automático", None), ("Rojo", "#c00000"), ("Azul", "#1f5fbf"), ("Verde", "#2e7d32"),
               ("Gris", "#6b6b6b"), ("Morado", "#7030a0"), ("Naranja", "#c55a11")]
# Resaltado (color de fondo) de «Formato → Resaltado»: claros, con la letra oscura encima también en el tema oscuro
HIGHLIGHT_INK = LIGHT["ink"]  # letra sobre un resaltado sin color propio: oscura, como en los lectores
HIGHLIGHTS = [("Amarillo", "#fff59d"), ("Verde", "#c8f7c5"), ("Celeste", "#b3e5fc"), ("Rosa", "#f8bbd0"),
              ("Gris", "#e0e0e0")]


def code_colors(dark):
    return CODE[bool(dark)]


def diff_tags(dark):
    return DIFF[bool(dark)]


def palette(dark):
    c = colors(dark)
    pal = QPalette()
    for role, key in ((QPalette.ColorRole.Window, "bg"), (QPalette.ColorRole.WindowText, "ink"),
                      (QPalette.ColorRole.Base, "base"), (QPalette.ColorRole.AlternateBase, "card"),
                      (QPalette.ColorRole.Text, "ink"), (QPalette.ColorRole.Button, "card"),
                      (QPalette.ColorRole.ButtonText, "ink"), (QPalette.ColorRole.Highlight, "acc"),
                      (QPalette.ColorRole.HighlightedText, "acc_ink"), (QPalette.ColorRole.ToolTipBase, "card"),
                      (QPalette.ColorRole.ToolTipText, "ink"), (QPalette.ColorRole.PlaceholderText, "hint"),
                      (QPalette.ColorRole.Link, "acc"), (QPalette.ColorRole.Mid, "line")):
        pal.setColor(role, QColor(c[key]))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        pal.setColor(QPalette.ColorGroup.Disabled, role, QColor(c["hint"]))
    return pal


class FluentStyle(QProxyStyle):
    """Fusion con casillas, botones de opción y flechas como los de Windows 11. Con QSS solo, una casilla marcada
    era un cuadro azul lleno, sin ✓ (dibujarla en QSS pide un archivo de imagen)."""
    SIZE = 16

    def __init__(self, dark=False):
        super().__init__("Fusion")
        self.c = colors(dark)

    # Una vez: Qt pide medidas miles de veces al montar una ventana (3.400 al abrir el editor)
    INDICATORS = frozenset((QStyle.PixelMetric.PM_IndicatorWidth, QStyle.PixelMetric.PM_IndicatorHeight,
                            QStyle.PixelMetric.PM_ExclusiveIndicatorWidth, QStyle.PixelMetric.PM_ExclusiveIndicatorHeight))

    def pixelMetric(self, metric, option=None, widget=None):
        if metric in self.INDICATORS:
            return self.SIZE
        return super().pixelMetric(metric, option, widget)

    def drawPrimitive(self, element, option, painter, widget=None):
        PE, State = QStyle.PrimitiveElement, QStyle.StateFlag
        if element not in (PE.PE_IndicatorCheckBox, PE.PE_IndicatorRadioButton, PE.PE_IndicatorArrowDown):
            return super().drawPrimitive(element, option, painter, widget)
        c, state = self.c, option.state
        enabled, on = bool(state & State.State_Enabled), bool(state & (State.State_On | State.State_NoChange))
        painter.save()
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        r = QRectF(option.rect)
        if element == PE.PE_IndicatorArrowDown:  # chevron fino, como las listas de Windows 11
            painter.setPen(QPen(QColor(c["muted"] if enabled else c["hint"]), 1.4, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            x, y = r.center().x(), r.center().y()
            path = QPainterPath(QPointF(x - 4, y - 2))
            path.lineTo(x, y + 2)
            path.lineTo(x + 4, y - 2)
            painter.drawPath(path)
            painter.restore()
            return
        side = min(r.width(), r.height()) - 1
        box = QRectF(r.x() + (r.width() - side) / 2, r.y() + (r.height() - side) / 2, side, side)
        fill = QColor(c["acc"] if on and enabled else c["line"] if on else c["base"] if enabled else c["bg"])
        edge = QColor(c["acc"] if on and enabled else c["line"] if not enabled
                      else c["ink"] if state & State.State_MouseOver else c["edge"])
        painter.setPen(Qt.PenStyle.NoPen if on else QPen(edge, 1))
        painter.setBrush(fill)
        mark = QColor(c["acc_ink"] if enabled else c["hint"])
        if element == PE.PE_IndicatorRadioButton:
            painter.drawEllipse(box.adjusted(0.5, 0.5, -0.5, -0.5))
            if on:
                painter.setBrush(mark)
                painter.drawEllipse(box.center(), side * 0.2, side * 0.2)
        else:
            painter.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 3.5, 3.5)
            if on:
                painter.setPen(QPen(mark, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                                    Qt.PenJoinStyle.RoundJoin))
                if state & State.State_NoChange:  # a medias: una raya
                    painter.drawLine(QPointF(box.left() + side * 0.28, box.center().y()),
                                     QPointF(box.right() - side * 0.28, box.center().y()))
                else:
                    path = QPainterPath(QPointF(box.left() + side * 0.26, box.top() + side * 0.53))
                    path.lineTo(box.left() + side * 0.43, box.top() + side * 0.70)
                    path.lineTo(box.left() + side * 0.75, box.top() + side * 0.33)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawPath(path)
        painter.restore()


_style = None  # la aplicación no se queda con el estilo de Python: sin esta referencia se borraría


# Los únicos eventos que mira _Shown.eventFilter
_WATCHED = frozenset((QEvent.Type.KeyPress, QEvent.Type.MouseButtonPress, QEvent.Type.FocusIn, QEvent.Type.Polish,
                      QEvent.Type.Show))
FOCUS_RING = (QAbstractButton,)  # botones y casillas: su foco solo se ve si se llegó con Tab
_SHORTCUT_TAIL = re.compile(r"\s*\([^()]*\)\s*$")  # atajo al final de una ayuda emergente: «Cerrar (Esc)» -> «Cerrar»


def _round_popup(widget):
    """Ventana emergente (QMenu, desplegable de QComboBox, QFrame Popup) sin esquinas opacas de Windows 10:
    las cuatro puntas fuera de border-radius quedan transparentes."""
    if widget.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground):
        return
    if not widget.testAttribute(Qt.WidgetAttribute.WA_WState_Created):
        widget.setWindowFlags(widget.windowFlags() | Qt.WindowType.FramelessWindowHint
                              | Qt.WindowType.NoDropShadowWindowHint)
    widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)


def _place_popup(popup, anchor, gap=2):
    """Coloca popup estrictamente debajo o encima de anchor (nunca tapándolo) dentro de la pantalla disponible.
    Devuelve True si quedó encima."""
    area = anchor.screen().availableGeometry()
    btn_top = anchor.mapToGlobal(anchor.rect().topLeft()).y()
    btn_bottom = anchor.mapToGlobal(anchor.rect().bottomLeft()).y()
    space_below = max(0, area.bottom() - btn_bottom - gap)
    space_above = max(0, btn_top - area.top() - gap)
    desired_h = popup.sizeHint().height() or popup.height()
    up = desired_h > space_below and space_above > space_below
    avail = max(60, space_above if up else space_below)
    h = min(popup.height(), avail)
    if popup.height() > avail:
        popup.setMaximumHeight(avail)
        popup.resize(popup.width(), avail)
        h = popup.height()
    y = max(area.top(), btn_top - gap - h) if up else btn_bottom + gap
    x = max(area.left(), min(popup.x(), area.right() - popup.width() + 1))
    if (x, y) != (popup.x(), popup.y()):
        popup.move(x, y)
    return up


def _round_all_popups(app):
    """Prepara las ventanas emergentes ya creadas antes de theme.apply (combos y menús de App.__init__)."""
    for widget in app.allWidgets():
        if widget.windowType() == Qt.WindowType.Popup:
            _round_popup(widget)


def _cells(layout):
    """[(fila, columna, elemento)] de una disposición; en una fila o una columna, el sitio de cada uno."""
    for n in range(layout.count()):
        if isinstance(layout, QGridLayout):
            row, column, *_ = layout.getItemPosition(n)
        elif isinstance(layout, QFormLayout):
            row, role = layout.getItemPosition(n)
            column = 0 if role == QFormLayout.ItemRole.LabelRole else 1
        elif isinstance(layout, QBoxLayout) and layout.direction() in (QBoxLayout.Direction.LeftToRight, QBoxLayout.Direction.RightToLeft):
            row, column = 0, n
        else:
            row, column = n, 0
        yield row, column, layout.itemAt(n)


def _label_before(layout, widget):
    """El texto que hay justo antes de widget, en su fila o encima; None si widget no está en esta disposición."""
    cells = list(_cells(layout))
    for row, column, item in cells:
        inner = item.layout()
        if item.widget() is widget:
            before = [(r, c, i.widget()) for r, c, i in cells if isinstance(i.widget(), QLabel) and i.widget().text().strip()
                      and (r == row and c < column or r == row - 1 and c <= column)]
            return max(before, key=lambda b: b[:2])[2].text() if before else ""
        if inner is not None and (found := _label_before(inner, widget)) is not None:
            return found
    return None


def _name_field(widget):
    """Nombre accesible de un campo o una lista que no lo tiene: la etiqueta de al lado o, si no hay, el título de su ventana.
    Sin él, el lector de pantalla decía solo «lista» o «cuadro combinado»."""
    if widget.accessibleName() or widget.objectName().startswith("qt_") or getattr(widget, "placeholderText", str)():
        return
    parent = widget.parentWidget()
    if parent is None or isinstance(parent, (QComboBox, QAbstractSpinBox)) or any(
            label.buddy() is widget for label in parent.findChildren(QLabel, options=Qt.FindChildOption.FindDirectChildrenOnly)):
        return
    label = _label_before(parent.layout(), widget) if parent.layout() else ""
    name = re.sub(r"<[^>]+>", "", label or "").replace("&", "").strip().rstrip(":") or widget.toolTip().strip()
    if len(name) > 80:  # una explicación, no una etiqueta
        name = ""
    if name or isinstance(widget, (QAbstractItemView, QPlainTextEdit, QTextEdit)):
        widget.setAccessibleName(name or widget.window().windowTitle())


NAMED = (QComboBox, QLineEdit, QAbstractSpinBox, QAbstractItemView, QPlainTextEdit, QTextEdit, QSlider)


class _Shown(QObject):
    """Cada ventana que se abre lleva la barra de título del tema: al arrancar la app salía la de Windows. Las
    listas y menús emergentes salen flotantes y redondeados en las cuatro esquinas; también da nombre accesible
    desde la ayuda emergente a los botones sin letras (glifo o icono)."""

    keyboard = False  # lo último fue Tab o Mayús+Tab (no un clic): solo entonces se marca el foco

    def eventFilter(self, obj, event):
        kind = event.type()  # una vez: mira cada evento de la app, y cada type() crea un enum de Python
        if kind not in _WATCHED:  # casi todos (pintar, mover el ratón…): fuera sin más comparaciones
            return False
        # Borde azul del foco en botones y casillas solo al llegar con el teclado: al abrir una ventana o tras un
        # clic, «Editar texto…», «Herramientas» u «Opciones…» salían recuadrados sin que nadie los eligiera
        if kind == QEvent.Type.KeyPress:
            _Shown.keyboard = event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab)
        elif kind == QEvent.Type.MouseButtonPress:
            _Shown.keyboard = False
        elif kind == QEvent.Type.FocusIn and isinstance(obj, FOCUS_RING):
            ring = _Shown.keyboard and event.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason)
            if obj.property("keyfocus") != ring:
                obj.setProperty("keyfocus", ring)
                obj.style().unpolish(obj)  # el QSS mira la propiedad al repulir
                obj.style().polish(obj)
        # Una lista sin campo de texto no toma el foco con el ratón: al cerrarla le quedaba el borde azul del foco
        if (kind == QEvent.Type.Polish and isinstance(obj, QComboBox) and not obj.isEditable()
                and obj.focusPolicy() in (Qt.FocusPolicy.StrongFocus, Qt.FocusPolicy.WheelFocus)):
            obj.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        if kind == QEvent.Type.Polish and isinstance(obj, QAbstractSpinBox):  # el número pegado al borde: el QSS
            if edit := obj.findChild(QLineEdit):                              # no mueve el campo de dentro
                edit.setTextMargins(2 if obj.objectName() == "qt_calendar_yearedit" else 4, 0, 0, 0)
        if kind == QEvent.Type.Polish and isinstance(obj, QWidget) and obj.windowType() == Qt.WindowType.Popup:
            _round_popup(obj)
        if kind == QEvent.Type.Polish and isinstance(obj, QComboBox):
            for child in obj.findChildren(QWidget):
                if child.windowType() == Qt.WindowType.Popup:
                    _round_popup(child)
        if kind != QEvent.Type.Show or not isinstance(obj, QWidget):
            return False
        if isinstance(obj, QAbstractButton):
            # Botones de solo glifo o icono: el lector de pantalla lee su acción y no el nombre Unicode del símbolo
            if not obj.accessibleName():
                tip = obj.toolTip().strip()
                if tip and not any(ch.isalpha() for ch in obj.text().replace("&", "")):
                    obj.setAccessibleName(_SHORTCUT_TAIL.sub("", tip).strip() or tip)
        elif isinstance(obj, NAMED):
            _name_field(obj)
        elif obj.windowType() in (Qt.WindowType.Window, Qt.WindowType.Dialog):
            title_bar(obj, bool(QApplication.instance().property("theme_dark")))
            # Los diálogos de Qt (pedir un nombre) tampoco se estiran; los de qtk.Dialog se ocupan ellos
            if isinstance(obj, QDialog) and not hasattr(obj, "caption"):
                if obj.layout():  # si no, volvía a soltar el ancho
                    obj.layout().setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
                obj.setFixedSize(obj.size())
        elif obj.metaObject().className() == "QComboBoxPrivateContainer" and obj.parentWidget():
            _round_popup(obj)
            combo = obj.parentWidget()
            obj.setMaximumHeight(16777215)
            up = _place_popup(obj, combo)
            if combo.property("up") != up:
                combo.setProperty("up", up)
        return False


_shown = None


def chevron(color, up=False, turn=0):
    """PNG de la flecha ▾ de las listas (▴ con up, la de subir de las casillas de números; ◂/▸ girada 90/-90 grados,
    la de los meses del calendario), del color dado: el QSS solo la pone con un archivo de imagen."""
    name = f"chevron-{'up-' if up else ''}{f'{turn}-' if turn else ''}{color.lstrip('#')}.png"
    path = Path(tempfile.gettempdir()) / "LightScriptor" / name
    if not path.exists():
        image = QImage(24, 24, QImage.Format.Format_ARGB32)  # al doble: nítida con zoom de Windows
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(color), 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                            Qt.PenJoinStyle.RoundJoin))
        path_ = QPainterPath(QPointF(5, 9))
        path_.lineTo(12, 16)
        path_.lineTo(19, 9)
        if turn:  # gira alrededor del centro de la imagen
            path_ = QTransform().translate(12, 12).rotate(turn).translate(-12, -12).map(path_)
        painter.drawPath(path_ if not up else QTransform(1, 0, 0, -1, 0, 25).map(path_))  # la misma, del revés
        painter.end()
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(str(path))
    return path.as_posix()


def apply(app, choice, accent=None, size=None):
    """Pone el tema elegido (CHOICES; otro valor, como un ajustes.json escrito a mano, es «Sistema»), con su color de
    acento (ACCENTS) y el tamaño de letra de la ventana (puntos). Devuelve True si queda oscuro."""
    global _accent, _size
    _accent = accent if accent in ACCENTS else _accent if accent is None else "Azul"
    _size = size if size in UI_SIZES.values() else _size if size is None else 9
    hints = app.styleHints()
    scheme = {"Claro": Qt.ColorScheme.Light, "Oscuro": Qt.ColorScheme.Dark}.get(choice, Qt.ColorScheme.Unknown)
    hints.setColorScheme(scheme)  # también la barra de título: Windows la pinta oscura
    # Lo elegido manda aunque la plataforma no acepte el cambio (sin pantalla, en las pruebas, no lo acepta)
    dark = scheme == Qt.ColorScheme.Dark or (scheme == Qt.ColorScheme.Unknown
                                             and hints.colorScheme() == Qt.ColorScheme.Dark)
    look = (dark, _accent, _size)
    if app.property("theme_look") == look:  # rehacer el QSS repinta todas las ventanas: solo si cambia
        return dark
    app.setProperty("theme_look", look)
    app.setProperty("theme_dark", dark)
    global _style
    if _style is None:  # uno solo: cambiar de estilo borra el de antes, que Python aún tendría
        _style = FluentStyle(dark)
        app.setStyle(_style)
        global _shown
        _shown = _Shown()
        app.installEventFilter(_shown)
    _style.c = colors(dark)  # el QSS de abajo repinta todo con los colores nuevos
    app.setFont(QFont("Segoe UI", _size))
    app.setPalette(palette(dark))
    app.setStyleSheet(QSS.format(**colors(dark), chevron=chevron(colors(dark)["muted"]),
                                 chevron_dim=chevron(colors(dark)["hint"]),
                                 chevron_up=chevron(colors(dark)["muted"], up=True),
                                 chevron_left=chevron(colors(dark)["ink"], turn=90),
                                 chevron_right=chevron(colors(dark)["ink"], turn=-90), size=_size,
                                 title_size=_size + 2, big_size=_size + 5, key_sign_size=_size + 4))
    for effect in (Qt.UIEffect.UI_AnimateCombo, Qt.UIEffect.UI_AnimateMenu, Qt.UIEffect.UI_FadeMenu):
        QApplication.setEffectEnabled(effect, False)  # las listas y menús se abren de golpe, sin deslizarse
    _round_all_popups(app)
    for window in app.topLevelWidgets():
        if window.isVisible():
            title_bar(window, dark)
    return dark


def title_bar(window, dark):
    """Barra de título clara u oscura al momento: Windows no la repintaba hasta que la ventana perdía el foco."""
    if sys.platform != "win32" or QApplication.platformName() != "windows":
        return
    hwnd, value = int(window.winId()), ctypes.c_int(1 if dark else 0)
    ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))  # modo oscuro
    active = window.isActiveWindow()
    ctypes.windll.user32.SendMessageW(hwnd, 0x0086, int(not active), 0)  # WM_NCACTIVATE: repinta la barra
    ctypes.windll.user32.SendMessageW(hwnd, 0x0086, int(active), 0)


def follow(app, callback):
    """callback() cuando Windows cambia entre modo claro y oscuro."""
    app.styleHints().colorSchemeChanged.connect(lambda _: callback())
