"""Ajustes de maquetación PDF en vivo (Fase 6) sobre el modelo compartido de LightScriptor.

Separa los controles locales del visor de los cambios editoriales persistentes, permite previsualizar sin mutar el
libro, valida combinaciones geométricas con corrección guiada y garantiza coherencia exacta con la exportación PDF."""

from copy import deepcopy
from pathlib import Path

import shiboken6
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLineEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from lnc.motor import convert
from lnc.motor.typeset import (
    CUSTOM_SIZE,
    FOLIO_LABELS,
    MM_TO_PT,
    MODEL_SIZE,
    ORIENTATIONS,
    PDF_NOTES,
    PDF_SIZES,
    PageGeometry,
    validate_geometry,
)
from lnc.qt.qtk import Dialog, button as _button, filedialog, label as _label, row as _row
from lnc.sesion.fields import FIELD_DEFAULTS, FONT_CHOICES

EDITORIAL_PDF_KEYS = (
    "pdf_size",
    "pdf_orientation",
    "pdf_width_mm",
    "pdf_height_mm",
    "pdf_margin_top_mm",
    "pdf_margin_bottom_mm",
    "pdf_margin_inner_mm",
    "pdf_margin_outer_mm",
    "pdf_binding_mm",
    "pdf_mirror",
    "pdf_line_height",
    "font",
    "font_file",
    "pdf_font_size",
    "whole_words",
    "hyphenate",
    "pdf_headers",
    "pdf_header_even",
    "pdf_header_odd",
    "pdf_footer",
    "pdf_folio",
    "pdf_recto",
    "pdf_notes",
)


def _validate_state_geometry(state, template):
    """Valida la geometría resultante de state + template usando exactamente las mismas reglas que TypesetOptions."""
    size = state.get("pdf_size") or "A5"
    if size not in PDF_SIZES:
        size = "A5"
    ref = convert.clean_template(template).get("reference", {})
    body = ref.get("p", {})
    mirror = bool(state.get("pdf_mirror"))
    headers = bool(state.get("pdf_headers"))
    folio = FOLIO_LABELS.get(state.get("pdf_folio"), "")
    geom = PageGeometry.for_size(
        size, mirror, headers or folio == "top-outer" or "header" in ref or "even_header" in ref,
    )
    w, h = geom.width, geom.height
    if size == CUSTOM_SIZE:
        w = float(state.get("pdf_width_mm") or 0.0) * MM_TO_PT
        h = float(state.get("pdf_height_mm") or 0.0) * MM_TO_PT
    elif "paper_width" in body and "paper_height" in body:
        ow, oh = float(body["paper_width"]), float(body["paper_height"])
        if size == MODEL_SIZE or (abs(ow / w - 1) < 0.025 and abs(oh / h - 1) < 0.025):
            w, h = ow, oh

    top, bottom, inner, outer = geom.margins
    if "left" in body and "right" in body:
        if "header" in ref:
            top = max(top, h * 0.096)
        if "footer" in ref or "folio" in ref:
            bottom = max(bottom, h * 0.095)
        if "top" in body and "bottom" in body:
            top, bottom = body["top"] * h, body["bottom"] * h
        inner, outer = body["left"] * w, body["right"] * w

    if str(state.get("pdf_orientation") or "Vertical").lower().startswith("horiz") and w < h:
        w, h = h, w

    if float(state.get("pdf_margin_top_mm") or 0.0) > 0:
        top = float(state["pdf_margin_top_mm"]) * MM_TO_PT
    if float(state.get("pdf_margin_bottom_mm") or 0.0) > 0:
        bottom = float(state["pdf_margin_bottom_mm"]) * MM_TO_PT
    if float(state.get("pdf_margin_inner_mm") or 0.0) > 0:
        inner = float(state["pdf_margin_inner_mm"]) * MM_TO_PT
    if float(state.get("pdf_margin_outer_mm") or 0.0) > 0:
        outer = float(state["pdf_margin_outer_mm"]) * MM_TO_PT
    bind_pt = max(0.0, float(state.get("pdf_binding_mm") or 0.0)) * MM_TO_PT
    return validate_geometry(w, h, (top, bottom, inner, outer), bind_pt)


