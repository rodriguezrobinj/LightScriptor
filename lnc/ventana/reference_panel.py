"""«Diseñar plantilla… → PDF y Word»: importar el estilo de un documento y verlo al lado del resultado. Leer y maquetar
van en el proceso de trabajo (lnc.sesion.reference); aquí solo se elige y se muestra."""

from pathlib import Path

import shiboken6
from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QLineEdit, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from lnc.motor import convert
from lnc.motor.design.reference import BANDS
from lnc.qt import qtk
from lnc.qt.qtk import filedialog, messagebox
from lnc.sesion import reference as jobs
from lnc.sesion.conversion import _pdf_options

PLACES = {"header": "Encabezado", "footer": "Pie", "folio": "Número de página"}
VIEW_NAMES = ("Inicio de capítulo", "Página par", "Página impar")
NO_MODEL = "Aquí se verá la página del PDF importado."
NO_WORD = "Sus páginas las dibuja Microsoft Word, que no está en este equipo o no pudo abrir el archivo. El resultado sale de sus estilos."
NO_SAVED = "El documento original no se guarda con la plantilla. Vuelve a importarlo para compararlo."


def band_label(key):
    """«Encabezado 2 (pares)» para even_header2."""
    side = key.removeprefix("even_")
    number = side[-1] if side[-1].isdigit() else ""
    return PLACES[side.removesuffix(number)] + (f" {number}" if number else "") + (" (pares)" if side != key else "")


def _number(value):
    return f"{round(value, 1):g}".replace(".", ",")


def summary(ref):
    """Lo importado, en una línea por estilo y otra para la hoja."""
    lines = []
    titles = ("Número del capítulo", "Nombre del capítulo") if "name" in ref else ("Título", "")
    for key, name in (("p", "Texto"), ("h1", titles[0]), ("name", titles[1]), ("h2", "Subtítulo")):
        if row := ref.get(key):
            look = [row.get("family", ""), f"{_number(row['size'])} pt" if "size" in row else "",
                    f"interlineado {_number(row['leading'] * row['size'])} pt" if "leading" in row and "size" in row else "",
                    "negrita" if row.get("bold") else "", "cursiva" if row.get("italic") else "",
                    "subrayado" if row.get("underline") else ""]
            lines.append(f"{name} · " + ", ".join(filter(None, look)))
    page = ref.get("p", {})
    if "paper_width" in page:
        w, h = page["paper_width"], page["paper_height"]
        mm = lambda points: str(round(points * 25.4 / 72))
        lines.append(f"Hoja · {mm(w)} × {mm(h)} mm; márgenes: " + ", ".join(
            f"{mm(page[key] * whole)} {name}" for key, whole, name in (
                ("top", h, "arriba"), ("bottom", h, "abajo"), ("left", w, "izquierda"), ("right", w, "derecha")) if key in page))
    return "\n".join(lines)


class _Page(QLabel):
    """Una página entera, ajustada al hueco que tenga."""

    def __init__(self, name):
        super().__init__()
        self.setAccessibleName(name)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        self.setMinimumSize(160, 200)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.whole = QPixmap()

    def show_page(self, data, message=""):
        self.whole = QPixmap()
        if data:
            self.whole.loadFromData(data)
        self.setText("" if data else message)
        self.fit()

    def fit(self):
        if not self.whole.isNull():
            ratio = self.devicePixelRatioF()
            picture = self.whole.scaled(self.size() * ratio, Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation)
            picture.setDevicePixelRatio(ratio)
            self.setPixmap(picture)

    def event(self, event):
        if event.type() == QEvent.Type.Resize:
            self.fit()
        return super().event(event)


