"""Integración de la pestaña «PDF» (PDF de salida en tiempo real) en TextEditor.

Mantiene un único controlador de sesión para capturar instantáneas puras con cambios sin guardar, coordinar el proceso
de composición/renderizado (lnc.sesion.pdf_live), gestionar temporizador de debounce configurable, estados accesibles y
sincronización con el visor."""

import contextlib
import time

import shiboken6
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QVBoxLayout

from lnc.editor import editor
from lnc.motor import convert
from lnc.qt import qtk, theme
from lnc.qt.qtk import Dialog
from lnc.sesion.pdf_live import PdfLiveRenderer
from lnc.sesion.pdf_snapshot import build_live_snapshot
from lnc.util import sidefiles
from lnc.util.sidefiles import images as _images

from .pdf_compare import PdfCompareMixin
from .pdf_guides import PdfGuidesMixin
from .pdf_options import PdfOptionsMixin
from .pdf_sync import PdfSyncMixin
from .print_layout import PrintLayoutMixin
from .pdf_viewer import (
    STATUS_FAILED,
    STATUS_PREPARING,
    STATUS_PROVISIONAL,
    STATUS_UPDATED,
    STATUS_UPDATING,
    PdfPreviewWidget,
)

PDF_DEBOUNCE_DEFAULT_MS = 500
PDF_DEBOUNCE_MIN_MS = 300
PDF_DEBOUNCE_MAX_MS = 800
PDF_POLL_MS = 30


class _PdfLiveController:
    """Estado no escalar de la vista previa PDF por sesión (fuera de vars escalares para paridad de reutilización)."""

    def __init__(self):
        self.renderer = None
        self.last_content_hash = ""
        self.last_options_hash = ""
        self.last_result = None
        self.last_snapshot = None
        self.live_overrides = {}
        self.live_size = ""
        self.options_dialog = None
        self.options_undo = []
        self.pending_dirty = False
        self.pending_options = False
        self.debounce_started_at = 0.0
        self.last_metrics = None
        self.thumb_render_ids = set()
        self.detached_window = None
        self.detached_widget = None
        self.auto_enabled = True
        self.follow_enabled = True
        self.guides_enabled = False
        self.selected_diag = -1
        self.compare_enabled = False
        self.compare_ref_path = ""
        self.compare_manual_links = {}
        self.compare_report = None
        self.compare_linked = True
        self.simultaneous_pane = False
        self.simultaneous_widget = None