def _dspin(low, high, step=0.5, decimals=1, suffix=" mm", special="Automático"):
    box = QDoubleSpinBox()
    box.setRange(low, high)
    box.setSingleStep(step)
    box.setDecimals(decimals)
    if suffix:
        box.setSuffix(suffix)
    if special is not None:
        box.setSpecialValueText(special)
    return box


class PdfLiveOptionsDialog:
    """Diálogo no modal de ajustes de maquetación PDF en vivo acoplado al editor."""

    def __init__(self, editor):
        self.editor = editor
        self.app = editor.app
        self.win = Dialog(editor.win)
        self.win.setWindowTitle("Ajustes de maquetación PDF en vivo")
        self.win.resize(520, 660)
        self._last_fix = {}
        self._loading = False
        self._draft_template = None

        root = QVBoxLayout(self.win)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        intro = _label(
            "Estos son ajustes editoriales del libro: al pulsar «Aplicar al libro» quedan confirmados para la "
            "exportación PDF. El zoom y el modo de vista son solo locales del visor.",
            "muted",
        )
        intro.setWordWrap(True)
        root.addWidget(intro)

        # Indicador explícito de versión confirmada frente a cambios sin aplicar
        self.state_banner = QFrame(objectName="bar")
        self.state_label = _label("", "muted")
        self.state_label.setWordWrap(True)
        self.state_banner.setLayout(_row(self.state_label, 1, margins=(8, 4, 8, 4)))
        root.addWidget(self.state_banner)

        # Validación geométrica con botón de corrección automática
        self.error_banner = QFrame(objectName="bar")
        self.error_label = _label("", "warn")
        self.error_label.setWordWrap(True)
        self.fix_btn = _button("Corregir automáticamente", self._apply_auto_fix)
        self.error_banner.setLayout(_row(self.error_label, 1, self.fix_btn, margins=(8, 4, 8, 4), spacing=6))
        self.error_banner.hide()
        root.addWidget(self.error_banner)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(4, 4, 4, 4)
        body.setSpacing(10)

        # Grupo 1: Papel y márgenes
        paper_grp = QGroupBox("Papel, orientación y márgenes")
        pform = QFormLayout(paper_grp)
        self.size_box = QComboBox()
        self.size_box.setAccessibleName("Tamaño de papel")
        self.orient_box = QComboBox()
        self.orient_box.addItems(list(ORIENTATIONS))
        self.orient_box.setAccessibleName("Orientación de página")
        self.width_spin = _dspin(20.0, 750.0, 1.0, 1, " mm", special=None)
        self.height_spin = _dspin(20.0, 1100.0, 1.0, 1, " mm", special=None)
        self.custom_row = QWidget()
        self.custom_row.setLayout(_row(_label("Ancho:", "muted"), self.width_spin,
                                       _label("Alto:", "muted"), self.height_spin, 1, spacing=6))
        self.m_top = _dspin(0.0, 150.0)
        self.m_bottom = _dspin(0.0, 150.0)
        self.m_inner = _dspin(0.0, 150.0)
        self.m_outer = _dspin(0.0, 150.0)
        self.binding_spin = _dspin(0.0, 60.0, 0.5, 1, " mm", special="Sin extra")
        self.mirror_chk = QCheckBox("Páginas enfrentadas (márgenes espejo para impresión)")

        pform.addRow("Tamaño de papel:", self.size_box)
        pform.addRow("Orientación:", self.orient_box)
        pform.addRow("Medidas personalizadas:", self.custom_row)
        pform.addRow("Margen superior / inferior:", _row(self.m_top, self.m_bottom, 1, spacing=6))
        pform.addRow("Margen interior / exterior:", _row(self.m_inner, self.m_outer, 1, spacing=6))
        pform.addRow("Encuadernación (lomo):", self.binding_spin)
        pform.addRow("", self.mirror_chk)
        body.addWidget(paper_grp)

        # Grupo 2: Tipografía y plantilla
        typo_grp = QGroupBox("Tipografía y plantilla")
        tform = QFormLayout(typo_grp)
        self.font_box = QComboBox()
        self.font_box.setAccessibleName("Fuente principal")
        self.font_pick_btn = _button("Archivo…", self._pick_font_file)
        self.font_pick_btn.setToolTip("Elegir un archivo .ttf u .otf para el texto")
        self.font_size_spin = _dspin(0.0, 24.0, 0.5, 1, " pt", special="Automático")
        self.line_height_spin = _dspin(0.0, 3.0, 0.05, 2, "", special="Según el estilo")
        self.whole_words_chk = QCheckBox("Sin partir palabras al final de línea")
        self.hyphen_chk = QCheckBox("Guionado automático (guiones blandos)")
        self.gallery_box = QComboBox()
        self.gallery_box.addItem("(Plantilla actual del libro)", "")
        for name in convert.GALLERY:
            self.gallery_box.addItem(name, name)
        self.template_btn = _button("Diseñar plantilla / importar modelo…", self._open_template_designer)
        tform.addRow("Fuente:", _row(self.font_box, self.font_pick_btn, 1, spacing=6))
        tform.addRow("Tamaño de letra:", self.font_size_spin)
        tform.addRow("Interlineado:", self.line_height_spin)
        tform.addRow("", self.whole_words_chk)
        tform.addRow("", self.hyphen_chk)
        tform.addRow("Plantilla rápida:", _row(self.gallery_box, self.template_btn, 1, spacing=6))
        body.addWidget(typo_grp)

        # Grupo 3: Cabeceras, pies, numeración, capítulos y notas
        chrome_grp = QGroupBox("Encabezados, pies, numeración y notas")
        cform = QFormLayout(chrome_grp)
        self.headers_chk = QCheckBox("Mostrar cabeceras corrientes")
        self.header_even = QLineEdit()
        self.header_even.setPlaceholderText("{title} (páginas pares)")
        self.header_odd = QLineEdit()
        self.header_odd.setPlaceholderText("{chapter} (páginas impares)")
        self.footer_edit = QLineEdit()
        self.footer_edit.setPlaceholderText("Opcional: admite {title}, {chapter}, {author}, {series}")
        self.folio_box = QComboBox()
        self.folio_box.addItems(list(FOLIO_LABELS))
        self.recto_chk = QCheckBox("Cada capítulo empieza en página impar (recto)")
        self.notes_box = QComboBox()
        self.notes_box.addItems(list(PDF_NOTES))
        cform.addRow("", self.headers_chk)
        cform.addRow("Cabecera par:", self.header_even)
        cform.addRow("Cabecera impar:", self.header_odd)
        cform.addRow("Pie de página:", self.footer_edit)
        cform.addRow("Numeración (folio):", self.folio_box)
        cform.addRow("", self.recto_chk)
        cform.addRow("Posición de notas:", self.notes_box)
        body.addWidget(chrome_grp)

        body.addStretch(1)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        # Acciones inferiores
        self.restore_btn = _button("Restaurar valores", self._on_restore)
        self.undo_btn = _button("Deshacer ajuste", self._on_undo)
        self.apply_btn = _button("Aplicar al libro", self._on_apply, "primary")
        self.cancel_btn = _button("Cancelar", self._on_cancel)
        root.addLayout(_row(self.restore_btn, self.undo_btn, 1, self.apply_btn, self.cancel_btn, spacing=6))

        self._font_file = ""
        self._connect_signals()
        self.load_from_editor()
        self.win.on_reject = self._on_cancel

    def _connect_signals(self):
        for w in (self.size_box, self.orient_box, self.font_box, self.folio_box, self.notes_box):
            w.currentIndexChanged.connect(self._on_changed)
        for w in (self.width_spin, self.height_spin, self.m_top, self.m_bottom,
                  self.m_inner, self.m_outer, self.binding_spin, self.font_size_spin, self.line_height_spin):
            w.valueChanged.connect(self._on_changed)
        for w in (self.mirror_chk, self.whole_words_chk, self.hyphen_chk, self.headers_chk, self.recto_chk):
            w.toggled.connect(self._on_changed)
        for w in (self.header_even, self.header_odd, self.footer_edit):
            w.textChanged.connect(self._on_changed)
        self.gallery_box.currentIndexChanged.connect(self._on_gallery_changed)

    def _fill_dynamic_lists(self, template, current_font):
        with QSignalBlocker(self.size_box):
            self.size_box.clear()
            has_model = convert.has_paper(template)
            for key in PDF_SIZES:
                if key == MODEL_SIZE and not has_model:
                    continue
                self.size_box.addItem(key, key)
        with QSignalBlocker(self.font_box):
            self.font_box.clear()
            choices = [c for c in FONT_CHOICES if c != "Otra…"]
            for c in choices:
                self.font_box.addItem(c)
            if current_font and self.font_box.findText(current_font) < 0:
                self.font_box.addItem(current_font)

    def load_from_editor(self):
        """Sincroniza los controles con el estado efectivo (libro confirmado + overrides temporales si existen)."""
        self._loading = True
        try:
            confirmed = self.editor._confirmed_pdf_editorial_state()
            overrides = self.editor._pdf_ctrl.live_overrides
            eff = {**confirmed, **{k: v for k, v in overrides.items() if k in EDITORIAL_PDF_KEYS}}
            if self.editor._pdf_ctrl.live_size:
                eff["pdf_size"] = self.editor._pdf_ctrl.live_size
            self._draft_template = deepcopy(overrides["template"]) if "template" in overrides else None
            eff_tpl = self._draft_template if self._draft_template is not None else self.app.template
            self._fill_dynamic_lists(eff_tpl, eff.get("font", "Del lector"))

            idx = self.size_box.findData(eff["pdf_size"])
            self.size_box.setCurrentIndex(idx if idx >= 0 else 0)
            self.orient_box.setCurrentText(eff["pdf_orientation"])
            self.width_spin.setValue(float(eff["pdf_width_mm"] or 148.0))
            self.height_spin.setValue(float(eff["pdf_height_mm"] or 210.0))
            self.m_top.setValue(float(eff["pdf_margin_top_mm"] or 0.0))
            self.m_bottom.setValue(float(eff["pdf_margin_bottom_mm"] or 0.0))
            self.m_inner.setValue(float(eff["pdf_margin_inner_mm"] or 0.0))
            self.m_outer.setValue(float(eff["pdf_margin_outer_mm"] or 0.0))
            self.binding_spin.setValue(float(eff["pdf_binding_mm"] or 0.0))
            self.mirror_chk.setChecked(bool(eff["pdf_mirror"]))
            self.font_box.setCurrentText(eff["font"])
            self._font_file = str(eff.get("font_file") or "")
            self.font_size_spin.setValue(float(eff["pdf_font_size"] or 0.0))
            self.line_height_spin.setValue(float(eff["pdf_line_height"] or 0.0))
            self.whole_words_chk.setChecked(bool(eff["whole_words"]))
            self.hyphen_chk.setChecked(bool(eff["hyphenate"]))
            self.headers_chk.setChecked(bool(eff["pdf_headers"]))
            self.header_even.setText(str(eff.get("pdf_header_even") or ""))
            self.header_odd.setText(str(eff.get("pdf_header_odd") or ""))
            self.footer_edit.setText(str(eff.get("pdf_footer") or ""))
            self.folio_box.setCurrentText(eff["pdf_folio"])
            self.recto_chk.setChecked(bool(eff["pdf_recto"]))
            self.notes_box.setCurrentText(eff["pdf_notes"])
            with QSignalBlocker(self.gallery_box):
                self.gallery_box.setCurrentIndex(0)
        finally:
            self._loading = False
        self._sync_ui_state()

    def current_values(self):
        data = {
            "pdf_size": self.size_box.currentData() or self.size_box.currentText() or "A5",
            "pdf_orientation": self.orient_box.currentText() or "Vertical",
            "pdf_width_mm": round(self.width_spin.value(), 1),
            "pdf_height_mm": round(self.height_spin.value(), 1),
            "pdf_margin_top_mm": round(self.m_top.value(), 1),
            "pdf_margin_bottom_mm": round(self.m_bottom.value(), 1),
            "pdf_margin_inner_mm": round(self.m_inner.value(), 1),
            "pdf_margin_outer_mm": round(self.m_outer.value(), 1),
            "pdf_binding_mm": round(self.binding_spin.value(), 1),
            "pdf_mirror": self.mirror_chk.isChecked(),
            "pdf_line_height": round(self.line_height_spin.value(), 2),
            "font": self.font_box.currentText() or "Del lector",
            "font_file": self._font_file,
            "pdf_font_size": round(self.font_size_spin.value(), 1),
            "whole_words": self.whole_words_chk.isChecked(),
            "hyphenate": self.hyphen_chk.isChecked(),
            "pdf_headers": self.headers_chk.isChecked(),
            "pdf_header_even": self.header_even.text().strip(),
            "pdf_header_odd": self.header_odd.text().strip(),
            "pdf_footer": self.footer_edit.text().strip(),
            "pdf_folio": self.folio_box.currentText() or "Automático",
            "pdf_recto": self.recto_chk.isChecked(),
            "pdf_notes": self.notes_box.currentText() or "Como en el EPUB",
        }
        if self._draft_template is not None:
            data["template"] = deepcopy(self._draft_template)
        return data

    def _on_gallery_changed(self):
        if self._loading:
            return
        name = self.gallery_box.currentData()
        if not name or name not in convert.GALLERY:
            self._draft_template = None
        else:
            preset = convert.GALLERY[name]
            self._draft_template = convert.clean_template(preset)
            font = preset.get("font")
            if font and self.font_box.findText(font) >= 0:
                with QSignalBlocker(self.font_box):
                    self.font_box.setCurrentText(font)
        self._on_changed()

    def _pick_font_file(self):
        path = filedialog.askopenfilename(filetypes=[("Fuente", "*.ttf *.otf")], parent=self.win)
        if not path:
            return
        self._font_file = path
        name = Path(path).name
        if self.font_box.findText(name) < 0:
            self.font_box.addItem(name)
        self.font_box.setCurrentText(name)

    def _open_template_designer(self):
        win = self.app.design_template()
        if win is not None and hasattr(win, "win") and shiboken6.isValid(win.win):
            win.win.finished.connect(lambda _: shiboken6.isValid(self.win) and self.load_from_editor())

    def _on_changed(self, *_):
        if self._loading:
            return
        vals = self.current_values()
        ok, msg, fix = self._sync_ui_state(vals)
        if ok:
            self.editor.set_pdf_live_overrides(vals)

    def _sync_ui_state(self, vals=None):
        vals = vals if vals is not None else self.current_values()
        is_custom = vals["pdf_size"] == CUSTOM_SIZE
        self.custom_row.setEnabled(is_custom)
        self.header_even.setEnabled(vals["pdf_headers"])
        self.header_odd.setEnabled(vals["pdf_headers"])

        tpl = vals.get("template", self.app.template)
        ok, msg, fix = _validate_state_geometry(vals, tpl)
        self._last_fix = fix if not ok else {}
        if not ok:
            self.error_label.setText(msg)
            self.fix_btn.setVisible(bool(fix))
            self.error_banner.show()
        else:
            self.error_banner.hide()

        dirty = self.editor._editorial_differs(vals)
        self.apply_btn.setEnabled(ok and dirty)
        self.undo_btn.setEnabled(bool(self.editor._pdf_ctrl.options_undo))
        if dirty:
            self.state_label.setText(
                "Vista previa con cambios sin aplicar: la exportación definitiva seguirá usando el perfil confirmado "
                "hasta pulsar «Aplicar al libro»."
            )
            self.state_label.setObjectName("warn")
        else:
            self.state_label.setText("Perfil confirmado: la vista previa y la exportación PDF coinciden.")
            self.state_label.setObjectName("ok")
        self.state_label.style().unpolish(self.state_label)
        self.state_label.style().polish(self.state_label)
        return ok, msg, fix

    def _apply_auto_fix(self):
        if not self._last_fix:
            return
        self._loading = True
        try:
            mapping = {
                "pdf_width_mm": self.width_spin,
                "pdf_height_mm": self.height_spin,
                "pdf_margin_top_mm": self.m_top,
                "pdf_margin_bottom_mm": self.m_bottom,
                "pdf_margin_inner_mm": self.m_inner,
                "pdf_margin_outer_mm": self.m_outer,
                "pdf_binding_mm": self.binding_spin,
            }
            for key, val in self._last_fix.items():
                if key in mapping:
                    mapping[key].setValue(float(val))
        finally:
            self._loading = False
        self._on_changed()

    def _on_restore(self):
        self._loading = True
        try:
            self._draft_template = None
            self.size_box.setCurrentIndex(max(0, self.size_box.findData(FIELD_DEFAULTS["pdf_size"])))
            self.orient_box.setCurrentText(FIELD_DEFAULTS["pdf_orientation"])
            self.width_spin.setValue(float(FIELD_DEFAULTS["pdf_width_mm"]))
            self.height_spin.setValue(float(FIELD_DEFAULTS["pdf_height_mm"]))
            self.m_top.setValue(0.0)
            self.m_bottom.setValue(0.0)
            self.m_inner.setValue(0.0)
            self.m_outer.setValue(0.0)
            self.binding_spin.setValue(0.0)
            self.mirror_chk.setChecked(bool(FIELD_DEFAULTS["pdf_mirror"]))
            self.font_box.setCurrentText(FIELD_DEFAULTS["font"])
            self._font_file = ""
            self.font_size_spin.setValue(0.0)
            self.line_height_spin.setValue(0.0)
            self.whole_words_chk.setChecked(bool(FIELD_DEFAULTS["whole_words"]))
            self.hyphen_chk.setChecked(bool(FIELD_DEFAULTS["hyphenate"]))
            self.headers_chk.setChecked(bool(FIELD_DEFAULTS["pdf_headers"]))
            self.header_even.clear()
            self.header_odd.clear()
            self.footer_edit.clear()
            self.folio_box.setCurrentText(FIELD_DEFAULTS["pdf_folio"])
            self.recto_chk.setChecked(bool(FIELD_DEFAULTS["pdf_recto"]))
            self.notes_box.setCurrentText(FIELD_DEFAULTS["pdf_notes"])
            with QSignalBlocker(self.gallery_box):
                self.gallery_box.setCurrentIndex(0)
        finally:
            self._loading = False
        self._on_changed()

    def _on_apply(self):
        vals = self.current_values()
        ok, _msg, _fix = self._sync_ui_state(vals)
        if not ok:
            return
        self.editor.set_pdf_live_overrides(vals)
        self.editor.apply_pdf_live_overrides()
        self.load_from_editor()

    def _on_undo(self):
        if self.editor.undo_pdf_layout_change():
            self.load_from_editor()

    def _on_cancel(self):
        self.editor.cancel_pdf_live_overrides()
        self.win.on_reject = None
        self.win.close()