class ReferencePanel:
    """tab: la pestaña con lo importado; pages: la comparación, que ocupa el sitio de la muestra del EPUB."""

    def __init__(self, designer):
        self.designer, self.owner = designer, designer.owner
        self.model, self.result, self.name = {}, {}, ""
        self.source, self.missing, self.sought = None, [], ()  # (modelo, su Word), sus letras que faltan y las ya buscadas
        self.busy = self.stale = False
        self.tab, self.pages = self._form(), self._comparison()
        self.timer = QTimer(self.tab)  # varios cambios seguidos, una sola página
        self.timer.setSingleShot(True)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.refresh)

    @property
    def ref(self):
        return self.designer.state.get("reference", {})

    def _form(self):
        panel = QWidget()
        self.form = layout = QFormLayout(panel)
        hint = QLabel("Elige un PDF o un Word como modelo. El PDF nuevo sale con su hoja, márgenes, letras, títulos, "
                      "encabezados y pies. Si tienes los dos del mismo libro, combínalos. Un PDF escaneado se lee con OCR y "
                      "puede tardar un par de minutos. El EPUB toma solo los estilos del texto: las páginas las pone el lector.")
        hint.setWordWrap(True)
        layout.addRow(hint)
        self.buttons = (qtk.button("PDF o Word…", lambda: self.read(False)), qtk.button("PDF + Word…", lambda: self.read(True)),
                        qtk.button("Quitar", self.clear))
        layout.addRow(qtk.row(*self.buttons, 1))
        self.info = QLabel()
        self.fonts = QLabel(objectName="warn")
        for label in (self.info, self.fonts):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            layout.addRow(label)
        self.fonts.hide()
        self.get_fonts = qtk.button("Buscar en Google Fonts", self.fetch)
        self.get_fonts.setToolTip("Descarga la letra gratuita que se llame igual y vuelve a leer el modelo. Solo se envía su nombre.")
        layout.addRow(self.get_fonts)
        layout.setRowVisible(self.get_fonts, False)
        self.band_boxes = {}
        for key in sorted(BANDS, key=lambda k: k.startswith("even_")):
            box = self.band_boxes[key] = QLineEdit()
            box.setMaxLength(180)
            box.textEdited.connect(lambda text, k=key: self.edit_band(k, text))
            layout.addRow(band_label(key) + ":", box)
        self.fields = QLabel("Se rellenan solos: {page}, {pages}, {title}, {chapter}, {chapter_number}, {author} y {series}. Lo "
                             "demás es texto fijo del modelo: revisa que valga para tu libro.", objectName="muted")
        self.fields.setWordWrap(True)
        layout.addRow(self.fields)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(panel)
        return scroll

    def _comparison(self):
        pages = QWidget()
        column = QVBoxLayout(pages)
        column.setContentsMargins(0, 0, 0, 0)
        self.view_box = QComboBox()
        self.view_box.addItems(VIEW_NAMES)
        self.view_box.setAccessibleName("Página que se compara")
        self.view_box.activated.connect(lambda _: self.show_pages())
        self.note = QLabel("", objectName="muted")
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        head = qtk.row(QLabel("Comparar:"), self.view_box, self.note)
        head.setStretch(2, 1)
        column.addLayout(head)
        self.model_page, self.result_page = _Page("Página del modelo"), _Page("Página del resultado")
        sides = qtk.row()
        for title, page in (("Modelo", self.model_page), ("Resultado con tu libro", self.result_page)):
            side = QVBoxLayout()
            side.addWidget(QLabel(title, objectName="section"), alignment=Qt.AlignmentFlag.AlignHCenter)
            side.addWidget(page, 1)
            sides.addLayout(side, 1)
        column.addLayout(sides, 1)
        return pages

    # Importar

    def read(self, paired):
        types = [("PDF", "*.pdf"), ("Word", "*.docx")]
        path = filedialog.askopenfilename(title="Importar estilos", parent=self.designer.win,
                                          filetypes=types[:1] if paired else [("PDF y Word", "*.pdf *.docx"), *types])
        companion = path and paired and filedialog.askopenfilename(
            title="Word del mismo libro", filetypes=types[1:], parent=self.designer.win)
        if path and (companion or not paired):
            self.load(path, companion or None)

    def fetch(self):
        self.load(*self.source, letters=[name.split(" (sale ")[0] for name in self.missing])

    def load(self, path, companion, letters=()):
        def done(found):
            if "error" in found:
                failed = f"No se pudo usar «{Path(path).name}» como modelo.\n\n" if not letters else ""
                messagebox.showerror("Importar estilos", failed + found["error"], parent=self.designer.win)
                return
            self.designer.use_reference(found["reference"])
            self.timer.stop()  # su página ya viene hecha
            self.name, self.model = Path(path).name, found["model"]
            self.source, self.sought = (path, companion), letters
            self.show_result(found)

        self._run(done, f"Leyendo «{Path(path).name}»…", path, companion, letters)

    def forget(self):
        """Otra plantilla: ni el modelo ni el resultado de antes son suyos."""
        self.model, self.result, self.name = {}, {}, ""
        self.source = None
        self.show_missing([])
        self.timer.start()

    def refresh(self):
        """Maqueta otra vez la muestra con lo cambiado."""
        if self.designer.closed or not shiboken6.isValid(self.tab) or not self.ref:
            return
        if not self.pages.isVisible():  # con otra pestaña delante, al volver (TemplateDesigner.show_side)
            self.result = {}
            return
        if self.busy or self.owner.done:  # cuando acabe lo que está en marcha
            self.stale = True
            qtk.after(400, self._catch_up)
            return
        self._run(self.show_result, "Maquetando la muestra…")

    def _catch_up(self):
        if self.stale and shiboken6.isValid(self.tab):
            self.stale = False
            self.refresh()

    def _run(self, done, busy, path=None, companion=None, letters=()):
        if self.busy or self.owner.done:
            self.note.setText("Espera a que termine el trabajo en curso.")
            return
        state = {name: var.get() for name, var in self.owner.fields().items()}
        options = {**self.designer.options(), **_pdf_options(state)}

        def finished(result):
            if not self.designer.closed and shiboken6.isValid(self.tab):
                self._enable(True)
                self.show_pages()
                done(result)

        if self.owner.run(jobs.compare, (jobs.sample(self.owner.book), options, path, companion, letters), finished, report=True,
                          busy=busy, parent=self.designer.win):
            self._enable(False)
            qtk.after(300, self._watch)

    def _watch(self):
        """Un trabajo cancelado o con error no avisa a quien lo pidió."""
        if self.designer.closed or not shiboken6.isValid(self.tab) or not self.busy:
            return
        if self.owner.done:
            qtk.after(300, self._watch)
            return
        self._enable(True)
        self.show_pages()

    def _enable(self, on):
        self.busy = not on
        for button in (*self.buttons, self.get_fonts):
            button.setEnabled(on)

    def stop(self):
        """El diálogo se cierra: lo que esté maquetando ya no se va a ver."""
        self.timer.stop()
        if self.busy:
            self.owner.cancel_work()

    # Mostrar

    def edit_band(self, key, text):
        ref = self.designer.state.setdefault("reference", {})
        row = ref.setdefault(key, {})
        row["text"] = text
        row.pop("runs", None)  # sus trozos de otro color eran del texto de antes
        self.timer.start()

    def clear(self):
        self.forget()
        self.designer.use_reference(None)

    def show_result(self, found):
        self.result = found["result"]
        self.show_missing(found["fonts"])
        self.show_pages()

    def show_missing(self, missing):
        self.missing = missing
        self.fonts.setText("Este equipo no tiene o no puede incrustar: " + ", ".join(missing) + ". El PDF lleva otra letra en "
                           "su lugar; " + "no está en Google Fonts: " * bool(self.sought) + "instálala y vuelve a importar." if missing else "")
        self.fonts.setVisible(bool(missing))
        self.form.setRowVisible(self.get_fonts, bool(missing and self.source and not self.sought))

    def show_pages(self):
        view = jobs.VIEWS[self.view_box.currentIndex()]
        waiting = "Maquetando…" if self.ref else "Importa un PDF o un Word para ver el resultado con tu libro."
        self.result_page.show_page(self.result.get(view), waiting)
        word = self.name.lower().endswith(".docx")
        self.model_page.show_page(self.model.get(view), NO_WORD if word else "El modelo no tiene una página así." if self.model
                                  else NO_SAVED if self.ref else NO_MODEL)
        self.note.setText(self.name)

    def sync(self):
        """Pone en la pestaña lo que hay en la plantilla."""
        ref = self.ref
        self.info.setText(summary(ref) or "Sin estilos importados.")
        for key, box in self.band_boxes.items():
            if not box.hasFocus() or not ref:
                box.setText(ref.get(key, {}).get("text", ""))
            row = ref.get(key, {})
            box.setPlaceholderText("Solo su dibujo" if row.get("image") else "Sin texto")
            self.form.setRowVisible(box, bool(row))
        self.form.setRowVisible(self.fields, any(key in ref for key in BANDS))
        self.buttons[-1].setVisible(bool(ref))
        self.show_pages()
