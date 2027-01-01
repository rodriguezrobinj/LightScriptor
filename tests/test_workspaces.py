"""Pestañas con varios libros, espacios de trabajo, paneles acoplados y dispositivos propios."""
import json
from pathlib import Path
from unittest.mock import patch

from tests.helpers import make_novel, visible_window, wait_for

TMP = None


def _shell():
    from lnc.ventana import app
    root, first = visible_window()  # deja los ajustes y los procesos como en las demás pruebas
    first.close()
    shell = app.Shell()
    shell.resize(1000, 700)
    shell.show()
    return shell


def _open(app, path):
    app.open_path(str(path))
    wait_for(lambda: app.book is not None or app.held, 60)


def test_a_job_started_in_one_tab_does_not_touch_the_other():
    """Se genera el EPUB de A y se pasa a B: B conserva su libro, su selección, su deshacer y su estado; el resultado de A
    espera en su pestaña y sale al volver."""
    from lnc.ventana.app import files
    one = Path(make_novel())
    other = one.with_name("otra.pdf")
    other.write_bytes(one.read_bytes())
    shell = _shell()
    try:
        a = shell.app
        _open(a, one)
        b = shell.new()
        assert a.resting and not b.resting and shell.strip.isVisible()
        _open(b, other)
        rows = b.tree.get_children()
        b.title_var.set("El otro")
        b.tree.selection_set(rows[-1])
        before = (b.title_var.get(), b.tree.selection(), len(b.history), b.status.text())

        shell.select(shell.pages[0])
        out, saved = one.with_name("A.epub"), []
        a.saved = lambda *args, **kw: saved.append(args)
        real = files.filedialog.asksaveasfilename
        files.filedialog.asksaveasfilename = lambda **_: str(out)
        try:
            a.generate()
        finally:
            files.filedialog.asksaveasfilename = real
        assert a.done
        shell.select(shell.pages[1])
        wait_for(lambda: a.held, 60)
        assert out.is_file() and not saved, "el resultado de A salió estando B delante"
        assert (b.title_var.get(), b.tree.selection(), len(b.history), b.status.text()) == before
        assert not b.done and b.gen_btn.isEnabled()
        shell.name_tabs()
        assert shell.bar.tabText(0).startswith("✓")
        shell.select(shell.pages[0])
        wait_for(lambda: saved, 10)
        assert a.title_var.get() != "El otro"

        a.open_path(str(other))  # ya está en la otra pestaña: se va a ella, sin abrirlo dos veces
        assert shell.app is b and a.pdf == one.resolve()
        assert shell.close_page(shell.active) and shell.app is a and not a.resting
        assert b.closed and not a.closed and a.lock_key
    finally:
        shell.close()
    assert a.closed and a.lock_key is None


def test_books_open_when_the_app_died_are_offered_once():
    """Lo abierto queda apuntado mientras la ventana vive; cerrada bien no deja nada, y lo de una que murió se ofrece una vez."""
    from lnc.ventana.app import sidefiles
    from lnc.ventana.app.tabs import messagebox
    book = Path(make_novel())
    shell = _shell()
    folder = sidefiles.SETTINGS.parent / "sesiones"
    try:
        _open(shell.app, book)
        shell.name_tabs()
        mine = list(folder.glob("*.json"))
        assert len(mine) == 1 and str(book.name) in mine[0].read_text(encoding="utf-8")
        assert sidefiles.crashed_books() == [], "la ventana sigue viva"
        assert mine[0].is_file()
    finally:
        shell.close()
    assert not list(folder.glob("*.json")), "se cerró bien"
    (folder / "1.json").write_text(json.dumps([str(book), str(book.with_name("borrado.pdf"))]), encoding="utf-8")
    (folder / "2.json").write_text("", encoding="utf-8")
    lost = sidefiles.crashed_books()
    assert lost == [str(book)] and sidefiles.crashed_books() == []
    shell = _shell()
    try:
        with patch.object(messagebox, "askyesno", return_value=True) as asked:
            shell.offer(lost)
        assert book.name in asked.call_args.args[1]
        wait_for(lambda: shell.app.book is not None, 60)
    finally:
        shell.close()


