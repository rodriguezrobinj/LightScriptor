"""«Diseñar plantilla…»: la cabecera de los capítulos, la capitular, los recuadros, las notas y las letras del libro
elegidas con desplegables, sin CSS, con un capítulo de muestra al lado escrito por el propio write_epub. Las plantillas
con nombre se guardan en los ajustes (design_templates) y valen para cualquier libro; la aplicada va a la revisión y
la heredan los tomos nuevos de la serie (INHERITED)."""

import io
import re
import tempfile
import zipfile
from functools import lru_cache
from pathlib import Path

import pymupdf
import shiboken6
from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QFormLayout, QGridLayout, QLabel, QLineEdit, QPlainTextEdit,
                               QScrollArea, QSizePolicy, QSplitter, QTabWidget, QToolButton, QVBoxLayout, QWidget)

from lnc.motor import convert, design
from lnc.motor.design.import_reference import import_reference
from lnc.motor.design.reference import BANDS
from lnc.qt import qtk
from lnc.qt.qtk import filedialog, messagebox
from lnc.sesion.conversion import _write_options
from lnc.sesion.fields import HEADING_OWN

LABELS = (("align", "Alineación del título"), ("size", "Tamaño del título"), ("number", "Número del capítulo"),
          ("ornament", "Adorno bajo el título"), ("band", "Banda o marco del título"),
          ("opening", "Inicio del capítulo"), ("box", "Recuadros (estados, mensajes)"), ("note", "Notas"),
          ("line_height", "Interlineado"), ("paragraph_gap", "Espacio entre párrafos"))
