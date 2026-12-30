"""Vistas laterales del PDF y del EPUB."""

import contextlib
import copy
import io
import re
import time
import traceback
import zipfile
from pathlib import Path

import shiboken6
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeySequence, QPalette, QShortcut, QTextCursor
from PySide6.QtWidgets import QApplication, QHBoxLayout, QSlider, QWidget

from lnc.motor import convert
from lnc.editor import editor
from lnc.motor import faithful
from lnc.qt import qtk
from lnc.util import sidefiles
from lnc.qt import theme
from lnc.qt.qtk import button as _button, label as _label, row as _row
from lnc.ventana.pages import is_flow as _is_flow
from lnc.qt.theme import MARK_COLORS

from .epub_device import EPUB_PAGED
from .settings import CONTENTS, COVER, WEB_TAB
from .web import websheet_text_file


def _zoom_bar(target, low, high, step, value, on_change, width=140, min_width=None):
    """Control común de zoom «− [deslizador] + N %» para la hoja y el panel derecho del editor."""
    box = QWidget()
    slider = QSlider(Qt.Orientation.Horizontal)
    slider.setMinimumWidth(width if min_width is None else min_width)
    slider.setMaximumWidth(width)
    slider.setRange(low, high)
    slider.setSingleStep(step)
    slider.setPageStep(step)
    slider.setValue(value)
    slider.setToolTip(f"Zoom {target}")
    out_btn = _button("−", lambda: slider.setValue(slider.value() - step))
    in_btn = _button("+", lambda: slider.setValue(slider.value() + step))
    out_btn.setToolTip(f"Reducir zoom {target}")
    in_btn.setToolTip(f"Aumentar zoom {target}")
    label = _label(f"{slider.value()} %", "muted")
    # Del ancho de «300 %»: al pasar de 100 % a 90 % la barra no cambia de ancho ni mueve los botones
    label.setMinimumWidth(label.fontMetrics().horizontalAdvance("300 %") + 4)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    slider.valueChanged.connect(on_change)
    box.setLayout(_row(out_btn, slider, in_btn, label, spacing=theme.SPACE["gap"]))
    box.out_btn, box.slider, box.in_btn, box.label = out_btn, slider, in_btn, label
    return box


