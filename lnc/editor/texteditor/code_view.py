"""Vista de código HTML y edición de la página del EPUB."""

import collections
import difflib
import io
import os
import re
import tempfile
import zipfile

from PySide6.QtGui import QTextCursor

from lnc.motor import convert
from lnc.editor import editor
from lnc.motor import faithful
from lnc.qt import theme
from lnc.qt.qtk import messagebox

from .settings import COVER, UNDO_SCOPES
from .web import websheet_text_file


class CodeViewMixin:
    """Edita el código y lo sincroniza con la hoja."""

    def book_classes(self):
        """Clases del CSS del libro (sus hojas de estilo, si es un EPUB, y las de la app), ordenadas."""
        css = convert.BASE_CSS + "".join(convert.STYLES.values())
        if self.app.book.origin:
            try:
                with zipfile.ZipFile(self.app.book.origin) as z:
                    css += "".join(z.read(n).decode("utf-8", "replace") for n in z.namelist()
                                   if n.lower().endswith(".css"))
            except (OSError, zipfile.BadZipFile):
                pass  # sin el EPUB de entrada: solo las de la app
        # solo hojas de estilo: también guarda XHTML editados a mano y su «#base»
        css += "".join(v for k, v in (self.app.book.css_overrides or {}).items() if k.lower().endswith(".css"))
        css += "".join(e.get("text", "") for k, e in (self.app.book.extra_files or {}).items()
                       if k.lower().endswith(".css") and isinstance(e, dict))
        css += convert.named_styles_css(self.app.book.named_styles)
        selectors = re.sub(r"\{[^}]*\}", " ", re.sub(r"/\*.*?\*/", "", css, flags=re.S))  # sin valores: «.ttf»
        return sorted(set(re.findall(r"\.([A-Za-z_][\w-]*)", selectors)))

    def render_code(self, units=None):
        """(líneas, marcas, units) del capítulo como va al EPUB (chapter_epub, sellado): el texto de su página, línea a
        línea como lo escribe la app, y la línea de units (las de la hoja, o las dadas) de cada una, o None."""
        units = [x for xs in self.sheet.all_lines() for x in xs] if units is None else list(units)
        out = os.path.join(tempfile.gettempdir(), f"lnepub-codigo-{os.getpid()}.epub")
        try:
            data, path, override = self.chapter_epub("\n\n".join(units), out, original=True)
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                xhtml = (override or {}).get(path) or z.read(path)
        finally:
            if os.path.exists(out):
                os.remove(out)
        body, marks = editor.chapter_code(xhtml.decode("utf-8", "replace"),
                                          self.frame_of(self.shell_of(*self.current, saved=True)))
        return body, [m if m is not None and m < len(units) else None for m in marks], units

    def code_lines_now(self, typed):
        """Las líneas de la hoja con lo escrito en el texto del código (typed: sus líneas). ValueError «Línea N: …»."""
        return editor.read_code(self.code_units, self.code_text.split("\n"), typed, self.code_marks)

    def code_row(self, unit):
        """Fila del texto de «Código HTML» de la línea unit de la hoja: la de su elemento, o la del de antes."""
        marks = self.code_marks
        rows = [r for r, m in enumerate(marks) if m is not None and m <= unit]
        return next((r for r in rows if marks[r] == unit), rows[-1] if rows else 0)

    def code_unit(self, row):
        """Línea de la hoja de la fila row del texto de «Código HTML» (la de su elemento, o la de antes). Lo escrito
        se casa con el código de la hoja (code_text) para saberla."""
        lines, h, f = self.code_parts()
        typed, base = lines[h:f], (self.code_text or "").split("\n")
        row = max(0, min(row, len(typed) - 1))
        if typed != base:
            mapped = {}
            for a, b, n in difflib.SequenceMatcher(None, base, typed, autojunk=False).get_matching_blocks():
                mapped.update((b + i, a + i) for i in range(n))
            row = next((mapped[r] for r in range(row, -1, -1) if r in mapped), 0)
        marks = self.code_marks
        return next((marks[r] for r in range(min(row, len(marks) - 1), -1, -1) if marks[r] is not None),
                    next((m for m in marks if m is not None), 0))

    def code_wholes(self):
        """(quitado delante, quitado detrás) de cada línea del texto de «Código HTML»: los párrafos, ilustraciones y
        separadores quitados enteros que la hoja marca (Look.deleted), junto a la línea de su párrafo."""
        per_unit, deleted = [], self.sheet.look.deleted if self.sheet.look.changes else {}

        def code(lines):
            return "  ".join(editor.to_code(line) for line in lines)
        for block, lines in zip(self.blocks(), self.sheet.all_lines()):
            before, after, _ = deleted.get(block.blockNumber(), ((), (), ()))
            for i in range(len(lines)):
                per_unit.append((code(before) if i == 0 else "", code(after) if i == len(lines) - 1 else ""))
        firsts = {}
        for row, m in enumerate(self.code_marks):
            if m is not None:
                firsts.setdefault(m, row)
        return [per_unit[m] if m is not None and firsts.get(m) == row and m < len(per_unit) else ("", "")
                for row, m in enumerate(self.code_marks)]

    def code_originals(self):
        """Código de antes de cada línea del texto de «Código HTML», con su sangría (None: párrafo nuevo): el capítulo
        escrito como va al EPUB con la línea de antes de cada párrafo cambiado. Lo que envuelve el texto, como está."""
        known, before = [], []
        for block, lines in zip(self.blocks(), self.sheet.all_lines()):
            original = editor.original_of(block)
            if editor.original_group(block)[1]:  # partido con Intro: el código lo compara con el primero (code_group)
                original = None
            for line in lines:
                known.append(original is not None)
                before.append(line if original is None else original if len(lines) == 1 else line)
        now = self.code_text.split("\n")
        if before == self.code_units:
            by_mark = {}
            for line, m in zip(now, self.code_marks):
                by_mark.setdefault(m, line)
        else:
            body, marks, _ = self.render_code(before)
            by_mark = {}
            for line, m in zip(body, marks):
                by_mark.setdefault(m, line)
        firsts = {}
        for row, m in enumerate(self.code_marks):
            if m is not None:
                firsts.setdefault(m, row)
        out = [line if m is None or firsts.get(m) != row else by_mark.get(m, line) if m < len(known) and known[m]
               else None for row, (line, m) in enumerate(zip(now, self.code_marks))]
        return [line and editor.pretty_line(line) for line in out]

    def toggle_code(self):
        """Vista «Código HTML»: el capítulo de la hoja como su HTML, editable; al volver, lo cambiado pasa a la hoja
        (un deshacer). Una línea que no se entiende o deja una etiqueta sin cerrar se avisa y no se sale."""
        if self.code.isReadOnly() or (not self.code.isVisible() and self.current and self.current[0] < 0):
            self.toggle_contents_code()
            return
        if not self.code.isVisible():
            line = self.web_index(self.sheet.textCursor().block())
            # El capítulo como lo escribe la app en el EPUB, elemento a elemento: el mismo código de sus archivos
            lines, self.code_marks, self.code_units = self.render_code()
            body = "\n".join(lines)
            self.code_shell = self.shell_of(*self.current)  # la página entera: su cabecera, el texto y su pie
            self.code.setPlainText(editor.page_code(self.code_shell, body))
            self.code_text = body
            self.code_frame = self.frame_of(self.code_shell)
            h = len(self.code_frame[0])
            if not self.code.classes:  # para el autocompletado de class="…"
                self.code.classes = self.book_classes()
            color, removed = self.change_colors()  # «Mostrar cambios» frente a cada línea de antes
            saved = self.frame_of(self.shell_of(*self.current, saved=True))
            self.code.show_changes(color if self.show_changes_action.isChecked() else None, removed,
                                   [editor.pretty_line(o) for o in saved[0]]
                                   + self.code_originals()
                                   + [editor.pretty_line(o) for o in saved[1]],
                                   [("", "")] * len(saved[0]) + self.code_wholes())
            self.sheet.hide()
            self.code.show()
            self.code_bar.show()
            self.validate_code()
            block = self.code.document().findBlockByNumber(h + self.code_row(line))
            if block.isValid():
                self.code.setTextCursor(QTextCursor(block))
                self.code.centerCursor()
            self.code.setFocus()
            self.sync_view()  # la cinta, solo Vista y Deshacer (fit_ribbon_to_view)
            return
        if not self.take_shell():
            return
        lines, h, f = self.code_parts()
        unit = self.code_unit(self.code.textCursor().blockNumber() - h)
        if "\n".join(lines[h:f]) != self.code_text:
            try:
                units = self.code_lines_now(lines[h:f])
            except ValueError as e:
                self.validate_code()
                self.sync_view()
                messagebox.showwarning("Código HTML", f"{e}\n\nArréglalo para volver a la hoja.", parent=self.win)
                return
            if units != self.code_units:  # solo espacios o líneas vacías de más: la hoja ya es esa
                self.sheet.set_text("\n\n".join(units))
        self.sheet.setTextCursor(QTextCursor(self.web_block(unit)))
        self.code.hide()
        self.code_bar.hide()
        self.sheet.show()
        self.sheet.ensureCursorVisible()
        self.sheet.setFocus()
        self.sync_view()
        self.update_tools()

    def toggle_contents_code(self):
        """«Código HTML» en «Portada» (cover.xhtml) o «Contenido»: la página contents.xhtml entera como irá al EPUB (cabecera, cuerpo, lista de
        capítulos con sus enlaces), solo para ver; los títulos se cambian en la hoja."""
        if self.code.isVisible():
            self.code.setReadOnly(False)
            self.code.hide()
            self.code_bar.hide()
            self.sheet.show()
            self.sheet.setFocus()
            self.sync_view()
            self.update_tools()
            return
        cover = self.current == COVER
        name = "Portada" if cover else "Contenido"
        data = self.contents_epub()
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                page = z.read(self.special_file()).decode("utf-8")
        except (TypeError, KeyError, zipfile.BadZipFile):
            page = f"<!-- No se pudo escribir la página «{name}» -->"
        self.code_shell, self.code_frame, self.code_text = None, ([], []), page  # code_text igual: nada que aplicar
        self.code.setReadOnly(True)  # antes del texto: textChanged lo mira (validate_code, apply_code_live)
        self.code.show_changes(None, [], [], [])
        self.code.setPlainText(page)
        self.code_errors = []
        self.code.set_errors([])
        self.code_status.setText(f"{theme.ICONS['ok']} Página «{name}» del EPUB: solo para ver; "
                                 + ("la portada se cambia en la ventana principal" if cover
                                    else "los títulos se cambian en la hoja"))
        self.code_status.setObjectName("ok")
        self.code_status.style().unpolish(self.code_status)
        self.code_status.style().polish(self.code_status)
        self.sheet.hide()
        self.code.show()
        self.code_bar.show()
        self.code.setFocus()
        self.sync_view()

    # La cabecera del capítulo en «Código HTML»: lo de antes y después del texto en su página del EPUB
    def shell_of(self, start, end, saved=False):
        """(archivo, antes, después) de la página del capítulo start..end: la editada en esta sesión (salvo con saved),
        la guardada en el libro o la de siempre (la del original, o la que escribe write_epub). None en «Contenido»
        o si el original no se puede leer: el código enseña solo el texto, como antes."""
        book = self.app.book
        if start < 0 or start >= len(book.blocks):
            return None
        if not saved and (start, end) in self.shells:
            return self.shells[(start, end)]
        if book.blocks[start].shell:
            return book.blocks[start].shell
        if book.origin:
            name = websheet_text_file(book.blocks[start:end])
            try:
                with zipfile.ZipFile(book.origin) as z:
                    return (name, *faithful.file_shell(z.read(name).decode("utf-8", "replace"),
                                                       {b.src[3] for b in book.blocks if b.src and b.src[0] == name}))
            except (KeyError, OSError, zipfile.BadZipFile, TypeError):
                return None
        heads = self.app.section_heads()
        title = self.app.tree.set(str(start), "title") if start in heads and self.app.tree.exists(str(start)) \
            else "Inicio"
        return ("", *convert.page_shell(title, self.app.write_options().get("lang", "es"), start in heads))

    @staticmethod
    def frame_of(shell):
        """([líneas de la cabecera], [líneas del pie]) de shell, como las enseña el código."""
        if not shell:
            return [], []
        lines = editor.page_code(shell, "\ue000").split("\n")
        cut = lines.index("\ue000")
        return lines[:cut], lines[cut + 1:]

    def code_parts(self):
        """(líneas del código, h, f): cabecera lines[:h], texto lines[h:f], pie lines[f:] (editor.split_page)."""
        lines = self.code.code().split("\n")
        if not self.code_shell:
            return lines, 0, len(lines)
        head, foot = self.code_frame  # sin tocar (lo normal): donde estaban, aunque el texto esté a medio escribir
        if len(lines) >= len(head) + len(foot) and lines[:len(head)] == head and lines[len(lines) - len(foot):] == foot:
            return lines, len(head), len(lines) - len(foot)
        return (lines, *editor.split_page(lines))

    def shell_changed(self):
        lines, h, f = self.code_parts()
        return bool(self.code_shell) and (lines[:h], lines[f:]) != self.code_frame

    def take_shell(self):
        """La cabecera escrita en el código, para guardarla con el capítulo: si no vale (XML roto, sin <head> o
        <body>, texto en ella), se avisa y False: el código sigue a la vista para arreglarla."""
        if not self.shell_changed():
            return True
        error, shells = self.typed_shells()
        if error:
            self.sync_view()
            messagebox.showwarning("Código HTML", f"{error}\n\nArréglalo para volver a la hoja.", parent=self.win)
            return False
        lines, h, f = self.code_parts()
        self.shells = shells
        self.code_shell, self.code_frame = self.shell_of(*self.current), (lines[:h], lines[f:])
        return True

    def typed_shells(self):
        """(por qué no vale la cabecera escrita en el código o "", las cabeceras editadas con ella)."""
        shells = dict(self.shells)
        if not self.code.isVisible() or not self.shell_changed():
            return "", shells
        lines, h, f = self.code_parts()
        error = editor.check_shell(lines[:h], lines[f:], f + 1) if h else \
            "Falta <body>: la cabecera tiene que acabar en él y en lo que envuelve el texto"
        if not error:
            head, foot = lines[:h], lines[f:]
            if (head, foot) == self.frame_of(self.shell_of(*self.current, saved=True)):
                shells.pop(self.current, None)  # como estaba: nada que guardar
            else:
                shells[self.current] = (self.code_shell[0], "\n".join(head) + "\n", "\n" + "\n".join(foot) + "\n")
        return error, shells

    def validate_code(self):
        """Valida en vivo la vista «Código HTML» y marca las líneas con error: la página es XHTML bien formado (su
        cabecera, la de un capítulo) y cada línea del texto se entiende como párrafo, título, ilustración o separador."""
        if not self.code.isVisible() or self.code.isReadOnly():  # «Contenido»: la página del EPUB, solo para ver
            return []
        lines, h, f = self.code_parts()
        errors = []
        if self.code_shell:
            msg = editor.check_shell(lines[:h], lines[f:], f + 1) if h else \
                "Falta <body>: la cabecera tiene que acabar en él y en lo que envuelve el texto"
            if msg:
                m = re.match(r"Línea (\d+)", msg)
                errors.append((int(m[1]) if m else 1, msg))
        page = "\n".join(lines) if self.code_shell and h else \
            '<body xmlns:epub="http://www.idpf.org/2007/ops">' + "\n".join(lines) + "</body>"
        if not errors:
            errors = editor.validate_xml(page)
        if not errors:
            try:
                self.code_lines_now(lines[h:f])
            except ValueError as e:
                m = re.match(r"Línea (\d+)", str(e))
                n = h + int(m[1]) if m else h + 1
                errors.append((n, re.sub(r"^Línea \d+", f"Línea {n}", str(e))))
        self.code_errors = errors
        self.code.set_errors(errors)
        if errors:
            n = len(errors)
            first = errors[0][1]
            text = first if n == 1 else f"{convert.counted(n, 'error', 'errores')} — {first}"
            self.code_status.setText(f"{theme.ICONS['warn']} {text}")
            self.code_status.setObjectName("warn")
        else:
            self.code_status.setText(f"{theme.ICONS['ok']} XHTML válido")
            self.code_status.setObjectName("ok")
        self.code_status.style().unpolish(self.code_status)
        self.code_status.style().polish(self.code_status)
        return errors

    def goto_code_error(self):
        """Salta en «Código HTML» a la primera línea con error."""
        if self.code_errors:
            self.code.goto_line(self.code_errors[0][0])

    def format_code(self):
        """Normaliza comillas y sangría del código HTML sin cambiar el texto."""
        if not self.code.isVisible() or self.code.isReadOnly():
            return
        line = self.code.textCursor().blockNumber()
        formatted = editor.format_html(self.code.code())
        if formatted != self.code.code():
            cursor = self.code.textCursor()
            cursor.beginEditBlock()
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.insertText("\n".join(editor.pretty_line(ln) for ln in formatted.split("\n")))
            cursor.endEditBlock()
        self.code.goto_line(line + 1)
        self.validate_code()
        self.apply_code_live()

    def apply_code_live(self):
        """Lo escrito en el código, a la hoja si ya vale (a medio escribir una etiqueta, aún no): así la hoja web, el
        EPUB y el original lo enseñan sin salir del código. Cada vez es un deshacer de la hoja."""
        lines, h, f = self.code_parts()
        code = "\n".join(lines[h:f])
        if not self.code.isVisible() or code == self.code_text:
            return
        try:
            units, marks = editor.read_code(self.code_units, self.code_text.split("\n"), lines[h:f],
                                            self.code_marks, with_marks=True)
        except ValueError:
            return
        row = self.code.textCursor().blockNumber() - h
        if units != self.code_units:
            self.applying_code = True
            try:
                self.sheet.set_text("\n\n".join(units))
            finally:
                self.applying_code = False
            now = [x for xs in self.sheet.all_lines() for x in xs]
            if now == units:  # lo escrito, ya código de la hoja: sin volver a escribir el capítulo (0,1 s en uno largo)
                self.code_text, self.code_marks, self.code_units = code, marks, units
            else:
                body, self.code_marks, self.code_units = self.render_code()
                self.code_text = "\n".join(body)
            self.refresh_code_wholes(h)
        self.sheet.setTextCursor(QTextCursor(self.web_block(self.code_unit(row))))

    def refresh_code_wholes(self, h):
        """Lo quitado entero en «Código HTML», al día tras escribir en él: un párrafo vuelto a escribir dejaba de
        estar quitado y seguía tachado. h: primera línea del texto (tras la cabecera)."""
        if not self.code.look.changes:
            return
        self.sheet.look.update_deleted()  # al momento: su temporizador llega después
        wholes, block = iter(self.code_wholes()), self.code.document().findBlockByNumber(h)
        while block.isValid():
            if block.text().strip():
                whole = next(wholes, None)
                if whole is None:
                    break
                data = block.userData()
                if (data.whole if isinstance(data, editor.Changes) else ("", "")) != whole:
                    if not isinstance(data, editor.Changes):
                        data = editor.Changes(None)
                        block.setUserData(data)
                    data.whole = whole
                    self.code.look.rehighlightBlock(block)
                    after = editor.text_beside(block, 1)
                    if after.isValid():  # lo quitado detrás se enseña encima de la línea siguiente con texto
                        self.code.look.rehighlightBlock(after)
            block = block.next()

    def refresh_code(self):
        """La hoja cambió por otro lado (la hoja web) con el código a la vista: el código, al día, en su línea."""
        if not self.code.isVisible() or self.applying_code or self.code.isReadOnly():
            return
        if self.code_pending():  # lo escrito aún no pasó a la hoja (una etiqueta a medias): pisarlo lo perdía, con
            return               # el deshacer del código, y no se podía volver a la hoja
        body, marks, units = self.render_code()
        code = "\n".join(body)
        lines, h, f = self.code_parts()
        if code == "\n".join(lines[h:f]):
            self.code_text, self.code_marks, self.code_units = code, marks, units
            return
        line = self.code.textCursor().blockNumber()
        # Solo las líneas que cambian, como un paso más del deshacer: con setPlainText se perdía, y con la cabecera rota
        # a medio escribir ya no se podía deshacer ni volver a la hoja («Arréglalo para volver a la hoja»). Cambiado
        # entero, cada línea perdía la suya de antes: con «Mostrar cambios» salía nuevo todo el capítulo, y tardaba 5 s
        self.code.blockSignals(True)
        self.code.replace_lines(h, lines[h:f], code.split("\n") if code else [])
        self.code.blockSignals(False)
        self.code_text, self.code_marks, self.code_units = code, marks, units
        self.code.set_originals(h, self.code_originals())
        self.refresh_code_wholes(h)
        block = self.code.document().findBlockByNumber(min(line, self.code.blockCount() - 1))
        self.code.setTextCursor(QTextCursor(block))
        self.code.mark_line()

    def code_pending(self):
        """¿Tiene el código algo que aún no pasó a la hoja (una etiqueta a medias, lo de hace menos de 30 ms)?"""
        if not self.code.isVisible():
            return False
        lines, h, f = self.code_parts()
        if "\n".join(lines[h:f]) == self.code_text:
            return False
        try:
            return self.code_lines_now(lines[h:f]) != self.code_units
        except ValueError:
            return True

    def code_moved(self):
        """El cursor del código cambió de línea: la hoja (oculta) va a ese párrafo."""
        if self.code.isReadOnly() or not self.code.isVisible():  # «Contenido»: sus líneas no son párrafos de la hoja
            return
        _, h, _ = self.code_parts()
        block = self.web_block(self.code_unit(self.code.textCursor().blockNumber() - h))
        if block != self.sheet.textCursor().block():
            self.sheet.setTextCursor(QTextCursor(block))

    def show_view(self, index):
        """Pestañas sobre la hoja: «Hoja» (0), «Código HTML» (1) o «Diseño de impresión» (2)."""
        self.view_wanted = index
        in_print = bool((fn := getattr(self, "print_layout_visible", None)) and fn())
        if index == 2:
            if in_print:
                return
            if self.web_on:
                self.flush_web(lambda: (self.web_done(), self.view_wanted == 2
                                        and not bool((f := getattr(self, "print_layout_visible", None)) and f())
                                        and self._enter_print_layout()))
                return
            self._enter_print_layout()
            return
        if in_print:
            self._leave_print_layout()
            if index == 0:
                return
        if (index == 1) == self.code.isVisible():
            return
        if index == 1 and self.web_on:
            # dos clics antes de que conteste la web: la primera respuesta ya lo dejó a la vista
            self.flush_web(lambda: (self.web_done(), self.view_wanted == 1 and not self.code.isVisible()
                                    and self.toggle_code()))
            return
        self.toggle_code()

    def sync_view(self):
        """La pestaña elegida sobre la hoja, la de lo que se ve (sin volver a pedir el cambio)."""
        in_print = bool((fn := getattr(self, "print_layout_visible", None)) and fn())
        self.view_tabs.blockSignals(True)
        self.view_tabs.setCurrentIndex(2 if in_print else 1 if self.code.isVisible() else 0)
        self.view_tabs.blockSignals(False)
        if self.web is not None:
            self.later("webview", 0, self.refresh_web)
        self.fit_ribbon_to_view()
        self.update_status()

    def book_wide(self):
        """¿Deshacer y rehacer de todo el libro (Opciones → Editor), y no de cada capítulo?"""
        return self.option("editor_undo") == UNDO_SCOPES[1]

    def note_step(self, key):
        """Un paso nuevo en el deshacer del capítulo key: el último del libro. Lo rehecho de antes ya no se rehace,
        como en Word (Qt ya lo quitó de ese capítulo)."""
        if self.sheet.adjusting():  # la sangría y el margen van en el paso de la edición
            return
        if page := self.pages.get(key):
            page["mark"] = None  # deshacer uno y escribir otro deja los mismos pasos: keep_history lo saltaba
            if "picture_steps" in page:
                page["picture_steps"] = [step for step in page["picture_steps"] if step.applied]
        if self.named_style_busy:
            return
        self.named_style_redo.clear()
        if self._batch_undo is not None:
            if key not in self._batch_undo:
                self._batch_undo.append(key)
            return
        self.book_undo.append(key)
        self.book_redo.clear()
        self.sync_undo()

    def book_pending(self, steps, redo):
        """Posición en steps del último paso que aún se puede deshacer (o rehacer); None si no queda ninguno. Los
        que ya no están en su capítulo (deshechos con su propia orden) se saltan."""
        for n in range(len(steps) - 1, -1, -1):
            keys = steps[n] if isinstance(steps[n], list) else [steps[n]]
            if any((page := self.pages.get(k))
                   and (page["doc"].isRedoAvailable() if redo else page["doc"].isUndoAvailable())
                   for k in keys):
                return n
        return None

    def book_step(self, redo):
        """Deshacer (o rehacer) de todo el libro: el último cambio, en el capítulo que sea; si es otro, se abre. Sin
        nada apuntado, lo de este capítulo (el deshacer guardado al aceptar otra vez), que se apunta para rehacerlo en
        su orden: si no, tras lo de otro capítulo se quedaba sin rehacer."""
        source, target = (self.book_redo, self.book_undo) if redo else (self.book_undo, self.book_redo)
        n = self.book_pending(source, redo)
        if n is None:
            source.append(self.current)
            n = len(source) - 1
            if not redo and self.sheet.document().isUndoAvailable():  # al rehacerlo habrá un paso más debajo de los estilos ya deshechos
                self.named_style_redo = [(*style, steps + 1) for *style, steps in self.named_style_redo]
        entry = source[n]
        del source[n:]  # los de detrás ya no se podían deshacer
        keys = entry if isinstance(entry, list) else [entry]
        done, here = [], self.current
        self.stepping = True  # un título traído de otra hoja sería un paso nuevo y borraría el rehacer
        try:
            for key in (keys if redo else reversed(keys)):
                page = self.pages.get(key)
                if not (page and (page["doc"].isRedoAvailable() if redo else page["doc"].isUndoAvailable())):
                    continue
                if key != self.current:
                    self.open_section(*key)
                (self.sheet.redo if redo else self.sheet.undo)()
                done.append(key)
            if isinstance(entry, list) and here in self.pages and here != self.current:
                self.open_section(*here)
        finally:
            self.stepping = False
        if done:
            ordered = done if redo else list(reversed(done))
            target.append(ordered if isinstance(entry, list) else ordered[0])
        self.sync_undo()

    def book_openings(self):
        """[(clase, etiqueta)] de los párrafos <p class="…"> del EPUB de entrada, de más a menos usadas (15 como mucho)."""
        if not self.app.book or not self.app.book.origin:
            return []
        count = collections.Counter(b.opening for b in self.app.book.blocks if b.kind == "p" and b.opening
                                    and (convert.OPENING.match(b.opening) or [None, ""])[1].lower() == "p"
                                    and 'class="' in b.opening)
        return [(re.search(r'class="([^"]*)"', o)[1], o) for o, _ in count.most_common(15)]
