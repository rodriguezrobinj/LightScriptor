"""«Complementos…»: instalar, activar, probar y quitar los complementos (lnc.motor.plugins), y sus sitios en la ventana: los menús, el informe
de calidad y «Exportar como»."""
import shiboken6
from PySide6.QtWidgets import QPlainTextEdit

from lnc.motor import convert, plugins, translate
from lnc.qt import qtk, theme
from lnc.qt.qtk import filedialog, messagebox
from lnc.sesion.conversion import _write_plugin
from lnc.util.system import disk_reason

TITLE = "Complementos"
TRUST = ("Un complemento es un programa de otra persona. Se ejecuta aparte, así que si falla no se lleva la aplicación, pero nada le impide leer "
         "tus archivos, usar la red o cambiar lo que tú puedes cambiar. Actívalo solo si te fías de quien lo hizo.\n\nLightScriptor nunca ejecuta "
         "uno que venga dentro de un libro o de un proyecto, y si sus archivos cambian habrá que activarlo otra vez.")


def fill_menus(app, menu, export_menu):
    """El submenú «Complementos» y los formatos de «Exportar como», al día cada vez que se abren."""
    added = []

    def fill():
        menu.clear()
        menu.addAction("Administrar complementos…", lambda: show(app))
        for kind, run in (("analyse", analyse), ("tool", change)):
            for plugin in plugins.active(kind):
                menu.addAction(f"{plugin.name}…", lambda plugin=plugin, run=run: run(app, plugin)).setEnabled(bool(app.book))

    def formats():
        for action in added:
            export_menu.removeAction(action)
        added[:] = [export_menu.addAction(f"{name} ({ext})…", lambda ext=ext, name=name, plugin=plugin: app.export_as(
            ext, name, _write_plugin, plugin.id, plugin.source)) for plugin in plugins.active("export") for ext, name in plugin.formats]
    menu.aboutToShow.connect(fill)
    export_menu.aboutToShow.connect(formats)
    menu.addAction("Administrar complementos…", lambda: show(app))


def _lines(book):
    return [(k, book.blocks[k].kind, book.blocks[k].page, text) for k, _, text in translate.units(book, 0, len(book.blocks))]


def _meta(app):
    return {"title": app.title_var.get(), "author": app.author_var.get(), "lang": app.lang_var.get()}


def analyse(app, plugin):
    """Pasa el libro por el análisis; lo que encuentra sale en el informe de calidad."""
    book, lines = app.book, _lines(app.book)
    texts = {k: text for k, *_, text in lines}

    def done(found):
        app.progress.setValue(0)
        if app.book is not book:
            return
        before, groups = app.plugin_found
        kept = [g for g in groups if g[0] != plugin.id] if before is book else []
        app.plugin_found = (book, [*kept, (plugin.id, [(plugin.name, texts[i["id"]], i) for i in found])])
        app.status.setText(f"{plugin.name}: {convert.counted(len(found), 'aviso')}" + (" en el informe de calidad" if found else ""))
        if found:
            app.quality()
    app.run(plugins.analyse, (plugin.id, lines, _meta(app)), done, busy=f"{plugin.name}…")


def issues(app):
    """[Issue] de lo que encontraron los complementos en el libro abierto. El de un párrafo que cambió ya no sale."""
    book, groups = app.plugin_found
    if book is None or book is not app.book:
        return []
    where = {}
    for k, *_, text in _lines(book) if groups else ():
        where.setdefault(text, []).append(k)
    out = []
    for plugin_id, rows in groups:
        for name, text, i in rows:
            near = where.get(text)
            if near:
                k = min(near, key=lambda n: abs(n - i["id"]))
                shown = convert._plain(book.blocks[k]).strip()
                out.append(convert.Issue(f"plugin-{plugin_id}", k, book.blocks[k].page, i["level"], i["title"] or name, i["problem"],
                                         i["solution"] or f"Lo dice el complemento «{name}».", convert._cut(shown), text=shown))
    return out


def change(app, plugin):
    """Pasa el libro por la herramienta, enseña lo que cambiaría y, si se acepta, lo cambia de una vez (un Ctrl+Z)."""
    book, blocks, units = app.book, app.book.blocks, {k: (prefix, text) for k, prefix, text in translate.units(app.book, 0, len(app.book.blocks))}

    def done(found):
        app.progress.setValue(0)
        if app.book is not book or book.blocks is not blocks:
            app.status.setText(f"{plugin.name}: el libro cambió mientras tanto; repítelo")
            return
        found = [(k, text) for k, text in found if not translate.damage(units[k][1], text)]  # ni cursivas ni iconos perdidos
        if not found:
            app.status.setText(f"{plugin.name}: nada que cambiar")
            return
        win, column = app.dialog(plugin.name, modal=True)
        column.addWidget(qtk.label(f"Cambiaría {convert.counted(len(found), 'párrafo')}:"))
        box = QPlainTextEdit("\n\n".join(f"− {units[k][1]}\n+ {text}" for k, text in found[:300]) + (
            f"\n\n… y {len(found) - 300} más" if len(found) > 300 else ""))
        box.setReadOnly(True)
        box.setAccessibleName("Cambios propuestos")
        column.addWidget(box, 1)

        def accept():
            win.close()
            app.apply_fixes([[k, k + 1, line] for k, text in found
                             if (line := translate.translated_section(book, k, k + 1, {k: text}))],
                            f"{plugin.name}: {convert.counted(len(found), 'párrafo cambiado', 'párrafos cambiados')} (Ctrl+Z para deshacer)")
        column.addLayout(qtk.row(1, qtk.button("Cambiar", accept, "primary"), qtk.button("Cancelar", win.close)))
        win.resize(*theme.DIALOG["m"])
        win.accept_changes = accept
        app.plugin_changes = win
        win.show()
    app.run(plugins.change, (plugin.id, _lines(book), _meta(app)), done, busy=f"{plugin.name}…")


