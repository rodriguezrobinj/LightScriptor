"""«Escaneo y texto»: la hoja escaneada y lo que el OCR leyó en ella, a la vez. Zonas, orden, dudas y correcciones; lo guardado llega al
libro al volver a leerlo."""
import copy
import json
from pathlib import Path

import pymupdf
import shiboken6
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QKeySequence, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGraphicsRectItem, QGraphicsScene, QGraphicsSimpleTextItem, QGraphicsView, QHeaderView,
                               QMenu, QSlider, QSpinBox, QSplitter, QTreeWidget, QTreeWidgetItem)

from lnc.motor import convert, ocr, plugins
from lnc.motor.convert.pdf_input import _ocr_store
from lnc.motor.convert.pdf_ocr import SCAN_TEXT
from lnc.motor.ocr import languages, layout, prepare, reading
from lnc.qt import qtk, theme
from lnc.qt.qtk import messagebox
from lnc.util.system import disk_reason

DPI = 130
ROLE = Qt.ItemDataRole.UserRole
DIRECTIONS = {"auto": "Dirección automática", "horizontal": "Horizontal", "vertical": "Vertical"}
TITLE = "Escaneo y texto"


class _Sheet(QGraphicsView):
    """La hoja con sus zonas. clicked(punto) al pulsar; drawn(caja) al dibujar una zona, en puntos de la página."""

    def __init__(self, clicked, drawn):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setAccessibleName("Hoja escaneada")
        self.clicked, self.drawn, self.drawing, self.band = clicked, drawn, False, None
        self.setMinimumSize(200, 200)

    def draw_mode(self, on):
        self.drawing = on
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag if on else QGraphicsView.DragMode.NoDrag)
        self.setCursor(Qt.CursorShape.CrossCursor if on else Qt.CursorShape.ArrowCursor)

    def mousePressEvent(self, event):
        self.band = self.mapToScene(event.position().toPoint())
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        start, self.band = self.band, None
        if start is None:
            return
        end, k = self.mapToScene(event.position().toPoint()), 72 / DPI
        if self.drawing:
            box = QRectF(start, end).normalized() & self.sceneRect()
            if box.width() * k > 6 and box.height() * k > 6:
                self.drawn([round(v * k, 2) for v in (box.left(), box.top(), box.right(), box.bottom())])
        else:
            self.clicked(end.x() * k, end.y() * k)


def ask_pdf(app):
    path = qtk.filedialog.askopenfilename(parent=app.root, title=TITLE, filetypes=[("PDF escaneado", "*.pdf")])
    return Path(path) if path else None


def show(app, pdf=None):
    """Abre la ventana para el libro abierto o, sin libro, para el PDF que se elija."""
    pdf = Path(pdf or (app.pdf if app.book else None) or ask_pdf(app) or ".")
    if pdf.suffix.lower() != ".pdf" or not pdf.is_file():
        if pdf != Path("."):
            messagebox.showinfo(TITLE, "Esto trabaja sobre PDF escaneados.")
        return None
    try:
        doc = pymupdf.open(pdf)
        if doc.needs_pass or not doc.page_count:
            raise ValueError
    except (RuntimeError, ValueError):
        messagebox.showerror(TITLE, "No se pudo abrir el PDF: está dañado o tiene contraseña.")
        return None
    return Editor(app, pdf, doc)


