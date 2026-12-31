import contextlib
import os
import pickle
import re
from unittest.mock import patch
import pymupdf
from lnc.motor import convert

from tests.helpers import (
    JPEG,
    add_page,
    book_text,
    epub_text,
    first_title,
    jpeg,
    make_covers,
    make_group_pdf,
    make_novel,
    sectioned_book,
    time_ns,
    versioned_window,
    visible_window,
)

TMP = None


def test_window_double_click_on_include_toggles_twice():
    """Cada clic rota Capítulo → Subtítulo → Separador → Quitar → Capítulo. Tk manda el segundo clic rápido
    a <Double-1>: también cuenta."""
    from types import SimpleNamespace

    from lnc.ventana import app

    root, window = visible_window()
    window.tree.insert("", "end", iid="0", values=(app.ON, "Uno", 1))
    root.update()
    x, y, w, h = window.tree.bbox("0", "inc")
    click = SimpleNamespace(x=x + w // 2, y=y + h // 2)
    states = []
    for handler in (window.on_click, window.on_double_click, window.on_click, window.on_click):
        handler(click)
        states.append(window.tree.set("0", "inc"))
    root.destroy()
    assert states == [app.OFF, app.SEP, app.CUT, app.ON], states


def test_window_title_editor_closes_on_scroll():
    """El cuadro de edición no sigue al scroll: al desplazarse se guarda y se cierra."""
    from types import SimpleNamespace

    from PySide6.QtWidgets import QLineEdit

    from lnc.ventana import app

    root, window = visible_window()
    for i in range(60):
        window.tree.insert("", "end", iid=str(i), values=(app.ON, f"Titulo {i}", i))
    root.update()
    x, y, w, h = window.tree.bbox("0", "title")
    window.on_double_click(SimpleNamespace(x=x + w // 2, y=y + h // 2))
    editor = window.tree.viewport().findChildren(QLineEdit)
    assert len(editor) == 1
    editor[0].setText("Nuevo titulo")
    bar = window.tree.verticalScrollBar()
    bar.setValue(bar.maximum())
    root.update()
    left = [c for c in window.tree.viewport().findChildren(QLineEdit) if c.isVisible()]
    title = window.tree.set("0", "title")
    root.destroy()
    assert not left and title == "Nuevo titulo", (left, title)


def test_window_title_editor_dropped_when_book_changes():
    """Con el cuadro de un título abierto se abre otro libro: el scroll no guarda en una fila que ya no
    existe (KeyError en cada scroll) ni pone el título viejo en la fila del mismo número del libro nuevo."""
    from lnc.ventana import app

    root, window = visible_window()
    for i in range(3):
        window.tree.insert("", "end", iid=str(i), values=(app.ON, f"Titulo {i}", i))
    root.update()
    window.edit_title("2")
    window.title_entry.setText("Del libro viejo")
    window.book = object()  # «Abrir libro…» cambia el libro y vacía la lista
    window.tree.delete(*window.tree.get_children())
    window.on_scroll()
    gone = window.editor_save
    # El libro nuevo también tiene fila "0": el cuadro abierto en el viejo no debe escribir en ella
    window.book = None
    window.tree.insert("", "end", iid="0", values=(app.ON, "Titulo 0", 0))
    root.update()
    window.edit_title("0")
    window.title_entry.setText("Del libro viejo")
    window.book = object()
    window.on_scroll()
    title = window.tree.set("0", "title")
    root.destroy()
    assert gone is None and title == "Titulo 0", (gone, title)


def test_window_title_editor_closes_on_enter_escape_and_click_outside():
    """Al renombrar un título en la lista, el cuadro se cierra con Intro, Escape o al pulsar fuera (otra fila
    o cualquier zona de la ventana), y nunca deja cuadros abiertos apilados."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLineEdit

    from lnc.qt import qtk

    B = convert.Block
    root, window = visible_window()
    try:
        book = convert.Book("Libro", "Autor", b"", [
            B("heading", 1, "Prólogo"),
            B("heading", 2, "Capítulo 1"),
            B("p", 2, "Texto."),
        ], [0, 1])
        window.show_book(book)
        qtk.app().processEvents()

        def visible_boxes():
            return [w for w in window.tree.viewport().findChildren(QLineEdit) if w.isVisible()]

        x0, y0, _, h0 = window.tree.bbox("0", "title")
        x1, y1, _, h1 = window.tree.bbox("1", "title")

        # 1. Intro guarda y cierra el cuadro
        QTest.mouseDClick(window.tree.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                          QPoint(x0 + 5, y0 + h0 // 2))
        qtk.app().processEvents()
        assert len(visible_boxes()) == 1
        window.title_entry.setText("Prólogo nuevo")
        QTest.keyClick(window.title_entry, Qt.Key.Key_Return)
        qtk.app().processEvents()
        assert not visible_boxes() and window.editor_save is None
        assert window.tree.set("0", "title") == "Prólogo nuevo"

        # 2. Clic en otra fila de la lista guarda y cierra el cuadro
        QTest.mouseDClick(window.tree.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                          QPoint(x0 + 5, y0 + h0 // 2))
        qtk.app().processEvents()
        window.title_entry.setText("Prólogo clic fila")
        QTest.mouseClick(window.tree.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(x1 + 5, y1 + h1 // 2))
        qtk.app().processEvents()
        assert not visible_boxes() and window.editor_save is None
        assert window.tree.set("0", "title") == "Prólogo clic fila"

        # 3. Clic fuera en un widget sin foco (barra de estado) guarda y cierra el cuadro
        QTest.mouseDClick(window.tree.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                          QPoint(x0 + 5, y0 + h0 // 2))
        qtk.app().processEvents()
        window.title_entry.setText("Prólogo clic fuera")
        QTest.mouseClick(window.status, Qt.MouseButton.LeftButton)
        qtk.app().processEvents()
        assert not visible_boxes() and window.editor_save is None
        assert window.tree.set("0", "title") == "Prólogo clic fuera"

        # 4. Doble clic en otra fila cierra el cuadro anterior y deja solo uno abierto; Esc descarta
        QTest.mouseDClick(window.tree.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                          QPoint(x0 + 5, y0 + h0 // 2))
        qtk.app().processEvents()
        QTest.mouseDClick(window.tree.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                          QPoint(x1 + 5, y1 + h1 // 2))
        qtk.app().processEvents()
        assert len(visible_boxes()) == 1 and window.title_entry.text() == "Capítulo 1"
        window.title_entry.setText("No guardar")
        QTest.keyClick(window.title_entry, Qt.Key.Key_Escape)
        qtk.app().processEvents()
        assert not visible_boxes() and window.editor_save is None
        assert window.tree.set("1", "title") == "Capítulo 1"
    finally:
        root.destroy()


def test_window_keyboard_shortcuts_change_type():
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_covers()
    window.show_book(convert.analyze(window.pdf))
    title = first_title(window)
    image = next(i for i in window.tree.get_children() if window.is_image(i))
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    seen = []
    for item, key in ((title, "s"), (title, "Q"), (title, "i"), (title, "c"), (image, "q"), (image, "s"), (image, "i")):
        window.tree.selection_set(item)
        root.update()
        shift = Qt.KeyboardModifier.ShiftModifier if key.isupper() else Qt.KeyboardModifier.NoModifier
        QTest.keyClick(window.tree, getattr(Qt.Key, f"Key_{key.upper()}"), shift)  # Q: con Bloq Mayús
        root.update()
        seen.append(window.tree.set(item, "inc"))
    window.close()
    assert seen == [app.OFF, app.CUT, app.CUT, app.ON, app.CUT, app.CUT, app.IMG], seen


def test_window_review_is_restored_when_reopening_the_pdf():
    """La revisión se guarda al cerrar y vuelve al abrir el mismo PDF, aunque OneDrive le cambie la fecha al
    sincronizar; si el PDF cambia, no."""
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    item = first_title(window)
    window.set_kind(item, app.OFF)
    window.tree.set(item, "title", "Capítulo uno")
    window.publisher_var.set("Grupo X")
    window.style_var.set("Moderno")
    window.description = "Sinopsis."
    window.pdf_page = 2
    window.cover_from_page()
    window.close()
    os.utime(window.pdf, ns=(1_000_000_000, 1_000_000_000))  # OneDrive al sincronizar: otra fecha, mismo PDF

    root, window = visible_window()
    window.pdf = TMP / "novela.pdf"
    window.show_book(convert.analyze(window.pdf))
    restored = (window.tree.set(item, "inc"), window.tree.set(item, "title"), window.publisher_var.get(),
                window.style_var.get(), window.description, window.cover_choice, window.status.text())
    window.close()
    assert restored == (app.OFF, "Capítulo uno", "Grupo X", "Moderno", "Sinopsis.", ["page", 2],
                        "Revisión anterior recuperada"), restored

    root, window = visible_window()
    window.pdf = make_novel()  # PDF nuevo en la misma ruta y del mismo tamaño (otro /ID): la revisión ya no vale
    window.show_book(convert.analyze(window.pdf))
    fresh = (window.tree.set(item, "inc"), window.style_var.get(), window.cover_choice)
    window.close()
    assert fresh == (app.ON, "Clásico", None), fresh


def test_window_autosaves_the_review():
    """La revisión se guarda sola poco después de cada cambio (tipo de una fila, título, un dato del libro), una
    vez por tanda: una ventana cerrada de golpe ya no pierde lo revisado."""
    import json
    import time

    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    root.update()
    review = app._review_path(window.pdf)
    review.unlink(missing_ok=True)
    autosave_ms, app.review.AUTOSAVE_MS = app.review.AUTOSAVE_MS, 200  # la espera real (2 s) no cambia lo que se prueba
    saves, save = [], window.save_review
    window.save_review = lambda: saves.append(1) or save()
    item = first_title(window)
    window.set_kind(item, app.OFF)
    window.tree.set(item, "title", "Capítulo uno")
    window.publisher_var.set("Grupo Autoguardado")
    deadline = time.time() + 10
    while not saves and time.time() < deadline:
        root.update()
        time.sleep(0.05)
    app.review.AUTOSAVE_MS = autosave_ms
    state = json.loads(review.read_text(encoding="utf-8")) if review.is_file() else {}
    autosaved = len(saves)
    window.close()
    assert autosaved == 1, saves
    assert state.get("publisher") == "Grupo Autoguardado" and state["rows"][item][:2] == [app.OFF, "Capítulo uno"], state


def test_window_undo_restores_type_and_title():
    from lnc.ventana import app

    root, window = visible_window()
    window.show_book(sectioned_book())
    window.set_kind("0", app.CUT)
    window.set_kind("2", app.ON)
    window.history.append([window.row_state("2")])
    window.tree.set("2", "title", "Lado A editado")  # como hace el cuadro de edición
    from PySide6.QtGui import QKeySequence, QShortcut

    bound = [sc for sc in window.root.findChildren(QShortcut) if sc.key() == QKeySequence("Ctrl+Z")]  # en toda la ventana
    window.undo()
    after_title = (window.tree.set("2", "inc"), window.tree.set("2", "title"))
    window.undo()
    window.undo()
    window.undo()  # sin más cambios: no hace nada
    rows = [window.tree.set(i, "inc") for i in ("0", "2")]
    window.close()
    assert bound and after_title == (app.ON, "Lado A"), (bound, after_title)
    assert rows == [app.ON, app.OFF], rows


def test_window_list_updated_in_place_is_the_same_as_a_new_one():
    """Editar o deshacer con las mismas filas cambia solo las distintas (vaciar y llenar miles paraba la ventana): cada fila
    queda como en una lista recién llena, también lo que no es texto."""
    from lnc.qt.qtk.views import PIXMAP
    from lnc.ventana import app

    def shown():
        rows = []
        for n in range(window.tree.topLevelItemCount()):
            item = window.tree.topLevelItem(n)
            rows.append((window.tree.item(item.data(0, IID))["tags"],
                         [(item.text(c), item.toolTip(c), item.font(c).toString(), item.foreground(c).color().name(), item.icon(c).isNull(),
                           item.data(c, PIXMAP) is None) for c in range(item.columnCount())]))
        return rows, window.tree.selection(), dict(window.tree.branches)

    def same_as_new():
        now, chosen = shown(), window.tree.selection()
        window.tree.delete(*window.tree.get_children())
        window.fill_tree(rows)
        window.tree.selection_set(chosen[0])
        return now == shown()
    from lnc.qt.qtk.views import IID
    root, window = visible_window()
    book = sectioned_book()
    book.blocks[3:3] = [convert.Block("break", 1, "* * *"), convert.Block("heading", 1, "Oculto", opening='<h2 style="display:none">')]
    book.candidates = [0, 8]
    window.show_book(book)
    first = window.tree.rows["0"]
    window.set_kind("2", app.ON)
    window.apply_edits([[1, 2, "Otro texto."]], "2")
    assert window.tree.rows["0"] is first, "se volvió a llenar entera"
    rows = window.rows()
    edited = same_as_new()
    window.apply_edits([[1, 2, "Más."]], "2", retype={"2": app.OFF, "0": app.CUT}, titles={"6": "Lado nuevo"})
    window.undo()
    undone = same_as_new()
    window.close()
    assert edited and undone, (edited, undone)


def test_review_from_before_dropped_illustration_titles_is_carried_over():
    """Witch 1: «Insert» (marcador de una página solo de ilustración) ya no es capítulo, y la revisión guardada
    tenía un bloque más. Se traslada: el texto editado, los títulos renombrados y la posición del editor siguen, y
    la fila del título quitado se va."""
    import json

    from lnc.ventana import app
    from lnc.util import sidefiles

    doc = pymupdf.open(make_novel())
    doc.set_toc([[1, "Insert", 2], [1, "Capitulo 1: Inicio", 3], [1, "Capitulo 2: Final", 4]])
    pdf = TMP / "revision-con-insert.pdf"
    doc.save(pdf)
    book = convert.analyze(pdf)
    (mark, title), = book.dropped_titles
    raw = list(book.blocks)
    raw.insert(mark, title)  # el análisis de antes, con «Insert»
    find = lambda text: next(k for k, b in enumerate(raw) if convert._plain(b).startswith(text))
    para, second = find("Ella penso"), find("Capitulo 2: Final")
    old = {"pdf": app._fingerprint(pdf), "blocks": len(raw), "edits": [[para, para + 1, "Ella penso que era pronto."]],
           "rows": {str(mark): [app.ON, "Insert"], str(second): [app.ON, "Capítulo 2: El final"]},
           "editor_at": para, "title": "Mi libro revisado"}
    sidefiles.write_json(app._review_path(pdf), old)
    root, window = visible_window()
    window.pdf = pdf
    window.show_book(convert.analyze(pdf))
    status = window.status.text()
    titles = [window.tree.set(i, "title") for i in window.tree.get_children() if window.is_title(i)]
    texts = [convert._plain(b) for b in window.book.blocks]
    at = window.editor_at
    window.close()
    saved = json.loads(app._review_path(pdf).read_text(encoding="utf-8"))
    assert convert._plain(title) == "Insert" and status.startswith("Revisión anterior recuperada"), status
    assert "Capítulo 2: El final" in titles and "Insert" not in titles, titles
    assert "Ella penso que era pronto." in texts and texts[at] == "Ella penso que era pronto.", (at, texts)
    assert saved["blocks"] == len(window.book.blocks), saved["blocks"]
    # Un cambio de texto antes de «Insert» lo movería: no se traslada (va a un .bak, como antes)
    assert app._migrate_dropped({**old, "edits": [[0, 1, "Otro"]]}, book) is None


def test_review_from_before_credit_pages_is_carried_over():
    """Las revisiones guardadas cuentan bloques: con la página del grupo en una ilustración, la de Easygoing 1
    (o Eminence 7, con su traducción) dejaba de coincidir y sus cambios iban a un .bak. Se trasladan: el texto
    editado, los títulos y la posición del editor siguen; un cambio en la página del grupo sí aparta la revisión."""
    import json

    from lnc.ventana import app
    from lnc.util import sidefiles

    doc = pymupdf.open()
    add_page(doc, 1, [(200, 100, "Creditos", 20, "helv"), (200, 140, "Visitanos en http://grupo.net/", 11, "helv")])
    add_page(doc, 2, [(72, 100, "Capitulo 1: Inicio", 20, "helv"), (72, 140, "La espada brillaba.", 11, "cour"),
                      (72, 168, "Otro parrafo del capitulo.", 11, "cour")])
    add_page(doc, 3, [(72, 100, "Capitulo 2: Final", 20, "helv"), (72, 140, "El final de la historia.", 11, "cour")])
    add_page(doc, 4, [(200, 100, "Gracias por Leer!", 20, "helv"), (200, 140, "patreon.com/Grupo", 14, "helv")])
    pdf = TMP / "revision-de-antes.pdf"
    doc.save(pdf)
    book = convert.analyze(pdf)
    assert [b.kind for b in book.blocks][0] == "image" and book.blocks[-1].kind == "image", book.blocks
    raw = convert.uncredited(book)[0]  # los bloques del análisis de antes: cada página del grupo, otra vez texto
    text = lambda html_: next(k for k, b in enumerate(raw) if b.html == html_)
    para, final, thanks = text("Otro parrafo del capitulo."), text("Capitulo 2: Final"), text("Gracias por Leer!")
    old = {"pdf": app._fingerprint(pdf), "blocks": len(raw), "edits": [[para, para + 1, "Otro parrafo, corregido."]],
           "rows": {str(final): [app.ON, "Capítulo 2: El final"], str(thanks): [app.CUT, "Gracias por Leer!"]},
           "editor_at": para, "title": "Mi libro revisado"}
    sidefiles.write_json(app._review_path(pdf), old)
    book, chapters, removed, state = app._prepare(pdf, {})
    texts = [convert._plain(b) for b in book.blocks]
    assert "Otro parrafo, corregido." in texts and "Otro parrafo del capitulo." not in texts, texts
    assert (book.blocks[state["editor_at"]].html, state["blocks"]) == ("Otro parrafo, corregido.", len(book.blocks))
    assert [t for _, t in chapters][-1] == "Capítulo 2: El final" and book.title == "Mi libro revisado", chapters
    assert book.blocks[-1].kind == "image" and book.blocks[-1].keep and not removed, removed
    # un cambio que añade párrafos corre los índices del siguiente: cada uno sigue cayendo en su sitio
    ending = text("El final de la historia.") + 2
    several = {**old, "rows": {}, "editor_at": None, "edits": [
        [para, para + 1, "Uno.\n\nDos.\n\nOtro parrafo."], [ending, ending + 1, "El final, corregido."]]}
    again = convert.analyze(pdf)
    app._replay(again, app._migrate_review(several, again))
    assert [convert._plain(b) for b in again.blocks[1:-1]] == [
        "Capitulo 1: Inicio", "La espada brillaba.", "Uno.", "Dos.", "Otro parrafo.",
        "Capitulo 2: Final", "El final, corregido."], [convert._plain(b) for b in again.blocks]
    # la ventana la guarda ya trasladada y deja la de antes en .bak
    root, window = visible_window()
    window.pdf = pdf
    window.show_book(convert.analyze(pdf))
    status = window.status.text()
    window.close()
    saved = json.loads(app._review_path(pdf).read_text(encoding="utf-8"))
    assert status.startswith("Revisión anterior recuperada"), status
    assert saved["blocks"] == len(book.blocks) and app._review_path(pdf).with_name(pdf.stem + ".lnepub.json.bak").exists()
    # Eminence 7 editó su página de créditos: eso no se traslada, y el libro la deja como texto, como antes, para
    # que la revisión entera siga valiendo
    touching = {**old, "edits": [[thanks, thanks + 1, "Gracias."]]}
    assert app._migrate_review(touching, convert.analyze(pdf)) is None
    sidefiles.write_json(app._review_path(pdf), touching)
    book, chapters, removed, state = app._prepare(pdf, {})
    texts = [convert._plain(b) for b in book.blocks]
    assert "Gracias." in texts and book.blocks[-1].kind != "image" and state["blocks"] == len(raw), texts[-4:]


def test_window_proposes_removing_group_sections():
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_group_pdf()
    window.show_book(convert.analyze(window.pdf))
    rows = {window.tree.set(i, "title"): window.tree.set(i, "inc") for i in window.tree.get_children()}
    status = window.status.text()
    window.close()
    assert rows == {"Capitulo 1: Inicio": app.ON, "Agradecimientos": app.CUT, "Capitulo 2: Final": app.ON}, rows
    assert "1 sección del grupo en Quitar" in status, status


def test_window_edited_text_survives_reopening_and_reaches_epub():
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_group_pdf()
    window.show_book(convert.analyze(window.pdf))
    chapter2 = next(i for i in window.tree.get_children() if window.tree.set(i, "title") == "Capitulo 2: Final")
    window.set_kind(chapter2, app.OFF)
    first = first_title(window)
    window.tree.selection_set(first)
    root.update()
    start = int(first) + 1
    end = next(k for k in range(start, len(window.book.blocks)) if window.book.blocks[k].kind == "heading")
    window.apply_edit([start, end, "La espada Excalibur brillaba mucho.\n# Interludio perdido\nOtro parrafo."], first)
    titles = [(window.tree.set(i, "title"), window.tree.set(i, "inc")) for i in window.tree.get_children()]
    window.close()
    assert titles == [("Capitulo 1: Inicio", app.ON), ("Interludio perdido", app.OFF), ("Agradecimientos", app.CUT),
                      ("Capitulo 2: Final", app.OFF)], titles

    root, window = visible_window()
    window.pdf = TMP / "grupo.pdf"
    window.show_book(convert.analyze(window.pdf))
    again = [(window.tree.set(i, "title"), window.tree.set(i, "inc")) for i in window.tree.get_children()]
    window.close()
    assert again == titles, again
    results = app._batch([str(window.pdf)], {"shrink": False})
    assert results == [("grupo.pdf", "", [])], results
    text = epub_text(TMP / "grupo.epub")
    assert "brillaba mucho." in text and "Interludio perdido" in text and "discord" not in text, text


def test_window_fix_case_and_undo_it_at_once():
    from lnc.ventana import app

    root, window = visible_window()
    book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1: La Gran Aventura"),
                                           convert.Block("p", 1, "Una gran aventura empieza."),
                                           convert.Block("heading", 1, "Capítulo 2: El Final")], [0, 2])
    window.show_book(book)
    window.fix_case()
    fixed = [window.tree.set(i, "title") for i in window.tree.get_children()]
    window.undo()
    back = [window.tree.set(i, "title") for i in window.tree.get_children()]
    window.close()
    assert fixed == ["Capítulo 1: La gran aventura", "Capítulo 2: El final"], fixed
    assert back == ["Capítulo 1: La Gran Aventura", "Capítulo 2: El Final"], back


def test_window_undo_text_edit():
    from lnc.ventana import app

    root, window = visible_window()
    window.show_book(sectioned_book())
    window.set_kind("6", app.OFF)
    window.tree.selection_set("0")
    root.update()
    window.apply_edit([1, 2, "Uno cambiado.\n# Nuevo"], "0")
    edited = [window.tree.set(i, "title") for i in window.tree.get_children()]
    window.undo()  # el texto
    after_text = ([window.tree.set(i, "title") for i in window.tree.get_children()], window.edits,
                  window.book.blocks[1].html, window.tree.set("6", "inc"))
    window.undo()  # el tipo de Cap 2, de antes de editar
    kind = window.tree.set("6", "inc")
    window.close()
    assert edited == ["Cap 1", "Nuevo", "Lado A", "Lado B", "Cap 2"], edited
    assert after_text == (["Cap 1", "Lado A", "Lado B", "Cap 2"], [], "Uno.", app.OFF), after_text
    assert kind == app.ON, kind


def test_window_titles_without_format_tags():
    """Un título en negrita (subtítulo hecho en el editor) sale en la lista sin «<b>», también el guardado así en una
    revisión de antes, y no llega al índice del EPUB; un título «<Interludio>» se queda como está. Un título con un
    enlace o la llamada a una nota de un EPUB (un párrafo unido al título) sale sin «<a href=…>» ni «❮01❯»."""
    from lnc.ventana import app

    B = convert.Block
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", JPEG, [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."),
                                                      B("heading", 2, "<b>La Tienda</b> &amp; más"), B("p", 2, "Dos."),
                                                      B("heading", 3, "&lt;Interludio&gt;"), B("p", 3, "Tres.")],
                                  [0, 2, 4]))
    shown = [window.tree.set(i, "title") for i in ("0", "2", "4")]
    window.fill_tree({"2": [app.ON, "<b>Guardado</b>", ""]})
    saved = window.tree.set("2", "title")
    chapters, _, _ = app._plan(window.book, {"2": [app.ON, "<i>Otro</i>", ""]})
    window.close()
    linked = app._title_text('Templo<a href="notas.xhtml#nt1" id="rf1" epub:type="noteref"><sup>❮01❯</sup></a> y '
                             '<a href="https://ejemplo.com">web</a> <sc>Rey</sc>')
    assert linked == "Templo y web Rey", linked
    assert shown == ["Capítulo 1", "La Tienda & más", "<Interludio>"], shown
    assert saved == "Guardado" and chapters == [(2, "Otro")], (saved, chapters)


def test_window_undo_works_with_focus_on_a_button():
    """Ctrl+Z deshace con el foco en un botón («Editar texto…», «Todos»), no solo en la lista: el estado dice
    «Ctrl+Z para deshacer» tras editar o reemplazar, y el foco se queda en el botón pulsado."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QPushButton

    from lnc.ventana import app

    B = convert.Block
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."),
                                                     B("heading", 2, "Capítulo 2"), B("p", 2, "Dos.")], [0, 2]))
    item = window.tree.get_children()[1]
    window.tree.selection_set(item)
    window.tree.setFocus()
    QTest.keyClick(window.tree, Qt.Key.Key_S)  # capítulo -> subtítulo
    changed = window.tree.set(item, "inc")
    button = next(b for b in window.root.findChildren(QPushButton) if b.text() == "Editar texto…")
    window.root.activateWindow()
    button.setFocus()
    root.update()
    QTest.keyClick(button, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    root.update()
    undone = window.tree.set(item, "inc")
    window.close()
    assert (changed, undone) == (app.OFF, app.ON), (changed, undone)


def test_window_undo_added_page_whose_row_did_not_exist():
    """Ctrl+Z tras «Añadir página» al final, o en un libro sin títulos, quita la página: la fila que estaba
    elegida (la de la página nueva) no existía antes y deshacer no puede volver a elegirla."""
    root, window = visible_window()
    results = []
    for blocks, candidates in (([convert.Block("heading", 1, "Capítulo 1"), convert.Block("p", 1, "Texto.")], [0]),
                               ([convert.Block("p", 1, "Texto sin títulos.")], [])):
        window.show_book(convert.Book("Libro", "", b"", blocks, candidates))
        before = [(b.kind, b.html) for b in window.book.blocks]
        window.insert_page("Nota del traductor", ["Gracias por leer."], first=False)
        root.update()
        window.undo()
        root.update()
        results.append(([(b.kind, b.html) for b in window.book.blocks] == before, window.tree.get_children()))
    window.close()
    assert results == [(True, ("0",)), (True, ())], results


def test_window_lists_scene_breaks():
    """Los separadores de escena del texto salen en la lista («Separador», con su símbolo y página) para
    encontrarlos. No son títulos: las teclas de tipo, renombrar, las mayúsculas y el plan del EPUB no los
    tocan, y «Editar texto…» sobre uno abre la sección que lo contiene."""
    from lnc.ventana import app

    root, window = visible_window()
    blocks = [convert.Block("heading", 1, "CAPÍTULO 1"), convert.Block("p", 1, "Texto."),
              convert.Block("break", 2, "* * *"), convert.Block("p", 2, "Más texto."),
              convert.Block("break", 3, "", image=b"x"), convert.Block("heading", 4, "CAPÍTULO 2"),
              convert.Block("p", 4, "Fin.")]
    doc = pymupdf.open()
    for n in range(1, 5):
        add_page(doc, n, [(72, 100, f"Pagina {n}", 11, "helv")])
    window.pdf = TMP / f"separadores-{time_ns()}.pdf"
    doc.save(window.pdf)
    window.show_book(convert.Book("Libro", "", b"", blocks, [0, 5]))
    root.update()
    rows = [(i, window.tree.set(i, "inc"), window.tree.set(i, "title")) for i in window.tree.get_children()]
    status = window.status.text()
    window.tree.selection_set("2")
    root.update()
    window.shortcut(app.ON)
    window.edit_title("2")
    after_keys = window.tree.set("2", "inc"), window.tree.set("2", "title")
    window.fix_case()
    steps = []
    for start, delta in (("0", 1), ("2", 1), ("2", -1), ("5", -1)):  # ▶ y ◀ del EPUB se saltan los separadores
        window.tree.selection_set(start)
        root.update()
        window.epub_pages = 0
        window.epub_step(delta)
        steps.append(window.tree.selection()[0])
    window.tree.selection_set("2")
    chapters, removed, breaks = app._plan(window.book, window.rows())
    editor = window.edit_text()
    section = (editor.item, *editor.current) if editor else None
    if editor:
        editor.win.done(0)
    window.close()
    assert rows == [("0", "Capítulo", "CAPÍTULO 1"), ("2", "Separador", "* * * · página 2"),
                    ("4", "Separador", "Adorno · página 3"), ("5", "Capítulo", "CAPÍTULO 2")], rows
    assert "subtítulo" not in status and "2 separadores" in status, status
    assert after_keys == ("Separador", "* * * · página 2"), after_keys
    assert [k for k, _ in chapters] == [0, 5] and not removed and not breaks, (chapters, removed, breaks)
    assert section == ("2", 0, 5), section  # la sección del capítulo, abierta en el separador
    assert steps == ["5", "5", "0", "0"], steps


def test_plan_skips_rows_of_edits_not_replayed():
    """Si _replay se para a mitad (la ilustración cambiada ya no es una imagen), las filas de los bloques que añadía
    la edición siguiente no existen: la conversión de carpeta fallaba con IndexError en vez de convertir el tomo."""
    from lnc.ventana import app

    book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Cap 1"), convert.Block("p", 1, "Uno."),
                                           convert.Block("p", 1, "Dos.")], [0])
    state = {"edits": [["image", 1, "x.png"], [3, 3, "# Cap 2\n\nMás."]],
             "rows": {"0": [app.ON, "Cap 1"], "3": [app.ON, "Cap 2"]}}
    done = app._replay(book, state)
    chapters, removed, breaks = app._plan(book, state["rows"])
    assert done == [] and len(book.blocks) == 3, (done, book.blocks)
    assert chapters == [(0, "Cap 1")] and removed == breaks == [], (chapters, removed, breaks)


