"""Dibuja las vistas previas y sincroniza la navegación del libro."""

import dataclasses
import html
import io
import pymupdf
import re
import time
import zipfile
from dataclasses import replace
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QFrame, QVBoxLayout
from lnc.motor import convert, faithful
from lnc.qt import qtk, theme
from lnc.qt.qtk import label as _label, row as _row
from lnc.qt.theme import MARK_COLORS
from lnc.ventana.pages import (
    DEVICES,
    docx_block_page as _docx_block_page,
    epub_block_page as _epub_block_page,
    first_page as _first_page,
    is_flow as _is_flow,
    match_key as _match_key,
    page_pixmap as _page_pixmap,
    source_plain as _source_plain,
)
from lnc.ventana.rows import CUT, DROPPED, LAYOUT, OFF, ON, SEP, SEP_SUB
from pathlib import Path
from .constants import CONTENTS, COVER, INDEX, KIND_TAG, LOG, MARK_TIPS, PREVIEW_BOX, PREVIEW_CHROME, THUMB_HEIGHT
from .conversion import _toc_page


THUMBS_PER_TICK = 6       # miniaturas por tanda como mucho: dibujarlas todas de golpe congelaría la ventana
THUMBS_TICK_S = 0.05      # y no más de 50 ms por tanda: 6 láminas a color de un EPUB, juntas, la paraban 0,9 s


