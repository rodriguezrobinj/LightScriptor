"""Visor nativo Qt para la vista previa PDF en vivo: barra compacta, miniaturas virtualizadas y navegación."""

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QProgressBar,
    QScrollArea,
    QStyle,
    QStyledItemDelegate,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from lnc.motor import convert
from lnc.qt import qtk
from lnc.qt.qtk import StatusLabel, button as _button, label as _label, row as _row

from .pdf_surface import (
    CANVAS_PAD_PX,
    DEFAULT_CACHE_BYTES,
    PAGE_GAP_PX,
    SPREAD_GAP_PX,
    STATUS_FAILED,
    STATUS_PREPARING,
    STATUS_PROVISIONAL,
    STATUS_UPDATED,
    STATUS_UPDATING,
    THUMB_W_PX,
    VIEW_CONTINUOUS,
    VIEW_DOUBLE,
    VIEW_SINGLE,
    ZOOM_ACTUAL,
    ZOOM_CUSTOM,
    ZOOM_FIT_PAGE,
    ZOOM_FIT_WIDTH,
    ZOOM_MAX,
    ZOOM_MIN,
    ZOOM_STEPS,
    PageImageCache,
    PdfDocumentSurface,
    qimage_from_rgb as _qimage_from_rgb,
)


class _ThumbnailDelegate(QStyledItemDelegate):
    """Reserva espacio para la página y su número antes de recibir la imagen."""

    def __init__(self, viewer):
        super().__init__(viewer.thumbs)
        self.viewer = viewer

    def sizeHint(self, option, index):
        return QSize(THUMB_W_PX + 8, self.viewer.thumbs.iconSize().height() + option.fontMetrics.height() + 18)

    def paint(self, painter, option, index):
        view = self.viewer
        painter.save()
        painter.setClipRect(option.rect)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        palette = option.palette
        if selected:
            painter.fillRect(option.rect.adjusted(2, 2, -2, -2), palette.highlight())
        caption = option.rect.adjusted(0, 0, 0, -5)
        caption.setHeight(option.fontMetrics.height())
        caption.moveBottom(option.rect.bottom() - 5)
        area = option.rect.adjusted(5, 6, -5, 0)
        area.setBottom(caption.top() - 5)
        image = view._thumb_cache.get((view._revision, index.row(), "thumb", view.dark))
        if image is not None:
            size = image.size().scaled(area.size().boundedTo(view.thumbs.iconSize()), Qt.AspectRatioMode.KeepAspectRatio)
            page = QRect(QPoint(), size)
            page.moveCenter(area.center())
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(page, image)
            painter.setPen(palette.mid().color())
            painter.drawRect(page.adjusted(0, 0, -1, -1))
        painter.setPen((palette.highlightedText() if selected else palette.text()).color())
        painter.drawText(caption, Qt.AlignmentFlag.AlignCenter, index.data())
        painter.restore()


