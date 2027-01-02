"""Acciones de las ilustraciones desde ambas hojas."""

import hashlib
import posixpath
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import pymupdf
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QTransform
from PySide6.QtWidgets import QApplication

from lnc.editor import editor
from lnc.motor import convert, faithful
from lnc.qt import qtk
from lnc.qt.qtk import filedialog
from lnc.util import sidefiles
from lnc.ventana import illustrations

from .settings import COVER


def picture_key(data, ink=None):
    """Clave de una lámina en picture_memo (de la ventana): su contenido y, si es un adorno, el color del texto."""
    return hash(data), len(data), ink


def warm_pictures(memo, images):
    """En un hilo al abrir el libro: las láminas JPEG ya reducidas para la hoja. La primera vez que se abría un
    capítulo con láminas a color, leerlas paraba la ventana hasta 2,4 s. Solo JPEG: MuPDF no admite dos hilos."""
    for data in images:
        key = picture_key(data)
        if key not in memo and len(memo) < 300:
            image = qtk.scaled_jpeg(data, 1260, 3 * editor.THUMB)
            if image is not None:
                memo[key] = image


@dataclass
class _PictureStep:
    """El paso de Qt recuerda el tamaño. La revisión del libro guarda la imagen completa."""
    end: int
    index: int
    before: bytes
    after: bytes
    path: str
    change: dict
    same: bool
    applied: bool = True