def test_reviews_of_others_do_not_open_network_paths():
    """Un .lnepub.json ajeno junto al PDF (heredado de otro tomo de la serie) puede traer rutas de red: con solo
    mirarlas, Windows se conecta y entrega el hash de la contraseña. La fuente propia solo vale local, absoluta y
    .ttf/.otf, y una ilustración cambiada solo desde la carpeta de ilustraciones del programa; ni se mira el disco."""
    import pathlib

    from lnc.ventana import app
    from lnc.util import sidefiles

    unc, looked = r"\\192.168.1.50\s\x.ttf", []
    assert app._font_file(r"C:\Fuentes\Mia.TTF") and app._font_file("C:/Fuentes/mia.otf")
    assert not [p for p in (unc, "//192.168.1.50/s/x.ttf", r"\\?\UNC\srv\s\x.ttf", "mia.ttf", r"C:\x\mia.exe", "")
                if app._font_file(p)]
    assert app._stored_image(sidefiles.SETTINGS.parent / "ilustraciones" / "a.png")
    assert not app._stored_image(sidefiles.SETTINGS.parent / "ilustraciones" / ".." / "a.png")
    assert not app._stored_image(r"\\192.168.1.50\s\x.png") and not app._stored_image(TMP / "a.png")
    is_file, read_bytes = pathlib.Path.is_file, pathlib.Path.read_bytes
    pathlib.Path.is_file = lambda self: looked.append(str(self)) or is_file(self)
    pathlib.Path.read_bytes = lambda self: looked.append(str(self)) or read_bytes(self)
    try:
        written = app._write_options({"font": "x.ttf", "font_file": unc})
        book = convert.Book("Libro", "", b"", [convert.Block("image", 1, image=JPEG)], [])
        done = app._replay(book, {"edits": [["image", 0, r"\\192.168.1.50\s\x.png"]]})
        root, window = visible_window()
        window.apply_state({"font": "x.ttf", "font_file": unc})
        kept = window.font_file_var.get(), window.font_var.get()
        window.close()
    finally:
        pathlib.Path.is_file, pathlib.Path.read_bytes = is_file, read_bytes
    assert written["font"] == "" and book.blocks[0].image == JPEG and done, (written["font"], done)
    assert kept == ("", "Del lector"), kept
    assert not [p for p in looked if "192.168" in p], looked