BODY_FONTS = ["Del lector"] + list(convert.FONTS)
THEME_TYPES = [("Tema de LightScriptor", "*.lnstyle")]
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
    css += design.degrade(convert.template_css(state), "preview").replace("h1 .num", "h1 span.num")
    # MuPDF necesita el salto explícito.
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
        # La letra de un archivo no está en las listas: sin esto, Aplicar la cambiaba por la del lector
        self.files = {"font": fields["font_file"].get(), "heading_font": fields["heading_font_file"].get()}
        if self.files["font"] and Path(self.files["font"]).name == fields["font"].get():
            self.state["font"] = fields["font"].get()
        if self.files["heading_font"] and fields["heading_font"].get() == HEADING_OWN:
            self.state["heading_font"] = HEADING_OWN
        self.audits = {}  # avisos del EPUB de entrada: abrirlo en cada cambio frenaba el diálogo
        self.extra, self.imported = {}, []  # lo que trae un tema además de la plantilla: opciones y estilos con nombre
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
        custom = QScrollArea()  # entera pedía 640 px de alto: al 125 % (582 px) «Aplicar al libro» quedaba fuera
        custom.setWidgetResizable(True)
        custom.setWidget(left)
        tabs.addTab(custom, "Personalizar")
        tabs.addTab(self.reference_panel(), "PDF y Word")
        tabs.addTab(self.build_compat(), "Compatibilidad")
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
        self.note = QLabel("", objectName="muted")  # lo que cambia el tema importado además de la plantilla
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        self.note.hide()
        column.addWidget(self.note)
        column.addLayout(qtk.row(qtk.button("Importar estilos…", lambda: tabs.setCurrentWidget(self.reference_tab)),
                                 qtk.button("Importar tema (.lnstyle)…", self.import_theme),
                                 qtk.button("Exportar tema (.lnstyle)…", self.export_theme), 1,
                                 qtk.button("Aplicar al libro", self.accept, "primary"),
                                 qtk.button("Cancelar", self.cancel)))
        self.timer = QTimer(win)
        self.timer.setSingleShot(True)
        self.timer.setInterval(150)  # varios cambios seguidos, una sola muestra
        self.timer.timeout.connect(self.refresh)
        self.sync()
        win.show()
        self.timer.start()
        qtk.after(16, self.fill_thumbnail, iter(self.gallery_cards.values()))

    def reference_panel(self):
        panel = QWidget()
        layout = QFormLayout(panel)
        hint = QLabel("Elige un PDF o DOCX como modelo. Si tienes ambos, combina el diseño del PDF con los "
                      "estilos de Word. Se analizan hasta 32 páginas del PDF. Los encabezados, las imágenes "
                      "de margen y los números se conservan en PDF y Word. El lector EPUB gestiona la paginación.")
        hint.setWordWrap(True)
        layout.addRow(hint)
        layout.addRow(qtk.row(qtk.button("PDF o DOCX…", lambda: self.read_reference(False)),
                              qtk.button("PDF + DOCX…", lambda: self.read_reference(True)), 1))
        self.reference_info = QLabel()
        self.reference_info.setWordWrap(True)
        self.reference_info.setTextFormat(Qt.TextFormat.PlainText)
        layout.addRow(self.reference_info)
        self.band_boxes = {}
        for key, label in zip(BANDS, ("Encabezado", "Pie", "Encabezado par", "Pie par", "Número", "Número par",
                                      "Encabezado adicional", "Pie adicional", "Encabezado adicional par", "Pie adicional par")):
            box = self.band_boxes[key] = QLineEdit()
            box.setMaxLength(180)
            box.setPlaceholderText("Igual que en impares" if key.startswith("even") else "Sin texto importado")
            box.textEdited.connect(lambda text, k=key: self.edit_band(k, text))
            layout.addRow(label, box)
        fields = QLabel("Campos disponibles · {page}, {pages}, {title}, {chapter}, {author}, {series}, {chapter_number}, {spread_left} y {spread_right}. "
                        "Revisa los textos fijos antes de guardar la plantilla.")
        fields.setWordWrap(True)
        layout.addRow(fields)
        layout.addRow(qtk.row(qtk.button("Ver página PDF", self.preview_reference),
                              qtk.button("Quitar importación", self.clear_reference), 1))
        self.page_sample = QLabel()
        self.page_sample.setTextFormat(Qt.TextFormat.PlainText)
        self.page_sample.setWordWrap(True)
        layout.addRow(self.page_sample)
        self.reference_tab = QScrollArea()
        self.reference_tab.setWidgetResizable(True)
        self.reference_tab.setWidget(panel)
        return self.reference_tab

    def read_reference(self, paired):
        types = [("PDF", "*.pdf"), ("Word", "*.docx")]
        path = filedialog.askopenfilename(title="Importar estilos", filetypes=types[:1] if paired else types, parent=self.win)
        if not path:
            return
        companion = None
        if paired:
            companion = filedialog.askopenfilename(title="DOCX del mismo libro", filetypes=types[1:], parent=self.win)
            if not companion:
                return
        try:
            ref = import_reference(path, companion)
        except Exception as exc:
            messagebox.showerror("Importar estilos", f"No se pudo analizar el documento.\n{exc}", parent=self.win)
            return
        self.forget_theme()
        self.saved_box.setCurrentIndex(0)
        self.load_state({**convert.TEMPLATE_DEFAULTS, "font": self.state["font"],
                         "heading_font": self.state["heading_font"], "reference": ref})
        self.preview_reference()

    def edit_band(self, key, text):
        ref = self.state.setdefault("reference", {})
        ref.setdefault(key, {})["text"] = text
        self.page_sample.clear()

    def clear_reference(self):
        self.state.pop("reference", None)
        self.sync()
        self.timer.start()

    def preview_reference(self):
        book = sample_book(self.owner.book)
        book.blocks.insert(1, convert.Block("heading", 1, "Subtítulo de muestra"))
        out = Path(self.tmp.name) / "pagina.pdf"
        try:
            convert.write_pdf(book, [(0, convert._plain(book.blocks[0]))], out, **self.options())
            with pymupdf.open(out) as pdf:
                pix = pdf[0].get_pixmap()
                picture = QPixmap()
                picture.loadFromData(pix.tobytes("png"))
                self.page_sample.setPixmap(picture.scaledToWidth(320, Qt.TransformationMode.SmoothTransformation))
        except Exception as exc:
            self.page_sample.setText(f"No se pudo mostrar la página. {exc}")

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
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(scroll, 1)
        self.suggest = QCheckBox("Añadir también sus estilos de párrafo")
        column.addWidget(self.suggest)
        return page

    def build_compat(self):
        """Pestaña «Compatibilidad»: qué parte del diseño no se verá igual en el lector elegido."""
        page = QWidget()
        column = QVBoxLayout(page)
        self.profile_box = QComboBox()
        self.profile_box.addItems(["Personalizado"] + list(convert.OUTPUT_PROFILES))
        self.profile_box.setCurrentText(self.owner.profile_var.get())
        self.profile_box.setAccessibleName("Perfil del lector")
        self.profile_box.activated.connect(lambda _: self.timer.start())
        column.addLayout(qtk.row(QLabel("Lector:"), self.profile_box, 1))
        self.compat = QPlainTextEdit()
        self.compat.setReadOnly(True)
        self.compat.setAccessibleName("Avisos de compatibilidad")
        column.addWidget(self.compat, 1)
        return page

    def css_target(self):
        """Para qué lector se adapta el CSS con el perfil elegido en «Compatibilidad»."""
        profile = self.profile_box.currentText()
        options = convert.OUTPUT_PROFILES.get(profile, {})
        if profile == self.owner.profile_var.get():  # el del libro, con sus casillas tal como están
            options = {"epub2": self.owner.epub2_var.get(), "kepub": self.owner.kepub_var.get()}
        return design.target_for(profile, options.get("epub2", False), options.get("kepub", False))

    def check_compat(self):
        """Audita el diseño tal cual y como sale con el perfil: lo que solo está en lo primero lo adapta la app."""
        profile, target = self.profile_box.currentText(), self.css_target()
        theme, own, book = self.theme(), "", self.owner.book
        if book and not self.owner.epub_files():  # con los archivos del original, el CSS propio es de ellos
            own = (book.css_overrides or {}).get("OEBPS/style.css", "")
        found = design.check_reader_compatibility(convert.own_css(design.compile_css(theme), own), profile)
        left = {w.rule for w in design.check_reader_compatibility(
            convert.own_css(design.compile_css(theme, target), own), profile)}
        lines = [f"{w.severity} · {w.reader}\n{w.message}\n"
                 + (w.suggestion if w.rule in left else "La app lo adapta sola al generar con este perfil.") for w in found]
        # sus hojas salen tal cual; en EPUB 2 o con el estilo de la app el libro se rehace sin ellas
        if book and book.origin and target != "epub2" and not self.owner.epub_rebuilt():
            lines += [f"{w.severity} · {w.reader} · {w.file}\n{w.message}\n{w.suggestion}" for w in self.origin_warnings(profile)]
        self.compat.setPlainText("\n\n".join(lines) or "Sin avisos: el diseño se verá bien con este perfil.")

    def origin_warnings(self, profile):
        """Avisos de las hojas del EPUB de entrada con lo cambiado en el editor: la app no las adapta."""
        key = profile, tuple(style["id"] for style in self.styles())
        if key not in self.audits:
            book = self.owner.book
            try:
                self.audits[key] = design.check_reader_compatibility(
                    Path(book.origin), profile, overrides=book.css_overrides, named_styles=self.styles())
            except (zipfile.BadZipFile, OSError):
                self.audits[key] = []
        return self.audits[key]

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
        self.forget_theme()
        self.load_state(state)

    def forget_theme(self):
        """Otra plantilla elegida: lo demás del tema importado ya no se aplica."""
        self.extra, self.imported = {}, []
        self.note.hide()

    def card(self):
        """Nombre del preset de la galería que coincide con lo elegido, o ""."""
        return next((name for name, (_, _, state) in self.gallery_cards.items() if state == self.state), "")

    def book_styles(self):
        """Estilos con nombre del libro; los del editor, si está abierto."""
        editor = getattr(self.owner, "text_editor", None)
        if editor is not None and not editor.closed:
            return editor.named_styles()
        return convert.clean_named_styles(self.owner.book.named_styles) if self.owner.book else []

    def styles(self):
        """Estilos con nombre que tendrá el libro al aplicar: los suyos, con el aspecto del tema en los que repite, y
        los nuevos. Los sugeridos por la galería nunca cambian uno que ya exista."""
        new = {style["id"]: style for style in self.imported}
        out = [new.pop(style["id"], style) for style in self.book_styles()] + list(new.values())
        if self.suggest.isChecked() and (name := self.card()):
            have = {style["id"] for style in out}
            out += [style for style in design.gallery_theme(name, with_styles=True).named_styles if style["id"] not in have]
        return out

    def book_state(self):
        """Las opciones del libro (como en su revisión) con lo elegido aquí."""
        state = {name: var.get() for name, var in self.owner.fields().items()} | self.extra
        state.update(template=self.template(), font=self.state["font"], heading_font=self.state["heading_font"],
                     font_file=self.files["font"], heading_font_file=self.files["heading_font"])
        return state

    def theme(self, name="", named_styles=None):
        return design.theme_from_options(self.book_state(), self.styles() if named_styles is None else named_styles, name)

    def export_theme(self):
        """Guarda el diseño entero en un .lnstyle para otro tomo u otra persona del equipo."""
        saved = self.saved_box.currentText() if self.saved_box.currentIndex() > 0 else ""
        name = saved or self.card() or (self.owner.book.title if self.owner.book else "") or "Mi tema"
        styles = self.styles()
        if styles:
            names = ", ".join(f"«{style['name']}»" for style in styles[:4]) + ("…" if len(styles) > 4 else "")
            answer = messagebox.askyesnocancel(
                "Exportar tema", f"¿Incluir en el tema los estilos con nombre? ({names})", parent=self.win)
            if answer is None:
                return
            styles = styles if answer else []
        chosen = filedialog.asksaveasfilename(filetypes=THEME_TYPES, title="Exportar tema", parent=self.win,
                                              initialfile=re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip(" .") + ".lnstyle")
        path = chosen if chosen.lower().endswith(".lnstyle") else chosen + ".lnstyle"
        if not chosen or not qtk.confirm_name(chosen, path, self.win):
            return
        try:
            design.export_theme(self.theme(name, styles), path)
        except (design.ThemeError, OSError) as e:
            messagebox.showerror("Exportar tema", f"No se pudo guardar el tema:\n{e}", parent=self.win)
            return
        messagebox.showinfo("Exportar tema", f"Tema guardado en:\n{path}\n\nLas letras van por su nombre, no dentro del "
                            "archivo: en otro equipo tienen que estar instaladas.", parent=self.win)

    def import_theme(self):
        """Carga un .lnstyle en el diálogo. El libro no cambia hasta «Aplicar al libro»."""
        path = filedialog.askopenfilename(filetypes=THEME_TYPES, title="Importar tema", parent=self.win)
        if not path:
            return
        try:
            loaded = design.import_theme(path)
        except (design.ThemeError, OSError) as e:
            messagebox.showerror("Importar tema", f"No se pudo abrir el tema:\n{e}", parent=self.win)
            return
        extra = design.theme_to_options(loaded.theme)
        styles, template = extra.pop("named_styles"), extra.pop("template")
        font, heading = extra.pop("font"), extra.pop("heading_font")
        self.files = {"font": extra.pop("font_file"), "heading_font": extra.pop("heading_font_file")}
        origin = bool(self.owner.book and self.owner.book.origin) and not self.owner.epub_rebuilt()
        if origin or extra["style"] == convert.ORIGINAL:  # «Original» solo es de un EPUB, y no se le quita sin pedirlo
            del extra["style"]
        self.saved_box.setCurrentIndex(0)
        self.extra = extra
        self.imported = styles if styles and messagebox.askyesno(
            "Importar tema", "El tema trae estilos con nombre: " + ", ".join(f"«{s['name']}»" for s in styles)
            + ".\n\n¿Añadirlos al libro al aplicar? Los que el libro ya tenga tomarán el aspecto del tema.",
            parent=self.win) else []
        name = loaded.theme.meta.name or Path(path).stem
        self.note.setText(f"Tema «{name}»: al aplicarlo cambian también "
                          + ("" if origin else "el estilo del libro, ") + "los títulos, los separadores y el índice.")
        self.note.show()
        self.load_state({**convert.TEMPLATE_DEFAULTS, **template, "font": font, "heading_font": heading})
        if loaded.missing_fonts:
            messagebox.showwarning("Importar tema", "Este equipo no tiene estas letras del tema: "
                                   + ", ".join(loaded.missing_fonts) + ".\n\nEn su lugar se usa la del lector. Instálalas "
                                   "y vuelve a importar el tema para verlo completo.", parent=self.win)

    def template(self):
        """La plantilla tal cual va a write_epub y a la revisión (sin las letras, que son opciones aparte)."""
        return convert.clean_template(self.state)

    def sync(self):
        ref = self.state.get("reference", {})
        summary = []
        for key, label in (("p", "Texto"), ("h1", "Título"), ("h2", "Subtítulo")):
            if row := ref.get(key):
                details = [row.get("family", ""), f"{row['size']} pt" if "size" in row else "",
                           f"interlineado {row['leading']}" if "leading" in row else "",
                           "subrayado" if row.get("underline") else ""]
                summary.append(label + " · " + ", ".join(filter(None, details)))
        self.reference_info.setText("\n".join(summary) or "Sin estilos de texto importados")
        for key, box in self.band_boxes.items():
            box.setText(ref.get(key, {}).get("text", ""))
        self.page_sample.clear()
        for key, box in self.boxes.items():
            with QSignalBlocker(box):
                if box.findText(self.state[key]) < 0:  # letra de un archivo o del equipo
                    box.addItem(self.state[key])
                box.setCurrentText(self.state[key])
        for card, _, state in self.gallery_cards.values():
            card.setChecked(self.state == state)
        name = self.card()
        self.suggest.setEnabled(bool(name))
        self.suggest.setText("Añadir también sus estilos de párrafo"
                             + (": " + " y ".join(f"«{s}»" for s in convert.GALLERY[name]["named_styles"]) if name else ""))
        color = self.state.get("color") or ""
        self.color_btn.setText(color or "Elegir…")
        ink = "#ffffff" if color and QColor(color).lightness() < 140 else "#000000"  # se lee sobre cualquier color
        self.color_btn.setStyleSheet(f"background-color: {color}; color: {ink};" if color else "")

    def set(self, key, value):
        if key in ("font", "heading_font"):
            for role in (("p",) if key == "font" else ("h1", "h2")):
                self.state.get("reference", {}).get(role, {}).pop("family", None)
        self.state[key] = value
        self.sync()
        self.timer.start()

    def pick_color(self):
        chosen = QColorDialog.getColor(QColor(self.state.get("color") or "#8b1a1a"), self.win, "Color de los títulos")
        if chosen.isValid():
            self.set("color", chosen.name())

    def options(self):
        """Opciones de write_epub de la muestra: las del libro con la plantilla y las letras elegidas."""
        options = _write_options({**self.book_state(), "replacements": self.owner.replacements, "alts": self.owner.alts})
        options.update(shrink=False, size_budget_mb=0, trim=False, epub2=False, kepub=False, credits=False, contents=False,
                       synopsis=False, logo="", preview=True, target=self.css_target())
        return options

    def refresh(self):
        """Reescribe la muestra y la enseña."""
        if self.closed or not shiboken6.isValid(self.win):
            return
        self.check_compat()
        if self.view is None:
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
        self.forget_theme()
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
        """La plantilla, las letras y lo demás del tema, al libro: revisión, vista previa de la ventana y del editor."""
        owner, styles, before = self.owner, self.styles(), self.book_styles()
        owner.template = self.template()
        fields = owner.fields()
        if self.state["font"] not in BODY_FONTS:
            owner.show_font(self.state["font"])
        # el archivo antes que el nombre: el editor redibuja los títulos con cada cambio
        for key, value in (("font_file", self.files["font"]), ("heading_font_file", self.files["heading_font"]),
                           ("font", self.state["font"]), ("heading_font", self.state["heading_font"]),
                           ("separator_icon", self.extra.get("separator_icon")), *self.extra.items()):
            if value is not None and fields[key].get() != value:
                fields[key].set(value)
        owner.separator_before = owner.separator_var.get()
        owner.font_last = owner.font_var.get()
        editor = getattr(owner, "text_editor", None)
        open_editor = editor is not None and not editor.closed
        if styles != before and open_editor:
            editor.set_named_styles(styles)  # se guardan con el editor, como los que se crean en él
        elif styles != before:
            selected = owner.tree.selection()
            owner.book.named_styles = styles
            owner.apply_edits([], selected[0] if selected else next(iter(owner.tree.get_children()), None),
                              named_styles=before)  # Ctrl+Z devuelve los de antes
        owner.save_review()
        owner.update_preview()
        if open_editor:
            editor.files_written = False
            editor.sheet.box_style = owner.box_style_var.get()
            editor.sync_design_controls()
            editor.apply_indent_rule()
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
