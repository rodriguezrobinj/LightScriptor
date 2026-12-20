"""Lee, migra y aplica las revisiones guardadas junto al libro."""

import contextlib
import dataclasses
import glob
import hashlib
import json
import os
import shutil
from datetime import datetime
from lnc.editor.texteditor import WORK_KEYS
from lnc.motor import convert
from lnc.qt import qtk
from lnc.qt.qtk import messagebox
from lnc.util import sidefiles
from lnc.util.sidefiles import images as _images
from lnc.ventana import versions
from lnc.sesion.migrate import anchors_match, build_anchors, migrate_by_anchors
from lnc.sesion.review import (_fingerprint, _fit_review, _grammar_path, _inherited, _match_review,
                               _migrate_dropped, _migrate_review, _read_review, _remember_series, _replay,
                               _review_for, _review_path, _same_pdf, _series_path, _series_store, _set_aside,
                               _swap_image, _valid_snippets)
from lnc.sesion.rows import ON
from pathlib import Path
from .chapters import _new_row_kinds
from .constants import BLOCK_TOOLS, FONT_CHOICES, INHERITED, KIND_TAG, MORE_FIELDS
from .paths import _font_file, _stored_image
from .profiles import _learn


AUTOSAVE_MS = 2000  # la revisión se guarda sola este tiempo después del último cambio


