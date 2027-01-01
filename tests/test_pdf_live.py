"""Pruebas de la vista previa PDF en vivo (instantánea pura, pestaña PDF, sin guardar, deshacer, descartar y orígenes)."""
from pathlib import Path

import pymupdf
from PySide6.QtGui import QTextCursor

from lnc.editor.texteditor.pdf_viewer import STATUS_UPDATED
from lnc.motor import convert
from lnc.qt.qtk import messagebox
from lnc.sesion.fields import FIELD_DEFAULTS
from lnc.sesion.pdf_live import compose_snapshot_to_pdf
from lnc.sesion.pdf_snapshot import build_live_snapshot, prepare_pdf_options
from lnc.sesion.rows import ON
from lnc.util import sidefiles
from tests.helpers import editor_book, jpeg, visible_window, wait_for

TMP = None


def test_epub_heading_color_and_parts_in_dark_reader():
    from tests.helpers import js, with_chromium

    title = "Capítulo Uno: Coleccionista de cartas"
    book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, title), convert.Block("p", 1, "Texto")], [0])
    path = TMP / "titulo-rojo.epub"
    convert.write_epub(book, [(0, title)], path, contents=False, preview=True,
                       template={"reference": {"h1": {"color": "#ff0000", "italic": True}}})
    root, window = visible_window()
    try:
        with with_chromium() as webview:
            view = webview.EpubView(window.root)
            view.resize(600, 420)
            view.show()
            view.show_file(path.read_bytes(), "OEBPS/sec001.xhtml", None, dark=True)
            assert wait_for(lambda: view.loads > 0)
            for part in ("num", "name"):
                style = js(view, f"getComputedStyle(document.querySelector('h1 .{part}')).color")
                assert style == "rgb(255, 0, 0)", style
            assert js(view, "getComputedStyle(document.querySelector('h1 .name')).display") == "block"
            view.deleteLater()
            root.update()
    finally:
        window.close()


def test_pdf_live_title_picture_stays_first_after_edit():
    from lnc.motor.typeset.incremental import IncrementalEngine

    title = "Capítulo Uno: Cartas"
    blocks = [convert.Block("heading", 1, title), convert.Block("image", 1, image=jpeg(600, 900)),
              convert.Block("p", 2, "Primera frase. " * 150)]
    book = convert.Book("Libro", "", b"", blocks, [0])
    engine = IncrementalEngine()
    for n in range(2):
        snap = build_live_snapshot(book, {"0": [ON, title, ""]}, dict(FIELD_DEFAULTS, contents=False, credits=False))
        pages, *_ = engine.compose_incremental(snap, TMP / f"portadilla-{n}.pdf")
        chapter = [page for page in pages if page["chapter_title"] == title]
        assert [page["kind"] for page in chapter[:2]] == ["image", "text"], pages
        blocks[-1].html += "Cambio."


def test_pdf_live_dark_reference_bands():
    from PIL import Image
    from lnc.sesion.pdf_live import render_pdf_page

    with pymupdf.open() as doc:
        page = doc.new_page(width=200, height=300)
        band = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 30), False)
        band.clear_with(255)
        band.set_rect((10, 0, 15, 30), (255, 90, 0))
        for y in (0, 270):
            page.insert_image((0, y, 200, y + 30), pixmap=band)
            page.draw_rect((30, y + 5, 40, y + 25), fill=(0, 0, 0))
        page.insert_image((0, 120, 200, 150), pixmap=band)
        for dark in (False, True):
            w, h, data = render_pdf_page(doc, 0, 1, dark)
            im = Image.frombytes("RGB", (w, h), data)
            for y in (15, 285):
                assert im.getpixel((90, y)) == im.getpixel((90, 60))
                assert im.getpixel((12, y)) == (255, 90, 0)
                assert (im.getpixel((35, y))[0] > 180) == dark
            assert im.getpixel((90, 135)) == (255, 255, 255)


def _pdf_texts(path):
    with pymupdf.open(path) as doc:
        return [page.get_text("text").strip() for page in doc], [(round(p.rect.width, 1), round(p.rect.height, 1)) for p in doc]


def test_pdf_live_dark_band_text_matches_native_glyphs():
    from lnc.sesion.pdf_live import render_pdf_page

    with pymupdf.open() as doc:
        band = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 40), False)
        band.clear_with(255)
        for reference in (False, True):
            page = doc.new_page(width=200, height=300)
            if reference:
                page.draw_rect(page.rect, color=None, fill=(30 / 255,) * 3)
            for y in (0, 260):
                if not reference:
                    page.insert_image((0, y, 200, y + 40), pixmap=band)
                page.insert_text((12, y + 26), "Capítulo Uno", fontsize=20, fontname="tiit",
                                 color=(1, 0, 0), fill=(1, 0, 0), render_mode=2, border_width=.15)
        assert doc[0].get_text().count("Capítulo Uno") == 2
        for scale in (1, 1.25, 2):
            actual = render_pdf_page(doc, 0, scale, dark=True)
            expected = render_pdf_page(doc, 1, scale)
            assert actual == expected


def test_pdf_live_snapshot_isolation_and_export_parity():
    """La instantánea pura no altera el libro original y genera un PDF fiel a convert.write_pdf."""
    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1: El Comienzo"),
        B("p", 1, 'Texto inicial con <i>cursiva</i> y nota<span class="nota">Aclaración fiel.</span>.'),
        B("break", 1, "* * *"),
        B("p", 1, "Segundo párrafo después del separador."),
        B("image", 2, image=jpeg(200, 300)),
        B("heading", 3, "Capítulo 2: Desenlace"),
        B("p", 3, "Cierre del volumen."),
    ]
    book = convert.Book("Novela Fiel", "Autora", jpeg(200, 300), blocks, [0, 5])
    rows = {"0": [ON, "Capítulo 1: El Comienzo", ""], "5": [ON, "Capítulo 2: Desenlace", ""]}
    state = dict(FIELD_DEFAULTS, title="Novela Fiel", author="Autora", pdf_size="A5", pdf_notes="Al pie de la página",
                 pdf_headers=True, pdf_mirror=True)

    snap = build_live_snapshot(book, rows, state, size="A5")
    live_out = TMP / "paridad-vivo.pdf"
    export_out = TMP / "paridad-export.pdf"
    compose_snapshot_to_pdf(snap, live_out)

    opts = prepare_pdf_options(state, snap.breaks)
    convert.write_pdf(book, [(0, "Capítulo 1: El Comienzo"), (5, "Capítulo 2: Desenlace")], export_out, "A5",
                      removed=snap.removed, **opts)

    live_texts, live_sizes = _pdf_texts(live_out)
    exp_texts, exp_sizes = _pdf_texts(export_out)
    assert live_sizes == exp_sizes, (live_sizes, exp_sizes)
    assert live_texts == exp_texts, (live_texts, exp_texts)

    # Una edición sin guardar en la instantánea no muta el libro ni las filas originales
    delta = {
        "edits": [[1, 2, "Párrafo editado sin guardar.\n\nBloque nuevo insertado."]],
        "titles": {"5": "Capítulo 2: Renombrado en vivo"},
        "kinds": [[]],
        "retype": {},
        "heads": [],
        "sections": [(0, 5), (5, 7)],
    }
    snap2 = build_live_snapshot(book, rows, state, editor_delta=delta, size="A5")
    assert len(book.blocks) == 7
    assert "editado sin guardar" not in book.blocks[1].html
    assert rows["5"][1] == "Capítulo 2: Desenlace"
    assert len(snap2.book.blocks) == 8
    assert snap2.block_map[5] == 6  # remapeo tras añadir un bloque antes
    assert snap2.chapters == [(0, "Capítulo 1: El Comienzo"), (6, "Capítulo 2: Renombrado en vivo")]


