"""«Editor bilingüe»: el original y la traducción de dos archivos, lado a lado. Se corrige qué párrafo va con cuál y su texto, se aprueba, se
bloquea y se lleva al libro o a otro programa."""
import html
import re
import threading
from pathlib import Path

import shiboken6
from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QHeaderView, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QPlainTextEdit, QSplitter, QTableView, QVBoxLayout, QWidget)

from lnc.motor import bilingual as bi, convert, privacy, translate
from lnc.motor.bilingual.project import BOOK, TAIL, LockedError
from lnc.motor.bilingual.signals import KINDS, trust
from lnc.qt import qtk, theme
from lnc.qt.qtk import filedialog, messagebox
from lnc.sesion.translation import series_memory
from lnc.util import sidefiles
from lnc.ventana import engines
from lnc.ventana.attribution import Credit
from lnc.util.system import disk_reason

TITLE = "Editor bilingüe"
TYPES = [("Libros", "*.epub *.pdf *.docx *.html *.htm *.md *.txt *.fb2 *.mobi *.azw3")]
HEADINGS = ("Nº", "Original", "Traducción", "Estado", "Avisos", "Fiable")
ALL, WARNED, DOUBTFUL, MISSING, ADDED = "Todo", "Con avisos", "Poco fiables", "Sin traducción", "Sin original"
SHOWN = {ALL: lambda pair, editor: True, WARNED: lambda pair, editor: bool(editor.look(pair)[1]),
         DOUBTFUL: lambda pair, editor: editor.look(pair)[0] < .6, MISSING: lambda pair, editor: not pair.text,
         ADDED: lambda pair, editor: not pair.a}
UNDO = 60
NO_PARENT = QModelIndex()
MARKS = re.compile(r"</?[a-zA-Z][^<>]*>|⟦\d+⟧")
ROLE = Qt.ItemDataRole.UserRole


def _shown(text):
    return " ".join(html.unescape(MARKS.sub("", text)).split())


def _terms(app):
    return [(a, b) for a, b in app.tr_glossary if a and b]


def _names(app):
    """[(como sale en el original, como va en la traducción)]: los personajes del glosario."""
    people = {n.casefold() for n in (app.tr_cards or {}).get("people", {})}
    return [(a, b) for a, b in _terms(app) if b.casefold() in people or a.casefold() in people]


