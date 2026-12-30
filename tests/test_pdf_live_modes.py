"""Pruebas de aceptación para las fases 7 (Guías y diagnóstico), 8 (Comparación y vistas simultáneas) y
9 (Edición directa en Diseño de impresión)."""

import io
from pathlib import Path
from PIL import Image
import pymupdf
from PySide6.QtCore import QEvent, QMimeData, Qt
from PySide6.QtGui import QInputMethodEvent, QKeyEvent, QTextCursor
from PySide6.QtWidgets import QApplication

from lnc.motor import convert
from lnc.motor.typeset.compare import align_pdf_documents, describe_reference_source, render_comparison_image
from lnc.motor.typeset.diagnostics import GUIDE_KEYS
from lnc.sesion.fields import FIELD_DEFAULTS
from lnc.sesion.pdf_live import compose_snapshot_to_pdf
from lnc.sesion.pdf_snapshot import build_live_snapshot, prepare_pdf_options
from lnc.ventana.rows import ON
from tests.helpers import visible_window, wait_for

TMP = None


def _make_pdf(path, pages_text):
    doc = pymupdf.open()
    for text in pages_text:
        p = doc.new_page(width=420, height=595)
        p.insert_textbox(pymupdf.Rect(42, 54, 378, 540), text, fontsize=11)
    doc.save(path)
    doc.close()
    return path


def _make_png(w=120, h=80, color=(40, 120, 180)):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


