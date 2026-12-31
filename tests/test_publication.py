from pathlib import Path
import json
import zipfile
from unittest.mock import patch

import pymupdf

from lnc.motor import fidelity, convert, publication as engine
from lnc.sesion import projects
from lnc.util import sidefiles

TMP = None


def _pdf(name, pages, picture=None, font="helv"):
    """Un PDF con el texto de cada página; None es una hoja vacía. picture: {página: caja} de una misma imagen."""
    path = Path(TMP) / name
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
    pix.clear_with(90)
    with pymupdf.open() as doc:
        for n, text in enumerate(pages):
            page = doc.new_page(width=300, height=400)
            if text:
                page.insert_textbox((30, 60, 270, 340), text, fontname=font)
            if picture and n in picture:
                page.insert_image(picture[n], pixmap=pix)
        doc.save(path)
    return path


PROSE = [f"Página {name}. La viajera número {name} cruzó el puente {name} con una lámpara {name} y nadie {name} la vio."
         for name in ("uno", "dos", "tres", "cuatro", "cinco", "seis")]


def test_fidelity_pairs_pages_by_content():
    old = _pdf("fiel.pdf", PROSE)
    same = fidelity.audit(old, old)
    assert [p.level for p in same.pages] == ["Igual"] * 6 and same.text_score == 100
    # una página intercalada, una hoja vacía y la portada quitada no marcan las demás
    found = fidelity.audit(old, _pdf("intercalada.pdf", [*PROSE[1:3], "Publicidad ajena al libro.", None, *PROSE[3:]]))
    assert [(p.left, p.right, p.status) for p in found.pages if p.status != "same"] == [
        (1, None, "missing"), (None, 3, "added"), (None, 4, "blank-added")]
    assert [p.right for p in found.pages if p.left and p.right] == [1, 2, 5, 6, 7]
    # el texto que solo cambia de página no es una pérdida; la palabra ausente sí, y se dice dónde
    halves = [s for text in PROSE for s in (text[:50].rsplit(" ", 1)[0], text[len(text[:50].rsplit(" ", 1)[0]):])]
    assert not fidelity.audit(old, _pdf("repaginada.pdf", halves)).missing
    lost = fidelity.audit(old, _pdf("ausente.pdf", [*PROSE[:3], PROSE[3].replace("lámpara ", ""), *PROSE[4:]]))
    assert lost.missing == [(4, "lámpara")] and fidelity.by_severity(lost.pages)[0].left == 4
    assert [p.level for p in lost.pages if p.left != 4] == ["Igual"] * 5


def test_fidelity_layout_changes_are_not_losses():
    box = pymupdf.Rect(100, 200, 180, 280)
    old = _pdf("lamina.pdf", PROSE[:2], {1: box})
    moved = fidelity.audit(old, _pdf("lamina2.pdf", PROSE[:2], {1: box + (30, 0, 30, 0)}))
    assert not moved.missing and any("Imagen movida" in f for f in moved.pages[1].facts) and moved.pages[0].level == "Igual"
    font = fidelity.audit(old, _pdf("letra.pdf", PROSE[:2], {1: box}, "tiro")).pages[0]
    assert font.level == "Revisar" and any(f.startswith("Fuentes") for f in font.facts)
    turned = Path(TMP) / "girada.pdf"
    with pymupdf.open(old) as doc:  # la misma mancha, bajada 12 puntos, y una hoja girada
        doc[0].set_cropbox(pymupdf.Rect(0, 0, 300, 388))
        doc[1].set_rotation(90)
        doc.save(turned)
    page, other = fidelity.audit(old, turned).pages
    assert any("Hoja" in f for f in page.facts) and any("Rotación" in f for f in other.facts)
    # un escaneo no tiene texto: se empareja por la imagen y no se afirma nada de sus palabras
    scan = Path(TMP) / "escaneo.pdf"
    with pymupdf.open(_pdf("fuente.pdf", PROSE)) as doc, pymupdf.open() as out:
        for n in (0, 1, 3, 4):
            out.new_page(width=300, height=400).insert_image((0, 0, 300, 400), pixmap=doc[n].get_pixmap(dpi=120))
        out.save(scan)
    found = fidelity.audit(old, scan)
    assert found.text_score is None and not found.missing and found.pairs


def _small_book():
    words = "uno dos tres cuatro cinco seis siete ocho nueve diez once doce".split()
    blocks = [convert.Block("heading", 1, "Inicio")] + [
        convert.Block("p", 1, f"La viajera {w} abrió la puerta {w} con su <i>llave</i> {w} y nadie {w} la vio.") for w in words[:3]]
    blocks += [convert.Block("heading", 2, "Inicio")] + [
        convert.Block("p", 2, f"El guardián {w} contó la moneda {w} bajo la lluvia {w} sin decir {w} nada.") for w in words[3:6]]
    return convert.Book("Prueba", "", b"", blocks, [0, 4]), [(0, "Inicio"), (4, "Inicio")]


