"""Coordina la apertura y la exportación desde la ventana."""

import contextlib
import hashlib
import html
import multiprocessing
import re
import threading
import zipfile
from PySide6.QtCore import QLockFile, QSize, Qt
from PySide6.QtGui import QFont, QImage, QPixmap
from PySide6.QtWidgets import QLabel, QListWidgetItem, QMenu, QPlainTextEdit, QSizePolicy, QVBoxLayout, QWidget
from datetime import datetime
from lnc.editor.texteditor.navigator import warm_pictures
from lnc.motor import convert
from lnc.qt import qtk, theme
from lnc.qt.qtk import StatusLabel, filedialog, messagebox, row as _row
from lnc.util import sidefiles
from lnc.util.sidefiles import APP_NAME
from lnc.ventana.rows import CUT, DROPPED, plan as _plan
from pathlib import Path
from .constants import BLOCK_TOOLS, BOOK_FIELDS, BOOK_TOOLS, EPUB_DEFAULTS, LOG, OUT_NAMES, RECENT, SERIES_VOCAB
from .conversion import (
    _all_caps,
    _annotate,
    _review_summary,
    _analyze,
    _batch,
    _batch_partials,
    _batch_sources,
    _omnibus,
    _write_book_epub,
    _write_docx,
    _write_options,
    _write_pdf,
    _write_text,
)
from . import library
from .input_formats import EBOOK_EXTS, SOURCE_EXTS, ebook_kind, ready_books, sources as _sources
from .paths import _epub_name, _has_epub, _out, _thumb_path
from lnc.sesion.review import Restored, restore
from .review import _read_review, _review_path
from .workers import _analyze_ebook, _render_thumbs


def _start_thumbs(jobs):
    """Arranca _render_thumbs; None si no se pudo (la tarjeta se queda con el icono)."""
    try:
        proc = multiprocessing.Process(target=_render_thumbs, args=(jobs,), daemon=True)
        proc.start()
        return proc
    except Exception:
        return None