class Editor:
    def __init__(self, app, pdf, doc):
        self.app, self.pdf, self.doc = app, pdf, doc
        kept = ocr.Corrections.load(pdf)
        self.work = kept or ocr.Corrections(pdf)
        self.saved = self.state()
        self.n, self.page, self.busy, self.redraw_zone = 0, None, False, None
        self.text_pages = any(sum(c.isalpha() for c in page.get_text()) >= SCAN_TEXT for page in list(doc)[:40]) if doc.page_count else False
        self.win, column = app.dialog(f"{TITLE} · {pdf.name}", modal=True)
        self.win.resize(1180, 760)
        qtk.watch(self.win, self._event)
        self.win.destroyed.connect(doc.close)
        self._build(column)
        first = next(iter(sorted(self.work.pages)), 0)
        self.open_page(min(first, doc.page_count - 1))
        self.win.show()

    # --- Construcción ---

    def _build(self, column):
        settings = self.work.settings
        self.langs = QMenu(self.win)
        for code in ocr.LANGUAGES:
            action = self.langs.addAction(languages.described(code))
            action.setCheckable(True)
            action.setChecked(code in settings["langs"])
            action.setData(code)
            action.toggled.connect(self.settings_changed)
        self.langs_btn = qtk.menu_button("", self.langs)
        self.direction = QComboBox()
        for code, name in DIRECTIONS.items():
            self.direction.addItem(name, code)
        self.direction.setCurrentIndex(self.direction.findData(settings["direction"]))
        self.direction.setAccessibleName("Dirección de la escritura")
        self.steps = QMenu(self.win)
        for key, name in prepare.STEPS.items():
            action = self.steps.addAction(name)
            action.setCheckable(True)
            action.setChecked(settings["steps"][key])
            action.setData(key)
            action.toggled.connect(self.settings_changed)
        self.reader = QComboBox()
        self.reader.addItem("Leer con Tesseract", "")
        for plugin in plugins.active("ocr"):
            self.reader.addItem(f"Leer con {plugin.name}", plugin.id)
        if settings.get("reader") and self.reader.findData(settings["reader"]) < 0:
            self.reader.addItem(f"{settings['reader']} (no está activado)", settings["reader"])
        self.reader.setCurrentIndex(self.reader.findData(settings.get("reader", "")))
        self.reader.setAccessibleName("Lector")
        self.reader.setVisible(self.reader.count() > 1)
        self.reader.currentIndexChanged.connect(self.settings_changed)
        self.check = QCheckBox("Leer dos veces")
        self.check.setToolTip("Marca como duda lo que cambia de una lectura a otra. Tarda el doble.")
        self.check.setChecked(settings["check"])
        self.everything = QCheckBox("Releer también las hojas con texto")
        self.everything.setToolTip("Para un PDF cuyo OCR de origen es malo.")
        self.everything.setChecked(self.work.everything)
        self.everything.setVisible(self.text_pages)
        self.number = QSpinBox()
        self.number.setRange(1, self.doc.page_count)
        self.number.setAccessibleName("Hoja")
        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(30, 300)
        self.zoom.setValue(75)
        self.zoom.setMaximumWidth(120)
        self.zoom.setAccessibleName("Ampliación")
        self.enhanced = QCheckBox("Ver preparada")
        self.enhanced.setToolTip("Enseña la hoja como la ve el OCR. El original no cambia.")
        column.addLayout(qtk.row(self.reader, self.langs_btn, self.direction, qtk.menu_button("Preparar imagen", self.steps), self.check, self.everything, 1,
                                 qtk.label("Hoja"), self.number, qtk.label(f"de {self.doc.page_count}"), self.enhanced, self.zoom))
        self.sheet = _Sheet(self.pick_at, self.zone_drawn)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(("Texto", "Fiable"))
        self.tree.setAccessibleName("Zonas y texto")
        self.tree.setWordWrap(True)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setEditTriggers(QTreeWidget.EditTrigger.DoubleClicked | QTreeWidget.EditTrigger.EditKeyPressed)
        split = QSplitter()
        split.addWidget(self.sheet)
        split.addWidget(self.tree)
        split.setSizes([560, 600])
        column.addWidget(split, 1)
        self.kind = QComboBox()
        self.kind.addItems([k.capitalize() for k in layout.KINDS])
        self.kind.setAccessibleName("Clase de zona")
        self.read_btn = qtk.button("Leer la hoja", self.read_page)
        self.zone_btn = qtk.button("Leer la zona", self.read_zone)
        self.new_btn = qtk.button("Zona nueva", lambda: self.draw(None))
        self.move_btn = qtk.button("Cambiar tamaño", lambda: self.draw(self.region_index()))
        self.new_btn.setCheckable(True)
        self.move_btn.setCheckable(True)
        self.up_btn, self.down_btn = qtk.button("Subir", lambda: self.shift(-1)), qtk.button("Bajar", lambda: self.shift(1))
        self.drop_btn = qtk.button("Quitar zona", self.drop)
        column.addLayout(qtk.row(self.read_btn, self.zone_btn, self.new_btn, self.move_btn, self.kind, self.up_btn, self.down_btn, self.drop_btn, 1,
                                 qtk.button("Duda anterior", lambda: self.doubt(-1)), qtk.button("Siguiente duda", lambda: self.doubt(1))))
        self.status = qtk.label("", "muted")
        self.auto_btn = qtk.button("Volver a la lectura automática", self.forget)
        self.save_btn = qtk.button("Guardar y releer el libro", self.save, "primary")
        column.addLayout(qtk.row(self.status, 1, self.auto_btn, self.save_btn, qtk.button("Cancelar", self.win.close)))
        for signal in (self.direction.currentIndexChanged, self.check.toggled, self.everything.toggled):
            signal.connect(self.settings_changed)
        self.enhanced.toggled.connect(lambda _: self.paint())
        self.number.valueChanged.connect(lambda n: self.open_page(n - 1))
        self.zoom.valueChanged.connect(self.set_zoom)
        self.tree.currentItemChanged.connect(lambda *_: self.selected())
        self.tree.itemChanged.connect(self.typed)
        self.kind.activated.connect(self.set_kind)
        QShortcut(QKeySequence("F8"), self.win, lambda: self.doubt(1))
        QShortcut(QKeySequence("Shift+F8"), self.win, lambda: self.doubt(-1))
        QShortcut(QKeySequence("Ctrl+PgDown"), self.win, lambda: self.number.stepUp())
        QShortcut(QKeySequence("Ctrl+PgUp"), self.win, lambda: self.number.stepDown())
        self.show_langs()

    def _event(self, event):
        if event.type() == event.Type.Close and self.dirty() and not messagebox.askyesno(
                TITLE, "Hay correcciones sin guardar. ¿Cerrar y descartarlas?", parent=self.win):
            event.ignore()
            return True
        return False

    # --- Estado ---

    def state(self):
        return json.dumps([self.work.settings, self.work.everything, {str(k): v for k, v in self.work.pages.items()}], sort_keys=True)

    def dirty(self):
        return self.state() != self.saved

    def settings_changed(self, *_):
        langs = [a.data() for a in self.langs.actions() if a.isChecked()]
        # el orden dice cuál manda: el que ya estaba, primero
        langs = [c for c in self.work.settings["langs"] if c in langs] + [c for c in langs if c not in self.work.settings["langs"]]
        self.work.settings = ocr.clean_settings({
            "langs": langs, "direction": self.direction.currentData(), "check": self.check.isChecked(), "reader": self.reader.currentData(),
            "steps": {a.data(): a.isChecked() for a in self.steps.actions()}})
        self.work.everything = self.everything.isChecked()
        self.show_langs()
        if self.n not in self.work.pages:
            self.open_page(self.n)
        elif self.enhanced.isChecked():
            self.paint()

    def show_langs(self):
        """Los idiomas elegidos y, antes de empezar a leer, si alguno está por descargar."""
        for action in self.langs.actions():
            action.setText(languages.described(action.data()))
        chosen = self.work.settings["langs"]
        self.langs_btn.setText(" + ".join(ocr.LANGUAGES[c] for c in chosen) + (" (por descargar)" if self.lost() else ""))
        self.langs_btn.setToolTip("\n".join(languages.described(c) for c in chosen))

    def known(self, n):
        """La hoja n corregida o, si ya se leyó con estos ajustes, la automática; None si aún no."""
        if n in self.work.pages:
            return self.work.pages[n]
        store = _ocr_store(self.pdf, ocr.settings_key(self.work.settings))
        found = store and store.get(f"hoja-{n}")
        return ocr.clean_page(json.loads(found)) if found else None

    def open_page(self, n):
        self.n = n
        self.number.blockSignals(True)
        self.number.setValue(n + 1)
        self.number.blockSignals(False)
        self.page = copy.deepcopy(self.known(n))
        self.draw_mode(False)
        self.fill()
        self.paint()

    def keep(self):
        """Lo que se ve pasa a ser lo que se usará de esta hoja."""
        self.work.pages[self.n] = copy.deepcopy(self.page)

    # --- Lo que se ve ---

    def paint(self):
        page = self.doc[self.n]
        pix = page.get_pixmap(dpi=DPI, alpha=False, colorspace=pymupdf.csRGB)
        if self.enhanced.isChecked():
            from PIL import Image
            im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            im = prepare.Prepared(im, self.work.settings["steps"], bool(self.page and self.page["vertical"])).image
            im = (im.rotate(-90, expand=True) if self.page and self.page["vertical"] else im).convert("RGB")
            width, height, data = im.width, im.height, im.tobytes()
        else:
            width, height, data = pix.width, pix.height, pix.samples
        scene = self.sheet.scene()
        scene.clear()
        scene.addPixmap(QPixmap.fromImage(QImage(data, width, height, width * 3, QImage.Format.Format_RGB888)))
        self.sheet.setSceneRect(0, 0, width, height)
        self.set_zoom()
        self.boxes()

    def set_zoom(self, *_):
        self.sheet.resetTransform()
        self.sheet.scale(self.zoom.value() / 100, self.zoom.value() / 100)

    def boxes(self):
        """Las zonas sobre la hoja y, en la elegida, el renglón."""
        scene, k = self.sheet.scene(), DPI / 72
        for item in scene.items():
            if isinstance(item, (QGraphicsRectItem, QGraphicsSimpleTextItem)):
                scene.removeItem(item)
        if not self.page:
            return
        colors, chosen, line = theme.colors(False), self.region_index(), self.line_index()  # sobre papel, siempre los del tema claro
        for n, region in enumerate(self.page["regions"]):
            tone = QColor(colors["acc"] if n == chosen else colors["muted"])
            pen = QPen(tone, 3 if n == chosen else 1.5, Qt.PenStyle.SolidLine if region["kind"] in (layout.TEXT, layout.TITLE) else Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            x0, y0, x1, y1 = (v * k for v in region["box"])
            scene.addRect(x0, y0, x1 - x0, y1 - y0, pen)
            label = scene.addSimpleText(str(n + 1))
            label.setBrush(QBrush(tone))
            label.setPos(max(0, x0 - 22), y0)
            for m, said in enumerate(region["lines"]):
                doubtful = said.get("sure", 1) < ocr.DOUBT
                if doubtful or (n, m) == (chosen, line):
                    fill = QColor(colors["acc"] if (n, m) == (chosen, line) else colors["warn"])
                    fill.setAlpha(60)
                    x0, y0, x1, y1 = (v * k for v in said["box"])
                    scene.addRect(x0, y0, x1 - x0, y1 - y0, QPen(Qt.PenStyle.NoPen), QBrush(fill))

    def fill(self, region=None, line=None):
        """La lista de zonas y renglones; deja elegido el que se dice."""
        self.tree.blockSignals(True)
        self.tree.clear()
        warn = QBrush(QColor(theme.colors(self.app.dark)["warn"]))
        for n, found in enumerate(self.page["regions"] if self.page else ()):
            top = QTreeWidgetItem(self.tree, [f"{n + 1} · {found['kind'].capitalize()}", ""])
            top.setData(0, ROLE, (n, None))
            for m, said in enumerate(found["lines"]):
                item = QTreeWidgetItem(top, [said["text"], f"{round(100 * said['sure'])} %" if "sure" in said else "—"])
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
                item.setData(0, ROLE, (n, m))
                if said.get("sure", 1) < ocr.DOUBT:
                    item.setForeground(1, warn)
            top.setExpanded(True)
        if region is not None and region < self.tree.topLevelItemCount():
            top = self.tree.topLevelItem(region)
            self.tree.setCurrentItem(top.child(line) if line is not None and line < top.childCount() else top)
        self.tree.blockSignals(False)
        self.tell()
        self.selected()

    def tell(self, text=""):
        if not text:
            if not self.page:
                text = "Esta hoja aún no se ha leído con estos ajustes."
            else:
                doubts = sum(said.get("sure", 1) < ocr.DOUBT for r in self.page["regions"]
                             if r["kind"] in (layout.TEXT, layout.TITLE) for said in r["lines"])
                whose = "Corregida a mano" if self.n in self.work.pages else "Lectura automática"
                text = f"{whose} · {convert.counted(doubts, 'duda', 'dudas') if doubts else 'sin dudas'}"
        self.status.setText(text)

    def _where(self):
        item = self.tree.currentItem()
        return item.data(0, ROLE) if item else (None, None)

    def region_index(self):
        return self._where()[0]

    def line_index(self):
        return self._where()[1]

    def selected(self):
        n = self.region_index()
        count = len(self.page["regions"]) if self.page else 0
        for button in (self.zone_btn, self.move_btn, self.drop_btn, self.kind):
            button.setEnabled(n is not None and not self.busy)
        self.up_btn.setEnabled(bool(n) and not self.busy)
        self.down_btn.setEnabled(n is not None and n < count - 1 and not self.busy)
        self.read_btn.setEnabled(not self.busy)
        self.new_btn.setEnabled(not self.busy)
        self.save_btn.setEnabled(not self.busy)
        self.auto_btn.setEnabled(self.n in self.work.pages and not self.busy)
        if n is not None:
            self.kind.setCurrentIndex(layout.KINDS.index(self.page["regions"][n]["kind"]))
        self.boxes()

    def pick_at(self, x, y):
        """Pulsar en la hoja elige su renglón, o su zona."""
        for n, region in enumerate(self.page["regions"] if self.page else ()):
            x0, y0, x1, y1 = region["box"]
            if x0 <= x <= x1 and y0 <= y <= y1:
                line = next((m for m, said in enumerate(region["lines"]) if said["box"][0] <= x <= said["box"][2] and said["box"][1] <= y <= said["box"][3]), None)
                top = self.tree.topLevelItem(n)
                self.tree.setCurrentItem(top.child(line) if line is not None else top)
                return

    # --- Cambios ---

    def typed(self, item, column):
        n, m = item.data(0, ROLE)
        if column == 0 and m is not None:
            self.page["regions"][n]["lines"][m].update(text=" ".join(item.text(0).split()), sure=1)
            self.keep()
            qtk.after(0, lambda: shiboken6.isValid(self.tree) and self.fill(n, m))  # la celda aún está cerrándose

    def set_kind(self, index):
        n = self.region_index()
        self.page["regions"][n]["kind"] = layout.KINDS[index]
        self.keep()
        self.fill(n)

    def shift(self, by):
        n, regions = self.region_index(), self.page["regions"]
        regions[n], regions[n + by] = regions[n + by], regions[n]
        self.keep()
        self.fill(n + by)

    def drop(self):
        n = self.region_index()
        self.page["regions"].pop(n)
        self.keep()
        self.fill(max(0, n - 1) if self.page["regions"] else None)

    def forget(self):
        self.work.pages.pop(self.n, None)
        self.open_page(self.n)

    def draw_mode(self, on):
        self.sheet.draw_mode(on)
        if not on:
            self.new_btn.setChecked(False)
            self.move_btn.setChecked(False)

    def draw(self, region):
        """Dibujar una zona nueva o, con region, otra vez el borde de esa."""
        self.redraw_zone = region
        on = not self.sheet.drawing
        self.draw_mode(on)
        if on:
            (self.new_btn if region is None else self.move_btn).setChecked(True)
            self.tell("Arrastra sobre la hoja para marcar la zona")
        else:
            self.tell()

    def zone_drawn(self, box):
        self.draw_mode(False)
        if self.page is None:
            rect = self.doc[self.n].rect
            self.page = {"size": [round(rect.width, 2), round(rect.height, 2)], "vertical": self.direction.currentData() == "vertical", "regions": []}
        regions = self.page["regions"]
        if self.redraw_zone is None:
            chosen = self.region_index()
            at = len(regions) if chosen is None else chosen + 1
            regions.insert(at, {"kind": layout.TEXT, "box": box, "lines": []})
        else:
            at = self.redraw_zone
            regions[at]["box"] = box
        self.keep()
        self.fill(at)
        if regions[at]["kind"] in (layout.TEXT, layout.TITLE):
            self.read_zone()

    # --- Leer ---

    def lost(self):
        """Idiomas de Tesseract por descargar; un complemento trae los suyos."""
        return [] if self.work.settings.get("reader") else ocr.missing(self.work.settings["langs"])

    def _start(self, args, done):
        """Lee en el proceso de trabajo; antes baja los idiomas que falten."""
        lost = self.lost()
        if lost and not messagebox.askyesno(TITLE, f"Hay que descargar {convert.counted(len(lost), 'idioma', 'idiomas')} del OCR (unos "
                                                   f"{languages.MB * len(lost)} MB, de Tesseract en GitHub). Se hace una vez.\n\n¿Descargar?", parent=self.win):
            return

        def finish(result):
            if not shiboken6.isValid(self.win):
                return
            self.set_busy(False)
            self.show_langs()  # lo que se haya descargado ya está instalado
            done(result)

        def failed(result):
            """Con un error la aplicación no llama a done: la ventana se desbloquea sola al ver que ya no hay trabajo."""
            if shiboken6.isValid(self.win) and self.busy:
                if self.app.done is None:
                    self.set_busy(False)
                    self.tell()
                else:
                    qtk.after(200, failed, None)
        if self.app.run(reading.read_file, (str(self.pdf), self.n, self.work.settings, *(args or (None, layout.TEXT)), lost), finish, busy="Leyendo la hoja…"):
            self.set_busy(True)
            self.tell("Descargando el idioma y leyendo…" if lost else "Leyendo…")
            qtk.after(200, failed, None)

    def set_busy(self, on):
        self.busy = on
        self.number.setEnabled(not on)
        self.tree.setEnabled(not on)
        self.selected()

    def read_page(self):
        if self.n in self.work.pages and not messagebox.askyesno(TITLE, "¿Leer otra vez la hoja? Se pierden sus correcciones.", parent=self.win):
            return

        def done(page):
            self.page = page
            self.keep()
            self.fill(0)
        self._start((), done)

    def read_zone(self):
        n = self.region_index()
        region = self.page["regions"][n]

        def done(found):
            region["lines"] = found["lines"]
            if region["kind"] not in (layout.TEXT, layout.TITLE):
                region["kind"] = layout.TEXT
            self.keep()
            self.fill(n)
        self._start((region["box"], region["kind"]), done)

    def doubt(self, way):
        """La duda siguiente o la anterior, también en las hojas de al lado ya leídas."""
        here = tuple(-1 if v is None else v for v in self._where())
        for step in range(self.doc.page_count):
            n = self.n + way * step
            if not 0 <= n < self.doc.page_count:
                break
            page = self.page if step == 0 else self.known(n)
            found = [(a, b) for a, r in enumerate(page["regions"] if page else ()) if r["kind"] in (layout.TEXT, layout.TITLE)
                     for b, said in enumerate(r["lines"]) if said.get("sure", 1) < ocr.DOUBT]
            if step == 0:
                found = [f for f in found if (f > here if way > 0 else f < here)]
            if found:
                if step:
                    self.open_page(n)
                self.fill(*found[0 if way > 0 else -1])
                self.tree.scrollToItem(self.tree.currentItem())
                x0, y0, x1, y1 = (v * DPI / 72 for v in self.page["regions"][self.region_index()]["lines"][self.line_index()]["box"])
                self.sheet.ensureVisible(QRectF(x0, y0, x1 - x0, y1 - y0))
                return
        self.tell("No quedan dudas en las hojas leídas")

    def save(self):
        """Escribe lo decidido junto al libro y lo vuelve a abrir con ello."""
        if self.app.done:
            return
        lost = self.lost()
        if lost:  # sin el idioma, el libro no se podría volver a leer
            self.tell("Antes hay que descargar el idioma: pulsa «Leer la hoja»")
            return
        try:
            self.work.save()
        except OSError as e:
            messagebox.showerror(TITLE, f"No se pudieron guardar las correcciones: {disk_reason(e)}", parent=self.win)
            return
        self.saved = self.state()
        self.win.close()
        self.app.open_path(str(self.pdf))
