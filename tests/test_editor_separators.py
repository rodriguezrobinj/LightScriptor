"""Pruebas del analizador de separadores y párrafos del editor (Diseño → Separadores → Analizar…)."""

import zipfile

from PySide6.QtCore import QTimer
from PySide6.QtGui import QTextCursor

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
