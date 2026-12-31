"""«Biblia de serie»: las fichas, el glosario y los hechos de todos los tomos, con su procedencia, en una sola lista."""
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QHeaderView, QLabel, QLineEdit, QMenu, QPlainTextEdit, QTreeWidget,
                               QTreeWidgetItem)

from lnc.motor import convert, series
from lnc.motor.series import bible
from lnc.qt import qtk, theme
from lnc.qt.qtk import messagebox
from lnc.util.system import disk_reason

ROLE = Qt.ItemDataRole.UserRole
NOTHING = "Escribe el nombre y lo que se sabe de él."


def _vocab(app):
    return {"tr_glossary": app.tr_glossary, "tr_notes": app.tr_notes, "tr_cards": app.tr_cards}


def _keep(app, vocab, timeline):
    """Guarda la biblia del tomo si cambió. True si quedó guardada."""
    if vocab == _vocab(app) and timeline == app.timeline:
        return False
    app.timeline = timeline
    for name, value in vocab.items():
        setattr(app, name, value)
    if app.save_review():
        app.status.setText("Biblia de serie guardada en la revisión del tomo")
        return True
    return False


def _flat(text):
    return " ".join(re.sub(r"[\u2028\u2029\ufffc]", " ", text).split())


def find_block(app, fragment):
    """El bloque del libro que tiene fragment, o None."""
    wanted = _flat(fragment).strip("… ").casefold()
    return next((k for k, b in enumerate(app.book.blocks) if wanted and wanted in _flat(convert.body_text(b)).casefold()), None)


def add_fact(app, parent, fragment, chapter):
    """«Añadir a la biblia de serie…» del editor: un hecho con el trozo elegido como procedencia."""
    fragment = _flat(fragment)
    found = fact_dialog(app, parent, {"chapter": chapter, "fragment": fragment, "subject": fragment if len(fragment) <= 40 else ""})
    return bool(found) and _keep(app, _vocab(app), [*app.timeline, found])


def _form(app, parent, title, fields):
    win, column = app.dialog(title, modal=True, parent=parent)
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
    form = QFormLayout()
    for name, field in fields:
        if name:
            field.setAccessibleName(name)
            form.addRow(name, field)
        else:
            form.addRow(field)
    column.addLayout(form)
    column.addLayout(qtk.row(1, qtk.button("Guardar", win.accept, "primary"), qtk.button("Cancelar", win.reject)))
    return win


def _ask(win, read):
    """Lo escrito cuando vale, o None si se cancela. read() da el porqué, un texto, mientras no valga."""
    out = None
    while win.exec():
        out = read()
        if not isinstance(out, str):
            break
        messagebox.showinfo(win.windowTitle(), out, parent=win)
        out = None
    win.deleteLater()
    return out


def fact_dialog(app, parent, old):
    kind, chapter = QComboBox(), QComboBox()
    kind.addItems(bible.KINDS)
    kind.setCurrentText(old.get("kind", bible.KINDS[0]))
    chapter.setEditable(True)
    chapter.addItems([title for _, _, title in app.translation_sections()])
    chapter.setCurrentText(old.get("chapter", ""))
    limits = dict(bible.FIELDS)
    subject, names = QLineEdit(old.get("subject", "")), QLineEdit(old.get("aliases", ""))
    subject.setMaxLength(limits["subject"])
    names.setMaxLength(limits["aliases"])
    names.setPlaceholderText("Separados por comas; también en japonés")
    fact, fragment = QPlainTextEdit(old.get("fact", "")), QPlainTextEdit(old.get("fragment", ""))
    for edit in (fact, fragment):
        edit.setTabChangesFocus(True)
        edit.setMaximumHeight(90)
    details = {name: QLineEdit(old.get(name, "")) for name in ("other", "attribute", "value", "moment")}
    for name, edit in details.items():
        edit.setMaxLength(limits[name])
    details["attribute"].setPlaceholderText("edad, ojos, cabello, carácter, habilidad, estado…")
    details["moment"].setPlaceholderText("día 3, año 1874, 12/4/1874…")
    share = QCheckBox("Usar como contexto al traducir los capítulos y tomos posteriores")
    share.setChecked(bool(old.get("share")))
    meant = QCheckBox("Es un cambio de la historia: no lo señales como contradicción")
    meant.setChecked(bool(old.get("meant")))
    win = _form(app, parent, "Hecho de la serie", (
        ("Categoría", kind), ("Nombre o término", subject), ("Otros nombres", names), ("Hecho", fact), ("Capítulo", chapter),
        ("Fragmento", fragment), ("Con quién", details["other"]), ("Atributo", details["attribute"]), ("Valor", details["value"]),
        ("Cuándo", details["moment"]), ("", share), ("", meant)))

    def read():
        for name, edit in (("Hecho", fact), ("Fragmento", fragment)):
            limit = limits["fact" if edit is fact else "fragment"]
            if len(edit.toPlainText()) > limit:
                return f"{name}: {limit} letras como mucho."
        found = bible.clean([{"kind": kind.currentText(), "chapter": chapter.currentText(), "subject": subject.text(), "aliases": names.text(),
                              "fact": fact.toPlainText(), "fragment": fragment.toPlainText(), "share": share.isChecked(),
                              "meant": meant.isChecked(), **{name: edit.text() for name, edit in details.items()}}])
        return found[0] if found else NOTHING
    return _ask(win, read)


