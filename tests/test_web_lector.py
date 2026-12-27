import json
import zipfile

from lnc.motor import convert
from lnc.ventana.pages import DEVICES

from tests.helpers import (
    SIGIL_PAGE,
    js,
    sigil_epub,
    visible_window,
    wait_for,
    with_chromium,
)

TMP = None


def _epub_with_body(name, body):
    """Copia del EPUB de Sigil sustituyendo el cuerpo de capitulo01.xhtml."""
    src = sigil_epub(TMP / f"base-{name}.epub")
    out = TMP / f"{name}.epub"
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(out, "w") as b:
        for info in a.infolist():
            data = a.read(info)
            if info.filename.endswith("capitulo01.xhtml"):
                data = SIGIL_PAGE.format(title="Capítulo 1", body=body).encode("utf-8")
            b.writestr(info, data)
    return out


def test_editor_epub_device_selector_saves_and_keeps_ratio():
    """Selector «Lector:» en la pestaña EPUB y en «Original» de un EPUB; guarda settings['editor_device'] sin tocar app.device_var,
    mantiene la proporción del dispositivo centrada en el panel y llena el panel con zoom 1×scale en «Libre»."""
    from lnc.ventana import app
    from lnc.util import sidefiles

    body = '<section epub:type="chapter"><h1>Capítulo 1</h1>' + "".join(
        f"<p>Párrafo {n} con bastante texto repetido para comprobar cómo cambia la cuenta de páginas según el lector.</p>"
        for n in range(1, 70)
    ) + "</section>"
    src = _epub_with_body("lector-ratio", body)
    with with_chromium():
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            window.tree.selection_set(str(k))
            window.settings["editor_web"] = False
            initial_window_dev = window.device_var.get()
            ed = app.TextEditor(window, str(k), *window.section_bounds(k))
            root.update()
            ed.win.showNormal()
            ed.win.resize(1366, 760)
            root.update()

            # En «Original» de un EPUB también está
            shown_original = ed.device_box.isVisible()
            labels = [ed.device_combo.itemText(i) for i in range(ed.device_combo.count())]
            keys = [ed.device_combo.itemData(i) for i in range(ed.device_combo.count())]
            initial_editor_dev = ed.epub_device

            # En «Hoja web» sigue oculto
            ed.side_tabs.setCurrentIndex(2)
            root.update()
            hidden_web = not ed.device_box.isVisible()

            # En «EPUB» aparece el selector
            ed.side_tabs.setCurrentIndex(1)
            assert wait_for(lambda: ed.side_web.loads > 0 and ed.side_web.pages > 0, 15), "EPUB no cargó"
            root.update()
            shown_epub = ed.device_box.isVisible()

            # Cambiar a Móvil: guarda en settings, no cambia app.device_var, mantiene proporción 300:560 centrada
            loads = ed.side_web.loads
            ed.device_combo.setCurrentIndex(ed.device_combo.findData("Móvil"))
            assert wait_for(lambda: ed.side_web.loads > loads and ed.side_web.pages > 0, 15), "Móvil no recargó"
            root.update()
            mobile_pages = ed.side_web.pages
            mobile_ratio = ed.side_web.width() / max(ed.side_web.height(), 1)
            expected_mobile = DEVICES["Móvil"][0] / DEVICES["Móvil"][1]
            mobile_centered = abs(ed.side_web.x() - (ed.epub_stage.width() - ed.side_web.width()) // 2) <= 1
            saved_mobile = window.settings.get("editor_device")
            disk_mobile = json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8")).get("editor_device")
            window_dev_untouched = window.device_var.get() == initial_window_dev

            # Cambiar a Tablet: proporción 560:750 y menos páginas que en Móvil
            loads = ed.side_web.loads
            ed.device_combo.setCurrentIndex(ed.device_combo.findData("Tablet"))
            assert wait_for(lambda: ed.side_web.loads > loads and ed.side_web.pages > 0, 15), "Tablet no recargó"
            root.update()
            wait_for(lambda: ed.side_web.pages < mobile_pages, 5)
            tablet_pages = ed.side_web.pages
            tablet_ratio = ed.side_web.width() / max(ed.side_web.height(), 1)
            expected_tablet = DEVICES["Tablet"][0] / DEVICES["Tablet"][1]

            # Cambiar a «Libre»: ocupa todo el contenedor y zoom = 1 × scale
            loads = ed.side_web.loads
            ed.device_combo.setCurrentIndex(ed.device_combo.findData("Libre"))
            assert wait_for(lambda: ed.side_web.loads > loads, 15), "Libre no recargó"
            root.update()
            free_fills = (ed.side_web.width() == ed.epub_stage.width()
                          and ed.side_web.height() == ed.epub_stage.height())
            free_zoom_1 = abs(ed.side_web.zoomFactor() - 1.0) < 0.02
            ed.set_side_zoom(150)
            free_zoom_150 = abs(ed.side_web.zoomFactor() - 1.5) < 0.02
            ed.win.done(0)

            # Al reabrir el editor recuerda settings['editor_device']
            again = app.TextEditor(window, str(k), *window.section_bounds(k))
            remembered = again.epub_device
            again.win.done(0)
        finally:
            window.close()

    assert shown_original and hidden_web and shown_epub, (shown_original, hidden_web, shown_epub)
    assert labels == ["Móvil", "E-reader 6″", "Tablet", "Libre"], labels
    assert keys == ["Móvil", 'E-reader 6"', "Tablet", "Libre"], keys
    assert initial_editor_dev == initial_window_dev, (initial_editor_dev, initial_window_dev)
    assert saved_mobile == "Móvil" and disk_mobile == "Móvil" and window_dev_untouched, (
        saved_mobile, disk_mobile, window_dev_untouched)
    assert abs(mobile_ratio - expected_mobile) < 0.02 and mobile_centered, (
        mobile_ratio, expected_mobile, mobile_centered)
    assert abs(tablet_ratio - expected_tablet) < 0.02, (tablet_ratio, expected_tablet)
    assert tablet_pages < mobile_pages, (tablet_pages, mobile_pages)
    assert free_fills and free_zoom_1 and free_zoom_150, (free_fills, free_zoom_1, free_zoom_150)
    assert remembered == "Libre", remembered


def test_editor_epub_overflow_marks_and_jumps():
    """Un capítulo con tabla de ancho fijo 2000px en Móvil da 1 desborde (contorno rojo discontinuo, aviso visible
    y clic desplaza hasta él); dos elementos anchos dan 2 en plural; un capítulo normal da 0 y oculta el aviso."""
    from lnc.ventana import app

    filler = "".join(f"<p>Párrafo de relleno {n} para empujar la tabla hacia abajo en la pantalla.</p>"
                     for n in range(1, 45))
    body_one = ('<section epub:type="chapter"><h1>Capítulo 1</h1>' + filler
                + '<table style="width:2000px"><tr><td>Columna uno</td><td>Columna dos</td></tr></table></section>')
    body_two = ('<section epub:type="chapter"><h1>Capítulo 1</h1>'
                '<table style="width:2000px"><tr><td>A</td><td>B</td></tr></table>'
                '<div style="width:1800px">Recuadro demasiado ancho</div></section>')
    body_ok = '<section epub:type="chapter"><h1>Capítulo 1</h1><p>Párrafo completamente normal.</p></section>'

    src_one = _epub_with_body("desborde-uno", body_one)
    src_two = _epub_with_body("desborde-dos", body_two)
    src_ok = _epub_with_body("desborde-cero", body_ok)

    with with_chromium() as webview:
        root, window = visible_window()
        try:
            window.settings["editor_web"] = False
            window.settings["editor_device"] = "Móvil"

            # 1) Capítulo con tabla de 2000px -> 1 desborde, contorno rojo discontinuo y clic desplaza a ella
            window.pdf = src_one
            window.show_book(convert.analyze(src_one))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            window.tree.selection_set(str(k))
            ed = app.TextEditor(window, str(k), *window.section_bounds(k))
            ed.side_tabs.setCurrentIndex(1)
            assert wait_for(lambda: ed.side_web.loads > 0 and ed.epub_overflows == 1
                            and ed.overflow_btn.isVisible(), 15), (
                f"no detectó el desborde: count={ed.epub_overflows}, visible={ed.overflow_btn.isVisible()}")
            one_text = ed.overflow_btn.text()
            marked_tag = js(ed.side_web, "document.querySelector('[data-lnc-overflow]')?.tagName?.toLowerCase() || ''")
            outline_style = js(ed.side_web,
                               "getComputedStyle(document.querySelector('[data-lnc-overflow]')).outlineStyle")
            js(ed.side_web, "window.scrollTo(0, 0); true")
            wait_for(lambda: js(ed.side_web, "window.scrollY") == 0, 5)
            ed.overflow_btn.click()
            scrolled = wait_for(lambda: (js(ed.side_web, "window.scrollY") or 0) > 50, 5)
            # Al cambiar de pestaña el aviso se oculta
            ed.side_tabs.setCurrentIndex(0)
            hidden_away = not ed.overflow_btn.isVisible()
            ed.win.done(0)

            # 2) Capítulo normal -> 0 desbordes y botón oculto
            window.pdf = src_ok
            window.show_book(convert.analyze(src_ok))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            window.tree.selection_set(str(k))
            ed = app.TextEditor(window, str(k), *window.section_bounds(k))
            ed.side_tabs.setCurrentIndex(1)
            assert wait_for(lambda: ed.side_web.loads > 0, 15), "capítulo normal no cargó"
            direct_ok = []
            ed.side_web.overflows(direct_ok.append)
            assert wait_for(lambda: direct_ok, 10), "overflows() no respondió"
            ok_hidden = not ed.overflow_btn.isVisible()
            ed.win.done(0)

            # 3) Capítulo con 2 elementos anchos -> 2 en plural
            window.pdf = src_two
            window.show_book(convert.analyze(src_two))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            window.tree.selection_set(str(k))
            ed = app.TextEditor(window, str(k), *window.section_bounds(k))
            ed.side_tabs.setCurrentIndex(1)
            assert wait_for(lambda: ed.side_web.loads > 0 and ed.epub_overflows == 2
                            and ed.overflow_btn.isVisible(), 15), (
                f"no detectó 2 desbordes: count={ed.epub_overflows}")
            two_text = ed.overflow_btn.text()
            ed.win.done(0)
        finally:
            window.close()

    assert "1 elemento se sale del ancho" in one_text, one_text
    assert marked_tag == "table" and outline_style == "dashed", (marked_tag, outline_style)
    assert scrolled and hidden_away, (scrolled, hidden_away)
    assert direct_ok == [0] and ok_hidden, (direct_ok, ok_hidden)
    assert "2 elementos se salen del ancho" in two_text, two_text


def test_editor_epub_long_separator_stays_single_line_without_overflow():
    """En la pestaña EPUB (Chromium) y en la hoja web, separadores muy largos (77 guiones bajos, 42 rombos o 160
    guiones bajos) se muestran en 1 sola línea y no disparan el aviso de desborde horizontal."""
    import pymupdf
    from lnc.ventana import app
    from lnc.editor import websheet
    from tests.helpers import add_page

    B = convert.Block
    book = convert.Book("Separadores", "Autor", b"", [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Como le indicó la diosa, pensó en «Estado» en su mente."),
        B("break", 1, "_" * 77),
        B("p", 1, "【Nombre】 Takumi Iruma"),
        B("break", 1, "◇" * 42),
        B("p", 1, "Segundo bloque."),
        B("break", 1, "_" * 160),
        B("p", 1, "Tercer bloque."),
    ], [0])

    page_html = websheet.page(["[Separador 2]", "[Separador 4]"],
                              {"[Separador 2]": ("", ("_" * 77).encode()),
                               "[Separador 4]": ("", ("◇" * 42).encode())})
    assert "white-space: nowrap" in page_html and 'class="lnc-obj lnc-break"' in page_html and "font-size:" in page_html

    with with_chromium():
        doc = pymupdf.open()
        add_page(doc, 1, [(72, 100, "Capítulo 1", 20, "helv"), (72, 140, "Texto de prueba.", 12, "cour")])
        pdf = TMP / "separadores-web.pdf"
        doc.save(pdf)
        doc.close()
        root, window = visible_window()
        try:
            window.pdf = pdf
            window.separator_var.set("Imagen del original")
            window.show_book(book)
            window.tree.selection_set("0")
            ed = app.TextEditor(window, "0", *window.section_bounds(0))
            ed.side_tabs.setCurrentIndex(1)
            assert wait_for(lambda: ed.side_web.loads > 0, 15), "la vista EPUB no cargó"
            # Probar en tamaño móvil estrecho (300 px) para forzar el peor caso
            loads_before = ed.side_web.loads
            ed.device_combo.setCurrentIndex(ed.device_combo.findData("Móvil"))
            assert wait_for(lambda: ed.side_web.loads > loads_before, 15), "la vista en móvil no recargó"
            raw = js(ed.side_web, """
                JSON.stringify(Array.from(document.querySelectorAll('p.brk')).map(function (el) {
                  var r = document.createRange();
                  r.selectNodeContents(el);
                  return r.getClientRects().length;
                }))
            """)
            ov = []
            ed.side_web.overflows(ov.append)
            assert wait_for(lambda: ov, 10), "overflows() no respondió"
            btn_hidden = not ed.overflow_btn.isVisible()
            ed.win.done(0)

            # También en un EPUB fiel (book.origin): el separador largo con estilo inline no dispara falso desborde
            epub_src = TMP / "separadores-fiel.epub"
            tiny_cover = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 10, 10), False).tobytes("jpeg")
            epub_book = convert.Book("Separadores", "Autor", tiny_cover, book.blocks, [0])
            convert.write_epub(epub_book, [(0, "Capítulo 1")], epub_src, separator="Imagen del original", contents=False)
            faithful_book = convert.analyze(epub_src)
            window.pdf = epub_src
            window.separator_var.set("_" * 160)
            window.show_book(faithful_book)
            k = faithful_book.candidates[0]
            ed_f = app.TextEditor(window, str(k), *window.section_bounds(k))
            ed_f.side_tabs.setCurrentIndex(1)
            assert wait_for(lambda: ed_f.side_web.loads > 0, 15), "la vista EPUB fiel no cargó"
            if ed_f.device_combo.currentData() != "Móvil":
                loads_f = ed_f.side_web.loads
                ed_f.device_combo.setCurrentIndex(ed_f.device_combo.findData("Móvil"))
                assert wait_for(lambda: ed_f.side_web.loads > loads_f, 15), "la vista fiel en móvil no recargó"
            ov_f = []
            ed_f.side_web.overflows(ov_f.append)
            assert wait_for(lambda: ov_f, 10), "overflows() fiel no respondió"
            btn_hidden_f = not ed_f.overflow_btn.isVisible()
            ed_f.win.done(0)
        finally:
            window.close()

    assert raw == "[1,1,1]", raw
    assert ov == [0] and btn_hidden, (ov, btn_hidden)
    assert ov_f == [0] and btn_hidden_f, (ov_f, btn_hidden_f)


