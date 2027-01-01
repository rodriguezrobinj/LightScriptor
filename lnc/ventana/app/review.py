"""Lee, migra y aplica las revisiones guardadas junto al libro."""

import dataclasses
import hashlib
import json
import os
from datetime import datetime

import shiboken6

from lnc.motor import convert, series
from lnc.motor.series.files import SOURCE_ID
from lnc.qt import qtk
from lnc.qt.qtk import messagebox
from lnc.util import sidefiles
from lnc.util.sidefiles import images as _images
from lnc.ventana import versions
from lnc.sesion.fields import FIELD_DEFAULTS, clean_fields
from lnc.sesion.migrate import advance_anchors
from lnc.sesion.review import (_fingerprint, _fit_review, _grammar_path, _inherited, _match_review,
                               _migrate_dropped, _migrate_review, _read_review, _remember_series, _replay,
                               _review_for, _review_path, _same_pdf, _series_path, _series_store, _set_aside,
                               _swap_image, _valid_snippets)
from lnc.sesion.review import (SERIES_DATA, book_data as _review_book_data, build_state, replay_saved, restore,
                               output_entry, output_path, series_data, unused_entries)
from lnc.sesion.rows import ON, saved_rows
from lnc.util.system import disk_reason
from pathlib import Path
from .chapters import _new_row_kinds
from .conversion import COVER_LOST
from .constants import BLOCK_TOOLS, FONT_CHOICES, KIND_TAG
from .paths import _stored_image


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
        if self.closed:
            return
        if advance_anchors(self.book, self.pristine_blocks(), self.edits, self.anchor_cache):
            self.autosave_timer = qtk.after(1, self.autosaved)  # la ventana responde entre tanda y tanda
            return
        self.save_review()

    def pristine_blocks(self):
        """Los bloques del análisis, sin los cambios de la revisión: sobre ellos se cuentan las anclas."""
        raw = getattr(self, "pristine", None)
        return raw[0] if isinstance(raw, (tuple, list)) and raw else ()

    def update_reviewed(self):
        """Cabecera de la columna ✓: capítulos revisados de los que hay («✓ 12/30»). De paso, las flechas de
        pertenencia de la columna Tipo y los avisos del índice impreso: tras cualquier cambio de tipo se pasa por aquí."""
        self.mark_hidden()
        chapters = [i for i in self.tree.get_children() if self.tree.set(i, "inc") == ON]
        active = tuple((i, self.tree.set(i, "title")) for i in chapters)
        if self.book and (self.book.toc or active != getattr(self, "_quality_chapters", None)):
            self._quality_chapters = active
            self.update_quality()
        done, total = self.reviewed_count()
        column = self.tree.columns.index("ok")
        self.tree.headerItem().setText(column, f"✓ {done}/{total}" if chapters else "✓")
        # «✓ 0/10» solo no decía qué cuenta; el editor lo llama igual: «Revisado»
        self.tree.headerItem().setToolTip(column, f"Revisados: {done} de {convert.counted(len(chapters), 'capítulo')} "
                                                  "(tecla R o «Revisado» en el editor)")
        return done, total

    def reviewed_count(self):
        """(revisados, capítulos) de la lista."""
        marks = [bool(self.tree.set(i, "ok")) for i in self.tree.get_children() if self.tree.set(i, "inc") == ON]
        return sum(marks), len(marks)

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

    def refresh_tools(self):
        """Los resultados de la búsqueda e «Ilustraciones…», con el libro de ahora: van por número de bloque."""
        if self.find_results.isVisible():
            self.search_book()
        win = getattr(self, "images_window", None)
        if win and shiboken6.isValid(win) and win.isVisible():
            win.parts["refresh"]()

    def undo(self, _=None):
        """Ctrl+Z: deshace el último cambio: tipo o título de una fila, títulos corregidos de golpe o
        un texto editado (vuelve la copia de los bloques y de la lista de antes)."""
        if not self.history:
            return
        change = self.history.pop()
        self.autosave()
        if "Ctrl+Z" in self.status.text():  # «Lámina doble unida · Ctrl+Z para deshacer» seguía ahí
            self.status.setText("Cambio deshecho")
        if isinstance(change, dict):
            self.book.blocks, self.book.candidates = change["blocks"], change["candidates"]
            if "named_styles" in change:
                self.book.named_styles = change["named_styles"]
            if "template" in change:
                self.template = change["template"]
            for name, value in change.get("fields", {}).items():
                self.fields()[name].set(value)
            del self.edits[change["edits"]:]
            self.fill_tree(change["rows"])
            self.refresh_tools()
            # Lista vacía, o la fila elegida era la de una página añadida que ya no está: nada que volver a elegir
            if change["item"] is None or not self.tree.exists(change["item"]):
                self.update_preview()  # un libro sin filas se ve entero: seguía con el texto de antes de deshacer
                return
            item = change["item"]
        else:
            for item, kind, title in change:
                self.tree.set(item, "inc", kind)
                self.tree.item(item, tags=(KIND_TAG[kind],))
                self.tree.set(item, "title", title)
            self.refresh_break_icons()
            self.update_reviewed()
        self.tree.selection_set(item)
        self.tree.see(item)
        self.update_preview()

    def fields(self):
        """Campos de la ventana que se guardan en la revisión."""
        return {name: getattr(self, f"{name}_var") for name in FIELD_DEFAULTS}

    def rows(self):
        return {item: [self.tree.set(item, "inc"), self.tree.set(item, "title"), self.tree.set(item, "ok")]
                for item in self.tree.get_children()}

    def review_state(self):
        """Lo que se guarda del trabajo en este libro: en la revisión y en cada versión."""
        data = {"edits": self.edits, "description": self.description, "cover": self.cover_choice,
                "replacements": self.replacements, "rows": self.rows(), "problems": self.last_problems,
                "words": self.words, "glossary": self.glossary, "tr_glossary": self.tr_glossary,
                "snippets": self.snippets, "grammar_rules": self.grammar_rules, "ignored": self.ignored, "comments": self.comments, "marks": self.marks,
                "alts": self.alts, "art_recipes": self.art_recipes, "tr_notes": self.tr_notes, "tr_cards": self.tr_cards,
                "editor_at": self.editor_at, "work": self.work,
                "editor_history": self.editor_history,
                "css_overrides": (self.text_editor.saved_css_overrides() if self.text_editor
                                  else dict(getattr(self.book, "css_overrides", None) or {})),
                "extra_files": (self.text_editor.saved_extra_files() if self.text_editor
                                else convert.copy_extra_files(getattr(self.book, "extra_files", None))),
                "epub_looks": self.epub_looks,
                "named_styles": convert.clean_named_styles(self.text_editor.opened_named_styles if self.text_editor
                                                          else getattr(self.book, "named_styles", None)),
                "score": self.book_score, "template": self.template}
        state = build_state({name: var.get() for name, var in self.fields().items()}, data, self.book,
                            self.analyzed, self.pristine_blocks(), self.anchor_cache)
        if self.epub_output:
            state["epub_output"] = output_entry(self.pdf, self.epub_output)
        if self.unused_removed:
            state["unused_removed"] = self.unused_removed
        if self.timeline:
            state["timeline"] = self.timeline
        if self.speakers:
            state["speakers"] = self.speakers
        if self.stage != "Importado":
            state["stage"] = self.stage
        if self.translation_origins:
            state["translation_origins"] = {name: sorted(keys) for name, keys in self.translation_origins.items()}
        if self.publication_ignored:
            state["publication_ignored"] = self.publication_ignored
        if self.word_goal:
            state["word_goal"] = self.word_goal
        if source_id := getattr(self.book, "source_id", None):
            state[SOURCE_ID] = source_id  # el del archivo que se leyó, no el de lo que haya ahora en el disco
        return state

    def remember_unused(self, files, rules):
        """Recuerda solo lo que llegó a quitarse del EPUB."""
        entries = list(files)
        entries.extend({"path": path, "css_selector": selector} for path, selector in rules)
        for entry in entries:
            if entry not in self.unused_removed:
                self.unused_removed.append(entry)
        self.save_review()

    def source_print(self):
        """La huella rápida del archivo que se leyó: si luego cambia en el disco, la revisión sigue siendo de aquel."""
        now = _fingerprint(self.pdf)  # OSError si ya no está
        return self.book.source_print or now

    def save_review(self):
        """Guarda la revisión del libro abierto. False si no se pudo (el motivo queda en la línea de estado)."""
        if not (self.book and self.pdf):
            return True
        state = self.review_state()
        try:
            state["pdf"] = self.source_print()
            sidefiles.write_json(_review_path(self.pdf), state)
            _remember_series(state)
            series.register_volume(self.pdf, state)
            self.save_thumb()  # la portada elegida, para la tarjeta de recientes
        except OSError as e:  # PDF borrado, carpeta de solo lectura, OneDrive bloqueándolo: el trabajo en curso sigue
            self.status.setText(f"No se pudo guardar la revisión: {disk_reason(e)}")
            return False
        return True

    def apply_state(self, state):
        """Pone en la ventana los campos y reemplazos de una revisión guardada (o heredada)."""
        self.set_linked({name: state[name] for name in self.fields() if name in state})
        fields = {name: var.get() for name, var in self.fields().items()}
        clean, notes = clean_fields(fields)
        self.set_linked(clean)  # Var.set no avisa si el valor no cambia
        font, path = clean["font"], Path(clean["font_file"])
        if (font not in FONT_CHOICES or font == "Otra…") and clean["font_file"] and path.name == font:
            self.show_font(font)  # la fuente propia que sí está: su nombre en la lista
        if notes:
            self.status.setText(notes[-1])
        self.font_last = self.font_var.get()
        self.separator_before = self.separator_var.get()  # cancelar «Icono propio» ponía el del libro anterior
        for name, value in series_data(state, {name: getattr(self, name) for name in SERIES_DATA}).items():
            setattr(self, name, value)

    def load_review(self, state=None, restored=None):
        """Recupera la revisión guardada de este PDF (restored: la que ya eligió restore), o la de una versión
        (state). False si no hay o si el PDF cambió desde entonces; "moved" si se trasladó desde otro análisis
        (sus cambios pueden haber caído en otro sitio: la ventana lo dice)."""
        moved, from_disk = False, state is None
        if state is None and self.pdf:
            restored = restored or restore(self.pdf, self.book)
            state, moved = restored.state, restored.moved
            self.epub_output = output_path(self.pdf, (state or restored.stale or {}).get("epub_output"))
        self.unused_removed = unused_entries((state or {}).get("unused_removed"))
        goal = (state or {}).get("word_goal")
        from lnc.sesion.projects import STAGES
        from lnc.motor.series.bible import clean
        self.timeline = clean((state or {}).get("timeline"))
        said = (state or {}).get("speakers")
        self.speakers = {k: v for k, v in said.items() if isinstance(v, str)} if isinstance(said, dict) else {}
        origins = (state or {}).get("translation_origins")
        self.translation_origins = {name: {k for k in keys if isinstance(k, str)} for name, keys in origins.items()
                                    if isinstance(keys, list)} if isinstance(origins, dict) else {}
        skipped = (state or {}).get("publication_ignored")
        self.publication_ignored = [k for k in skipped if isinstance(k, str)] if isinstance(skipped, list) else []
        stage = (state or {}).get("stage")
        self.stage = stage if stage in STAGES else STAGES[0]
        self.word_goal = goal if type(goal) is int and goal > 0 else 0
        if not state:
            return False
        self.edits = replay_saved(self.pdf, self.book, state, moved) if from_disk else _replay(self.book, state)
        self.fill_tree({}, defaults=_new_row_kinds(self.book, state["rows"]))
        for item, (kind, title, done) in saved_rows(self.book, state["rows"], self.wide).items():
            if self.tree.exists(item):
                self.set_kind(item, kind, ask=False)
                if not self.is_image(item):  # el de una lámina es su página: el guardado puede ser de otro análisis
                    self.tree.set(item, "title", title)
                self.tree.set(item, "ok", done)
        self.update_reviewed()
        self.apply_state(state)
        self.refresh_break_icons()
        if "profile" in state:  # el aparato va en los ajustes de la app, no en la revisión: sin esto quedaba el de antes
            self.sync_device()
        data = _review_book_data(state)
        overrides = data.pop("css_overrides")
        if overrides is not None:
            self.book.css_overrides = overrides
        extra = data.pop("extra_files")
        if extra is not None:
            self.book.extra_files = extra
        data["last_problems"] = data.pop("problems")
        for name, value in data.items():
            setattr(self, name, value)
        self.restore_cover(state.get("cover"))
        self.update_quality()  # sin los avisos ignorados
        return "moved" if moved else True

    def add_version(self, name, auto=False):
        """Guarda lo de ahora como versión. Una automática igual que la última (sin contar los avisos) no se repite.
        True si lo de ahora queda guardado en las versiones; False si no se pudo escribir, con aviso."""
        if not (self.book and self.pdf):
            return False
        try:
            state = json.loads(json.dumps(self.review_state() | {"pdf": self.source_print()}))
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
            self.status.setText(f"No se pudo guardar la versión: {disk_reason(e)}")
            return False
        return True

    def _matched_version(self, state):
        """El recuento puede coincidir aunque el análisis haya desplazado una corrección."""
        try:
            if (state.get("blocks") == self.analyzed and isinstance(state.get("rows"), dict)
                    and len({state.get(SOURCE_ID), self.book.source_id} - {None, ""}) < 2  # de otra edición igual de larga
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
            messagebox.showerror("Versiones", f"No se pudo leer la versión: {disk_reason(e)}")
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
        self.status.setText(f"Versión «{version['name']}» restaurada · lo de antes quedó en Versiones"
                            + (f" · {COVER_LOST}" if self.cover_lost else ""))
        return True

    def versions(self):
        """Versiones del libro, como los commits de git: guardar, comparar (con lo de ahora, o dos entre sí),
        restaurar, renombrar y borrar."""
        versions.show(self)