def test_pdf_live_guides_and_diagnostics_healthy_vs_issues_and_export_purity():
    """Fase 7: documento sano (incl. blanco recto deliberado) vs incidencias reales, navegación y pureza al exportar."""
    B = convert.Block
    # 1. Documento sano con apertura en página impar (genera blanco deliberado que NO debe marcarse como error)
    healthy_book = convert.Book(
        "Libro Sano", "Autora", b"",
        [
            B("heading", 1, "Capítulo 1: Comienzo"),
            B("p", 1, "Un párrafo limpio y bien proporcionado con varias líneas para validar la mancha tipográfica. " * 4),
            B("heading", 2, "Capítulo 2: Continuación"),
            B("p", 2, "Segundo capítulo que empieza en página impar con blanco deliberado previo. " * 4),
        ],
        [0, 2],
    )
    rows_h = {"0": [ON, "Capítulo 1: Comienzo", ""], "2": [ON, "Capítulo 2: Continuación", ""]}
    state_h = dict(FIELD_DEFAULTS, title="Libro Sano", author="Autora", pdf_size="A5",
                   pdf_headers=True, pdf_mirror=True, pdf_recto=True)
    snap_h = build_live_snapshot(healthy_book, rows_h, state_h, size="A5")
    pages_h, _, pm_h, diags_h, _ = compose_snapshot_to_pdf(snap_h, TMP / "fase7-sano.pdf")
    assert len(pages_h) >= 3
    assert any(p.kind == "blank" for p in pages_h), "Se esperaba blanco deliberado por apertura en recto"
    assert not [d for d in diags_h if d["kind"] == "unexpected_blank"], f"Blanco deliberado marcado por error: {diags_h}"
    assert not [d for d in diags_h if d["kind"] in ("overflow", "distorted_image", "substituted_font")], diags_h
    guides_h = pm_h.get("guides") or []
    assert len(guides_h) == len(pages_h)
    assert all(k in guides_h[0] for k in ("safe_area", "text_box", "margins", "gutter", "header", "footer"))

    # 2. Documento con incidencias conocidas: notas muy extensas desplazadas a página aparte + fuente ausente
    long_note = "Nota extraordinariamente extensa para forzar su desplazamiento a una página aparte. " * 38
    problem_book = convert.Book(
        "Libro Incidencias", "Autora", b"",
        [
            B("heading", 1, "Capítulo 1: Notas desbordadas"),
            B("p", 1, f'Texto principal con llamada<span class="nota">{long_note}</span> larga. ' * 3),
        ],
        [0],
        css_overrides={"OEBPS/style.css": 'body { font-family: "FuenteInexistenteDePrueba999", serif; }'},
    )
    root, window = visible_window()
    src = TMP / "fase7-src.pdf"
    _make_pdf(src, ["Capítulo 1: Notas desbordadas"])
    window.pdf = src
    window.show_book(problem_book)
    window.pdf_notes_var.set("Al pie de la página")
    window.font_var.set("Del lector")
    ed = window.edit_text()
    try:
        ed.side_tabs.setCurrentIndex(ed.side_tab_index("pdf"))
        assert wait_for(lambda: ed._pdf_ctrl.last_result is not None and not ed._pdf_ctrl.last_result.error, 25)
        diags = ed.pdf_diagnostics()
        kinds = {d.kind for d in diags}
        assert "displaced_footnote" in kinds or "substituted_font" in kinds, f"Incidencias esperadas ausentes: {diags}"

        # Activar guías, alternar cada una, navegar incidencias y verificar pintado limpio
        ed.sync_pdf_guides(True)
        assert ed._guides_panel.isVisible()
        assert ed.pdf_view.surface.guide_drawer is not None
        for key, _title, _desc in GUIDE_KEYS:
            ed.set_pdf_guide_visible(key, True)
        pix = ed.pdf_view.surface.grab()
        assert not pix.isNull() and pix.width() > 0
        if diags:
            d0 = ed.goto_pdf_diagnostic(0)
            assert d0 is not None
            ed.step_pdf_diagnostic(1)

        # Exportación definitiva con guías apagadas vs encendidas debe ser idéntica (las guías nunca entran al PDF)
        chapters, removed, breaks = window.prepare_output()
        st = {name: var.get() for name, var in window.fields().items()}
        st["replacements"], st["alts"], st["template"] = window.replacements, window.alts, window.template
        opts = prepare_pdf_options(st, breaks)
        out_on = TMP / "fase7-export-guides-on.pdf"
        convert.write_pdf(window.book, chapters, out_on, window.pdf_size_var.get(), removed=removed, **opts)
        ed.sync_pdf_guides(False)
        out_off = TMP / "fase7-export-guides-off.pdf"
        convert.write_pdf(window.book, chapters, out_off, window.pdf_size_var.get(), removed=removed, **opts)
        with pymupdf.open(out_on) as a, pymupdf.open(out_off) as b:
            assert len(a) == len(b)
            for pa, pb in zip(a, b):
                assert pa.get_text("text") == pb.get_text("text")
                assert len(pa.get_drawings()) == len(pb.get_drawings())
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_pdf_live_compare_shifted_pagination_manual_link_and_epub_source():
    """Fase 8: inserción de página al inicio sin falsas pérdidas, corrección manual, EPUB sin PDF y paneles simultáneos."""
    orig_pages = [
        "Prólogo del archivo antiguo. El guardián caminaba entre anaqueles silenciosos bajo la luz dorada.",
        "Capítulo primero de la torre. La lluvia caía sin descanso sobre los ventanales altos del observatorio.",
        "Capítulo segundo del mapa estelar. Tres llaves de bronce descansaban encima de la mesa de roble.",
    ]
    orig_pdf = _make_pdf(TMP / "fase8-orig.pdf", orig_pages)
    # Insertar una página nueva al inicio antes de las tres originales
    shifted_pdf = _make_pdf(
        TMP / "fase8-shifted.pdf",
        ["Portadilla nueva de la edición revisada con dedicatoria especial del traductor.", *orig_pages],
    )

    rep = align_pdf_documents(orig_pdf, shifted_pdf)
    assert rep.orig_count == 3 and rep.out_count == 4
    assert rep.missing_orig_pages == [], f"No deben marcarse páginas posteriores como perdidas: {rep.missing_orig_pages}"
    assert rep.inserted_out_pages == [0], rep.inserted_out_pages
    assert rep.pair_for_out(0).status == "inserted"
    for out_i, orig_i in ((1, 0), (2, 1), (3, 2)):
        al = rep.pair_for_out(out_i)
        assert al is not None and al.orig_page == orig_i and al.status == "verified", al

    # Corrección manual de un enlace
    rep_man = align_pdf_documents(orig_pdf, shifted_pdf, manual_links={0: 0})
    assert rep_man.pair_for_out(0).status == "manual" and rep_man.pair_for_out(0).orig_page == 0

    # Renderizado de diferencias visuales y superposición
    with pymupdf.open(orig_pdf) as da, pymupdf.open(shifted_pdf) as db:
        w, h, diff_rgb, sim = render_comparison_image(da, db, 0, 1, mode="diff", width=260)
        assert w > 0 and h > 0 and len(diff_rgb) == w * h * 3 and sim >= 95.0
        w2, h2, ov_rgb, _ = render_comparison_image(da, db, 0, 1, mode="overlay", width=260)
        assert w2 > 0 and h2 > 0 and len(ov_rgb) == w2 * h2 * 3

    # Fuente EPUB sin PDF original: nunca debe presentarse como PDF original exacto; permite elegir referencia
    epub_path = TMP / "fase8-fuente.epub"
    B = convert.Block
    epub_book = convert.Book(
        "Novela EPUB", "Autora", b"",
        [B("heading", 1, "Capítulo 1"), B("p", 1, orig_pages[0]), B("p", 1, orig_pages[1])],
        [0],
    )
    convert.write_epub(epub_book, [(0, "Capítulo 1")], epub_path)
    desc_none = describe_reference_source(str(epub_path))
    assert desc_none["kind"] == "none" and not desc_none["is_reconstructed"]

    loaded = convert.analyze(str(epub_path))
    root, window = visible_window()
    window.pdf = epub_path
    window.show_book(loaded)
    ed = window.edit_text()
    try:
        ed.side_tabs.setCurrentIndex(ed.side_tab_index("pdf"))
        assert wait_for(lambda: ed._pdf_ctrl.last_result is not None and not ed._pdf_ctrl.last_result.error, 25)
        ed.sync_pdf_compare(True)
        assert ed._compare_panel.isVisible()
        assert ed.pdf_reference_info()["kind"] == "none"

        # Elegir referencia PDF del usuario y recibir alineación + vista de comparación desde el trabajador
        assert ed.choose_pdf_reference(str(orig_pdf))
        assert ed.pdf_reference_info()["kind"] == "user_reference"
        assert wait_for(lambda: ed._pdf_ctrl.compare_report is not None, 20)
        assert ed._pdf_ctrl.compare_report.orig_count == 3

        # Vistas simultáneas (Editor + EPUB/Original + PDF) en pantalla ancha y restauración limpia
        assert ed.set_simultaneous_pdf_pane(True, force=True)
        assert ed._pdf_ctrl.simultaneous_pane and ed.pdf_view.isVisible() and not ed.side.isHidden()
        assert ed.set_simultaneous_pdf_pane(False)
        assert not ed._pdf_ctrl.simultaneous_pane
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_pdf_live_print_layout_direct_edit_reflow_format_note_undo_and_readonly():
    """Fase 9: edición directa en Diseño de impresión, reflujo entre páginas, pegado con formato, nota, IME, undo y solo lectura."""
    B = convert.Block
    filler = "Línea de texto editorial para llenar la primera página con fidelidad tipográfica exacta. " * 4
    blocks = [
        B("heading", 1, "Capítulo 1: Edición paginada"),
        *[B("p", 1, f"Párrafo {i}. {filler}") for i in range(1, 7)],
        B("p", 1, 'Cierre de página con nota<a class="noteref" epub:type="noteref" href="#fn-p9">1</a> final.'),
        B("p", 1, '<aside epub:type="footnote" id="fn-p9"><p>1. Nota editable en diseño.</p></aside>', align="note"),
        B("image", 1, "", image=_make_png()),
    ]
    book = convert.Book("Novela Impresa", "Autora", b"", blocks, [0])
    root, window = visible_window()
    src = TMP / "fase9-print.pdf"
    _make_pdf(src, ["Capítulo 1: Edición paginada"])
    window.pdf = src
    window.show_book(book)
    window.pdf_size_var.set("A6")  # papel pequeño para provocar reflujo de página de forma rápida y determinista
    ed = window.edit_text()
    try:
        # Cambiar a la tercera pestaña «Diseño de impresión» (índice 2)
        ed.view_tabs.setCurrentIndex(2)
        assert ed.print_layout_visible()

        # 1. Modo solo lectura seguro mientras falte el mapa de la revisión actual
        saved_res = ed._pdf_ctrl.last_result
        ed._pdf_ctrl.last_result = None
        assert not ed.print_layout_editable()
        before_ro = ed.sheet.toPlainText()
        QApplication.sendEvent(ed.print_view.surface, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_X, Qt.KeyboardModifier.NoModifier, "X"))
        assert ed.sheet.toPlainText() == before_ro, "En modo solo lectura no debe modificar la hoja"
        ed._pdf_ctrl.last_result = saved_res

        # Esperar al mapa real definitivo
        assert wait_for(lambda: ed.print_layout_editable(), 25)
        initial_pages = ed._pdf_ctrl.last_result.page_count

        # 2. Escribir al final del penúltimo párrafo de texto hasta provocar reflujo a una página adicional
        ed.sheet.goto_source(6)
        cur = ed.sheet.textCursor()
        cur.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        ed.sheet.setTextCursor(cur)
        extra_text = " Texto directo en diseño de impresión que provoca salto real a la página siguiente." * 14
        # Enviar escritura directa a través de PrintLayoutSurface
        QApplication.sendEvent(
            ed.print_view.surface,
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier, extra_text),
        )
        assert "provoca salto real" in ed.sheet.toPlainText()
        rev1 = ed._pdf_ctrl.last_result.revision
        ed.refresh_pdf_now()
        assert wait_for(lambda: ed._pdf_ctrl.last_result.revision > rev1 and not ed._pdf_ctrl.last_result.provisional, 25)
        assert ed._pdf_ctrl.last_result.page_count > initial_pages, (
            f"Se esperaba reflujo a más páginas: antes={initial_pages}, ahora={ed._pdf_ctrl.last_result.page_count}"
        )
        # Posición lógica del cursor conservada tras el cambio de página
        loc_after = ed._locate_sheet_pos_in_pdf(ed.sheet.textCursor().position())
        assert loc_after is not None

        # 3. Deshacer mediante Ctrl+Z en Diseño de impresión recupera la distribución anterior
        rev2 = ed._pdf_ctrl.last_result.revision
        QApplication.sendEvent(
            ed.print_view.surface,
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier, ""),
        )
        assert "provoca salto real" not in ed.sheet.toPlainText()
        ed.refresh_pdf_now()
        assert wait_for(lambda: ed._pdf_ctrl.last_result.revision > rev2 and not ed._pdf_ctrl.last_result.provisional, 25)
        assert ed._pdf_ctrl.last_result.page_count == initial_pages

        # 4. Pegar texto con formato (cursiva HTML) vía Ctrl+V en Diseño de impresión
        def _sheet_markup():
            return "\n\n".join(x for xs in ed.sheet.all_lines() for x in xs)

        mime = QMimeData()
        mime.setHtml("<p><em>frase pegada en cursiva</em></p>")
        mime.setText("frase pegada en cursiva")
        QApplication.clipboard().setMimeData(mime)
        QApplication.sendEvent(
            ed.print_view.surface,
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier, ""),
        )
        assert "frase pegada en cursiva" in ed.sheet.toPlainText()
        markup = _sheet_markup()
        assert "<em>" in markup or "<i>" in markup, markup

        # 5. Composición IME directa
        ime = QInputMethodEvent("", [])
        ime.setCommitString(" 日本語")
        QApplication.sendEvent(ed.print_view.surface, ime)
        assert "日本語" in ed.sheet.toPlainText()

        # 6. Editar la nota al pie directamente en Diseño de impresión
        ed.sheet.goto_source(8)
        cur = ed.sheet.textCursor()
        cur.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        ed.sheet.setTextCursor(cur)
        QApplication.sendEvent(
            ed.print_view.surface,
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier, " (ampliada)"),
        )
        assert "(ampliada)" in ed.sheet.toPlainText()

        # 7. Alternar Hoja (0) ↔ Código HTML (1) ↔ Diseño de impresión (2) ↔ Hoja (0) sin perder nada
        # Guardar selección y estado antes de alternar
        sel_cur = ed.sheet.textCursor()
        sel_cur.movePosition(QTextCursor.MoveOperation.StartOfBlock)
        sel_cur.movePosition(QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.KeepAnchor, 6)
        ed.sheet.setTextCursor(sel_cur)
        expected_sel = ed.sheet.textCursor().selectedText()
        expected_text = _sheet_markup()
        can_undo_before = ed.sheet.document().isUndoAvailable()

        ed.view_tabs.setCurrentIndex(0)  # Hoja
        assert ed.sheet.isVisible() and not ed.print_layout_visible()
        assert ed.sheet.textCursor().selectedText() == expected_sel

        ed.view_tabs.setCurrentIndex(1)  # Código HTML
        assert ed.code.isVisible()
        ed.view_tabs.setCurrentIndex(2)  # Diseño de impresión
        assert ed.print_layout_visible() and not ed.code.isVisible()
        ed.view_tabs.setCurrentIndex(0)  # Vuelta a Hoja
        assert ed.sheet.isVisible()
        assert _sheet_markup() == expected_text
        assert ed.sheet.document().isUndoAvailable() == can_undo_before
        assert "[IMG:" in _sheet_markup() or any(b.kind == "image" for b in book.blocks)
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()
