"""Gestión manual de archivos en el explorador «Archivos» (crear, importar, renombrar, mover y eliminar)."""

import os
import posixpath
import traceback
import zipfile
from pathlib import Path

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QLineEdit,
    QMenu,
    QVBoxLayout,
)

from lnc.motor import convert, faithful
from lnc.qt import qtk
from lnc.qt.qtk import Dialog, button as _button, filedialog, label as _label, messagebox, row as _row
from lnc.util import sidefiles
from lnc.util.sidefiles import file_size as _file_size
from lnc.util.system import disk_reason

SECTION_FILTERS = {
    "Texto": [("Archivos XHTML/HTML", "*.xhtml *.html *.htm"), ("Todos los archivos", "*.*")],
    "Estilos": [("Hojas de estilo CSS", "*.css"), ("Todos los archivos", "*.*")],
    "Imágenes": [("Imágenes", "*.jpg *.jpeg *.png *.gif *.svg *.webp *.bmp"), ("Todos los archivos", "*.*")],
    "Tipos de letra": [("Tipos de letra", "*.ttf *.otf *.woff *.woff2"), ("Todos los archivos", "*.*")],
    "Miscelánea": [("Todos los archivos", "*.*")],
    None: [
        ("Archivos compatibles",
         "*.xhtml *.html *.htm *.css *.jpg *.jpeg *.png *.gif *.svg *.webp *.bmp *.ttf *.otf *.woff *.woff2 *.js *.json *.xml *.txt"),
        ("Todos los archivos", "*.*"),
    ],
}

DEFAULT_NAMES = {
    "Texto": "pagina.xhtml",
    "Estilos": "extra.css",
    "Imágenes": "grafico.svg",
    "Tipos de letra": "fuente.ttf",
    "Miscelánea": "archivo.txt",
}

GROUP_ORDER = ("Texto", "Estilos", "Imágenes", "Separadores", "Tipos de letra", "Miscelánea")