def show(app):
    if app.raise_tool("plugins_window"):
        return app.plugins_window
    win, column = app.dialog(TITLE)
    app.plugins_window = win
    about = qtk.label("Añaden lectores de escaneos, traductores, análisis, formatos de salida y herramientas. Cada uno corre en un proceso "
                      "aparte y solo si lo activas.", "muted")
    about.setWordWrap(True)
    column.addWidget(about)
    table = qtk.RowList(("name", "kind", "version", "state"), {"name": "Complemento", "kind": "Tipo", "version": "Versión", "state": "Estado"},
                        {"kind": 190, "version": 80, "state": 170}, stretch="name")
    table.setAccessibleName("Complementos instalados")
    column.addWidget(table, 1)
    detail = QPlainTextEdit()
    detail.setReadOnly(True)
    detail.setAccessibleName("Detalle del complemento")
    detail.setMaximumHeight(170)
    column.addWidget(detail)
    have = {}

    def state(p):
        return "No compatible" if p.wrong else "Cambió: actívalo" if p.changed else "Activado" if p.on else "Desactivado tras fallar" if p.fails >= \
            plugins.FAILS else "Desactivado"

    def chosen():
        return have.get(next(iter(table.selection()), ""))

    def renew(pick=""):
        pick = pick or next(iter(table.selection()), "")
        have.clear()
        have.update({p.id: p for p in plugins.installed()})
        table.delete(*table.get_children())
        table.insert_batch("", [(p.id, (p.name, plugins.KINDS.get(p.kind, ""), p.version, state(p)), ()) for p in have.values()])
        if have:
            table.selection_set(pick if pick in have else next(iter(have)))
        translate.use_plugins()
        look()

    def look():
        p = chosen()
        toggle_btn.setEnabled(bool(p) and not p.wrong)
        toggle_btn.setText("Desactivar" if p and p.on else "Activar…")
        for button in (probe_btn, folder_btn, remove_btn):
            button.setEnabled(bool(p) and (button is not probe_btn or p.on and not app.done))
        detail.setPlainText("\n".join(filter(None, (
            p.description, f"Autor: {p.author}" if p.author else "", f"Licencia: {p.license}" if p.license else "",
            "Dice que usa la red." if p.network else "", f"Formatos: {', '.join(e for e, _ in p.formats)}" if p.formats else "",
            f"▲ {p.wrong}" if p.wrong else "", f"\nÚltimo fallo · {p.last}" if p.last else ""))) if p else "Aún no hay ninguno. "
            "Pulsa «Instalar…» y elige un archivo .lncomp.")

    def act(work, *args, pick=""):
        try:
            result = work(*args)
        except (plugins.PluginError, OSError) as e:
            messagebox.showerror(TITLE, disk_reason(e), parent=win)
            return None
        renew(pick)
        return result

    def install(source):
        if source:
            new = act(plugins.install, source)
            if new:
                renew(new.id)

    def toggle():
        p = chosen()
        if p and (p.on or messagebox.askyesno(TITLE, f"¿Activar «{p.name}»{f', de {p.author}' if p.author else ''}?\n\n{TRUST}", parent=win)):
            act(plugins.activate, p.id, not p.on)

    def probe():
        p = chosen()
        if p:
            app.run(plugins.probe, (p,), lambda said: told(p, said), busy=f"Probando {p.name}…", parent=win)

    def told(p, said):
        app.progress.setValue(0)
        app.status.setText(f"{p.name}: {said}")
        if shiboken6.isValid(win):
            renew()
            detail.appendPlainText(f"\nPrueba correcta: {said}")

    def remove():
        p = chosen()
        if p and messagebox.askyesno(TITLE, f"¿Quitar «{p.name}»? Se borra su carpeta de los datos de la aplicación.", parent=win):
            act(plugins.remove, p.id)
    install_btn = qtk.button("Instalar…", lambda: install(filedialog.askopenfilename(
        filetypes=[("Complemento de LightScriptor", f"*{plugins.EXT} *.zip")], title="Instalar un complemento")))
    from_btn = qtk.button("Desde una carpeta…", lambda: install(filedialog.askdirectory()))
    toggle_btn = qtk.button("Activar…", toggle, "primary")
    probe_btn, remove_btn = qtk.button("Probar", probe), qtk.button("Quitar…", remove)
    folder_btn = qtk.button("Abrir su carpeta", lambda: chosen() and app.open_external(chosen().folder / plugins.MANIFEST, folder=True))
    column.addLayout(qtk.row(install_btn, from_btn, 1, folder_btn, remove_btn, probe_btn, toggle_btn))
    table.selected.connect(look)
    win.parts = {"install": install, "toggle": toggle, "probe": probe, "remove": remove, "table": table, "detail": detail, "renew": renew}
    renew()
    win.resize(*theme.DIALOG["m"])
    win.show()
    return win