def test_editor_epub_device_and_flow_keep_the_place():
    """Cambiar de lector o de desplazamiento en la pestaña EPUB volvía al título (el párrafo del cursor): ahora la vista
    sigue en la parte del capítulo que se leía."""
    from lnc.ventana import app

    body = '<section epub:type="chapter"><h1>Capítulo 1</h1>' + "".join(
        f"<p>Párrafo {n} con bastante texto repetido para que el capítulo ocupe varias páginas del lector.</p>"
        for n in range(1, 250)) + "</section>"
    src = _epub_with_body("lector-sitio", body)
    first_p = ("(function(){var ps=document.querySelectorAll('p');for(var i=0;i<ps.length;i++)"
               "if(window.lncPageOf(ps[i])>=%s)return i;return -1;})()")
    with with_chromium():
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            window.tree.selection_set(str(k))
            window.settings.update(editor_web=False, editor_flow="paginado", editor_device="Tablet")
            ed = app.TextEditor(window, str(k), *window.section_bounds(k))
            root.update()
            ed.win.showNormal()
            ed.win.resize(1366, 760)
            ed.side_tabs.setCurrentIndex(1)
            view = ed.side_web
            assert wait_for(lambda: view.loads > 0 and view.pages > 4, 15), ("EPUB no cargó", view.loads, view.pages)
            wait_for(lambda: False, 1)  # la carga ya marcó el cursor (el título)
            for n in range(1, 4):
                ed.step_page(1)
                wait_for(lambda n=n: view.page_ == n, 5)
            wait_for(lambda: False, 0.5)  # la letra de arriba, ya avisada
            at = view.page_
            seen = js(view, first_p % at)
            places = []
            for combo, key in ((ed.device_combo, "Móvil"), (ed.flow_combo, "continuo")):
                loads = view.loads
                combo.setCurrentIndex(combo.findData(key))
                assert wait_for(lambda loads=loads: view.loads > loads, 15), key
                wait_for(lambda: False, 1)  # la vuelta a su sitio y el recuadro del cursor
                places.append((view.page_, js(view, f"window.lncPageOf(document.querySelectorAll('p')[{seen}])")))
            ed.win.done(0)
        finally:
            window.close()

    assert at == 3 and seen > 0, (at, seen, places)
    for page, of_seen in places:  # el párrafo que se leía, a la vista (o en la página siguiente, si empezaba abajo)
        assert page > 0 and of_seen in (page, page + 1), places