class PdfOptionsMixin:
    """Gestiona los ajustes de maquetación PDF en vivo sin mutar el libro hasta confirmarlos."""

    def _confirmed_pdf_editorial_state(self):
        fields = self.app.fields()
        return {key: fields[key].get() for key in EDITORIAL_PDF_KEYS if key in fields}

    def _editorial_differs(self, candidate):
        confirmed = self._confirmed_pdf_editorial_state()
        for key in EDITORIAL_PDF_KEYS:
            if key in candidate and candidate[key] != confirmed.get(key):
                return True
        if "template" in candidate and convert.clean_template(candidate["template"]) != convert.clean_template(self.app.template):
            return True
        return False

    def has_unapplied_pdf_overrides(self):
        ctrl = getattr(self, "_pdf_ctrl", None)
        if ctrl is None:
            return False
        if ctrl.live_overrides and self._editorial_differs(ctrl.live_overrides):
            return True
        return bool(ctrl.live_size and ctrl.live_size != self._default_pdf_size())

    def validate_pdf_overrides(self, overrides):
        merged = {**self._confirmed_pdf_editorial_state(), **(overrides or {})}
        tpl = merged.get("template", self.app.template)
        return _validate_state_geometry(merged, tpl)

    def set_pdf_live_overrides(self, overrides):
        """Aplica overrides temporales solo a la vista previa en vivo, validando la geometría primero."""
        ok, msg, fix = self.validate_pdf_overrides(overrides)
        if not ok:
            for view in self._active_pdf_widgets():
                view.show_notice(msg)
            return False, msg, fix
        ctrl = self._pdf_ctrl
        cleaned = {k: deepcopy(v) for k, v in (overrides or {}).items()
                   if k in EDITORIAL_PDF_KEYS or k == "template"}
        ctrl.live_overrides = cleaned if self._editorial_differs(cleaned) else {}
        if "pdf_size" in cleaned:
            ctrl.live_size = cleaned["pdf_size"]
        tpl = ctrl.live_overrides.get("template", self.app.template)
        for view in self._active_pdf_widgets():
            view.fill_sizes(has_model=convert.has_paper(tpl), selected=ctrl.live_size or self._default_pdf_size())
        self._sync_unapplied_notice()
        self.schedule_pdf_preview(options_changed=True, immediate=True)
        return True, "", {}

    def apply_pdf_live_overrides(self):
        """Confirma los ajustes en vista previa al libro una sola vez, guardando estado para deshacer."""
        ctrl = self._pdf_ctrl
        pending = dict(ctrl.live_overrides)
        if ctrl.live_size and "pdf_size" not in pending:
            pending["pdf_size"] = ctrl.live_size
        if not self._editorial_differs(pending):
            ctrl.live_overrides = {}
            self._sync_unapplied_notice()
            return False
        ok, msg, _fix = self.validate_pdf_overrides(pending)
        if not ok:
            for view in self._active_pdf_widgets():
                view.show_notice(msg)
            return False

        app = self.app
        before_fields = self._confirmed_pdf_editorial_state()
        before_template = deepcopy(app.template)
        ctrl.options_undo.append((before_fields, before_template))

        # También registrable en Ctrl+Z de la ventana principal sin duplicar la aplicación
        if app.book is not None:
            selected = app.tree.selection()
            app.remember({
                "blocks": app.book.blocks,
                "candidates": app.book.candidates,
                "rows": app.rows(),
                "edits": len(app.edits),
                "item": selected[0] if selected else next(iter(app.tree.get_children()), None),
                "fields": before_fields,
                "template": before_template,
            })

        fields = app.fields()
        if "template" in pending:
            app.template = convert.clean_template(pending["template"])
        # Aplicar font_file antes que font para que el selector encuentre la fuente propia
        if "font_file" in pending:
            fields["font_file"].set(str(pending["font_file"] or ""))
        if "font" in pending:
            font = str(pending["font"] or "Del lector")
            if font not in FONT_CHOICES and fields["font_file"].get():
                app.show_font(font)
            fields["font"].set(font)
            app.font_last = fields["font"].get()
        for key in EDITORIAL_PDF_KEYS:
            if key in ("font", "font_file"):
                continue
            if key in pending and fields[key].get() != pending[key]:
                fields[key].set(pending[key])

        ctrl.live_overrides = {}
        ctrl.live_size = self._default_pdf_size()
        app.save_review()
        app.update_preview()
        self.apply_heading_style()
        self._sync_unapplied_notice()
        for view in self._active_pdf_widgets():
            view.fill_sizes(has_model=convert.has_paper(app.template), selected=ctrl.live_size)
        self.schedule_pdf_preview(options_changed=True, immediate=True)
        return True

    def undo_pdf_layout_change(self):
        """Deshace el último ajuste editorial aplicado desde el panel en vivo."""
        ctrl = self._pdf_ctrl
        if not ctrl.options_undo:
            return False
        before_fields, before_template = ctrl.options_undo.pop()
        app = self.app
        app.template = deepcopy(before_template)
        fields = app.fields()
        if "font_file" in before_fields:
            fields["font_file"].set(before_fields["font_file"])
        for key, value in before_fields.items():
            if key != "font_file" and key in fields and fields[key].get() != value:
                fields[key].set(value)
        app.font_last = fields["font"].get()
        ctrl.live_overrides = {}
        ctrl.live_size = self._default_pdf_size()
        app.save_review()
        app.update_preview()
        self._sync_unapplied_notice()
        for view in self._active_pdf_widgets():
            view.fill_sizes(has_model=convert.has_paper(app.template), selected=ctrl.live_size)
        self.schedule_pdf_preview(options_changed=True, immediate=True)
        return True

    def cancel_pdf_live_overrides(self):
        """Descarta cualquier cambio sin aplicar y devuelve la vista previa al perfil confirmado."""
        ctrl = self._pdf_ctrl
        had = self.has_unapplied_pdf_overrides()
        ctrl.live_overrides = {}
        ctrl.live_size = self._default_pdf_size()
        for view in self._active_pdf_widgets():
            view.fill_sizes(has_model=convert.has_paper(self.app.template), selected=ctrl.live_size)
            view.clear_notice()
        if had:
            self.schedule_pdf_preview(options_changed=True, immediate=True)

    def restore_pdf_layout_defaults(self):
        """Coloca los valores de fábrica de PDF en vista previa (sin confirmar hasta aplicar)."""
        defaults = {key: FIELD_DEFAULTS[key] for key in EDITORIAL_PDF_KEYS if key in FIELD_DEFAULTS}
        defaults["template"] = {}
        return self.set_pdf_live_overrides(defaults)

    def _sync_unapplied_notice(self):
        if self.has_unapplied_pdf_overrides():
            msg = ("Cambios de maquetación sin aplicar: la exportación PDF usará el perfil confirmado "
                   "(pulsa «Opciones… → Aplicar al libro» para confirmarlos).")
            for view in self._active_pdf_widgets():
                view.show_notice(msg)
        else:
            for view in self._active_pdf_widgets():
                if "Cambios de maquetación sin aplicar" in view.notice_label.text():
                    view.clear_notice()

    def show_pdf_options_dialog(self):
        """Abre o eleva el diálogo de ajustes de maquetación PDF en vivo."""
        ctrl = self._pdf_ctrl
        dlg = ctrl.options_dialog
        if dlg is not None and shiboken6.isValid(dlg.win) and dlg.win.isVisible():
            dlg.load_from_editor()
            dlg.win.raise_()
            dlg.win.activateWindow()
            return dlg
        dlg = PdfLiveOptionsDialog(self)
        ctrl.options_dialog = dlg
        dlg.win.show()
        return dlg

    def _close_pdf_options_dialog(self):
        ctrl = getattr(self, "_pdf_ctrl", None)
        if ctrl is None:
            return
        dlg, ctrl.options_dialog = ctrl.options_dialog, None
        if dlg is not None and shiboken6.isValid(dlg.win):
            dlg.win.on_reject = None
            dlg.win.close()
            dlg.win.deleteLater()
