"""Ventana no modal para editar las hojas CSS del libro, enteras, con vista previa en vivo."""

import os
import posixpath
import traceback
import zipfile

import shiboken6
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import QApplication, QCheckBox, QFrame, QHBoxLayout, QSplitter, QTabBar, QVBoxLayout, QWidget

from lnc.editor import editor
from lnc.motor import convert
from lnc.qt import theme
from lnc.qt.qtk import Dialog, button as _button, label as _label, messagebox, row as _row
from lnc.util import sidefiles
from lnc.util.sidefiles import file_size as _file_size
from . import css_sample


CSS_VALIDATE_MS = 180
CSS_PREVIEW_MS = 400
CSS_SAMPLE_MS = 150  # el cursor quieto este tiempo antes de cambiar la muestra


class CssPanelMixin:
    """Edita archivos .css del libro en su ventana, como los demás archivos del explorador, con vista previa."""

    def css_panel_widget(self):
        """Crea la ventana de CSS (vacía y oculta hasta abrir un .css del explorador): no modal, la hoja sigue
        usable detrás. La ✕ y Esc preguntan si hay cambios sin guardar."""
        panel = self.css_panel = QFrame()
        win = self.css_window = Dialog(self.win)
        win.setWindowTitle("Hoja de estilo")
        win.resize(1150, 700)
        win.on_reject = self.close_css_window
        # los atajos de la ventana del editor no llegan a esta: Ir a la línea, también aquí
        QShortcut(QKeySequence("Ctrl+G"), win, self.goto_position).setAutoRepeat(False)
        holder = QVBoxLayout(win)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.addWidget(panel)
        column = QVBoxLayout(panel)
        pad = theme.SPACE["pad"]
        gap = theme.SPACE["tight"]
        column.setContentsMargins(pad, pad, pad, pad)
        column.setSpacing(gap)

        self._css_val_timer = QTimer(panel)
        self._css_val_timer.setSingleShot(True)
        self._css_val_timer.timeout.connect(self.check_css_panel)

        self._css_preview_timer = QTimer(panel)
        self._css_preview_timer.setSingleShot(True)
        self._css_preview_timer.timeout.connect(self.apply_css_preview)

        self._css_sample_timer = QTimer(panel)
        self._css_sample_timer.setSingleShot(True)
        self._css_sample_timer.timeout.connect(self.show_css_sample)

        self._reset_css_panel()
        return panel

    def _reset_css_panel(self):
        self._clear_css_widgets()
        self._css_path = None
        self._css_layered = False
        self._css_original = ""
        self._css_initial = ""
        self._css_applied = ""
        self._css_had_override = False
        self._css_saved_override = None
        self._css_is_extra = False
        self._css_saved_extra = None
        self._css_link_box = None
        self._css_errors = []
        self.css_panel.parts = {}
        self.css_panel.hide()
        self.css_window.hide()

    def _clear_css_widgets(self):
        """Vacía los widgets internos al cerrar o cambiar de archivo: cerrado no deja botones ocultos en la ventana."""
        layout = self.css_panel.layout()
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
            elif item.layout() is not None:
                sub = item.layout()
                while sub.count():
                    child = sub.takeAt(0)
                    if child.widget() is not None:
                        child.widget().setParent(None)
                        child.widget().deleteLater()
        self._css_code = None
        self._css_view = None
        self._css_tabs = None
        self._css_shown = None  # lo que enseña la vista: la muestra (css_sample.Sample) o «libro»
        self._css_header = None
        self._css_status = None
        self._css_link_box = None

    def open_css_panel(self, path, data=None):
        """Abre path (.css) en el panel acoplado. Si ya hay otro .css con cambios sin guardar, pregunta antes."""
        if self._css_path == path and not self.css_panel.isHidden():
            self.css_window.raise_()  # abierta detrás del editor: al frente
            self.css_window.activateWindow()
            if self._css_code is not None and shiboken6.isValid(self._css_code):
                self._css_code.setFocus()
            return True
        if self._css_path is not None and not self.css_panel.isHidden():
            if self.css_panel_dirty():
                if not self.confirm_close_css():
                    return False
            else:
                self._stop_css_timers()
                if self.revert_css_provisional():
                    self._redraw_css_previews()
        extra = self.app.book.extra_files or {}
        is_extra = path in extra
        if data is None:
            try:
                if is_extra:
                    data = convert.extra_file_bytes(extra[path])
                    if data is None:
                        raise OSError("Archivo no encontrado")
                else:
                    if not self.app.epub_files() and not os.path.exists(self.files_path):
                        self.write_files(self.files_path)
                    with zipfile.ZipFile(self.app.epub_files() or self.files_path) as z:
                        data = z.read(path)
            except Exception:
                sidefiles.log_error(traceback.format_exc())
                messagebox.showwarning("Explorador de archivos", f"No se pudo leer {path}.", parent=self.win)
                return False

        overrides = self.app.book.css_overrides
        whole = data.decode("utf-8", "replace")
        size = _file_size(len(data))
        # Un PDF: la app rehace su hoja con Estilo, Letra y Perfil; lo que se añade al final va detrás (write_epub) y
        # la sigue dejando cambiar; si se tocan o quitan sus reglas, el libro usa la hoja entera (convert.FULL_CSS).
        # Un EPUB de entrada o un CSS añadido manualmente: la hoja es suya entera
        layered = (not self.app.epub_files()) and not is_extra
        if layered:
            mine = overrides.get(path, "")
            if mine.startswith(convert.FULL_CSS):
                app_css = (self.app_file(path) or b"").decode("utf-8", "replace")
                current_css = mine[len(convert.FULL_CSS):]
            else:
                app_css = whole[:len(whole) - len(mine)] if mine and whole.endswith(mine) else whole
            original_css = app_css
        elif is_extra:
            original_css = whole
            current_css = whole
        else:
            original_css = whole
            current_css = overrides.get(path, original_css)
        # Siempre con formato (una declaración por línea); lo propio de un PDF, aparte: sigue detrás de lo de la app
        original_css = editor.format_css(original_css)
        if layered and not mine.startswith(convert.FULL_CSS):
            own = editor.format_css(mine)
            current_css = original_css + ("\n" + own if own else "")
        else:
            current_css = editor.format_css(current_css)
        self._stop_css_timers()
        self._clear_css_widgets()

        column = self.css_panel.layout()
        header = self._css_header = _label(f"{path} · {size}", "muted")
        header.setWordWrap(False)
        header.setToolTip(path)
        column.addLayout(_row(header, 1))
        if is_extra:
            link_box = self._css_link_box = QCheckBox("Enlazar automáticamente en los capítulos")
            link_box.setChecked(bool(extra[path].get("link")))
            link_box.toggled.connect(lambda _: self._on_css_text_changed())
            column.addWidget(link_box)
        elif layered:
            hint = _label("Todo el CSS del libro. Lo que añades al final va detrás del de la app, que sigue cambiando "
                          "con Estilo, Letra y Perfil; si cambias o quitas sus reglas, el libro usa esta hoja entera "
                          "(«Restablecer» vuelve a la de la app).", "muted")
            hint.setWordWrap(True)
            column.addWidget(hint)
        elif self.app.epub_rebuilt():
            hint = _label("En EPUB 2 el libro se rehace con el estilo de la aplicación: esta hoja del EPUB original no va "
                          "en él. Para cambiar la suya, «Estilo de la aplicación» en Opciones → «Aspecto».", "muted")
            hint.setWordWrap(True)
            column.addWidget(hint)

        code = editor.CssEdit(theme.code_colors(self.app.dark))
        self.bind_find_keys(code)
        view = self._css_view = self.preview_view()
        if view is None:
            column.addWidget(code, 1)
        else:
            halves = QSplitter(Qt.Orientation.Horizontal)
            halves.addWidget(code)
            halves.addWidget(self._css_view_box(view))
            halves.setSizes([650, 450])
            column.addWidget(halves, 1)

        status_btn = self._css_status = _button(f"{theme.ICONS['ok']} CSS válido", self._goto_css_error, "ok")
        status_btn.setFlat(True)
        fmt_btn = _button("Formatear", self.format_css_panel)
        reset_btn = _button("Restablecer", self.reset_css_panel)
        reset_btn.setToolTip("Vuelve a la última versión guardada" if is_extra
                             else "Vuelve al CSS de la app, sin tus cambios" if layered
                             else "Vuelve al CSS original del libro")
        save_btn = _button("Guardar", self.save_css_panel, "primary")
        cancel_btn = _button("Cancelar", self.cancel_css_panel)
        column.addLayout(_row(status_btn, 1, fmt_btn, reset_btn))
        column.addLayout(_row(1, save_btn, cancel_btn))

        code.setPlainText(current_css)
        code.textChanged.connect(self._on_css_text_changed)
        code.cursorPositionChanged.connect(self.update_code_position)
        code.cursorPositionChanged.connect(self._on_css_cursor)

        self._css_path = path
        self._css_layered = layered
        self._css_original = original_css
        self._css_initial = self._css_applied = code.code()
        self._css_had_override = path in overrides
        self._css_saved_override = overrides.get(path)
        self._css_is_extra = is_extra
        self._css_saved_extra = dict(extra[path]) if is_extra else None
        self._css_code = code
        self.css_window.setWindowTitle(path.rsplit("/", 1)[-1])

        self.css_panel.setProperty("path", path)
        self.css_panel.parts = {
            "code": code,
            "status": status_btn,
            "format": fmt_btn,
            "reset": reset_btn,
            "save": save_btn,
            "cancel": cancel_btn,
            "check": self.check_css_panel,
            "preview": self.apply_css_preview,
            "view": view,
            "tabs": self._css_tabs,
            "about": self._css_about if view is not None else [],
            "header": header,
            "link": self._css_link_box,
        }
        self.check_css_panel()
        self._show_css_panel()
        self.show_css_preview()
        code.setFocus()
        self.sync_navigation_history()
        return True

    def _css_view_box(self, view):
        """La mitad derecha: «Muestra» (lo que hace el atributo del cursor) y «Libro» (el capítulo), en una sola vista."""
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(theme.SPACE["gap"], 0, 0, 0)
        column.setSpacing(theme.SPACE["tight"])
        tabs = self._css_tabs = QTabBar()
        tabs.setDrawBase(False)
        tabs.addTab("Muestra")
        tabs.addTab("Libro")
        tabs.setTabToolTip(0, "Lo que hace el atributo donde está el cursor")
        tabs.setTabToolTip(1, "El capítulo abierto con este CSS")
        tabs.currentChanged.connect(lambda _: self.show_css_preview())
        column.addWidget(tabs, 0, Qt.AlignmentFlag.AlignLeft)
        self._css_about = [_label("", "section"), _label(""), _label("", "muted")]
        for text in self._css_about:
            text.setTextFormat(Qt.TextFormat.PlainText)  # el CSS y los selectores («ol > li») no son HTML
            text.setWordWrap(True)
            column.addWidget(text)
        row = QHBoxLayout()
        row.setSpacing(0)
        row.addWidget(view, 1)
        row.addWidget(view.bar)
        column.addLayout(row, 1)
        view.paged.connect(lambda _: self._probe_css_sample())
        return box

    def _show_css_panel(self):
        """Muestra la ventana de CSS delante del editor."""
        self.css_panel.show()
        self.css_window.show()
        self.css_window.raise_()
        self.css_window.activateWindow()

    def css_value(self, text):
        """Lo que va a css_overrides con el CSS text de la ventana (None: nada propio). Un PDF: lo añadido al final
        de la hoja de la app, o la hoja entera (convert.FULL_CSS) si se tocaron sus reglas. El formato no cuenta: no
        desliga el libro de la hoja de la app ni cambia lo guardado."""
        formatted = editor.format_css(text)
        if formatted == self._css_original:
            return None
        if text == self._css_initial:
            return self._css_saved_override
        if not self._css_layered:
            return text
        if text.startswith(self._css_original):
            return text[len(self._css_original):]
        if formatted.startswith(self._css_original):
            return formatted[len(self._css_original):]
        return convert.FULL_CSS + text

    def _css_page(self):
        """El archivo del capítulo abierto en el editor."""
        start = self.current[0] if self.current else None
        return next((p for p, k in self.file_sections.items() if k == start), None) or next(
            (p for p, k in sorted(self.file_sections.items(), key=lambda item: item[1]) if k >= 0), None)

    def _css_book_data(self):
        """Los bytes del EPUB que enseña la vista, o None si no se puede leer."""
        return self.files_zip_bytes() or None

    def show_css_preview(self):
        """La vista de la ventana de CSS con el CSS que se escribe: «Muestra» o, en «Libro», el capítulo abierto."""
        view = self._css_view
        if view is None or not shiboken6.isValid(view) or self._css_code is None:
            return
        book_tab = self._css_tabs.currentIndex() == 1
        for text in self._css_about:
            text.setVisible(not book_tab and bool(text.text()))
        if not book_tab:
            self.show_css_sample()
            return
        page, data = self._css_page(), self._css_book_data()
        if page is None or data is None:
            return
        keep, self._css_shown = self._css_shown == "libro" and view.loads > 0, "libro"
        view.show_file(data, page, self.file_size_for_preview(), self.side_dark,
                       override={self._css_path: self._css_code.code().encode("utf-8")}, keep=keep)

    def _on_css_cursor(self):
        if self._css_tabs is not None and self._css_tabs.currentIndex() == 0:
            self._css_sample_timer.start(CSS_SAMPLE_MS)

    def show_css_sample(self):
        """«Muestra»: el elemento de la regla del cursor, con y sin su atributo (css_sample), y qué hace."""
        view, code = self._css_view, self._css_code
        if (self.closed or view is None or not shiboken6.isValid(view) or code is None
                or self._css_tabs.currentIndex() != 0):
            return
        text = code.code()
        last = self._css_shown if isinstance(self._css_shown, css_sample.Sample) else None
        if last and text != self._css_sample_text and editor.validate_css(text):
            return  # a medio escribir: sigue la de antes
        pos = len(text.encode("utf-16-le")[:code.textCursor().position() * 2].decode("utf-16-le", "ignore"))  # Qt: UTF-16
        rule, decl = css_sample.rule_at(text, pos)
        data = None
        if not view.zip.files:
            data = self._css_book_data()
            if data is None:
                return
            view.zip.load(data)
        if rule is None:
            for label, words in zip(self._css_about, ("", "", "Escribe una regla para ver aquí lo que hace.")):
                label.setText(words)
                label.setVisible(bool(words))
            return
        sample = css_sample.build(view.zip.files, self._css_path, text, rule, decl, self._css_page())
        self._css_sample_text = text
        if last and sample == last:
            return
        self._css_shown = sample
        for label, words in zip(self._css_about, (sample.title, sample.about, sample.note)):
            label.setText(words)
            label.setVisible(bool(words))
        # Siempre sobre papel blanco: el modo oscuro del lector cambia los colores y aquí se miran los del CSS
        path = posixpath.join(posixpath.dirname(self._css_path), css_sample.NAME)
        view.show_file(None, path, None, override={path: sample.page})

    def _probe_css_sample(self):
        """Con la muestra ya cargada: sombrea margen y relleno, y avisa si el atributo no cambia nada."""
        sample, view = self._css_shown, self._css_view
        if not isinstance(sample, css_sample.Sample) or view is None or not shiboken6.isValid(view):
            return
        note = self._css_about[2]

        def answer(result):
            words = {"same": "Quitarlo no cambia nada en esta muestra: ya sería así, o manda otra regla.",
                     "empty": "Aquí vale 0: no deja espacio."}.get(result)
            if self._css_shown is sample and shiboken6.isValid(note):
                note.setText(f"{words or ''} {sample.note}".strip())
                note.setVisible(bool(note.text()))

        view.evaluate(sample.probe, answer)

    def _stop_css_timers(self):
        if hasattr(self, "_css_val_timer") and shiboken6.isValid(self._css_val_timer):
            self._css_val_timer.stop()
        if hasattr(self, "_css_preview_timer") and shiboken6.isValid(self._css_preview_timer):
            self._css_preview_timer.stop()
        if hasattr(self, "_css_sample_timer") and shiboken6.isValid(self._css_sample_timer):
            self._css_sample_timer.stop()

    def _on_css_text_changed(self):
        self._css_val_timer.start(CSS_VALIDATE_MS)
        self._css_preview_timer.start(CSS_PREVIEW_MS)

    def _goto_css_error(self):
        if self._css_errors and self._css_code is not None and shiboken6.isValid(self._css_code):
            self._css_code.goto_line(self._css_errors[0][0])

    def check_css_panel(self):
        """Valida el CSS actual y actualiza el indicador y el subrayado de errores."""
        if self._css_code is None or not shiboken6.isValid(self._css_code):
            return []
        self._css_errors = editor.validate_css(self._css_code.code())
        self._css_code.set_errors(self._css_errors)
        if self._css_errors:
            n = len(self._css_errors)
            first = self._css_errors[0][1]
            label = first if n == 1 else f"{convert.counted(n, 'aviso')} — {first}"
            self._css_status.setText(f"{theme.ICONS['warn']} {label}")
            self._css_status.setObjectName("warn")
        else:
            self._css_status.setText(f"{theme.ICONS['ok']} CSS válido")
            self._css_status.setObjectName("ok")
        self._css_status.style().unpolish(self._css_status)
        self._css_status.style().polish(self._css_status)
        return self._css_errors

    def format_css_panel(self):
        """Formatea el CSS del panel conservando el deshacer del editor."""
        if self._css_code is None or not shiboken6.isValid(self._css_code):
            return
        formatted = editor.format_css(self._css_code.code())
        if formatted != self._css_code.code():
            cursor = self._css_code.textCursor()
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.insertText(formatted)
        self.check_css_panel()

    def reset_css_panel(self):
        """Vuelve al CSS original del libro (o al de la app en un PDF, sin lo propio)."""
        if self._css_code is None or not shiboken6.isValid(self._css_code):
            return
        if self._css_code.code() != self._css_original:
            cursor = self._css_code.textCursor()
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.insertText(self._css_original)
        self.check_css_panel()

    def css_panel_dirty(self):
        """¿Tiene el panel de CSS cambios sin guardar respecto a lo abierto?"""
        if not (
            self._css_path
            and hasattr(self, "css_panel")
            and shiboken6.isValid(self.css_panel)
            and not self.css_panel.isHidden()
            and self._css_code is not None
            and shiboken6.isValid(self._css_code)
        ):
            return False
        if self._css_code.code() != self._css_initial:
            return True
        if self._css_is_extra and self._css_link_box is not None and self._css_saved_extra is not None:
            return bool(self._css_link_box.isChecked()) != bool(self._css_saved_extra.get("link"))
        return False

    def css_panel_focused(self):
        """¿Está el foco del teclado dentro del panel de CSS?"""
        focus = QApplication.focusWidget()
        return bool(
            focus is not None
            and hasattr(self, "css_panel")
            and shiboken6.isValid(self.css_panel)
            and (focus is self.css_panel or self.css_panel.isAncestorOf(focus))
        )

    def apply_css_preview(self):
        """Aplica el CSS provisionalmente (sin save_review) si no tiene errores y redibuja EPUB y Hoja web."""
        self._css_preview_timer.stop()
        if (self.closed or not self._css_path or not shiboken6.isValid(self.css_panel)
                or self.css_panel.isHidden() or self._css_code is None or not shiboken6.isValid(self._css_code)):
            return False
        if self.check_css_panel():
            return False
        text = self._css_code.code()
        extra_link = bool(self._css_link_box.isChecked()) if self._css_link_box is not None else False
        if self._css_is_extra:
            entry = (self.app.book.extra_files or {}).get(self._css_path)
            if entry is None or (text == self._css_applied and bool(entry.get("link")) == extra_link):
                return False
            entry["text"] = text
            entry["link"] = extra_link
            self._css_applied = text
            self._redraw_css_previews()
            self.show_css_preview()
            return True
        if text == self._css_applied:
            return False
        overrides = self.app.book.css_overrides
        value = self.css_value(text)
        if value is None:
            overrides.pop(self._css_path, None)
        else:
            overrides[self._css_path] = value
        self._css_applied = text
        self._redraw_css_previews()
        self.show_css_preview()
        return True

    def _redraw_css_previews(self, indents=True):
        """Redibuja la pestaña «EPUB», la «Hoja web» y los títulos y párrafos de «Hoja» con el CSS actual del libro.
        indents: también la sangría de las hojas abiertas, por si el CSS cambió la regla del libro."""
        if self.closed:
            return
        before = editor.formats.CSS
        self._use_book_style()
        if self.web_shown():
            self.draw_web()
        self.reload_web_for_css()
        self.schedule_pdf_preview(options_changed=True)
        if indents:
            self.apply_indent_rule()  # «p { text-indent: … }» escrito a mano: la hoja lo dibuja
        # títulos en «Hoja» fieles al estilo, letra, plantilla y CSS del EPUB
        self.apply_heading_style(force=editor.formats.CSS is not before)

    def save_css_panel(self):
        """Persiste el CSS editado en book.css_overrides, guarda la revisión y actualiza las vistas."""
        self._stop_css_timers()
        if not self._css_path or self._css_code is None or not shiboken6.isValid(self._css_code):
            return False
        path = self._css_path
        text = self._css_code.code()
        errs = editor.validate_css(text)
        if errs:
            msg = "\n".join(m for _, m in errs[:5])
            if not messagebox.askyesno("CSS con avisos", f"Se encontraron avisos en {path}:\n\n{msg}\n\n"
                                       "¿Guardar este CSS de todos modos?", parent=self.win):
                self._css_code.goto_line(errs[0][0])
                return False
        if self._css_is_extra:
            extra = self.app.book.extra_files
            if path in extra:
                extra[path]["text"] = text
                extra[path].pop("file", None)
                if self._css_link_box is not None:
                    extra[path]["link"] = bool(self._css_link_box.isChecked())
                self._css_saved_extra = dict(extra[path])
            self._css_initial = text
            self._css_applied = text
            self.files_written = False
            if not self.files.isHidden():
                self.fill_files()
            self.code.classes = self.book_classes()
            self.app.save_review()
            self._redraw_css_previews()
            self.app.update_preview()
            self._hide_css_panel()
            return True
        overrides = self.app.book.css_overrides
        value = self.css_value(text)
        if value is None:
            overrides.pop(path, None)
        else:
            overrides[path] = value
        self._css_initial = text
        self._css_applied = text
        self._css_had_override = path in overrides
        self._css_saved_override = overrides.get(path)
        self.files_written = False
        self.code.classes = self.book_classes()
        self.app.save_review()
        self.app.mark_hidden()  # el CSS puede esconder un título o enseñarlo
        self._redraw_css_previews()
        self.app.update_preview()
        self._hide_css_panel()
        return True

    def revert_css_provisional(self):
        """Restaura css_overrides[path] (o extra_files[path]) al estado que tenía al abrir el panel. True si cambió."""
        if not self._css_path:
            return False
        path = self._css_path
        if self._css_is_extra:
            extra = self.app.book.extra_files or {}
            before = dict(extra[path]) if path in extra else None
            if path in extra and self._css_saved_extra is not None:
                extra[path] = dict(self._css_saved_extra)
            self._css_applied = self._css_initial
            return before != extra.get(path)
        overrides = self.app.book.css_overrides
        before_has = path in overrides
        before_val = overrides.get(path)
        if self._css_had_override:
            overrides[path] = self._css_saved_override
        else:
            overrides.pop(path, None)
        self._css_applied = self._css_initial
        return (path in overrides) != before_has or overrides.get(path) != before_val

    def saved_css_overrides(self):
        """css_overrides sin la vista previa del panel: lo que va a la revisión en disco aunque se guarde a medias."""
        overrides = dict(getattr(self.app.book, "css_overrides", None) or {})
        if self._css_path and not self._css_is_extra:
            overrides.pop(self._css_path, None)
            if self._css_had_override:
                overrides[self._css_path] = self._css_saved_override
        return overrides

    def saved_extra_files(self):
        """extra_files sin la vista previa provisional del panel de CSS."""
        extra = convert.copy_extra_files(getattr(self.app.book, "extra_files", None))
        if self._css_path and self._css_is_extra and self._css_saved_extra is not None and self._css_path in extra:
            extra[self._css_path] = dict(self._css_saved_extra)
        return extra

    def cancel_css_panel(self):
        """Descarta cambios sin guardar, restaura css_overrides, redibuja si hubo vista previa y oculta el panel."""
        self._stop_css_timers()
        changed = self.revert_css_provisional()
        self._hide_css_panel()
        if changed:
            self._redraw_css_previews()
        return True

    def _hide_css_panel(self):
        self._stop_css_timers()
        self._css_path = None
        self._css_is_extra = False
        self._css_saved_extra = None
        if hasattr(self, "css_panel") and shiboken6.isValid(self.css_panel):
            self.css_panel.hide()
            self.css_window.hide()
            self._clear_css_widgets()
            self.sync_navigation_history()
            self.update_status()

    def close_css_window(self):
        """La ✕ o Esc de la ventana de CSS: pregunta si hay cambios sin guardar; si no, la cierra sin más."""
        if self.css_panel_dirty():
            self.confirm_close_css()
        else:
            self.cancel_css_panel()

    def confirm_close_css(self):
        """Si la ventana de CSS tiene cambios sin guardar, pregunta si guardarlos. False si el usuario cancela."""
        if not self.css_panel_dirty():
            return True
        name = self._css_path.rsplit("/", 1)[-1]
        answer = messagebox.askyesnocancel("CSS sin guardar", f"¿Guardar los cambios en {name}?", parent=self.win)
        if answer is None:
            return False
        if answer is True:
            return self.save_css_panel()
        self.cancel_css_panel()
        return True

    def recolor_css_panel(self, dark):
        """Actualiza los colores de sintaxis del panel de CSS al cambiar de tema."""
        colors = theme.code_colors(dark)
        widget = getattr(self, "_css_code", None)
        if widget is not None and shiboken6.isValid(widget):
            widget.set_colors(colors)
