"""Diálogo «Ilustraciones…» y datos de imagen: oculta miniaturas, vista previa, exportación y acciones por lote."""
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFrame, QLabel, QListWidget, QListWidgetItem, QMenu,
                               QRadioButton, QSizePolicy, QSpinBox, QVBoxLayout, QWidget)
import shiboken6

from lnc.motor import artwork, convert
from lnc.qt import qtk
from lnc.qt import theme
from lnc.qt.qtk import filedialog, messagebox
from lnc.util.sidefiles import size_text
from lnc.ventana import lettering

IMAGE_TYPES = [("Imagen", "*.jpg *.jpeg *.png *.webp")]
BUSY = "Espera a que termine el trabajo en curso"
THUMB_BOX = (72, 72)  # miniatura de la lista de ilustraciones: marco cuadrado, igual para verticales y apaisadas


def image_ext(data):
    return "png" if data[:4] == b"\x89PNG" else "jpg"


def image_size(data):
    """(ancho, alto) de una imagen, de su cabecera: descodificarla entera para eso era la mitad de lo que tardaba en
    abrirse «Ilustraciones…» (Eminence 7, 21 láminas: 0,29 s)."""
    from PySide6.QtCore import QBuffer, QByteArray
    from PySide6.QtGui import QImageReader
    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    image = QImageReader(buffer).size()
    if not image.isValid():
        image = QImage.fromData(data).size()
    return image.width(), image.height()


def image_info(data):
    """«1200×1700 px · 340 KB · JPEG» de una imagen."""
    width, height = image_size(data)
    return f"{width}×{height} px · {max(1, round(len(data) / 1024))} KB · {image_ext(data).upper()}"