def _build(original, translated, glossary, side, progress=None):
    """Proceso de trabajo: lee los archivos y los empareja. side: la traducción, si es el libro abierto y ya está leída."""
    if progress:
        progress(1, 3)
    source = bi.read_side(original)
    target = side or bi.read_side(translated)
    for one in (source, target):  # un archivo de texto no dice su idioma y se daba por español
        one["lang"] = convert.text_language(" ".join(s.text for s in one["segments"][::max(1, len(one["segments"]) // 400)])) or one["lang"]
    if progress:
        progress(2, 3)
    if not source["segments"] or not target["segments"]:
        raise ValueError("Uno de los dos archivos no tiene texto que emparejar.")
    return bi.Project.build(source, target, glossary)


def choose(app):
    """Abre el proyecto guardado de la traducción abierta o pide los dos archivos."""
    kept = sidefiles.path(app.pdf, TAIL)
    if kept.is_file():
        try:
            return Editor(app, bi.Project.load(kept), kept)
        except (OSError, ValueError) as e:
            if not messagebox.askyesno(TITLE, f"{e}\n\n¿Empezar otro? El archivo dañado se guarda aparte."):
                return None
            kept.replace(sidefiles.backup(kept))
    return ask_files(app)


def ask_files(app, project=None):
    win, column = app.dialog(TITLE)
    win.setMinimumWidth(theme.DIALOG["s"][0])
    fields, langs = [], []
    texts = (project.source["path"], project.target["path"]) if project else ("", str(app.pdf))
    codes = (project.source["lang"], project.target["lang"]) if project else ("", app.lang_var.get() or "es")
    for title, value, code in zip(("Original", "Traducción"), texts, codes):
        field, lang = QLineEdit(value), QComboBox()
        field.setAccessibleName(title)
        lang.setAccessibleName(f"Idioma de {title.lower()}")
        for key, name in translate.LANGS.items():
            lang.addItem("El que diga el archivo" if key == "auto" else name, key)
        lang.setCurrentIndex(max(0, lang.findData(code.split("-")[0])))

        def pick(field=field, title=title):
            if path := filedialog.askopenfilename(TYPES, title=title, parent=win):
                field.setText(path)
        fields.append(field)
        langs.append(lang)
        column.addWidget(qtk.label(title, "section"))
        column.addLayout(qtk.row(field, lang, qtk.button("Elegir…", pick)))
    column.addWidget(qtk.label("Los párrafos se emparejan por capítulos, por su largo y por lo que no cambia al traducir. Después puedes "
                               "corregir cada pareja.", "muted"))
    status = qtk.label("", "warn")
    column.addWidget(status)

    def start():
        original, translated = (Path(f.text().strip()) for f in fields)
        if not original.is_file() or not translated.is_file():
            status.setText("Elige dos archivos que existan.")
            return
        if sidefiles.same_file(original, translated):
            status.setText("Son el mismo archivo.")
            return
        kept = sidefiles.path(translated, TAIL)
        if kept.is_file() and not messagebox.askyesno(
                TITLE, "Esta traducción ya tiene un proyecto bilingüe. ¿Emparejar de nuevo? El de antes se guarda aparte.", parent=win):
            return
        mine = sidefiles.same_file(translated, app.pdf)
        side = bi.side_of(app.book, translated) if mine else None

        def done(made):
            for box, name in zip(langs, ("source", "target")):
                if box.currentData() != "auto":
                    getattr(made, name)["lang"] = box.currentData()
            if kept.is_file():
                kept.replace(sidefiles.backup(kept))
            Editor(app, made, kept)
        if app.run(_build, (str(original), str(translated), _terms(app), side), done, report=True, busy="Emparejando párrafos…"):
            win.close()

    column.addLayout(qtk.row(1, qtk.button("Emparejar", start, "primary"), qtk.button("Cancelar", win.close)))
    win.show()
    return win


class _Model(QAbstractTableModel):
    def __init__(self, editor):
        super().__init__(editor.win)
        self.editor, self.rows = editor, []

    def rowCount(self, parent=NO_PARENT):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=NO_PARENT):
        return 0 if parent.isValid() else len(HEADINGS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return HEADINGS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        editor, n = self.editor, self.rows[index.row()]
        pair, column = editor.project.pairs[n], index.column()
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            if column in (1, 2):
                return _shown(editor.project.original(pair) if column == 1 else pair.text) or "—"
            sure, why = editor.look(pair)
            return (str(n + 1), "", "", pair.state.capitalize(), ", ".join(dict.fromkeys(w.partition(":")[0] for w in why)),
                    f"{sure:.0%}" if pair.a and pair.text else "")[column]
        if role == Qt.ItemDataRole.ToolTipRole and column >= 3:
            return "\n".join(editor.look(pair)[1])
        if role == Qt.ItemDataRole.ForegroundRole and column >= 3:
            colors = theme.colors(editor.app.dark)
            if column == 3 and pair.state in (bi.APPROVED, bi.LOCKED):
                return QColor(colors["ok"])
            if column >= 4 and editor.look(pair)[1]:
                return QColor(colors["warn"])
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return Qt.AlignmentFlag.AlignTop | (Qt.AlignmentFlag.AlignRight if column in (0, 5) else Qt.AlignmentFlag.AlignLeft)
        return None


class Editor:
    def __init__(self, app, project, path):
        self.app, self.project, self.path = app, project, Path(path)
        self.past, self.cache, self.current, self.asking, self.filling = [], {}, None, [], False
        self.glossary, self.names = _terms(app), _names(app)
        self.mine = bool(app.book) and sidefiles.same_file(project.target["path"], app.pdf)
        moved = project.refresh("target", {**bi.side_of(app.book, app.pdf), "lang": project.target["lang"]}) if self.mine else 0
        self.shared = [(e["source"], e["text"], f"tomo {e['volume']}" if e["volume"] else "otro tomo")
                       for e in series_memory(app.pdf, app.series_var.get()).values()
                       if e.get("source") and e["dst"] == project.target["lang"].split("-")[0]] if self.mine else []
        self.win, column = app.dialog(f"{TITLE} · {Path(project.source['path']).name} · {Path(project.target['path']).name}", modal=True)
        self.win.resize(1240, 780)
        self.win.bilingual = self
        qtk.watch(self.win, self._event)
        self._build(column)
        self.refresh()
        self.pick(0)
        if moved:
            self.tell(f"El libro cambió desde la última vez: {convert.counted(moved, 'párrafo puesto al día', 'párrafos puestos al día')}.")
        self.timer = qtk.after(0, lambda: None)
        self.keep()
        self.win.show()

    # --- Construcción ---

    def _build(self, column):
        self.search = QLineEdit(placeholderText="Buscar en los dos textos…")
        self.search.setMinimumWidth(240)
        self.search.setClearButtonEnabled(True)
        self.chapter, self.filter = QComboBox(), QComboBox()
        self.filter.addItems([ALL, WARNED, DOUBTFUL, MISSING, ADDED])
        self.filter.insertSeparator(self.filter.count())
        for state in bi.STATES:
            self.filter.addItem(state.capitalize(), ("state", state))
        self.filter.insertSeparator(self.filter.count())
        for kind in KINDS:
            self.filter.addItem(f"Aviso: {kind.lower()}", ("signal", kind))
        for field, name in ((self.search, "Buscar"), (self.chapter, "Capítulo"), (self.filter, "Mostrar")):
            field.setAccessibleName(name)
        files = QMenu(self.win)
        files.addAction("Exportar XLIFF…", self.export_xliff)
        files.addAction("Importar XLIFF…", self.import_xliff)
        files.addSeparator()
        files.addAction("Exportar memoria TMX…", self.export_tmx)
        files.addAction("Importar memoria TMX…", self.import_tmx)
        files.addSeparator()
        files.addAction("Emparejar otros archivos…", self.other_files)
        column.addLayout(qtk.row(self.search, self.chapter, self.filter, 1, qtk.menu_button("Intercambio", files)))
        self.table, self.model = QTableView(), _Model(self)
        self.table.setModel(self.model)
        self.table.setAccessibleName("Parejas de párrafos")
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.table.verticalHeader().setDefaultSectionSize(self.table.fontMetrics().height() * 3 + 8)
        head = self.table.horizontalHeader()
        for n, width in ((0, 54), (3, 90), (4, 150), (5, 64)):
            self.table.setColumnWidth(n, width)
        for n in (1, 2):
            head.setSectionResizeMode(n, QHeaderView.ResizeMode.Stretch)
        self.before, self.text, self.options = QPlainTextEdit(), QPlainTextEdit(), QListWidget()
        self.before.setReadOnly(True)
        self.text.setTabChangesFocus(True)
        self.options.setWordWrap(True)
        self.options.setToolTip("Doble clic: usar esa traducción")
        self.credit, self.offered_credit = Credit(), Credit()
        panes = QSplitter()
        for title, field in (("Original", self.before), ("Traducción", self.text), ("Otras traducciones", self.options)):
            box = QWidget()
            lay = QVBoxLayout(box)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.addWidget(qtk.label(title, "section"))
            if field is not self.before:
                lay.addWidget(self.credit if field is self.text else self.offered_credit)
            lay.addWidget(field, 1)
            field.setAccessibleName(title)
            panes.addWidget(box)
        panes.setSizes([420, 420, 320])
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.table)
        split.addWidget(panes)
        split.setSizes([430, 210])
        column.addWidget(split, 1)
        self.why = qtk.label("", "warn")
        self.why.setWordWrap(True)
        column.addWidget(self.why)
        pairing = QMenu(self.win)
        pairing.addAction("Unir con la siguiente\tCtrl+J", self.join)
        pairing.addAction("Dividir donde están los cursores\tCtrl+D", self.split)
        pairing.addSeparator()
        pairing.addAction("Pasar el último párrafo traducido a la siguiente\tAlt+Abajo", lambda: self.shift(True))
        pairing.addAction("Traer el primer párrafo traducido de la siguiente\tAlt+Arriba", lambda: self.shift(False))
        self.approve_btn = qtk.button("Aprobar y seguir", lambda: self.mark(bi.APPROVED))
        self.approve_btn.setToolTip("Ctrl+Intro")
        self.lock_btn = qtk.button("Bloquear", self.lock)
        self.undo_btn = qtk.button("Deshacer", self.undo)
        self.apply_btn = qtk.button("Aplicar al libro", self.apply, "primary")
        if not self.mine:
            self.apply_btn.setEnabled(False)
            self.apply_btn.setToolTip("Abre la traducción en LightScriptor para llevarle los cambios.")
        self.status = qtk.label("", "muted")
        column.addLayout(qtk.row(self.approve_btn, self.lock_btn, qtk.menu_button("Emparejar", pairing), qtk.button("Pedir propuestas…", self.ask),
                                 self.undo_btn, self.status, 1, self.apply_btn, qtk.button("Cerrar", self.win.close)))
        self.search.textChanged.connect(lambda _: self.refresh())
        self.chapter.activated.connect(lambda _: self.refresh())
        self.filter.activated.connect(lambda _: self.refresh())
        self.table.selectionModel().currentRowChanged.connect(lambda now, _: self.show_pair(now.row()))
        self.options.itemActivated.connect(self.use)
        for keys, action in (("Ctrl+Return", lambda: self.mark(bi.APPROVED)), ("Ctrl+J", self.join), ("Ctrl+D", self.split),
                             ("Alt+Down", lambda: self.shift(True)), ("Alt+Up", lambda: self.shift(False)), ("F8", lambda: self.next_warned(1)),
                             ("Shift+F8", lambda: self.next_warned(-1))):
            QShortcut(QKeySequence(keys), self.win, action)
        QShortcut(QKeySequence("Ctrl+Z"), self.table, self.undo, context=Qt.ShortcutContext.WidgetShortcut)
        names = list(dict.fromkeys(self.project.chapter(p) for p in self.project.pairs))
        self.chapter.addItem("Todo el libro", None)
        for name in names:
            self.chapter.addItem(_shown(name) or "Inicio del libro", name)

    def _event(self, event):
        if event.type() == event.Type.Close:
            if self.asking and not messagebox.askyesno(TITLE, "Hay propuestas en camino: si cierras ahora se pierden, y pueden cobrarse. "
                                                              "¿Cerrar?", parent=self.win):
                event.ignore()
                return True
            self.commit()
            self.save()
        return False

    # --- Lo que se ve ---

    def tell(self, text):
        self.status.setText(text)

    def look(self, pair):
        """(confianza, avisos) de una pareja, calculado una vez por texto."""
        said = (tuple(pair.a), pair.text)
        found = self.cache.get(pair.id)
        if not found or found[0] != said:
            source = self.project.original(pair)
            kinds = bi.signals(source, pair.text, self.project.source["lang"], self.project.target["lang"], self.glossary, self.names)
            self.cache[pair.id] = found = (said, trust(pair.sure if pair.a and pair.b else .5, kinds))
        return found[1]

    def wanted(self, n):
        pair, kind = self.project.pairs[n], self.filter.currentData()
        text, chapter = self.search.text().strip().casefold(), self.chapter.currentData()
        if self.chapter.currentIndex() > 0 and self.project.chapter(pair) != chapter:
            return False
        if text and text not in _shown(self.project.original(pair)).casefold() and text not in _shown(pair.text).casefold():
            return False
        if kind:
            return pair.state == kind[1] if kind[0] == "state" else any(w.startswith(kind[1] + ":") for w in self.look(pair)[1])
        return SHOWN[self.filter.currentText()](pair, self)

    def refresh(self, keep=None):
        """Rehace la lista con los filtros; keep: la pareja que debe quedar elegida."""
        self.commit()
        keep = self.current if keep is None else keep
        self.filling = True
        self.model.beginResetModel()
        self.model.rows = [n for n in range(len(self.project.pairs)) if self.wanted(n)]
        self.model.endResetModel()
        self.filling = False
        self.pick(keep or 0)
        done = sum(p.state in (bi.APPROVED, bi.LOCKED) for p in self.project.pairs)
        self.tell(f"{len(self.model.rows)} de {convert.counted(len(self.project.pairs), 'pareja', 'parejas')} · {done} aprobadas")
        self.undo_btn.setEnabled(bool(self.past))

    def pick(self, n):
        """Elige la pareja n o la que la siga en la lista."""
        rows = self.model.rows
        row = next((k for k, m in enumerate(rows) if m >= n), len(rows) - 1)
        self.table.setCurrentIndex(self.model.index(row, 2))
        self.show_pair(row)

    def show_pair(self, row):
        if self.filling:
            return
        self.commit()
        self.current = self.model.rows[row] if 0 <= row < len(self.model.rows) else None
        pair = self.project.pairs[self.current] if self.current is not None else None
        self.filling = True
        self.before.setPlainText(self.project.original(pair) if pair else "")
        self.text.setPlainText(pair.text if pair else "")
        self.text.setReadOnly(not pair or pair.state == bi.LOCKED)
        self.filling = False
        self.lock_btn.setText("Desbloquear" if pair and pair.state == bi.LOCKED else "Bloquear")
        self.why.setText("  ·  ".join(self.look(pair)[1]) if pair else "")
        self.options.clear()
        self.credit.display({pair.origin.split(" · ")[0]} if pair else set())
        choices = self.others(pair) if pair else ()
        self.offered_credit.display({origin.split(" · ")[0] for _, origin, _ in choices})
        for text, origin, like in choices:
            item = QListWidgetItem(f"{_shown(text)}\n— {origin}{f', {like:.0%} igual' if like < 1 else ''}", self.options)
            item.setData(ROLE, (text, origin))

    def others(self, pair):
        """[(texto, de dónde sale, parecido)]: lo que hubo, lo propuesto, la memoria y la traducción como vino."""
        out = [(text, origin, 1.0) for text, origin, _ in reversed(pair.history)]
        if source := self.project.original(pair):
            out += [(t, f"memoria: {origin}", like) for t, origin, like in self.memory(pair).look(source)]
        out.append((self.project.loaded(pair), BOOK, 1.0))
        seen = {pair.text}
        return [row for row in out if row[0] and row[0] not in seen and not seen.add(row[0])]

    def memory(self, but):
        """Lo aprobado en este libro, menos la pareja but, lo de los demás tomos y lo importado."""
        found = bi.Memory()
        for pair in self.project.pairs:
            if pair is not but and pair.state in (bi.APPROVED, bi.LOCKED) and pair.a and pair.text:
                found.add(self.project.original(pair), pair.text, "este libro")
        for source, text, origin in (*self.shared, *self.project.memory):
            found.add(source, text, origin)
        return found

    def next_warned(self, step):
        rows = self.model.rows
        at = rows.index(self.current) if self.current in rows else -1
        found = next((k for k in range(at + step, len(rows) if step > 0 else -1, step) if self.look(self.project.pairs[rows[k]])[1]), None)
        if found is None:
            self.tell("No hay más avisos en esa dirección.")
        else:
            self.table.setCurrentIndex(self.model.index(found, 2))

    # --- Cambios ---

    def remember(self):
        self.past = [*self.past, self.project.snapshot()][-UNDO:]
        self.undo_btn.setEnabled(True)

    def keep(self):
        """Guarda un momento después del último cambio."""
        qtk.cancel(self.timer)
        self.timer = qtk.after(1500, self.save)

    def save(self):
        if not shiboken6.isValid(self.win):
            return
        try:
            self.project.save(self.path)
        except OSError as e:
            self.tell(f"No se pudo guardar el proyecto bilingüe: {disk_reason(e)}")

    def commit(self):
        """Lleva a la pareja lo escrito a mano."""
        if self.current is None or self.filling or self.current >= len(self.project.pairs):
            return
        pair, text = self.project.pairs[self.current], self.text.toPlainText()
        if pair.state != bi.LOCKED and text != pair.text:
            before = self.project.snapshot()
            self.project.put(self.current, text)
            if pair.text != before[self.current].text:
                self.past = [*self.past, before][-UNDO:]
                self.keep()

    def change(self, action, keep=None):
        """Hace action, que se puede deshacer; lo que no se puede hacer se dice y no cambia nada."""
        self.commit()
        if self.current is None:
            return False
        before, n = self.project.snapshot(), self.current
        try:
            action(n)
        except (LockedError, ValueError, IndexError) as e:
            self.project.pairs = before
            self.tell("No hay una pareja siguiente." if isinstance(e, IndexError) else str(e))
            return False
        self.past = [*self.past, before][-UNDO:]
        self.current = None  # sus campos son de antes
        self.refresh(n if keep is None else keep)
        self.keep()
        return True

    def undo(self):
        self.commit()
        if self.past:
            self.project.pairs, n = self.past.pop(), self.current
            self.current = None
            self.refresh(n or 0)
            self.keep()

    def join(self):
        self.change(self.project.join)

    def split(self):
        a, b = (field.textCursor().blockNumber() for field in (self.before, self.text))
        self.change(lambda n: self.project.split(n, *((a, b) if a or b else (1, 1))))

    def shift(self, down):
        self.change(lambda n: self.project.shift(n, down))

    def chosen(self):
        """Las parejas elegidas en la lista."""
        return [self.model.rows[i.row()] for i in self.table.selectionModel().selectedRows()]

    def mark(self, state):
        ids = self.chosen()

        def do(_):
            for n in ids:
                pair = self.project.pairs[n]
                if pair.state != bi.LOCKED and (pair.text or state != bi.APPROVED):
                    self.project.mark(n, state)
        if ids:
            self.change(do, keep=max(ids) + 1)

    def lock(self):
        ids = self.chosen()
        if ids:
            new = bi.REVIEWED if self.project.pairs[ids[0]].state == bi.LOCKED else bi.LOCKED
            self.change(lambda _: [self.project.mark(n, new) for n in ids])

    def use(self, item):
        text, origin = item.data(ROLE)
        self.change(lambda n: self.project.put(n, text, origin))

    # --- Propuestas ---

    def ask(self):
        """Elige los motores, enseña lo que costaría y pide sus propuestas: quedan entre las otras traducciones, sin tocar el texto."""
        self.commit()
        ids = [n for n in self.chosen() if self.project.pairs[n].a and self.project.pairs[n].state != bi.LOCKED]
        if not ids or self.asking:
            self.tell("Espera a que lleguen las propuestas pedidas." if self.asking else "Elige parejas con original y sin bloquear.")
            return None
        return ask_engines(self, ids)

    def send(self, ids, wanted, judge):
        """wanted: [engines.Engine]. Cada uno en su hilo: uno que falla no se lleva a los demás."""
        project = self.project
        pairs = [project.pairs[n] for n in ids]
        src, dst = (side["lang"].split("-")[0] for side in (project.source, project.target))
        sources = [[s for s in project.original(p).split(bi.PARA)] for p in pairs]
        flat = [(k, s) for k, lines in enumerate(sources) for s in lines]
        style = {"notes": self.app.tr_notes, "names": list(self.app.glossary)}
        box = []

        def work(name, key, model, base):
            label = f"{name} · {model}" if model else name
            try:
                if judge:
                    found = translate.review(name, [(" ".join(s), p.text) for s, p in zip(sources, pairs)], src, dst, key, model, base,
                                             self.glossary, style)
                    box.append((label, found, ""))
                    return
                got, bad = translate.attempt(name, [s for _, s in flat], src, dst, key, model, base, self.glossary, (), style)
                texts = [[t for (k, _), t in zip(flat, got) if k == n] for n in range(len(pairs))]
                box.append((label, [bi.PARA.join(t) if all(t) else None for t in texts], next(iter(bad.values()), "")))
            except Exception as e:  # la red o el servicio: se dice y los demás motores siguen
                box.append((label, [None] * len(pairs), str(e)))
        self.asking = [threading.Thread(target=work, args=engine[:4], daemon=True) for engine in wanted]
        for thread in self.asking:
            thread.start()
        self.tell(f"Pidiendo a {', '.join(e[0] for e in wanted)}…")
        # los avisos de quien revisa se enseñan juntos al final
        said, told = [], []

        def poll():
            if not shiboken6.isValid(self.win):
                return
            if any(t.is_alive() for t in self.asking):
                qtk.after(150, poll)
                return
            self.commit()
            self.remember()
            where, count = {p.id: n for n, p in enumerate(project.pairs)}, 0
            for label, found, error in box:
                for old, got in zip(pairs, found):
                    n = where.get(old.id)
                    if n is None or not got:
                        continue
                    if judge:
                        said.append(f"Nº {n + 1}: {got['problem']}")
                        got = got["fix"]
                    if got:
                        project.offer(n, got, label)
                        count += 1
                if error:
                    told.append(f"{label}: {error}")
            self.asking = []
            at, self.current = self.current, None
            self.refresh(at)
            self.keep()
            self.tell(f"{convert.counted(count, 'propuesta', 'propuestas')}, en «Otras traducciones».")
            if judge and not told and not said:
                messagebox.showinfo(TITLE, "La IA no ve errores de sentido. Es una opinión: no sustituye a tu revisión.", parent=self.win)
            elif told or said:
                (messagebox.showwarning if told else messagebox.showinfo)(TITLE, "\n\n".join([*told, *said][:30]), parent=self.win)
        qtk.after(50, poll)

    # --- Intercambio ---

    def _save_as(self, title, end, kind):
        stem = Path(self.project.target["path"]).stem
        return filedialog.asksaveasfilename(parent=self.win, title=title, initialfile=stem + end, defaultextension=end,
                                            filetypes=[(kind, f"*{end}")])

    def _try(self, title, action):
        try:
            return action()
        except (OSError, ValueError, SyntaxError) as e:  # SyntaxError: ParseError, el XML del TMX dañado
            messagebox.showerror(title, disk_reason(e) or "No se pudo leer.", parent=self.win)
        return None

    def export_xliff(self):
        self.commit()
        if path := self._save_as("Exportar XLIFF", ".xlf", "XLIFF 1.2"):
            self._try("Exportar XLIFF", lambda: (bi.write_xliff(self.project, path), self.tell(f"Exportado: {Path(path).name}")))

    def import_xliff(self):
        self.commit()
        path = filedialog.askopenfilename([("XLIFF 1.2", "*.xlf *.xliff")], title="Importar XLIFF", parent=self.win)
        if not path:
            return
        before = self.project.snapshot()
        count = self._try("Importar XLIFF", lambda: bi.read_xliff(self.project, path))
        if count is None:
            self.project.pairs = before
            return
        self.past = [*self.past, before][-UNDO:]
        at, self.current = self.current, None
        self.refresh(at)
        self.keep()
        lines = [f"{count['changed']} cambiadas y {count['same']} iguales."]
        lines += [text for key, text in (("locked", f"{count['locked']} bloqueadas aquí: no se tocan."),
                                         ("different", f"{count['different']} con otro original: no se tocan."),
                                         ("unknown", f"{count['unknown']} que no son de este proyecto.")) if count[key]]
        messagebox.showinfo("Importar XLIFF", "\n".join(lines), parent=self.win)

    def export_tmx(self):
        self.commit()
        path = self._save_as("Exportar memoria TMX", ".tmx", "Memoria de traducción")
        if not path:
            return
        ready = {p.id: {"source": self.project.original(p), "text": p.text} for p in self.project.pairs
                 if p.a and p.text and p.state in (bi.APPROVED, bi.LOCKED)}
        if not ready:
            messagebox.showinfo("Exportar memoria TMX", "Aún no hay ninguna pareja aprobada: la memoria lleva solo lo aprobado.", parent=self.win)
            return
        count = self._try("Exportar memoria TMX", lambda: translate.export_memory_tmx(
            ready, path, self.project.source["lang"], self.project.target["lang"]))
        if count is not None:
            self.tell(f"{convert.counted(count, 'pareja exportada', 'parejas exportadas')}.")

    def import_tmx(self):
        path = filedialog.askopenfilename([("Memoria de traducción", "*.tmx")], title="Importar memoria TMX", parent=self.win)
        found = path and self._try("Importar memoria TMX", lambda: translate.import_memory_tmx(path, self.project.target["lang"].split("-")[0]))
        if not found:
            return
        old = {tuple(row[:2]) for row in self.project.memory}
        self.project.memory += [[a, b, Path(path).name] for a, b, _, _ in found if (a, b) not in old]
        self.refresh()
        self.keep()
        self.tell(f"{convert.counted(len(found), 'pareja', 'parejas')} en la memoria: salen en «Otras traducciones».")

    def other_files(self):
        self.win.close()
        ask_files(self.app, self.project)

    def apply(self):
        """Lleva los textos al libro abierto, de una vez y con su versión de antes guardada."""
        self.commit()
        texts, extra, problems = self.project.changes()
        if problems:
            n, why = problems[0]
            self.current = None
            self.pick(n)
            messagebox.showinfo(TITLE, f"La pareja {n + 1} {why}.", parent=self.win)
            return
        if not texts and not extra:
            self.tell("El libro ya tiene estos textos.")
            return
        done = self.app.apply_translation(texts, self.app.lang_var.get(), extra, "Antes del editor bilingüe")
        if done is None:
            messagebox.showerror(TITLE, "No se pudo guardar la versión de antes: el libro no se ha tocado.", parent=self.win)
            return
        if done:
            from lnc.ventana.publication import remember_translations
            remember_translations(self.app, ((p.origin.split(" · ")[0], text) for p in self.project.pairs
                                              if p.origin.split(" · ")[0] in translate.ENGINES for text in p.text.split(bi.PARA)))
        self.project.settle({**bi.side_of(self.app.book, self.app.pdf), "lang": self.project.target["lang"]})
        at, self.current, self.past = self.current, None, []  # lo de antes apunta a los párrafos de antes
        self.refresh(at)
        self.save()
        self.tell(f"{convert.counted(done, 'párrafo llevado', 'párrafos llevados')} al libro. Ctrl+Z en la ventana principal lo deshace.")


def ask_engines(editor, ids):
    """Los motores con clave guardada, con lo que costaría cada uno. Nada sale hasta pulsar «Pedir»."""
    app = editor.app
    texts = [editor.project.original(editor.project.pairs[n]) for n in ids]
    win, column = app.dialog("Pedir propuestas", modal=True, parent=editor.win)
    letters = sum(map(len, texts))
    many = convert.counted(len(ids), "pareja", "parejas")
    column.addWidget(qtk.label(f"{many}, {letters:,} letras. El original de estas parejas sale de este equipo hacia los motores que elijas."
                               .replace(",", ".", 1) if letters > 999 else
                               f"{many}, {letters} letras. El original de estas parejas sale de este equipo hacia los motores que elijas."))
    boxes = []
    for engine in engines.ready(app):
        box = QCheckBox(f"{engine.label}: {engines.cost(engine, texts)}")
        box.setChecked(engine.name == engines.chosen(app))
        column.addWidget(box)
        boxes.append((box, engine, engine.ai))
    column.addWidget(qtk.label("Para usar más motores, guarda su clave en Opciones → Traducción.", "muted"))
    judge = QCheckBox("No traducir: que la IA busque errores de sentido en lo que hay")
    column.addWidget(judge)
    status = qtk.label("", "warn")
    column.addWidget(status)
    judge.toggled.connect(lambda on: [box.setEnabled(ai or not on) for box, _, ai in boxes])

    def go():
        wanted = [engine for box, engine, _ in boxes if box.isChecked() and box.isEnabled()]
        if not wanted:
            status.setText("Elige al menos un motor.")
            return
        if not all(app.may_send(privacy.translation(engine.name, engine.base, engine.model, api_key=engine.key), win) for engine in wanted):
            return
        win.close()
        editor.send(ids, wanted, judge.isChecked())
    column.addLayout(qtk.row(1, qtk.button("Pedir", go, "primary"), qtk.button("Cancelar", win.close)))
    win.show()
    return win
