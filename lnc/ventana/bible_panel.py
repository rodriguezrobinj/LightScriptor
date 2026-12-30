"""Cronología editable y decisiones que afectan al capítulo elegido."""
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QFormLayout, QComboBox, QLineEdit, QPlainTextEdit, QCheckBox,
                               QListWidget, QLabel, QMessageBox)
from lnc.motor import convert, series
from lnc.motor.series import bible
from lnc.qt import qtk


def show(app):
    name, volume = app.series_var.get().strip(), app.volume_var.get().strip()
    record = series.load_series(name) if name else None
    previous = bible.earlier(record, app.pdf, volume)
    chapters = app.translation_sections()
    win = QDialog(app.root)
    win.resize(810, 610)
    win.setWindowTitle(f"Biblia de serie · {name or 'Sin serie'} · {volume or 'Sin número'}")
    layout = QVBoxLayout(win)
    label = QLabel("Los hechos de este tomo se editan aquí. Los anteriores se consultan en modo lectura."
                   if name and series.volume_number(volume) is not None else
                   "Indica la serie y el número en Editar datos para consultar los hechos de tomos anteriores.")
    label.setWordWrap(True)
    layout.addWidget(label)
    chapter = QComboBox()
    chapter.addItems([title for _, _, title in chapters])
    layout.addLayout(qtk.row(QLabel("Contexto del capítulo"), chapter))
    context = QPlainTextEdit(readOnly=True)
    context.setMaximumHeight(130)
    layout.addWidget(context)
    search = QLineEdit(placeholderText="Buscar por personaje, categoría, hecho o capítulo…")
    layout.addWidget(search)
    listing = QListWidget()
    layout.addWidget(listing, 1)
    mine = list(app.timeline)
    visible = []
    cache = {}

    def refresh():
        n = chapter.currentIndex()
        text = ""
        if n >= 0:
            start, end, _ = chapters[n]
            text = "\n".join(convert._plain(b) for b in app.book.blocks[start:end] if b.kind in ("p", "heading"))
        if n not in cache:
            shared = app.series_terms(text, app.lang_var.get().strip() or "es") if name and volume else None
            lines = []
            if shared:
                lines += [f"Revisar «{a}» · tomo {vol} usa «{b}»" for a, (b, vol) in shared.conflicts(app.tr_glossary).items()]
                lines += [f"{a} → {b} · tomo {v}" for a, b, v in shared.new_pairs(app.tr_glossary)]
                lines += [f"{a} · {b} (tomo {v})" for a, b, v in shared.new_people(app.tr_notes)]
            lines += [f"{a} → {b}" for a, b in app.tr_glossary if a in text or b in text]
            lines += [line for line in app.tr_notes.splitlines() if line.split(":")[0].strip() in text]
            lines += list(bible.context(previous, text))
            cache[n] = lines
        context.setPlainText("\n".join(cache[n]) or "Sin coincidencias en el glosario y los hechos compartidos.")
        listing.clear()
        visible.clear()
        query = search.text().strip().casefold()
        rows = [(v, r, None) for v, r in previous] + [(volume, r, i) for i, r in enumerate(mine)]
        for v, r, i in rows:
            prefix = f"Tomo {v}" if i is None else "Actual"
            line = f"{prefix} · {r['chapter']} · {r['kind']} · {r['subject']} — {r['fact']}"
            if query in line.casefold():
                listing.addItem(line)
                listing.item(listing.count()-1).setToolTip(line)
                visible.append(i)
        selection()

    def selection():
        n = listing.currentRow()
        enabled = n >= 0 and visible[n] is not None
        edit.setEnabled(enabled)
        remove.setEnabled(enabled)

    def change(index=None):
        old = mine[index] if index is not None else {}
        box = QDialog(win)
        box.setWindowTitle("Hecho de este tomo")
        form = QFormLayout(box)
        category, where = QComboBox(), QComboBox()
        category.addItems(bible.KINDS)
        category.setCurrentText(old.get("kind", bible.KINDS[0]))
        where.setEditable(True)
        where.addItems([t for _, _, t in chapters])
        where.setCurrentText(old.get("chapter", chapter.currentText()))
        subject = QLineEdit(old.get("subject", ""))
        subject.setMaxLength(100)
        fact = QPlainTextEdit(old.get("fact", ""))
        share = QCheckBox("Usar como contexto de traducción en tomos posteriores")
        share.setChecked(old.get("share", False))
        for title, field in (("Categoría", category), ("Capítulo", where), ("Nombre o término", subject),
                             ("Hecho (máx. 500)", fact)):
            form.addRow(title, field)
        form.addRow(share)
        form.addRow(qtk.button("Cancelar", box.reject), qtk.button("Guardar", box.accept))
        while box.exec():
            data = bible.clean([dict(kind=category.currentText(), chapter=where.currentText(), subject=subject.text(),
                                     fact=fact.toPlainText(), share=share.isChecked())])
            if not data or len(fact.toPlainText()) > 500:
                QMessageBox.information(box, "Hecho", "Escribe el nombre y un hecho de hasta 500 caracteres.")
                continue
            if index is None:
                mine.extend(data)
            else:
                mine[index] = data[0]
            refresh()
            break
        box.deleteLater()

    def delete():
        mine.pop(visible[listing.currentRow()])
        refresh()

    edit = qtk.button("Editar", lambda: change(visible[listing.currentRow()]))
    remove = qtk.button("Quitar", delete)
    layout.addLayout(qtk.row(qtk.button("Añadir hecho…", lambda: change()), edit, remove, 1,
                             qtk.button("Cancelar", win.reject), qtk.button("Guardar cambios", win.accept)))
    listing.currentRowChanged.connect(selection)
    search.textChanged.connect(refresh)
    chapter.currentIndexChanged.connect(refresh)
    refresh()
    if win.exec() and mine != app.timeline:
        app.timeline = mine
        if app.save_review():
            app.status.setText("Cronología guardada en la revisión del tomo")
    win.deleteLater()
