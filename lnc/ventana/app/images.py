"""Gestiona las ilustraciones y la portada del libro."""

import zipfile

import pymupdf
import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QLabel, QListWidget, QListWidgetItem, QMenu, QVBoxLayout
from lnc.motor import artwork, convert, upscale
from lnc.qt import qtk
from lnc.qt.qtk import ask_line as _ask_line, button as _button, filedialog, label as _label, menu_button as _menu_button, messagebox, row as _row
from lnc.util import sidefiles
from lnc.ventana import illustrations
from lnc.ventana.rows import DROPPED, IMG, ROTATED, SPLIT
from pathlib import Path
from .constants import COVER, LOG
from .conversion import _cover_image, cover_block
from .paths import _store_bytes, _store_image, _stored_image
from .review import _swap_image


def _alive_or_none(widget):
    """widget si sigue vivo; None (la ventana principal) si ya se cerró: avisar sobre uno borrado lanzaba RuntimeError."""
    return widget if widget is not None and shiboken6.isValid(widget) else None


class ImageMixin:
    """Permite elegir, sustituir, describir y mejorar imágenes."""

    def update_cover(self):
        cover = self.book.cover if self.book else b""
        # leída ya reducida: entera, una portada de imprenta paraba la apertura para acabar en 40×56
        image = cover and (qtk.scaled_jpeg(cover, 160, 224) or QImage.fromData(cover))
        if not image or image.isNull():
            self.cover_thumb.clear()
            return
        self.cover_thumb.setPixmap(QPixmap.fromImage(image).scaled(40, 56, Qt.AspectRatioMode.KeepAspectRatio,
                                                                   Qt.TransformationMode.SmoothTransformation))

    def replace_image(self, k, parent=None):
        """Elige un archivo para la ilustración del bloque k y, tras ver el antes y el después, la cambia."""
        path = filedialog.askopenfilename(filetypes=illustrations.IMAGE_TYPES, parent=parent)
        if not path:
            return False
        try:
            data = convert.load_picture(path)
        except ValueError as e:
            messagebox.showerror("Error", str(e), parent=parent)
            return False
        if self.confirm_image(k, data, parent=parent) != "replace":
            return False
        self.replace_images([(k, data, _store_image(path))])
        self.status.setText(f"Ilustración cambiada por {Path(path).name} · Ctrl+Z para deshacer")
        return True

    def crop_image(self, k, parent=None):
        """«Recortar…»: la parte de la ilustración del bloque k que elige el usuario; un paso de deshacer, como
        «Cambiar…». La descripción sigue con la imagen recortada. True si cambió."""
        original = self.book.blocks[k].image
        n = self.image_blocks().index(k) + 1
        box = illustrations.ask_crop(self, original, self.image_title(n, k), parent=parent)
        if box is None:
            return False
        try:
            data = convert.crop_image(original, box)
        except ValueError as e:
            messagebox.showerror("Recortar", str(e), parent=parent)
            return False
        self.replace_images([(k, data, _store_bytes(data, "." + illustrations.image_ext(data)))], same=True)
        self.status.setText("Ilustración recortada · Ctrl+Z para deshacer")
        return True

    def keep_image_data(self, olds, new):
        """Lo que se apunta por imagen (la descripción, la de la página de título) sigue con new, que sale de olds."""
        key, keys = convert.image_key(new), [convert.image_key(old) for old in olds]
        alt = next((self.alts[old] for old in keys if self.alts.get(old)), None)
        if alt:
            self.alts.setdefault(key, alt)
        if self.title_image_var.get() in keys:
            self.title_image_var.set(key)

    def replace_images(self, changes, drop=(), same=False):
        """Cambia ilustraciones [(bloque, imagen, archivo guardado)] en un solo paso de deshacer. Se apuntan en la
        revisión como ["image", bloque, archivo]. drop: bloques que quedan descartados (la mitad ya unida). same: es la
        misma ilustración retocada, no otra: conserva su descripción."""
        rows = self.rows()
        item = self.tree.selection()[0] if self.tree.selection() else None
        self.remember({"blocks": self.book.blocks, "candidates": self.book.candidates, "rows": dict(rows),
                             "edits": len(self.edits), "item": item,
                             "fields": {"title_image": self.title_image_var.get()}})
        for k, data, path in changes:
            if same:
                self.keep_image_data([self.book.blocks[old].image for old in (k, *drop)], data)
            _swap_image(self.book, k, data)
            self.edits.append(["image", k, path])
            if rows[str(k)][0] in (SPLIT, ROTATED) and not convert.is_wide(data):  # si no, el EPUB la partiría
                rows[str(k)] = [IMG] + rows[str(k)][1:]
        for k in drop:
            rows[str(k)] = [DROPPED] + rows[str(k)][1:]
        self.fill_tree(rows)
        if item and self.tree.exists(item):
            self.tree.selection_set(item)
            self.tree.see(item)
        self.update_preview()

    def image_blocks(self):
        """Ilustraciones y títulos dibujados (Witch 1): en «Ilustraciones…», aunque los títulos no son filas de imagen."""
        return [k for k, b in enumerate(self.book.blocks) if b.kind in ("image", "heading") and b.image]

    def image_name(self, n, k):
        """Nombre del archivo exportado de la ilustración número n (desde 1): «Reemplazar desde carpeta» lo busca."""
        return f"ilustracion-{n:02d}-pag-{self.book.blocks[k].page:03d}.{illustrations.image_ext(self.book.blocks[k].image)}"

    def image_title(self, n, k):
        """«Ilustración 3 · pág. 12 · Capítulo 2: …», y «(descartada)» si no va al EPUB."""
        start = self.section_bounds(k)[0]
        chapter = (self.tree.set(str(start), "title") if start in self.section_heads() and self.tree.exists(str(start))
                   else "Inicio del libro")
        dropped = self.tree.exists(str(k)) and self.tree.set(str(k), "inc") == DROPPED
        if self.book.blocks[k].kind == "heading":
            return f"Ilustración {n} · pág. {self.book.blocks[k].page} · título de «{chapter}»"
        return f"Ilustración {n} · pág. {self.book.blocks[k].page} · {chapter}" + (" (descartada)" if dropped else "")

    def confirm_image(self, k, new, batch=False, parent=None):
        """Antes y después de cambiar la ilustración del bloque k: "replace", "skip" (solo en lote) o None si se
        cancela. Nada cambia hasta pulsar Reemplazar. parent: la ventana desde la que se pide (el editor)."""
        n = self.image_blocks().index(k) + 1
        win, column = self.dialog("Reemplazar ilustración", modal=True, parent=parent)
        column.addWidget(_label(self.image_title(n, k), "title"))
        sides = []
        for caption, data in (("Antes", self.book.blocks[k].image), ("Después", new)):
            picture = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
            pixmap = QPixmap()
            pixmap.loadFromData(data)
            picture.setPixmap(pixmap.scaled(380, 470, Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation))
            picture.setMinimumSize(380, 470)
            side = QVBoxLayout()
            side.addWidget(_label(caption, "title"), 0, Qt.AlignmentFlag.AlignHCenter)
            side.addWidget(picture, 1)
            side.addWidget(_label(illustrations.image_info(data), "muted"), 0, Qt.AlignmentFlag.AlignHCenter)
            sides.append(side)
        column.addLayout(_row(*sides, spacing=16))
        answer = {"value": None}

        def choose(value):
            answer["value"] = value
            win.accept()

        buttons = [1, _button("Reemplazar", lambda: choose("replace"), "primary")]
        if batch:
            buttons.append(_button("Saltar esta", lambda: choose("skip")))
        buttons.append(_button("Cancelar", win.reject))
        column.addLayout(_row(*buttons))
        self.image_compare = win
        win.exec()
        return answer["value"]

    def export_images(self, ks, folder):
        """Guarda las ilustraciones ks en folder tal como salieron del PDF (sin reducir). Devuelve cuántas."""
        order = self.image_blocks()
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        for k in ks:
            (folder / self.image_name(order.index(k) + 1, k)).write_bytes(self.book.blocks[k].image)
        return len(ks)

    def replace_from_folder(self, folder, parent=None):
        """Empareja los archivos de folder con las ilustraciones por el nombre de la exportación (con cualquier
        extensión de imagen) y, para cada uno que cambió, pregunta con el antes y el después. Lo aceptado se
        aplica de una vez. Devuelve (reemplazadas, saltadas) o None si se canceló."""
        files = {f.stem.lower(): f for f in Path(folder).iterdir()
                 if f.is_file() and f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")}
        changes, skipped, found = [], 0, 0
        for n, k in enumerate(self.image_blocks(), 1):
            match = files.get(Path(self.image_name(n, k)).stem)
            if match is None or match.read_bytes() == self.book.blocks[k].image:  # igual que la exportada: sin cambio
                continue
            found += 1
            try:
                data = convert.load_picture(match)
            except ValueError:
                continue
            answer = self.confirm_image(k, data, batch=True)
            if answer is None:
                return None
            if answer == "replace":
                changes.append((k, data, _store_image(match)))
            else:
                skipped += 1
        if changes:
            self.replace_images(changes)
        return len(changes), skipped, found

    def dropped_images(self):
        """Bloques de las imágenes del original que están en la lista como «Descartada»: ni en el libro ni perdidas."""
        return [int(i) for i in self.tree.get_children() if self.tree.set(i, "inc") == DROPPED]

    def show_dropped(self):
        """Elige en la lista la siguiente a la elegida, o la primera: se ve su página del original y con la tecla I vuelve al
        libro."""
        rows, now = self.dropped_images(), self.tree.selection()
        if rows:
            after = [k for k in rows if now and now[0].isdigit() and k > int(now[0])]
            row = str((after or rows)[0])
            self.tree.selection_set(row)
            self.tree.see(row)
            self.tree.setFocus()

    def images_dialog(self):
        """Herramientas → «Ilustraciones…»: todas las del libro con su miniatura, para exportarlas (una o todas),
        cambiarlas (una, o las de una carpeta con los nombres de la exportación) viendo antes y después y describirlas
        (el texto que lee un lector de pantalla)."""
        illustrations.show(self)

    def upscale_target(self):
        """Lado mayor al que se mejoran las ilustraciones: el de «Tamaño de las imágenes» si se reducen; si no, el de
        una tablet. Más grande no se vería mejor en el lector y el EPUB pesaría más."""
        return int(self.shrink_size_var.get() or convert.SHRINK) if self.shrink_var.get() else upscale.DEFAULT_TARGET

    def small_images(self, ks):
        """Las ilustraciones de ks que no llegan al tamaño del perfil: las que Real-ESRGAN puede mejorar."""
        target = self.upscale_target()
        return [k for k in ks if upscale.scale_for(*illustrations.image_size(self.book.blocks[k].image), target)]

    def improve_images(self, ks, parent=None, then=None):
        """«Mejorar»: Real-ESRGAN agranda y limpia las ilustraciones ks en el proceso de trabajo; luego, cada una con
        su antes y después, y lo aceptado de una vez (un Ctrl+Z). Se descarga una vez si el usuario quiere.
        then(cambiadas): al acabar."""
        home = sidefiles.SETTINGS.parent
        parent = _alive_or_none(parent)  # tras la descarga, el diálogo pudo cerrarse
        if not upscale.installed(home):
            if messagebox.askyesno("Mejorar ilustraciones", "Para mejorar ilustraciones hay que descargar Real-ESRGAN "
                                   f"una vez (unos {upscale.ESR_SIZE}, de GitHub). Funciona con la tarjeta gráfica del "
                                   "equipo. ¿Descargarlo ahora?", parent=parent):
                self.run(upscale.download, (str(home),), lambda _: self.improve_images(ks, parent, then), report=True,
                         busy="Descargando Real-ESRGAN…", parent=parent)
            return
        images = {k: self.book.blocks[k].image for k in ks}

        def done(answer):
            results, failed = answer
            changes = self.offer_images(results, images, parent, ("ilustración mejorada", "ilustraciones mejoradas"))
            if then:
                then(len(changes))
            failed = [(k, why) for k, why in failed if self.same_image(k, images[k])]
            if failed and messagebox.askyesno(
                    "Mejorar ilustraciones", self.not_improved(failed, len(ks)), parent=_alive_or_none(parent)):
                self.improve_images([k for k, _ in failed], parent, then)

        self.run(upscale.upscale_many, (str(home), list(images.items()), self.upscale_target()), done, report=True,
                 busy="Mejorando ilustraciones…", parent=parent)

    def not_improved(self, failed, total):
        """El aviso de «Mejorar» con las ilustraciones [(bloque, porqué)] que se quedaron como estaban."""
        order, reasons = self.image_blocks(), {}
        for k, why in failed:
            reasons.setdefault(why, []).append(f"{order.index(k) + 1} (página {self.book.blocks[k].page})")
        lines = [f"Ilustraci{'ón' if len(names) == 1 else 'ones'} {', '.join(names[:8])}{'…' if len(names) > 8 else ''}: {why}"
                 for why, names in reasons.items()]
        return (f"{len(failed)} de {convert.counted(total, 'ilustración', 'ilustraciones')} sin mejorar"
                + (". Las demás no se pierden" if len(failed) < total else "") + ".\n\n" + "\n".join(lines)
                + "\n\n¿Volver a intentarlo solo con lo que falta?")

    def offer_images(self, results, images, parent, names):
        """Cada resultado [(bloque, imagen)] de un trabajo con su antes y después; lo aceptado, de una vez (un
        Ctrl+Z). images: las de antes. names: (singular, plural) para contarlas. Devuelve los cambios hechos."""
        changes, owner = [], _alive_or_none(parent)  # «Ilustraciones» cerrado mientras trabajaba: RuntimeError
        for k, data in results:
            if not self.same_image(k, images[k]):
                continue
            answer = self.confirm_image(k, data, batch=len(results) > 1, parent=owner)
            if answer is None:
                break
            if answer == "replace":
                changes.append((k, data, _store_bytes(data, "." + illustrations.image_ext(data))))
        if changes:
            self.replace_images(changes, same=True)
            self.status.setText(f"{convert.counted(len(changes), *names)} · Ctrl+Z para deshacer")
        return changes

    def same_image(self, k, data):
        """La ilustración del bloque k sigue siendo data: mientras se trabajaba con ella, el libro pudo cambiar."""
        return k < len(self.book.blocks) and self.book.blocks[k].image == data

    def clean_images(self, ks, parent=None, then=None, descreen=False):
        """«Limpiar ilustración B&N»: papel blanco y trazo negro, sin lo que se transparenta del dorso; con descreen,
        además, la trama suavizada. Siempre desde la imagen original (art_recipes): limpiar otra vez no degrada.
        Con su antes y después y un Ctrl+Z. then(cambiadas): al acabar; None si ya estaba así. False si no pudo
        empezar."""
        images, items, notes = {k: self.book.blocks[k].image for k in ks}, [], {}
        for k, data in images.items():
            saved = self.art_recipes.get(convert.image_key(data), {})
            source, recipe = saved.get("source", ""), saved.get("recipe", [])
            try:
                original = Path(source).read_bytes() if source and _stored_image(source) else b""
            except OSError:
                original = b""
            if not original:  # sin limpiar aún, o su original ya no está: se parte de la de ahora
                original, recipe = data, []
                source = _store_bytes(data, "." + illustrations.image_ext(data))
            recipe = [step for step in recipe if step[0] != "clean_bw"] + [["clean_bw", {"descreen": descreen}]]
            items.append((k, original, recipe))
            notes[k] = {"source": str(source), "recipe": recipe}

        def done(results):
            fresh = [(k, data) for k, data in results if data != images[k]]  # un antes y después iguales no dice nada
            changes = self.offer_images(fresh, images, parent, ("ilustración limpia", "ilustraciones limpias"))
            for k, data, _ in changes:
                self.art_recipes[convert.image_key(data)] = notes[k]
            if then:
                then(len(changes) if fresh else None)

        return self.run(artwork.apply_recipes, (items,), done, report=True, busy="Limpiando ilustraciones…", parent=parent)

    def letter_image(self, k, original, recipe):
        """La ilustración k rehecha desde original con recipe, sus rótulos incluidos, en un paso de deshacer. La original se guarda, y
        con la receta se puede volver a abrir y seguir cambiando."""
        data = artwork.apply_recipe(original, recipe)
        source = _store_bytes(original, "." + illustrations.image_ext(original))
        self.replace_images([(k, data, _store_bytes(data, "." + illustrations.image_ext(data)))], same=True)
        if recipe:
            self.art_recipes[convert.image_key(data)] = {"source": str(source), "recipe": recipe}
        self.status.setText("Ilustración rotulada · Ctrl+Z para deshacer")

    def in_book(self, k):
        """La fila de la ilustración del bloque k va al EPUB."""
        return self.tree.exists(str(k)) and self.tree.set(str(k), "inc") in (IMG, SPLIT, ROTATED)

    def spread_pair(self, k):
        """(primera, segunda, orden japonés) si la ilustración del bloque k y la de al lado son las dos mitades de
        una lámina doble; None si no."""
        for first in (k, k - 1):
            if first >= 0 and first + 1 < len(self.book.blocks) and self.in_book(first) and self.in_book(first + 1):
                found = artwork.detect_split_spreads(self.book.blocks[first:first + 2])
                if found:
                    return first, first + 1, found[0].rtl
        return None

    def confirm_join(self, first, second, options, rtl, parent=None):
        """La lámina de options ({orden japonés: imagen}) que elige el usuario viéndola, o None si cancela."""
        order = self.image_blocks()
        title = f"Ilustraciones {order.index(first) + 1} y {order.index(second) + 1}"
        return illustrations.ask_join(self, title, options, rtl, parent=parent)

    def join_images(self, first, second, rtl=True, parent=None, then=None):
        """«Unir lámina doble»: la ilustración first pasa a ser las dos juntas y second queda descartada, en un solo
        paso de deshacer. then(): si se unió. False si no pudo empezar."""
        halves = self.book.blocks[first].image, self.book.blocks[second].image

        def done(options):
            if not (self.same_image(first, halves[0]) and self.same_image(second, halves[1])):
                return
            data = self.confirm_join(first, second, options, rtl, parent=_alive_or_none(parent))
            if data is None:
                return
            self.replace_images([(first, data, _store_bytes(data, "." + illustrations.image_ext(data)))], drop=(second,),
                                same=True)
            self.status.setText("Lámina doble unida · Ctrl+Z para deshacer")
            if then:
                then()

        return self.run(artwork.stitch_orders, halves, done, busy="Uniendo la lámina…", parent=parent)

    def weight_parts(self):
        """(portada, {bloque: imagen}, peso de lo demás) del EPUB que saldría ahora, para calcular su peso sin
        escribirlo. Cuenta también las de las secciones quitadas: el cálculo queda, si acaso, por arriba."""
        images = {str(k): b.image for k, b in enumerate(self.book.blocks)
                  if b.kind == "image" and b.image and self.in_book(k)}
        options = self.write_options()
        fonts = 4 * bool(options["font"]) + bool(options["heading_font"])
        rest = artwork.text_overhead(sum(len(b.html) for b in self.book.blocks), fonts)
        if self.book.origin and not self.epub_rebuilt() and Path(self.book.origin).is_file():  # su texto, su CSS y sus fuentes se copian
            with zipfile.ZipFile(self.book.origin) as z:
                rest = sum(i.compress_size + 200 for i in z.infolist()
                           if not i.filename.lower().endswith((".jpg", ".jpeg", ".png")))
        return self.book.cover, images, rest

    def optimize_weight(self, parent=None):
        """«Optimizar peso del libro…»: un tope para el EPUB, con el ahorro calculado antes de aplicarlo."""
        if self.book and not self.raise_tool("weight_window"):
            illustrations.show_weight(self, parent)

    def set_size_budget(self, megabytes):
        """Pone el tope de peso (0, sin límite) como opción del libro; las ilustraciones no se tocan. Un Ctrl+Z."""
        self.remember({"blocks": self.book.blocks, "candidates": self.book.candidates, "rows": self.rows(),
                       "edits": len(self.edits), "item": self.tree.selection()[0] if self.tree.selection() else None,
                       "fields": {"size_budget": self.size_budget_var.get()}})
        self.size_budget_var.set(megabytes)
        self.status.setText((f"El EPUB pesará {megabytes} MB como mucho" if megabytes else "EPUB sin límite de peso")
                            + " · Ctrl+Z para deshacer")

    def describe(self, k, parent=None):
        """Pide la descripción de la ilustración del bloque k (por su imagen: sigue con ella aunque cambie de sitio).
        Devuelve el texto nuevo ("" sin descripción) o None si se canceló."""
        key = convert.image_key(self.book.blocks[k].image)
        text = _ask_line(parent or self.root, "Describir ilustración", "Qué se ve, en una frase: lo lee en voz alta el "
                         "lector de pantalla de quien no la ve.\nVacía: sin descripción (el lector de pantalla la salta).",
                         self.alts.get(key, ""))
        if text is None:
            return None
        if text.strip():
            self.alts[key] = text.strip()
        else:
            self.alts.pop(key, None)
        self.autosave()
        self.status.setText("Descripción guardada" if text.strip() else "Sin descripción propia")
        return text.strip()

    def set_cover(self, choice):
        """Cambia la portada (ver _cover_image; una ilustración, también por su sitio en el libro). Se apunta su
        image_key: con su sitio, un párrafo añadido delante la cambiaba por otra lámina o dejaba el libro sin portada."""
        kind, value = choice
        if kind == "image":
            block = cover_block(value, self.book.blocks, self.pristine[0])
            # si se quitó del texto, su sitio en el análisis
            blocks = next(blocks for blocks in (self.book.blocks, self.pristine[0]) if any(b is block for b in blocks))
            value = convert.image_key(block.image)
            self.cover_from = self.original_page(next(k for k, b in enumerate(blocks) if b is block), blocks) + 1
        self.book.cover = _cover_image(self.pdf_doc, (kind, value), self.book, self.pristine[0])
        self.cover_choice = [kind, value]
        self.autosave()
        labels = {"page": lambda: f"Portada: página {value + 1}", "image": lambda: f"Portada: ilustración de la "
                  f"página {self.cover_from}", "file": lambda: f"Portada: {Path(value).name}",
                  "text": lambda: f"Portada: con título ({value})" if value else "Portada: con título"}
        self.cover_label.setText(labels[kind]())
        if self.tree.exists(COVER):
            self.tree.set(COVER, "page", self.cover_cell())
        self.update_cover()
        self.update_preview()

    def restore_cover(self, choice):
        """Pone la portada que eligió la revisión. Si ya no existe (el archivo se borró), queda la del libro, y
        cover_lost lo cuenta en la línea de estado."""
        self.cover_lost = False
        if not choice:
            return
        try:
            self.set_cover(choice)
        except Exception as error:  # MuPDF falla con clases propias
            LOG.warning("Portada elegida: %s", error)
            self.cover_lost = True
            if choice[0] == "file":  # la carpeta puede volver (un USB, OneDrive): la revisión no olvida la elección
                self.cover_choice = list(choice)

    def cover_from_page(self):
        if self.book and self.pdf_doc:
            self.set_cover(("page", self.pdf_page))

    def cover_from_file(self):
        if not self.book:
            return
        path = filedialog.askopenfilename(filetypes=[("Imagen", "*.jpg *.jpeg *.png *.webp")])
        if path:
            try:
                self.set_cover(("file", path))
            except ValueError as e:
                messagebox.showerror("Error", str(e))

    def illustration_grid(self, chosen):
        """Miniaturas de las ilustraciones del libro; un clic llama a chosen(su image_key: el libro puede cambiar con la
        ventana abierta)."""
        grid = QListWidget()
        grid.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)  # sin hueco al final
        grid.setViewMode(QListWidget.ViewMode.IconMode)
        grid.setIconSize(QPixmap(130, 130).size())
        grid.setGridSize(QPixmap(150, 160).size())
        grid.setResizeMode(QListWidget.ResizeMode.Adjust)
        grid.setMovement(QListWidget.Movement.Static)
        grid.setMinimumSize(780, 440)
        images = [k for k, b in enumerate(self.book.blocks) if b.kind == "image" and b.image]
        for k in images:
            data = self.book.blocks[k].image
            image = qtk.scaled_jpeg(data, 130, 130) or QImage.fromData(data)  # reducida al descodificar: enteras, 3 s
            if image.isNull():  # imagen dañada: no se puede elegir
                continue
            image = image.scaled(130, 130, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            item = QListWidgetItem(QIcon(QPixmap.fromImage(image)), f"página {self.book.blocks[k].page}")
            item.setData(Qt.ItemDataRole.UserRole, convert.image_key(data))
            grid.addItem(item)
        if not images:
            grid.addItem("Este libro no tiene ilustraciones")
        grid.itemClicked.connect(lambda item: item.data(Qt.ItemDataRole.UserRole) is not None
                                 and chosen(item.data(Qt.ItemDataRole.UserRole)))
        return grid

    def crop_cover_2_3(self, focus="top"):
        """Recorta la portada actual a proporción estándar 2:3 (sin estirar)."""
        if not (self.book and self.book.cover):
            messagebox.showinfo("Portada", "El libro aún no tiene portada que recortar.")
            return
        cropped = convert.crop_cover_2_3(self.book.cover, focus=focus)
        stored = _store_bytes(cropped, ".jpg")
        self.set_cover(("file", stored))
        self.status.setText("Portada recortada a proporción 2:3")

    def choose_cover(self):
        """Portada: miniaturas de las ilustraciones para elegir con un clic, página del PDF, archivo,
        recorte 2:3 o portada tipográfica con estilo."""
        if not self.book or self.raise_tool("cover_window"):
            return
        win, column = self.dialog("Elegir portada")
        grid = self.illustration_grid(lambda key: (self.set_cover(("image", key)), win.close()))
        column.addWidget(grid, 1)
        style_menu = QMenu(win)
        for style_name in convert.COVER_STYLES:
            val = "" if style_name == "Clásico" else style_name
            style_menu.addAction(style_name, lambda v=val: (self.set_cover(("text", v)), win.close()))
        crop_btn = _button("Recortar actual a 2:3", lambda: (win.close(), self.crop_cover_2_3()))
        crop_btn.setEnabled(bool(self.book.cover))
        column.addLayout(_row(_button(f"Página mostrada del original ({self.pdf_page + 1})",
                                      lambda: (self.cover_from_page(), win.close())),
                              _button("Imagen de un archivo…", lambda: (win.close(), self.cover_from_file())),
                              crop_btn, _menu_button("Portada con título", style_menu), 1,
                              _button("Cancelar", win.close)))
        win.show()
        self.cover_window = win, grid
