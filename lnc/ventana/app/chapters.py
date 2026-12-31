"""Mantiene la lista de capítulos y sus operaciones de edición."""

import hashlib
import pymupdf
import shiboken6
from PySide6.QtCore import QEvent, QRect, Qt
from PySide6.QtGui import QCursor, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import QApplication, QLineEdit, QListWidget, QListWidgetItem
from lnc.motor import convert, faithful
from lnc.qt import qtk, theme
from lnc.qt.qtk import button as _button, row as _row
from lnc.sesion.rows import CUT, DROPPED, IMG, OFF, ON, SEP, SEP_SUB, _block_title, _new_row_kinds, break_label, list_rows, row_cycle, title_tip, wide_items
from .constants import BREAK_NEXT, CONTENTS, COVER, IMAGE_NEXT, KIND_TAG, NEXT, WIDE_NEXT
from .home import _stroke_icon


class ChapterMixin:
    """Gestiona las filas, tipos, títulos y posiciones de los capítulos."""

    def fit_tree_columns(self):
        """En ventanas estrechas oculta «Lectura» para que los títulos de capítulos sigan leyéndose."""
        narrow = self.left_pane.width() > 0 and self.left_pane.width() < 420
        if self.tree.isColumnHidden(2) != narrow:
            self.tree.setColumnHidden(2, narrow)

    def row_state(self, item):
        return item, self.tree.set(item, "inc"), self.tree.set(item, "title")

    def _break_label(self, block):
        return break_label(block)

    def _break_subtitle(self, block):
        """Símbolo/icono del separador al marcarlo como «Sep. + Subtítulo» sin obligar a renombrarlo."""
        return convert.separator_subtitle_label(block, self.style_var.get(), self.separator_var.get())

    def _auto_break_labels(self, block):
        """Textos que representan el separador automático (sin nombre manual) para este bloque."""
        labels = {self._break_subtitle(block), "* * *", "— — —", *convert.SEPARATORS.values()}
        labels.update(c for c in convert.SEPARATOR_CHOICES
                      if c not in ("Según el estilo", "Icono del original", "Imagen del original",
                                   "Icono propio", "Línea", "Espacio en blanco"))
        if block is not None and not block.image:
            plain = convert._plain(block).strip()
            if plain:
                labels.add(plain)
        return {t.strip() for t in labels if t and t.strip()}

    def _separator_icon_pixmap(self, block):
        """QPixmap del icono separador real (adorno de la novela o icono propio) para mostrarlo en la columna Título,
        o None si el separador actual es texto."""
        choice = convert.separator_choice(self.separator_var.get())
        sep_ink = (convert.separator_color_value(self.separator_color_var.get())
                   or theme.kind_colors(self.dark)["subtitle"] or theme.colors(self.dark)["ink"])
        ratio = max(1.0, self.tree.devicePixelRatioF() or 1.0)
        target_h = round(18 * ratio)
        svg, img_bytes, tint = "", b"", sep_ink
        if choice == "Icono propio":
            own_svg = str(self.separator_icon_var.get() or "")
            if own_svg.startswith("<svg"):
                svg = own_svg
        elif choice == "Icono del original" and block is not None and block.image:
            svg = convert.trace_svg(block.image)
            if not svg:
                img_bytes = block.image
        elif choice == "Imagen del original" and block is not None and block.image:
            img_bytes, tint = block.image, None
        else:
            return None
        if not svg and not img_bytes:
            return None
        content_key = (hashlib.sha1(svg.encode("utf-8")).hexdigest()[:16] if svg
                       else convert.image_key(img_bytes))
        cache_key = (choice, content_key, tint, target_h)
        cached = self.sep_icon_memo.get(cache_key)
        if cached is not None:
            return cached
        qimg = None
        if svg:
            try:
                colored = convert.icon_html(svg, color=tint or "")
                doc = pymupdf.open(stream=colored.encode("utf-8"), filetype="svg")
                try:
                    page = doc[0]
                    scale = target_h / max(page.rect.height, 1.0)
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=True)
                finally:
                    doc.close()
                qimg = qtk.qimage(pix, tint)
            except Exception:
                qimg = None
        if qimg is None and img_bytes:
            try:
                qimg = qtk.qimage(pymupdf.Pixmap(img_bytes), tint)
            except Exception:
                return None
        if qimg is None or qimg.isNull():
            return None
        if qimg.height() > target_h * 2:
            qimg = qimg.scaledToHeight(target_h, Qt.TransformationMode.SmoothTransformation)
        pixmap = QPixmap.fromImage(qimg)
        pixmap.setDevicePixelRatio(ratio)
        if len(self.sep_icon_memo) > 128:
            self.sep_icon_memo.clear()
        self.sep_icon_memo[cache_key] = pixmap
        return pixmap

    def _update_break_row_visual(self, item, sync_label=False):
        """Muestra el icono separador real en Título si la fila es «Sep. + Subtítulo» sin nombre personalizado."""
        if not (self.book and self.tree.exists(item) and self.is_break(item)):
            return
        block = self.book.blocks[int(item)]
        kind = self.tree.set(item, "inc")
        if kind not in (SEP_SUB, OFF):
            self.tree.set_pixmap(item, "title", None)
            return
        title = self.tree.set(item, "title").strip()
        auto = not title or title == self._break_subtitle(block) or (
            sync_label and title in self._auto_break_labels(block))
        if auto:
            wanted = self._break_subtitle(block)
            if sync_label and title != wanted:
                self.tree.set(item, "title", wanted)
            self.tree.set_pixmap(item, "title", self._separator_icon_pixmap(block))
        else:
            self.tree.set_pixmap(item, "title", None)

    def refresh_break_icons(self, sync_labels=False):
        """Actualiza los iconos (y el símbolo automático si sync_labels) de los «Sep. + Subtítulo» de la lista."""
        if not self.book:
            return
        total = len(self.book.blocks)
        for item in self.tree.get_children():
            if item.isdigit() and int(item) < total and self.is_break(item):
                self._update_break_row_visual(item, sync_label=sync_labels)

    def set_kind(self, item, kind, ask=True):
        """Cambia el tipo de una fila. Al pasar un separador a «Sep. + Subtítulo», usa automáticamente el símbolo
        del separador como subtítulo sin forzar un nombre (se puede renombrar luego con doble clic)."""
        self.remember([self.row_state(item)])
        self.tree.set(item, "inc", kind)
        self.tree.item(item, tags=(KIND_TAG[kind],))
        if self.is_break(item):
            block = self.book.blocks[int(item)]
            label = self._break_label(block)
            if kind == SEP:
                self.tree.set(item, "title", label)
            elif kind == SEP_SUB and (not self.tree.set(item, "title").strip() or self.tree.set(item, "title") == label):
                self.tree.set(item, "title", self._break_subtitle(block))
            self._update_break_row_visual(item)

    def link_rows(self, hidden):
        """Una línea por capítulo visible. Antes del primero, cada capítulo oculto conserva su grupo."""
        shapes, root, last = {}, None, None
        visible = False
        for item in self.tree.get_children():
            if self.tree.set(item, "inc") == ON and (not visible or int(item) not in hidden):
                root = last = item
                visible = int(item) not in hidden
            elif root is not None:
                shapes[last] = "root" if last == root else "mid"
                shapes[item] = "last"
                last = item
        self.tree.link(shapes, "inc")

    def mark_hidden(self, recolor=False):
        """Los títulos que no se ven en el libro (faithful.hidden_titles), en gris y con un ojo tachado: un EPUB con cada
        ilustración en su archivo llenaba la lista de capítulos «c93» que nadie encontraba en la página."""
        hidden = faithful.hidden_titles(self.book, self.original_css()) if self.book else set()
        self.link_rows(hidden)
        for item in self.tree.get_children():
            if not self.is_title(item):
                continue
            tags = tuple(t for t in self.tree.item(item)["tags"] if t != "hidden")
            unseen = int(item) in hidden and self.tree.set(item, "inc") in (ON, OFF)
            icon = self.tree.rows[item].icon(self.tree.columns.index("title"))
            if unseen == ("hidden" in self.tree.item(item)["tags"]) and unseen != icon.isNull() and not recolor:
                continue
            self.tree.item(item, tags=("hidden", *tags) if unseen else tags)
            self.tree.icon(item, "title", _stroke_icon("unseen", 16, theme.kind_colors(self.dark)["hidden"],
                                                       self.tree.devicePixelRatioF()) if unseen else None)
            self.tree.tip(item, "title", title_tip(self.book.blocks[int(item)], unseen))

    def cycle(self, item):
        """Orden de tipos de una fila al hacer clic: título, separador, ilustración o ilustración doble."""
        return row_cycle(self.book, item, self.wide) if self.book is not None else NEXT

    def fill_tree(self, rows, defaults=None):
        """Llena la lista con los títulos e ilustraciones del libro, en su orden. rows: {fila: (tipo,
        título)} de las que ya tienen tipo; las demás salen como las dejó el análisis: los capítulos
        detectados como capítulo, los demás títulos ("El lado de…") como subtítulo, y las ilustraciones
        descartadas por el análisis (fondos de título, imágenes dentro del texto) como "Descartada"."""
        listed = [(row["item"], (row["kind"], row["title"], row["reading"], row["page"], row["done"]),
                   (KIND_TAG[row["kind"]],), {"title": row["tip"]} if row["tip"] else {})
                  for row in list_rows(self.book, rows, defaults)]
        if self.tree.exists(COVER) and self.tree.refill(listed):
            self.tree.set(COVER, "page", self.cover_cell())
        else:
            self.tree.delete(*self.tree.get_children())
            self.tree.pin(COVER, ("Portada", "Portada", "", self.cover_cell(), ""), ("image",))
            for item, values, tags, tips in listed:
                self.tree.insert("", "end", iid=item, tags=tags, values=values)
                for column, text in tips.items():
                    self.tree.tip(item, column, text)
        self.contents_row()
        self.wide = wide_items(self.book)
        self.refresh_break_icons()
        self.update_reviewed()
        self.update_quality()

    def is_image(self, item):
        return self.book is not None and self.book.blocks[int(item)].kind == "image"

    def is_title(self, item):
        return self.book is not None and self.book.blocks[int(item)].kind == "heading"

    def is_break(self, item):
        """Fila de un separador de escena del texto: solo se ve; se cambia con «Editar texto…»."""
        return self.book is not None and self.book.blocks[int(item)].kind == "break"

    def on_click(self, event):
        item = self.tree.identify_row(event.y)
        column = self.tree.identify_column(event.x)
        if column == "#1" and self.tree.identify_row(event.y, pinned=True) == CONTENTS:  # como la casilla «Índice»
            self.contents_var.set(not self.contents_var.get())
        if item and column == "#1" and self.tree.set(item, "inc") in self.cycle(item):
            kind = self.cycle(item)[self.tree.set(item, "inc")]
            self.set_kind(item, kind)
            self.update_reviewed()
            self.update_preview()
            if kind == CUT:
                self.status.setText(f"Quitado: «{self.tree.set(item, 'title')}» · Ctrl+Z para deshacer")
        self.drag_source = item if item and column == "#2" else None  # on_drop decide si se movió
        self.tree.drag_iid = self.drag_source if self.drag_source and not self.is_break(item) else None  # su guía

    def on_double_click(self, event):
        item = self.tree.identify_row(event.y)
        column = self.tree.identify_column(event.x)
        if item and column == "#1":  # Tk manda el segundo clic rápido aquí, no a on_click
            self.on_click(event)
        if item and column == "#2":
            self.edit_title(item)
        if self.tree.identify_row(event.y, pinned=True) == COVER:  # cambiarla, como «Portada…» de «Editar datos»
            self.choose_cover()
        if column == "#2" and self.tree.identify_row(event.y, pinned=True) == CONTENTS:
            self.configure_toc()

    def shortcut(self, kind):
        """Atajo (KEYS) sobre la fila seleccionada; se ignora si ese tipo no vale para la fila (C en una
        ilustración, D en una que no es doble)."""
        selected = self.tree.selection()
        if not selected:
            return
        item = selected[0]
        if self.is_break(item) and kind == OFF:  # tecla S en un separador: Separador + Subtítulo
            kind = SEP_SUB
        if kind in self.cycle(item) and kind != self.tree.set(item, "inc"):
            self.set_kind(item, kind)
            self.update_reviewed()
            self.update_preview()
            if kind == CUT:
                self.status.setText(f"Quitado: «{self.tree.set(item, 'title')}» · Ctrl+Z para deshacer")

    def goto_chapter(self):
        """Ctrl+G: salta a una fila de la lista filtrando por su título (los atajos de una letra impiden escribir en
        la lista directamente)."""
        if not self.book:
            return
        self.close_tools(["goto_window"])
        win, column = self.dialog("Ir al capítulo")
        win.resize(*theme.DIALOG["s"])
        entry = QLineEdit(placeholderText="Filtrar capítulos por título…")
        entry.setClearButtonEnabled(True)
        listing = QListWidget()
        listing.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        listing.setTextElideMode(Qt.TextElideMode.ElideRight)
        rows = [(iid, self.tree.set(iid, "title")) for iid in self.tree.get_children()]
        folded = [(iid, title, convert._fold(title)) for iid, title in rows]

        def accept():
            current = listing.currentItem()
            if current is None:
                return
            iid = current.data(Qt.ItemDataRole.UserRole)
            win.close()
            if self.tree.exists(iid):
                self.tree.selection_set(iid)
                self.tree.see(iid)
                self.tree.setFocus()

        go_btn = _button("Ir", accept, "primary")

        def refill(query=""):
            needle = convert._fold(query.strip())
            listing.clear()
            for iid, title, key in folded:
                if not needle or needle in key:
                    item = QListWidgetItem(title)
                    item.setData(Qt.ItemDataRole.UserRole, iid)
                    listing.addItem(item)
            if listing.count():
                listing.setCurrentRow(0)
            go_btn.setEnabled(listing.count() > 0)

        def move_in_list(event):
            if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up) and listing.count():
                step = 1 if event.key() == Qt.Key.Key_Down else -1
                listing.setCurrentRow(max(0, min(listing.count() - 1, listing.currentRow() + step)))
                return True
            return False

        qtk.watch(entry, move_in_list)
        entry.textChanged.connect(refill)
        entry.returnPressed.connect(accept)
        listing.itemDoubleClicked.connect(lambda _: accept())
        QShortcut(QKeySequence(Qt.Key.Key_Return), listing, accept, context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence(Qt.Key.Key_Enter), listing, accept, context=Qt.ShortcutContext.WidgetShortcut)
        column.addWidget(entry)
        column.addWidget(listing, 1)
        column.addLayout(_row(1, go_btn, _button("Cancelar", win.close)))
        refill()
        win.parts = {"entry": entry, "list": listing, "go": accept, "go_btn": go_btn}
        self.goto_window = win
        win.show()
        entry.setFocus()

    def edit_title(self, item, naming=False):
        """Cuadro para renombrar la fila. naming: un separador recién pasado a «Sep. + Subtítulo», sin nombre aún;
        sin escribir uno (Esc, vacío) vuelve a «Separador» y el paso de set_kind se quita del Ctrl+Z."""
        if self.editor_save:  # cerrar y guardar cualquier cuadro previo antes de abrir otro
            self.editor_save()
        if not self.tree.exists(item):
            return
        if self.is_image(item) or (self.is_break(item) and self.tree.set(item, "inc") not in (SEP_SUB, OFF)):
            return
        self.tree.see(item)
        x, y, w, h = self.tree.bbox(item, "title")
        auto_icon = self.is_break(item) and self.tree.pixmap(item, "title") is not None
        entry = QLineEdit("" if (naming or auto_icon) else self.tree.set(item, "title"), self.tree.viewport())
        entry.setObjectName("inlineEdit")
        if naming or auto_icon:
            entry.setPlaceholderText("Nombre del subtítulo en el índice")
        undo_mark = len(self.history)  # el paso de set_kind, si naming
        entry.setGeometry(x, y, w, h)
        entry.selectAll()
        entry.show()
        entry.setFocus()
        state = {"open": True}
        book = self.book
        app_inst = QApplication.instance()

        def close(focus_tree=True):
            if not state["open"]:
                return
            state["open"] = False
            if app_inst is not None:
                app_inst.removeEventFilter(outside_watch)
            if shiboken6.isValid(entry):
                entry.hide()
                entry.deleteLater()
            if self.editor_save is save:
                self.editor_save = None
            if getattr(self, "title_entry", None) is entry:
                self.title_entry = None
            if focus_tree and shiboken6.isValid(self.tree):
                self.tree.setFocus()

        def unnamed():
            """Separador que se quedó sin nombre: vuelve a «Separador», como si no se hubiera tocado."""
            if not (naming and self.book is book and self.tree.exists(item) and self.tree.set(item, "inc") == SEP_SUB):
                return False
            last = self.history[-1] if undo_mark and len(self.history) == undo_mark else None  # vaciado al cargar
            if isinstance(last, list) and last and last[0][0] == item:
                self.history.pop()
            self.tree.set(item, "inc", SEP)
            self.tree.item(item, tags=(KIND_TAG[SEP],))
            self.tree.set(item, "title", self._break_label(book.blocks[int(item)]))
            self._update_break_row_visual(item)
            self.update_reviewed()
            return True

        def cancel():
            gone = unnamed()
            close(focus_tree=True)
            if gone:
                self.update_preview()

        def save(focus_tree=True):
            if not state["open"]:  # ya cerrado por otro camino (scroll, Intro, Esc, clic fuera)
                return
            if self.book is not book or not self.tree.exists(item):  # se abrió otro libro: su fila ya no es esta
                close(focus_tree=False)
                return
            text = entry.text().strip() if shiboken6.isValid(entry) else ""
            if text and text != self.tree.set(item, "title"):
                if not naming:  # al nombrarlo, el paso de set_kind ya vuelve a «Separador» con Ctrl+Z
                    self.remember([self.row_state(item)])
                self.tree.set(item, "title", text)
                self._update_break_row_visual(item)
                self.update_reviewed()
            elif not text:
                if not unnamed() and self.is_break(item) and not auto_icon:
                    # Borrar un nombre manual devuelve el separador automático (y su icono, si lo tiene)
                    default_sub = self._break_subtitle(book.blocks[int(item)])
                    if default_sub != self.tree.set(item, "title"):
                        self.remember([self.row_state(item)])
                        self.tree.set(item, "title", default_sub)
                    self._update_break_row_visual(item)
                    self.update_reviewed()
            close(focus_tree=focus_tree)
            self.update_preview()

        def on_outside(event):
            if not state["open"]:
                return False
            kind = event.type()
            if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.NonClientAreaMouseButtonPress):
                if not shiboken6.isValid(entry):
                    close(focus_tree=False)
                    return False
                if QApplication.activePopupWidget() is not None:  # menú contextual del propio QLineEdit
                    return False
                pos = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else QCursor.pos()
                top_left = entry.mapToGlobal(entry.rect().topLeft())
                if not QRect(top_left, entry.size()).contains(pos):
                    save(focus_tree=False)
            elif kind == QEvent.Type.WindowDeactivate and QApplication.activePopupWidget() is None:
                save(focus_tree=False)
            return False

        def on_entry(event):
            if not state["open"]:
                return False
            kind = event.type()
            if kind == QEvent.Type.KeyPress:
                if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    save(focus_tree=True)
                    return True
                if event.key() == Qt.Key.Key_Escape:
                    cancel()
                    return True
            elif kind == QEvent.Type.FocusOut and event.reason() != Qt.FocusReason.PopupFocusReason:
                save(focus_tree=False)
            return False

        outside_watch = qtk._Filter(self.root, on_outside)
        if app_inst is not None:
            app_inst.installEventFilter(outside_watch)
        qtk.watch(entry, on_entry)
        self.editor_save = save
        entry.returnPressed.connect(lambda: save(focus_tree=True))
        entry.editingFinished.connect(lambda: save(focus_tree=False))
        self.title_entry = entry

    def on_scroll(self):
        # El cuadro de edición está colocado sobre una fila: si la lista se desplaza, se guarda y se cierra.
        if self.editor_save:
            self.editor_save()

    def first_row(self):
        """Fila con la que empieza la vista previa: el primer capítulo, o la primera fila si no hay ninguno."""
        items = self.tree.get_children()
        return next((i for i in items if self.is_title(i) and self.tree.set(i, "inc") == ON), items[0] if items else None)

    def shown_row(self):
        """La fila que enseña la vista previa: la elegida. Un libro sin títulos ni ilustraciones no tiene filas: su primer
        bloque, con el que va el libro entero. None si no hay nada elegido."""
        if self.tree.selection():
            return self.tree.selection()[0]
        if not self.book or not self.book.blocks or self.tree.get_children():  # sin bloques: todo borrado en el editor
            return None
        # Sin las fijas («Portada»), la lista se está vaciando para llenarse otra vez: aún no es un libro sin filas
        return "0" if self.tree.pinned else None

    def section_heads(self):
        """Títulos que abren sección en el editor: los capítulos. Subtítulos, separadores («ªª») y lo quitado
        quedan dentro del capítulo donde están; lo de antes del primero es el inicio del libro."""
        return [k for k, b in enumerate(self.book.blocks) if b.kind == "heading"
                and self.tree.exists(str(k)) and self.tree.set(str(k), "inc") == ON]

    def section_bounds(self, k):
        """Bloques de la sección del bloque k: de su título (o del principio del libro) al siguiente."""
        heads = self.section_heads()
        start = max((j for j in heads if j <= k), default=0)
        end = min((j for j in heads if j > start), default=len(self.book.blocks))
        return start, end

    def retitle(self, change, done):
        """Cambia el título de las filas de título según change(título) -> título nuevo; un solo Ctrl+Z
        lo deshace todo."""
        if not self.book:
            return
        changed = []
        for item in self.tree.get_children():
            if self.is_title(item):
                title = change(self.tree.set(item, "title"))
                if title != self.tree.set(item, "title"):
                    changed.append(self.row_state(item))
                    self.tree.set(item, "title", title)
        if changed:
            self.remember(changed)
            self.update_reviewed()
            self.update_preview()
        self.status.setText(f"{done} en {convert.counted(len(changed), 'título')}")

    def fix_case(self):
        """Pone los títulos con las mayúsculas del español (convert.spanish_case)."""
        if self.book:
            words = convert.body_words(self.book)
            self.retitle(lambda t: convert.spanish_case(t, words), "Mayúsculas corregidas")

    def fix_numbers(self):
        """"Capítulo Uno" / "Capítulo IV" / "Capitulo 3" -> "Capítulo 1" / "Capítulo 4" / "Capítulo 3"."""
        self.retitle(convert.numbered, "Numeración unificada")

    def parts_as_breaks(self):
        """Los apartados sin nombre ("Parte 1", "Parte 2"… de Re Zero) pasan a separador de escena."""
        if not self.book:
            return
        changed = []
        for item in self.tree.get_children():
            if (self.is_title(item) and self.tree.set(item, "inc") != SEP
                    and convert.is_subpart(self.tree.set(item, "title"))):
                changed.append(self.row_state(item))
                self.tree.set(item, "inc", SEP)
                self.tree.item(item, tags=(KIND_TAG[SEP],))
        if changed:
            self.remember(changed)
            self.update_reviewed()
            self.update_preview()
        self.status.setText(f"{convert.counted(len(changed), 'apartado')} como separador")

    def section_of(self, item):
        """Tramo de bloques de una fila: un capítulo hasta el siguiente capítulo (con sus subtítulos);
        otro título, hasta el siguiente título; una ilustración, solo ella."""
        start = int(item)
        blocks = self.book.blocks
        if blocks[start].kind == "image":
            return start, start + 1
        chapter = self.tree.exists(item) and self.tree.set(item, "inc") == ON
        end = next((j for j in range(start + 1, len(blocks)) if blocks[j].kind == "heading"
                    and (not chapter or self.tree.exists(str(j)) and self.tree.set(str(j), "inc") == ON)), len(blocks))
        return start, end

    def move_row(self, item, dest):
        """Mueve la sección de una fila para que empiece en el bloque dest (len(blocks): al final).
        Se apunta en la revisión como ["move", …] y se deshace con Ctrl+Z."""
        start, end = self.section_of(item)
        if start <= dest <= end:  # ya está ahí
            return
        rows = self.rows()
        self.remember({"blocks": self.book.blocks, "candidates": self.book.candidates, "rows": rows,
                             "edits": len(self.edits), "item": item})
        mapping = convert.move_section(self.book, start, end, dest)
        self.edits.append(["move", start, end, dest])
        self.fill_tree({str(mapping[int(k)]): v for k, v in rows.items()})
        moved = str(mapping[start])
        self.tree.selection_set(moved)
        self.tree.see(moved)
        self.refresh_tools()
        self.update_preview()

    def move_selected(self, delta):
        """Alt+↑ / Alt+↓: la sección seleccionada pasa antes de la fila anterior o después de la siguiente."""
        selected = self.tree.selection()
        if not self.book or not selected:
            return
        item = selected[0]
        if self.is_break(item):
            return
        items = [i for i in self.tree.get_children() if not self.is_break(i)]
        start, end = self.section_of(item)
        if delta < 0:
            before = [i for i in items if int(i) < start]
            if before:
                self.move_row(item, int(before[-1]))
        else:
            after = [i for i in items if int(i) >= end]
            if after:
                self.move_row(item, self.section_of(after[0])[1])

    def on_drop(self, event):
        """Arrastrar una fila por el título y soltarla sobre otra: su sección pasa delante de esa fila."""
        target = self.tree.identify_row(event.y)
        source = getattr(self, "drag_source", None)
        self.drag_source = None
        if source and target and target != source and self.tree.exists(source) and not self.is_break(source):
            self.move_row(source, int(target))