def test_workspaces_output_matches_exported_pdf():
    import pymupdf
    from lnc.motor import convert
    from lnc.sesion.fields import FIELD_DEFAULTS
    from lnc.sesion.pdf_live import render_pdf_page
    from lnc.sesion.pdf_snapshot import build_live_snapshot
    from lnc.sesion.rows import IMG, ON
    from lnc.sesion.word_page import _LAST, word_page
    from tests.helpers import jpeg

    blocks = [convert.Block("heading", 1, "Capítulo Uno: Inicio"), convert.Block("image", 1, image=jpeg(600, 900)),
              convert.Block("p", 2, "El capítulo continúa. " * 220), convert.Block("heading", 3, "Capítulo Dos: Fin"),
              convert.Block("p", 3, "Llegamos al final.")]
    book = convert.Book("Libro", "Autora", jpeg(500, 700), blocks, [0, 3])
    rows = {"0": [ON, blocks[0].html], "1": [IMG, ""], "3": [ON, blocks[3].html]}
    state = dict(FIELD_DEFAULTS, pdf_size="A6", contents=True, pdf_headers=True, pdf_mirror=True,
                 template={"reference": {"h1": {"color": "#ff0000", "italic": True}}})
    snap = build_live_snapshot(book, rows, state)
    path = TMP / "salida.pdf"
    convert.write_pdf(snap.book, snap.chapters, path, snap.size, removed=snap.removed, **snap.options)
    key = snap.content_hash, snap.options_hash
    size = (210, 290)
    try:
        with pymupdf.open(path) as pdf:
            assert word_page(key, snap, "cover", None, size, False)[1] == 0
            assert word_page(key, None, "contents", None, size, False)[1] == 1
            assert word_page(key, None, 0, None, size, False)[1] == 2
            assert word_page(key, None, 1, None, size, False)[1] == 2
            assert word_page(key, None, 3, None, size, False)[1] == len(pdf) - 1
            for n, page in enumerate(pdf):
                image, current, total = word_page(key, None, 0, n, size, False)
                assert (current, total) == (n, len(pdf))
                zoom = min(size[0] / page.rect.width, size[1] / page.rect.height)
                assert image == render_pdf_page(pdf, n, zoom), n
    finally:
        if "doc" in _LAST:
            _LAST["doc"].close()
        _LAST.clear()


