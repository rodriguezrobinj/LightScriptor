"""Las pestañas de la cinta del editor («Diseño», en design.py). Cada una recibe de ribbon() cómo crear su página, sus
grupos y sus botones."""

import shiboken6
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QAction, QActionGroup, QFont
from PySide6.QtWidgets import QCheckBox, QComboBox, QMenu, QSizePolicy, QToolButton, QVBoxLayout

from lnc.motor import convert
from lnc.editor import editor
from lnc.editor.speech import RATES
from lnc.qt import qtk
from lnc.qt import theme
from lnc.qt.qtk import attach as _attach, row as _row

from . import color_picker
from .reviews import ECHO_KINDS, NAME_KINDS
from .ribbon_widgets import _CenteredMenu, _FontPreviewDelegate, _VoiceBox, grid


class RibbonTabsMixin:
    """Crea los controles de cada pestaña y los deja en self: update_tools y las demás órdenes los buscan ahí."""

    def home_tab(self, page, group, tool, menu_tool):
        """Inicio: deshacer, buscar, copiar formato, letra y párrafo."""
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
        para_grid = grid(h=3, v=4)
        para_grid.addWidget(self.style, 0, 0)
        for col, btn in enumerate((self.left_btn, self.center_btn, self.right_btn, self.justify_btn), 1):
            para_grid.addWidget(btn, 0, col)
        para_grid.addLayout(_row(self.frame_btn, self.list_btn,
                                 tool("Unir", "Une el párrafo con el siguiente: arregla uno partido por un salto de página (Ctrl+J)",
                                      lambda: self.do("join_next"), level=2, glyph="join"),
                                 1, spacing=3), 1, 0, 1, 5)
        group("Párrafo", [para_grid])

    def format_tab(self, page, group, tool, menu_tool):
        """Formato: tipo, tamaño y color de letra, estilos, limpiar, sangría y saltos."""
        sheet = self.sheet
        page("Formato")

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
        group("Letra", [letter_grid])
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
        # Marcado si el párrafo del cursor sale con sangría en el EPUB; «Sangría en todos» es del libro: en «Diseño»
        self.indent_btn = tool("Sangría", "Pone o quita la sangría de la primera línea de los párrafos elegidos. "
                               "Marcado: el párrafo del cursor la lleva", lambda: self.do("toggle_indent", *self.indent_rule()),
                               True, icon="indent")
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

    def insert_tab(self, page, group, tool, menu_tool):
        """Insertar: símbolos, fragmentos, notas, enlaces, imágenes, tablas y capítulos."""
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

    def review_tab(self, page, group, tool, menu_tool, big):
        """Revisar: cambios, avisos, comentarios, marcadores, corrección, asistente y voz."""
        sheet = self.sheet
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
        self.grammar_btn, grammar_menu = menu_tool("Gramática", "LanguageTool revisa la gramática del capítulo abierto y F8 pasa "
                                        "por sus avisos (el motor se elige en Opciones → Ortografía)", [
            ("Revisar este capítulo", self.check_chapter_grammar),
            ("Aviso de gramática siguiente", self.next_grammar), None])
        self.live_action = grammar_menu.addAction("Revisar mientras escribo")
        self.live_action.setCheckable(True)
        self.live_action.triggered.connect(self.toggle_live)
        corr_grid = grid(h=4, v=4)
        corr_grid.addWidget(tool("Ortografía", "Siguiente palabra subrayada desde el cursor, con sus sugerencias "
                                 "(Alt+F7)", self.next_misspelling, glyph="spell", level=2),
                            0, 0, Qt.AlignmentFlag.AlignLeft)
        corr_grid.addWidget(tool("Diccionario…", "Las palabras que la ortografía da por buenas en este libro y su serie: "
                                 "añadir, quitar, importar y exportar", self.dictionary_dialog, glyph="words", level=2),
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

    def view_tab(self, page, group, tool):
        """Vista: paneles, marcas, vistas en oscuro y concentración."""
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

    def table_tools_tab(self, page, group, tool, menu_tool):
        """Tabla, pestaña contextual: solo visible mientras el cursor esté dentro de una (update_table_tab)."""
        tabs = self.ribbon_tabs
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

    def frame_tools_tab(self, page, group, tool, menu_tool):
        """Recuadro, pestaña contextual: solo visible mientras el cursor esté dentro de uno (update_frame_tab)."""
        tabs = self.ribbon_tabs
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
