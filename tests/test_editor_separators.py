"""Pruebas del analizador de separadores y párrafos del editor (Diseño → Separadores → Analizar…)."""

import sys
import zipfile

from PySide6.QtCore import QPoint, QTimer
from PySide6.QtGui import QColor, QTextCursor

from lnc.editor import editor
from lnc.editor.texteditor import separators
from lnc.motor import convert
from tests.helpers import JPEG, editor_on, epub_file, faithful_chapters, visible_window, visual_sheet

TMP = None


def test_separator_markup_and_code_roundtrip():
    """<separador> conserva el texto original de cualquier separador y <p> impide que símbolos vuelvan a ser separador."""
    lines = [
        (0, "# Capítulo 1"),
        (1, "<separador>— — —"),
        (2, "* * *"),
        (3, "<p>* * *"),
        (4, "<p>_____"),
        (5, "<separador><b>oOo</b>"),
        (6, "Texto con &lt;separador> literal."),
    ]
    sheet = visual_sheet(lines)
    doc = sheet.document()
    assert editor.is_scene_block(doc.findBlockByNumber(1))
    assert editor.is_scene_block(doc.findBlockByNumber(2))
    assert not editor.is_scene_block(doc.findBlockByNumber(3))
    assert not editor.is_scene_block(doc.findBlockByNumber(4))
    assert editor.is_scene_block(doc.findBlockByNumber(5))
    assert not editor.is_scene_block(doc.findBlockByNumber(6))
    assert not editor._is_text(doc.findBlockByNumber(1))
    assert editor._is_text(doc.findBlockByNumber(3))
    assert editor._is_text(doc.findBlockByNumber(4))

    dumped = sheet.content()
    assert dumped == "\n\n".join(line for _, line in lines), dumped

    # Ida y vuelta en «Código HTML»
    code = editor.to_code(dumped)
    assert '<p class="brk">— — —</p>' in code, code
    assert '<p class="brk">* * *</p>' in code, code
    assert "<p>* * *</p>" in code, code
    assert "<p>_____</p>" in code, code
    assert '<p class="brk"><b>oOo</b></p>' in code, code
    assert editor.from_code(code) == dumped, editor.from_code(code)

    # Restablecer formato o cambiar espaciado en «<p>_____» conserva <p> para que no vuelva a separador
    cur = sheet.textCursor()
    cur.setPosition(doc.findBlockByNumber(4).position())
    sheet.setTextCursor(cur)
    sheet.set_spacing(True, False)
    sheet.set_spacing(False, False)
    sheet.reset_paragraph()
    assert editor.block_lines(doc.findBlockByNumber(4)) == ["<p>_____"]

    # edit_section y write_epub: separadores nuevos adoptan estilo del libro y los párrafos forzados quedan <p>
    book = convert.Book("Novela", "Autor", b"", [convert.Block("heading", 1, "Capítulo 1"),
                                                 convert.Block("p", 1, "Original.")], [0])
    convert.edit_section(book, 0, len(book.blocks), dumped, exact=True)
    kinds = [(b.kind, b.html, b.opening) for b in book.blocks]
    assert kinds[1][:2] == ("break", "— — —"), kinds
    assert kinds[2][:2] == ("break", "* * *"), kinds
    assert kinds[3] == ("p", "* * *", "<p>"), kinds
    assert kinds[4] == ("p", "_____", "<p>"), kinds
    assert kinds[5][:2] == ("break", "<b>oOo</b>"), kinds
    assert kinds[6][0] == "p" and "&lt;separador&gt;" in kinds[6][1], kinds

    styled_out = TMP / "sep_estilo.epub"
    convert.write_epub(book, [(0, "Capítulo 1")], styled_out, separator="❖")
    body = epub_file(styled_out, "OEBPS/sec001.xhtml")
    assert body.count('<p class="brk">❖</p>') == 3, body
    assert "<p>* * *</p>" in body and "<p>_____</p>" in body, body

    orig_out = TMP / "sep_original.epub"
    convert.write_epub(book, [(0, "Capítulo 1")], orig_out, separator="Imagen del original")
    body_orig = epub_file(orig_out, "OEBPS/sec001.xhtml")
    assert '<p class="brk">— — —</p>' in body_orig, body_orig
    assert '<p class="brk"><b>oOo</b></p>' in body_orig, body_orig
    assert "<p>* * *</p>" in body_orig and "<p>_____</p>" in body_orig, body_orig


