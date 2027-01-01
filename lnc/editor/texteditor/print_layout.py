"""Edición directa paginada en modo «Diseño de impresión» (Fase 9).

Comparte una única fuente de verdad (self.sheet: QTextDocument, selección e historial de deshacer). Las páginas
mostradas provienen del motor real de composición PDF (lnc.sesion.pdf_live) y toda edición, selección entre páginas,
portapapeles con formato, IME y deshacer/rehacer se aplica directamente sobre el documento editable del editor."""

import shiboken6
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QPen, QTextCursor
from PySide6.QtWidgets import (
    QFrame,
    QMenu,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from lnc.editor import editor
from lnc.motor.typeset.live_map import align_source_to_pdf, py_to_utf16, utf16_to_py
from lnc.qt import qtk, theme
from lnc.qt.qtk import StatusLabel, button as _button, label as _label, row as _row

from .pdf_surface import (
    CANVAS_PAD_PX,
    STATUS_PREPARING,
    STATUS_UPDATED,
    STATUS_UPDATING,
    VIEW_CONTINUOUS,
    PdfDocumentSurface,
)

CARET_BLINK_MS = 530


class PrintLayoutSurface(PdfDocumentSurface):
    """Superficie paginada editable que recibe teclado, ratón, arrastre entre páginas e IME."""

    key_pressed = Signal(object)
    ime_event = Signal(object)
    mouse_pressed = Signal(int, float, float, object, object)   # (page, x_pt, y_pt, button, modifiers)
    mouse_dragged = Signal(int, float, float)                   # (page, x_pt, y_pt)
    context_requested = Signal(int, float, float, object)       # (page, x_pt, y_pt, QPoint global)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.view_mode = VIEW_CONTINUOUS
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, True)
        self.setCursor(Qt.CursorShape.IBeamCursor)
        self._dragging = False
        self.caret_rect_widget = QRect(0, 0, 2, 16)
        self.caret_visible = True
        self.preedit_text = ""

    def mousePressEvent(self, event):
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        hit = self.point_to_pdf(event.position())
        if event.button() == Qt.MouseButton.RightButton:
            if hit is not None:
                self.context_requested.emit(hit[0], hit[1], hit[2], event.globalPosition().toPoint())
            event.accept()
            return
        if hit is not None and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self.mouse_pressed.emit(hit[0], hit[1], hit[2], event.button(), event.modifiers())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging and (event.buttons() & Qt.MouseButton.LeftButton):
            hit = self.point_to_pdf(event.position())
            if hit is not None:
                self.mouse_dragged.emit(hit[0], hit[1], hit[2])
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        self.key_pressed.emit(event)
        if not event.isAccepted():
            super().keyPressEvent(event)

    def inputMethodEvent(self, event):
        self.ime_event.emit(event)
        event.accept()

    def inputMethodQuery(self, query):
        if query == Qt.InputMethodQuery.ImCursorRectangle:
            return self.caret_rect_widget
        if query == Qt.InputMethodQuery.ImEnabled:
            return True
        return super().inputMethodQuery(query)