class PdfPreviewWidget(QWidget):
    """Panel completo de la pestaña «PDF»: barra compacta, miniaturas virtualizadas opcionales y superficie PDF."""

    size_changed = Signal(str)
    refresh_requested = Signal()
    follow_toggled = Signal(bool)
    locate_cursor_requested = Signal()
    guides_toggled = Signal(bool)
    options_requested = Signal()
    compare_toggled = Signal(bool)
    detach_requested = Signal()
    auto_toggled = Signal(bool)
    page_changed = Signal(int)
    view_mode_changed = Signal(str)
    render_needed = Signal(list, float)      # ([page_indices], physical_scale)
    thumb_needed = Signal(list, float)       # ([page_indices], thumb_scale)
    pdf_clicked = Signal(int, float, float, object)
    pdf_double_clicked = Signal(int, float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Vista previa PDF de salida")
        self.zoom_mode = ZOOM_FIT_WIDTH
        self.zoom_percent = 100
        self.dark = False
        self._pages = []
        self._revision = 0
        self._updating_nav = False
        self._thumb_cache = PageImageCache(max_bytes=12 * 1024 * 1024)
        self._pending_renders = set()
        self._pending_thumbs = set()
        self._last_status_pair = (STATUS_PREPARING, "")

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 2, 0, 0)
        root.setSpacing(4)

        self.size_combo = QComboBox()
        self.size_combo.setAccessibleName("Tamaño de papel del PDF de salida")
        self.size_combo.setToolTip("Tamaño de página del PDF de salida")
        self.size_combo.setMinimumContentsLength(8)
        self.size_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.size_combo.activated.connect(lambda _: self.size_changed.emit(self.size_combo.currentData() or self.size_combo.currentText()))

        self.mode_combo = QComboBox()
        self.mode_combo.setAccessibleName("Modo de vista del PDF")
        self.mode_combo.setToolTip("Disposición de páginas: individual, doble página o desplazamiento continuo")
        self.mode_combo.addItem("Individual", VIEW_SINGLE)
        self.mode_combo.addItem("Doble página", VIEW_DOUBLE)
        self.mode_combo.addItem("Continuo", VIEW_CONTINUOUS)
        self.mode_combo.activated.connect(lambda _: self.set_view_mode(self.mode_combo.currentData()))

        self.thumbs_btn = QToolButton(objectName="tool")
        self.thumbs_btn.setText("Miniaturas")
        self.thumbs_btn.setAccessibleName("Mostrar u ocultar miniaturas de páginas")
        self.thumbs_btn.setToolTip("Mostrar u ocultar la columna de miniaturas")
        self.thumbs_btn.setCheckable(True)
        self.thumbs_btn.toggled.connect(self._toggle_thumbs)

        self.zoom_out_btn = _button("−", lambda: self.step_zoom(-25))
        self.zoom_out_btn.setToolTip("Reducir zoom del PDF (Ctrl+rueda)")
        self.zoom_out_btn.setAccessibleName("Reducir zoom del PDF")
        self.zoom_in_btn = _button("+", lambda: self.step_zoom(25))
        self.zoom_in_btn.setToolTip("Aumentar zoom del PDF (Ctrl+rueda)")
        self.zoom_in_btn.setAccessibleName("Aumentar zoom del PDF")
        self.zoom_combo = QComboBox()
        self.zoom_combo.setAccessibleName("Zoom del PDF de salida")
        self.zoom_combo.setToolTip("Escala de la vista PDF (25 % a 400 %, ajustar o tamaño real)")
        self.zoom_combo.setMinimumContentsLength(9)
        self.zoom_combo.addItem("Ajustar ancho", ZOOM_FIT_WIDTH)
        self.zoom_combo.addItem("Ajustar página", ZOOM_FIT_PAGE)
        self.zoom_combo.addItem("Tamaño real", ZOOM_ACTUAL)
        for pct in ZOOM_STEPS:
            self.zoom_combo.addItem(f"{pct} %", pct)
        self.zoom_combo.activated.connect(self._on_zoom_combo)

        self.first_btn = _button("|<", lambda: self.goto_page(0))
        self.first_btn.setToolTip("Primera página (Inicio)")
        self.first_btn.setAccessibleName("Primera página del PDF")
        self.prev_btn = _button("◀", lambda: self.step_page(-1))
        self.prev_btn.setToolTip("Página anterior (RePág)")
        self.prev_btn.setAccessibleName("Página anterior del PDF")
        self.page_spin = QSpinBox()
        self.page_spin.setRange(1, 1)
        self.page_spin.setAccessibleName("Página actual del PDF")
        self.page_spin.setToolTip("Número de página actual del PDF de salida")
        self.page_spin.setFixedWidth(52)
        self.page_spin.valueChanged.connect(self._on_page_spin)
        self.total_label = _label("/ —", "muted")
        self.next_btn = _button("▶", lambda: self.step_page(1))
        self.next_btn.setToolTip("Página siguiente (AvPág)")
        self.next_btn.setAccessibleName("Página siguiente del PDF")
        self.last_btn = _button(">|", lambda: self.goto_page(max(0, len(self._pages) - 1)))
        self.last_btn.setToolTip("Última página (Fin)")
        self.last_btn.setAccessibleName("Última página del PDF")

        self.refresh_btn = _button("Actualizar", self.refresh_requested.emit)
        self.refresh_btn.setToolTip("Actualizar ahora la vista previa PDF")
        self.refresh_btn.setAccessibleName("Actualizar ahora el PDF de salida")

        self.follow_btn = QToolButton(objectName="tool")
        self.follow_btn.setText("Seguir")
        self.follow_btn.setCheckable(True)
        self.follow_btn.setChecked(True)
        self.follow_btn.setToolTip("Seguir automáticamente la posición del cursor del editor en el PDF")
        self.follow_btn.setAccessibleName("Seguir cursor en el PDF")
        self.follow_btn.toggled.connect(self.follow_toggled.emit)

        self.locate_btn = _button("Cursor", self.locate_cursor_requested.emit)
        self.locate_btn.setToolTip("Ir al párrafo del cursor del editor en el PDF")
        self.locate_btn.setAccessibleName("Recuperar posición del cursor en el PDF")

        self.guides_btn = QToolButton(objectName="tool")
        self.guides_btn.setText("Guías")
        self.guides_btn.setCheckable(True)
        self.guides_btn.setChecked(False)
        self.guides_btn.setToolTip("Mostrar u ocultar guías de maquetación y diagnóstico visual")
        self.guides_btn.setAccessibleName("Guías y diagnóstico visual del PDF")
        self.guides_btn.toggled.connect(self.guides_toggled.emit)

        self.compare_btn = QToolButton(objectName="tool")
        self.compare_btn.setText("Comparar")
        self.compare_btn.setCheckable(True)
        self.compare_btn.setChecked(False)
        self.compare_btn.setToolTip("Comparar PDF original o referencia frente al PDF de salida")
        self.compare_btn.setAccessibleName("Comparar original con PDF de salida")
        self.compare_btn.toggled.connect(self.compare_toggled.emit)

        self.options_btn = _button("Opciones…", self.options_requested.emit)
        self.options_btn.setToolTip("Ajustes de maquetación PDF en vivo (papel, márgenes, tipografía, notas)")
        self.options_btn.setAccessibleName("Opciones de maquetación PDF en vivo")

        self.detach_btn = _button("Ventana", self.detach_requested.emit)
        self.detach_btn.setToolTip("Abrir o acoplar una segunda ventana sincronizada con la vista PDF")
        self.detach_btn.setAccessibleName("Ventana sincronizada del PDF")

        self.auto_btn = QToolButton(objectName="tool")
        self.auto_btn.setText("Auto")
        self.auto_btn.setCheckable(True)
        self.auto_btn.setChecked(True)
        self.auto_btn.setToolTip("Activar o desactivar la actualización automática al escribir")
        self.auto_btn.setAccessibleName("Actualización automática del PDF")
        self.auto_btn.toggled.connect(self.auto_toggled.emit)

        self.more_btn = QToolButton(objectName="tool")
        self.more_btn.setText("Más")
        self.more_btn.setAccessibleName("Más herramientas del PDF")
        self.more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.tools_menu = QMenu(self.more_btn)
        self.more_btn.setMenu(self.tools_menu)
        self.tools_menu.aboutToShow.connect(self._populate_tools)
        self._tool_groups = (
            (self.first_btn, self.last_btn, self.locate_btn, self.follow_btn),
            (self.refresh_btn, self.auto_btn, self.options_btn),
            (self.guides_btn, self.compare_btn, self.detach_btn),
        )
        for group in (*self._tool_groups, (self.size_combo, self.mode_combo)):
            for control in group:
                control.setParent(self)
                control.hide()
        for button in (self.prev_btn, self.next_btn, self.zoom_out_btn, self.zoom_in_btn):
            button.setFixedWidth(34)
        root.addLayout(_row(self.thumbs_btn, 1, self.prev_btn, self.page_spin, self.total_label,
                            self.next_btn, 1, self.zoom_out_btn, self.zoom_combo, self.zoom_in_btn,
                            self.more_btn, spacing=3))

        self.status_bar = QFrame(objectName="bar")
        self.status_label = StatusLabel(STATUS_PREPARING, objectName="muted")
        self.status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status_label.setAccessibleName("Estado de la vista previa PDF")
        self.retry_btn = _button("Reintentar", self.refresh_requested.emit)
        self.retry_btn.hide()
        self.progress = QProgressBar()
        self.progress.setAccessibleName("Progreso de actualización del PDF")
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 100)
        self.progress.setMaximumWidth(180)
        self.progress.setMinimumWidth(64)
        self.progress_label = _label("")
        self.progress.hide()
        self.progress_label.hide()
        self._refresh_pages = set()
        st_row = _row(self.status_label, self.progress, self.progress_label, self.retry_btn,
                      margins=(6, 2, 6, 2), spacing=6)
        st_row.setStretchFactor(self.status_label, 1)
        st_row.setStretchFactor(self.progress, 1)
        self.status_bar.setLayout(st_row)
        root.addWidget(self.status_bar)

        # Aviso no modal (HTML incompleto, fuentes sustituidas, calibración de pantalla, vista provisional)
        self.notice_bar = QFrame(objectName="bar")
        self.notice_label = _label("", "warn")
        self.notice_label.setWordWrap(True)
        self.notice_label.setTextFormat(Qt.TextFormat.PlainText)
        self.notice_close = _button("✕", self.clear_notice)
        self.notice_close.setToolTip("Ocultar aviso")
        self.notice_bar.setLayout(_row(self.notice_label, 1, self.notice_close, margins=(6, 2, 6, 2), spacing=4))
        self.notice_bar.hide()
        root.addWidget(self.notice_bar)

        # Contenido principal: miniaturas virtualizadas (ocultas por defecto) + área de páginas
        self.body_split = QSplitter(Qt.Orientation.Horizontal)
        self.thumbs = QListWidget()
        self.thumbs.setAccessibleName("Miniaturas de páginas del PDF")
        self.thumbs.setItemDelegate(_ThumbnailDelegate(self))
        self.thumbs.setUniformItemSizes(True)
        self.thumbs.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.thumbs.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.thumbs.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.thumbs.setIconSize(QSize(THUMB_W_PX, int(THUMB_W_PX * 1.42)))
        self.thumbs.setSpacing(0)
        self.thumbs.setMinimumWidth(116)
        self.thumbs.setMaximumWidth(150)
        self.thumbs.currentRowChanged.connect(self._on_thumb_row)
        self.thumbs.verticalScrollBar().valueChanged.connect(lambda _: self._request_visible_thumbs())
        self.thumbs.verticalScrollBar().rangeChanged.connect(lambda *_: self._request_visible_thumbs())
        self.thumbs.hide()

        self.surface = PdfDocumentSurface()
        self.surface.page_clicked.connect(self.pdf_clicked.emit)
        self.surface.page_double_clicked.connect(self.pdf_double_clicked.emit)
        self.surface.nav_requested.connect(self._on_surface_nav)
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.surface)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll.verticalScrollBar().valueChanged.connect(self._on_scroll_changed)
        self.scroll.horizontalScrollBar().valueChanged.connect(self._on_scroll_changed)
        qtk.watch(self.scroll.viewport(), self._on_viewport_event)

        self.body_split.addWidget(self.thumbs)
        self.body_split.addWidget(self.scroll)
        self.body_split.setStretchFactor(1, 1)
        root.addWidget(self.body_split, 1)

        # Paneles opcionales debajo (guías/incidencias o comparación), acoplables desde las fases 7 y 8
        self.extra_slot = QVBoxLayout()
        self.extra_slot.setContentsMargins(0, 0, 0, 0)
        self.extra_slot.setSpacing(4)
        root.addLayout(self.extra_slot)

        self.fill_sizes(has_model=False, selected="A5")

    def _populate_tools(self):
        menu = self.tools_menu
        menu.clear()
        for label, combo in (("Vista", self.mode_combo), ("Tamaño de papel", self.size_combo)):
            submenu = menu.addMenu(label)
            for i in range(combo.count()):
                action = submenu.addAction(combo.itemText(i))
                action.setCheckable(True)
                action.setChecked(i == combo.currentIndex())
                def select(checked=False, control=combo, index=i):
                    control.setCurrentIndex(index)
                    control.activated.emit(index)
                action.triggered.connect(select)
        for group in self._tool_groups:
            menu.addSeparator()
            for button in group:
                action = menu.addAction(button.accessibleName())
                action.setEnabled(button.isEnabled())
                action.setCheckable(button.isCheckable())
                action.setChecked(button.isChecked())
                action.triggered.connect(button.click)

    def fill_sizes(self, has_model=False, selected="A5", extra_labels=None):
        """Rellena los tamaños de papel disponibles sin disparar cambios."""
        self.size_combo.blockSignals(True)
        self.size_combo.clear()
        for key in convert.PDF_SIZES:
            if key == convert.MODEL_SIZE and not has_model:
                continue
            self.size_combo.addItem(key, key)
        for key, label in (extra_labels or ()):
            if self.size_combo.findData(key) < 0:
                self.size_combo.addItem(label, key)
        idx = self.size_combo.findData(selected)
        self.size_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.size_combo.blockSignals(False)

    def selected_size(self):
        return self.size_combo.currentData() or self.size_combo.currentText() or "A5"

    def set_theme(self, dark):
        self.dark = bool(dark)
        self.surface.set_theme(self.dark)
        self._pending_renders.clear()
        self._pending_thumbs.clear()
        self.thumbs.viewport().update()
        self._request_visible_thumbs()
        self.request_visible_pages()

    def set_progress(self, percent):
        """Mantiene visible el avance hasta recibir el dibujo del PDF definitivo."""
        active = percent is not None
        if active:
            self.progress.setValue(percent)
            self.progress_label.setText(f"{percent} %")
        if percent != 99:
            self._refresh_pages.clear()
        self.progress.setVisible(active)
        self.progress_label.setVisible(active)
        self.status_bar.setVisible(active or self._last_status_pair[0] != STATUS_UPDATED)

    def finish_composition(self):
        """Espera solo los dibujos visibles de esta recarga, sin incluir la precarga ni el zoom posterior."""
        visible = self.surface.visible_pages(self._viewport_rect_in_surface()) or [self.surface.current_page]
        self._refresh_pages = {key for key in self._pending_renders if key[1] in visible}
        if self._refresh_pages:
            self.set_progress(99)

    def set_status(self, state, detail="", *, failed=False):
        """Actualiza el estado textual accesible («Preparando», «Actualizando», «Vista provisional», «PDF actualizado»,
        «No se pudo actualizar»)."""
        self._last_status_pair = (state, detail, failed)
        text = f"{state} · {detail}" if detail else state
        self.status_label.setText(text)
        name = "warn" if failed or state == STATUS_PROVISIONAL else "ok" if state == STATUS_UPDATED else "muted"
        if self.status_label.objectName() != name:
            self.status_label.setObjectName(name)
            self.status_label.style().unpolish(self.status_label)
            self.status_label.style().polish(self.status_label)
        self.retry_btn.setVisible(bool(failed))
        if failed or state == STATUS_UPDATED:
            self.set_progress(None)
        self.status_bar.setVisible(failed or state != STATUS_UPDATED)
        self.more_btn.setToolTip(text)

    def _on_surface_nav(self, action):
        if action == "next":
            self.step_page(1)
        elif action == "prev":
            self.step_page(-1)
        elif action == "first":
            self.goto_page(0)
        elif action == "last" and self._pages:
            self.goto_page(len(self._pages) - 1)
        elif action == "zoom_in":
            self.step_zoom(25)
        elif action == "zoom_out":
            self.step_zoom(-25)

    def show_notice(self, text):
        if not text:
            self.clear_notice()
            return
        self.notice_label.setText(str(text))
        self.notice_bar.show()

    def clear_notice(self):
        self.notice_label.setText("")
        self.notice_bar.hide()

    def set_document(self, revision, pages, *, keep_page=True):
        """Carga los metadatos de un PDF recién compuesto preservando el punto de lectura si procede."""
        anchor = self._capture_reading_anchor() if keep_page and self._pages else None
        self._revision = int(revision)
        self.surface.highlights.clear()
        self._pages = list(pages or ())
        self._pending_renders.clear()
        self._pending_thumbs.clear()
        self._thumb_cache.drop_revision(self._revision)
        self.surface.set_document(self._revision, self._pages)
        self._rebuild_thumbs()
        self._recompute_scale_and_layout()
        if anchor is not None and self._pages:
            self._restore_reading_anchor(anchor)
        self._sync_nav_controls()
        self.request_visible_pages()

    def _rebuild_thumbs(self):
        self.thumbs.blockSignals(True)
        self.thumbs.clear()
        for idx, info in enumerate(self._pages):
            item = QListWidgetItem(f"Pág. {idx + 1}")
            item.setData(Qt.ItemDataRole.UserRole, idx)
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            if info.chapter_title:
                item.setToolTip(f"Página {idx + 1} · {info.chapter_title}")
            self.thumbs.addItem(item)
        if self._pages:
            self.thumbs.setCurrentRow(min(self.surface.current_page, len(self._pages) - 1))
        self.thumbs.blockSignals(False)
        if not self.thumbs.isHidden():
            self._request_visible_thumbs()

    def _toggle_thumbs(self, on):
        self.thumbs.setVisible(bool(on))
        if on:
            self.body_split.setSizes([128, max(240, self.width() - 128)])
            self._sync_nav_controls()
            self._request_visible_thumbs()
        self._recompute_scale_and_layout()
        self.request_visible_pages()

    def _on_thumb_row(self, row):
        if not self._updating_nav and 0 <= row < len(self._pages):
            self.goto_page(row)

    def _on_page_spin(self, value):
        if not self._updating_nav and self._pages:
            self.goto_page(value - 1)

    def current_page(self):
        return self.surface.current_page

    def page_count(self):
        return len(self._pages)

    def goto_page(self, index, y_pt=None):
        """Navega a la página index (0-based) y opcionalmente desplaza suavemente a y_pt (en puntos PDF)."""
        if not self._pages:
            return
        idx = max(0, min(int(index), len(self._pages) - 1))
        changed = idx != self.surface.current_page
        self.surface.current_page = idx
        if self.surface.view_mode != VIEW_CONTINUOUS:
            self._recompute_scale_and_layout()
        slot = self.surface.slot_for(idx)
        if slot is not None:
            vbar = self.scroll.verticalScrollBar()
            if y_pt is not None:
                target_y = int(slot.top() + max(0.0, float(y_pt)) * self.surface.scale
                               - self.scroll.viewport().height() * 0.28)
                vbar.setValue(max(vbar.minimum(), min(vbar.maximum(), target_y)))
            elif self.surface.view_mode == VIEW_CONTINUOUS:
                vbar.setValue(max(vbar.minimum(), min(vbar.maximum(), int(slot.top() - CANVAS_PAD_PX))))
            else:
                vbar.setValue(0)
        self._sync_nav_controls()
        self.request_visible_pages()
        if changed:
            self.page_changed.emit(idx)

    def step_page(self, delta):
        if not self._pages:
            return
        step = 2 if self.surface.view_mode == VIEW_DOUBLE and self.surface.current_page > 0 else 1
        if self.surface.view_mode == VIEW_DOUBLE and delta > 0 and self.surface.current_page == 0:
            step = 1
        self.goto_page(self.surface.current_page + (step if delta > 0 else -step))

    def set_view_mode(self, mode):
        if mode not in (VIEW_SINGLE, VIEW_DOUBLE, VIEW_CONTINUOUS):
            return
        anchor = self._capture_reading_anchor()
        self.surface.view_mode = mode
        idx = self.mode_combo.findData(mode)
        if idx >= 0 and self.mode_combo.currentIndex() != idx:
            self.mode_combo.blockSignals(True)
            self.mode_combo.setCurrentIndex(idx)
            self.mode_combo.blockSignals(False)
        self._recompute_scale_and_layout()
        if anchor is not None:
            self._restore_reading_anchor(anchor)
        self.request_visible_pages()
        self.view_mode_changed.emit(mode)

    def _on_zoom_combo(self, _index):
        data = self.zoom_combo.currentData()
        if isinstance(data, int):
            self.set_zoom_percent(data)
        elif data in (ZOOM_FIT_WIDTH, ZOOM_FIT_PAGE, ZOOM_ACTUAL):
            self.set_zoom_mode(data)

    def set_zoom_mode(self, mode):
        anchor = self._capture_reading_anchor()
        self.zoom_mode = mode
        if mode == ZOOM_ACTUAL:
            screen = self.screen()
            dpi = screen.physicalDotsPerInch() if screen is not None else 0.0
            if not (48.0 <= dpi <= 600.0):
                self.show_notice("La pantalla no informa su DPI físico fiable; se usa 96 ppp aproximados.")
            else:
                self.show_notice(f"Tamaño real estimado según pantalla ({round(dpi)} ppp físicos).")
        idx = self.zoom_combo.findData(mode)
        if idx >= 0:
            self.zoom_combo.blockSignals(True)
            self.zoom_combo.setCurrentIndex(idx)
            self.zoom_combo.blockSignals(False)
        self._recompute_scale_and_layout()
        if anchor is not None:
            self._restore_reading_anchor(anchor)
        self.request_visible_pages()

    def set_zoom_percent(self, percent):
        pct = max(ZOOM_MIN, min(ZOOM_MAX, int(round(percent))))
        anchor = self._capture_reading_anchor()
        self.zoom_mode = ZOOM_CUSTOM
        self.zoom_percent = pct
        idx = self.zoom_combo.findData(pct)
        self.zoom_combo.blockSignals(True)
        if idx >= 0:
            self.zoom_combo.setCurrentIndex(idx)
        else:
            self.zoom_combo.setCurrentText(f"{pct} %")
        self.zoom_combo.blockSignals(False)
        self._recompute_scale_and_layout()
        if anchor is not None:
            self._restore_reading_anchor(anchor)
        self.request_visible_pages()

    def step_zoom(self, delta):
        base = self.effective_zoom_percent()
        self.set_zoom_percent(base + delta)

    def effective_zoom_percent(self):
        return max(ZOOM_MIN, min(ZOOM_MAX, round(self.surface.scale / (96.0 / 72.0) * 100.0)))

    def _compute_scale(self):
        if not self._pages:
            return 1.0
        vp = self.scroll.viewport().size()
        vw = max(160, vp.width() - 2 * CANVAS_PAD_PX)
        vh = max(180, vp.height() - 2 * CANVAS_PAD_PX)
        info = self._pages[self.surface.current_page]
        pw, ph = max(1.0, info.width_pt), max(1.0, info.height_pt)

        if self.zoom_mode == ZOOM_FIT_WIDTH:
            if self.surface.view_mode == VIEW_DOUBLE:
                pair = self.surface.spread_pages(self.surface.current_page)
                total_pt = sum(self._pages[i].width_pt for i in pair)
                avail = max(120, vw - (SPREAD_GAP_PX if len(pair) == 2 else 0))
                scale = avail / max(1.0, total_pt)
            else:
                scale = vw / pw
        elif self.zoom_mode == ZOOM_FIT_PAGE:
            if self.surface.view_mode == VIEW_DOUBLE:
                pair = self.surface.spread_pages(self.surface.current_page)
                total_pt = sum(self._pages[i].width_pt for i in pair)
                max_h = max(self._pages[i].height_pt for i in pair)
                avail_w = max(120, vw - (SPREAD_GAP_PX if len(pair) == 2 else 0))
                scale = min(avail_w / max(1.0, total_pt), vh / max(1.0, max_h))
            else:
                scale = min(vw / pw, vh / ph)
        elif self.zoom_mode == ZOOM_ACTUAL:
            screen = self.screen()
            dpi = screen.physicalDotsPerInch() if screen is not None else 96.0
            if not (48.0 <= dpi <= 600.0):
                dpi = 96.0
            dpr = max(1.0, self.devicePixelRatioF())
            scale = (dpi / dpr) / 72.0
        else:
            scale = (self.zoom_percent / 100.0) * (96.0 / 72.0)

        min_s = (ZOOM_MIN / 100.0) * (96.0 / 72.0)
        max_s = (ZOOM_MAX / 100.0) * (96.0 / 72.0)
        return max(min_s, min(max_s, scale))

    def _recompute_scale_and_layout(self):
        self.surface.scale = self._compute_scale()
        self.surface.relayout(self.scroll.viewport().width())

    def _capture_reading_anchor(self):
        """Recuerda (página, fracción vertical visible) para mantener el punto de lectura al cambiar zoom o vista."""
        if not self.surface.slots:
            return None
        vbar = self.scroll.verticalScrollBar()
        center_y = vbar.value() + self.scroll.viewport().height() / 2.0
        best_idx, best_rect = min(
            self.surface.slots,
            key=lambda item: abs(item[1].center().y() - center_y),
        )
        frac = (center_y - best_rect.top()) / max(1.0, best_rect.height())
        return best_idx, max(0.0, min(1.0, frac))

    def _restore_reading_anchor(self, anchor):
        idx, frac = anchor
        idx = max(0, min(idx, len(self._pages) - 1))
        self.surface.current_page = idx
        slot = self.surface.slot_for(idx)
        if slot is None:
            return
        target_y = int(slot.top() + frac * slot.height() - self.scroll.viewport().height() / 2.0)
        vbar = self.scroll.verticalScrollBar()
        vbar.setValue(max(vbar.minimum(), min(vbar.maximum(), target_y)))

    def _viewport_rect_in_surface(self):
        pos = self.surface.mapFrom(self.scroll.viewport(), QPoint(0, 0))
        return QRectF(pos.x(), pos.y(), self.scroll.viewport().width(), self.scroll.viewport().height())

    def showEvent(self, event):
        super().showEvent(event)
        self.request_visible_pages()
        self._request_visible_thumbs()

    def request_visible_pages(self):
        """Pide al trabajador las páginas visibles y un pequeño margen de precarga si no están en la caché."""
        if not self.isVisible() or not self._pages or not self._revision:
            return
        vp = self._viewport_rect_in_surface()
        visible = self.surface.visible_pages(vp)
        if not visible:
            visible = [self.surface.current_page]
        # Precarga acotada: ±1 página alrededor de las visibles (priorizando siempre las visibles primero)
        ordered = list(visible)
        for p in (min(visible) - 1, max(visible) + 1):
            if 0 <= p < len(self._pages) and p not in ordered:
                ordered.append(p)
        dpr = max(1.0, self.devicePixelRatioF())
        phys_scale = round(self.surface.scale * dpr, 3)
        needed = []
        for idx in ordered:
            key = (self._revision, idx, phys_scale, self.dark)
            if self.surface.cache.get(key) is None and key not in self._pending_renders:
                self._pending_renders.add(key)
                needed.append(idx)
        if needed:
            self.render_needed.emit(needed, phys_scale)
            if self._last_status_pair[0] == STATUS_UPDATED:
                self.status_label.setText(f"{STATUS_UPDATED} · dibujando {len(needed)} pág.…")

    def _request_visible_thumbs(self):
        if not self.thumbs.isVisible() or not self._pages or not self._revision:
            return
        vp = self.thumbs.viewport().rect()
        height = max(1, self.thumbs.sizeHintForRow(0))
        start = self.thumbs.verticalScrollBar().value() // height
        end = min(len(self._pages), start + vp.height() // height + 3)
        needed = []
        for idx in range(max(0, start - 1), end):
            key = (self._revision, idx, "thumb", self.dark)
            if self._thumb_cache.get(key) is None and key not in self._pending_thumbs:
                self._pending_thumbs.add(key)
                needed.append(idx)
        if needed:
            base_w = max(1.0, self._pages[needed[0]].width_pt)
            self.thumb_needed.emit(needed, round(THUMB_W_PX / base_w, 3))

    def receive_page_image(self, result):
        """Recibe un PdfRenderResult para el lienzo principal."""
        key = (result.revision, result.page_index, round(result.scale, 3), result.dark)
        self._pending_renders.discard(key)
        if key in self._refresh_pages:
            self._refresh_pages.remove(key)
            if not self._refresh_pages:
                self.set_progress(None)
        if result.error:
            return
        self.surface.store_page_image(
            result.revision, result.page_index, result.scale, result.dark,
            result.width, result.height, result.rgb_bytes,
        )
        if not self._pending_renders and len(self._last_status_pair) == 3:
            st, det, fail = self._last_status_pair
            self.set_status(st, det, failed=fail)

    def receive_thumb_image(self, result):
        """Recibe un PdfRenderResult para la columna de miniaturas."""
        key = (result.revision, result.page_index, "thumb", result.dark)
        self._pending_thumbs.discard(key)
        if result.error or result.revision != self._revision:
            return
        img = _qimage_from_rgb(result.width, result.height, result.rgb_bytes, dpr=1.0)
        if img.isNull():
            return
        self._thumb_cache.put(key, img)
        self.thumbs.viewport().update()

    def set_highlights(self, highlights_by_page):
        self.surface.highlights = dict(highlights_by_page or {})
        self.surface.update()

    def _on_scroll_changed(self, _val):
        if self.surface.view_mode == VIEW_CONTINUOUS and self.surface.slots:
            vp = self._viewport_rect_in_surface()
            center_y = vp.center().y()
            idx, _ = min(self.surface.slots, key=lambda item: abs(item[1].center().y() - center_y))
            if idx != self.surface.current_page:
                self.surface.current_page = idx
                self._sync_nav_controls()
                self.page_changed.emit(idx)
        self.request_visible_pages()

    def _on_viewport_event(self, event):
        kind = event.type()
        if kind == QEvent.Type.Resize:
            anchor = self._capture_reading_anchor()
            self._recompute_scale_and_layout()
            if anchor is not None and self._pages:
                self._restore_reading_anchor(anchor)
            self.request_visible_pages()
        elif kind == QEvent.Type.Wheel and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.step_zoom(25 if event.angleDelta().y() > 0 else -25)
            return True
        elif kind == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_PageDown, Qt.Key.Key_Right):
                self.step_page(1)
                return True
            if key in (Qt.Key.Key_PageUp, Qt.Key.Key_Left):
                self.step_page(-1)
                return True
            if key == Qt.Key.Key_Home:
                self.goto_page(0)
                return True
            if key == Qt.Key.Key_End and self._pages:
                self.goto_page(len(self._pages) - 1)
                return True
        return False

    def _sync_nav_controls(self):
        self._updating_nav = True
        try:
            total = len(self._pages)
            self.page_spin.setRange(1, max(1, total))
            self.page_spin.setValue(self.surface.current_page + 1 if total else 1)
            self.page_spin.setEnabled(total > 0)
            self.total_label.setText(f"/ {total}" if total else "/ —")
            self.first_btn.setEnabled(total > 0 and self.surface.current_page > 0)
            self.prev_btn.setEnabled(total > 0 and self.surface.current_page > 0)
            self.next_btn.setEnabled(total > 0 and self.surface.current_page + 1 < total)
            self.last_btn.setEnabled(total > 0 and self.surface.current_page + 1 < total)
            if total and not self.thumbs.isHidden():
                self.thumbs.blockSignals(True)
                self.thumbs.setCurrentRow(self.surface.current_page)
                self.thumbs.blockSignals(False)
        finally:
            self._updating_nav = False

    def reset_state(self, *, has_model=False, selected_size="A5"):
        """Restaura el visor al estado inicial limpio (para reutilización del editor)."""
        self._pages = []
        self._revision = 0
        self._pending_renders.clear()
        self._pending_thumbs.clear()
        self._thumb_cache.clear()
        self.surface.cache.clear()
        self.surface.highlights = {}
        self.surface.view_mode = VIEW_SINGLE
        self.surface.current_page = 0
        self.surface.set_document(0, [])
        self.zoom_mode = ZOOM_FIT_WIDTH
        self.zoom_percent = 100
        self.fill_sizes(has_model=has_model, selected=selected_size)
        for widget, val in ((self.mode_combo, 0), (self.zoom_combo, 0)):
            widget.blockSignals(True)
            widget.setCurrentIndex(val)
            widget.blockSignals(False)
        for btn, checked in ((self.thumbs_btn, False), (self.follow_btn, True), (self.guides_btn, False),
                             (self.compare_btn, False), (self.auto_btn, True)):
            btn.blockSignals(True)
            btn.setChecked(checked)
            btn.blockSignals(False)
        self.thumbs.clear()
        self.thumbs.hide()
        self.scroll.verticalScrollBar().setValue(0)
        self.scroll.horizontalScrollBar().setValue(0)
        self.clear_notice()
        self.set_progress(None)
        self.set_status(STATUS_PREPARING)
        self._sync_nav_controls()