def test_separator_candidate_heuristics():
    """Detecta los patrones reales de separador y no confunde diálogos silenciosos ni prosa."""
    positives = [
        ("— — —", False), ("---", False), ("═════", False), ("───", False),
        ("oOo", False), ("o0o", False), ("xXx", False), ("~o~", False), ("o o o", False),
        ("— ❖ —", False), ("✿ ✿ ✿", False), ("❄", False), (". . .", False), ("......", False),
        ("°º¤ø,¸¸,ø¤º°", False), ("=== Cambio ===", False), ("* * *", False), ("...", True),
    ]
    for text, centered in positives:
        assert separators.classify_candidate(text, centered), f"Debió detectarse: {text!r}"

    negatives = [
        ("—Hola.", False), ("—¡No!", False), ("—¿Qué?", False), ("—…", False), ("—...", False),
        ("—?!", False), ("«…»", False), ("「…」", False), ("...", False), ("…", False),
        ("?!", False), ("???", False), ("!!!", False), ("o", False), ("1", False),
        ("Era una noche oscura.", False), ("—No puede ser…", False), ("—", False),
    ]
    for text, centered in negatives:
        assert not separators.classify_candidate(text, centered), f"Falso positivo: {text!r}"
    # «000…0!» no casa y no tarda: el patrón de «oOo» retrocedía exponencial (ReDoS, CodeQL)
    import time
    start = time.perf_counter()
    assert not separators._CLASSIC_WORD_SEP.fullmatch("0" * 40 + "!")
    assert time.perf_counter() - start < 0.5


def test_separator_analyzer_groups_variants_and_skips_non_candidates():
    """Agrupa variantes en capítulos abiertos y sin abrir, ignorando recuadros, tablas y <hr/>; los separadores
    dibujados salen por su dibujo, fijos como separador."""
    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Antes del primero."),
        B("p", 1, "— — —"),
        B("p", 1, "Entre escenas."),
        B("p", 1, "Nombre | Valor", align="table-head"),
        B("p", 1, "Nivel | 10", align="table"),
        B("p", 1, "— — —"),  # tras una tabla: prueba que las celdas no desplazan el bloque destino
        B("p", 1, "==========", align="frame:juego"),  # raya dentro de recuadro: no debe salir
        B("break", 1, "", tag="hr"),  # raya HTML: no es separador de escena
        B("break", 1, "", image=JPEG),  # separador dibujado: sale en la lista, pero no pasa a párrafo
        B("p", 1, "—…"),  # diálogo silencioso: no debe salir
        B("p", 1, "Cambio", align="center"),  # línea corta centrada repetida en cap 2
        B("break", 1, "* * *"),
        B("heading", 2, "Capítulo 2"),
        B("p", 2, "Otro capítulo."),
        B("p", 2, "— — —"),
        B("p", 2, "Siguiente."),
        B("p", 2, "Cambio", align="center"),
        B("break", 2, "○○○"),
        B("p", 2, "Texto final."),
        B("p", 2, "* * *", align="center"),  # variante mixta con el separador «* * *» del cap 1
    ]
    _, window, ed = editor_on(blocks, [0, 13])
    try:
        info = separators.analyze_book(ed)
        by_key = {v.key: v for v in info["variants"]}
        assert info["image_breaks"] == 1, info
        drawn = by_key.pop("dibujo:" + convert.image_key(JPEG))  # el adorno dibujado sale, fijo como separador
        assert drawn.label == "Adorno dibujado 1" and drawn.current_role == "separator" and drawn.image == JPEG
        assert set(by_key) == {"— — —", "* * *", "○○○", "Cambio"}, set(by_key)

        assert by_key["— — —"].current_role == "paragraph" and len(by_key["— — —"].occurrences) == 3
        assert by_key["— — —"].chapters_count() == 2
        assert by_key["* * *"].current_role == "mixed" and by_key["* * *"].sep_count == 1 and by_key["* * *"].para_count == 1
        assert by_key["○○○"].current_role == "separator" and len(by_key["○○○"].occurrences) == 1
        assert by_key["Cambio"].current_role == "paragraph" and len(by_key["Cambio"].occurrences) == 2
        # Las variantes mixtas van primero, luego párrafos candidatos, luego separadores
        assert info["variants"][0].key == "* * *"
    finally:
        ed.win.done(0)
        window.close()