class ReviewMixin:
    """Guarda la revisión, deshace cambios y restaura versiones."""

    def remember(self, change):
        """Apunta un cambio para Ctrl+Z y guarda la revisión poco después (autosave)."""
        self.history.append(change)
        self.autosave()

    def autosave(self):
        """Guarda la revisión 2 s después del último cambio: una ventana cerrada de golpe (corte de luz, el
        Administrador de tareas) ya no pierde lo revisado, y varios cambios seguidos son una sola escritura."""
        if self.autosave_timer:
            qtk.cancel(self.autosave_timer)
        self.autosave_timer = qtk.after(AUTOSAVE_MS, self.autosaved)

    def autosaved(self):
        self.autosave_timer = None
        if not self.closed:
            self.save_review()

    def update_reviewed(self):
        """Cabecera de la columna ✓: capítulos revisados de los que hay («✓ 12/30»). De paso, las flechas de
        pertenencia de la columna Tipo y los avisos del índice impreso: tras cualquier cambio de tipo se pasa por aquí."""
        self.link_rows()
        chapters = [i for i in self.tree.get_children() if self.tree.set(i, "inc") == ON]
        active = tuple((i, self.tree.set(i, "title")) for i in chapters)
        if self.book and (self.book.toc or active != getattr(self, "_quality_chapters", None)):
            self._quality_chapters = active
            self.update_quality()
        done = sum(bool(self.tree.set(i, "ok")) for i in chapters)
        column = self.tree.columns.index("ok")
        self.tree.headerItem().setText(column, f"✓ {done}/{len(chapters)}" if chapters else "✓")
        # «✓ 0/10» solo no decía qué cuenta; el editor lo llama igual: «Revisado»
        self.tree.headerItem().setToolTip(column, f"Revisados: {done} de {convert.counted(len(chapters), 'capítulo')} "
                                                  "(tecla R o «Revisado» en el editor)")
        return done, len(chapters)

    def toggle_reviewed(self):
        """R: marca el título elegido como revisado y pasa al siguiente capítulo sin revisar; si ya lo estaba,
        lo desmarca."""
        selected = self.tree.selection()
        if not self.book or not selected or not self.is_title(selected[0]):
            return
        item = selected[0]
        mark = "" if self.tree.set(item, "ok") else "✓"
        self.tree.set(item, "ok", mark)
        self.autosave()
        done, total = self.update_reviewed()
        self.status.setText(f"Capítulos revisados: {done} de {total}")
        items = self.tree.get_children()
        following = next((i for i in items[items.index(item) + 1:]
                          if self.tree.set(i, "inc") == ON and not self.tree.set(i, "ok")), None)
        if mark and following:
            self.tree.selection_set(following)
            self.tree.see(following)

    def undo(self, _=None):
        """Ctrl+Z: deshace el último cambio: tipo o título de una fila, títulos corregidos de golpe o
        un texto editado (vuelve la copia de los bloques y de la lista de antes)."""
        if not self.history:
            return
        change = self.history.pop()
        self.autosave()
        if isinstance(change, dict):
            self.book.blocks, self.book.candidates = change["blocks"], change["candidates"]
            del self.edits[change["edits"]:]
            self.fill_tree(change["rows"])
            # Lista vacía, o la fila elegida era la de una página añadida que ya no está: nada que volver a elegir
            if change["item"] is None or not self.tree.exists(change["item"]):
                return
            change = [self.row_state(change["item"])]
        for item, kind, title in change:
            self.tree.set(item, "inc", kind)
            self.tree.item(item, tags=(KIND_TAG[kind],))
            self.tree.set(item, "title", title)
        self.update_reviewed()
        self.tree.selection_set(change[-1][0])
        self.tree.see(change[-1][0])
        self.update_preview()

    def fields(self):
        """Campos de la ventana que se guardan en la revisión."""
        return {"title": self.title_var, "author": self.author_var, "series": self.series_var,
                "volume": self.volume_var, "publisher": self.publisher_var, "translator": self.translator_var,
                "illustrator": self.illustrator_var, "proofreader": self.proofreader_var, "editor": self.editor_var,
                "original_title": self.original_title_var, "subjects": self.subjects_var, "date": self.date_var,
                "lang": self.lang_var, "style": self.style_var, "separator": self.separator_var,
                "separator_icon": self.separator_icon_var, "separator_color": self.separator_color_var,
                "typography": self.typography_var, "shrink": self.shrink_var, "shrink_size": self.shrink_size_var,
                "credits": self.credits_var, "gray": self.gray_var, "trim": self.trim_var, "font": self.font_var,
                "font_file": self.font_file_var, "epub2": self.epub2_var, "reading": self.reading_var, "profile": self.profile_var,
                "horizontal": self.horizontal_var,
                "contents": self.contents_var, "toc_style": self.toc_style_var, "toc_subtitles": self.toc_subtitles_var,
                "toc_title": self.toc_title_var, "toc_nav_subtitles": self.toc_nav_subtitles_var,
                "toc_heading_align": self.toc_heading_align_var, "toc_sub_layout": self.toc_sub_layout_var,
                "toc_sub_style": self.toc_sub_style_var, "toc_reading_format": self.toc_reading_format_var,
                "toc_reading_total": self.toc_reading_total_var, "toc_inc_synopsis": self.toc_inc_synopsis_var,
                "toc_inc_credits": self.toc_inc_credits_var, "toc_inc_front_imgs": self.toc_inc_front_imgs_var,
                "toc_inc_notes": self.toc_inc_notes_var,
                "full_page": self.full_page_var,
                "autocase": self.autocase_var, "kepub": self.kepub_var,
                "hyphenate": self.hyphenate_var, "indent_all": self.indent_all_var, "whole_words": self.whole_words_var, "pdf_size": self.pdf_size_var,
                **{name: getattr(self, f"{name}_var") for name, _ in MORE_FIELDS},
                "title_image": self.title_image_var, "synopsis": self.synopsis_var, "endnotes": self.endnotes_var,
                "note_style": self.note_style_var, "title_style": self.title_style_var, "heading_font": self.heading_font_var,
                "heading_font_file": self.heading_font_file_var, "box_style": self.box_style_var, "logo": self.logo_var}

    def rows(self):
        return {item: [self.tree.set(item, "inc"), self.tree.set(item, "title"), self.tree.set(item, "ok")]
                for item in self.tree.get_children()}

    def review_state(self):
        """Lo que se guarda del trabajo en este libro: en la revisión y en cada versión."""
        state = {name: var.get() for name, var in self.fields().items()}
        state.update(blocks=self.analyzed, edits=self.edits, description=self.description, cover=self.cover_choice,
                     replacements=self.replacements, rows=self.rows(), problems=self.last_problems, words=self.words,
                     glossary=self.glossary, tr_glossary=self.tr_glossary, snippets=self.snippets,
                     ignored=self.ignored, comments=self.comments, marks=self.marks,
                     alts=self.alts, tr_notes=self.tr_notes, editor_at=self.editor_at, work=self.work,
                     editor_history=self.editor_history,
                     css_overrides=(self.text_editor.saved_css_overrides() if self.text_editor
                                    else dict(getattr(self.book, "css_overrides", None) or {})),
                     score=self.book_score, template=self.template,
                     faithful=bool(getattr(self.book, "origin", "")),  # revisión del EPUB leído por su HTML
                     threshold=getattr(self.book, "threshold", convert.PARAGRAPH_SCORE))  # el del análisis: al reabrir, los mismos párrafos
        raw_pristine = getattr(self, "pristine", None)
        pristine = raw_pristine[0] if isinstance(raw_pristine, (tuple, list)) and raw_pristine else ()
        state["anchors"] = build_anchors(self.book, pristine, state["rows"], self.edits, self.editor_at,
                                         cache=self.anchor_cache)
        return state

    def save_review(self):
        """Guarda la revisión del libro abierto. False si no se pudo (el motivo queda en la línea de estado)."""
        if not (self.book and self.pdf):
            return True
        state = self.review_state()
        try:
            state["pdf"] = _fingerprint(self.pdf)
            sidefiles.write_json(_review_path(self.pdf), state)
            _remember_series(state)
            self.save_thumb()  # la portada elegida, para la tarjeta de recientes
        except OSError as e:  # PDF borrado, carpeta de solo lectura, OneDrive bloqueándolo: el trabajo en curso sigue
            self.status.setText(f"No se pudo guardar la revisión: {e.strerror or e}")
            return False
        return True

    def apply_state(self, state):
        """Pone en la ventana los campos y reemplazos de una revisión guardada (o heredada)."""
        for name, var in self.fields().items():
            if name in state:
                try:
                    var.set(state[name])
                except (ValueError, TypeError):
                    pass  # valor mal escrito a mano en el .json
        if self.profile_var.get() == "Celular":  # nombre anterior unificado en «Móvil»
            self.profile_var.set("Móvil")
        if self.style_var.get() not in convert.STYLES and self.style_var.get() != convert.ORIGINAL:  # .json a mano
            self.style_var.set("Clásico")
        if self.title_style_var.get() not in convert.TITLE_STYLES:
            self.title_style_var.set("Según el estilo")
        if self.toc_style_var.get() not in convert.TOC_STYLES:
            self.toc_style_var.set("Clásico")
        if self.toc_nav_subtitles_var.get() not in convert.TOC_NAV_CHOICES:
            self.toc_nav_subtitles_var.set("Igual que la página")
        if self.toc_heading_align_var.get() not in convert.TOC_ALIGN_CHOICES:
            self.toc_heading_align_var.set("Según el diseño")
        if self.toc_sub_layout_var.get() not in convert.TOC_SUB_LAYOUT_CHOICES:
            self.toc_sub_layout_var.set("Según el diseño")
        if self.toc_sub_style_var.get() not in convert.TOC_SUB_STYLE_CHOICES:
            self.toc_sub_style_var.set("Según el diseño")
        if self.toc_reading_format_var.get() not in convert.TOC_READING_FORMATS:
            self.toc_reading_format_var.set("Junto al título")
        if not str(self.toc_title_var.get() or "").strip():
            self.toc_title_var.set("Contenido")
        self.separator_var.set(convert.separator_choice(self.separator_var.get()))  # «Original del PDF» de antes
        self.separator_color_var.set(convert.separator_color_value(self.separator_color_var.get()))
        if not _font_file(self.font_file_var.get()):  # ruta de red o que no es una fuente: ni se mira
            self.font_file_var.set("")
        font, path = self.font_var.get(), Path(self.font_file_var.get())
        if font not in FONT_CHOICES or font == "Otra…":
            if self.font_file_var.get() and path.name == font and path.is_file():
                self.show_font(font)
            else:
                self.font_var.set("Del lector")
                self.status.setText(f"No se encontró la fuente {font}: se usa la del lector.")
        self.font_last = self.font_var.get()
        if "template" in state:
            self.template = convert.clean_template(state["template"])
        try:
            self.replacements = [[str(a), str(b)] for a, b in state["replacements"]]
        except (KeyError, TypeError, ValueError):
            pass  # sin reemplazos guardados, o mal escritos a mano
        if isinstance(state.get("words"), list):
            self.words = [str(w) for w in state["words"]]
        if isinstance(state.get("glossary"), list):
            self.glossary = [str(w) for w in state["glossary"]]
        if isinstance(state.get("tr_glossary"), list):
            self.tr_glossary = [[str(a), str(b)] for a, b in (p for p in state["tr_glossary"]
                                                               if isinstance(p, list) and len(p) == 2)]
        valid_snippets = _valid_snippets(state.get("snippets"))
        if valid_snippets is not None:
            self.snippets = valid_snippets
        if isinstance(state.get("tr_notes"), str):
            self.tr_notes = state["tr_notes"]

    def load_review(self, state=None):
        """Recupera la revisión guardada de este PDF, o la de una versión (state). False si no hay o si el PDF
        cambió desde entonces; "moved" si se trasladó desde otro análisis (sus cambios pueden haber caído en otro
        sitio: la ventana lo dice)."""
        moved, from_disk = False, state is None
        if state is None:
            saved = _read_review(self.pdf) if self.pdf else None
            state = _match_review(saved, self.book)
            moved = bool(state) and state is not saved
        if not state:
            return False
        if moved:  # revisión del análisis de antes, trasladada: la original queda en .bak y se guarda la de ahora
            try:
                shutil.copy2(_review_path(self.pdf), sidefiles.backup(_review_path(self.pdf)))
                sidefiles.write_json(_review_path(self.pdf), state)
            except OSError:
                pass  # se vuelve a trasladar la próxima vez
        samples = []
        self.edits = _replay(self.book, state, samples)
        if from_disk and samples and not self.book.origin:  # lo que sus correcciones enseñan, al perfil del grupo
            _learn(self.pdf, samples)
        if from_disk and not moved and len(self.edits) < len(state.get("edits") or []):
            # Un cambio que ya no encaja corta la lista: el próximo guardado perdería los de después; quedan en .bak
            # (una vez: abrir el libro de nuevo sin cambiar nada no llena la carpeta de copias iguales)
            review = _review_path(self.pdf)
            with contextlib.suppress(OSError):
                data = review.read_bytes()
                if not any(old.read_bytes() == data for old in review.parent.glob(glob.escape(review.name) + "*.bak")):
                    shutil.copy2(review, sidefiles.backup(review))
        self.fill_tree({}, defaults=_new_row_kinds(self.book, state["rows"]))
        for item, row in state["rows"].items():
            if not isinstance(row, list) or len(row) < 2:  # una fila rota (a mano, otra versión) no impide abrir
                continue
            kind, title, *done = row
            if self.tree.exists(item) and kind in self.cycle(item):
                self.set_kind(item, kind, ask=False)
                self.tree.set(item, "title", title)
                self.tree.set(item, "ok", done[0] if done else "")
        self.update_reviewed()
        self.apply_state(state)
        if "profile" in state:  # el aparato va en los ajustes de la app, no en la revisión: sin esto quedaba el de antes
            self.sync_device()
        self.description = state.get("description", "")
        self.last_problems = state.get("problems")
        self.ignored = state["ignored"] if isinstance(state.get("ignored"), list) else []
        self.alts = {str(k): str(v) for k, v in state["alts"].items()} if isinstance(state.get("alts"), dict) else {}
        if isinstance(state.get("css_overrides"), dict):
            self.book.css_overrides = {str(k): str(v) for k, v in state["css_overrides"].items()
                                       if isinstance(v, str)}
        self.comments = [c for c in state.get("comments", []) if isinstance(c, dict)  # el .json se edita a mano
                         and isinstance(c.get("note"), str) and isinstance(c.get("text"), str)]
        self.marks = [{"k": m["k"] if isinstance(m.get("k"), int) else -1, "text": m["text"],
                       "page": m["page"] if isinstance(m.get("page"), int) else 0, "note": str(m.get("note") or "")}
                      for m in state.get("marks", []) if isinstance(m, dict) and isinstance(m.get("text"), str)]
        history = state.get("editor_history")
        self.editor_history = dict(history) if isinstance(history, dict) else {}  # history_entry valida cada una
        at = state.get("editor_at")
        self.editor_at = at if isinstance(at, int) and not isinstance(at, bool) else None
        work = state.get("work") if isinstance(state.get("work"), dict) else {}
        self.work = {str(day): {key: w[key] for key in WORK_KEYS if isinstance(w.get(key), (int, float))}
                     for day, w in work.items() if isinstance(w, dict)}
        if state.get("cover"):
            try:
                self.set_cover(state["cover"])
            except Exception:
                pass  # la imagen de portada ya no existe: se queda la del PDF
        self.update_quality()  # sin los avisos ignorados
        return "moved" if moved else True

    def add_version(self, name, auto=False):
        """Guarda lo de ahora como versión. Una automática igual que la última (sin contar los avisos) no se repite.
        True si lo de ahora queda guardado en las versiones; False si no se pudo escribir, con aviso."""
        if not (self.book and self.pdf):
            return False
        try:
            state = json.loads(json.dumps(self.review_state() | {"pdf": _fingerprint(self.pdf)}))
            saved, backup = versions.load(self.pdf)
            if backup:
                self.status.setText(f"El archivo de versiones estaba dañado: copia en {backup.name}")
            same = [{k: v for k, v in s.items() if k not in versions.NOISE} for s in (saved[-1]["state"], state)] \
                if saved else None
            if auto and same and same[0] == same[1]:
                return True
            versions.append(self.pdf, {"name": name, "date": datetime.now().isoformat(timespec="seconds"),
                                       "auto": auto, "state": state})
        except OSError as e:
            self.status.setText(f"No se pudo guardar la versión: {e.strerror or e}")
            return False
        return True

    def _matched_version(self, state):
        """El recuento puede coincidir aunque el análisis haya desplazado una corrección."""
        try:
            if (state.get("blocks") == self.analyzed and isinstance(state.get("rows"), dict)
                    and _same_pdf(state["pdf"], self.pdf)):
                book = dataclasses.replace(self.book, blocks=list(self.pristine[0]), candidates=list(self.pristine[1]))
                return _match_review(state, book)
        except (OSError, KeyError, TypeError, IndexError):
            return None

    def restorable(self, state):
        return self._matched_version(state) is not None

    def version_blocks(self, state):
        """Bloques del libro con las ediciones de una versión, sobre el análisis; None si es de otro análisis."""
        state = self._matched_version(state)
        if state is None:
            return None
        book = dataclasses.replace(self.book, blocks=list(self.pristine[0]), candidates=list(self.pristine[1]))
        _replay(book, state)
        return book.blocks

    def compare(self, old, new=None):
        """Qué cambia de la versión old a la new (None: lo de ahora), como [(texto, tag)] (ver versions.compare)."""
        if new is None:
            new_state, new_blocks = self.review_state(), self.book.blocks
        else:
            new_state, new_blocks = new, self.version_blocks(new)
        return versions.compare(old, new_state, self.version_blocks(old), new_blocks)

    def restore_version(self, n):
        """Vuelve a la versión n (en el orden de versions.load) sin borrar ninguna: antes guarda lo de ahora."""
        try:
            version = versions.load(self.pdf)[0][n]
        except (OSError, IndexError) as e:
            messagebox.showerror("Versiones", f"No se pudo leer la versión: {getattr(e, 'strerror', None) or e}")
            return False
        state = self._matched_version(version["state"])
        if state is None:
            messagebox.showerror("Versiones", "Esta versión es de otro análisis del PDF (cambió el PDF o la forma de "
                                              "leerlo): no se puede restaurar, solo comparar.")
            return False
        # Sin el nombre de la restaurada: restaurar una de estas daría «Antes de restaurar «Antes de restaurar…»»
        if not self.add_version("Antes de restaurar otra versión", auto=True):
            return False  # sin esa copia, lo de ahora se perdería
        self.close_tools(BLOCK_TOOLS)
        self.book.blocks, self.book.candidates, self.book.cover = list(self.pristine[0]), list(self.pristine[1]), \
            self.pristine[2]
        self.cover_choice = None  # la versión pone la suya, si eligió otra
        self.cover_label.setText(f"Portada: la del {self.source_kind()}")
        self.load_review(state)
        self.history = []  # Ctrl+Z volvería a bloques que ya no están; lo de antes quedó como versión
        self.update_header()
        self.update_cover()
        self.update_preview()
        self.save_review()
        self.status.setText(f"Versión «{version['name']}» restaurada · lo de antes quedó en Versiones")
        return True

    def versions(self):
        """Versiones del libro, como los commits de git: guardar, comparar (con lo de ahora, o dos entre sí),
        restaurar, renombrar y borrar."""
        versions.show(self)
