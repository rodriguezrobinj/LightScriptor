"""Imágenes y otros objetos de la hoja."""

import base64
import binascii
import html
from pathlib import Path

from PySide6.QtCore import QBuffer, Qt, QUrl
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QTextCharFormat, QTextDocument, QTextImageFormat

from lnc.motor import convert
from lnc.util import sidefiles

from .formats import (
    BREAK_TAG,
    ICON,
    LINE_BREAK,
    OBJECT,
    STACK,
    STACK_SEP,
    THUMB,
    VOID,
    VOID_CHAR,
    _attr,
    look_format,
    parse_inline,
    visual,
)


CELL_ROOM = 440  # px de una tabla a todo el ancho de la hoja para las imágenes de sus celdas
IMAGES = None  # carpeta de las imágenes nuevas ([Imagen nombre]); TextEditor pone la del programa (app.IMAGES)
PICTURE_FILES = (".jpg", ".jpeg", ".png", ".webp")  # archivos copiados en el Explorador que se pegan como imagen


def _symbol(text, color, height=28, width=420):
    """Imagen con el texto de un separador ("* * *", "☆"): en la hoja va como un objeto que no se edita."""
    text = " ".join(text.splitlines()).strip() or text
    font = QFont("Segoe UI", 14)
    # «◇» × 42 (Oukoku 4): letra menor hasta caber; la imagen encogida perdía los trazos finos
    while QFontMetrics(font).horizontalAdvance(text) + 8 > width and font.pointSizeF() > 4:
        font.setPointSizeF(font.pointSizeF() - 0.5)
    metrics = QFontMetrics(font)
    image = QImage(max(metrics.horizontalAdvance(text) + 8, 16), height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setFont(font)
    painter.setPen(QColor(color))
    painter.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, text)
    painter.end()
    return image


def _object_size(picture, justify=False):
    """(ancho, alto) en px de la miniatura de una imagen en la hoja (justificada: todo el ancho de la hoja)."""
    w, h = max(picture.width(), 1), max(picture.height(), 1)
    scale = (420 / w) if justify else min(1.0, THUMB / h, 420 / w)
    return picture.width() * scale, picture.height() * scale


def _insert_object(cursor, kind, n, pictures, color, justify=False):
    """[Ilustración N] / [Separador N] / [Imagen nombre]: su imagen (o el texto del separador, o la marca si falta)
    como objeto."""
    if kind in ("Imagen", "Separador") and isinstance(n, str) and n not in pictures and IMAGES:  # borrador de otra sesión: la imagen está en su archivo
        pictures[n] = QImage(str(Path(IMAGES) / n))
    picture = pictures.get(n)
    if not isinstance(picture, QImage) or picture.isNull():
        picture = _symbol(picture if isinstance(picture, str) and picture else f"[{kind} {n}]", color)
    name = f"bloque:{n}"
    cursor.document().addResource(QTextDocument.ResourceType.ImageResource, QUrl(name), picture)
    f = QTextImageFormat()
    f.setName(name)
    width, height = _object_size(picture, justify and kind in ("Ilustración", "Imagen"))
    f.setWidth(width)
    f.setHeight(height)
    f.setProperty(OBJECT, f"{kind} {n}")
    cursor.insertImage(f)


def _insert_title(cursor, picture, text, k):
    """El dibujo de un título como objeto del ancho de la hoja; ICON guarda su texto para dump."""
    name = f"titulo:{k}"
    cursor.document().addResource(QTextDocument.ResourceType.ImageResource, QUrl(name), picture)
    f = QTextImageFormat()
    f.setName(name)
    scale = min(1.0, 420 / max(picture.width(), 1))
    f.setWidth(picture.width() * scale)
    f.setHeight(picture.height() * scale)
    f.setProperty(ICON, text)
    f.setToolTip(html.unescape(convert.TAGS.sub("", text)))
    cursor.insertImage(f)


def object_image(doc, n):
    """Imagen de la ilustración o separador n (número o nombre) en la hoja doc: su recurso (_insert_object) o, si
    no llegó a cargarse (un borrador sin ella), la de Sheet.pictures, que queda como recurso. None si no hay."""
    url = QUrl(f"bloque:{n}")
    image = doc.resource(QTextDocument.ResourceType.ImageResource, url)
    if isinstance(image, QImage) and not image.isNull():
        return image
    sheet = doc.parent()
    pictures = getattr(sheet, "pictures", {})
    picture = pictures.get(int(n) if str(n).isdigit() else n)
    if picture is None and not str(n).isdigit() and IMAGES:  # imagen nueva de otra sesión: en su archivo
        picture = QImage(str(Path(IMAGES) / str(n)))
    if isinstance(picture, str) and picture:  # separador escrito: su texto, como en la hoja
        picture = _symbol(picture, getattr(sheet, "separator_color", "") or getattr(sheet, "color", "#888888"))
    if not isinstance(picture, QImage) or picture.isNull():
        return None
    doc.addResource(QTextDocument.ResourceType.ImageResource, url, picture)
    return picture


