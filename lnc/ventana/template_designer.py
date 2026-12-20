"""«Diseñar plantilla…»: la cabecera de los capítulos, la capitular, los recuadros, las notas y las letras del libro
elegidas con desplegables, sin CSS, con un capítulo de muestra al lado escrito por el propio write_epub. Las plantillas
con nombre se guardan en los ajustes (design_templates) y valen para cualquier libro; la aplicada va a la revisión y
la heredan los tomos nuevos de la serie (INHERITED)."""

import tempfile
from pathlib import Path

import shiboken6
from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QColorDialog, QComboBox, QFormLayout, QLabel, QSplitter, QVBoxLayout, QWidget

from lnc.motor import convert
from lnc.qt import qtk

LABELS = (("align", "Alineación del título"), ("size", "Tamaño del título"), ("number", "Número del capítulo"),
          ("ornament", "Adorno bajo el título"), ("band", "Banda o marco del título"),
          ("opening", "Inicio del capítulo"), ("box", "Recuadros (estados, mensajes)"), ("note", "Notas"))
BODY_FONTS = ["Del lector"] + list(convert.FONTS)
SAMPLE = ("La lluvia no había parado en tres días cuando la puerta del archivo se abrió sin que nadie la tocara.",
          "—¿Hay alguien ahí? —preguntó Elian, con la linterna temblando entre los dedos.",
          "Nadie respondió. Solo el olor a papel viejo y, muy al fondo, una luz azul que parpadeaba sobre los estantes.")


def sample_book(book):
    """Un capítulo para la muestra: el primero del libro (título y tres párrafos), con un recuadro de estado y una nota
    de ejemplo; sin libro o sin capítulos, uno inventado."""
    blocks = []
    if book and book.candidates:
        start = book.candidates[0]
        blocks = [book.blocks[start]] + [b for b in book.blocks[start + 1:start + 40] if b.kind == "p"
                                         and not b.align.startswith(("frame", "list-"))][:3]
    if len(blocks) < 2:
        blocks = [convert.Block("heading", 1, "Capítulo 1: El archivo que respira")] + [
            convert.Block("p", 1, text) for text in SAMPLE]
    blocks += [convert.Block("p", 1, "【Estado】 Nivel 12 · HP 340/340 · MP 95/120", align="frame-left"),
               convert.Block("p", 1, "Habilidad nueva: «Lectura de ruinas»", align="frame-left"),
               convert.Block("p", 1, "Nota del traductor: «ruinas» traduce el japonés iseki.", align="frame-left:nota")]
    return convert.Book(book.title if book else "Muestra", "", book.cover if book else b"", blocks, [0])


