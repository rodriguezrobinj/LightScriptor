"""Casos límite de títulos, portadillas y geometría del motor de PDF."""

import sys
from time import process_time
from timeit import repeat
from types import SimpleNamespace
from unittest.mock import patch

import pymupdf

from lnc.motor import convert
from lnc.motor.convert import pdf_layout, pdf_structure_blocks, pdf_structure_rows, pdf_tables
from tests.helpers import line, painted

TMP = None

BODY = line("La viajera regresó al pueblo y encontró la casa vacía.", 64)
PROSE = (180, BODY, 11)
FIRST = (120, "Capitulo 1: Alba", 20)
SECOND = (350, "Capitulo 2: Noche", 20)


def _pdf(*pages, toc=()):
    # Sin la cabecera ni el pie de add_page para aislar las reglas de margen y de notas.
    doc = pymupdf.open()
    for rows in pages:
        page = doc.new_page()
        for y, text, size in rows:
            page.insert_text((72, y), text, fontsize=size)
    if toc:
        doc.set_toc(list(toc))
    return doc


def _read(doc, name):
    path = TMP / f"{name}.pdf"
    with doc:
        doc.save(path)
    return convert.analyze(path)


def _titles(book):
    return [convert._plain(book.blocks[k]) for k in book.candidates]


def _banner(n):
    with pymupdf.open() as doc:
        page = doc.new_page(width=240, height=28)
        page.insert_text((15, 20), f"Capitulo {n}: Alba", fontsize=18, fontname="hebo")
        return page.get_pixmap(dpi=250)


def _banners(numbers):
    doc = _pdf(*[[PROSE] for _ in numbers])
    for page, n in zip(doc, numbers):
        page.insert_image(pymupdf.Rect(177, 100, 417, 128), pixmap=_banner(n), keep_proportion=False)
    return doc


def test_pdf_note_rule_can_leave_no_body_rows():
    doc = _pdf([(600, BODY, 11)])
    doc[0].draw_line((72, 550), (155, 550))
    book = _read(doc, "solo-nota")
    assert len(book.blocks) == 1 and BODY in book.blocks[0].html
    assert book.blocks[0].kind == "p" and not book.candidates


def test_pdf_two_chapter_bookmarks_on_one_page():
    rows = [FIRST, PROSE, SECOND, (420, BODY, 11)]
    doc = _pdf(rows, toc=[[1, FIRST[1], 1], [1, SECOND[1], 1]])
    assert _titles(_read(doc, "dos-marcadores")) == [FIRST[1], SECOND[1]]
    doc = _pdf(rows, toc=[[1, SECOND[1], 1]])
    assert _titles(_read(doc, "segundo-marcador")) == [SECOND[1]]


def test_pdf_adjacent_chapter_labels_do_not_name_one_another():
    for marked in (True, False):
        titles = ["Capitulo 1", "Capitulo 2"]
        rows = [(120, titles[0], 20), (150, titles[1], 20), PROSE]
        doc = _pdf(rows, toc=[[1, t, 1] for t in titles] if marked else [])
        assert _titles(_read(doc, f"etiquetas-contiguas-{marked}")) == titles


def test_pdf_secondary_bookmark_does_not_hide_numbered_chapter():
    third = (120, "Capitulo 3: Fin", 20)
    doc = _pdf([FIRST, PROSE], [(120, SECOND[1], 20), (150, "El viaje", 14), PROSE], [third, PROSE],
               toc=[[1, FIRST[1], 1], [2, "El viaje", 2], [1, third[1], 3]])
    book = _read(doc, "marcador-secundario")
    assert _titles(book) == [FIRST[1], SECOND[1], third[1]]
    assert any(b.kind == "heading" and b.html == "El viaje" for b in book.blocks)
    doc = _pdf([FIRST, PROSE], [(120, SECOND[1], 20), PROSE], [third, PROSE],
               toc=[[1, FIRST[1], 1], [2, SECOND[1], 2], [1, third[1], 3]])
    assert _titles(_read(doc, "capitulo-secundario")) == [FIRST[1], third[1]]


