"""Ventana no modal para editar las hojas CSS del libro, enteras, con vista previa en vivo."""

import os
import traceback
import zipfile

import shiboken6
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QSplitter, QVBoxLayout, QWidget

from lnc.editor import editor
from lnc.motor import convert
from lnc.qt import theme
from lnc.qt.qtk import Dialog, button as _button, label as _label, messagebox, row as _row
from lnc.util import sidefiles
from lnc.util.sidefiles import file_size as _file_size


CSS_VALIDATE_MS = 180
CSS_PREVIEW_MS = 400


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
        self._css_header = None
        self._css_status = None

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
        if data is None:
            try:
                if not self.app.book.origin and not os.path.exists(self.files_path):
                    self.write_files(self.files_path)
                with zipfile.ZipFile(self.app.book.origin or self.files_path) as z:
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
        # Un EPUB de entrada: su hoja es suya, se sustituye entera
        layered = not self.app.book.origin
        if layered:
            mine = overrides.get(path, "")
            if mine.startswith(convert.FULL_CSS):
                app_css = (self.app_file(path) or b"").decode("utf-8", "replace")
                current_css = mine[len(convert.FULL_CSS):]
            else:
                app_css = whole[:len(whole) - len(mine)] if mine and whole.endswith(mine) else whole
                current_css = app_css + mine
            original_css = app_css
        else:
            original_css = whole
            current_css = overrides.get(path, original_css)
        self._stop_css_timers()
        self._clear_css_widgets()

        column = self.css_panel.layout()
        header = self._css_header = _label(f"{path} · {size}", "muted")
        header.setWordWrap(False)
        header.setToolTip(path)
        column.addLayout(_row(header, 1))
        if layered:
            hint = _label("Todo el CSS del libro. Lo que añades al final va detrás del de la app, que sigue cambiando "
                          "con Estilo, Letra y Perfil; si cambias o quitas sus reglas, el libro usa esta hoja entera "
                          "(«Restablecer» vuelve a la de la app).", "muted")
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
            box = QWidget()
            box_row = QHBoxLayout(box)
            box_row.setContentsMargins(0, 0, 0, 0)
            box_row.addWidget(view, 1)
            box_row.addWidget(view.bar)
            halves.addWidget(box)
            halves.setSizes([650, 450])
            column.addWidget(halves, 1)

        status_btn = self._css_status = _button(f"{theme.ICONS['ok']} CSS válido", self._goto_css_error, "ok")
        status_btn.setFlat(True)
        fmt_btn = _button("Formatear", self.format_css_panel)
        reset_btn = _button("Restablecer", self.reset_css_panel)
        reset_btn.setToolTip("Vuelve al CSS de la app, sin tus cambios" if layered
                             else "Vuelve al CSS original del libro")
        save_btn = _button("Guardar", self.save_css_panel, "primary")
        cancel_btn = _button("Cancelar", self.cancel_css_panel)
        column.addLayout(_row(status_btn, 1, fmt_btn, reset_btn))
        column.addLayout(_row(1, save_btn, cancel_btn))

        code.setPlainText(current_css)
        code.textChanged.connect(self._on_css_text_changed)
        code.cursorPositionChanged.connect(self.update_code_position)

        self._css_path = path
        self._css_layered = layered
        self._css_original = original_css
        self._css_initial = current_css
        self._css_applied = current_css
        self._css_had_override = path in overrides
        self._css_saved_override = overrides.get(path)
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
            "header": header,
        }
        self.check_css_panel()
        self._show_css_panel()
        self.show_css_preview()
        code.setFocus()
        self.sync_navigation_history()
        return True

    def _show_css_panel(self):
        """Muestra la ventana de CSS delante del editor."""
        self.css_panel.show()
        self.css_window.show()
        self.css_window.raise_()
        self.css_window.activateWindow()

    def css_value(self, text):
        """Lo que va a css_overrides con el CSS text de la ventana (None: nada propio). Un PDF: lo añadido al final
        de la hoja de la app, o la hoja entera (convert.FULL_CSS) si se tocaron sus reglas."""
        if text == self._css_original:
            return None
        if not self._css_layered:
            return text
        if text.startswith(self._css_original):
            return text[len(self._css_original):]
        return convert.FULL_CSS + text

    def show_css_preview(self):
        """La vista previa de la ventana de CSS: el archivo del capítulo abierto con el CSS que se escribe."""
        view = self._css_view
        if view is None or not shiboken6.isValid(view) or self._css_code is None:
            return
        book = self.app.book
        start = self.current[0] if self.current else None
        page = next((p for p, k in self.file_sections.items() if k == start), None) or next(
            (p for p, k in sorted(self.file_sections.items(), key=lambda item: item[1]) if k >= 0), None)
        if page is None:
            return
        try:
            with open(book.origin or self.files_path, "rb") as f:
                data = f.read()
        except OSError:
            return
        view.show_file(data, page, self.file_size_for_preview(), self.side_dark,
                       override={self._css_path: self._css_code.toPlainText().encode("utf-8")}, keep=view.loads > 0)

    def _stop_css_timers(self):
        if hasattr(self, "_css_val_timer") and shiboken6.isValid(self._css_val_timer):
            self._css_val_timer.stop()
        if hasattr(self, "_css_preview_timer") and shiboken6.isValid(self._css_preview_timer):
            self._css_preview_timer.stop()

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
        self._css_errors = editor.validate_css(self._css_code.toPlainText())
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
        formatted = editor.format_css(self._css_code.toPlainText())
        if formatted != self._css_code.toPlainText():
            cursor = self._css_code.textCursor()
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.insertText(formatted)
        self.check_css_panel()

    def reset_css_panel(self):
        """Vuelve al CSS original del libro (o al de la app en un PDF, sin lo propio)."""
        if self._css_code is None or not shiboken6.isValid(self._css_code):
            return
        if self._css_code.toPlainText() != self._css_original:
            cursor = self._css_code.textCursor()
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.insertText(self._css_original)
        self.check_css_panel()

    def css_panel_dirty(self):
        """¿Tiene el panel de CSS cambios sin guardar respecto a lo abierto?"""
        return bool(
            self._css_path
            and hasattr(self, "css_panel")
            and shiboken6.isValid(self.css_panel)
            and not self.css_panel.isHidden()
            and self._css_code is not None
            and shiboken6.isValid(self._css_code)
            and self._css_code.toPlainText() != self._css_initial
        )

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
        text = self._css_code.toPlainText()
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
        """Redibuja la pestaña «EPUB» y recarga la «Hoja web» con el CSS actual del libro. indents: también la
        sangría de las hojas abiertas, por si el CSS cambió la regla del libro."""
        if self.closed:
            return
        if self.side_web is not None and hasattr(self.side_web, "profile_"):
            self.side_web.profile_.clearHttpCache()  # Chromium cacheaba style.css en memoria al recargar la misma URL
        if self.web_shown():
            self.draw_web()
        self.reload_web_for_css()
        if indents:
            self.apply_indent_rule()  # «p { text-indent: … }» escrito a mano: la hoja lo dibuja
        self.apply_heading_style()  # títulos en «Hoja» fieles al estilo, letra, plantilla y CSS del EPUB

    def save_css_panel(self):
        """Persiste el CSS editado en book.css_overrides, guarda la revisión y actualiza las vistas."""
        self._stop_css_timers()
        if not self._css_path or self._css_code is None or not shiboken6.isValid(self._css_code):
            return False
        path = self._css_path
        text = self._css_code.toPlainText()
        errs = editor.validate_css(text)
        if errs:
            msg = "\n".join(m for _, m in errs[:5])
            if not messagebox.askyesno("CSS con avisos", f"Se encontraron avisos en {path}:\n\n{msg}\n\n"
                                       "¿Guardar este CSS de todos modos?", parent=self.win):
                self._css_code.goto_line(errs[0][0])
                return False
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
        self._redraw_css_previews()
        self.app.update_preview()
        self._hide_css_panel()
        return True

    def revert_css_provisional(self):
        """Restaura css_overrides[path] al estado que tenía al abrir el panel. Devuelve True si cambió."""
        if not self._css_path:
            return False
        path = self._css_path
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
        if self._css_path:
            overrides.pop(self._css_path, None)
            if self._css_had_override:
                overrides[self._css_path] = self._css_saved_override
        return overrides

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