def test_pdf_live_unsaved_edit_undo_and_discard():
    """Primer hito: escribir sin guardar aparece en el PDF, deshacer lo quita y cancelar no altera el libro ni archivos."""
    root, window = visible_window()
    editor_book(window)
    book_dir = window.pdf.parent
    before_files = set(book_dir.iterdir())
    before_html = window.book.blocks[1].html
    window.tree.selection_set("0")
    ed = window.edit_text()
    try:
        root.update()
        pdf_idx = ed.side_tab_index("pdf")
        assert pdf_idx is not None
        assert ed.side_tabs.tabToolTip(0) != ed.side_tabs.tabToolTip(pdf_idx)
        ed.side_tabs.setCurrentIndex(pdf_idx)
        assert ed.pdf_side_active() and ed.pdf_view.isVisible() and not ed.page_label.isVisible()
        assert wait_for(lambda: ed.pdf_view.progress.isVisible(), 5)

        assert wait_for(lambda: ed._pdf_ctrl.last_result is not None and ed._pdf_ctrl.last_result.page_count >= 1, 20)
        rev0 = ed._pdf_ctrl.last_result.revision
        assert STATUS_UPDATED in ed.pdf_view.status_label.text()
        assert wait_for(lambda: len(ed.pdf_view.surface.cache) >= 1, 10)
        assert wait_for(lambda: ed.pdf_view.progress.isHidden(), 10)
        texts0, _ = _pdf_texts(ed._pdf_ctrl.last_result.pdf_path)
        assert "AureliaSinGuardar" not in "\n".join(texts0)
        # El archivo temporal vive aislado, nunca junto al libro
        assert Path(ed._pdf_ctrl.last_result.pdf_path).parent != book_dir

        # Escribir sin guardar en la Hoja
        ed.sheet.goto_source(1)
        ed.sheet.moveCursor(QTextCursor.MoveOperation.EndOfBlock)
        ed.sheet.insertPlainText(" AureliaSinGuardar.")
        assert wait_for(lambda: ed.pdf_view.progress.isVisible(), 5)
        assert wait_for(lambda: ed._pdf_ctrl.last_result is not None and ed._pdf_ctrl.last_result.revision > rev0, 20)
        rev1 = ed._pdf_ctrl.last_result.revision
        texts1, _ = _pdf_texts(ed._pdf_ctrl.last_result.pdf_path)
        assert "AureliaSinGuardar" in "\n".join(texts1), texts1
        assert "AureliaSinGuardar" not in window.book.blocks[1].html  # libro real intacto

        # Deshacer elimina la palabra del PDF
        ed.do("undo")
        assert wait_for(lambda: ed._pdf_ctrl.last_result is not None and ed._pdf_ctrl.last_result.revision > rev1, 20)
        rev2 = ed._pdf_ctrl.last_result.revision
        texts2, _ = _pdf_texts(ed._pdf_ctrl.last_result.pdf_path)
        assert "AureliaSinGuardar" not in "\n".join(texts2), texts2

        # Nueva edición sin guardar y cierre descartando cambios
        ed.sheet.goto_source(1)
        ed.sheet.moveCursor(QTextCursor.MoveOperation.EndOfBlock)
        ed.sheet.insertPlainText(" PalabraDescartada.")
        assert wait_for(lambda: ed._pdf_ctrl.last_result is not None and ed._pdf_ctrl.last_result.revision > rev2, 20)
        texts3, _ = _pdf_texts(ed._pdf_ctrl.last_result.pdf_path)
        assert "PalabraDescartada" in "\n".join(texts3)

        session_dir = ed._pdf_ctrl.renderer.session_dir
        renderer = ed._pdf_ctrl.renderer
        ask = messagebox.askyesno
        try:
            messagebox.askyesno = lambda *a, **kw: True
            ed.cancel()
        finally:
            messagebox.askyesno = ask
        assert ed.closed
        assert not renderer.is_alive()
        assert not session_dir.exists()
        assert window.book.blocks[1].html == before_html
        # Solo pueden existir archivos de sesión/ajustes; nunca ningún PDF ni salida nueva junto al libro
        created = set(book_dir.iterdir()) - before_files
        assert not any(p.suffix.lower() == ".pdf" for p in created), created
        assert created <= {sidefiles.SETTINGS, sidefiles.path(window.pdf, ".lnepub.json"),
                           sidefiles.path(window.pdf, ".lnepub.json.bak")}, created
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_pdf_live_incomplete_html_keeps_last_valid_view():
    """Con HTML transitoriamente incompleto en Código HTML, conserva la última vista válida y muestra aviso no modal."""
    root, window = visible_window()
    editor_book(window)
    window.tree.selection_set("0")
    ed = window.edit_text()
    try:
        root.update()
        ed.side_tabs.setCurrentIndex(ed.side_tab_index("pdf"))
        assert wait_for(lambda: ed._pdf_ctrl.last_result is not None, 20)
        good_rev = ed._pdf_ctrl.last_result.revision
        good_path = ed._pdf_ctrl.last_result.pdf_path

        ed.view_tabs.setCurrentIndex(1)
        assert ed.code.isVisible()
        broken = ed.code.toPlainText().replace("</p>", "<i>sin cerrar</p>", 1)
        ed.code.setPlainText(broken)
        ed.refresh_pdf_now()
        assert ed._pdf_ctrl.last_result.revision == good_rev
        assert ed._pdf_ctrl.last_result.pdf_path == good_path
        assert ed.pdf_view.notice_bar.isVisible()
        assert "HTML incompleto" in ed.pdf_view.notice_label.text()
        assert "sin cerrar" in ed.code.toPlainText()  # no altera la fuente de verdad del editor
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_pdf_live_all_source_formats_and_empty_structure():
    """La instantánea y composición PDF en vivo admiten EPUB, DOCX, TXT, Markdown y libros sin capítulos ni imágenes."""
    B = convert.Block
    # Libro sin capítulos ni ilustraciones
    bare = convert.Book("Sin Capítulos", "", b"", [B("p", 1, "Un único párrafo suelto.")], [])
    snap_bare = build_live_snapshot(bare, {}, dict(FIELD_DEFAULTS, title="Sin Capítulos"), size="A5")
    pages, _, _, _, _ = compose_snapshot_to_pdf(snap_bare, TMP / "sin-capitulos.pdf")
    assert len(pages) >= 1

    # Orígenes TXT, Markdown, DOCX y EPUB
    txt = TMP / "origen.txt"
    txt.write_text("Capítulo 1\n\nTexto desde archivo plano.\n", encoding="utf-8")
    md = TMP / "origen.md"
    md.write_text("# Capítulo 1\n\nTexto en *Markdown*.\n", encoding="utf-8")
    base_book = convert.Book("Origen", "Autor", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Cuerpo del libro.")], [0])
    docx = TMP / "origen.docx"
    convert.write_docx(base_book, [(0, "Capítulo 1")], docx)
    epub = TMP / "origen.epub"
    convert.write_epub(base_book, [(0, "Capítulo 1")], epub)

    for src in (txt, md, docx, epub):
        analyzed = convert.analyze(src)
        rows = {str(k): [ON, convert._plain(analyzed.blocks[k]), ""] for k in analyzed.candidates}
        snap = build_live_snapshot(analyzed, rows, dict(FIELD_DEFAULTS, title=analyzed.title), size="A5")
        out = TMP / f"vivo-{src.suffix.lstrip('.')}.pdf"
        pages, _, _, _, _ = compose_snapshot_to_pdf(snap, out)
        assert len(pages) >= 1 and out.is_file(), src
        texts, _ = _pdf_texts(out)
        assert any(t for t in texts), src


def test_pdf_live_concurrency_slow_A_fast_B_book_switch_and_crash():
    """Fase 2: A lenta seguida de B rápida nunca pisa B; cambio de libro descarta anterior; fallo conserva vista."""
    import time
    from PySide6.QtGui import QImage
    from lnc.editor.texteditor.pdf_surface import STATUS_FAILED
    from lnc.sesion.pdf_live import PdfLiveRenderer

    B = convert.Block
    big_img = jpeg(500, 700)  # > 4 KB para probar reutilización de recursos inmutables
    book_a = convert.Book("Libro A", "Autor", big_img, [B("heading", 1, "Capítulo 1"), B("p", 1, "TextoA lento.")], [0])
    book_b = convert.Book("Libro A", "Autor", big_img, [B("heading", 1, "Capítulo 1"), B("p", 1, "TextoB rápido.")], [0])
    book_other = convert.Book("Libro Dos", "Autor", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Otro libro.")], [0])
    rows = {"0": [ON, "Capítulo 1", ""]}
    state = dict(FIELD_DEFAULTS, title="Libro A", pdf_size="A5")

    snap_a = build_live_snapshot(book_a, rows, state, size="A5")
    snap_b = build_live_snapshot(book_b, rows, state, size="A5")
    snap_other = build_live_snapshot(book_other, rows, dict(state, title="Libro Dos"), size="A5")
    snap_a._test_delay_s = 0.5

    renderer = PdfLiveRenderer(book_id="book-1")
    try:
        # 1. A lenta seguida de B rápida: solo debe llegar B, nunca A sobre B
        j_a, _, _ = renderer.request_compose(snap_a, content_changed=True)
        j_b, rev_b, _ = renderer.request_compose(snap_b, content_changed=True)
        assert j_b > j_a
        received = []
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline and not received:
            for kind, payload in renderer.poll():
                if kind == "composed":
                    received.append(payload)
            time.sleep(0.03)
        assert len(received) == 1 and received[0].job_id == j_b and not received[0].error, received
        texts_b, _ = _pdf_texts(received[0].pdf_path)
        assert "TextoB" in "\n".join(texts_b) and "TextoA" not in "\n".join(texts_b)
        assert len(renderer._sent_assets) >= 1  # imagen reutilizada en caché del trabajador

        # 2. Cambio de libro en vuelo: nunca debe entregar resultado del libro anterior
        snap_slow = build_live_snapshot(book_a, rows, state, size="A5")
        snap_slow._test_delay_s = 0.8
        renderer.request_compose(snap_slow, content_changed=True)
        time.sleep(0.05)
        renderer.set_book("book-2")
        j_other, _, _ = renderer.request_compose(snap_other, content_changed=True)
        got = []
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline and not got:
            for kind, payload in renderer.poll():
                if kind == "composed":
                    got.append(payload)
            time.sleep(0.03)
        assert len(got) == 1 and got[0].book_id == "book-2" and got[0].job_id == j_other, got

        # 3. Fallo simulado conserva active_rev anterior
        good_rev = renderer.active_rev
        snap_fail = build_live_snapshot(book_other, rows, dict(state, title="Libro Dos"), size="A5")
        snap_fail._test_fail = True
        renderer.request_compose(snap_fail, content_changed=True)
        err_got = []
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline and not err_got:
            for kind, payload in renderer.poll():
                if kind == "composed":
                    err_got.append(payload)
            time.sleep(0.03)
        assert err_got and err_got[0].error and renderer.active_rev == good_rev

        # 4. Cierre durante cálculo en curso no deja proceso ni carpeta temporal
        session_dir = renderer.session_dir
        snap_slow2 = build_live_snapshot(book_other, rows, dict(state, title="Libro Dos"), size="A5")
        snap_slow2._test_delay_s = 2.0
        renderer.request_compose(snap_slow2, content_changed=True)
        renderer.shutdown()
        assert not renderer.is_alive()
        assert not session_dir.exists()
    finally:
        renderer.shutdown()

    # 5. Interfaz: auto desactivado + pestaña oculta + recuperación tras fallo
    root, window = visible_window()
    editor_book(window)
    window.tree.selection_set("0")
    ed = window.edit_text()
    try:
        root.update()
        # Con la pestaña PDF oculta (estamos en Original), editar solo marca pendiente sin lanzar trabajador
        ed.sheet.goto_source(1)
        ed.sheet.moveCursor(QTextCursor.MoveOperation.EndOfBlock)
        ed.sheet.insertPlainText(" DiferidoOculto.")
        assert ed._pdf_ctrl.pending_dirty and ed._pdf_ctrl.renderer is None

        # Al abrir PDF, compone automáticamente con el cambio pendiente
        ed.side_tabs.setCurrentIndex(ed.side_tab_index("pdf"))
        assert wait_for(lambda: ed._pdf_ctrl.last_result is not None, 20)
        rev_ok = ed._pdf_ctrl.last_result.revision
        assert "DiferidoOculto" in "\n".join(_pdf_texts(ed._pdf_ctrl.last_result.pdf_path)[0])

        # Desactivar actualización automática: escribir no dispara nueva composición hasta pulsar Actualizar
        ed.pdf_view.auto_btn.setChecked(False)
        before_count = ed._pdf_ctrl.renderer.compose_count
        ed.sheet.insertPlainText(" ManualSolo.")
        time.sleep(0.15)
        root.update()
        assert ed._pdf_ctrl.renderer.compose_count == before_count
        ed.pdf_view.refresh_btn.click()
        assert ed.pdf_view.progress.isVisible()
        assert wait_for(lambda: ed._pdf_ctrl.last_result.revision > rev_ok, 20)
        assert "ManualSolo" in "\n".join(_pdf_texts(ed._pdf_ctrl.last_result.pdf_path)[0])

        # Simular error en el manejador: conserva última vista y muestra aviso + botón Reintentar
        last_good = ed._pdf_ctrl.last_result
        from lnc.sesion.pdf_live import PdfComposeResult
        ed._handle_pdf_composed(PdfComposeResult("s", "b", last_good.revision + 1, 1, 999, error="Error simulado"))
        assert ed._pdf_ctrl.last_result is last_good
        assert STATUS_FAILED in ed.pdf_view.status_label.text()
        assert ed.pdf_view.retry_btn.isVisible()
        assert ed.pdf_view.progress.isHidden()
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_pdf_live_viewer_modes_zoom_navigation_and_lru_cache():
    """Fase 3: modos individual/doble/continuo, miniaturas, zoom 25-400% sin recomponer y caché LRU acotada."""
    from PySide6.QtGui import QImage
    from lnc.editor.texteditor.pdf_surface import (
        PageImageCache, VIEW_CONTINUOUS, VIEW_DOUBLE, VIEW_SINGLE, ZOOM_ACTUAL, ZOOM_FIT_PAGE, ZOOM_FIT_WIDTH,
    )

    # 1. Caché LRU acotada en bytes
    cache = PageImageCache(max_bytes=4 * 1024 * 1024)
    big = QImage(800, 800, QImage.Format.Format_RGB888)  # ~1.92 MB cada una
    for i in range(5):
        cache.put((1, i, 1.0, False), big.copy())
    assert cache.used_bytes <= cache.max_bytes and len(cache) <= 2

    # 2. Visor real con varias páginas (portada + texto largo + ilustración)
    root, window = visible_window()
    editor_book(window)
    # Ampliar texto del capítulo 1 para tener múltiples páginas (>= 5)
    long_p = "El viento recorría las galerías silenciosas mientras las páginas pasaban una tras otra. " * 22
    B = convert.Block
    window.book.cover = jpeg(300, 450)
    window.book.blocks[1:2] = [B("p", 1, long_p) for _ in range(8)]
    window.tree.selection_set("0")
    ed = window.edit_text()
    try:
        root.update()
        ed.side_tabs.setCurrentIndex(ed.side_tab_index("pdf"))
        assert wait_for(lambda: ed._pdf_ctrl.last_result is not None and ed._pdf_ctrl.last_result.page_count >= 5, 25)
        view = ed.pdf_view
        compose_before = ed._pdf_ctrl.renderer.compose_count
        pages_before = view.page_count()

        # Doble página: portada sola (0), luego pares enfrentados (1, 2)
        view.set_view_mode(VIEW_DOUBLE)
        assert view.surface.spread_pages(0) == [0]
        view.goto_page(1)
        assert view.surface.spread_pages(1) == [1, 2]
        assert len(view.surface.slots) == 2

        # Desplazamiento continuo y salto al final / inicio
        view.set_view_mode(VIEW_CONTINUOUS)
        assert len(view.surface.slots) == pages_before
        view.last_btn.click()
        assert view.current_page() == pages_before - 1
        view.first_btn.click()
        assert view.current_page() == 0

        # Miniaturas virtualizadas
        view.thumbs_btn.setChecked(True)
        assert not view.thumbs.isHidden() and view.thumbs.count() == pages_before
        first = view.thumbs.visualItemRect(view.thumbs.item(0))
        assert first.height() > view.thumbs.iconSize().height() + view.thumbs.fontMetrics().height()
        assert wait_for(lambda: len(view._thumb_cache) >= 1, 15)
        assert view.thumbs.visualItemRect(view.thumbs.item(1)).top() > first.bottom()
        assert view.status_bar.isHidden()
        view._populate_tools()
        view.tools_menu.actions()[0].menu().actions()[1].trigger()
        assert view.surface.view_mode == VIEW_DOUBLE
        view.goto_page(pages_before - 1)
        assert view.thumbs.currentRow() == pages_before - 1
        assert wait_for(lambda: view._thumb_cache.get(
            (view._revision, pages_before - 1, "thumb", view.dark)) is not None, 15)

        # Zoom repetido (25 %, 150 %, 400 %, ajustar página, ajustar ancho, tamaño real) NO recompone
        view.set_view_mode(VIEW_SINGLE)
        for pct in (25, 150, 400, 100):
            view.set_zoom_percent(pct)
        for mode in (ZOOM_FIT_PAGE, ZOOM_FIT_WIDTH, ZOOM_ACTUAL, ZOOM_FIT_WIDTH):
            view.set_zoom_mode(mode)
        assert wait_for(lambda: len(view.surface.cache) >= 1, 15)
        ed.side_tabs.setCurrentIndex(ed.side_tab_index("original"))
        assert not view.isVisible()
        renders = ed._pdf_ctrl.renderer.render_count
        view.set_zoom_percent(175)
        assert ed._pdf_ctrl.renderer.render_count == renders
        ed.side_tabs.setCurrentIndex(ed.side_tab_index("pdf"))
        assert wait_for(lambda: view.surface.cache.get(view.surface.cache_key(view.current_page())) is not None, 15)
        assert ed._pdf_ctrl.renderer.compose_count == compose_before
        assert view.page_count() == pages_before
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_pdf_live_unicode_utf16_ligatures_and_bidi_alignment():
    """Fase 4: alineación de índices UTF-16/Python con emojis, ligaduras, guionado, entidades, combinados, furigana y bidi."""
    from lnc.motor.typeset.live_map import align_source_to_pdf, py_to_utf16, utf16_to_py

    # Emojis (plano astral: 1 carácter Python = 2 unidades UTF-16)
    src_emoji = "Hola 😀 mundo"
    assert py_to_utf16(src_emoji, 6) == 7
    assert utf16_to_py(src_emoji, 7) == 6
    assert src_emoji[utf16_to_py(src_emoji, 8):] == "mundo"

    # Ligaduras + palabras partidas al final de línea + comillas tipográficas + caracteres combinados + bidi
    src = 'Dijo "finalmente" café\u0301 \u200fمرحبا y fin.'
    pdf = "Dijo «\ufb01nal-\nmente» caf\u00e9 مرحبا y \ufb01n."
    p2s, s2p, conf = align_source_to_pdf(src, pdf)
    assert conf >= 0.7, conf
    fin_pdf = pdf.index("\ufb01n.")
    fin_src = src.index("fin.")
    assert abs(p2s[fin_pdf] - fin_src) <= 1, (p2s[fin_pdf], fin_src)
    assert abs(s2p[fin_src] - fin_pdf) <= 2, (s2p[fin_src], fin_pdf)


def test_pdf_live_bidirectional_sync_identical_split_note_and_image():
    """Fase 4: 3 párrafos idénticos en páginas distintas, párrafo partido entre 2 páginas, nota al pie, ilustración y reubicación."""
    from PySide6.QtCore import Qt
    from lnc.editor import editor

    B = convert.Block
    filler = "Relleno extenso de narrativa literaria para ocupar suficiente espacio vertical en la página del libro impreso. " * 14
    twin = "—Esta frase idéntica aparece exactamente igual en tres páginas distintas del volumen."
    split_para = ("Inicio claro del párrafo partido entre dos páginas consecutivas. "
                  + "Desarrollo intermedio de la escena con múltiples frases descriptivas. " * 16
                  + "Final inconfundible en la segunda página del mismo párrafo.")

    root, window = visible_window()
    editor_book(window)
    window.pdf_notes_var.set("Al pie de la página")
    window.book.cover = b""
    window.book.blocks = [
        B("heading", 1, "Capítulo 1: Sincronización"),
        B("p", 1, twin),                                      # 1: gemelo 1
        B("p", 1, filler),                                    # 2
        B("p", 1, filler),                                    # 3
        B("p", 1, twin),                                      # 4: gemelo 2 (otra página)
        B("p", 1, filler),                                    # 5
        B("p", 1, filler),                                    # 6
        B("p", 1, twin),                                      # 7: gemelo 3 (otra página)
        B("p", 1, 'Párrafo con nota<span class="nota">Texto de la nota al pie sincronizada.</span> en su sitio.'),  # 8
        B("p", 1, split_para),                                # 9: párrafo largo partido entre 2 páginas
        B("image", 2, image=jpeg(240, 360)),                  # 10: ilustración a página completa
        B("heading", 3, "Capítulo 2: Destino"),               # 11
        B("p", 3, "Texto del segundo capítulo para salto entre capítulos."),  # 12
    ]
    window.book.candidates = [0, 11]
    window.fill_tree({})
    window.tree.selection_set("0")
    ed = window.edit_text()
    try:
        root.update()
        ed.side_tabs.setCurrentIndex(ed.side_tab_index("pdf"))
        assert wait_for(lambda: ed._pdf_ctrl.last_result is not None and ed._pdf_ctrl.last_result.page_count >= 5, 25)
        lmap = ed._current_live_map()
        assert lmap is not None

        # 1. Tres párrafos idénticos en páginas distintas: Editor -> PDF y PDF -> Editor los distinguen sin ambigüedad
        twin_hits = []
        for blk_idx in (1, 4, 7):
            ed.sheet.goto_source(blk_idx)
            hit = ed.sync_editor_to_pdf(force=True)
            assert hit is not None and hit.orig_block == blk_idx, (blk_idx, hit)
            twin_hits.append(hit)
        assert len({h.page for h in twin_hits}) == 3, [h.page for h in twin_hits]

        # Clic en cada uno de los 3 gemelos en el PDF lleva al bloque exacto en el editor (también con zoom 150 %)
        ed.pdf_view.set_zoom_percent(150)
        for expected_blk, hit in zip((1, 4, 7), twin_hits):
            cx = (hit.rect[0] + hit.rect[2]) / 2.0
            cy = (hit.rect[1] + hit.rect[3]) / 2.0
            got = ed.sync_pdf_click_to_editor(hit.page, cx, cy, Qt.MouseButton.LeftButton)
            assert got is not None and got.orig_block == expected_blk
            assert editor.source_of(ed.sheet.textCursor().block()) == expected_blk

        # 2. Párrafo partido entre dos páginas (bloque 9)
        split_frags = lmap.fragments_for_editor(ed.current, 9, 9)
        assert len({f.page for f in split_frags}) >= 2, [(f.page, f.rect) for f in split_frags]
        first_f, last_f = split_frags[0], split_frags[-1]
        ed.sheet.goto_source(9)
        hit_start = ed.sync_editor_to_pdf(force=True)
        ed.sheet.moveCursor(QTextCursor.MoveOperation.EndOfBlock)
        hit_end = ed.sync_editor_to_pdf(force=True)
        assert hit_start.page == first_f.page and hit_end.page == last_f.page, (hit_start.page, hit_end.page)
        assert set(ed.pdf_view.surface.highlights) == {f.page for f in split_frags}
        assert len(ed.pdf_view.surface.highlights[first_f.page]) == len(first_f.lines)

        # Clic en la segunda mitad del párrafo partido coloca el cursor en la segunda mitad del bloque 9
        back_hit = ed.sync_pdf_click_to_editor(last_f.page, (last_f.rect[0] + last_f.rect[2]) / 2.0,
                                               (last_f.rect[1] + last_f.rect[3]) / 2.0, Qt.MouseButton.LeftButton)
        assert back_hit is not None and back_hit.orig_block == 9
        assert ed.sheet.textCursor().position() - ed.sheet.textCursor().block().position() > 50

        # 3. Nota al pie (bloque 8)
        note_frags = [f for f in lmap.fragments if f.kind == "note"]
        assert note_frags, "Falta fragmento de nota al pie en LivePageMap"
        nf = note_frags[0]
        note_hit = ed.sync_pdf_click_to_editor(nf.page, (nf.rect[0] + nf.rect[2]) / 2.0,
                                               (nf.rect[1] + nf.rect[3]) / 2.0, Qt.MouseButton.LeftButton)
        assert note_hit is not None and note_hit.kind == "note" and note_hit.orig_block == 8
        assert editor.source_of(ed.sheet.textCursor().block()) == 8

        # 4. Ilustración (bloque 10)
        img_frags = [f for f in lmap.fragments if f.kind == "image" and f.orig_block == 10]
        assert img_frags, "Falta fragmento de ilustración en LivePageMap"
        imf = img_frags[0]
        img_hit = ed.sync_pdf_click_to_editor(imf.page, (imf.rect[0] + imf.rect[2]) / 2.0,
                                              (imf.rect[1] + imf.rect[3]) / 2.0, Qt.MouseButton.LeftButton)
        assert img_hit is not None and img_hit.orig_block == 10
        assert editor.source_of(ed.sheet.textCursor().block()) == 10

        # 5. Elemento generado (folio): explica el origen sin mover el cursor a un párrafo equivocado
        folio_gen = next(g for g in lmap.generated if g.generated_kind == "folio")
        before_block = ed.sheet.textCursor().block().blockNumber()
        gen_hit = ed.sync_pdf_click_to_editor(folio_gen.page, (folio_gen.rect[0] + folio_gen.rect[2]) / 2.0,
                                              (folio_gen.rect[1] + folio_gen.rect[3]) / 2.0, Qt.MouseButton.LeftButton)
        assert gen_hit is not None and gen_hit.kind == "generated" and gen_hit.explanation
        assert ed.sheet.textCursor().block().blockNumber() == before_block

        # 6. Salto a otro capítulo (bloque 12) conservando cambios sin guardar en el capítulo 1
        ed.sheet.goto_source(1)
        ed.sheet.moveCursor(QTextCursor.MoveOperation.StartOfBlock)
        ed.sheet.insertPlainText("Prefijo nuevo al principio del libro. " * 25 + "\n\n")
        rev_before = ed._pdf_ctrl.last_result.revision
        ed.refresh_pdf_now()
        assert wait_for(lambda: ed._pdf_ctrl.last_result.revision > rev_before, 25)
        lmap2 = ed._current_live_map()
        ch2_frags = [f for f in lmap2.fragments if f.orig_block == 12]
        assert ch2_frags
        ch2f = ch2_frags[0]
        ed.sync_pdf_click_to_editor(ch2f.page, (ch2f.rect[0] + ch2f.rect[2]) / 2.0,
                                    (ch2f.rect[1] + ch2f.rect[3]) / 2.0, Qt.MouseButton.LeftButton)
        assert ed.current == (11, 13)
        assert editor.source_of(ed.sheet.textCursor().block()) == 12
        # Volver al capítulo 1: el cambio sin guardar sigue intacto y se sincroniza tras la inserción
        ed.open_section(0, 11)
        assert "Prefijo nuevo al principio del libro." in ed.sheet.toPlainText()
        rehit = ed.sync_editor_to_pdf(force=True)
        assert rehit is not None
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_pdf_live_incremental_fidelity_and_edge_transitions():
    """Fase 5: secuencias deterministas (inserción, borrado, estilo, deshacer, 9→10 páginas y recto) sin deriva."""
    from lnc.motor.typeset.incremental import IncrementalEngine, verify_incremental_vs_full

    B = convert.Block
    para = "Las columnas del archivo se alzaban entre sombras mientras el copista revisaba cada folio con esmero. " * 7
    blocks = []
    chapters_idx = []
    for ch in range(1, 5):
        chapters_idx.append(len(blocks))
        blocks.append(B("heading", ch, f"Capítulo {ch}: Tramo {ch}"))
        for p in range(4):
            blocks.append(B("p", ch, f"C{ch}P{p}. {para}"))
    book = convert.Book("Crónica Incremental", "Autora", b"", blocks, chapters_idx)
    rows = {str(k): [ON, convert._plain(blocks[k]), ""] for k in chapters_idx}
    state = dict(FIELD_DEFAULTS, title="Crónica Incremental", author="Autora", pdf_size="A5",
                 pdf_headers=True, pdf_mirror=True, pdf_recto=True)

    engine = IncrementalEngine()

    def run_and_verify(tag, snap):
        inc_out = TMP / f"inc-{tag}.pdf"
        full_out = TMP / f"full-{tag}.pdf"
        _, _, _, rep = engine.compose_incremental(snap, inc_out)
        compose_snapshot_to_pdf(snap, full_out)
        ver = verify_incremental_vs_full(inc_out, full_out, check_visual=True)
        assert ver.ok, f"{tag}: {ver.diffs}"
        return rep

    # Paso 0: composición inicial completa
    snap0 = build_live_snapshot(book, rows, state, size="A5")
    rep0 = run_and_verify("s0", snap0)
    assert rep0.pages_total >= 8 and not rep0.incremental_used

    # Paso 1: edición local en el capítulo 3 sin cambiar su extensión -> reutiliza los otros 3 capítulos
    c3_start = chapters_idx[2]
    delta1 = {"edits": [[c3_start + 1, c3_start + 2, f"C3P0 editado brevemente. {para}"]], "titles": {}, "kinds": [[]], "retype": {}, "heads": []}
    snap1 = build_live_snapshot(book, rows, state, editor_delta=delta1, size="A5")
    rep1 = run_and_verify("s1", snap1)
    assert rep1.incremental_used and rep1.sections_reused >= 3, rep1
    assert rep1.pages_recomputed < rep1.pages_total, rep1

    # Paso 2: inserción grande en el capítulo 1 para cruzar frontera de dígitos (ej. <10 -> >=10 págs.) + recto
    delta2 = {"edits": [[1, 2, "\n\n".join(f"Ampliación {i}. {para}" for i in range(6))]], "titles": {}, "kinds": [[]], "retype": {}, "heads": []}
    snap2 = build_live_snapshot(book, rows, state, editor_delta=delta2, size="A5")
    rep2 = run_and_verify("s2", snap2)
    assert rep2.pages_total > rep1.pages_total

    # Paso 3: cambio global de estilo (invalida globalmente con motivo explícito)
    snap3 = build_live_snapshot(book, rows, dict(state, style="Moderno"), editor_delta=delta2, size="A5")
    rep3 = run_and_verify("s3", snap3)
    assert not rep3.incremental_used and "estilo" in rep3.invalidation_reason.lower(), rep3

    # Paso 4: deshacer volviendo exactamente a snap0 -> cero deriva tras múltiples ediciones
    rep4 = run_and_verify("s4-undo", snap0)
    assert rep4.pages_total == rep0.pages_total

    # Paso 5: muestra provisional rápida de un capítulo (sin inventar numeración definitiva)
    from lnc.motor.typeset.incremental import compose_provisional_chapter
    prov_pages = compose_provisional_chapter(snap0, (chapters_idx[2], chapters_idx[3]), TMP / "prov-c3.pdf")
    assert prov_pages and len(prov_pages) >= 1 and len(prov_pages) < rep0.pages_total


def test_pdf_live_options_preview_apply_cancel_undo_and_export_parity():
    """Fase 6: ajustes en vivo (plantilla, márgenes, fuente, notas), validación, aplicar, cancelar, deshacer y paridad."""
    B = convert.Block
    book = convert.Book(
        "Ensayo Maquetación",
        "Autora",
        b"",
        [
            B("heading", 1, "Capítulo 1: Tipografía"),
            B("p", 1, "El margen interior y el interlineado definen la mancha tipográfica de toda edición impresa. " * 6),
            B("p", 1, 'Una nota al pie<a class="noteref" epub:type="noteref" href="#fn-opt">1</a> en el texto.'),
            B("p", 1, '<aside epub:type="footnote" id="fn-opt"><p>1. Nota comprobada en fase seis.</p></aside>',
              align="note"),
        ],
        [0],
    )
    root, window = visible_window()
    src = TMP / "fase6-maquetacion.pdf"
    doc = pymupdf.open()
    doc.new_page(width=420, height=595).insert_text((42, 72), "Capítulo 1: Tipografía")
    doc.save(src)
    doc.close()
    window.pdf = src
    window.show_book(book)
    ed = window.edit_text()
    try:
        ed.side_tabs.setCurrentIndex(ed.side_tab_index("pdf"))
        assert wait_for(lambda: ed._pdf_ctrl.last_result is not None and not ed._pdf_ctrl.last_result.error, 25)
        initial_rev = ed._pdf_ctrl.last_result.revision

        # 1. Combinación geométrica imposible rechazada con solución automática
        ok, msg, fix = ed.validate_pdf_overrides({
            "pdf_size": "A5", "pdf_margin_inner_mm": 80.0, "pdf_margin_outer_mm": 80.0,
        })
        assert not ok and "área útil" in msg.lower() and fix
        ok_fixed, _, _ = ed.validate_pdf_overrides({"pdf_size": "A5", **fix})
        assert ok_fixed

        # 2. Diálogo en vivo: cambiar plantilla, márgenes, fuente, pie, folio y notas SIN alterar el libro
        dlg = ed.open_pdf_live_options()
        assert dlg is not None
        dlg.size_box.setCurrentIndex(dlg.size_box.findData("B5"))
        dlg.m_top.setValue(24.0)
        dlg.m_bottom.setValue(24.0)
        dlg.m_inner.setValue(22.0)
        dlg.m_outer.setValue(18.0)
        dlg.line_height_spin.setValue(1.5)
        dlg.font_box.setCurrentText("Literata")
        dlg.footer_edit.setText("Edición de prueba")
        dlg.folio_box.setCurrentText("Arriba al exterior")
        dlg.notes_box.setCurrentText("Al pie de la página")
        dlg.gallery_box.setCurrentIndex(1)  # primera plantilla de galería
        assert ed.has_unapplied_pdf_overrides()
        assert "sin aplicar" in dlg.state_label.text().lower()
        assert window.pdf_notes_var.get() == "Como en el EPUB"
        assert window.font_var.get() == "Del lector"
        assert wait_for(lambda: ed._pdf_ctrl.last_result.revision > initial_rev, 25)

        # 3. Cancelar descarta los cambios en vivo sin tocar el libro
        rev_preview = ed._pdf_ctrl.last_result.revision
        dlg._on_cancel()
        assert not ed.has_unapplied_pdf_overrides()
        assert window.pdf_size_var.get() == "A5"
        assert wait_for(lambda: ed._pdf_ctrl.last_result.revision > rev_preview, 25)

        # 4. Aplicar al libro una sola vez (idempotente), verificar paridad con exportación definitiva
        dlg2 = ed.open_pdf_live_options()
        dlg2.size_box.setCurrentIndex(dlg2.size_box.findData("B5"))
        dlg2.m_top.setValue(25.0)
        dlg2.m_bottom.setValue(25.0)
        dlg2.m_inner.setValue(20.0)
        dlg2.m_outer.setValue(16.0)
        dlg2.font_box.setCurrentText("Literata")
        dlg2.notes_box.setCurrentText("Al pie de la página")
        dlg2.footer_edit.setText("Pie de prueba")
        dlg2.gallery_box.setCurrentIndex(1)
        rev_before_apply = ed._pdf_ctrl.last_result.revision
        dlg2._on_apply()
        assert not ed.has_unapplied_pdf_overrides()
        assert window.pdf_size_var.get() == "B5"
        assert window.font_var.get() == "Literata"
        assert window.pdf_notes_var.get() == "Al pie de la página"
        assert window.pdf_footer_var.get() == "Pie de prueba"
        assert not ed.apply_pdf_live_overrides(), "No debe aplicar dos veces un ajuste ya confirmado"
        assert wait_for(
            lambda: (ed._pdf_ctrl.last_result.revision > rev_before_apply
                     and not ed._pdf_ctrl.pending_dirty and not ed._pdf_ctrl.renderer.busy),
            25,
        )

        # Exportación definitiva con el perfil confirmado debe coincidir en dimensiones, páginas y texto
        live_path = Path(ed._pdf_ctrl.last_result.pdf_path)
        export_path = TMP / "fase6-export.pdf"
        chapters, removed, breaks = window.prepare_output()
        state = {name: var.get() for name, var in window.fields().items()}
        state["replacements"], state["alts"], state["template"] = window.replacements, window.alts, window.template
        opts = prepare_pdf_options(state, breaks)
        convert.write_pdf(window.book, chapters, export_path, window.pdf_size_var.get(), removed=removed, **opts)
        with pymupdf.open(live_path) as d_live, pymupdf.open(export_path) as d_exp:
            assert len(d_live) == len(d_exp)
            for p_l, p_e in zip(d_live, d_exp):
                assert abs(p_l.rect.width - p_e.rect.width) < 0.2
                assert abs(p_l.rect.height - p_e.rect.height) < 0.2
                assert " ".join(p_l.get_text().split()) == " ".join(p_e.get_text().split())
            assert "Pie de prueba" in d_exp[0].get_text()

        # 5. Deshacer ajuste devuelve los valores anteriores
        assert ed.undo_pdf_layout_change()
        assert window.pdf_size_var.get() == "A5"
        assert window.font_var.get() == "Del lector"
        assert window.pdf_notes_var.get() == "Como en el EPUB"

        # 6. Volver a aplicar, cerrar editor y reabrirlo -> conserva la configuración confirmada
        dlg2.load_from_editor()
        dlg2.size_box.setCurrentIndex(dlg2.size_box.findData("A6"))
        dlg2.notes_box.setCurrentText("Al pie de la página")
        dlg2._on_apply()
        dlg2.win.close()
        ed.win.done(0)
        ed2 = window.edit_text()
        try:
            assert ed2._default_pdf_size() == "A6"
            assert window.pdf_notes_var.get() == "Al pie de la página"
        finally:
            if not ed2.closed:
                ed2.win.done(0)
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_pdf_live_web_flush_once_and_retry_failed_snapshot():
    from types import SimpleNamespace as Obj
    from unittest.mock import Mock
    from lnc.editor.texteditor.pdf_preview import PdfPreviewMixin, _PdfLiveController
    from lnc.editor.texteditor.web import WebMixin

    editor = Obj(closed=False, web_on=True, web=Obj(loaded=False), current=(0, 2),
                 web_section=(0, 2), web_base=[], web_busy=False, web_pasting=False,
                 _pdf_ctrl=_PdfLiveController(), pdf_tab_shown=lambda: True,
                 _active_pdf_widgets=lambda: [], _pdf_poll_timer=Mock(), take_web=Mock())
    editor.flush_web = WebMixin.flush_web.__get__(editor)
    editor._run_pdf_compose = PdfPreviewMixin._run_pdf_compose.__get__(editor)
    ctrl = editor._pdf_ctrl
    ctrl.renderer = Mock(busy=False)
    editor._ensure_pdf_renderer = lambda: ctrl.renderer
    ctrl.last_result = Obj(page_count=2, provisional=False)
    ctrl.last_content_hash, ctrl.last_options_hash = "old", "A5"
    snap = Obj(content_hash="new", options_hash="A4", origins=[])
    editor._capture_live_snapshot = lambda: (snap, "")
    editor._run_pdf_compose()
    assert ctrl.renderer.request_compose.call_count == 1
    assert (ctrl.last_content_hash, ctrl.last_options_hash) == ("old", "A5")
    ctrl.renderer.busy = True
    editor._run_pdf_compose(force=True)
    assert ctrl.renderer.request_compose.call_count == 1
    ctrl.renderer.busy = False
    PdfPreviewMixin._handle_pdf_composed(editor, Obj(error="fallo"))
    assert ctrl.pending_dirty
    callbacks = []
    editor.web.loaded = True
    editor.web.call = lambda name, done: callbacks.append(done)
    editor._run_pdf_compose()
    callbacks.pop(0)(None)
    callbacks.pop(0)("html")
    assert not callbacks and ctrl.renderer.request_compose.call_count == 2
    editor.take_web.assert_called_once_with("html")


def test_pdf_live_section_boundary_and_append():
    blocks = [convert.Block("p", 1, str(i)) for i in range(4)]
    book = convert.Book("Libro", "", b"", blocks, [])
    sections = [(0, 2), (2, 4)]
    for edit, expected in [([2, 3, "Cambio"], sections[1]), ([2, 2, "Inicio", sections[1]], sections[1]),
                           ([2, 2, "Final", sections[0]], sections[0]), ([4, 4, "Fin"], sections[1])]:
        delta = {"sections": sections, "edits": [edit]}
        snap = build_live_snapshot(book, {}, FIELD_DEFAULTS, editor_delta=delta)
        assert snap.origins[edit[0]].section == expected
        assert snap.section_spans[sections[0]][1] == snap.section_spans[sections[1]][0]


def test_pdf_live_print_utf16_hit_and_selection():
    from types import SimpleNamespace as Obj
    from PySide6.QtGui import QTextDocument
    from lnc.editor.texteditor.print_layout import PrintLayoutMixin

    doc = QTextDocument("a\U0001f600b")
    hit = Obj(kind="p", section=None, sheet_block=0, precision="char", qt_utf16_offset=4)
    frag = Obj(page=0, rect=(0, 0, 10, 10), lines=[])
    live_map = Obj(hit_test=lambda *a, **kw: hit, fragments_for_editor=lambda *a, **kw: [frag])
    ed = Obj(sheet=Obj(document=lambda: doc), current=(0, 1), _current_live_map=lambda: live_map,
             _source_text_for_fragment=None)
    assert PrintLayoutMixin._hit_to_sheet_position(ed, 0, 1, 1)[1] == 4
    cur = QTextCursor(doc)
    cur.setPosition(3)
    cur.setPosition(4, QTextCursor.MoveMode.KeepAnchor)
    assert cur.selectedText() == "b"
    assert PrintLayoutMixin._selection_rects_by_page(ed, cur) == {0: [frag.rect]}


def test_pdf_live_provisional_render_and_revision_cleanup():
    import time
    from lnc.sesion.pdf_live import PdfLiveRenderer

    blocks = [convert.Block("heading", 1, "Primero"), convert.Block("p", 1, "Inicio")]
    blocks += [convert.Block("heading", 2, "Segundo")] + [convert.Block("p", 2, "Fin.") for _ in range(178)]
    book = convert.Book("Libro", "", jpeg(500, 700), blocks, [0, 2])
    rows = {"0": [ON, "Primero", ""], "2": [ON, "Segundo", ""]}
    snap = build_live_snapshot(book, rows, FIELD_DEFAULTS, editor_delta={"sections": [(0, 2), (2, 181)]})
    snap.target_section = (0, 2)
    renderer = PdfLiveRenderer("book")
    try:
        previous = None
        for _ in range(2):
            job, rev, _ = renderer.request_compose(snap)
            provisional = final = None
            progress = []
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and final is None:
                for kind, result in renderer.poll():
                    if kind == "progress":
                        progress.append(result)
                    if kind != "composed":
                        continue
                    assert not result.error and result.job_id == job, result.error
                    if result.provisional:
                        assert progress[-1] == 10
                        provisional = result
                        assert result.revision == -rev
                        if previous:
                            assert not previous.exists()
                        assert renderer.request_render([0], 0.5)
                    else:
                        final = result
                time.sleep(0.02)
            assert provisional and final and final.revision == rev
            assert progress == sorted(set(progress)) and progress[-1] == 98
            assert renderer._provisional_proc.is_alive()
            assert len(list(renderer.session_dir.glob("rev-*"))) == 1
            previous = Path(final.pdf_path).parent
        # Simular el compositor ocupado sin depender de qué proceso termine primero.
        from queue import Queue
        from unittest.mock import patch

        renderer.active_rev = provisional.revision
        renderer._last_result = provisional
        with patch.object(renderer, "_cmd", Queue()) as blocked:
            rid = renderer.request_render([0], 0.5)
            assert rid and blocked.empty()
            deadline = time.monotonic() + 20
            image = None
            while image is None and time.monotonic() < deadline:
                for kind, result in renderer.poll():
                    if kind == "rendered" and result.render_id == rid:
                        image = result
                time.sleep(0.02)
            assert image and not image.error and image.revision == provisional.revision
            assert len(image.rgb_bytes) == image.width * image.height * 3 > 0
        proc = renderer._provisional_proc
    finally:
        renderer.shutdown()
    assert not proc.is_alive() and not renderer.session_dir.exists()
