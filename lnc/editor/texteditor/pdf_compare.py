"""Comparación PDF original/referencia frente a PDF de salida y vistas simultáneas (Fase 8).

Integra alineación por contenido (lnc.motor.typeset.compare), modos paralelo, superposición y diferencias en rojo,
desplazamiento vinculado opcional, gestión y corrección manual de enlaces dudosos, soporte de fuentes sin PDF
original y paneles simultáneos Editor + EPUB + PDF en pantallas anchas."""

from pathlib import Path

import shiboken6
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from lnc.motor.typeset.compare import ComparisonReport, describe_reference_source
from lnc.qt.qtk import button as _button, filedialog, label as _label, row as _row

from .pdf_surface import qimage_from_rgb

COMPARE_PARALLEL = "parallel"
COMPARE_OVERLAY = "overlay"
COMPARE_DIFF = "diff"
WIDE_SIMULTANEOUS_PX = 1120

STATUS_BADGE = {
    "verified": ("✓ Verificada", "ok"),
    "dubious": ("? Enlace dudoso", "warn"),
    "inserted": ("+ Página nueva", "muted"),
    "missing": ("− Falta en salida", "warn"),
    "manual": ("✎ Enlace manual", "ok"),
}


class PdfComparePanel(QFrame):
    """Panel acoplable bajo el visor PDF para comparar original/referencia frente al PDF compuesto."""

    mode_changed = Signal(str)
    link_scroll_toggled = Signal(bool)
    pick_reference_requested = Signal()
    manual_pair_requested = Signal(int, object)  # (out_page, orig_page | None | "auto")
    dubious_jump_requested = Signal(int)         # out_page
    full_audit_requested = Signal()
    simultaneous_toggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("bar")
        self.setAccessibleName("Comparación con el original o referencia")
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(4)

        # Fila 1: fuente de referencia + modo + vínculo + vista simultánea
        self.ref_label = _label("Sin PDF de referencia", "muted")
        self.ref_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.pick_ref_btn = _button("Elegir referencia…", self.pick_reference_requested.emit)
        self.pick_ref_btn.setToolTip("Seleccionar un archivo PDF de referencia para comparar")
        self.mode_combo = QComboBox()
        self.mode_combo.setAccessibleName("Modo de comparación visual")
        self.mode_combo.addItem("Paralela", COMPARE_PARALLEL)
        self.mode_combo.addItem("Superposición", COMPARE_OVERLAY)
        self.mode_combo.addItem("Diferencias en rojo", COMPARE_DIFF)
        self.mode_combo.currentIndexChanged.connect(lambda _: self.mode_changed.emit(self.mode_combo.currentData()))

        self.link_chk = QCheckBox("Vincular desplazamiento")
        self.link_chk.setChecked(True)
        self.link_chk.setToolTip("Sincronizar automáticamente la página de referencia con la del PDF de salida")
        self.link_chk.toggled.connect(self.link_scroll_toggled.emit)

        self.simul_btn = _button("Editor + EPUB + PDF", self._toggle_simul)
        self.simul_btn.setCheckable(True)
        self.simul_btn.setToolTip("Mostrar en pantallas anchas el editor, EPUB y PDF simultáneamente")

        self.audit_btn = _button("Informe…", self.full_audit_requested.emit)
        self.audit_btn.setToolTip("Abrir la auditoría visual página a página")

        r1 = _row(self.ref_label, self.pick_ref_btn, self.mode_combo, self.link_chk,
                  self.simul_btn, self.audit_btn, spacing=4)
        r1.setStretchFactor(self.ref_label, 1)
        root.addLayout(r1)

        # Fila 2: estado del emparejamiento actual + corrección manual + lista de enlaces dudosos
        self.pair_status = _label("Esperando comparación…", "muted")
        self.pair_spin = QSpinBox()
        self.pair_spin.setRange(1, 1)
        self.pair_spin.setPrefix("Ref. pág. ")
        self.pair_spin.setAccessibleName("Página de referencia asociada")
        self.pair_apply_btn = _button("Asociar", self._emit_manual_pair)
        self.pair_apply_btn.setToolTip("Asociar manualmente la página actual de salida con la página de referencia elegida")
        self.pair_none_btn = _button("Sin pareja", self._emit_unpair)
        self.pair_none_btn.setToolTip("Marcar esta página como nueva/sin equivalente en la referencia")
        self.pair_auto_btn = _button("Auto", self._emit_auto_pair)
        self.pair_auto_btn.setToolTip("Restaurar el emparejamiento automático por contenido")

        self.dubious_combo = QComboBox()
        self.dubious_combo.setAccessibleName("Enlaces dudosos detectados")
        self.dubious_combo.addItem("Sin enlaces dudosos", -1)
        self.dubious_combo.activated.connect(self._on_dubious_pick)

        root.addLayout(_row(self.pair_status, 1, self.pair_spin, self.pair_apply_btn,
                            self.pair_none_btn, self.pair_auto_btn, self.dubious_combo, spacing=4))

        # Visor de la imagen de referencia / superposición / diferencias
        self.image_scroll = QScrollArea()
        self.image_scroll.setWidgetResizable(True)
        self.image_scroll.setMinimumHeight(170)
        self.image_scroll.setMaximumHeight(300)
        self.image_label = QLabel("Selecciona un PDF de referencia o abre un libro PDF para comparar.")
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setWordWrap(True)
        self.image_scroll.setWidget(self.image_label)
        root.addWidget(self.image_scroll)

        self._current_out_page = 0
        self._orig_count = 0

    def mode(self):
        return self.mode_combo.currentData() or COMPARE_PARALLEL

    def set_mode(self, mode):
        idx = self.mode_combo.findData(mode)
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)

    def _toggle_simul(self):
        self.simultaneous_toggled.emit(self.simul_btn.isChecked())

    def _emit_manual_pair(self):
        if self._orig_count > 0:
            self.manual_pair_requested.emit(self._current_out_page, self.pair_spin.value() - 1)

    def _emit_unpair(self):
        self.manual_pair_requested.emit(self._current_out_page, None)

    def _emit_auto_pair(self):
        self.manual_pair_requested.emit(self._current_out_page, "auto")

    def _on_dubious_pick(self, _idx):
        page = self.dubious_combo.currentData()
        if isinstance(page, int) and page >= 0:
            self.dubious_jump_requested.emit(page)

    def set_reference_info(self, info):
        label = info.get("label") or "Sin PDF de referencia"
        self.ref_label.setText(label)
        name = "warn" if info.get("is_reconstructed") or info.get("kind") == "none" else "ok"
        self.ref_label.setObjectName(name)
        self.ref_label.style().unpolish(self.ref_label)
        self.ref_label.style().polish(self.ref_label)

    def update_report(self, report, out_page):
        self._current_out_page = int(out_page)
        self._orig_count = int(report.orig_count) if report else 0
        self.pair_spin.setRange(1, max(1, self._orig_count))
        self.pair_spin.setEnabled(self._orig_count > 0)
        self.pair_apply_btn.setEnabled(self._orig_count > 0)

        self.dubious_combo.blockSignals(True)
        self.dubious_combo.clear()
        dubious = report.dubious_links if report else []
        if dubious:
            self.dubious_combo.addItem(f"Enlaces dudosos ({len(dubious)})", -1)
            for al in dubious:
                o_txt = f"Ref. {al.orig_page + 1}" if al.orig_page is not None else "sin ref."
                self.dubious_combo.addItem(
                    f"Salida pág. {al.out_page + 1} ↔ {o_txt} ({al.content_score * 100:.0f} %)", al.out_page,
                )
        else:
            self.dubious_combo.addItem("Sin enlaces dudosos", -1)
        self.dubious_combo.blockSignals(False)

        if report is None:
            self.pair_status.setText("Sin comparación activa")
            return

        al = report.pair_for_out(out_page)
        if al is None:
            self.pair_status.setText(f"Salida pág. {out_page + 1} · sin datos")
            return
        badge, obj_name = STATUS_BADGE.get(al.status, (al.status, "muted"))
        if al.orig_page is not None:
            self.pair_spin.blockSignals(True)
            self.pair_spin.setValue(al.orig_page + 1)
            self.pair_spin.blockSignals(False)
            extra = f"Ref. pág. {al.orig_page + 1} · contenido {al.content_score * 100:.0f} %"
        else:
            extra = "Sin página equivalente en la referencia"
        miss_txt = (f" · {len(report.missing_orig_pages)} pág. faltante(s)"
                    if report.missing_orig_pages else " · sin pérdidas detectadas")
        self.pair_status.setText(f"{badge} · Salida {out_page + 1} ↔ {extra}{miss_txt}")
        self.pair_status.setObjectName(obj_name)
        self.pair_status.style().unpolish(self.pair_status)
        self.pair_status.style().polish(self.pair_status)

    def set_preview_image(self, width, height, rgb_bytes, visual_sim=None, caption=""):
        img = qimage_from_rgb(width, height, rgb_bytes, dpr=1.0)
        if img.isNull():
            self.image_label.setText(caption or "No se pudo dibujar la comparación.")
            return
        pix = QPixmap.fromImage(img)
        target_h = max(160, self.image_scroll.viewport().height() - 8)
        scaled = pix.scaledToHeight(target_h, Qt.TransformationMode.SmoothTransformation)
        self.image_label.setPixmap(scaled)
        if visual_sim is not None:
            self.image_label.setToolTip(f"Similitud visual por tinta: {visual_sim:.1f} %")


