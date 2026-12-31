"""«Historia y personajes»: lo que se propone del texto con su prueba, la cronología, las relaciones, lo que no casa y cómo habla cada
uno. Nada entra en la memoria de la serie sin aprobarse."""
import math
import threading

import shiboken6
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGraphicsEllipseItem, QGraphicsScene, QGraphicsSimpleTextItem, QGraphicsView, QHeaderView,
                               QInputDialog, QListWidget, QListWidgetItem, QSplitter, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from lnc.motor import convert, dialogue, privacy, series, translate
from lnc.motor.series import bible, narrative as story
from lnc.qt import qtk, theme
from lnc.qt.qtk import messagebox
from lnc.ventana import bible_panel, engines

TITLE = "Historia y personajes"
ROLE = Qt.ItemDataRole.UserRole
FREQUENT = 5   # veces que sale un nombre para contarlo entre los personajes sin que nadie lo haya apuntado
LANES = 14     # personajes en la cronología dibujada; en la tabla están todos


def paragraphs(app, start=0, end=None):
    """[(bloque, texto)] del libro."""
    blocks = app.book.blocks
    return [(k, convert.body_text(blocks[k])) for k in range(start, len(blocks) if end is None else end) if blocks[k].kind == "p"]


def cast(app):
    """{personaje: (formas…)} del libro: los de las fichas y los nombres que más salen."""
    vocab = {"tr_glossary": app.tr_glossary, "tr_notes": app.tr_notes, "tr_cards": app.tr_cards}
    return story.cast_of(vocab, [n for n, times in convert.proper_names(app.book).items() if times >= FREQUENT])


def spoken(app, people=None):
    """[(capítulo, Line)] de todo el libro, con lo corregido a mano. Se guarda hasta que el libro o los personajes cambian."""
    people = people if people is not None else cast(app)
    stamp = (id(app.book.blocks), len(app.edits), tuple(people.items()), tuple(app.speakers.items()))
    kept = getattr(app, "_spoken", None)
    if not kept or kept[0] != stamp:
        text = paragraphs(app)
        marks = dialogue.spots(text) if app.speakers else {}
        fixed = {k: app.speakers[mark] for k, mark in marks.items() if mark in app.speakers}
        starts = [start for start, _, _ in app.translation_sections()]
        chapter = lambda k: max(0, sum(s <= k for s in starts) - 1)  # noqa: E731
        app._spoken = kept = (stamp, [(chapter(line.block), line) for line in dialogue.attribute(text, people, fixed)])
    return kept[1]


def sections(app):
    """[(título, texto)] de cada capítulo."""
    return [(title, "\n".join(t for _, t in _texts(app, a, b))) for a, b, title in app.translation_sections()]


def _texts(app, start, end):
    return [(k, convert.body_text(b)) for k, b in enumerate(app.book.blocks[start:end], start) if b.kind in ("p", "heading")]


def assistant_notes(app, start, text):
    """Para el asistente del editor, en el capítulo que empieza en start: lo que ya se sabe ahí de quien sale en text, cómo habla cada uno
    hasta ese punto y cómo está escrito el libro. Nada de lo que se cuenta después."""
    heads = app.translation_sections()
    here = max(0, sum(a <= start for a, _, _ in heads) - 1)
    out = story.until(story.dated(app.timeline, sections(app)), here, text) if app.timeline else []
    people = cast(app)
    lines = [line for n, line in spoken(app, people) if n <= here]
    near = {n for n, forms in people.items() if any(bible.appears(f, text) for f in forms)}
    out += [f"{name}, cómo habla: {voice.told()}" for name, voice in dialogue.voices(lines).items()
            if name in near and voice.lines >= dialogue.ENOUGH and voice.told()]
    return [*out, *filter(None, [story.writing((), paragraphs(app))])]


def show(app):
    return Story(app)


class _Board(QGraphicsView):
    """Un dibujo cuyos puntos se eligen: chosen(fila)."""

    def __init__(self, chosen, name):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setAccessibleName(name)
        self.chosen = chosen

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        item = self.itemAt(event.position().toPoint())
        while item is not None and item.data(0) is None:
            item = item.parentItem()
        if item is not None:
            self.chosen(item.data(0))

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            k = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
            self.scale(k, k)
        else:
            super().wheelEvent(event)