class FileManagerMixin:
    """Añade, importa, renombra, reubica y elimina archivos manuales desde el panel «Archivos»."""

    def _build_files_add_button(self):
        """Botón desplegable «Añadir archivo» encima del árbol «Archivos»."""
        menu = QMenu(self.win)
        menu.addAction("Nuevo archivo XHTML…", lambda: self.open_add_file_dialog("Texto"))
        menu.addAction("Nueva hoja de estilo (CSS)…", lambda: self.open_add_file_dialog("Estilos"))
        menu.addAction("Importar imagen…", lambda: self.import_extra_file("Imágenes"))
        menu.addAction("Importar tipo de letra…", lambda: self.import_extra_file("Tipos de letra"))
        menu.addAction("Nuevo archivo de miscelánea…", lambda: self.open_add_file_dialog("Miscelánea"))
        menu.addSeparator()
        menu.addAction("Importar archivo desde el equipo…", lambda: self.import_extra_file(None))
        btn = qtk.menu_button("Añadir archivo", menu)
        btn.setToolTip("Crear o importar un archivo manual en el EPUB")
        self.files_add_menu = menu
        return btn

    def files_zip_bytes(self):
        """Bytes del EPUB actual con extra_files y css_overrides aplicados (para vistas previa sin tocar el disco)."""
        origin = self.app.epub_files()
        path = origin or self.files_path
        if not origin and not os.path.exists(path):
            self.write_files(path)
        try:
            if origin:
                return convert.overlay_epub_bytes(origin, self.app.own_extra_files(), self.app.own_files())
            return Path(path).read_bytes()
        except Exception:
            sidefiles.log_error(traceback.format_exc())
            return b""

    def _spine_label(self, path):
        """Nombre legible de un archivo del spine para el selector de ubicación."""
        base = path.rsplit("/", 1)[-1]
        low = base.lower()
        if low in ("cover.xhtml", "portada.xhtml"):
            return f"{base} (Portada)"
        if low in ("contents.xhtml", "contenido.xhtml"):
            return f"{base} (Contenido)"
        if low in ("sinopsis.xhtml",):
            return f"{base} (Sinopsis)"
        if low in ("credits.xhtml", "titulo.xhtml"):
            return f"{base} (Página de título)"
        if low in ("notas.xhtml",):
            return f"{base} (Notas)"
        section = self.file_section(path)
        if section is not None:
            return f"{base} — {section[0]}"
        return base

    def files_epub_info(self):
        """Estructura del EPUB actual: (opf_path, root_dir, rutas_existentes, [(ruta_spine, etiqueta)], rutas_css)."""
        origin = self.app.epub_files()
        zip_path = origin or self.files_path
        if not origin and not self.files_written:
            firsts = self.write_files(zip_path)
            self.file_sections = {f"OEBPS/{name}": k for name, k in firsts.items()}
            self.files_written = True
        opf_path, root_dir, existing, spine_paths, css_paths = "OEBPS/content.opf", "OEBPS", set(), [], []
        try:
            with zipfile.ZipFile(zip_path) as z:
                existing = {n for n in z.namelist() if not n.endswith("/")}
                opf_path, _, items, order, _ = faithful.package(z)
                root_dir = posixpath.dirname(opf_path)
                spine_paths = [items[i][0] for i in order if i in items and "html" in items[i][1]]
                css_paths = [p for p, kind, _ in items.values() if kind == "text/css" and p in existing]
        except Exception:
            sidefiles.log_error(traceback.format_exc())
        extra = self.app.book.extra_files or {}
        existing.update(extra.keys())
        if origin:  # en EPUB fiel el zip del disco aún no lleva los archivos extra en su spine ni sus CSS
            extra_xhtml = [(p, p, e.get("spine", "end")) for p, e in extra.items()
                           if convert.is_extra_xhtml(p) and p not in spine_paths]
            spine_paths = [p for p, _ in convert.place_extra_in_spine([(p, p) for p in spine_paths], extra_xhtml)]
            for p, e in extra.items():
                if convert.is_extra_css(p) and e.get("link") and p not in css_paths:
                    css_paths.append(p)
        spine_items = [(p, self._spine_label(p)) for p in spine_paths]
        return opf_path, root_dir, existing, spine_items, css_paths

    def _merge_extra_files_in_groups(self, z, groups, sizes):
        """Añade book.extra_files a los grupos de fill_files cuando se lee el ZIP original (EPUB fiel)."""
        extra = convert.clean_extra_files(getattr(self.app.book, "extra_files", None))
        if not extra:
            return groups
        by_group = {name: list(paths) for name, paths in groups}
        try:
            _, _, items, order, _ = faithful.package(z)
            base_spine = [items[i][0] for i in order if i in items and "html" in items[i][1]]
        except Exception:
            base_spine = list(by_group.get("Texto", ()))
        spined_set = set(base_spine)
        existing_all = {p for paths in by_group.values() for p in paths}
        extra_xhtml_spine = []
        extra_xhtml_unspined = []
        for path, entry in extra.items():
            data = convert.extra_file_bytes(entry)
            if data is None or path in existing_all:
                continue
            sizes[path] = len(data)
            section = convert.extra_section(path)
            if section == "Texto":
                placement = entry.get("spine", "end")
                if placement == "none":
                    extra_xhtml_unspined.append(path)
                else:
                    extra_xhtml_spine.append((path, path, placement))
            else:
                by_group.setdefault(section, []).append(path)
        if extra_xhtml_spine or extra_xhtml_unspined:
            text_list = by_group.setdefault("Texto", [])
            in_spine = [(p, p) for p in text_list if p in spined_set]
            non_spine = [p for p in text_list if p not in spined_set]
            placed = [p for p, _ in convert.place_extra_in_spine(in_spine, extra_xhtml_spine)]
            by_group["Texto"] = placed + non_spine + extra_xhtml_unspined
        ordered = [(name, by_group[name]) for name in GROUP_ORDER if by_group.get(name)]
        for name, paths in by_group.items():
            if name not in GROUP_ORDER and paths:
                ordered.append((name, paths))
        return ordered

    def extra_file_tooltip(self, path, entry):
        """Texto de ayuda en el árbol para un archivo añadido manualmente."""
        lines = [path, "Añadido manualmente"]
        if convert.is_extra_xhtml(path):
            place = entry.get("spine", "end")
            if place == "start":
                where = "Al principio del libro"
            elif place == "end":
                where = "Al final del libro"
            elif place == "none":
                where = "Fuera del orden de lectura (solo por enlace)"
            elif place.startswith("after:"):
                where = f"Después de {place[6:].rsplit('/', 1)[-1]}"
            elif place.startswith("before:"):
                where = f"Antes de {place[7:].rsplit('/', 1)[-1]}"
            else:
                where = "Al final del libro"
            lines.append(f"Orden de lectura: {where}")
        elif convert.is_extra_css(path):
            lines.append("Enlazado en los capítulos" if entry.get("link") else "Sin enlazar automáticamente (manual)")
        return "\n".join(lines)

    def _spine_choices(self, spine_items, exclude=None):
        """Opciones de posición en el spine: [(etiqueta, valor_placement)]."""
        choices = [("Al principio del libro", "start")]
        for path, label in spine_items:
            if path != exclude:
                choices.append((f"Después de {label}", f"after:{path}"))
        choices.append(("Al final del libro", "end"))
        choices.append(("Fuera del orden de lectura (solo por enlace)", "none"))
        return choices

    def build_files_menu(self, item):
        """Menú contextual del panel «Archivos» según el elemento pulsado (grupo, archivo o espacio vacío)."""
        menu = QMenu(self.win)
        if item is None:
            menu.addAction("Nuevo archivo XHTML…", lambda: self.open_add_file_dialog("Texto"))
            menu.addAction("Nueva hoja de estilo (CSS)…", lambda: self.open_add_file_dialog("Estilos"))
            menu.addAction("Importar imagen…", lambda: self.import_extra_file("Imágenes"))
            menu.addAction("Importar tipo de letra…", lambda: self.import_extra_file("Tipos de letra"))
            menu.addAction("Nuevo archivo de miscelánea…", lambda: self.open_add_file_dialog("Miscelánea"))
            menu.addSeparator()
            menu.addAction("Importar archivo desde el equipo…", lambda: self.import_extra_file(None))
            return menu
        path = item.data(0, Qt.ItemDataRole.UserRole)
        if path is None:  # cabecera de sección
            group = item.text(0)
            if group == "Texto":
                menu.addAction("Nuevo archivo XHTML…", lambda: self.open_add_file_dialog("Texto"))
                menu.addAction("Importar archivo XHTML…", lambda: self.import_extra_file("Texto"))
            elif group == "Estilos":
                menu.addAction("Nueva hoja de estilo (CSS)…", lambda: self.open_add_file_dialog("Estilos"))
                menu.addAction("Importar hoja de estilo (CSS)…", lambda: self.import_extra_file("Estilos"))
            elif group in ("Imágenes", "Separadores"):
                menu.addAction("Importar imagen…", lambda: self.import_extra_file("Imágenes"))
                menu.addAction("Nuevo archivo SVG…", lambda: self.open_add_file_dialog("Imágenes"))
            elif group == "Tipos de letra":
                menu.addAction("Importar tipo de letra…", lambda: self.import_extra_file("Tipos de letra"))
            else:
                menu.addAction("Nuevo archivo de miscelánea…", lambda: self.open_add_file_dialog("Miscelánea"))
                menu.addAction("Importar archivo…", lambda: self.import_extra_file("Miscelánea"))
            return menu
        extra = self.app.book.extra_files or {}
        is_extra = path in extra
        menu.addAction("Abrir", lambda p=path: self.show_file(p))
        menu.addAction("Copiar ruta", lambda p=path: self.copy_extra_path(p))
        if convert.is_extra_xhtml(path):
            menu.addAction("Nuevo archivo XHTML después de este…",
                           lambda p=path: self.open_add_file_dialog("Texto", default_spine=f"after:{p}"))
        if is_extra:
            menu.addSeparator()
            menu.addAction("Renombrar…", lambda p=path: self.rename_extra_file_dialog(p))
            if convert.is_extra_xhtml(path):
                menu.addAction("Cambiar ubicación en el libro…", lambda p=path: self.move_extra_xhtml_dialog(p))
            elif convert.is_extra_css(path):
                act = menu.addAction("Enlazar en los capítulos")
                act.setCheckable(True)
                act.setChecked(bool(extra[path].get("link")))
                act.toggled.connect(lambda on, p=path: self.toggle_extra_css_link(p, on))
            menu.addAction("Exportar…", lambda p=path: self.export_extra_file(p))
            menu.addSeparator()
            menu.addAction("Eliminar", lambda p=path: self.delete_extra_file(p))
        return menu

    def files_context_menu(self, pos):
        """Muestra el menú contextual al hacer clic derecho sobre «Archivos»."""
        item = self.files.itemAt(pos)
        menu = self.build_files_menu(item)
        menu.exec(self.files.viewport().mapToGlobal(pos))

    def import_extra_file(self, section=None, default_spine="end"):
        """Pide un archivo del equipo y abre el diálogo «Añadir archivo» preconfigurado con él."""
        chosen = filedialog.askopenfilename(
            title=f"Importar archivo ({section})" if section else "Importar archivo al EPUB",
            filetypes=SECTION_FILTERS.get(section, SECTION_FILTERS[None]),
            parent=self.win,
        )
        if not chosen:
            return None
        try:
            data = Path(chosen).read_bytes()
        except OSError as e:
            messagebox.showwarning("Importar archivo", f"No se pudo leer el archivo: {disk_reason(e)}",
                                   parent=self.win)
            return None
        name = Path(chosen).name
        detected = section or convert.extra_section(name)
        return self.open_add_file_dialog(detected, source_name=name, source_data=data, default_spine=default_spine)

    def open_add_file_dialog(self, section="Texto", source_name=None, source_data=None, default_spine="end"):
        """Diálogo para crear o importar un archivo manual eligiendo nombre, carpeta y opciones según tipo."""
        _, root_dir, existing, spine_items, css_paths = self.files_epub_info()
        section = section if section in convert.EXTRA_SECTIONS else "Miscelánea"
        prefix = f"{root_dir}/" if root_dir else ""

        def suggested_rel(sec, filename=None):
            folder = convert.default_extra_folder(sec, existing, root_dir)
            full = convert.unique_extra_name(folder, filename or DEFAULT_NAMES[sec], existing)
            return full[len(prefix):] if prefix and full.startswith(prefix) else full

        win = Dialog(self.win)
        win.setWindowTitle("Importar archivo" if source_data is not None else f"Nuevo archivo · {section}")
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        win.setMinimumWidth(460)
        column = QVBoxLayout(win)

        source_state = {"name": source_name, "data": source_data}
        sec_box = QComboBox()
        for sec in convert.EXTRA_SECTIONS:
            sec_box.addItem(sec)
        sec_box.setCurrentText(section)
        column.addWidget(_label("Sección", "muted"))
        column.addWidget(sec_box)

        column.addWidget(_label("Nombre y carpeta dentro del EPUB", "muted"))
        path_edit = QLineEdit(suggested_rel(section, source_name))
        if prefix:
            column.addLayout(_row(_label(prefix, "muted"), path_edit, 1))
        else:
            column.addWidget(path_edit)

        source_lbl = _label(
            f"Origen: {source_name} ({_file_size(len(source_data))})"
            if source_data is not None else "Se creará un archivo nuevo listo para editar",
            "muted",
        )
        pick_btn = _button("Elegir archivo del equipo…", lambda: pick_source())
        column.addLayout(_row(source_lbl, 1, pick_btn))

        spine_lbl = _label("Ubicación en el orden de lectura", "muted")
        spine_box = QComboBox()
        for label_text, value in self._spine_choices(spine_items):
            spine_box.addItem(label_text, value)
        idx = spine_box.findData(default_spine)
        spine_box.setCurrentIndex(idx if idx >= 0 else spine_box.findData("end"))
        column.addWidget(spine_lbl)
        column.addWidget(spine_box)

        link_box = QCheckBox("Enlazar automáticamente en los capítulos")
        link_box.setToolTip("Añade <link rel=\"stylesheet\"> en los capítulos del libro; desmárcalo para enlazarlo solo donde tú quieras")
        link_box.setChecked(False)
        column.addWidget(link_box)

        status_lbl = _label("", "warn")
        status_lbl.setWordWrap(True)
        status_lbl.hide()
        column.addWidget(status_lbl)

        add_btn = _button("Añadir", lambda: accept(), "primary")
        cancel_btn = _button("Cancelar", win.close)
        column.addLayout(_row(1, add_btn, cancel_btn))

        user_edited = [False]

        def select_stem():
            text = path_edit.text()
            slash = text.rfind("/")
            dot = text.rfind(".")
            start = slash + 1
            end = dot if dot > start else len(text)
            path_edit.setSelection(start, end - start)

        def sync_type_controls():
            raw = path_edit.text().strip()
            is_xhtml = convert.is_extra_xhtml(raw)
            is_css = convert.is_extra_css(raw)
            spine_lbl.setVisible(is_xhtml)
            spine_box.setVisible(is_xhtml)
            link_box.setVisible(is_css)
            _, err = convert.validate_extra_path(raw, root_dir, existing)
            if not err and source_state["data"] is None and not convert.is_extra_text(raw):
                err = "Elige un archivo del equipo para este tipo de archivo."
            status_lbl.setText(err)
            status_lbl.setVisible(bool(err))
            add_btn.setEnabled(not err)

        def on_section_changed(new_sec):
            if not user_edited[0]:
                path_edit.blockSignals(True)
                path_edit.setText(suggested_rel(new_sec, source_state["name"]))
                path_edit.blockSignals(False)
                select_stem()
            sync_type_controls()

        def on_path_edited(_):
            user_edited[0] = True
            detected = convert.extra_section(path_edit.text().strip())
            if sec_box.currentText() != detected:
                sec_box.blockSignals(True)
                sec_box.setCurrentText(detected)
                sec_box.blockSignals(False)
            sync_type_controls()

        def pick_source():
            sec = sec_box.currentText()
            chosen = filedialog.askopenfilename(
                title="Elegir archivo",
                filetypes=SECTION_FILTERS.get(sec, SECTION_FILTERS[None]),
                parent=win,
            )
            if not chosen:
                return
            try:
                data = Path(chosen).read_bytes()
            except OSError as e:
                messagebox.showwarning("Importar archivo", f"No se pudo leer el archivo: {disk_reason(e)}",
                                       parent=win)
                return
            name = Path(chosen).name
            source_state["name"] = name
            source_state["data"] = data
            source_lbl.setText(f"Origen: {name} ({_file_size(len(data))})")
            detected = convert.extra_section(name)
            sec_box.blockSignals(True)
            sec_box.setCurrentText(detected)
            sec_box.blockSignals(False)
            path_edit.blockSignals(True)
            path_edit.setText(suggested_rel(detected, name))
            path_edit.blockSignals(False)
            user_edited[0] = False
            select_stem()
            sync_type_controls()

        def accept():
            zip_path, err = convert.validate_extra_path(path_edit.text(), root_dir, existing)
            if err:
                status_lbl.setText(err)
                status_lbl.show()
                return False
            data = source_state["data"]
            if data is None and not convert.is_extra_text(zip_path):
                status_lbl.setText("Elige un archivo del equipo para este tipo de archivo.")
                status_lbl.show()
                return False
            if data is not None:
                if convert.is_extra_text(zip_path, data):
                    entry = {"text": data.decode("utf-8")}
                else:
                    suffix = posixpath.splitext(zip_path)[1].lower() or ".bin"
                    entry = {"file": sidefiles.store_extra(data, suffix)}
            else:
                lang = self.app.lang_var.get() if hasattr(self.app, "lang_var") else (self.app.book.language or "es")
                epub2 = bool(self.app.epub2_var.get()) if hasattr(self.app, "epub2_var") else False
                entry = {"text": convert.default_extra_content(zip_path, lang=lang, epub2=epub2, css_paths=css_paths)}
            if convert.is_extra_xhtml(zip_path):
                entry["spine"] = spine_box.currentData() or "end"
            elif convert.is_extra_css(zip_path):
                entry["link"] = bool(link_box.isChecked())
            open_after = data is None and "text" in entry
            win.close()
            self.add_extra_file(zip_path, entry, open_after=open_after)
            return True

        sec_box.currentTextChanged.connect(on_section_changed)
        path_edit.textEdited.connect(on_path_edited)
        path_edit.returnPressed.connect(accept)
        sync_type_controls()
        win.parts = {
            "section": sec_box, "path": path_edit, "spine": spine_box, "link": link_box,
            "status": status_lbl, "add": add_btn, "accept": accept, "source": source_state,
        }
        win.show()
        path_edit.setFocus()
        select_stem()
        return win

    def add_extra_file(self, zip_path, entry, open_after=False):
        """Añade entry en book.extra_files[zip_path], guarda la revisión y actualiza el explorador y vistas."""
        if not isinstance(self.app.book.extra_files, dict):
            self.app.book.extra_files = {}
        self.app.book.extra_files[zip_path] = dict(entry)
        redraw_css = convert.is_extra_css(zip_path) and bool(entry.get("link"))
        self._after_extra_files_changed(select=zip_path, redraw_css=redraw_css)
        self.tell(f"«{zip_path.rsplit('/', 1)[-1]}» añadido al libro")
        if open_after:
            self.show_file(zip_path)

    def rename_selected_extra_file(self):
        """F2 en «Archivos»: renombra el archivo manual seleccionado."""
        item = self.files.currentItem()
        if item is None:
            return
        path = item.data(0, Qt.ItemDataRole.UserRole)
        if path and path in (self.app.book.extra_files or {}):
            self.rename_extra_file_dialog(path)

    def rename_extra_file_dialog(self, old_path):
        """Diálogo para renombrar o mover de carpeta un archivo añadido manualmente."""
        extra = self.app.book.extra_files or {}
        if old_path not in extra:
            return None
        _, root_dir, existing, _, _ = self.files_epub_info()
        prefix = f"{root_dir}/" if root_dir else ""
        rel_old = old_path[len(prefix):] if prefix and old_path.startswith(prefix) else old_path
        old_section = convert.extra_section(old_path)

        win = Dialog(self.win)
        win.setWindowTitle("Renombrar archivo")
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        win.setMinimumWidth(440)
        column = QVBoxLayout(win)
        column.addWidget(_label(f"Actual: {old_path}", "muted"))
        column.addWidget(_label("Nuevo nombre o ruta dentro del EPUB", "muted"))
        path_edit = QLineEdit(rel_old)
        if prefix:
            column.addLayout(_row(_label(prefix, "muted"), path_edit, 1))
        else:
            column.addWidget(path_edit)

        note_lbl = _label("", "muted")
        note_lbl.setWordWrap(True)
        note_lbl.hide()
        column.addWidget(note_lbl)

        status_lbl = _label("", "warn")
        status_lbl.setWordWrap(True)
        status_lbl.hide()
        column.addWidget(status_lbl)

        ok_btn = _button("Renombrar", lambda: accept(), "primary")
        cancel_btn = _button("Cancelar", win.close)
        column.addLayout(_row(1, ok_btn, cancel_btn))

        def check():
            new_path, err = convert.validate_extra_path(path_edit.text(), root_dir, existing, ignore=old_path)
            status_lbl.setText(err)
            status_lbl.setVisible(bool(err))
            ok_btn.setEnabled(not err and new_path != old_path)
            if not err and new_path != old_path:
                new_sec = convert.extra_section(new_path)
                if new_sec != old_section:
                    note_lbl.setText(f"Pasará a la sección «{new_sec}».")
                    note_lbl.show()
                else:
                    note_lbl.hide()
            else:
                note_lbl.hide()

        def accept():
            new_path, err = convert.validate_extra_path(path_edit.text(), root_dir, existing, ignore=old_path)
            if err or new_path == old_path:
                return False
            win.close()
            return self.rename_extra_file(old_path, new_path)

        path_edit.textChanged.connect(lambda _: check())
        path_edit.returnPressed.connect(accept)
        check()
        win.parts = {"path": path_edit, "status": status_lbl, "note": note_lbl, "ok": ok_btn, "accept": accept}
        win.show()
        path_edit.setFocus()
        slash = rel_old.rfind("/")
        dot = rel_old.rfind(".")
        start = slash + 1
        end = dot if dot > start else len(rel_old)
        path_edit.setSelection(start, end - start)
        return win

    def rename_extra_file(self, old_path, new_path):
        """Renombra old_path -> new_path en book.extra_files, cerrando/reabriendo su ventana si estaba abierta."""
        extra = self.app.book.extra_files or {}
        if old_path not in extra or old_path == new_path:
            return False
        reopen = False
        if self._css_path == old_path and not self.css_panel.isHidden():
            if not self.confirm_close_css():
                return False
            self._hide_css_panel()
            reopen = True
        old_view = self.file_view
        if old_view is not None and shiboken6.isValid(old_view) and old_view.isVisible() and old_view.property("path") == old_path:
            if not old_view.close():
                return False
            reopen = True
        was_linked = convert.is_extra_css(old_path) and bool(extra[old_path].get("link"))
        self.app.book.extra_files = convert.rename_extra_file(extra, old_path, new_path)
        now_linked = convert.is_extra_css(new_path) and bool(self.app.book.extra_files[new_path].get("link"))
        self._after_extra_files_changed(select=new_path, redraw_css=was_linked or now_linked)
        self.tell(f"Renombrado a «{new_path.rsplit('/', 1)[-1]}»")
        if reopen:
            self.show_file(new_path)
        return True

    def move_extra_xhtml_dialog(self, path):
        """Diálogo para cambiar la posición de un XHTML manual en el orden de lectura (<spine>)."""
        extra = self.app.book.extra_files or {}
        if path not in extra or not convert.is_extra_xhtml(path):
            return None
        _, _, _, spine_items, _ = self.files_epub_info()
        win = Dialog(self.win)
        win.setWindowTitle(f"Ubicación · {path.rsplit('/', 1)[-1]}")
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        win.setMinimumWidth(420)
        column = QVBoxLayout(win)
        column.addWidget(_label("Ubicación en el orden de lectura", "muted"))
        spine_box = QComboBox()
        for label_text, value in self._spine_choices(spine_items, exclude=path):
            spine_box.addItem(label_text, value)
        current = extra[path].get("spine", "end")
        idx = spine_box.findData(current)
        spine_box.setCurrentIndex(idx if idx >= 0 else spine_box.findData("end"))
        column.addWidget(spine_box)

        def accept():
            placement = spine_box.currentData() or "end"
            extra[path]["spine"] = placement
            win.close()
            self._after_extra_files_changed(select=path)
            self.tell(f"Ubicación de «{path.rsplit('/', 1)[-1]}» actualizada")
            return True

        column.addLayout(_row(1, _button("Guardar", accept, "primary"), _button("Cancelar", win.close)))
        win.parts = {"spine": spine_box, "accept": accept}
        win.show()
        return win

    def toggle_extra_css_link(self, path, linked=None):
        """Activa o desactiva el enlace automático de una hoja CSS añadida manualmente."""
        extra = self.app.book.extra_files or {}
        if path not in extra or not convert.is_extra_css(path):
            return
        new_val = (not bool(extra[path].get("link"))) if linked is None else bool(linked)
        if bool(extra[path].get("link")) == new_val:
            return
        extra[path]["link"] = new_val
        self._after_extra_files_changed(select=path, redraw_css=True)
        name = path.rsplit("/", 1)[-1]
        self.tell(f"«{name}» enlazado en los capítulos" if new_val else f"«{name}» sin enlace automático")

    def delete_extra_file(self, path, confirm=True):
        """Elimina un archivo añadido manualmente del libro."""
        extra = self.app.book.extra_files or {}
        if path not in extra:
            return False
        name = path.rsplit("/", 1)[-1]
        if confirm and not messagebox.askyesno("Eliminar archivo", f"¿Eliminar «{name}» del libro?", parent=self.win):
            return False
        if self._css_path == path and not self.css_panel.isHidden():
            self._hide_css_panel()
        old_view = self.file_view
        if old_view is not None and shiboken6.isValid(old_view) and old_view.isVisible() and old_view.property("path") == path:
            old_view.on_reject = None
            old_view.close()
        was_linked = convert.is_extra_css(path) and bool(extra[path].get("link"))
        extra.pop(path, None)
        for entry in extra.values():
            spine = entry.get("spine")
            if spine in (f"after:{path}", f"before:{path}"):
                entry["spine"] = "end"
        self._after_extra_files_changed(redraw_css=was_linked)
        self.tell(f"«{name}» eliminado del libro")
        return True

    def copy_extra_path(self, path):
        """Copia la ruta relativa a la carpeta del OPF al portapapeles."""
        _, root_dir, _, _, _ = self.files_epub_info()
        prefix = f"{root_dir}/" if root_dir else ""
        rel = path[len(prefix):] if prefix and path.startswith(prefix) else path
        QApplication.clipboard().setText(rel)
        self.tell(f"Ruta copiada: {rel}")
        return rel

    def export_extra_file(self, path, parent=None):
        """Guarda una copia en disco de un archivo añadido manualmente."""
        extra = self.app.book.extra_files or {}
        if path not in extra:
            return False
        data = convert.extra_file_bytes(extra[path])
        if data is None:
            messagebox.showwarning("Exportar archivo", f"No se pudo leer {path}.", parent=parent or self.win)
            return False
        name = path.rsplit("/", 1)[-1]
        chosen = filedialog.asksaveasfilename(initialfile=name, filetypes=[("Todos los archivos", "*.*")],
                                              parent=parent or self.win)
        if not chosen:
            return False
        target = chosen if Path(chosen).suffix else chosen + Path(name).suffix
        if not qtk.confirm_name(chosen, target, parent or self.win):
            return False
        Path(target).write_bytes(data)
        self.tell(f"Exportado en {target}")
        return True

    def extra_preview_actions(self, win, column, path):
        """Botones de acción en la ventana de vista previa de una imagen/fuente/binario añadido manualmente."""
        def do_rename():
            self.rename_extra_file_dialog(path)

        def do_delete():
            self.delete_extra_file(path)

        column.addLayout(_row(
            _button("Copiar ruta", lambda: self.copy_extra_path(path)),
            _button("Renombrar…", do_rename),
            _button("Exportar…", lambda: self.export_extra_file(path, parent=win)),
            _button("Eliminar", do_delete),
            1,
        ))
        win.parts = {"copy_path": lambda: self.copy_extra_path(path), "rename": do_rename,
                     "export": lambda: self.export_extra_file(path, parent=win), "delete": do_delete}

    def _select_file_item(self, path):
        """Selecciona path en el árbol «Archivos» si está visible."""
        for n in range(self.files.topLevelItemCount()):
            group = self.files.topLevelItem(n)
            for m in range(group.childCount()):
                child = group.child(m)
                if child.data(0, Qt.ItemDataRole.UserRole) == path:
                    self.files.setCurrentItem(child)
                    self.files.scrollToItem(child)
                    return child
        return None

    def _after_extra_files_changed(self, select=None, redraw_css=False):
        """Persiste la revisión y refresca el explorador, autocompletado y vistas previa."""
        self.app.save_review()
        self.files_written = False
        self.code.classes = self.book_classes()
        if not self.files.isHidden():
            self.fill_files()
            if select:
                self._select_file_item(select)
        if redraw_css:
            self._redraw_css_previews()
        self.app.update_preview()