def test_publication_checks_follow_the_profile():
    (book, chapters), fixed = _small_book(), engine.profiles({"Mío": {"format": ".txt", "strict": "Exigente", "max_mb": "x", "off": ["Índice", "?"]}})
    found = {c.id: c for c in engine.before(book, chapters, (), fixed["EPUB para cualquier lector"], pending=2)}
    assert found["no-author"].level == "Aviso" and found["pending"].level == "Aviso" and "same-title" in found
    mine = {c.id: c for c in engine.before(book, chapters, (), fixed["Mío"], pending=2)}
    assert fixed["Mío"]["max_mb"] == 0 and mine["pending"].level == "Error"  # la exigencia sube el nivel
    assert "same-title" not in mine and "cursivas" in mine["loss-marks"].title
    kept, skipped = engine.split(mine.values(), ["pending|"])
    assert [c.id for c in skipped] == ["pending"] and "pending" not in {c.id for c in kept}


def test_publication_reads_back_what_was_written():
    (book, chapters), profile = _small_book(), engine.BASE | {"epubcheck": False}
    source = (book, chapters, [], {})
    for ext, write in ((".epub", convert.write_epub), (".docx", convert.write_docx), (".html", convert.write_html),
                       (".txt", convert.write_text)):
        out = Path(TMP) / f"edicion{ext}"
        write(book, chapters, out)
        found = engine.after(out, profile | {"format": ext}, source)
        assert not [c for c in found if c.level == "Error"], (ext, found)
        assert any(c.id == "content-score" and "100,00" in c.title for c in found), (ext, found)
    # un párrafo que no llegó al archivo y un archivo a medias no se dan por buenos
    out.write_text(out.read_text(encoding="utf-8").replace("El guardián cinco contó la moneda cinco bajo la lluvia cinco sin decir cinco nada.", ""),
                   encoding="utf-8")
    assert [c.page for c in engine.after(out, profile, source) if c.id == "content" and c.level == "Error"] == [2]
    broken = Path(TMP) / "roto.epub"
    broken.write_bytes(b"PK")
    assert engine.verdict(engine.after(broken, profile, source)).startswith("Hay errores")


def test_series_facts_match_whole_subjects():
    from lnc.motor.series import bible

    def facts(subject, text):
        row = {"kind": "Personaje", "subject": subject, "fact": "Es capitana", "share": True}
        return bible.context([("1", row)], text)

    assert not facts("Ana", "Anabel abrió la ventana al amanecer.")
    assert facts("Ana", "Desde la ventana gritó «¡ANA!»")
    assert not facts("Ana María", "Ana Mariana salió.")
    assert facts("Ana María", "—Ana María, ven.")
    assert facts("レム", "レムは笑った。")


def test_publication_panels_open_and_cancel():
    from PySide6.QtWidgets import QDialog
    from lnc.ventana import bible_panel, grammar_panel, publication
    from tests.helpers import visible_window, make_novel
    root, app = visible_window()
    try:
        app.pdf = make_novel()
        app.show_book(convert.analyze(app.pdf))
        app.stage = "Maquetación"
        app.timeline = [{"kind": "Lugar", "subject": "Norte", "chapter": "Inicio", "fact": "Nieva", "share": False}]
        assert app.save_review()
        portable = Path(TMP) / "edicion.lncproj"
        projects.pack(app.pdf, portable)
        restored = Path(projects.unpack(portable, TMP))
        from lnc.sesion.review import restore
        review = restore(restored, convert.analyze(restored)).state
        assert review["stage"] == app.stage and review["timeline"] == app.timeline
        with patch.object(QDialog, "exec", return_value=0):
            assert not publication.review(app)
            app.settings["preflight"] = True
            assert not publication.ready(app, ".txt")
            app.settings.pop("preflight")
            grammar_panel.show(app)
            bible_panel.show(app)
    finally:
        app.close()