def test_editor_epub_paginated_flow_turns_whole_pages():
    """«Paginado» en la pestaña EPUB: el capítulo en columnas de una pantalla, como un lector; ‹ › y la barra pasan
    de página en página de lado, el párrafo marcado lleva a su página y la elección se recuerda."""
    from lnc.ventana import app

    body = '<section epub:type="chapter"><h1>Capítulo 1</h1>' + "".join(
        f"<p>Párrafo {n} con bastante texto repetido para que el capítulo ocupe varias páginas del lector.</p>"
        for n in range(1, 70)) + "</section>"
    src = _epub_with_body("lector-paginado", body)
    with with_chromium():
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            window.tree.selection_set(str(k))
            window.settings["editor_web"] = False
            window.settings["editor_flow"] = "continuo"
            ed = app.TextEditor(window, str(k), *window.section_bounds(k))
            root.update()
            ed.win.showNormal()
            ed.win.resize(1366, 760)
            ed.side_tabs.setCurrentIndex(1)
            view = ed.side_web
            assert wait_for(lambda: view.loads > 0 and view.pages > 1, 15), "EPUB no cargó"
            labels = [ed.flow_combo.itemText(i) for i in range(ed.flow_combo.count())]
            scrolled_pages = view.pages
            loads = view.loads
            ed.flow_combo.setCurrentIndex(ed.flow_combo.findData("paginado"))
            assert wait_for(lambda: view.loads > loads and view.pages > 0, 15), "Paginado no recargó"
            root.update()
            columns = js(view, "getComputedStyle(document.documentElement).columnFill")
            paged_pages = view.pages
            wide = []
            view.overflows(wide.append)  # el <body> partido en columnas no cuenta como más ancho que el lector
            wait_for(lambda: wide, 5)
            ed.step_page(1)
            wait_for(lambda: js(view, "window.scrollX") > 0, 5)
            second = [js(view, f"window.{name}") for name in ("scrollX", "innerWidth", "scrollY")]
            bar_second = (view.bar.value(), view.bar.pageStep())
            # el último párrafo: su página es la última, y marcarlo la trae entera
            last = js(view, "window.lncPageOf(document.querySelectorAll('p')[document.querySelectorAll('p').length-1])")
            line = js(view, "document.querySelectorAll('p')[document.querySelectorAll('p').length-1].getAttribute('data-lnc')")
            view.mark("", "#ff0000", line=int(line))
            wait_for(lambda: js(view, "Math.round(window.scrollX / window.innerWidth)") == last, 5)
            marked = js(view, "Math.round(window.scrollX / window.innerWidth)")
            # la última página entera, no corrida: con columnas el relleno derecho no daba sitio para llegar
            view.bar.setValue(0)
            root.update()
            view.bar.setValue(view.bar.maximum())
            wait_for(lambda: js(view, "window.scrollX") == last * second[1], 5)
            exact = js(view, "window.scrollX")
            saved = window.settings.get("editor_flow")
            ed.win.done(0)
            again = app.TextEditor(window, str(k), *window.section_bounds(k))
            remembered = (again.flow_combo.currentData(), again.side_web.paginated)
            again.win.done(0)
        finally:
            window.close()

    assert labels == ["Continuo", "Paginado"], labels
    assert columns == "auto" and paged_pages > 1, (columns, paged_pages, scrolled_pages)
    assert wide == [0], wide
    assert second[0] == second[1] and second[2] == 0, second  # una pantalla de lado, nada hacia abajo
    assert bar_second[0] == bar_second[1], bar_second  # la barra cuenta la página como un alto de ventana
    assert last == paged_pages - 1 and marked == last, (last, paged_pages, marked)
    assert exact == last * second[1], (exact, last, second)
    assert saved == "paginado" and remembered == ("paginado", True), (saved, remembered)


