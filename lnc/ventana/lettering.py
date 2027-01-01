"""«Rotular ilustración»: tapar el texto dibujado y escribir encima su traducción. Son capas: la original no se toca, y al volver a abrir la
ilustración están las zonas con sus ajustes."""
import copy
import threading
from pathlib import Path

import shiboken6
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QKeySequence, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGraphicsRectItem, QGraphicsScene, QGraphicsView, QListWidget, QPlainTextEdit,
                               QSlider, QSpinBox, QSplitter, QVBoxLayout, QWidget)

from lnc.motor import artwork, convert, ocr, privacy, translate
from lnc.motor.artwork import lettering, raster
from lnc.motor.ocr import languages, reading
from lnc.qt import qtk, theme
from lnc.qt.qtk import messagebox
from lnc.sesion.review import _stored_image
from lnc.ventana import engines
from lnc.ventana.attribution import Credit

TITLE = "Rotular ilustración"
RESULT, BARE, ORIGINAL = "Resultado", "Fondo, sin texto", "Original"
STEP = "lettering"
SMALL = 1200  # lado mayor por debajo del que conviene mejorar la imagen antes de rotularla


def saved(app, data):
    """(imagen de debajo, pasos de antes, zonas, original guardada) de la ilustración data: de su receta, o ella misma si no se ha tocado."""
    kept = app.art_recipes.get(convert.image_key(data), {})
    if kept.get("source") and _stored_image(kept["source"]):
        try:
            source = Path(kept["source"]).read_bytes()
            steps = [s for s in kept["recipe"] if isinstance(s, list) and len(s) == 2]
            before = [s for s in steps if s[0] != STEP]
            zones = next((s[1].get("zones") for s in steps if s[0] == STEP and isinstance(s[1], dict)), None)
            if zones is not None:
                return artwork.apply_recipe(source, before), before, lettering.clean(zones), source
        except (OSError, artwork.ArtworkError, TypeError):
            pass
    return data, [], [], data


class _Sheet(QGraphicsView):
    """La ilustración. done(caja) al dibujar una zona; picked(punto) al pulsar; painted(puntos) al pasar el pincel. Todo de 0 a 1."""

    def __init__(self, drawn, picked, painted):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setAccessibleName("Ilustración")
        self.drawn, self.picked, self.painted = drawn, picked, painted
        self.mode, self.start, self.trail = "elegir", None, []
        self.setMinimumSize(280, 300)

    def set_mode(self, mode):
        self.mode = mode
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag if mode == "zona" else QGraphicsView.DragMode.NoDrag)
        self.setCursor(Qt.CursorShape.ArrowCursor if mode == "elegir" else Qt.CursorShape.CrossCursor)

    def point(self, event):
        at, area = self.mapToScene(event.position().toPoint()), self.sceneRect()
        return at.x() / max(1, area.width()), at.y() / max(1, area.height())

    def mousePressEvent(self, event):
        self.start, self.trail = self.point(event), [self.point(event)]
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.start and self.mode in ("tapar", "dejar"):
            self.trail.append(self.point(event))
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        start, end, self.start = self.start, self.point(event), None
        if start is None:
            return
        if self.mode == "zona":
            box = [min(start[0], end[0]), min(start[1], end[1]), max(start[0], end[0]), max(start[1], end[1])]
            if box[2] - box[0] > .01 and box[3] - box[1] > .01:
                self.drawn([min(1, max(0, v)) for v in box])
        elif self.mode == "elegir":
            self.picked(*end)
        else:
            self.painted(self.trail)