def test_left_out_pictures_are_told_and_come_back_before_exporting():
    """Una imagen que el análisis descartó se dice antes de exportar, con su página; de ahí se elige en la lista y vuelve al
    libro con una tecla. Lo que quitó la persona no cuenta como descartado."""
    from io import BytesIO
    from PIL import Image
    from lnc.sesion.rows import IMG
    from lnc.ventana import publication
    from tests.helpers import make_novel, visible_window
    root, app = visible_window()
    try:
        app.pdf = make_novel()
        book = convert.analyze(app.pdf)
        photo = BytesIO()
        Image.new("RGB", (400, 300), "navy").save(photo, "JPEG")
        book.blocks.append(convert.Block("image", 2, image=photo.getvalue(), keep=False))
        app.show_book(book)
        row, profile = str(len(book.blocks) - 1), engine.clean_profile({})
        told = lambda: [c for c in publication.check_book(app, profile) if c.id == "left-out"]
        [check] = told()
        assert check.page == 2 and "1 imagen del original no va" in check.title and "Página 2" in check.detail, check
        app.show_dropped()
        assert app.tree.selection() == (row,)
        app.shortcut(IMG)
        assert app.tree.set(row, "inc") == IMG and not told()
        app.undo()
        assert told()
    finally:
        app.close()


def test_publication_centre_ignores_and_checks_the_file():
    from PySide6.QtWidgets import QDialog, QTreeWidget
    from lnc.ventana import publication
    from tests.helpers import make_novel, visible_window, wait_for
    root, app = visible_window()
    try:
        app.pdf = make_novel()
        app.show_book(convert.analyze(app.pdf))
        app.author_var.set("")
        profile = engine.clean_profile({})
        assert app.author_var.get() == "" and "no-author" in {c.id for c in publication.check_book(app, profile)}
        win, column = app.dialog("Prueba")
        panel = publication.Panel(app, win, column, lambda: publication.check_book(app, profile), lambda: profile, lambda: "Mío")
        panel.refresh()

        def pick(key):
            for g in range(panel.tree.topLevelItemCount()):
                group = panel.tree.topLevelItem(g)
                for n in range(group.childCount()):
                    if group.child(n).data(0, publication.ROLE).id == key:
                        panel.tree.setCurrentItem(group.child(n))
                        return True
            return False
        assert pick("no-author")
        panel.ignore("book")
        assert not pick("no-author") and app.publication_ignored == ["no-author|"]
        from lnc.sesion.review import restore
        assert restore(app.pdf, convert.analyze(app.pdf)).state["publication_ignored"] == ["no-author|"]
        panel.level.setCurrentText("Ignorados")
        assert pick("no-author")
        panel.ignore("book")
        assert app.publication_ignored == []
        win.close()
        out = Path(TMP) / "salida.txt"
        convert.write_text(app.book, [], out)
        publication.validate(app, out, profile | {"format": ".txt"})
        assert wait_for(lambda: not app.done)
        shown = app.publication_window
        assert isinstance(shown, QDialog) and shown.isVisible() and shown.findChild(QTreeWidget).topLevelItemCount()
        shown.close()
    finally:
        app.close()


def test_fidelity_viewer_draws_apart_and_drops_stale_pages():
    from PySide6.QtWidgets import QComboBox, QGraphicsView, QListWidget, QPlainTextEdit
    from lnc.sesion.render import Renderer
    from lnc.ventana import fidelity as viewer
    from tests.helpers import visible_window, wait_for
    old, new = _pdf("v1.pdf", PROSE), _pdf("v2.pdf", [PROSE[0].replace("lámpara", "antorcha"), "Una hoja intercalada.", *PROSE[1:]])
    root, app = visible_window()
    try:
        win = viewer.display(app, str(old), str(new), fidelity.audit(old, new))
        listing, info = win.findChild(QListWidget), win.findChild(QPlainTextEdit)
        left, right = win.findChildren(QGraphicsView)
        assert listing.count() == 2 and "lámpara" in info.toPlainText()  # solo lo que cambió, lo más grave primero
        assert wait_for(lambda: left.scene().items() and right.scene().items())
        box = next(b for b in win.findChildren(QComboBox) if b.accessibleName() == "Páginas mostradas")
        box.setCurrentIndex(0)
        assert listing.count() == 7
        left.verticalScrollBar().setRange(0, 50)
        right.verticalScrollBar().setRange(0, 50)
        left.verticalScrollBar().setValue(20)
        assert right.verticalScrollBar().value() == 20
        win.close()
        drawer = Renderer()
        for page in (1, 2, 3):
            drawer.ask(fidelity.view, str(old), str(new), (page,), (page,), fidelity.VIEWS[1], 200)
        answers = []
        assert wait_for(lambda: answers.append(drawer.poll()) or not drawer.waiting)
        assert [a[1] for a in answers if a] == [""]  # tres peticiones seguidas, una sola respuesta: la última
        drawer.ask(fidelity.view, "no-existe.pdf", str(new), (1,), (1,), fidelity.VIEWS[0], 200)
        answers.clear()
        assert wait_for(lambda: answers.append(drawer.poll()) or not drawer.waiting) and [a for a in answers if a][0][1]
        drawer.close()
    finally:
        app.close()