def test_window_move_section_persists_and_undoes():
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_group_pdf()
    window.show_book(convert.analyze(window.pdf))
    titles = lambda: [window.tree.set(i, "title") for i in window.tree.get_children()]
    before = titles()
    last = window.tree.get_children()[-1]  # Capitulo 2: Final
    window.tree.selection_set(last)
    root.update()
    window.move_selected(-1)
    moved = titles()
    window.close()
    root, window = visible_window()
    window.pdf = TMP / "grupo.pdf"
    window.show_book(convert.analyze(window.pdf))
    reopened = titles()
    window.undo()  # lo recuperado no se deshace
    still = titles()
    window.tree.selection_set(window.tree.get_children()[1])
    window.move_selected(1)
    window.undo()
    undone = titles()
    window.close()
    assert before == ["Capitulo 1: Inicio", "Agradecimientos", "Capitulo 2: Final"], before
    assert moved == ["Capitulo 1: Inicio", "Capitulo 2: Final", "Agradecimientos"], moved
    assert reopened == moved and still == moved and undone == moved, (reopened, still, undone)


def test_window_drag_row_shows_where_it_goes():
    """Arrastrar una fila por su título: no se veía hacia dónde iba. Ahora una línea del color de acento marca
    dónde caerá (delante de la fila bajo el ratón) y se desliza al cambiar de fila; la selección no salta con el
    ratón. Al soltar, la sección se mueve allí y la guía desaparece."""
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication

    root, window = visible_window()
    window.pdf = make_group_pdf()
    window.show_book(convert.analyze(window.pdf))
    root.update()
    tree = window.tree
    titles = lambda: [tree.set(i, "title") for i in tree.get_children()]
    first, last = tree.get_children()[1], tree.get_children()[-1]  # se suelta delante de la segunda fila
    tree.selection_set(last)

    def mouse(kind, iid, dy=0):
        x, y, w, h = tree.bbox(iid, "title")
        pos = QPointF(x + 12, y + h / 2 + dy)
        button = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else Qt.MouseButton.LeftButton
        held = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else Qt.MouseButton.LeftButton
        QApplication.sendEvent(tree.viewport(), QMouseEvent(kind, pos, tree.viewport().mapToGlobal(pos), button, held,
                                                            Qt.KeyboardModifier.NoModifier))
        root.update()

    mouse(QEvent.Type.MouseButtonPress, last)
    mouse(QEvent.Type.MouseMove, last, -8)
    mouse(QEvent.Type.MouseMove, first)
    QApplication.processEvents()
    import time
    time.sleep(0.3)  # la línea termina de deslizarse
    QApplication.processEvents()
    target, selected = tree.drop_iid, tree.selection()
    top = tree.visualItemRect(tree.rows[first]).top()
    accent = QApplication.palette().color(QApplication.palette().ColorRole.Link)
    shot = tree.viewport().grab().toImage()
    line = min((shot.pixelColor(shot.width() * 3 // 4, y) for y in range(top - 2, top + 3)),
               key=lambda c: abs(c.red() - accent.red()) + abs(c.green() - accent.green()) + abs(c.blue() - accent.blue()))
    mouse(QEvent.Type.MouseButtonRelease, first)
    after, gone = titles(), tree.drop_iid is None and tree.drag_iid is None
    window.close()
    assert target == first and selected == (last,), (target, selected)
    assert abs(line.red() - accent.red()) < 40 and abs(line.blue() - accent.blue()) < 40, (line.name(), accent.name())
    assert after[1] == "Capitulo 2: Final" and gone, (after, gone)


def test_window_keeps_a_copy_of_a_review_that_no_longer_matches():
    """Si el análisis cambia (otra versión del programa), la revisión vieja no se pisa al cerrar: queda en .bak. Los
    datos del libro sí se conservan (Witch 1: el arreglo del análisis apartaba también título, glosario y portada)."""
    import json

    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    for old in TMP.glob(app._review_path(window.pdf).name + "*"):  # de otras pruebas con la misma novela
        old.unlink()
    window.show_book(convert.analyze(window.pdf))
    window.set_kind(first_title(window), app.OFF)
    window.title_var.set("Mi título")
    window.tr_glossary = [["Witch", "Bruja"]]
    window.save_review()
    window.close()
    review = app._review_path(window.pdf)
    state = json.loads(review.read_text(encoding="utf-8"))
    state["blocks"] += 1  # como si otra versión del análisis hubiera dado otros bloques sin anclas compatibles
    state.pop("anchors", None)
    review.write_text(json.dumps(state), encoding="utf-8")

    root, window = visible_window()
    window.pdf = TMP / "novela.pdf"
    window.show_book(convert.analyze(window.pdf))
    status = window.status.text()
    kept = window.title_var.get(), window.tr_glossary, window.tree.set(first_title(window), "inc")
    window.close()
    backup = review.with_name(review.name + ".bak")
    assert backup.is_file() and json.loads(backup.read_text(encoding="utf-8")) == state, "se perdió la revisión vieja"
    assert status.startswith("La revisión guardada no coincide") and backup.name in status, status  # delante: no se corta
    assert kept[:2] == ("Mi título", [["Witch", "Bruja"]]) and kept[2] != app.OFF, kept
    review.write_text(json.dumps(state), encoding="utf-8")  # otra revisión que no vale: la copia anterior no se pisa
    root, window = visible_window()
    window.pdf = TMP / "novela.pdf"
    window.show_book(convert.analyze(window.pdf))
    window.close()
    second = review.with_name(review.name + ".2.bak")
    assert json.loads(backup.read_text(encoding="utf-8")) == state and second.is_file(), "se pisó la copia anterior"


def test_window_warns_when_the_review_cannot_be_saved():
    """Si la revisión no se puede escribir (OneDrive la bloquea, carpeta de solo lectura), se avisa y no
    queda un temporal; la revisión anterior sigue entera. Cerrar o abrir otro libro preguntan antes de perderla, y
    un bloqueo breve (OneDrive sincronizando) se reintenta."""
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    review = app._review_path(window.pdf)
    review.unlink(missing_ok=True)
    review.mkdir()  # en su sitio, una carpeta: el reemplazo falla
    asked, original = [], app.messagebox.askyesno
    app.messagebox.askyesno = lambda title, message, **kwargs: asked.append((title, message)) or False
    try:
        saved = window.save_review()
        status = window.status.text()
        window.open_path(str(window.pdf))  # «No»: sigue con este libro, sin analizar otro
        opened = window.done is None and window.book is not None
        closed = window.close()  # «No»: la ventana sigue abierta
    finally:
        app.messagebox.askyesno = original
        review.rmdir()
    replace, tries = app.os.replace, []

    def busy(src, dst):  # OneDrive bloquea el archivo un momento
        tries.append(dst)
        if len(tries) < 3:
            raise PermissionError(13, "El proceso no tiene acceso al archivo")
        replace(src, dst)

    app.os.replace = busy
    try:
        retried = window.save_review()
    finally:
        app.os.replace = replace
    window.close()
    assert saved is False and "No se pudo guardar la revisión" in status, status
    assert not list(TMP.glob("*.json*.tmp")), "quedó un temporal"
    assert [t for t, _ in asked] == ["Abrir", "Cerrar"] and status in asked[1][1], asked
    assert opened and closed is False, (opened, closed)
    assert retried and len(tries) == 3 and review.is_file(), tries


def test_window_versions_compare_and_restore():
    """Como commits de git: se guarda el estado, se compara con lo de ahora (dato, fila y palabras del texto) y
    se restaura sin perder nada: lo de antes de restaurar queda como versión, y se puede volver a ello."""
    from lnc.ventana import app
    from lnc.ventana import versions

    root, window = versioned_window()
    item = first_title(window)
    original_cover = window.book.cover
    assert window.add_version("Primera")
    start, end = window.section_bounds(int(item))
    text = convert.section_text(window.book, start + 1, end)  # sin el título: solo cambia el párrafo
    assert "fin del primer parrafo" in text, text
    window.apply_edit((start + 1, end, text.replace("fin del primer parrafo", "final del primer parrafo")), item)
    window.tree.set(item, "title", "Capítulo uno")
    window.publisher_var.set("Grupo X")
    window.pdf_page = 2
    window.cover_from_page()
    first = versions.load(window.pdf)[0][0]
    segments = window.compare(first["state"], None)
    shown = "".join(t for t, _ in segments)
    assert "Grupo: (vacío) → «Grupo X»" in shown and "Capítulo uno" in shown and "Portada" in shown, shown
    assert ("fin", "old") in segments and ("final", "new") in segments, segments

    assert window.restore_version(0)
    back = (window.tree.set(item, "title"), window.publisher_var.get(), window.cover_choice, window.cover_label.text(),
            window.book.cover == original_cover, "final del primer" in book_text(window), window.history)
    names = [v["name"] for v in versions.load(window.pdf)[0]]
    assert back == ("Capitulo 1: Inicio", "", None, "Portada: la del PDF", True, False, []), back
    assert names == ["Primera", "Antes de restaurar otra versión"], names

    assert window.restore_version(1)  # la alternativa sigue ahí
    again = (window.tree.set(item, "title"), window.publisher_var.get(), window.cover_choice,
             "final del primer" in book_text(window))
    window.close()
    assert again == ("Capítulo uno", "Grupo X", ["page", 2], True), again
    reopened = app._read_review(window.pdf)
    assert reopened and reopened["publisher"] == "Grupo X", "la revisión no quedó con lo restaurado"


def test_window_version_after_each_new_epub():
    """Generar el EPUB deja una versión automática (la publicada); generar otra vez sin cambios no la repite. Cada
    una se añade al zip sin reescribir las anteriores."""
    from lnc.ventana import versions

    root, window = versioned_window()
    rewrite, versions.write = versions.write, None  # añadir una no debe rehacer el zip entero
    try:
        window.saved(str(TMP / "publicado.epub"), [])
        window.saved(str(TMP / "publicado.epub"), ["un aviso"])  # solo cambian los avisos: no es otra versión
        window.publisher_var.set("Grupo Y")
        window.saved(str(TMP / "publicado.epub"), [])
    finally:
        versions.write = rewrite
    saved = versions.load(window.pdf)[0]
    changes = versions.changes(saved[0]["state"], saved[1]["state"])
    window.close()
    assert [(v["name"], v["auto"]) for v in saved] == [("EPUB generado · publicado.epub", True)] * 2, saved
    assert changes == "1 dato", changes


def test_window_versions_dialog_saves_renames_and_deletes():
    from lnc.ventana import app
    from lnc.qt import qtk
    from lnc.ventana import versions

    root, window = versioned_window()
    window.versions()
    win = window.versions_window
    parts = win.parts
    parts["name"].setText("Antes de corregir")
    parts["save"].click()
    window.publisher_var.set("Grupo Z")
    parts["name"].setText("Con grupo")
    parts["save"].click()
    rows = [parts["table"].set(i, "name") for i in parts["table"].get_children()]
    parts["table"].selection_set("0")
    compared = parts["box"].toPlainText()
    orig_ask = qtk.ask_line
    qtk.ask_line = lambda *a, **kw: "Sin grupo"
    try:
        parts["rename"].click()
    finally:
        qtk.ask_line = orig_ask
    original = app.messagebox.askyesno
    app.messagebox.askyesno = lambda *args, **kwargs: True
    try:
        parts["table"].selection_set("1")
        parts["delete"].click()
    finally:
        app.messagebox.askyesno = original
    names = [v["name"] for v in versions.load(window.pdf)[0]]
    title = win.windowTitle()
    window.close()
    assert rows == ["Con grupo", "Antes de corregir"], rows  # la más nueva arriba, como git log
    assert "«Grupo Z»" in compared, compared
    assert names == ["Sin grupo"] and title == "Versiones", (names, title)


def test_versions_that_cannot_be_saved_or_read_lose_nothing():
    """OneDrive tiene bloqueado el archivo de versiones: guardar, borrar y restaurar lo dicen, las guardadas siguen
    enteras y restaurar no toca el libro (sin la copia de lo de ahora, se perdería)."""
    from unittest.mock import patch

    from lnc.ventana import app
    from lnc.ventana import versions

    root, window = versioned_window()
    assert window.add_version("Primera")
    window.publisher_var.set("Grupo Z")
    assert window.add_version("Segunda")
    path, real = versions.path(window.pdf), os.replace
    before = path.read_bytes()
    window.publisher_var.set("Grupo Nuevo")
    window.versions()
    parts = window.versions_window.parts
    errors = []

    def locked(src, dst):
        if str(dst) == str(path):
            raise PermissionError(13, "Archivo en uso")
        real(src, dst)

    with patch.object(app.messagebox, "showerror", lambda title, message, **_: errors.append(message)), \
            patch.object(app.messagebox, "askyesno", lambda *args, **kwargs: True):
        with patch.object(os, "replace", locked):
            saved = window.add_version("Tercera")
            status = window.status.text()
            restored = window.restore_version(0)
            parts["table"].selection_set("0")
            parts["delete"].click()
            listed = [parts["table"].set(i, "name") for i in parts["table"].get_children()]
        with patch.object(versions, "load", side_effect=PermissionError(13, "Archivo en uso")):
            unread = window.restore_version(0)
    publisher = window.publisher_var.get()
    window.close()
    assert saved is False and status == "No se pudo guardar la versión: Archivo en uso", (saved, status)
    assert (restored, unread, publisher) == (False, False, "Grupo Nuevo")
    assert errors == ["No se pudieron guardar las versiones: Archivo en uso",
                      "No se pudo leer la versión: Archivo en uso"], errors
    assert path.read_bytes() == before and listed == ["Segunda", "Primera"], listed
    assert not list(path.parent.glob(f"{path.name}*.tmp")), "quedó un temporal"


def test_damaged_versions_file_is_set_aside():
    """Un zip de versiones roto no se pisa: se aparta en .bak y se empieza otro."""
    from lnc.ventana import versions

    root, window = versioned_window()
    path = versions.path(window.pdf)
    path.write_bytes(b"no es un zip")
    assert window.add_version("Nueva")
    status = window.status.text()
    saved = versions.load(window.pdf)[0]
    window.close()
    backup = path.with_name(path.name + ".bak")
    assert backup.read_bytes() == b"no es un zip" and backup.name in status, status
    assert [v["name"] for v in saved] == ["Nueva"], saved
    path.write_bytes(b"otro roto")  # el segundo .bak no pisa el primero
    assert versions.load(window.pdf)[1].name == path.name + ".2.bak" and backup.read_bytes() == b"no es un zip"


def test_appending_a_version_never_breaks_the_saved_ones():
    """Añadir una versión escribe sobre una copia: si se corta a medias, el zip de antes sigue entero."""
    from lnc.ventana import versions

    pdf = TMP / "versiones-cortadas.pdf"
    pdf.write_bytes(b"%PDF")
    versions.path(pdf).unlink(missing_ok=True)
    versions.append(pdf, {"name": "Una", "state": {}})
    versions.append(pdf, {"name": "Dos", "state": {}})
    before = versions.path(pdf).read_bytes()
    saved = versions.os.replace
    versions.os.replace = lambda *a: (_ for _ in ()).throw(OSError("corte"))
    try:
        versions.append(pdf, {"name": "Tres", "state": {}})
        raise AssertionError("debía fallar")
    except OSError:
        pass
    finally:
        versions.os.replace = saved
    assert versions.path(pdf).read_bytes() == before
    assert not list(versions.path(pdf).parent.glob(versions.path(pdf).name + "*.tmp"))
    assert [v["name"] for v in versions.load(pdf)[0]] == ["Una", "Dos"]


def test_version_of_another_analysis_is_not_restored():
    """Una versión con otros bloques (otro PDF u otra forma de leerlo) se compara, pero no se aplica."""
    from lnc.ventana import app
    from lnc.ventana import versions

    root, window = versioned_window()
    window.add_version("Vieja")
    saved = versions.load(window.pdf)[0]
    saved[0]["state"]["blocks"] += 1
    versions.write(window.pdf, saved)
    window.publisher_var.set("Grupo X")
    errors = []
    original = app.messagebox.showerror
    app.messagebox.showerror = lambda title, message, **kwargs: errors.append(message)
    try:
        restored = window.restore_version(0)
    finally:
        app.messagebox.showerror = original
    shown = "".join(t for t, _ in window.compare(saved[0]["state"], None))
    publisher = window.publisher_var.get()
    window.close()
    assert restored is False and publisher == "Grupo X" and "otro análisis" in errors[0], (restored, errors)
    assert "No se compara el texto" in shown and "Grupo X" in shown, shown


def test_epub_next_to_its_pdf_has_its_own_review():
    """«Libro.epub», el generado de «Libro.pdf», usaba «Libro.lnepub.json», la revisión del PDF: al abrirlo se
    apartaba a .bak y al volver al PDF se perdía lo revisado. El de un EPUB lleva su extensión; uno de antes, sin
    ella, sigue valiendo si no hay un PDF del mismo nombre."""
    from lnc.ventana import app
    from lnc.util import sidefiles
    from lnc.ventana import versions
    folder = TMP / "revision-propia"
    folder.mkdir()
    pdf, epub = folder / "Libro.pdf", folder / "Libro.epub"
    pdf.write_bytes(b"%PDF")
    epub.write_bytes(b"PK")
    assert app._review_path(pdf).name == "Libro.lnepub.json"
    assert app._review_path(epub).name == "Libro.epub.lnepub.json"
    assert sidefiles.draft_path(epub).name == "Libro.epub.lnepub.borrador.json"
    alone = folder / "Solo.epub"
    alone.write_bytes(b"PK")
    (folder / "Solo.lnepub.json").write_text("{}", encoding="utf-8")
    assert app._review_path(alone).name == "Solo.lnepub.json"  # la de antes, sin perderla
    assert versions.path(alone).name == "Solo.lnepub.versiones.zip"


def test_review_that_cannot_be_moved_aside_is_copied():
    """OneDrive o el antivirus tienen abierta una revisión que ya no vale: no se puede apartar con un renombrado, así
    que se copia en .bak antes de que la ventana escriba encima (antes, None y la revisión vieja se perdía)."""
    from lnc.ventana.app import review as review_module

    pdf = TMP / f"bloqueada-{time_ns()}.pdf"
    path = review_module._review_path(pdf)
    path.write_text('{"edits": []}', encoding="utf-8")
    real = review_module.os.replace

    def locked(src, dst):
        raise PermissionError(13, "El archivo está en uso")
    review_module.os.replace = locked
    try:
        backup = review_module._set_aside(pdf)
    finally:
        review_module.os.replace = real
    none = review_module._set_aside(TMP / f"sin-revision-{time_ns()}.pdf")
    assert backup and backup.read_text(encoding="utf-8") == '{"edits": []}', backup
    assert none is None


def test_review_with_an_edit_that_no_longer_fits_keeps_a_copy():
    """Un cambio de la revisión que ya no encaja en el libro (el .json se tocó a mano) corta la lista al volver a
    aplicarla: el siguiente guardado perdía los cambios de después. La revisión entera queda en .bak."""
    import json

    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    review = app._review_path(window.pdf)
    for old in TMP.glob(review.name + "*"):
        old.unlink()
    window.show_book(convert.analyze(window.pdf))
    window.save_review()
    window.close()
    state = json.loads(review.read_text(encoding="utf-8"))
    state["edits"] = [[10 ** 6, 10 ** 6, "No encaja"], [0, 0, "Tampoco se aplica"]]
    review.write_text(json.dumps(state), encoding="utf-8")
    root, window = visible_window()
    window.pdf = TMP / "novela.pdf"
    window.show_book(convert.analyze(window.pdf))
    window.show_book(convert.analyze(window.pdf))  # abrirlo otra vez sin cambios: no otra copia igual
    window.close()
    backup = review.with_name(review.name + ".bak")
    assert backup.is_file() and json.loads(backup.read_text(encoding="utf-8"))["edits"] == state["edits"]
    assert not review.with_name(review.name + ".2.bak").exists()


def test_review_equal_length_checks_anchors_before_applying_indices():
    import json
    from dataclasses import replace
    from lnc.ventana.app import review, review_migrate

    pdf = TMP / "mismo-recuento.pdf"
    with pymupdf.open() as doc:
        add_page(doc, 1, [(72, 150, "Texto del libro.", 11, "cour")])
        doc.save(pdf)
    B = convert.Block
    old = convert.Book("Libro", "", b"", [B("heading", 1, "Uno"), B("p", 1, "Primera frase."),
                       B("heading", 2, "Dos"), B("p", 2, "Otra frase."), B("p", 2, "Fin.")], [0, 2])
    new = replace(old, blocks=[B("p", 1, "Inicio.")] + old.blocks[:-1], candidates=[1, 3])
    rows = {"2": ["on", "Segundo capítulo"]}
    edits = [[1, 2, "Primera frase corregida."]]
    state = {"pdf": review._fingerprint(pdf), "blocks": 5, "rows": rows, "edits": edits, "editor_at": 2}
    path = review._review_path(pdf)
    path.write_text(json.dumps(state), encoding="utf-8")
    assert review._review_for(pdf, new) == state  # sin anclas se conserva el comportamiento anterior
    edited = replace(old, blocks=list(old.blocks))
    convert.edit_section(edited, *edits[0])
    state["anchors"] = review_migrate.build_anchors(edited, old.blocks, rows, edits, 2)
    path.write_text(json.dumps(state), encoding="utf-8")
    assert review._review_for(pdf, old) == state
    moved = review._review_for(pdf, new)
    assert moved and moved["rows"] == {"3": rows["2"]} and moved["editor_at"] == 3, moved
    assert moved["edits"] == [[2, 3, edits[0][2]]], moved
    assert new.blocks[2].html == "Primera frase."
    other = replace(old, blocks=[B("p", 1, "Otro libro.")] * 5, candidates=[])
    assert review._review_for(pdf, other) is None
    path.write_text(json.dumps(moved), encoding="utf-8")
    assert review_migrate.anchors_match(moved, new)
    assert review._review_for(pdf, new) == moved


def test_review_equal_length_checks_edit_anchors_without_rows():
    import json
    from dataclasses import replace
    from lnc.ventana.app import review, review_migrate

    pdf = TMP / "mismo-recuento-ediciones.pdf"
    with pymupdf.open() as doc:
        add_page(doc, 1, [(72, 150, "Texto del libro.", 11, "cour")])
        doc.save(pdf)
    blocks = [convert.Block("p", 1, text) for text in ("Uno.", "Dos.", "Tres.", "Fin.")]
    old = convert.Book("Libro", "", b"", blocks, [])
    edits = [[1, 2, "Cambio."]]
    state = {"pdf": review._fingerprint(pdf), "blocks": 4, "rows": {}, "edits": edits,
             "anchors": review_migrate.build_anchors(old, blocks, {}, edits, None)}
    review._review_path(pdf).write_text(json.dumps(state), encoding="utf-8")
    assert review._review_for(pdf, old) == state
    new = replace(old, blocks=[blocks[-1], *blocks[:-1]])
    moved = review._review_for(pdf, new)
    assert moved and moved["edits"] == [[2, 3, "Cambio."]], moved
    other = replace(old, blocks=[blocks[0], convert.Block("p", 1, "Otro texto."), *blocks[2:]])
    assert review._review_for(pdf, other) is None


def test_review_equal_length_checks_rows_and_cursor_without_edits():
    import json
    from dataclasses import replace
    from lnc.ventana.app import review, review_migrate

    pdf = TMP / "mismo-recuento-filas.pdf"
    with pymupdf.open() as doc:
        add_page(doc, 1, [(72, 150, "Texto del libro.", 11, "cour")])
        doc.save(pdf)
    blocks = [convert.Block("heading", 1, "Uno"), convert.Block("p", 1, "Texto."),
              convert.Block("heading", 1, "Dos")]
    old = convert.Book("Libro", "", b"", blocks, [0, 2])
    new = replace(old, blocks=[blocks[2], blocks[0], blocks[1]], candidates=[0, 1])
    for rows, at in (({"0": ["on", "Inicio"]}, None), ({}, 1)):
        state = {"pdf": review._fingerprint(pdf), "blocks": 3, "rows": rows, "editor_at": at,
                 "anchors": review_migrate.build_anchors(old, blocks, rows, [], at)}
        review._review_path(pdf).write_text(json.dumps(state), encoding="utf-8")
        moved = review._review_for(pdf, new)
        assert moved and moved["rows"] == ({"1": rows["0"]} if rows else {})
        assert moved["editor_at"] == (None if rows else 2)


def test_review_equal_length_checks_original_image_before_replacement():
    from dataclasses import replace
    from lnc.ventana.app import review_migrate

    original = convert.Block("image", 1, image=b"original")
    old = convert.Book("Libro", "", b"", [original], [])
    changed = replace(old, blocks=[replace(original, image=b"reemplazo")])
    rows, edits = {"0": ["on", "Lámina"]}, [["image", 0, "ilustracion.png"]]
    state = {"blocks": 1, "rows": rows, "edits": edits, "editor_at": 0,
             "anchors": review_migrate.build_anchors(changed, old.blocks, rows, edits, 0)}
    assert review_migrate.anchors_match(state, old)
    assert not review_migrate.anchors_match(state, replace(old, blocks=[replace(original, image=b"distinta")]))


def test_review_migrates_by_content_anchors_when_block_count_changes():
    """Si una nueva versión del analizador parte o añade bloques (cambia len(blocks)), las anclas guardadas en
    la revisión permiten recuperar títulos renombrados, tipos de fila, ediciones de texto y posición del editor."""
    import json
    from dataclasses import replace

    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    book = convert.analyze(window.pdf)
    window.show_book(book)
    ch1 = first_title(window)
    ch2 = next(i for i in window.tree.get_children() if window.is_title(i) and i != ch1)
    window.set_kind(ch1, app.OFF)
    window.tree.set(ch2, "title", "Capítulo 2: Desenlace")
    para = next(k for k, b in enumerate(window.book.blocks) if b.kind == "p" and "Ella" in convert._plain(b))
    window.apply_edits([(para, para + 1, "Ella respiró hondo antes de entrar.")], ch1)
    window.editor_at = para
    window.save_review()
    window.close()

    # Simulamos un análisis nuevo que añade dos párrafos al principio (desplaza todos los índices en +2)
    shifted = convert.analyze(TMP / "novela.pdf")
    extra = [convert.Block("p", 1, "Párrafo nuevo detectado por el analizador."),
             convert.Block("p", 1, "Otro párrafo extra.")]
    shifted = replace(shifted, blocks=extra + shifted.blocks, candidates=[c + 2 for c in shifted.candidates])

    root, window = visible_window()
    window.pdf = TMP / "novela.pdf"
    window.show_book(shifted)
    status = window.status.text()
    ch1_new = str(int(ch1) + 2)
    ch2_new = str(int(ch2) + 2)
    kind1 = window.tree.set(ch1_new, "inc")
    title2 = window.tree.set(ch2_new, "title")
    texts = [convert._plain(b) for b in window.book.blocks]
    at = window.editor_at
    window.close()
    saved = json.loads(app._review_path(TMP / "novela.pdf").read_text(encoding="utf-8"))
    assert status.startswith("Revisión anterior recuperada"), status
    assert kind1 == app.OFF and title2 == "Capítulo 2: Desenlace", (kind1, title2)
    assert "Ella respiró hondo antes de entrar." in texts, texts
    assert at is not None and texts[at] == "Ella respiró hondo antes de entrar.", (at, texts)
    assert saved["blocks"] == len(shifted.blocks), saved["blocks"]



def test_review_of_an_epub_whose_chapter_now_opens_with_its_index_name():
    """El nombre del índice va ahora delante de la cita que abre el archivo: el capítulo que la revisión renombró era la
    cita, y salían dos capítulos donde había uno."""
    from lnc.motor.faithful import reader
    from lnc.sesion.conversion import _prepare
    from tests.test_faithful_epub import minimal_faithful_epub

    src = minimal_faithful_epub(TMP / "cita-revisada.epub", "<h2>Todo llega.</h2><p>Texto.</p>",
                                nav='<li><a href="c.xhtml">Capítulo 1</a></li>')
    root, window = visible_window()
    try:
        with patch.object(reader, "_says_more", lambda *_: False):  # como lo leía la versión anterior
            before = convert.analyze(src)
        window.pdf = src
        window.show_book(before)
        window.tree.set("0", "title", "Uno")
        window.save_review()
        window.show_book(convert.analyze(src))
        rows = [(window.tree.set(i, "inc"), window.tree.set(i, "title")) for i in window.tree.get_children()
                if window.is_title(i)]
    finally:
        window.close()
    assert rows == [("Capítulo", "Uno"), ("Subtítulo", "Todo llega.")], rows
    assert [title for _, title in _prepare(src, {})[1]] == ["Uno"]


def test_review_anchors_refuse_ambiguous_short_lines_and_build_incrementally():
    """Una línea corta repetida («—¿Eh?») solo se traslada si lo de delante la distingue; si no, la migración se
    rechaza en vez de caer en su gemela. Las anclas del autoguardado se calculan solo para los cambios nuevos."""
    from lnc.ventana.app import review_migrate as rm

    def book_of(*texts):
        blocks = [convert.Block("heading", 1, "Capítulo 1")]
        blocks += [convert.Block("p", 1 + n // 4, t) for n, t in enumerate(texts)]
        return convert.Book(title="Libro", author="", cover=b"", blocks=blocks, candidates=[0])

    texts = ("Rina abrió la puerta.", "—¿Eh?", "Kai la miró sin entender nada.", "—¿Eh?")
    book = book_of(*texts)
    pristine = list(book.blocks)
    edits = [[4, 5, "—¿Eh? ¿Qué pasa?"]]
    anchors = rm.build_anchors(book, pristine, {}, edits, None)
    shifted = book_of("Línea nueva del analizador.", *texts)  # todo se desplaza un bloque
    moved = rm.migrate_by_anchors({"rows": {}, "edits": edits, "anchors": anchors}, shifted)
    assert moved and moved["edits"] == [[5, 6, "—¿Eh? ¿Qué pasa?"]], moved  # la gemela de delante dice otra cosa

    twins = book_of("Rina abrió la puerta.", "—¿Eh?", "Rina abrió la puerta.", "—¿Eh?")  # ni el contexto las separa
    first = anchors["edits"][0]
    blind = dict(anchors, edits=[dict(first, start={**first["start"], "ctx": "rina abrió la puerta."})])
    assert rm.migrate_by_anchors({"rows": {}, "edits": edits, "anchors": blind}, twins) is None

    # Caché: añadir cambios reutiliza el libro de trabajo; deshacer (lista más corta) lo rehace. Mismo resultado.
    cache, seq = {}, [[1, 2, "Rina abrió la puerta despacio."], [3, 4, "Kai la miró."], ["title", 0, "Uno"]]
    for n in range(1, len(seq) + 1):
        assert rm.build_anchors(book, pristine, {}, seq[:n], None, cache=cache) == \
            rm.build_anchors(book, pristine, {}, seq[:n], None)
    work = cache["work"]
    rm.build_anchors(book, pristine, {}, seq + [[2, 3, "—¿Ah?"]], None, cache=cache)
    assert cache["work"] is work  # solo se aplicó el cambio nuevo
    assert rm.build_anchors(book, pristine, {}, seq[:1], None, cache=cache) == \
        rm.build_anchors(book, pristine, {}, seq[:1], None)
    assert cache["work"] is not work
    # Por tandas (el autoguardado tras «Reemplazar todo»), también tras deshacer: lo mismo que de una vez
    many = [[k, k + 1, f"Línea {n} cambiada."] for n in range(40) for k in (1, 2, 3, 4)]
    for wanted in (many, many[:70]):
        turns = 1
        while rm.advance_anchors(book, pristine, wanted, cache, seconds=0):
            turns += 1
        assert turns == -(-len(wanted) // 50), turns
        assert rm.build_anchors(book, pristine, {}, wanted, None, cache=cache) == \
            rm.build_anchors(book, pristine, {}, wanted, None)
    # Una imagen bloqueada a mitad: el guardado siguiente no lleva anclas repetidas (al reabrir, se perdía la revisión)
    rm.build_anchors(book, pristine, {}, many[:10], None, cache=cache)
    edit_section, calls = convert.edit_section, []

    def blocked(*args, **kwargs):
        calls.append(args)
        if len(calls) == 3:
            raise PermissionError(13, "en uso")
        return edit_section(*args, **kwargs)
    with patch.object(convert, "edit_section", blocked), contextlib.suppress(PermissionError):
        rm.build_anchors(book, pristine, {}, many[:20], None, cache=cache)
    assert len(calls) == 3 and rm.build_anchors(book, pristine, {}, many[:20], None, cache=cache) == \
        rm.build_anchors(book, pristine, {}, many[:20], None)
    # el libro de la ventana no se toca
    assert [convert._plain(b) for b in book.blocks][1:] == list(texts)


def test_review_migration_splits_paragraphs_the_old_analysis_joined():
    """Un capítulo editado con el análisis de antes guarda como una línea dos párrafos que este análisis separa:
    al trasladar la revisión se parten (y conservan su página); una línea que el usuario cambió se queda igual."""
    from lnc.ventana.app import review_migrate as rm

    def book_of(*paras):
        blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", page, t) for page, t in paras]
        return convert.Book(title="Libro", author="", cover=b"", blocks=blocks, candidates=[0])

    old = book_of((1, "Rina abrió la puerta."), (2, "Kai no dijo nada. <i>Ella</i> tampoco."),
                  (2, "Se fueron. Sin mirar atrás."), (3, "Fin del día."))
    pristine = list(old.blocks)
    text = ("# Capítulo 1\n\nRina abrió la puerta despacio.\n\nKai no dijo nada. <i>Ella</i> tampoco."
            "\n\nSe fueron. ¡Sin mirar atrás!\n\nFin del día.")
    edits = [[0, 5, text, 1]]
    anchors = rm.build_anchors(old, pristine, {}, edits, None)
    new = book_of((1, "Rina abrió la puerta."), (2, "Kai no dijo nada."), (3, "<i>Ella</i> tampoco."),
                  (3, "Se fueron."), (3, "Sin mirar atrás."), (4, "Fin del día."))
    moved = rm.migrate_by_anchors({"rows": {}, "edits": edits, "anchors": anchors}, new)
    assert moved, moved
    lines = [line for line in moved["edits"][0][2].splitlines() if line]
    assert lines == ["# Capítulo 1", "Rina abrió la puerta despacio.", "Kai no dijo nada.", "<i>Ella</i> tampoco.",
                     "Se fueron. ¡Sin mirar atrás!", "Fin del día."], lines  # la cambiada no se parte
    s, e, txt = moved["edits"][0][:3]
    convert.edit_section(new, s, e, txt, exact=True)
    pages = {convert._plain(b): b.page for b in new.blocks}
    assert pages["Ella tampoco."] == 3 and pages["Kai no dijo nada."] == 2, pages  # los del PDF, no los de delante
    assert convert.split_joined(new, 0, len(new.blocks), "Nada que partir.") == "Nada que partir."


def test_paragraph_profile_learns_from_corrections_of_a_group():
    """«Aprende de mis correcciones»: lo que se parte o se une a mano en los libros de un grupo de traducción
    («[BtoomT]» en el nombre) mueve el umbral de párrafo de ese grupo, y su siguiente libro se analiza con él. Con
    pocas correcciones no se mueve; un libro con revisión guardada se analiza con el umbral de su revisión."""
    from lnc.ventana import app
    from lnc.util import sidefiles
    old = sidefiles.SETTINGS
    sidefiles.SETTINGS = TMP / f"perfil-{time_ns()}" / "ajustes.json"
    try:
        blocks = lambda: [convert.Block("p", 1, f"Frase {n} acaba aqui. Otra frase {n} sigue.",
                                        lines=((1, 0, 0, 100, 10, 20), (1, 0, 10, 100, 20, 18)),
                                        joins=((3 if n < 6 else 0, ("cabía",)),), why=(8, ("sangría",)))
                          for n in range(8)]
        # el usuario parte en dos los ocho párrafos por su segunda línea: cada unión del motor es un corte perdido
        assert convert.learned_threshold([(3, True)] * 4) == convert.PARAGRAPH_SCORE  # pocas: no se mueve
        old_blocks = blocks()
        new_blocks = []
        for b in old_blocks:
            text = convert._plain(b)
            first, second = text.split(" Otra ")
            new_blocks += [convert.Block("p", 1, first), convert.Block("p", 1, "Otra " + second)]
        samples = convert.edit_samples(old_blocks, new_blocks)
        assert sorted(samples) == sorted([(8, True)] * 8 + [(3, True)] * 6 + [(0, True)] * 2), samples
        pdf = TMP / "Libro - Volumen 02 [BtoomT].pdf"
        assert app._group(pdf) == "BtoomT" and app._group(TMP / "Libro.pdf") == ""
        group, threshold, fixes = app._learn(pdf, samples + [(2, False)] * 3 + [(-2, False)] * 20)
        assert (group, fixes) == ("BtoomT", 2), (group, fixes)  # las de 0 puntos partidas: el umbral no las salva
        assert threshold == convert.PARAGRAPH_SCORE, threshold
        group, threshold, fixes = app._learn(pdf, [(2, True)] * 6 + [(1, False)] * 10 + [(8, True)] * 5)
        assert threshold == 2 and app._threshold(TMP / "Libro - Volumen 03 [BtoomT].pdf") == 2, threshold
        assert app._threshold(TMP / "Otro [Ajeno].pdf") == convert.PARAGRAPH_SCORE
        assert app._threshold(pdf, {"threshold": 3}) == 3 and app._threshold(pdf, {}) == convert.PARAGRAPH_SCORE
        # «Lo aprendido de tus correcciones»: se ve y se apaga desde la ventana
        root, window = visible_window(sidefiles.SETTINGS)
        try:
            from PySide6.QtWidgets import QPushButton, QTreeWidget
            from lnc.ventana import learning
            learning.show(window)
            listing = window.learning_window.findChild(QTreeWidget)
            press = {b.text(): b for b in window.learning_window.findChildren(QPushButton)}
            assert [listing.topLevelItem(0).text(n) for n in range(4)] == [
                "BtoomT", "1", "6", "Parte más los párrafos"], [listing.topLevelItem(0).text(n) for n in range(4)]
            press["Desactivar"].click()
            assert app._threshold(TMP / "Libro - Volumen 03 [BtoomT].pdf") == convert.PARAGRAPH_SCORE
            assert listing.topLevelItem(0).text(3).startswith("Desactivado") and press["Desactivar"].text() == "Volver a usar"
            press["Olvidar"].click()
            assert listing.topLevelItem(0).text(1) == "0" and press["Recuperar lo olvidado"].isEnabled()
        finally:
            window.close()
    finally:
        sidefiles.SETTINGS = old


def test_review_summary_tells_what_each_reviewed_book_gets_with_this_version():
    """«Libros revisados con esta versión…»: cada libro con revisión, analizado de nuevo sin escribir nada, dice si
    sus párrafos siguen igual, cuántos cambios se aplican y si su revisión ya no encaja."""
    from lnc.ventana import app
    from lnc.util import sidefiles

    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"), (72, 140, "La espada brillaba.", 11, "cour"),
                      (72, 168, "Otro parrafo del capitulo.", 11, "cour")])
    good, stale, bare = (TMP / f"{name}-{time_ns()}.pdf" for name in ("resumen", "resumen-viejo", "resumen-sin"))
    for pdf in (good, stale, bare):
        doc.save(pdf)
    book = convert.analyze(good)
    para = next(k for k, b in enumerate(book.blocks) if b.html == "Otro parrafo del capitulo.")
    review = lambda pdf, blocks: {"pdf": app._fingerprint(pdf), "blocks": blocks, "rows": {},
                                  "edits": [[para, para + 1, "Otro parrafo, corregido."]]}
    sidefiles.write_json(app._review_path(good), review(good, len(book.blocks)))
    sidefiles.write_json(app._review_path(stale), review(stale, len(book.blocks) + 5))
    before = app._review_path(good).read_text(encoding="utf-8")
    seen = []  # el proceso de trabajo da progress(hechos, total)
    rows = dict(app._review_summary([str(good), str(stale), str(bare)], lambda done, total: seen.append(total)))
    assert seen and set(seen) == {3}, seen
    assert rows == {good.stem: "mismos párrafos que antes · 1 de 1 cambios aplicados",
                    stale.stem: "su revisión ya no encaja: al abrirlo se aparta en .bak y se conservan título, "
                                "serie y portada"}, rows
    assert app._review_path(good).read_text(encoding="utf-8") == before  # no escribe nada



def _migrate_text_edit(old, new, edit):
    from lnc.ventana.app import review, review_migrate

    state = {"blocks": len(old.blocks), "rows": {}, "edits": [edit],
             "anchors": review_migrate.build_anchors(old, old.blocks, {}, [edit], None)}
    moved = review._match_review(state, new)
    assert moved and review_migrate.anchors_match(moved, new), moved
    assert review._replay(new, moved) == moved["edits"]
    return moved["edits"][0]


def test_regression_review_single_edit_keeps_new_heading():
    B = convert.Block
    old = convert.Book("Libro", "", b"", [B("p", 1, t) for t in "ABCD"], [])
    new = convert.Book("Libro", "", b"", [*old.blocks[:2], B("heading", 1, "Capitulo 2"), old.blocks[2]], [2])
    edit = _migrate_text_edit(old, new, [1, 2, "Corrección"])
    assert edit == [1, 2, "Corrección"]
    assert [b.html for b in new.blocks] == ["A", "Corrección", "Capitulo 2", "C"]
    assert new.candidates == [2]


def test_regression_review_remaps_embedded_image_and_break():
    B = convert.Block
    for kind in ("image", "break"):
        blocks = [B("heading", 1, "Uno"), B("p", 1, "Frase."), B(kind, 1, image=b"abc"),
                  B("p", 1, "Ultima."), B("heading", 1, "Dos"), B("p", 1, "Fin.")]
        old = convert.Book("Libro", "", b"", blocks, [0, 4])
        new = convert.Book("Libro", "", b"", [B("p", 1, "Intro."), *blocks[:-1]], [1, 5])
        text = convert.section_text(old, 0, 4).replace("Frase.", "Corregida.")
        edit = _migrate_text_edit(old, new, [0, 4, text])
        assert edit == [1, 5, text.replace(" 2]", " 3]")]
        assert [(b.kind, b.html) for b in new.blocks] == [
            ("p", "Intro."), ("heading", "Uno"), ("p", "Corregida."), (kind, ""),
            ("p", "Ultima."), ("heading", "Dos")]
        assert new.blocks[3].image == b"abc"


def test_regression_review_content_precedes_coincidental_dropped_count():
    B = convert.Block
    blocks = [B("image", 2, image=b"abc"), *[B("p", 2, t) for t in "ABC"]]
    old = convert.Book("Libro", "", b"", blocks, [])
    new = convert.Book("Libro", "", b"", blocks[:3], [], dropped_titles=[(0, B("heading", 2, "Insert"))])
    edit = _migrate_text_edit(old, new, [2, 3, "Cambio B"])
    assert edit == [2, 3, "Cambio B"]
    assert [b.html for b in new.blocks] == ["", "A", "Cambio B"]


def test_regression_review_index_limits_scoring_to_exact_hits():
    from unittest.mock import patch
    from lnc.ventana.app import review_migrate as rm

    blocks = [convert.Block("heading", i + 1, f"Título {i}") for i in range(100)]
    book = convert.Book("Libro", "", b"", blocks, list(range(100)))
    rows = {str(i): ["on", b.html] for i, b in enumerate(blocks)}
    state = {"rows": rows, "anchors": rm.build_anchors(book, blocks, rows, [], None)}
    with patch.object(rm, "_score", wraps=rm._score) as score:
        assert rm.migrate_by_anchors(state, book)["rows"] == rows
        assert score.call_count == len(rows)


def test_regression_review_master_anchors_without_objects_match_unchanged_book():
    import json
    from dataclasses import replace
    from lnc.ventana.app import review, review_migrate as rm

    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Rina abrió la puerta."), B("p", 1, "—¿Eh?"),
        B("p", 1, "Rina abrió la puerta."), B("p", 1, "—¿Eh?"),
        B("break", 1, "* * *"), B("p", 1, "Final."),
    ]
    book = convert.Book("Libro", "", b"", blocks, [0])
    e1 = [2, 3, "—¿Eh? ¡No!", 1]
    e2 = [0, 7, "# Capítulo 1\n\nRina abrió la puerta.\n\n—¿Eh? ¡No!\n\nRina abrió la puerta.\n\n—¿Eh?\n\n[Separador 5]\n\nFinal corregido.", 1]
    edited = replace(book, blocks=list(book.blocks))
    convert.edit_section(edited, *e1[:3], exact=True)
    convert.edit_section(edited, *e2[:3], exact=True)
    rows = {"0": ["on", "Capítulo 1"]}
    anchors = json.loads(json.dumps(rm.build_anchors(edited, book.blocks, rows, [e1, e2], 0)))
    del anchors["edits"][1]["objects"]  # formato guardado en master (sin clave "objects")
    state = {"blocks": len(book.blocks), "rows": rows, "edits": [e1, e2], "editor_at": 0, "anchors": anchors}
    assert rm.anchors_match(state, book)
    assert review._match_review(state, book) is state


def test_regression_review_chapter_with_subtitle_migrates_when_paragraph_splits():
    from dataclasses import replace
    from lnc.ventana.app import review, review_migrate as rm

    B = convert.Block
    old = convert.Book("Libro", "", b"", [
        B("heading", 1, "Capítulo 1: Alba"),
        B("p", 1, "Primera frase. Segunda frase."),
        B("heading", 1, "Parte 1"),
        B("p", 1, "Tercera frase."),
        B("heading", 2, "Capítulo 2: Noche"),
        B("p", 2, "Cuarta frase."),
    ], [0, 4])
    sec = convert.section_text(old, 0, 4).replace("Tercera frase.", "Tercera frase editada.")
    edit = [0, 4, sec, 1]
    edited = replace(old, blocks=list(old.blocks))
    convert.edit_section(edited, *edit[:3], exact=True)
    rows = {"0": ["on", "Capítulo 1: Alba"], "2": ["sub", "Parte 1"], "4": ["on", "Capítulo 2: Noche"]}
    state = {"blocks": len(old.blocks), "rows": rows, "edits": [edit], "editor_at": 0,
             "anchors": rm.build_anchors(edited, old.blocks, rows, [edit], 0)}
    new = convert.Book("Libro", "", b"", [
        B("heading", 1, "Capítulo 1: Alba"),
        B("p", 1, "Primera frase."),
        B("p", 1, "Segunda frase."),
        B("heading", 1, "Parte 1"),
        B("p", 1, "Tercera frase."),
        B("heading", 2, "Capítulo 2: Noche"),
        B("p", 2, "Cuarta frase."),
    ], [0, 5])
    moved = review._match_review(state, new)
    assert moved and moved["edits"][0][:2] == [0, 5], moved
    applied = replace(new, blocks=[replace(b) for b in new.blocks])
    assert review._replay(applied, moved) == moved["edits"]
    assert [convert._plain(b) for b in applied.blocks] == [
        "Capítulo 1: Alba", "Primera frase.", "Segunda frase.", "Parte 1",
        "Tercera frase editada.", "Capítulo 2: Noche", "Cuarta frase.",
    ]


def test_review_migration_keeps_new_prose_before_the_next_chapter():
    from dataclasses import replace
    from lnc.sesion import migrate, review

    old = convert.Book("Libro", "", b"", [
        convert.Block("heading", 1, "Capítulo 1: Alba"),
        convert.Block("p", 1, "La viajera guardó la espada en su cinturón."),
        convert.Block("heading", 2, "Capítulo 2: Noche"),
    ], [0, 2])
    edit = [0, 2, convert.section_text(old, 0, 2).replace("espada", "daga"), 1]
    rows = {"0": ["Capítulo", "Alba"], "2": ["Capítulo", "Noche"]}
    state = {"blocks": 3, "edits": [edit], "rows": rows,
             "anchors": migrate.build_anchors(old, old.blocks, rows, [edit], None)}
    extra = convert.Block("p", 1, "A lo lejos se oían las campanas de la ciudad.")
    anchor = state["anchors"]["edits"][0]
    for signature in (anchor.get("prose_hash"), None):
        if signature is None:
            anchor.pop("prose_hash", None)
        new = replace(old, blocks=[*old.blocks[:2], extra, old.blocks[2]], candidates=[0, 3])
        moved = review._match_review(state, new)
        if moved:
            review._replay(new, moved)
        assert extra.html in [convert._plain(b) for b in new.blocks]


def test_regression_review_long_split_paragraph_and_renamed_next_chapter_do_not_duplicate():
    from dataclasses import replace
    from lnc.ventana.app import review, review_migrate as rm

    B = convert.Block
    p1 = "La viajera recorrió lentamente el sendero antiguo cubierto de hojas secas mientras el viento frío descendía desde las montañas del norte."
    p2 = "Al llegar al puente de piedra, vio una luz cálida brillando en la ventana de la posada y sintió un profundo alivio."
    old = convert.Book("Libro", "", b"", [B("heading", 1, "Cap 1"), B("p", 1, p1 + " " + p2), B("p", 1, "Fin.")], [0])
    fixed = (p1 + " " + p2).replace("frío", "helado")
    edit = [1, 2, fixed, 1]
    edited = replace(old, blocks=list(old.blocks))
    convert.edit_section(edited, *edit[:3], exact=True)
    state = {"blocks": 3, "rows": {"0": ["on", "Cap 1"]}, "edits": [edit], "editor_at": 1,
             "anchors": rm.build_anchors(edited, old.blocks, {"0": ["on", "Cap 1"]}, [edit], 1)}
    new = convert.Book("Libro", "", b"", [B("heading", 1, "Cap 1"), B("p", 1, p1), B("p", 1, p2), B("p", 1, "Fin.")], [0])
    moved = review._match_review(state, new)
    assert moved and moved["edits"][0][:2] == [1, 3], moved
    applied = replace(new, blocks=[replace(b) for b in new.blocks])
    review._replay(applied, moved)
    joined_text = " ".join(convert._plain(b) for b in applied.blocks if b.kind == "p")
    assert joined_text.count("puente de piedra") == 1, joined_text

    # Revisión de una versión sin huella del párrafo, y el primer trozo ya agota los 160 caracteres del ancla
    start = p1 + " Nadie más se atrevía a cruzarlo de noche."
    assert len(start) > 160
    whole = B("p", 1, start + " " + p2)
    old_long = replace(old, blocks=[old.blocks[0], whole, old.blocks[2]])
    fixed_long = (start + " " + p2).replace("frío", "helado")
    [anchor] = rm.build_anchors(old_long, old_long.blocks, {}, [[1, 2, fixed_long]], None)["edits"]
    anchor.pop("paragraph_hash")
    parted = replace(new, blocks=[new.blocks[0], B("p", 1, start), B("p", 1, p2), new.blocks[3]])
    moved_long = rm.migrate_by_anchors({"rows": {}, "edits": [[1, 2, fixed_long]],
                                        "anchors": {"rows": {}, "edits": [anchor], "editor_at": None}}, parted)
    review._replay(parted, moved_long)
    assert [convert._plain(b) for b in parted.blocks] == ["Cap 1", fixed_long, "Fin."], parted.blocks

    # H4: capítulo con subtítulo cuando cambia el título del capítulo siguiente (<30 caracteres)
    old2 = convert.Book("Libro", "", b"", [
        B("heading", 1, "Capítulo 1: Alba"),
        B("p", 1, "Párrafo uno del capítulo uno."),
        B("heading", 1, "Parte 1"),
        B("p", 1, "Párrafo dos del capítulo uno."),
        B("heading", 2, "Capítulo 2"),
        B("p", 2, "Párrafo del capítulo dos."),
    ], [0, 4])
    sec2 = convert.section_text(old2, 0, 4).replace("uno del", "primero del")
    edit2 = [0, 4, sec2, 1]
    edited2 = replace(old2, blocks=list(old2.blocks))
    convert.edit_section(edited2, *edit2[:3], exact=True)
    rows2 = {"0": ["on", "Capítulo 1: Alba"], "2": ["sub", "Parte 1"], "4": ["on", "Capítulo 2"]}
    state2 = {"blocks": 6, "rows": rows2, "edits": [edit2], "editor_at": 0,
              "anchors": rm.build_anchors(edited2, old2.blocks, rows2, [edit2], 0)}
    new2 = convert.Book("Libro", "", b"", [
        B("heading", 1, "Capítulo 1: Alba"),
        B("p", 1, "Párrafo uno del capítulo uno."),
        B("heading", 1, "Parte 1"),
        B("p", 1, "Párrafo dos del capítulo uno."),
        B("heading", 2, "Capítulo 2: El bosque"),
        B("p", 2, "Párrafo del capítulo dos."),
        B("p", 2, "Extra."),
    ], [0, 4])
    moved2 = review._match_review(state2, new2)
    assert moved2 and moved2["edits"][0][:2] == [0, 4], moved2
    applied2 = replace(new2, blocks=[replace(b) for b in new2.blocks])
    review._replay(applied2, moved2)
    assert [convert._plain(b) for b in applied2.blocks if b.kind == "heading"] == [
        "Capítulo 1: Alba", "Parte 1", "Capítulo 2: El bosque",
    ]


def test_regression_review_replaced_image_row_align_and_repeated_breaks():
    from dataclasses import replace
    from lnc.ventana.app import review, review_migrate as rm

    B = convert.Block
    img_orig = B("image", 1, image=b"ORIGINAL_PDF_BYTES")
    img_repl = replace(img_orig, image=b"USER_REPLACED_PNG_BYTES")
    old = convert.Book("Libro", "", b"", [B("heading", 1, "Cap 1"), img_orig, B("p", 1, "Texto.")], [0])
    edited = replace(old, blocks=[old.blocks[0], img_repl, old.blocks[2]])
    edits = [["image", 1, "reemplazo.png"]]
    rows = {"0": ["on", "Cap 1"], "1": ["img", "Ilustración 1"]}
    state = {"blocks": 3, "rows": rows, "edits": edits, "editor_at": 1,
             "anchors": rm.build_anchors(edited, old.blocks, rows, edits, 1)}
    new = convert.Book("Libro", "", b"", [B("p", 1, "Intro."), *old.blocks], [1])
    moved = review._match_review(state, new)
    assert moved and moved["rows"] == {"1": rows["0"], "2": rows["1"]} and moved["editor_at"] == 2, moved

    # Imagen reemplazada + alineada en el mismo libro sin cambios
    edits_al = [["image", 1, "r.png"], [0, 3, "# Cap 1\n\n<izquierda>[Ilustración 1]\n\nTexto.", 1]]
    edited_al = replace(old, blocks=[old.blocks[0], img_repl, old.blocks[2]])
    convert.edit_section(edited_al, *edits_al[1][:3], exact=True)
    state_al = {"blocks": 3, "rows": rows, "edits": edits_al, "editor_at": 1,
                "anchors": rm.build_anchors(edited_al, old.blocks, rows, edits_al, 1)}
    assert rm.anchors_match(state_al, old)
    assert review._match_review(state_al, old) is state_al

    # H10: dos separadores idénticos en la misma página sin contexto textual distinto
    old_brk = convert.Book("Libro", "", b"", [
        B("heading", 1, "Capítulo 1"),
        B("image", 1, image=b"IMG1"), B("break", 1, "* * *"),
        B("image", 1, image=b"IMG2"), B("break", 1, "* * *"),
        B("p", 1, "Texto final."), B("heading", 2, "Capítulo 2"),
    ], [0, 6])
    sec_brk = convert.section_text(old_brk, 0, 6).replace("Texto final.", "Texto final corregido.")
    edit_brk = [0, 6, sec_brk, 1]
    edited_brk = replace(old_brk, blocks=list(old_brk.blocks))
    convert.edit_section(edited_brk, *edit_brk[:3], exact=True)
    rows_brk = {"0": ["on", "Capítulo 1"], "6": ["on", "Capítulo 2"]}
    state_brk = {"blocks": len(old_brk.blocks), "rows": rows_brk, "edits": [edit_brk], "editor_at": 0,
                 "anchors": rm.build_anchors(edited_brk, old_brk.blocks, rows_brk, [edit_brk], 0)}
    new_brk = convert.Book("Libro", "", b"", [B("p", 1, "Intro."), *old_brk.blocks], [1, 7])
    moved_brk = review._match_review(state_brk, new_brk)
    assert moved_brk and moved_brk["edits"][0][:2] == [1, 7], moved_brk
    assert "[Separador 3]" in moved_brk["edits"][0][2] and "[Separador 5]" in moved_brk["edits"][0][2], moved_brk


def test_structure_review_rejects_new_objects_in_equal_span():
    from lnc.ventana.app import review, review_migrate as rm

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Texto."), B("p", 1, "Capítulo 2"),
              B("p", 1, "Fin."), B("heading", 2, "Capítulo 3")]
    old = convert.Book("Libro", "", b"", blocks, [0, 4])
    edit = [0, 4, convert.section_text(old, 0, 4).replace("Texto.", "Corregido."), 1]
    anchors = rm.build_anchors(old, blocks, {}, [edit], None)
    state = {"blocks": 5, "rows": {}, "edits": [edit], "anchors": anchors}
    for legacy in (False, True):
        if legacy:
            anchors["edits"][0].pop("objects", None)
        assert review._match_review(state, old) is state
        for obj in (B("heading", 1, "Capítulo 2"), B("image", 1, image=JPEG), B("break", 1, "* * *")):
            new = convert.Book("Libro", "", b"", [*blocks[:2], obj, *blocks[3:]], [0, 4])
            assert review._match_review(state, new) is None, obj.kind


def test_structure_review_long_first_fragment():
    B = convert.Block
    first, tail = ("La viajera miró el camino. " * 7).strip(), "Entró en el pueblo."
    for extra in ([], [B("p", 1, "Fin.")]):
        old = convert.Book("Libro", "", b"", [B("p", 1, first + " " + tail), *extra], [])
        new = convert.Book("Libro", "", b"", [B("p", 1, first), B("p", 1, tail), *extra], [])
        fixed = old.blocks[0].html.replace("viajera", "niña", 1)
        assert _migrate_text_edit(old, new, [0, 1, fixed, 1])[:2] == [0, 2]
        assert " ".join(b.html for b in new.blocks).count(tail) == 1
        new = convert.Book("Libro", "", b"", [old.blocks[0], B("p", 1, "Nueva frase."), *extra], [])
        assert _migrate_text_edit(old, new, [0, 1, fixed, 1])[:2] == [0, 1]
        new = convert.Book("Libro", "", b"", [B("p", 1, first), B("p", 1, tail), *extra], [])
        changed_tail = fixed.replace("pueblo", "bosque")
        assert _migrate_text_edit(old, new, [0, 1, changed_tail, 1])[:2] == [0, 2]
        assert not any("pueblo" in b.html for b in new.blocks)
        new = convert.Book("Libro", "", b"", [old.blocks[0], B("p", 1, tail), *extra], [])
        assert _migrate_text_edit(old, new, [0, 1, fixed, 1])[:2] == [0, 1]

    # Sin huella completa, la revisión de master conserva el sufijo y el ancla del vecino.
    from lnc.ventana.app import review, review_migrate as rm

    anchors = rm.build_anchors(old, old.blocks, {}, [[0, 1, fixed, 1]], None)
    anchors["edits"][0].pop("objects", None)
    anchors["edits"][0].pop("paragraph_hash", None)
    state = {"blocks": len(old.blocks), "rows": {}, "edits": [[0, 1, fixed, 1]], "anchors": anchors}
    new = convert.Book("Libro", "", b"", [B("p", 1, first), B("p", 1, tail), *extra], [])
    assert review._match_review(state, old) is state
    assert review._match_review(state, new)["edits"][0][:2] == [0, 2]


def test_structure_review_short_fragments():
    B = convert.Block
    h, end = B("heading", 1, "Inicio"), B("p", 1, "Fin.")
    old = convert.Book("Libro", "", b"", [h, B("p", 1, "Llegaron a casa. Salieron otra vez."), end], [0])
    new = convert.Book("Libro", "", b"", [h, B("p", 1, "Llegaron a casa."), B("p", 1, "Salieron otra vez."), end], [0])
    assert _migrate_text_edit(old, new, [1, 2, "Llegaron a casa. Salieron de nuevo.", 1])[:2] == [1, 3]


def test_structure_review_image_cover_follows_row():
    from lnc.ventana.app import review, review_migrate as rm
    from lnc.ventana.rows import IMG, ON

    B = convert.Block
    blocks = [B("heading", 1, "Inicio"), B("image", 1, image=JPEG), B("p", 1, "Fin.")]
    old = convert.Book("Libro", "", b"", blocks, [0])
    rows = {"0": [ON, "Inicio"], "1": [IMG, "Portada"]}
    state = {"blocks": 3, "rows": rows, "cover": ["image", 1],
             "anchors": rm.build_anchors(old, blocks, rows, [], None)}
    new = convert.Book("Libro", "", b"", [B("p", 1, "Antes."), *blocks], [1])
    assert review._match_review(state, new)["cover"] == ["image", convert.image_key(JPEG)]
    new.blocks.pop(2)
    assert not review._match_review(state, new).get("cover")


def test_structure_review_new_rows_window_and_batch():
    from copy import deepcopy
    from unittest.mock import patch
    from lnc.ventana.app import conversion, review, review_migrate as rm
    from lnc.ventana.rows import CUT, DROPPED, IMG, ON, OFF, plan

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "A."), B("heading", 2, "Capítulo 3"), B("p", 2, "Fin.")]
    old = convert.Book("Libro", "", b"", blocks, [0, 2])
    rows = {"0": [ON, "Inicio"], "2": [OFF, "Último"]}
    saved = {"blocks": 4, "rows": rows, "anchors": rm.build_anchors(old, blocks, rows, [], None)}
    new = convert.Book("Libro", "", JPEG, [*blocks[:2], B("heading", 1, "Capítulo 2"), *blocks[2:],
                       B("image", 3, image=JPEG), B("heading", 4, "Redes"), B("p", 4, "https://example.org/"),
                       B("image", 4, image=JPEG)], [0, 2, 3, 6])
    moved = review._match_review(saved, new)
    moved["rows"]["5"] = [IMG, "Conservar"]
    expected = [(0, "Inicio"), (2, "Capítulo 2")]
    root, window = visible_window()
    try:
        window.show_book(deepcopy(new))
        assert window.load_review(moved)
        assert plan(window.book, window.rows())[:2] == (expected, [6])
        assert window.tree.set("3", "inc") == OFF
        assert [window.tree.set(str(k), "inc") for k in (5, 6, 8)] == [IMG, CUT, DROPPED]
    finally:
        window.close()
    with patch.object(convert, "analyze", return_value=new), patch.object(conversion, "_fit_review"), \
            patch.object(conversion, "_review_for", return_value=moved):
        book, chapters, removed, _ = conversion._prepare(TMP / "nuevas.pdf", {})
        assert (chapters, removed) == (expected, [6])
        assert book.blocks[5].keep and not book.blocks[8].keep