class PdfCompareMixin:
    """Gestiona la comparación con original/referencia y los paneles simultáneos Editor + EPUB + PDF."""

    def _init_pdf_compare(self):
        self._compare_panel = PdfComparePanel(self.pdf_view)
        self._compare_panel.hide()
        self.pdf_view.extra_slot.addWidget(self._compare_panel)
        self._compare_panel.mode_changed.connect(self._on_compare_mode_changed)
        self._compare_panel.link_scroll_toggled.connect(self._on_compare_link_toggled)
        self._compare_panel.pick_reference_requested.connect(self.choose_pdf_reference)
        self._compare_panel.manual_pair_requested.connect(self.set_pdf_manual_link)
        self._compare_panel.dubious_jump_requested.connect(lambda p: self.pdf_view.goto_page(p))
        self._compare_panel.full_audit_requested.connect(self._open_full_fidelity_audit)
        self._compare_panel.simultaneous_toggled.connect(self.set_simultaneous_pdf_pane)
        self.pdf_view.page_changed.connect(self._on_pdf_page_changed_for_compare)

    def _reset_pdf_compare(self):
        self.set_simultaneous_pdf_pane(False)
        if hasattr(self, "_compare_panel") and shiboken6.isValid(self._compare_panel):
            p = self._compare_panel
            p.hide()
            p.mode_combo.blockSignals(True)
            p.mode_combo.setCurrentIndex(0)
            p.mode_combo.blockSignals(False)
            p.link_chk.blockSignals(True)
            p.link_chk.setChecked(True)
            p.link_chk.blockSignals(False)
            p.simul_btn.blockSignals(True)
            p.simul_btn.setChecked(False)
            p.simul_btn.blockSignals(False)
            p.pair_spin.blockSignals(True)
            p.pair_spin.setRange(1, 1)
            p.pair_spin.setValue(1)
            p.pair_spin.blockSignals(False)
            p.dubious_combo.blockSignals(True)
            p.dubious_combo.clear()
            p.dubious_combo.addItem("Sin enlaces dudosos", -1)
            p.dubious_combo.blockSignals(False)
            p.ref_label.setText("Sin PDF de referencia")
            p.pair_status.setText("Esperando comparación…")
            p.image_label.clear()
            p.image_label.setText("Selecciona un PDF de referencia o abre un libro PDF para comparar.")

    def pdf_reference_info(self):
        """Describe la referencia activa (PDF original, PDF elegido por el usuario o vista reconstruida)."""
        ctrl = self._pdf_ctrl
        src = str(self.app.pdf) if self.app.pdf else ""
        # Si hay una vista reconstruida (Word/texto -> EPUB temporal), señalarla explícitamente como reconstruida
        reconstructed = ""
        if self.app.pdf_doc is not None and src and not src.lower().endswith(".pdf"):
            name = getattr(self.app.pdf_doc, "name", "")
            if name and Path(name).is_file() and name.lower().endswith(".pdf"):
                reconstructed = name
        return describe_reference_source(src, ctrl.compare_ref_path, reconstructed)

    def sync_pdf_compare(self, enabled):
        """Activa o desactiva el panel de comparación con el original/referencia."""
        ctrl = self._pdf_ctrl
        ctrl.compare_enabled = bool(enabled)
        if hasattr(self, "_compare_panel") and shiboken6.isValid(self._compare_panel):
            self._compare_panel.setVisible(bool(enabled))
        for view in self._active_pdf_widgets():
            view.compare_btn.blockSignals(True)
            view.compare_btn.setChecked(bool(enabled))
            view.compare_btn.blockSignals(False)
        if enabled:
            self.refresh_pdf_comparison()

    def choose_pdf_reference(self, path=None):
        """Permite elegir un PDF de referencia (especialmente útil para EPUB, Word, TXT o Markdown)."""
        if path is None:
            initial = str(self.app.pdf.parent) if self.app.pdf else ""
            path = filedialog.askopenfilename(
                filetypes=[("PDF", "*.pdf")],
                initialdir=initial,
                title="Elegir PDF de referencia para comparar",
                parent=self.win,
            )
        if not path or not Path(path).is_file():
            return False
        self._pdf_ctrl.compare_ref_path = str(path)
        self._pdf_ctrl.compare_manual_links.clear()
        self.refresh_pdf_comparison()
        return True

    def set_pdf_manual_link(self, out_page, orig_page):
        """Corrige manualmente la correspondencia de out_page (int, None para sin pareja, o 'auto')."""
        ctrl = self._pdf_ctrl
        if orig_page == "auto":
            ctrl.compare_manual_links.pop(int(out_page), None)
        else:
            ctrl.compare_manual_links[int(out_page)] = None if orig_page is None else int(orig_page)
        self.refresh_pdf_comparison()

    def refresh_pdf_comparison(self):
        """Solicita al proceso de trabajo alinear por contenido la referencia frente al PDF compuesto."""
        if not hasattr(self, "_pdf_ctrl") or not self._pdf_ctrl.compare_enabled:
            return
        ctrl = self._pdf_ctrl
        info = self.pdf_reference_info()
        if hasattr(self, "_compare_panel") and shiboken6.isValid(self._compare_panel):
            self._compare_panel.set_reference_info(info)
        if not info["path"] or ctrl.last_result is None or not ctrl.last_result.pdf_path:
            ctrl.compare_report = None
            if hasattr(self, "_compare_panel") and shiboken6.isValid(self._compare_panel):
                self._compare_panel.image_label.setText(info["label"])
                self._compare_panel.update_report(None, self.pdf_view.current_page())
            return
        renderer = self._ensure_pdf_renderer()
        renderer.request_compare(
            info["path"],
            ctrl.last_result.pdf_path,
            manual_links=dict(ctrl.compare_manual_links),
            is_reconstructed=info["is_reconstructed"],
            reference_label=info["label"],
        )
        if not self._pdf_poll_timer.isActive():
            self._pdf_poll_timer.start()

    def _handle_pdf_compared(self, result):
        ctrl = self._pdf_ctrl
        if result.error:
            if hasattr(self, "_compare_panel") and shiboken6.isValid(self._compare_panel):
                self._compare_panel.image_label.setText(f"No se pudo comparar: {result.error}")
            return
        report = ComparisonReport.from_dict(result.report_data)
        ctrl.compare_report = report
        if hasattr(self, "_compare_panel") and shiboken6.isValid(self._compare_panel):
            cur = self.pdf_view.current_page()
            self._compare_panel.update_report(report, cur)
            self._request_compare_render(cur)

    def _handle_pdf_compare_rendered(self, result):
        if result.error:
            return
        if hasattr(self, "_compare_panel") and shiboken6.isValid(self._compare_panel):
            self._compare_panel.set_preview_image(
                result.width, result.height, result.rgb_bytes, result.visual_similarity,
            )

    def _request_compare_render(self, out_page):
        ctrl = self._pdf_ctrl
        report = ctrl.compare_report
        if report is None or not report.orig_path or not report.out_path or ctrl.renderer is None:
            return
        al = report.pair_for_out(out_page)
        orig_page = al.orig_page if al is not None else None
        mode = self._compare_panel.mode() if hasattr(self, "_compare_panel") else COMPARE_PARALLEL
        render_mode = "orig" if mode == COMPARE_PARALLEL else mode
        if orig_page is None and render_mode == "orig":
            self._compare_panel.image_label.setText(
                f"Página {out_page + 1} añadida en la salida (sin página equivalente en la referencia)."
            )
            return
        ctrl.renderer.request_compare_render(
            report.orig_path, report.out_path, orig_page, out_page, mode=render_mode, width=520,
        )
        if not self._pdf_poll_timer.isActive():
            self._pdf_poll_timer.start()

    def _on_compare_mode_changed(self, _mode):
        self._request_compare_render(self.pdf_view.current_page())

    def _on_compare_link_toggled(self, on):
        self._pdf_ctrl.compare_linked = bool(on)
        if on:
            self._on_pdf_page_changed_for_compare(self.pdf_view.current_page())

    def _on_pdf_page_changed_for_compare(self, page_idx):
        ctrl = getattr(self, "_pdf_ctrl", None)
        if ctrl is None or not ctrl.compare_enabled or not ctrl.compare_linked:
            return
        if ctrl.compare_report is not None and hasattr(self, "_compare_panel") and shiboken6.isValid(self._compare_panel):
            self._compare_panel.update_report(ctrl.compare_report, page_idx)
            self._request_compare_render(page_idx)

    def _open_full_fidelity_audit(self):
        ctrl = self._pdf_ctrl
        if ctrl.last_result and ctrl.last_result.pdf_path:
            from lnc.ventana import fidelity
            fidelity.choose(self.app, result=ctrl.last_result.pdf_path)

    def set_simultaneous_pdf_pane(self, enabled, *, force=False):
        """Muestra Editor + EPUB + PDF en paneles ajustables simultáneos en pantallas anchas."""
        ctrl = getattr(self, "_pdf_ctrl", None)
        if ctrl is None or not hasattr(self, "split") or not shiboken6.isValid(self.split):
            return False
        want = bool(enabled)
        if want and not force and self.win.width() < WIDE_SIMULTANEOUS_PX:
            # En pantallas pequeñas conservar navegación por pestañas y sugerir ventana sincronizada
            self.pdf_view.show_notice(
                "La ventana es estrecha para tres paneles simultáneos: se mantiene la navegación por pestañas "
                "(o usa ↗ para abrir una segunda ventana sincronizada)."
            )
            if hasattr(self, "_compare_panel") and shiboken6.isValid(self._compare_panel):
                self._compare_panel.simul_btn.blockSignals(True)
                self._compare_panel.simul_btn.setChecked(False)
                self._compare_panel.simul_btn.blockSignals(False)
            return False

        if want == ctrl.simultaneous_pane:
            return True

        if want:
            pane = QWidget()
            pane.setMinimumWidth(260)
            lay = QVBoxLayout(pane)
            lay.setContentsMargins(4, 6, 4, 4)
            lay.setSpacing(2)
            head_lbl = _label("PDF de salida (simultáneo)", "muted")
            close_btn = _button("Volver a pestaña", lambda: self.set_simultaneous_pdf_pane(False))
            lay.addLayout(_row(head_lbl, 1, close_btn))
            self.pdf_view.setParent(pane)
            lay.addWidget(self.pdf_view, 1)
            self.split.addWidget(pane)
            self.split.setStretchFactor(self.split.count() - 1, 1)
            pane.show()
            self.pdf_view.show()
            sizes = self.split.sizes()
            if len(sizes) >= 5 and sizes[-1] < 240:
                sizes[-1] = max(280, sum(sizes[2:]) // 3)
                self.split.setSizes(sizes)
            ctrl.simultaneous_widget = pane
            ctrl.simultaneous_pane = True
            # Mostrar EPUB (u Original si no hay WebEngine) en el panel intermedio
            epub_idx = self.side_tab_index("epub")
            orig_idx = self.side_tab_index("original")
            if self.side_tab_key() == "pdf":
                target = epub_idx if epub_idx is not None else orig_idx
                if target is not None:
                    self.side_tabs.setCurrentIndex(target)
            if self.side.isHidden():
                self.side.show()
            if ctrl.last_result is None or ctrl.pending_dirty:
                self.refresh_pdf_now()
            else:
                self.pdf_view.request_visible_pages()
            return True

        # Restaurar pdf_view al contenedor lateral original
        pane, ctrl.simultaneous_widget = ctrl.simultaneous_widget, None
        ctrl.simultaneous_pane = False
        side_lay = self.side.layout()
        if side_lay is not None and hasattr(self, "pdf_view") and shiboken6.isValid(self.pdf_view):
            self.pdf_view.setParent(self.side)
            insert_at = max(1, side_lay.count() - 1)
            side_lay.insertWidget(insert_at, self.pdf_view, 1)
            self.pdf_view.setVisible(self.side_tab_key() == "pdf")
        if pane is not None and shiboken6.isValid(pane):
            pane.hide()
            pane.setParent(None)
            pane.deleteLater()
        if hasattr(self, "_compare_panel") and shiboken6.isValid(self._compare_panel):
            self._compare_panel.simul_btn.blockSignals(True)
            self._compare_panel.simul_btn.setChecked(False)
            self._compare_panel.simul_btn.blockSignals(False)
        return True