def test_workspaces_three_views_follow_content():
    from lnc.motor import convert
    from lnc.ventana.workspaces import THREE, WORD
    from tests.helpers import jpeg

    root, app = visible_window()

    def ready():
        assert wait_for(lambda: app.word_total and not app.word_renderer.waiting, 30), app.word_caption.text()
        return app.word_n

    try:
        app.pdf = make_novel()
        blocks = [convert.Block("heading", 2, "Capítulo Uno")]
        blocks += [convert.Block("p", 2 + n // 20, f"Párrafo número {n} " + "texto de relleno " * 12)
                   for n in range(60)]
        blocks += [convert.Block("heading", 5, "Capítulo Dos"), convert.Block("p", 5, "Fin.")]
        app.show_book(convert.Book("Libro", "", jpeg(500, 700), blocks, [0, 61]))
        app.contents_var.set(True)
        app.show_view(THREE)
        app.tree.selection_set("contents")
        index = ready()
        app.word_step(1)
        assert ready() == index + 1
        assert (app.tree.current(), app.pdf_page, app.epub_page) == ("0", 1, 0)
        app.pdf_step(1)
        middle = ready()
        assert middle > index + 1 and app.epub_page > 0
        app.epub_step(100)
        end = ready()
        assert end > middle and app.pdf_page == 3
        app.word_step(middle - end)
        assert ready() == middle and app.epub_page < app.epub_pages - 1
        beside = app.tree.current(), app.pdf_page, app.epub_page
        app.word_step(index - middle)
        assert ready() == index and app.tree.current() == "contents"
        app.word_step(-1)
        assert ready() == 0 and app.tree.current() == "cover"
        app.show_match(21, 3, "Párrafo número 20")
        assert ready() == middle and app.pdf_page == 2
        app.tree.selection_set("61")
        app.tree.selection_set("contents")
        assert ready() == index
        app.show_view(WORD)  # el de salida, solo en su pestaña
        assert [pane.isHidden() for pane in (app.pdf_pane, app.epub_pane, app.word_pane)] == [True, True, False]
        app.word_step(middle - ready())
        seen = ready(), app.tree.current(), app.pdf_page, app.epub_page
        assert seen == (middle, *beside), (seen, beside)
    finally:
        app.close()


def test_workspaces_keep_their_panels_and_reset():
    """Cada espacio recuerda su vista, su lista y sus herramientas acopladas; restablecer vuelve a lo de fábrica."""
    from lnc.ventana import workspaces
    from lnc.ventana.app import sidefiles
    path = Path(make_novel())
    root, app = visible_window()
    again = None
    try:
        app.root.resize(1300, 720)
        _open(app, path)
        desk = app.desk
        names = {name for space in workspaces.SPACES.values() for name in space["actions"]}
        assert names <= set(desk.commands()) and workspaces.ADVANCED <= set(desk.commands()) | {
            "Abrir los .lncproj con doble clic"}, names - set(desk.commands())

        desk.use("Lectura")
        assert app.left_pane.isHidden() and app.tabs.currentIndex() == 1 and app.strip.isHidden()
        desk.use("Maquetación")
        assert not app.left_pane.isHidden()
        assert wait_for(lambda: "PDF de salida" in app.word_caption.text() and app.word_total > 0, 40), app.word_caption.text()

        app.edit_glossary()
        win = app.glossary_window[0] if isinstance(app.glossary_window, tuple) else app.glossary_window
        dock = desk.dock(win)
        assert dock.isVisible() and app.root.width() <= 1300, "el panel ensanchó la ventana"
        desk.use("General")
        assert dock.isHidden()
        desk.use("Maquetación")
        assert dock.isVisible()
        app.edit_glossary()  # ya abierta: se trae al frente, no se abre otra
        assert desk.docks["Glosario"] is dock and dock.isVisible()

        app.close()
        assert sidefiles.SETTINGS.is_file()
        from lnc.ventana import app as module
        again = module.App(module.Window())
        again.root.show()
        assert again.desk.name == "Maquetación"
        _open(again, path)
        wait_for(lambda: "Glosario" in again.desk.docks, 5)
        assert again.desk.docks["Glosario"].isVisible(), "el panel no volvió al abrir otra vez"
        again.desk.reset()
        assert not [d for d in again.desk.docks.values() if workspaces.shiboken6.isValid(d) and d.isVisible()]
        assert "Maquetación" not in again.settings["spaces"]
    finally:
        (again or app).close()


def test_ribbon_groups_and_basic_mode_can_be_hidden():
    """Un grupo quitado de la cinta no se ve y el editor sigue entero; el modo básico deja los menús cortos."""
    from lnc.editor.texteditor.settings import RIBBON
    from lnc.ventana import workspaces
    root, app = visible_window()
    try:
        _open(app, make_novel())
        ed = app.edit_text()
        groups = [name for name in ed.ribbon_groups if name.split(" · ")[0] in RIBBON]
        wanted = [f"{tab} · {group}" for tab, names in RIBBON.items() for group in names if group != "Original"]
        assert [g for g in groups if not g.endswith("· Original")] == wanted, "RIBBON no dice lo que tiene la cinta"
        ed.close() if hasattr(ed, "close") else ed.win.close()
        win = workspaces.customize(app)
        ribbon = win.parts["ribbon"]
        vista = next(ribbon.topLevelItem(n) for n in range(ribbon.topLevelItemCount()) if ribbon.topLevelItem(n).text(0) == "Vista")
        vista.setCheckState(0, workspaces.Qt.CheckState.Unchecked)
        win.parts["accept"]()
        ed = app.edit_text()
        shown = [ed.ribbon_tabs.tabText(n) for n in range(ed.ribbon_tabs.count()) if ed.ribbon_tabs.isTabVisible(n)]
        assert "Vista" not in shown and "Revisar" in shown
        ed.close() if hasattr(ed, "close") else ed.win.close()

        assert "Gramática avanzada" in _shown_commands(app)
        app.desk.set_level(workspaces.SIMPLE)
        basic = _shown_commands(app)
        assert "Gramática avanzada" not in basic and "Traducir" in basic and "Informe de calidad" in basic
        app.desk.set_level(workspaces.FULL)
        assert "Gramática avanzada" in _shown_commands(app)
    finally:
        app.close()


def test_simple_mode_hides_but_never_takes_away():
    """El modo sencillo se recuerda (también con su nombre anterior), acorta menús, cinta y Opciones, y lo que quita sigue
    en la paleta, en la barra rápida elegida y tras «Más opciones»."""
    from lnc.ventana import options, palette, workspaces
    before = TMP / "ajustes-basico.json"
    before.write_text(json.dumps({"level": "Básico", "tour_done": True}), encoding="utf-8")
    root, app = visible_window(before)
    try:
        assert app.desk.simple, "quien ya usaba el modo básico lo perdió"
        _open(app, make_novel())
        app.desk.use("Traducción")
        ran = []
        action = next(a for a in app.book_actions if workspaces.plain(a.text()) == "Editor bilingüe")
        action.triggered.disconnect()
        action.triggered.connect(lambda: ran.append(1))
        assert "Editor bilingüe" not in _shown_commands(app) and "Editor bilingüe" not in [b.text() for b in app.quick_bar.buttons]
        command = next(c for c in palette.commands(app) if c.name == "Editor bilingüe")
        assert command.enabled, command.reason
        command.run()
        app.desk._store("Traducción", {**app.desk.layout("Traducción"), "actions": ["Editor bilingüe"]})
        app.desk.fill_quick()
        app.quick_bar.buttons[0].click()  # elegido a mano: se queda, y funciona
        assert ran == [1, 1] and not action.isVisible()

        ed = app.edit_text()
        assert "Formato · Japonés" in ed.ribbon_groups and "Japonés" not in [
            label.text() for label in ed.ribbon_tabs.window().findChildren(workspaces.qtk.QLabel) if label.isVisibleTo(ed.win)]
        ed.win.done(0)

        win = app.open_options("Ilustraciones")
        assert set(win.parts["widgets"]) == {"shrink", "gray"}
        win.parts["search"].setText("peso máximo")  # el buscador encuentra también las avanzadas
        assert "size_budget" in win.parts["widgets"]
        win.parts["search"].setText("")
        win.parts["more"].click()
        assert {o.key for o in options.OPTIONS if o.category == "Ilustraciones"} == set(win.parts["widgets"])
        win.show("Apariencia")
        win.put("level", workspaces.FULL)
        win.accept()
        assert not app.desk.simple and "Editor bilingüe" in _shown_commands(app)
        assert json.loads(before.read_text(encoding="utf-8"))["level"] == workspaces.FULL
    finally:
        app.close()


def _shown_commands(app):
    from lnc.ventana.workspaces import plain
    found = set()

    def walk(menu):
        for action in menu.actions():
            if action.isVisible():
                found.add(plain(action.text()))
                if action.menu():
                    walk(action.menu())
    walk(app.tools_btn.menu())
    return found


def test_own_reader_sizes_change_the_preview():
    """Un lector propio se añade, da la medida a la vista previa, se guarda y al quitarlo se vuelve a uno de fábrica."""
    from lnc.ventana import devices
    assert devices.from_screen(6, 1080, 1440) == (420, 560), "no va a la escala de los de fábrica"
    root, app = visible_window()
    try:
        _open(app, make_novel())
        win = devices.show(app)
        win.parts["name"].setText("El mío")
        win.parts["width"].setValue(333)
        win.parts["height"].setValue(444)
        win.parts["put"]()
        win.parts["accept"]()
        app.device_box.setCurrentText("El mío")
        app.device_changed()
        app.preview_epub()
        assert app.preview_doc[0] == (333, 444)
        app.settings["devices"] = {"Roto": [1, "a"]}
        app.use_devices()
        assert app.device_var.get() == "Móvil" and "El mío" not in devices.DEVICES and "Roto" not in devices.DEVICES
    finally:
        devices.use({})
        app.close()


def test_tour_can_be_skipped_and_does_not_come_back():
    """La primera vez sale solo; omitido, ya no. Con libros recientes no sale nunca solo."""
    from lnc.ventana import tour
    root, app = visible_window()
    try:
        tour.first_time(app)
        win = app.tour_window
        assert win.isVisible() and win.parts["frame"].isVisible()
        for _ in tour.STEPS[1:]:
            win.parts["next"]()
        assert win.parts["title"].text() == tour.STEPS[-1][0]
        win.close()
        assert app.settings["tour_done"]
        app.tour_window = None
        tour.first_time(app)
        assert app.tour_window is None
        app.settings.update(tour_done=False, recent=["C:/libro.pdf"])
        tour.first_time(app)
        assert app.tour_window is None
    finally:
        app.close()


def test_tabs_of_the_last_session_open_when_visited():
    """Con «Abrir los últimos libros al empezar», las pestañas vuelven; cada libro se abre al ir a su pestaña."""
    one = Path(make_novel())
    other = one.with_name("segundo.pdf")
    other.write_bytes(one.read_bytes())
    shell = _shell()
    shell.restore([str(one), str(other)])
    wait_for(lambda: shell.app.book, 60)
    assert shell.bar.count() == 2 and shell.pages[1].app is None and shell.bar.tabText(1) == "segundo.pdf"
    shell.step(1)
    wait_for(lambda: shell.app.book, 60)
    assert shell.app.pdf == other.resolve()
    settings = shell.app.settings
    shell.close()
    assert settings["tabs"] == [str(one.resolve()), str(other.resolve())]


def test_every_tool_says_what_it_is_for():
    """Las herramientas complejas llevan su explicación en el menú y en la paleta; ninguna habla de una orden que ya no existe."""
    from lnc.ventana import palette, tool_help, workspaces
    root, app = visible_window()
    try:
        _open(app, make_novel())
        app.desk.set_level(workspaces.SIMPLE)
        names = {c.name for c in palette.commands(app)}
        assert set(tool_help.ABOUT) - names <= {"Escaneo y texto"}, set(tool_help.ABOUT) - names
        assert workspaces.ADVANCED - set(tool_help.ABOUT) <= {"Abrir los .lncproj con doble clic"}
        win = palette.show(app)
        win.parts["entry"].setText("biblia de serie")
        assert tool_help.ABOUT["Biblia de serie"] in [label.text() for label in win.findChildren(workspaces.qtk.QLabel)]
        win.close()
    finally:
        app.close()


def test_secondary_windows_keep_their_size_and_the_main_one_its_place():
    """Una herramienta no se estira y se abre siempre con su tamaño de fábrica, aunque crece si dentro aparece algo que no
    cabe; «Editar texto…» (con botón de maximizar) sí se estira. El sitio de la ventana principal sigue al volver a abrirla,
    salvo que quede fuera de la vista (otro monitor)."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QInputDialog, QLabel

    from lnc.ventana.app import Shell
    full = Qt.WindowState.WindowMaximized
    shell = _shell()

    def limits(win):
        return [size.toTuple() for size in (win.minimumSize(), win.size(), win.maximumSize())]
    for stretch in (False, True, False):
        win, column = shell.app.dialog("Mi herramienta · Libro")
        win.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, stretch)
        win.resize(640, 420)
        win.show()
        wait_for(lambda: False, 0.1)
        opened = limits(win)
        notice = QLabel("Aviso")
        notice.setMinimumSize(800, 30)
        column.addWidget(notice)
        wait_for(lambda: False, 0.1)
        grown = limits(win)
        win.close()
        assert opened[1] == (640, 420) and grown[1][0] > 800, (opened, grown)
        assert (opened[0] == opened[1] == opened[2] and grown[0] == grown[1] == grown[2]) != stretch, (opened, grown)
    name = QInputDialog(shell)  # pedir un nombre: el diálogo es de Qt
    name.show()
    wait_for(lambda: False, 0.1)
    asked = limits(name)
    name.close()
    assert asked[0] == asked[1] == asked[2], asked
    shell.setWindowState(Qt.WindowState.WindowNoState)
    shell.setGeometry(40, 50, 740, 510)
    shell.close()
    again = Shell()
    box = again.geometry()
    assert not again.windowState() & full and (box.x(), box.y(), box.width(), box.height()) == (40, 50, 740, 510)
    again.setGeometry(9000, 9000, 740, 510)
    again.close()
    last = Shell()
    assert last.windowState() & full
    last.close()
