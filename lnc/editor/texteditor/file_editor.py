"""Archivos de texto del EPUB editables desde el explorador del editor, con su vista previa al lado."""

import io
import os
import re
import tempfile
import traceback
import zipfile

import shiboken6
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QHBoxLayout, QSplitter, QVBoxLayout, QWidget

from lnc.editor import editor
from lnc.motor import convert
from lnc.qt import theme
from lnc.qt.theme import MARK_COLORS
from lnc.qt.qtk import Dialog, button as _button, label as _label, messagebox, row as _row
from lnc.util import sidefiles
from lnc.ventana.pages import DEVICES

PREVIEW_MS = 400


class FileEditorMixin:
    """Un XHTML, OPF, NCX… del explorador «Archivos» en su ventana: se edita y se ve al lado como en el lector."""

    def file_size_for_preview(self):
        if self.epub_device in DEVICES:
            width, height = DEVICES[self.epub_device]
            return round(width * 16 / 11), round(height * 16 / 11)
        return None

    def preview_view(self):
        """Una vista de Chromium para la ventana de un archivo, o None sin Chromium."""
        from lnc.editor import webview
        if not webview.available():
            return None
        view = webview.EpubView()
        view.setMinimumWidth(280)
        return view

    def chapter_file(self, path):
        """Un archivo de texto del capítulo abierto (también de un EPUB de entrada) como está en la hoja: (su texto,
        la línea de la hoja de cada línea o None, las líneas de la hoja). Lo escribe chapter_epub, como «Código HTML»:
        el mismo código. None si path no es de ese capítulo."""
        k = self.file_sections.get(path, self.file_sections.get(self.file_base(path)))
        if k is None or not self.current or not self.current[0] <= k < self.current[1]:
            return None
        units = [x for xs in self.sheet.all_lines() for x in xs]
        text = "\n\n".join(units)
        out = os.path.join(tempfile.gettempdir(), f"lnepub-archivo-{os.getpid()}.epub")
        try:
            real, _, _ = self.chapter_epub(text, out, stamp=False, original=True)
            stamped, _, _ = self.chapter_epub(text, out, original=True)
        finally:
            if os.path.exists(out):
                os.remove(out)
        # Con un PDF el capítulo suelto es la sección 1 (sec001.xhtml, sec001-1.xhtml…); un EPUB guarda sus nombres
        name = path if self.app.book.origin else re.sub(r"/sec\d{3}(?=[-.])", "/sec001", path)
        with zipfile.ZipFile(io.BytesIO(real)) as z:
            if name not in z.namelist():
                return None
            xhtml = editor.unwrap_preview(z.read(name).decode("utf-8", "replace"))
        with zipfile.ZipFile(io.BytesIO(stamped)) as z:
            lines = [line for n in z.namelist() if n.lower().endswith((".xhtml", ".html"))
                     for line in editor.unwrap_preview(z.read(n).decode("utf-8", "replace")).split("\n")]
        marks = [m if m is not None and m < len(units) else None
                 for m in editor.stamp_lines(xhtml.split("\n"), lines)]
        return (xhtml, marks, units) if any(m is not None for m in marks) else None

    def open_file_editor(self, path, data, zip_data):
        """La ventana de un archivo de texto: el código editable a la izquierda y el archivo como en el lector a la
        derecha, al día al escribir. Un archivo del capítulo pasa lo cambiado a la hoja (un deshacer); otro
        generado por la app (portada, página de ilustración, índice) va al EPUB tal cual, hasta «Restablecer»."""
        low = path.lower()
        try:
            chapter = self.chapter_file(path) if low.endswith((".xhtml", ".html", ".htm")) else None
        except Exception:
            sidefiles.log_error(traceback.format_exc())
            chapter = None
        text = chapter[0] if chapter else data.decode("utf-8", "replace")
        overrides = self.app.book.css_overrides
        extra = self.app.book.extra_files or {}
        is_extra = path in extra
        of_chapter = self.file_sections.get(path, self.file_sections.get(self.file_base(path))) is not None
        # El archivo de un capítulo que no se pudo escribir desde la hoja: solo se mira (editado a mano iría al
        # EPUB por encima de la hoja). La página de una ilustración a página completa no tiene nada de la hoja: se
        # edita como un archivo que escribe la app
        editable = is_extra or chapter is not None or not of_chapter or '<body class="pagina"' in text
        win = Dialog(self.win)
        win.setWindowTitle(path.rsplit("/", 1)[-1])
        win.setProperty("path", path)
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        win.resize(1200, 700)
        column = QVBoxLayout(win)
        code = editor.CodeEdit(theme.code_colors(self.app.dark))
        code.setPlainText(text)
        code.setReadOnly(not editable)
        self.bind_find_keys(code)
        preview = self.preview_view()
        halves = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        left_column = QVBoxLayout(left)
        left_column.setContentsMargins(0, 0, 0, 0)
        left_column.addWidget(code, 1)
        halves.addWidget(left)
        behind = _label("Con errores: la vista previa sigue en la última versión sin ellos", "warn")
        behind.hide()
        if preview is not None:
            right = QWidget()
            right_column = QVBoxLayout(right)
            right_column.setContentsMargins(0, 0, 0, 0)
            right_column.addWidget(_label("Vista previa", "muted"))
            right_column.addWidget(behind)
            box = QWidget()
            box_row = QHBoxLayout(box)
            box_row.setContentsMargins(0, 0, 0, 0)
            box_row.addWidget(preview, 1)
            box_row.addWidget(preview.bar)
            right_column.addWidget(box, 1)
            halves.addWidget(right)
            halves.setSizes([700, 500])
        column.addWidget(halves, 1)
        xml = low.endswith((".xhtml", ".html", ".xml", ".opf", ".ncx", ".svg"))
        status = _button("", lambda: code.goto_line(errors[0][0]) if errors else None, "ok")
        status.setFlat(True)
        errors = []
        if is_extra:
            note = "Archivo añadido manualmente: al guardar, va tal cual al EPUB"
        elif chapter is not None:
            note = ("Archivo del capítulo, como está en la hoja: «Guardar» pasa lo cambiado a la hoja (Ctrl+Z en la "
                    "hoja lo deshace)")
        elif not editable and self.app.book.origin and not self.app.epub_files():
            note = ("Lo escribe la app con el texto de la hoja (solo lectura): cámbialo en la hoja o en «Código HTML», que "
                    "guarda el marcado del EPUB original")
        elif not editable:
            note = "Archivo de otro capítulo: ábrelo en la hoja para editarlo aquí (solo lectura)"
        elif path in overrides:
            note = {"merged": "Editado a mano y combinado con lo que la app escribe ahora · «Restablecer» vuelve al "
                              "de la app",
                    "lost": "Tu versión ya no casa con lo que la app escribe ahora en este archivo (otro capítulo o "
                            "ilustración): se usa el de la app. Guárdalo de nuevo si sigue valiendo"}.get(
                self.override_state(path), "Editado a mano: va así al EPUB · «Restablecer» vuelve al que escribe la app")
        else:
            note = "Lo escribe la app: al guardar, tu versión va tal cual al EPUB"
        hint = _label(note, "muted")
        column.addLayout(_row(status, 1))
        column.addWidget(_label(f"{path} · {sidefiles.file_size(len(data))}", "muted"))
        column.addWidget(hint)
        reset_btn = _button("Restablecer", lambda: reset())
        reset_btn.setToolTip("Vuelve al archivo como lo escribe la app (sin tus cambios)")
        reset_btn.setVisible(not is_extra and chapter is None and editable and path in overrides)
        save_btn = _button("Guardar", lambda: save(), "primary")
        save_btn.setVisible(editable)
        close_btn = _button("Cerrar", win.close, None if editable else "primary")
        column.addLayout(_row(reset_btn, 1, save_btn, close_btn))
        timer = QTimer(win)
        timer.setSingleShot(True)

        def check():
            errors[:] = editor.validate_xml(code.code()) if xml else []
            code.set_errors(errors)
            status.setText(f"{theme.ICONS['warn']} {errors[0][1]}" if errors
                           else f"{theme.ICONS['ok']} XML válido" if xml else "")
            status.setObjectName("warn" if errors else "ok")
            status.style().unpolish(status)
            status.style().polish(status)

        stamped = []  # filas del código con data-lnc en la vista previa (line_stamps): la del cursor se recuadra

        def show():
            if preview is None or not shiboken6.isValid(preview) or not low.endswith((".xhtml", ".html", ".htm")):
                return
            if errors:  # la página de error de Chromium salía cortada: se queda la última que se pudo leer
                behind.setVisible(preview.loads > 0)
                return
            behind.hide()
            lines = editor.line_stamps(code.code().split("\n"))
            stamped[:] = [n for n, line in enumerate(lines) if f' data-lnc="{n}"' in line]
            preview.show_file(zip_data, path, self.file_size_for_preview(), self.side_dark,
                              override={path: "\n".join(lines).encode("utf-8")}, keep=preview.loads > 0)

        def follow(*_):
            """El elemento de la línea del cursor, recuadrado en la vista previa (o el que la contiene)."""
            if preview is None or not shiboken6.isValid(preview) or not preview.loads:
                return
            row = code.textCursor().blockNumber()
            near = [n for n in stamped if n <= row]
            preview.mark(None, MARK_COLORS["current"], line=near[-1] if near else -1)

        def clicked(n):
            """Un clic en la vista previa lleva el cursor a la línea de ese elemento."""
            block = code.document().findBlockByNumber(n)
            if block.isValid() and block.blockNumber() != code.textCursor().blockNumber():
                code.setTextCursor(QTextCursor(block))
                code.centerCursor()
            follow()

        def changed():
            check()
            timer.start(PREVIEW_MS)

        def reset():
            base = self.app_file(path)
            if base is not None:
                code.setPlainText(base.decode("utf-8", "replace"))

        saved = [text]  # lo de al abrir o lo último guardado: cerrar con otra cosa pregunta

        def reload():
            """Tras pasar lo guardado a la hoja: el archivo otra vez desde ella, como lo escribe la app, en la misma
            ventana y línea (cerrarla y abrir otra recreaba Chromium y perdía el cursor)."""
            nonlocal chapter
            again = self.chapter_file(path) if shiboken6.isValid(win) else None
            if again is None:
                return
            chapter = win.parts["chapter"] = again
            row = code.textCursor().blockNumber()
            saved[0] = again[0]
            code.setPlainText(again[0])
            code.goto_line(row + 1)

        def save():
            new = code.code()
            if errors and not messagebox.askyesno("Archivo con avisos", f"{errors[0][1]}\n\n¿Guardarlo de todos "
                                                  "modos?", parent=win):
                return False
            if chapter is not None:
                xhtml, marks, units = chapter
                try:
                    lines = editor.read_code(units, xhtml.split("\n"), new.split("\n"), marks)
                except ValueError as e:
                    messagebox.showwarning("No se pudo pasar a la hoja", str(e), parent=win)
                    return False
                saved[0] = new

                def put():
                    if lines != units:
                        self.sheet.set_text("\n\n".join(lines))
                        self.tell("Lo cambiado en el archivo, en la hoja · Ctrl+Z para deshacer")
                    reload()
                self.on_sheet(put)  # con la hoja web activa, también a ella
                return True
            if is_extra:
                if path in extra:
                    extra[path]["text"] = new
                    extra[path].pop("file", None)
                self.app.save_review()
                self.tell(f"{path.rsplit('/', 1)[-1]} guardado")
                self.files_written = False
                self.fill_files()
                self.app.update_preview()
                saved[0] = new
                return True
            base = self.app_file(path)
            overrides.pop(path + "#base", None)
            if base is not None and new == base.decode("utf-8", "replace"):
                overrides.pop(path, None)
            else:
                overrides[path] = new
                if base is not None:  # lo de la app de entonces: si cambia, lo editado se lleva a lo nuevo
                    overrides[path + "#base"] = base.decode("utf-8", "replace")
            self.app.save_review()
            self.tell(f"{path.rsplit('/', 1)[-1]} guardado")
            self.files_written = False
            self.fill_files()  # el explorador y sus tamaños, con lo guardado; la ventana sigue abierta
            saved[0] = new
            mine = path in overrides
            hint.setText("Editado a mano: va así al EPUB · «Restablecer» vuelve al que escribe la app" if mine
                         else "Lo escribe la app: al guardar, tu versión va tal cual al EPUB")
            reset_btn.setVisible(mine)
            return True

        def ask_close():
            """✕, Esc o «Cerrar» con cambios sin guardar: pregunta si guardarlos (como la ventana de CSS)."""
            if editable and code.code() != saved[0]:
                answer = messagebox.askyesnocancel("Archivo sin guardar", f"¿Guardar los cambios en "
                                                   f"{path.rsplit('/', 1)[-1]}?", parent=win)
                if answer is None or answer and not save():
                    return
            win.on_reject = None
            win.close()

        timer.timeout.connect(show)
        code.textChanged.connect(changed)
        code.cursorPositionChanged.connect(follow)
        if preview is not None:
            preview.page().lined.connect(clicked)
            preview.paged.connect(follow)
        check()
        win.on_reject = ask_close
        win.parts = {"code": code, "status": status, "preview": preview, "save": save, "reset": reset,
                     "hint": hint, "chapter": chapter, "behind": behind, "follow": follow, "clicked": clicked}
        win.show()
        show()
        return win

    def override_state(self, path):
        """Un archivo editado a mano frente a lo que la app escribe ahora: "same" (lo mismo que al editarlo),
        "merged" (otra cosa, y lo editado se lleva a ella) o "lost" (ya no casa: va el de la app)."""
        overrides = self.app.book.css_overrides
        base = overrides.get(path + "#base")
        now = self.app_file(path)
        if base is None or now is None:
            return "same"
        now = now.decode("utf-8", "replace")
        if re.fullmatch(r"[0-9a-f]{16}", base):  # revisión de antes: solo su huella
            return "same" if base == convert.file_key(now.encode("utf-8")) else "lost"
        if now == base:
            return "same"
        merged = convert.merge_edits(base.split("\n"), overrides[path].split("\n"), now.split("\n"))
        return "lost" if merged is None else "merged"

    def app_file(self, path):
        """path como lo escribe la app, sin la versión editada a mano (None si no se puede)."""
        overrides = self.app.book.css_overrides
        mine = overrides.pop(path, None)
        out = os.path.join(tempfile.gettempdir(), f"lnepub-base-{os.getpid()}.epub")
        try:
            if origin := self.app.epub_files():
                with zipfile.ZipFile(origin) as z:
                    return z.read(path)
            self.write_files(out)
            with zipfile.ZipFile(out) as z:
                return z.read(path)
        except Exception:
            sidefiles.log_error(traceback.format_exc())
            return None
        finally:
            if mine is not None:
                overrides[path] = mine
            if os.path.exists(out):
                os.remove(out)
