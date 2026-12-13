import pymupdf
from lnc.motor import convert

from tests.helpers import add_page, line, plain

TMP = None


def _write(page, x, y, pieces):
    """Escribe trozos seguidos en una línea: (texto, tamaño, fuente, color, subida). Devuelve la caja de cada uno."""
    boxes = []
    for text, size, font, color, rise in pieces:
        width = pymupdf.get_text_length(text, fontname=font, fontsize=size)
        page.insert_text((x, y - rise), text, fontsize=size, fontname=font, color=color)
        boxes.append(pymupdf.Rect(x, y - rise - size * 0.8, x + width, y - rise + size * 0.2))
        x += width
    return boxes


def _book(doc, name):
    for number in (2, 3):
        add_page(doc, number, [(72, 140, line("Otra pagina con texto normal de la novela", 57), 11, "cour"),
                               (72, 154, "y su final.", 11, "cour")])
    path = TMP / f"{name}.pdf"
    doc.save(path)
    return convert.analyze(path)


def test_pdf_keeps_underline_strike_highlight_color_superscript_and_small_caps():
    """El PDF de Word del Archivista de Lunaria: subrayado y tachado son rectángulos finos, el resaltado un fondo
    amarillo, el color va en el texto y el exponente, elevado y menor. Todo se perdía: quedaba texto plano."""
    doc = pymupdf.open()
    page = add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv")])
    black, blue = (0, 0, 0), (0x1f / 255, 0x5f / 255, 0xbf / 255)
    boxes = _write(page, 72, 140, [("Frases ", 11, "tiro", black, 0), ("subrayadas", 11, "tiro", black, 0),
                                   (", sellos ", 11, "tiro", black, 0), ("anulados", 11, "tiro", black, 0),
                                   (" y la torre de ", 11, "tiro", black, 0), ("Lunaria", 11, "tiro", blue, 0),
                                   (" con su", 11, "tiro", black, 0)])
    page.draw_rect((boxes[1].x0, 141.2, boxes[1].x1 - 1, 141.8), color=None, fill=black)
    page.draw_rect((boxes[3].x0, 136.5, boxes[3].x1, 137.1), color=None, fill=black)
    marked = _write(page, 72, 154, [("nota ", 11, "tiro", black, 0), ("resaltada", 11, "tiro", black, 0),
                                    (", en ", 11, "tiro", black, 0), ("VERSALITAS", 9, "tiro", black, 0),
                                    (" y un exponente 2", 11, "tiro", black, 0), ("10", 7, "tiro", black, 3),
                                    (" final.", 11, "tiro", black, 0)])
    page.draw_rect((marked[1].x0, 145, marked[1].x1 - 1, 157), color=None, fill=(1, 1, 0), overlay=False)
    book = _book(doc, "estilos-en-linea")
    para = next(b for b in book.blocks if "subrayadas" in b.html)
    assert "<u>subrayadas</u>" in para.html, para.html
    assert "<s>anulados</s>" in para.html, para.html
    assert '<span style="color: #1f5fbf">Lunaria</span>' in para.html, para.html
    assert '<span style="background-color: #ffff00">resaltada</span>' in para.html, para.html
    assert '<small class="sc">versalitas</small>' in para.html, para.html
    assert "exponente 2<sup>10</sup> final." in para.html, para.html
    assert "  " not in plain(para.html), para.html


def test_pdf_note_below_the_footnote_rule_in_body_size_joins_its_call():
    """El Archivista de Lunaria: la llamada «Lunaria1» va en letra normal y la nota, sin número y en la letra del
    cuerpo, bajo la raya corta del pie. Salía como párrafo tras un separador de escena falso."""
    doc = pymupdf.open()
    page = add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"),
                             (72, 140, line("Kaito subio a la torre de Lunaria1, el aire vibro ", 60), 11, "cour"),
                             (72, 154, "y siguio leyendo.", 11, "cour"),
                             (72, 745, "Lunaria es el nombre antiguo de la biblioteca.", 11, "cour")])
    page.draw_rect((72, 730, 216, 730.6), color=None, fill=(0, 0, 0))
    book = _book(doc, "nota-bajo-la-raya")
    para = next(b for b in book.blocks if "Kaito" in b.html)
    assert 'Lunaria<span class="nota">Lunaria es el nombre antiguo de la biblioteca.</span>, el aire' in para.html, \
        para.html
    assert not any(b.kind == "break" for b in book.blocks), [(b.kind, b.html) for b in book.blocks]
    assert sum("biblioteca" in b.html for b in book.blocks) == 1