def test_separator_dialog_converts_both_ways_with_undo_save_and_reopen():
    """El botón Diseño → Separadores → «Analizar…» abre la ventana modal, aplica decisiones por variante a todo el
    libro, entra en deshacer, guarda en Book.blocks y permite revertir tras reabrir conservando el texto original."""
    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Escena uno."),
        B("p", 1, "Nombre | Valor", align="table-head"),
        B("p", 1, "HP | 100", align="table"),
        B("p", 1, "— — —"),
        B("p", 1, "Escena dos."),
        B("break", 1, "○○○"),
        B("p", 1, "Palabra tachada arriba."),
        B("heading", 2, "Capítulo 2"),
        B("p", 2, "Inicio cap dos."),
        B("p", 2, "— — —"),
        B("p", 2, "Tras separador cap dos."),
        B("break", 2, "○○○"),
        B("p", 2, "Final."),
    ]
    _, window, ed = editor_on(blocks, [0, 8])
    try:
        # El botón está en la pestaña «Diseño»
        diseno_idx = next(i for i in range(ed.ribbon_tabs.count()) if ed.ribbon_tabs.tabText(i) == "Diseño")
        assert ed.separators_btn in ed.ribbon_pages.widget(diseno_idx).findChildren(type(ed.separators_btn))

        seen = {}

        def interact_first():
            win = ed.separators_window
            parts = win.parts
            by_key = {v.key: v for v in parts["analysis"]["variants"]}
            seen["keys"] = set(by_key)
            assert not parts["ok"].isEnabled()
            parts["set_decision"](by_key["— — —"], "separator")
            parts["set_decision"](by_key["○○○"], "paragraph")
            assert parts["ok"].isEnabled() and "4" in parts["ok"].text(), parts["ok"].text()
            seen["preview_para"] = parts["preview"].toPlainText()
            parts["ok"].click()

        QTimer.singleShot(0, interact_first)
        ed.separators_btn.click()

        assert seen["keys"] == {"— — —", "○○○"}, seen
        assert "○○○" in seen["preview_para"], seen

        # Ambos capítulos cambiaron en la sesión (incluido el cap 2 que no se había visitado)
        cap1 = ed.sheet.dumped(ed.pages[(0, 8)]["doc"])
        cap2 = ed.sheet.dumped(ed.pages[(8, 14)]["doc"])
        assert "<separador>— — —" in cap1 and "<p>○○○" in cap1 and "[Separador 6]" not in cap1, cap1
        assert "<separador>— — —" in cap2 and "<p>○○○" in cap2 and "[Separador 12]" not in cap2, cap2

        # Un solo Ctrl+Z en el capítulo 1 deshace ambas conversiones a la vez; Ctrl+Y las rehace
        ed.do("undo")
        undone = ed.sheet.dumped()
        assert "[Separador 6]" in undone and "<separador>— — —" not in undone, undone
        ed.do("redo")
        redone = ed.sheet.dumped()
        assert "<separador>— — —" in redone and "<p>○○○" in redone, redone

        # Aceptar guarda los nuevos bloques en el libro y actualiza la lista de la ventana principal
        ed.save()
        kinds = [(b.kind, b.html, b.opening) for b in window.book.blocks]
        assert sum(1 for k, h, _ in kinds if k == "break" and h == "— — —") == 2, kinds
        assert sum(1 for k, h, op in kinds if k == "p" and h == "○○○" and op == "<p>") == 2, kinds
        tree_titles = [window.tree.set(i, "title") for i in window.tree.get_children()]
        assert any("— — —" in t for t in tree_titles) and not any("○○○" in t for t in tree_titles), tree_titles

        # Reabrir el editor: las variantes conservan su texto exacto y se pueden volver a invertir sin pérdida
        again = window.edit_text()
        try:
            def interact_revert():
                parts = again.separators_window.parts
                by_key = {v.key: v for v in parts["analysis"]["variants"]}
                assert by_key["— — —"].current_role == "separator"
                assert by_key["○○○"].current_role == "paragraph"
                parts["set_decision"](by_key["— — —"], "paragraph")
                parts["set_decision"](by_key["○○○"], "separator")
                parts["ok"].click()

            QTimer.singleShot(0, interact_revert)
            again.separators_dialog()
            again.save()
        finally:
            if not again.closed:
                again.win.done(0)

        restored = [(b.kind, b.html) for b in window.book.blocks]
        assert sum(1 for k, h in restored if k == "p" and h == "— — —") == 2, restored
        assert sum(1 for k, h in restored if k == "break" and h == "○○○") == 2, restored
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_separator_dialog_adds_cursor_paragraph_across_book():
    """«+ Párrafo del cursor» añade una variante personalizada y convierte todas sus repeticiones en el libro."""
    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Primera parte."),
        B("p", 1, "Siguiente escena"),
        B("p", 1, "Segunda parte."),
        B("heading", 2, "Capítulo 2"),
        B("p", 2, "Otra escena."),
        B("p", 2, "Siguiente escena"),
        B("p", 2, "Última parte."),
    ]
    _, window, ed = editor_on(blocks, [0, 4])
    try:
        # Colocar el cursor en «Siguiente escena» (párrafo 2 del capítulo 1)
        cur = ed.sheet.textCursor()
        cur.setPosition(ed.sheet.document().findBlockByNumber(2).position())
        ed.sheet.setTextCursor(cur)

        def interact():
            parts = ed.separators_window.parts
            assert not parts["analysis"]["variants"]
            assert parts["add_cursor"].isEnabled()
            parts["add_cursor"].click()
            by_key = {v.key: v for v in parts["analysis"]["variants"]}
            assert "Siguiente escena" in by_key and len(by_key["Siguiente escena"].occurrences) == 2
            assert not parts["add_cursor"].isEnabled()
            parts["sep_btn"].click()
            assert parts["ok"].isEnabled() and "2" in parts["ok"].text()
            parts["ok"].click()

        QTimer.singleShot(0, interact)
        ed.separators_dialog()

        assert "<separador>Siguiente escena" in ed.sheet.dumped(ed.pages[(0, 4)]["doc"])
        assert "<separador>Siguiente escena" in ed.sheet.dumped(ed.pages[(4, 8)]["doc"])
    finally:
        ed.win.done(0)
        window.close()


