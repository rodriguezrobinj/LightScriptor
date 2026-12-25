"""Diálogo «Configurar índice de contenido»: todos los ajustes del índice con vista previa en vivo."""
import io
import re
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pymupdf
from PySide6.QtCore import QSignalBlocker, QTimer, Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QSizePolicy, QSplitter, QTabWidget, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)
import shiboken6

from lnc.motor import convert
from lnc.qt import qtk, theme
from lnc.ventana.pages import DEVICES, page_pixmap

TOC_KEYS = (
    "contents", "toc_title", "toc_subtitles", "toc_nav_subtitles",
    "toc_inc_synopsis", "toc_inc_credits", "toc_inc_front_imgs", "toc_inc_notes",
    "toc_style", "toc_heading_align", "toc_sub_layout", "toc_sub_style",
    "reading", "toc_reading_format", "toc_reading_total",
)
PAGE_LEVELS = ("Solo capítulos", "Capítulos y subtítulos")


def _parse_nav_tree(nav_xml):
    """Extrae la jerarquía [(etiqueta, [hijos...])] del <nav epub:type="toc"> de nav.xhtml."""
    try:
        root = ET.fromstring(nav_xml)
    except ET.ParseError:
        return []
    toc_nav = None
    for elem in root.iter():
        if elem.tag.rsplit("}", 1)[-1] == "nav":
            attrs = {k.rsplit("}", 1)[-1]: v for k, v in elem.attrib.items()}
            if attrs.get("type") == "toc" or attrs.get("id") == "toc":
                toc_nav = elem
                break
    if toc_nav is None:
        return []

    def walk_ol(ol):
        nodes = []
        for child in ol:
            if child.tag.rsplit("}", 1)[-1] != "li":
                continue
            label, kids = "", []
            for part in child:
                tag = part.tag.rsplit("}", 1)[-1]
                if tag in ("a", "span") and not label:
                    label = "".join(part.itertext()).strip()
                elif tag == "ol":
                    kids.extend(walk_ol(part))
            if label or kids:
                nodes.append((label or "(sin título)", kids))
        return nodes

    for child in toc_nav:
        if child.tag.rsplit("}", 1)[-1] == "ol":
            return walk_ol(child)
    return []