def test_pdf_toc_numeric_prefix_stops_at_complete_chapter_number():
    rows = [(120, "Indice", 20), (160, "Capitulo 10 .... 3", 11)]
    doc = _pdf(rows, [FIRST, PROSE], [(120, "Capitulo 100", 11), PROSE],
               toc=[[1, FIRST[1], 2], [2, "Capitulo 100", 3]])
    assert _titles(_read(doc, "diez-y-cien")) == [FIRST[1]]
    doc = _pdf(rows, [FIRST, PROSE], [(120, "Capitulo 100", 11), PROSE])
    book = _read(doc, "cien-en-prosa")
    assert not any(b.kind == "heading" and b.page == 3 for b in book.blocks)
    assert not convert._toc_match("capitulo10", "capitulo100")


def test_pdf_indented_toc_subtitle_as_large_as_chapter():
    doc = _pdf([(120, "Indice", 20), (150, FIRST[1] + " .... 2", 11)],
               [FIRST, PROSE, (280, "El regreso", 20), (420, BODY, 11)])
    doc[0].insert_text((110, 180), "El regreso .... 2", fontsize=11)
    book = _read(doc, "subtitulo-grande")
    assert _titles(book) == [FIRST[1]]
    assert any(b.kind == "heading" and b.html == "El regreso" for b in book.blocks)


def test_pdf_large_distinct_chapter_numbers_survive_top_margin():
    doc = _pdf(*[[(50, f"Capitulo {i}", 20), PROSE] for i in (1, 2)])
    assert _titles(_read(doc, "numeros-en-franja")) == ["Capitulo 1", "Capitulo 2"]
    for size, numbers in ((11, (1, 2)), (20, (1, 1))):
        doc = _pdf(*[[(50, f"Capitulo {i}", size), PROSE] for i in numbers])
        book = _read(doc, f"cabecera-real-{size}")
        assert not any("Capitulo" in b.html for b in book.blocks)


def test_pdf_rotated_text_uses_the_unrotated_margin_height():
    for rotation in (90, 270):
        doc = _pdf(*[[PROSE, (560, f"Capitulo {i}", 20)] for i in (1, 2)])
        for page in doc:
            page.set_rotation(rotation)
        book = _read(doc, f"alto-girado-{rotation}")
        assert _titles(book) == ["Capitulo 1", "Capitulo 2"]


def test_pdf_same_banner_position_different_chapters_and_repeated_logo():
    with patch.object(pdf_structure_rows, "_image_title", wraps=pdf_structure_rows._image_title) as spy:
        book = _read(_banners([1, 2, 3]), "bandas-distintas")
        assert _titles(book) == [f"Capítulo {n}: Alba" for n in (1, 2, 3)]
        assert spy.call_count == 3
        spy.reset_mock()
        book = _read(_banners([1, 1, 1]), "banda-repetida")
        assert not book.candidates and not spy.called
        book = _read(_banners([1, 1, 2, 1]), "banda-mixta")
        assert _titles(book) == ["Capítulo 2: Alba"] and spy.call_count == 1
        spy.reset_mock()
        for pages, read in ((20, 0), (10, 10)):  # el número de cada página, dibujado: leer uno por página frena el
            doc = _pdf(*[[PROSE]] * pages)  # libro; pocos pueden ser sus títulos
            for n, page in enumerate(doc):
                page.insert_image(pymupdf.Rect(72, 90, 127, 112), pixmap=painted(55, 22, (10 * n, 90, 60)))
            _read(doc, f"numeros-dibujados-{pages}")
            assert spy.call_count == read, (pages, spy.call_count)


def test_pdf_banner_ocr_respects_rotation_and_shifted_cropbox():
    for rotation in (180, 90, 270, 0):
        doc = _banners([1])
        page = doc[0]
        page.set_cropbox(pymupdf.Rect(20, 25, 575, 810))
        page.set_rotation(rotation)
        book = _read(doc, f"banda-recortada-{rotation}")
        assert _titles(book) == ["Capítulo 1: Alba"], rotation
        assert round(book.blocks[book.candidates[0]].rect[0]) == 157


def test_pdf_repeated_card_stops_at_next_chapter():
    doc = _pdf([(100, "El amanecer", 19), (450, "Capitulo 1", 30)],
               [(120, "Capitulo 1", 20), (180, "Capitulo 2", 20), (420, BODY, 11)])
    book = _read(doc, "fin-de-repeticion")
    assert _titles(book) == ["Capitulo 1: El amanecer", "Capitulo 2"]
    assert not book.skipped
    doc = _pdf([(100, "El amanecer", 19), (450, "Capitulo 10", 30)],
               [(120, "Capitulo 1", 20), PROSE])
    assert _titles(_read(doc, "portadilla-diez")) == ["Capitulo 10: El amanecer", "Capitulo 1"]