class Letters:
    def __init__(self, app, k, parent=None, then=None):
        self.app, self.k, self.then, self.image = app, k, then, app.book.blocks[k].image
        self.base, self.steps, self.zones, self.source = saved(app, self.image)
        self.picture = raster.load(self.base)
        self.first, self.past, self.filling, self.asking = copy.deepcopy(self.zones), [], False, False
        self.win, column = app.dialog(TITLE, modal=True, parent=parent)
        self.win.resize(1180, 780)
        self.win.letters = self
        qtk.watch(self.win, self._event)
        self._build(column)
        self.fill(0)
        self.win.show()
        qtk.after(0, self.fit)
        if max(self.picture.size) < SMALL:
            self.tell(f"Mide {self.picture.width} × {self.picture.height}: con «Mejorar» en «Ilustraciones…», antes de rotular, el texto quedaría más nítido.")

    # --- Construcción ---

    def _build(self, column):
        self.view = QComboBox()
        self.view.addItems([RESULT, BARE, ORIGINAL])
        self.view.setAccessibleName("Capa que se ve")
        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(10, 400)
        self.zoom.setMaximumWidth(140)
        self.zoom.setAccessibleName("Ampliación")
        self.new_btn = qtk.button("Zona nueva", lambda: self.mode("zona"))
        self.hide_btn = qtk.button("Pincel: tapar", lambda: self.mode("tapar"))
        self.keep_btn = qtk.button("Pincel: dejar", lambda: self.mode("dejar"))
        for button in (self.new_btn, self.hide_btn, self.keep_btn):
            button.setCheckable(True)
        self.brush = QSpinBox()
        self.brush.setRange(1, 200)
        self.brush.setValue(12)
        self.brush.setSuffix(" px")
        self.brush.setAccessibleName("Grosor del pincel")
        find = qtk.button("Buscar globos", self.find)
        find.setToolTip("Encuentra globos y carteles claros con texto dentro. El texto sobre el dibujo hay que marcarlo a mano.")
        column.addLayout(qtk.row(find, self.new_btn, self.hide_btn, self.keep_btn, self.brush, 1, qtk.label("Ver"), self.view, self.zoom))
        self.sheet = _Sheet(self.drawn, self.picked, self.painted)
        side = QWidget()
        lay = QVBoxLayout(side)
        lay.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.setAccessibleName("Zonas de texto")
        self.source_text, self.text = QPlainTextEdit(), QPlainTextEdit()
        for edit in (self.source_text, self.text):
            edit.setTabChangesFocus(True)
            edit.setMaximumHeight(84)
        self.langs = QComboBox()
        for code in ocr.LANGUAGES:
            self.langs.addItem(languages.described(code), code)
        self.langs.setCurrentIndex(max(0, self.langs.findData("ja")))
        self.langs.setAccessibleName("Idioma del texto dibujado")
        self.read_btn = qtk.button("Leer el texto", self.read)
        self.translate_btn = qtk.button("Traducir…", self.translate)
        lay.addWidget(qtk.label("Zonas", "section"))
        lay.addWidget(self.list, 1)
        lay.addLayout(qtk.row(self.langs, self.read_btn, self.translate_btn, 1))
        lay.addWidget(qtk.label("Dice", "section"))
        lay.addWidget(self.source_text)
        lay.addWidget(qtk.label("Se escribe", "section"))
        self.credit = Credit()
        lay.addWidget(self.credit)
        lay.addWidget(self.text)
        self.font, self.align, self.cover = QComboBox(), QComboBox(), QComboBox()
        self.font.addItems(list(lettering.FONTS))
        self.align.addItems(list(lettering.ALIGNS))
        self.cover.addItems(list(lettering.FILLS))
        self.cover.setToolTip("Liso: el color del globo. Degradado: sigue los colores de alrededor, para texto sobre el dibujo.")
        self.size, self.outline, self.grow = QSpinBox(), QSpinBox(), QSpinBox()
        self.size.setRange(0, lettering.MAX_SIZE)
        self.size.setSpecialValueText("La mayor que quepa")
        self.size.setSuffix(" px")
        self.outline.setRange(0, 40)
        self.outline.setSuffix(" px")
        self.grow.setRange(0, 40)
        self.grow.setSuffix(" px")
        self.ink = QSlider(Qt.Orientation.Horizontal)
        self.ink.setRange(5, 200)
        self.ink.setToolTip("Cuánto se tiene que apartar un píxel del fondo para taparlo: más bajo, tapa más.")
        self.vertical = QCheckBox("En vertical")
        self.color_btn, self.edge_btn = qtk.button("Color…", lambda: self.pick_color("color")), qtk.button("Contorno…", lambda: self.pick_color("outline_color"))
        form = QFormLayout()
        for name, field in (("Letra", self.font), ("Tamaño", self.size), ("Alineación", self.align), ("Contorno", self.outline), ("Fondo", self.cover),
                            ("Máscara", self.ink), ("Ensanchar", self.grow)):
            field.setAccessibleName(name)
            form.addRow(name, field)
        self.source_text.setAccessibleName("Dice")
        self.text.setAccessibleName("Se escribe")
        lay.addLayout(form)
        lay.addLayout(qtk.row(self.vertical, self.color_btn, self.edge_btn, 1))
        split = QSplitter()
        split.addWidget(self.sheet)
        split.addWidget(side)
        split.setSizes([740, 400])
        column.addWidget(split, 1)
        self.drop_btn, self.undo_btn = qtk.button("Quitar zona", self.drop), qtk.button("Deshacer", self.undo)
        self.status = qtk.label("", "muted")
        self.status.setWordWrap(True)
        self.ok = qtk.button("Aceptar", self.accept, "primary")
        column.addLayout(qtk.row(self.drop_btn, self.undo_btn, self.status, 1, self.ok, qtk.button("Cancelar", self.win.close)))
        self.fields = {"font": self.font, "align": self.align, "fill": self.cover, "size": self.size, "outline": self.outline, "grow": self.grow,
                       "ink": self.ink, "vertical": self.vertical, "source": self.source_text, "text": self.text}
        for key, field in self.fields.items():
            signal = getattr(field, "currentTextChanged", None) or getattr(field, "valueChanged", None) or getattr(field, "toggled", None) or field.textChanged
            signal.connect(lambda *_, key=key: self.changed(key))
        self.list.currentRowChanged.connect(lambda _: self.show_zone())
        self.view.currentIndexChanged.connect(lambda _: self.paint())
        self.zoom.valueChanged.connect(lambda v: (self.sheet.resetTransform(), self.sheet.scale(v / 100, v / 100)))
        QShortcut(QKeySequence("Delete"), self.list, self.drop, context=Qt.ShortcutContext.WidgetShortcut)
        self.timer = None

    def _event(self, event):
        if event.type() == event.Type.Close and self.zones != self.first and not self.win.result() and not messagebox.askyesno(
                TITLE, "Hay cambios sin guardar. ¿Cerrar y descartarlos?", parent=self.win):
            event.ignore()
            return True
        return False

    def tell(self, text):
        self.status.setText(text)

    # --- Lo que se ve ---

    def fit(self):
        if shiboken6.isValid(self.win):
            area = self.sheet.viewport().size()
            self.zoom.setValue(max(10, int(min(area.width() / self.picture.width, area.height() / self.picture.height) * 98)))

    def zone(self):
        row = self.list.currentRow()
        return self.zones[row] if 0 <= row < len(self.zones) else None

    def fill(self, row=None):
        row = self.list.currentRow() if row is None else row
        self.filling = True
        self.list.clear()
        self.list.addItems([self.name(n) for n in range(len(self.zones))])
        self.list.setCurrentRow(min(row, len(self.zones) - 1))
        self.filling = False
        self.show_zone()
        self.paint()

    def name(self, n, over=()):
        zone = self.zones[n]
        said = " ".join((zone["text"] or zone["source"]).split()) or "sin texto"
        return f"{n + 1}. {said[:46]}{'…' if len(said) > 46 else ''}{' · se desborda' if n in over else ''}"

    def show_zone(self):
        if self.filling:
            return
        zone, self.filling = self.zone(), True
        shown = zone or lettering.ZONE
        self.credit.display({shown.get("engine")})
        for key, field in self.fields.items():
            field.setEnabled(zone is not None)
            if isinstance(field, QComboBox):
                field.setCurrentText(shown[key])
            elif isinstance(field, QCheckBox):
                field.setChecked(shown[key])
            elif isinstance(field, QPlainTextEdit):
                if field.toPlainText() != shown[key]:
                    field.setPlainText(shown[key])
            else:
                field.setValue(shown[key])
        for button in (self.color_btn, self.edge_btn, self.drop_btn, self.hide_btn, self.keep_btn):
            button.setEnabled(zone is not None)
        for button in (self.read_btn, self.translate_btn):
            button.setEnabled(bool(self.zones))
        self.filling = False
        self.frames()

    def paint(self):
        """Rehace la capa que se ve. Lo que se desborda se dice en la lista."""
        view = self.view.currentText()
        shown, over = (self.picture, []) if view == ORIGINAL else lettering.compose(self.picture, self.zones, text=view == RESULT)
        flat = raster.flatten(shown).convert("RGB")
        self.pixels = flat.tobytes()  # QImage no copia: los datos tienen que seguir vivos
        image = QImage(self.pixels, flat.width, flat.height, flat.width * 3, QImage.Format.Format_RGB888)
        scene = self.sheet.scene()
        scene.clear()
        scene.addPixmap(QPixmap.fromImage(image))
        scene.setSceneRect(0, 0, flat.width, flat.height)
        for n in range(self.list.count()):
            self.list.item(n).setText(self.name(n, over))
        self.over = over
        if over:
            self.tell(f"{convert.counted(len(over), 'zona se desborda', 'zonas se desbordan')}: reduce la letra, acorta el texto o amplía la zona.")
        self.frames()

    def frames(self):
        scene, colors = self.sheet.scene(), theme.colors(self.app.dark)
        for item in [i for i in scene.items() if i.data(0) == "marco"]:
            scene.removeItem(item)
        for n, zone in enumerate(self.zones):
            box = lettering.pixels(self.picture, zone)
            frame = QGraphicsRectItem(QRectF(box[0], box[1], box[2] - box[0], box[3] - box[1]))
            pen = QPen(QColor(colors["warn"] if n in getattr(self, "over", ()) else colors["acc"]), 3 if n == self.list.currentRow() else 1)
            pen.setCosmetic(True)
            frame.setPen(pen)
            frame.setData(0, "marco")
            scene.addItem(frame)

    # --- Zonas ---

    def remember(self):
        self.past = [*self.past, copy.deepcopy(self.zones)][-60:]

    def undo(self):
        if self.past:
            self.zones = self.past.pop()
            self.fill()

    def changed(self, key):
        zone = self.zone()
        if self.filling or zone is None:
            return
        field = self.fields[key]
        value = (field.currentText() if isinstance(field, QComboBox) else field.isChecked() if isinstance(field, QCheckBox) else
                 field.toPlainText() if isinstance(field, QPlainTextEdit) else field.value())
        if value == zone[key]:
            return
        if getattr(self, "last", None) != (key, self.list.currentRow()):  # escribir una frase es un solo cambio
            self.remember()
            self.last = key, self.list.currentRow()
        zone[key] = value
        if self.timer:
            qtk.cancel(self.timer)
        self.timer = qtk.after(140, lambda: shiboken6.isValid(self.win) and self.paint())

    def mode(self, mode):
        mode = "elegir" if self.sheet.mode == mode else mode
        self.sheet.set_mode(mode)
        for button, mine in ((self.new_btn, "zona"), (self.hide_btn, "tapar"), (self.keep_btn, "dejar")):
            button.setChecked(mode == mine)

    def add(self, boxes):
        self.remember()
        self.last = None
        self.zones += lettering.clean([lettering.starting(self.picture, box) for box in boxes])
        self.fill(len(self.zones) - 1)

    def drawn(self, box):
        self.mode("zona")
        self.add([box])

    def picked(self, x, y):
        found = [n for n, z in enumerate(self.zones) if z["box"][0] <= x <= z["box"][2] and z["box"][1] <= y <= z["box"][3]]
        if found:
            self.list.setCurrentRow(found[-1])

    def painted(self, trail):
        zone = self.zone()
        if zone is not None:
            self.remember()
            self.last = None
            radius = self.brush.value() / self.picture.width
            zone["strokes"] = [*zone["strokes"], *([round(x, 5), round(y, 5), round(radius, 5), int(self.sheet.mode == "tapar")] for x, y in trail)]
            self.paint()

    def drop(self):
        if self.zone() is not None:
            self.remember()
            self.last = None
            del self.zones[self.list.currentRow()]
            self.fill()

    def find(self):
        taken = [z["box"] for z in self.zones]
        boxes = [b for b in lettering.find(self.picture)
                 if not any(b[0] < t[2] and t[0] < b[2] and b[1] < t[3] and t[1] < b[3] for t in taken)]
        if boxes:
            self.add(boxes)
        self.tell(f"{convert.counted(len(boxes), 'zona encontrada', 'zonas encontradas')}." if boxes else
                  "No se ve ningún globo con texto: marca la zona a mano con «Zona nueva».")

    def pick_color(self, key):
        from lnc.editor.texteditor.color_picker import ask_color
        color = ask_color(self.win, self.app, "Color del texto" if key == "color" else "Color del contorno", self.zone()[key])
        if color:
            self.remember()
            self.zone()[key] = str(color)
            if key == "outline_color" and not self.zone()["outline"]:
                self.zone()["outline"] = 3
            self.fill()

    # --- Leer y traducir ---

    def read(self):
        """Lee las zonas que aún no dicen nada; si todas dicen algo, la elegida otra vez."""
        ids = [n for n, z in enumerate(self.zones) if not z["source"].strip()] or [self.list.currentRow()]
        lost = ocr.missing([self.langs.currentData()])
        if lost and not messagebox.askyesno(TITLE, f"Hay que descargar el idioma del OCR (unos {languages.MB * len(lost)} MB, de Tesseract en GitHub). "
                                                   "Se hace una vez.\n\n¿Descargar?", parent=self.win):
            return
        boxes = [self.zones[n]["box"] for n in ids]

        def done(texts):
            if not shiboken6.isValid(self.win):
                return
            for n in range(self.langs.count()):
                self.langs.setItemText(n, languages.described(self.langs.itemData(n)))
            self.remember()
            for box, text in zip(boxes, texts):
                for zone in self.zones:
                    if zone["box"] == box:
                        zone["source"] = text
            self.fill()
            empty = sum(not t for t in texts)
            self.tell(f"{convert.counted(len(texts) - empty, 'zona leída', 'zonas leídas')}{f'; en {empty} no se entiende nada: escríbelas a mano' if empty else ''}. "
                      "Repasa lo leído antes de traducir.")
        if self.app.run(reading.read_boxes, (raster.png(raster.flatten(self.picture)), boxes, [self.langs.currentData()], lost), done,
                        busy="Leyendo el texto de la ilustración…", stopped=lambda: shiboken6.isValid(self.win) and self.tell("")):
            self.tell("Leyendo…")

    def translate(self):
        ids = [n for n, z in enumerate(self.zones) if z["source"].strip() and not z["text"].strip()]
        ids = ids or [n for n in [self.list.currentRow()] if self.zones[n]["source"].strip()]
        engine = next((e for e in engines.ready(self.app) if e.name == engines.chosen(self.app)), None)
        if self.asking or not ids or engine is None:
            messagebox.showinfo(TITLE, "Ya hay una traducción en camino." if self.asking else "No hay texto leído que traducir: usa «Leer el texto» o escríbelo "
                                "en «Dice»." if not ids else "Elige un motor en Opciones → Traducción.", parent=self.win)
            return
        texts = [" ".join(self.zones[n]["source"].split()) for n in ids]
        flow = privacy.translation(engine.name, engine.base, engine.model, api_key=engine.key)
        if not self.app.may_send(flow, self.win) or not messagebox.askyesno(
                TITLE, f"{convert.counted(len(ids), 'texto va', 'textos van')} a {engine.label}: {engines.cost(engine, texts)}.\n\n¿Traducir?",
                parent=self.win):
            return
        box, src, dst = [], self.langs.currentData().split("-")[0], self.app.lang_var.get().split("-")[0] or "es"
        glossary, style = [tuple(p) for p in self.app.tr_glossary], {"notes": self.app.tr_notes}

        def work():
            try:
                got, bad = translate.attempt(engine.name, texts, src, dst, engine.key, engine.model, engine.base, glossary, (), style)
                box.append((got, next(iter(bad.values()), "")))
            except Exception as e:  # la red o el servicio
                box.append(([None] * len(texts), str(e)))
        self.asking, said = True, [self.zones[n]["source"] for n in ids]
        threading.Thread(target=work, daemon=True).start()
        self.tell(f"Pidiendo a {engine.label}…")

        def poll():
            if not shiboken6.isValid(self.win):
                return
            if not box:
                qtk.after(150, poll)
                return
            self.asking, (got, error) = False, box[0]
            self.remember()
            self.last = None
            for source, text in zip(said, got):
                for zone in self.zones:
                    if text and zone["source"] == source:
                        zone["text"], zone["engine"] = text, engine.name
            self.fill()
            if error:
                messagebox.showerror(TITLE, error, parent=self.win)
            elif not self.over:
                self.tell("Traducido. Repasa el texto y su sitio.")
        qtk.after(50, poll)

    # --- Aceptar ---

    def accept(self):
        zones = lettering.clean(self.zones)
        if zones == self.first:
            self.win.done(1)
            return
        if not self.app.same_image(self.k, self.image):
            messagebox.showerror(TITLE, "La ilustración cambió mientras estaba abierta: vuelve a abrirla.", parent=self.win)
            return
        if getattr(self, "over", None) and not messagebox.askyesno(
                TITLE, "Hay texto que no cabe en su zona y saldrá cortado. ¿Aceptar así?", parent=self.win):
            return
        self.app.letter_image(self.k, self.source, [*self.steps, *([[STEP, {"zones": zones}]] if zones else [])])
        self.win.done(1)
        if self.then:
            self.then()


def show(app, k, parent=None, then=None):
    try:
        return Letters(app, k, parent, then)
    except artwork.ArtworkError as e:
        messagebox.showerror(TITLE, str(e), parent=parent)
        return None
