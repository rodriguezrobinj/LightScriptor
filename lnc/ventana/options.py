"""Ventana «Opciones»: todos los ajustes en un sitio, como las Preferencias de Acrobat.
La tabla OPTIONS (options_table) declara cada opción una vez; páginas, buscador y ayudas salen de ella."""
import copy
import queue
import threading
import unicodedata
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QActionGroup, QColor, QFont, QIcon, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMenu, QPushButton, QRadioButton, QScrollArea,
                               QSizePolicy, QSpinBox, QSplitter, QToolButton, QVBoxLayout, QWidget)
import shiboken6

from lnc.motor import convert, grammar, privacy
from lnc.qt import qtk
from lnc.qt import theme
from lnc.motor import translate

from . import model_catalog
from .options_table import APP, BOOK, BOOK_KEYS, CATEGORIES, ESSENTIAL, OPTIONS, SECTION, SIMPLE

FILE_TYPES = {"logo": ("Imagen", "*.png *.jpg *.jpeg"), "heading_font_file": ("Fuente", "*.ttf *.otf"),
              "spell_dict": ("Diccionario Hunspell", "*.dic")}
NUMBERS = {"shrink_size": (400, 4000, 100), "size_budget": (0, 500, 1), "editor_zoom": (50, 200, 10), "recent_max": (3, 30, 1), "editor_pdf_debounce": (300, 800, 50)}  # mín, máx, paso
# Opciones y subfilas con etiqueta a la izquierda: comparten un único ancho para no saltar al cambiar de página
LABELLED_KINDS = ("choice", "editable_choice", "language", "number", "folder", "file", "grammar", "color", "secret")
EXTRA_LABELS = ("Motor:", "Modelo:", "URL:", "Clave:", "Traducir de:", "Servidor:", "Usuario:")


def fold(text):
    """Sin tildes ni mayúsculas: «guion» encuentra «guiones» y «Guión»."""
    return "".join(c for c in unicodedata.normalize("NFD", str(text).lower()) if unicodedata.category(c) != "Mn")


def find(text):
    """Opciones cuyo nombre o ayuda contiene text."""
    needle = fold(text).strip()
    return [o for o in OPTIONS if needle and o.kind != SECTION and (needle in fold(o.label) or needle in fold(o.help))]