def test_pdf_empty_picture_title_keeps_original():
    image = _banner(1).tobytes("png")
    for title in ("", "   "):
        assert convert.title_picture(image, title) == image


def test_pdf_combined_book_does_not_inherit_source_review_positions():
    doc = _pdf([FIRST, PROSE], [], [SECOND, (420, BODY, 11)],
               [(120, "Gracias por leer", 20), (180, "www.test.com", 11)],
               toc=[[1, FIRST[1], 1], [1, "Insert", 2], [1, SECOND[1], 3], [1, "Gracias por leer", 4]])
    page = doc[1]
    page.insert_image(page.rect, pixmap=painted(40, 60, (70, 80, 90)), keep_proportion=False)
    book = _read(doc, "mapas-de-tomo")
    assert book.credit_pages and book.dropped_titles
    part = (book, [(k, book.blocks[k].html) for k in book.candidates], [], [])
    merged, *_ = convert.combine([part, part], "Recopilación")
    assert not merged.credit_pages and not merged.dropped_titles
    assert convert.uncredited(merged) == (merged.blocks, merged.candidates, [])
    assert book.credit_pages and book.dropped_titles


def test_pdf_frames_many_separate_strokes_are_fast():
    with pymupdf.open() as doc:
        page = doc.new_page(width=1200, height=1100)
        shape = page.new_shape()
        for k in range(2000):
            x, y = 20 * (k % 50), 20 * (k // 50)
            shape.draw_rect(pymupdf.Rect(x, y, x + 14, y + 1))
            shape.finish(color=None, fill=(0, 0, 0))
        shape.commit()
        drawings = page.get_drawings()
        assert len(drawings) == 2000

        def steps(some):
            """Líneas que ejecuta el algoritmo: el trabajo de verdad, igual con el equipo libre que cargado."""
            done = 0

            def count(frame, event, arg):
                nonlocal done
                done += event == "line"
                return count
            before = sys.gettrace()
            sys.settrace(count)
            try:
                assert pdf_layout._frames(page, some) == []
            finally:
                sys.settrace(before)
            return done
        half, whole = steps(drawings[:1000]), steps(drawings)
        assert whole < 2.6 * half, (half, whole)  # el doble de trazos, el doble de trabajo; no el cuádruple
        elapsed = min(repeat(lambda: pdf_layout._frames(page, drawings), number=1, repeat=3, timer=process_time))
        assert elapsed < 0.3, elapsed
        # Una trama de 600 rayas cruzadas es un solo recuadro; cada raya larga miraba mil veces a la misma vecina
        drawings = [{"items": [], "rect": pymupdf.Rect(*((100, 100 + k, 700, 100.6 + k) if k % 2 else
                                                         (100 + k, 100, 100.6 + k, 700)))} for k in range(600)]
        assert pdf_layout._frames(page, drawings) == [pymupdf.Rect(100, 100, 700, 700)]
        # Tiempo de procesador: el de reloj, con la suite en cuatro procesos, medía también a los demás
        elapsed = min(repeat(lambda: pdf_layout._frames(page, drawings), number=1, repeat=3, timer=process_time))
        assert elapsed < 0.3, elapsed


def test_pdf_grid_prunes_disjoint_strokes_and_keeps_tolerance():
    class Tracks(list):
        visits = 0

        def __iter__(self):
            for item in super().__iter__():
                self.visits += 1
                assert self.visits <= 10 * len(self)
                yield item

    assert not pdf_tables._has_grid([(n, 0, 20) for n in range(2000)],
                                    Tracks((n + 50, 0, 2000) for n in range(2000)))
    assert pdf_tables._has_grid([(n, 3, 17) for n in (0, 10, 20)], [(n, 3, 17) for n in (0, 10, 20)])
    assert not pdf_tables._has_grid([(n, 3, 17) for n in (0, 3, 20)], [(n, 3, 17) for n in (0, 10, 20)])


def test_pdf_card_scan_does_not_copy_block_tails():
    class Blocks(list):
        def __getitem__(self, index):
            if isinstance(index, slice):
                assert len(range(*index.indices(len(self)))) <= 3, index
            return super().__getitem__(index)

    blocks = Blocks(convert.Block("p", n, BODY) for n in range(1, 501))
    plan = SimpleNamespace(outline_entries=[], marked_pages=set(), toc_sub=set())
    assert pdf_structure_blocks.finalize_structure(None, blocks, plan, [], {}, {}, [], {}) == ([], [])


def test_link_sections_takes_an_empty_chapter_after_ads_with_text():
    """Roku de Nashi 2: el único marcador del PDF, «Fecha de elaboración del PDF», abre capítulo bajo las palabras del
    traductor con su enlace. Sin texto debajo hasta el final, va con la publicidad: si no, la página no pasa a imagen."""
    blocks = [("heading", "Capítulo 1"), ("p", "Texto largo. " * 200), ("heading", "Palabras del traductor"),
              ("p", "Gracias por leer."), ("p", "Facebook: https://www.facebook.com/grupo"),
              ("heading", "Fecha de elaboración del PDF: 08/12/2026"), ("image", "")]
    book = convert.Book("Libro", "", b"", [convert.Block(k, 1, h) for k, h in blocks], [0, 5])
    assert convert.link_sections(book) == [2, 5], convert.link_sections(book)
    book.blocks.append(convert.Block("p", 1, "Un epílogo con texto. " * 20))
    assert convert.link_sections(book) == [2], convert.link_sections(book)


def test_pdf_chapter_label_glued_to_its_number_joins_its_name():
    # Azure Sword 2, pág. 111: «Capítulo4» sin espacio sobre «LOTO SANGRIENTO»; el capítulo se perdía, y luego
    # salía con la errata pegada, distinto de los demás
    pages = [[(120, "Prólogo", 20), PROSE]]
    for label in ("Capítulo 1", "Capítulo2", "Capítulo 3"):
        pages.append([(110, label, 17), (140, "LOTO SANGRIENTO", 22), PROSE, (200, BODY, 11)])
    expected = ["Prólogo", "Capítulo 1: LOTO SANGRIENTO", "Capítulo 2: LOTO SANGRIENTO", "Capítulo 3: LOTO SANGRIENTO"]
    for toc in ([[1, "Prólogo", 1]], []):
        assert _titles(_read(_pdf(*pages, toc=toc), f"etiqueta-pegada-{len(toc)}")) == expected
    assert convert.KEYWORDS.match("Capítulo4") and convert.KEYWORDS.match("Historia corta") and not convert.KEYWORDS.match("Partido")
    assert convert.numbered("Capitulo4") == "Capítulo4"


def test_pdf_illustrations_after_last_text_chapter_are_not_read_as_cards():
    # Kage 7: leer cada lámina seguida de prosa costaba ~1,3 s por lámina y su página de créditos salía como
    # capítulo «Parte»; en un libro de capítulos de texto la cola no se busca en el arte
    doc = _pdf([FIRST, PROSE], [SECOND, PROSE], [], [PROSE], [], [PROSE])
    for n in (2, 4):
        doc[n].insert_image(doc[n].rect, pixmap=painted(300, 420, (235, 235, 235)), keep_proportion=False)
    with patch.object(pdf_structure_blocks, "cached_card_title", side_effect=AssertionError("lectura de portadilla")), \
            patch("lnc.motor.convert.pdf_title_art.cached_card_title",
                  side_effect=AssertionError("lectura de cola")):
        book = _read(doc, "laminas-tras-ultimo-capitulo")
    assert _titles(book) == [FIRST[1], SECOND[1]]



def test_regression_pdf_adjacent_word_and_roman_labels():
    for a, b in (("I", "II"), ("uno", "dos")):
        titles = [f"Capitulo {a}", f"Capitulo {b}"]
        for marked in (True, False):
            doc = _pdf([(120, titles[0], 20), (150, titles[1], 20), PROSE],
                       toc=[[1, t, 1] for t in titles] if marked else [])
            assert _titles(_read(doc, f"romanos-{a}-{marked}")) == titles


def test_regression_pdf_shifted_bookmark_beats_local_subtitle():
    doc = _pdf([(100, "La partida", 18), PROSE], [(100, "Punto de vista de Ana", 18), PROSE],
               toc=[[1, "La partida", 2], [2, "Punto de vista de Ana", 2]])
    book = _read(doc, "desplazado-subtitulo")
    assert _titles(book) == ["La partida"]
    assert [b.html for b in book.blocks if b.kind == "heading"] == ["La partida", "Punto de vista de Ana"]


def test_regression_pdf_complete_bookmark_does_not_consume_subtitle():
    title = "Capitulo 1: La partida"
    for indented in (True, False):
        doc = _pdf([(100, "Indice", 20), (145, title + " .... 2", 11)],
                   [(100, title, 18), (144, "El lado de Ana", 18), (250, BODY, 11)], toc=[[1, title, 2]])
        if indented:
            doc[0].insert_text((110, 165), "El lado de Ana .... 2", fontsize=11)
        book = _read(doc, f"marcador-completo-{indented}")
        assert _titles(book) == [title]
        assert [b.html for b in book.blocks if b.kind == "heading"] == [title, "El lado de Ana"]


def test_regression_pdf_toc_only_bookmark_keeps_visual_chapters():
    doc = _pdf([(100, "Contenido", 20), (160, "Otros .... 9", 11)],
               [(100, "Un amanecer", 18), PROSE], [(100, "La tormenta", 18), PROSE],
               toc=[[1, "Contenido", 1]])
    assert _titles(_read(doc, "solo-marcador-indice")) == ["Un amanecer", "La tormenta"]


def test_regression_pdf_outline_root_with_cover_bookmark_is_normalized():
    # Un marcador «Portada» de nivel 1 junto al título del volumen no impide subir los capítulos.
    entries = [(1, "Portada", 1), (1, "Índice", 2), (1, "Mi novela Vol. 3", 3),
               (2, "Capítulo 1", 4), (2, "Capítulo 2", 10)]
    assert pdf_structure_rows._normalize_outline(entries) == [
        (1, "Portada", 1), (1, "Capítulo 1", 4), (1, "Capítulo 2", 10)]
    two_roots = [(1, "Libro 1", 1), (2, "Capítulo 1", 2), (2, "Capítulo 2", 5), (1, "Libro 2", 8), (2, "Capítulo 1", 9)]
    assert pdf_structure_rows._normalize_outline(two_roots) == two_roots
    # Capítulos ya en nivel 1: «Extras» con hijos no es la raíz del volumen.
    chapters_first = [(1, "Capítulo 1", 1), (1, "Capítulo 2", 5), (1, "Extras", 15),
                      (2, "Extra 1", 16), (2, "Epílogo", 20)]
    assert pdf_structure_rows._normalize_outline(chapters_first) == chapters_first


def test_regression_pdf_gap_art_enables_last_banner():
    from tests.test_pdf_title_art import _banner_pixmap
    doc = _pdf([(100, "Capitulo 1: Inicio", 18), PROSE], [PROSE],
               [(100, "Capitulo 3: La casa", 18), PROSE], [PROSE])
    for i, title in ((1, "Capitulo 2: El bosque"), (3, "Capitulo 4: La torre")):
        doc[i].insert_image(pymupdf.Rect(160, 90, 420, 142), pixmap=_banner_pixmap(title), keep_proportion=False)
    assert _titles(_read(doc, "cola-arte-en-hueco")) == [
        "Capitulo 1: Inicio", "Capítulo 2: El bosque", "Capitulo 3: La casa", "Capítulo 4: La torre"]


def test_regression_pdf_unselected_ocr_does_not_trigger_tail():
    doc = _pdf([PROSE], [SECOND, (420, BODY, 11)], [], [PROSE], toc=[[1, SECOND[1], 2]])
    doc[0].insert_image(pymupdf.Rect(160, 90, 420, 116), pixmap=_banner(1), keep_proportion=False)
    doc[2].insert_image(doc[2].rect, pixmap=painted(300, 420, (140, 140, 140)), keep_proportion=False)
    with patch.object(pdf_structure_rows, "_image_title", return_value="Texto ornamental"), \
            patch("lnc.motor.convert.pdf_title_art.cached_card_title", return_value="") as read_card, \
            patch("lnc.motor.convert.pdf_title_art.cached_borderless_card_title", return_value=""):
        book = _read(doc, "cola-ornamento")
    assert _titles(book) == [SECOND[1]]
    assert read_card.call_count == 0


def test_regression_pdf_bookmarks_do_not_rescan_the_book():
    class Counted(list):
        scans = 0

        def __iter__(self):
            self.scans += 1
            return super().__iter__()

    blocks = Counted(convert.Block("heading", n, f"Capitulo {n}") for n in range(1, 101))
    marks = [(1, b.html, b.page) for b in blocks]
    plan = SimpleNamespace(outline_entries=marks, marked_pages=set(range(1, 101)), toc_sub=set(),
                           bookmarks={}, toc_pages=set(), ocr_titles=set())
    candidates, _ = pdf_structure_blocks.finalize_structure(None, blocks, plan, [], {}, {}, [], {})
    assert candidates == list(range(100))
    assert blocks.scans < 20, blocks.scans


def test_regression_pdf_same_page_inserted_bookmarks_preserve_order():
    doc = _pdf([(180, BODY, 11), (200, "Otro párrafo del primer capítulo del libro.", 11)],
               toc=[[1, "Portadilla", 1], [1, "Capítulo 1: El alba", 1]])
    book = _read(doc, "marcadores-misma-pagina-orden")
    assert _titles(book) == ["Capítulo 1: El alba"], _titles(book)


def test_regression_pdf_non_outline_label_join_preserves_indented_toc_subtitle():
    doc = _pdf([(100, "Índice", 20), (145, "Capítulo 1 .......... 2", 11)],
               [(100, "Capítulo 1", 20), (180, "El lado de Beretta", 20), (240, BODY, 11)])
    doc[0].insert_text((110, 165), "El lado de Beretta .......... 2", fontsize=11)
    book = _read(doc, "sin-marcador-subtitulo-sangrado")
    assert _titles(book) == ["Capítulo 1"], _titles(book)
    assert [convert._plain(b) for b in book.blocks if b.kind == "heading"] == ["Capítulo 1", "El lado de Beretta"]


def test_regression_pdf_multipage_link_only_toc_keeps_indented_subtitle():
    doc = _pdf([(100, "Contenido", 20), (145, "Capítulo 1: Alba .......... 3", 11)],
               [(110, "Capítulo 2: Noche", 11)],
               [(100, "Capítulo 1: Alba", 20), PROSE],
               [(100, "Capítulo 2: Noche", 20), PROSE, (240, "El lado de Selene", 20), (300, BODY, 11)])
    doc[1].insert_text((110, 130), "El lado de Selene", fontsize=11)
    doc[1].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(68, 98, 280, 114), "page": 3})
    doc[1].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(105, 118, 280, 134), "page": 3})
    book = _read(doc, "toc-enlaces-subtitulo-sangrado")
    assert _titles(book) == ["Capítulo 1: Alba", "Capítulo 2: Noche"], _titles(book)
    assert any(b.kind == "heading" and convert._plain(b) == "El lado de Selene" for b in book.blocks)


