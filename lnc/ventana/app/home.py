"""Pantalla de inicio, sin libro abierto: seguir con el último libro, empezar otro y los recientes con su portada. Crece
con la ventana (fit_home). «Ver todos» pasa a la biblioteca: las series a la izquierda y los tomos de la elegida."""

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMenu, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout,
                               QWidget, QLineEdit)
from lnc.motor import convert
from lnc.qt import qtk, theme
from lnc.qt.qtk import StatusLabel, button as _button, label as _label, row as _row
from . import library
from .input_formats import ebook_kind
from .paths import _thumb_path
from .review import _review_path

COVER, TILE = 170, 158  # alto mínimo de la portada del último libro y de cada reciente: crecen con la ventana
TALLEST = 340  # y máximo: más, y las portadas guardadas (workers.THUMB_H) se verían borrosas con zoom de Windows
SHAPE = 0.707  # ancho / alto de una portada
VOLUME = 284  # alto de la portada de un tomo en la biblioteca
OPEN_TIP = "Abrir un PDF, EPUB, Word (.docx), Kindle (.mobi, .azw3), FB2, TXT, Markdown o HTML (Ctrl+O)"
# Iconos de trazo de las acciones, en una rejilla de 24: cada lista, una línea seguida
_FOLDER = [(3, 19), (3, 6), (9, 6), (11, 8), (21, 8), (21, 19), (3, 19)]
STROKES = {"open": [_FOLDER], "folder": [_FOLDER, [(8, 13.5), (16, 13.5)], [(13, 10.5), (16, 13.5), (13, 16.5)]],
           "new": [[(15, 3), (6, 3), (6, 21), (19, 21), (19, 7), (15, 3)], [(12.5, 10), (12.5, 17)], [(9, 13.5), (16, 13.5)]],
           "chapters": [[(9, 18), (5, 18), (5, 4), (15, 4), (15, 7)], [(9, 7), (19, 7), (19, 21), (9, 21), (9, 7)]],
           "back": [[(14.5, 5.5), (8, 12), (14.5, 18.5)]],
           "unseen": [[(2.5, 12), (5.5, 8.6), (9, 6.7), (12, 6.2), (15, 6.7), (18.5, 8.6), (21.5, 12), (18.5, 15.4),
                       (15, 17.3), (12, 17.8), (9, 17.3), (5.5, 15.4), (2.5, 12)], [(4.5, 20), (19.5, 4)]],
           "drop": [[(12, 4), (12, 15)], [(7.5, 10.5), (12, 15), (16.5, 10.5)], [(4, 20), (20, 20)]]}