def test_structure_version_reanchors_before_preview_and_restore():
    from unittest.mock import patch
    from lnc.ventana import versions
    from lnc.ventana.app import review, review_migrate as rm

    root, window = versioned_window()
    try:
        def book(letters):
            return convert.Book("Libro", "", b"", [convert.Block("p", 1, t) for t in letters], [])

        old = book("ABC")
        window.show_book(book("XAB"))
        edit = [1, 2, "Corregido."]
        state = {"pdf": review._fingerprint(window.pdf), "blocks": 3, "rows": {}, "edits": [edit],
                 "anchors": rm.build_anchors(old, old.blocks, {}, [edit], None)}
        expected = ["X", "A", "Corregido."]
        assert [b.html for b in window.version_blocks(state)] == expected
        with patch.object(versions, "load", return_value=([{"name": "Guardada", "state": state}], None)):
            assert window.restore_version(0)
        assert [b.html for b in window.book.blocks] == expected
        window.show_book(book("XYZ"))
        assert not window.restorable(state) and window.version_blocks(state) is None
    finally:
        window.close()


def test_reopening_same_pdf_reuses_saved_analysis():
    """Reabrir el mismo PDF no lo analiza otra vez (registro.log: 11 s de media); sí si cambia el PDF o si lo
    guardado no se puede leer."""
    from unittest.mock import patch
    from lnc.util import sidefiles
    from lnc.ventana.app import conversion
    from tests.helpers import make_novel

    pdf = TMP / "cache-analisis.pdf"
    pdf.write_bytes(make_novel().read_bytes())
    calls, real = [], convert.analyze

    def counted(*args, **kwargs):
        calls.append(args[0])
        return real(*args, **kwargs)

    with patch.object(sidefiles, "data_dir", return_value=TMP / "datos-cache"), \
            patch.object(convert, "analyze", counted):
        first = conversion._analyze(str(pdf))[0]
        again = conversion._analyze(str(pdf))[0]
        assert len(calls) == 1, calls
        assert [b.html for b in again.blocks] == [b.html for b in first.blocks]
        assert again.candidates == first.candidates and again is not first
        [saved] = (TMP / "datos-cache" / "analisis").glob("*.pickle")
        saved.write_bytes(b"roto")
        conversion._analyze(str(pdf))
        assert len(calls) == 2, calls
        saved.write_bytes(pickle.dumps(re.compile("ajeno")))  # otra clase que el libro: no se carga, se analiza
        conversion._analyze(str(pdf))
        assert len(calls) == 3, calls
        doc = pymupdf.open(pdf)
        add_page(doc, 9, [(72, 100, "Página nueva con texto", 11, "helv")])
        data = doc.tobytes()
        doc.close()
        pdf.write_bytes(data)
        assert len(conversion._analyze(str(pdf))[0].blocks) > len(first.blocks)
        assert len(calls) == 4, calls