def _dashes(page, x, y0, y1):
    """Borde discontinuo vertical como lo pinta Word: piezas de imagen de 0,7 × 5,8 pt una tras otra."""
    piece = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 1, 8), False)
    piece.clear_with(0)
    y = y0
    while y < y1:
        page.insert_image(pymupdf.Rect(x - 0.35, y, x + 0.35, min(y + 5.76, y1)), pixmap=piece, keep_proportion=False)
        y += 5.76


def test_pdf_table_with_joined_cells_double_border_width_position_and_aligns():
    """El Archivista de Lunaria: tablas de Word con celdas unidas a lo ancho y a lo alto, borde doble dorado, al 58 %
    del texto a la derecha, columnas centradas o a la derecha y un borde interior discontinuo hecho de piezas de
    imagen. Salían con una fila vacía (la de entre las dos rayas), celdas vacías en lugar de unidas, todo a la
    izquierda a lo ancho y, sin el borde discontinuo, la tabla se perdía en recuadros sueltos."""
    from lnc.motor.convert.markup_tables import (cell_aligns, cell_rowspans, cell_spans, table_border_style,
                                                 table_colors, table_options, table_pos, table_width)

    doc = pymupdf.open()
    width = pymupdf.get_text_length
    page = add_page(doc, 1, [
        (72, 100, "Capitulo 1: Inicio", 20, "helv"),
        (72, 140, line("El viajero anoto las resistencias del anillo en su ", 60), 11, "cour"),
        (354 - width("Resistencias", fontsize=11) / 2, 187, "Resistencias", 11, "helv"),
        (245, 212, "Grupo", 11, "helv"),
        (387 - width("+45", fontsize=11), 212, "+45", 11, "helv"), (397, 212, "Alto", 11, "helv"),
        (387 - width("+60", fontsize=11), 237, "+60", 11, "helv"), (397, 237, "Bajo", 11, "helv"),
        (72, 290, line("Despues, el viajero siguio su camino hacia el norte ", 60), 11, "cour"),
    ])
    gold = (0.83, 0.69, 0.22)
    page.draw_rect((236, 166, 472, 249), color=gold, width=1)
    page.draw_rect((240, 170, 468, 245), color=gold, width=1)
    page.draw_line((240, 195), (468, 195), color=gold)
    page.draw_line((316, 220), (468, 220), color=gold)
    page.draw_line((316, 195), (316, 245), color=gold)
    _dashes(page, 392, 195, 245)
    book = _book(doc, "tabla-unida")
    rows = [b for b in book.blocks if b.align.startswith("table")]
    assert [plain(b.html) for b in rows] == ["Resistencias", "Grupo | +45 | Alto", "+60 | Bajo"], \
        [(b.align, b.html) for b in rows]
    options = [table_options(b.align)[1] for b in rows]
    assert [cell_spans(o, n) for o, n in zip(options, (1, 3, 2))] == [[3], [1, 1, 1], [1, 1]]
    assert [cell_rowspans(o, n) for o, n in zip(options, (1, 3, 2))] == [[1], [2, 1, 1], [1, 1]]
    assert [cell_aligns(o, n) for o, n in zip(options, (1, 3, 2))] == ["c", "idi", "di"]
    for o in options:
        assert 55 <= table_width(o) <= 60 and table_pos(o) == "pos-derecha", o
        assert table_border_style(o) == "borde-doble" and table_colors(o).get("borde") == "#d4b038", o
    assert not any(b.kind == "break" for b in book.blocks), [(b.kind, b.html) for b in book.blocks]


