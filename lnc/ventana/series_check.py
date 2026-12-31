"""Pestaña «Coherencia y canon» del panel de serie: lo que no cuadra entre los tomos, los nombres y términos de la serie, y
sus arreglos. Todo se lee y se escribe en el proceso de trabajo (lnc.sesion.series); aquí solo se muestra."""

import hashlib
from contextlib import contextmanager, suppress
from pathlib import Path

import shiboken6
from PySide6.QtCore import QLockFile, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QButtonGroup, QCheckBox, QComboBox, QLabel, QRadioButton, QSplitter, QVBoxLayout, QWidget

from lnc.motor import convert, series
from lnc.motor.series import changes
from lnc.qt import qtk, theme
from lnc.qt.qtk import filedialog, messagebox
from lnc.sesion import series as jobs
from lnc.util import sidefiles
from lnc.util.system import disk_reason

IDLE = ("Compara los tomos revisados de la serie: nombres y términos escritos distinto, diseño, estilos con nombre y datos "
        "de la colección.")
STOPPED = "La comprobación no terminó. Pulsa «Comprobar» para repetirla."


def book_lock_key(path):
    return hashlib.sha1(str(Path(path).resolve()).lower().encode()).hexdigest()[:16]


def new_book_lock(key):
    folder = sidefiles.SETTINGS.parent / "abiertos"
    with suppress(OSError):
        folder.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(folder / f"{key}.lock"))
    lock.setStaleLockTime(0)
    return lock


@contextmanager
def lock_revision(path):
    """Impide abrir el tomo mientras el trabajo guarda su revisión."""
    lock = new_book_lock(book_lock_key(path))
    if not lock.tryLock(0):
        raise OSError("está abierto en otra ventana")
    try:
        yield
    finally:
        lock.unlock()


def changes_text(plan):
    """La vista previa de «Sincronizar», tomo a tomo (jobs.preview)."""
    lines = [f"• {Path(path).name}: {', '.join(what) if what else 'ya está igual'}." for path, _, what in plan]
    more = len(lines) - 15
    return "Cambiaría:\n\n" + "\n".join(lines[:15] + ([f"… y {convert.counted(more, 'tomo')} más."] if more > 0 else []))


def _wrapped(text="", name=None):
    label = qtk.label(text, name)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)  # «<i>» en un nombre no es HTML
    return label


def failed_text(paths, reasons=None):
    """Los tomos cuya revisión no se pudo cambiar (también para «Igualar diseño», en Inicio). reasons: por qué, por
    ruta."""
    if not reasons:
        return ("No se pudo cambiar la revisión de: " + ", ".join(Path(p).name for p in paths)
                + ". Siguen como estaban: ábrelos una vez en la app y repite.")
    return ("Siguen como estaban, sin cambiar:\n"
            + "\n".join(f"• {Path(p).name}: {reasons.get(str(p), 'no se pudo cambiar')}." for p in paths)
            + "\nCuando lo arregles, repite: los que ya están no se vuelven a tocar.")


