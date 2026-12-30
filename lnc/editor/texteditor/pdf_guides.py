"""Capa de guías de maquetación y panel de diagnóstico visual sobre el visor PDF (Fase 7).

Las guías y resaltados de diagnóstico se pintan únicamente sobre la superficie Qt del visor: jamás modifican
el PDF exportado, las miniaturas ni el contenido del libro."""

import shiboken6
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from lnc.motor.typeset.diagnostics import DIAG_ICONS, GUIDE_KEYS, PdfDiagnostic
from lnc.qt.qtk import button as _button, label as _label, row as _row

GUIDE_STYLE = {
    "safe_area": ("#2e7d32", Qt.PenStyle.DashLine, "SEG"),
    "text_box": ("#1565c0", Qt.PenStyle.SolidLine, "CAJA"),
    "margins": ("#6a1b9a", Qt.PenStyle.DotLine, "MAR"),
    "gutter": ("#ef6c00", Qt.PenStyle.DashDotLine, "LOMO"),
    "baselines": ("#00838f", Qt.PenStyle.DotLine, "BASE"),
    "indents": ("#ad1457", Qt.PenStyle.DashLine, "SANG"),
    "header": ("#455a64", Qt.PenStyle.DashDotLine, "ENC"),
    "footer": ("#455a64", Qt.PenStyle.DashDotLine, "PIE"),
    "images": ("#c62828", Qt.PenStyle.DashLine, "IMG"),
    "footnotes": ("#5d4037", Qt.PenStyle.DashDotDotLine, "NOTAS"),
}

GUIDE_SYMBOLS = {
    "safe_area": "▣",
    "text_box": "▭",
    "margins": "⊞",
    "gutter": "◧",
    "baselines": "≡",
    "indents": "⇥",
    "header": "▔",
    "footer": "▁",
    "images": "⬚",
    "footnotes": "⊥",
}

SEVERITY_LABELS = {
    "error": "Error",
    "warning": "Aviso",
    "suspicion": "Sospecha",
}