def test_pdf_word_table_without_borders_and_narrow_gaps():
    """El Archivista de Lunaria: tabla de Word sin bordes, con columnas a 11 pt de hueco (a la izquierda, centrada y
    a la derecha). MuPDF junta «puro 4» en un tramo y salían tres párrafos. Una lista con número y sangría francesa
    sigue siendo prosa."""
    from lnc.motor.convert.markup_tables import cell_aligns, table_options

    doc = pymupdf.open()
    width = pymupdf.get_text_length
    rows = [("Objeto", "Cant.", "Valor"), ("Pocion de eter puro", "4", "120 monedas"),
            ("Pluma de fenix azul", "1", "950 monedas")]
    page = add_page(doc, 1, [
        (72, 100, "Capitulo 1: Inicio", 20, "helv"),
        (72, 140, line("El viajero conto lo que llevaba en la bolsa de cuero ", 60), 11, "cour"),
        (72, 175, "Inventario", 14, "hebo"),
        *[(x, 200 + 20 * i, text, 11, "tiro") for i, (a, b, c) in enumerate(rows)
          for x, text in ((72, a), (180 - width(b, "tiro", 11) / 2, b), (260 - width(c, "tiro", 11), c))],
        (72, 290, "Reglas", 14, "hebo"),
        (72, 315, "1.", 11, "tiro"), (100, 315, "Nunca leer un grimorio sellado sin circulo de contencion.", 11, "tiro"),
        (72, 335, "2.", 11, "tiro"), (100, 335, "Registrar cada objeto recuperado antes del alba.", 11, "tiro"),
        (72, 355, "3.", 11, "tiro"), (100, 355, "Guardar la llave en su sitio al salir.", 11, "tiro"),
    ])
    book = _book(doc, "tabla-de-word-sin-bordes")
    table = [b for b in book.blocks if b.align.startswith("table")]
    assert [b.html for b in table] == ["Objeto | Cant. | Valor", "Pocion de eter puro | 4 | 120 monedas",
                                       "Pluma de fenix azul | 1 | 950 monedas"], [(b.align, b.html) for b in book.blocks]
    assert all(cell_aligns(table_options(b.align)[1], 3) == "icd" for b in table), [b.align for b in table]
    assert any(b.html.startswith("1. Nunca") for b in book.blocks), [b.html for b in book.blocks]


def test_note_with_colored_text_inside_stays_whole_in_the_epub():
    """Una nota con texto de color o subrayado (enlaces de los créditos de World Project) lleva su <span> dentro: la
    nota se cortaba en ese </span> y el XHTML quedaba mal cerrado."""
    inner = 'Web: <span style="color: #0563c1"><u>https://ejemplo.org</u></span> fin.'
    assert convert.NOTE.findall(f'Hola<span class="nota">{inner}</span> y <span class="nota">dos</span>.') == \
        [inner, "dos"]
    blocks = [convert.Block("heading", 1, "Capitulo 1"),
              convert.Block("p", 1, f'Texto<span class="nota">{inner}</span> y sigue.')]
    out = TMP / "nota-con-color.epub"
    convert.write_epub(convert.Book("Libro", "", b"", blocks, [0]), [(0, "Capitulo 1")], out)
    assert convert.check_epub(out) == [], convert.check_epub(out)


def test_pdf_underlined_link_low_on_the_page_is_not_a_footnote_rule():
    """Créditos de World Project (Jitsu wa Ore 1, pág. 230): el subrayado de un enlace, corto y al margen izquierdo en
    la parte baja, pasaba por la raya del pie y lo de debajo se volvía una nota."""
    doc = pymupdf.open()
    page = add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"),
                             *[(72, 140 + 14 * k, line("Puede encontrarnos en nuestras paginas ", 60), 11, "cour")
                               for k in range(5)],
                             (72, 600, "La cuenta del Grupo4", 11, "cour"),
                             (72, 640, "Pagina Web:", 11, "cour"), (72, 660, "La pagina del grupo", 11, "cour")])
    page.draw_rect((72, 601.5, 72 + 20 * 6.6, 602.5), color=None, fill=(0, 0.4, 0.75))
    book = _book(doc, "enlace-subrayado-abajo")
    assert not any('class="nota"' in b.html for b in book.blocks), [b.html for b in book.blocks]
    assert any(b.html.startswith("Pagina Web:") for b in book.blocks), [b.html for b in book.blocks]


def test_zero_width_ligature_letter_keeps_its_place_and_underline():
    """Eminence 7: el subrayado parte «There’s» en «T», «h» (sin ancho, de la ligadura) y «ere’s»; la «h» empataba en
    x con lo que sigue y salía al final («Tere’s Noh»)."""
    from lnc.motor.convert.pdf_layout import _row

    def span(text, x0, x1, seq, flags):
        return {"text": text, "bbox": (x0, 60, x1, 75), "origin": (x0, 71), "size": 15, "flags": 4, "font": "Literata",
                "color": 0, "seq": seq, "char_flags": flags}

    row = _row([span("T", 121.7, 140.2, 0, 18), span("h", 140.21, 140.21, 1, 16),
                span("ere’s No", 140.2, 275.1, 2, 18)])
    assert row.text == "There’s No" and row.html == "<u>There’s No</u>", (row.text, row.html)


def test_paragraph_starting_in_small_caps_is_not_a_split_paragraph():
    """Azure Sword 2, pág. 150: el boleto «ACUARIO 50 % DE DESCUENTO» va en versalitas y el PDF da su texto en
    minúscula; el informe lo tomaba por un párrafo partido."""
    blocks = [convert.Block("heading", 1, "Capitulo 1"), convert.Block("p", 1, "Ella puso un boleto sobre la mesa."),
              convert.Block("p", 1, '<small class="sc">acuario</small>50<small class="sc">% de descuento</small>'),
              convert.Block("p", 1, "minuscula tras un punto.")]
    kinds = [(i.kind, i.block) for i in convert.quality_report(convert.Book("Libro", "", b"", blocks, [0]))]
    assert ("lower", 2) not in kinds and ("lower", 3) in kinds, kinds