class PrintLayoutWidget(QWidget):
    """Contenedor completo de la pestaña «Diseño de impresión» sobre el área del editor."""

    back_to_sheet = Signal()
    refresh_requested = Signal()
    zoom_changed = Signal(int)
    render_needed = Signal(list, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Edición en diseño de impresión")
        self.zoom_percent = 100
        self.dark = False
        self._pages = []
        self._revision = 0
        self._pending_renders = set()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 2, 0, 0)
        root.setSpacing(4)

        # Barra compacta superior con estado de edición/solo lectura y botón directo a la Hoja
        self.banner = QFrame(objectName="bar")
        self.status_label = StatusLabel("Diseño de impresión · preparando…", objectName="muted")
        self.status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.page_label = _label("Pág. —", "muted")
        self.zoom_out_btn = _button("−", lambda: self.set_zoom_percent(self.zoom_percent - 15))
        self.zoom_label = _label("100 %", "muted")
        self.zoom_in_btn = _button("+", lambda: self.set_zoom_percent(self.zoom_percent + 15))
        self.refresh_btn = _button("Actualizar", self.refresh_requested.emit)
        self.back_btn = _button("Volver a la Hoja", self.back_to_sheet.emit)
        self.back_btn.setToolTip("Volver a la vista Hoja conservando texto, selección e historial")
        bn_row = _row(
            self.status_label, self.page_label, self.zoom_out_btn, self.zoom_label, self.zoom_in_btn,
            self.refresh_btn, self.back_btn, margins=(6, 2, 6, 2), spacing=4,
        )
        bn_row.setStretchFactor(self.status_label, 1)
        self.banner.setLayout(bn_row)
        root.addWidget(self.banner)

        self.surface = PrintLayoutSurface()
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.surface)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll.verticalScrollBar().valueChanged.connect(lambda _: self._on_scrolled())
        self.scroll.horizontalScrollBar().valueChanged.connect(lambda _: self._on_scrolled())
        qtk.watch(self.scroll.viewport(), self._on_viewport_event)
        root.addWidget(self.scroll, 1)

    def set_theme(self, dark):
        self.dark = bool(dark)
        self.surface.set_theme(self.dark)
        self._pending_renders.clear()
        self.request_visible_pages()

    def set_banner(self, text, style="muted"):
        self.status_label.setText(text)
        if self.status_label.objectName() != style:
            self.status_label.setObjectName(style)
            self.status_label.style().unpolish(self.status_label)
            self.status_label.style().polish(self.status_label)

    def set_document(self, revision, pages):
        self._revision = int(revision)
        self._pages = list(pages or ())
        self._pending_renders.clear()
        self.surface.set_document(self._revision, self._pages)
        self._relayout()
        self._sync_page_label()
        self.request_visible_pages()

    def set_zoom_percent(self, percent):
        self.zoom_percent = max(50, min(250, int(percent)))
        self.zoom_label.setText(f"{self.zoom_percent} %")
        self._relayout()
        self.request_visible_pages()
        self.zoom_changed.emit(self.zoom_percent)

    def _relayout(self):
        if not self._pages:
            self.surface.relayout(self.scroll.viewport().width())
            return
        vp_w = max(240, self.scroll.viewport().width() - 2 * CANVAS_PAD_PX)
        base_scale = min(1.5, vp_w / max(1.0, self._pages[0].width_pt))
        self.surface.scale = max(0.35, base_scale * (self.zoom_percent / 100.0))
        self.surface.relayout(self.scroll.viewport().width())

    def _viewport_rect(self):
        pos = self.surface.mapFrom(self.scroll.viewport(), QPoint(0, 0))
        return QRectF(pos.x(), pos.y(), self.scroll.viewport().width(), self.scroll.viewport().height())

    def _sync_page_label(self):
        total = len(self._pages)
        if not total:
            self.page_label.setText("Pág. —")
            return
        if self.surface.slots:
            vp = self._viewport_rect()
            idx, _ = min(self.surface.slots, key=lambda item: abs(item[1].center().y() - vp.center().y()))
            self.surface.current_page = idx
        self.page_label.setText(f"Pág. {self.surface.current_page + 1} / {total}")

    def _on_scrolled(self):
        self._sync_page_label()
        self.request_visible_pages()

    def _on_viewport_event(self, event):
        if event.type() == QEvent.Type.Resize:
            self._relayout()
            self.request_visible_pages()
        elif event.type() == QEvent.Type.Wheel and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.set_zoom_percent(self.zoom_percent + (15 if event.angleDelta().y() > 0 else -15))
            return True
        return False

    def request_visible_pages(self):
        if not self.isVisible() or not self._pages or not self._revision:
            return
        visible = self.surface.visible_pages(self._viewport_rect()) or [self.surface.current_page]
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

    def receive_page_image(self, result):
        key = (result.revision, result.page_index, round(result.scale, 3), result.dark)
        self._pending_renders.discard(key)
        if result.error:
            return
        self.surface.store_page_image(
            result.revision, result.page_index, result.scale, result.dark,
            result.width, result.height, result.rgb_bytes,
        )

    def ensure_pdf_point_visible(self, page_index, y_pt):
        slot = self.surface.slot_for(page_index)
        if slot is None:
            return
        target_y = slot.top() + max(0.0, float(y_pt)) * self.surface.scale
        vp_h = self.scroll.viewport().height()
        vbar = self.scroll.verticalScrollBar()
        cur_top, cur_bot = vbar.value(), vbar.value() + vp_h
        if target_y < cur_top + 28 or target_y > cur_bot - 28:
            vbar.setValue(max(vbar.minimum(), min(vbar.maximum(), int(target_y - vp_h * 0.35))))

    def reset_state(self):
        self._pages = []
        self._revision = 0
        self._pending_renders.clear()
        self.zoom_percent = 100
        self.zoom_label.setText("100 %")
        self.surface.cache.clear()
        self.surface.set_document(0, [])
        self.surface.preedit_text = ""
        self.page_label.setText("Pág. —")
        self.set_banner("Diseño de impresión · preparando…", "muted")


