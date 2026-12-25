"""Pruebas de capa semántica, títulos vectoriales, portadillas sin recuadro y recuperación por huecos."""

import ast
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import pymupdf
from PIL import Image

from lnc.motor import convert
from lnc.motor.convert import pdf_headings, pdf_ocr, pdf_title_art, structure
from tests.helpers import add_page, jpeg, line, painted

TMP = None

BODY = line("La viajera cruzo el valle antes de que cayera la noche.", 58)


def _prose(start_y=180):
    return [
        (92, start_y, BODY, 11, "cour"),
        (72, start_y + 14, line("El viento movia los arboles junto al camino viejo.", 60), 11, "cour"),
        (72, start_y + 28, "Al fin llego al pueblo.", 11, "cour"),
    ]


def _save_and_analyze(doc, name):
    path = TMP / f"{name}.pdf"
    with doc:
        doc.save(path)
    return convert.analyze(path)


def _draw_vector_text(page, rect, text, fontsize=20):
    """Pinta text pasado a curvas dentro de rect mediante SVG -> PDF -> show_pdf_page."""
    with pymupdf.open() as src:
        p = src.new_page(width=rect.width, height=rect.height)
        p.insert_text((8, rect.height * 0.78), text, fontsize=fontsize, fontname="hebo")
        svg = p.get_svg_image(text_as_path=True)
    with pymupdf.open("svg", svg.encode("utf-8")) as svg_doc:
        pdf_bytes = svg_doc.convert_to_pdf()
    with pymupdf.open("pdf", pdf_bytes) as vec_doc:
        page.show_pdf_page(rect, vec_doc, 0)