class TemplateDesigner:
    """El diálogo: desplegables a la izquierda, la muestra en Chromium a la derecha (sin Chromium, un aviso)."""

    def __init__(self, owner):
        self.owner, self.closed = owner, False
        fields = owner.fields()
        self.state = {**convert.TEMPLATE_DEFAULTS, **convert.clean_template(owner.template),
                      "font": fields["font"].get() if fields["font"].get() in BODY_FONTS else "Del lector",
                      "heading_font": (fields["heading_font"].get()
                                       if fields["heading_font"].get() in convert.HEADING_FONT_CHOICES else "La del texto")}
        self.tmp = tempfile.TemporaryDirectory(prefix="lnc-plantilla-")
        parent = owner.text_editor.win if getattr(owner, "text_editor", None) and not owner.text_editor.closed else None
        win, column = owner.dialog("Diseñar plantilla", modal=True, parent=parent)
        self.win = win
        win.resize(1100, 680)
        win.on_reject = self.cancel
        split = QSplitter(Qt.Orientation.Horizontal)
        column.addWidget(split, 1)

        left = QWidget()
        form = QFormLayout(left)
        self.saved_box = QComboBox()
        self.saved_box.setToolTip("Plantillas guardadas: valen para cualquier libro")
        self.fill_saved()
        self.saved_box.activated.connect(lambda _: self.load_saved(self.saved_box.currentText()))
        form.addRow("Plantilla:", self.saved_box)
        form.addRow(qtk.row(qtk.button("Guardar como…", self.save_as), qtk.button("Borrar", self.delete_saved), 1))
        self.boxes = {}
        for key, label in LABELS:
            box = QComboBox()
            box.addItems(list(convert.TEMPLATE_CHOICES[key]))
            box.activated.connect(lambda _, k=key, b=box: self.set(k, b.currentText()))
            self.boxes[key] = box
            form.addRow(label + ":", box)
        for key, label, items in (("font", "Letra del texto", BODY_FONTS),
                                  ("heading_font", "Letra de los títulos", convert.HEADING_FONT_CHOICES)):
            box = QComboBox()
            box.addItems(items)
            box.activated.connect(lambda _, k=key, b=box: self.set(k, b.currentText()))
            self.boxes[key] = box
            form.addRow(label + ":", box)
        self.color_btn = qtk.button("", self.pick_color)
        self.color_btn.setToolTip("Color de los títulos, su adorno y la capitular")
        form.addRow("Color:", qtk.row(self.color_btn, qtk.button("Sin color", lambda: self.set("color", "")), 1))
        hint = QLabel("Se aplica a este libro y la heredan los tomos nuevos de la serie. Para llevarla a los tomos ya "
                      "revisados: «Igualar diseño» en la pantalla de inicio.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        form.addRow(hint)
        split.addWidget(left)

        from lnc.editor import webview
        self.view = webview.EpubView() if webview.available() else None
        right = QWidget()
        pane = QVBoxLayout(right)
        pane.setContentsMargins(0, 0, 0, 0)
        if self.view is not None:
            pane.addWidget(self.view, 1)
        else:
            missing = QLabel("La vista previa necesita Chromium, que no está disponible en este equipo.")
            missing.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pane.addWidget(missing, 1)
        split.addWidget(right)
        split.setSizes([400, 700])
        column.addLayout(qtk.row(1, qtk.button("Aplicar al libro", self.accept, "primary"),
                                 qtk.button("Cancelar", self.cancel)))
        self.timer = QTimer(win)
        self.timer.setSingleShot(True)
        self.timer.setInterval(150)  # varios cambios seguidos, una sola muestra
        self.timer.timeout.connect(self.refresh)
        self.sync()
        self.refresh()
        win.show()

    def template(self):
        """La plantilla tal cual va a write_epub y a la revisión (sin las letras, que son opciones aparte)."""
        return convert.clean_template(self.state)

    def sync(self):
        for key, box in self.boxes.items():
            with QSignalBlocker(box):
                box.setCurrentText(self.state[key])
        color = self.state.get("color") or ""
        self.color_btn.setText(color or "Elegir…")
        ink = "#ffffff" if color and QColor(color).lightness() < 140 else "#000000"  # se lee sobre cualquier color
        self.color_btn.setStyleSheet(f"background-color: {color}; color: {ink};" if color else "")

    def set(self, key, value):
        self.state[key] = value
        self.sync()
        self.timer.start()

    def pick_color(self):
        chosen = QColorDialog.getColor(QColor(self.state.get("color") or "#8b1a1a"), self.win, "Color de los títulos")
        if chosen.isValid():
            self.set("color", chosen.name())

    def options(self):
        """Opciones de write_epub de la muestra: las del libro con la plantilla y las letras elegidas."""
        options = self.owner.write_options([])
        options.update(template=self.template(), font=self.state["font"] if self.state["font"] in convert.FONTS else "",
                       heading_font=self.state["heading_font"] if self.state["heading_font"] in convert.HEADING_FONTS
                       else "", shrink=False, trim=False, epub2=False, kepub=False, credits=False, contents=False,
                       synopsis=False, logo="", preview=True)
        return options

    def refresh(self):
        """Reescribe la muestra y la enseña."""
        if self.closed or not shiboken6.isValid(self.win) or self.view is None:
            return
        part = sample_book(self.owner.book)
        out = Path(self.tmp.name) / "muestra.epub"
        convert.write_epub(part, [(0, convert._plain(part.blocks[0]))], out, **self.options())
        data = out.read_bytes()
        from lnc.editor import webview
        self.view.show_file(data, webview.section_path(data), None, dark=False)

    def saved(self):
        found = self.owner.settings.get("design_templates")
        return found if isinstance(found, dict) else {}

    def fill_saved(self):
        with QSignalBlocker(self.saved_box):
            self.saved_box.clear()
            self.saved_box.addItems(["(sin guardar)"] + sorted(self.saved()))

    def load_saved(self, name):
        raw = self.saved().get(name)
        if not isinstance(raw, dict):
            return
        self.state = {**convert.TEMPLATE_DEFAULTS, **convert.clean_template(raw),
                      "font": raw.get("font") if raw.get("font") in BODY_FONTS else "Del lector",
                      "heading_font": (raw.get("heading_font") if raw.get("heading_font") in convert.HEADING_FONT_CHOICES
                                       else "La del texto")}
        self.sync()
        self.timer.start()

    def save_as(self):
        current = self.saved_box.currentText() if self.saved_box.currentIndex() > 0 else ""
        name = qtk.ask_line(self.win, "Guardar plantilla", "Nombre de la plantilla:", current)
        name = (name or "").strip()
        if not name:
            return
        if name in self.saved() and name != current and not qtk.messagebox.askyesno(
                "Guardar plantilla", f"Ya hay una plantilla «{name}». ¿Reemplazarla?", parent=self.win):
            return
        self.owner.settings.setdefault("design_templates", {})[name] = {
            **self.template(), "font": self.state["font"], "heading_font": self.state["heading_font"]}
        self.owner.save_settings()
        self.fill_saved()
        self.saved_box.setCurrentText(name)

    def delete_saved(self):
        name = self.saved_box.currentText()
        if self.saved_box.currentIndex() <= 0 or not qtk.messagebox.askyesno(
                "Borrar plantilla", f"¿Borrar la plantilla «{name}»? El libro que ya la usa no cambia.", parent=self.win):
            return
        self.saved().pop(name, None)
        self.owner.save_settings()
        self.fill_saved()

    def accept(self):
        """La plantilla y las letras, al libro: revisión, vista previa de la ventana y del editor."""
        owner = self.owner
        owner.template = self.template()
        fields = owner.fields()
        fields["font"].set(self.state["font"])
        fields["heading_font"].set(self.state["heading_font"])
        owner.save_review()
        owner.update_preview()
        editor = getattr(owner, "text_editor", None)
        if editor is not None and not editor.closed:
            editor.files_written = False
            editor.sync_design_controls()
            editor._redraw_css_previews()
        owner.status.setText("Plantilla de diseño aplicada al libro")
        self.cancel()

    def cancel(self):
        self.closed = True
        self.timer.stop()
        self.win.on_reject = None
        self.win.close()
        try:
            self.tmp.cleanup()
        except OSError:
            pass


def show(owner):
    """Abre «Diseñar plantilla…» para el libro abierto."""
    return TemplateDesigner(owner)
