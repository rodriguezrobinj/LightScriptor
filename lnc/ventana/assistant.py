"""Asistente de inicio: elegir un documento, ver qué trae y qué conviene revisar, decir para qué se quiere y dejarlo preparado.
Es opcional y no hace nada propio: abre, analiza, da estilo y exporta con lo mismo que los menús. El libro no cambia hasta el
último paso, y todo lo que elige se puede cambiar después."""
from collections import namedtuple

import shiboken6
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFrame, QGridLayout, QProgressBar, QRadioButton, QScrollArea, QStackedWidget,
                               QVBoxLayout, QWidget)

from lnc.motor import convert, translate
from lnc.qt import qtk, theme
from lnc.sesion.fields import EPUB_STYLE_APP, EPUB_STYLE_ORIGINAL, switch_epub_style
from lnc.ventana import scan_editor, template_designer
from lnc.ventana.options_table import OPTIONS

STEPS = ("Elige el documento", "Qué trae y qué revisar", "Para qué lo quieres", "Diseño y opciones", "Todo preparado")
SAMPLE = 12  # páginas en las que se mira si hay texto: leerlas todas paraba la ventana en un libro largo
# profile: el perfil de salida que pone; space: el espacio de trabajo; run: qué botón va primero al acabar; fixes: otras opciones
Goal = namedtuple("Goal", "title about profile space run fixes", defaults=({},))
GOALS = (
    Goal("Leer en un lector de tinta", "EPUB con las imágenes en gris y ligeras", "E-reader de tinta", None, "epub"),
    Goal("Leer en Kindle", "EPUB para «Enviar a Kindle», con las palabras partidas", "Kindle", None, "epub"),
    Goal("Leer en Kobo", "KEPUB: páginas y estadísticas del propio Kobo, con las imágenes en gris", "Kobo", None, "epub"),
    Goal("Leer en el móvil", "EPUB en color, con imágenes ligeras", "Móvil", None, "epub"),
    Goal("Leer en la tableta", "EPUB en color, con imágenes más grandes", "Tablet", None, "epub"),
    Goal("Imprimir o compartir en PDF", "Páginas fijas, con cabeceras y números", None, "Maquetación", "pdf", {"pdf_headers": True}),
    Goal("Seguir en Word", "Documento .docx que se puede editar", None, None, "docx"),
    Goal("Corregir el texto", "Ortografía, informe de calidad y editor a mano", None, "Corrección", "edit"),
    Goal("Traducirlo", "Traducción con revisión lado a lado", None, "Traducción", "translate"),
)
ESSENTIALS = ("contents", "typography", "endnotes", "shrink", "gray")  # de la tabla de «Opciones», con su nombre y su ayuda
Problem = namedtuple("Problem", "text advice label action")