def _card(title):
    """Tarjeta con título de sección y layout interior."""
    frame = QFrame(objectName="card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(12, 10, 12, 10)
    layout.setSpacing(8)
    head = QLabel(title)
    head.setObjectName("section")
    layout.addWidget(head)
    return frame, layout


def _combo(items, editable=False):
    box = QComboBox()
    box.setMinimumContentsLength(16)
    if editable:
        box.setEditable(True)
        box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    box.addItems(list(items))
    return box


class TocConfigDialog:
    """Configuración visual del índice de contenido: controles agrupados a la izquierda y vista previa en vivo
    (página del libro e índice del lector) a la derecha."""

    def __init__(self, owner):
        self.owner = owner
        fields = owner.fields()
        self.state = {key: fields[key].get() for key in TOC_KEYS}
        self.caps = owner.toc_book_capabilities()
        self.tmpdir = tempfile.TemporaryDirectory(prefix="lnc-toc-")
        self.epub_path = Path(self.tmpdir.name) / "toc.epub"
        self.doc = None
        self.pages = []
        self.page_index = 0
        self.closed = False

        win, column = owner.dialog("Configurar índice de contenido", modal=True)
        self.win = win
        win.resize(980, 640)
        win.on_reject = self.cancel

        split = QSplitter(Qt.Orientation.Horizontal)
        column.addWidget(split, 1)

        # Panel izquierdo: controles en tarjetas desplazables
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.Shape.NoFrame)
        left_body = QWidget()
        left = QVBoxLayout(left_body)
        left.setContentsMargins(0, 0, 6, 0)
        left.setSpacing(10)

        # 1. Qué incluir
        inc_card, inc_col = _card("Qué incluir")
        self.contents_chk = QCheckBox("Incluir página de índice en el libro")
        self.contents_chk.setToolTip("Añade la página del índice tras la portada del EPUB")
        inc_col.addWidget(self.contents_chk)

        inc_grid = QGridLayout()
        inc_grid.setContentsMargins(0, 2, 0, 0)
        inc_grid.setHorizontalSpacing(10)
        inc_grid.setVerticalSpacing(6)
        self.title_box = _combo(convert.TOC_TITLE_CHOICES, editable=True)
        self.title_box.setToolTip("Encabezado de la página de índice (puedes elegir uno o escribir el tuyo)")
        self.page_levels_box = _combo(PAGE_LEVELS)
        self.page_levels_box.setToolTip("Qué niveles aparecen en la página de índice dentro del libro")
        self.nav_levels_box = _combo(convert.TOC_NAV_CHOICES)
        self.nav_levels_box.setToolTip("Qué niveles aparecen en el menú de navegación del lector (Kindle, Kobo…)")
        self._add_grid_row(inc_grid, 0, "Título de la página:", self.title_box)
        self._add_grid_row(inc_grid, 1, "En la página del libro:", self.page_levels_box)
        self._add_grid_row(inc_grid, 2, "En el índice del lector:", self.nav_levels_box)
        inc_col.addLayout(inc_grid)

        aux_lbl = QLabel("Páginas adicionales en la página del índice:")
        aux_lbl.setObjectName("muted")
        aux_lbl.setContentsMargins(0, 4, 0, 0)
        inc_col.addWidget(aux_lbl)
        aux_grid = QGridLayout()
        aux_grid.setContentsMargins(4, 0, 0, 0)
        aux_grid.setHorizontalSpacing(12)
        aux_grid.setVerticalSpacing(4)
        self.inc_synopsis_chk = QCheckBox("Sinopsis")
        self.inc_credits_chk = QCheckBox("Página de título / créditos")
        self.inc_front_imgs_chk = QCheckBox("Ilustraciones iniciales")
        self.inc_notes_chk = QCheckBox("Notas")
        self._set_aux_tips()
        aux_grid.addWidget(self.inc_synopsis_chk, 0, 0)
        aux_grid.addWidget(self.inc_credits_chk, 0, 1)
        aux_grid.addWidget(self.inc_front_imgs_chk, 1, 0)
        aux_grid.addWidget(self.inc_notes_chk, 1, 1)
        inc_col.addLayout(aux_grid)
        left.addWidget(inc_card)

        # 2. Diseño de la página
        design_card, design_col = _card("Diseño de la página")
        design_grid = QGridLayout()
        design_grid.setContentsMargins(0, 0, 0, 0)
        design_grid.setHorizontalSpacing(10)
        design_grid.setVerticalSpacing(6)
        self.style_box = _combo(convert.TOC_STYLE_CHOICES)
        self.style_box.setToolTip("Maquetación visual de la página de índice")
        self.align_box = _combo(convert.TOC_ALIGN_CHOICES)
        self.align_box.setToolTip("Alineación del título de la página de índice")
        self._add_grid_row(design_grid, 0, "Diseño:", self.style_box)
        self._add_grid_row(design_grid, 1, "Encabezado:", self.align_box)
        design_col.addLayout(design_grid)
        left.addWidget(design_card)

        # 3. Aspecto de los subtítulos
        sub_card, sub_col = _card("Aspecto de los subtítulos")
        sub_grid = QGridLayout()
        sub_grid.setContentsMargins(0, 0, 0, 0)
        sub_grid.setHorizontalSpacing(10)
        sub_grid.setVerticalSpacing(6)
        self.sub_layout_box = _combo(convert.TOC_SUB_LAYOUT_CHOICES)
        self.sub_layout_box.setToolTip("Cómo se ordenan los subtítulos debajo de cada capítulo")
        self.sub_style_box = _combo(convert.TOC_SUB_STYLE_CHOICES)
        self.sub_style_box.setToolTip("Aspecto del texto de los subtítulos")
        self._add_grid_row(sub_grid, 0, "Disposición:", self.sub_layout_box)
        self._add_grid_row(sub_grid, 1, "Estilo del texto:", self.sub_style_box)
        sub_col.addLayout(sub_grid)
        left.addWidget(sub_card)

        # 4. Tiempo de lectura
        read_card, read_col = _card("Tiempo de lectura")
        self.reading_chk = QCheckBox("Mostrar minutos por capítulo")
        self.reading_chk.setToolTip("Añade la duración estimada de lectura junto a cada capítulo")
        read_col.addWidget(self.reading_chk)
        read_grid = QGridLayout()
        read_grid.setContentsMargins(0, 0, 0, 0)
        read_grid.setHorizontalSpacing(10)
        read_grid.setVerticalSpacing(6)
        self.reading_fmt_box = _combo(convert.TOC_READING_FORMATS)
        self.reading_fmt_box.setToolTip("Formato visual de los minutos junto al capítulo")
        self._add_grid_row(read_grid, 0, "Formato:", self.reading_fmt_box)
        read_col.addLayout(read_grid)
        self.reading_total_chk = QCheckBox("Mostrar tiempo total del libro bajo el título")
        self.reading_total_chk.setToolTip("Muestra el total estimado del volumen debajo del encabezado del índice")
        read_col.addWidget(self.reading_total_chk)
        left.addWidget(read_card)

        left.addStretch(1)
        left_scroll.setWidget(left_body)
        split.addWidget(left_scroll)

        # Panel derecho: vista previa en vivo (Página del libro + Índice del lector)
        preview_card, preview_col = _card("Vista previa")
        self.dark_chk = QCheckBox("Oscuro")
        self.dark_chk.setChecked(bool(owner.dark_var.get()))
        head_row = QHBoxLayout()
        head_row.setContentsMargins(0, 0, 0, 0)
        # Reemplaza el encabezado simple de _card por uno con la casilla «Oscuro» a la derecha
        title_item = preview_col.takeAt(0)
        if title_item and title_item.widget():
            head_row.addWidget(title_item.widget())
        head_row.addStretch(1)
        head_row.addWidget(self.dark_chk)
        preview_col.addLayout(head_row)

        self.tabs = QTabWidget()
        # Pestaña 1: Página del libro
        page_tab = QWidget()
        page_lay = QVBoxLayout(page_tab)
        page_lay.setContentsMargins(6, 6, 6, 6)
        page_lay.setSpacing(6)
        self.preview_label = QLabel()
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setWordWrap(True)
        self.preview_label.setMinimumSize(280, 300)  # con 380 no cabía en una pantalla al 125 % (582 px)
        self.preview_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        page_lay.addWidget(self.preview_label, 1)

        nav_row = QHBoxLayout()
        nav_row.setContentsMargins(0, 0, 0, 0)
        self.prev_btn = QPushButton(theme.ICONS["prev"])
        self.prev_btn.setFixedWidth(34)
        self.next_btn = QPushButton(theme.ICONS["next"])
        self.next_btn.setFixedWidth(34)
        self.page_info = QLabel("Página 1 de 1")
        self.page_info.setObjectName("muted")
        self.page_info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        nav_row.addWidget(self.prev_btn)
        nav_row.addWidget(self.page_info, 1)
        nav_row.addWidget(self.next_btn)
        page_lay.addLayout(nav_row)
        self.tabs.addTab(page_tab, "Página del libro")

        # Pestaña 2: Índice del lector
        nav_tab = QWidget()
        nav_lay = QVBoxLayout(nav_tab)
        nav_lay.setContentsMargins(6, 6, 6, 6)
        nav_lay.setSpacing(6)
        self.nav_tree = QTreeWidget()
        self.nav_tree.setHeaderHidden(True)
        self.nav_tree.setIndentation(18)
        self.nav_tree.setRootIsDecorated(True)
        nav_lay.addWidget(self.nav_tree, 1)
        nav_hint = QLabel("Estructura que muestran Kindle, Kobo, Apple Books y otros lectores en su menú de navegación.")
        nav_hint.setObjectName("muted")
        nav_hint.setWordWrap(True)
        nav_lay.addWidget(nav_hint)
        self.tabs.addTab(nav_tab, "Índice del lector")

        preview_col.addWidget(self.tabs, 1)
        split.addWidget(preview_card)
        split.setSizes([500, 450])

        # Barra inferior
        self.reset_btn = QPushButton("Restablecer")
        self.reset_btn.setToolTip("Vuelve todos los ajustes del índice a sus valores de fábrica")
        self.save_defaults_chk = QCheckBox("Guardar también para libros nuevos")
        self.save_defaults_chk.setToolTip("Copia esta configuración a los valores predeterminados de «Libros nuevos»")
        accept_btn = QPushButton("Aceptar")
        accept_btn.setObjectName("primary")
        cancel_btn = QPushButton("Cancelar")

        footer = QHBoxLayout()
        footer.addWidget(self.reset_btn)
        footer.addSpacing(8)
        footer.addWidget(self.save_defaults_chk)
        footer.addStretch(1)
        footer.addWidget(accept_btn)
        footer.addWidget(cancel_btn)
        column.addLayout(footer)

        # Debounce corto para que escribir un título a mano no regenere el EPUB en cada tecla
        self.timer = QTimer(win)
        self.timer.setSingleShot(True)
        self.timer.setInterval(80)
        self.timer.timeout.connect(self.refresh_preview)

        self.parts = {
            "state": self.state,
            "contents": self.contents_chk,
            "toc_title": self.title_box,
            "page_levels": self.page_levels_box,
            "toc_nav_subtitles": self.nav_levels_box,
            "toc_inc_synopsis": self.inc_synopsis_chk,
            "toc_inc_credits": self.inc_credits_chk,
            "toc_inc_front_imgs": self.inc_front_imgs_chk,
            "toc_inc_notes": self.inc_notes_chk,
            "toc_style": self.style_box,
            "toc_heading_align": self.align_box,
            "toc_sub_layout": self.sub_layout_box,
            "toc_sub_style": self.sub_style_box,
            "reading": self.reading_chk,
            "toc_reading_format": self.reading_fmt_box,
            "toc_reading_total": self.reading_total_chk,
            "dark": self.dark_chk,
            "tabs": self.tabs,
            "preview_label": self.preview_label,
            "page_info": self.page_info,
            "prev_btn": self.prev_btn,
            "next_btn": self.next_btn,
            "nav_tree": self.nav_tree,
            "save_defaults": self.save_defaults_chk,
            "reset": self.reset_defaults,
            "accept": self.accept,
            "cancel": self.cancel,
            "refresh": self.refresh_preview,
        }

        self._sync_widgets()
        self._connect_signals(accept_btn, cancel_btn)
        self.refresh_preview()
        win.show()

    def _add_grid_row(self, grid, row, label_text, widget):
        lbl = QLabel(label_text)
        lbl.setFixedWidth(155)
        grid.addWidget(lbl, row, 0)
        grid.addWidget(widget, row, 1)
        grid.setColumnStretch(1, 1)

    def _set_aux_tips(self):
        tips = (
            (self.inc_synopsis_chk, "synopsis", "Incluye «Sinopsis» en la página de índice",
             "Sin sinopsis activa o vacía en este libro (puedes activarla en Opciones → Páginas)"),
            (self.inc_credits_chk, "credits", "Incluye «Página de título» en la página de índice",
             "La página de título y créditos está desactivada en este libro (Opciones → Páginas)"),
            (self.inc_front_imgs_chk, "front_imgs", "Incluye la sección inicial «Ilustraciones» en la página de índice",
             "Este libro no tiene ilustraciones iniciales antes del primer capítulo"),
            (self.inc_notes_chk, "notes", "Incluye «Notas» en la página de índice",
             "Este libro no tiene notas al final activadas (Opciones → Páginas)"),
        )
        for chk, key, active_tip, inactive_tip in tips:
            chk.setToolTip(active_tip if self.caps.get(key) else inactive_tip)

    def _connect_signals(self, accept_btn, cancel_btn):
        self.contents_chk.toggled.connect(lambda on: self._set("contents", bool(on)))
        self.title_box.currentTextChanged.connect(lambda txt: self._set("toc_title", txt, delayed=True))
        self.page_levels_box.currentIndexChanged.connect(lambda idx: self._set("toc_subtitles", idx == 1))
        self.nav_levels_box.currentTextChanged.connect(lambda txt: self._set("toc_nav_subtitles", txt))
        self.inc_synopsis_chk.toggled.connect(lambda on: self._set("toc_inc_synopsis", bool(on)))
        self.inc_credits_chk.toggled.connect(lambda on: self._set("toc_inc_credits", bool(on)))
        self.inc_front_imgs_chk.toggled.connect(lambda on: self._set("toc_inc_front_imgs", bool(on)))
        self.inc_notes_chk.toggled.connect(lambda on: self._set("toc_inc_notes", bool(on)))
        self.style_box.currentTextChanged.connect(lambda txt: self._set("toc_style", txt))
        self.align_box.currentTextChanged.connect(lambda txt: self._set("toc_heading_align", txt))
        self.sub_layout_box.currentTextChanged.connect(lambda txt: self._set("toc_sub_layout", txt))
        self.sub_style_box.currentTextChanged.connect(lambda txt: self._set("toc_sub_style", txt))
        self.reading_chk.toggled.connect(lambda on: self._set("reading", bool(on)))
        self.reading_fmt_box.currentTextChanged.connect(lambda txt: self._set("toc_reading_format", txt))
        self.reading_total_chk.toggled.connect(lambda on: self._set("toc_reading_total", bool(on)))
        self.dark_chk.toggled.connect(lambda _: self._render_page())
        self.prev_btn.clicked.connect(lambda: self._step(-1))
        self.next_btn.clicked.connect(lambda: self._step(1))
        self.reset_btn.clicked.connect(self.reset_defaults)
        accept_btn.clicked.connect(self.accept)
        cancel_btn.clicked.connect(self.cancel)

    def _sync_widgets(self):
        s = self.state
        pairs = (
            (self.contents_chk, bool(s["contents"])),
            (self.inc_synopsis_chk, bool(s["toc_inc_synopsis"])),
            (self.inc_credits_chk, bool(s["toc_inc_credits"])),
            (self.inc_front_imgs_chk, bool(s["toc_inc_front_imgs"])),
            (self.inc_notes_chk, bool(s["toc_inc_notes"])),
            (self.reading_chk, bool(s["reading"])),
            (self.reading_total_chk, bool(s["toc_reading_total"])),
        )
        for chk, val in pairs:
            with QSignalBlocker(chk):
                chk.setChecked(val)
        with QSignalBlocker(self.title_box):
            self.title_box.setCurrentText(str(s.get("toc_title") or "Contenido"))
        with QSignalBlocker(self.page_levels_box):
            self.page_levels_box.setCurrentIndex(1 if s["toc_subtitles"] else 0)
        combos = (
            (self.nav_levels_box, s["toc_nav_subtitles"]),
            (self.style_box, s["toc_style"]),
            (self.align_box, s["toc_heading_align"]),
            (self.sub_layout_box, s["toc_sub_layout"]),
            (self.sub_style_box, s["toc_sub_style"]),
            (self.reading_fmt_box, s["toc_reading_format"]),
        )
        for box, val in combos:
            with QSignalBlocker(box):
                box.setCurrentText(str(val))
        self._update_enabled()

    def _update_enabled(self):
        page_on = bool(self.state["contents"])
        subs_on = page_on and bool(self.state["toc_subtitles"])
        read_on = page_on and bool(self.state["reading"])
        for w in (self.title_box, self.page_levels_box, self.inc_synopsis_chk, self.inc_credits_chk,
                  self.inc_front_imgs_chk, self.inc_notes_chk, self.style_box, self.align_box,
                  self.reading_chk, self.reading_total_chk):
            w.setEnabled(page_on)
        for w in (self.sub_layout_box, self.sub_style_box):
            w.setEnabled(subs_on)
        self.reading_fmt_box.setEnabled(read_on)

    def _set(self, key, value, delayed=False):
        self.state[key] = value
        self._update_enabled()
        if delayed:
            self.timer.start()
        else:
            self.timer.stop()
            self.refresh_preview()

    def _close_doc(self):
        if self.doc is not None:
            try:
                self.doc.close()
            except Exception:
                pass
            self.doc = None
        self.pages = []

    def refresh_preview(self):
        """Reescribe el EPUB temporal del índice y actualiza ambas pestañas de vista previa."""
        if self.closed or not shiboken6.isValid(self.win):
            return
        self._close_doc()
        overrides = dict(self.state)
        overrides["toc_title"] = str(overrides.get("toc_title") or "").strip() or "Contenido"
        part, chapters, options, _ = self.owner.contents_preview_data(overrides=overrides)
        try:
            convert.write_epub(part, chapters, self.epub_path, **options)
            data = self.epub_path.read_bytes()
        except Exception:
            self.preview_label.setText("No se pudo generar la vista previa del índice.")
            self.page_info.setText("")
            self.prev_btn.setEnabled(False)
            self.next_btn.setEnabled(False)
            return

        # Actualizar árbol del índice del lector desde nav.xhtml (respetando si la página «Contenido» va o no)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            nav_xml = z.read("OEBPS/nav.xhtml").decode("utf-8", "ignore") if "OEBPS/nav.xhtml" in z.namelist() else ""
            opf = z.read("OEBPS/content.opf").decode("utf-8", "ignore") if "OEBPS/content.opf" in z.namelist() else ""
        self._fill_nav_tree(nav_xml, include_toc_entry=bool(self.state["contents"]),
                            toc_label=overrides["toc_title"])

        if not self.state["contents"]:
            self.preview_label.setPixmap(QPixmap())
            self.preview_label.setText(
                "El EPUB no incluirá página de índice.\n\n"
                "El lector seguirá mostrando el menú de navegación\n"
                "(puedes revisarlo en la pestaña «Índice del lector»)."
            )
            self.page_info.setText("Sin página de índice")
            self.prev_btn.setEnabled(False)
            self.next_btn.setEnabled(False)
            return

        size = DEVICES.get(self.owner.device_var.get(), (400, 560))
        epub = pymupdf.open(stream=data, filetype="epub")
        epub.layout(width=size[0], height=size[1], fontsize=11)
        refs = re.findall(r'<itemref\b[^>]*idref="([^"]+)"', opf)
        toc_ch = refs.index("contents") if "contents" in refs else 1
        if toc_ch < epub.chapter_count:
            self.pages = [(toc_ch, p) for p in range(epub.chapter_page_count(toc_ch))]
        self.doc = epub
        self.page_index = min(self.page_index, max(0, len(self.pages) - 1))
        self._render_page()

    def _fill_nav_tree(self, nav_xml, include_toc_entry=True, toc_label="Contenido"):
        self.nav_tree.clear()
        nodes = _parse_nav_tree(nav_xml)

        def add_nodes(parent, items):
            for text, kids in items:
                if not include_toc_entry and parent is None and text == toc_label:
                    continue
                item = QTreeWidgetItem([text])
                if parent is None:
                    self.nav_tree.addTopLevelItem(item)
                else:
                    parent.addChild(item)
                if kids:
                    add_nodes(item, kids)

        add_nodes(None, nodes)
        self.nav_tree.expandAll()

    def _render_page(self):
        if not self.doc or not self.pages:
            return
        page = self.doc.load_page(self.pages[self.page_index])
        box = self.preview_label.size()
        w = max(260, box.width() - 12)
        h = max(360, box.height() - 12)
        rect = page.rect
        zoom = min(w / max(1.0, rect.width), h / max(1.0, rect.height))
        dpr = self.win.devicePixelRatioF() or 1.0
        pix = page_pixmap(page, pymupdf.Matrix(zoom * dpr, zoom * dpr), dark=self.dark_chk.isChecked())
        fmt = QImage.Format.Format_RGBA8888 if pix.alpha else QImage.Format.Format_RGB888
        img = QImage(pix.samples, pix.width, pix.height, pix.stride, fmt).copy()
        img.setDevicePixelRatio(dpr)
        self.preview_label.setText("")
        self.preview_label.setPixmap(QPixmap.fromImage(img))
        total = len(self.pages)
        self.page_info.setText(f"Página {self.page_index + 1} de {total}")
        self.prev_btn.setEnabled(self.page_index > 0)
        self.next_btn.setEnabled(self.page_index + 1 < total)

    def _step(self, delta):
        if not self.pages:
            return
        new = max(0, min(len(self.pages) - 1, self.page_index + delta))
        if new != self.page_index:
            self.page_index = new
            self._render_page()

    def reset_defaults(self):
        """Restablece los controles del diálogo a los valores de fábrica del índice."""
        factory = self.owner.factory
        for key in TOC_KEYS:
            if key in factory:
                self.state[key] = factory[key]
        self._sync_widgets()
        self.refresh_preview()

    def _cleanup(self):
        self.closed = True
        self.timer.stop()
        self._close_doc()
        try:
            self.tmpdir.cleanup()
        except OSError:
            pass

    def accept(self):
        """Aplica los cambios al libro (y opcionalmente a «Libros nuevos»), actualiza vistas y cierra."""
        self.state["toc_title"] = str(self.state.get("toc_title") or "").strip() or "Contenido"
        fields = self.owner.fields()
        for key in TOC_KEYS:
            fields[key].set(self.state[key])
        if self.save_defaults_chk.isChecked():
            defaults = self.owner.settings.setdefault("defaults", {})
            for key in TOC_KEYS:
                defaults[key] = self.state[key]
            self.owner.save_settings()
        self.owner.save_review()
        self.owner.update_preview()
        ed = getattr(self.owner, "text_editor", None)
        if ed is not None and not ed.closed:
            ed.sync_design_controls()
            ed._redraw_css_previews()
        self._cleanup()
        self.win.on_reject = None
        self.win.close()

    def cancel(self):
        self._cleanup()
        self.win.on_reject = None
        self.win.close()


def show(owner):
    """Abre «Configurar índice de contenido» para el libro abierto."""
    return TocConfigDialog(owner)