class FilesMixin:
    """Abre y exporta libros, y mantiene los recientes y la carpeta vigilada."""

    def lock_book(self, path):
        """Candado del libro path para esta ventana, en la carpeta de ajustes (None: suelta el que tenga). False si
        otra ventana lo tiene abierto: las dos guardarían su revisión una encima de la otra."""
        key = hashlib.sha1(str(path).lower().encode()).hexdigest()[:16] if path else None
        if key == self.lock_key:
            return True
        lock = None
        if key:
            folder = sidefiles.SETTINGS.parent / "abiertos"
            with contextlib.suppress(OSError):
                folder.mkdir(parents=True, exist_ok=True)
            lock = QLockFile(str(folder / f"{key}.lock"))
            lock.setStaleLockTime(0)  # vale mientras viva la otra ventana; si murió de golpe, Qt lo quita
            if not lock.tryLock(0):
                if lock.error() == QLockFile.LockError.LockFailedError:
                    return False
                lock = key = None  # sin poder escribir el candado (carpeta de solo lectura), se abre igual
        if self.book_lock:
            self.book_lock.unlock()
        self.book_lock, self.lock_key = lock, key
        return True

    def open_pdf(self):
        path = filedialog.askopenfilename(
            # .doc también, como al soltarlo: read_docx explica que hay que guardarlo como .docx
            filetypes=[("Todos los libros compatibles", " ".join("*" + ext for ext in SOURCE_EXTS)),
                       ("PDF", "*.pdf"), ("EPUB", "*.epub"), ("Word", "*.docx *.doc"),
                       ("Kindle y Mobipocket", "*.mobi *.azw3 *.azw"), ("FictionBook", "*.fb2 *.fb2.zip"),
                       ("Texto y Markdown", "*.txt *.md *.markdown *.html *.htm")],
            initialdir=self.settings.get("folder"),
        )
        if path:
            self.open_path(path)

    def open_chapters_folder(self):
        """Abre una carpeta con capítulos en .txt, .md o .html como un único libro."""
        folder = filedialog.askdirectory(title="Abrir carpeta de capítulos", initialdir=self.settings.get("folder"))
        if folder:
            self.open_path(folder)

    def new_book(self):
        """Crea un libro en blanco (.md) y lo abre listo para escribir o pegar capítulos."""
        chosen = filedialog.asksaveasfilename(filetypes=[("Markdown", "*.md")],
                                              initialdir=self.settings.get("folder"),
                                              initialfile="Libro nuevo.md")
        if not chosen:
            return
        out = chosen if chosen.lower().endswith(".md") else chosen + ".md"
        if not qtk.confirm_name(chosen, out):
            return
        try:
            convert.create_blank_file(out, title=Path(out).stem)
        except OSError as e:
            messagebox.showerror("Nuevo libro", f"No se pudo crear el archivo: {e.strerror or e}")
            return
        self.open_path(out)

    def source_name(self):
        """Nombre del original en pestañas y leyendas."""
        if not self.pdf:
            return "PDF"
        if self.pdf.is_dir():
            return "Texto"
        suffix = self.pdf.suffix.lower()
        if suffix == ".epub":
            return "Original"
        if suffix in (".docx", ".doc"):
            return "Word"
        return ebook_kind(self.pdf) or ("Texto" if suffix in convert.TEXT_EXTS else "PDF")

    def source_kind(self):
        """Formato del original para el usuario."""
        name = self.source_name()
        return "EPUB" if name == "Original" else name

    def open_path(self, path):
        """Abre un libro compatible o una carpeta de capítulos."""
        if self.done:  # hay un trabajo en curso
            self.status.setText("Espera a que termine el trabajo en curso")  # doble clic en el panel de serie
            return
        p = Path(path)
        if not p.is_file() and not p.is_dir():
            messagebox.showerror("Error", f"No se encuentra el archivo:\n{path}")
            return
        if not self.save_review() and not messagebox.askyesno(
                "Abrir", f"{self.status.text()}.\n\n¿Abrir el otro libro igual? Se pierde lo revisado en este desde la "
                         "última vez que se guardó."):
            return
        if not self.lock_book(Path(path).resolve()):
            messagebox.showerror("Abrir", f"«{Path(path).name}» ya está abierto en otra ventana de {APP_NAME}.\n\n"
                                          "Ciérralo allí para abrirlo aquí: si no, cada ventana guardaría su revisión "
                                          "encima de la de la otra.")
            return
        self.close_tools(BLOCK_TOOLS + BOOK_TOOLS)  # sin cerrar, cambiarían el libro nuevo con datos del anterior
        self.discard_spare_editor()
        path = str(Path(path).resolve())
        size_kb = (Path(path).stat().st_size // 1024) if Path(path).is_file() else 0
        LOG.info("Abrir %s (%s KB)", path, size_kb)
        self.settings["folder"] = str(Path(path).parent)
        keep = self.settings.get("recent_max", RECENT)
        self.settings["recent"] = [path] + [p for p in self.settings.get("recent", []) if p != path][:max(1, keep) - 1]
        self.fill_recent()
        self.pdf, self.book = Path(path), None
        self.root.setWindowTitle(f"{self.pdf.name} — {APP_NAME}")  # ya mientras se analiza
        self.tabs.setTabText(0, self.source_name())
        self.tabs.updateGeometry()
        self.pdf_caption.setText(self.source_name())
        self.tree.delete(*self.tree.get_children())
        # Nada del libro anterior bajo el esqueleto: sus miniaturas, sus leyendas y su recuento de revisados
        self.thumb_job += 1
        self.strip.clear()
        self.thumbs = {}
        self.pdf_caption.setText(self.source_name())
        self.epub_caption.setText("EPUB")
        self.tree.headerItem().setText(self.tree.columns.index("ok"), "✓")
        self.cover_thumb.clear()
        self.book_title.setText(self.pdf.stem)  # los datos del libro anterior, no: los del nuevo llegan al analizar
        self.book_line.setText("")
        self.status.setText("Analizando…")  # el resumen del libro anterior no
        self.stack.setCurrentIndex(1)
        work = _analyze_ebook if ebook_kind(path) else _analyze
        self.run(work, (path, self.echoes_var.get()), lambda result: self.show_book(*result), report=True)

    def show_book(self, book, twins=None, report=None, memos=None, shown=None):
        """Pone en la ventana un libro analizado. twins, report, memos y shown: sus ilustraciones repetidas, su
        informe de calidad, lo que el informe recuerda de cada párrafo y, para abrir el PDF (_analyze), la página de
        su índice impreso y los JPEG 2000 que arreglar, si ya se calcularon en el proceso de trabajo."""
        self.discard_spare_editor()
        self.book = book
        # las palabras que revisa la ortografía del editor, ya sacadas al abrirlo (era parte de lo que tardaba)
        qtk.after(1500, lambda: self.book is book and self.spell_candidates())
        LOG.info("Libro: «%s» · %d bloques · %d títulos · %d ilustraciones · %s", book.title, len(book.blocks),
                 len(book.candidates), sum(b.kind == "image" for b in book.blocks),
                 self.source_kind())
        # El análisis tal cual, para restaurar versiones sin volver a analizar: las ediciones hacen listas nuevas
        self.pristine = (list(book.blocks), list(book.candidates), book.cover)
        self.anchor_cache.clear()  # la copia de trabajo era del libro anterior (y retenía sus ilustraciones)
        # Son del libro: llegan con la revisión (el glosario y los fragmentos, también heredados de otro tomo)
        self.glossary, self.tr_glossary, self.snippets, self.comments, self.alts = [], [], [], [], {}
        self.tr_notes, self.editor_at, self.work, self.marks = "", None, {}, []
        self.editor_history = {}
        if memos:
            convert.seed_report_memos(memos)
        if self.pdf_doc:
            self.pdf_doc.close()
        # vista previa, miniaturas y panel del editor
        self.pdf_doc = convert.open_pdf(book.origin or self.pdf, shown["jpx"] if shown else None, memory=True,
                                        preview=shown.get("docx") if shown else None)
        if shown:
            self.toc_memo = (self.pdf_doc, shown["toc"])
        self.stack.setCurrentIndex(1)
        self.update_chrome()
        self.save_thumb()
        self.apply_state(self.new_book_options())  # la revisión o la serie, si las hay, mandan después
        if book.origin:
            self.apply_state(EPUB_DEFAULTS)
        if book.language:
            self.lang_var.set(book.language)
        self.offer_original(bool(book.origin))
        self.title_var.set(book.title)
        self.author_var.set(book.author)
        self.series_var.set(book.series)
        self.volume_var.set(book.volume)
        for name in BOOK_FIELDS:
            if hasattr(self, f"{name}_var"):
                getattr(self, f"{name}_var").set(getattr(book, name))
        self.description = book.description
        self.last_problems = self.book_score = None  # avisos del último EPUB generado (para el panel de serie)
        self.replacements, self.template = [], {}  # son de la serie: llegan con la revisión o heredados de otro tomo
        self.words, self.ignored, self.unknown = [], [], set()
        self.cover_choice = None
        self.cover_label.setText(f"Portada: la del {self.source_kind()}")
        if self.pdf_doc is None and self.tabs.currentIndex() in (0, 2):
            self.tabs.setCurrentIndex(1)  # la vista previa del Word falló: abrir directamente en la del EPUB
        self.edits, self.analyzed = [], len(book.blocks)
        self.quality_due = True  # el botón de calidad, con la lista llena y el informe del proceso ya guardado
        try:
            self.fill_tree({})
        finally:
            self.quality_due = False
        # el del proceso es core+language con los capítulos detectados: solo vale con estilo apagado, lengua
        # encendida, en español y sin extras. Con la lista ya llena: antes, la clave nunca coincidía
        key = self.report_key()
        if (report is not None and not self.echoes_var.get() and self.quality_language_var.get()
                and self.spanish() and not self._known_words() and key[2] == tuple(book.candidates)
                and not any("lnc:cap:" in b.html for b in book.blocks)):
            self.reports.setdefault(key, report)
        self.update_quality()
        cut = convert.link_sections(book)  # publicidad del grupo: se propone quitarla
        for k in cut:
            self.set_kind(str(k), CUT)
        if twins is None:  # la misma ilustración otra vez: se propone descartarla
            twins = convert.duplicate_images(book)
        for k in twins:
            self.set_kind(str(k), DROPPED)
        self.update_reviewed()  # una vez, no por fila: recorre la lista entera
        heads = [i for i in self.tree.get_children() if self.is_title(i)]
        if self.autocase_var.get() and _all_caps([self.tree.set(i, "title") for i in heads]):
            self.fix_case()
        self.idle_text = "Selecciona un título en la lista"
        self.blank(self.pdf_view, self.idle_text)
        self.blank(self.epub_view, self.idle_text)
        self.start_thumbs()
        threading.Thread(target=warm_pictures, daemon=True, name="láminas", args=(
            self.__dict__.setdefault("picture_memo", {}),
            [b.image for b in book.blocks if b.kind == "image" and b.image])).start()
        self.gen_btn.setEnabled(True)
        self.pdf_btn.setEnabled(True)
        self.progress.setValue(0)
        items = self.tree.get_children()
        found = len(book.candidates)
        images = sum(self.is_image(i) for i in items)
        scenes = sum(self.is_break(i) for i in items)
        dropped = sum(self.tree.set(i, "inc") == DROPPED for i in items)
        others = len(items) - found - images - scenes
        text = (convert.counted(found, "capítulo detectado", "capítulos detectados") if found
                else "No se detectaron capítulos: el EPUB tendrá una sola sección")
        text += f", {convert.counted(others, 'subtítulo')}" if others else ""
        text += (f" y {convert.counted(images, 'ilustración', 'ilustraciones')}"
                 + (f" ({convert.counted(dropped, 'descartada')})" if dropped else "") if images else "")
        text += f" · {convert.counted(len(cut), 'sección', 'secciones')} del grupo en Quitar" if cut else ""
        twins_text = convert.counted(len(twins), "ilustración repetida descartada", "ilustraciones repetidas descartadas")
        text += f" · {twins_text}" if twins else ""
        pages = [str(page) for page, _, why in book.skipped if why == convert.TOC_SKIPPED]
        if book.toc:  # el índice impreso no se copia: se usa para encontrar y comprobar los capítulos
            text += f" · índice del PDF en la página {', '.join(pages)} ({convert.counted(len(book.toc), 'título')})"
        text += f" · {convert.counted(scenes, 'separador', 'separadores')}" if scenes else ""  # al final: si no cabe, se corta esto
        restored = restore(self.pdf, book) if self.pdf else Restored()
        loaded = self.load_review(restored=restored)
        if loaded:
            text = "Revisión anterior recuperada"
            if loaded == "moved":  # traslado por contenido: un cambio pudo caer en otro párrafo, que se revise
                text += " y trasladada a este análisis: comprueba los cambios (la original quedó en una copia .bak)"
            # Serie convertida antes de traducir: este tomo ya tenía revisión, pero sin glosario ni personajes; los de
            # otro tomo valen. Lo que el tomo tenga suyo no se toca
            shared = {name: value for name, value in restored.inherited.items() if not getattr(self, name)}
            if shared:
                self.apply_state(shared)
                text += " · glosario y personajes de la serie tomados de otro tomo"
        elif self.pdf:
            # Del mismo PDF pero de otro análisis (otra versión del programa): los cambios de texto van por número
            # de bloque y ya no encajan, pero los datos del libro (título, serie, glosarios, portada…) sí valen
            stale, backup = restored.stale, restored.backup
            if backup:  # delante: si la línea no cabe, se corta el recuento y no esto
                text = f"La revisión guardada no coincide con este análisis: copia en {backup.name} · {text}"
            if stale and book.origin and not stale.get("faithful"):
                # De cuando el EPUB se leía como un PDF: sus datos y opciones eran de aquella lectura (el autor con su
                # furigana pegado, el estilo de la app). Solo vale lo de la serie
                self.apply_state({k: v for k, v in stale.items() if k in SERIES_VOCAB + ("replacements",)})
                text = ("La revisión guardada era de la lectura anterior de este EPUB"
                        + (f": queda en {backup.name}" if backup else "") + "; se conservan el glosario y los reemplazos")
            elif stale:
                self.apply_state(stale)
                self.description = stale.get("description", "")
                if stale.get("cover"):
                    try:
                        self.set_cover(stale["cover"])
                    except Exception:
                        pass  # la imagen de portada ya no existe: se queda la del PDF
                text = ("La revisión guardada no coincide con este análisis: se conservan los datos del libro"
                        + (f"; los cambios de texto y de la lista quedan en {backup.name}" if backup else ""))
            elif restored.inherited:
                self.apply_state(restored.inherited)
                text += " · datos de la serie tomados de otro tomo"
        self.history = []  # lo recuperado no se deshace
        self.status.setText(text)
        self.update_header()
        self.update_cover()
        start = self.first_row()
        if start and not self.tree.selection():  # la vista previa sale sola, sin esperar a que se elija un título
            self.tree.selection_set(start)
            self.tree.see(start)

    def generate(self):
        folder = self.settings.get("out_folder") or ""
        chosen = filedialog.asksaveasfilename(filetypes=[("EPUB", "*.epub")],
                                              initialdir=folder if folder and Path(folder).is_dir() else self.pdf.parent,
                                              initialfile=_epub_name(self.out_name(), self.kepub_var.get()))
        out = _epub_name(chosen, self.kepub_var.get())  # sin extensión, o .kepub.epub para el Kobo
        if not chosen or not qtk.confirm_name(chosen, out):
            return
        if Path(out).resolve() == Path(self.pdf).resolve():  # el EPUB abierto: se lee mientras se escribe
            messagebox.showerror("Generar EPUB", "Ese es el EPUB original: elige otro nombre.")
            return
        chapters, removed, breaks = self.prepare_output()
        self.status.setText("Generando EPUB…")
        self.run(_write_book_epub, (self.book, chapters, out, removed, self.write_options(breaks), self.unused_removed),
                 lambda result: self.saved(out, result[0], unused_total=result[1]), report=True, busy="Generando EPUB…",
                 partial=[convert.partial_path(out)])

    def fill_pdf_menu(self):
        """«PDF ▾»: el tamaño preferido (Opciones → PDF) primero."""
        labels = {"A5": "A5, para leer o imprimir", "e-reader 6″": "e-reader 6″", "A4": "A4"}
        preferred = self.pdf_size_var.get()
        self.pdf_menu.clear()
        for size in sorted(labels, key=lambda s: s != preferred):
            mark = " (preferido)" if size == preferred else ""
            self.pdf_menu.addAction(f"Generar PDF ({labels[size]}){mark}…", lambda size=size: self.generate_pdf(size))

    def generate_pdf(self, size):
        """«PDF ▾»: el libro maquetado en PDF al tamaño elegido (convert.PDF_SIZES), con las opciones del EPUB."""
        if not self.book:
            return
        chosen = filedialog.asksaveasfilename(filetypes=[("PDF", "*.pdf")], initialdir=self.pdf.parent,
                                              initialfile=f"{_out(self.pdf).name} ({size}).pdf")
        out = chosen if chosen.lower().endswith(".pdf") else chosen + ".pdf"
        if not chosen or not qtk.confirm_name(chosen, out):
            return
        if Path(out).resolve() == Path(self.pdf).resolve():  # mismo nombre que el original: lo pisaría
            messagebox.showerror("Generar PDF", "Ese es el PDF original: elige otro nombre.")
            return
        chapters, removed, breaks = self.prepare_output()
        self.status.setText(f"Generando PDF {size}…")
        options = {**self.write_options(breaks), "whole_words": self.whole_words_var.get()}  # solo el PDF
        self.run(_write_pdf, (self.book, chapters, out, removed, options, size),
                 lambda problems: self.saved(out, problems), report=True, busy="Maquetando el PDF…",
                 partial=[convert.partial_path(out)])

    def export_docx(self):
        """Exporta el libro actual a un documento Word (.docx) editable."""
        if not self.book:
            return
        chosen = filedialog.asksaveasfilename(filetypes=[("Word", "*.docx")], initialdir=self.pdf.parent,
                                              initialfile=f"{self.out_name()}.docx")
        if not chosen:
            return
        out = chosen if chosen.lower().endswith(".docx") else chosen + ".docx"
        if not qtk.confirm_name(chosen, out):
            return
        if Path(out).resolve() == Path(self.pdf).resolve():
            messagebox.showerror("Exportar Word", "Ese es el archivo original: elige otro nombre.")
            return
        chapters, removed, breaks = self.prepare_output()
        self.status.setText("Exportando a Word…")
        self.run(_write_docx, (self.book, chapters, out, removed, self.write_options(breaks)),
                 lambda problems: self.saved(out, problems), report=True, busy="Exportando a Word…",
                 partial=[convert.partial_path(out)])

    def review_summary(self):
        """Herramientas → «Libros revisados con esta versión…»: los recientes con revisión, analizados de nuevo
        sin guardar nada, con lo que cambió en cada uno (mismos párrafos, revisión trasladada o apartada)."""
        pdfs = [p for p in self.settings.get("recent", []) if isinstance(p, str) and Path(p).is_file()
                and _read_review(p)]
        if not pdfs:
            messagebox.showinfo("Libros revisados", "Ningún libro reciente tiene una revisión guardada.")
            return

        def done(rows):
            text = "\n\n".join(f"• {name}: {what}" for name, what in rows) or "Nada que revisar."
            self.status.setText(f"Revisados {convert.counted(len(rows), 'libro', 'libros')} con esta versión")
            win, column = self.dialog("Libros revisados con esta versión")
            box = QPlainTextEdit(text)  # con scroll: veinte libros recientes no caben en un aviso
            box.setReadOnly(True)
            box.setMinimumSize(560, 320)
            column.addWidget(box, 1)
            column.addLayout(_row(1, qtk.button("Cerrar", win.close)))
            win.show()

        self.run(_review_summary, (pdfs,), done, report=True, busy="Revisando los libros con esta versión…")

    def export_annotated(self):
        """Una copia del PDF original con las correcciones del libro anotadas, para enviarlas al grupo de traducción."""
        if not self.book:
            return
        if self.book.origin or self.pdf.suffix.lower() != ".pdf" or not any(b.lines for b in self.book.blocks):
            messagebox.showinfo("PDF anotado", "Solo se puede anotar un libro abierto desde su PDF.")
            return
        chosen = filedialog.asksaveasfilename(filetypes=[("PDF", "*.pdf")], initialdir=self.pdf.parent,
                                              initialfile=f"{self.pdf.stem} (correcciones).pdf")
        if not chosen:
            return
        out = chosen if chosen.lower().endswith(".pdf") else chosen + ".pdf"
        if not qtk.confirm_name(chosen, out):
            return
        if Path(out).resolve() == Path(self.pdf).resolve():
            messagebox.showerror("PDF anotado", "Ese es el archivo original: elige otro nombre.")
            return

        def done(notes):
            self.status.setText(f"PDF anotado guardado: {convert.counted(notes, 'corrección', 'correcciones')}"
                                if notes else "PDF anotado guardado: el libro no tiene correcciones sobre el PDF")

        self.status.setText("Anotando el PDF…")
        self.run(_annotate, (self.book, str(self.pdf), out), done, report=True, busy="Anotando el PDF…",
                 partial=[convert.partial_path(out)])

    def export_text(self, markdown=False):
        """Exporta el libro actual a texto plano (.txt) o Markdown (.md)."""
        if not self.book:
            return
        ext, label = (".md", "Markdown") if markdown else (".txt", "Texto plano")
        chosen = filedialog.asksaveasfilename(filetypes=[(label, f"*{ext}")], initialdir=self.pdf.parent,
                                              initialfile=f"{self.out_name()}{ext}")
        if not chosen:
            return
        out = chosen if chosen.lower().endswith(ext) else chosen + ext
        if not qtk.confirm_name(chosen, out):
            return
        if Path(out).resolve() == Path(self.pdf).resolve():
            messagebox.showerror(f"Exportar {label}", "Ese es el archivo original: elige otro nombre.")
            return
        chapters, removed, breaks = self.prepare_output()
        self.status.setText(f"Exportando a {label}…")
        self.run(_write_text, (self.book, chapters, out, removed, self.write_options(breaks), markdown),
                 lambda problems: self.saved(out, problems), report=True, busy=f"Exportando a {label}…",
                 partial=[convert.partial_path(out)])

    def prepare_output(self):
        """Los datos de la ventana al libro y la revisión guardada antes de generar: (capítulos, quitados, separadores)."""
        for name in BOOK_FIELDS:
            if hasattr(self, f"{name}_var"):
                setattr(self.book, name, getattr(self, f"{name}_var").get().strip())
        self.book.title = self.book.title or self.pdf.stem
        self.book.description = self.description
        if self.cover_choice and self.cover_choice[0] == "text":  # con el título y la serie de ahora
            self.book.cover = convert.text_cover(self.book, style=self.cover_choice[1] or "Clásico")
        self.save_review()
        return _plan(self.book, self.rows())

    def out_name(self):
        """Nombre que propone «Generar EPUB» (Opciones → Salida): el del PDF, el título o «Serie - Volumen N»."""
        how = self.settings.get("out_name", OUT_NAMES[0])
        title, series, volume = (self.title_var.get().strip(), self.series_var.get().strip(),
                                 self.volume_var.get().strip())
        name = (title if how == OUT_NAMES[1] else f"{series} - Volumen {volume}" if how == OUT_NAMES[2] and series
                and volume else "")
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip(" .")  # lo que Windows no deja en un nombre
        return name or _out(self.pdf).name

    def write_options(self, breaks=()):
        """Opciones de write_epub según la ventana (ver _write_options)."""
        state = {name: var.get() for name, var in self.fields().items()}
        state["replacements"], state["alts"], state["template"] = self.replacements, self.alts, self.template
        return _write_options(state, breaks)

    def saved(self, out, problems=(), of_book=True, *, unused_total=None):
        """El EPUB o PDF out está escrito. of_book=False (el recopilatorio): no es el libro abierto, y sus avisos y
        su versión automática no van en él."""
        if of_book and self.book and self.pdf and str(out).lower().endswith(".epub") and Path(out).is_file():
            self.epub_output = str(Path(out).resolve())
            if unused_total is None:
                problems = self.reapply_unused(out, problems)
        self.progress.setValue(0)  # la barra llena se quedaba tras el aviso de guardado
        self.status.setText(f"Guardado: {Path(out).name}" + (" (con avisos)" if problems else ""))
        if not of_book:
            self.result_dialog(out, problems, of_book=False)
            return
        self.last_problems = list(problems)
        self.save_review()  # el panel de serie muestra los avisos del último EPUB
        low_out = str(out).lower()
        kind = ("PDF" if low_out.endswith(".pdf") else "Word" if low_out.endswith(".docx")
                else "Markdown" if low_out.endswith(".md") else "Texto" if low_out.endswith(".txt") else "EPUB")
        self.add_version(f"{kind} generado · {Path(out).name}", auto=True)  # lo publicado, para compararlo luego
        self.result_dialog(out, problems, unused_total=unused_total)

    def fill_recent(self):
        """Menú «Recientes» y, en la pantalla vacía, la biblioteca: los tomos de una misma serie juntos bajo su
        tarjeta de serie (library.shelves) y los demás sueltos; cada tomo con portada, nombre, PDF o EPUB, estado,
        capítulos revisados, nota de calidad y fecha de la última revisión."""
        self.recent_menu.clear()
        self.recent_list.clear()
        recent = [p for p in self.settings.get("recent", []) if isinstance(p, str)]
        for path in recent:
            self.recent_menu.addAction(Path(path).name, lambda p=path: self.open_path(p))
        shelf, loose = library.shelves(recent, self.library_memo)
        shown = []
        for series, volumes in shelf:
            odd = library.differences(volumes)
            self.add_recent_item(None, self.series_card(series, volumes, odd))
            for vol in volumes:
                shown.append(str(vol["path"]))
                self.add_recent_item(shown[-1], self.recent_card(vol["path"], vol, odd.get(vol["path"]), inner=True))
        for path in loose:
            shown.append(path)
            self.add_recent_item(path, self.recent_card(path))
        missing = [(p, str(_thumb_path(p))) for p in shown if p not in self.thumbs_tried and Path(p).is_file()
                   and not _thumb_path(p).is_file()]
        if missing and self.recent_thumbs is None:
            self.thumbs_tried.update(p for p, _ in missing)  # un archivo que no da miniatura no se reintenta
            self.recent_thumbs = _start_thumbs(missing)
            if self.recent_thumbs:
                qtk.after(300, self.wait_thumbs)
        self.recent_list.setVisible(bool(recent))
        self.recent_empty.setVisible(not recent)
        if not recent:
            self.recent_menu.addAction("(ninguno)").setEnabled(False)

    def add_recent_item(self, path, card):
        """Una fila de la biblioteca; path None: la tarjeta de una serie, que no abre nada al pulsarla."""
        item = QListWidgetItem()
        item.setData(Qt.ItemDataRole.UserRole, path)
        if path:
            item.setToolTip(path)
        else:
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        # Ancho 0: Qt encaja la tarjeta al viewport y el título largo se recorta antes del distintivo PDF/EPUB
        item.setSizeHint(QSize(0, card.sizeHint().height()))
        self.recent_list.addItem(item)
        self.recent_list.setItemWidget(item, card)

    def series_card(self, series, volumes, odd):
        """Cabecera de una serie en la biblioteca: cuántos tomos, capítulos revisados, EPUB desfasados y tomos con
        otro diseño, con «Regenerar desfasados» e «Igualar diseño»."""
        colors = theme.colors(self.dark)
        stale = [v["path"] for v in volumes if v["status"] == library.STALE]
        done, total = sum(v["done"] for v in volumes), sum(v["total"] for v in volumes)
        parts = [convert.counted(len(volumes), "tomo")] + ([f"✓ {done}/{total} capítulos"] if total else [])
        if stale:
            parts.append(f'<span style="color:{colors["warn"]}">'
                         f'{convert.counted(len(stale), "EPUB desfasado", "EPUB desfasados")}</span>')
        if odd:
            parts.append(f'<span style="color:{colors["warn"]}">'
                         f'{convert.counted(len(odd), "tomo con otro diseño", "tomos con otro diseño")}</span>')
        name = StatusLabel(series)
        bold = QFont(name.font())
        bold.setWeight(QFont.Weight.Bold)
        name.setFont(bold)
        name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        line = QLabel(" · ".join(parts))
        line.setObjectName("muted")
        line.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        redo = qtk.button(f"Regenerar desfasados ({len(stale)})" if stale else "EPUB al día",
                          lambda: self.regenerate_stale(series, stale))
        redo.setEnabled(bool(stale))
        redo.setToolTip("Vuelve a escribir los EPUB más viejos que su revisión, cada uno con lo revisado")
        menu = QMenu()
        for vol in volumes:
            if vol["stamp"] is not None:
                menu.addAction(f"Copiar el diseño de «{vol['path'].stem}» a los demás",
                               lambda v=vol: self.align_series(series, v["path"], volumes))
        same = qtk.menu_button("Igualar diseño", menu)
        same.setEnabled(len([v for v in volumes if v["stamp"] is not None]) > 1)
        same.setToolTip("Estilo, separador, letras, títulos, recuadros, notas, índice y CSS iguales en toda la serie"
                        + ("\n" + "\n".join(f"{p.stem}: {', '.join(n)}" for p, n in odd.items()) if odd else ""))
        layout = QVBoxLayout()  # los botones debajo: al lado cortaban el nombre de la serie en el panel estrecho
        layout.setContentsMargins(6, 10, 6, 4)
        layout.setSpacing(4)
        layout.addWidget(name)
        layout.addWidget(line)
        layout.addLayout(_row(redo, same, 1, spacing=8))
        card = QWidget()
        card.setLayout(layout)
        card.menu = menu  # vive con la tarjeta
        return card

    def regenerate_stale(self, series, pdfs):
        """Reescribe en lote los EPUB de la serie más viejos que su revisión (_batch: cada uno con su revisión)."""
        if not pdfs:
            return
        self.save_review()
        self.run(_batch, ([str(p) for p in pdfs], self.new_book_options()),
                 lambda results: (self.batch_done(results, title=f"Serie · {series}"), self.fill_recent()),
                 report=True, busy="Convirtiendo…", partial=_batch_partials(pdfs))

    def align_series(self, series, source, volumes):
        """Copia el diseño de un tomo a los demás de la serie (library.align); sus EPUB quedan desfasados."""
        targets = [v["path"] for v in volumes if v["path"] != source and v["stamp"] is not None
                   and not (self.book and self.pdf and Path(self.pdf) == v["path"])]
        if not targets or not messagebox.askyesno(
                "Igualar diseño", f"Se copiará el diseño de «{source.stem}» (estilo, separador, letras, títulos, "
                f"recuadros, notas, índice y CSS) a {convert.counted(len(targets), 'tomo')} más de «{series}».\n\n"
                "Cada revisión se guarda antes en un .bak. ¿Seguir?"):
            return
        changed = library.align(source, targets)
        self.fill_recent()
        messagebox.showinfo("Igualar diseño", (
            f"{convert.counted(len(changed), 'tomo')} con el diseño de «{source.stem}». Sus EPUB quedan desfasados: "
            "«Regenerar desfasados» los vuelve a escribir.") if changed else "Todos los tomos ya tenían ese diseño.")

    def recent_card(self, path, info=None, odd=None, inner=False):
        """Tarjeta de un tomo de la biblioteca. La portada es la miniatura guardada al abrirlo (save_thumb): abrir
        cada PDF al arrancar para sacarla sería lento. info: el tomo (library.volume); odd: en qué difiere su diseño
        del de la serie; inner: va bajo la tarjeta de su serie (sangrada)."""
        path, colors = Path(path), theme.colors(self.dark)
        found = path.is_file()
        info = info or (library.volume(path, self.library_memo) if found else None)
        status = info["status"] if info else "No se encuentra"
        color = {"EPUB generado": colors["ok"], "Sin empezar": colors["muted"], "No se encuentra": colors["warn"]}.get(
            status, theme.level_colors(self.dark)["Revisar"])
        card = QWidget()
        thumb = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        thumb.setFixedSize(44, 62)
        pixmap = QPixmap(str(_thumb_path(path))) if _thumb_path(path).is_file() else QPixmap()
        if pixmap.isNull():
            thumb.setText(theme.ICONS["doc"])
            thumb.setStyleSheet(f"font-size: 20pt; background: {colors['base']}; border: 1px solid {colors['line']};")
        else:
            thumb.setPixmap(pixmap.scaled(44, 62, Qt.AspectRatioMode.KeepAspectRatio,
                                          Qt.TransformationMode.SmoothTransformation))
        name = StatusLabel(path.stem)
        name.setToolTip(str(path))
        bold = QFont(name.font())
        bold.setWeight(QFont.Weight.DemiBold)
        name.setFont(bold)
        # Maximum + minimumSizeHint ancho 0: pegado al distintivo en títulos cortos y recortado con «…» en los largos
        name.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        suffix = path.suffix.lower()
        tag = "CARPETA" if path.is_dir() else ebook_kind(path) or (
            "EPUB" if suffix == ".epub" else "WORD" if suffix in (".docx", ".doc")
            else "MD" if suffix in (".md", ".markdown") else "TXT" if suffix == ".txt"
            else "HTML" if suffix in (".html", ".htm") else "PDF")
        kind = QLabel(tag)  # Maryoku 01: el PDF y su EPUB, no repetidos
        kind.setStyleSheet(f"color: {colors['muted']}; border: 1px solid {colors['line']}; border-radius: 3px; "
                           "padding: 0 4px; font-size: 8pt;")
        kind.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        when = ""
        if found and _review_path(path).is_file():
            when = f" · revisado el {datetime.fromtimestamp(_review_path(path).stat().st_mtime):%d/%m/%Y}"
        if info and info["total"]:
            when = f" · ✓ {info['done']}/{info['total']}" + when
        if info and info["score"] is not None:
            when = f" · nota {info['score']}" + when
        state = QLabel(f'<span style="color:{color}">●</span> {html.escape(status)}{when}')
        state.setObjectName("muted")
        state.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addLayout(_row(name, kind, 1, spacing=6))
        texts.addWidget(state)
        if odd:
            other = QLabel(f'<span style="color:{colors["warn"]}">{theme.ICONS["warn"]} Otro diseño que la serie: '
                           f'{html.escape(", ".join(odd))}</span>')
            other.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            texts.addWidget(other)
        texts.addStretch(1)
        layout = _row(thumb, texts, margins=(26 if inner else 6, 6, 10, 6), spacing=10)
        layout.setStretch(1, 1)
        card.setLayout(layout)
        return card

    def wait_thumbs(self):
        """Al acabar las miniaturas, las tarjetas las muestran (si sigue la pantalla de inicio)."""
        if self.closed or self.recent_thumbs is None:
            return
        if self.recent_thumbs.is_alive():
            qtk.after(300, self.wait_thumbs)
            return
        self.recent_thumbs = None
        if self.book is None:
            self.fill_recent()

    def recent_context(self, pos):
        """Clic derecho en un reciente: abrir su carpeta o quitarlo de la lista (el archivo no se toca)."""
        item = self.recent_list.itemAt(pos)
        path = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not path:
            return
        menu = QMenu(self.recent_list)
        menu.addAction("Abrir carpeta", lambda: self.open_external(path, folder=True)).setEnabled(Path(path).exists())
        menu.addAction("Quitar de recientes", lambda: self.forget_recent(path))
        menu.popup(self.recent_list.viewport().mapToGlobal(pos))
        self.recent_popup = menu

    def forget_recent(self, path):
        self.settings["recent"] = [p for p in self.settings.get("recent", []) if p != path]
        self.save_settings()
        self.fill_recent()

    def save_thumb(self):
        """Miniatura de la portada del libro abierto para su tarjeta de recientes."""
        if not (self.book and self.pdf and self.book.cover):
            return
        image = QImage.fromData(self.book.cover)
        if image.isNull():
            return
        target = _thumb_path(self.pdf)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            image.scaledToHeight(124, Qt.TransformationMode.SmoothTransformation).save(str(target), "JPG", 85)
        except OSError:
            pass  # sin miniatura, la tarjeta muestra el icono

    def convert_folder(self):
        """Genera un EPUB junto a cada libro compatible de la carpeta."""
        folder = filedialog.askdirectory(initialdir=self.settings.get("folder"))
        if not folder:
            return
        self.save_review()  # el PDF abierto también se convierte con lo revisado hasta ahora
        candidates = _sources(folder, include_outputs=True)
        pdfs, omitted, generated = _batch_sources(candidates)
        existing = [p for p in pdfs if _has_epub(p)]
        if existing:
            answer = messagebox.askyesnocancel(
                "Convertir carpeta", f"{len(existing)} de {len(pdfs)} libros ya tienen su EPUB.\n\n"
                "Sí: reemplazarlos · No: convertir solo los que faltan")
            if answer is None:
                return
            if not answer:
                # Una salida que no se vaya a reemplazar puede ser un EPUB de entrada.
                copies = {Path(_epub_name(_out(p), kepub)) for p in candidates if p.suffix.lower() == ".epub"
                          for kepub in (False, True)}
                candidates = [p for p in candidates if p not in copies and not _has_epub(p)
                              and (p not in generated or zipfile.is_zipfile(p))]
                pdfs, omitted, _ = _batch_sources(candidates)
        if not pdfs:
            messagebox.showinfo("Convertir carpeta", "No hay libros compatibles que convertir en esa carpeta.")
            return
        options = self.new_book_options()
        self.run(_batch, ([str(p) for p in pdfs], options), lambda results: self.batch_done(results, folder, omitted=omitted),
                 report=True, busy="Convirtiendo…", partial=_batch_partials(pdfs))

    def batch_done(self, results, folder=None, title="Convertir carpeta", *, omitted=()):
        self.progress.setValue(0)
        failed = [f"{name}: {error}" for name, error, _ in results if error]
        warned = [f"{name}: {problems[0]}" + (f" (y {len(problems) - 1} más)" if len(problems) > 1 else "")
                  for name, _, problems in results if problems]
        self.status.setText(f"{len(results) - len(failed)} de {len(results)} EPUB generados")
        if failed or warned or omitted:
            parts = (["No se pudieron convertir:\n" + "\n".join(failed)] if failed else []) + \
                    (["Generados con avisos:\n" + "\n".join(warned)] if warned else [])
            if omitted:
                parts.append("Omitidos por compartir la salida EPUB:\n"
                             + "\n".join(f"{source.name} (se eligió {chosen.name})" for source, chosen in omitted))
            messagebox.showwarning(title, "\n\n".join(parts))
        else:
            messagebox.showinfo(title, f"{len(results)} EPUB generados junto a los originales.")
        if folder:
            self.result_dialog(folder)

    def watch_folder(self):
        """Activa o desactiva la carpeta vigilada directamente, sin pasar por Opciones."""
        if self.watch:
            if messagebox.askyesno("Carpeta vigilada", f"Se está vigilando:\n{self.watch}\n\n¿Dejar de vigilarla?"):
                self.set_watch("")
                self.save_settings()
            return
        folder = self.ask_folder()
        if folder:
            self.set_watch(folder)
            self.save_settings()
            messagebox.showinfo("Carpeta vigilada", f"Mientras esta ventana esté abierta, cada libro nuevo de\n{folder}\n"
                                "se convierte junto al original, con su revisión o las opciones de su serie.\n\n"
                                "Para los libros que ya están en la carpeta, usa «Convertir carpeta…».")

    def set_watch(self, folder):
        # Lo que ya hay al activarla no se toca: solo lo que llegue después
        self.watch, self.watch_sizes = folder, {}
        self.watch_skip = {str(p) for p in _sources(folder)} if folder else set()
        self.settings["watch"] = folder
        self.status.setText(f"Vigilando {folder}" if folder else "Carpeta vigilada desactivada")

    def poll_watch(self):
        """Convierte los PDF nuevos de la carpeta vigilada, salvo si la ventana está ocupada con otro trabajo."""
        if not self.watch or self.done or not Path(self.watch).is_dir():
            return
        ready, self.watch_sizes = ready_books(self.watch, self.watch_sizes, self.watch_skip)
        if ready:
            self.watch_skip.update(ready)  # un PDF que falla no se reintenta en cada vuelta
            options = self.new_book_options()
            self.run(_batch, (ready, options), self.watch_done, report=True, busy="Carpeta vigilada:",
                     partial=_batch_partials(ready))

    def watch_done(self, results):
        """Sin ventanas emergentes: la conversión pasa sola, quizá con el usuario en otra cosa."""
        self.progress.setValue(0)
        failed = [name for name, error, _ in results if error]
        warned = [name for name, error, problems in results if problems and not error]
        text = f"Carpeta vigilada: {len(results) - len(failed)} EPUB nuevo(s) ({datetime.now():%H:%M})"
        if warned:
            text += " · con avisos: " + ", ".join(warned)
        if failed:
            text += " · no se pudo: " + ", ".join(failed)
        self.status.setText(text)

    def omnibus(self):
        """Volumen recopilatorio: varios PDF (en orden de nombre) en un solo EPUB (ver _omnibus)."""
        if self.done:  # trabajo en curso: el menú no se desactiva como los botones
            return
        formats = " ".join("*" + ext for ext in (".pdf", ".epub", ".docx") + EBOOK_EXTS)
        paths = filedialog.askopenfilenames(filetypes=[("Libros compatibles", formats)],
                                            initialdir=self.settings.get("folder"),
                                            title="Tomos del recopilatorio")
        if len(paths) < 2:
            if paths:
                messagebox.showinfo("Volumen recopilatorio", "Elige al menos dos tomos.")
            return
        pdfs = sorted(paths)
        chosen = filedialog.asksaveasfilename(filetypes=[("EPUB", "*.epub")], initialdir=Path(pdfs[0]).parent,
                                              initialfile=_epub_name("Recopilatorio", self.kepub_var.get()))
        out = _epub_name(chosen, self.kepub_var.get())
        if not chosen or not qtk.confirm_name(chosen, out):
            return
        self.save_review()  # el tomo abierto entra con lo revisado hasta ahora
        options = self.new_book_options()
        options["replacements"] = self.replacements
        self.run(_omnibus, (pdfs, out, options), lambda problems: self.saved(out, problems, of_book=False), report=True,
                 busy="Preparando el recopilatorio…", partial=[convert.partial_path(out)])