def test_regression_pdf_plain_toc_keeps_wrapped_title_lines_joined():
    """Eminence 7: en un índice sin puntos la segunda línea de un título largo va sangrada. Partirla por la
    sangría dejaba «Appendix» como entrada suelta, que casaba con el «APPENDIX» del índice ilustrado."""
    long_title = "Chapter 2: This Time, There Is No Way You Will See"
    doc = _pdf([(100, "APPENDIX", 20), PROSE],
               [(100, "Contents", 20), (145, "Chapter 1: Dawn", 11), (165, long_title, 11), (200, "Appendix", 11)],
               [(100, "Chapter 1: Dawn", 20), PROSE],
               [(100, f"{long_title} Through My Disguise!", 14), PROSE],
               [(100, "Appendix", 20), PROSE],
               toc=[[1, "Chapter 1: Dawn", 3], [1, f"{long_title} Through My Disguise!", 4], [1, "Appendix", 5]])
    doc[1].insert_text((90, 182), "Through My Disguise!", fontsize=11)
    book = _read(doc, "indice-titulo-partido")
    assert all(b.page != 1 for b in (book.blocks[k] for k in book.candidates)), _titles(book)
    assert [title for title, _ in book.toc] == ["Chapter 1: Dawn", f"{long_title} Through My Disguise! Appendix"], \
        book.toc