class SeriesCheck(QWidget):
    """La pestaña. owner: la ventana principal; win: el panel de serie; name: la serie ("" si no hay libro abierto)."""

    def __init__(self, owner, win, name, folder):
        super().__init__()
        self.owner, self.win, self.name, self.folder = owner, win, name, Path(folder)
        self.record, self.issues, self.busy = None, [], False
        column = QVBoxLayout(self)
        column.setContentsMargins(0, theme.SPACE["pad"], 0, 0)
        self.note = _wrapped(IDLE, "muted")
        self.check_btn = qtk.button("Comprobar", self.check, "primary")
        self.deep_btn = qtk.button("", lambda: self.check(deep=True))
        self.deep_btn.setToolTip("Sin EPUB al día hay que analizar el original de cada tomo: puede tardar minutos. Se hace "
                                 "una sola vez y se puede cancelar.")
        self.deep_btn.hide()
        head = qtk.row(self.note, self.deep_btn, self.check_btn)
        head.setStretch(0, 1)
        column.addLayout(head)
        panes = QSplitter(Qt.Orientation.Vertical)
        column.addWidget(panes, 1)
        self.table = qtk.RowList(("summary", "volume"), {"summary": "Aviso", "volume": "Tomo"}, {"volume": 150},
                                 stretch="summary")
        self.table.setSelectionMode(self.table.SelectionMode.ExtendedSelection)
        bold = QFont(self.table.font())
        bold.setWeight(QFont.Weight.DemiBold)
        self.table.tag_configure("group", font=bold)
        self.table.selected.connect(self.show_issue)
        self.table.double_clicked.connect(lambda _: self.open_volume())
        self.detail = _wrapped()
        self.detail.setMinimumHeight(3 * self.fontMetrics().lineSpacing())
        self.detail.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.canon = qtk.RowList(("name", "kind", "first", "others", "notes"),
                                 {"name": "Nombre o término", "kind": "Tipo", "first": "Desde", "others": "Otras formas",
                                  "notes": "Notas"}, {"kind": 100, "first": 60, "others": 190, "notes": 240},
                                 stretch="name")
        for title, widgets in (("Avisos entre tomos", (self.table, self.detail)), ("Nombres y términos de la serie",
                                                                                  (self.canon,))):
            box = QWidget()
            inner = QVBoxLayout(box)
            inner.setContentsMargins(0, 0, 0, 0)
            inner.addWidget(qtk.label(title, "section"))
            for n, widget in enumerate(widgets):
                inner.addWidget(widget, 0 if n else 1)
            panes.addWidget(box)
        panes.setChildrenCollapsible(False)
        panes.setSizes([360, 200])
        self.sync_btn = qtk.button("Sincronizar diseño y estilos…", self.sync_dialog)
        self.apply_btn = qtk.button("Aplicar al glosario de la serie", self.apply)
        self.apply_btn.setToolTip("Escribe el nombre de la serie en los tomos de los avisos elegidos: un reemplazo y su "
                                  "glosario. Elige varios con Ctrl, o un grupo entero.")
        self.undo_btn = qtk.button("Deshacer el último cambio…", self.undo)
        self.undo_btn.setToolTip("Deja las revisiones de los tomos como estaban antes del último cambio hecho desde aquí. "
                                 "No toca las que hayas cambiado después.")
        self.export_btn = qtk.button("Exportar informe de serie…", self.export)
        column.addLayout(qtk.row(self.sync_btn, self.apply_btn, self.undo_btn, 1, self.export_btn, qtk.button("Cerrar", win.close)))
        self.enable()

    def enable(self):
        volumes = [v for v in self.record.volumes if v.stamp is not None] if self.record else []
        self.check_btn.setEnabled(not self.busy)
        self.deep_btn.setEnabled(not self.busy)
        self.sync_btn.setEnabled(not self.busy and len(volumes) > 1)
        self.undo_btn.setEnabled(not self.busy and self.record is not None and changes.last(self.record.name) is not None)
        self.export_btn.setEnabled(self.record is not None)
        self.apply_btn.setEnabled(not self.busy and any(i.replace for i in self.chosen()))

    def first_check(self):
        """Al mostrar la pestaña por primera vez, se comprueba sola."""
        if self.record is None and not self.busy:
            self.check()

    def _where(self):
        """(serie, libros recientes, carpeta) para los trabajos."""
        recent = [p for p in self.owner.settings.get("recent", []) if isinstance(p, str)]
        if self.name and self.owner.pdf:
            recent.insert(0, str(self.owner.pdf))
        return self.record.name if self.record else self.name, recent, str(self.folder)

    def _run(self, work, args, done, busy):
        """work en el proceso de trabajo; done(resultado) si el panel sigue abierto."""
        if self.owner.done:
            self.note.setText("Hay otro trabajo en curso: espera a que termine y pulsa «Comprobar».")
            return
        if self.owner.book and not self.owner.save_review():
            self.note.setText("No se pudo guardar la revisión del libro abierto: la serie no se comprueba.")
            return
        report = work is jobs.audit

        def finished(result):
            if shiboken6.isValid(self):
                self.busy = False
                done(result)
                self.enable()

        if self.owner.run(work, args, finished, report=report, busy=busy):
            self.busy = True
            self.note.setText(busy + " El avance está en la barra de la ventana principal.")
            self.enable()
            qtk.after(300, self._watch)

    def _watch(self):
        """Un trabajo cancelado o con error no avisa a quien lo pidió."""
        if not shiboken6.isValid(self) or not self.busy:
            return
        if self.owner.done:
            qtk.after(300, self._watch)
            return
        self.busy = False
        self.note.setText(STOPPED)
        self.enable()

    def check(self, deep=False):
        self._run(jobs.audit, (*self._where(), deep), lambda result: self.fill(*result), "Comprobando los tomos…")

    def fill(self, record, issues, unread):
        self.record, self.issues = record, issues
        text = f"{record.name}: {convert.counted(len(record.volumes), 'tomo')} · {series.summary(issues)}"
        if unread:
            text += f" · faltan los nombres de {convert.counted(unread, 'tomo')} sin EPUB al día"
        self.note.setText(text)
        self.deep_btn.setText(f"Leer {convert.counted(unread, 'tomo')} más")
        self.deep_btn.setVisible(bool(unread))
        self.table.delete(*self.table.get_children())
        for kind, title in series.ISSUES.items():
            found = [n for n, issue in enumerate(issues) if issue.kind == kind]
            if found:
                self.table.insert("", "end", kind, (f"{title} ({len(found)})", ""), ("group",))
                for n in found:
                    self.table.insert(kind, "end", str(n), (issues[n].summary, issues[n].volume_label))
        self.table.expandAll()
        # Un tomo sin número sale con su título: «Strange Grief… SS1» no cabía en 150 px. Hasta media lista
        self.table.resizeColumnToContents(1)
        self.table.setColumnWidth(1, max(150, min(self.table.columnWidth(1) + 12, self.table.width() // 2)))
        self.canon.delete(*self.canon.get_children())
        self.canon.insert_batch("", [(str(n), (
            e.canonical if e.term == e.canonical else f"{e.canonical} ({e.term})", series.KINDS[e.kind], e.first_volume,
            "; ".join(f"{form} ({', '.join(places)})" for form, places in e.variants.items()), e.notes), ())
            for n, e in enumerate(record.canon.entries)])
        self.show_issue()

    def chosen(self):
        """Los avisos elegidos; un grupo son todos los suyos."""
        found = []
        for iid in self.table.selection():
            found += self.table.get_children(iid) if iid in series.ISSUES else [iid]
        return [self.issues[int(n)] for n in dict.fromkeys(found)]

    def show_issue(self):
        found = self.chosen()
        self.detail.setText(f"{found[0].detail}\n{found[0].suggested_fix}" if len(found) == 1 else
                            f"{convert.counted(len(found), 'aviso elegido', 'avisos elegidos')}" if found else "")
        self.enable()

    def open_volume(self):
        found = self.chosen()
        if len(found) == 1 and found[0].volume_path and Path(found[0].volume_path).exists():
            self.owner.open_path(found[0].volume_path)
            self.win.close()

    def _is_open(self, path):
        return bool(self.owner.book and self.owner.pdf) and series.path_key(path) == series.path_key(self.owner.pdf)

    def _told(self, result, what, skipped=(), reasons=None):
        """Qué se cambió y qué no, tras un trabajo."""
        lines = [f"{convert.counted(len(result.changed), 'tomo')} con {what}. Sus EPUB quedan desfasados: «Regenerar "
                 "desfasados», en la biblioteca de Inicio, los vuelve a escribir." if result.changed
                 else "Ningún otro tomo necesitaba cambios."]
        if result.failed:
            lines.append(failed_text(result.failed, reasons))
        if skipped:
            lines.append("No se tocaron los tomos abiertos: " + ", ".join(Path(p).name for p in skipped)
                         + ". Ciérralos y repite.")
        return "\n\n".join(lines)

    def apply(self):
        """El nombre de la serie en los tomos de los avisos elegidos: el abierto, en la ventana; los demás, en su
        revisión."""
        changes = [(i.volume_path, *i.replace) for i in self.chosen() if i.replace]
        if not changes:
            return
        for name, title in (("replacements_window", "Reemplazos"), ("glossary_window", "Glosario")):
            if self.owner.raise_tool(name):  # al aceptarla, escribiría encima lo que tenía al abrirse
                messagebox.showinfo("Aplicar al glosario", f"Cierra antes la ventana «{title}».", parent=self.win)
                return
        skipped = {p for p, *_ in changes if not self._is_open(p) and self.owner.open_elsewhere(p)}
        rows = "\n".join(dict.fromkeys(f"«{wrong}» → «{right}»" for _, wrong, right in changes))
        if not messagebox.askyesno("Aplicar al glosario", (
                f"En {convert.counted(len({p for p, *_ in changes}), 'tomo')}:\n\n{rows}\n\nSe añade un reemplazo, que "
                "cambia el texto del EPUB, y el nombre bueno a su glosario. Cada revisión se guarda antes en un .bak. "
                "¿Seguir?"), parent=self.win):
            return
        for path, wrong, right in changes:
            if self._is_open(path):
                self.owner.replace_term(wrong, right)
        rest = [c for c in changes if not self._is_open(c[0]) and c[0] not in skipped]

        def done(got):
            self.fill(*got[1])
            messagebox.showinfo("Aplicar al glosario", self._told(got[0], "el nombre de la serie", skipped, got[2]),
                                parent=self.win)

        if rest or skipped:
            self._run(jobs.replace_terms, (*self._where(), rest, lock_revision), done, "Cambiando los tomos…")
        else:
            self.check()

    def sync_dialog(self):
        """Elige el tomo del que copiar el diseño y qué más se copia."""
        volumes = [v for v in self.record.volumes if v.stamp is not None]
        win, column = self.owner.dialog("Sincronizar diseño y estilos", parent=self.win)
        source = QComboBox()
        for v in volumes:
            source.addItem(f"{v.label} · {Path(v.path).name}", v.path)
        newest = max(volumes, key=lambda v: v.stamp)
        start = next((v for v in volumes if self._is_open(v.path)), newest)
        source.setCurrentIndex(volumes.index(start))
        column.addWidget(_wrapped("El estilo, el separador, las letras, los títulos, los recuadros, las notas, el índice y el "
                                  "CSS de un tomo pasan a los demás tomos revisados de la serie.", "muted"))
        column.addLayout(qtk.row(QLabel("Copiar el diseño de:"), source, 1))
        merge = QRadioButton("Añadir sus estilos con nombre y conservar los propios de cada tomo")
        replace = QRadioButton("Dejar solo sus estilos con nombre (y los que el texto de cada tomo ya usa)")
        merge.setChecked(True)
        group = QButtonGroup(win)
        for button in (merge, replace):
            group.addButton(button)
            column.addWidget(button)
        vocab = QCheckBox("Copiar también glosarios, diccionario, personajes y fragmentos que falten")
        column.addWidget(vocab)
        column.addWidget(_wrapped("Cada revisión se guarda antes en un .bak.", "muted"))

        def start_sync():
            path = source.currentData()
            others = [v.path for v in volumes if v.path != path]
            skipped = [p for p in others if self._is_open(p) or self.owner.open_elsewhere(p)]
            rest, options = [p for p in others if p not in skipped], (vocab.isChecked(), replace.isChecked())
            win.close()

            def done(got):
                self.fill(*got[1])
                if self.owner.book is None:
                    self.owner.fill_recent()  # la biblioteca de detrás dice qué tomos tienen otro diseño
                messagebox.showinfo("Sincronizar diseño", self._told(got[0], "ese diseño", skipped, got[2]), parent=self.win)

            def confirm(plan):
                self.note.setText(note)
                if any(what for *_, what in plan) and not messagebox.askyesno(
                        "Sincronizar diseño", changes_text(plan[1:]) + "\n\n¿Seguir?", parent=self.win):
                    return
                self._run(jobs.sync, (*self._where(), path, rest, *options, lock_revision, {p: s for p, s, _ in plan}),
                          done, "Sincronizando el diseño…")

            note = self.note.text()
            self._run(jobs.preview, (path, rest, *options), confirm, "Mirando qué cambiaría…")

        column.addLayout(qtk.row(1, qtk.button("Sincronizar", start_sync, "primary"), qtk.button("Cancelar", win.close)))
        win.parts = {"source": source, "replace": replace, "vocab": vocab, "start": start_sync}
        win.show()
        self.sync_window = win

    def undo(self):
        if not messagebox.askyesno("Deshacer el último cambio", "Las revisiones que cambió vuelven a estar como antes. Las "
                                   "que hayas cambiado después se quedan como están, y el libro abierto también. "
                                   "¿Seguir?", parent=self.win):
            return

        def done(got):
            self.fill(*got[1])
            if self.owner.book is None:
                self.owner.fill_recent()
            restored, kept = got[0] or ((), {})
            lines = [f"{convert.counted(len(restored), 'tomo')} como antes del cambio."] if restored else []
            if kept:
                lines.append("No se tocaron:\n" + "\n".join(f"• {Path(p).name}: {why}." for p, why in kept.items()))
            messagebox.showinfo("Deshacer el último cambio", "\n\n".join(lines) or (
                "No había nada que deshacer." if got[0] is None else "La serie vuelve a tener el diseño de antes."),
                                parent=self.win)

        self._run(jobs.undo, (*self._where(), lock_revision), done, "Deshaciendo el cambio…")

    def export(self):
        chosen = filedialog.asksaveasfilename(defaultextension=".md", filetypes=[("Markdown", "*.md"), ("Texto", "*.txt")],
                                              initialdir=self.folder,
                                              initialfile=f"Informe de serie - {self.record.series_id}.md",
                                              parent=self.win)
        if not chosen:
            return
        try:
            Path(chosen).write_text(series.build_series_report(self.record, self.issues), encoding="utf-8")
        except OSError as e:
            messagebox.showerror("Informe de serie", f"No se pudo guardar: {disk_reason(e)}", parent=self.win)
            return
        self.note.setText(f"Informe guardado: {Path(chosen).name}")
