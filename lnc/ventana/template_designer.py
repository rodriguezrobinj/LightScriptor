"""«Diseñar plantilla…»: la cabecera de los capítulos, la capitular, los recuadros, las notas y las letras del libro
elegidas con desplegables, sin CSS, con un capítulo de muestra al lado escrito por el propio write_epub. Las plantillas
con nombre se guardan en los ajustes (design_templates) y valen para cualquier libro; la aplicada va a la revisión y
la heredan los tomos nuevos de la serie (INHERITED)."""

import io
import re
import tempfile
from functools import lru_cache
from pathlib import Path

import pymupdf
import shiboken6
from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (QColorDialog, QComboBox, QFormLayout, QGridLayout, QLabel, QScrollArea,
                               QSizePolicy, QSplitter, QTabWidget, QToolButton, QVBoxLayout, QWidget)

from lnc.motor import convert
from lnc.qt import qtk

LABELS = (("align", "Alineación del título"), ("size", "Tamaño del título"), ("number", "Número del capítulo"),
          ("ornament", "Adorno bajo el título"), ("band", "Banda o marco del título"),
          ("opening", "Inicio del capítulo"), ("box", "Recuadros (estados, mensajes)"), ("note", "Notas"))
BODY_FONTS = ["Del lector"] + list(convert.FONTS)
SAMPLE_TITLE = "Capítulo 1: El archivo que respira"
SAMPLE = ("La lluvia no había parado en tres días cuando la puerta del archivo se abrió sin que nadie la tocara.",
          "—¿Hay alguien ahí? —preguntó Elian, con la linterna temblando entre los dedos.",
          "Nadie respondió. Solo el olor a papel viejo y, muy al fondo, una luz azul que parpadeaba sobre los estantes.")
THUMB_SIZE = (176, 176)


def design_state(template, font, heading_font):
    return {**convert.TEMPLATE_DEFAULTS, **convert.clean_template(template),
            "font": font if font in BODY_FONTS else "Del lector",
            "heading_font": heading_font if heading_font in convert.HEADING_FONT_CHOICES else "La del texto"}


@lru_cache(maxsize=len(convert.GALLERY))
def gallery_thumbnail(items):
    """Dibuja la misma apertura en todas las tarjetas para poder comparar los diseños."""
    state = dict(items)
    css = "body { margin: 0; font: 9pt serif; } h1 { margin: 0 0 0.5em; font-size: 1.4em; } p { margin: 0; }"
    if font := convert.FONTS.get(state["font"]):
        css += (f'@font-face {{ font-family: texto; src: url("{font}-400-normal.ttf"); }}'
                f'@font-face {{ font-family: texto; src: url("{font}-700-normal.ttf"); font-weight: bold; }}'
                'body { font-family: texto, serif; }')
    if heading := convert.HEADING_FONTS.get(state["heading_font"]):
        css += f'@font-face {{ font-family: titulo; src: url("{heading}"); }} h1 {{ font-family: titulo, serif; }}'
    css += convert.template_css(state).replace("h1 .num", "h1 span.num")
    # MuPDF necesita el salto explícito y el fondo de la cinta sobre blanco.
    title = convert._chapter_heading(SAMPLE_TITLE)
    if state["number"] == "Oculto":
        title = re.sub(r'<span class="num">.*?</span> ', "", title)
    else:
        title = title.replace("</span> <span", "</span><br/><span", 1)
    if state["ornament"] == "Línea":  # MuPDF no dibuja un ::after vacío: la línea va en su propio elemento
        css = css.replace("h1::after", "div.linea")
        title = title.replace("</h1>", '<div class="linea"></div></h1>')
    elif state["ornament"] != "Ninguno":
        title = title.replace("</h1>", "<br/></h1>")
    if state["band"] == "Cinta":
        rgb = bytes.fromhex(state["color"][1:])
        paper = "#" + "".join(f"{round(255 * 0.87 + channel * 0.13):02x}" for channel in rgb)
        css = re.sub(r"rgba\([^)]+\)", paper, css)
    paragraph = SAMPLE[0].split(" cuando")[0] + "."
    if "Capitular" in state["opening"]:
        css = css.replace("h1 + p::first-letter", ".capitular").replace("float: left; ", "")
        paragraph = f'<span class="capitular">{paragraph[0]}</span>{paragraph[1:]}'
    # un recuadro y una nota cortos: las tarjetas también enseñan cómo quedan
    samples = ('<div class="marco"><p>Nivel 12 · HP 340/340</p></div>'
               '<div class="marco nota"><p>Nota: «ruinas» es iseki.</p></div>')
    story = pymupdf.Story(f"{title}<p>{paragraph}</p>{samples}", user_css=css, archive=pymupdf.Archive(str(convert.FONT_DIR)))
    rect = pymupdf.Rect(0, 0, *THUMB_SIZE)
    pdf = io.BytesIO()
    with pymupdf.DocumentWriter(pdf) as writer:
        story.place(rect + (8, 8, -8, -8))
        story.draw(writer.begin_page(rect))
        writer.end_page()
    with pymupdf.open(stream=pdf.getvalue(), filetype="pdf") as doc:
        pixels = doc[0].get_pixmap(matrix=pymupdf.Matrix(2, 2))
    pixmap = QPixmap()
    pixmap.loadFromData(pixels.tobytes("png"))
    pixmap.setDevicePixelRatio(2)
    return pixmap