def test_pdf_announcement_sentence_above_a_title_is_not_an_empty_chapter():
    """Devidan 2: «A continuación, comienza una historia especial.» encima de «Amor y paz» salía como capítulo
    vacío (check_epub: «Capítulo vacío»). La frase anuncia el capítulo; el capítulo es el título de debajo."""
    announce = "A continuación, comienza una historia especial."
    doc = _pdf([(100, "Capítulo 1: Alba", 20), PROSE],
               [(100, "Epílogo", 20), PROSE],
               [(100, announce, 20), (160, "Amor y paz", 20), (220, BODY, 11)])
    book = _read(doc, "anuncio-sobre-titulo")
    assert _titles(book) == ["Capítulo 1: Alba", "Epílogo", "Amor y paz"], _titles(book)
    assert any(b.kind == "heading" and convert._plain(b) == announce for b in book.blocks)


def test_toc_index_matches_a_unique_unnumbered_label_translated_differently():
    """Un solo «Prólogo» en el índice casa con el del cuerpo aunque su nombre se tradujera distinto; con dos
    «Interludio» distintos, la etiqueta sola ya no dice cuál es."""
    from lnc.motor.convert.pdf_headings import _TocIndex, _key

    index = _TocIndex()
    for title in ("Prólogo: The Beginning", "Interludio: La sombra", "Interludio: El despertar"):
        index.add(_key(title), title)
    assert index.find(_key("Prólogo: El comienzo")) == "Prólogo: The Beginning"
    assert index.find(_key("Interludio: Otra cosa")) is None
    assert index.find(_key("Interludio: El despertar")) == "Interludio: El despertar"