def test_separator_dialog_reset_cancel_and_code_view():
    """Restablecer y Cancelar no dejan cambios; abrirlo desde «Código HTML» sincroniza y aplica sin fallar."""
    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Antes."),
        B("p", 1, "oOo"),
        B("p", 1, "Después."),
    ]
    _, window, ed = editor_on(blocks, [0])
    try:
        def cancel_flow():
            parts = ed.separators_window.parts
            var = parts["analysis"]["variants"][0]
            assert var.key == "oOo"
            parts["set_decision"](var, "separator")
            assert parts["reset"].isEnabled() and parts["ok"].isEnabled()
            parts["reset"].click()
            assert not parts["reset"].isEnabled() and not parts["ok"].isEnabled()
            parts["set_decision"](var, "separator")
            parts["cancel"].click()

        QTimer.singleShot(0, cancel_flow)
        ed.separators_dialog()
        assert not ed.dirty() and "oOo" in ed.sheet.dumped() and "<separador>" not in ed.sheet.dumped()

        # Desde la vista «Código HTML»
        ed.view_tabs.setCurrentIndex(1)
        assert ed.code.isVisible()

        def apply_from_code():
            parts = ed.separators_window.parts
            parts["set_decision"](parts["analysis"]["variants"][0], "separator")
            parts["ok"].click()

        QTimer.singleShot(0, apply_from_code)
        ed.separators_dialog()
        assert "<separador>oOo" in ed.sheet.dumped()
    finally:
        ed.win.done(0)
        window.close()


def test_separator_conversion_in_faithful_epub():
    """En un EPUB de entrada (faithful), convertir párrafo ↔ separador genera el XHTML esperado al exportar."""
    B = convert.Block
    seed = convert.Book("Fiel", "Autor", b"", [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Primero."),
        B("p", 1, "— — —"),
        B("p", 1, "Segundo."),
        B("break", 1, "* * *"),
        B("p", 1, "Tercero."),
    ], [0])
    src = TMP / "separadores_fiel.epub"
    convert.write_epub(seed, [(0, "Capítulo 1")], src, contents=False, separator="* * *")
    book = convert.analyze(src)
    _, window = visible_window()
    try:
        window.pdf = src
        window.show_book(book)
        window.tree.selection_set("0")
        ed = window.edit_text()
        try:
            def interact():
                parts = ed.separators_window.parts
                by_key = {v.key: v for v in parts["analysis"]["variants"]}
                assert by_key["— — —"].current_role == "paragraph"
                assert by_key["* * *"].current_role == "separator"
                parts["set_decision"](by_key["— — —"], "separator")
                parts["set_decision"](by_key["* * *"], "paragraph")
                parts["ok"].click()

            QTimer.singleShot(0, interact)
            ed.separators_dialog()
            ed.save()
        finally:
            if not ed.closed:
                ed.win.done(0)

        out = TMP / "separadores_fiel_out.epub"
        convert.write_epub(window.book, faithful_chapters(window.book), out, separator="❖")
        xhtml = epub_file(out, "OEBPS/sec001.xhtml")
        assert "❖" in xhtml, xhtml
        assert "<p>* * *</p>" in xhtml, xhtml
    finally:
        window.close()


def test_separator_dialog_lists_drawn_ornaments_as_fixed_separators():
    """Un libro cuyos separadores son adornos dibujados (Nageki): «Analizar…» los lista agrupados por su dibujo, con
    su número de apariciones, siempre como separador («Párrafo» desactivado) y sin cambios que aplicar."""
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Escena uno."), B("break", 1, "", image=JPEG),
              B("p", 1, "Escena dos."), B("heading", 2, "Capítulo 2"), B("p", 2, "Otra."),
              B("break", 2, "", image=JPEG), B("p", 2, "Fin.")]
    _, window, ed = editor_on(blocks, [0, 4])
    seen = {}
    try:
        def look():
            parts = ed.separators_window.parts
            [drawn] = parts["analysis"]["variants"]
            table = parts["table"]
            seen.update(label=table.item(0, 0).text(), count=table.item(0, 2).text(),
                        para=parts["para_btn"].isEnabled(), summary=parts["summary"].text())
            parts["set_decision"](drawn, "paragraph")  # no se deja: sigue siendo separador
            seen.update(decision=drawn.decision, ok=parts["ok"].isEnabled(), preview=parts["preview"].toPlainText())
            parts["cancel"].click()

        QTimer.singleShot(0, look)
        ed.separators_btn.click()
    finally:
        ed.win.done(0)
        window.close()
    assert seen["label"] == "Adorno dibujado 1" and seen["count"] == "2", seen
    assert not seen["para"] and seen["decision"] == "separator" and not seen["ok"], seen
    assert "no editables" not in seen["summary"] and "2 adornos dibujados" in seen["summary"], seen


