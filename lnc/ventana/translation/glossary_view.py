"""«Glosario y estilo…»: los términos, los personajes con su ficha y el estilo con los que se traduce. Cada fila dice si la
decidió una persona, si la propuso la IA o si viene de otro tomo."""
import collections
import concurrent.futures
import queue
import re
import threading
import time

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QPlainTextEdit, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from lnc.motor import convert, privacy, series as series_engine, translate
from lnc.motor.series import LOCKED, PROPOSED
from lnc.motor.series.canon import notes_of
from lnc.qt import qtk, theme
from lnc.qt.qtk import filedialog, messagebox
from lnc.util.system import disk_reason

LENT = "de otro tomo"  # estado de una fila que se usa sin copiarla en este
# Columna de cada dato de la ficha; las dos primeras son el nombre y su traducción o su nota
CARD = {"terms": {"kind": 3, "aliases": 4}, "people": {"gender": 2, "manner": 3, "aliases": 4, "relations": 5}}
STATE = {"terms": 5, "people": 6}  # la última
SAID = Qt.ItemDataRole.UserRole + 1  # los textos de la fila cuando se puso su estado: así se sabe si alguien los cambia
BEFORE = SAID + 1  # (nota, estado) de antes de que la IA la ampliara


def _propose_glossary(found, samples, name, args, known, known_names):
    got_terms, got_people = {}, {}
    try:
        with concurrent.futures.ThreadPoolExecutor(len(samples)) as pool:
            jobs = [pool.submit(translate.propose, name, sample, *args, known=known) for sample in samples]
            for n, job in enumerate(concurrent.futures.as_completed(jobs), 1):
                got = job.result()
                for a, b in got[0]:
                    got_terms.setdefault(a, b)
                for line in got[1]:  # el mismo personaje en dos trozos: la primera nota, o la más larga
                    who = line.split(":")[0]  # de un conocido (cada trozo amplía lo suyo)
                    if who not in got_people or (who in known_names and len(line) > len(got_people[who])):
                        got_people[who] = line
                found.put(("progress", n))
        found.put(([[a, b] for a, b in got_terms.items()], list(got_people.values())))
    except Exception as e:  # TranslateError ya viene en español
        found.put(str(e) or type(e).__name__)