def test_regression_pdf_incomplete_bookmarks_keep_decorated_and_roman_chapters():
    long_decor = "» Capítulo 3: Una larga historia que supera cuarenta letras «"
    doc = _pdf(
        [(100, "Capítulo 1: Alba", 20), PROSE],
        [(100, "Capítulo II: Noche", 20), (150, "El viaje", 14), PROSE],
        [(100, long_decor, 15), PROSE],
        toc=[[1, "Capítulo 1: Alba", 1], [2, "El viaje", 2]],
    )
    book = _read(doc, "incompletos-romano-adorno")
    assert _titles(book) == ["Capítulo 1: Alba", "Capítulo II: Noche", long_decor], _titles(book)


def test_regression_pdf_root_level1_bookmark_promotes_level2_chapters():
    doc = _pdf(
        [(100, "Mi Novela Vol 1", 20), PROSE],
        [(100, "Prólogo", 20), PROSE],
        [(100, "Capítulo 1: Alba", 20), PROSE],
        [(100, "Capítulo 2: Noche", 20), PROSE],
        toc=[
            [1, "Mi Novela Vol 1", 1],
            [2, "Prólogo", 2],
            [2, "Capítulo 1: Alba", 3],
            [2, "Capítulo 2: Noche", 4],
        ],
    )
    book = _read(doc, "marcador-raiz-nivel-1")
    assert _titles(book) == ["Prólogo", "Capítulo 1: Alba", "Capítulo 2: Noche"], _titles(book)