def test_window_versions_open_keeps_the_ones_added_meanwhile():
    """Con «Versiones» abierta, generar el EPUB o traducir añaden otra; renombrar o borrar reescribía el archivo con la
    lista de antes y se perdía «Antes de traducir», la copia de seguridad."""
    from unittest.mock import patch
    from lnc.ventana import versions

    root, window = versioned_window()
    try:
        window.add_version("Primera")
        window.versions()
        parts = window.versions_window.parts
        window.publisher_var.set("Grupo Z")
        window.add_version("Antes de traducir", auto=True)
        with patch("lnc.qt.qtk.ask_line", return_value="Primera (buena)"):
            parts["rename"].click()
        renamed = [v["name"] for v in versions.load(window.pdf)[0]]
        window.publisher_var.set("Grupo X")
        window.add_version("EPUB generado", auto=True)
        parts["table"].selection_set("0")
        with patch("lnc.ventana.versions.messagebox.askyesno", return_value=True):
            parts["delete"].click()
        left = [v["name"] for v in versions.load(window.pdf)[0]]
    finally:
        window.close()
    assert renamed == ["Primera (buena)", "Antes de traducir"], renamed
    assert left == ["Antes de traducir", "EPUB generado"], left


def test_window_cover_follows_its_illustration():
    """La portada elegida entre las láminas es esa imagen, no su sitio: con un párrafo de más delante, al reabrir el
    libro salía otra o ninguna. Quitada la lámina del texto, sigue de portada. Una que ya no existe se avisa."""
    from lnc.sesion import conversion
    from lnc.ventana import app

    plates = [jpeg(60, 90), jpeg(90, 60)]
    blocks = [convert.Block("heading", 1, "Capítulo 1"), convert.Block("p", 1, "Uno."), convert.Block("p", 1, "Dos."),
              convert.Block("image", 2, image=plates[0]), convert.Block("image", 3, image=plates[1])]
    root, window = visible_window()
    book = lambda: convert.Book("Libro", "", b"", list(blocks), [0])

    def reopened(pdf, text):
        """La portada de la ventana y la del lote tras cambiar el capítulo por text, elegida la última lámina."""
        window.pdf = pdf
        window.show_book(book())
        window.set_cover(("image", 4))
        window.apply_edits([[0, 5, text]], "0")
        shown = window.cover_label.text()
        window.save_review()
        window.show_book(book())
        with patch.object(conversion.convert, "analyze", return_value=book()):
            batch, *_ = app._prepare(window.pdf, {})
        return shown, window.cover_label.text(), window.book.cover == plates[1], batch.cover == plates[1]

    try:
        longer = reopened(make_novel(), "# Capítulo 1\n\nUno.\n\nOtro.\n\nDos.\n\n[Ilustración 3]\n\n[Ilustración 4]")
        shorter = reopened(make_covers(), "# Capítulo 1\n\n[Ilustración 3]")
        rows = window.tree.get_children()
        window.cover_choice = ["image", "0123456789abcdef"]
        window.save_review()
        window.show_book(book())
        lost = window.status.text()
        outside = TMP / "portada de fuera.jpg"  # en un USB que hoy no está: al volver, la elección sigue
        outside.write_bytes(plates[0])
        window.set_cover(("file", str(outside)))
        outside.rename(aside := outside.with_suffix(".aparte"))
        for _ in range(2):
            window.save_review()
            window.show_book(book())
        aside.rename(outside)
        window.save_review()
        window.show_book(book())
        back = window.cover_label.text(), window.book.cover == plates[0]
    finally:
        window.close()
    assert back == ("Portada: portada de fuera.jpg", True), back
    label = "Portada: ilustración de la página 3"
    assert longer == shorter == (label, label, True, True), (longer, shorter)
    assert rows and "No se encontró la portada elegida" in lost, (rows, lost)