class PdfPreviewMixin(PdfSyncMixin, PdfOptionsMixin, PdfGuidesMixin, PdfCompareMixin, PrintLayoutMixin):
    """Pestaña «PDF» del panel lateral: composición fiel del PDF de salida en tiempo real."""

    def _build_pdf_preview(self, side_column):
        """Construye la pestaña «PDF» y sus temporizadores una sola vez en TextEditor._build()."""
        self.pdf_tab = self.side_tabs.addTab("PDF")
        self.side_tabs.setTabData(self.pdf_tab, "pdf")
        self.side_tabs.setTabToolTip(self.pdf_tab, "PDF de salida maquetado con el motor real (actualización en vivo)")
        self.pdf_view = PdfPreviewWidget()
        self.pdf_view.hide()
        side_column.addWidget(self.pdf_view, 1)

        self.pdf_view.size_changed.connect(self._on_pdf_size_changed)
        self.pdf_view.refresh_requested.connect(self.refresh_pdf_now)
        self.pdf_view.follow_toggled.connect(self._on_pdf_follow_toggled)
        self.pdf_view.locate_cursor_requested.connect(lambda: self.sync_editor_to_pdf(force=True))
        self.pdf_view.guides_toggled.connect(self._on_pdf_guides_toggled)
        self.pdf_view.options_requested.connect(self.open_pdf_live_options)
        self.pdf_view.compare_toggled.connect(self._on_pdf_compare_toggled)
        self.pdf_view.detach_requested.connect(self.toggle_pdf_detached_window)
        self.pdf_view.auto_toggled.connect(self._on_pdf_auto_toggled)
        self.pdf_view.render_needed.connect(self._on_pdf_render_needed)
        self.pdf_view.thumb_needed.connect(self._on_pdf_thumb_needed)
        self.pdf_view.pdf_clicked.connect(self._on_pdf_surface_clicked)
        self.pdf_view.pdf_double_clicked.connect(self._on_pdf_surface_double_clicked)

        self._pdf_debounce_timer = QTimer(self.win)
        self._pdf_debounce_timer.setSingleShot(True)
        self._pdf_debounce_timer.timeout.connect(self._run_pdf_compose)

        self._pdf_poll_timer = QTimer(self.win)
        self._pdf_poll_timer.setInterval(PDF_POLL_MS)
        self._pdf_poll_timer.timeout.connect(self._poll_pdf_worker)

        self._pdf_ctrl = _PdfLiveController()
        self._init_pdf_sync()
        self._init_pdf_guides()
        self._init_pdf_compare()

    def _begin_pdf_preview(self):
        """Inicializa el estado de la vista previa PDF al abrir o reutilizar la sesión del editor."""
        self._close_pdf_worker()
        self._pdf_ime_active = False
        self._pdf_syncing = False
        self._pdf_ctrl = _PdfLiveController()
        size = self._default_pdf_size()
        self._pdf_ctrl.live_size = size
        self._pdf_ctrl.auto_enabled = bool(self.option("editor_pdf_auto"))
        self.pdf_view.reset_state(has_model=convert.has_paper(self.app.template), selected_size=size)
        self.pdf_view.auto_btn.blockSignals(True)
        self.pdf_view.auto_btn.setChecked(self._pdf_ctrl.auto_enabled)
        self.pdf_view.auto_btn.blockSignals(False)
        self.pdf_view.set_theme(self.side_dark)

    def _reset_pdf_preview(self):
        """Restaura el widget PDF antes de reutilizar el editor."""
        self._stop_pdf_timers()
        self._close_pdf_options_dialog()
        self._reset_pdf_compare()
        self._reset_pdf_guides()
        self._reset_print_layout()
        self._close_pdf_detached()
        self._close_pdf_worker()
        if hasattr(self, "pdf_view") and shiboken6.isValid(self.pdf_view):
            self.pdf_view.hide()
            self.pdf_view.reset_state(has_model=convert.has_paper(self.app.template),
                                      selected_size=self._default_pdf_size())

    def _close_pdf_preview(self):
        """Detiene temporizadores, ventana acoplada y trabajador PDF al cerrar el editor."""
        self._stop_pdf_timers()
        self._close_pdf_options_dialog()
        self._reset_pdf_compare()
        self._close_pdf_detached()
        self._close_pdf_worker()

    def _stop_pdf_timers(self):
        if hasattr(self, "_pdf_debounce_timer") and shiboken6.isValid(self._pdf_debounce_timer):
            self._pdf_debounce_timer.stop()
        if hasattr(self, "_pdf_poll_timer") and shiboken6.isValid(self._pdf_poll_timer):
            self._pdf_poll_timer.stop()

    def _close_pdf_worker(self):
        ctrl = getattr(self, "_pdf_ctrl", None)
        if ctrl is not None and ctrl.renderer is not None:
            renderer, ctrl.renderer = ctrl.renderer, None
            with contextlib.suppress(Exception):
                renderer.shutdown()

    def _close_pdf_detached(self):
        ctrl = getattr(self, "_pdf_ctrl", None)
        if ctrl is None:
            return
        win, ctrl.detached_window, ctrl.detached_widget = ctrl.detached_window, None, None
        if win is not None and shiboken6.isValid(win):
            with contextlib.suppress(Exception):
                win.close()
                win.deleteLater()

    def _default_pdf_size(self):
        preferred = self.app.pdf_size_var.get() if hasattr(self.app, "pdf_size_var") else "A5"
        if preferred == convert.MODEL_SIZE and not convert.has_paper(self.app.template):
            return "A5"
        return preferred if preferred in convert.PDF_SIZES else "A5"

    def pdf_debounce_ms(self):
        raw = self.option("editor_pdf_debounce")
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = PDF_DEBOUNCE_DEFAULT_MS
        return max(PDF_DEBOUNCE_MIN_MS, min(PDF_DEBOUNCE_MAX_MS, value))

    def pdf_tab_shown(self):
        """¿Está visible la pestaña «PDF», su panel simultáneo, su ventana sincronizada o «Diseño de impresión»?»"""
        in_side = (hasattr(self, "side_tabs") and shiboken6.isValid(self.side_tabs)
                   and self.side_tab_key() == "pdf" and not self.side.isHidden())
        ctrl = getattr(self, "_pdf_ctrl", None)
        detached = bool(ctrl and ctrl.detached_window is not None and shiboken6.isValid(ctrl.detached_window)
                        and ctrl.detached_window.isVisible())
        simul = bool(ctrl and ctrl.simultaneous_pane)
        return in_side or detached or simul or self.print_layout_visible()

    def pdf_side_active(self):
        """¿La pestaña seleccionada actualmente en side_tabs es «PDF»?"""
        return hasattr(self, "side_tabs") and shiboken6.isValid(self.side_tabs) and self.side_tab_key() == "pdf"

    def _active_pdf_widgets(self):
        out = []
        if hasattr(self, "pdf_view") and shiboken6.isValid(self.pdf_view):
            out.append(self.pdf_view)
        ctrl = getattr(self, "_pdf_ctrl", None)
        if (ctrl and ctrl.detached_widget is not None and shiboken6.isValid(ctrl.detached_widget)
                and ctrl.detached_window is not None and ctrl.detached_window.isVisible()):
            out.append(ctrl.detached_widget)
        return out

    def _ensure_pdf_renderer(self):
        ctrl = self._pdf_ctrl
        book_id = f"{id(self.app.book)}:{self.app.pdf or ''}"
        if ctrl.renderer is None or ctrl.renderer.closed:
            ctrl.renderer = PdfLiveRenderer(book_id=book_id)
        else:
            ctrl.renderer.set_book(book_id)
        return ctrl.renderer

    def schedule_pdf_preview(self, *, options_changed=False, immediate=False):
        """Registra que el PDF de salida debe actualizarse; con la pestaña oculta solo marca pendiente."""
        if self.closed or not hasattr(self, "_pdf_ctrl"):
            return
        ctrl = self._pdf_ctrl
        ctrl.pending_dirty = True
        if options_changed:
            ctrl.pending_options = True
        if not self.pdf_tab_shown():
            return
        if not immediate and not ctrl.auto_enabled:
            for view in self._active_pdf_widgets():
                if ctrl.last_result is not None:
                    view.set_status(STATUS_PREPARING, "cambios pendientes (auto desactivado)")
            return
        ctrl.debounce_started_at = time.perf_counter()
        self._pdf_debounce_timer.start(0 if immediate else self.pdf_debounce_ms())

    def refresh_pdf_now(self):
        """Botón «Actualizar»: fuerza la composición inmediata sin esperar al temporizador."""
        if self.closed or not hasattr(self, "_pdf_ctrl"):
            return
        self._pdf_debounce_timer.stop()
        self._pdf_ctrl.pending_dirty = True
        self._pdf_ctrl.debounce_started_at = 0.0
        self._run_pdf_compose(force=True)

    def _activate_pdf_tab(self):
        """Llamado desde show_side al abrir la pestaña «PDF»."""
        self.pdf_view.set_theme(self.side_dark)
        ctrl = self._pdf_ctrl
        if ctrl.last_result is None or ctrl.pending_dirty or ctrl.pending_options:
            self.refresh_pdf_now()
        else:
            self.pdf_view.request_visible_pages()
            self._on_sheet_cursor_for_pdf()

    def _collect_editor_delta(self):
        """Recoge los cambios sin guardar de todas las secciones abiertas en el editor sin mutar el libro."""
        edits, titles, kinds, retype = self.changes(include_sections=True)
        heads = []
        # Cabeceras editadas en «Código HTML» (si el código está válido)
        code_err, shells = self.typed_shells()
        if code_err:
            return None, code_err
        for (start, _), shell in shells.items():
            heads.append((start, shell))

        # Mapa de bloque de hoja por sección abierta para la sincronización bidireccional (Fase 4)
        section_sheet_blocks = {}
        for sec, page in self.pages.items():
            if sec[0] < 0:
                continue
            nums = []
            for block_idx, lines in enumerate(self.sheet.all_lines(page["doc"])):
                for _line in lines:
                    nums.append(block_idx)
            section_sheet_blocks[sec] = nums

        sections = [(s[1], s[2]) for s in self.sections if s[1] >= 0]
        return {
            "edits": edits,
            "titles": titles,
            "kinds": kinds,
            "retype": retype,
            "heads": heads,
            "named_styles": self.named_styles(),
            "images_dir": _images(),
            "sections": sections,
            "section_sheet_blocks": section_sheet_blocks,
        }, ""

    def _capture_live_snapshot(self):
        """Construye la LivePdfSnapshot efectiva sin modificar self.app.book ni guardar archivos."""
        # Si «Código HTML» está visible con HTML transitoriamente incompleto, conservar la última vista válida
        if self.code.isVisible() and not self.code.isReadOnly():
            errors = self.validate_code()
            if errors:
                return None, f"HTML incompleto: {errors[0][1]}. Se conserva la última vista válida."
            if self.code_pending():
                # Intentar leer el código actual sin alterar la hoja si falla
                lines, h, f = self.code_parts()
                try:
                    self.code_lines_now(lines[h:f])
                except ValueError as exc:
                    return None, f"HTML incompleto: {exc}. Se conserva la última vista válida."

        delta, delta_err = self._collect_editor_delta()
        if delta_err:
            return None, f"HTML incompleto: {delta_err}. Se conserva la última vista válida."

        app = self.app
        state = {name: var.get() for name, var in app.fields().items()}
        state["replacements"] = list(app.replacements)
        state["alts"] = dict(app.alts)
        state["template"] = app.template
        state["description"] = app.description
        state["cover_choice"] = app.cover_choice
        state["pdf_stem"] = app.pdf.stem if app.pdf else ""
        state["css_overrides"] = app.own_files()
        state["extra_files"] = app.own_extra_files()
        state["book_id"] = f"{id(app.book)}:{app.pdf or ''}"

        size = self._pdf_ctrl.live_size or self._default_pdf_size()
        snapshot = build_live_snapshot(
            app.book,
            app.rows(),
            state,
            editor_delta=delta,
            size=size,
            overrides=self._pdf_ctrl.live_overrides or None,
        )
        return snapshot, ""

    def _run_pdf_compose(self, *, force=False, web_flushed=False):
        if self.closed or not hasattr(self, "_pdf_ctrl"):
            return
        if not self.pdf_tab_shown() and not force:
            return
        # Si el foco sigue en la hoja web, volcarla antes sin bloquear
        if not web_flushed and getattr(self, "web_on", False) and self.web is not None:
            session = self._pdf_ctrl
            self.flush_web(lambda: self._pdf_ctrl is session and self._run_pdf_compose(force=force, web_flushed=True))
            return

        ctrl = self._pdf_ctrl
        debounce_ms = (time.perf_counter() - ctrl.debounce_started_at) * 1000.0 if ctrl.debounce_started_at else 0.0
        ctrl.debounce_started_at = 0.0

        t_cap0 = time.perf_counter()
        snapshot, warning = self._capture_live_snapshot()
        capture_ms = (time.perf_counter() - t_cap0) * 1000.0

        if warning:
            for view in self._active_pdf_widgets():
                view.show_notice(warning)
                if ctrl.last_result is not None:
                    view.set_status(STATUS_PROVISIONAL, "HTML incompleto")
                else:
                    view.set_status(STATUS_FAILED, "HTML incompleto", failed=True)
            return

        content_changed = snapshot.content_hash != ctrl.last_content_hash
        options_changed = snapshot.options_hash != ctrl.last_options_hash
        ctrl.pending_dirty = False
        ctrl.pending_options = False

        if (not force and ctrl.last_result is not None and not ctrl.last_result.provisional
                and not (ctrl.renderer and ctrl.renderer.busy) and not content_changed and not options_changed):
            for view in self._active_pdf_widgets():
                view.clear_notice()
                view.set_status(STATUS_UPDATED, f"{ctrl.last_result.page_count} págs.")
            return

        if self.current and self.current[0] >= 0:
            snapshot.target_section = self.current
        pending = ctrl.last_snapshot
        if (ctrl.renderer and ctrl.renderer.busy and pending is not None
                and pending.content_hash == snapshot.content_hash and pending.options_hash == snapshot.options_hash
                and pending.target_section == snapshot.target_section and pending.origins == snapshot.origins):
            return
        ctrl.last_snapshot = snapshot

        state_label = STATUS_PREPARING if ctrl.last_result is None else STATUS_UPDATING
        for view in self._active_pdf_widgets():
            view.clear_notice()
            view.set_status(state_label)
            view.set_progress(0)

        renderer = self._ensure_pdf_renderer()
        renderer.request_compose(
            snapshot,
            content_changed=content_changed,
            options_changed=options_changed,
            capture_ms=capture_ms,
            debounce_ms=debounce_ms,
        )
        if not self._pdf_poll_timer.isActive():
            self._pdf_poll_timer.start()

    def _poll_pdf_worker(self):
        if self.closed or not hasattr(self, "_pdf_ctrl"):
            self._stop_pdf_timers()
            return
        renderer = self._pdf_ctrl.renderer
        if renderer is None:
            self._pdf_poll_timer.stop()
            return
        events = renderer.poll()
        for kind, payload in events:
            if kind == "log":
                sidefiles.log_error(payload)
            elif kind == "progress":
                for view in self._active_pdf_widgets():
                    view.set_progress(payload)
            elif kind == "composed":
                self._handle_pdf_composed(payload)
            elif kind == "rendered":
                self._handle_pdf_rendered(payload)
            elif kind == "compared":
                self._handle_pdf_compared(payload)
            elif kind == "compare_rendered":
                self._handle_pdf_compare_rendered(payload)

        # Detener el sondeo cuando no quede trabajo pendiente
        ctrl = self._pdf_ctrl
        any_pending = any(bool(v._pending_renders or v._pending_thumbs) for v in self._active_pdf_widgets())
        if hasattr(self, "print_view") and shiboken6.isValid(self.print_view) and self.print_view._pending_renders:
            any_pending = True
        if not renderer.has_pending and not any_pending:
            self._pdf_poll_timer.stop()

    def _handle_pdf_composed(self, result):
        ctrl = self._pdf_ctrl
        if result.error:
            ctrl.pending_dirty = True
            ctrl.last_content_hash = ctrl.last_options_hash = ""
            for view in self._active_pdf_widgets():
                if ctrl.last_result is not None:
                    view.show_notice(f"La vista mostrada está desactualizada: {result.error}")
                else:
                    view.show_notice(result.error)
                view.set_status(STATUS_FAILED, "reintenta", failed=True)
            return

        if not result.provisional and ctrl.last_snapshot is not None:
            ctrl.last_content_hash = ctrl.last_snapshot.content_hash
            ctrl.last_options_hash = ctrl.last_snapshot.options_hash
        ctrl.last_result = result
        ctrl.last_metrics = result.metrics
        ctrl.thumb_render_ids.clear()
        status = STATUS_PROVISIONAL if result.provisional else STATUS_UPDATED
        if result.provisional:
            detail = "capítulo actual (numeración pendiente)"
        else:
            detail = f"{result.page_count} pág." if result.page_count == 1 else f"{result.page_count} págs."
        m = result.metrics
        tip = (f"{m.invalidation_reason}\n"
               f"Recalculadas: {m.pages_recomputed} de {m.pages_total} págs. · "
               f"Total: {m.total_ms:.0f} ms (componer {m.compose_ms:.0f}, maquetar {m.build_ms:.0f}, guardar {m.save_ms:.0f})")
        for view in self._active_pdf_widgets():
            view.set_document(result.revision, result.pages, keep_page=not result.provisional)
            view.set_status(status, detail)
            if not result.provisional and view._pending_renders:
                view.finish_composition()
            view.status_label.setToolTip(tip)
            if result.provisional:
                view.show_notice("Vista provisional del capítulo actual: la numeración definitiva se actualizará al terminar.")
            elif self.has_unapplied_pdf_overrides():
                self._sync_unapplied_notice()
            elif result.warnings:
                view.show_notice(result.warnings[0])
            else:
                view.clear_notice()
        self.update_status()
        self._refresh_pdf_guides_data()
        if ctrl.compare_enabled and not result.provisional:
            self.refresh_pdf_comparison()
        self._sync_print_document(result)
        if self._pdf_ctrl.follow_enabled and not self._pdf_syncing:
            self.later("pdffollow", 60, self.sync_editor_to_pdf)

    def _handle_pdf_rendered(self, result):
        ctrl = self._pdf_ctrl
        is_thumb = result.render_id in ctrl.thumb_render_ids
        for view in self._active_pdf_widgets():
            if is_thumb:
                view.receive_thumb_image(result)
            else:
                view.receive_page_image(result)
        if not is_thumb and hasattr(self, "print_view") and shiboken6.isValid(self.print_view):
            self.print_view.receive_page_image(result)

    def _on_pdf_render_needed(self, page_indices, physical_scale):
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

    def _on_pdf_thumb_needed(self, page_indices, thumb_scale):
        ctrl = self._pdf_ctrl
        if ctrl.renderer is None or not ctrl.renderer.active_rev:
            return
        colors = theme.DARK if self.side_dark else theme.LIGHT
        rid = ctrl.renderer.request_render(
            page_indices, thumb_scale, dark=self.side_dark,
            sheet_hex=colors["sheet"], ink_hex=colors["ink"],
        )
        if rid:
            ctrl.thumb_render_ids.add(rid)
        if not self._pdf_poll_timer.isActive():
            self._pdf_poll_timer.start()

    def _on_pdf_size_changed(self, size):
        if self.closed or not size:
            return
        if size == self._pdf_ctrl.live_size:
            return
        self._pdf_ctrl.live_size = size
        for view in self._active_pdf_widgets():
            view.fill_sizes(has_model=convert.has_paper(self.app.template), selected=size)
        self._sync_unapplied_notice()
        self.schedule_pdf_preview(options_changed=True, immediate=True)

    def _on_pdf_auto_toggled(self, on):
        self._pdf_ctrl.auto_enabled = bool(on)
        self.app.settings["editor_pdf_auto"] = bool(on)
        self.app.save_settings()
        if on and self._pdf_ctrl.pending_dirty:
            self.schedule_pdf_preview(immediate=True)

    def _on_pdf_follow_toggled(self, on):
        self._pdf_ctrl.follow_enabled = bool(on)
        if on:
            self.sync_editor_to_pdf()
        else:
            self._mark_pdf_paragraph()

    def _on_pdf_guides_toggled(self, on):
        self._pdf_ctrl.guides_enabled = bool(on)
        fn = getattr(self, "sync_pdf_guides", None)
        if fn is not None:
            fn(bool(on))

    def _on_pdf_compare_toggled(self, on):
        self._pdf_ctrl.compare_enabled = bool(on)
        fn = getattr(self, "sync_pdf_compare", None)
        if fn is not None:
            fn(bool(on))

    def open_pdf_live_options(self):
        """Abre el diálogo de ajustes de maquetación PDF en vivo."""
        return self.show_pdf_options_dialog()

    def toggle_pdf_detached_window(self):
        """Abre o cierra una segunda ventana sincronizada con la vista PDF (para pantallas anchas)."""
        ctrl = self._pdf_ctrl
        if ctrl.detached_window is not None and shiboken6.isValid(ctrl.detached_window):
            self._close_pdf_detached()
            return
        win = Dialog(self.win)
        win.setWindowTitle("PDF de salida · Vista sincronizada")
        win.resize(620, 760)
        box = QVBoxLayout(win)
        box.setContentsMargins(6, 6, 6, 6)
        widget = PdfPreviewWidget(win)
        widget.fill_sizes(has_model=convert.has_paper(self.app.template), selected=ctrl.live_size or self._default_pdf_size())
        widget.set_theme(self.side_dark)
        widget.surface.guide_drawer = self._draw_pdf_guides_layer if ctrl.guides_enabled else None
        widget.size_changed.connect(self._on_pdf_size_changed)
        widget.refresh_requested.connect(self.refresh_pdf_now)
        widget.follow_toggled.connect(self._on_pdf_follow_toggled)
        widget.locate_cursor_requested.connect(lambda: self.sync_editor_to_pdf(force=True))
        widget.guides_toggled.connect(self._on_pdf_guides_toggled)
        widget.options_requested.connect(self.open_pdf_live_options)
        widget.compare_toggled.connect(self._on_pdf_compare_toggled)
        widget.detach_requested.connect(self.toggle_pdf_detached_window)
        widget.auto_toggled.connect(self._on_pdf_auto_toggled)
        widget.render_needed.connect(self._on_pdf_render_needed)
        widget.thumb_needed.connect(self._on_pdf_thumb_needed)
        widget.pdf_clicked.connect(self._on_pdf_surface_clicked)
        widget.pdf_double_clicked.connect(self._on_pdf_surface_double_clicked)
        box.addWidget(widget)
        ctrl.detached_window = win
        ctrl.detached_widget = widget
        win.finished.connect(lambda _: self._clear_detached_ref(win))
        win.show()
        if ctrl.last_result is not None:
            widget.set_document(ctrl.last_result.revision, ctrl.last_result.pages, keep_page=False)
            widget.set_status(STATUS_UPDATED, f"{ctrl.last_result.page_count} págs.")
        else:
            self.refresh_pdf_now()

        if ctrl.renderer and ctrl.renderer.busy:
            widget.set_status(*self.pdf_view._last_status_pair[:2])
            widget.set_progress(max(0, self.pdf_view.progress.value()))

    def _clear_detached_ref(self, win):
        ctrl = getattr(self, "_pdf_ctrl", None)
        if ctrl and ctrl.detached_window is win:
            ctrl.detached_window = None
            ctrl.detached_widget = None

    def _on_pdf_surface_clicked(self, page_index, x_pt, y_pt, button):
        """Gancho para la sincronización PDF → editor (implementación completa en Fase 4)."""
        fn = getattr(self, "sync_pdf_click_to_editor", None)
        if fn is not None:
            fn(page_index, x_pt, y_pt, button)

    def _on_pdf_surface_double_clicked(self, page_index, x_pt, y_pt):
        fn = getattr(self, "sync_pdf_double_click", None)
        if fn is not None:
            fn(page_index, x_pt, y_pt)

    def sync_pdf_theme(self):
        """Aplica el modo oscuro de las vistas del panel al visor PDF y a Diseño de impresión."""
        for view in self._active_pdf_widgets():
            view.set_theme(self.side_dark)
        if hasattr(self, "print_view") and shiboken6.isValid(self.print_view):
            self.print_view.set_theme(self.side_dark)