class Story:
    def __init__(self, app):
        self.app, self.asking = app, False
        self.now = {"vocab": bible_panel._vocab(app), "timeline": list(app.timeline)}
        name, volume = app.series_var.get().strip(), app.volume_var.get().strip()
        self.record, self.volume = series.load_series(name) if name else None, volume
        self.people, self.sections = cast(app), sections(app)
        self.lines = spoken(app, self.people)
        self.win, column = app.dialog(f"{TITLE} · {app.book.title}", modal=True)
        self.win.story = self
        self.win.resize(1120, 760)
        qtk.watch(self.win, self._event)
        self.upto = QComboBox()
        self.upto.addItem("Todo el tomo", len(self.sections))
        for n, (title, _) in enumerate(self.sections):
            self.upto.addItem(f"Hasta «{title}»", n)
        self.upto.setAccessibleName("Hasta qué capítulo")
        self.upto.setMaximumWidth(360)
        self.search = qtk.button("Buscar en el texto", self.scan)
        self.search.setToolTip("Aquí mismo, sin mandar nada fuera: quién aparece, edades, ojos, cabello, muertes y parentescos.")
        self.ai = qtk.button("Pedir a la IA…", self.ask)
        column.addLayout(qtk.row(self.search, self.ai, 1, qtk.label("Mostrar"), self.upto))
        self.tabs = QTabWidget()
        column.addWidget(self.tabs, 1)
        self._facts()
        self._timeline()
        self._relations()
        self._conflicts()
        self._voices()
        self.status = qtk.label("", "muted")
        self.status.setWordWrap(True)
        column.addLayout(qtk.row(self.status, 1, qtk.button("Guardar", self.accept, "primary"), qtk.button("Cancelar", self.win.close)))
        self.upto.currentIndexChanged.connect(lambda _: self.refresh())
        self.refresh()
        self.win.show()

    # --- Construcción ---

    def _tab(self, title, *parts):
        box = QWidget()
        lay = QVBoxLayout(box)
        for part in parts:
            lay.addLayout(part) if not isinstance(part, QWidget) else lay.addWidget(part, 1 if part.sizePolicy().expandingDirections() & Qt.Orientation.Vertical else 0)
        self.tabs.addTab(box, title)
        return box

    def _tree(self, name, headings, stretch):
        tree = QTreeWidget()
        tree.setRootIsDecorated(False)
        tree.setUniformRowHeights(True)
        tree.setHeaderLabels(headings)
        tree.setAccessibleName(name)
        head = tree.header()
        head.setStretchLastSection(False)
        for n in range(len(headings)):
            head.setSectionResizeMode(n, QHeaderView.ResizeMode.Stretch if n == stretch else QHeaderView.ResizeMode.ResizeToContents)
        return tree

    def _facts(self):
        self.facts = self._tree("Propuestas", ("Capítulo", "Categoría", "Nombre", "Hecho"), 3)
        self.facts.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        self.proof = qtk.label("", "muted")
        self.proof.setWordWrap(True)
        self.proof.setMinimumHeight(48)
        self.share = QCheckBox("Al aprobar, usar como contexto al traducir lo que viene después")
        self.yes, self.no = qtk.button("Aprobar", lambda: self.decide(True)), qtk.button("Rechazar", lambda: self.decide(False))
        self.edit, self.go = qtk.button("Editar…", self.change), qtk.button("Ir al texto", lambda: self.goto(self.chosen()[0]))
        self._tab("Propuestas", self.facts, self.proof, qtk.row(self.yes, self.no, self.edit, self.go, 1, self.share))
        self.facts.itemSelectionChanged.connect(self.pick)
        self.facts.itemDoubleClicked.connect(lambda *_: self.change())

    def _timeline(self):
        self.lanes = _Board(self.tell, "Cronología dibujada")
        self.times = self._tree("Cronología", ("Tomo", "Capítulo", "Cuándo", "Nombre", "Hecho"), 4)
        self.times.currentItemChanged.connect(lambda item, _: item and self.tell(item.data(0, ROLE)))
        self.times.itemDoubleClicked.connect(lambda item, _: self.goto(item.data(0, ROLE)))
        self.time_note = qtk.label("", "muted")
        self.time_note.setWordWrap(True)
        self._tab("Cronología", self._both(self.lanes, self.times), self.time_note)

    def _relations(self):
        self.graph = _Board(self.tell, "Grafo de relaciones")
        self.links = self._tree("Relaciones", ("Personaje", "Con", "Qué son", "Tomo"), 2)
        self.links.currentItemChanged.connect(lambda item, _: item and self.tell(item.data(0, ROLE)))
        self.links.itemDoubleClicked.connect(lambda item, _: self.goto(item.data(0, ROLE)))
        self.link_note = qtk.label("", "muted")
        self.link_note.setWordWrap(True)
        self._tab("Relaciones", self._both(self.graph, self.links), self.link_note)

    def _both(self, board, tree):
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(board)
        split.addWidget(tree)
        split.setSizes([330, 220])
        return split

    def _conflicts(self):
        self.clashes = self._tree("Lo que no casa", ("Clase", "Nombre", "Qué pasa"), 2)
        self.clash_note = qtk.label("", "muted")
        self.clash_note.setWordWrap(True)
        self.clash_note.setMinimumHeight(70)
        self.meant = qtk.button("Es de la historia", self.accept_change)
        self.meant.setToolTip("Lo apunta como un cambio a propósito y deja de señalarlo.")
        self.first, self.second = qtk.button("Ir al primero", lambda: self.clash_go("first")), qtk.button("Ir al segundo", lambda: self.clash_go("second"))
        self._tab("No casa", self.clashes, self.clash_note, qtk.row(self.meant, self.first, self.second, 1))
        self.clashes.currentItemChanged.connect(lambda *_: self.pick_clash())

    def _voices(self):
        self.voices = self._tree("Cómo habla cada uno", ("Personaje", "Líneas", "Cómo habla", "Ficha"), 2)
        self.said = QListWidget()
        self.said.setWordWrap(True)
        self.said.setAccessibleName("Sus líneas")
        self.keep_voice = qtk.button("Guardar en su ficha", self.save_voice)
        self.keep_voice.setToolTip("Lo escribe en «Trato» de su ficha: lo verán el traductor y el asistente.")
        self.who = qtk.button("Lo dice otro…", self.fix_speaker)
        split = QSplitter()
        split.addWidget(self.voices)
        split.addWidget(self.said)
        split.setSizes([560, 460])
        self._tab("Voces", split, qtk.row(self.keep_voice, self.who, 1))
        self.voices.currentItemChanged.connect(lambda *_: self.pick_voice())

    def _event(self, event):
        if event.type() == event.Type.Close and not self.win.result():
            changed = self.now["timeline"] != self.app.timeline or self.now["vocab"] != bible_panel._vocab(self.app)
            if (changed or self.asking) and not messagebox.askyesno(
                    TITLE, "La IA aún está leyendo: si cierras, se pierde lo que falta. ¿Cerrar?" if self.asking else
                    "Hay cambios sin guardar. ¿Cerrar y descartarlos?", parent=self.win):
                event.ignore()
                return True
        return False

    # --- Lo que se ve ---

    def rows(self):
        """Lo confirmado y lo propuesto de este tomo y los anteriores, hasta el capítulo elegido."""
        limit = self.upto.currentData()
        found = story.ordered([r for r in bible.everything(self.record, self.app.pdf, self.volume, self.now["vocab"], self.now["timeline"])
                               if r["when"] in (bible.EARLIER, bible.NOW)], self.sections)
        return [r for r in found if r["when"] != bible.NOW or limit >= len(self.sections) or r["pos"][1] <= limit]

    def refresh(self):
        self.shown = rows = self.rows()
        limit = self.upto.currentData()
        lines = [pair for pair in self.lines if pair[0] <= limit]
        self.facts.clear()
        for row in rows:
            if row["source"] == bible.FACT and row["when"] == bible.NOW and row["state"] == series.PROPOSED:
                self._add(self.facts, row, (row["chapter"], row["kind"], row["subject"], row["fact"]))
        good = [r for r in rows if r["state"] in ("", series.LOCKED) and r["source"] == bible.FACT]
        self.draw_times(good)
        self.draw_graph(story.relations([r for r in rows if r["state"] in ("", series.LOCKED)], self.people))
        self.clashes.clear()
        for clash in story.contradictions([r for r in rows if r["state"] != bible.REJECTED], lines, self.sections):
            item = QTreeWidgetItem(self.clashes, [f"{clash['kind']} · {clash['level']}", clash["subject"], clash["why"]])
            item.setData(0, ROLE, clash)
        self.voices.clear()
        cards = series.clean_cards(self.now["vocab"]["tr_cards"]).get("people", {})
        for name, voice in sorted(dialogue.voices([line for _, line in lines]).items(), key=lambda p: -p[1].lines):
            item = QTreeWidgetItem(self.voices, [name, str(voice.lines), voice.told() if voice.lines >= dialogue.ENOUGH else "pocas líneas para decirlo",
                                                 cards.get(name, {}).get("manner", "")])
            item.setData(0, ROLE, name)
        counts = (self.facts.topLevelItemCount(), len(good), self.links.topLevelItemCount(), self.clashes.topLevelItemCount(), self.voices.topLevelItemCount())
        for n, (title, count) in enumerate(zip(("Propuestas", "Cronología", "Relaciones", "No casa", "Voces"), counts)):
            self.tabs.setTabText(n, f"{title} ({count})" if count else title)
        for tree in (self.facts, self.clashes, self.voices):
            tree.setCurrentItem(tree.topLevelItem(0))
        self.pick()
        self.pick_clash()
        self.pick_voice()

    def _add(self, tree, row, texts):
        item = QTreeWidgetItem(tree, list(texts))
        item.setData(0, ROLE, row)
        return item

    def draw_times(self, rows):
        self.times.clear()
        for row in rows:
            self._add(self.times, row, (row["volume"], row["chapter"], row["moment"], row["subject"], row["fact"]))
        scene, colors = self.lanes.scene(), theme.colors(self.app.dark)
        scene.clear()
        names = {}
        for row in rows:
            names[row["subject"]] = names.get(row["subject"], 0) + 1
        lanes = sorted(sorted(names, key=lambda n: -names[n])[:LANES], key=lambda n: next(k for k, r in enumerate(rows) if r["subject"] == n))
        columns = list(dict.fromkeys(row["pos"] for row in rows))
        self.time_note.setText("" if rows else "Aún no hay hechos aprobados. Busca en el texto o pídeselos a la IA, y aprueba los que valgan.")
        left, step, high = 150, 74, 34
        for n, pos in enumerate(columns):
            x = left + n * step
            row = next(r for r in rows if r["pos"] == pos)
            label = QGraphicsSimpleTextItem((f"T{row['volume']} " if row["when"] != bible.NOW else "") + (row["chapter"][:9] or "sin sitio"))
            label.setBrush(QBrush(QColor(colors["muted"])))
            label.setToolTip(f"Tomo {row['volume']} · {row['chapter'] or 'sin capítulo'}")
            label.setPos(x - 24, 0)
            scene.addItem(label)
            scene.addLine(x, 24, x, 24 + high * len(lanes), QPen(QColor(colors["line"])))
        for n, name in enumerate(lanes):
            y = 24 + high * n + high / 2
            label = QGraphicsSimpleTextItem(name if len(name) < 20 else name[:19] + "…")
            label.setBrush(QBrush(QColor(colors["ink"])))
            label.setPos(0, y - label.boundingRect().height() / 2)
            scene.addItem(label)
            mine = [r for r in rows if r["subject"] == name]
            spots = [left + columns.index(r["pos"]) * step for r in mine]
            scene.addLine(min(spots), y, max(spots), y, QPen(QColor(colors["acc"]), 2))
            seen = {}
            for row, x in zip(mine, spots):
                seen[x] = seen.get(x, -1) + 1
                dot = QGraphicsEllipseItem(-6, -6, 12, 12)
                dot.setPos(x + min(seen[x], 4) * 9, y)
                dot.setBrush(QBrush(QColor(colors["warn"] if row["attribute"] == story.STATE else colors["acc"])))
                dot.setPen(QPen(QColor(colors["ink"]), 0))
                dot.setToolTip(f"{name}: {row['fact']}")
                dot.setData(0, row)
                scene.addItem(dot)
        scene.setSceneRect(scene.itemsBoundingRect().adjusted(-8, -8, 24, 8))

    def draw_graph(self, links):
        self.links.clear()
        for a, b, what, row in links:
            self._add(self.links, row, (a, b, what, row["volume"]))
        self.link_note.setText("" if links else "Aún no hay relaciones aprobadas.")
        scene, colors = self.graph.scene(), theme.colors(self.app.dark)
        scene.clear()
        names = list(dict.fromkeys(n for a, b, _, _ in links for n in (a, b)))
        radius = max(110, 26 * len(names))
        spot = {n: QPointF(radius * 1.6 * math.cos(2 * math.pi * k / len(names)), radius * math.sin(2 * math.pi * k / len(names)))
                for k, n in enumerate(names)}
        for a, b, what, row in links:
            line = scene.addLine(spot[a].x(), spot[a].y(), spot[b].x(), spot[b].y(), QPen(QColor(colors["muted"]), 2))
            text = QGraphicsSimpleTextItem(what if len(what) < 34 else what[:33] + "…")
            text.setBrush(QBrush(QColor(colors["muted"])))
            text.setPos((spot[a] + spot[b]) / 2 - QPointF(text.boundingRect().width() / 2, 0))
            for item in (line, text):
                item.setToolTip(f"{a} · {b}: {what}")
                item.setData(0, row)
            scene.addItem(text)
        for name, at in spot.items():
            text = QGraphicsSimpleTextItem(name)
            box = text.boundingRect().adjusted(-10, -5, 10, 5)
            node = scene.addRect(box, QPen(QColor(colors["acc"]), 2), QBrush(self.graph.palette().base()))
            node.setPos(at - box.center())
            text.setParentItem(node)
            text.setBrush(QBrush(QColor(colors["ink"])))
        scene.setSceneRect(scene.itemsBoundingRect().adjusted(-12, -12, 12, 12))

    def tell(self, row):
        if row:
            note = " · ".join(filter(None, [f"tomo {row['volume']}", row["chapter"], row["moment"]]))
            text = f"{row['subject']}: {row['fact']} ({note})" + (f"\n«{row['fragment']}»" if row["fragment"] else "\nSin prueba en el texto.")
            self.time_note.setText(text)
            self.link_note.setText(text)

    # --- Propuestas ---

    def chosen(self):
        return [item.data(0, ROLE) for item in self.facts.selectedItems()]

    def pick(self):
        rows = self.chosen()
        for button in (self.yes, self.no):
            button.setEnabled(bool(rows))
        for button in (self.edit, self.go):
            button.setEnabled(len(rows) == 1)
        self.proof.setText(f"«{rows[0]['fragment']}»" if len(rows) == 1 else convert.counted(len(rows), "propuesta elegida", "propuestas elegidas")
                           if rows else "No quedan propuestas por mirar.")

    def decide(self, yes):
        for row in self.chosen():
            self.now["vocab"], self.now["timeline"] = bible.decide(self.now["vocab"], self.now["timeline"], row, yes)
            if yes and self.share.isChecked():
                self.now["timeline"][row["at"]]["share"] = True
        self.refresh()

    def change(self):
        if len(rows := self.chosen()) == 1:
            found = bible_panel.fact_dialog(self.app, self.win, rows[0])
            if found:
                self.now["timeline"][rows[0]["at"]] = {**found, "state": series.PROPOSED}
                self.refresh()

    def add(self, found):
        """Suma propuestas; devuelve cuántas eran nuevas."""
        new = [r for r in found if not story.known(self.now["timeline"], r)]
        self.now["timeline"] = [*self.now["timeline"], *new]
        self.refresh()
        return len(new)

    def scan(self):
        chapters = [(title, [t for _, t in paragraphs(self.app, a, b)]) for a, b, title in self.app.translation_sections()]
        count = self.add(story.scan(chapters, self.people, self.now["timeline"]))
        self.tabs.setCurrentIndex(0)
        self.status.setText(f"{convert.counted(count, 'propuesta nueva', 'propuestas nuevas')}. Ninguna cuenta hasta que la apruebes.")

    def ask(self):
        """Elige capítulos, dice lo que cuesta y los manda a la IA de «Traducir»."""
        config = _engine(self.app, self.win)
        if self.asking or config is None:
            return None
        name, key, model, base = config[:4]
        chapters = [(title, [t for _, t in paragraphs(self.app, a, b)]) for a, b, title in self.app.translation_sections()]
        win, column = self.app.dialog("Pedir a la IA", modal=True, parent=self.win)
        win.resize(*theme.DIALOG["s"])
        column.addWidget(qtk.label("Capítulos que leerá", "section"))
        table = QListWidget()
        table.setAccessibleName("Capítulos que leerá")
        for n, (title, texts) in enumerate(chapters):
            if texts:
                item = QListWidgetItem(title, table)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if n <= self.upto.currentData() else Qt.CheckState.Unchecked)
                item.setData(ROLE, n)
        column.addWidget(table, 1)
        cost = qtk.label("", "muted")
        cost.setWordWrap(True)
        column.addWidget(cost)
        src = convert.text_language(" ".join(text for _, text in self.sections)) or "auto"

        def wanted():
            items = (table.item(n) for n in range(table.count()))
            return [item.data(ROLE) for item in items if item.checkState() == Qt.CheckState.Checked]

        def count(*_):
            ids = wanted()
            calls, tokens, usd = translate.estimate_facts(name, model, [chapters[n][1] for n in ids], src)
            price = "precio desconocido" if usd is None else f"aprox. {translate.money(usd)} USD"
            cost.setText(f"El texto de estos capítulos sale hacia {name} · {model}: {convert.counted(calls, 'petición', 'peticiones')}, "
                         f"unos {tokens // 1000 or 1} mil tokens, {price}.")
            send.setEnabled(bool(ids))

        def go():
            ids = wanted()
            win.close()
            self.read([(n, *chapters[n]) for n in ids], src, name, key, model, base)
        send = qtk.button("Leer", go, "primary")
        column.addLayout(qtk.row(1, send, qtk.button("Cancelar", win.close)))
        table.itemChanged.connect(count)
        count()
        win.show()
        return win

    def read(self, chapters, src, name, key, model, base):
        """Un capítulo tras otro, en un hilo; lo encontrado entra según llega."""
        box, self.asking = [], True
        known = list(self.now["timeline"])
        total, lost, new = len(chapters), 0, 0

        def work():
            for _, title, texts in chapters:
                if not self.asking:
                    return
                try:
                    found, dropped = translate.extract(name, title, texts, src, key, model, base, known)
                    known.extend(found)
                    box.append((title, found, dropped, ""))
                except Exception as e:  # la red o el servicio: lo leído hasta aquí vale
                    box.append((title, [], 0, str(e)))
                    return
        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        done = 0
        self.ai.setEnabled(False)

        def poll():
            nonlocal done, lost, new
            if not shiboken6.isValid(self.win):
                self.asking = False
                return
            alive, error = thread.is_alive(), ""
            while done < len(box):
                _, found, dropped, error = box[done]
                done, lost, new = done + 1, lost + dropped, new + (self.add(found) if found else 0)
            self.status.setText(f"Leyendo {done} de {total}…" if alive else
                                f"{convert.counted(new, 'propuesta nueva', 'propuestas nuevas')}"
                                + (f"; {lost} sin prueba en el texto, descartadas" if lost else "") + (f". {error}" if error else "."))
            if alive:
                qtk.after(200, poll)
                return
            self.asking = False
            self.ai.setEnabled(True)
        qtk.after(50, poll)

    # --- No casa ---

    def clash(self):
        item = self.clashes.currentItem()
        return item.data(0, ROLE) if item else None

    def pick_clash(self):
        clash = self.clash()
        for button in (self.meant, self.first, self.second):
            button.setEnabled(bool(clash))
        self.clash_note.setText("\n".join(f"{'Primero' if key == 'first' else 'Después'}: {r['fact']}{' · ' + r['chapter'] if r['chapter'] else ''}"
                                          f"{' — «' + r['fragment'] + '»' if r['fragment'] and r['source'] == bible.FACT else ''}"
                                          for key, r in (("first", clash["first"]), ("second", clash["second"]))) if clash else
                                "Nada que señalar. Se comparan los hechos con atributo y valor, los momentos de la historia y cómo habla cada uno.")

    def accept_change(self):
        clash = self.clash()
        row = clash["second"]
        if row["source"] != bible.FACT:  # sale de cómo habla o de un diálogo: se apunta el porqué
            row = clash["first"] if clash["first"]["source"] == bible.FACT else None
        if row is not None and row["when"] == bible.NOW:
            self.now["timeline"][row["at"]]["meant"] = True
        else:
            self.now["timeline"] = [*self.now["timeline"], *bible.clean([{
                "kind": "Personaje", "subject": clash["subject"], "attribute": story.MANNER, "value": "cambia", "meant": True,
                "fact": f"Cambia su forma de hablar: {clash['why']}", "chapter": clash["second"]["chapter"], "fragment": clash["second"]["fragment"]}])]
        self.refresh()

    def clash_go(self, key):
        self.goto(self.clash()[key])

    # --- Voces ---

    def voice_name(self):
        item = self.voices.currentItem()
        return item.data(0, ROLE) if item else ""

    def pick_voice(self):
        name = self.voice_name()
        self.said.clear()
        for n, line in self.lines:
            if name and line.speaker == name and n <= self.upto.currentData():
                item = QListWidgetItem(f"—{line.said}" + (f"  (¿seguro? {line.sure:.0%})" if line.sure < .9 else ""), self.said)
                item.setData(ROLE, line.block)
        self.keep_voice.setEnabled(bool(name))
        self.who.setEnabled(bool(name))

    def save_voice(self):
        name = self.voice_name()
        told = dialogue.voices([line for n, line in self.lines if n <= self.upto.currentData()])[name].told()
        text, card = bible.card_of(self.now["vocab"], bible.PERSON, name)
        new = "; ".join(dict.fromkeys(filter(None, [card.get("manner", ""), told])))
        self.now["vocab"] = bible.put_card(self.now["vocab"], bible.PERSON, name, text, card | {"manner": new}, name)
        self.refresh()
        self.status.setText(f"Guardado en la ficha de {name}.")

    def fix_speaker(self):
        item = self.said.currentItem()
        if item is None:
            self.status.setText("Elige una línea de la lista.")
            return
        names = [*self.people, "Nadie de la lista"]
        name, ok = QInputDialog.getItem(self.win, "Quién lo dice", item.text(), names, 0, True)
        if ok and name.strip():
            self.set_speaker(item.data(ROLE), "" if name == names[-1] else name.strip())

    def set_speaker(self, block, name):
        self.app.speakers = self.app.speakers | {dialogue.spots(paragraphs(self.app))[block]: name}
        self.app.autosave()
        self.people |= {name: (name,)} if name and name not in self.people else {}
        self.lines = spoken(self.app, self.people)
        self.refresh()

    # --- Salir ---

    def accept(self):
        self.asking = False
        bible_panel._keep(self.app, **self.now)
        self.win.done(1)

    def goto(self, row):
        k = row.get("block") if row.get("block") is not None else bible_panel.find_block(self.app, row["fragment"]) if row["fragment"] else None
        if k is None or row.get("when", bible.NOW) != bible.NOW:
            self.status.setText("Es de otro tomo: ábrelo para ir a su texto." if row.get("when", bible.NOW) != bible.NOW else
                                "Ese texto ya no está en el libro.")
            return
        self.accept()
        editor = self.app.open_block(k)
        if editor and editor.goto_mark(k):
            editor.tell(f"{row['subject']}: {row['fact']}")


def _engine(app, parent):
    """La IA elegida en «Traducir», o None tras decir qué falta."""
    found = next((e for e in engines.ready(app) if e.ai and e.name == engines.chosen(app)), None)
    if found is None:
        messagebox.showinfo(TITLE, "Hace falta una IA con su clave y su modelo. Elígela en Opciones → Traducción.\n\n«Buscar en el texto» "
                                   "funciona sin ella.", parent=parent)
    elif not app.may_send(privacy.translation(found.name, found.base, found.model), parent):
        return None
    return found