def test_pdf_numbered_and_bulleted_lines_with_hanging_gap_become_lists():
    """El Archivista de Lunaria: «1.» o una viñeta y, tras un tabulador de Word (28 pt), el texto. Salían como párrafos
    con el número escrito; son elementos de una lista numerada o de viñetas."""
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"),
                      (72, 140, line("El archivo tiene sus reglas y el viajero las leyo ", 60), 11, "cour"),
                      (72, 170, "1.", 11, "tiro"), (108, 170, "Nunca leer un grimorio sellado.", 11, "tiro"),
                      (72, 190, "2.", 11, "tiro"), (108, 190, "Registrar cada objeto antes del alba.", 11, "tiro"),
                      (72, 210, "*", 11, "tiro"), (108, 210, "Linterna de cristal azul", 11, "tiro"),
                      (72, 230, "*", 11, "tiro"), (108, 230, "Tinta de plata y pluma fina", 11, "tiro")])
    book = _book(doc, "listas")
    items = [(b.align, b.html) for b in book.blocks if b.align.startswith("list-")]
    assert items == [("list-decimal", "Nunca leer un grimorio sellado."),
                     ("list-decimal", "Registrar cada objeto antes del alba."),
                     ("list-disc", "Linterna de cristal azul"), ("list-disc", "Tinta de plata y pluma fina")], \
        [(b.align, b.html) for b in book.blocks]


def test_pdf_paragraph_border_split_in_one_piece_per_line_is_a_frame():
    """El Archivista de Lunaria: el borde de un párrafo de Word se pinta con un trozo de lado por línea (14 pt): no
    llegaban a los 20 pt de una pieza de recuadro y el aviso salía como un párrafo más."""
    doc = pymupdf.open()
    page = add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"),
                             (72, 130, line("El viajero abrio la puerta del archivo ", 60), 11, "cour"),
                             (76, 160, "Aviso del sistema: has desbloqueado la sala secreta.", 11, "cour"),
                             (76, 174, "Puedes seguir leyendo.", 11, "cour"),
                             (72, 210, line("Despues siguio su camino por el pasillo ", 60), 11, "cour")])
    blue = (0.12, 0.37, 0.75)
    for x in (70, 470):
        for y in (150, 164):
            page.draw_rect((x, y, x + 1, y + 14), color=None, fill=blue)
    for y in (149, 178):
        page.draw_rect((70, y, 471, y + 1), color=None, fill=blue)
    book = _book(doc, "borde-de-parrafo")
    assert [b.align for b in book.blocks if "Aviso" in b.html] == ["frame"], [(b.align, b.html) for b in book.blocks]


def test_pdf_numbered_sections_a_bit_smaller_than_chapters_are_not_chapters():
    """El Archivista de Lunaria: «Capítulo 1» en 18 pt y sus apartados «1. Pantalla de estado» en 14 pt negrita, sin
    palabra clave. Salían 9 capítulos donde hay 3: un título sin palabra clave al 78 % de los capítulos es apartado."""
    doc = pymupdf.open()
    for number, (chapter, sections) in enumerate((("Capitulo 1: Ventanas", ("1. Pantalla de estado", "2. Ficha")),
                                                  ("Capitulo 2: Tablas", ("3. Inventario", "4. Matriz"))), 1):
        add_page(doc, number, [(72, 100, chapter, 18, "hebo"),
                               (72, 130, line("El viajero abrio la puerta del archivo ", 60), 11, "cour"),
                               (72, 144, "y entro.", 11, "cour"),
                               *[(x, y + 60 * k, text, size, font) for k, name in enumerate(sections)
                                 for x, y, text, size, font in (
                                     (72, 180, name, 14, "hebo"),
                                     (72, 205, line("Una ventana brillaba en la pared del fondo ", 60), 11, "cour"),
                                     (72, 219, "sin ruido.", 11, "cour"))]])
    path = TMP / "apartados-numerados.pdf"
    doc.save(path)
    book = convert.analyze(path)
    assert [plain(book.blocks[k].html) for k in book.candidates] == ["Capitulo 1: Ventanas", "Capitulo 2: Tablas"], \
        [plain(book.blocks[k].html) for k in book.candidates]
    assert sum(b.kind == "heading" for b in book.blocks) == 6