def test_regression_pdf_repeats_card_keeps_distinct_roman_chapter_and_purges_heading_size():
    doc = _pdf([(100, "El amanecer", 19), (450, "Capítulo II", 30)],
               [(120, "Capítulo I", 20), PROSE])
    book = _read(doc, "portadilla-romano-distinto")
    assert _titles(book) == ["Capítulo II: El amanecer", "Capítulo I"], _titles(book)

    # H17a: al fusionar y borrar un bloque heading, su id() sale de heading_size y no contamina bloques nuevos.
    b1 = convert.Block("heading", 1, "Capítulo 1")
    b2 = convert.Block("heading", 1, "Alba")
    b3 = convert.Block("p", 1, BODY)
    blocks = [b1, b2, b3]
    hsize = {id(b1): 20.0, id(b2): 20.0}
    removed_id = id(b2)
    del b2
    plan = SimpleNamespace(outline_entries=[], marked_pages=set(), toc_sub=set(), bookmarks={}, toc_pages=set(), ocr_titles=set())
    pdf_structure_blocks.finalize_structure(None, blocks, plan, [], hsize, {}, [], {})
    assert removed_id not in hsize, hsize


def test_structure_ads_stop_at_intervening_story():
    B = convert.Block
    blocks = [B("heading", 1, "Redes"), B("p", 1, "Visita https://example.org/"),
              B("heading", 2, "Capítulo 1"), B("p", 2, "Relato."),
              B("heading", 3, "Epílogo"), B("p", 3, "Fin."),
              B("heading", 4, "Mapas del reino"), B("image", 4, image=b"mapa")]
    book = convert.Book("Libro", "", b"", blocks, [0, 2, 4, 6])
    cut = convert.link_sections(book)
    assert cut == [0], cut
    assert convert.skipped(book, [(2, "Capítulo 1"), (4, "Epílogo"), (6, "Mapas")], cut) == {0, 1}


