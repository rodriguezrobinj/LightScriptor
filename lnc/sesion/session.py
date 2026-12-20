"""Session: el libro abierto sin interfaz, para el puente de Flutter. Hace con el libro lo mismo que la ventana Qt
(las mismas funciones de lnc.sesion), así las dos apps guardan la misma revisión."""

import contextlib
import copy
from pathlib import Path

from lnc.motor import convert
from lnc.util import sidefiles

from .conversion import _all_caps, _cover_image, _write_checked, _write_options
from .fields import (BOOK_FIELDS, EPUB_DEFAULTS, FIELD_DEFAULTS, SERIES_VOCAB, _same_type, book_options,
                     clean_fields, field_value)
from .review import (DATA_KEYS, SERIES_DATA, _fingerprint, _remember_series, _review_path, book_data, build_state,
                     replay_saved, restore, series_data)
from .rows import (KEYS, OFF, SEP, SEP_SUB, _new_row_kinds, break_label, list_rows, plan, row_cycle, saved_rows,
                   wide_items)


class Session:
    """pdf: el libro; book: el primer valor de conversion.analyze(pdf), como lo abre la ventana (el puente lo hace
    en el proceso de trabajo): con convert.analyze a secas se ignora el umbral de la revisión guardada y el
    constructor, que escribe en disco, la apartaría a .bak. settings: los ajustes de la app («Libros nuevos» en
    settings["defaults"])."""

    def __init__(self, pdf, book, settings=None):
        self.pdf, self.book = Path(pdf).resolve(), book
        self.pristine, self.analyzed, self.cache = list(book.blocks), len(book.blocks), {}
        self.fields, self.notes, self.history, self.edits = dict(FIELD_DEFAULTS), [], [], []
        self.data = {key: copy.deepcopy(value) for key, value in DATA_KEYS if key not in ("rows", "edits")}
        self.wide = wide_items(book)
        settings = settings if isinstance(settings, dict) else {}
        defaults = settings.get("defaults")
        if not isinstance(defaults, dict):  # ajustes de antes: las opciones de libro iban en la raíz
            defaults = settings
        # Como load_settings. shortcut: filtra por FIELD_DEFAULTS y no por options.BOOK_KEYS (módulo Qt); solo
        # difiere con un ajustes.json editado a mano
        defaults = {key: value for key, value in defaults.items()
                    if key in FIELD_DEFAULTS and _same_type(value, FIELD_DEFAULTS[key])}
        self.apply(book_options(FIELD_DEFAULTS, defaults))
        if book.origin:
            self.apply(EPUB_DEFAULTS)
        self.apply({name: getattr(book, name) for name in BOOK_FIELDS if name in FIELD_DEFAULTS})
        self.data["description"] = book.description
        self.rows = self._fresh_rows(_new_row_kinds(book, {}))
        heads = [item for item in self.rows if book.blocks[int(item)].kind == "heading"]
        if self.fields["autocase"] and _all_caps([self.rows[i][1] for i in heads]):
            words = convert.body_words(book)
            for item in heads:
                self.rows[item][1] = convert.spanish_case(self.rows[item][1], words)
        self.restored = restore(self.pdf, book)
        self._load(self.restored)
        self.history = []  # lo recuperado no se deshace

    def _fresh_rows(self, defaults):
        return {r["item"]: [r["kind"], r["title"], r["done"]] for r in list_rows(self.book, {}, defaults)}

    def _load(self, found):
        """Lo mismo que show_book y load_review en la ventana, sin pintar nada."""
        if found.state:
            state = found.state
            self.edits = replay_saved(self.pdf, self.book, state, found.moved)
            self.wide = wide_items(self.book)  # replay_saved mueve bloques o cambia imágenes
            self.rows = self._fresh_rows(_new_row_kinds(self.book, state["rows"]))
            self.rows.update(saved_rows(self.book, state["rows"], self.wide))
            self.apply(state)
            data = book_data(state)
            if data["css_overrides"] is not None:
                self.book.css_overrides = data["css_overrides"]
            self.data.update({k: v for k, v in data.items() if k != "css_overrides"},
                             cover=state.get("cover"), score=state.get("score"))
            self.apply({k: v for k, v in found.inherited.items() if not self.data.get(k)})
        elif found.stale and self.book.origin and not found.stale.get("faithful"):
            self.apply({k: v for k, v in found.stale.items() if k in SERIES_VOCAB + ("replacements",)})
        elif found.stale:
            self.apply(found.stale)
            self.data.update(description=found.stale.get("description", ""), cover=found.stale.get("cover"))
        else:
            self.apply(found.inherited)

    def apply(self, values):
        """Campos y datos de la serie de una revisión, de lo heredado o de Flutter; lo mal escrito no entra."""
        for name, value in values.items():
            if name in FIELD_DEFAULTS:
                with contextlib.suppress(TypeError, ValueError):
                    self.fields[name] = field_value(FIELD_DEFAULTS[name], value)
        self.fields, notes = clean_fields(self.fields)
        self.notes += notes
        self.data.update(series_data(values, {name: self.data[name] for name in SERIES_DATA}))
        return notes

    def row_list(self):
        return list_rows(self.book, self.rows)

    def set_kind(self, item, kind):
        if item not in self.rows or kind not in row_cycle(self.book, item, self.wide):
            raise ValueError(f"La fila {item} no admite el tipo «{kind}».")
        if self.rows[item][0] == kind:
            return []
        self.history.append([(item, *self.rows[item][:2])])
        self.rows[item][0] = kind
        block = self.book.blocks[int(item)]
        if block.kind == "break" and kind == SEP:
            self.rows[item][1] = break_label(block)
        return [item]

    def click(self, item):
        """Clic en el tipo: el siguiente de su ciclo, como on_click de la ventana."""
        if item not in self.rows:
            return []
        kind = row_cycle(self.book, item, self.wide).get(self.rows[item][0])
        return self.set_kind(item, kind) if kind else []

    def shortcut(self, item, key):
        """Atajo de una letra (KEYS); se ignora si el tipo no vale para la fila, como shortcut de la ventana."""
        kind = KEYS.get(str(key).lower())
        if item not in self.rows or kind is None:
            return []
        if self.book.blocks[int(item)].kind == "break" and kind == OFF:  # S en un separador: Separador + Subtítulo
            kind = SEP_SUB
        return self.set_kind(item, kind) if kind in row_cycle(self.book, item, self.wide) else []

    def rename(self, item, title):
        title = title.strip()
        if item not in self.rows or not title or title == self.rows[item][1]:
            return []
        block = self.book.blocks[int(item)]
        if block.kind == "image" or (block.kind == "break" and self.rows[item][0] not in (SEP_SUB, OFF)):
            return []
        self.history.append([(item, *self.rows[item][:2])])
        self.rows[item][1] = title
        return [item]

    def set_fields(self, values):
        return self.apply({k: v for k, v in values.items() if k in FIELD_DEFAULTS})

    def pop_notes(self):
        """Avisos acumulados (fuente perdida, revisión sin guardar) y los vacía para no repetirlos."""
        notes, self.notes = self.notes, []
        return notes

    def undo(self):
        if not self.history:
            return []
        change = self.history.pop()
        for item, kind, title in change:
            self.rows[item][:2] = [kind, title]
        return [item for item, *_ in change]

    def state(self):
        data = {**self.data, "rows": {item: list(row) for item, row in self.rows.items()}, "edits": self.edits,
                "css_overrides": dict(getattr(self.book, "css_overrides", None) or {})}
        return build_state(self.fields, data, self.book, self.analyzed, self.pristine, self.cache)

    def save(self):
        """Guarda la revisión junto al libro. OSError si no se pudo: quien llama lo dice, el trabajo sigue."""
        state = self.state()
        state["pdf"] = _fingerprint(self.pdf)
        sidefiles.write_json(_review_path(self.pdf), state)
        _remember_series(state)

    def try_save(self):
        """Como la ventana: si no se guarda, se avisa en notes y el trabajo sigue."""
        try:
            self.save()
        except OSError as e:
            self.notes.append(f"No se pudo guardar la revisión: {e.strerror or e}")

    def output(self):
        """Los datos al libro y la revisión guardada antes de escribir: (capítulos, quitados, opciones)."""
        for name in BOOK_FIELDS:
            if name in self.fields:
                setattr(self.book, name, str(self.fields[name]).strip())
        self.book.title = self.book.title or self.pdf.stem
        self.book.description = self.data["description"]
        cover = self.data.get("cover")
        if cover:
            with contextlib.suppress(Exception):  # la imagen de portada ya no existe: se queda la del original
                doc = convert.open_pdf(self.pdf)
                with contextlib.closing(doc) if doc is not None else contextlib.nullcontext():
                    self.book.cover = _cover_image(doc, cover, self.book)
        self.try_save()
        chapters, removed, breaks = plan(self.book, self.rows)
        options = _write_options({**self.fields, "replacements": self.data["replacements"],
                                  "alts": self.data["alts"], "template": self.data["template"]}, breaks)
        return chapters, removed, options

    def check_out(self, out):
        if Path(out).resolve() == self.pdf:
            raise ValueError("Ese es el EPUB original: elige otro nombre.")

    def generated(self, problems):
        """El EPUB está escrito (aquí o en el proceso de trabajo): sus avisos quedan en la revisión."""
        self.data["problems"] = list(problems)
        self.try_save()
        return problems

    def generate(self, out, progress=None):
        self.check_out(out)
        chapters, removed, options = self.output()
        return self.generated(_write_checked(self.book, chapters, out, removed, options, progress))