def _stroke_icon(name, size, color, ratio):
    """Icono de STROKES del color dado, nítido con el zoom de Windows (ratio)."""
    pixmap = QPixmap(round(size * ratio), round(size * ratio))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size * ratio / 24, size * ratio / 24)
    painter.setPen(QPen(QColor(color), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    for line in STROKES[name]:
        painter.drawPolyline([QPointF(x, y) for x, y in line])
    painter.end()
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


class _Card(QPushButton):
    """Botón con contenido propio (portada, líneas de texto): se pulsa con clic, Enter o espacio como cualquiera. Su
    texto no se dibuja: es el nombre para los lectores de pantalla y la paleta de comandos."""

    def __init__(self, name, text, command, layout):
        super().__init__(text.replace("&", "&&"), objectName=name)
        self.clicked.connect(lambda: command())
        self.setLayout(layout)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def initStyleOption(self, option):
        super().initStyleOption(option)
        option.text = ""

    def sizeHint(self):
        return self.layout().sizeHint() if self.layout() else super().sizeHint()

    minimumSizeHint = sizeHint


class _Shelf(QWidget):
    """Tarjetas iguales en una fila: las que no caben enteras no se ven (están en «Ver todos»). Con wrap, en tantas
    filas como hagan falta."""

    def __init__(self, wrap=False):
        super().__init__()
        self.tiles, self.wrap = [], wrap

    def fill(self, tiles):
        for old in self.tiles:
            old.hide()  # sin quitarle el padre: Qt aún puede tener pendiente mostrarla y saldría en su propia ventana
            old.deleteLater()
        self.tiles = tiles
        for tile in tiles:
            tile.setParent(self)
        self.place()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place()

    def place(self):
        if not self.tiles:
            self.setFixedHeight(0)
            return
        gap = theme.SPACE["section"] if self.wrap else theme.SPACE["pad"]
        width = self.tiles[0].cover.width() + 2 * theme.SPACE["gap"]
        height = max(t.sizeHint().height() for t in self.tiles)
        fit = max(1, (self.width() + gap) // (width + gap))
        step, shown = width + gap, min(fit, len(self.tiles))
        if not self.wrap and shown > 1:  # la fila llega hasta el borde, sin separar demasiado unas pocas
            step = min((self.width() - width) / (shown - 1), 1.4 * width)
        for n, tile in enumerate(self.tiles):
            line, place = divmod(n, fit) if self.wrap else (0, n)
            tile.setGeometry(round(place * step), line * (height + gap), width, height)
            tile.setVisible(self.wrap or n < fit)
        lines = -(-len(self.tiles) // fit) if self.wrap else 1
        self.setFixedHeight(lines * (height + gap) - gap)


def _clear(layout):
    """Quita los widgets de layout."""
    while layout.count():
        old = layout.takeAt(0).widget()
        old.hide()
        old.deleteLater()


class HomeMixin:
    """La pantalla de inicio y su biblioteca."""

    def empty_page(self):
        """Sin libro abierto: el inicio y, tras «Ver todos», la biblioteca."""
        self.home_stack = QStackedWidget()
        self.home_stack.addWidget(self.home_page())
        self.library_groups, self.library_shown = [], None  # lo que lista la biblioteca y la clave de lo elegido
        self.home_stack.addWidget(self.library_page())
        for pages in (self.stack, self.home_stack):
            pages.currentChanged.connect(self.show_home_btn)
        self.show_home_btn()
        return self.home_stack

    def show_home_btn(self):
        """«Inicio», en la barra de arriba, solo desde la biblioteca."""
        self.home_btn.setVisible(self.stack.currentIndex() <= 0 and self.home_stack.currentIndex() == 1)

    def show_library(self, on):
        self.home_stack.setCurrentIndex(int(on))
        (self.recent_list if on else self.home_all).setFocus()

    def home_page(self):
        content = self.home_content = QWidget()
        column = QVBoxLayout(content)
        column.setContentsMargins(16, 16, 16, 0)
        column.setSpacing(12)

        # El último libro (fill_home) y, a su derecha, dónde soltar otro
        self.home_hero = QFrame(objectName="card")
        self.home_last = QHBoxLayout()
        self.home_last.setSpacing(20)
        drop = self.home_drop = QFrame(objectName="drop")
        self.home_drop_icons = [QLabel(alignment=Qt.AlignmentFlag.AlignCenter) for _ in range(2)]
        inner = QVBoxLayout(drop)
        inner.setSpacing(theme.SPACE["tight"])
        inner.addStretch(1)
        inner.addWidget(self.home_drop_icons[0])
        inner.addWidget(_label("Suelta un libro aquí", "section"), 0, Qt.AlignmentFlag.AlignHCenter)
        inner.addWidget(_label("PDF, EPUB, Word, Kindle…", "muted"), 0, Qt.AlignmentFlag.AlignHCenter)
        inner.addStretch(1)
        hero = QHBoxLayout(self.home_hero)
        hero.setContentsMargins(16, 16, 16, 16)
        hero.setSpacing(20)
        hero.addLayout(self.home_last, 1)
        hero.addWidget(drop)
        column.addWidget(self.home_hero)

        # Sin ningún libro al que volver: soltar o abrir el primero
        self.recent_empty = QFrame(objectName="drop")
        self.recent_empty.setMinimumHeight(230)
        inner = QVBoxLayout(self.recent_empty)
        inner.setSpacing(theme.SPACE["pad"])
        inner.addStretch(1)
        inner.addWidget(self.home_drop_icons[1])
        inner.addWidget(_label("Suelta aquí un PDF, EPUB o Word de novela ligera", "big"), 0, Qt.AlignmentFlag.AlignHCenter)
        inner.addWidget(_label("Los libros que abras saldrán aquí con su portada, para volver a ellos con un clic", "muted"),
                        0, Qt.AlignmentFlag.AlignHCenter)
        open_btn = _button("Abrir libro…", self.open_pdf, "primary")
        open_btn.setToolTip(OPEN_TIP)
        inner.addSpacing(theme.SPACE["pad"])
        inner.addWidget(open_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        inner.addStretch(1)
        column.addWidget(self.recent_empty, 1)

        self.home_icons = {}
        actions = QHBoxLayout()
        actions.setSpacing(theme.SPACE["section"])
        for icon, text, about, command, tip in (
                ("open", "Abrir libro…", "Un archivo del equipo", self.open_pdf, OPEN_TIP),
                ("folder", "Convertir carpeta…", "Muchos tomos a la vez", self.convert_folder,
                 "Genera un EPUB junto a cada libro de una carpeta"),
                ("new", "Nuevo libro desde cero…", "Escribe el tuyo", self.new_book, "Un libro vacío para escribirlo aquí"),
                ("chapters", "Carpeta de capítulos…", "Une varios archivos", self.open_chapters_folder,
                 "Un solo libro con los capítulos sueltos de una carpeta")):
            mark = self.home_icons[icon] = QLabel()
            texts = QVBoxLayout()
            texts.setSpacing(0)
            name, line = StatusLabel(text), StatusLabel(about)
            name.setObjectName("section")
            line.setObjectName("muted")
            texts.addWidget(name)
            texts.addWidget(line)
            layout = _row(mark, texts, margins=(14, 10, 10, 10), spacing=12)
            layout.setStretch(1, 1)
            card = _Card("homeCard", text, command, layout)
            card.setToolTip(tip)
            actions.addWidget(card, 1)
        column.addLayout(actions)

        self.home_recent = QWidget()
        recent = QVBoxLayout(self.home_recent)
        recent.setContentsMargins(0, 0, 0, 0)
        recent.setSpacing(theme.SPACE["pad"])
        self.home_all = _button("Ver todos", lambda: self.show_library(True), "link")
        self.home_all.setToolTip("Todos los recientes, con los tomos por serie: regenerar los EPUB desfasados e igualar el diseño")
        self.home_all.setCursor(Qt.CursorShape.PointingHandCursor)
        recent.addLayout(_row(_label("Recientes", "title"), 1, self.home_all))
        self.home_shelf = _Shelf()
        recent.addWidget(self.home_shelf)
        column.addWidget(self.home_recent)
        self.home_space = QWidget()  # con recientes, lo que sobra queda abajo; sin ellos, para la zona de soltar
        column.addWidget(self.home_space, 1)

        scroll = self.home_scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.setWidget(content)
        self.home_cover, self.home_zoom = None, 0  # la portada del último libro y el tamaño de letra de ahora
        qtk.watch(scroll.viewport(), lambda event: self.fit_home() if event.type() == QEvent.Type.Resize else None)
        return scroll

    def fit_home(self):
        """El inicio al tamaño de la ventana: la letra crece un poco y las portadas se reparten el alto que queda."""
        area = self.home_scroll.viewport()
        zoom = min(1.4, max(1, round(area.height() / 590, 1)))
        size = QApplication.font().pointSizeF()
        if (zoom, size) != self.home_zoom:
            self.home_zoom = zoom, size
            self.home_content.setStyleSheet(
                f"QLabel, QPushButton {{ font-size: {size * zoom}pt; }} QLabel#title {{ font-size: {(size + 2) * zoom}pt; }} "
                f"QLabel#big {{ font-size: {(size + 5) * zoom}pt; }}")
            self.home_drop.setFixedWidth(round(220 * zoom))
        colors, ratio = theme.colors(self.dark), self.root.devicePixelRatioF()
        for name, mark in self.home_icons.items():
            mark.setPixmap(_stroke_icon(name, round(24 * zoom), colors["acc"], ratio))
        for mark, icon in zip(self.home_drop_icons, (30, 48)):
            mark.setPixmap(_stroke_icon("drop", round(icon * zoom), colors["acc"], ratio))
        self.home_btn.setIcon(_stroke_icon("back", 16, colors["ink"], ratio))
        tiles = self.home_shelf.tiles
        if self.home_cover:
            cards = self.home_content.findChildren(_Card, "homeCard")
            for card in [*cards, *tiles]:
                card.layout().activate()  # con la letra recién cambiada daban el alto de antes
            # Alto de lo que no es portada: 92 px de márgenes, huecos y marco, las acciones y los textos
            rest = (92 + max(card.sizeHint().height() for card in cards)
                    + self.home_all.parentWidget().layout().itemAt(0).sizeHint().height() + theme.SPACE["pad"]
                    + max((t.sizeHint().height() - t.cover.height() for t in tiles), default=0))
            free, widest = area.height() - rest, min(TALLEST, round(area.width() * 0.27))
            tall = max(COVER, min(widest, round(free * 0.5)))
            self.paint_cover(self.home_cover, tall)
            low = max(TILE, min(widest, free - tall))
        else:
            low = round(TILE * zoom)
        for tile in tiles:
            self.paint_cover(tile.cover, low)
        self.home_shelf.place()

    def library_page(self):
        """Todos los recientes: a la izquierda las series y los libros sueltos; a la derecha, los tomos del elegido."""
        page = QWidget()
        card = QFrame(objectName="card")
        card.setMinimumWidth(240)
        card.setMaximumWidth(340)
        column = QVBoxLayout(card)
        column.setContentsMargins(*[theme.SPACE["section"]] * 4)
        column.setSpacing(theme.SPACE["pad"])
        column.addWidget(StatusLabel("Todos los recientes", objectName="title"))
        self.recent_list = QListWidget()
        self.library_filter = QLineEdit(placeholderText="Serie, título, archivo o estado…")
        self.library_filter.textChanged.connect(self.filter_library)
        column.addWidget(self.library_filter)
        self.library_chosen = {}  # filtro -> valor (library.FILTERS)
        self.filters_menu = QMenu(page)
        self.filters_menu.aboutToShow.connect(self.fill_filters)
        self.filters_btn = qtk.menu_button("Filtros", self.filters_menu)
        self.library_count = _label("", "muted")
        column.addLayout(_row(self.filters_btn, self.library_count, 1))
        self.recent_list.setStyleSheet("QListWidget { border: 0; background: transparent; padding: 0; }")
        self.recent_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)  # tarjetas altas
        self.recent_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.recent_list.setResizeMode(QListWidget.ResizeMode.Adjust)  # al estrecharse, los títulos acaban en «…»
        self.recent_list.currentRowChanged.connect(self.show_group)
        self.recent_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.recent_list.customContextMenuRequested.connect(self.recent_context)
        column.addWidget(self.recent_list, 1)

        self.library_head = QFrame(objectName="card")
        self.library_info = QVBoxLayout(self.library_head)
        self.library_info.setContentsMargins(16, 14, 16, 14)
        self.library_shelf = _Shelf(wrap=True)
        holder = QWidget()
        inner = QVBoxLayout(holder)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.addWidget(self.library_shelf)
        inner.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.setWidget(holder)
        right = QVBoxLayout()
        right.setSpacing(16)
        right.addWidget(self.library_head)
        right.addWidget(scroll, 1)
        QShortcut(QKeySequence("Esc"), page, lambda: self.show_library(False),
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        layout = _row(card, right, margins=(16, 16, 16, 16), spacing=16)
        layout.setStretch(0, 1)
        layout.setStretch(1, 3)
        page.setLayout(layout)
        return page

    def fill_library(self, groups):
        """La lista de la biblioteca. groups: [(clave, nombre, [(ruta, tomo o None si no está)], {ruta: otro diseño})].
        Sigue elegido lo que lo estaba."""
        keys = [key for key, *_ in groups]
        chosen = keys.index(self.library_shown) if self.library_shown in keys else 0
        self.library_groups = groups
        self.recent_list.blockSignals(True)
        self.recent_list.clear()
        for _key, name, volumes, odd in groups:
            path, info = volumes[0]
            stale = sum(v is not None and v["status"] == library.STALE for _, v in volumes)
            parts = [_label(convert.counted(len(volumes), "tomo"))]
            if info is None:
                parts = [_label("No se encuentra", "warn")]
            elif stale:
                parts.append(_label(f"{theme.ICONS['warn']} {convert.counted(stale, 'desfasado')}", "warn"))
            texts = QVBoxLayout()
            texts.setSpacing(2)
            texts.addStretch(1)
            texts.addWidget(StatusLabel(name, objectName="section"))
            texts.addLayout(_row(*parts, 1, spacing=theme.SPACE["pad"]))
            texts.addStretch(1)
            layout = _row(self.cover_picture(path, 52), texts, margins=(4, 5, 6, 5), spacing=10)
            layout.setStretch(1, 1)
            card = QWidget()
            card.setLayout(layout)
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, str(path) if len(volumes) == 1 else None)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, name)
            item.setSizeHint(QSize(0, card.sizeHint().height()))  # ancho 0: Qt la encaja y el título se recorta
            self.recent_list.addItem(item)
            self.recent_list.setItemWidget(item, card)
        self.recent_list.setCurrentRow(chosen if groups else -1)
        self.recent_list.blockSignals(False)
        self.show_group(chosen if groups else -1)
        self.filter_library()

    def filter_library(self):
        """Deja lo que pasa la búsqueda y los filtros: las series con algún tomo así, y de cada una solo esos tomos."""
        self.library_visible = library.visible(self.library_groups, self.library_filter.text(), self.library_chosen,
                                               self.collections(), self.book_kind)
        for n in range(len(self.library_groups)):
            self.recent_list.item(n).setHidden(n not in self.library_visible)
        chosen, row = list(self.library_chosen.values()), self.recent_list.currentRow()
        self.filters_btn.setText(f"Filtros ({len(chosen)})" if chosen else "Filtros")
        self.filters_btn.setToolTip(" · ".join(chosen))
        total = sum(map(len, self.library_visible.values()))
        self.library_count.setText(convert.counted(total, "tomo") if chosen or self.library_filter.text().strip() else "")
        if row in self.library_visible:
            self.show_group(row)
        else:
            self.recent_list.setCurrentRow(next(iter(self.library_visible), -1))

    def collections(self):
        return library.clean_collections(self.settings.get("collections"))

    def fill_filters(self):
        """El menú «Filtros»: uno por cada cosa que se sabe de un tomo; se suman entre sí."""
        menu = self.filters_menu
        menu.clear()
        choices = {"collection": list(self.collections()), "stage": library.STAGES, "review": library.PROGRESS,
                   "translation": library.PROGRESS, "epub": library.STATUS,
                   "kind": sorted({self.book_kind(path) for _, _, volumes, _ in self.library_groups for path, _ in volumes}),
                   "date": tuple(library.DATES)}

        def pick(name, value):
            if self.library_chosen.get(name) == value or value is None:
                self.library_chosen.pop(name, None)
            else:
                self.library_chosen[name] = value
            self.filter_library()
        for name, title in library.FILTERS.items():
            chosen = self.library_chosen.get(name)
            sub = menu.addMenu(f"{title}: {chosen}" if chosen else title)
            sub.setEnabled(bool(choices[name]))
            for value in choices[name]:
                action = sub.addAction(value, lambda n=name, v=value: pick(n, v))
                action.setCheckable(True)
                action.setChecked(chosen == value)
        menu.addSeparator()
        if name := self.library_chosen.get("collection"):
            menu.addAction(f"Borrar la colección «{name}»", lambda: self.drop_collection(name))
        menu.addAction("Quitar filtros", lambda: (self.library_chosen.clear(), self.filter_library())).setEnabled(bool(self.library_chosen))

    def drop_collection(self, name):
        """Borra la colección; sus libros se quedan donde están."""
        self.settings["collections"] = {n: p for n, p in self.collections().items() if n != name}
        self.library_chosen.pop("collection", None)
        self.save_settings()
        self.fill_recent()

    def collection_menu(self, menu, paths):
        """El submenú para poner o quitar paths (un tomo o una serie entera) de cada colección."""
        sub, keys = menu.addMenu("Colecciones"), {library._key(p) for p in paths}

        def put(name, on):
            now = self.collections()
            now[name] = [p for p in now.get(name, []) if library._key(p) not in keys] + (list(map(str, paths)) if on else [])
            self.settings["collections"] = now
            self.save_settings()
            self.fill_recent()

        def new():
            name = qtk.ask_line(self.root, "Nueva colección", "Nombre:", "")
            if name and name.strip():
                put(name.strip()[:60], True)
        for name, saved in self.collections().items():
            action = sub.addAction(name)
            action.setCheckable(True)
            action.setChecked(keys <= {library._key(p) for p in saved})
            action.triggered.connect(lambda on, n=name: put(n, on))
        if self.collections():
            sub.addSeparator()
        sub.addAction("Nueva colección…", new)

    def show_group(self, n):
        """A la derecha de la biblioteca, el resumen y los tomos del elemento n de la lista."""
        _clear(self.library_info)
        if not 0 <= n < len(self.library_groups):
            self.library_shelf.fill([])
            return
        self.library_shown, name, volumes, odd = self.library_groups[n]
        self.library_info.addWidget(self.series_head(name, [v for _, v in volumes if v], odd))
        shown = getattr(self, "library_visible", {}).get(n, volumes)
        self.library_shelf.fill([self.volume_tile(path, info, odd.get(path, []) if len(volumes) > 1 else None)
                                 for path, info in shown])

    def series_head(self, series, volumes, odd):
        """Resumen de una serie en la biblioteca: cuántos tomos, capítulos revisados, EPUB desfasados y tomos con otro
        diseño, con «Regenerar desfasados» e «Igualar diseño» si tiene más de uno."""
        warn = theme.colors(self.dark)["warn"]
        stale = [v["path"] for v in volumes if v["status"] == library.STALE]
        done, total = sum(v["done"] for v in volumes), sum(v["total"] for v in volumes)
        parts = [convert.counted(len(volumes), "tomo") if volumes else "No se encuentra"]
        for count, one, many in ((len(stale), "EPUB desfasado", "EPUB desfasados"),
                                 (len(odd), "tomo con otro diseño", "tomos con otro diseño")):
            if count:
                parts.append(f'<span style="color:{warn}">{theme.ICONS["warn"]} {convert.counted(count, one, many)}</span>')
        line = _label(" · ".join(parts), "muted")
        line.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(theme.SPACE["gap"])
        column.addWidget(StatusLabel(series, objectName="big"))
        column.addWidget(line)
        foot = []
        if total:
            bar = self.review_bar({"done": done, "total": total})
            bar.setMinimumWidth(40)
            bar.setMaximumWidth(300)
            foot += [bar, StatusLabel(f"{done} de {total} capítulos revisados")]
        if len(volumes) > 1:
            redo = _button(f"Regenerar desfasados ({len(stale)})" if stale else "EPUB al día",
                           lambda: self.regenerate_stale(series, stale), "primary" if stale else None)
            redo.setEnabled(bool(stale))
            redo.setToolTip("Vuelve a escribir los EPUB más viejos que su revisión, cada uno con lo revisado")
            menu = box.menu = QMenu()  # vive con la tarjeta
            for vol in volumes:
                if vol["stamp"] is not None:
                    menu.addAction(f"Copiar el diseño de «{vol['path'].stem}» a los demás",
                                   lambda v=vol: self.align_series(series, v["path"], volumes))
            same = qtk.menu_button("Igualar diseño", menu)
            same.setEnabled(len([v for v in volumes if v["stamp"] is not None]) > 1)
            same.setToolTip("Estilo, separador, letras, títulos, recuadros, notas, índice y CSS iguales en toda la serie"
                            + ("\n" + "\n".join(f"{p.stem}: {', '.join(n)}" for p, n in odd.items()) if odd else ""))
            foot += [redo, same]
        else:  # sin botones, el mismo alto: los tomos no saltan de sitio al cambiar de libro
            room = QWidget()
            room.setFixedSize(0, self.tools_btn.sizeHint().height())
            foot.append(room)
        layout = _row(*foot, spacing=10)
        layout.insertStretch(2 if total else 0, 1)
        if total:
            layout.setStretch(0, 1000)
        column.addLayout(layout)
        return box

    def volume_tile(self, path, info, odd=None):
        """Un tomo de la biblioteca. odd: en qué difiere su diseño del de la serie (None: va solo);
        info None: el archivo no está."""
        path = Path(path)
        name = f"Volumen {info['volume']}" if info and info["series"] and info["volume"] else path.stem
        parts = [self.book_kind(path)]
        if info:
            parts.append(info.get("stage", "Importado"))
        if info and info["score"] is not None:
            parts.append(f"nota {info['score']}")
        if info and info.get("translated"):
            share = min(99, 100 * info["translated"] // info["texts"]) if info["translated"] < info.get("texts", 0) else 100
            parts.append(f"traducido {share} %" if info.get("texts") else convert.counted(info["translated"], "párrafo traducido", "párrafos traducidos"))
        if info and _review_path(path).is_file():
            parts.append(f"{datetime.fromtimestamp(_review_path(path).stat().st_mtime):%d/%m/%Y}")
        # Siempre con su línea de diseño: sin ella, unas tarjetas parecían más grandes que otras
        design = StatusLabel("Sin revisar", objectName="muted")
        if odd:
            design.setText(f"{theme.ICONS['warn']} Otro diseño: {', '.join(odd)}")
            design.setStyleSheet(f"color: {theme.colors(self.dark)['warn']};")
            design.setToolTip(f"Otro diseño que la serie: {', '.join(odd)}")
        elif info and info["stamp"] is not None:
            design.setText(f"{theme.ICONS['ok']} Diseño de la serie")
        return self.book_tile(path, info, name, " · ".join(parts), VOLUME,
                              [design] if odd is not None else ())

    def fill_home(self, recent, infos):
        """El último libro que sigue en su sitio, en grande, y los demás recientes en la fila. infos: {ruta: tomo
        (library.volume)} de los que existen."""
        last = next((p for p in recent if p in infos), None)
        _clear(self.home_last)
        self.home_cover = self.cover_picture(last, COVER) if last else None
        if last:
            self.home_last.addWidget(self.home_cover)
            self.home_last.addWidget(self.last_book(last, infos[last]), 1)
        others = [p for p in recent if p != last]
        self.home_hero.setVisible(bool(last))
        self.home_content.layout().setStretchFactor(self.home_space, int(bool(last)))  # oculto, pegaba las tarjetas al borde
        self.recent_empty.setVisible(not last)
        self.home_recent.setVisible(bool(recent))
        self.home_shelf.fill([self.recent_tile(p, infos.get(p)) for p in others])
        self.fit_home()
        if not recent and self.home_stack.currentIndex():  # se quitó el último de la biblioteca
            self.show_library(False)

    def last_book(self, path, info):
        """Los datos del último libro y el botón para seguir con él."""
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(theme.SPACE["gap"])
        pending = info["stamp"] is not None and info["done"] < info["total"]
        title = StatusLabel(info["series"] or Path(path).stem, objectName="big")
        title.setToolTip(str(path))
        parts = [f"Volumen {info['volume']}"] if info["series"] and info["volume"] else []
        parts.append(self.book_kind(path))
        if info["stamp"] is not None:
            parts.append(f"revisado el {datetime.fromtimestamp(_review_path(path).stat().st_mtime):%d/%m/%Y}"
                         if _review_path(path).is_file() else "revisado")
        if info["score"] is not None:
            parts.append(f"nota {info['score']}")
        column.addStretch(1)
        column.addWidget(_label("Sigue donde lo dejaste" if pending else "Último libro", "muted"))
        column.addWidget(title)
        column.addWidget(StatusLabel(" · ".join(parts), objectName="muted"))
        column.addLayout(self.state_line(info["status"]))
        if info["total"]:
            bar = self.review_bar(info)
            bar.setMinimumWidth(60)
            bar.setMaximumWidth(300)
            line = _row(bar, _label(f"{info['done']} de {info['total']} capítulos revisados"), 1, spacing=10)
            line.setStretch(0, 1000)
            column.addLayout(line)
        go = _button("Seguir revisando" if pending else "Abrir", lambda: self.open_path(path), "primary")
        go.setToolTip(str(path))
        folder = _button("Abrir carpeta", lambda: self.open_external(path, folder=True))
        column.addSpacing(theme.SPACE["tight"])
        column.addLayout(_row(go, folder, 1, spacing=theme.SPACE["pad"]))
        column.addStretch(1)
        return box

    def recent_tile(self, path, info):
        """Un reciente en la fila del inicio. info None: no está."""
        series, volume = (info["series"], info["volume"]) if info else ("", "")
        kind = self.book_kind(path)
        return self.book_tile(path, info, series or Path(path).stem, f"Vol. {volume} · {kind}" if series and volume
                              else kind, TILE)

    def book_tile(self, path, info, name, line, height, extra=()):
        """Tarjeta de un libro que lo abre: portada, nombre, línea de datos, estado, lo de extra y capítulos revisados."""
        column = QVBoxLayout()
        column.setContentsMargins(*[theme.SPACE["gap"]] * 4)
        column.setSpacing(2)
        cover = self.cover_picture(path, height)
        column.addWidget(cover)
        column.addSpacing(theme.SPACE["tight"])
        column.addWidget(StatusLabel(name, objectName="section"))
        column.addWidget(StatusLabel(line, objectName="muted"))
        column.addLayout(self.state_line(info["status"] if info else "No se encuentra"))
        for widget in extra:
            column.addWidget(widget)
        column.addSpacing(theme.SPACE["tight"])
        if info and info["total"]:
            column.addWidget(self.review_bar(info))
        else:
            column.addSpacing(6)  # el alto de la barra: todas las tarjetas iguales
        column.addStretch(1)
        tile = _Card("tile", Path(path).stem, lambda: self.open_path(str(path)), column)
        tile.cover = cover
        tile.setToolTip(str(path))
        tile.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tile.customContextMenuRequested.connect(lambda pos: self.recent_actions(str(path), tile, tile.mapToGlobal(pos)))
        return tile

    def review_bar(self, info):
        bar = QProgressBar()
        bar.setRange(0, info["total"])
        bar.setValue(info["done"])
        bar.setTextVisible(False)
        bar.setToolTip(f"{info['done']} de {info['total']} capítulos revisados")
        return bar

    def state_line(self, status):
        """● y el estado del tomo, recortado con «…» si no cabe."""
        dot = QLabel(theme.ICONS["dot"])
        dot.setStyleSheet(f"color: {self.state_color(status)};")
        text = StatusLabel("EPUB desfasado" if status == library.STALE else status, objectName="muted")
        layout = _row(dot, text, spacing=theme.SPACE["tight"])
        layout.setStretch(1, 1)
        return layout

    def state_color(self, status):
        colors = theme.colors(self.dark)
        return {"EPUB generado": colors["ok"], "Sin empezar": colors["muted"], "No se encuentra": colors["warn"]}.get(
            status, theme.level_colors(self.dark)["Revisar"])

    def book_kind(self, path):
        """El distintivo de un libro: PDF, EPUB, WORD, KINDLE…"""
        path, suffix = Path(path), Path(path).suffix.lower()
        return "CARPETA" if path.is_dir() else ebook_kind(path) or (
            "EPUB" if suffix == ".epub" else "WORD" if suffix in (".docx", ".doc")
            else "MD" if suffix in (".md", ".markdown") else "TXT" if suffix == ".txt"
            else "HTML" if suffix in (".html", ".htm") else "PDF")

    def cover_picture(self, path, height):
        """La portada guardada del libro (save_thumb) con las esquinas redondeadas, o el icono de documento."""
        label, saved = QLabel(alignment=Qt.AlignmentFlag.AlignCenter), _thumb_path(path)
        label.image = QPixmap(str(saved)) if saved.is_file() else QPixmap()
        self.paint_cover(label, height)
        return label

    def paint_cover(self, label, height):
        """Dibuja la portada de cover_picture a ese alto; ya lo tenía: nada."""
        width, image, colors = round(height * SHAPE), label.image, theme.colors(self.dark)
        if label.height() == height and label.minimumHeight() == height:
            return
        label.setFixedSize(width, height)
        if image.isNull():
            label.setText(theme.ICONS["doc"])
            label.setStyleSheet(f"font-size: {round(height / 3)}px; background: {colors['base']}; "
                                f"border: 1px solid {colors['line']}; border-radius: 4px;")
            return
        ratio = self.root.devicePixelRatioF()
        size = QSize(round(width * ratio), round(height * ratio))
        # Una portada de forma parecida llena el hueco (se recorta un poco): todas del mismo tamaño en la fila
        alike = 0.8 < image.width() * height / (image.height() * width) < 1.25
        image = image.scaled(size, Qt.AspectRatioMode.KeepAspectRatioByExpanding if alike
                             else Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        if alike:
            image = image.copy((image.width() - size.width()) // 2, (image.height() - size.height()) // 2,
                               size.width(), size.height())
        rounded = QPixmap(image.size())
        rounded.fill(Qt.GlobalColor.transparent)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(rounded.rect()), 4 * ratio, 4 * ratio)
        painter = QPainter(rounded)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setClipPath(shape)
        painter.drawPixmap(0, 0, image)
        painter.end()
        rounded.setDevicePixelRatio(ratio)
        label.setPixmap(rounded)
