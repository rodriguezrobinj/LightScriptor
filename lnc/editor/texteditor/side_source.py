"""Página y selección del PDF original."""

import difflib
import html
import re
import traceback
import zipfile
from pathlib import Path
from urllib.parse import quote

import pymupdf
from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QImage, QKeySequence, QPainter, QTextCursor
from PySide6.QtWidgets import QApplication, QMenu

from lnc.editor import editor
from lnc.motor import convert, faithful
from lnc.motor.convert.storage import decode_xml, xml_to_utf8
from lnc.qt import qtk, theme
from lnc.qt.theme import MARK_COLORS
from lnc.ventana.pages import (
    cjk_box as _cjk_box,
    is_flow as _is_flow,
    page_pixmap as _page_pixmap,
)
from lnc.ventana.pages import source_index as _source_index, source_plain as _source_plain
from lnc.util import sidefiles

from .settings import CONTENTS, COVER, PAGE_GAP, PAGE_PIXELS
from .web import websheet_text_file

FILE_STEP = 1 << 28  # data-lnc en «Original»: n.º de archivo × FILE_STEP + dónde empieza el elemento en él (Block.src)
COVER_PAGE = "lnc-portada.xhtml"  # la portada del EPUB de entrada, en una página propia
UNDER_JS = ("(function(x,y){var e=document.elementFromPoint(x,y);e=e&&e.closest('[data-lnc]');"
            "return e?+e.getAttribute('data-lnc'):-1;})(%s,%s)")