def sample_book(book):
    """Un capítulo para la muestra: el primero del libro (título y tres párrafos), con un recuadro de estado y una nota
    de ejemplo; sin libro o sin capítulos, uno inventado."""
    blocks = []
    if book and book.candidates:
        start = book.candidates[0]
        blocks = [book.blocks[start]] + [b for b in book.blocks[start + 1:start + 40] if b.kind == "p"
                                         and not b.align.startswith(("frame", "list-"))][:3]
    if len(blocks) < 2:
        blocks = [convert.Block("heading", 1, SAMPLE_TITLE)] + [
            convert.Block("p", 1, text) for text in SAMPLE]
    blocks += [convert.Block("p", 1, "【Estado】 Nivel 12 · HP 340/340 · MP 95/120", align="frame-left"),
               convert.Block("p", 1, "Habilidad nueva: «Lectura de ruinas»", align="frame-left"),
               convert.Block("p", 1, "Nota del traductor: «ruinas» traduce el japonés iseki.", align="frame-left:nota")]
    return convert.Book(book.title if book else "Muestra", "", book.cover if book else b"", blocks, [0])


class TemplateDesigner:
    """Galería y ajustes a la izquierda, muestra del libro a la derecha."""

    def __init__(self, owner):
        self.owner, self.closed = owner, False
        fields = owner.fields()
        self.state = design_state(owner.template, fields["font"].get(), fields["heading_font"].get())
        self.tmp = tempfile.TemporaryDirectory(prefix="lnc-plantilla-")
        parent = owner.text_editor.win if getattr(owner, "text_editor", None) and not owner.text_editor.closed else None
        win, column = owner.dialog("Diseñar plantilla", modal=True, parent=parent)
        self.win = win
        win.resize(1100, 680)
        win.on_reject = self.cancel
        split = QSplitter(Qt.Orientation.Horizontal)
        column.addWidget(split, 1)

        tabs = QTabWidget()
        self.gallery_cards = {}
        tabs.addTab(self.build_gallery(), "Galería")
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
        tabs.addTab(left, "Personalizar")
        split.addWidget(tabs)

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
            missing.setWordWrap(True)
            pane.addWidget(missing, 1)
        split.addWidget(right)
        split.setSizes([440, 660])
        column.addLayout(qtk.row(1, qtk.button("Aplicar al libro", self.accept, "primary"),
                                 qtk.button("Cancelar", self.cancel)))
        self.timer = QTimer(win)
        self.timer.setSingleShot(True)
        self.timer.setInterval(150)  # varios cambios seguidos, una sola muestra
        self.timer.timeout.connect(self.refresh)
        self.sync()
        win.show()
        self.timer.start()
        qtk.after(16, self.fill_thumbnail, iter(self.gallery_cards.values()))

    def build_gallery(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        cards = QWidget()
        grid = QGridLayout(cards)
        for index, (name, preset) in enumerate(convert.GALLERY.items()):
            state = design_state(preset["template"], preset["font"], preset["heading_font"])
            card = QToolButton(objectName="tool")
            card.setAccessibleName(name)
            card.setAccessibleDescription(preset["description"])
            card.setCheckable(True)
            card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            card.clicked.connect(lambda _, selected=state: self.load_gallery(selected))
            layout = QVBoxLayout(card)
            thumb = QLabel()
            thumb.setFixedSize(*THUMB_SIZE)
            layout.addWidget(thumb, alignment=Qt.AlignmentFlag.AlignHCenter)
            title = QLabel(name)
            font = title.font()
            font.setBold(True)
            title.setFont(font)
            description = QLabel(preset["description"], objectName="muted")
            description.setWordWrap(True)
            for label in (thumb, title, description):
                label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            layout.addWidget(title)
            layout.addWidget(description)
            layout.addStretch()
            card.setMinimumWidth(layout.minimumSize().width())
            card.setFixedHeight(layout.totalHeightForWidth(card.minimumWidth()) + 4)
            grid.addWidget(card, index // 2, index % 2)
            self.gallery_cards[name] = card, thumb, state
        grid.setRowStretch(grid.rowCount(), 1)
        scroll.setWidget(cards)
        scroll.setMinimumWidth(grid.minimumSize().width() + scroll.verticalScrollBar().sizeHint().width())
        return scroll

    def fill_thumbnail(self, cards):
        if self.closed or not shiboken6.isValid(self.win):
            return
        item = next(cards, None)
        if item is not None:
            _, thumb, state = item
            thumb.setPixmap(gallery_thumbnail(tuple(sorted(state.items()))))
            qtk.after(16, self.fill_thumbnail, cards)

    def load_gallery(self, state):
        self.saved_box.setCurrentIndex(0)
        self.load_state(state)

    def template(self):
        """La plantilla tal cual va a write_epub y a la revisión (sin las letras, que son opciones aparte)."""
        return convert.clean_template(self.state)

    def sync(self):
        for key, box in self.boxes.items():
            with QSignalBlocker(box):
                box.setCurrentText(self.state[key])
        for card, _, state in self.gallery_cards.values():
            card.setChecked(self.state == state)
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
        self.load_state(design_state(raw, raw.get("font"), raw.get("heading_font")))

    def load_state(self, state):
        self.state = state.copy()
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