def test_editor_epub_device_keeps_the_place_with_a_pdf():
    """Con un PDF (vista sellada por líneas), cambiar de lector en la pestaña EPUB volvía al principio del capítulo
    aunque se leyera más abajo (cada cambio retrocedía un poco): la vista sigue en la parte que se leía."""
    import pymupdf
    from lnc.ventana import app
    from tests.helpers import add_page

    B = convert.Block
    book = convert.Book("Sitio", "Autor", b"", [B("heading", 1, "Capítulo 1")] + [
        B("p", 1, f"Párrafo {n} con bastante texto repetido para que el capítulo ocupe varias páginas del lector.")
        for n in range(1, 250)], [0])
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capítulo 1", 20, "helv"), (72, 140, "Texto de prueba.", 12, "helv")])
    pdf = TMP / "sitio-pdf.pdf"
    doc.save(pdf)
    doc.close()
    first_p = ("(function(){var ps=document.querySelectorAll('p');for(var i=0;i<ps.length;i++)"
               "if(window.lncPageOf(ps[i])>=%s)return i;return -1;})()")
    results = {}
    for flow in ("paginado",):
        with with_chromium():
            root, window = visible_window()
            try:
                window.pdf = pdf
                window.show_book(book)
                window.tree.selection_set("0")
                window.settings.update(editor_web=False, editor_flow=flow, editor_device="Tablet")
                ed = app.TextEditor(window, "0", *window.section_bounds(0))
                root.update()
                ed.win.showNormal()
                ed.win.resize(1366, 760)
                ed.side_tabs.setCurrentIndex(1)
                view = ed.side_web
                assert wait_for(lambda: view.loads > 0 and view.pages > 4, 15), ("EPUB no cargó", view.loads)
                wait_for(lambda: False, 1)
                for n in range(1, 4):
                    ed.step_page(1)
                    wait_for(lambda n=n: view.page_ == n, 5)
                wait_for(lambda: False, 0.5)
                seen = js(view, first_p % view.page_)
                places = []
                for key in ("Móvil", "Tablet", "Libre", "Tablet"):  # varias seguidas: no retrocede
                    loads = view.loads
                    ed.device_combo.setCurrentIndex(ed.device_combo.findData(key))
                    assert wait_for(lambda loads=loads: view.loads > loads, 15), key
                    wait_for(lambda: False, 1.5)
                    places.append((key, view.page_,
                                   js(view, f"window.lncPageOf(document.querySelectorAll('p')[{seen}])")))
                results[flow] = (seen, places)
                ed.win.done(0)
            finally:
                window.close()
    for flow, (seen, places) in results.items():
        assert seen > 0, results
        for _key, page, of_seen in places:
            assert page > 0 and of_seen in (page, page + 1), results