def _framed_thumb(data):
    """La imagen reducida y centrada en un marco transparente de THUMB_BOX: todas las filas, iguales."""
    # Ya reducida al descodificar (qtk.scaled_jpeg): entera, la otra mitad de lo que tardaba «Ilustraciones…»
    image = (qtk.scaled_jpeg(data, *THUMB_BOX) or QImage.fromData(data)).scaled(
        *THUMB_BOX, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    framed = QPixmap(*THUMB_BOX)
    framed.fill(Qt.GlobalColor.transparent)
    painter = QPainter(framed)
    painter.drawImage((THUMB_BOX[0] - image.width()) // 2, (THUMB_BOX[1] - image.height()) // 2, image)
    painter.end()
    return framed


class CropView(QWidget):
    """La ilustración entera con la parte elegida a la vista y lo demás oscurecido: se arrastra para elegirla de
    nuevo; doble clic vuelve a la imagen entera. box() da la parte en píxeles de la imagen."""
    changed = Signal()

    def __init__(self, image, parent=None):
        super().__init__(parent)
        self.image = image
        self.chosen = QRectF(0, 0, image.width(), image.height())
        self.start = None
        self.setMinimumSize(360, 420)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def frame(self):
        """(rectángulo donde se dibuja la imagen, escala) dentro del widget."""
        scale = min(self.width() / max(1, self.image.width()), self.height() / max(1, self.image.height()))
        w, h = self.image.width() * scale, self.image.height() * scale
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h), scale

    def to_image(self, pos):
        area, scale = self.frame()
        x = min(max((pos.x() - area.left()) / scale, 0), self.image.width())
        y = min(max((pos.y() - area.top()) / scale, 0), self.image.height())
        return QPointF(x, y)

    def box(self):
        r = self.chosen.normalized()
        return round(r.left()), round(r.top()), round(r.right()), round(r.bottom())

    def mousePressEvent(self, event):
        self.start = self.to_image(event.position())

    def mouseMoveEvent(self, event):
        if self.start is not None:
            self.chosen = QRectF(self.start, self.to_image(event.position())).normalized()
            self.changed.emit()
            self.update()

    def mouseReleaseEvent(self, event):
        if self.start is not None:
            self.mouseMoveEvent(event)
            if self.chosen.width() < 2 or self.chosen.height() < 2:  # un clic sin arrastrar: la imagen entera
                self.chosen = QRectF(0, 0, self.image.width(), self.image.height())
                self.changed.emit()
                self.update()
        self.start = None

    def mouseDoubleClickEvent(self, event):
        self.chosen = QRectF(0, 0, self.image.width(), self.image.height())
        self.changed.emit()
        self.update()

    def paintEvent(self, event):
        area, scale = self.frame()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(area, self.image)
        r = self.chosen.normalized()
        shown = QRectF(area.left() + r.left() * scale, area.top() + r.top() * scale, r.width() * scale,
                       r.height() * scale)
        dim = QColor(0, 0, 0, 150)
        painter.fillRect(QRectF(area.left(), area.top(), area.width(), shown.top() - area.top()), dim)
        painter.fillRect(QRectF(area.left(), shown.bottom(), area.width(), area.bottom() - shown.bottom()), dim)
        painter.fillRect(QRectF(area.left(), shown.top(), shown.left() - area.left(), shown.height()), dim)
        painter.fillRect(QRectF(shown.right(), shown.top(), area.right() - shown.right(), shown.height()), dim)
        pen = QPen(self.palette().highlight().color(), 2)
        painter.setPen(pen)
        painter.drawRect(shown.adjusted(1, 1, -1, -1))
        painter.end()


def ask_crop(owner, data, title, parent=None):
    """«Recortar…»: la ilustración data para elegir con el ratón la parte que se queda. Devuelve esa parte
    (x0, y0, x1, y1) en píxeles, o None si se cancela o se deja entera."""
    image = QImage.fromData(data)
    if image.isNull():
        messagebox.showerror("Recortar", "No se pudo leer la ilustración.", parent=parent)
        return None
    win, column = owner.dialog("Recortar ilustración", modal=True, parent=parent)
    win.resize(560, 700)
    column.addWidget(qtk.label(title, "title"))
    column.addWidget(qtk.label("Arrastra sobre la ilustración para elegir la parte que se queda; doble clic vuelve "
                               "a la imagen entera.", "muted"))
    view = CropView(image)
    column.addWidget(view, 1)
    size = qtk.label("", "muted")
    answer = {"box": None}

    def show_size():
        x0, y0, x1, y1 = view.box()
        size.setText(f"Queda: {x1 - x0}×{y1 - y0} px de {image.width()}×{image.height()} px")
        crop.setEnabled((x1 - x0, y1 - y0) != (image.width(), image.height()))

    def accept():
        answer["box"] = view.box()
        win.accept()

    crop = qtk.button("Recortar", accept, "primary")
    view.changed.connect(show_size)
    column.addLayout(qtk.row(size, 1, crop, qtk.button("Cancelar", win.reject)))
    show_size()
    win.parts = {"view": view, "crop": crop, "size": size}
    win.exec()
    return answer["box"]


def ask_join(owner, title, options, rtl, parent=None):
    """«Unir lámina doble»: las dos mitades ya juntas, para elegir el orden viéndolo. options: {orden japonés:
    imagen}. Devuelve la elegida o None si se cancela."""
    win, column = owner.dialog("Unir lámina doble", modal=True, parent=parent)
    column.addWidget(qtk.label(title, "title"))
    picture = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
    picture.setMinimumSize(720, 500)
    column.addWidget(picture, 1)
    size = qtk.label("", "muted")
    column.addWidget(size)
    japanese, western = QRadioButton("Orden japonés: la primera, a la derecha"), QRadioButton(
        "Orden occidental: la primera, a la izquierda")

    def draw():
        data = options[japanese.isChecked()]
        pixmap = QPixmap()
        pixmap.loadFromData(data)
        picture.setPixmap(pixmap.scaled(picture.minimumSize(), Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation))
        size.setText(image_info(data))

    def accept():  # al cerrarse, la ventana se borra con sus botones: la respuesta se toma antes
        answer["value"] = options[japanese.isChecked()]
        win.accept()

    answer = {"value": None}
    (japanese if rtl else western).setChecked(True)
    japanese.toggled.connect(draw)
    column.addLayout(qtk.row(japanese, western, 1))
    column.addLayout(qtk.row(1, qtk.button("Unir", accept, "primary"), qtk.button("Cancelar", win.reject)))
    draw()
    win.parts = {"japanese": japanese, "western": western, "picture": picture, "accept": accept}
    win.exec()
    return answer["value"]


def show_weight(owner, parent=None):
    """«Optimizar peso del libro…»: elegir un tope para el EPUB y ver, antes de aplicarlo, cuánto se ahorra."""
    win, column = owner.dialog("Optimizar peso del libro", parent=parent)
    win.setMinimumWidth(520)
    about = qtk.label("Si el EPUB pesa más que el límite, las ilustraciones bajan de tamaño y calidad lo justo al "
                      "generarlo: primero las de blanco y negro, luego las de color y al final la portada. Las del libro "
                      "abierto no cambian.", "muted")
    about.setWordWrap(True)
    column.addWidget(about)
    kindle = QRadioButton(f"Correo Kindle (< {artwork.KINDLE_MAIL_MB} MB)")
    other, free = QRadioButton("Otro tamaño:"), QRadioButton("Sin límite")
    size = QSpinBox()
    size.setRange(1, 500)
    size.setSuffix(" MB")
    now = owner.size_budget_var.get()
    size.setValue(now or 25)
    size.setAccessibleName("Tamaño máximo del EPUB")
    (other if now and now != artwork.KINDLE_MAIL_MB else kindle).setChecked(True)
    for line in (qtk.row(kindle, 1), qtk.row(other, size, 1), qtk.row(free, 1)):
        column.addLayout(line)
    result = qtk.label("")
    result.setWordWrap(True)
    column.addWidget(result)

    def target():
        return 0 if free.isChecked() else size.value() if other.isChecked() else artwork.KINDLE_MAIL_MB

    def changed():
        size.setEnabled(other.isChecked())
        apply_btn.setEnabled(free.isChecked())  # con un límite, después de ver lo que ahorra
        measure_btn.setEnabled(not free.isChecked())
        result.setText("El EPUB sale con el tamaño y la calidad de las opciones de «Ilustraciones»." if free.isChecked()
                       else "Pulsa «Calcular» para ver cuánto se ahorra.")

    def measured(answer, asked):
        if not shiboken6.isValid(win) or target() != asked:
            return
        report, before = answer
        held = sum(s.quality is not None for s in report.per_image_stats)
        if before <= report.target_bytes:
            text = f"Ya cabe: el EPUB pesa unos {size_text(before)}. El límite no le quita calidad."
        elif not report.fits:
            text = (f"No cabe ni con las ilustraciones al mínimo: quedaría en unos {size_text(report.total_bytes)} "
                    f"(ahora, unos {size_text(before)}).")
        else:
            text = (f"De unos {size_text(before)} a unos {size_text(report.total_bytes)}: ahorra "
                    f"{size_text(before - report.total_bytes)}. "
                    + (f"{convert.counted(held, 'imagen baja', 'imágenes bajan')} de calidad." if held
                       else "Ninguna imagen pierde calidad."))
        if damaged := report.unreadable:
            rest = len(damaged) - (artwork.COVER in damaged)
            text += " Van tal cual por estar dañadas: " + " y ".join(
                ["la portada"] * (artwork.COVER in damaged)
                + ([convert.counted(rest, "ilustración", "ilustraciones")] if rest else [])) + "."
        result.setText(text)
        apply_btn.setEnabled(True)

    def measure():
        asked, options = target(), owner.write_options()
        cover, images, rest = owner.weight_parts()
        if owner.run(artwork.preview_budget, (cover, images, asked, rest, int(options["shrink"] or 0), options["gray"]),
                     lambda answer: measured(answer, asked), report=True, busy="Calculando el peso…",
                     parent=win, stopped=lambda: shiboken6.isValid(win) and result.setText("Pulsa «Calcular» para saber cuánto pesaría.")):
            if not apply_btn.isEnabled():
                result.setText("Calculando…")
        else:
            result.setText("Espera a que termine el trabajo en curso y pulsa «Calcular».")

    def apply():
        owner.set_size_budget(target())
        win.close()

    measure_btn, apply_btn = qtk.button("Calcular", measure), qtk.button("Aplicar", apply, "primary")
    column.addLayout(qtk.row(measure_btn, 1, apply_btn, qtk.button("Cancelar", win.close)))
    for radio in (kindle, other, free):
        radio.toggled.connect(changed)
    size.valueChanged.connect(changed)
    changed()
    win.parts = {"kindle": kindle, "other": other, "free": free, "size": size, "measure": measure, "apply": apply,
                 "apply_btn": apply_btn, "result": result}
    owner.weight_window = win
    win.show()
    measure()


def show(owner):
    """Herramientas → «Ilustraciones…»: todas las del libro con su miniatura, para exportarlas (una o todas),
    cambiarlas (una, o las de una carpeta con los nombres de la exportación) viendo antes y después y describirlas
    (el texto que lee un lector de pantalla)."""
    if not owner.book or owner.raise_tool("images_window"):
        return
    order = owner.image_blocks()
    if not order:
        messagebox.showinfo("Ilustraciones", "Este libro no tiene ilustraciones.")
        return
    win, column = owner.dialog("Ilustraciones")
    win.resize(*theme.DIALOG["l"])
    listing = QListWidget()
    # Por píxeles: por filas, al final quedaba el trozo de una fila vacío abajo y arriba no
    listing.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    listing.setIconSize(QSize(*THUMB_BOX))
    listing.setMinimumWidth(400)
    # Filas iguales: el icono de una ilustración apaisada era más bajo y la fila se encogía; un título largo
    # abría una barra horizontal. Se recorta con «…» y se lee entero al pasar el ratón.
    listing.setUniformItemSizes(True)
    listing.setTextElideMode(Qt.TextElideMode.ElideRight)
    listing.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    listing.setSpacing(2)
    listing.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)  # dos seguidas, para unirlas
    preview_card = QFrame(objectName="card")
    preview_box = QVBoxLayout(preview_card)
    preview_box.setContentsMargins(theme.SPACE["pad"], theme.SPACE["pad"], theme.SPACE["pad"], theme.SPACE["pad"])
    preview = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
    preview.setMinimumSize(320, 340)
    preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
    preview_box.addWidget(preview, 1)
    info = qtk.label("", "muted")
    info.setWordWrap(True)
    tags = qtk.label("")  # color o blanco y negro, doble, mitad de una lámina
    tags.setWordWrap(True)
    described = qtk.label("")  # su descripción, a la vista: antes había que ir a otra herramienta para verla
    described.setWordWrap(True)
    described.setTextFormat(Qt.TextFormat.PlainText)
    right = QVBoxLayout()
    right.addWidget(preview_card, 1)
    right.addWidget(info)
    right.addWidget(tags)
    right.addWidget(described)
    body = qtk.row(listing, right, spacing=theme.SPACE["section"])
    body.setStretch(1, 1)
    column.addLayout(body, 1)
    note = qtk.label("", "muted")
    shown_pixmap = [None]

    def draw_preview():
        pixmap = shown_pixmap[0]
        if pixmap is None or pixmap.isNull():
            return
        w, h = max(120, preview.width()), max(120, preview.height())
        preview.setPixmap(pixmap.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation))

    qtk.watch(preview, lambda e: e.type() == QEvent.Type.Resize and draw_preview() and False)

    def fill(row=0):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            listing.clear()
            for n, k in enumerate(order, 1):
                text = f"{owner.image_title(n, k)}\n{image_info(owner.book.blocks[k].image)}"
                item = QListWidgetItem(QIcon(_framed_thumb(owner.book.blocks[k].image)), text)
                item.setToolTip(text)
                item.setSizeHint(QSize(0, THUMB_BOX[1] + 8))
                item.setData(Qt.ItemDataRole.UserRole, k)
                listing.addItem(item)
            listing.setCurrentRow(min(row, listing.count() - 1))
        finally:
            QApplication.restoreOverrideCursor()

    def refresh():
        """Un Ctrl+Z en la ventana principal con el diálogo abierto: seguían la ilustración y la nota de antes."""
        order[:] = owner.image_blocks()
        if not order:  # la única la había puesto el paso deshecho
            win.close()
            return
        fill(max(0, listing.currentRow()))
        note.setText("")

    def kind_of(k):
        """«Color · Doble» y si parece media lámina. Solo de la elegida: mirarlas todas serían segundos al abrir."""
        data = owner.book.blocks[k].image
        try:
            words = [artwork.inspect_image(data).tone]
        except artwork.ArtworkError:
            return "No se pudo leer la imagen"
        if convert.is_wide(data):
            words.append("Doble")
        pair = owner.spread_pair(k)
        if pair:
            words.append(f"Posible mitad de una lámina doble con la ilustración {order.index(sum(pair[:2]) - k) + 1}")
        return " · ".join(words)

    def show_item(row):
        if row < 0:
            return
        k = order[row]
        pixmap = QPixmap()
        pixmap.loadFromData(owner.book.blocks[k].image)
        shown_pixmap[0] = pixmap
        draw_preview()
        info.setText(f"{owner.image_title(row + 1, k)}\n{image_info(owner.book.blocks[k].image)} · "
                     f"se exporta como {owner.image_name(row + 1, k)}")
        tags.setText(kind_of(k))
        alt = owner.alts.get(convert.image_key(owner.book.blocks[k].image), "")
        described.setText(f"Descripción: {alt}" if alt else "Sin descripción: el lector de pantalla la salta")

    def folder_of_book():
        return str(owner.pdf.parent) if owner.pdf else owner.settings.get("folder")

    def export_all():
        folder = filedialog.askdirectory(initialdir=folder_of_book(), title="Carpeta para las ilustraciones",
                                         parent=win)
        if folder:
            n = owner.export_images(order, folder)
            note.setText(f"{convert.counted(n, 'ilustración', 'ilustraciones')} exportadas en {folder}")

    def export_one():
        row = listing.currentRow()
        name = owner.image_name(row + 1, order[row])
        chosen = filedialog.asksaveasfilename(initialfile=name, initialdir=folder_of_book(), filetypes=IMAGE_TYPES,
                                              parent=win)
        path = chosen if Path(chosen).suffix else chosen + Path(name).suffix
        if chosen and qtk.confirm_name(chosen, path, win):
            Path(path).write_bytes(owner.book.blocks[order[row]].image)
            note.setText(f"Exportada en {path}")

    def replace_one():
        row = listing.currentRow()
        if owner.replace_image(order[row], win):
            fill(row)
            note.setText("Ilustración cambiada · Ctrl+Z en la ventana principal para deshacer")

    def crop_one():
        row = listing.currentRow()
        if owner.crop_image(order[row], win):
            fill(row)
            note.setText("Ilustración recortada · Ctrl+Z en la ventana principal para deshacer")

    def improve(ks):
        small = owner.small_images(ks)
        if not small:
            note.setText(f"{'Ya tiene' if len(ks) == 1 else 'Todas tienen'} buen tamaño para el perfil "
                         f"({owner.upscale_target()} px de lado mayor): no hace falta mejorar")
            return
        row = listing.currentRow()

        def finished(count):
            if shiboken6.isValid(win):
                fill(row)
                note.setText(f"{convert.counted(count, 'ilustración mejorada', 'ilustraciones mejoradas')}"
                             + (" · Ctrl+Z en la ventana principal para deshacer" if count else ""))

        owner.improve_images(small, win, finished)

    def join():
        rows = sorted(listing.row(item) for item in listing.selectedItems())
        if len(rows) == 2:
            pair = order[rows[0]], order[rows[1]]
            found = owner.spread_pair(pair[0])
            pair += (found[2] if found and found[:2] == pair else True,)
            ready = rows[1] == rows[0] + 1 and all(
                owner.book.blocks[k].kind == "image" and owner.in_book(k) for k in pair[:2])
        else:
            pair = owner.spread_pair(order[listing.currentRow()])
            ready = len(rows) < 2 and pair is not None
        if not ready:
            note.setText("Elige dos ilustraciones seguidas (Ctrl+clic) para unirlas: esta no parece media lámina")
            return
        row = order.index(pair[0])

        def joined():
            if shiboken6.isValid(win):
                fill(row)
                note.setText("Lámina doble unida · Ctrl+Z en la ventana principal para deshacer")

        if owner.join_images(*pair, win, joined) is False:
            note.setText(BUSY)

    def clean(descreen=False):
        row = listing.currentRow()

        def finished(count):
            if shiboken6.isValid(win):
                fill(row)
                note.setText("Ilustración limpia · Ctrl+Z en la ventana principal para deshacer" if count
                             else "La ilustración sigue como estaba" if count == 0
                             else "Ya estaba limpia y sin trama de puntos que suavizar" if descreen
                             else "Ya estaba limpia: no hay nada que cambiar")

        if owner.clean_images([order[row]], win, finished, descreen=descreen) is False:
            note.setText(BUSY)

    def letter():
        row = listing.currentRow()

        def finished():
            if shiboken6.isValid(win):
                fill(row)
                note.setText("Ilustración rotulada · Ctrl+Z en la ventana principal para deshacer")
        return lettering.show(owner, order[row], win, finished)

    def describe_one():
        row = listing.currentRow()
        if owner.describe(order[row], win) is not None:
            show_item(row)

    def replace_folder():
        folder = filedialog.askdirectory(initialdir=folder_of_book(), title="Carpeta con las ilustraciones nuevas",
                                         parent=win)
        if not folder:
            return
        result = owner.replace_from_folder(folder, win)
        if result is None:
            note.setText("Cancelado: no se cambió ninguna ilustración")
        elif not result[2]:
            note.setText("En esa carpeta no hay ilustraciones cambiadas con los nombres de la exportación "
                         "(ilustracion-01-pag-005.jpg…)")
        else:
            fill(listing.currentRow())
            note.setText(f"{convert.counted(result[0], 'ilustración reemplazada', 'ilustraciones reemplazadas')}"
                         + (f" · {result[1]} saltadas" if result[1] else "")
                         + (" · Ctrl+Z en la ventana principal para deshacer" if result[0] else ""))

    listing.currentRowChanged.connect(show_item)
    column.addWidget(note)
    export_menu = QMenu(win)
    export_menu.addAction("Exportar esta…", export_one)
    export_menu.addAction("Exportar todas…", export_all)
    replace_menu = QMenu(win)
    replace_menu.addAction("Cambiar esta…", replace_one)
    replace_menu.addAction("Cambiar desde carpeta…", replace_folder)
    improve_menu = QMenu(win)
    improve_menu.addAction("Esta ilustración", lambda: improve([order[listing.currentRow()]]))
    improve_menu.addAction("Las pequeñas…", lambda: improve(order))
    prepare_menu = QMenu(win)
    prepare_menu.addAction("Unir lámina doble…", join)
    prepare_menu.addAction("Limpiar ilustración B&&N…", clean)
    prepare_menu.addAction("Limpiar y suavizar la trama…", lambda: clean(descreen=True))
    prepare_menu.addAction("Rotular: tapar y traducir su texto…", letter)
    prepare_menu.addSeparator()
    prepare_menu.addAction("Optimizar peso del libro…", lambda: owner.optimize_weight(win))
    export_btn = qtk.menu_button("Exportar", export_menu)
    replace_btn = qtk.menu_button("Cambiar", replace_menu)
    improve_btn = qtk.menu_button("Mejorar", improve_menu)
    improve_btn.setToolTip("Agrandar y quitar los artefactos del JPEG con IA (Real-ESRGAN), hasta el tamaño de "
                           "las imágenes del perfil")
    prepare_btn = qtk.menu_button("Preparar", prepare_menu)
    prepare_btn.setToolTip("Unir láminas partidas en dos páginas, limpiar escaneos y poner un límite de peso al EPUB")
    close_btn = qtk.button("Cerrar", win.close)  # secundario: hay acciones propias en el diálogo
    column.addLayout(qtk.row(export_btn, replace_btn, qtk.button("Recortar…", crop_one), improve_btn,
                             prepare_btn, qtk.button("Describir…", describe_one), 1, close_btn))
    fill()
    win.show()
    win.parts = {"list": listing, "note": note, "preview": preview, "described": described,
                 "describe": describe_one, "export_all": export_all, "export_one": export_one,
                 "replace_one": replace_one, "replace_folder": replace_folder, "crop_one": crop_one,
                 "improve_btn": improve_btn, "improve_menu": improve_menu,
                 "tags": tags, "fill": fill, "refresh": refresh, "join": join, "clean": clean, "letter": letter, "prepare_menu": prepare_menu,
                 "optimize": lambda: owner.optimize_weight(win)}
    owner.images_window = win
