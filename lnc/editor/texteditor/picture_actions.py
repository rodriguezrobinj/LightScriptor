"""Acciones de las ilustraciones desde ambas hojas."""

import hashlib
import posixpath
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

    def refresh_illustration(self, k):
        """La marca de la hoja conserva el número, así que hay que renovar la imagen en cada vista."""
        pictures = self.pictures(k, k + 1)
        if k in pictures:
            self.sheet.refresh_picture(k, pictures[k])
        self.drawn = None
        self.draw_source()
        if self.web is not None:
            self.web_rev = None
            if self.web_tab() and not self.web_on:
                self.refresh_web()
        self.files_written = False
        self.draw_web()

    def version_web_pictures(self, files, objects):
        """La URL cambia con la imagen para que Chromium descarte su copia anterior."""
        for mark, (path, data) in objects.items():
            if path and mark.startswith("[Ilustración "):
                stem, suffix = posixpath.splitext(path)
                version = f"{stem}-{convert.image_key(data)}{suffix}"
                files[version] = data
                objects[mark] = version, data

    def transform_picture(self, k, *, rotate):
        """Guarda el resultado con la revisión para deshacerlo desde la ventana principal."""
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
        self.app.replace_images([(k, data, sidefiles.store_image(data, suffix))])
        alt = self.app.alts.get(convert.image_key(original))
        if alt:
            self.app.alts.setdefault(convert.image_key(data), alt)  # conserva también el texto al deshacer
        self.refresh_illustration(k)
        done = "Ilustración girada" if rotate else "Ilustración recortada"
        self.tell(f"{done} · Ctrl+Z en la ventana principal para deshacer")

    def crop_picture(self, k):
        """«Recortar…»: la parte de la ilustración que elige el usuario (App.crop_image), ya en la hoja."""
        if self.app.crop_image(k, self.win):
            self.refresh_illustration(k)
            self.tell("Ilustración recortada · Ctrl+Z en la ventana principal para deshacer")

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