def _borderless_card(labels, dark=True, blobs=()):
    """Portadilla ilustrada sin recuadros lisos: texto directo sobre degradado, rasterizada con PyMuPDF."""
    grad = Image.linear_gradient("L").resize((200, 280))
    if dark:
        r = grad.point(lambda v: 18 + v // 6)
        g = grad.point(lambda v: 22 + v // 6)
        b = grad.point(lambda v: 42 + v // 5)
    else:
        r = grad.point(lambda v: 245 - v // 5)
        g = grad.point(lambda v: 238 - v // 5)
        b = grad.point(lambda v: 225 - v // 6)
    bg = Image.merge("RGB", (r, g, b))
    bg_pix = pymupdf.Pixmap(pymupdf.csRGB, bg.width, bg.height, bg.tobytes(), False)
    ink = (1, 1, 1) if dark else (0.08, 0.08, 0.08)
    with pymupdf.open() as tmp:
        p = tmp.new_page(width=595, height=842)
        p.insert_image(p.rect, pixmap=bg_pix, keep_proportion=False)
        for box, color in blobs:
            p.draw_rect(pymupdf.Rect(box), color=None, fill=color, width=0)
        y = 260
        for text, size in labels:
            p.insert_text((150, y), text, fontsize=size, fontname="hebo", color=ink)
            y += size + 18
        return p.get_pixmap(dpi=150)


def _banner_pixmap(text, width=260, height=52):
    """Banner de título alto (> 3 cuerpos) para probar la recuperación por hueco sin marcador."""
    with pymupdf.open() as tmp:
        p = tmp.new_page(width=width, height=height)
        p.insert_text((12, height * 0.68), text, fontsize=20, fontname="hebo")
        return p.get_pixmap(dpi=250)


def test_structure_chapter_number_and_roles():
    cases = {
        "Capítulo 12": ("chapter", 12.0),
        "Chapter 3: The Dawn": ("chapter", 3.0),
        "Cap. 7": ("chapter", 7.0),
        "Capítulo 5.5": ("chapter", 5.5),
        "Capítulo 5,5": ("chapter", 5.5),
        "Capítulo IV: El bosque": ("chapter", 4.0),
        "Capítulo Uno": ("chapter", 1.0),
        "CAPÍTULO VEINTITRÉS": ("chapter", 23.0),
        "Capítulo Treinta y Dos": ("chapter", 32.0),
        "Capítulo Cien": ("chapter", 100.0),
        "Chapter Twelve": ("chapter", 12.0),
        "Chapter Forty-Two": ("chapter", 42.0),
        "Chapter One Hundred": ("chapter", 100.0),
        "Capítulo Final": ("chapter", None),
        "Capítulo Extra": ("chapter", None),
        "Capítulo Especial": ("chapter", None),
        "Extra": ("extra", None),
        "Especial": ("extra", None),
        "» Capítulo 9 «": ("chapter", 9.0),
        "- Capitulo 2 -": ("chapter", 2.0),
        "Prólogo: El comienzo": ("prologue", None),
        "Epílogo": ("epilogue", None),
        "Interludio 2": ("interlude", 2.0),
        "Parte II": ("part", 2.0),
        "Sin etiqueta de capítulo": None,
        "Cap Ana": None,
    }
    for text, expected in cases.items():
        got = structure.chapter_number(text)
        assert got == expected, (text, got, expected)
        if expected and expected[1] is not None:
            assert isinstance(got[1], float), (text, got)

    assert structure.title_role("Capítulo 1: Inicio") == "chapter"
    assert structure.title_role("Parte 2") == "subpart"
    assert structure.title_role("Personajes") == "front"
    assert structure.title_role("Epílogo") == "back"
    assert structure.title_role("Ilustraciones adicionales") == "art"
    assert structure.title_role("Un título cualquiera") == ""

    # Fuente única: pdf_headings y convert re-exportan los mismos objetos desde structure.
    assert convert.KEYWORDS is structure.KEYWORDS is pdf_headings.KEYWORDS
    assert convert.LABEL_DECOR is structure.LABEL_DECOR is pdf_headings.LABEL_DECOR
    assert convert.HEADING_DECOR is structure.HEADING_DECOR is pdf_headings.HEADING_DECOR

    # structure.py no debe importar pymupdf ni Qt.
    tree = ast.parse(Path(structure.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert not (imported & {"pymupdf", "fitz", "PySide6", "shiboken6"}), imported


def test_structure_number_gaps_and_evidence_why():
    assert structure.number_gaps([(0, "Capítulo 1"), (1, "Capítulo 2"), (2, "Capítulo 4")]) == [
        structure.Gap(1, 2, (3,))
    ]
    # Reinicio de serie (partes/recopilatorio): no es un hueco.
    assert structure.number_gaps([(0, "Capítulo 1"), (1, "Capítulo 2"), (2, "Capítulo 1"), (3, "Capítulo 2")]) == []
    # Decimales y None no rompen la serie entera.
    assert structure.number_gaps([
        (0, "Capítulo 1"), (1, "Capítulo 1.5"), (2, "Capítulo Final"), (3, "Capítulo 2"), (4, "Capítulo 4"),
    ]) == [structure.Gap(3, 4, (3,))]
    # Hasta 3 faltantes es hueco; 5 es otra numeración.
    assert structure.number_gaps([(0, "Capítulo 1"), (1, "Capítulo 5")]) == [structure.Gap(0, 1, (2, 3, 4))]
    assert structure.number_gaps([(0, "Capítulo 1"), (1, "Capítulo 7")]) == []

    ev = (
        structure.Evidence("bookmark", structure.BOOKMARK),
        structure.Evidence("chapter_label", structure.CHAPTER_LABEL),
    )
    decision = structure.StructureDecision("chapter", structure.BOOKMARK + structure.CHAPTER_LABEL, ev)
    assert structure.structure_why(decision.evidence) == "marcador del PDF (+10) · etiqueta de capítulo (+5)"
    assert structure.structure_why((("printed_toc", 7), ("subpart_style", -5))) == (
        "índice impreso (+7) · apartado interno (-5)"
    )


def test_vector_title_in_header_and_card_without_false_separator():
    doc = pymupdf.open()
    p1 = add_page(doc, 1, _prose(180))
    _draw_vector_text(p1, pymupdf.Rect(140, 95, 450, 130), "Capitulo 1: El bosque", fontsize=20)
    p2 = add_page(doc, 2, [])
    _draw_vector_text(p2, pymupdf.Rect(140, 320, 450, 355), "Capitulo 2: El puente", fontsize=20)
    add_page(doc, 3, _prose(140))

    assert len(pdf_title_art.vector_title_bands(doc[0], doc[0].get_drawings(), [], 11, ())) == 1
    assert len(pdf_title_art.vector_title_bands(doc[1], doc[1].get_drawings(), [], 11, ())) == 1

    book = _save_and_analyze(doc, "titulos-vectoriales")
    titles = [convert._plain(book.blocks[k]) for k in book.candidates]
    assert [structure.chapter_number(t) for t in titles] == [("chapter", 1.0), ("chapter", 2.0)], titles
    assert not any(b.kind == "break" for b in book.blocks), [b for b in book.blocks if b.kind == "break"]
    for k in book.candidates:
        assert any(code == "title_art_ocr" for code, _ in book.blocks[k].evidence), book.blocks[k].evidence


def test_vector_title_bands_many_loose_strokes_is_fast():
    with pymupdf.open() as doc:
        page = doc.new_page(width=1200, height=1100)
        shape = page.new_shape()
        for k in range(600):
            x, y = 40 * (k % 25) + 10, 40 * (k // 25) + 10
            shape.draw_rect(pymupdf.Rect(x, y, x + 8, y + 12))
            shape.finish(color=None, fill=(0, 0, 0))
        shape.commit()
        drawings = page.get_drawings()
        assert len(drawings) == 600
        start = perf_counter()
        bands = pdf_title_art.vector_title_bands(page, drawings, [], 11, ())
        elapsed = perf_counter() - start
        assert bands == [], bands
        assert elapsed < 0.3, elapsed


def test_borderless_card_recovered_in_gap_light_and_dark():
    for label, dark in (("claro-sobre-oscuro", True), ("oscuro-sobre-claro", False)):
        card = _borderless_card([("CAPITULO 3", 22), ("El puente de piedra", 18)], dark=dark)
        doc = pymupdf.open()
        add_page(doc, 1, [(72, 100, "Capítulo 1: Alba", 20, "hebo")] + _prose(150))
        add_page(doc, 2, [(72, 100, "Capítulo 2: Niebla", 20, "hebo")] + _prose(150))
        p3 = add_page(doc, 3, [])
        p3.insert_image(p3.rect, pixmap=card, keep_proportion=False)
        add_page(doc, 4, _prose(140))
        add_page(doc, 5, [(72, 100, "Capítulo 4: Final", 20, "hebo")] + _prose(150))

        assert convert.card_title(p3) == ""
        book = _save_and_analyze(doc, f"portadilla-sin-recuadro-{label}")
        titles = [convert._plain(book.blocks[k]) for k in book.candidates]
        assert [structure.chapter_number(t) for t in titles] == [
            ("chapter", 1.0), ("chapter", 2.0), ("chapter", 3.0), ("chapter", 4.0),
        ], (label, titles)
        k3 = book.candidates[2]
        assert book.blocks[k3].page == 3 and book.blocks[k3].opening == convert.HIDDEN_TITLE, book.blocks[k3]
        assert book.blocks[k3 + 1].kind == "image" and book.blocks[k3 + 1].page == 3
        assert any(code == "number_sequence" for code, _ in book.blocks[k3].evidence)
        assert not [i for i in convert.quality_report(book) if i.kind == "gap"]


def test_map_without_chapter_label_in_gap_is_ignored():
    map_pix = _borderless_card(
        [("BOSQUE DEL NORTE", 20), ("PUERTO DEL SUR", 18), ("MONTE GRIS", 18)],
        dark=False,
        blobs=[((60, 520, 240, 660), (0.65, 0.72, 0.58)), ((320, 540, 520, 700), (0.58, 0.68, 0.78))],
    )
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capítulo 1: Alba", 20, "hebo")] + _prose(150))
    add_page(doc, 2, [(72, 100, "Capítulo 2: Niebla", 20, "hebo")] + _prose(150))
    p3 = add_page(doc, 3, [])
    p3.insert_image(p3.rect, pixmap=map_pix, keep_proportion=False)
    add_page(doc, 4, _prose(140))
    add_page(doc, 5, [(72, 100, "Capítulo 4: Final", 20, "hebo")] + _prose(150))

    book = _save_and_analyze(doc, "mapa-trampa-en-hueco")
    titles = [convert._plain(book.blocks[k]) for k in book.candidates]
    assert [structure.chapter_number(t) for t in titles] == [
        ("chapter", 1.0), ("chapter", 2.0), ("chapter", 4.0),
    ], titles
    assert not any(b.kind == "heading" and b.page == 3 for b in book.blocks)


def test_banner_recovered_in_a_gap_longer_than_forty_pages():
    # Azure Sword 2: entre los capítulos 3 y 5 hay 46 páginas; el límite de 40 dejaba el hueco sin buscar
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capítulo 1: Alba", 20, "hebo")] + _prose(150))
    add_page(doc, 2, [(72, 100, "Capítulo 2: Niebla", 20, "hebo")] + _prose(150))
    for n in range(3, 52):
        page = add_page(doc, n, _prose(180))
        if n == 30:
            page.insert_image(pymupdf.Rect(160, 90, 420, 142), pixmap=_banner_pixmap("Capitulo 3: El puente"),
                              keep_proportion=False)
    add_page(doc, 52, [(72, 100, "Capítulo 4: Final", 20, "hebo")] + _prose(150))
    book = _save_and_analyze(doc, "banner-en-hueco-largo")
    assert [(book.blocks[k].page, structure.chapter_number(convert._plain(book.blocks[k]))[1])
            for k in book.candidates] == [(1, 1.0), (2, 2.0), (30, 3.0), (52, 4.0)]

def test_banner_without_bookmark_recovered_in_gap():
    banner = _banner_pixmap("Capitulo 3: El puente")
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capítulo 1: Alba", 20, "hebo")] + _prose(150))
    add_page(doc, 2, [(72, 100, "Capítulo 2: Niebla", 20, "hebo")] + _prose(150))
    p3 = add_page(doc, 3, _prose(180))
    p3.insert_image(pymupdf.Rect(160, 90, 420, 142), pixmap=banner, keep_proportion=False)
    add_page(doc, 4, [(72, 100, "Capítulo 4: Final", 20, "hebo")] + _prose(150))

    book = _save_and_analyze(doc, "banner-en-hueco-sin-marcador")
    titles = [convert._plain(book.blocks[k]) for k in book.candidates]
    assert [structure.chapter_number(t) for t in titles] == [
        ("chapter", 1.0), ("chapter", 2.0), ("chapter", 3.0), ("chapter", 4.0),
    ], titles
    k3 = book.candidates[2]
    assert book.blocks[k3].page == 3
    assert any(code == "title_art_ocr" for code, _ in book.blocks[k3].evidence)
    assert any(code == "number_sequence" for code, _ in book.blocks[k3].evidence)


def test_quality_report_gap_warning_on_unresolved_pdf_and_markdown():
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capítulo 1: Alba", 20, "hebo")] + _prose(150))
    add_page(doc, 2, [(72, 100, "Capítulo 2: Niebla", 20, "hebo")] + _prose(150))
    p3 = add_page(doc, 3, [])
    p3.insert_image(p3.rect, stream=jpeg(300, 420), keep_proportion=False)
    add_page(doc, 4, [(72, 100, "Capítulo 4: Final", 20, "hebo")] + _prose(150))

    book = _save_and_analyze(doc, "hueco-sin-resolver")
    gaps = [i for i in convert.quality_report(book) if i.kind == "gap"]
    assert len(gaps) == 1, gaps
    assert gaps[0].level == "Revisar" and gaps[0].edit is None, gaps[0]
    assert "Falta el capítulo 3" in gaps[0].problem and "ilustración" in gaps[0].problem, gaps[0].problem
    assert "Capítulo 2: Niebla" in gaps[0].problem and "Capítulo 4: Final" in gaps[0].problem, gaps[0].problem

    md_path = TMP / "hueco.md"
    md_path.write_text(
        "# Capítulo 1: Alba\n\nTexto uno.\n\n"
        "# Capítulo 2: Niebla\n\nTexto dos.\n\n"
        "# Capítulo 4: Final\n\nTexto cuatro.\n",
        encoding="utf-8",
    )
    md_book = convert.analyze(md_path)
    md_gaps = [i for i in convert.quality_report(md_book) if i.kind == "gap"]
    assert len(md_gaps) == 1 and md_gaps[0].level == "Revisar" and md_gaps[0].edit is None, md_gaps
    assert "Falta el capítulo 3" in md_gaps[0].problem, md_gaps[0].problem


def test_missing_tessdata_degrades_cleanly_without_inventing_chapter():
    card = _borderless_card([("CAPITULO 3", 22), ("El puente de piedra", 18)], dark=True)
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capítulo 1: Alba", 20, "hebo")] + _prose(150))
    add_page(doc, 2, [(72, 100, "Capítulo 2: Niebla", 20, "hebo")] + _prose(150))
    p3 = add_page(doc, 3, [])
    p3.insert_image(p3.rect, pixmap=card, keep_proportion=False)
    add_page(doc, 4, _prose(140))
    add_page(doc, 5, [(72, 100, "Capítulo 4: Final", 20, "hebo")] + _prose(150))
    # Incluye una lámina extra hecha con painted para asegurar degradación limpia en varias imágenes.
    p6 = add_page(doc, 6, [])
    p6.insert_image(p6.rect, pixmap=painted(60, 80, (90, 100, 110)), keep_proportion=False)

    empty = TMP / "sin-tessdata"
    empty.mkdir(exist_ok=True)
    with patch.object(pdf_ocr, "OCR_DIR", empty), patch.object(
        pymupdf.Pixmap, "pdfocr_tobytes", wraps=pymupdf.Pixmap.pdfocr_tobytes
    ) as spy:
        assert pdf_ocr._ocr(doc[0], doc[0].rect) == ""
        assert pdf_ocr._card_texts(doc[2], [(doc[2].rect, 128)]) == []
        assert pdf_title_art.borderless_card_title(doc[2]) == ""
        assert pdf_ocr.ocr_document(doc) is None
        book = _save_and_analyze(doc, "sin-tessdata")
        assert not spy.called, spy.call_count
    titles = [convert._plain(book.blocks[k]) for k in book.candidates]
    assert [structure.chapter_number(t) for t in titles] == [
        ("chapter", 1.0), ("chapter", 2.0), ("chapter", 4.0),
    ], titles
    assert any(i.kind == "gap" for i in convert.quality_report(book))


def test_printed_toc_offset_recovers_shifted_card_and_ignores_incoherent_toc():
    card = _borderless_card([("EPILOGO", 22), ("El regreso", 18)], dark=True)

    def build(toc_entries, name):
        doc = pymupdf.open()
        # 1: portada; 2: índice impreso; 3-4: preliminares -> capítulos desplazados +4 sobre páginas impresas.
        add_page(doc, 1, [(140, 220, "Mi Novela", 26, "hebo")])
        add_page(doc, 2, [(72, 100, "Contenido", 20, "hebo")] + [
            (72, 150 + 20 * idx, f"{title} .......... {num}", 11, "helv")
            for idx, (title, num) in enumerate(toc_entries)
        ])
        for n in (3, 4):
            p = add_page(doc, n, [])
            p.insert_image(p.rect, pixmap=painted(60, 80, (70 + 20 * n, 80, 90)), keep_proportion=False)
        add_page(doc, 5, [(72, 100, "Prólogo: El comienzo", 20, "hebo")] + _prose(150))
        add_page(doc, 6, [(72, 100, "Capítulo 1: Alba", 20, "hebo")] + _prose(150))
        add_page(doc, 7, [(72, 100, "Capítulo 2: Niebla", 20, "hebo")] + _prose(150))
        p8 = add_page(doc, 8, [])
        p8.insert_image(p8.rect, pixmap=card, keep_proportion=False)
        add_page(doc, 9, _prose(140))
        return _save_and_analyze(doc, name)

    # Desfase coherente de +4: páginas impresas 1, 2, 3 -> PDF 5, 6, 7; Epílogo 4 -> PDF 8.
    shifted = build([
        ("Prólogo: El comienzo", 1),
        ("Capítulo 1: Alba", 2),
        ("Capítulo 2: Niebla", 3),
        ("Epílogo: El regreso", 4),
    ], "toc-desfase-4")
    titles = [(shifted.blocks[k].page, convert._plain(shifted.blocks[k])) for k in shifted.candidates]
    assert [p for p, _ in titles] == [5, 6, 7, 8], titles
    assert structure.chapter_number(titles[-1][1]) == ("epilogue", None), titles
    epi = shifted.blocks[shifted.candidates[-1]]
    assert epi.opening == convert.HIDDEN_TITLE and any(code == "printed_toc" for code, _ in epi.evidence), epi

    # Desfase incoherente (5-1=4, 6-12=-6, 7-30=-23): no se busca por página ni se inserta nada.
    incoherent = build([
        ("Prólogo: El comienzo", 1),
        ("Capítulo 1: Alba", 12),
        ("Capítulo 2: Niebla", 30),
        ("Epílogo: El regreso", 4),
    ], "toc-desfase-incoherente")
    inc_pages = [incoherent.blocks[k].page for k in incoherent.candidates]
    assert inc_pages == [5, 6, 7], [(incoherent.blocks[k].page, convert._plain(incoherent.blocks[k])) for k in incoherent.candidates]
    assert not any(b.kind == "heading" and b.page == 8 for b in incoherent.blocks)


def test_tesseract_c_stderr_noise_is_silenced_only_during_the_scan():
    # «Image too small to scale!!» salía en el stderr de C en 10 libros de la muestra: no son errores
    import subprocess
    import sys
    code = ("import os\nfrom lnc.motor.convert import pdf_ocr\nos.write(2, b'antes ')\n"
            "with pdf_ocr._quiet_c_stderr():\n    os.write(2, b'Image too small to scale!! ')\nos.write(2, b'despues')")
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, cwd=Path(__file__).resolve().parents[1])
    assert run.returncode == 0 and run.stderr == b"antes despues", run.stderr
    with pdf_ocr.ocr_scan(_banner_pixmap("Capitulo 7: Mar", 200, 40)) as scan:
        assert "Capitulo 7" in " ".join(scan[0].get_text().split()).replace("Capítulo", "Capitulo")



def _art_page(doc, title=""):
    page = doc.new_page(width=595, height=842)
    if title:
        page.insert_text((72, 100), title, fontsize=18, fontname="hebo")
    for y in (250, 272, 294):
        page.insert_text((72, y), "Una linea normal con prosa sobre el viaje de los aventureros por el bosque.",
                         fontsize=11)
    return page


def _art_titles(doc, name):
    book = _save_and_analyze(doc, name)
    return [convert._plain(book.blocks[k]) for k in book.candidates]


def test_regression_art_rotated_vector_headings():
    for rotation in (0, 90, 180, 270):
        doc = pymupdf.open()
        page = _art_page(doc)
        _draw_vector_text(page, pymupdf.Rect(140, 95, 450, 130), "Capitulo 1: El bosque")
        page.set_rotation(rotation)
        assert _art_titles(doc, f"curvas-giro-{rotation}") == ["Capítulo 1: El bosque"], rotation


def test_regression_art_repeated_geometry_distinct_glyphs():
    for numbers in ((2, 3, 4), (2, 2, 2)):
        doc = pymupdf.open()
        for n in numbers:
            _draw_vector_text(_art_page(doc), pymupdf.Rect(140, 95, 450, 130), f"Capitulo {n}")
        expected = [f"Capítulo {n}" for n in numbers] if numbers[1] == 3 else []
        assert _art_titles(doc, f"curvas-geometria-{numbers[1]}") == expected


def test_regression_art_midpage_recovery_preserves_order_and_removes_only_its_break():
    doc = pymupdf.open()
    _art_page(doc, "Capitulo 1: El lago")
    page = doc.new_page()
    before, after = "Aqui termina la historia del primer capitulo.", "Aqui comienza la narracion del segundo capitulo."
    page.insert_text((72, 160), before, fontsize=11)
    _draw_vector_text(page, pymupdf.Rect(140, 300, 450, 335), "Capitulo 2: El bosque")
    page.insert_text((72, 430), after, fontsize=11)
    page.insert_text((280, 505), "* * *", fontsize=11)
    _art_page(doc, "Capitulo 3: La casa")
    with patch.object(pdf_title_art, "_band_ink_coverage", wraps=pdf_title_art._band_ink_coverage) as ink:
        book = _save_and_analyze(doc, "curvas-media-pagina")
    assert [(b.kind, b.html) for b in book.blocks if b.page == 2] == [
        ("p", before), ("heading", "Capítulo 2: El bosque"), ("p", after), ("break", "* * *")]
    assert ink.call_count == 1


def test_regression_art_toc_and_ocr_share_one_heading():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Indice", fontsize=18)
    for n in (1, 2, 3):
        page.insert_text((72, 125 + 22 * n), f"Capitulo {n} .... {n + 1}", fontsize=11)
    _art_page(doc, "Capitulo 1: Alba")
    _art_page(doc).insert_image(pymupdf.Rect(160, 90, 420, 142), pixmap=_banner_pixmap("Capitulo 2: El bosque"),
                                keep_proportion=False)
    _art_page(doc, "Capitulo 3: La casa")
    assert _art_titles(doc, "indice-ocr-tilde") == ["Capitulo 1: Alba", "Capítulo 2: El bosque", "Capitulo 3: La casa"]


def test_regression_art_repeated_banner_is_not_a_missing_chapter():
    doc = pymupdf.open()
    _art_page(doc, "Capitulo 1: El bosque")
    _art_page(doc).insert_image(pymupdf.Rect(160, 90, 420, 142), pixmap=_banner_pixmap("Capitulo 1: El bosque"),
                                keep_proportion=False)
    _art_page(doc, "Capitulo 3: La casa")
    assert _art_titles(doc, "repeticion-en-hueco") == ["Capitulo 1: El bosque", "Capitulo 3: La casa"]
    context = ("Capitulo 1: El bosque", "Capitulo 3: La casa")
    for raw in ("Capitulo 9: El bosque", "Capitulo 9: La casa"):
        assert pdf_title_art._renumber_in_gap(raw, context) == raw.replace("Capitulo", "Capítulo")


def test_regression_art_digest_keeps_filtered_banner_pieces_out():
    doc = pymupdf.open()
    page = doc.new_page()
    for y in (120, 142, 164, 300, 322, 344):
        page.insert_text((72, y), BODY, fontsize=11)
    with pymupdf.open() as src:
        p = src.new_page(width=138, height=26)
        p.insert_text((8, 18.72), "Capitulo 2", fontname="hebo", fontsize=16)
        banner = p.get_pixmap(dpi=250)
    dash = pymupdf.Pixmap(pymupdf.csRGB, banner.irect, False)
    dash.clear_with(0)
    page.insert_image(pymupdf.Rect(72, 220, 210, 246), pixmap=banner, keep_proportion=False)
    page.insert_image(pymupdf.Rect(280, 226, 315, 232), pixmap=dash, keep_proportion=False)
    book = _save_and_analyze(doc, "digest-adorno-filtrado")
    assert [b.kind for b in book.blocks] == ["p", "heading", "p"]
    assert book.blocks[1].html == "Capítulo 2"


def test_regression_art_offset_indexes_numbered_candidates():
    blocks = [convert.Block("heading", i + 2, f"Capítulo {i}: Alba") for i in range(1, 101)]
    contents = [(f"Capitulo {i}", i) for i in range(1, 101)]
    with patch.object(pdf_title_art, "_matches_toc_entry", wraps=pdf_title_art._matches_toc_entry) as match:
        assert pdf_title_art._estimate_toc_offset(blocks, set(map(id, blocks)), {}, contents, set()) == 2
        assert match.call_count <= len(blocks)



def test_regression_art_card_detectors_share_one_preview():
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_image(page.rect, pixmap=painted(300, 420, (140, 140, 140)), keep_proportion=False)
        cache = {}
        with patch.object(page, "get_pixmap", wraps=page.get_pixmap) as render:
            assert pdf_title_art.cached_card_title(page, cache) == ""
            assert pdf_title_art.cached_borderless_card_title(page, cache) == ""
        assert render.call_count == 1, render.call_args_list


def test_regression_quiet_c_stderr_thread_safe_closed_and_detached_fd2():
    import subprocess
    import sys

    cwd = Path(__file__).resolve().parents[1]
    # 1) Dos hilos concurrentes no deben dejar fd 2 redirigido a NUL al salir.
    race_code = (
        "import os, threading, time\n"
        "from lnc.motor.convert import pdf_ocr\n"
        "b = threading.Barrier(2)\n"
        "def t1():\n"
        "    with pdf_ocr._quiet_c_stderr():\n"
        "        b.wait(); time.sleep(0.08)\n"
        "def t2():\n"
        "    b.wait()\n"
        "    with pdf_ocr._quiet_c_stderr():\n"
        "        time.sleep(0.15)\n"
        "a, c = threading.Thread(target=t1), threading.Thread(target=t2)\n"
        "a.start(); c.start(); a.join(); c.join()\n"
        "os.write(2, b'VIVO')\n"
    )
    run_race = subprocess.run([sys.executable, "-c", race_code], capture_output=True, cwd=cwd)
    assert run_race.returncode == 0 and run_race.stderr == b"VIVO", (run_race.returncode, run_race.stderr)

    # 2) sys.stderr cerrado no debe lanzar ValueError en flush().
    closed_code = (
        "import os, sys\n"
        "from lnc.motor.convert import pdf_ocr\n"
        "f = open(os.devnull, 'w'); f.close(); sys.stderr = f\n"
        "with pdf_ocr._quiet_c_stderr():\n"
        "    pass\n"
    )
    run_closed = subprocess.run([sys.executable, "-c", closed_code], capture_output=True, cwd=cwd)
    assert run_closed.returncode == 0, run_closed.stderr

    # 3) Sin sys.stderr (GUI console=False), un archivo abierto en fd 2 no debe perder datos hacia NUL.
    reused_path = TMP / "reused_fd2.txt"
    reused_code = (
        f"import os, sys\nfrom pathlib import Path\nfrom lnc.motor.convert import pdf_ocr\n"
        f"sys.stderr = None\nos.close(2)\n"
        f"f = open({str(reused_path)!r}, 'wb', buffering=0)\n"
        f"assert f.fileno() == 2\n"
        f"f.write(b'A|')\n"
        f"with pdf_ocr._quiet_c_stderr():\n"
        f"    f.write(b'B|')\n"
        f"f.write(b'C')\nf.close()\n"
    )
    run_reused = subprocess.run([sys.executable, "-c", reused_code], capture_output=True, cwd=cwd)
    assert run_reused.returncode == 0, run_reused.stderr
    assert reused_path.read_bytes() == b"A|B|C", reused_path.read_bytes()


def test_regression_english_word_numbers_in_card_labels_and_chapter_number():
    box = pymupdf.Rect(100, 100, 400, 140)
    sub = pymupdf.Rect(100, 150, 400, 185)
    cases = [
        ([(box, 230, "CHAPTER TWO"), (sub, 230, "THE BRIDGE")], "Chapter 2: The bridge", ("chapter", 2.0)),
        ([(box, 230, "CHAPTER THREE")], "Chapter 3", ("chapter", 3.0)),
        ([(box, 230, "CHAPTER TWENTY-ONE"), (sub, 230, "DAWN")], "Chapter 21: Dawn", ("chapter", 21.0)),
        ([(box, 230, "CHAPTER TWENTY TWO")], "Chapter 22", ("chapter", 22.0)),
        ([(box, 230, "CHAPTER THIRTY")], "Chapter 30", ("chapter", 30.0)),
    ]
    for labels, expected_title, expected_num in cases:
        got = pdf_ocr._parse_card_labels(labels, 595)
        assert got == expected_title, (labels, got, expected_title)
        assert structure.chapter_number(got) == expected_num, (got, structure.chapter_number(got))
    # Megami 2: índice dibujado, un nombre por recuadro, del que el OCR solo lee la etiqueta del último
    drawn = [(box + (0, 60 * n, 0, 60 * n), 36, text) for n, text in enumerate(
        ["El Mundo de los Demonios", "La Marca De Una Santa", "La Santa No Puede Morir", "Epílogo", "El Valle Dormido"])]
    assert pdf_ocr._parse_card_labels(drawn, 595) == "" != pdf_ocr._parse_card_labels(drawn[2:], 595)
    drawn[3] = (*drawn[3][:2], "CAPÍTULO 5")  # con su número es una portadilla con carteles encima
    assert pdf_ocr._parse_card_labels(drawn, 595) == "Capítulo 5: El Valle Dormido"
    assert convert.numbered("Chapter Three: The Bridge") == "Chapter 3: The Bridge"
    assert convert.numbered("Chapter Twenty-One: Dawn") == "Chapter 21: Dawn"


def test_regression_rotated_card_title_and_borderless_share_reading_space():
    from tests.test_pdf_structure_stress import _flat_box_card_jpeg

    flat_bytes = _flat_box_card_jpeg([
        ((160, 260, 500, 320), (235, 235, 235), "CAPÍTULO 3", 34, (20, 20, 20)),
        ((160, 326, 660, 386), (235, 235, 235), "EL PUENTE", 32, (20, 20, 20)),
    ], quality=75)
    borderless_pix = _borderless_card([("CAPÍTULO 3", 22), ("El puente", 18)], dark=True)
    for rot in (90, 180, 270):
        with pymupdf.open() as doc:
            p1 = doc.new_page(width=595, height=842)
            p1.insert_image(p1.rect, stream=flat_bytes, keep_proportion=False)
            p1.set_rotation(rot)
            got_flat = pdf_ocr.card_title(p1)
            assert structure.chapter_number(got_flat) == ("chapter", 3.0), (rot, got_flat)

            p2 = doc.new_page(width=595, height=842)
            p2.insert_image(p2.rect, pixmap=borderless_pix, keep_proportion=False)
            p2.set_rotation(rot)
            cache = {}
            assert pdf_title_art.cached_card_title(p2, cache) == ""
            got_borderless = pdf_title_art.cached_borderless_card_title(p2, cache)
            assert structure.chapter_number(got_borderless) == ("chapter", 3.0), (rot, got_borderless)


def test_regression_art_two_line_vector_title_keeps_ocr_evidence_and_tail_recovery():
    doc = pymupdf.open()
    p1 = doc.new_page()
    _draw_vector_text(p1, pymupdf.Rect(140, 80, 320, 112), "Capitulo 1", fontsize=20)
    _draw_vector_text(p1, pymupdf.Rect(140, 118, 380, 150), "El bosque", fontsize=20)
    p1.insert_text((72, 200), BODY, fontsize=11)
    p2 = doc.new_page()
    p2.insert_image(pymupdf.Rect(160, 90, 420, 142), pixmap=_banner_pixmap("Capitulo 2: La torre"), keep_proportion=False)
    p2.insert_text((72, 200), BODY, fontsize=11)
    book = _save_and_analyze(doc, "vector-dos-lineas-cola")
    titles = [convert._plain(book.blocks[k]) for k in book.candidates]
    assert [structure.chapter_number(t) for t in titles] == [("chapter", 1.0), ("chapter", 2.0)], titles
    assert any(code == "title_art_ocr" for code, _ in book.blocks[book.candidates[0]].evidence), book.blocks[book.candidates[0]].evidence


def test_regression_art_distinct_unnumbered_interludes_do_not_collide_in_toc():
    card_int2 = _borderless_card([("INTERLUDIO", 22), ("El despertar", 18)], dark=True)
    doc = pymupdf.open()
    p_toc = doc.new_page()
    p_toc.insert_text((72, 100), "Contenido", fontsize=20, fontname="hebo")
    p_toc.insert_text((72, 140), "Capítulo 1: Alba .......... 2", fontsize=11)
    p_toc.insert_text((72, 160), "Interludio: La sombra .......... 3", fontsize=11)
    p_toc.insert_text((72, 180), "Capítulo 2: Niebla .......... 4", fontsize=11)
    p_toc.insert_text((72, 200), "Interludio: El despertar .......... 5", fontsize=11)
    for title in ("Capítulo 1: Alba", "Interludio: La sombra", "Capítulo 2: Niebla"):
        p = doc.new_page()
        p.insert_text((72, 100), title, fontsize=20, fontname="hebo")
        p.insert_text((72, 150), BODY, fontsize=11)
    p5 = doc.new_page()
    p5.insert_image(p5.rect, pixmap=card_int2, keep_proportion=False)
    p6 = doc.new_page()
    p6.insert_text((72, 150), BODY, fontsize=11)
    book = _save_and_analyze(doc, "dos-interludios-toc")
    pages = [book.blocks[k].page for k in book.candidates]
    assert pages == [2, 3, 4, 5], [(book.blocks[k].page, convert._plain(book.blocks[k])) for k in book.candidates]


def test_regression_art_insert_position_uses_lines_after_resplit():
    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1: Inicio", rect=(72, 80, 300, 105)),
        B("p", 2, "Párrafo partido por resplit antes del título.", rect=(), lines=((2, 72, 120, 500, 140, 45),)),
        B("p", 2, "Párrafo después del título.", rect=(72, 400, 500, 430)),
        B("heading", 3, "Capítulo 3: Fin", rect=(72, 80, 300, 105)),
    ]
    page = pymupdf.open().new_page()
    assert pdf_title_art._insert_position(blocks, pymupdf.Rect(140, 300, 450, 335), 1, 3, page) == 2


def test_regression_art_image_rect_compared_unrotated_on_rotated_page():
    # Las imágenes guardan su rect girado (_shown); los banners y bandas van sin girar.
    from lnc.motor.convert.pdf_pictures import _shown
    for rot in (0, 90, 180, 270):
        page = pymupdf.open().new_page(width=400, height=600)
        page.set_rotation(rot)
        info = {"bbox": (50, 300, 250, 350)}
        image = convert.Block("image", 1, rect=tuple(_shown(page, info)))
        got = pdf_title_art._reading_rect(page, image)
        assert all(abs(a - b) < 0.01 for a, b in zip(got, info["bbox"])), (rot, got)
        text = convert.Block("p", 1, "x", rect=(50, 300, 250, 350))
        assert tuple(pdf_title_art._reading_rect(page, text)) == (50, 300, 250, 350)


def test_regression_art_repeated_subparts_per_family_in_pdf_and_docx():
    titles = [(0, "Acto 1"), (1, "Parte 1"), (2, "Acto 1"), (3, "Parte 2")]
    assert pdf_headings.repeated_subparts(titles) == {0, 2}
    assert pdf_headings.repeated_subparts([(0, "Parte 1"), (1, "Parte 2")]) == set()
    assert pdf_headings.repeated_subparts([(0, "Sección 1"), (1, "Seccion 1")]) == {0, 1}


def test_regression_art_gap_recovers_small_banner_only_divider_page():
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 100), "Capítulo 1: Alba", fontsize=20, fontname="hebo")
    p1.insert_text((72, 160), BODY, fontsize=11)
    p2 = doc.new_page()
    p2.insert_image(pymupdf.Rect(160, 350, 420, 402), pixmap=_banner_pixmap("Capitulo 2: El puente"), keep_proportion=False)
    p3 = doc.new_page()
    p3.insert_text((72, 100), "Capítulo 3: Fin", fontsize=20, fontname="hebo")
    p3.insert_text((72, 160), BODY, fontsize=11)
    book = _save_and_analyze(doc, "banner-pequeno-separadora-en-hueco")
    titles = [convert._plain(book.blocks[k]) for k in book.candidates]
    assert [structure.chapter_number(t) for t in titles] == [
        ("chapter", 1.0), ("chapter", 2.0), ("chapter", 3.0),
    ], titles


def test_regression_art_tail_recovers_multiple_consecutive_art_chapters():
    doc = pymupdf.open()
    p1 = doc.new_page()
    _draw_vector_text(p1, pymupdf.Rect(140, 95, 450, 132), "Capitulo 1: Inicio", fontsize=20)
    p1.insert_text((72, 200), BODY, fontsize=11)
    for n, name in ((2, "El bosque"), (3, "La torre"), (4, "El puente")):
        p = doc.new_page()
        p.insert_image(pymupdf.Rect(160, 90, 420, 142), pixmap=_banner_pixmap(f"Capitulo {n}: {name}"), keep_proportion=False)
        p.insert_text((72, 200), BODY, fontsize=11)
    book = _save_and_analyze(doc, "cola-varios-capitulos-arte")
    titles = [convert._plain(book.blocks[k]) for k in book.candidates]
    assert [structure.chapter_number(t) for t in titles] == [
        ("chapter", 1.0), ("chapter", 2.0), ("chapter", 3.0), ("chapter", 4.0),
    ], titles


def test_structure_art_two_illustrated_interludes():
    doc = pymupdf.open()
    toc = doc.new_page()
    toc.insert_text((72, 100), "Contenido", fontsize=20)
    titles = ["Capitulo 1: Alba", "Interludio: Norte", "Capitulo 2: Luz", "Interludio: Sur"]
    for n, title in enumerate(titles):
        toc.insert_text((72, 140 + 20 * n), f"{title} .......... {n + 2}", fontsize=11)
    for title in titles:
        page = doc.new_page()
        if title.startswith("Interludio"):
            page.insert_image(page.rect, pixmap=_borderless_card([(title.upper(), 22)]), keep_proportion=False)
        else:
            page.insert_text((72, 100), title, fontsize=20, fontname="hebo")
            page.insert_text((72, 150), BODY, fontsize=11)
    doc.new_page().insert_text((72, 150), BODY, fontsize=11)
    book = _save_and_analyze(doc, "interludios-en-arte")
    assert [book.blocks[k].page for k in book.candidates] == [2, 3, 4, 5]


def test_structure_english_compounds():
    box = pymupdf.Rect(100, 100, 400, 140)
    for word, n in (("Thirty-One", 31), ("Forty Two", 42), ("One Hundred", 100)):
        title = f"Chapter {word}"
        assert convert.numbered(title + ": Dawn") == f"Chapter {n}: Dawn"
        assert structure.chapter_number(title) == ("chapter", n)
        assert pdf_ocr._parse_card_labels([(box, 230, title.upper())], 595) == f"Chapter {n}"
    assert pdf_ocr._parse_card_labels([(box, 230, "CHAPTER 1.5")], 595) == "Chapter 1.5"