def card_dialog(app, parent, source, name="", text="", card=None):
    """La ficha de un personaje o un término: (nombre, nota o traducción, ficha), o None."""
    card, person = card or {}, source == bible.PERSON
    subject, about = QLineEdit(name), QLineEdit(text)
    labels = {"aliases": "Otros nombres", "gender": "Género", "manner": "Trato", "relations": "Relaciones", "kind": "Qué es"}
    fields = {f: QLineEdit(card.get(f, "")) for f in series.cards.FIELDS["people" if person else "terms"]}
    win = _form(app, parent, "Personaje" if person else "Término", [
        ("Nombre" if person else "Original", subject), ("Nota" if person else "Traducción", about), *((labels[f], w) for f, w in fields.items())])

    def read():
        new = {f: w.text().strip() for f, w in fields.items() if w.text().strip()}
        if card.get("state") == series.LOCKED:
            new["state"] = series.LOCKED
        # «Nombre: nota» se guarda en una línea: dos puntos en el nombre la partirían
        named = " ".join(subject.text().replace(":", " ").split() if person else subject.text().split())
        said = " ".join(about.text().split())
        return (named, said, new) if named and (said or person and new) else NOTHING
    return _ask(win, read)


def show(app):
    name, volume = app.series_var.get().strip(), app.volume_var.get().strip()
    record = series.load_series(name) if name else None
    chapters = app.translation_sections()
    now = {"vocab": _vocab(app), "timeline": list(app.timeline)}
    win, column = app.dialog(f"Biblia de serie · {name or 'Sin serie'} · {volume or 'sin número'}", modal=True)
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
    win.resize(*theme.DIALOG["l"])
    if not name or series.volume_number(volume) is None:
        column.addWidget(qtk.label("Sin la serie y el número del tomo («Editar datos») no se sabe qué tomos van antes.", "muted"))
    search = QLineEdit(placeholderText="Buscar nombre, hecho, capítulo o tomo…")
    search.setClearButtonEnabled(True)
    kind, state, chapter = QComboBox(), QComboBox(), QComboBox()
    kind.addItems(["Todas las categorías", *bible.KINDS])
    state.addItem("Cualquier estado", None)
    for code, text in bible.STATES.items():
        state.addItem(text, code)
    chapter.addItems(["Todo el libro", *(title for _, _, title in chapters)])
    later = QCheckBox("Ver también los tomos posteriores o sin número")
    column.addLayout(qtk.row(search, kind, state))
    column.addLayout(qtk.row(QLabel("Lo que sale en"), chapter, 1, later))
    tree = QTreeWidget()
    tree.setRootIsDecorated(False)
    tree.setUniformRowHeights(True)
    tree.setHeaderLabels(("Tomo", "Categoría", "Nombre", "Hecho o traducción", "Capítulo", "Estado"))
    for n in (0, 1, 5):
        tree.header().setSectionResizeMode(n, QHeaderView.ResizeMode.ResizeToContents)
    tree.header().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
    tree.header().setStretchLastSection(False)
    for field, text in ((search, "Buscar"), (kind, "Categoría"), (state, "Estado"), (chapter, "Capítulo"), (tree, "Biblia de serie")):
        field.setAccessibleName(text)
    column.addWidget(tree, 1)
    detail = qtk.label("", "muted")
    detail.setWordWrap(True)
    detail.setMinimumHeight(56)
    detail.setAlignment(Qt.AlignmentFlag.AlignTop)
    column.addWidget(detail)
    shown = []

    def rows():
        return bible.everything(record, app.pdf, volume, now["vocab"], now["timeline"])

    def refresh(*_):
        at, text = tree.indexOfTopLevelItem(tree.currentItem()), None
        if chapter.currentIndex() > 0:
            start, end, _ = chapters[chapter.currentIndex() - 1]
            text = "\n".join(convert._plain(b) for b in app.book.blocks[start:end] if b.kind in ("p", "heading"))
        shown[:] = bible.find(rows(), search.text(), kind.currentText() if kind.currentIndex() else "", state.currentData(),
                              text=text, later=later.isChecked())
        tree.clear()
        for row in shown:
            mark = {bible.LATER: " (posterior)", bible.UNKNOWN: " (sin orden)"}.get(row["when"], "")
            item = QTreeWidgetItem(tree, [row["volume"] + mark, row["kind"], row["subject"], row["fact"], row["chapter"],
                                          bible.STATES[row["state"]] + ("" if row["share"] else " · privado")])
            item.setToolTip(3, row["fact"])
        tree.setCurrentItem(tree.topLevelItem(max(0, min(at, len(shown) - 1))))
        choose()

    def picked():
        n = tree.indexOfTopLevelItem(tree.currentItem())
        return shown[n] if 0 <= n < len(shown) else None

    def choose(*_):
        row = picked()
        mine = bool(row) and row["when"] == bible.NOW
        edit.setEnabled(mine)
        remove.setEnabled(mine)
        confirm.setEnabled(mine and row["state"] in (series.PROPOSED, bible.REJECTED))
        reject.setEnabled(mine and row["state"] == series.PROPOSED)
        goto.setEnabled(mine and bool(row["fragment"] or row["source"] != bible.FACT))
        lines = []
        if row:
            if row["fragment"]:
                lines.append(f"«{row['fragment']}»")
            if row["aliases"]:
                lines.append(f"También: {row['aliases']}")
            if row["source"] == bible.TERM:
                lines += [f"El tomo {r['volume']} lo traduce «{r['fact']}»" for r in rows() if r["source"] == bible.TERM and r["fact"] != row["fact"]
                          and r["subject"].casefold() == row["subject"].casefold() and r["when"] == bible.EARLIER and mine]
            lines += ["De otro tomo: se cambia en el suyo."] if not mine else []
        detail.setText("\n".join(lines))

    def change(row=None, source=bible.FACT):
        source = row["source"] if row else source
        if source == bible.FACT:
            here = chapters[chapter.currentIndex() - 1][2] if chapter.currentIndex() > 0 else ""
            found = fact_dialog(app, win, row or {"chapter": here})
            if found:
                if row:
                    now["timeline"][row["at"]] = found
                else:
                    now["timeline"].append(found)
        else:
            old = row["subject"] if row else ""
            found = card_dialog(app, win, source, old, *(bible.card_of(now["vocab"], source, old) if row else ()))
            if found:
                now["vocab"] = bible.put_card(now["vocab"], source, *found, old=old)
        refresh()

    def decide(yes):
        now["vocab"], now["timeline"] = bible.decide(now["vocab"], now["timeline"], picked(), yes)
        refresh()

    def delete():
        row = picked()
        if row["source"] == bible.FACT:
            now["timeline"].pop(row["at"])
        else:
            now["vocab"] = bible.put_card(now["vocab"], row["source"], "", "", {}, row["subject"])
        refresh()

    def go():
        row = picked()
        k = find_block(app, row["fragment"]) if row["fragment"] else next(
            (k for k, b in enumerate(app.book.blocks) if any(bible.appears(n, convert.body_text(b))
                                                             for n in (row["subject"], row["fact"], *series.cards.aliases(row)))), None)
        if k is None:
            detail.setText("Ese texto ya no está en el libro.")
            return
        win.accept()
        _keep(app, **now)
        editor = app.open_block(k)
        if editor and editor.goto_mark(k):
            editor.tell(f"{row['subject']}: {row['fact']}")

    def export():
        private = any(not r["share"] or r["state"] == bible.REJECTED for r in shown) and messagebox.askyesno(
            "Exportar biblia de serie", "¿Incluir también los hechos privados y los rechazados?", parent=win)
        path = qtk.filedialog.asksaveasfilename(parent=win, title="Exportar biblia de serie", initialfile=f"Biblia de {name or 'la serie'}.md",
                                                defaultextension=".md", filetypes=[("Markdown", "*.md"), ("Hoja de cálculo CSV", "*.csv"),
                                                                                   ("JSON", "*.json")])
        if path:
            try:
                count = bible.export(shown, path, name or "Sin serie", private=private)
            except OSError as e:
                messagebox.showerror("Exportar biblia de serie", f"No se pudo escribir: {disk_reason(e)}", parent=win)
                return
            detail.setText(f"{convert.counted(count, 'fila exportada', 'filas exportadas')}.")

    menu = QMenu(win)
    menu.addAction("Hecho…", lambda: change())
    menu.addAction("Personaje…", lambda: change(source=bible.PERSON))
    menu.addAction("Término…", lambda: change(source=bible.TERM))
    edit, remove = qtk.button("Editar…", lambda: change(picked())), qtk.button("Quitar", delete)
    confirm, reject = qtk.button("Confirmar", lambda: decide(True)), qtk.button("Rechazar", lambda: decide(False))
    goto = qtk.button("Ir al texto", go)
    column.addLayout(qtk.row(qtk.menu_button("Añadir", menu), edit, remove, confirm, reject, goto, 1, qtk.button("Exportar…", export),
                             qtk.button("Guardar", win.accept, "primary"), qtk.button("Cancelar", win.reject)))
    for signal in (search.textChanged, kind.currentIndexChanged, state.currentIndexChanged, chapter.currentIndexChanged, later.toggled):
        signal.connect(refresh)
    tree.currentItemChanged.connect(choose)
    tree.itemDoubleClicked.connect(lambda *_: edit.isEnabled() and change(picked()))
    refresh()
    if win.exec():
        _keep(app, **now)
    win.deleteLater()