class PictureActionsMixin:
    def picture_menu(self, menu, k, on_web=False):
        """La hoja web sincroniza el capítulo antes de actuar sobre la ilustración."""
        for label, fn in (("Cambiar ilustración…", self.change_picture),
                          ("Texto alternativo…", self.describe_picture),
                          ("Girar 90°", partial(self.transform_picture, rotate=True)),
                          ("Recortar…", self.crop_picture),
                          ("Recortar bordes blancos", partial(self.transform_picture, rotate=False)),
                          ("Exportar…", self.export_picture)):
            action = partial(fn, k)
            item = menu.addAction(label, partial(self.on_sheet, action) if on_web else action)
            if fn == self.change_picture:
                item.setToolTip("Para moverla, córtala (Ctrl+X) y pégala donde vaya")
        menu.addSeparator()

    def refresh_illustration(self, k, *, restoring=False, same=True):
        """La marca de la hoja conserva el número, así que hay que renovar la imagen en cada vista."""
        pictures = self.pictures(k, k + 1)
        if k in pictures:
            changed = self.sheet.refresh_picture(k, pictures[k], restoring=restoring)
            for page in self.pages.values():
                doc = page["doc"]
                if doc in changed and self.app.history and self.app.edits and self.app.edits[-1][:2] == ["image", k]:
                    change = self.app.history[-1]
                    step = _PictureStep(doc.availableUndoSteps(), k, change["blocks"][k].image,
                                        self.app.book.blocks[k].image, self.app.edits[-1][2], change, same)
                    page.setdefault("picture_steps", []).append(step)
        self.drawn = None
        self.draw_source()
        if self.web is not None:
            self.web_rev = None
            if self.web_tab() and not self.web_on:
                self.refresh_web()
        self.files_written = False
        self.draw_web()

    def restore_picture_step(self, before, after):
        """Solo al cruzar el paso de la imagen, nunca al recorrer versiones para guardar el historial."""
        for step in self.pages.get(self.current, {}).get("picture_steps", ()):
            if not min(before, after) < step.end <= max(before, after):
                continue
            k = step.index
            step.applied = after > before
            if not step.applied and self.app.history and self.app.history[-1] is step.change:
                self.app.undo()
            else:
                # Si se editó otro capítulo después, deshacer solo esta imagen, sin tocar aquel cambio.
                data = step.after if step.applied else step.before
                path = step.path if step.applied else sidefiles.store_image(data, "." + illustrations.image_ext(data))
                self.app.replace_images([(k, data, path)], same=step.same)
                if step.applied:
                    step.change = self.app.history[-1]
            self.refresh_illustration(k, restoring=True)

    def picture_history(self, page):
        """Para la revisión, las versiones distintas de la actual llevan archivo propio, como las imágenes pegadas."""
        steps = page.get("picture_steps")
        if not steps:
            return self.sheet.dumped
        # Escribir antes de recorrer el historial: si falla el disco la hoja sigue en el paso actual.
        files = {}
        for step in steps:
            for data in (step.before, step.after):
                if data != self.app.book.blocks[step.index].image and data not in files:
                    files[data] = Path(sidefiles.store_image(data, ".jpg", editor.objects.IMAGES)).name

        def dump(doc):
            text = self.sheet.dumped(doc)
            at = doc.availableUndoSteps()
            images = {}
            for step in steps:
                if step.end <= at:
                    images[step.index] = step.after
                else:
                    images.setdefault(step.index, step.before)
            old = {k: files[data] for k, data in images.items() if data != self.app.book.blocks[k].image}
            if not old:
                return text
            lines = text.split("\n\n")
            for i, line in enumerate(lines):
                if "[Ilustración " in line:
                    _, token, _ = convert.split_image_token(line)
                    if token and (name := old.get(int(token[2]))):
                        lines[i] = line.replace(token[0], f"[Imagen {name}]")
            return "\n\n".join(lines)
        return dump

    def version_web_pictures(self, files, objects):
        """La URL cambia con la imagen para que Chromium descarte su copia anterior."""
        for mark, (path, data) in objects.items():
            if path and mark.startswith("[Ilustración "):
                stem, suffix = posixpath.splitext(path)
                version = f"{stem}-{convert.image_key(data)}{suffix}"
                files[version] = data
                objects[mark] = version, data

    def transform_picture(self, k, *, rotate):
        """Guarda el resultado en la revisión y en el historial de la hoja."""
        original = self.app.book.blocks[k].image
        image = QImage.fromData(original)
        suffix = ".jpg"
        if rotate and image.hasAlphaChannel():  # _spread la pasa a JPEG: la transparencia salía negra o blanca
            data, suffix = self.rotated_png(image), ".png"
        elif rotate:
            data = convert._spread(original, "rotate")[0]
        else:
            data = convert._trim(original)
            suffix = "." + illustrations.image_ext(data)
        if not rotate and data == original:
            self.tell("No hay bordes blancos que recortar")
            QApplication.beep()
            return
        self.app.replace_images([(k, data, sidefiles.store_image(data, suffix))], same=True)
        self.refresh_illustration(k)
        done = "Ilustración girada" if rotate else "Ilustración recortada"
        self.tell(f"{done} · Ctrl+Z para deshacer")

    def crop_picture(self, k):
        """«Recortar…»: la parte de la ilustración que elige el usuario (App.crop_image), ya en la hoja."""
        if self.app.crop_image(k, self.win):
            self.refresh_illustration(k)
            self.tell("Ilustración recortada · Ctrl+Z para deshacer")

    @staticmethod
    def rotated_png(image):
        """image girada 90° a la derecha, en PNG con su transparencia."""
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.transformed(QTransform().rotate(90)).save(buffer, "PNG")
        return bytes(buffer.data())

    def describe_picture(self, k):
        if self.app.describe(k, self.win) is not None:
            self.files_written = False
            self.draw_web()

    def export_picture(self, k):
        data = self.app.book.blocks[k].image
        suffix = "." + illustrations.image_ext(data)
        chosen = filedialog.asksaveasfilename(initialfile=f"ilustracion-{k}{suffix}",
                                              filetypes=illustrations.IMAGE_TYPES, parent=self.win)
        if not chosen:
            return
        target = chosen if Path(chosen).suffix else chosen + suffix
        if qtk.confirm_name(chosen, target, self.win):
            Path(target).write_bytes(data)
            self.tell(f"Ilustración exportada en {target}")

    def small_picture(self, data, ink=None):
        """Una lámina reducida para la hoja; ink: un adorno, teñido del color del texto. None si MuPDF no la lee."""
        # Ya leídas y reducidas, de una vez a otra del editor (registro.log: abrir un capítulo con láminas a color
        # congelaba la ventana 1,6 s leyéndolas enteras cada vez, para verlas de 160 px de alto)
        memo = self.app.__dict__.setdefault("picture_memo", {})
        key = picture_key(data, ink)
        image = memo.get(key)  # el hilo de warm_pictures también escribe aquí
        if image is None:
            image = qtk.scaled_jpeg(data, 1260, 3 * editor.THUMB) if ink is None else None
            try:
                # el adorno transparente, del color del texto: un símbolo más, no una foto con fondo blanco
                image = image or qtk.qimage(pymupdf.Pixmap(data), ink)
            except Exception:
                return None
            if image.height() > 3 * editor.THUMB or image.width() > 1260:  # 3 veces lo que se ve: nítida
                image = image.scaled(1260, 3 * editor.THUMB, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
            if len(memo) > 300:
                memo.clear()
            memo[key] = image
        return image

    def cover_name(self):
        """Nombre de [Imagen …] de la portada en la hoja «Portada»: el de su contenido, como las imágenes nuevas."""
        return hashlib.sha1(self.app.book.cover).hexdigest()[:16] + ".jpg"

    def pictures(self, start, end):
        """Miniaturas de las ilustraciones y adornos de la sección, y el texto de los separadores escritos."""
        found = {}
        if (start, end) == COVER:  # «Portada»: la imagen de la portada, del alto de una página de la hoja
            image = QImage.fromData(self.app.book.cover)
            found[self.cover_name()] = image.scaledToHeight(min(image.height(), 3 * editor.THUMB),
                                                            Qt.TransformationMode.SmoothTransformation)
        sep_ink = convert.separator_color_value(self.app.separator_color_var.get()) or self.colors["ink"]
        for k in range(start, end):
            block = self.app.book.blocks[k]
            if block.kind in ("image", "break") and block.image:
                image = self.small_picture(block.image, sep_ink if block.kind == "break" else None)
                if image is None:
                    continue  # imagen que MuPDF no lee: queda su marca
                found[k] = image
            elif block.kind == "break":
                found[k] = convert._plain(block).strip() or "❖"  # «<b>※ ・ ※</b>» de un EPUB: sin etiquetas
            elif self.app.book.origin and convert.is_raw_table(block) and "<img" in block.html:
                small = {src: self.small_picture(data) for src, data in faithful.table_pictures(self.app.book, block).items()}
                found |= {src: image for src, image in small.items() if image is not None}
            elif block.kind == "heading" and block.image:  # título dibujado: con el texto de ahora (traducido)
                found[f"título {k}"] = QImage.fromData(convert.title_picture(block.image, convert._plain(block)))
        return found