class SideSourceMixin:
    def source_block(self, block=None):
        """Bloque del libro del párrafo del cursor o de block (o de su ilustración); sin ninguno, el título de la
        sección."""
        k, blocks = self.sheet.current_source(block), self.app.book.blocks
        # un párrafo nuevo al principio, sin ninguno con origen antes: el primero de después (no la fila de abrir)
        later = (self.sheet.textCursor().block() if block is None else block).next()
        while k is None and later.isValid():
            k, later = editor.source_of(later), later.next()
        # la fila del editor, dentro del libro: tras Aceptar con todo quitado, el libro puede tener menos bloques
        return k if k is not None and k < len(blocks) else min(int(self.item), len(blocks) - 1)

    def source_key(self, block=None, present=None):
        """(bloque del cursor, bloques unidos a su párrafo en la misma página, PDF): lo que dibuja el panel. Los
        párrafos unidos en la hoja se recuadran todos, no solo el primero. Luego el texto del párrafo si no es
        el de su bloque (uno que ya no está en el libro y volvió con Ctrl+Z: draw_source lo busca en la página) y
        dónde empieza en el texto de su bloque: tras los trozos de antes partidos del mismo. block: otro párrafo;
        present: el de current_sources."""
        here = self.sheet.textCursor().block() if block is None else block
        k, blocks = self.source_block(here), self.app.book.blocks
        joined = [j for j in self.sheet.current_sources(here, present)[1:]
                  if j < len(blocks) and blocks[j].page == blocks[k].page]
        lines = editor.block_lines(here)
        # sin notas: la hoja las escribe «[Nota: …]» y no están en las líneas del PDF
        text = _sheet_text(lines[0]) if lines else ""
        stray = text if text.split() and text != convert.body_text(blocks[k]) else None
        near, other = 0, here.previous()
        while stray and other.isValid() and editor.source_of(other) == k:  # sin notas, como text
            before = editor.block_lines(other)
            near += len(_sheet_text(before[0]) if before else "") + 1
            other = other.previous()
        return k, joined, id(self.app.pdf_doc), stray, near

    def draw_source(self):
        """Panel: la ilustración del bloque del cursor, o su página del PDF con el párrafo recuadrado."""
        if self.original_shown():
            self.shown = None
            self.draw_original()
            self.update_status()
            return
        if self.scroll.isHidden():  # con la pestaña EPUB, hoja web o texto original: su etiqueta no es la del PDF
            self.drawn = None
            if self.text_tab_shown():
                self.draw_source_text()
            self.update_status()
            return
        key = (*self.source_key(), bool(self.sheet.look.changes))
        k, joined = key[:2]
        blocks = self.app.book.blocks
        block = blocks[k]
        if key == self.drawn:  # mismo párrafo: la página ya está dibujada
            self.update_status()
            return
        self.drawn = key
        self.source_edits, self.source_changes = ([], 0), []
        self.source_note.setVisible(self.pictured(block))
        pix = None
        if self.current == COVER:  # «Portada»: su página del PDF o, si no sale de él, la imagen
            self.draw_cover()
        elif block.kind == "image" and block.image:
            try:
                pix = pymupdf.Pixmap(block.image)
            except Exception:  # imagen dañada que MuPDF no lee: se muestra la página del original
                pix = None
        if self.current == COVER:
            pass
        elif pix is not None:
            scale = min(self.panel_width() * self.pdf_zoom / pix.width, 1.5)
            if scale != 1:
                pix = pymupdf.Pixmap(pix, max(1, round(pix.width * scale)), max(1, round(pix.height * scale)), None)
            self.shown, self.box, self.more, self.page = ("image", k), None, None, self.source_page(k)
            self.put(pix)
            self.page_label.setText(f"Ilustración · pág. {self.page + 1}")
        elif self.app.pdf_doc is None:
            self.shown, self.box, self.more = None, None, None
            size = (self.panel_width(), int(self.panel_width() * 1.4))
            self.canvas.setFixedSize(*size)
            msg = ("No se pudo preparar la vista previa del Word;\nusa la pestaña EPUB o Hoja web"
                   if self.app.pdf and self.app.pdf.suffix.lower() == ".docx"
                   else "Sin el PDF original no se puede mostrar la página")
            self.canvas.show_blank(size, msg, theme.colors(self.app.dark))
            self.page_label.setText("")
        elif toc := self.toc_source(block):  # «Contenido»: la página del índice del PDF, no la del capítulo
            index, self.box = toc
            self.shown, self.more = None, None
            self.show_page(index)
        else:
            index = self.source_page(k)
            page = self.app.pdf_doc[index]
            boxes = [pymupdf.Rect(b.rect) if b.rect else self.find_box(page, b)
                     for b in [block] + [blocks[j] for j in joined]]
            boxes = [box for box in boxes if box]
            self.box = boxes[0] if boxes else None
            for box in boxes[1:]:
                self.box |= box
            # El párrafo que sigue en la página siguiente (Backstabbed 1, pág. 96): esa página va debajo y su
            # trozo también se recuadra. En un EPUB o Word las páginas son de MuPDF, no del libro: no se busca
            flow = _is_flow(self.app.book, self.app.pdf_doc)
            more = None if flow else self.continuation(([block] + [blocks[j] for j in joined])[-1])
            self.more = (block.page, more) if more else None
            lines = () if flow else self.paragraph_lines(self.sheet.textCursor().block(), key)
            if lines:  # las líneas del PDF que ocupa el párrafo de la hoja: exacto aunque se partiera o cruce de página
                # el trozo partido justo en el salto de página empieza en la siguiente: esa se enseña, no la de su bloque
                index = lines[0][0] - 1 if not _union(lines, index + 1) else index
                self.box, there = _union(lines, index + 1), _union(lines, index + 2)
                self.more = (index + 1, there) if there else None
                self.source_edits = self.edits_on_source(lines)
            elif stray := key[3] and self.find_box(page, convert.Block("p", block.page,
                                                                          html.escape(key[3], quote=False))):
                self.box, self.more = stray, None  # el párrafo tal como está en la hoja: el de su bloque recuadraba otro
            if key[-1] and not flow:
                self.source_changes = self.changes_on_source(index)
            self.show_page(index)
        self.update_status()

    def original_shown(self):
        """¿«Original» está a la vista en Chromium? Con un EPUB de entrada, con los lectores de la pestaña «EPUB»; sin
        Chromium, un PDF o un Word, lo dibuja MuPDF."""
        return bool(self.original_epub) and self.side_web is not None and self.side_tabs.currentIndex() == 0

    def reader_shown(self):
        """¿Está a la vista una pestaña con lector: «EPUB», u «Original» con un EPUB de entrada?"""
        return self.web_shown() or self.original_shown()

    def original_files(self):
        """Archivos del EPUB de entrada que tocan en «Original»: los del capítulo, o el de la entrada del cursor en
        «Contenido». Vacío en una página nueva, que no está en él."""
        if self.current == COVER:
            return (COVER_PAGE,)
        blocks, (start, end) = self.app.book.blocks, self.current
        here = blocks[start:end] if start >= 0 else [blocks[self.source_block()]]
        return tuple(dict.fromkeys(b.src[0] for b in here if b.src))

    def draw_original(self):
        """«Original» de un EPUB: el capítulo como está en su archivo, con el párrafo del cursor recuadrado."""
        if self.original_drawn and self.original_files() == self.original_drawn:
            self.mark_original()
        else:  # al abrir el editor la pestaña aún puede cambiar: no se carga lo que no se va a ver
            self.later("original", 0, self.load_original)

    def load_original(self, keep=False):
        """Carga en la vista los archivos de original_files, con cada elemento del libro sellado (data-lnc). keep: otro
        lector o desplazamiento, en la parte que se veía."""
        if self.closed or not self.original_shown() or not self.current:
            return
        files, view = self.original_files(), self.side_web
        if not files:
            self.original_drawn = None
            view.cover_text("Esta página no está en el EPUB original")
            self.page_label.setText("")
            return
        from lnc.editor import webview
        try:
            with zipfile.ZipFile(self.original_epub) as z:
                if files == (COVER_PAGE,):
                    path, override = self.original_cover(z)
                else:
                    marked = {name: self.stamp_original(z.read(name), name, n) for n, name in enumerate(files)}
                    path = websheet_text_file([b for b in self.app.book.blocks if b.src and b.src[0] in marked])
                    override = {path: webview.merge_files(marked, files, path) if len(files) > 1 else marked[path]}
            data = None if self.original_drawn else Path(self.original_epub).read_bytes()
        except Exception:
            sidefiles.log_error(traceback.format_exc())
            self.page_label.setText("Sin vista del original")
            return
        self.original_drawn, self.used_epub = files, True
        self.fit_epub_box()
        view.show_file(data, path, self.device_size(), self.side_dark, override=override, keep=keep)

    def original_cover(self, z):
        """(archivo, sustitutos) de «Portada»: la imagen que el EPUB declara o, sin ella, su primera página."""
        if cover := self.app.book.cover_src:
            page = ('<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Portada</title></head><body>'
                    f'<img src="/{quote(cover)}" alt="" style="display: block; max-width: 100%; margin: 0 auto"/>'
                    '</body></html>')
            return COVER_PAGE, {COVER_PAGE: page.encode()}
        _, _, items, order, _ = faithful.package(z)
        return next(items[i][0] for i in order if "html" in items[i][1]), {}

    def stamp_original(self, raw, name, n):
        """El archivo name (el n.º n de la vista) con data-lnc en cada elemento que se leyó como bloque, también los de
        los párrafos que ya no están en el libro (vuelven con Ctrl+Z)."""
        text, out, last = decode_xml(raw), [], 0
        blocks = _source_index(self.app.book, self.app.pdf_doc, 0)[0]
        for at in sorted({b.src[3] for b in blocks if b.src and b.src[0] == name and b.src[3] >= 0}):
            if tag := OPENING.match(text, at):
                out += [text[last:tag.end()], f' data-lnc="{n * FILE_STEP + at}"']
                last = tag.end()
        return xml_to_utf8("".join(out) + text[last:])

    def original_line(self, k):
        """data-lnc del bloque k del libro en lo que enseña «Original» (uno nuevo, el de antes), o -1."""
        src = self.app.book.blocks[k].src
        if not src:
            blocks, n = _source_index(self.app.book, self.app.pdf_doc, k)
            src = blocks[n].src
        if not src or src[3] < 0 or src[0] not in (self.original_drawn or ()):  # el título sintético no está escrito
            return -1
        return self.original_drawn.index(src[0]) * FILE_STEP + src[3]

    def mark_original(self):
        """«Original» de un EPUB: el elemento del párrafo del cursor recuadrado (y los unidos a él) y a la vista."""
        k, count = self.source_block(), len(self.app.book.blocks)
        lines = [self.original_line(j) for j in [k, *self.sheet.current_sources()[1:]] if j < count]
        if self.current == COVER or lines == self.drawn:  # el mismo párrafo: no se mueve lo que se está leyendo
            return
        self.drawn = lines
        self.side_web.mark(None, MARK_COLORS["current"], line=lines[0], also=[n for n in lines[1:] if n >= 0])

    def pick_original(self, j):
        """Clic en el elemento j (data-lnc) de «Original»: la hoja va a su párrafo, si sigue en el libro. Devuelve el
        bloque pulsado como se leyó del EPUB, también el de uno que ya no está; None si no es de ninguno."""
        n, at = divmod(j, FILE_STEP)
        files, blocks = self.original_drawn or (), self.app.book.blocks
        spot = (files[n], at) if n < len(files) else None

        def there(b):
            return bool(b.src) and (b.src[0], b.src[3]) == spot
        k = next((k for _, start, end, _ in self.sections for k in range(start, end) if there(blocks[k])), None)
        if k is None:
            pass
        elif self.current == CONTENTS:
            self.sheet.goto_source(k)
            self.sheet.ensureCursorVisible()
        else:
            self.go_block(k)
        return next(filter(there, _source_index(self.app.book, self.app.pdf_doc, 0)[0]), None)

    def original_menu(self, pos):
        """Clic derecho en «Original» de un EPUB: la hoja, a lo pulsado, y copiar de él (source_menu)."""
        view = self.side_web

        def show(j):
            if self.closed or view is not self.side_web or not self.original_shown():
                return
            menu, blocks = QMenu(view), self.app.book.blocks
            if j is not None and j >= 0 and (block := self.pick_original(int(j))):
                if block.kind == "image" and block.image:
                    menu.addAction("Copiar imagen", lambda: self.copy_image(pymupdf.Pixmap(block.image)))
                else:
                    menu.addAction("Copiar texto del párrafo", lambda: self.copy_text(_source_plain(block)))
            if self.current[0] >= 0:
                menu.addAction("Copiar texto del capítulo", lambda: self.copy_text(
                    "\n\n".join(filter(None, map(_source_plain, blocks[slice(*self.current)])))))
            menu.addAction("Copiar la página como imagen", lambda: (
                QApplication.clipboard().setImage(view.grab().toImage()),
                self.note.setText("Imagen del original copiada")))
            menu.popup(view.mapToGlobal(pos))
        zoom = view.zoomFactor()
        view.evaluate(UNDER_JS % (pos.x() / zoom, pos.y() / zoom), show)

    def draw_cover(self):
        """Panel en «Portada»: la página del PDF de donde sale (la elegida o la primera) o, si no sale de él (un
        archivo, la portada con título), la imagen de la portada."""
        doc, page = self.app.pdf_doc, self.app.cover_page()
        self.box, self.more = None, None
        if doc is not None and page is not None and 0 <= page < doc.page_count:
            self.shown = None
            self.show_page(page)
            return
        try:
            pix = pymupdf.Pixmap(self.app.book.cover)
        except Exception:  # portada que MuPDF no lee: el panel en blanco
            return
        scale = min(self.panel_width() * self.pdf_zoom / pix.width, 1.5)
        if scale != 1:
            pix = pymupdf.Pixmap(pix, max(1, round(pix.width * scale)), max(1, round(pix.height * scale)), None)
        self.shown = None  # sin página: ◀ ▶ y el clic no tienen dónde ir
        self.put(pix)
        self.page_label.setText("Portada")

    def toc_source(self, block):
        """(página desde 0, recuadro de la entrada o None) del índice del PDF para el título block, en «Contenido»;
        None fuera de ella o si el PDF no tenía índice (analyze lo apunta en Book.skipped como TOC_SKIPPED)."""
        book, doc = self.app.book, self.app.pdf_doc
        if self.current != CONTENTS or book.origin or not doc.is_pdf:
            return None
        pages = sorted({num - 1 for num, _, why in book.skipped if why == convert.TOC_SKIPPED and num <= doc.page_count})
        if not pages:
            return None
        for index in pages:  # la entrada del título, en la página del índice donde esté
            if box := self.find_box(doc[index], block):
                return index, box
        return pages[0], None

    def paragraph_lines(self, block, key=None, present=None):
        """Líneas del PDF del párrafo block de la hoja (key: su source_key; present: el de current_sources, si ya se
        tienen)."""
        k, _, _, stray, near = (key or self.source_key(block, present))[:5]
        blocks = self.app.book.blocks
        # con los unidos de la página siguiente también: «Unir» arregla párrafos partidos por un salto de página
        every = [blocks[j] for j in self.sheet.current_sources(block, present)[1:] if j < len(blocks)]
        return self.sheet_lines([blocks[k]] + every, stray, near)

    def changes_on_source(self, index):
        """«Mostrar cambios» en el original: [(página desde 0, Rect)] de los párrafos cambiados de la hoja en la
        página index y la siguiente, y de sus palabras cambiadas. El del cursor no: ya va recuadrado."""
        blocks, here, cache, out = self.app.book.blocks, self.sheet.textCursor().block(), {}, []
        present, other = set(), self.sheet.document().firstBlock()
        while other.isValid():
            present.add(editor.source_of(other))
            other = other.next()
        for block in self.sheet.changed_blocks():
            k = editor.source_of(block)  # uno nuevo, sin origen: no está en el PDF
            # también el que empieza antes (cruza de página, o varias): cuentan las páginas de las líneas de todos
            # los bloques unidos en él
            if block == here or k is None or k >= len(blocks) or blocks[k].page - 1 > index + 1:
                continue
            last = max((ln[0] for ln in blocks[k].lines), default=blocks[k].page)
            # los unidos en la hoja solo si el bloque siguiente del libro no tiene párrafo propio (recorrer la hoja
            # por cada párrafo cambiado tardaba segundos con un capítulo traducido)
            if last < index + 1 and k + 1 < len(blocks) and k + 1 not in present:
                # solo pueden estar unidos los que van hasta el siguiente con párrafo propio: si ninguno llega a
                # estas páginas, ni se mira
                end = next((j for j in range(k + 1, len(blocks)) if j in present), len(blocks))
                if max((ln[0] for b in blocks[k + 1:end] for ln in b.lines), default=0) >= index + 1:
                    joined = [blocks[j] for j in self.sheet.current_sources(block, present)[1:] if j < len(blocks)]
                    last = max([last] + [ln[0] for b in joined for ln in b.lines])
            if last < index + 1:
                continue
            lines = self.paragraph_lines(block, present=present)
            if not any(ln[0] - 1 in (index, index + 1) for ln in lines) and not index <= blocks[k].page - 1 <= index + 1:
                continue
            sheet = editor.block_lines(block)
            words = convert.page_words(self.app.pdf_doc, lines, cache)
            changed = convert.word_edits(words, editor.plain_line(sheet[0]) if sheet else "")[0]
            if not changed:  # solo cambió el formato o la puntuación: nada que marcar en el PDF
                continue
            out += [(num - 1, box) for num in (index + 1, index + 2) if (box := _union(lines, num))]
            out += changed
        return out

    @staticmethod
    def sheet_lines(blocks, stray, near=None):
        """Líneas del PDF (Block.lines) del párrafo de la hoja: las de sus bloques, o con la hoja partida o unida sin
        guardar (stray) solo las del trozo, si su texto está en el de los bloques seguidos (el que más cerca empiece
        de near, si está más de una vez), o todas si es el párrafo editado. () si alguno no sabe sus líneas."""
        if not all(b.lines for b in blocks):
            return ()
        lines = tuple(line for b in blocks for line in b.lines)
        if not stray:
            return lines
        # Los bloques unidos, uno tras otro con un espacio, como los une la hoja (Farming Life 1, pág. 32): con
        # solo el primero el trozo no se hallaba y find_box recuadraba otras líneas
        wholes = [convert.body_text(b) for b in blocks]
        whole = " ".join(wholes)
        part = " ".join(stray.split())
        at = whole.find(part)
        if at < 0:  # el párrafo entero editado en la hoja (no un trozo): sus líneas, si se parece a lo que era
            # o si se le unió otro: el texto ya no es el de ninguno, pero sus líneas son las suyas
            same = difflib.SequenceMatcher(None, whole.split(), part.split(), autojunk=False).ratio() >= 0.5
            return lines if same or len(blocks) > 1 else ()
        found = [at]
        while (at := whole.find(part, found[-1] + 1)) >= 0:
            found.append(at)
        if len(found) > 1 and near is None:
            return ()
        at = min(found, key=lambda at: abs(at - near)) if len(found) > 1 else found[0]  # «Sí. Sí.» partido: el suyo
        return convert.piece_lines(blocks, wholes, at, at + len(part))[0]

    def source_page(self, k):
        """Página (desde 0) del original en la que está el bloque k: la que se pulsó en el panel (un párrafo que viene de
        la anterior) o aquella donde empieza."""
        if k in self.picked_pages:
            return self.picked_pages[k]
        page, doc = self.app.original_page(k), self.app.pdf_doc
        return max(0, min(page, doc.page_count - 1)) if doc is not None and doc.page_count else page

    def continuation(self, block):
        """Recuadro de lo que el párrafo block sigue en la página siguiente, o None si acaba en la suya."""
        doc, words = self.app.pdf_doc, convert._plain(block).split()
        if block.kind != "p" or len(words) < 6 or block.page >= doc.page_count:
            return None
        # Seis palabras del final; si lo que sigue es más corto, tres (las seis cruzan de página y no se hallan)
        hits = next((hits for tail in (" ".join(words[-6:]), " ".join(words[-3:]))
                     if (hits := doc[block.page].search_for(tail)) and not doc[block.page - 1].search_for(tail)), None)
        if not hits:
            return None
        end = max(r.y1 for r in hits if r.y0 < hits[0].y1 + 2 * hits[0].height)  # el final puede ir en dos líneas
        known, box = {w.lower() for w in words}, None
        lines = [line for b in doc[block.page].get_text("dict")["blocks"] if b["type"] == 0 for line in b["lines"]]
        for line in sorted(lines, key=lambda line: line["bbox"][1]):
            rect = pymupdf.Rect(line["bbox"])
            if rect.y0 > end:
                break
            # Desde la primera línea con las palabras del párrafo: la cabecera de la página no
            text = "".join(span["text"] for span in line["spans"]).lower().split()
            if box is None and not (text and sum(w in known for w in text) >= 0.8 * len(text)):
                continue
            box = rect if box is None else box | rect
        return box

    def pictured(self, block):
        """¿En el PDF el título es una imagen? Su recuadro no tiene texto (lo leyó el OCR) o, sin recuadro (lo
        puso el marcador del PDF, Witch 1), su texto no está en la página y la página lleva imágenes."""
        if (self.app.pdf_doc is None or block.kind != "heading"
                or not self.app.book.origin and _is_flow(self.app.book, self.app.pdf_doc)):  # en un Word, siempre texto
            return False
        page = self.app.pdf_doc[block.page - 1]
        if block.rect:
            return not page.get_text("text", clip=pymupdf.Rect(block.rect)).strip()
        words = convert._plain(block).split()[:4]
        return bool(words and page.get_images() and not page.search_for(" ".join(words)))

    def show_page(self, index):
        """Dibuja la página index (desde 0) del PDF al ancho del panel por el zoom, con self.box recuadrado; si el
        párrafo sigue en la siguiente (self.more), esa va debajo con su trozo recuadrado."""
        page = self.app.pdf_doc[index]
        self.page, self.shown = index, ("page", index + 1)
        zoom = self.panel_width() / page.rect.width * self.pdf_zoom
        # MuPDF no hace imágenes enormes («Overly large image»): una página muy alta y estrecha, o el panel muy
        # ancho con el zoom al máximo, daba «Algo falló»; se dibuja a lo más PAGE_PIXELS
        zoom = self.page_zoom = min(zoom, (PAGE_PIXELS / max(1.0, page.rect.width * page.rect.height)) ** 0.5)
        matrix = pymupdf.Matrix(zoom, zoom)

        def mark(box, top=0):
            box = box * zoom
            return QRectF(box.x0 - 3, top + box.y0 - 3, box.width + 6, box.height + 6), MARK_COLORS["current"]

        marks = [mark(self.box)] if self.box else []
        edited = MARK_COLORS["edited"]
        marks += [(mark(rect)[0], edited) for num, rect in self.source_edits[0] + self.source_changes if num == index]
        image = qtk.qimage(_page_pixmap(page, matrix, self.side_dark))
        self.below = None  # (página de debajo, dónde empieza en píxeles)
        if self.more and self.more[0] == index + 1:
            second = qtk.qimage(_page_pixmap(self.app.pdf_doc[index + 1], matrix, self.side_dark))
            top = image.height() + PAGE_GAP
            both = QImage(max(image.width(), second.width()), top + second.height(), QImage.Format.Format_ARGB32)
            both.fill(Qt.GlobalColor.transparent)
            painter = QPainter(both)
            painter.drawImage(0, 0, image)
            painter.drawImage(0, top, second)
            painter.end()
            image, self.below = both, (index + 1, top)
            marks.append(mark(self.more[1], top))
            marks += [(mark(rect, top)[0], edited) for num, rect in self.source_edits[0] + self.source_changes
                      if num == index + 1]
        self.canvas.setFixedSize(image.width(), image.height())
        self.canvas.show_image((image.width(), image.height()), image, marks)
        if self.box:  # el párrafo a la vista aunque la página no quepa
            self.scroll.ensureVisible(int(self.box.x0 * zoom), int((self.box.y0 + self.box.y1) / 2 * zoom), 40,
                                      self.scroll.viewport().height() // 3)
        if not self.scroll.isHidden():  # con la pestaña EPUB u hoja web a la vista, la etiqueta es la suya
            changed, added = len(self.source_edits[0]), self.source_edits[1]
            notes = ([convert.counted(changed, "palabra cambiada", "palabras cambiadas")] if changed else []) + (
                [convert.counted(added, "palabra añadida", "palabras añadidas")] if added else [])
            self.page_label.setText(" · ".join([f"Página {index + 1} de {self.app.pdf_doc.page_count}"] + notes))

    def put(self, pix, marks=()):
        """Dibuja el pixmap en el panel, a su tamaño (con scroll si no cabe)."""
        image, self.below = qtk.qimage(pix), None
        self.canvas.setFixedSize(image.width(), image.height())
        self.canvas.show_image((image.width(), image.height()), image, marks)

    def on_canvas_event(self, event):
        """Clic en la página del panel: la hoja va a ese párrafo; Ctrl+C copia el recuadrado; clic derecho, el menú."""
        kind = event.type()
        if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            self.pick_source(event.position().toPoint())
        elif kind == QEvent.Type.ContextMenu:
            self.pick_source(event.pos())
            self.source_menu(event.pos()).popup(event.globalPos())
            return True
        elif kind == QEvent.Type.KeyPress and event.matches(QKeySequence.StandardKey.Copy):
            if self.shown and self.shown[0] == "image":
                self.copy_image(pymupdf.Pixmap(self.app.book.blocks[self.shown[1]].image))
            elif self.box:
                self.copy_text(self.source_text())
            return True
        return False

    def source_point(self, pos):
        """(página desde 0, punto en ella) bajo pos del panel; None si el panel no muestra una página."""
        if not self.shown or self.shown[0] != "page":
            return None
        index, y = self.page, pos.y()
        if self.below and y >= self.below[1]:
            index, y = self.below[0], y - self.below[1]
        return index, pymupdf.Point(pos.x() / self.page_zoom, y / self.page_zoom)

    def pick_source(self, pos):
        """La hoja al párrafo o título del libro bajo pos, si lo hay en la página mostrada; también el que viene de
        la página anterior y sigue arriba de esta."""
        spot = self.source_point(pos)
        if spot is None:
            return
        index, point = spot
        page, blocks = self.app.pdf_doc[index], self.app.book.blocks
        if self.current == COVER:
            return
        if self.current == CONTENTS:  # «Contenido»: la entrada del índice pulsada, a su línea de la hoja
            line = self.sheet.document().firstBlock()
            while line.isValid():
                k = editor.source_of(line)
                # por el título de la hoja (renombrado) o por el del libro
                titles = [convert.Block("heading", 1, html.escape(line.text().strip(), quote=False))]
                titles += [blocks[k]] if k is not None and k < len(blocks) else []
                if line.text().strip() and any((box := self.find_box(page, b)) and (box + (-4, -4, 4, 4)).contains(point)
                                               for b in titles):
                    self.sheet.setTextCursor(QTextCursor(line))
                    self.sheet.ensureCursorVisible()
                    return
                line = line.next()
            return
        if _is_flow(self.app.book, self.app.pdf_doc):  # un EPUB o un Word: el párrafo cuyo texto lleva la línea pulsada
            every = page.get_text("words")  # (x0, y0, x1, y1, palabra, bloque, línea, n)
            hit = min(every, key=lambda w: abs((w[1] + w[3]) / 2 - point.y), default=None)
            line = [w for w in every if hit and w[5:7] == hit[5:7]]  # la línea más cercana al clic, entera
            words = " ".join(w[4] for w in sorted(line, key=lambda w: w[0])[:5])
            if words:
                found = [k for _, start, end, _ in self.sections for k in range(start, end)
                         if blocks[k].kind in ("p", "heading") and self.app.first_page(k) <= index
                         and words in " ".join(convert._plain(blocks[k]).split())]
                # del archivo de esa página (el de primera página más alta); si la línea se repite («—Sí.»), el que
                # en esta página se recuadra donde se pulsó
                last = max(map(self.app.first_page, found), default=0)
                found = [k for k in found if self.app.first_page(k) == last]
                if len(found) > 1:  # entre párrafos gemelos, los que pasan por esta página
                    found = [k for k in found if self.app.original_page(k) <= index
                             and (k + 1 == len(blocks) or index <= self.app.original_page(k + 1))] or found
                k = next((k for k in found if (box := self.find_box(page, blocks[k]))
                          and (box + (-4, -4, 4, 4)).contains(point)), found[0] if found else None)
                if k is not None:
                    self.picked_pages[k] = index
                    self.go_block(k)
            return
        # Con las líneas del PDF (Block.lines): la hoja va a la línea pulsada, no solo a su párrafo
        for _, start, end, _ in self.sections:
            for k in range(start, end):
                for n, line in enumerate(blocks[k].lines):
                    if line[0] == index + 1 and (pymupdf.Rect(line[1:5]) + (-2, -2, 2, 2)).contains(point):
                        self.go_block(k)
                        # sin las letras de su primera línea que no son del párrafo (recortado a media línea)
                        skip = blocks[k].span[0] if blocks[k].span and n else 0
                        self.cursor_to_letter(k, sum(ln[-1] + 1 for ln in blocks[k].lines[:n]) - skip)
                        return
        last = None  # último párrafo de la página anterior: puede seguir en esta
        for _, start, end, _ in self.sections:
            for k in range(start, end):
                block = blocks[k]
                if block.page == index and block.kind == "p":
                    last = k
                if block.page == index + 1 and block.kind in ("p", "heading"):
                    box = pymupdf.Rect(block.rect) if block.rect else self.find_box(page, block)
                    if box and (box + (-4, -4, 4, 4)).contains(point):
                        self.go_block(k)
                        return
        if last is not None:
            box = self.continuation(blocks[last])
            if box and (box + (-4, -4, 4, 4)).contains(point):
                self.go_block(last)

    def edits_on_source(self, lines):
        """Lo que la hoja cambió del PDF en estas líneas: ([(página desde 0, Rect)] de las palabras que ya no están o
        se cambiaron, cuántas palabras de la hoja no están en el PDF)."""
        words = convert.page_words(self.app.pdf_doc, lines)
        sheet = editor.block_lines(self.sheet.textCursor().block())
        return convert.word_edits(words, editor.plain_line(sheet[0]) if sheet else "")

    def cursor_to_letter(self, k, letters):
        """El cursor de la hoja, en su párrafo, al principio de la palabra que cae en la letra letters del texto del
        bloque k (a escala: la hoja puede tener el párrafo algo cambiado)."""
        cursor = self.sheet.textCursor()
        text, whole = cursor.block().text(), len(" ".join(convert._plain(self.app.book.blocks[k]).split()))
        at = min(len(text), round(letters * len(text) / max(1, whole)))
        while 0 < at < len(text) and not text[at - 1].isspace():
            at -= 1
        cursor.setPosition(cursor.block().position() + at)
        self.sheet.setTextCursor(cursor)
        self.sheet.ensureCursorVisible()

    def box_text(self, index, box):
        """Texto del PDF en la franja de box de la página index (a lo ancho de la página: la primera línea del
        párrafo puede ser más corta que las demás), en una línea y sin los guiones de partición."""
        page = self.app.pdf_doc[index]
        clip = pymupdf.Rect(0, box.y0 - 1, page.rect.width, box.y1 + 1)
        return " ".join(page.get_text("text", clip=clip, flags=pymupdf.TEXTFLAGS_TEXT | pymupdf.TEXT_DEHYPHENATE).split())

    def source_text(self):
        """Texto del párrafo recuadrado, con lo que sigue en la página siguiente."""
        parts = [(self.page, self.box)] if self.box else []
        if self.below and self.more:
            parts.append(self.more)
        return " ".join(self.box_text(index, box) for index, box in parts)

    def source_menu(self, pos):
        """Menú del clic derecho en el panel: copiar, nunca cambiar, el texto o la imagen del original."""
        menu = QMenu(self.canvas)
        if self.shown and self.shown[0] == "image":
            menu.addAction("Copiar imagen", lambda: self.copy_image(
                pymupdf.Pixmap(self.app.book.blocks[self.shown[1]].image)))
            return menu
        spot = self.source_point(pos)
        if spot is None:
            return menu
        index, point = spot
        page = self.app.pdf_doc[index]
        text = self.source_text()
        copy = menu.addAction("Copiar texto del párrafo\tCtrl+C", lambda: self.copy_text(text))
        copy.setEnabled(bool(text))
        menu.addAction("Copiar texto de la página", lambda: self.copy_text(page.get_text("text").strip()))
        # La imagen bajo el puntero; en un título hecho imagen, su recuadro
        spot = next((pymupdf.Rect(info["bbox"]) for info in page.get_image_info()
                     if pymupdf.Rect(info["bbox"]).contains(point)), None)
        if spot is None and self.box and not text and index == self.page:
            spot = self.box
        menu.addSeparator()
        if spot is not None:
            spot = spot & page.rect  # nuevo Rect: &= cambiaría self.box
            menu.addAction("Copiar imagen", lambda: self.copy_image(page.get_pixmap(matrix=pymupdf.Matrix(3, 3),
                                                                                     clip=spot)))
        menu.addAction("Copiar la página como imagen",
                       lambda: self.copy_image(page.get_pixmap(matrix=pymupdf.Matrix(2, 2))))
        return menu

    def copy_text(self, text):
        QApplication.clipboard().setText(text)
        self.note.setText("Texto del original copiado")

    def copy_image(self, pix):
        QApplication.clipboard().setImage(qtk.qimage(pix))
        self.note.setText("Imagen del original copiada")

    @staticmethod
    def find_box(page, block):
        """Recuadro del párrafo en su página, de sus 6 primeras palabras a sus 6 últimas. None si el texto no
        aparece tal cual (palabra partida con guion en el PDF, párrafo ya editado)."""
        text = _source_plain(block)
        words = (text if page.parent.is_pdf else text.translate(convert.PREVIEW_TABLE)).split()  # EPUB: «・» es «·»
        if convert.CJK.search(text):  # japonés: sin espacios, el párrafo entero era una «palabra» que cruza líneas
            return _cjk_box(page.parent, page.number, "".join(words))
        hits, real = [], _real_lines(page)
        for r in [_snug(r, real) for r in page.search_for(" ".join(words[:6]))] if words else []:
            # letra a letra cuando cambia la fuente («※ · ※»: de reserva cada uno): los trozos seguidos, uno
            if hits and abs(r.x0 - hits[-1].x1) < 1 and r.y0 < hits[-1].y1 and r.y1 > hits[-1].y0:
                hits[-1] |= r
            else:
                hits.append(r)
        if not hits or (len(hits) > 1 and len(words) <= 6):  # línea corta repetida ("—Sí."): no se sabe cuál
            return None
        box = hits[0]
        tail = [r for r in (_snug(r, real) for r in page.search_for(" ".join(words[-6:]))) if r.y0 >= box.y0]
        for n, r in enumerate(tail):  # unas palabras que cruzan de línea dan una pieza por línea
            if n and r.y0 > box.y1 + r.height:  # otra aparición más abajo
                break
            box |= r
        # Todo el ancho de sus líneas: la primera (sangrada) y la última pueden ser más cortas que las de en medio
        top, bottom = box.y0, box.y1
        for x0, y0, x1, y1, *_ in page.get_text("words"):
            middle = (y0 + y1) / 2
            if top <= middle <= bottom:  # solo a lo ancho: la caja de la palabra puede abarcar otras líneas
                box |= pymupdf.Rect(x0, top, x1, bottom)
        return box


OPENING = re.compile(r"<[A-Za-z][\w:.-]*")


def _sheet_text(line):
    """Texto de una línea de la hoja como convert.body_text: sin notas, iconos ni el invisible de un <br/> final, que
    no están en la página (con ellos el párrafo parecía otro y solo se recuadraba su primera línea)."""
    text = convert.NOTE_MARK.sub("", editor.plain_line(line)).replace("\ufffc", "").replace(editor.VOID_CHAR, "")
    return " ".join(text.split())


def _real_lines(page):
    """[(caja de MuPDF, caja real)] de cada línea con texto. La real sale de la línea base y el tamaño de letra, como
    pdf_headings._rect, si la fuente estira su caja (Cambria, Farming Life 1, pág. 32: abarca tres líneas)."""
    out = []
    for b in page.get_text("dict")["blocks"]:
        for line in b.get("lines", ()):
            spans = [s for s in line["spans"] if s["text"].strip()]
            if not spans:
                continue
            raw, size, base = pymupdf.Rect(line["bbox"]), max(s["size"] for s in spans), spans[0]["origin"][1]
            stretched = raw.height > 1.6 * size and line["dir"] == (1, 0)
            out.append((raw, pymupdf.Rect(raw.x0, base - size, raw.x1, base + 0.3 * size) if stretched else raw))
    return out


def _snug(hit, real):
    """El acierto de search_for con el alto real de su línea (la de MuPDF cuya caja más se le parece)."""
    centre = (hit.y0 + hit.y1) / 2
    near = [(raw, box) for raw, box in real if raw.x0 - 1 <= hit.x0 and hit.x1 <= raw.x1 + 1 and raw.y0 <= centre <= raw.y1]
    if not near:
        return hit
    _, box = min(near, key=lambda pair: abs((pair[0].y0 + pair[0].y1) / 2 - centre))
    return pymupdf.Rect(hit.x0, box.y0, hit.x1, box.y1)


def _union(lines, page):
    """Recuadro de las líneas de lines en la página page (desde 1), o None."""
    box = None
    for num, *rect, _ in lines:
        if num == page:
            box = pymupdf.Rect(rect) if box is None else box | pymupdf.Rect(rect)
    return box