class PdfGuidesPanel(QFrame):
    """Panel acoplable bajo el visor PDF con interruptores de guías e incidencias navegables."""

    guide_toggled = Signal(str, bool)
    diag_selected = Signal(int)
    diag_jump = Signal(int)
    prev_diag = Signal()
    next_diag = Signal()
    open_quality = Signal()
    open_publication = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("bar")
        self.setAccessibleName("Guías de maquetación y diagnóstico visual")
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(4)

        # Interruptores individuales de guías (icono + texto + descripción accesible, nunca solo color)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(2)
        self.checks = {}
        default_on = {"safe_area", "text_box", "margins", "gutter", "header", "footer", "images", "footnotes"}
        for idx, (key, title, desc) in enumerate(GUIDE_KEYS):
            chk = QCheckBox(f"{GUIDE_SYMBOLS.get(key, '·')} {title}")
            chk.setChecked(key in default_on)
            chk.setToolTip(desc)
            chk.setAccessibleName(f"Guía {title}")
            chk.setAccessibleDescription(desc)
            chk.toggled.connect(lambda on, k=key: self.guide_toggled.emit(k, bool(on)))
            self.checks[key] = chk
            grid.addWidget(chk, idx // 5, idx % 5)
        root.addLayout(grid)

        # Cabecera de diagnóstico visual + navegación + integración con calidad y publicación
        self.summary_label = _label("Diagnóstico visual: sin incidencias detectadas", "ok")
        self.summary_label.setAccessibleName("Resumen de diagnóstico visual")
        self.prev_btn = _button("◀", self.prev_diag.emit)
        self.prev_btn.setToolTip("Incidencia anterior")
        self.prev_btn.setAccessibleName("Incidencia anterior")
        self.next_btn = _button("▶", self.next_diag.emit)
        self.next_btn.setToolTip("Incidencia siguiente")
        self.next_btn.setAccessibleName("Incidencia siguiente")
        self.jump_btn = _button("Ir al bloque", self._emit_jump)
        self.jump_btn.setToolTip("Saltar al bloque editable en la Hoja")
        self.quality_btn = _button("Calidad…", self.open_quality.emit)
        self.quality_btn.setToolTip("Abrir el informe de calidad del libro")
        self.pub_btn = _button("Publicación…", self.open_publication.emit)
        self.pub_btn.setToolTip("Abrir el centro de publicación para revisar la salida PDF")
        root.addLayout(_row(self.summary_label, 1, self.prev_btn, self.next_btn, self.jump_btn,
                            self.quality_btn, self.pub_btn, spacing=4))

        self.diag_list = QListWidget()
        self.diag_list.setMaximumHeight(92)
        self.diag_list.setAccessibleName("Lista de incidencias visuales del PDF")
        self.diag_list.currentRowChanged.connect(self._on_row)
        self.diag_list.itemDoubleClicked.connect(lambda _: self._emit_jump())
        root.addWidget(self.diag_list)

        self.explain_label = _label("", "muted")
        self.explain_label.setWordWrap(True)
        self.explain_label.hide()
        root.addWidget(self.explain_label)

        self._diags = []
        self._sync_buttons()

    def active_guides(self):
        return {k for k, chk in self.checks.items() if chk.isChecked()}

    def set_guide(self, key, on):
        chk = self.checks.get(key)
        if chk is not None:
            chk.setChecked(bool(on))

    def set_diagnostics(self, raw_diags):
        self._diags = [d if isinstance(d, PdfDiagnostic) else PdfDiagnostic.from_dict(d) for d in (raw_diags or ())]
        self.diag_list.blockSignals(True)
        self.diag_list.clear()
        errs = warns = susps = 0
        for d in self._diags:
            if d.severity == "error":
                errs += 1
            elif d.severity == "suspicion" or d.uncertain:
                susps += 1
            else:
                warns += 1
            icon = DIAG_ICONS.get(d.severity, "⚠")
            sev = SEVERITY_LABELS.get(d.severity, "Aviso")
            item = QListWidgetItem(f"{icon} [{sev}] Pág. {d.page + 1} · {d.title}")
            item.setToolTip(d.explanation)
            self.diag_list.addItem(item)
        self.diag_list.blockSignals(False)

        if not self._diags:
            self.summary_label.setText("Diagnóstico visual: sin incidencias detectadas")
            self.summary_label.setObjectName("ok")
            self.diag_list.hide()
            self.explain_label.hide()
        else:
            parts = []
            if errs:
                parts.append(f"{errs} error(es)")
            if warns:
                parts.append(f"{warns} aviso(s)")
            if susps:
                parts.append(f"{susps} sospecha(s)")
            self.summary_label.setText(f"Diagnóstico visual: {len(self._diags)} ({' · '.join(parts)})")
            self.summary_label.setObjectName("warn")
            self.diag_list.show()
            self.diag_list.setCurrentRow(0)
        self.summary_label.style().unpolish(self.summary_label)
        self.summary_label.style().polish(self.summary_label)
        self._sync_buttons()

    def _on_row(self, row):
        if 0 <= row < len(self._diags):
            d = self._diags[row]
            prefix = "Sospecha orientativa (comprobar manualmente): " if d.uncertain else ""
            self.explain_label.setText(prefix + d.explanation)
            self.explain_label.show()
            self.diag_selected.emit(row)
        else:
            self.explain_label.hide()
        self._sync_buttons()

    def _emit_jump(self):
        row = self.diag_list.currentRow()
        if 0 <= row < len(self._diags):
            self.diag_jump.emit(row)

    def _sync_buttons(self):
        has = bool(self._diags)
        row = self.diag_list.currentRow()
        self.prev_btn.setEnabled(has and len(self._diags) > 1)
        self.next_btn.setEnabled(has and len(self._diags) > 1)
        can_jump = has and 0 <= row < len(self._diags) and (
            self._diags[row].orig_block is not None or self._diags[row].sheet_block is not None
        )
        self.jump_btn.setEnabled(can_jump)


class PdfGuidesMixin:
    """Gestiona las guías no destructivas y el diagnóstico visual navegable en la vista previa PDF."""

    def _init_pdf_guides(self):
        self._guides_panel = PdfGuidesPanel(self.pdf_view)
        self._guides_panel.hide()
        self.pdf_view.extra_slot.addWidget(self._guides_panel)
        self._guides_panel.guide_toggled.connect(self._on_guide_flag_changed)
        self._guides_panel.diag_selected.connect(self.goto_pdf_diagnostic)
        self._guides_panel.diag_jump.connect(self.jump_to_pdf_diagnostic_block)
        self._guides_panel.prev_diag.connect(lambda: self.step_pdf_diagnostic(-1))
        self._guides_panel.next_diag.connect(lambda: self.step_pdf_diagnostic(1))
        self._guides_panel.open_quality.connect(self._open_quality_from_pdf)
        self._guides_panel.open_publication.connect(self._open_publication_from_pdf)

    def _reset_pdf_guides(self):
        if hasattr(self, "_guides_panel") and shiboken6.isValid(self._guides_panel):
            default_on = {"safe_area", "text_box", "margins", "gutter", "header", "footer", "images", "footnotes"}
            for key, chk in self._guides_panel.checks.items():
                chk.blockSignals(True)
                chk.setChecked(key in default_on)
                chk.blockSignals(False)
            self._guides_panel.set_diagnostics([])
            self._guides_panel.hide()
        if hasattr(self, "pdf_view") and shiboken6.isValid(self.pdf_view):
            self.pdf_view.surface.guide_drawer = None

    def sync_pdf_guides(self, enabled):
        """Activa o desactiva la capa visual de guías y el panel de diagnóstico."""
        ctrl = self._pdf_ctrl
        ctrl.guides_enabled = bool(enabled)
        if hasattr(self, "_guides_panel") and shiboken6.isValid(self._guides_panel):
            self._guides_panel.setVisible(bool(enabled))
        drawer = self._draw_pdf_guides_layer if enabled else None
        for view in self._active_pdf_widgets():
            view.surface.guide_drawer = drawer
            view.surface.update()
            view.guides_btn.blockSignals(True)
            view.guides_btn.setChecked(bool(enabled))
            view.guides_btn.blockSignals(False)
        if enabled:
            self._refresh_pdf_guides_data()

    def _on_guide_flag_changed(self, _key, _on):
        for view in self._active_pdf_widgets():
            view.surface.update()

    def set_pdf_guide_visible(self, key, on):
        if hasattr(self, "_guides_panel") and shiboken6.isValid(self._guides_panel):
            self._guides_panel.set_guide(key, on)
            for view in self._active_pdf_widgets():
                view.surface.update()

    def pdf_diagnostics(self):
        res = self._pdf_ctrl.last_result if hasattr(self, "_pdf_ctrl") else None
        if res is None:
            return []
        return [d if isinstance(d, PdfDiagnostic) else PdfDiagnostic.from_dict(d) for d in (res.diagnostics or ())]

    def _refresh_pdf_guides_data(self):
        if not hasattr(self, "_guides_panel") or not shiboken6.isValid(self._guides_panel):
            return
        res = self._pdf_ctrl.last_result
        diags = res.diagnostics if res is not None else []
        self._pdf_ctrl.selected_diag = 0 if diags else -1
        self._guides_panel.set_diagnostics(diags)
        for view in self._active_pdf_widgets():
            view.surface.guide_drawer = self._draw_pdf_guides_layer if self._pdf_ctrl.guides_enabled else None
            view.surface.update()

    def goto_pdf_diagnostic(self, index):
        diags = self.pdf_diagnostics()
        if not (0 <= index < len(diags)):
            return None
        self._pdf_ctrl.selected_diag = index
        d = diags[index]
        for view in self._active_pdf_widgets():
            view.goto_page(d.page, y_pt=d.rect[1])
            view.surface.update()
        return d

    def step_pdf_diagnostic(self, delta):
        diags = self.pdf_diagnostics()
        if not diags:
            return None
        cur = self._guides_panel.diag_list.currentRow()
        nxt = (cur + delta) % len(diags)
        self._guides_panel.diag_list.setCurrentRow(nxt)
        return self.goto_pdf_diagnostic(nxt)

    def jump_to_pdf_diagnostic_block(self, index):
        """Salta al bloque editable del editor correspondiente a la incidencia index."""
        diags = self.pdf_diagnostics()
        if not (0 <= index < len(diags)):
            return False
        d = diags[index]
        if d.section is not None and d.section != self.current:
            if not self._safe_open_section(d.section):
                return False
        if d.sheet_block is not None:
            blk = self.sheet.document().findBlockByNumber(d.sheet_block)
            if blk.isValid():
                from PySide6.QtGui import QTextCursor
                self.sheet.setTextCursor(QTextCursor(blk))
                self.sheet.ensureCursorVisible()
                self.sheet.setFocus()
                return True
        if d.orig_block is not None:
            self.sheet.goto_source(d.orig_block)
            self.sheet.ensureCursorVisible()
            self.sheet.setFocus()
            return True
        return False

    def _open_quality_from_pdf(self):
        self.app.quality()

    def _open_publication_from_pdf(self):
        from lnc.ventana import publication
        publication.review(self.app)

    def _draw_pdf_guides_layer(self, painter, page_info, page_rect_px, scale):
        """Dibuja las guías activas y la incidencia seleccionada sobre la superficie Qt (nunca toca el PDF)."""
        res = self._pdf_ctrl.last_result
        if res is None or not res.guides or page_info.index >= len(res.guides):
            return
        g = res.guides[page_info.index]
        active = self._guides_panel.active_guides() if hasattr(self, "_guides_panel") else set()

        def to_px(rect_pt):
            return QRectF(
                page_rect_px.left() + rect_pt[0] * scale,
                page_rect_px.top() + rect_pt[1] * scale,
                max(1.0, (rect_pt[2] - rect_pt[0]) * scale),
                max(1.0, (rect_pt[3] - rect_pt[1]) * scale),
            )

        tag_font = QFont(painter.font())
        tag_font.setPointSizeF(max(7.0, min(9.5, 7.5 * scale)))
        painter.setFont(tag_font)

        def draw_box(key, rect_pt, fill_alpha=0):
            if key not in active or not rect_pt:
                return
            color_hex, pen_style, tag = GUIDE_STYLE[key]
            color = QColor(color_hex)
            r = to_px(rect_pt)
            if fill_alpha > 0:
                fill = QColor(color)
                fill.setAlpha(fill_alpha)
                painter.fillRect(r, fill)
            painter.setPen(QPen(color, 1.1, pen_style))
            painter.drawRect(r)
            if r.width() > 28 and r.height() > 12:
                painter.drawText(r.adjusted(3, 1, -2, -1), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft, tag)

        # Guías rectangulares con distintivo textual y de trazo
        draw_box("gutter", g.get("gutter"), fill_alpha=24)
        draw_box("safe_area", g.get("safe_area"))
        draw_box("text_box", g.get("text_box"))
        draw_box("header", g.get("header"), fill_alpha=14)
        draw_box("footer", g.get("footer"), fill_alpha=14)
        if g.get("footnotes"):
            draw_box("footnotes", g["footnotes"], fill_alpha=24)
        if "images" in active:
            for im_r in g.get("images", ()):
                draw_box("images", im_r, fill_alpha=18)

        # Márgenes (4 líneas de borde que cruzan la hoja)
        if "margins" in active and g.get("text_box"):
            tb = to_px(g["text_box"])
            color = QColor(GUIDE_STYLE["margins"][0])
            painter.setPen(QPen(color, 1.0, Qt.PenStyle.DotLine))
            painter.drawLine(QPointF(page_rect_px.left(), tb.top()), QPointF(page_rect_px.right(), tb.top()))
            painter.drawLine(QPointF(page_rect_px.left(), tb.bottom()), QPointF(page_rect_px.right(), tb.bottom()))
            painter.drawLine(QPointF(tb.left(), page_rect_px.top()), QPointF(tb.left(), page_rect_px.bottom()))
            painter.drawLine(QPointF(tb.right(), page_rect_px.top()), QPointF(tb.right(), page_rect_px.bottom()))

        # Rejilla de líneas base
        if "baselines" in active and g.get("text_box") and not g.get("is_blank"):
            tb_pt = g["text_box"]
            step = max(6.0, float(g.get("baseline_step") or 14.0))
            y = float(g.get("baseline_y0") or (tb_pt[1] + step))
            color = QColor(GUIDE_STYLE["baselines"][0])
            color.setAlpha(115)
            painter.setPen(QPen(color, 0.8, Qt.PenStyle.DotLine))
            x0_px = page_rect_px.left() + tb_pt[0] * scale
            x1_px = page_rect_px.left() + tb_pt[2] * scale
            while y < tb_pt[3]:
                yp = page_rect_px.top() + y * scale
                painter.drawLine(QPointF(x0_px, yp), QPointF(x1_px, yp))
                y += step

        # Sangría de primera línea
        if "indents" in active and g.get("text_box") and g.get("indent_x") is not None:
            tb_pt = g["text_box"]
            ix = page_rect_px.left() + float(g["indent_x"]) * scale
            color = QColor(GUIDE_STYLE["indents"][0])
            painter.setPen(QPen(color, 1.0, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(ix, page_rect_px.top() + tb_pt[1] * scale),
                             QPointF(ix, page_rect_px.top() + tb_pt[3] * scale))

        # Resaltar incidencias de esta página (icono + trazo + relleno suave)
        diags = self.pdf_diagnostics()
        sel = getattr(self._pdf_ctrl, "selected_diag", -1)
        for i, d in enumerate(diags):
            if d.page != page_info.index:
                continue
            dr = to_px(d.rect)
            col = QColor("#c62828" if d.severity == "error" else "#ef6c00" if d.severity == "warning" else "#1565c0")
            fill = QColor(col)
            fill.setAlpha(52 if i == sel else 24)
            painter.fillRect(dr, fill)
            painter.setPen(QPen(col, 2.2 if i == sel else 1.2, Qt.PenStyle.SolidLine if i == sel else Qt.PenStyle.DashLine))
            painter.drawRect(dr)
            badge = f"{DIAG_ICONS.get(d.severity, '⚠')} {SEVERITY_LABELS.get(d.severity, 'Aviso')}"
            painter.drawText(dr.adjusted(2, -12, 60, 0), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft, badge)