class SidePanelMixin:
    """Dibuja el original y la vista del EPUB."""

    @staticmethod
    def _web_layout(box):
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)

    def _build_epub_view(self):
        from lnc.editor import webview
        view = self.side_web = webview.EpubView(self.epub_stage)
        view.paginated = self.app.settings.get("editor_flow") == EPUB_PAGED  # también al reabrir el editor guardado
        row = self.epub_box.layout()
        row.addWidget(self.epub_stage, 1)  # centrada a proporción del lector, o entera en «Libre»
        row.addWidget(view.bar)
        view.moved.connect(lambda: self.reader_shown() and self.show_web_page(view))
        view.page().clicked.connect(self.epub_clicked)
        view.page().picked.connect(self.epub_picked)
        view.page().lined.connect(self.epub_line)
        view.customContextMenuRequested.connect(self.original_menu)
        view.paged.connect(lambda _: self.closed or self.reader_paged())
        view.paged.connect(lambda _: self.queue_text_width())
        qtk.watch(view, self.watch_text_width)

    def watch_text_width(self, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Hide):
            self.queue_text_width()
        return False

    def queue_text_width(self):
        self.later("text_width", 40, self.match_text_width)

    def match_text_width(self):
        """En Libre, centra ambas columnas de texto al ancho de la más estrecha."""
        if self.closed:
            return
        sheet = self.sheet
        view = self.web if self.web_tab() else self.side_web if self.web_shown() else None
        margins = sheet.viewportMargins()
        left = right = width = 0
        if (view and view.isVisible() and sheet.isVisible() and view.width() >= 240
                and (view is self.web or self.device_size() is None)):
            available = sheet.viewport().width() + margins.left() + margins.right() - 2 * sheet.document().documentMargin()
            scale = self.text_zoom.value() / 100
            width = int(min(available / scale, view.width() / view.zoomFactor() - 48))
            if width >= 160:
                extra = max(0, round(available - width * scale))
                left, right = extra // 2, extra - extra // 2
            else:
                width = 0
        if (left, right) != (margins.left(), margins.right()):
            sheet.setViewportMargins(left, 0, right, 0)
        if view and view.isVisible():
            view.match_sheet_width(width)

    def reader_paged(self):
        """La página del lector llegó: el recuadro del cursor en ella y lo que se sale del ancho."""
        if self.original_shown():
            self.drawn = None
            self.mark_original()
        else:
            self.mark_epub()
            self.tag_epub()
        self.check_epub_overflows()

    def _build_web_sheet(self):
        from lnc.editor import webview
        view = self.web = webview.WebSheet()
        view.dark = bool(self.app.dark_var.get() or self.app.settings.get("editor_dark", False)) or self.app.dark
        row = self.web_box.layout()
        row.addWidget(view, 1)
        row.addWidget(view.bar)
        view.show()
        # Fija el ancho antes de situar el cursor y de atender clics sobre la hoja recién cargada.
        view.ready.connect(self.match_text_width)
        view.ready.connect(self.web_ready)
        qtk.watch(view, self.watch_text_width)
        view.failed.connect(self.web_failed)
        view.menu_at.connect(self.web_menu)
        view.died.connect(self.web_died)
        if hasattr(view, "changed"):
            view.changed.connect(self.poll_web)
        view.moved.connect(lambda: self.web_tab() and self.show_web_page(view))
        for key, action in (("F7", lambda: self.next_change()), ("F8", lambda: self.next_issue()),
                            ("Alt+F7", lambda: self.next_misspelling()),
                            ("Ctrl+Shift+P", lambda: self.open_palette()),
                            ("Ctrl+F", lambda: self.show_find_bar(False)),
                            ("Ctrl+H", lambda: self.show_find_bar(True)), ("F9", lambda: self.toggle_nav()),
                            # Chromium se quedaba con Esc: el editor no se cerraba (en la hoja pregunta y cierra)
                            ("Escape", lambda: self.win.reject()),
                            # los de la hoja (Sheet.keyPressEvent) que Chromium no tiene
                            ("Ctrl+T", lambda: self.do("toggle_heading")), ("Ctrl+J", lambda: self.do("join_next")),
                            ("Ctrl+D", lambda: self.do("toggle_right")),
                            ("Ctrl+E", lambda: self.do("toggle_center")),
                            ("Shift+F3", lambda: self.do("change_case")),
                            ("Ctrl+Alt+K", lambda: self.show_link_bar()),
                            ("Ctrl+Return", lambda: self.toggle_reviewed()),
                            ("Ctrl+Alt+-", lambda: self.do("insert_symbol", "—")),
                            ("Ctrl+Alt+.", lambda: self.do("insert_symbol", "…")),
                            ("Ctrl+Shift+Space", lambda: self.do("insert_symbol", "\u00a0")),
                            ("Ctrl+Alt+Q", lambda: self.do("wrap", "«", "»")),
                            ("Ctrl+Alt+D", lambda: self.do("wrap", "—", "—")),
                            ("Ctrl+Shift+=", lambda: self.do("toggle_sup")),
                            ("Ctrl+=", lambda: self.do("toggle_sub")),
                            ("Ctrl+Shift+>", lambda: self.do("grow_font", 1)),
                            ("Ctrl+Shift+<", lambda: self.do("grow_font", -1)),
                            ("Ctrl+Shift+C", lambda: self.copy_format_action()),
                            ("Ctrl+Shift+V", lambda: self.paste_format_action())):
            QShortcut(QKeySequence(key), view, action, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)

    @staticmethod
    def _discard_web_view(view):
        """Separa una vista que recibió un capítulo para que sus respuestas no lleguen a otra sesión."""
        view.blockSignals(True)
        view.page().blockSignals(True)
        view.stop()
        for widget in (view.bar, view):
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()

    def page_starts(self):
        """{página del PDF: primer bloque que empieza en ella}, solo de lo que sale en los capítulos."""
        starts = {}
        for _, start, end, _ in self.sections:
            for k in range(start, end):
                starts.setdefault(self.app.book.blocks[k].page, k)
        return starts

    def side_tab_index(self, key):
        """Índice en side_tabs de la pestaña lógica («original», «epub», «web», «pdf», «source_text»), o None."""
        if not hasattr(self, "side_tabs") or not shiboken6.isValid(self.side_tabs):
            return None
        for i in range(self.side_tabs.count()):
            if self.side_tabs.tabData(i) == key:
                return i
        return None

    def side_tab_key(self, index=None):
        """Clave lógica de la pestaña index (o la activa) en side_tabs."""
        if not hasattr(self, "side_tabs") or not shiboken6.isValid(self.side_tabs):
            return ""
        idx = self.side_tabs.currentIndex() if index is None else index
        return str(self.side_tabs.tabData(idx) or "") if 0 <= idx < self.side_tabs.count() else ""

    def _restore_side_tab(self):
        """Selecciona la pestaña inicial del panel lateral según preferencias, sin depender de índices fijos."""
        side = self.option("editor_side")
        by_name = {"Original": "original", "EPUB": "epub", "Hoja web": "web", "PDF": "pdf",
                   "Texto original": "source_text"}
        wanted = by_name.get(side)
        if wanted is None:
            if self.app.settings.get("editor_pdf", False):
                wanted = "pdf"
            elif self.web is not None and self.app.settings.get("editor_web", False):
                wanted = "web"
            elif self.text_tab is not None and self.app.settings.get("editor_source_text", False):
                wanted = "source_text"
            else:
                wanted = "original"
        idx = self.side_tab_index(wanted)
        if idx is not None:
            self.side_tabs.setCurrentIndex(idx)

    def show_side(self, index):
        """Pestaña del panel: «Original» (documento de entrada), «EPUB», «Hoja web», «PDF» (PDF de salida) o «Texto original»."""
        key = self.side_tab_key(index)
        web = key == "epub" and self.side_web is not None
        sheet_web = key == "web" and self.web is not None
        pdf_out = key == "pdf"
        self.used_epub |= web
        self.used_web |= sheet_web
        text_src = key == "source_text" and self.text_tab is not None
        flushing = self.web is not None and self.web_on and not sheet_web
        if self.web is not None:
            if flushing:  # lo escrito en la web pasa a la hoja antes de dibujar la pestaña nueva
                if self.leaving is None:
                    self.leaving = []

                def after_leave():
                    self.web_done()
                    waiting, self.leaving = self.leaving or [], None
                    for name, args in waiting:
                        self.do(name, *args)
                    if self.closed:
                        return
                    if self.pdf_side_active():
                        self._activate_pdf_tab()
                    elif self.web_shown():
                        self.draw_web()
                    elif self.text_tab_shown():
                        self.source_drawn = None
                        self.draw_source_text()
                        self.update_status()
                    elif not self.web_tab():
                        self.drawn = None
                        self.draw_source()
                        self.update_status()
                self.flush_web(after_leave)
            self.app.settings["editor_web"] = sheet_web  # la próxima vez, el editor abre con la misma pestaña
            self.app.save_settings()
        if self.app.settings.get("editor_pdf", False) != pdf_out:
            self.app.settings["editor_pdf"] = pdf_out
            self.app.save_settings()
        if self.text_tab is not None and self.app.settings.get("editor_source_text", False) != text_src:
            self.app.settings["editor_source_text"] = text_src
            self.app.save_settings()
        self.sync_side_controls(index)
        if sheet_web:
            self.page_label.setText("")
            self.refresh_web()
        elif flushing:
            return
        elif pdf_out:
            self._activate_pdf_tab()
        elif web:
            self.draw_web()
        elif text_src:
            self.source_drawn = None
            self.draw_source_text()
            self.update_status()
        else:
            self.drawn = None  # el cursor pudo moverse con otra pestaña a la vista: su página de ahora
            self.draw_source()
            self.update_status()

    def sync_side_controls(self, index):
        """Actualiza los controles de la pestaña sin escribir preferencias ni dibujar el capítulo."""
        key = self.side_tab_key(index)
        original = bool(self.original_epub) and self.side_web is not None and key == "original"
        web = original or key == "epub" and self.side_web is not None
        sheet_web = key == "web" and self.web is not None
        pdf_out = key == "pdf"
        text_src = key == "source_text" and self.text_tab is not None
        if self.web is not None:
            self.web_box.setVisible(sheet_web)
        self.scroll.setVisible(not web and not sheet_web and not text_src and not pdf_out)
        if hasattr(self, "pdf_view") and self.pdf_view is not None:
            ctrl = getattr(self, "_pdf_ctrl", None)
            self.pdf_view.setVisible(pdf_out or bool(ctrl and ctrl.simultaneous_pane))
        for w in getattr(self, "side_footer_widgets", ()):
            w.setVisible(not pdf_out)
        if self.source_text_view is not None:
            self.source_text_view.setVisible(text_src)
        if self.side_web is not None:
            self.epub_box.setVisible(web)
            self.device_box.setVisible(web)
            self.side_web.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu if original
                                               else Qt.ContextMenuPolicy.NoContextMenu)
            self.overflow_btn.hide()  # el aviso es de lo que había; lo nuevo se mira al cargar
            self.epub_overflows = 0
        # «Título en imagen» solo guarda su hueco en «Original» para no estrechar el selector de lector en «EPUB»
        policy = self.source_note.sizePolicy()
        retain = not web and not sheet_web and not text_src and not pdf_out
        if policy.retainSizeWhenHidden() != retain:
            policy.setRetainSizeWhenHidden(retain)
            self.source_note.setSizePolicy(policy)
        if not retain:
            self.source_note.hide()
        zoom = (self.web_zoom if sheet_web else self.epub_zoom if web
                else self.source_zoom if text_src else round(self.pdf_zoom * 100))
        self.side_zoom.blockSignals(True)
        self.side_zoom.setValue(zoom)
        self.side_zoom.blockSignals(False)
        self.zoom_label.setText(f"{zoom} %")

    def chapter_epub(self, text, out, stamp=True, original=False):
        """El capítulo de la hoja con el texto text, escrito en out como irá al EPUB y sellado por líneas
        (convert._stamp; sin stamp, en sus archivos como en el libro): (bytes del EPUB, ruta de su archivo de texto,
        {ruta: bytes} que lo sustituye o None). Imágenes, notas y marcas de página, numeradas como en el libro.
        original: con el HTML del EPUB de entrada aunque el libro se rehaga: el que edita «Código HTML»."""
        from lnc.editor import webview
        book, (start, end) = self.app.book, self.current
        draft = copy.copy(book)  # el libro con este capítulo como está en la hoja; el de la ventana no se toca
        draft.blocks, draft.candidates = list(book.blocks), list(book.candidates)
        convert.edit_section(draft, start, end, text, editor.objects.IMAGES, exact=True)
        stop = end + len(draft.blocks) - len(book.blocks)
        # Con un EPUB, también el archivo de sus notas (notas.xhtml): sin él, la vista previa quitaba el enlace de
        # cada llamada y la nota emergente no salía
        rebuilt = self.app.epub_rebuilt() and not original
        here = book.blocks[start].src[0] if book.origin and book.blocks[start].src else ""
        wanted = {faithful._resolve(here, m[1]) for m in re.finditer(r'href="([^"#:]+)#', text)} - {here}
        notes = [b for b in book.blocks if here and b.src and b.src[0] in wanted]
        # solo las hojas de estilo propias: un archivo editado a mano es de otra sección (los nombres cambian aquí)
        styles = {k: v for k, v in self.app.own_files().items() if k.lower().endswith(".css")}
        part = convert.Book(book.title, "", book.cover, draft.blocks[start:stop] + notes, [], origin=book.origin,
                            vertical=book.vertical, css_overrides=styles,
                            extra_files=convert.asset_extra_files(self.app.own_extra_files()),
                            named_styles=book.named_styles)
        first = part.blocks[0] if part.blocks else None
        chapters = [(0, self.app.tree.set(str(start), "title") if self.app.tree.exists(str(start))
                     else convert._plain(first))] if first is not None and first.kind == "heading" else []
        if rebuilt and notes:  # rehecho, cada capítulo es un archivo: las notas en el suyo, no detrás del texto
            chapters.append((stop - start, "Notas"))
        options = self.app.write_options([])
        options.update(shrink=False, size_budget_mb=0, trim=False, epub2=False, credits=False, contents=False, synopsis=False,
                       logo="", kepub=False, preview=True, stamp=stamp, before=draft.blocks[:start],
                       rebuild_epub=rebuilt)
        if original and self.app.epub_rebuilt():  # sin la limpieza tipográfica, que es del libro rehecho
            options.update(style=convert.ORIGINAL, typography=False)
        convert.write_epub(part, chapters, out, **options)
        data = Path(out).read_bytes()
        path, override = webview.section_path(data), None
        # Un capítulo de varios archivos (portadilla de página fija y texto, como en los EPUB de Kadokawa): todos
        # en una página, sobre el de texto, que trae su hoja de estilo
        mine = {b.src[0] for b in part.blocks[:stop - start] if b.src and not rebuilt}
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            _, _, items, order, _ = faithful.package(z)
            spine = [items[i][0] for i in order if "html" in items[i][1] and items[i][0] in mine]
            base = websheet_text_file(part.blocks[:stop - start])
            if len(spine) > 1 and base in spine:
                files = {name: z.read(name) for name in spine}
                path, override = base, {base: webview.merge_files(files, spine, base)}
        return data, path, override

    def draw_web(self, text=None, keep=False):
        """El capítulo de la hoja escrito como irá al EPUB (con lo cambiado y sin guardar) y dibujado por Chromium en
        el tamaño del dispositivo de la ventana, en la página del párrafo del cursor. Con la hoja web, lo escrito en
        ella (text). En «Contenido» dibuja la tabla de contenido del libro. keep: otro lector o desplazamiento, en la
        parte del capítulo que se veía."""
        if self.closed or not self.web_shown() or not self.current:
            return
        if self.current[0] < 0:
            self.draw_web_contents(keep)
            return
        if self.web_on and text is None:
            self.web.call("dump", done=lambda d: self.draw_web(self.web_text(d) or editor.dump(self.sheet.document()),
                                                               keep))
            return
        self.original_drawn = None  # la vista deja de ser la del original
        self.epub_drawn, self.epub_stale = self.sheet.all_lines(), False  # lo escrito después lo pone patch_epub
        text = "\n\n".join(line for lines in self.epub_drawn for line in lines) if text is None else text
        try:
            data, path, override = self.chapter_epub(text, self.web_path)
        except Exception:
            sidefiles.log_error(traceback.format_exc())
            self.page_label.setText("Sin vista del EPUB")
            return
        self.fit_epub_box()
        with contextlib.suppress(KeyError, zipfile.BadZipFile):
            self.note_scripts((override or {}).get(path) or zipfile.ZipFile(io.BytesIO(data)).read(path))
        self.side_web.show_file(data, path, self.device_size(), self.side_dark, override=override, keep=keep)

    def draw_web_contents(self, keep=False):
        """Pestaña EPUB en «Portada» (cover.xhtml) o «Contenido»: dibuja contents.xhtml con los títulos actuales (renombrados incluidos) y las
        opciones de índice del libro (estilo, minutos de lectura y subtítulos)."""
        data = self.contents_epub()
        if data is None:
            self.page_label.setText("Sin vista del índice")
            return
        self.fit_epub_box()
        self.original_drawn = None
        self.epub_drawn, self.epub_stale, self.epub_lines = None, False, None
        self.side_web.show_file(data, self.special_file(), self.device_size(), self.side_dark, keep=keep)
        if self.current == CONTENTS and not self.app.contents_var.get():
            self.page_label.setText("Índice desactivado (vista previa)")

    def special_file(self):
        """Archivo del EPUB de la sección sin capítulo: OEBPS/cover.xhtml en «Portada», contents.xhtml en «Contenido»."""
        return "OEBPS/cover.xhtml" if self.current == COVER else "OEBPS/contents.xhtml"

    def contents_epub(self):
        """EPUB (bytes) con la página «Contenido» (OEBPS/contents.xhtml) como irá al libro, con los títulos de la hoja;
        None si no se pudo escribir. La dibujan las pestañas EPUB y Hoja web, y «Código HTML» enseña su código."""
        book = self.app.book
        renamed = dict(self.renamed)
        renamed.update(self.heading_texts(self.sheet.document()))
        titles = {k: convert._plain(convert.Block("heading", book.blocks[k].page, raw))
                  for k, raw in renamed.items() if raw and 0 <= k < len(book.blocks)}
        # Secciones abiertas en el editor: sus separadores marcados como subtítulo, los de su hoja (en vivo)
        live = {}
        for sec, page in self.pages.items():
            if sec[0] >= 0:
                b, live[sec] = page["doc"].firstBlock(), []
                while b.isValid():
                    if sub_title := b.blockFormat().property(editor.SCENE_TITLE):
                        src = b.blockFormat().property(editor.SOURCE)
                        live[sec].append((src if isinstance(src, int) else None, sub_title))
                    b = b.next()
        part, chapters, options, _ = self.app.contents_preview_data(titles=titles, live=live)
        try:
            convert.write_epub(part, chapters, self.web_path, **options)
            return Path(self.web_path).read_bytes()
        except Exception:
            sidefiles.log_error(traceback.format_exc())
            return None

    def note_scripts(self, page):
        """La vista no ejecuta el JavaScript del libro (seguridad): si el capítulo lo trae, se dice una vez, para que
        nadie crea que el EPUB lo perdió (lo conserva)."""
        told = self.__dict__.setdefault("scripts_told", set())
        if page and re.search(rb"<script\b", page, re.I) and self.current not in told:
            told.add(self.current)
            self.tell("Este capítulo trae JavaScript: la vista previa no lo ejecuta, por seguridad; el EPUB lo conserva")

    def mark_epub(self):
        """Pestaña EPUB: el párrafo del cursor recuadrado como en el panel del original, y a la vista. Se busca por sus
        letras (un párrafo repetido, por su orden); una ilustración, por su número en el capítulo."""
        if not self.web_shown() or not self.current or self.current[0] < 0:
            return
        block = self.sheet.textCursor().block()
        anchor = editor.row_start(block)  # en una tabla (nativa o Word), la línea sellada la lleva la primera celda
        starts = self.line_starts()
        start, count = starts[anchor.blockNumber()] if anchor.blockNumber() < len(starts) else (0, 0)
        line = start if count else -1  # con un PDF/Word, la vista va sellada por líneas (convert._stamp): sin adivinar
        before = [b for b in self.blocks() if b.blockNumber() < anchor.blockNumber()]
        if self.drawn_object(block):  # ilustración o separador dibujado: el n.º tal de las imágenes
            self.side_web.mark("", MARK_COLORS["current"], image=sum(1 for b in before if self.drawn_object(b)),
                               line=line)
            return
        if not block.text().strip() and editor.table_of(block) is None:  # una línea vacía: nada que recuadrar
            self.side_web.mark(None, MARK_COLORS["current"], line=line)
            return
        words, nth = self.epub_key(anchor, before)
        self.side_web.mark(words, MARK_COLORS["current"], nth, line=line)

    def line_starts(self):
        """[(primera línea, cuántas)] de cada párrafo de la hoja en el capítulo que escribe draw_web: edit_section
        hace un bloque de cada línea con texto, y convert._stamp sella su elemento con ese n.º. Con los mismos
        párrafos que cuando se dibujó, los de entonces: la vista es esa hasta que se rehaga."""
        lines = self.sheet.all_lines()
        drawn = self.epub_drawn if self.epub_drawn is not None and len(self.epub_drawn) == len(lines) else lines
        starts, j = [], 0
        for chunk in drawn:
            count = sum(1 for line in chunk for part in line.splitlines() if part.strip())
            starts.append((j, count))
            j += count
        return starts

    def epub_line(self, j):
        """Clic en la línea j de la pestaña EPUB sellada (convert._stamp): la hoja va a su párrafo."""
        if self.original_shown():
            self.pick_original(j)
            return
        if self.web_on:  # lo escrito en la web, antes a la hoja
            self.flush_web(lambda: (self.web_done(), self.epub_line(j)))
            return
        n = next((n for n, (start, count) in enumerate(self.line_starts()) if start <= j < start + count), None)
        block = self.sheet.document().findBlockByNumber(n) if n is not None else None
        if self.current and self.current[0] >= 0 and block is not None and block.isValid():
            self.sheet.setTextCursor(QTextCursor(block))
            self.sheet.ensureCursorVisible()

    @staticmethod
    def epub_letters(block):
        """Solo las letras del párrafo: comillas, rayas, notas «01» y <br/> cambian en el EPUB."""
        return "".join(c for c in editor.NOTE.sub("", block.text()).lower() if c.isalpha())

    def epub_key(self, block, before):
        """(letras, n.º) con que la pestaña EPUB encuentra el párrafo block (webview.FIND_JS): un trozo de sus letras
        y cuántos de los de antes (before) también lo tienen."""
        letters = self.epub_letters
        # un separador escrito («※ ・ ※») no tiene letras: se cuenta entre los párrafos sin ellas
        text = "" if editor.objects_of(block) else letters(block)
        words = text if len(text) <= 40 else text[len(text) // 4:][:30]  # un trozo del medio
        ghost = self.ghost_title()
        nth = sum(1 for b in before if b.text().strip() and not self.drawn_object(b) and b != ghost
                  and (words in letters(b) if words else not letters(b)))
        return words, nth

    def ghost_title(self):
        """Primer párrafo de la hoja si es el título sintético de un EPUB de entrada (el nombre de la sección, que no
        se escribe): la pestaña EPUB no lo tiene y contarlo llevaba «「ま──」» a la siguiente «ま» del capítulo."""
        start = self.current[0] if self.current else -1
        title = self.app.book.blocks[start] if start >= 0 else None
        if title is None or title.kind != "heading" or not title.src or title.src[1] >= 0:
            return None
        first = self.sheet.document().firstBlock()
        return first if self.epub_letters(first) == "".join(c for c in convert._plain(title).lower() if c.isalpha()) \
            else None

    def tag_epub(self):
        """Tras dibujar la pestaña EPUB: cada párrafo suyo con su n.º en la hoja (webview.TAG_JS), y cómo era cada
        párrafo entonces: lo que se escriba luego va al suyo al momento (patch_epub)."""
        if not self.current or self.current[0] < 0:
            return
        blocks = list(self.blocks())
        # como epub_key, con las letras de cada párrafo una sola vez: párrafo a párrafo tardaba segundos
        ghost = self.ghost_title()
        shown = [bool(b.text().strip()) and not self.drawn_object(b) and b != ghost for b in blocks]
        letters = [self.epub_letters(b) if on else "" for b, on in zip(blocks, shown)]
        starts = self.line_starts()
        items = []
        for n, block in enumerate(blocks):
            if not shown[n]:
                continue
            text = "" if editor.objects_of(block) else letters[n]
            words = text if len(text) <= 40 else text[len(text) // 4:][:30]
            nth = sum(1 for k in range(n) if shown[k] and (words in letters[k] if words else not letters[k]))
            items.append([n, words, nth, starts[n][0] if n < len(starts) and starts[n][1] else -1])
        self.side_web.tag(items)
        self.epub_lines = self.epub_drawn or self.sheet.all_lines()
        self.patch_epub()  # lo escrito mientras se dibujaba

    def patch_epub(self):
        """Lo escrito, en su párrafo de la pestaña EPUB al momento (sin rehacer el capítulo, que tarda): cada párrafo
        de la hoja que cambió desde que se dibujó, como irá (reemplazos y tipografía). Con párrafos de más o de menos
        espera a draw_web."""
        if not self.web_shown():
            return
        if self.current and self.current[0] < 0:
            self.later("web", 300, self.draw_web)
            return
        if self.epub_lines is None:
            return
        lines = self.sheet.all_lines()
        if len(lines) != len(self.epub_lines):
            self.epub_stale = True
            return
        view = self.side_web
        typography, rules = self.app.typography_var.get(), convert._rules(self.app.replacements)
        whole, patched = True, False  # todo puesto tal cual irá: no hace falta rehacer el capítulo al parar
        for k, (old, new) in enumerate(zip(self.epub_lines, lines)):
            if old is new or old == new:
                continue
            patched = True
            # una fila de tabla (nativa o Word HTML) es una <table> con sus celdas: parchear su innerHTML rompía la
            # estructura hasta cambiar de pestaña; se rehace con el capítulo al parar de escribir
            if (len(new) != 1 or convert.object_match(new[0]) or convert.object_match((old or [""])[0])
                    or new[0].startswith("<tabla") or (old or [""])[0].startswith("<tabla")
                    or convert.is_raw_table(new[0]) or convert.is_raw_table((old or [""])[0])):
                whole = False
                continue
            prev_line = (old or [""])[0]
            whole = (whole and "[Nota:" not in new[0]
                     and convert.split_prefix(new[0])[0] == convert.split_prefix(prev_line)[0]
                     and ("font-family:" not in new[0].lower() and "font-family:" not in prev_line.lower()
                          or new[0] == prev_line))
            inline = convert._inline(convert.split_prefix(new[0])[1])
            inline = convert._replace(inline, rules) if rules else inline
            view.patch(k, convert._typography(inline) if typography else inline,
                       lambda: view is self.side_web and self.later("web", 300, self.draw_web))
        self.epub_lines = lines
        self.epub_stale = self.epub_stale or not whole  # hasta que draw_web lo rehaga
        if patched and not whole:  # cambio en tabla u objeto: rehacer la vista EPUB pronto sin esperar al cambio de pestaña
            self.later("web", 350, self.draw_web)
        if patched:
            self.later("overflow", 250, self.check_epub_overflows)
        if patched and not self.epub_stale and "web" in self.pending:  # el capítulo rehecho saldría igual: se ahorra (bloqueaba la ventana)
            qtk.cancel(self.pending.pop("web"))

    def drawn_object(self, block):
        """¿El párrafo de la hoja es una ilustración o un separador dibujado (una imagen en el EPUB)?"""
        for name in editor.objects_of(block):
            kind, _, n = name.partition(" ")
            if kind in ("Ilustración", "Imagen") or (kind == "Separador" and not n.isdigit()) or (
                    kind == "Separador" and n.isdigit() and int(n) < len(self.app.book.blocks)
                    and self.app.book.blocks[int(n)].image):
                return True
        return False

    def epub_picked(self, n):
        """Clic en la imagen n.º n de la pestaña EPUB: la hoja va a la ilustración (o separador dibujado) n.º n."""
        if self.original_shown():  # las del libro van selladas (epub_line): esta no está en él
            return
        if self.web_on:
            self.flush_web(lambda: (self.web_done(), self.epub_picked(n)))
            return
        found = [b for b in self.blocks() if self.drawn_object(b)]
        if self.current and self.current[0] >= 0 and found:
            self.sheet.setTextCursor(QTextCursor(found[min(n, len(found) - 1)]))
            self.sheet.ensureCursorVisible()

    def epub_clicked(self, text):
        """Clic en un párrafo de la pestaña EPUB: la hoja va al párrafo con ese texto (el más cercano al cursor, si
        se repite), y con ella el original, la hoja web y el código. La limpieza tipográfica cambia comillas y rayas:
        se compara sin ellas."""
        if self.original_shown():  # los del libro van sellados (epub_line): este no está en él
            return

        def bare(s):
            return re.sub(r"[\W_]+", " ", s).strip().lower()
        def symbols(b):  # un separador escrito, por sus símbolos: «※ ・ ※» no tiene letras
            names = editor.objects_of(b)
            k = int(names[0].split()[-1]) if names and names[0].startswith("Separador ") else -1
            return "".join(convert._plain(self.app.book.blocks[k]).split()) if 0 <= k < len(self.app.book.blocks) \
                else ""
        want, signs = bare(text)[:60], "".join(text.split())
        if not (want or signs) or not self.current or self.current[0] < 0:
            return
        if self.web_on:  # lo escrito en la web, antes a la hoja
            self.flush_web(lambda: (self.web_done(), self.epub_clicked(text)))
            return
        here = self.sheet.textCursor().blockNumber()
        found = [b for b in self.blocks() if want and bare(b.text())[:60] == want]
        if not found and not want:
            found = [b for b in self.blocks() if symbols(b) == signs or "".join(b.text().split()) == signs]
        if not found:
            found = [b for b in self.blocks() if len(want) > 12 and want[:30] in bare(b.text())]
        if found:
            block = min(found, key=lambda b: abs(b.blockNumber() - here))
            self.sheet.setTextCursor(QTextCursor(block))
            self.sheet.ensureCursorVisible()

    def blocks(self):
        b = self.sheet.document().firstBlock()
        while b.isValid():
            yield b
            b = b.next()

    def follow_cursor(self):
        """El párrafo del cursor de la hoja (o del código), en las otras vistas: recuadrado en el EPUB y con la banda
        de la hoja en la hoja web (cuando no se escribe en ella: entonces la pone su propio cursor)."""
        if self.closed:
            return
        self.mark_epub()
        lines, h, f = self.code_parts() if self.code.isVisible() else ([], 0, 0)
        if self.code.isVisible() and "\n".join(lines[h:f]) == self.code_text:  # sin editar: las líneas casan
            block = self.code.document().findBlockByNumber(h + self.code_row(self.web_index(self.sheet.textCursor().block())))
            if block.isValid() and block != self.code.textCursor().block():
                self.code.setTextCursor(QTextCursor(block))
                self.code.centerCursor()
        if self.web_tab() and not self.web_on and self.web.loaded:
            self.web.call("here", self.web_index(self.sheet.textCursor().block()), True, self.here_color(),
                          self.here_cell())
        if self.text_tab_shown():
            self.draw_source_text()

    def here_color(self):
        """La banda del párrafo del cursor de la hoja (Sheet.paintEvent), en CSS."""
        c = QApplication.palette().color(QPalette.ColorRole.Highlight)
        return f"rgba({c.red()},{c.green()},{c.blue()},0.1)"

    def here_cell(self):
        """Número de la celda del cursor en su fila (las unidas cuentan una), para que la banda de la web marque solo
        esa; -1 fuera de una tabla."""
        cursor = self.sheet.textCursor()
        table = editor.table_of(cursor.block())
        if table is None:
            return -1
        cell = table.cellAt(cursor)
        return next((n for n, c in enumerate(editor.row_cells(table, cell.row())) if c == cell), -1)

    def step_page(self, delta):
        """◀ ▶ bajo el PDF: la hoja va al primer párrafo de la página anterior o siguiente (abriendo su capítulo si
        es otro) y el panel la dibuja. Las páginas sin nada del libro se saltan: no hay qué mostrar en la hoja.
        En la pestaña «EPUB», las páginas del capítulo como saldrá."""
        if self.text_tab_shown():
            if self.source_blocks:
                here = self.sheet.textCursor().block().blockNumber()
                order = self.source_blocks if delta > 0 else reversed(self.source_blocks)
                target_num = next((n for n in order if (n > here if delta > 0 else n < here)), None)
                if target_num is not None:
                    block = self.sheet.document().findBlockByNumber(target_num)
                    if block.isValid():
                        self.goto_block(block)
                        self.mark_source_text()
                        self.update_status()
                        return
            self.step_section(delta, at_end=delta < 0)
            return
        if self.reader_shown() or self.web_tab():  # una pantalla más abajo o más arriba, como la barra
            view = self.web if self.web_tab() else self.side_web
            # Recién pasado de capítulo, la barra sigue siendo la del anterior (al final) hasta que Chromium carga el
            # nuevo: con clics rápidos cada uno saltaba otro capítulo. Hasta que llegue (3 s como mucho), se ignoran
            waiting = getattr(self, "turning", None)
            if waiting and waiting[0] is view and waiting[1] == view.loads and time.monotonic() - waiting[2] < 3:
                return
            bar = view.bar
            if bar.value() >= bar.maximum() if delta > 0 else bar.value() <= 0:  # al final: el capítulo de al lado
                before = self.current
                self.step_section(delta, at_end=delta < 0)
                # «Original» no recarga si el capítulo de al lado está en el mismo archivo: no hay nada que esperar
                if self.current != before and not (self.original_shown()
                                                   and self.original_files() == self.original_drawn):
                    self.turning = (view, view.loads, time.monotonic())
            else:
                view.step(delta)
            return
        if self.app.pdf_doc is not None and _is_flow(self.app.book, self.app.pdf_doc):
            # Un EPUB o un Word: sus bloques no saben su página, y con la primera de su archivo ◀ ▶ saltaban de capítulo
            order = [k for _, start, end, _ in self.sections for k in range(start, end)]
            k = self.source_block()
            here, i = self.source_page(k), order.index(k) if k in order else 0
            ahead = order[i + 1:] if delta > 0 else order[i - 1::-1] if i else []
            target = next((j for j in ahead if (self.source_page(j) > here if delta > 0
                                                else self.source_page(j) < here)), None)
            if target is not None and delta < 0:  # al primer párrafo de esa página
                n = order.index(target)
                while n and self.source_page(order[n - 1]) == self.source_page(target):
                    n -= 1
                target = order[n]
            if target is not None:
                self.go_block(target)
            return
        if self.page_by_page():
            self.go_page(self.page + delta)
            return
        here, starts = self.app.book.blocks[self.source_block()].page, self.page_starts()
        pages = [p for p in starts if (p > here if delta > 0 else p < here)]
        if pages:
            self.go_block(starts[min(pages) if delta > 0 else max(pages)])

    def page_by_page(self):
        """◀ ▶ del original van página a página por todo el PDF: portada e índice incluidos, que no son párrafos
        del libro. No con un EPUB o un Word (sus páginas no son las de los bloques) ni sin página a la vista."""
        doc = self.app.pdf_doc
        return (doc is not None and not _is_flow(self.app.book, doc)
                and not self.scroll.isHidden() and bool(self.shown) and self.shown[0] in ("page", "image")
                and 0 <= self.page < doc.page_count)

    def go_page(self, index):
        """El panel a la página index (desde 0) del PDF y la hoja a lo que sale de ella: el primer párrafo que
        empieza allí, «Contenido» en el índice impreso, «Portada» en la de la portada. Una página sin nada del libro
        (en blanco, créditos quitados) se enseña sin mover la hoja."""
        if not 0 <= index < self.app.pdf_doc.page_count:
            return
        starts = self.page_starts()
        toc = {num - 1 for num, _, why in self.app.book.skipped if why == convert.TOC_SKIPPED}
        bounds = {tuple(s[1:3]) for s in self.sections}
        if index + 1 in starts:
            self.go_block(starts[index + 1])
        elif index in toc and CONTENTS in bounds:
            if self.current != CONTENTS:
                self.open_section(*CONTENTS)
        elif index == self.app.cover_page() and COVER in bounds:
            if self.current != COVER:
                self.open_section(*COVER)
        if self.page != index or not self.shown or self.shown[0] != "page":  # la página tal cual, sin recuadro
            self.box, self.more, self.source_edits, self.source_changes = None, None, ([], 0), []
            self.show_page(index)
            self.update_status()

    def go_block(self, k):
        """La hoja al párrafo del bloque k, abriendo su capítulo si es otro, y el panel lo dibuja."""
        bounds = next(s[1:3] for s in self.sections if s[1] <= k < s[2])
        if bounds != self.current and self.web_on:  # la hoja web se vuelve a cargar en ese párrafo (web_ready)
            self.open_section(*bounds, k)
            return
        if bounds != self.current:
            self.open_section(*bounds)
        self.sheet.goto_source(k)
        self.sheet.ensureCursorVisible()
        self.draw_source()  # sin esperar a la pausa del cursor: el clic se ve al momento
        if self.web_on:
            self.web.call("goHome", self.web_index(self.sheet.textCursor().block()))

    def on_panel_event(self, event):
        """Ctrl+rueda amplía la página; al cambiar el tamaño del panel se vuelve a ajustar."""
        if event.type() == QEvent.Type.Wheel and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(25 if event.angleDelta().y() > 0 else -25)
            return True
        if event.type() == QEvent.Type.Resize:
            self.later("panel", 80, self.redraw)
        return False

    def set_side_zoom(self, percent):
        """Aplica el porcentaje del deslizador del panel a la pestaña activa (original, EPUB, hoja web o texto)."""
        self.queue_text_width()
        self.zoom_label.setText(f"{percent} %")
        if self.web_tab():
            self.web_zoom = percent
            self.web.scale = percent / 100
            self.web.fit()
            return
        if self.reader_shown():
            self.epub_zoom = percent
            self.side_web.scale = percent / 100
            self.side_web.fit()
            self.later("overflow", 150, self.check_epub_overflows)
            return
        if self.text_tab_shown():
            self.source_zoom = percent
            self.apply_source_zoom()
            return
        self.pdf_zoom = percent / 100
        self.redraw()

    def zoom(self, delta):
        """−, + y Ctrl+rueda del panel: el zoom de la pestaña a la vista (original, EPUB, hoja web o texto)."""
        now = (self.web_zoom if self.web_tab() else self.epub_zoom if self.reader_shown()
               else self.source_zoom if self.text_tab_shown() else round(self.pdf_zoom * 100))
        target = min(300, max(50, now + delta))
        if self.side_zoom.value() != target:
            self.side_zoom.setValue(target)
        else:
            self.set_side_zoom(target)

    def sync_side_dark(self, on):
        """Aplica el ajuste «Vistas en oscuro» de la ventana principal al panel sin sobreescribir editor_dark."""
        self.dark_box.blockSignals(True)
        self.dark_box.setChecked(on)
        self.dark_box.blockSignals(False)
        self.set_side_dark(on, save=False)

    def set_side_dark(self, on, save=True):
        """Modo oscuro de las vistas del panel: se vuelven a dibujar el original y el EPUB, y la hoja web lo pone."""
        self.side_dark = on
        if save:
            self.app.settings["editor_dark"] = on
            self.app.save_settings()
        self.drawn = None
        self.redraw()
        self.redraw_reader()
        if self.web is not None:
            self.web.set_dark(on or self.app.dark)  # con el tema oscuro, la hoja web nunca en blanco
            if self.web.loaded:
                self.web_marks()  # lo quitado con ilustraciones es una imagen: con la letra del modo nuevo
        self.sync_pdf_theme()

    def show_web_page(self, view):
        """«Página n de m» de la pestaña EPUB u hoja web: lo que cabe en la vista es una página."""
        self.page_label.setText(f"Página {view.page_ + 1} de {view.pages}")

    def redraw(self):
        """Vuelve a dibujar lo que muestra el panel con su tamaño y zoom de ahora."""
        if self.shown and self.shown[0] == "image":
            self.drawn = None
            self.draw_source()
        elif self.shown:
            self.show_page(self.page)

    def panel_width(self):
        return max(200, self.scroll.viewport().width() - 4)
