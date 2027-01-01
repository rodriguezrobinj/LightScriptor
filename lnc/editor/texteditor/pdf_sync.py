"""Sincronización bidireccional entre el editor y el visor PDF (Fase 4).

Utiliza el mapa real de composición (LivePageMap) basado en identificadores de bloque de la instantánea y cajas de
caracteres del PDF, evitando ciclos de retroalimentación, respetando selecciones e IME, y manejando objetos con editor
especializado y elementos generados."""

from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QColor, QCursor, QTextCursor
from PySide6.QtWidgets import QMenu

from lnc.editor import editor
from lnc.motor import convert
from lnc.motor.typeset.live_map import LivePageMap
from lnc.qt import qtk
from lnc.qt.theme import MARK_COLORS

from .settings import CONTENTS, COVER


class PdfSyncMixin:
    """Coordina el salto bidireccional cursor del editor ↔ página y coordenada del PDF."""

    def _init_pdf_sync(self):
        self._pdf_ime_active = False
        self._pdf_syncing = False
        qtk.watch(self.sheet, self._watch_pdf_ime)
        self.sheet.cursorPositionChanged.connect(self._on_sheet_cursor_for_pdf)

    def _watch_pdf_ime(self, event):
        if event.type() == QEvent.Type.InputMethod:
            self._pdf_ime_active = bool(event.preeditString())
        elif event.type() == QEvent.Type.FocusOut:
            self._pdf_ime_active = False
        return False

    def _on_sheet_cursor_for_pdf(self):
        if self.closed or self._pdf_syncing or self._pdf_ime_active:
            return
        if not hasattr(self, "_pdf_ctrl") or not self._pdf_ctrl.follow_enabled:
            return
        if not self.pdf_tab_shown():
            return
        self.later("pdffollow", 150, self.sync_editor_to_pdf)

    def _current_live_map(self):
        ctrl = getattr(self, "_pdf_ctrl", None)
        if ctrl is None or ctrl.last_result is None:
            return None
        cached = getattr(ctrl, "live_map_cache", None)
        if cached is not None and cached[0] == ctrl.last_result.revision:
            return cached[1]
        lmap = LivePageMap.from_dict(ctrl.last_result.page_map_data)
        ctrl.live_map_cache = (ctrl.last_result.revision, lmap)
        return lmap

    def _mark_pdf_paragraph(self, hit=None):
        marks = {}
        if hit is not None:
            color = QColor(MARK_COLORS["current"])
            fragments = self._current_live_map().fragments_for_editor(hit.section, hit.sheet_block, hit.orig_block)
            for frag in fragments:
                if frag.block_id != hit.block_id:
                    continue
                for x0, y0, x1, y1 in ([line.rect for line in frag.lines] or [frag.rect]):
                    marks.setdefault(frag.page, []).append((QRectF(x0, y0, x1 - x0, y1 - y0), color, False))
        for view in self._active_pdf_widgets():
            view.set_highlights(marks)

    def _sheet_visible_text(self, block):
        """Texto visible del bloque de la hoja sin caracteres de objeto ni invisibles."""
        return block.text().replace("\ufffc", "").replace(editor.VOID_CHAR, "")

    def _source_text_for_fragment(self, frag):
        """Devuelve el texto visible del bloque en la hoja abierta (o del libro) para alinear caracteres."""
        if frag.section is not None and frag.sheet_block is not None:
            page = self.pages.get(frag.section)
            if page is not None:
                blk = page["doc"].findBlockByNumber(frag.sheet_block)
                if blk.isValid():
                    return self._sheet_visible_text(blk)
        if frag.orig_block is not None and 0 <= frag.orig_block < len(self.app.book.blocks):
            return convert._plain(self.app.book.blocks[frag.orig_block])
        return ""

    def sync_editor_to_pdf(self, force=False):
        """Localiza el cursor y mantiene marcado el párrafo completo, incluso entre páginas."""
        if self.closed or self._pdf_syncing or not hasattr(self, "_pdf_ctrl"):
            return None
        if not force and (not self._pdf_ctrl.follow_enabled or not self.pdf_tab_shown() or self._pdf_ime_active):
            return None
        cursor = self.sheet.textCursor()
        if not force and cursor.hasSelection() and not cursor.block().contains(cursor.anchor()):
            return None
        lmap = self._current_live_map()
        if lmap is None or not self.current:
            return None

        block = editor.row_start(cursor.block())
        orig_k = editor.source_of(block)
        u16_off = max(0, cursor.position() - block.position())
        src_text = self._sheet_visible_text(block)
        hit = lmap.locate_editor(self.current, block.blockNumber(), orig_k, u16_off, src_text)
        self._mark_pdf_paragraph(hit)
        if hit is None:
            return None

        rect_pt = QRectF(hit.rect[0], hit.rect[1], max(6.0, hit.rect[2] - hit.rect[0]),
                         max(8.0, hit.rect[3] - hit.rect[1]))
        for view in self._active_pdf_widgets():
            # Desplazamiento mínimo: solo mover si la página o el rectángulo no están visibles
            need_move = True
            if view.current_page() == hit.page or view.surface.view_mode == "continuous":
                slot = view.surface.slot_for(hit.page)
                if slot is not None:
                    vp = view._viewport_rect_in_surface()
                    target_px = QRectF(
                        slot.left() + rect_pt.x() * view.surface.scale,
                        slot.top() + rect_pt.y() * view.surface.scale,
                        rect_pt.width() * view.surface.scale,
                        rect_pt.height() * view.surface.scale,
                    )
                    if vp.contains(target_px):
                        need_move = False
            if need_move:
                view.goto_page(hit.page, y_pt=rect_pt.top())

        return hit

    def sync_pdf_click_to_editor(self, page_index, x_pt, y_pt, button):
        """PDF → Editor: lleva el foco al bloque/carácter correspondiente o explica elementos generados."""
        if self.closed:
            return None
        lmap = self._current_live_map()
        if lmap is None:
            return None
        hit = lmap.hit_test(page_index, x_pt, y_pt, source_lookup=self._source_text_for_fragment)
        if hit is None:
            return None

        if button == Qt.MouseButton.RightButton:
            self._show_pdf_hit_menu(hit)
            return hit
        if button != Qt.MouseButton.LeftButton:
            return hit

        if hit.kind == "generated":
            self.tell(hit.explanation)
            self.pdf_view.show_notice(hit.explanation)
            return hit

        self._jump_editor_to_hit(hit)
        return hit

    def sync_pdf_double_click(self, page_index, x_pt, y_pt):
        """Doble clic en el PDF: navega al elemento y abre su editor especializado si corresponde."""
        if self.closed:
            return None
        lmap = self._current_live_map()
        if lmap is None:
            return None
        hit = lmap.hit_test(page_index, x_pt, y_pt, source_lookup=self._source_text_for_fragment)
        if hit is None:
            return None
        if hit.kind == "generated":
            self._handle_generated_action(hit)
            return hit
        self._jump_editor_to_hit(hit)
        self._open_hit_property_editor(hit)
        return hit

    def _jump_editor_to_hit(self, hit):
        """Lleva el cursor del editor al bloque/rango de hit respetando cambios sin guardar y sin provocar ciclos."""
        if getattr(self, "web_on", False) and self.web is not None:
            self.flush_web(lambda: (self.web_done(), not self.closed and self._jump_editor_to_hit(hit)))
            return

        self._pdf_syncing = True
        try:
            # 1. Cambiar de capítulo con el flujo oficial si pertenece a otra sección
            if hit.section is not None and hit.section != self.current:
                if hit.section in {s[1:3] for s in self.sections}:
                    self.open_section(*hit.section, hit.orig_block)
            elif hit.section is None and hit.orig_block is not None:
                bounds = next((s[1:3] for s in self.sections if s[1] <= hit.orig_block < s[2]), None)
                if bounds is not None and bounds != self.current:
                    self.open_section(*bounds, hit.orig_block)

            # 2. Localizar el bloque en la hoja actual
            doc = self.sheet.document()
            target_block = None
            if hit.section == self.current and hit.sheet_block is not None:
                blk = doc.findBlockByNumber(hit.sheet_block)
                if blk.isValid():
                    target_block = blk
            if target_block is None and hit.orig_block is not None:
                self.sheet.goto_source(hit.orig_block)
                target_block = self.sheet.textCursor().block()

            if target_block is None or not target_block.isValid():
                return

            cursor = QTextCursor(target_block)
            if hit.kind == "note":
                # Llevar el cursor a la llamada de nota dentro del párrafo si existe
                text = target_block.text()
                pos = text.find("[Nota:")
                if pos < 0:
                    pos = 0
                cursor.setPosition(target_block.position() + min(pos, max(0, target_block.length() - 1)))
                self.tell("Nota al pie seleccionada en su párrafo (doble clic o clic derecho para editarla)")
            elif hit.precision == "char":
                max_off = max(0, target_block.length() - 1)
                off = max(0, min(int(hit.qt_utf16_offset), max_off))
                cursor.setPosition(target_block.position() + off)
            else:
                # Precisión por bloque: no inventar un carácter concreto
                cursor.setPosition(target_block.position())
                if hit.kind in ("p", "heading"):
                    self.tell("Ubicado en el párrafo (precisión por bloque)")

            self.sheet.setTextCursor(cursor)
            self._mark_pdf_paragraph(hit)
            self.sheet.ensureCursorVisible()
            self.sheet.setFocus()
            self.update_status()
        finally:
            self._pdf_syncing = False

    def _handle_generated_action(self, hit):
        if hit.generated_kind == "toc":
            bounds = {s[1:3] for s in self.sections}
            if CONTENTS in bounds:
                self.open_section(*CONTENTS)
            else:
                self.open_pdf_live_options()
        elif hit.generated_kind == "cover":
            bounds = {s[1:3] for s in self.sections}
            if COVER in bounds:
                self.open_section(*COVER)
        elif hit.generated_kind in ("header", "footer", "folio", "blank"):
            self.open_pdf_live_options()

    def _safe_open_section(self, section, block=None):
        """Abre otra sección mediante el flujo oficial sin perder cambios en la actual."""
        sec = tuple(section)
        if sec not in {s[1:3] for s in self.sections}:
            return False
        self.open_section(*sec, block)
        return True

    def _open_hit_property_editor(self, hit):
        if hit.kind == "table":
            self.table_dialog()
        elif hit.kind == "frame":
            self.frame_dialog()
        elif hit.kind == "note":
            self.note_dialog()
        elif hit.kind == "image":
            self.app.images_dialog()

    def _show_pdf_hit_menu(self, hit):
        menu = QMenu(self.pdf_view)
        if hit.kind == "generated":
            info = menu.addAction(hit.explanation)
            info.setEnabled(False)
            menu.addSeparator()
            if hit.generated_kind == "toc":
                menu.addAction("Abrir sección «Contenido»", lambda: self._handle_generated_action(hit))
            elif hit.generated_kind == "cover":
                menu.addAction("Ver «Portada»", lambda: self._handle_generated_action(hit))
            else:
                menu.addAction("Abrir opciones de maquetación PDF…", self.open_pdf_live_options)
        else:
            menu.addAction("Ir al bloque en el editor", lambda: self._jump_editor_to_hit(hit))
            if hit.kind == "table":
                menu.addAction("Editar propiedades de tabla…", lambda: (self._jump_editor_to_hit(hit), self.table_dialog()))
            elif hit.kind == "frame":
                menu.addAction("Editar propiedades de recuadro…", lambda: (self._jump_editor_to_hit(hit), self.frame_dialog()))
            elif hit.kind == "note":
                menu.addAction("Editar nota al pie…", lambda: (self._jump_editor_to_hit(hit), self.note_dialog()))
            elif hit.kind == "image" and hit.orig_block is not None:
                menu.addAction("Abrir ventana de ilustraciones…", lambda: (self._jump_editor_to_hit(hit), self.app.images_dialog()))
        menu.addSeparator()
        menu.addAction("Ir a la posición del cursor en el PDF", lambda: self.sync_editor_to_pdf(force=True))
        menu.popup(QCursor.pos())
