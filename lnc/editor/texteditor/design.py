"""Pestaña «Diseño» de la cinta: aspecto de títulos, separadores e índice de contenido del libro."""

from pathlib import Path

import shiboken6
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QCheckBox, QComboBox

from lnc.motor import convert
from lnc.qt.qtk import ask_line as _ask_line, filedialog, label as _label

HEADING_OWN = "Archivo propio"  # mismo valor que app.constants.HEADING_OWN (el editor no importa app)
OTHER_SEPARATOR = "Otro…"


class DesignMixin:
    """Controles de diseño del libro en la cinta del editor, con vista previa en vivo."""

    def design_tab(self, page, group, tool, menu_tool):
        """Pestaña «Diseño»: maquetación visual del libro entero (estilo, títulos de capítulo, separadores e índice
        de contenido). Los cambios se guardan en la revisión y actualizan EPUB, hoja web y ventana principal."""
        page("Diseño")

        def compact_combo(chars):
            box = QComboBox()
            box.setMinimumContentsLength(chars)
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            box.view().setMinimumWidth(160)
            return box

        # Grupo «Libro»: estilo general y recuadros
        self.design_style_box = compact_combo(8)
        self.design_style_box.setToolTip(
            "Estilo general del libro (márgenes, sangría y maqueta base). «Original» solo en EPUB de entrada")
        self.design_style_box.activated.connect(lambda _: self.set_design_style(self.design_style_box.currentText()))

        self.design_box_style_box = compact_combo(8)
        self.design_box_style_box.addItems(list(convert.BOX_STYLES))
        self.design_box_style_box.setToolTip("Aspecto por defecto de los recuadros del libro")
        self.design_box_style_box.activated.connect(
            lambda _: self.set_design_box_style(self.design_box_style_box.currentText()))

        group("Libro", [_label("Estilo:"), self.design_style_box], [_label("Marco:"), self.design_box_style_box])

        # Del libro entero, no del párrafo (eso es «Sangría» en «Formato»): va al CSS del EPUB (indent_everywhere)
        self.indent_all_box = QCheckBox("Sangría en todos\nlos párrafos")
        self.indent_all_box.setToolTip(
            "Sangría en la primera línea de todos los párrafos del libro, también del primero tras un título, "
            "subtítulo, separador o ilustración (como piden las normas APA). Títulos, separadores, ilustraciones, "
            "tablas, recuadros, notas y párrafos centrados no la llevan. Desmarcada, ningún párrafo la lleva, salvo los "
            "que la pongan con «Sangría» (Formato)")
        self.indent_all_box.toggled.connect(self.set_indent_all)
        group("Párrafos", [self.indent_all_box])

        # Grupo «Títulos»: estilo visual de los títulos de capítulo (<h1>) y su tipografía
        self.design_title_style_box = compact_combo(9)
        self.design_title_style_box.addItems(convert.TITLE_STYLE_CHOICES)
        self.design_title_style_box.setToolTip(
            "Estilo visual de los títulos de capítulo (clásico, moderno, novela ligera, editorial, línea corta, "
            "doble línea, ornamentado, barra lateral, recuadro, cinta…). «Según el estilo» hereda el del estilo del libro")
        self.design_title_style_box.activated.connect(
            lambda _: self.set_design_title_style(self.design_title_style_box.currentText()))

        self.design_heading_font_box = compact_combo(9)
        self.design_heading_font_box.addItems(convert.HEADING_FONT_CHOICES + [HEADING_OWN])
        self.design_heading_font_box.setToolTip(
            "Letra de los títulos de capítulo. «Archivo propio» permite elegir una fuente TTF u OTF")
        self.design_heading_font_box.activated.connect(
            lambda _: self.set_design_heading_font(self.design_heading_font_box.currentText()))

        group("Títulos",
              [_label("Estilo:"), self.design_title_style_box],
              [_label("Letra:"), self.design_heading_font_box])

        # Grupo «Separadores»: única sección de separadores en la cinta (estilo del libro + insertar e iconos)
        self.design_separator_box = compact_combo(10)
        self.design_separator_box.setToolTip(
            "Aspecto de todos los separadores de escena del libro. Elige uno, «Icono propio» o «Otro…»")
        self.design_separator_box.activated.connect(
            lambda _: self.set_design_separator(self.design_separator_box.currentText()))

        self.break_btn, _ = menu_tool(
            "Insertar ▾",
            "Insertar un separador de escena tras el párrafo actual, o usar iconos en los separadores del libro",
            [("Separador de escena", lambda: self.do("insert_break")), None,
             ("Separadores del libro como icono", self.icon_separators),
             ("Icono propio desde una imagen…", self.own_icon_separator)])

        self.separators_btn = tool(
            "Analizar…",
            "Analizar posibles separadores en todo el libro y decidir por cada variante si es separador o párrafo",
            self.separators_dialog, glyph="scene", level=1)
        self.separators_btn.setAccessibleName("Analizar separadores y párrafos")

        group("Separadores",
              [self.design_separator_box],
              [self.break_btn, self.separators_btn])

        # Grupo «Índice de contenido»: página Contenido, estilo visual, subtítulos, minutos y acceso directo
        self.design_toc_style_box = compact_combo(8)
        self.design_toc_style_box.addItems(convert.TOC_STYLE_CHOICES)
        self.design_toc_style_box.setToolTip(
            "Aspecto de la página «Contenido»: clásico, novela ligera, editorial, con líneas, numerado, tarjetas, "
            "minimalista o compacto")
        self.design_toc_style_box.activated.connect(
            lambda _: self.set_design_toc_style(self.design_toc_style_box.currentText()))

        self.design_toc_open_btn = tool(
            "Ver índice", "Abre «Contenido» en el editor y muestra la vista previa del índice EPUB",
            self.open_toc_section, glyph="nav", level=1)

        self.design_contents_box = QCheckBox("Contenido")
        self.design_contents_box.setToolTip(
            "Incluye la página «Contenido» tras la portada, con el índice de capítulos del libro")
        self.design_contents_box.toggled.connect(self.set_design_contents)

        self.design_reading_box = QCheckBox("Minutos")
        self.design_reading_box.setToolTip(
            "Muestra los minutos estimados de lectura junto a cada capítulo en «Contenido»")
        self.design_reading_box.toggled.connect(self.set_design_reading)

        self.design_toc_subtitles_box = QCheckBox("Subtítulos")
        self.design_toc_subtitles_box.setToolTip(
            "Incluye los subtítulos debajo de cada capítulo en «Contenido» y en el índice del lector")
        self.design_toc_subtitles_box.toggled.connect(self.set_design_toc_subtitles)

        group("Índice de contenido",
              [self.design_contents_box, self.design_toc_style_box, self.design_toc_open_btn],
              [self.design_reading_box, self.design_toc_subtitles_box])

        self.design_full_page_box = QCheckBox("Página completa")
        self.design_full_page_box.setToolTip(
            "Cada ilustración centrada va sola en su página, a pantalla completa y sin márgenes, como en el PDF")
        self.design_full_page_box.toggled.connect(self.set_design_full_page)
        self.compact.append((self.design_full_page_box, "Página completa", "Completa", 1))  # si la cinta no cabe
        group("Ilustraciones", [self.design_full_page_box])

    def _fill_design_separator_box(self):
        """Rellena el combo de separadores conservando un separador personalizado si el libro tiene uno."""
        current = convert.separator_choice(self.app.separator_var.get())
        items = list(convert.SEPARATOR_CHOICES)
        if current and current not in items and current != OTHER_SEPARATOR:
            items.append(current)
        items.append(OTHER_SEPARATOR)
        with QSignalBlocker(self.design_separator_box):
            self.design_separator_box.clear()
            self.design_separator_box.addItems(items)
            self.design_separator_box.setCurrentText(current if current in items else items[0])

    def sync_design_controls(self):
        """Sincroniza los controles de la pestaña «Diseño» con las opciones actuales del libro."""
        if not hasattr(self, "design_style_box") or not shiboken6.isValid(self.design_style_box):
            return
        app = self.app
        styles = ([convert.ORIGINAL] if app.book and app.book.origin else []) + list(convert.STYLES)
        with QSignalBlocker(self.design_style_box):
            self.design_style_box.clear()
            self.design_style_box.addItems(styles)
            cur_style = app.style_var.get()
            self.design_style_box.setCurrentText(cur_style if cur_style in styles else styles[0])

        with QSignalBlocker(self.design_box_style_box):
            box_style = app.box_style_var.get()
            self.design_box_style_box.setCurrentText(box_style if box_style in convert.BOX_STYLES else "Sencillo")

        with QSignalBlocker(self.design_title_style_box):
            title_style = app.title_style_var.get()
            self.design_title_style_box.setCurrentText(
                title_style if title_style in convert.TITLE_STYLES else "Según el estilo")

        with QSignalBlocker(self.design_heading_font_box):
            hfont = app.heading_font_var.get()
            choices = convert.HEADING_FONT_CHOICES + [HEADING_OWN]
            self.design_heading_font_box.setCurrentText(hfont if hfont in choices else choices[0])

        self._fill_design_separator_box()

        contents_on = bool(app.contents_var.get())
        with QSignalBlocker(self.design_contents_box):
            self.design_contents_box.setChecked(contents_on)
        with QSignalBlocker(self.design_reading_box):
            self.design_reading_box.setChecked(bool(app.reading_var.get()))
        with QSignalBlocker(self.design_toc_subtitles_box):
            self.design_toc_subtitles_box.setChecked(bool(app.toc_subtitles_var.get()))
        with QSignalBlocker(self.design_full_page_box):
            self.design_full_page_box.setChecked(bool(app.full_page_var.get()))
        with QSignalBlocker(self.design_toc_style_box):
            toc_style = app.toc_style_var.get()
            self.design_toc_style_box.setCurrentText(toc_style if toc_style in convert.TOC_STYLES else "Clásico")

        self.design_toc_style_box.setEnabled(contents_on)
        self.design_reading_box.setEnabled(contents_on)

    def _apply_design_change(self, note=""):
        """Persiste una opción de «Diseño» y refresca las vistas previas del editor y de la ventana principal."""
        self.files_written = False
        self.app.save_review()
        self._redraw_css_previews()
        self.app.update_preview()
        if note:
            self.tell(note)

    def set_design_style(self, style):
        if self.closed or not style or self.app.style_var.get() == style:
            return
        self.app.style_var.set(style)
        self._apply_design_change(f"Estilo del libro: «{style}»")
        self.apply_indent_rule()  # Moderno y Novela web no sangran
        self.focus_page()

    def set_design_box_style(self, style):
        if self.closed or not style or self.app.box_style_var.get() == style:
            return
        self.app.box_style_var.set(style)
        self.sheet.box_style = style
        self.sheet.viewport().update()
        self._apply_design_change(f"Estilo de recuadros: «{style}»")
        self.focus_page()

    def set_design_title_style(self, style):
        if self.closed or not style or self.app.title_style_var.get() == style:
            return
        self.app.title_style_var.set(style)
        self._apply_design_change(f"Estilo de los títulos: «{style}»")
        self.focus_page()

    def set_design_heading_font(self, choice):
        if self.closed or not choice:
            return
        if choice == HEADING_OWN:
            current_file = self.app.heading_font_file_var.get()
            path = filedialog.askopenfilename(
                filetypes=[("Fuente", "*.ttf *.otf")], title="Fuente de los títulos",
                initialdir=str(Path(current_file).parent) if current_file and Path(current_file).is_file() else "",
                parent=self.win)
            if path and Path(path).is_file():
                self.app.heading_font_file_var.set(path)
                self.app.heading_font_var.set(HEADING_OWN)
                self._apply_design_change(f"Letra de los títulos: {Path(path).name}")
            elif not current_file or not Path(current_file).is_file():
                self.sync_design_controls()
            else:
                self.app.heading_font_var.set(HEADING_OWN)
                self._apply_design_change(f"Letra de los títulos: {Path(current_file).name}")
            self.focus_page()
            return
        if self.app.heading_font_var.get() == choice:
            return
        self.app.heading_font_var.set(choice)
        self._apply_design_change(f"Letra de los títulos: «{choice}»")
        self.focus_page()

    def set_design_separator(self, choice):
        if self.closed or not choice:
            return
        if choice == OTHER_SEPARATOR:
            current = self.app.separator_var.get()
            initial = "" if current in convert.SEPARATOR_CHOICES else current
            typed = _ask_line(self.win, "Separador", "Separador de escena (se pone tal cual entre las escenas):", initial)
            if not typed or not typed.strip():
                self.sync_design_controls()
                self.focus_page()
                return
            choice = typed.strip()
        if choice == "Icono propio":
            self.own_icon_separator()
            self.focus_page()
            return
        self.app.separator_var.set(choice)
        self.app.separator_changed(self.win)
        self.sync_design_controls()
        self._apply_design_change(f"Separador de escena: «{self.app.separator_var.get()}»")
        self.focus_page()

    def set_design_contents(self, on):
        on = bool(on)
        if self.closed or bool(self.app.contents_var.get()) == on:
            return
        self.app.contents_var.set(on)
        self.sync_design_controls()
        self._apply_design_change("Página «Contenido» incluida" if on else "Página «Contenido» desactivada")

    def set_design_reading(self, on):
        on = bool(on)
        if self.closed or bool(self.app.reading_var.get()) == on:
            return
        self.app.reading_var.set(on)
        self._apply_design_change("Minutos de lectura en el índice" if on else "Sin minutos de lectura en el índice")

    def set_design_toc_subtitles(self, on):
        on = bool(on)
        if self.closed or bool(self.app.toc_subtitles_var.get()) == on:
            return
        self.app.toc_subtitles_var.set(on)
        self._apply_design_change("Subtítulos incluidos en el índice" if on else "Solo capítulos en el índice")

    def set_design_full_page(self, on):
        on = bool(on)
        if self.closed or bool(self.app.full_page_var.get()) == on:
            return
        self.app.full_page_var.set(on)
        self._apply_design_change("Ilustraciones a página completa" if on else "Ilustraciones dentro del texto")

    def set_design_toc_style(self, style):
        if self.closed or not style or self.app.toc_style_var.get() == style:
            return
        self.app.toc_style_var.set(style)
        self._apply_design_change(f"Estilo del índice: «{style}»")
        self.focus_page()

    def open_toc_section(self):
        """Abre la sección «Contenido» en la hoja y, si hay panel EPUB disponible, cambia a él para verlo renderizado."""
        if self.current != (-1, -1):
            self.open_section(-1, -1)
        if self.side_web is not None:
            if not self.side_shown():
                self.toggle_side()
            if self.side_tabs.currentIndex() != 1:
                self.side_tabs.setCurrentIndex(1)
            else:
                self.draw_web()
        self.tell("«Contenido»: renombra capítulos a la izquierda y ajusta su estilo en «Diseño»")