def scanned(app):
    """¿Las páginas del PDF son imágenes? Entonces el texto salió del OCR."""
    doc = app.pdf_doc
    if app.source_kind() != "PDF" or doc is None or not len(doc):
        return False
    pages = range(0, len(doc), max(1, len(doc) // SAMPLE))
    return sum(not doc[n].get_text().strip() for n in pages) > len(pages) / 2


def facts(app):
    """Lo que trae el libro abierto, en frases cortas."""
    book, kind = app.book, app.source_kind()
    images = sum(b.kind == "image" for b in book.blocks)
    lang = app.lang_var.get().strip()
    out = [f"Formato: {kind}" + (f", {convert.counted(len(app.pdf_doc), 'página')}" if kind == "PDF" and app.pdf_doc else "")
           + (", escaneado" if scanned(app) else ""),
           convert.counted(len(book.candidates), "capítulo detectado", "capítulos detectados"),
           convert.counted(images, "ilustración", "ilustraciones"), f"Idioma: {translate.LANGS.get(lang, lang)}"]
    notes = sum(len(convert.NOTE.findall(b.html)) for b in book.blocks)
    if notes:
        out.append(convert.counted(notes, "nota"))
    if book.origin:
        out.append("Lleva su propio diseño (CSS y fuentes), que se conserva si no eliges otro")
    return out


def problems(app):
    """Lo que conviene mirar antes de generar, de más a menos grave, cada cosa con la herramienta que lo arregla."""
    book, out = app.book, []
    pages = [page for page, _, why in book.skipped if why == convert.OCR_FAILED]
    if pages:
        out.append(Problem(f"El OCR no pudo leer {convert.counted(len(pages), 'página')}: {', '.join(map(str, pages[:8]))}",
                           "Su texto no está en el libro. Corrige la lectura a mano o busca una copia mejor escaneada.",
                           "Escaneo y texto…", lambda: scan_editor.show(app, app.pdf)))
    elif scanned(app):
        out.append(Problem("El texto se leyó de imágenes (OCR)",
                           "Puede traer letras confundidas y cabeceras metidas en el texto: compáralo con la página.",
                           "Escaneo y texto…", lambda: scan_editor.show(app, app.pdf)))
    if not book.candidates:
        out.append(Problem("No se detectó ningún capítulo", "El libro saldría en una sola sección y sin índice. En la lista de la "
                           "izquierda, un clic en «Tipo» convierte una fila en capítulo.", "Ver la lista", app.root.activateWindow))
    report = app.reports.get(app.report_key())
    grave = sum(i.level == "Grave" for i in report or ())
    if grave:
        out.append(Problem(f"El informe de calidad tiene {convert.counted(grave, 'aviso grave', 'avisos graves')}",
                           "Suelen ser texto perdido, repetido o cortado. Muchos se arreglan con un clic.", "Informe de calidad…",
                           app.quality))
    if not book.cover:
        out.append(Problem("No tiene portada", "Se hará una con el título. Puedes elegir una imagen.", "Editar datos", lambda: _data(app)))
    if not app.author_var.get().strip():
        out.append(Problem("Falta el autor", "Los lectores ordenan la biblioteca por autor.", "Editar datos", lambda: _data(app)))
    return out


def _data(app):
    """«Editar datos», a la vista: el botón de la ventana los escondería si ya lo están."""
    if app.data_panel.isHidden():
        app.toggle_data()
    app.root.activateWindow()


def _wrapped(text, name=None):
    label = qtk.label(text, name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


class Assistant:
    def __init__(self, app):
        self.app, self.goal, self.at, self.seen = app, None, 0, None
        self.reporting = False  # ¿se leyó el libro con el informe de calidad aún en su hilo?
        self.asked = {}  # casillas que el usuario tocó: mandan sobre el perfil, aunque digan lo mismo que había
        win, column = app.dialog("Asistente de inicio")
        self.win = win
        win.dock_action = None
        self.title, self.count = qtk.label("", "title"), qtk.label("", "muted")
        column.addLayout(qtk.row(self.title, 1, self.count))
        self.stack = QStackedWidget()
        for build in (self.document_page, self.findings_page, self.goal_page, self.design_page, self.end_page):
            room = QScrollArea()  # al 125 % en una pantalla de 768 px, los botones de abajo quedaban fuera
            room.setFrameShape(QFrame.Shape.NoFrame)
            room.setWidgetResizable(True)
            room.setWidget(build())
            self.stack.addWidget(room)
        column.addWidget(self.stack, 1)
        self.back = qtk.button("Atrás", lambda: self.go(self.at - 1))
        self.forward = qtk.button("Siguiente", lambda: self.go(self.at + 1), "primary")
        close = qtk.button("Cerrar", win.close)
        close.setToolTip("El libro sigue abierto. El asistente se vuelve a abrir en Ayuda → Asistente de inicio…")
        column.addLayout(qtk.row(close, 1, self.back, self.forward))
        # El trabajo de abrir es el de siempre, de la ventana: aquí solo se mira cómo va
        self.timer = QTimer(win)
        self.timer.timeout.connect(self.follow)
        self.timer.start(200)
        self.go(1 if app.book else 0)
        win.resize(*theme.DIALOG["m"])
        win.show()

    # Páginas
    def _page(self):
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, theme.SPACE["pad"], theme.SPACE["pad"], 0)
        column.setSpacing(theme.SPACE["pad"])
        return page, column

    def document_page(self):
        page, column = self._page()
        column.addWidget(_wrapped("Un PDF, EPUB, Word, libro de Kindle, FictionBook o texto. El original no se cambia: lo que hagas se guarda "
                                  "en un archivo aparte, junto a él."))
        self.pick = qtk.button("Elegir documento…", self.choose, "primary")
        self.now = _wrapped("", "muted")
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.hide()
        column.addLayout(qtk.row(self.pick, 1))
        column.addWidget(self.now)
        column.addWidget(self.bar)
        column.addStretch(1)
        return page

    def findings_page(self):
        page, column = self._page()
        self.facts, self.found = _wrapped(""), QVBoxLayout()
        self.found.setSpacing(theme.SPACE["pad"])
        column.addWidget(self.facts)
        column.addLayout(self.found)
        column.addStretch(1)
        return page

    def goal_page(self):
        page, column = self._page()
        column.addWidget(_wrapped("Decide el perfil de salida y lo que tendrás a mano. Se puede cambiar cuando quieras."))
        grid, self.goals = QGridLayout(), QButtonGroup(self.win)
        grid.setHorizontalSpacing(theme.SPACE["section"] * 2)
        for n, goal in enumerate(GOALS):
            choice = QRadioButton(goal.title)
            choice.setAccessibleDescription(goal.about)
            self.goals.addButton(choice, n)
            box = QVBoxLayout()
            box.setSpacing(0)
            box.addWidget(choice)
            about = _wrapped(goal.about, "muted")
            about.setContentsMargins(22, 0, 0, theme.SPACE["pad"])
            box.addWidget(about)
            box.addStretch(1)
            grid.addLayout(box, n // 2, n % 2)
        self.goals.idToggled.connect(lambda n, on: on and self.set_goal(GOALS[n]))
        column.addLayout(grid)
        column.addStretch(1)
        return page

    def design_page(self):
        page, column = self._page()
        self.looks = QButtonGroup(self.win)
        self.keep, self.restyle = QRadioButton("Dejar el diseño que tiene"), QRadioButton("Usar un estilo de la aplicación:")
        self.looks.addButton(self.keep)
        self.looks.addButton(self.restyle)
        self.keep.setChecked(True)
        self.looks.idToggled.connect(lambda *_: self.fill_design())
        self.style = QComboBox()
        self.style.setAccessibleName("Estilo de la aplicación")
        self.style.activated.connect(lambda _: self.restyle.setChecked(True))
        column.addWidget(self.keep)
        column.addLayout(qtk.row(self.restyle, self.style, 1))
        self.warning = _wrapped("El EPUB se rehace con este estilo y deja su CSS y sus fuentes. El diseño original no se pierde: vuelve "
                                "en Opciones → Aspecto → «Diseño de EPUB importados».", "muted")
        column.addWidget(self.warning)
        template = qtk.button("Elegir una plantilla…", lambda: self.design(False))
        template.setToolTip("Galería de plantillas con la muestra de tu libro. Se aplica al aceptarla")
        model = qtk.button("Copiar el diseño de un PDF o Word…", lambda: self.design(True))
        model.setToolTip("Lee la letra, los márgenes y los títulos de otro documento. Se aplica al aceptarlo")
        column.addLayout(qtk.row(template, model, 1))
        self.checks = {}
        table = {o.key: o for o in OPTIONS}
        for key in ESSENTIALS:
            check = self.checks[key] = QCheckBox(table[key].label)
            check.setAccessibleDescription(table[key].help)
            check.clicked.connect(lambda on, key=key: self.asked.update({key: on}))
            box = QVBoxLayout()
            box.setSpacing(0)
            box.addWidget(check)
            about = _wrapped(table[key].help, "muted")
            about.setContentsMargins(22, 0, 0, 0)
            box.addWidget(about)
            column.addLayout(box)
        column.addStretch(1)
        return page

    def end_page(self):
        page, column = self._page()
        self.summary = _wrapped("")
        column.addWidget(self.summary)
        self.ends = {
            "epub": ("Generar EPUB…", self.app.generate), "edit": ("Editar el texto…", self.app.edit_text),
            "pdf": ("Generar PDF…", lambda: self.app.generate_pdf(self.app.pdf_size_var.get())),
            "docx": ("Exportar a Word…", self.app.export_docx), "translate": ("Traducir…", self.app.translate_book)}
        self.end_buttons = {key: qtk.button(text, lambda key=key: self.finish(key)) for key, (text, _) in self.ends.items()}
        self.end_row = QVBoxLayout()
        for button in self.end_buttons.values():
            self.end_row.addLayout(qtk.row(button, 1))
        column.addLayout(self.end_row)
        stay = qtk.button("Aplicar y seguir en la ventana", lambda: self.finish(None))
        column.addLayout(qtk.row(stay, 1))
        column.addWidget(_wrapped("Lo elegido se aplica con cualquiera de estos botones. «Cerrar» deja el libro como estaba.", "muted"))
        column.addStretch(1)
        return page

    # Pasos
    def go(self, step):
        self.at = min(max(step, 0), len(STEPS) - 1)
        if self.at == 1 or self.seen is not self.app.book:
            self.read_book()
        if self.at == 3:
            self.fill_design()
        if self.at == 4:
            self.fill_end()
        self.stack.setCurrentIndex(self.at)
        self.title.setText(STEPS[self.at])
        self.count.setText(f"Paso {self.at + 1} de {len(STEPS)}")
        self.back.setEnabled(self.at > 0)
        self.forward.setVisible(self.at < len(STEPS) - 1)
        self.follow()

    def choose(self):
        self.app.open_pdf()
        self.follow()

    def follow(self):
        """Cómo va la apertura; con el libro nuevo listo, al paso siguiente."""
        app = self.app
        if not shiboken6.isValid(self.win) or app.closed:
            return
        busy, book = app.done is not None, app.book
        self.pick.setEnabled(not busy)
        self.pick.setText("Elegir otro documento…" if book else "Elegir documento…")
        self.bar.setVisible(busy)
        self.bar.setRange(app.progress.minimum(), app.progress.maximum())
        self.bar.setValue(app.progress.value())
        self.now.setText(app.status.text() if busy else f"Abierto: {app.pdf.name}" if book else
                         "También puedes soltarlo sobre la ventana principal.")
        self.forward.setEnabled(book is not None and not busy and (self.at != 2 or self.goal is not None))
        if book is None and self.at:  # se cerró, o se está abriendo otro
            self.go(0)
        elif book is not None and book is not self.seen and not busy:
            self.go(1)
        elif book is not None and self.at == 1 and self.reporting != self.report_pending():
            self.read_book()

    def report_pending(self):
        return bool(self.app.quality_busy or self.app.quality_due)

    def read_book(self):
        """Pone las páginas con lo del libro abierto. Lo ya elegido solo se olvida con otro libro."""
        app, new = self.app, self.seen is not self.app.book
        self.seen = app.book
        _clear(self.found)
        if app.book is None:
            return
        self.facts.setText("\n".join(f"•  {line}" for line in facts(app)))
        rows, self.reporting = problems(app), self.report_pending()
        if rows or not self.reporting:
            self.found.addWidget(qtk.label("Conviene revisar" if rows else "Nada urgente que revisar antes de seguir", "section"))
        for problem in rows:
            card = QFrame(objectName="card")
            text = QVBoxLayout()
            text.setSpacing(2)
            text.addWidget(_wrapped(problem.text))
            text.addWidget(_wrapped(problem.advice, "muted"))
            line = qtk.row(text, qtk.button(problem.label, problem.action), margins=(10, 8, 10, 8))
            line.setStretch(0, 1)
            card.setLayout(line)
            self.found.addWidget(card)
        if self.reporting:
            self.found.addWidget(_wrapped("El informe de calidad se está haciendo. Si trae avisos graves, saldrán aquí.", "muted"))
        if not new:
            return
        self.asked.clear()
        self.style.clear()
        self.style.addItems(list(convert.STYLES))
        current = app.style_var.get()
        self.style.setCurrentText(current if current in convert.STYLES else "Clásico")
        self.keep.setChecked(True)
        self.warning.setVisible(bool(app.book.origin))
        self.fill_design()

    def fill_design(self):
        """Las casillas enseñan cómo quedará cada opción: también lo que ponen el destino y el diseño elegidos."""
        if self.app.book is None:
            return
        plan = self.plan()
        for key, check in self.checks.items():
            check.setChecked(bool(plan[key]))

    def set_goal(self, goal):
        self.goal = goal
        self.follow()

    def design(self, model):
        designer = template_designer.show(self.app)
        if model:
            designer.tabs.setCurrentWidget(designer.reference.tab)

    # Final
    def plan(self):
        """{campo: valor} con el que quedará el libro. Lo que se enseña y lo que se aplica sale de aquí: el perfil, encima el
        diseño y, por encima de todo, las casillas que tocó el usuario."""
        app, goal = self.app, self.goal
        out = {name: var.get() for name, var in app.fields().items()}
        if goal:
            out |= goal.fixes
            if goal.profile:
                out |= {**convert.OUTPUT_PROFILES[goal.profile], "profile": goal.profile}
        if self.restyle.isChecked():
            if app.book.origin and out["epub_style"] == EPUB_STYLE_ORIGINAL:
                look = switch_epub_style({**out, "css_overrides": app.book.css_overrides, "epub_looks": app.epub_looks},
                                         EPUB_STYLE_APP, app.new_book_options())
                out |= {name: value for name, value in look.items() if name in out}
            out["style"] = self.style.currentText()
        out |= self.asked
        if any(out[key] != value for key, value in convert.OUTPUT_PROFILES.get(out["profile"], {}).items()):
            out["profile"] = "Personalizado"  # como en Opciones: ya no es ese perfil
        return out

    def changes(self):
        """Lo de plan() que cambia el libro abierto."""
        fields = self.app.fields()
        return {key: value for key, value in self.plan().items() if fields[key].get() != value}

    def outcome(self, plan):
        """Cómo sale el archivo, en frases: formato, color y tamaño de las ilustraciones, y diseño."""
        run, origin = self.goal.run if self.goal else "epub", self.app.book.origin
        base = self.goal.profile if self.goal else None
        profile = plan["profile"] + (f", a partir de «{base}»" if base and base != plan["profile"] else "")
        shape = {"pdf": f"PDF, {plan['pdf_size']}", "docx": "Word (.docx)"}.get(
            run, "EPUB 2" if plan["epub2"] else "KEPUB, para Kobo" if plan["kepub"] else "EPUB 3")
        out = [f"Formato: {shape}"]
        if run == "docx":  # Word lleva las ilustraciones como son y su propio diseño
            return out
        if run == "epub":
            out.insert(0, f"Perfil: {profile}")
        size = f"de {plan['shrink_size']} px de lado como mucho" if plan["shrink"] else "con su tamaño original"
        out.append(f"Ilustraciones: {'en gris (la portada, en color)' if plan['gray'] else 'en color'}, {size}")
        kept = origin and plan["epub_style"] == EPUB_STYLE_ORIGINAL and not plan["epub2"]
        out.append("Diseño: el del EPUB original" if kept else f"Diseño: el estilo «{plan['style']}» de la aplicación")
        return out

    def fill_end(self):
        names, fields = {o.key: o.label for o in OPTIONS}, self.app.fields()

        def shown(value):
            return {True: "sí", False: "no"}[value] if isinstance(value, bool) else value
        said = [f"•  {names.get(key, key)}: {shown(value)} (antes, {shown(fields[key].get())})" for key, value in self.changes().items()]
        if self.goal and self.goal.space:
            said.append(f"•  Espacio de trabajo: {self.goal.space}")
        self.summary.setText("\n".join(["Así saldrá:", *(f"•  {line}" for line in self.outcome(self.plan())), "",
                                        *(["Se va a cambiar:", *said] if said else ["No hay ninguna opción que cambiar."])]))
        first = self.goal.run if self.goal else "epub"
        for key, button in self.end_buttons.items():
            button.setObjectName("primary" if key == first else "")
            button.style().unpolish(button)
            button.style().polish(button)
        self.end_buttons[first].setFocus()

    def finish(self, then):
        app, plan, changes = self.app, self.plan(), self.changes()
        fields = app.fields()
        if self.goal and self.goal.profile:  # la vista previa en su aparato, también si acaba en «Personalizado»
            fields["profile"].set(self.goal.profile)
            app.sync_device()
        if "epub_style" in changes:  # antes que lo demás: guarda el diseño que se deja y trae el suyo
            fields["epub_style"].set(changes["epub_style"])
        app.set_linked(changes | {"profile": plan["profile"]})
        if changes:
            app.update_preview()
        if self.goal and self.goal.space:
            app.desk.use(self.goal.space)
        app.save_settings()
        self.win.close()
        if then:
            qtk.after(0, self.ends[then][1])


def _clear(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()


def show(app):
    """Abre el asistente, o trae delante el que ya está abierto."""
    if app.raise_tool("assistant_window"):
        return app.assistant_window.parts["assistant"]
    assistant = Assistant(app)
    app.assistant_window = assistant.win
    assistant.win.parts = {"assistant": assistant}
    return assistant