def test_manual_separator_as_subtitle_in_editor_window_and_epub():
    """Un separador no se detecta solo como subtítulo, pero el usuario puede marcarlo manualmente como subtítulo
    desde el editor o desde la lista principal; entra en el índice (nav, ncx, Contenido y Títulos) y en el capítulo
    sigue funcionando y pintándose como separador."""
    from lnc.ventana import rows as row_plan
    from lnc.ventana.rows import SEP, SEP_SUB

    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Escena inicial."),
        B("break", 1, "* * *"),
        B("p", 1, "Escena segunda."),
    ]
    _, window, ed = editor_on(blocks, [0])
    try:
        # 1. Por defecto NO se detecta como subtítulo: en la ventana principal es Separador
        assert window.tree.set("2", "inc") == SEP
        assert not window.book.blocks[2].title

        # 2. En el editor, marcar el separador existente como subtítulo e insertar uno nuevo como subtítulo
        doc = ed.sheet.document()
        sep_block = doc.findBlockByNumber(2)
        assert editor.is_separator_block(sep_block)
        assert ed.sheet.set_separator_subtitle("El encuentro", sep_block)
        assert ed.sheet.separator_subtitle(sep_block) == "El encuentro"
        assert editor.is_separator_block(sep_block)

        last_block = doc.findBlockByNumber(3)
        ed.sheet.setTextCursor(QTextCursor(last_block))
        ed.sheet.insert_break(subtitle="Cierre de escena")

        # La hoja pinta la § del margen sin fallar (un error en paintEvent no corta el test solo)
        errors, hook = [], sys.excepthook
        sys.excepthook = lambda *exc: errors.append(repr(exc[1]))
        try:
            ed.sheet.viewport().grab()
        finally:
            sys.excepthook = hook
        assert errors == [], errors
        # El nombre sale al pasar por la § del margen, no sobre el texto
        y = ed.sheet.cursorRect(QTextCursor(sep_block)).center().y()
        assert ed.sheet.subtitle_at(QPoint(10, y)) == "El encuentro"
        assert ed.sheet.subtitle_at(QPoint(ed.sheet.viewport().width() // 2, y)) == ""

        dumped = ed.sheet.content()
        assert '<separador subtitulo="El encuentro">[Separador 2]' in dumped, dumped
        assert '<separador subtitulo="Cierre de escena">* * *' in dumped, dumped

        # Código HTML hace ida y vuelta conservando data-subtitulo
        code = editor.to_code(dumped)
        assert 'data-subtitulo="El encuentro"' in code and 'data-subtitulo="Cierre de escena"' in code, code
        assert editor.from_code(code) == dumped, editor.from_code(code)

        # Navegación → Títulos incluye ambos separadores marcados manualmente
        ed.refresh_marks()
        titles_nav = [label for _, label in ed.nav_entries["Títulos"]]
        assert any("El encuentro" in t for t in titles_nav), titles_nav
        assert any("Cierre de escena" in t for t in titles_nav), titles_nav

        # Aceptar sincroniza la lista de la ventana principal distinguiendo «Sep. + Subtítulo» de «Separador»
        ed.save()
        assert window.tree.set("2", "inc") == SEP_SUB and window.tree.set("2", "title") == "El encuentro"
        assert window.tree.set("4", "inc") == SEP_SUB and window.tree.set("4", "title") == "Cierre de escena"

        # 3. Exportar EPUB: salen en nav.xhtml, toc.ncx y contents.xhtml, y en el capítulo siguen siendo separadores
        chapters, removed, breaks = row_plan.plan(window.book, window.rows())
        out = TMP / "separador_subtitulo.epub"
        convert.write_epub(window.book, chapters, out, removed=removed, breaks=breaks, contents=True, separator="❖")
        sec = epub_file(out, "OEBPS/sec001.xhtml")
        nav = epub_file(out, "OEBPS/nav.xhtml")
        ncx = epub_file(out, "OEBPS/toc.ncx")
        toc = epub_file(out, "OEBPS/contents.xhtml")
        assert sec.count('class="brk"') == 2 and sec.count("❖") == 2, sec
        assert 'id="t2"' in sec and 'id="t4"' in sec, sec
        assert "El encuentro" in nav and "Cierre de escena" in nav, nav
        assert "El encuentro" in ncx and "Cierre de escena" in ncx, ncx
        assert "El encuentro" in toc and "Cierre de escena" in toc, toc
        assert "El encuentro" not in sec  # en el cuerpo del capítulo solo se ve el separador, no un <h2>

        # 4. Desde la ventana principal, alternar un separador entre «Sep. + Subtítulo» y «Separador»
        assert window.cycle("2") == {SEP: SEP_SUB, SEP_SUB: SEP}
        window.set_kind("2", SEP)
        assert window.tree.set("2", "inc") == SEP
        chapters2, removed2, breaks2 = row_plan.plan(window.book, window.rows())
        assert window.book.blocks[2].title == ""
        out2 = TMP / "separador_subtitulo_quitado.epub"
        convert.write_epub(window.book, chapters2, out2, removed=removed2, breaks=breaks2, contents=True, separator="❖")
        nav2 = epub_file(out2, "OEBPS/nav.xhtml")
        assert "El encuentro" not in nav2 and "Cierre de escena" in nav2, nav2

        # 5. En un EPUB fiel de entrada (write_faithful), un separador marcado como subtítulo también entra al índice
        faithful_book = convert.analyze(out2)
        brk_idx = next(k for k, b in enumerate(faithful_book.blocks) if b.kind == "break")
        faithful_book.blocks[brk_idx].title = "Subtítulo fiel"
        out3 = TMP / "separador_subtitulo_fiel.epub"
        convert.write_epub(faithful_book, faithful_chapters(faithful_book), out3, contents=True, separator="❖")
        sec3 = epub_file(out3, "OEBPS/sec001.xhtml")
        nav3 = epub_file(out3, "OEBPS/nav.xhtml")
        ncx3 = epub_file(out3, "OEBPS/toc.ncx")
        assert "❖" in sec3 and "Subtítulo fiel" not in sec3, sec3
        assert "Subtítulo fiel" in nav3 and "Subtítulo fiel" in ncx3, (nav3, ncx3)
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_separator_color_in_epub_svg_line_and_faithful():
    """El color de separadores tiñe símbolos, iconos SVG (sin depender de currentColor en MuPDF), líneas y EPUB fiel."""
    B = convert.Block
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20"><path fill="currentColor" d="M0 0 L20 20 Z"/></svg>'
    book = convert.Book("Novela", "Autor", b"", [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Antes."),
        B("break", 1, "* * *"),
        B("p", 1, "Después."),
    ], [0])
    chapters = [(0, "Capítulo 1")]

    # Validación y normalización de color
    assert convert.separator_color_value("#8B2635") == "#8b2635"
    assert convert.separator_color_value("rojo") == ""
    assert convert.separator_color_value("#123") == ""

    # Sin color (automático): sin reglas extra y el SVG conserva currentColor
    auto_out = TMP / "sep_color_auto.epub"
    convert.write_epub(book, chapters, auto_out, separator="Icono propio", separator_icon=svg, separator_color="")
    assert "p.brk, p.brk *" not in epub_file(auto_out, "OEBPS/style.css")
    assert 'fill="currentColor"' in epub_file(auto_out, "OEBPS/sec001.xhtml")

    # Con color en símbolo, línea e icono SVG propio
    sym_out = TMP / "sep_color_sym.epub"
    convert.write_epub(book, chapters, sym_out, separator="❖", separator_color="#8B2635")
    css = epub_file(sym_out, "OEBPS/style.css")
    assert "p.brk, p.brk * { color: #8b2635 !important; }" in css and "hr.brk { border-top-color: #8b2635; }" in css, css

    # «※» del PDF con su propio color (Kuro no Senki 2: <span style="color: #2e74b5">): el elegido gana igual
    tinted = convert.Book("Novela", "Autor", b"", [
        B("heading", 1, "Capítulo 1"), B("p", 1, "Antes."),
        B("break", 1, '<span style="color: #2e74b5"><b>※</b></span>'), B("p", 1, "Después."),
    ], [0])
    tinted_out = TMP / "sep_color_tinted.epub"
    convert.write_epub(tinted, chapters, tinted_out, separator="Imagen del original", separator_color="#c00000")
    assert "p.brk, p.brk * { color: #c00000 !important; }" in epub_file(tinted_out, "OEBPS/style.css")
    assert "#2e74b5" in epub_file(tinted_out, "OEBPS/sec001.xhtml")  # el texto no se toca: lo tiñe el CSS

    line_out = TMP / "sep_color_line.epub"
    convert.write_epub(book, chapters, line_out, separator="Línea", separator_color="#1a3e8c")
    assert '<hr class="brk"/>' in epub_file(line_out, "OEBPS/sec001.xhtml")
    assert "hr.brk { border-top-color: #1a3e8c; }" in epub_file(line_out, "OEBPS/style.css")

    icon_out = TMP / "sep_color_icon.epub"
    convert.write_epub(book, chapters, icon_out, separator="Icono propio", separator_icon=svg, separator_color="#8b2635")
    icon_sec = epub_file(icon_out, "OEBPS/sec001.xhtml")
    assert 'fill="#8b2635"' in icon_sec and 'fill="currentColor"' not in icon_sec, icon_sec

    # EPUB de entrada (faithful): sin color queda idéntico; con color tiñe tanto el original como rebreak/línea/icono
    base_epub = TMP / "sep_color_base.epub"
    convert.write_epub(book, chapters, base_epub, separator="* * *")
    fbook = convert.analyze(base_epub)
    fchaps = faithful_chapters(fbook)

    f_same = TMP / "sep_color_faithful_same.epub"
    convert.write_epub(fbook, fchaps, f_same, style=convert.ORIGINAL, separator=convert.ORIGINAL, separator_color="")
    with zipfile.ZipFile(base_epub) as z0, zipfile.ZipFile(f_same) as z1:
        assert z0.read("OEBPS/sec001.xhtml") == z1.read("OEBPS/sec001.xhtml")

    f_orig = TMP / "sep_color_faithful_orig.epub"
    convert.write_epub(fbook, fchaps, f_orig, style=convert.ORIGINAL, separator=convert.ORIGINAL, separator_color="#2e5e2e")
    assert "color: #2e5e2e" in epub_file(f_orig, "OEBPS/sec001.xhtml")

    f_line = TMP / "sep_color_faithful_line.epub"
    convert.write_epub(fbook, fchaps, f_line, style=convert.ORIGINAL, separator="Línea", separator_color="#2e5e2e")
    assert "border-top: 1px solid #2e5e2e" in epub_file(f_line, "OEBPS/sec001.xhtml")

    f_icon = TMP / "sep_color_faithful_icon.epub"
    convert.write_epub(fbook, fchaps, f_icon, style=convert.ORIGINAL, separator="Icono propio", separator_icon=svg,
                       separator_color="#2e5e2e")
    f_icon_sec = epub_file(f_icon, "OEBPS/sec001.xhtml")
    assert 'fill="#2e5e2e"' in f_icon_sec and "color: #2e5e2e" in f_icon_sec, f_icon_sec


def test_separator_color_in_editor_design_and_options():
    """Opciones → Aspecto y Editor → Diseño → Separadores cambian, persisten y muestran el color de separadores."""
    import json
    import pymupdf
    from lnc.ventana import app, versions
    B = convert.Block
    book = convert.Book("Novela", "Autor", b"", [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Antes."),
        B("break", 1, "* * *"),
        B("p", 1, "Después."),
    ], [0])
    root, window = visible_window()
    pdf_path = TMP / "sep_color_ui.pdf"
    doc = pymupdf.open()
    doc.new_page()
    doc.save(pdf_path)
    doc.close()
    window.pdf = pdf_path
    window.show_book(book)
    ed = None
    try:
        # 1. Opciones → Aspecto: elegir color, cancelar revierte, aceptar guarda en la revisión
        dlg = window.open_options("Aspecto")
        root.update()
        assert "separator_color" in dlg.parts["widgets"]
        dlg.put("separator_color", "#8b0000")
        assert window.separator_color_var.get() == "#8b0000"
        dlg.parts["cancel"]()
        assert window.separator_color_var.get() == ""

        dlg = window.open_options("Aspecto")
        root.update()
        dlg.put("separator_color", "#1a3e8c")
        dlg.parts["accept"]()
        assert window.separator_color_var.get() == "#1a3e8c"
        saved_rev = json.loads(app._review_path(window.pdf).read_text(encoding="utf-8"))
        assert saved_rev["separator_color"] == "#1a3e8c", saved_rev

        # Comparación de versiones muestra el cambio legible
        diff = versions._data_changes({"separator_color": ""}, {"separator_color": "#1a3e8c"})
        flat = "".join(t for line in diff for t, _ in line)
        assert "Color de separadores" in flat and "#1A3E8C" in flat, flat

        # 2. Editor → Diseño → Separadores: arranca sincronizado, cambia la hoja y la vista previa del analizador
        ed = app.TextEditor(window, "0", *window.section_bounds(0))
        root.update()
        assert ed.sheet.separator_color == "#1a3e8c"
        assert ed.sheet.look.separator_color == "#1a3e8c"
        assert hasattr(ed, "design_separator_color_btn")

        ed.set_design_separator_color("#8b2635")
        root.update()
        assert window.separator_color_var.get() == "#8b2635"
        assert ed.sheet.separator_color == "#8b2635"
        assert ed.sheet.look.separator_color == "#8b2635"
        assert ed.undo_btn.isEnabled()
        assert "Cambios (1)" in ed.changes_btn.text(), ed.changes_btn.text()
        assert any("Color de separadores: #8B2635" in t for _, t in ed.nav_entries["Cambios"]), ed.nav_entries["Cambios"]
        ed.show_all_changes()
        root.update()
        assert ed.changes_window is not None
        from PySide6.QtWidgets import QTextBrowser
        browser = ed.changes_window.findChild(QTextBrowser)
        assert browser is not None and "Diseño del libro" in browser.toPlainText() and "#8B2635" in browser.toPlainText()
        ed.changes_window.close()

        # Ctrl+Z / Ctrl+Y deshacen y rehacen el color de separadores
        ed.do("undo")
        root.update()
        assert window.separator_color_var.get() == "#1a3e8c" and ed.sheet.separator_color == "#1a3e8c"
        assert ed.redo_btn.isEnabled()
        assert ed.changes_btn.text() == "Cambios"
        ed.do("redo")
        root.update()
        assert window.separator_color_var.get() == "#8b2635" and ed.sheet.separator_color == "#8b2635"

        occ = separators.Occurrence((0, 4), "Capítulo 1", 2, 2, 1, True, "* * *", "* * *", "* * *", "* * *")
        prev_html = separators._preview_separator_html(ed, occ)
        assert "color: #8b2635" in prev_html, prev_html

        # Modo oscuro de EPUB y hoja web no pisa el color de separadores
        from lnc.editor import webview
        assert ":not(.brk)" in webview.DARK and ":not(.lnc-sep-color)" in webview.DARK
        assert ":not(.brk)" in webview.SHEET_DARK and ":not(.lnc-break)" in webview.SHEET_DARK

        # Volver a automático
        ed.set_design_separator_color(None)
        root.update()
        assert window.separator_color_var.get() == ""
        assert ed.sheet.separator_color == ""
        assert "color:" not in separators._preview_separator_html(ed, occ)
    finally:
        if ed is not None and not ed.closed:
            ed.win.done(0)
        window.close()


def test_separator_color_tints_drawn_separator_in_sheet():
    """Un separador dibujado (adorno del PDF, Alma en Pena 1) sale en la hoja del color de separadores: al abrir y
    al cambiarlo en «Diseño», no del color del texto del tema."""
    import pymupdf
    from lnc.ventana import app

    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 30, 30), 0)
    pix.set_rect(pix.irect, (255, 255, 255))
    pix.set_rect(pymupdf.IRect(8, 8, 22, 22), (0, 0, 0))  # adorno opaco, negro sobre blanco
    B = convert.Block
    book = convert.Book("Novela", "Autor", b"", [
        B("heading", 1, "Capítulo 1"), B("p", 1, "Antes."),
        B("break", 1, "", pix.tobytes("png")), B("p", 1, "Después."),
    ], [0])
    root, window = visible_window()
    pdf_path = TMP / "sep_color_drawn.pdf"
    doc = pymupdf.open()
    doc.new_page()
    doc.save(pdf_path)
    doc.close()
    window.pdf = pdf_path
    window.show_book(book)
    window.separator_color_var.set("#c00000")

    def ink():
        image = editor.object_image(ed.sheet.document(), 2)
        assert image is not None
        return image.pixelColor(15, 15).name()

    ed = app.TextEditor(window, "0", *window.section_bounds(0))
    try:
        root.update()
        assert ink() == "#c00000", ink()
        ed.set_design_separator_color("#1a3e8c")
        root.update()
        assert ink() == "#1a3e8c", ink()
        ed.set_design_separator_color(None)
        root.update()
        assert ink() == QColor(ed.colors["ink"]).name(), ink()
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_separator_subtitle_uses_svg_icon_in_contents_toc():
    """Un separador con icono propio (o adorno SVG) marcado como «Sep. + Subtítulo» sin nombre manual usa el mismo
    icono SVG en «Contenido» y el símbolo limpio en nav.xhtml / toc.ncx."""
    B = convert.Block
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 10"><path fill="currentColor" d="M0 0h20v10H0z"/></svg>'
    sym = convert.separator_subtitle_label(B("break", 1, ""), "Novela ligera", "Icono propio")
    assert sym == "❖", sym
    book = convert.Book("Novela", "Autor", b"", [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Antes."),
        B("break", 1, "", title=sym),
        B("p", 1, "Después."),
    ], [0])
    out = TMP / "sep_sub_svg.epub"
    convert.write_epub(book, [(0, "Capítulo 1")], out, style="Novela ligera", separator="Icono propio",
                       separator_icon=svg, contents=True, toc_subtitles=True)
    contents_html = epub_file(out, "OEBPS/contents.xhtml")
    nav_html = epub_file(out, "OEBPS/nav.xhtml")
    ncx = epub_file(out, "OEBPS/toc.ncx")
    assert '<svg class="brk-icono"' in contents_html and 'href="sec001.xhtml#t2"' in contents_html, contents_html
    assert "❖" in nav_html and "<svg" not in nav_html, nav_html
    assert "<text>❖</text>" in ncx and "<svg" not in ncx, ncx