class PrintLayoutMixin:
    """Agrega la pestaña «Diseño de impresión» con edición directa sobre el documento único de self.sheet."""

    def _build_print_layout(self, left_column):
        """Agrega la tercera pestaña sobre el editor y construye el lienzo de edición paginada."""
        self.view_tabs.setTabData(0, "sheet")
        self.view_tabs.setTabData(1, "code")
        idx = self.view_tabs.addTab("Diseño de impresión")
        self.view_tabs.setTabData(idx, "print")
        self.view_tabs.setTabToolTip(idx, "Editar directamente sobre las páginas maquetadas con el motor PDF real")

        self.print_view = PrintLayoutWidget()
        self.print_view.hide()
        left_column.insertWidget(left_column.indexOf(self.code_bar), self.print_view, 1)

        self.print_view.back_to_sheet.connect(lambda: self.show_view(0))
        self.print_view.refresh_requested.connect(self.refresh_pdf_now)
        self.print_view.render_needed.connect(self._on_print_render_needed)
        self.print_view.surface.overlay_drawer = self._draw_print_caret_and_selection
        self.print_view.surface.key_pressed.connect(self._on_print_key_press)
        self.print_view.surface.ime_event.connect(self._on_print_ime_event)
        self.print_view.surface.mouse_pressed.connect(self._on_print_mouse_press)
        self.print_view.surface.mouse_dragged.connect(self._on_print_mouse_drag)
        self.print_view.surface.page_double_clicked.connect(self._on_print_double_click)
        self.print_view.surface.context_requested.connect(self._on_print_context_menu)

        self._print_caret_timer = QTimer(self.win)
        self._print_caret_timer.setInterval(CARET_BLINK_MS)
        self._print_caret_timer.timeout.connect(self._blink_print_caret)

        self.sheet.cursorPositionChanged.connect(self._sync_print_caret_if_visible)
        self.sheet.selectionChanged.connect(self._sync_print_caret_if_visible)
        self.sheet.textChanged.connect(self._on_sheet_changed_in_print)

    def print_layout_visible(self):
        return hasattr(self, "print_view") and shiboken6.isValid(self.print_view) and self.print_view.isVisible()

    def print_layout_editable(self):
        """True únicamente cuando existe mapa fiable de la revisión actual para la sección editable."""
        if not self.current or self.current[0] < 0:
            return False
        ctrl = getattr(self, "_pdf_ctrl", None)
        if ctrl is None or ctrl.last_result is None or ctrl.last_result.error or ctrl.last_result.provisional:
            return False
        lmap = self._current_live_map()
        if lmap is None or not lmap.fragments:
            return False
        # Verificar que exista al menos un fragmento mapeado a esta sección o a un bloque de esta sección
        sec = tuple(self.current)
        if any(f.section == sec for f in lmap.fragments):
            return True
        start, end = sec
        return any(f.orig_block is not None and start <= f.orig_block < end for f in lmap.fragments)

    def _enter_print_layout(self):
        """Activa la vista «Diseño de impresión» compartiendo self.sheet como única fuente de verdad."""
        if self.code.isVisible():
            self.toggle_code()
            if self.code.isVisible():  # HTML inválido impidió salir de Código HTML
                self.sync_view()
                return
        self.desk.hide()
        self.sheet.hide()
        self.code.hide()
        self.code_bar.hide()
        self.print_view.set_theme(self.side_dark)
        self.print_view.show()
        self.print_view.surface.caret_visible = True
        if not self._print_caret_timer.isActive():
            self._print_caret_timer.start()
        ctrl = self._pdf_ctrl
        if ctrl.last_result is not None and not ctrl.last_result.error:
            self.print_view.set_document(ctrl.last_result.revision, ctrl.last_result.pages)
        if ctrl.last_result is None or ctrl.pending_dirty or ctrl.pending_options:
            self.refresh_pdf_now()
        self._update_print_banner()
        self._sync_print_caret_if_visible(scroll=True)
        self.print_view.surface.setFocus()
        self.sync_view()

    def _leave_print_layout(self):
        """Vuelve de «Diseño de impresión» a la Hoja conservando exactamente texto, cursor, selección e historial."""
        if hasattr(self, "_print_caret_timer") and shiboken6.isValid(self._print_caret_timer):
            self._print_caret_timer.stop()
        if hasattr(self, "print_view") and shiboken6.isValid(self.print_view):
            self.print_view.surface.preedit_text = ""
            self.print_view.hide()
        self.desk.show()
        self.sheet.show()
        self.sheet.ensureCursorVisible()
        self.sheet.setFocus()
        self.sync_view()
        self.update_tools()

    def _reset_print_layout(self):
        if hasattr(self, "_print_caret_timer") and shiboken6.isValid(self._print_caret_timer):
            self._print_caret_timer.stop()
        if hasattr(self, "print_view") and shiboken6.isValid(self.print_view):
            self.print_view.hide()
            self.print_view.reset_state()
        if hasattr(self, "desk") and shiboken6.isValid(self.desk):
            self.desk.show()

    def _update_print_banner(self):
        if not self.print_layout_visible():
            return
        ctrl = self._pdf_ctrl
        if ctrl.last_result is None:
            self.print_view.set_banner(
                "Solo lectura temporal: preparando páginas reales del diseño de impresión…", "muted",
            )
            return
        if ctrl.last_result.error:
            self.print_view.set_banner(
                f"Solo lectura seguro: {ctrl.last_result.error} (usa «Volver a la Hoja» para seguir editando).", "warn",
            )
            return
        if ctrl.last_result.provisional:
            self.print_view.set_banner(
                "Solo lectura temporal (vista provisional): esperando mapa definitivo de la revisión actual…", "warn",
            )
            return
        if not self.print_layout_editable():
            self.print_view.set_banner(
                "Solo lectura seguro: esta sección no dispone de mapa editable directo. Pulsa «Volver a la Hoja».", "warn",
            )
            return
        if ctrl.pending_dirty or (ctrl.renderer is not None and ctrl.renderer.busy):
            self.print_view.set_banner("Edición directa activa · actualizando paginación real…", "muted")
        else:
            self.print_view.set_banner(
                f"Edición directa · {ctrl.last_result.page_count} págs.", "ok",
            )

    def _sync_print_document(self, result):
        """Propaga una revisión compuesta del motor PDF a la superficie de «Diseño de impresión»."""
        if not hasattr(self, "print_view") or not shiboken6.isValid(self.print_view):
            return
        if not result.error:
            self.print_view.set_document(result.revision, result.pages)
        self._update_print_banner()
        if self.print_layout_visible():
            self._sync_print_caret_if_visible(scroll=True)

    def _on_print_render_needed(self, page_indices, physical_scale):
        ctrl = self._pdf_ctrl
        if ctrl.renderer is None or not ctrl.renderer.active_rev:
            return
        colors = theme.DARK if self.side_dark else theme.LIGHT
        ctrl.renderer.request_render(
            page_indices, physical_scale, dark=self.side_dark,
            sheet_hex=colors["sheet"], ink_hex=colors["ink"],
        )
        if not self._pdf_poll_timer.isActive():
            self._pdf_poll_timer.start()

    def _blink_print_caret(self):
        if not self.print_layout_visible():
            self._print_caret_timer.stop()
            return
        self.print_view.surface.caret_visible = not self.print_view.surface.caret_visible
        self.print_view.surface.update()

    def _on_sheet_changed_in_print(self):
        if self.print_layout_visible():
            self._update_print_banner()
            self.print_view.surface.update()

    def _locate_sheet_pos_in_pdf(self, doc_pos):
        """Traduce una posición absoluta del QTextDocument de self.sheet a (page, caret_rect_pt, hit) o None."""
        lmap = self._current_live_map()
        if lmap is None:
            return None
        doc = self.sheet.document()
        blk = doc.findBlock(max(0, min(doc_pos, max(0, doc.characterCount() - 1))))
        if not blk.isValid():
            return None
        u16_off = max(0, doc_pos - blk.position())
        src_text = blk.text()
        orig_blk = editor.source_of(blk)
        frags = lmap.fragments_for_editor(self.current, blk.blockNumber(), orig_blk, include_notes=True)
        if not frags:
            return None

        py_off = utf16_to_py(src_text, u16_off)
        if len(frags) == 1:
            chosen = frags[0]
            local_off = py_off
            if chosen.text and src_text:
                _, s2p, conf = align_source_to_pdf(src_text, chosen.text)
                if conf >= 0.45:
                    local_off = s2p[min(py_off, len(s2p) - 1)]
        else:
            full_pdf = "\n".join(f.text for f in frags if f.text)
            if full_pdf and src_text:
                _, s2p, conf = align_source_to_pdf(src_text, full_pdf)
                pdf_target = s2p[min(py_off, len(s2p) - 1)] if conf >= 0.4 else py_off
            else:
                pdf_target = py_off
            chosen = next((f for f in frags if f.char_start <= pdf_target <= f.char_end), None)
            if chosen is None:
                chosen = frags[0] if pdf_target < frags[0].char_start else frags[-1]
            local_off = max(0, pdf_target - chosen.char_start)

        # Calcular rectángulo del cursor (x, y0, x+1.5, y1) en puntos PDF
        if chosen.lines:
            acc = 0
            ln_hit = chosen.lines[-1]
            in_line = len(ln_hit.text)
            for ln in chosen.lines:
                end = acc + len(ln.text)
                if acc <= local_off <= end:
                    ln_hit = ln
                    in_line = local_off - acc
                    break
                acc = end + 1
            if ln_hit.char_boxes:
                if in_line <= 0:
                    cx = ln_hit.char_boxes[0][0]
                elif in_line >= len(ln_hit.char_boxes):
                    cx = ln_hit.char_boxes[-1][2]
                else:
                    cx = ln_hit.char_boxes[in_line][0]
                return chosen.page, (cx, ln_hit.rect[1], cx + 1.5, ln_hit.rect[3]), chosen
            frac = in_line / max(1, len(ln_hit.text))
            cx = ln_hit.rect[0] + frac * (ln_hit.rect[2] - ln_hit.rect[0])
            return chosen.page, (cx, ln_hit.rect[1], cx + 1.5, ln_hit.rect[3]), chosen

        r = chosen.rect
        return chosen.page, (r[0], r[1], r[0] + 1.5, min(r[3], r[1] + 14.0)), chosen

    def _selection_rects_by_page(self, cur):
        """Calcula rectángulos de selección (incluso abarcando múltiples páginas) para la selección activa de self.sheet."""
        if not cur.hasSelection():
            return {}
        lmap = self._current_live_map()
        if lmap is None:
            return {}
        doc = self.sheet.document()
        sel_start = cur.selectionStart()
        sel_end = cur.selectionEnd()
        blk = doc.findBlock(sel_start)
        end_blk = doc.findBlock(sel_end)
        by_page = {}

        while blk.isValid():
            b_start = blk.position()
            b_len = blk.length() - 1
            s0 = max(0, sel_start - b_start)
            s1 = min(b_len, sel_end - b_start)
            if s1 > s0 or (blk != end_blk and b_len == 0):
                frags = lmap.fragments_for_editor(self.current, blk.blockNumber(), editor.source_of(blk), include_notes=True)
                full_block_selected = (s0 == 0 and s1 >= b_len)
                for frag in frags:
                    if full_block_selected or not frag.lines:
                        by_page.setdefault(frag.page, []).append(frag.rect)
                    else:
                        # Aproximación precisa por líneas/cajas dentro del fragmento
                        p0 = self._locate_sheet_pos_in_pdf(b_start + s0)
                        p1 = self._locate_sheet_pos_in_pdf(b_start + s1)
                        x_start = p0[1][0] if p0 and p0[0] == frag.page else frag.rect[0]
                        y_start = p0[1][1] if p0 and p0[0] == frag.page else frag.rect[1]
                        x_end = p1[1][0] if p1 and p1[0] == frag.page else frag.rect[2]
                        y_end = p1[1][3] if p1 and p1[0] == frag.page else frag.rect[3]
                        for ln in frag.lines:
                            if ln.rect[3] < y_start - 1 or ln.rect[1] > y_end + 1:
                                continue
                            lx0 = x_start if abs(ln.rect[1] - y_start) < 4 else ln.rect[0]
                            lx1 = x_end if abs(ln.rect[3] - y_end) < 4 else ln.rect[2]
                            if lx1 < lx0:
                                lx0, lx1 = ln.rect[0], ln.rect[2]
                            by_page.setdefault(frag.page, []).append((lx0, ln.rect[1], max(lx0 + 3.0, lx1), ln.rect[3]))
            if blk == end_blk:
                break
            blk = blk.next()
        return by_page

    def _sync_print_caret_if_visible(self, *, scroll=False):
        if not self.print_layout_visible():
            return
        self.print_view.surface.caret_visible = True
        cur = self.sheet.textCursor()
        loc = self._locate_sheet_pos_in_pdf(cur.position())
        if loc is not None and scroll:
            self.print_view.ensure_pdf_point_visible(loc[0], loc[1][1])
        self.print_view.surface.update()

    def _draw_print_caret_and_selection(self, painter, page_info, page_rect_px, scale):
        """Pinta selección multipágina, cursor parpadeante y preedición IME sobre la página PDF real."""
        cur = self.sheet.textCursor()
        accent = QColor(self.print_view.surface.colors.get("accent", "#2b6cb0"))

        # 1. Selección (puede cruzar varias páginas)
        sel_map = self._selection_rects_by_page(cur)
        sel_fill = QColor(accent)
        sel_fill.setAlpha(72)
        for rx0, ry0, rx1, ry1 in sel_map.get(page_info.index, ()):
            r = QRectF(
                page_rect_px.left() + rx0 * scale,
                page_rect_px.top() + ry0 * scale,
                max(3.0, (rx1 - rx0) * scale),
                max(6.0, (ry1 - ry0) * scale),
            )
            painter.fillRect(r, sel_fill)

        # 2. Cursor parpadeante y texto IME en composición
        loc = self._locate_sheet_pos_in_pdf(cur.position())
        if loc is None or loc[0] != page_info.index:
            return
        cx0, cy0, _cx1, cy1 = loc[1]
        px = page_rect_px.left() + cx0 * scale
        py0 = page_rect_px.top() + cy0 * scale
        ph = max(10.0, (cy1 - cy0) * scale)
        self.print_view.surface.caret_rect_widget = QRect(int(px), int(py0), 2, int(ph))

        preedit = self.print_view.surface.preedit_text
        if preedit:
            font = QFont(painter.font())
            font.setPointSizeF(max(8.0, ph * 0.72))
            font.setUnderline(True)
            painter.setFont(font)
            fm = painter.fontMetrics()
            pw = fm.horizontalAdvance(preedit) + 6
            bg = QColor("#fff8c5" if not self.side_dark else "#3b3520")
            painter.fillRect(QRectF(px, py0, pw, ph), bg)
            painter.setPen(QColor(self.print_view.surface.colors.get("ink", "#111111")))
            painter.drawText(QRectF(px + 2, py0, pw, ph), Qt.AlignmentFlag.AlignVCenter, preedit)
            px += pw

        if self.print_view.surface.caret_visible and self.print_layout_editable():
            pen = QPen(accent, 2.0)
            painter.setPen(pen)
            painter.drawLine(QPointF(px, py0), QPointF(px, py0 + ph))

    def _hit_to_sheet_position(self, page_index, x_pt, y_pt):
        """Convierte un clic en «Diseño de impresión» en (HitResult, doc_pos_en_sheet | None)."""
        lmap = self._current_live_map()
        if lmap is None:
            return None, None
        hit = lmap.hit_test(page_index, x_pt, y_pt, source_lookup=self._source_text_for_fragment)
        if hit is None or hit.kind == "generated":
            return hit, None
        if hit.section is not None and hit.section != self.current:
            if not self._safe_open_section(hit.section):
                return hit, None
        blk = None
        if hit.sheet_block is not None:
            cand = self.sheet.document().findBlockByNumber(hit.sheet_block)
            if cand.isValid():
                blk = cand
        if blk is None and hit.orig_block is not None:
            self.sheet.goto_source(hit.orig_block)
            blk = self.sheet.textCursor().block()
        if blk is None or not blk.isValid():
            return hit, None
        off = max(0, min(hit.qt_utf16_offset, blk.length() - 1)) if hit.precision == "char" else 0
        return hit, blk.position() + off

    def _on_print_mouse_press(self, page_index, x_pt, y_pt, _button, modifiers):
        hit, pos = self._hit_to_sheet_position(page_index, x_pt, y_pt)
        if hit is None:
            return
        if hit.kind == "generated":
            self.print_view.set_banner(hit.explanation, "muted")
            return
        if pos is None:
            return
        cur = self.sheet.textCursor()
        mode = (QTextCursor.MoveMode.KeepAnchor if (modifiers & Qt.KeyboardModifier.ShiftModifier)
                else QTextCursor.MoveMode.MoveAnchor)
        cur.setPosition(pos, mode)
        self.sheet.setTextCursor(cur)
        self._sync_print_caret_if_visible()

    def _on_print_mouse_drag(self, page_index, x_pt, y_pt):
        hit, pos = self._hit_to_sheet_position(page_index, x_pt, y_pt)
        if hit is None or pos is None or hit.kind == "generated":
            return
        cur = self.sheet.textCursor()
        cur.setPosition(pos, QTextCursor.MoveMode.KeepAnchor)
        self.sheet.setTextCursor(cur)
        self._sync_print_caret_if_visible()

    def _on_print_double_click(self, page_index, x_pt, y_pt):
        hit, pos = self._hit_to_sheet_position(page_index, x_pt, y_pt)
        if hit is None:
            return
        if hit.kind in ("table", "frame", "note", "image"):
            self._open_hit_property_editor(hit)
            return
        if pos is not None:
            cur = self.sheet.textCursor()
            cur.setPosition(pos)
            cur.select(QTextCursor.SelectionType.WordUnderCursor)
            self.sheet.setTextCursor(cur)
            self._sync_print_caret_if_visible()

    def _on_print_context_menu(self, page_index, x_pt, y_pt, global_pos):
        hit, pos = self._hit_to_sheet_position(page_index, x_pt, y_pt)
        menu = QMenu(self.print_view)
        editable = self.print_layout_editable()
        if hit is not None and hit.kind in ("table", "frame", "note", "image"):
            labels = {"table": "Editar tabla…", "frame": "Editar recuadro…",
                      "note": "Editar nota al pie…", "image": "Editar ilustración…"}
            menu.addAction(labels[hit.kind], lambda: self._open_hit_property_editor(hit))
            menu.addSeparator()
        act_cut = menu.addAction("Cortar", self.sheet.cut)
        act_cut.setEnabled(editable and self.sheet.textCursor().hasSelection())
        act_copy = menu.addAction("Copiar", self.sheet.copy)
        act_copy.setEnabled(self.sheet.textCursor().hasSelection())
        act_paste = menu.addAction("Pegar", self.sheet.paste)
        act_paste.setEnabled(editable)
        menu.addSeparator()
        menu.addAction("Insertar nota al pie…", self.note_dialog).setEnabled(editable)
        menu.addAction("Insertar salto / separador", lambda: self.do("insert_break")).setEnabled(editable)
        menu.addAction("Insertar tabla…", self.table_dialog).setEnabled(editable)
        menu.addAction("Insertar recuadro…", self.frame_dialog).setEnabled(editable)
        menu.addSeparator()
        menu.addAction("Volver a la Hoja (conservar cursor)", lambda: self.show_view(0))
        menu.exec(global_pos)

    def _on_print_ime_event(self, event):
        if not self.print_layout_editable():
            self.print_view.surface.preedit_text = ""
            return
        pre = event.preeditString() or ""
        commit = event.commitString() or ""
        self.print_view.surface.preedit_text = pre
        self._pdf_ime_active = bool(pre)
        if commit:
            cur = self.sheet.textCursor()
            cur.insertText(commit)
            self.sheet.setTextCursor(cur)
            self._pdf_ime_active = False
            self.schedule_pdf_preview()
        self._sync_print_caret_if_visible(scroll=True)

    def _on_print_key_press(self, event):
        """Aplica navegación, selección, edición, portapapeles y deshacer/rehacer directamente sobre self.sheet."""
        key = event.key()
        mods = event.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)
        move_mode = QTextCursor.MoveMode.KeepAnchor if shift else QTextCursor.MoveMode.MoveAnchor

        # Operaciones de solo lectura permitidas siempre (copiar, seleccionar todo, navegar)
        if event.matches(QKeySequence.StandardKey.Copy) or (ctrl and key == Qt.Key.Key_C):
            self.sheet.copy()
            event.accept()
            return
        if event.matches(QKeySequence.StandardKey.SelectAll) or (ctrl and key == Qt.Key.Key_A):
            self.sheet.selectAll()
            self._sync_print_caret_if_visible()
            event.accept()
            return

        nav_map = {
            Qt.Key.Key_Left: QTextCursor.MoveOperation.PreviousWord if ctrl else QTextCursor.MoveOperation.Left,
            Qt.Key.Key_Right: QTextCursor.MoveOperation.NextWord if ctrl else QTextCursor.MoveOperation.Right,
            Qt.Key.Key_Up: QTextCursor.MoveOperation.PreviousBlock if ctrl else QTextCursor.MoveOperation.Up,
            Qt.Key.Key_Down: QTextCursor.MoveOperation.NextBlock if ctrl else QTextCursor.MoveOperation.Down,
            Qt.Key.Key_Home: QTextCursor.MoveOperation.Start if ctrl else QTextCursor.MoveOperation.StartOfBlock,
            Qt.Key.Key_End: QTextCursor.MoveOperation.End if ctrl else QTextCursor.MoveOperation.EndOfBlock,
        }
        if key in nav_map:
            cur = self.sheet.textCursor()
            cur.movePosition(nav_map[key], move_mode)
            self.sheet.setTextCursor(cur)
            self._sync_print_caret_if_visible(scroll=True)
            event.accept()
            return

        if key in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            vbar = self.print_view.scroll.verticalScrollBar()
            step = max(80, int(self.print_view.scroll.viewport().height() * 0.85))
            vbar.setValue(vbar.value() + (step if key == Qt.Key.Key_PageDown else -step))
            event.accept()
            return

        # A partir de aquí se requiere mapa fiable (modo solo lectura seguro mientras falte)
        if not self.print_layout_editable():
            self._update_print_banner()
            event.accept()
            return

        if event.matches(QKeySequence.StandardKey.Undo) or (ctrl and not shift and key == Qt.Key.Key_Z):
            self.do("undo")
            self._sync_print_caret_if_visible(scroll=True)
            event.accept()
            return
        if (event.matches(QKeySequence.StandardKey.Redo)
                or (ctrl and key == Qt.Key.Key_Y) or (ctrl and shift and key == Qt.Key.Key_Z)):
            self.do("redo")
            self._sync_print_caret_if_visible(scroll=True)
            event.accept()
            return
        if event.matches(QKeySequence.StandardKey.Cut) or (ctrl and key == Qt.Key.Key_X):
            self.sheet.cut()
            self._sync_print_caret_if_visible(scroll=True)
            event.accept()
            return
        if event.matches(QKeySequence.StandardKey.Paste) or (ctrl and key == Qt.Key.Key_V):
            self.sheet.paste()
            self._sync_print_caret_if_visible(scroll=True)
            event.accept()
            return
        if ctrl and not alt and key in (Qt.Key.Key_B, Qt.Key.Key_I, Qt.Key.Key_U):
            cmd = {Qt.Key.Key_B: "toggle_bold", Qt.Key.Key_I: "toggle_italic", Qt.Key.Key_U: "toggle_underline"}[key]
            self.do(cmd)
            self._sync_print_caret_if_visible()
            event.accept()
            return

        cur = self.sheet.textCursor()
        if key == Qt.Key.Key_Backspace:
            cur.deletePreviousChar()
            self.sheet.setTextCursor(cur)
            self._sync_print_caret_if_visible(scroll=True)
            event.accept()
            return
        if key == Qt.Key.Key_Delete:
            cur.deleteChar()
            self.sheet.setTextCursor(cur)
            self._sync_print_caret_if_visible(scroll=True)
            event.accept()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if shift:
                cur.insertText("\n")
            else:
                cur.insertBlock()
            self.sheet.setTextCursor(cur)
            self._sync_print_caret_if_visible(scroll=True)
            event.accept()
            return
        if key == Qt.Key.Key_Tab:
            cur.insertText("\t")
            self.sheet.setTextCursor(cur)
            self._sync_print_caret_if_visible(scroll=True)
            event.accept()
            return

        text = event.text()
        if text and not ctrl and not alt and (text.isprintable() or text == " "):
            cur.insertText(text)
            self.sheet.setTextCursor(cur)
            self._sync_print_caret_if_visible(scroll=True)
            event.accept()
            return
