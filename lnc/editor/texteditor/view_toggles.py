"""Controles de vista y concentración del editor."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QWidget

from lnc.qt import qtk

class ViewTogglesMixin:
    def page_width(self, percent=None):
        """Ancho máximo de la hoja: crece con la letra, como la página en Word."""
        return int(820 * (percent or self.text_zoom.value()) / 100)

    def set_text_zoom(self, percent):
        self.sheet.set_zoom(percent)
        self.queue_text_width()
        share = self.page_share if self.focused else 1.0  # más ancha solo en pantalla completa
        self.sheet.setMaximumWidth(int(self.page_width(percent) * share))
        font = QFont(self.code.font())
        font.setPointSizeF(max(6.0, 9 * percent / 100))  # el código, a la par, conservando monoespaciada
        self.code.setFont(font)
        self.text_zoom_label.setText(f"{percent} %")

    def toggle_focus(self):
        """F11: modo concentración, solo la hoja a pantalla completa, sin cinta, barras ni paneles. Se cambia de
        capítulo con dos flechas a los lados de la hoja, y el capítulo y Revisado pasan a la barra de abajo (sin
        ellos no había cómo cambiar de capítulo). F11 o Esc vuelven como estaba."""
        if not self.focused and self.print_layout_visible():
            self._leave_print_layout()
        if not self.focused and self.code.isVisible():  # pantalla completa: solo la hoja, sin el código
            self.toggle_code()
            if self.code.isVisible():  # el código tiene un error: se arregla antes
                return
        if not self.focused and self.web_on:  # la hoja web se oculta: lo escrito en ella, a la hoja
            self.flush_web(lambda: (self.web_done(), self.sheet.setFocus()))
        self.focused = not self.focused
        self.drop_ribbon()
        for button in (self.focus_prev, self.focus_next):
            button.setVisible(self.focused)
        self.set_text_zoom(self.text_zoom.value())  # el ancho elegido en pantalla completa, solo en ella
        if not self.focused:
            self.desk.unsetCursor()
        self.show_chapter(next((n for n, s in enumerate(self.sections) if s[1:3] == self.current), None))
        self.place_chapter_buttons()
        if self.focused:
            self.before_focus = [w for w in (self.ribbon_bar, self.side, self.nav_box, self.files_box,
                                             self.view_tabs, self.find_frame,
                                             self.link_frame, self.split_frame, self.issue_frame, self.resume_frame)
                                 if not w.isHidden()]
            for widget in self.before_focus:
                widget.hide()
            self.win.showFullScreen()
            self.tell("F11 o Esc para salir")
        else:
            for widget in self.before_focus:
                widget.show()
            # De pantalla completa a maximizada de golpe, Windows la dejaba más ancha que la pantalla
            self.win.showNormal()
            self.later("maximize", 0, self.win.showMaximized)
            self.note.setText("")
        self.focus_page()

    def place_chapter_buttons(self):
        row = self.status_row if self.focused else self.tabs_row
        for n, widget in enumerate((self.back_btn, self.forward_btn, self.chapter_btn, self.review_btn), 2):
            row.insertWidget(n, widget)
        # Con esos cuatro botones, en una pantalla estrecha (zoom de Windows al 150 %) la barra se montaba
        self.status.setVisible(not self.focused or self.win.screen().availableGeometry().width() >= 1100)

    def reset_view(self):
        """Devuelve los controles a la vista de entrada con las preferencias de esta apertura."""
        self.win.setWindowState(Qt.WindowState.WindowNoState)
        if self.focused:
            self.focused = False
            self.place_chapter_buttons()
        self.ribbon_pinned, self.pinned_at = True, 0.0
        self.drop_ribbon()
        self.ribbon_bar.show()
        self.ribbon_tabs.setCurrentIndex(0)
        self.family_box.setCurrentIndex(-1)
        self.family_box.setPlaceholderText("Letra")
        self.focus_prev.hide()
        self.focus_next.hide()
        self.desk.unsetCursor()
        self.side.show()
        self.side_btn.setChecked(True)
        self.side_dark = bool(self.app.dark_var.get() or self.app.settings.get("editor_dark", False))
        with QSignalBlocker(self.dark_box):
            self.dark_box.setChecked(self.side_dark)
        self.view_tabs.show()
        with QSignalBlocker(self.view_tabs), QSignalBlocker(self.side_tabs):
            self.view_tabs.setCurrentIndex(0)
            self.side_tabs.setCurrentIndex(0)
        self.desk.show()
        self.sheet.show()
        self.code.hide()
        self.code.setReadOnly(False)  # cerrada en el código de «Contenido»: el del capítulo no se abría
        self.code_bar.hide()
        self.disarm_painter()
        self.read_btn.setChecked(False)
        self.hide_bars()
        self.reset_find_bar()
        for entry in (self.link_entry, self.split_entry, self.glossary_filter, self.chapter_filter):
            entry.clear()
        for label in (self.link_info, self.split_info, self.resume_label, self.issue_title, self.issue_text,
                      self.note, self.page_label):
            label.setText("")
        self.link_chapter.clear()
        self.chapter_list.clear()
        self.nav.clear()
        self.glossary_tree.clear()
        self.notes_tree.clear()
        self.toc_tree.clear()
        self.files.clear()
        self.files_fonts_note.setText("")
        self.files_fonts_note.setToolTip("")
        self.files_fonts_note.hide()
        self.nav_box.setVisible(bool(self.app.settings.get("editor_nav")))
        self.sync_nav_tab()
        self.show_files(bool(self.app.settings.get("editor_files")))
        self.source_note.hide()
        self._reset_pdf_preview()
        with QSignalBlocker(self.text_zoom):
            self.text_zoom.setValue(self.option("editor_zoom"))

    def fit_ribbon_to_view(self):
        """La cinta, solo con lo que vale: con el código a la vista, Vista y Deshacer (el deshacer del código: con la
        pestaña entera apagada se quedaba gris aunque hubiera qué deshacer); si se escribe en la hoja web, toda."""
        on = not self.code.isVisible() or self.web_on
        if not on and self.painter_mode is not None:
            self.disarm_painter()
        keep = (self.undo_btn, self.redo_btn, self.edit_group)
        for n in range(self.ribbon_pages.count()):
            if self.ribbon_tabs.tabText(n) in ("Vista", "Diseño"):  # Vista y Diseño siguen activas con el código
                continue
            page = self.ribbon_pages.widget(n).widget()
            page.setEnabled(True)
            for child in page.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly):
                if child not in keep:
                    child.setEnabled(on)
        self.sync_undo()

    def toggle_marks(self):
        """Vista → «Marcas»: las marcas de formato en la hoja, recordadas."""
        on = self.marks_btn.isChecked()
        self.sheet.show_marks(on)
        self.app.settings["editor_marks"] = on
        self.app.save_settings()

    def side_shown(self):
        return not self.side.isHidden() and self.split.sizes()[3] > 0

    def toggle_side(self):
        """Vista → «Panel lateral»: oculta o muestra el panel de la derecha de un clic, sin arrastrar el divisor.
        Con la hoja web activa, lo escrito en ella pasa antes a la hoja."""
        if self.side_shown():
            if self.web_on:
                self.flush_web(lambda: (self.web_done(), self.toggle_side()))
                return
            self.side.hide()
        else:
            self.side.show()
            sizes = self.split.sizes()
            if sizes[3] <= 0:  # plegado con el divisor: la mitad de la hoja
                sizes[3] = sizes[2] = max(sizes[2], 2) // 2
                self.split.setSizes(sizes)
            self.later("panel", 80, self.redraw)
        self.side_btn.setChecked(self.side_shown())