class OptionsDialog:
    """«Opciones»: categorías a la izquierda y su página a la derecha. Lo de «Este libro» va a los Var del libro
    al momento (la vista previa se ve); lo de «Libros nuevos» y de la aplicación espera a Aceptar. Cancelar
    vuelve todo a como estaba al abrir."""

    def __init__(self, owner, choices, profiles, category=None, scope=None, on_close=None):
        self.owner, self.choices, self.profiles, self.on_close = owner, choices, profiles, on_close
        self.scope = "book" if owner.book and scope != "new" else "new"  # sin libro, solo «Libros nuevos»
        self.defaults = dict(owner.new_book_options())  # «Libros nuevos», pendiente hasta Aceptar
        self.values = owner.app_values()  # de la aplicación, pendiente hasta Aceptar (el tema se ve ya)
        self.book_before = {k: v.get() for k, v in owner.fields().items() if k in BOOK_KEYS}
        self.values_before = copy.deepcopy(self.values)
        win, column = owner.dialog("Opciones", modal=True)
        self.win = win
        win.resize(860, 560)
        win.on_reject = self.escape
        split = QSplitter(Qt.Orientation.Horizontal)
        column.addWidget(split, 1)
        left = QWidget()
        side = QVBoxLayout(left)
        side.setContentsMargins(0, 0, 0, 0)
        search = QLineEdit(placeholderText="Buscar (Ctrl+F)")
        search.setClearButtonEnabled(True)
        QShortcut(QKeySequence("Ctrl+F"), win, search.setFocus)
        listing = QListWidget()
        empty = QLabel("")
        empty.setObjectName("muted")
        empty.setWordWrap(True)
        empty.hide()
        side.addWidget(search)
        side.addWidget(listing, 1)
        side.addWidget(empty)
        split.addWidget(left)
        right = QWidget()
        page_column = QVBoxLayout(right)
        page_column.setContentsMargins(8, 0, 0, 0)
        this_book, new_books = QRadioButton("Este libro"), QRadioButton("Libros nuevos")
        group = QButtonGroup(win)
        group.addButton(this_book)
        group.addButton(new_books)
        this_book.setEnabled(bool(owner.book))
        if not owner.book:
            this_book.setToolTip("Abre un libro para cambiar solo sus opciones")
        (this_book if self.scope == "book" else new_books).setChecked(True)
        self.scope_row = QWidget()
        scope_layout = QHBoxLayout(self.scope_row)
        scope_layout.setContentsMargins(0, 0, 0, 0)
        scope_layout.addWidget(QLabel("Aplicar a:"))
        scope_layout.addWidget(this_book)
        scope_layout.addWidget(new_books)
        scope_layout.addStretch(1)
        page_column.addWidget(self.scope_row)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        page_column.addWidget(self.scroll, 1)
        split.addWidget(right)
        split.setSizes([230, 630])
        accept, cancel = QPushButton("Aceptar"), QPushButton("Cancelar")
        accept.setObjectName("primary")
        accept.clicked.connect(self.accept)
        cancel.clicked.connect(self.cancel)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(accept)
        buttons.addWidget(cancel)
        column.addLayout(buttons)
        self.items = {}  # categoría o encabezado -> QListWidgetItem
        bold = QFont(listing.font())
        bold.setWeight(QFont.Weight.DemiBold)
        for n, (header, names) in enumerate(CATEGORIES.items()):
            item = QListWidgetItem(header)
            item.setFlags(Qt.ItemFlag.NoItemFlags)  # encabezado: no se elige
            item.setFont(bold)
            if n > 0:  # aire antes del segundo bloque: «La aplicación» no pegada a «PDF»
                item.setSizeHint(item.sizeHint().expandedTo(listing.fontMetrics().size(0, header) * 1.6))
                item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom)
            listing.addItem(item)
            self.items[header] = item
            for name in names:
                self.items[name] = QListWidgetItem(f"   {name}")
                listing.addItem(self.items[name])
        self.parts = {"list": listing, "search": search, "this_book": this_book, "new_books": new_books,
                      "widgets": {}, "notes": {}, "accept": self.accept, "cancel": self.cancel, "show": self.show,
                      "put": self.put, "empty": empty, "copy": None}
        search.textChanged.connect(lambda _: self.filter())
        listing.currentItemChanged.connect(lambda item, _: item and self.show(item.text().strip()))
        this_book.toggled.connect(lambda on: self.set_scope("book" if on else "new"))
        self.category = None
        self.unfolded = set()  # páginas con «Más opciones» desplegado en el modo sencillo
        self.page_labels = []
        self.label_w = self.calc_label_width()
        pages = [name for group in CATEGORIES.values() for name in group]  # ajustes.json se puede editar a mano
        default_page = CATEGORIES[BOOK][0] if owner.book else CATEGORIES[APP][0]
        self.show(category if category in pages else default_page)
        win.show()

    def calc_label_width(self):
        """Ancho de la etiqueta más larga de todas las páginas: la columna de controles empieza en la misma x."""
        metrics = (self.win if self.win.isVisible() else self.owner.root).fontMetrics()
        texts = [f"{o.label}:" for o in OPTIONS if o.kind in LABELLED_KINDS and o.key != "watch"] + list(EXTRA_LABELS)
        return max(metrics.horizontalAdvance(t) for t in texts) + theme.SPACE["pad"]

    def make_label(self, text):
        lbl = QLabel(text)
        lbl.setFixedWidth(self.label_w)
        self.page_labels.append(lbl)
        return lbl

    def sync_label_width(self):
        self.label_w = self.calc_label_width()
        for lbl in self.page_labels:
            if shiboken6.isValid(lbl):
                lbl.setFixedWidth(self.label_w)

    def is_book(self, category=None):
        return (category or self.category) in CATEGORIES[BOOK]

    def get(self, key):
        if key in BOOK_KEYS:
            return self.owner.fields()[key].get() if self.scope == "book" else self.defaults.get(key)
        return self.values[key]

    def store(self, key, value):
        if key in BOOK_KEYS and self.scope == "book":
            self.owner.fields()[key].set(value)
        elif key in BOOK_KEYS:
            self.defaults[key] = value
        else:
            self.values[key] = value

    def put(self, key, value):
        """Un cambio del usuario. El perfil arrastra sus opciones; tocar una opción que fija el perfil lo deja en
        «Personalizado»."""
        changes, before = {key: value}, {name: self.get(name) for name in BOOK_KEYS}
        profile = self.get("profile")
        if key == "profile":
            changes.update(self.profiles.get(value, {}))
        elif key in self.profiles.get(profile, {}) and self.profiles[profile][key] != value:
            changes["profile"] = "Personalizado"
        for name, new in changes.items():
            self.store(name, new)
        if key in ("theme", "accent", "ui_font"):  # la apariencia se ve al momento; Cancelar la devuelve
            if key == "theme":
                self.owner.theme_var.set(value)
            else:  # apply_theme lee el acento y la letra de los ajustes (restore_options los devuelve)
                self.owner.settings[key] = value
            self.owner.apply_theme()
            if key == "ui_font":
                self.sync_label_width()
        if key in BOOK_KEYS and self.scope == "book":
            self.owner.update_preview()
        if key == "level":
            self.show(self.category)
            return
        # «Diseño de EPUB importados» arrastra «Estilo», «Separador»… y al revés (App.set_epub_style)
        if len(changes) > 1 or any(self.get(name) != old for name, old in before.items() if name != key):
            self.show(self.category)  # las casillas del perfil cambiaron

    def filter(self):
        """Solo las categorías con alguna opción que coincide; la página elegida resalta las que coinciden."""
        text = self.parts["search"].text()
        names = [name for group in CATEGORIES.values() for name in group]
        hits = {o.category for o in find(text)} if text.strip() else set(names)
        for header, group in CATEGORIES.items():
            self.items[header].setHidden(not any(name in hits for name in group))
            for name in group:
                self.items[name].setHidden(name not in hits)
        self.parts["empty"].setText("" if hits else f"Ninguna opción contiene «{text.strip()}»")
        self.parts["empty"].setVisible(not hits)
        self.show(self.category if self.category in hits or not hits else next(n for n in names if n in hits))

    def set_scope(self, scope):
        self.scope = scope
        self.show(self.category)

    def show(self, category):
        """Página de una categoría, hecha de nuevo con los valores del alcance elegido."""
        self.category = category
        self.owner.settings["options_page"] = category
        listing = self.parts["list"]
        listing.blockSignals(True)
        listing.setCurrentItem(self.items[category])
        listing.blockSignals(False)
        self.scope_row.setVisible(self.is_book())
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 4, 12, 4)
        layout.setSpacing(4)
        title = QLabel(category)
        title.setObjectName("title")
        reset = QPushButton("Restablecer")
        reset.setToolTip("Vuelve las opciones de esta página a como vienen de fábrica")
        reset.clicked.connect(self.reset_page)
        head = QHBoxLayout()
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(reset)
        layout.addLayout(head)
        self.parts["widgets"], self.parts["notes"], self.parts["reset"] = {}, {}, reset
        self.page_labels = []
        cat_opts = [o for o in OPTIONS if o.category == category]
        away = self.folded(cat_opts)
        for n, option in enumerate(cat_opts):
            if option.kind == SECTION:
                mine = []  # las opciones de este apartado
                for other in cat_opts[n + 1:]:
                    if other.kind == SECTION:
                        break
                    mine.append(other)
                if all(o in away for o in mine):
                    continue
                caption = QLabel(option.label)
                caption.setObjectName("muted")
                bold = QFont(caption.font())
                bold.setWeight(QFont.Weight.DemiBold)
                caption.setFont(bold)
                caption.setContentsMargins(0, theme.SPACE["section"], 0, theme.SPACE["tight"])
                layout.addWidget(caption)
            elif option not in away:
                self.add_option(layout, option)
        self.parts["copy"] = self.parts["more"] = None
        if away or category in self.unfolded:
            more = self.parts["more"] = QPushButton(f"Más opciones de esta página ({len(away)})" if away else "Menos opciones")
            more.setToolTip("Las avanzadas. Para verlas siempre: Apariencia → Modo → Avanzado")
            more.clicked.connect(self.fold)
            row = QHBoxLayout()
            row.addWidget(more)
            row.addStretch(1)
            layout.addLayout(row)
        if self.is_book() and self.scope == "book":
            # Verbo explícito para distinguirlo del selector «Aplicar a» de arriba
            copy_btn = QPushButton("Copiar esta página a «Libros nuevos»")
            copy_btn.setToolTip("Copia una vez los valores de esta página a los de «Libros nuevos». Para editarlos "
                                "directamente, elige «Libros nuevos» arriba.")
            copy_note = QLabel("")
            copy_note.setObjectName("ok")
            copy_note.hide()
            keys = [o.key for o in cat_opts if o.kind != SECTION]

            def copy_to_new():
                self.defaults.update({k: self.owner.fields()[k].get() for k in keys})
                copy_note.setText(f"{theme.ICONS['ok']} Copiado a «Libros nuevos»")
                copy_note.show()
                qtk.after(2500, lambda: shiboken6.isValid(copy_note) and copy_note.hide())

            copy_btn.clicked.connect(copy_to_new)
            copy_row = QHBoxLayout()
            copy_row.setContentsMargins(0, theme.SPACE["tight"], 0, 0)
            copy_row.addWidget(copy_btn)
            copy_row.addWidget(copy_note)
            copy_row.addStretch(1)
            layout.addLayout(copy_row)
            self.parts["copy"] = copy_btn
        layout.addStretch(1)
        old = self.scroll.takeWidget()  # setWidget la borraría ya, con la señal de su lista desplegable a medias: se cerraba
        self.scroll.setWidget(page)
        if old is not None:
            old.hide()
            old.deleteLater()

    def folded(self, options):
        """Las opciones de una página que el modo sencillo deja tras «Más opciones»: ninguna si no quedaría nada a la vista,
        ni las que encuentra el buscador."""
        if self.values["level"] != SIMPLE:
            self.unfolded.clear()
            return []
        away = [o for o in options if o.kind != SECTION and o.key not in ESSENTIAL]
        if self.category in self.unfolded or len(away) == sum(o.kind != SECTION for o in options):
            return []
        found = find(self.parts["search"].text())
        return [o for o in away if o not in found]

    def fold(self):
        self.unfolded ^= {self.category}
        self.show(self.category)
        self.parts["more"].setFocus()

    def reset_page(self):
        """«Restablecer»: pide confirmación y vuelve las opciones de la página a sus valores de fábrica."""
        where = f"«{self.category}»"
        if self.is_book():
            where += " para este libro" if self.scope == "book" else " para libros nuevos"
        extra = " Tus claves de API se conservarán." if self.category in ("Traducción", "Internet") else ""
        if not qtk.messagebox.askyesno(
            "Restablecer opciones",
            f"¿Volver las opciones de {where} a sus valores de fábrica?{extra}",
            parent=self.win,
        ):
            return
        factory = {**self.owner.factory, **self.owner.app_factory()}
        for option in OPTIONS:
            if option.category == self.category and option.key in factory and option.kind not in ("translate", "secret"):
                self.store(option.key, copy.deepcopy(factory[option.key]))
        fixed = self.profiles.get(self.get("profile"), {})
        if any(self.get(key) != value for key, value in fixed.items()):  # como put: el perfil ya no dice lo que hay
            self.store("profile", "Personalizado")
        if self.category == "Traducción":  # motor e idiomas de fábrica; las claves guardadas no se pierden
            data = self.values.setdefault("translate", {})
            data.update(engine=next(iter(translate.ENGINES)), src="auto", dst="es", base="")
        if self.category == "Informe de calidad":  # todos los avisos, cada uno con su gravedad de siempre
            self.values.update(quality_off=[], quality_levels={})
        if self.is_book() and self.scope == "book":
            self.owner.update_preview()
        if self.category == "Apariencia":
            self.owner.theme_var.set(self.values["theme"])
            self.owner.settings.update(accent=self.values["accent"], ui_font=self.values["ui_font"])
            self.owner.apply_theme()
            self.sync_label_width()
        self.show(self.category)

    def add_option(self, layout, option):
        """Control de una opción y, debajo, su ayuda en gris."""
        special = {"translate": self.translation_page, "words": self.words_option, "quality": self.quality_option,
                   "grammar": self.grammar_option}
        if option.kind in special:  # con su propia página: no son un valor suelto
            special[option.kind](layout, option)
            return
        key, value = option.key, self.get(option.key)
        if option.kind in ("folder", "file"):
            widget = QLabel(value or "Ninguna")
            widget.setWordWrap(True)
            pick, stop = QPushButton("Elegir…"), QPushButton("Dejar de vigilar" if key == "watch" else "Quitar")
            stop.setEnabled(bool(value))
            pick.clicked.connect(lambda: self.pick_folder(key) if option.kind == "folder" else self.pick_file(key))
            stop.clicked.connect(lambda: (self.put(key, ""), self.show(self.category)))
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            if key != "watch":  # la carpeta vigilada tiene su página; lo demás comparte la suya
                line.addWidget(self.make_label(f"{option.label}:"))
            line.addWidget(widget, 1)
            line.addWidget(pick)
            line.addWidget(stop)
        elif option.kind == "color":
            from lnc.editor.texteditor import color_picker
            widget = QToolButton()
            widget.setObjectName("menu")
            widget.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            widget.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            widget.setIconSize(QSize(14, 14))
            widget.setMinimumWidth(190)
            menu = QMenu(widget)
            widget.setMenu(menu)
            qtk.attach(widget, menu)

            def paint_color(hex_color, btn=widget):
                clean = convert.separator_color_value(hex_color)
                if clean:
                    pix = QPixmap(28, 28)
                    pix.setDevicePixelRatio(2)
                    pix.fill(Qt.GlobalColor.transparent)
                    p = QPainter(pix)
                    p.setRenderHint(QPainter.RenderHint.Antialiasing)
                    p.setBrush(QColor(clean))
                    p.setPen(QPen(QColor(128, 128, 128, 160), 1))
                    p.drawRoundedRect(1, 1, 12, 12, 3, 3)
                    p.end()
                    btn.setIcon(QIcon(pix))
                    label = color_picker.NAMES.get(clean)
                    btn.setText(f" {label} ({clean.upper()})" if label else f" {clean.upper()}")
                else:
                    btn.setIcon(color_picker.none_icon(14))
                    btn.setText(" Automático (del texto)")

            def pick_color(picked, k=key, paint=paint_color):
                clean = convert.separator_color_value(picked)
                self.put(k, clean)
                paint(clean)

            def fill_color_menu(m=menu, k=key, opt=option, pick=pick_color):
                m.clear()
                color_picker.fill_menu(m, self.win, self.owner, pick, reset_label="Automático (del texto)",
                                       title=opt.label, current=self.get(k) or None,
                                       groups=[("Tintas para texto", color_picker.INKS)])

            menu.aboutToShow.connect(fill_color_menu)
            fill_color_menu()
            paint_color(value)
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.addWidget(self.make_label(f"{option.label}:"))
            line.addWidget(widget)
            line.addStretch(1)
        elif option.kind == "secret":  # clave cifrada (translate.protect), como la de LanguageTool
            widget = QLineEdit(translate.unprotect(str(value or "")))
            widget.setEchoMode(QLineEdit.EchoMode.Password)
            widget.setPlaceholderText("Clave API")
            widget.setMinimumWidth(260)

            def keep(text, key=key):
                try:
                    self.put(key, translate.kept_key(self.get(key) or "", text.strip()))
                except OSError:  # sin cifrar no se guarda
                    self.put(key, "")
            widget.textChanged.connect(keep)
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.addWidget(self.make_label(f"{option.label}:"))
            line.addWidget(widget)
            line.addStretch(1)
        elif option.kind == "check":
            widget = QCheckBox(option.label)
            widget.setChecked(bool(value))
            widget.toggled.connect(lambda on, key=key: self.put(key, on))
            row = widget
        else:
            if option.kind == "number":
                widget = QSpinBox()
                low, high, step = NUMBERS.get(key, (0, 10000, 1))
                widget.setRange(low, high)
                widget.setSingleStep(step)
                widget.setValue(int(value))
                widget.valueChanged.connect(lambda n, key=key: self.put(key, n))
            else:
                widget = QComboBox()
                values = list(self.choices.get(key, []))
                widget.setMinimumContentsLength(18)
                if option.kind == "language":  # el nombre a la vista, el código («es») en el libro
                    if str(value) not in values:  # uno puesto a mano en un libro viejo («es-MX»): se conserva
                        values.append(str(value))
                    for code in values:
                        widget.addItem(translate.LANGS.get(code, code), code)
                    widget.setCurrentIndex(max(0, widget.findData(str(value))))
                    widget.activated.connect(lambda _, w=widget, key=key: self.put(key, w.currentData()))
                elif option.kind == "editable_choice":
                    widget.setEditable(True)
                    widget.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
                    if str(value) not in values and value not in (None, ""):
                        values.append(str(value))
                    widget.addItems(values)
                    widget.setCurrentText(str(value or ""))
                    widget.currentTextChanged.connect(lambda text, key=key: self.put(key, text))
                else:
                    if str(value) not in values and value not in (None, ""):  # uno propio («◇», una letra suelta)
                        values.append(str(value))
                    widget.addItems(values)
                    widget.setCurrentText(str(value))
                    widget.activated.connect(lambda _, w=widget, key=key: self.put(key, w.currentText()))
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.addWidget(self.make_label(f"{option.label}:"))
            line.addWidget(widget)
            line.addStretch(1)
        note = QLabel(option.help)
        note.setObjectName("muted")
        note.setWordWrap(True)
        note.setContentsMargins(22 if option.kind == "check" else 0, 0, 0, 8)
        fixed = self.profiles.get(self.get("profile"), {})
        if key in fixed and key != "profile":
            note.setText(f"{option.help} Del perfil {self.get('profile')}: cambiarla pasa el perfil a «Personalizado».")
        text = self.parts["search"].text().strip()
        if text and option in find(text):
            if row is widget:  # casilla suelta: en su contenedor, así el resaltado lleva margen y sigue al tema
                wrap = QWidget(objectName="hit")
                wrap.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
                box = QHBoxLayout(wrap)
                box.setContentsMargins(4, 2, 4, 2)
                box.addWidget(row)
                row = wrap
            else:
                row.setObjectName("hit")
                row.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
                row.layout().setContentsMargins(4, 2, 4, 2)
        layout.addWidget(row)
        layout.addWidget(note)
        if option.kind == "folder":
            self.parts["watch_error"] = None
            if value and not Path(value).is_dir():
                error = QLabel("La carpeta ya no existe: elige otra o deja de vigilarla." if key == "watch" else
                               "La carpeta ya no existe: elige otra o quítala.")
                error.setObjectName("warn")
                layout.addWidget(error)
                self.parts["watch_error"] = error
        self.parts["widgets"][key], self.parts["notes"][key] = widget, note

    def translation_page(self, layout, option):
        """Motor, modelo, URL y clave del motor elegido, e idiomas con los que empieza Traducir. La clave se guarda
        cifrada (translate.protect); todo espera a Aceptar."""
        data = self.values["translate"]
        for name in ("models", "keys", "catalogs", "free_active"):
            if not isinstance(data.get(name), dict):
                data[name] = {}
        engine, model, base, key = QComboBox(), QComboBox(), QLineEdit(), QLineEdit()
        src, dst, status = QComboBox(), QComboBox(), QLabel("")
        engine.addItems(list(translate.ENGINES))
        engine.setCurrentIndex(max(0, engine.findText(str(data.get("engine", "")))))
        # Se elige de los que da «Buscar modelos» u «Otro…» para escribirlo
        model.setItemDelegate(model_catalog.Labels(model))
        model.setMinimumContentsLength(22)
        model.setPlaceholderText("Elige uno")
        base.setPlaceholderText("http://localhost:11434/v1")
        base.setMinimumWidth(260)
        key.setEchoMode(QLineEdit.EchoMode.Password)
        key.setMinimumWidth(260)
        eye = QPushButton(theme.ICONS["show"])
        eye.setToolTip("Mostrar u ocultar la clave")
        eye.clicked.connect(lambda: key.setEchoMode(QLineEdit.EchoMode.Normal if key.echoMode()
                                                    == QLineEdit.EchoMode.Password else QLineEdit.EchoMode.Password))
        models_btn = QPushButton("Buscar modelos")
        probe = QPushButton("Probar conexión")
        probe.setToolTip("Envía una frase de ejemplo sin usar tu libro. El proveedor elegido puede cobrar.")
        for code, name in translate.LANGS.items():
            src.addItem(name, code)
            if code != "auto":
                dst.addItem(name, code)
        src.setCurrentIndex(max(0, src.findData(data.get("src", "auto"))))
        dst.setCurrentIndex(max(0, dst.findData(data.get("dst", "es"))))
        status.setObjectName("muted")
        status.setTextFormat(Qt.TextFormat.PlainText)
        status.setWordWrap(True)
        status.hide()
        rows, shown = {}, {"name": engine.currentText()}  # el motor cuyos campos se ven ahora

        def set_status(text):
            status.setText(text)
            status.setVisible(bool(text))

        def labelled(text, *widgets):
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.addWidget(self.make_label(text))
            for widget in widgets:
                line.addWidget(widget)
            line.addStretch(1)
            layout.addWidget(row)
            return row

        labelled("Motor:", engine)
        rows["model"] = labelled("Modelo:", model, models_btn, probe)
        detail = QLabel()
        detail.setObjectName("muted")
        detail.setWordWrap(True)
        detail.setTextFormat(Qt.TextFormat.PlainText)
        only = model_catalog.FreeFilter(model, data, shown, base, detail)
        batch = model_catalog.CheckFree(only, engine, key, models_btn, probe, set_status)
        layout.addLayout(qtk.row(only, batch, 1))
        layout.addWidget(detail)
        rows["base"] = labelled("URL:", base)
        rows["key"] = labelled("Clave:", key, eye)
        labelled("Traducir de:", src, QLabel("a"), dst)
        layout.addWidget(status)
        note = QLabel(option.help)
        note.setObjectName("muted")
        note.setWordWrap(True)
        layout.addWidget(note)

        def keep():
            """Lo escrito, al motor cuyos campos se ven; la clave, cifrada (sin cifrar no se guarda)."""
            name = shown["name"]
            data.update(engine=engine.currentText(), src=src.currentData(), dst=dst.currentData())
            if model.currentIndex() >= 0 and (only.isChecked() or model.currentIndex() != model.count() - 1):
                data["models"][name] = model.currentText().strip()
                model.setProperty("chosen", model.currentText())
            try:
                data["keys"][name] = translate.kept_key(data["keys"].get(name, ""), key.text().strip())
            except OSError:
                data["keys"].pop(name, None)
            if translate.ENGINES[name].get("custom"):
                data["base"] = base.text().strip()

        def changed_account():
            data["catalogs"].pop(shown["name"], None)
            keep()
            tell_where()
            only.refresh()

        def tell_where():
            """A dónde irá el texto con lo elegido, y qué hace falta para usarlo."""
            info = translate.ENGINES[shown["name"]]
            flow = privacy.translation(shown["name"], base.text().strip(), model.currentText().strip(), api_key=key.text())
            how = ("Elige «Predeterminado» para usar el modelo de la CLI. Confirma el acceso con «Probar conexión»." if info.get("cli")
                   else "Comprueba el proveedor y el modelo antes de continuar: probar también puede gastar." if info.get("configured")
                   else "Requiere la CLI de OpenCode 2. Busca un modelo gratuito (-free)." if info["kind"] == "opencode" else option.help)
            note.setText(f"{flow.to} {flow.cost} {flow.warning} {flow.kept} {how}")

        def show_engine():
            name = shown["name"] = engine.currentText()
            info = translate.ENGINES[name]
            for widget in (model, base, key):
                widget.blockSignals(True)  # poner los valores del motor no es escribir
            saved = data["keys"].get(name, "")
            plain = translate.unprotect(saved)
            key.setText(plain)
            base.setText(data.get("base") or info.get("base", ""))
            for widget in (model, base, key):
                widget.blockSignals(False)
            rows["model"].setVisible("model" in info)
            rows["base"].setVisible(bool(info.get("custom")))
            rows["key"].setVisible(info["kind"] not in ("google", "opencode", "cli"))
            probe.setVisible("model" in info)
            batch.setVisible("model" in info and not info.get("cli"))
            only.refresh()
            tell_where()
            key.setPlaceholderText("Opcional" if info.get("custom") else "Clave API")
            # Versión portable llevada a otro equipo: DPAPI no puede leer claves de otro usuario/PC
            if saved and not plain and info["kind"] != "google":
                set_status("La clave guardada pertenece a otro usuario o equipo y no se puede leer aquí; "
                           "vuelve a escribirla.")
            else:
                set_status("")

        def find_models(test=False):
            """La lista de modelos de la API, en un hilo: sin conexión tardaría en fallar."""
            name, info = engine.currentText(), translate.ENGINES[engine.currentText()]
            if info.get("key") and not key.text().strip():
                set_status(f"Falta la clave de {name}: sin ella la API no da la lista.")
                return
            found, url = queue.Queue(), base.text().strip() if info.get("custom") else ""
            typed, chosen = key.text().strip(), model.currentText().strip()
            if test and not chosen:
                set_status("Busca y elige un modelo antes de probarlo.")
                return

            def ask():
                try:
                    if test:
                        translate.translate(name, ["The moon shines."], "en", "es", model=chosen,
                                            api_key=typed, base=url)
                        found.put(None)
                    else:
                        found.put(translate.models(name, typed, url))
                except Exception as e:  # TranslateError ya viene en español
                    found.put(e)

            models_btn.setEnabled(False)
            probe.setEnabled(False)
            batch.setEnabled(False)
            if test:
                set_status("Probando el modelo con una frase de ejemplo…")
            else:
                models_btn.setText("Buscando…")
            threading.Thread(target=ask, daemon=True).start()

            def wait():
                if not shiboken6.isValid(models_btn):  # Opciones se cerró o cambió de página
                    return
                try:
                    result = found.get_nowait()
                except queue.Empty:
                    qtk.after(200, wait)
                    return
                models_btn.setText("Buscar modelos")
                models_btn.setEnabled(True)
                probe.setEnabled(True)
                batch.setEnabled(True)
                if engine.currentText() != name:
                    return
                if typed != key.text().strip() or (info.get("custom") and url != base.text().strip()):
                    set_status("La conexión cambió. Vuelve a intentarlo.")
                    return
                if test and chosen != model.currentText().strip():
                    set_status("")
                    return
                if test:
                    entry = data["catalogs"].setdefault(name, {"ids": []})
                    model_catalog.record(entry, chosen, result)
                    only.refresh()
                    set_status(str(result) if result else "Conexión correcta. Se tradujo la frase de prueba.")
                    return
                if isinstance(result, Exception) or not result:
                    set_status(str(result) if result else f"{name} no devolvió ningún modelo.")
                    return
                model_catalog.save(data, name, result)
                if not only.isChecked():
                    current = model.currentText().strip()
                    if info["kind"] == "opencode" and current not in result:
                        current = ""
                    data["models"][name] = current or result[0]
                only.refresh()
                count = f"{len(result)} modelo" + ("s" if len(result) != 1 else "")
                if info.get("cli"):
                    source = {"agy": "Catálogo de Antigravity", "claude": "Alias de Claude Code", "codex": "Caché local de Codex"}
                    set_status(f"{source[info['cli']]}. La lista no confirma el acceso de tu cuenta.")
                else:
                    set_status(f"{name} ofrece {count}: elige uno en «Modelo».")

            qtk.after(200, wait)

        engine.activated.connect(lambda _: (keep(), show_engine(), keep()))
        model.currentTextChanged.connect(lambda _: (keep(), only.describe(), tell_where()))
        base.textChanged.connect(changed_account)
        key.textChanged.connect(changed_account)
        src.activated.connect(lambda _: keep())
        dst.activated.connect(lambda _: keep())
        models_btn.clicked.connect(lambda: find_models())
        probe.clicked.connect(lambda: find_models(True))
        show_engine()
        self.parts.update(engine=engine, model=model, base=base, key=key, eye=eye, src=src, dst=dst,
                          models=find_models, probe=probe, status=status, detail=detail, only=only, batch=batch)

    def words_option(self, layout, option):
        """Las palabras del diccionario del libro (y de su serie), cada una con «Quitar». Sin libro no hay."""
        layout.addWidget(QLabel(f"{option.label}:"))
        words = self.values.get("words")
        if words is None:
            note = QLabel("Abre un libro para ver las palabras de su diccionario.")
            note.setObjectName("muted")
            layout.addWidget(note)
            return
        listing = QListWidget()
        listing.addItems(sorted(words, key=fold))
        listing.setMinimumHeight(160)
        remove = QPushButton("Quitar")
        remove.setEnabled(False)
        listing.currentRowChanged.connect(lambda row: remove.setEnabled(row >= 0))

        def drop():
            item = listing.currentItem()
            if item:
                self.values["words"] = [w for w in self.values["words"] if w != item.text()]
                listing.takeItem(listing.row(item))

        remove.clicked.connect(drop)
        line = QHBoxLayout()
        line.addWidget(listing, 1)
        line.addWidget(remove, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(line)
        note = QLabel(option.help if words else "Aún no hay ninguna: se añaden en «Ortografía…».")
        note.setObjectName("muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.parts["widgets"]["words"] = listing

    def grammar_option(self, layout, option):
        """Motor de LanguageTool; la dirección del servidor propio y el usuario y la clave de Premium solo con el
        suyo. La clave se guarda cifrada (translate.protect); todo espera a Aceptar."""
        data = self.values["grammar"] = dict(self.values.get("grammar") or {})
        engine, url, user, key = QComboBox(), QLineEdit(str(data.get("url") or "")), QLineEdit(), QLineEdit()
        for code, name in grammar.ENGINES.items():
            engine.addItem(name, code)
        engine.setCurrentIndex(max(0, engine.findData(data.get("engine"))))
        url.setPlaceholderText("http://localhost:8081")
        user.setText(str(data.get("user") or ""))
        user.setPlaceholderText("Correo de la cuenta")
        key.setText(translate.unprotect(str(data.get("key") or "")))
        key.setEchoMode(QLineEdit.EchoMode.Password)
        key.setPlaceholderText("Clave API")
        eye = QPushButton(theme.ICONS["show"])
        eye.setToolTip("Mostrar u ocultar la clave")
        eye.clicked.connect(lambda: key.setEchoMode(QLineEdit.EchoMode.Normal if key.echoMode()
                                                    == QLineEdit.EchoMode.Password else QLineEdit.EchoMode.Password))
        rows = {}
        for name, text, widgets in (("engine", "Revisión de gramática:", (engine,)), ("url", "Servidor:", (url,)),
                                    ("user", "Usuario:", (user,)), ("key", "Clave:", (key, eye))):
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.addWidget(self.make_label(text))
            for widget in widgets:
                if widget in (url, user, key):
                    widget.setMinimumWidth(260)
                line.addWidget(widget)
            line.addStretch(1)
            layout.addWidget(row)
            rows[name] = row

        def keep():
            try:
                secret = translate.kept_key(data.get("key", ""), key.text().strip())
            except OSError:  # sin cifrar no se guarda
                secret = ""
            data.update(engine=engine.currentData(), url=url.text().strip(), user=user.text().strip(), key=secret)
            rows["url"].setVisible(data["engine"] == "custom")
            for name in ("user", "key"):
                rows[name].setVisible(data["engine"] == "premium")

        engine.currentIndexChanged.connect(lambda _: keep())  # con ratón, teclado o rueda: los campos de ese motor
        for widget in (url, user, key):
            widget.textChanged.connect(lambda _: keep())
        keep()
        note = QLabel(option.help)
        note.setObjectName("muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.parts["widgets"]["grammar"] = engine

    def quality_option(self, layout, option):
        """Cada tipo de aviso del informe con su casilla (verlo o no) y su gravedad."""
        note = QLabel(option.help)
        note.setObjectName("muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        off, levels = set(self.values["quality_off"]), dict(self.values["quality_levels"])
        rows, grid = {}, QGridLayout()
        grid.setColumnStretch(0, 1)
        layout.addLayout(grid)

        def set_level(action, pick, kind, level):
            pick.setText(action.text())
            others = {k: v for k, v in self.values["quality_levels"].items() if k != kind}
            self.values.update(quality_levels=others | ({kind: action.text()} if action.text() != level else {}))

        for kind, title, level in self.owner.quality_kinds():
            check = QCheckBox(title)
            check.setChecked(kind not in off)
            # Un botón con menú y no una QComboBox: con más de 80, montar las listas congelaba la ventana 2 s
            menu = QMenu(layout.parentWidget())
            group = QActionGroup(menu)
            for name in self.owner.quality_levels():
                action = group.addAction(menu.addAction(name))
                action.setCheckable(True)
                action.setChecked(name == levels.get(kind, level))
            pick = qtk.menu_button(levels.get(kind, level), menu)
            pick.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)  # todos del mismo ancho
            pick.setAccessibleName(f"Gravedad de «{title}»")
            menu.triggered.connect(lambda action, pick=pick, kind=kind, level=level: set_level(action, pick, kind, level))
            check.toggled.connect(lambda on, kind=kind: self.values.update(quality_off=sorted(
                (set(self.values["quality_off"]) - {kind}) if on else (set(self.values["quality_off"]) | {kind}))))
            grid.addWidget(check, len(rows), 0)
            grid.addWidget(pick, len(rows), 1)
            rows[kind] = (check, pick)
        self.parts["widgets"]["quality"] = rows

    def pick_file(self, key):
        path = qtk.filedialog.askopenfilename(filetypes=[FILE_TYPES[key]])
        if path:
            self.put(key, path)
            self.show(self.category)

    def pick_folder(self, key):
        folder = self.owner.ask_folder() if key == "watch" else qtk.filedialog.askdirectory(
            title="Carpeta donde guardar los EPUB")
        if folder:
            self.put(key, folder)
            self.show(self.category)

    def accept(self):
        self.owner.accept_options(self.defaults, self.values)
        self.close()

    def cancel(self):
        self.owner.restore_options(self.book_before, self.values_before)
        self.close()

    def escape(self):
        """Esc o la ✕: con texto en el buscador lo vacía; si no, como Cancelar."""
        if self.parts["search"].text():
            self.parts["search"].clear()
        else:
            self.cancel()

    def close(self):
        self.win.on_reject = None
        self.win.close()
        if self.on_close:
            self.on_close()