class PreviewMixin:
    """Gestiona las vistas del original y del EPUB, y sus miniaturas."""

    def preview_pane(self, name, step):
        """Tarjeta de una vista previa: leyenda, la hoja y los botones ◀ ▶. Devuelve (tarjeta, leyenda, hoja)."""
        pane = QFrame(objectName="card")
        column = QVBoxLayout(pane)
        column.setContentsMargins(theme.SPACE["pad"], theme.SPACE["gap"], theme.SPACE["pad"], theme.SPACE["pad"])
        column.setSpacing(theme.SPACE["gap"])
        caption = _label(name, "muted")
        caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        view = qtk.Preview()
        # ◀ leyenda ▶ en una sola línea: en pantallas bajas, cada píxel de alto es de la hoja
        back = qtk.ArrowButton(-1, lambda: step(-1), "Página anterior")
        forward = qtk.ArrowButton(1, lambda: step(1), "Página siguiente")
        column.addLayout(_row(back, caption, forward))
        column.addWidget(view, 1)
        return pane, caption, view

    def box_size(self):
        """Tamaño fijo de cada vista previa (proporción 3:4) según el sitio que tienen. No depende de la
        página: así cambiar de dispositivo o de página no mueve el resto de la ventana."""
        if self.views_size is None:
            shown = {2: 2, 3: 3}.get(self.tabs.currentIndex(), 1)
            room_w = self.pages.width() // shown - (24 if shown > 1 else 20)
            room_h = self.pages.height() - PREVIEW_CHROME - 16
            if self.pages.height() < 60:  # aún sin dibujar: tamaño normal
                return 315, 420
            height = max(90, min(PREVIEW_BOX[1], room_h, int(room_w / 0.75)))
            self.views_size = (int(height * 0.75), height)
        return self.views_size

    def blank(self, view, text):
        """Hoja en blanco del tamaño de la vista previa, con un aviso tenue en el centro."""
        view.show_blank(self.box_size(), text, theme.colors(self.dark))

    def redraw(self):
        """Vuelve a dibujar las vistas previas (al iniciar, al cargar un libro o al cambiar de tamaño)."""
        if self.closed:
            return
        self.draw_word()
        if self.book and self.tree.current() == COVER:
            self.show_cover()
            return
        if self.book and self.tree.current() == CONTENTS:
            self.show_contents()
            return
        if self.book and self.shown_row():
            self.draw_pdf()
            self.draw_epub()
            return
        self.blank(self.pdf_view, self.idle_text)
        self.blank(self.epub_view, self.idle_text)
        # Tira vacía: rectángulos tenues en lugar de un hueco; analizando no, que va el esqueleto y salían dobles
        if not self.thumbs and not self.loading:
            self.strip.placeholders(20, int(THUMB_HEIGHT * 0.71), theme.colors(self.dark)["line"])

    def on_resize(self):
        size = (self.pages.width(), self.pages.height())
        if size != getattr(self, "pages_size", None):
            self.pages_size, self.views_size = size, None
            qtk.after(30, self.resized, size)

    def resized(self, size):
        """Una vez al terminar de arrastrar, no en cada píxel, y solo si las páginas cambian de tamaño: al abrir un libro
        se dibujaban cuatro veces, y con un EPUB de láminas grandes la ventana paraba 3 s."""
        if not self.closed and size == self.pages_size and {self.pdf_view.size_, self.epub_view.size_} != {self.box_size()}:
            self.redraw()

    def render(self, page, dark=False):
        """Imagen de una página (del PDF o del EPUB) ajustada a su marco, y su escala."""
        width, height = self.box_size()
        zoom = min(width / page.rect.width, height / page.rect.height)
        matrix = pymupdf.Matrix(zoom, zoom)
        return qtk.qimage(_page_pixmap(page, matrix, dark)), zoom

    def cover_page(self):
        """Página del PDF de donde sale la portada (desde 0): la elegida o la primera. None si no sale del PDF
        (un archivo o la portada con título)."""
        kind, value = self.cover_choice or ("", None)
        if kind == "page":
            return int(value)
        if kind == "image" and self.book:
            return self.cover_from - 1
        if self.pdf_doc is None:
            return None
        return None if kind in ("file", "text") else 0

    def cover_cell(self):
        page = self.cover_page()
        return "" if page is None else page + 1

    def show_cover(self):
        """Fila «Portada»: su página del PDF y la portada tal como abre el EPUB."""
        self.pdf_page, self.highlight = self.cover_page() or 0, None
        self.draw_pdf()
        self.epub_cut, self.epub_pages = False, 0
        image = QImage.fromData(self.book.cover) if self.book.cover else QImage()
        if image.isNull():
            self.blank(self.epub_view, "El EPUB llevará una portada con el título")
        else:
            width, height = self.box_size()
            self.epub_view.show_image((width, height), image.scaled(width, height, Qt.AspectRatioMode.KeepAspectRatio,
                                                                     Qt.TransformationMode.SmoothTransformation))
        self.epub_caption.setText("EPUB · portada")

    def toc_page(self):
        """Página del índice impreso del PDF (desde 0), entre las primeras; None si no lo tiene. Una vez por
        documento: cada cambio de «Contenido» la buscaba de nuevo y, en un EPUB, contar sus páginas lo compone entero
        (registro.log: la ventana congelada 2,3 s al abrir un EPUB japonés)."""
        doc = self.pdf_doc
        if getattr(self, "toc_memo", (None,))[0] is not doc:
            self.toc_memo = (doc, _toc_page(doc))
        return self.toc_memo[1]

    def contents_row(self):
        """La fila «Contenido» como va: «Índice» si el EPUB la lleva, «Quitar» si no; con la página del índice
        impreso del PDF."""
        on = self.contents_var.get()
        page = self.toc_page()
        values = (INDEX if on else CUT, "Contenido", "", "" if page is None else page + 1, "")
        if self.tree.exists(CONTENTS):
            for column, value in zip(self.tree.columns, values):
                self.tree.set(CONTENTS, column, value)
            self.tree.item(CONTENTS, tags=(KIND_TAG[values[0]],))
        else:
            self.tree.pin(CONTENTS, values, (KIND_TAG[values[0]],), index=1)
        if self.tree.current() == CONTENTS:
            self.show_contents()

    def toc_book_capabilities(self):
        """Qué páginas auxiliares tiene el libro abierto: para informar en «Configurar índice…»."""
        if not self.book:
            return {"synopsis": False, "credits": False, "front_imgs": False, "notes": False}
        first_chap = next((int(i) for i in self.tree.get_children()
                           if self.is_title(i) and self.tree.set(i, "inc") == ON), len(self.book.blocks))
        before = [b for b in self.book.blocks[:first_chap] if b.kind != "image" or b.keep]
        # si lo que sigue es ya un capítulo «Ilustraciones», el índice no lleva otra entrada con ese nombre
        named = (first_chap < len(self.book.blocks)
                 and self.tree.set(str(first_chap), "title").strip().casefold() == "ilustraciones")
        front_imgs = bool(before) and all(b.kind == "image" for b in before) and not named
        has_notes = any(b.kind != "image" and convert.NOTE.search(b.html) for b in self.book.blocks)
        return {
            "synopsis": bool(self.synopsis_var.get() and self.description and convert._rich(self.description)),
            "credits": bool(self.credits_var.get()),
            "front_imgs": front_imgs,
            "notes": bool(self.endnotes_var.get() and has_notes),
        }

    def contents_preview_data(self, overrides=None, titles=None, live=None):
        """Construye (part, chapters, options, key) para escribir un EPUB de vista previa de la página de índice.
        titles: {bloque: título} que manda sobre el de la fila (los títulos escritos en el editor); live: {(inicio,
        fin): [subtítulos]} de las secciones abiertas en el editor, cuyos separadores-subtítulo son los de su hoja."""
        live = live or {}
        rows = []
        for i in self.tree.get_children():
            k, kind = int(i), self.tree.set(i, "inc")
            if self.is_title(i) and kind in (ON, OFF):
                rows.append((k, kind, (titles or {}).get(k) or self.tree.set(i, "title"), self.book.blocks[k].page, False))
            elif (self.is_break(i) and kind in (SEP_SUB, OFF)
                  and not any(start <= k < end for start, end in live)):
                rows.append((k, OFF, self.tree.set(i, "title"), self.book.blocks[k].page, True))
        for (start, _end), subs in live.items():  # tras el título que abre la sección (sort estable)
            if 0 <= start < len(self.book.blocks):
                for entry in subs:
                    src_k, sub = entry if isinstance(entry, tuple) else (None, entry)
                    at = src_k if isinstance(src_k, int) and 0 <= src_k < len(self.book.blocks) else start
                    rows.append((at, OFF, sub, self.book.blocks[at].page, True))
        rows.sort(key=lambda row: row[0])
        if self.book.origin and not self.epub_files():  # rehecho, la portada es la de la app
            rows = [row for row in rows if row[0] >= faithful.cover_page(self.book)]
        options = self.write_options([])
        if overrides:
            options.update(overrides)
        caps = self.toc_book_capabilities()
        include_body = bool(options.get("reading") or options.get("toc_reading_total"))
        blocks, chapters = [], []
        if caps["front_imgs"]:  # láminas iniciales del tomo: basta una imagen mínima para que salga «Ilustraciones»
            blocks.append(convert.Block("image", 1, "", image=b"\xff\xd8\xff\xe0", keep=True))
        heads = [k for k, _, _, _, is_brk in rows if not is_brk]
        note_needed = bool(caps["notes"] and options.get("toc_inc_notes"))
        note_added = False
        for k, kind, title, page, is_brk in rows:
            if is_brk:
                orig = (self.book.blocks[k] if 0 <= k < len(self.book.blocks)
                        and self.book.blocks[k].kind == "break" else None)
                blocks.append(replace(orig, title=title) if orig is not None
                              else convert.Block("break", page, "* * *", title=title))
                continue
            if kind == ON:
                chapters.append((len(blocks), title))
            blocks.append(convert.Block("heading", page, html.escape(title)))
            # hasta el título siguiente: un separador-subtítulo no corta el texto (los minutos, como en el EPUB)
            next_row = next((h for h in heads if h > k), len(self.book.blocks))
            if include_body:
                for b in self.book.blocks[k + 1:next_row]:
                    if b.kind == "p":
                        blocks.append(b)
                        if note_needed and not note_added and convert.NOTE.search(b.html):
                            note_added = True
            elif note_needed and not note_added:
                for b in self.book.blocks[k + 1:next_row]:
                    if b.kind != "image" and convert.NOTE.search(b.html):
                        blocks.append(b)
                        note_added = True
                        break
        if note_needed and not note_added:  # la nota está fuera de los títulos de la lista (antes del primero)
            note = next((b for b in self.book.blocks if b.kind != "image" and convert.NOTE.search(b.html)), None)
            if note is not None:
                blocks.append(note)
                note_added = True
        part = convert.Book(
            self.book.title, "", self.book.cover, blocks, [],
            description=self.description if (caps["synopsis"] and options.get("toc_inc_synopsis")) else "",
            css_overrides=self.own_files(),
            extra_files=convert.asset_extra_files(self.own_extra_files()),
        )
        options.update(  # la imagen mínima de «Ilustraciones» no se decodifica: ni gris ni página completa
            shrink=False, size_budget_mb=0, trim=False, gray=False, full_page=False, epub2=False, contents=True, logo="", kepub=False,
            preview=True,
            credits=bool(caps["credits"] and options.get("toc_inc_credits")),
            synopsis=bool(caps["synopsis"] and options.get("toc_inc_synopsis")),
            endnotes=bool(note_needed and note_added),
        )
        key = ("contents", chapters, rows, caps["front_imgs"], note_added, sorted(options.items()))
        return part, chapters, options, key

    def show_contents(self):
        """Fila «Contenido»: el índice impreso del PDF y la página «Contenido» del EPUB, con los capítulos y
        subtítulos de la lista como irán (renombrados, sin los quitados)."""
        page = self.toc_page()
        self.pdf_page, self.highlight = page or 0, None
        if page is None:
            self.blank(self.pdf_view, f"El {self.source_kind()} no tiene índice impreso")
        else:
            self.draw_pdf()
        self.epub_page, self.epub_pages = 0, 0
        self.epub_cut, self.epub_message = not self.contents_var.get(), "El EPUB irá sin «Contenido»"
        if not self.epub_cut:
            part, chapters, options, key = self.contents_preview_data()
            try:
                if key != self.preview_key:
                    self.preview_key, self.preview_doc = None, self.preview_doc and self.preview_doc[1].close()
                    convert.write_epub(part, chapters, self.preview_path, **options)
                    self.preview_key, self.preview_faithful = key, False
            except Exception:
                LOG.warning("Vista previa de «Contenido»", exc_info=True)
                self.epub_pages = -1
        self.draw_epub()

    def update_preview(self, _=None):
        """Al seleccionar (o cambiar) un título: su página del PDF y su sección en el EPUB."""
        self.draw_word(reset=True)
        if getattr(self, "text_editor", None) is not None and not self.text_editor.closed:
            self.text_editor.schedule_pdf_preview(options_changed=True)
        if self.book and self.tree.current() == COVER:
            self.show_cover()
            return
        if self.book and self.tree.current() == CONTENTS:
            self.show_contents()
            return
        item = self.shown_row()
        if not item or not self.book:
            return
        index = int(item)
        block = self.book.blocks[index]
        self.pdf_page = self.original_page(index)
        if self.pdf_doc is not None and self.pdf_doc.page_count:
            self.pdf_page = max(0, min(self.pdf_page, self.pdf_doc.page_count - 1))
        self.highlight = (self.pdf_page, block.rect) if block.rect else None
        self.draw_pdf()
        self.epub_page, self.epub_pages, self.next_page = self.next_page, 0, 0
        is_image = block.kind == "image"
        kind = self.tree.set(item, "inc") if self.tree.exists(item) else ""
        self.epub_cut = kind in (CUT, DROPPED)
        self.epub_message = "Esta ilustración no irá en el EPUB" if is_image else "Esta sección no irá en el EPUB"
        if not self.epub_cut:
            # EPUB mínimo con solo esta sección (del título al siguiente) o esta ilustración: rápido
            try:
                inner = {}  # tipos de los títulos dentro del tramo (subtítulos de un capítulo), desde 0
                if is_image:
                    part_blocks = [convert.Block("image", block.page, image=block.image, layout=LAYOUT.get(kind, ""))]
                else:
                    # Un capítulo sigue con sus subtítulos, como en el EPUB: no se corta en el primero
                    end = self.section_of(item)[1]
                    part_blocks = []
                    for k in range(index, end):
                        blk = self.book.blocks[k]
                        if blk.kind == "break" and not convert.is_rule(blk) and self.tree.exists(str(k)):
                            sub = self.tree.set(str(k), "title") if self.tree.set(str(k), "inc") in (SEP_SUB, OFF) else ""
                            if blk.title != sub:
                                blk = replace(blk, title=sub)
                        part_blocks.append(blk)
                    inner = {k - index: self.tree.set(str(k), "inc") for k in range(index + 1, end)
                             if self.tree.exists(str(k)) and self.is_title(str(k))}
                # Una ilustración sola, sin el EPUB de origen: la copia fiel solo sabe escribir bloques de sus archivos
                assets = convert.asset_extra_files(self.own_extra_files())
                part = convert.Book(self.book.title, "", self.book.cover, part_blocks, [],
                                    origin=None if is_image else self.book.origin, vertical=self.book.vertical,
                                    extra_files=assets)
                # una fila de separador que ya es un separador (el dibujo de un EPUB) va como es, no como título
                options = self.write_options([0] * (kind == SEP and block.kind != "break")
                                             + [k for k, v in inner.items() if v == SEP])
                options["removed"] = [k for k, v in inner.items() if v == CUT]
                options["rebuild_epub"] = self.epub_rebuilt()  # también en EPUB 2, que aquí se dibuja como EPUB 3
                # rápido: solo lo que se ve; sin página de índice: el capítulo 1 es la sección
                options.update(shrink=False, size_budget_mb=0, trim=False, epub2=False, credits=False, contents=False, synopsis=False,
                               logo="")
                chapters = [(0, self.tree.set(item, "title"))] if kind == ON else []
                options["fit"] = DEVICES[self.device_var.get()]  # ilustraciones que caben en la página de MuPDF
                options["preview"] = True  # un EPUB de entrada: sin las imágenes del resto del libro
                key = (self.book.title, self.book.cover, chapters, sorted(options.items()),
                       tuple(sorted((k, v.get("text"), v.get("file"), v.get("link")) for k, v in assets.items())),
                       [(b.kind, b.page, b.html, b.image, b.layout, b.align, b.keep, b.title) for b in part_blocks])
                if key != self.preview_key:  # lo mismo que ya está escrito y maquetado: no se rehace
                    self.preview_key, self.preview_doc = None, self.preview_doc and self.preview_doc[1].close()
                    convert.write_epub(part, chapters, self.preview_path, **options)
                    self.preview_key = key
                    self.preview_faithful = (bool(part.origin) and Path(part.origin).is_file()
                                             and not options["rebuild_epub"])
            except Exception:
                LOG.warning("Vista previa de la sección %s", index, exc_info=True)  # sin rastro, no se arreglaba
                self.epub_pages = -1  # no se pudo generar
        self.draw_epub()
        if self.epub_page:  # se entró por el final (◀ desde la sección de después): el original, a esa página
            self.follow_epub()
        if self.find_target:
            self.show_found(*self.find_target)

    def device_changed(self):
        """Otro lector en la vista previa: la sección se rehace a su medida y sigue en el párrafo que se leía, no en
        el título; el original se queda en su página."""
        item = (self.tree.selection() or [None])[0]
        anchor = self.epub_anchor
        if anchor and anchor[1:] == (self.epub_page, item):  # sin moverse desde el último cambio: el mismo párrafo
            k = anchor[0]  # (el primero de la página a la que se volvió puede ser uno de antes: retrocedía)
        else:
            firsts = self.epub_firsts() if self.epub_page else []
            k = firsts[self.epub_page] if self.epub_page < len(firsts) else None
        pdf_page = self.pdf_page
        self.update_preview()
        if self.pdf_doc is not None and pdf_page != self.pdf_page and 0 <= pdf_page < self.pdf_doc.page_count:
            self.pdf_page = pdf_page
            self.draw_pdf()
        firsts = self.epub_firsts() if k is not None else []
        # la página donde empieza ese párrafo; si empieza a media página, la última que empieza antes
        n = next((n for n, first in enumerate(firsts) if first == k), None)
        n = max((n for n, first in enumerate(firsts) if first <= k), default=0) if n is None else n
        if n != self.epub_page:
            self.epub_page = n
            self.draw_epub()
        self.epub_anchor = (k, self.epub_page, item) if k is not None else None
        if k is not None:
            self.word_at_block(k)

    def draw_pdf(self):
        canvas = self.pdf_view
        if self.pdf_doc is None:
            self.blank(canvas, "No se pudo preparar la vista previa del Word\nRevisa la del EPUB (detalles en el registro)")
            self.pdf_caption.setText(self.source_name())
            return
        try:
            image, zoom = self.render(self.pdf_doc[self.pdf_page], dark=self.dark_var.get())
        except Exception:
            LOG.warning("Vista previa del original, página %s", self.pdf_page, exc_info=True)  # sin rastro, no se arreglaba
            self.blank(canvas, "Sin vista previa")
            return
        marks = []
        if self.highlight and self.highlight[0] == self.pdf_page:  # recuadro sobre la línea tomada como título
            x0, y0, x1, y1 = (v * zoom for v in self.highlight[1])
            marks.append((QRectF(x0 - 3, y0 - 2, x1 - x0 + 6, y1 - y0 + 4), MARK_COLORS["current"]))  # rojo era error
        canvas.show_image(self.box_size(), image, marks)
        self.pdf_caption.setText(f"{self.source_name()} · página {self.pdf_page + 1}")
        self.mark_current()

    def preview_epub(self):
        """El EPUB de la vista previa maquetado para el dispositivo elegido, y sus páginas: recordado mientras
        no se reescriba ni cambie el dispositivo."""
        size = DEVICES[self.device_var.get()]
        if not self.preview_doc or self.preview_doc[0] != size:
            if self.preview_doc:
                self.preview_doc[1].close()
            self.preview_doc = None
            # Desde los bytes: abierto por ruta, Windows no dejaría reescribir el archivo. Arreglado como el original
            # (_preview_epub): sin eso la ilustración de una página Kadokawa salía pequeña en una esquina
            data = convert._preview_epub(self.preview_path) or Path(self.preview_path).read_bytes()
            epub = pymupdf.open(stream=data, filetype="epub")
            epub.layout(width=size[0], height=size[1], fontsize=11)
            # La portada (capítulo 0) no es de la sección, salvo en un EPUB cuya sección empieza en la portada del
            # original: entonces no se añade la de la app (faithful) y saltarla desfasaba el original una página.
            # Solo en la copia fiel: una ilustración o «Contenido» se escriben sin el origen, siempre con portada
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                skip = 0 if self.preview_faithful and not any(
                    n.endswith("lnc/portada.xhtml") for n in z.namelist()) else 1
                toc_chapter = None
                if self.tree.current() == CONTENTS and "OEBPS/content.opf" in z.namelist():
                    refs = re.findall(r'<itemref\b[^>]*idref="([^"]+)"', z.read("OEBPS/content.opf").decode("utf-8", "ignore"))
                    if "contents" in refs:
                        toc_chapter = refs.index("contents")
            # Todas las páginas de la sección (en «Contenido», solo su capítulo, aunque haya sinopsis o créditos antes)
            if toc_chapter is not None and toc_chapter < epub.chapter_count:
                pages = [(toc_chapter, p) for p in range(epub.chapter_page_count(toc_chapter))]
            else:
                pages = [(c, p) for c in range(skip, epub.chapter_count) for p in range(epub.chapter_page_count(c))]
            if self.book and self.book.origin:  # sin las páginas en blanco del salto antes de cada ilustración
                pages = [n for n in pages if epub.load_page(n).get_bboxlog()] or pages
            self.preview_doc = size, epub, pages
        return self.preview_doc[1], len(self.preview_doc[2])

    def epub_load(self, n):
        """Página n (desde 0) de la sección en la vista previa del EPUB."""
        return self.preview_doc[1].load_page(self.preview_doc[2][n])

    def draw_epub(self):
        view = self.epub_view
        if self.epub_cut or self.epub_pages < 0:
            self.blank(view, self.epub_message if self.epub_cut else "Sin vista previa")
            self.epub_caption.setText("EPUB")
            return
        try:
            epub, self.epub_pages = self.preview_epub()
            self.epub_page = max(0, min(self.epub_page, self.epub_pages - 1))
            image = self.device_image(self.epub_load(self.epub_page), self.dark_var.get())
        except Exception:
            LOG.warning("Vista previa del EPUB, página %s", self.epub_page, exc_info=True)
            self.blank(view, "Sin vista previa")
            return
        view.show_image(self.box_size(), image)
        self.epub_caption.setText(f"EPUB · {self.device_var.get()} · {self.epub_page + 1}/{self.epub_pages}")

    def device_image(self, page, dark):
        """Página del EPUB en la pantalla del dispositivo. Una de maquetación fija (Kadokawa: 716×1024, o el doble
        si es una ilustración a dos páginas) no se adapta al tamaño elegido: el lector la encaja entera en la
        pantalla, con bandas de papel, y así se ve. Una página con solo una ilustración, igual: la ilustración."""
        width, height = DEVICES[self.device_var.get()]
        # Solo una ilustración (write_epub full_page, Kadokawa): sin los márgenes que MuPDF pone a toda página
        pics = [] if page.get_text().strip() else page.get_image_info()
        area = pymupdf.Rect(pics[0]["bbox"]) & page.rect if len(pics) == 1 else page.rect
        area = area if not area.is_empty else page.rect
        if area == page.rect and abs(page.rect.width - width) < 1 and abs(page.rect.height - height) < 1:
            return self.render(page, dark)[0]
        box_w, box_h = self.box_size()
        zoom = min(box_w / width, box_h / height)
        screen = QImage(round(width * zoom), round(height * zoom), QImage.Format.Format_RGB32)
        screen.fill(QColor(theme.DARK["sheet"] if dark else "white"))
        scale = min(screen.width() / area.width, screen.height() / area.height)
        image = qtk.qimage(_page_pixmap(page, pymupdf.Matrix(scale, scale), dark, clip=area))
        painter = QPainter(screen)
        painter.drawImage((screen.width() - image.width()) // 2, (screen.height() - image.height()) // 2, image)
        painter.end()
        return screen

    def pdf_step(self, delta):
        if self.pdf_doc:
            self.pdf_page = max(0, min(self.pdf_page + delta, self.pdf_doc.page_count - 1))
            if self.tree.current() in (COVER, CONTENTS) or self.pdf_page in (self.cover_page(), self.toc_page()):
                self.jump(self.pdf_page)
                return
            self.draw_pdf()
            self.follow_original()

    # Original y EPUB sincronizados: al pasar página en uno, el otro va a la misma parte del libro
    def epub_firsts(self):
        """Bloque del libro con que empieza cada página de la vista previa del EPUB (el que sigue de la anterior si
        no empieza ninguno), buscando el texto de cada párrafo en las páginas, en orden. Una vez por vista previa."""
        doc, shown = self.preview_doc, self.shown_row()
        if not doc or not shown or not self.book or self.epub_cut or self.tree.current() in (COVER, CONTENTS):
            return []
        if len(doc) > 3:
            return doc[3]
        start, end = self.section_of(shown)
        blocks, firsts, k = self.book.blocks, [], start

        def where(j, text, alone, at):
            """(posición, avance) del bloque j en la página, detrás de at: un párrafo repetido («Ｒｅ：ゼロ…１» en
            奥付) no se toma por el de antes. Sin letras (un separador), corto («Sí.») o una ilustración sola: con lo
            de antes, sin avanzar. None si no está."""
            if blocks[j].kind == "image":
                return (at, 0) if alone else None
            probe = _match_key(convert._plain(blocks[j]))[:16]
            if len(probe) < 6:
                return at, 0
            spot = text.find(probe, at)
            return (spot, 1) if spot >= 0 else None
        for n in doc[2]:
            page = doc[1].load_page(n)
            text = _match_key(page.get_text())
            alone = not text and bool(page.get_image_info())  # una ilustración, sola en su página
            first, at = None, 0
            while k < end:
                spot = where(k, text, alone, at)
                if spot is None:  # uno que no se encuentra (quitado, renombrado): los de detrás
                    k = next((j for j in range(k + 1, min(k + 9, end)) if (blocks[j].kind == "image" or len(
                        _match_key(convert._plain(blocks[j]))) >= 6) and where(j, text, alone, at)), k)
                    spot = where(k, text, alone, at)
                    if spot is None:
                        break
                at = spot[0] + spot[1]
                first = k if first is None else first
                k += 1
                if alone and blocks[k - 1].kind == "image":  # una ilustración por página
                    break
            firsts.append(first if first is not None else max(start, k - 1))
        self.preview_doc = (*doc, firsts)
        return firsts

    def original_page(self, k, blocks=None):
        """Página del original (desde 0) donde está el bloque k (de blocks, si no es del libro de ahora)."""
        book = self.book if blocks is None else dataclasses.replace(self.book, blocks=blocks)
        if book.origin:
            return _epub_block_page(book, self.pdf_doc, k)
        if getattr(self.pdf_doc, "docx_pages", None) is not None:
            return _docx_block_page(book, self.pdf_doc, k)
        return book.blocks[k].page - 1

    def first_page(self, k):
        """Página del original (desde 0) donde empieza lo del bloque k, sin buscarlo (pages.first_page)."""
        return _first_page(self.book, self.pdf_doc, k)

    def block_at_original(self, page):
        """Primer bloque de la sección de la fila que está en la página page del original (o el que viene de la
        anterior); None si la página no es de la sección."""
        shown = self.shown_row()
        if not shown or not self.book:
            return None
        start, end = self.section_of(shown)
        blocks = self.book.blocks
        if self.pdf_doc and _is_flow(self.book, self.pdf_doc):  # un EPUB o un Word: del bloque solo se sabe la primera página de su archivo o sección
            text = _match_key(self.pdf_doc[page].get_text())
            # Solo los del archivo de esa página (su page es la primera del archivo): una frase del capítulo 1 que
            # también está en el prólogo dejaba la fila en el capítulo y el EPUB en su final
            here = max((p for p in {self.first_page(k) for k in range(len(blocks))} if p <= page), default=-1)
            # el que empieza más arriba; uno corto («Sí.») está en cualquier página: no cuenta
            hits = [(text.find(probe), k) for k in range(start, end) if blocks[k].kind != "image"
                    and self.first_page(k) == here
                    and len(probe := _match_key(_source_plain(blocks[k]))[:16]) >= 8 and probe in text]
            if hits:
                k = min(hits)[1]
                # Un párrafo repetido en el archivo («Ｒｅ：ゼロ…１» al principio y al final de 奥付): el de su orden,
                # contando las veces que ya salió en las páginas de antes; si no, la 2.ª página volvía a la 1.ª
                probe = _match_key(_source_plain(blocks[k]))[:16]
                twins = [j for j in range(start, end) if blocks[j].kind != "image" and self.first_page(j) == here
                         and _match_key(_source_plain(blocks[j]))[:16] == probe]
                if len(twins) > 1:
                    seen = sum(_match_key(self.pdf_doc[n].get_text()).count(probe) for n in range(here, page))
                    k = twins[min(seen, len(twins) - 1)]
                return k
            if not text:  # una ilustración
                found = next((k for k in range(start, end) if blocks[k].kind == "image"
                              and self.original_page(k) == page), None)
                if found is not None:
                    return found
        pages = {k: self.first_page(k) for k in range(start, end)}
        on = [k for k in pages if pages[k] == page]
        if on:
            return on[0]
        if pages and min(pages.values()) < page <= max(pages.values()):
            return max(k for k in pages if pages[k] < page)
        return None

    def reading_rows(self):
        """Filas que se leen una tras otra con ◀ ▶: sin separadores ni lo de dentro de un capítulo (subtítulos e
        ilustraciones: ya se leen con él, y salían dos veces), salvo el elegido."""
        selected, items, until = self.tree.selection(), [], -1
        for i in self.tree.get_children():
            if self.is_break(i) or (int(i) < until and i not in selected):
                continue
            items.append(i)
            if self.is_title(i) and self.tree.set(i, "inc") == ON:
                until = self.section_of(i)[1]
        return items

    def row_at_original(self, page):
        """La fila que se lee en la página page del original: la que empieza más tarde sin pasarse. Con un capítulo
        movido, no es la última de la lista."""
        starts = [(self.first_page(int(i)), n, i) for n, i in enumerate(self.reading_rows())]
        return max((s for s in starts if s[0] <= page), default=(0, 0, None))[2]

    def follow_original(self):
        """El original cambió de página: el EPUB, a la página con ese texto; si es de otra sección, a la fila de la
        lista que la tiene."""
        if not self.book or not self.pdf_doc or self.tree.current() in (COVER, CONTENTS) or not self.shown_row():
            return
        page = self.pdf_page
        k = self.block_at_original(page)
        if k is None:
            item = self.row_at_original(page)
            if item is None or item == self.shown_row():
                return
            self.tree.selection_set(item)  # update_preview: la sección, desde su principio
            self.tree.see(item)
            self.pdf_page = page
            self.draw_pdf()
            k = self.block_at_original(page)
            if k is None:
                return
        self.word_at_block(k)
        self.epub_at_block(k)

    def epub_at_block(self, k):
        firsts = self.epub_firsts()
        n = max((n for n, first in enumerate(firsts) if first <= k), default=0)
        if firsts and n != self.epub_page:
            self.epub_page = n
            self.draw_epub()

    def follow_epub(self):
        """El EPUB cambió de página dentro de la sección: el original, a la página de su primer párrafo."""
        firsts = self.epub_firsts()
        if 0 <= self.epub_page < len(firsts):
            self.word_at_block(firsts[self.epub_page])
            if not self.pdf_doc:
                return
            page = self.original_page(firsts[self.epub_page])
            if page != self.pdf_page and 0 <= page < self.pdf_doc.page_count:
                self.pdf_page = page
                self.draw_pdf()

    def epub_step(self, delta):
        """◀ ▶ del EPUB: páginas de la sección y, al llegar a un extremo, la sección vecina de la lista,
        para leer el libro seguido (hacia atrás se entra por su última página). Un salto largo se queda
        primero en el borde de la sección."""
        edge = 0 if delta < 0 else self.epub_pages - 1
        if self.epub_pages > 0 and self.epub_page != edge:
            self.epub_page = max(0, min(self.epub_page + delta, self.epub_pages - 1))
            self.draw_epub()
            self.follow_epub()
            return
        selected = self.tree.selection()
        # Los separadores no son secciones: desde uno se sigue con la sección de antes o la de después.
        items = self.reading_rows()
        here = int(selected[0]) if selected else None
        if here is None:
            n = 0 if delta > 0 and self.tree.current() in (COVER, CONTENTS) else -1  # de la portada al libro
        elif selected[0] in items:
            n = items.index(selected[0]) + delta
        else:
            n = sum(int(i) < here for i in items) - (1 if delta < 0 else 0)
        if not items and not n:
            self.tree.clearSelection()  # un libro sin filas: de la portada, a su texto (shown_row)
        if 0 <= n < len(items):
            self.next_page = 10 ** 6 if delta < 0 else 0  # draw_epub la ajusta a la última
            self.tree.selection_set(items[n])
            self.tree.see(items[n])

    def start_thumbs(self):
        """Empieza a dibujar las miniaturas del PDF, por tandas para no congelar la ventana."""
        self.thumb_job += 1  # cancela la tanda de un libro anterior
        self.strip.clear()
        self.thumbs = {}
        kinds = {kind: {self.first_page(k) + 1 for k, b in enumerate(self.book.blocks) if b.kind == kind}
                 for kind in ("heading", "image")}
        titles, images = kinds["heading"], kinds["image"]
        if getattr(self.pdf_doc, "docx_pages", None) is not None:  # sus láminas: las páginas con imagen, al dibujarlas
            images = None
        qtk.after(10, self.add_thumbs, self.thumb_job, 0, titles, images)

    def add_thumbs(self, job, start, titles, images):
        if job != self.thumb_job or not self.pdf_doc or self.closed:
            return
        if self.text_editor:  # con el editor abierto, la tira espera: dibujar páginas trababa cada tecla
            qtk.after(1000, self.add_thumbs, job, start, titles, images)
            return
        end, until = min(start + THUMBS_PER_TICK, self.pdf_doc.page_count), time.perf_counter() + THUMBS_TICK_S
        inner = self.strip.widget()
        inner.setUpdatesEnabled(False)  # pintar la tanda de golpe evita parpadeos en las miniaturas ya dibujadas
        try:
            for n in range(start, end):
                if n > start and time.perf_counter() > until:  # el resto, en la tanda siguiente
                    end = n
                    break
                page = self.pdf_doc[n]
                zoom = THUMB_HEIGHT / page.rect.height
                image = qtk.qimage(page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)))
                art = page.get_image_info() if images is None else n + 1 in images
                kind = "title" if n + 1 in titles else "image" if art else ""
                # el color no va solo: la ayuda dice qué es cada borde
                self.strip.add(n, image, MARK_COLORS.get(kind, ""),
                               f"Página {n + 1}" + (f" · {MARK_TIPS[kind]}" if kind else ""))
                self.thumbs[n] = (image.width(), image.height())
        finally:
            inner.setUpdatesEnabled(True)
        if start <= self.pdf_page < end:  # marcar solo cuando llega su página, no en cada tanda siguiente
            self.mark_current()
        if end < self.pdf_doc.page_count:
            qtk.after(10, self.add_thumbs, job, end, titles, images)

    def mark_current(self):
        """Destaca en la tira la miniatura de la página que muestra la vista previa del PDF."""
        self.strip.mark(self.pdf_page)

    def jump(self, n):
        """Clic en una miniatura: esa página en la vista previa y, si tiene un título, seleccionarlo."""
        self.pdf_page = n
        self.draw_pdf()
        item = next((i for i in self.tree.get_children() if self.first_page(int(i)) == n), None)
        if item is None and n == self.cover_page() and self.tree.exists(COVER):
            item = COVER  # la portada no es un bloque: sin esto, el EPUB seguía con la fila de antes
        elif item is None and n == self.toc_page() and self.tree.exists(CONTENTS):
            item = CONTENTS
        if item:
            if self.tree.current() == item:
                self.update_preview()
            else:
                self.tree.selection_set(item)
            self.tree.see(item)
            return
        if self.tree.current() in (COVER, CONTENTS):  # desde una fila fija, la sección que tiene esa página
            item = self.row_at_original(n)
            if item is None:
                return
            self.tree.selection_set(item)  # update_preview la abre por su principio: de vuelta a la página n
            self.tree.see(item)
            self.pdf_page = n
            self.draw_pdf()
        self.follow_original()  # una página de en medio de una sección: el EPUB, a ella
