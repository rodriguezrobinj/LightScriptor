"""La cinta de herramientas: sus piezas comunes, cómo encoge o flota y cómo sigue al cursor."""

from pathlib import Path
import re
import time

import shiboken6
from PySide6.QtCore import QEvent, QPoint, QSignalBlocker, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontInfo, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLayout, QMenu, QStackedWidget, QTabBar, QToolButton, QVBoxLayout, QWidget,
)

from lnc.motor import convert
from lnc.editor import editor
from lnc.ventana import palette
from lnc.ventana.options_table import SIMPLE
from lnc.qt import qtk
from lnc.qt import theme
from lnc.qt.qtk import attach as _attach, label as _label, row as _row

from .ribbon_tabs import RibbonTabsMixin
from .ribbon_widgets import _glyph_icon, _RibbonPage
from .settings import ADVANCED_RIBBON, CHAPTER_WIDTHS, GLYPH, SMALL_GLYPH, WEB_TAGS


class RibbonMixin(RibbonTabsMixin):
    """Muestra la cinta y ajusta sus controles al espacio."""

    def ribbon(self):
        """Cinta como la de Word: pestañas Inicio, Insertar, Revisar y Vista con sus grupos separados por una
        línea, botones grandes para lo principal y, a la derecha de las pestañas, siempre a la vista, en qué
        capítulo se está y a cuál ir. Repartida en pestañas cabe en 1366 px con el nombre de cada botón. Generador, por
        partes (TextEditor.building): devuelve la barra."""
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

        hidden, self.ribbon_groups = set(self.app.settings.get("ribbon_hidden") or ()), []
        if self.app.settings.get("level") == SIMPLE:
            hidden.update(ADVANCED_RIBBON)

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
            pages.addWidget(_RibbonPage(widget))
            tabs.addTab(name)

        def group(caption, *rows):
            """Grupo de la cinta: rejilla alineada (QLayout) o filas de botones con el nombre del grupo abajo y una
            línea vertical que lo separa del anterior."""
            row, name = self.ribbon_rows[-1], f"{tabs.tabText(tabs.count() - 1)} · {caption}"
            self.ribbon_groups.append(name)
            shown = name not in hidden
            if shown and row.count():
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
            if shown:
                row.addLayout(box)
            else:  # quitado en «Personalizar…»: sus botones existen, que el resto del editor los usa
                away = QWidget(bar)
                away.setLayout(box)
                away.hide()
            return label

        self.home_tab(page, group, tool, menu_tool)
        yield
        self.format_tab(page, group, tool, menu_tool)
        yield
        self.design_tab(page, group, tool, menu_tool)
        yield
        self.insert_tab(page, group, tool, menu_tool)
        self.review_tab(page, group, tool, menu_tool, big)
        yield
        self.view_tab(page, group, tool)
        self.table_tools_tab(page, group, tool, menu_tool)
        self.frame_tools_tab(page, group, tool, menu_tool)
        yield

        for n, row in enumerate(self.ribbon_rows):
            if not row.count() and n:  # todos sus grupos quitados
                tabs.setTabVisible(n, False)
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
            self.sheet.show_marks(True)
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
        rule = self.indent_rule()
        ruled, self.sheet.indent_rule = rule != self.sheet.indent_rule, rule
        for page in self.pages.values():
            self.sheet.refresh_indents(page["doc"], ruled)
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
            css_override=app.own_files().get("OEBPS/style.css", ""),
            origin=bool(book.origin) and not app.epub_rebuilt(),
        )

    def apply_heading_style(self, force=False):
        """Aplica el estilo EPUB de los títulos a la hoja y a todos los capítulos ya abiertos del editor."""
        if self.closed or not hasattr(self, "sheet") or not shiboken6.isValid(self.sheet):
            return
        style = self.heading_style()
        if not force and style == self.sheet.heading_style:
            return
        self.sheet.heading_style = style
        font = self.sheet.book_font()
        seen = set()
        for (start, end), page in self.pages.items():
            doc, look = page["doc"], page["look"]
            seen.add(id(look))
            doc.setDefaultFont(font)
            look.heading_style = style
            if force:  # otro CSS, u otro diseño, con sus párrafos ya puestos
                self.sheet.refresh_styles(doc, self.inherited_looks(start, end))
                look.letters = self.inherited_letters(start, end)
            else:
                self.sheet.refresh_headings(doc)
            look.rehighlight()
        if self.sheet.look is not None and id(self.sheet.look) not in seen:
            self.sheet.document().setDefaultFont(font)
            self.sheet.look.heading_style = style
            self.sheet.refresh_headings(self.sheet.document(), restore=force)
            self.sheet.look.rehighlight()
        self.sheet.settle_shown()
        self.sheet.viewport().update()

    def indent_rule(self):
        """(text-indent de un párrafo normal, ¿sin él tras un título?) con el CSS que llevará el libro: estilo,
        «Sangría en todos» y lo escrito en la pestaña CSS (convert.paragraph_indent). Un EPUB de entrada, su CSS."""
        if self.app.book.origin and not self.app.epub_rebuilt():
            css = editor.formats.CSS
            return (css.props("p", []).get("text-indent", "0") if css else "0"), False
        app = self.app
        css = convert.indent_css(convert.BASE_CSS + convert.STYLES.get(app.style_var.get(), convert.STYLES["Clásico"])
                                 + convert.TITLE_STYLES.get(app.title_style_var.get(), "")
                                 + convert.TOC_STYLES.get(app.toc_style_var.get(), ""), app.indent_all_var.get())
        return convert.paragraph_indent(convert.own_css(css, app.own_files().get("OEBPS/style.css", "")))

    def sync_indent_all(self):
        """La casilla, con la opción del libro abierto; un EPUB que conserva su CSS no la usa."""
        self.sheet.indent_rule = self.indent_rule()
        with QSignalBlocker(self.indent_all_box):
            self.indent_all_box.setChecked(bool(self.app.indent_all_var.get()))
        self.indent_all_box.setEnabled(not self.app.book.origin or self.app.epub_rebuilt())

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
                    row.setSpacing({0: 8, 1: 6, 2: 6}.get(level, 2))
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
        if style_name in ("Capítulo", "Subtítulo") or (style_name == "Título 3" and self.app.book.origin
                                                       and not self.app.epub_rebuilt()):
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
        base = self.sheet.document().defaultFont()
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