def show_glossary(ui):
    """Lo que guía a la IA, en pestañas: glosario (tabla con las veces que sale cada término), personajes (una
    fila por personaje) y estilo. Glosario y personajes son de la serie; el estilo, de las preferencias. En
    dos cajas de texto, con muchos términos y notas largas, todo se leía como un solo párrafo."""
    win, owner, work, done, prefs, src, dst = ui.win, ui.owner, ui.work, ui.done, ui.prefs, ui.src, ui.dst
    engine, model, base, api_key, status = ui.engine, ui.model, ui.base, ui.api_key, ui.status
    box, inner = owner.dialog("Glosario y estilo de traducción", modal=True, parent=win)
    box.resize(*theme.DIALOG["l"])
    whole = "\n".join(t for _, _, t in translate.units(owner.book, 0, len(owner.book.blocks)))
    # Lo de otros tomos se ve y se usa sin copiarlo en este: {nombre: (traducción o nota, tomo)}
    series = work["series"]
    lent_terms = {a: (b, volume) for a, b, volume in series.new_pairs(owner.tr_glossary)}
    lent_people = {a: (b, volume) for a, b, volume in series.new_people(owner.tr_notes)}
    clashes = series.conflicts(owner.tr_glossary)
    tabs = QTabWidget()
    inner.addWidget(tabs, 1)

    def table(headings):
        grid = QTableWidget(0, len(headings))
        grid.setHorizontalHeaderLabels(headings)
        grid.verticalHeader().hide()
        grid.setAlternatingRowColors(True)
        grid.setShowGrid(False)
        grid.setWordWrap(True)
        grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        grid.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft)
        return grid

    def page(*parts):
        widget = QWidget()
        lay = QVBoxLayout(widget)
        lay.setContentsMargins(0, 10, 0, 0)
        lay.setSpacing(8)
        for part in parts:
            if isinstance(part, QHBoxLayout):
                lay.addLayout(part)
            else:
                lay.addWidget(part, 1 if isinstance(part, (QTableWidget, QPlainTextEdit)) else 0)
        return widget

    def explain(text):
        label = qtk.label(text, "muted")
        label.setWordWrap(True)
        return label

    def item(text, fixed=False):
        cell = QTableWidgetItem(text)
        if fixed:  # se cuenta o se elige con un botón, no se escribe
            cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
            cell.setForeground(QColor(theme.colors(owner.dark)["muted"]))
        return cell

    def part_of(grid):
        return "terms" if grid is terms else "people"

    def state_of(grid, n):
        cell = grid.item(n, STATE[part_of(grid)])
        return cell.data(Qt.ItemDataRole.UserRole) if cell else ""

    def texts(grid, n):
        return [grid.item(n, c).text() for c in range(grid.columnCount() - 1)]

    def set_state(grid, n, state, text="", tip=""):
        """Cómo se decidió la fila n, con palabras y no solo con la letra: «» es que la aceptó una persona."""
        part, tones = part_of(grid), theme.colors(owner.dark)
        cell = grid.item(n, STATE[part])
        name = grid.item(n, 0).text().strip()
        if part == "terms" and not text and state in ("", PROPOSED) and name in clashes:
            other, volume = clashes[name]
            text = f"{'Propuesto' if state else 'Aceptado'}. En el tomo {volume}: «{other}»"
            tip = (f"Se usa lo del tomo {volume} hasta que lo confirmes." if state and name.casefold() not in series.guesses else
                   "Se usa lo de este tomo.")
            tone = "warn"
        else:
            tone = {PROPOSED: "warn", LOCKED: "ok"}.get(state, "muted")
        cell.setData(SAID, texts(grid, n))
        cell.setData(Qt.ItemDataRole.UserRole, state)
        cell.setText(text or {"": "Aceptado", PROPOSED: "Propuesto por la IA", LOCKED: "Bloqueado"}.get(state, state))
        cell.setToolTip(tip or {PROPOSED: "Nadie lo ha confirmado: cede ante lo decidido en otro tomo. Se confirma con el botón "
                                          "o al corregirlo.", LOCKED: "La IA y las importaciones no lo cambian."}.get(state, ""))
        cell.setForeground(QColor(tones[tone]))
        for c in range(grid.columnCount()):
            if c != STATE[part] and (part == "people" or c != 2):
                flags = grid.item(n, c).flags()
                editable = Qt.ItemFlag.ItemIsEditable
                grid.item(n, c).setFlags(flags & ~editable if state == LOCKED else flags | editable)

    def corrected(grid, cell):
        """Lo que una persona cambia deja de ser una propuesta."""
        n = cell.row()
        if state_of(grid, n) in (PROPOSED, LENT) and grid.item(n, STATE[part_of(grid)]).data(SAID) != texts(grid, n):
            set_state(grid, n, "")

    # Glosario
    terms = table(["Original", "Traducción", "En el tomo", "Qué es", "Otros nombres", "Estado"])
    head = terms.horizontalHeader()
    head.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    head.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    head.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
    terms.setColumnWidth(4, 140)
    terms.setColumnWidth(5, 170)

    def add_term(a="", b="", card=None, state=None):
        n, card = terms.rowCount(), card or {}
        terms.insertRow(n)
        times = whole.count(a) if a else 0
        for c, cell in enumerate((item(a), item(b), item(convert.counted(times, "vez", "veces") if a else "", True),
                                  item(card.get("kind", "")), item(card.get("aliases", "")), item("", True))):
            terms.setItem(n, c, cell)
        set_state(terms, n, card.get("state", "") if state is None else state)
        return n

    term_search = QLineEdit()
    term_search.setPlaceholderText("Buscar término")
    term_search.setClearButtonEnabled(True)

    def find_terms():
        query = term_search.text().strip().lower()
        for n in range(terms.rowCount()):
            terms.setRowHidden(n, bool(query) and not any(
                query in (terms.item(n, c).text() if terms.item(n, c) else "").lower() for c in (0, 1)))

    term_search.textChanged.connect(lambda _: find_terms())

    def new_row(grid, add):
        term_search.clear()
        n = add()
        grid.setCurrentCell(n, 0)
        grid.scrollToItem(grid.item(n, 0))
        grid.editItem(grid.item(n, 0))

    def remove(grid):
        lent, rows_now, kept, locked = lent_terms if grid is terms else lent_people, cells(grid), False, False
        for n in sorted({i.row() for i in grid.selectedIndexes()}, reverse=True):
            if borrowed(lent, *rows_now[n]):
                kept = True
            elif state_of(grid, n) == LOCKED:
                locked = True
            else:
                grid.removeRow(n)
        if kept:
            note.setText("Lo que viene en cursiva es de otro tomo y no se quita aquí: cámbialo y este tomo usará lo tuyo.")
        elif locked:
            note.setText("Lo bloqueado no se quita: desbloquéalo antes.")
        titles()

    def borrowed(lent, a, b):
        """La fila (a, b) está como la dejó otro tomo."""
        return a in lent and lent[a][0] == b

    def lend(grid, n, volume):
        """Marca la fila n como de otro tomo."""
        tip = f"Viene del tomo {volume}. Se usa sin copiarlo en este; si lo cambias, el cambio es de este."
        for c in (0, 1):
            cell = grid.item(n, c)
            font = cell.font()
            font.setItalic(True)
            cell.setFont(font)
            cell.setToolTip(tip)
        guess = grid.item(n, 0).text().casefold() in series.guesses
        set_state(grid, n, LENT, f"Del tomo {volume}" + (", propuesto por la IA" if guess else ""), tip)

    def import_csv():
        chosen = filedialog.askopenfilename(filetypes=[("CSV o TSV", "*.csv *.tsv *.txt")], parent=box)
        if not chosen:
            return
        try:
            loaded = translate.import_glossary_csv(chosen)
        except OSError as e:
            messagebox.showerror("Importar glosario", f"No se pudo leer el archivo: {disk_reason(e)}", parent=box)
            return
        existing = {(terms.item(r, 0).text().strip().casefold() if terms.item(r, 0) else "")
                    for r in range(terms.rowCount())}
        added = 0
        for a, b in loaded:
            if a.casefold() not in existing:
                add_term(a, b)
                existing.add(a.casefold())
                added += 1
        titles()
        note.setText(f"Glosario: {convert.counted(added, 'término importado', 'términos importados')}.")

    def export_csv():
        chosen = filedialog.asksaveasfilename(filetypes=[("CSV", "*.csv"), ("TSV", "*.tsv")],
                                              initialfile="glosario.csv", parent=box)
        if not chosen:
            return
        delim = "\t" if chosen.lower().endswith(".tsv") else ","
        pairs = [(terms.item(r, 0).text().strip() if terms.item(r, 0) else "",
                  terms.item(r, 1).text().strip() if terms.item(r, 1) else "")
                 for r in range(terms.rowCount())]
        try:
            translate.export_glossary_csv(pairs, chosen, delimiter=delim)
        except OSError as e:
            messagebox.showerror("Exportar glosario", f"No se pudo guardar: {disk_reason(e)}", parent=box)
            return
        note.setText(f"Glosario exportado ({convert.counted(len(pairs), 'término')}).")

    def export_tmx():
        chosen = filedialog.asksaveasfilename(filetypes=[("Memoria TMX", "*.tmx")],
                                              initialfile="memoria.tmx", parent=box)
        if not chosen:
            return
        out = chosen if chosen.lower().endswith(".tmx") else chosen + ".tmx"
        try:
            # Una frase que se repite con la misma traducción, una vez; con traducciones distintas, cada una
            once = {(v.get("source", ""), v["text"]): v for v in done.values()}
            n = translate.export_memory_tmx(once, out, src=src.currentData(), dst=dst.currentData())
        except OSError as e:
            messagebox.showerror("Exportar memoria", f"No se pudo guardar: {disk_reason(e)}", parent=box)
            return
        note.setText(f"Memoria TMX exportada ({convert.counted(n, 'párrafo')}).")

    def import_tmx():
        chosen = filedialog.askopenfilename(filetypes=[("Memoria TMX", "*.tmx")], parent=box)
        if not chosen:
            return
        try:
            entries = translate.import_memory_tmx(chosen, dst=dst.currentData())
        except Exception as e:
            messagebox.showerror("Importar memoria", f"No se pudo leer el archivo TMX: {e}", parent=box)
            return
        texts, new = collections.defaultdict(dict), {}
        for s_text, t_text, s_lang, d_lang in entries:
            texts[translate.key(s_text)][t_text] = {"text": t_text, "hand": False, "src": s_lang, "dst": d_lang,
                                                    "source": s_text, "memory": True}
        for code, found in texts.items():
            ids = [k for k in ui.twins.get(code, ()) if k not in done] or [code] * (code not in ui.twins and code not in done)
            # Varias para la misma frase: en su orden si hay una por sitio; si no, no se sabe cuál es cuál
            if len(found) in (1, len(ids)):
                new |= dict(zip(ids, found.values() if len(found) > 1 else [*found.values()] * len(ids)))
        if new:
            ui.put(new)
            ui.fill()
        note.setText(f"Memoria TMX: {convert.counted(len(new), 'párrafo importado', 'párrafos importados')}.")

    others = ""
    if series.names:
        others = (" La IA ve además cómo escriben ellos " + convert.counted(len(series.names), "nombre") + ": "
                  + ", ".join(series.names[:6]) + ("…" if len(series.names) > 6 else "."))
    elif not series.numbered:
        others = (" Este tomo no tiene número: de los demás solo valen los términos y nombres que salen en él, no las notas "
                  "de personajes. Ponlo en «Editar datos».")
    tabs.addTab(page(explain("Cada término se traduce siempre así («Witch Cult» → «Culto de la Bruja»). Un nombre que "
                             "debe quedar igual, igual en las dos columnas. Pasa a los tomos siguientes de la serie. "
                             "Doble clic en una celda para cambiarla."
                             + ("" if not lent_terms else " En cursiva, los de otros tomos hasta este."
                                if series.numbered else " En cursiva, los de otros tomos.") + others),
                     qtk.row(term_search, 1, qtk.button("Añadir término", lambda: new_row(terms, add_term)),
                          qtk.button("Quitar", lambda: remove(terms)),
                          qtk.button("Importar CSV…", import_csv), qtk.button("Exportar CSV…", export_csv),
                          qtk.button("Importar TMX…", import_tmx), qtk.button("Exportar TMX…", export_tmx)), terms), "")

    # Personajes
    people = table(["Personaje", "Cómo es, cómo habla y a quién trata de tú o de usted", "Género", "Trato y honoríficos",
                    "Otros nombres", "Relaciones", "Estado"])
    people.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
    people.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    for c, width in enumerate((130, 0, 80, 130, 120, 120, 130)):
        if width:
            people.setColumnWidth(c, width)

    def add_person(name="", about="", card=None, state=None):
        n, card = people.rowCount(), card or {}
        people.insertRow(n)
        for c, cell in enumerate((item(name), item(about), *(item(card.get(f, "")) for f in CARD["people"]), item("", True))):
            people.setItem(n, c, cell)
        bold = people.item(n, 0).font()
        bold.setBold(True)
        people.item(n, 0).setFont(bold)
        set_state(people, n, card.get("state", "") if state is None else state)
        people.resizeRowToContents(n)
        return n

    def fit():
        if shiboken6.isValid(people):
            people.resizeRowsToContents()

    people.itemChanged.connect(lambda cell: people.resizeRowToContents(cell.row()))
    # La nota ocupa lo que dejan las demás columnas: hasta que se ve la pestaña no se sabe, y las filas salían altísimas. Al
    # avisar, la columna mide aún lo de antes: se ajustan justo después
    people.horizontalHeader().sectionResized.connect(lambda c, *_: qtk.after(0, fit) if c == 1 else None)
    terms.itemChanged.connect(lambda cell: corrected(terms, cell))
    people.itemChanged.connect(lambda cell: corrected(people, cell))
    tabs.addTab(page(explain("Una fila por personaje: así la IA no equivoca el género ni el trato (Google y DeepL no "
                             "las leen). Pasa a los tomos siguientes de la serie." + (" En cursiva, los de otros tomos hasta este."
                                                                if lent_people else "")),
                     qtk.row(1, qtk.button("Añadir personaje", lambda: new_row(people, add_person)),
                          qtk.button("Quitar", lambda: remove(people))), people), "")

    # Estilo
    variant, honorifics = QComboBox(), QCheckBox("Mantener honoríficos (-san, -kun…)")
    chapter = QCheckBox("La IA ve el capítulo entero")
    for code, label in translate.VARIANTS.items():
        variant.addItem(label, code)
    variant.setCurrentIndex(max(0, variant.findData(prefs.get("variant", ""))))
    honorifics.setChecked(bool(prefs.get("honorifics", True)))
    chapter.setChecked(translate.profile_name(prefs) == "completo")
    general = QPlainTextEdit()
    general.setTabChangesFocus(True)
    for widget, name in ((terms, "Glosario"), (people, "Personajes"), (term_search, "Buscar término"), (variant, "Español de"),
                         (general, "Indicaciones para todo el libro")):
        widget.setAccessibleName(name)
    general.setPlaceholderText("Indicaciones para todo el libro, una por línea: la voz que narra, cómo van los diálogos… "
                               "(p. ej. «Los monstruos hablan en tercera persona»)")
    tabs.addTab(page(qtk.row(QLabel("Español de:"), variant, 1),
                     explain("Solo cuando el destino es español: España usa «vosotros» y su vocabulario; "
                             "Latinoamérica, «ustedes» y palabras que se entienden en todos los países."),
                     honorifics,
                     explain("Marcado, «Subaru-kun» se queda igual. Sin marcar, la IA lo cambia por la forma "
                             "de tratarse del español (el tono, «señorita», «maestro»…)."),
                     chapter,
                     explain("Con el capítulo original delante, la IA sabe quién habla y qué viene después. "
                             "Gasta más texto de entrada, que las API cobran rebajado al repetirse; los "
                             "modelos en tu equipo no lo reciben. Es el perfil «Completo»; los demás están en «Plan "
                             "y presupuesto…»."),
                     qtk.label("INDICACIONES GENERALES", "muted"), general), "Estilo")

    mine, theirs = owner.tr_cards, series.cards
    named = {name: card for name, card in mine.get("people", {}).items() if set(card) - {"state"}}  # con ficha y quizá sin nota
    # tr_notes guarda personajes («Nombre: nota») e indicaciones generales, una por línea
    for line in owner.tr_notes.splitlines():
        person = notes_of(line)
        if person:
            named.pop(person[0][0], None)
            add_person(*person[0], mine.get("people", {}).get(person[0][0]))
        elif line.strip():
            general.appendPlainText(line.strip())
    for a, b in owner.tr_glossary:
        add_term(a, b, mine.get("terms", {}).get(a.strip()))
    for part, grid, add, lent in (("terms", terms, add_term, lent_terms), ("people", people, add_person, lent_people)):
        for a, (b, volume) in lent.items():
            named.pop(a, None)
            lend(grid, add(a, b, {**theirs.get(part, {}).get(a, {}), **mine.get(part, {}).get(a, {})}), volume)
    for name, card in named.items():
        add_person(name, "", card)

    def cells(grid):
        return [[(grid.item(n, c).text() if grid.item(n, c) else "").strip() for c in (0, 1)]
                for n in range(grid.rowCount())]

    def card(grid, n):
        """La ficha de la fila n, como la guarda la revisión."""
        part, state = part_of(grid), state_of(grid, n)
        found = {f: grid.item(n, c).text().strip() for f, c in CARD[part].items() if grid.item(n, c).text().strip()}
        return found | ({"state": state} if state in (PROPOSED, LOCKED) else {})

    def cards():
        """Las fichas de este tomo: sin las que son de otro y no se han tocado."""
        out = {}
        for part, grid in (("terms", terms), ("people", people)):
            for n, (a, _) in enumerate(cells(grid)):
                lent = {k: v for k, v in theirs.get(part, {}).get(a, {}).items() if k != "state"}
                if a and card(grid, n) and not (state_of(grid, n) == LENT and card(grid, n) == lent):
                    out.setdefault(part, {}).setdefault(a, card(grid, n))
        return out

    def pairs():
        out = {}
        for a, b in cells(terms):
            if a and b and not borrowed(lent_terms, a, b):
                out.setdefault(a, b)
        return [[a, b] for a, b in out.items()]

    def notes():
        lines = [line.strip() for line in general.toPlainText().splitlines() if line.strip()]
        return "\n".join(lines + [f"{a}: {b}" for a, b in cells(people)
                                  if a and b and not borrowed(lent_people, a, b)])

    def titles():
        tabs.setTabText(0, f"Glosario ({terms.rowCount()})")
        tabs.setTabText(1, f"Personajes ({people.rowCount()})")

    terms.model().rowsInserted.connect(lambda *_: titles())
    people.model().rowsInserted.connect(lambda *_: titles())
    titles()
    note = qtk.label("", "muted")
    note.setWordWrap(True)
    inner.addWidget(note)

    def add_names():
        """Los nombres propios de este tomo que salen 5 veces o más, iguales en los dos lados para corregir."""
        have = {a for a, _ in cells(terms)}
        names = sorted(((n, f) for f, n in convert.proper_names(owner.book).items() if n >= 5 and f not in have),
                       reverse=True)
        if not names:
            messagebox.showinfo("Glosario de traducción", "No hay nombres nuevos que salgan 5 veces o más en "
                                                          "este tomo.", parent=box)
            return
        for _, f in names:
            add_term(f, f)
        tabs.setCurrentIndex(0)
        note.setText(f"{convert.counted(len(names), 'nombre añadido', 'nombres añadidos')} al glosario, igual "
                     f"en los dos lados: cambia la traducción de los que no se queden así.")

    def suggest():
        """La IA lee el libro y propone términos y personajes; nada se guarda sin «Aceptar»."""
        name, info = engine.currentText(), translate.ENGINES[engine.currentText()]
        if info["kind"] not in translate.AI:
            messagebox.showinfo("Glosario y estilo", "Esto lo propone una IA: elige una en «Motor» (OpenAI, "
                                                     "DeepSeek, Claude, Gemini…).", parent=box)
            return
        if info.get("key") and not api_key.text().strip():
            messagebox.showerror("Glosario y estilo", f"Falta la clave de {name}.", parent=box)
            return
        if not owner.may_send(privacy.translation(name, base.text().strip(), model.currentText().strip()), box):
            return
        # Cuatro trozos repartidos por el libro (el principio solo trae créditos y pocos personajes), pedidos a
        # la vez: tarda lo que uno y la ventana puede decir cuántos van
        step = max(1, (len(whole) - 7500) // 3)
        samples = [whole[n * step:n * step + 7500] for n in range(4)] if len(whole) > 30000 else [whole]
        names = [f for f, _ in sorted(convert.proper_names(owner.book).items(), key=lambda p: -p[1])[:60]]
        args = (src.currentData(), dst.currentData(), api_key.text().strip(), model.currentText().strip(),
                base.text().strip() if info.get("custom") else "", names, whole)
        found, started = queue.Queue(), time.time()
        # Las notas de los tomos anteriores: la IA amplía la de un personaje si este tomo cuenta algo nuevo
        known = [f"{a}: {b}" for a, b in cells(people) if a and b]
        known_names = {line.split(":")[0] for line in known}

        suggest_btn.setEnabled(False)
        suggest_btn.setText(f"Leyendo el libro… 0 de {len(samples)}")
        threading.Thread(target=_propose_glossary, args=(found, samples, name, args, known, known_names),
                         daemon=True).start()

        def wait():
            if not shiboken6.isValid(box):
                return
            try:
                result = found.get_nowait()
                while result[0] == "progress":
                    suggest_btn.setText(f"Leyendo el libro… {result[1]} de {len(samples)}")
                    result = found.get_nowait()
            except queue.Empty:
                note.setText(f"La IA lee {convert.counted(len(samples), 'trozo', 'trozos')} del libro a la "
                             f"vez; suele tardar un minuto. Van {int(time.time() - started)} s.")
                qtk.after(200, wait)
                return
            suggest_btn.setText("Proponer con la IA")
            suggest_btn.setEnabled(True)
            if isinstance(result, str):
                note.setText("")
                messagebox.showerror("Glosario y estilo", result, parent=box)
                return
            have, known = {a: (n, b) for n, (a, b) in enumerate(cells(terms))}, {a for a, _ in cells(people)}
            new_terms = [(a, b) for a, b in result[0] if a not in have]
            new_people = [line.partition(":")[::2] for line in result[1] if line.split(":")[0] not in known]
            for a, b in new_terms:
                add_term(a, b, state=PROPOSED)
            differ = [(a, b) for a, b in result[0] if a in have and have[a][1] and b.casefold() != have[a][1].casefold()]
            for a, b in differ:  # lo decidido no lo cambia una propuesta: se dice
                terms.item(have[a][0], 1).setToolTip(f"La IA propone «{b}».")
            # La nota ampliada de un conocido, en su fila: en cursiva y con la anterior en el tooltip
            rows_now, grown, shut = {a: (n, b) for n, (a, b) in enumerate(cells(people))}, 0, 0
            for line in result[1]:
                who, _, about = (part.strip() for part in line.partition(":"))
                if who in rows_now and about and about != rows_now[who][1] and people.item(rows_now[who][0], 1):
                    n, cell = rows_now[who][0], people.item(rows_now[who][0], 1)
                    if state_of(people, n) == LOCKED:
                        cell.setToolTip(f"La IA propone: {about}")
                        shut += 1
                        continue
                    was = state_of(people, n)  # antes de escribir: corregir una fila de otro tomo la hace de este
                    cell.setText(about)
                    font = cell.font()
                    font.setItalic(True)
                    cell.setFont(font)
                    cell.setToolTip(f"Antes: {rows_now[who][1]}")
                    cell.setData(BEFORE, (rows_now[who][1], was))
                    set_state(people, n, PROPOSED)
                    grown += 1
            for a, b in new_people:
                add_person(a.strip(), b.strip(), state=PROPOSED)
            found_text = [convert.counted(len(new_terms), 'término nuevo', 'términos nuevos'),
                          convert.counted(len(new_people), 'personaje nuevo', 'personajes nuevos')]
            if grown:
                found_text.append(convert.counted(grown, "nota ampliada", "notas ampliadas")
                                  + " (en cursiva; al elegir la fila sale la anterior)")
            stay = len(differ) + shut
            note.setText(f"La IA propone {', '.join(found_text[:-1])} y {found_text[-1]}: revísalos antes de "
                         f"aceptar." + (f" {convert.counted(stay, 'cosa ya decidida sigue', 'cosas ya decididas siguen')} como "
                                        f"estaba{'n' if stay > 1 else ''}; al elegir la fila sale lo que propone la IA." if stay else ""))

        qtk.after(200, wait)

    def accept():
        owner.tr_glossary, owner.tr_notes, owner.tr_cards = pairs(), notes(), cards()
        if chapter.isChecked() != (translate.profile_name(prefs) == "completo"):  # la casilla es el perfil «Completo»
            prefs["profile"] = "completo" if chapter.isChecked() else "economico"
        prefs.update(variant=variant.currentData(), honorifics=honorifics.isChecked(),
                     chapter=chapter.isChecked())
        ui.remember()
        owner.save_review()  # glosario y personajes van con la serie: que no dependan de otro guardado
        ui.refresh(set(done))  # un término nuevo del glosario puede dejar traducciones en «Dudoso»
        ui.show_engine()  # el perfil y lo que aún viene de otros tomos
        box.close()

    def here():
        return people if tabs.currentIndex() == 1 else terms

    def confirm():
        """Las filas elegidas pasan a estar decididas."""
        grid = here()
        for n in {i.row() for i in grid.selectedIndexes()}:
            if state_of(grid, n) == PROPOSED:
                set_state(grid, n, "")
        chosen_row()

    def lock():
        """Bloquea las filas elegidas o, si ya lo están todas, las desbloquea. Una de otro tomo no: se bloquea en el suyo."""
        grid = here()
        chosen = [n for n in sorted({i.row() for i in grid.selectedIndexes()}) if state_of(grid, n) != LENT]
        free = any(state_of(grid, n) != LOCKED for n in chosen)
        for n in chosen:
            set_state(grid, n, LOCKED if free else "")
        chosen_row()

    def undo():
        """Las notas que amplió la IA en las filas elegidas vuelven a decir lo de antes."""
        for n in {i.row() for i in people.selectedIndexes()}:
            cell = people.item(n, 1)
            if cell and cell.data(BEFORE):
                text, state = cell.data(BEFORE)
                font = cell.font()
                font.setItalic(state == LENT)
                cell.setFont(font)
                cell.setData(BEFORE, None)
                cell.setToolTip("")
                cell.setText(text)
                if state == LENT:
                    lend(people, n, lent_people[people.item(n, 0).text()][1])
                else:
                    set_state(people, n, state)
        chosen_row()

    def chosen_row():
        """Lo que se puede hacer con las filas elegidas y, sin ratón, lo que dice su aviso."""
        grid, part = here(), tabs.currentIndex()
        picked = sorted({i.row() for i in grid.selectedIndexes()}) if part < 2 else []
        states = [state_of(grid, n) for n in picked]
        own = [state for state in states if state != LENT]
        confirm_btn.setEnabled(PROPOSED in states)
        lock_btn.setEnabled(bool(own))
        lock_btn.setText("Desbloquear" if own and set(own) == {LOCKED} else "Bloquear")
        undo_btn.setVisible(part == 1 and any(people.item(n, 1) and people.item(n, 1).data(BEFORE) for n in picked))
        tip = grid.item(picked[0], 1).toolTip() if len(picked) == 1 and grid.item(picked[0], 1) else ""
        if tip:
            note.setText(tip)

    def export_canon():
        chosen = filedialog.asksaveasfilename(filetypes=[("Canon", "*.json")], initialfile="canon.json", parent=box)
        if not chosen:
            return
        try:
            series_engine.export_canon(chosen, pairs(), notes(), cards())
        except OSError as e:
            messagebox.showerror("Exportar canon", f"No se pudo guardar: {disk_reason(e)}", parent=box)
            return
        note.setText("Canon exportado: el glosario, los personajes y las indicaciones de este tomo.")

    def import_canon():
        chosen = filedialog.askopenfilename(filetypes=[("Canon", "*.json")], parent=box)
        if not chosen:
            return
        try:
            new_pairs, new_notes, new_cards = series_engine.import_canon(chosen)
        except (OSError, ValueError) as e:
            messagebox.showerror("Importar canon", disk_reason(e), parent=box)
            return
        people_new, lines = [], []
        for line in filter(str.strip, new_notes.splitlines()):
            (people_new.extend if notes_of(line) else lines.append)(notes_of(line) or line.strip())
        added = kept = 0
        for part, grid, add, found in (("terms", terms, add_term, new_pairs), ("people", people, add_person, people_new)):
            have = {a.casefold(): b for a, b in cells(grid)}
            for a, b in found:
                if a.casefold() not in have:
                    add(a, b, new_cards.get(part, {}).get(a))
                    added += 1
                kept += have.get(a.casefold(), b) != b
        written = general.toPlainText().splitlines()
        for line in lines:
            if line not in written:
                general.appendPlainText(line)
        note.setText(f"{convert.counted(added, 'entrada importada', 'entradas importadas')}."
                     + (f" {convert.counted(kept, 'ya estaba y dice', 'ya estaban y dicen')} otra cosa en el archivo: "
                        f"{'se queda' if kept == 1 else 'se quedan'} como {'está' if kept == 1 else 'están'} aquí." if kept else ""))

    suggest_btn = qtk.button("Proponer con la IA", suggest)
    confirm_btn, lock_btn = qtk.button("Confirmar", confirm), qtk.button("Bloquear", lock)
    confirm_btn.setToolTip("Lo propuesto por la IA en las filas elegidas queda decidido")
    lock_btn.setToolTip("Ni la IA ni una importación cambian las filas elegidas; otra vez, las desbloquea")
    undo_btn = qtk.button("Volver a la nota de antes", undo)
    undo_btn.hide()
    tabs.currentChanged.connect(lambda _: chosen_row())
    for grid in (terms, people):
        grid.itemSelectionChanged.connect(chosen_row)
    chosen_row()
    inner.addLayout(qtk.row(confirm_btn, lock_btn, undo_btn, 1, qtk.button("Importar canon…", import_canon),
                         qtk.button("Exportar canon…", export_canon)))
    inner.addLayout(qtk.row(qtk.button("Añadir nombres de este tomo", add_names), suggest_btn, 1,
                         qtk.button("Aceptar", accept, "primary"), qtk.button("Cancelar", box.close)))
    box.show()
    win.glossary_box = {"box": box, "terms": terms, "people": people, "general": general, "tabs": tabs,
                        "variant": variant, "honorifics": honorifics, "chapter": chapter, "suggest": suggest,
                        "accept": accept, "note": note, "add_term": add_term, "add_person": add_person,
                        "add_names": add_names, "pairs": pairs, "notes": notes, "cards": cards, "confirm": confirm,
                        "lock": lock, "undo": undo, "export_canon": export_canon, "import_canon": import_canon}