class PictureMixin:
    """Guarda imágenes y reconoce las del portapapeles."""

    def store_picture(self, data):
        """Guarda la imagen en IMAGES con el nombre de su contenido; devuelve el nombre de [Imagen nombre]."""
        name = Path(sidefiles.store_image(data, ".jpg", IMAGES)).name
        self.pictures[name] = QImage.fromData(data)
        return name

    def adopt(self, line):
        """[Ilustración k] o [Separador k] dibujado de otro capítulo (cortado allí, pegado aquí): su imagen como
        [Imagen nombre] o [Separador nombre]. Al aceptar, edit_section solo recupera los de su capítulo, y este se
        quedaba como un párrafo con ese texto."""
        img_align, img_tok, _ = convert.split_image_token(line)
        m = img_tok or convert.TOKEN.fullmatch(line)
        if not m or not self.foreign:
            return line
        found = self.foreign(int(m.group(2)))
        if not found:
            return line
        kind, data = found
        prefix = convert.IMAGE_ALIGNS.get(img_align, "") if kind != "break" else ""
        return f"{prefix}[{'Separador' if kind == 'break' else 'Imagen'} {self.store_picture(data)}]"

    @staticmethod
    def pasted_pictures(source):
        """Imágenes (JPEG) de lo pegado: archivos de imagen copiados en el Explorador, o una imagen (captura, «Copiar
        imagen» del navegador) si no trae texto. [] si no hay o no se pueden leer."""
        files = [url.toLocalFile() for url in source.urls() if url.isLocalFile()] if source.hasUrls() else []
        try:
            if files and all(f.lower().endswith(PICTURE_FILES) for f in files):
                return [convert.load_cover(f) for f in files]
            if source.hasImage():
                buffer = QBuffer()
                buffer.open(QBuffer.OpenModeFlag.WriteOnly)
                QImage(source.imageData()).save(buffer, "PNG")  # PNG siempre está en Qt; JPEG lo hace MuPDF
                return [convert.to_jpeg(bytes(buffer.data()))]
        except ValueError:
            pass
        return []


def _insert_marked(cursor, text, color="#888888", para=None, pictures=None, room=CELL_ROOM):
    """Texto de una línea del editor como se ve en el libro (visual): cursiva, negrita, enlaces, furigana… y las
    etiquetas que no se ven guardadas en cada letra (STACK); los iconos (convert.ICON) como imagen de la altura de
    la letra, del color del texto como los separadores. para: aspecto del párrafo (paragraph_look). pictures: {src de
    un <img>: QImage} de los que se ven, que son los de las celdas de una tabla; room: el ancho de su celda."""
    for kind, value, stack in parse_inline(text):
        f = look_format(visual(stack, para))
        if stack:
            f.setProperty(STACK, STACK_SEP.join(stack))
        if kind == "text":
            cursor.insertText(value, f)
            continue
        if kind == "br":
            f.setProperty(BREAK_TAG, value)
            cursor.insertText(LINE_BREAK, f)
            continue
        own = (pictures or {}).get(_attr(value, "src")) if kind == "void" else None
        if own is not None:
            _insert_cell_picture(cursor, own, value, f, room)
            continue
        picture = _icon_image(value) if kind == "icon" else None
        if kind == "void" or picture is None:
            f.setProperty(VOID, value)
            cursor.insertText(VOID_CHAR, f)
            continue
        m = convert.ICON.fullmatch(value)
        marks = f
        tinted = QPainter(picture)
        tinted.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        tinted.fillRect(picture.rect(), QColor(color))
        tinted.end()
        name = f"icono:{hash(m[1])}"
        cursor.document().addResource(QTextDocument.ResourceType.ImageResource, QUrl(name), picture)
        f = QTextImageFormat()
        f.merge(marks)
        f.setName(name)
        height = QFontMetrics(cursor.document().defaultFont()).height() * 0.8
        f.setHeight(height)
        f.setWidth(picture.width() * height / max(picture.height(), 1))
        f.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignMiddle)
        f.setProperty(ICON, value)
        cursor.insertImage(f)


def _insert_cell_picture(cursor, picture, tag, f, room):
    """Una imagen de una celda, pequeña; vuelve como su etiqueta tag (ICON), igual que un icono."""
    name, image = f"celda:{_attr(tag, 'src')}", QTextImageFormat()
    cursor.document().addResource(QTextDocument.ResourceType.ImageResource, QUrl(name), picture)
    scale = min(1.0, THUMB / max(picture.height(), 1), room / max(picture.width(), 1))
    image.merge(f)
    image.setName(name)
    image.setWidth(picture.width() * scale)
    image.setHeight(picture.height() * scale)
    image.setProperty(ICON, tag)
    cursor.insertImage(image)


def _icon_image(tag):
    """Un icono inválido del libro conserva su etiqueta, aunque la hoja no pueda dibujarlo."""
    try:
        picture = QImage.fromData(base64.b64decode(convert.ICON.fullmatch(tag)[1], validate=True))
    except binascii.Error:
        return None
    return None if picture.isNull() else picture