def test_file_window_preview_follows_the_code_line_and_keeps_the_last_good_page():
    """En la ventana de un XHTML del explorador, la vista previa recuadra el elemento de la línea del cursor y un
    clic en ella lleva el cursor a su línea, como la hoja y la pestaña EPUB. Con el XML roto a medio escribir, la
    vista no carga la página de error de Chromium (salía cortada): se queda la última buena, con un aviso."""
    from PySide6.QtGui import QTextCursor
    from tests.helpers import editor_book

    with with_chromium():
        root, window = visible_window()
        editor_book(window)
        window.tree.selection_set("0")
        ed = window.edit_text()
        try:
            ed.toggle_files()
            path = next(p for p, k in ed.file_sections.items() if k == ed.current[0])
            ed.show_file(path)
            win = ed.file_view
            preview, code = win.parts["preview"], win.parts["code"]
            assert wait_for(lambda: preview.loads > 0), "Chromium no cargó el archivo"
            row = next(n for n, line in enumerate(code.code().split("\n")) if "Dos del 1." in line)
            code.setTextCursor(QTextCursor(code.document().findBlockByNumber(row)))
            wait_for(lambda: js(preview, "window.lncMarked ? window.lncMarked.textContent : ''") == "Dos del 1.")
            marked = js(preview, "window.lncMarked ? window.lncMarked.textContent : ''")
            other = next(n for n, line in enumerate(code.code().split("\n")) if "Uno del 1." in line)
            win.parts["clicked"](other)
            moved = code.textCursor().blockNumber()
            loads = preview.loads
            code.setPlainText(code.code().replace("<p>Dos del 1.</p>", "<p>Dos del 1.</b>"))
            wait_for(lambda: win.parts["behind"].isVisibleTo(win), 3)
            behind = win.parts["behind"].isVisibleTo(win) and preview.loads == loads
            kept = js(preview, "document.body.textContent.indexOf('Dos del 1.') >= 0 ? 1 : 0")
            win.on_reject = None  # sin preguntar por lo escrito a medias
            win.close()
        finally:
            ed.win.done(0)
            window.close()
    assert marked == "Dos del 1.", marked
    assert moved == other, (moved, other)
    assert behind and kept == 1, (behind, kept)