def test_structure_bookmarks_reserve_later_exact_title():
    doc = _pdf([PROSE, SECOND, (420, BODY, 11)], toc=[[1, FIRST[1], 1], [1, SECOND[1], 1]])
    book = _read(doc, "marcador-sin-texto")
    assert _titles(book) == [FIRST[1], SECOND[1]], _titles(book)
    assert [b.kind for b in book.blocks] == ["heading", "p", "heading", "p"]


def test_structure_toc_numbers_are_not_prefixes():
    from lnc.motor.convert.pdf_headings import _TocIndex, _key

    for n, (one, two) in enumerate((("Capitulo I", "Capitulo II"), ("Capitulo 1.5", "Capitulo 15"),
                                    ("Chapter One", "Chapter One Hundred"))):
        index = _TocIndex()
        index.add(_key(one), 2, one)
        assert index.find(_key(two), two) is None, (one, two)
        index.add(_key(two), 3, two)
        assert index.find(_key(two), two) == 3
        doc = _pdf([(100, "Contenido", 20), (140, one + " .... 2", 11)],
                   [(120, one, 20), PROSE], [(120, two, 20), PROSE], toc=[[1, one, 2], [2, two, 3]])
        assert _titles(_read(doc, f"numeros-distintos-{n}")) == [one]
    index = _TocIndex()
    index.add("elbosque", 5)
    index.add("elbosqueoscuro", 9)
    assert index.find("elbosqueoscuro") == 9
    assert not convert._toc_match(_key("Capítulo 1: 5 caminos"), _key("Capítulo 15"))
    assert not convert._toc_match(_key("Capítulo 1"), _key("Capítulo 1,5"))
    assert convert._toc_match(_key("Capítulo 1.5"), _key("Capítulo 1,5: El puente"))


def test_structure_plain_toc_inherits_margin():
    doc = _pdf([(100, "Contenido", 20), (145, FIRST[1], 11)], [],
               [FIRST, PROSE, (300, "El lado de Alba", 20), (400, BODY, 11)])
    doc[1].insert_text((110, 130), "El lado de Alba", fontsize=11)
    for i, rect in enumerate(((70, 133, 280, 149), (105, 118, 280, 134))):
        doc[i].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(rect), "page": 2})
    book = _read(doc, "continuacion-sin-puntos")
    assert len(book.toc) == 2 and _titles(book) == [FIRST[1]], _titles(book)


def test_structure_indented_subtitle_next_to_label():
    doc = _pdf([(100, "Índice", 20), (145, "Capítulo 1 .......... 2", 11)],
               [(120, "Capítulo 1", 20), (150, "El lado de Alba", 20), PROSE])
    doc[0].insert_text((110, 165), "El lado de Alba .......... 2", fontsize=11)
    book = _read(doc, "subtitulo-cercano")
    assert _titles(book) == ["Capítulo 1"]
    assert [b.html for b in book.blocks if b.kind == "heading"] == ["Capítulo 1", "El lado de Alba"]


def test_structure_short_announcement_keeps_period():
    phrase = "A continuación, empieza la historia."
    doc = _pdf([FIRST, PROSE], [(110, phrase, 20), (180, "Amor y paz", 20), (230, BODY, 11)])
    book = _read(doc, "anuncio-corto")
    assert _titles(book) == [FIRST[1], "Amor y paz"]
    assert any(b.html == phrase for b in book.blocks)


def test_structure_toc_bounded_prefixes():
    from lnc.motor.convert.pdf_headings import _TocIndex

    index = _TocIndex()
    index.add("a" * 8192, 1)
    assert max(map(len, index.longer)) <= 256
    assert index.find("a" * 200) == 1
    assert index.find("a" * 8192) == 1
    index.add("b" * 200, 2)
    assert index.find("b" * 210) == 2


def test_structure_headings_sections_acyclic():
    import ast
    from pathlib import Path
    from lnc.motor.convert import pdf_headings, sections, structure

    modules = {m.__name__.split(".")[-1]: m for m in (pdf_headings, sections, structure)}
    for name, mod in modules.items():
        tree = ast.parse(Path(mod.__file__).read_bytes())
        deps = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.level}
        assert not deps.intersection({"pdf_headings", "sections"} if name == "structure" else
                                     {"pdf_headings"} if name == "sections" else set()), (name, deps)

