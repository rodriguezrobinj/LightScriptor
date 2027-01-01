"""PDF maquetado (lnc/motor/typeset): márgenes espejo, cabeceras, apertura en impar, notas al pie, índice y fuentes."""
import re
import sys
import zipfile

import pymupdf

from lnc.motor import convert
from tests.helpers import jpeg

TMP = None

B = convert.Block
TEXT = "Ella abrió la puerta y miró el pasillo vacío antes de seguir andando. "
ONE, TWO = "Capítulo 1: Inicio", "Capítulo 2: Final"


def _render(name, blocks, chapters, cover=True, styles=(), **options):
    """El PDF abierto de un libro con esos bloques; chapters: los índices de sus títulos."""
    book = convert.Book("Mi novela", "Autora X", jpeg(400, 600) if cover else b"", blocks, list(chapters),
                        named_styles=list(styles))
    out = TMP / f"{name}.pdf"
    convert.write_pdf(book, [(k, convert.TAGS.sub("", blocks[k].html)) for k in chapters], out, **options)
    return pymupdf.open(out)


def _two_chapters(first=8):
    return ([B("heading", 1, ONE)] + [B("p", 1, TEXT * 9) for _ in range(first)] + [B("image", 2, image=jpeg(600, 900))]
            + [B("p", 3, TEXT * 9) for _ in range(8)]
            + [B("heading", 4, TWO)] + [B("p", 4, TEXT * 9) for _ in range(8)]), (0, first + 10)


def _lines(page):
    """[(caja, texto)] de las líneas de una página, de arriba abajo."""
    found = [(pymupdf.Rect(line["bbox"]), "".join(s["text"] for s in line["spans"]).strip())
             for block in page.get_text("dict")["blocks"] for line in block.get("lines", [])]
    return sorted((item for item in found if item[1]), key=lambda item: item[0].y0)


def _body(page):
    return [box for box, text in _lines(page) if "pasillo" in text or "puerta" in text]


def test_pdf_reader_fonts_and_chapter_design():
    """El PDF respeta la letra del lector, la plantilla, las iniciales y el espaciado del EPUB."""
    blocks = [B("heading", 1, ONE), B("p", 1, "Ella abrió la puerta."), B("p", 1, "Segundo párrafo."),
              B("p", 1, "Tercer párrafo.")]
    for style, family in (("Novela ligera", "Times New Roman"), ("Moderno", "Arial")):
        template = {"color": "#c55a11", "opening": "Capitular", "ornament": "✦",
                    "line_height": "Amplio", "paragraph_gap": "Medio"}
        with _render(style, blocks, (0,), cover=False, contents=False, style=style, template=template) as pdf:
            spans = [s for b in pdf[0].get_text("dict")["blocks"] for line in b.get("lines", []) for s in line["spans"]]
            initial = next(s for s in spans if s["text"] == "E")
            second = next(s for s in spans if "Segundo párrafo" in s["text"])
            third = next(s for s in spans if "Tercer párrafo" in s["text"])
            assert initial["size"] > 3 * second["size"] and initial["color"] == 0xc55a11
            assert any("✦" in s["text"] and s["color"] == initial["color"] for s in spans)
            assert abs(third["origin"][1] - second["origin"][1] - second["size"] * 2.55) < 0.5
            if convert.find_system_font(family):
                assert family in second["font"] and family in initial["font"], spans


def test_pdf_dialogue_initial():
    for n, (text, initial) in enumerate((("«Ella abrió la puerta»", "«E"), ("—¿Quién llama?", "—¿Q"))):
        blocks = [B("heading", 1, ONE), B("p", 1, text), B("p", 1, "Segundo párrafo.")]
        with _render(f"dialogo-{n}", blocks, (0,), cover=False, contents=False,
                     template={"opening": "Capitular"}) as pdf:
            spans = [s for b in pdf[0].get_text("dict")["blocks"] for line in b.get("lines", []) for s in line["spans"]]
            size = next(s["size"] for s in spans if "Segundo párrafo" in s["text"])
            assert "".join(s["text"] for s in spans if s["size"] > 3 * size) == initial


def test_mirror_margins_and_running_headers():
    """Libro para imprimir: el margen ancho va del lado del lomo (a la izquierda en las impares) y el número, en la
    esquina de fuera. La cabecera dice el libro en las pares y el capítulo en las impares, y no sale en la portada, la
    apertura de capítulo ni las ilustraciones; todas las hojas miden lo mismo."""
    blocks, chapters = _two_chapters()
    with _render("espejo", blocks, chapters, size="B6 (novela ligera)", mirror_margins=True, running_headers=True) as pdf:
        opens = {page for _, _, page in pdf.get_toc()}
        sizes = {(round(page.rect.width), round(page.rect.height)) for page in pdf}
        seen, headers, lefts = set(), {}, {}
        for number, page in enumerate(pdf, 1):
            body = _body(page)
            if not body:
                headers[number] = [text for _, text in _lines(page) if text in ("Mi novela", ONE, TWO)]
                continue
            top, width = min(box.y0 for box in body), page.rect.width
            above = [text for box, text in _lines(page) if box.y1 < top and text in ("Mi novela", ONE, TWO)]
            left = min(box.x0 for box in body)
            right = width - max(box.x1 for box in body)
            folio = next(box for box, text in _lines(page) if text == str(number) and box.y0 > page.rect.height - 45)
            odd = number % 2 == 1
            lefts[odd] = left
            assert left > right + 8 if odd else right > left + 8, (number, left, right)
            assert abs((folio.x1 - (width - right)) if odd else (folio.x0 - left)) < 3, (number, folio, left, right)
            if number in opens:
                assert "Mi novela" not in above, (number, above)
                seen.add("abre")
            else:
                chapter = ONE if number < max(opens) else TWO
                assert above == [chapter if odd else "Mi novela"], (number, above)
                seen.add((odd, chapter))
        pictures = [n for n, page in enumerate(pdf, 1) if page.get_images() and not page.get_text().strip()]
    assert sizes == {(363, 516)}, sizes
    assert {"abre", (True, ONE), (False, ONE)} <= seen and len(lefts) == 2, seen
    assert len(pictures) == 2 and pictures[0] == 1 and not any(headers[n] for n in pictures), (pictures, headers)


def test_chapters_start_on_odd_pages():
    """«Empezar los capítulos en página impar»: si toca par, queda delante una página en blanco sin cabecera ni número,
    y el índice, los marcadores y los enlaces siguen llevando a la página del título."""
    inserted = 0
    for first in (2, 4):  # sin la opción, el segundo capítulo caería en la 8 y en la 9
        blocks, chapters = _two_chapters(first)
        with _render(f"impar-{first}", blocks, chapters, chapter_start="recto", running_headers=True) as pdf:
            toc = pdf.get_toc()
            assert [title for _, title, _ in toc] == [ONE, TWO] and all(page % 2 for _, _, page in toc), toc
            for _, title, page in toc:
                assert title.split(": ")[1] in pdf[page - 1].get_text(), (title, page)
                blank = pdf[page - 2]
                if not blank.get_text().strip() and not blank.get_images():
                    inserted += 1
            index = next(page for page in pdf if "Contenido" in page.get_text())
            links = {link["page"] + 1 for link in index.get_links() if link["kind"] == pymupdf.LINK_GOTO}
            assert links == {page for _, _, page in toc}, (links, toc)
    assert inserted, "ninguna página en blanco"


def test_footnotes_at_the_foot_of_their_page():
    """footnote_mode="page": cada nota está entera o empieza en la página de su llamada, más pequeña, entre el texto y el
    número, sin pisarlos; la que no cabe sigue en la siguiente, con dos líneas como poco a cada lado: una corta no se
    parte. La llamada enlaza con su nota. Ni se pierde ni se repite ninguna, y sin la opción siguen al final del
    capítulo."""
    blocks = [B("heading", 1, ONE)]
    for n in range(1, 31):
        note = (f"Aclaración{n} del grupo sobre este término. "
                + "Sigue explicando detalles de la obra. " * (90 if n in (9, 30) else n % 4) + f"Final{n}.")
        blocks.append(B("p", 1, f'{TEXT * 2}Llamada{n}a<span class="nota">{note}</span> y más texto. {TEXT * 2}'))
    blocks += [B("p", 1, TEXT * 9) for _ in range(20)]  # sin más llamadas: el texto no puede aplazar la nota 30 hasta el final
    # Cada identificador de llamada debe quedar entero para localizarlo en una sola página.
    with _render("notas-pie", blocks, (0,), footnote_mode="page", size="Bunkobon", whole_words=True) as pdf:
        texts = [page.get_text() for page in pdf]
        whole = "\n".join(texts)
        page_of = lambda word: next(n for n, text in enumerate(texts) if word in text)
        for n in range(1, 31):
            assert len(re.findall(rf"\bAclaración{n}\b", whole)) == 1, (n, "repetida o perdida")
            assert page_of(f"Aclaración{n} ") == page_of(f"Llamada{n}a"), (n, page_of(f"Aclaración{n} "), page_of(f"Llamada{n}a"))
        for n in (9, 30):
            assert page_of(f"Llamada{n}a") < page_of(f"Final{n}.") <= page_of(f"Llamada{n}a") + 4, n
        split = [n for n in range(1, 31) if n not in (9, 30) and page_of(f"Aclaración{n} ") != page_of(f"Final{n}.")]
        assert not split, f"notas de dos o tres líneas partidas: {split}"
        for number, page in enumerate(pdf, 1):
            lines = _lines(page)
            sizes = {round(s["size"], 1) for b in page.get_text("dict")["blocks"] for ln in b.get("lines", []) for s in ln["spans"]}
            notes = [box for box, text in lines if re.search(r"Aclaración|explicando|Final\d", text)]
            body = _body(page)
            if notes and body:
                assert max(box.y0 for box in body) < min(box.y0 for box in notes), number
                assert max(box.y1 for box in body) < min(box.y1 for box in notes) - 5, number
                assert 7.0 in sizes or 6.97 in sizes, sizes  # 0,82 × 8,5
            folio = [box for box, text in lines if text == str(number) and box.y0 > page.rect.height - 35]
            if folio and (notes or body):
                assert max(box.y1 for box in notes + body) < folio[0].y0 + 2, number
        call = next(page for page in pdf if "Llamada1a" in page.get_text())
        jumps = [link for link in call.get_links() if link["kind"] == pymupdf.LINK_GOTO]
        assert jumps and jumps[0]["page"] == call.number and jumps[0]["to"].y > jumps[0]["from"].y0, jumps[:1]
    with _render("notas-capitulo", blocks, (0,), size="Bunkobon", whole_words=True) as pdf:
        texts = [page.get_text() for page in pdf]
        assert not any("Aclaración1 " in text and "Llamada1a" in text for text in texts)


def test_pdf_page_footnotes_keep_unreferenced_note_in_flow():
    blocks = [
        B("heading", 1, ONE), B("p", 1, '<a href="sec002.xhtml#llamada">Llamada</a> desde otro capítulo.'),
        B("heading", 2, TWO), B("p", 2, '<p>Antes.</p><aside epub:type="footnote" id="suelta"><p>Nota suelta.</p></aside>'
          '<p>Después.</p><aside epub:type="footnote" id="llamada"><p>Nota con llamada.</p></aside>', opening="<div>"),
    ]
    book = convert.Book("Novela", "", jpeg(40, 60), blocks, [0, 2])
    src, out = TMP / "notas-sueltas.epub", TMP / "notas-sueltas.pdf"
    convert.write_epub(book, [(0, ONE), (2, TWO)], src)
    opened = convert.analyze(src)
    convert.write_pdf(opened, [(k, convert._plain(opened.blocks[k])) for k in opened.candidates], out, footnote_mode="page")
    with pymupdf.open(out) as pdf:
        pages = [page.get_text() for page in pdf]
    call_page = next(page for page in pages if "desde otro capítulo" in page)
    assert "Nota con llamada." in call_page
    flow = next(page for page in pages if "Después." in page)
    assert re.search(r"Antes\.\s+Nota suelta\.\s+Después\.", flow), flow
    assert "\n".join(pages).count("Nota suelta.") == 1


def test_note_of_a_hidden_call_stays_in_the_text():
    """Una nota cuya única llamada no se ve (un título oculto) salía del texto y no llegaba al pie de ninguna página."""
    from lnc.motor.faithful import parse
    from lnc.motor.typeset.footnotes import extract_notes

    text = ('<body><h1 style="display: none">Uno<a href="#n1">1</a></h1><p>Hola<a href="#n2">2</a>.</p>'
            '<aside class="nota" id="n1">Primera.</aside><aside class="nota" id="n2">Segunda.</aside></body>')
    assert extract_notes(text, parse(text))[1] == {"#n2"}


def test_subtitles_and_paragraph_lines_do_not_hang_and_contents_is_exact():
    """Ningún subtítulo queda al pie sin texto debajo, ni una línea suelta de un párrafo arriba o abajo de la página.
    «Contenido» da la página de cada título, también con dos iguales, y su enlace lleva a él."""
    blocks, chapters = [], []
    for n in range(3):
        chapters.append(len(blocks))
        blocks.append(B("heading", 1, f"Capítulo {n + 1}: Viaje"))
        for part in range(9):
            blocks += [B("p", 1, f"Abre{n}{part} {TEXT * (3 + (part * 5 + n) % 7)}Cierra{n}{part}.") for _ in range(1)]
            blocks += [B("heading", 1, "Lado de la bruja"), B("p", 1, TEXT * (4 + part % 3))]
    with _render("colgados", blocks, chapters, size="e-reader 6″") as pdf:
        toc = pdf.get_toc(simple=False)
        places = []
        for number, page in enumerate(pdf, 1):
            lines = [(box, text) for box, text in _lines(page) if not (text == str(number) and box.y0 > page.rect.height - 35)]
            heads = [n for n, (_, text) in enumerate(lines) if text == "Lado de la bruja" and number >= toc[0][2]]
            places += [number] * len(heads)
            if number > toc[0][2] and len(lines) > 12:  # página llena
                assert not heads or len(lines) - heads[-1] > 3, (number, [text for _, text in lines[-4:]])
        assert len(places) == 27 and [page for level, _, page, _ in toc if level == 2] == places, places
        rows = []  # (número escrito, destino del enlace)
        for page in pdf.pages(0, toc[0][2] - 1):
            links = [link for link in page.get_links() if link["kind"] == pymupdf.LINK_GOTO]
            for x0, y0, x1, y1, word, *_ in page.get_text("words"):
                if word.isdigit() and x1 > page.rect.width - 45 and y0 < page.rect.height - 35:
                    middle = pymupdf.Point((x0 + x1) / 2, (y0 + y1) / 2)
                    rows.append((int(word), next(link["page"] + 1 for link in links if middle in link["from"])))
    assert rows == [(page, page) for _, _, page, _ in toc], (rows, toc)
    # Viudas y huérfanas: párrafos de cinco líneas, en todas las posiciones de corte posibles
    blocks = [B("heading", 1, ONE)] + [B("p", 1, f"Abre{n} {TEXT * 5}Cierra{n}.") for n in range(60)]
    with _render("viudas", blocks, (0,), cover=False, size="e-reader 6″", contents=False) as pdf:
        for page in list(pdf)[:-1]:
            lines = [text for _, text in _lines(page) if not text.isdigit()]
            assert "Abre" not in lines[-1], (page.number, lines[-1])
            assert not re.search(r"Cierra\d+\.$", lines[0]), (page.number, lines[0])
    # Ni un capítulo que acaba con una sola línea en su última página
    blocks, chapters = [], []
    for n in range(20):
        chapters.append(len(blocks))
        blocks += [B("heading", 1, f"Capítulo {n + 1}")] + [B("p", 1, f"Línea corta {k}.") for k in range(14 + n)]
    with _render("finales", blocks, chapters, cover=False, size="e-reader 6″", contents=False) as pdf:
        ends = [page for _, _, page in pdf.get_toc()][1:] + [len(pdf) + 1]
        last = [sum("Línea" in text for _, text in _lines(pdf[end - 2])) for end in ends]
    assert min(last) >= 3, last


def _variable_font(path, family="Mi Variable", rights=0):
    """Fuente variable mínima con un eje de ancho: «Condensed» mide 300 por letra; la normal, 900. rights=2: prohíbe
    incrustarla."""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib.tables.TupleVariation import TupleVariation

    names = [".notdef", "space", *"abcde"]
    pen = TTGlyphPen(None)
    for step, point in enumerate(((50, 0), (850, 0), (850, 700), (50, 700))):
        (pen.lineTo if step else pen.moveTo)(point)
    pen.closePath()
    box = pen.glyph()
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap({32: "space", **{ord(ch): ch for ch in "abcde"}})
    builder.setupGlyf({name: box if name in "abcde" else TTGlyphPen(None).glyph() for name in names})
    builder.setupHorizontalMetrics({name: (900, 50 if name in "abcde" else 0) for name in names})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": family, "styleName": "Regular"})
    builder.setupFvar([("wdth", 50, 100, 100, "Width")], [{"stylename": "Condensed", "location": {"wdth": 50}}])
    narrow = [(0, 0), (-600, 0), (-600, 0), (0, 0), (0, 0), (-600, 0), (0, 0), (0, 0)]
    builder.setupGvar({name: [TupleVariation({"wdth": (-1, -1, 0)}, narrow if name in "abcde" else [(0, 0), (-600, 0), (0, 0), (0, 0)])]
                       for name in names})
    builder.setupOS2(fsType=rights)
    builder.setupPost()
    builder.save(path)


def test_named_style_fonts_are_embedded_once():
    """Las fuentes de los estilos con nombre (una del equipo y una instancia de fuente variable) se ven en el PDF y van
    dentro una sola vez aunque salgan en 50 páginas; el aviso dice cuáles son. Una que no está en el equipo o que prohíbe
    incrustarse no impide el PDF ni se lleva su texto: se avisa."""
    fonts_mod = sys.modules[convert.find_system_font.__module__]
    variable, closed = TMP / "variable.ttf", TMP / "cerrada.ttf"
    _variable_font(variable)
    _variable_font(closed, "Mi Cerrada", rights=2)
    before = fonts_mod._SYSTEM_INDEX
    fonts_mod._SYSTEM_INDEX = {"mi consola": [(convert.FONT_DIR / "liberation-400-normal.ttf", 0, 400, False)],
                               "mi variable": [(variable, 0, 400, False)], "mi cerrada": [(closed, 0, 400, False)]}
    styles = [{"id": f"est-{key}", "name": key, "props": {"font_family": family}} for key, family in (
        ("con", "Mi Consola"), ("var", "Mi Variable Condensed"), ("no", "No Existe"), ("cer", "Mi Cerrada"))]

    def write(name, repeat):
        blocks = [B("heading", 1, ONE)]
        for _ in range(repeat):
            blocks += [B("p", 1, TEXT * 12, opening='<p class="est-con">'), B("p", 1, "abcde " * 12, opening='<p class="est-var">'),
                       B("p", 1, TEXT * 12, opening='<p class="est-no">')]
        blocks += [B("p", 1, "decada", opening='<p class="est-cer">'), B("p", 1, "Y nada.")]
        book = convert.Book("Mi novela", "Autora X", b"", blocks, [0], named_styles=styles)
        out = TMP / f"{name}.pdf"
        return out, convert.write_pdf(book, [(0, ONE)], out, size="Bunkobon", contents=False)
    try:
        short, _ = write("fuentes-1", 1)
        out, notes = write("fuentes-60", 60)
    finally:
        fonts_mod._SYSTEM_INDEX = before
    with pymupdf.open(out) as pdf:
        used = {font[3]: set() for page in pdf for font in page.get_fonts()}
        for page in pdf:
            for font in page.get_fonts():
                used[font[3]].add(font[0])
        spans = [s for b in pdf[0].get_text("dict")["blocks"] for ln in b.get("lines", []) for s in ln["spans"]]
        pages, end = len(pdf), pdf[-1].get_text().split()
    consola = [s for s in spans if "Liberation" in s["font"]]
    narrow = next(s for s in spans if s["text"].startswith("abcde"))
    assert pages >= 50 and all(len(xrefs) == 1 for xrefs in used.values()), (pages, used)
    assert consola and "Variable" in narrow["font"], {s["font"] for s in spans}
    # 0,3 em por letra (condensada); la de por defecto mide 0,9
    letters = len(narrow["text"].rstrip())
    assert (narrow["bbox"][2] - narrow["bbox"][0]) / letters / narrow["size"] < 0.4, narrow
    # 60 veces el texto, pero las fuentes una: muy lejos de crecer página a página
    assert out.stat().st_size < short.stat().st_size + pages * 6000, (short.stat().st_size, out.stat().st_size)
    assert any("«No Existe»" in note for note in notes) and any("Mi Consola" in note and "PDF" in note for note in notes), notes
    assert {"decada", "nada."} <= set(end) and any("«Mi Cerrada»" in note for note in notes), (end, notes)


def test_furigana_frames_and_text_are_not_repeated():
    """La lectura de un <ruby> va encima de su palabra. Un párrafo o un recuadro partido entre páginas no deja en ninguna
    el texto de la otra, ni oculto: antes de repartir sus letras, buscar o copiar lo encontraba dos veces."""
    blocks = [B("heading", 1, ONE), B("p", 1, "Llegó a <ruby>東京<rt>とうきょう</rt></ruby> de noche."),
              B("p", 1, " ".join(f"palabra{n}" for n in range(900)))]
    blocks += [B("p", 1, f"Dato{n}: {n * 7}", align="frame-juego") for n in range(60)]
    with _render("partidos", blocks, (0,), cover=False, contents=False, size="Bunkobon", hyphenate=False,
                 whole_words=True) as pdf:
        words = [word for page in pdf for word in page.get_text(clip=pymupdf.INFINITE_RECT()).split()]
        raw = [ch for page in pdf for span in page.get_texttrace() for ch in span["chars"]]
        base, reading = pdf[0].search_for("東京")[0], pdf[0].search_for("とうきょう")[0]
        low = {s["text"].strip(): (s["origin"][1], s["size"]) for b in pdf[0].get_text("dict")["blocks"]
               for ln in b.get("lines", ()) for s in ln["spans"]}
        fonts = {font[3]: len(pdf.extract_font(font[0])[3]) for font in pdf[0].get_fonts()}
    assert all(words.count(f"palabra{n}") == 1 for n in range(900)), "palabras repetidas o perdidas"
    assert sum(words.count(f"Dato{n}:") for n in range(60)) == 60
    assert len(raw) < 1.15 * sum(map(len, words)) + len(words), (len(raw), sum(map(len, words)))
    assert reading.y1 < base.y1 - 4 and abs((reading.x0 + reading.x1) - (base.x0 + base.x1)) < 6, (base, reading)
    (under, size), (over, _) = low["東京"], low["とうきょう"]
    assert 0.83 * size < under - over < 0.95 * size, "la lectura no toca su palabra ni la línea de arriba"
    assert max(fonts.values()) < 1_000_000, f"la letra japonesa de reserva, entera: {fonts}"


def test_table_cells_keep_their_line_and_their_shading():
    """Una tabla con «Filas alternas»: la negrita de una celda va en la misma línea que el resto de su texto, y la cabecera
    y las filas pares llevan su fondo."""
    blocks = [B("heading", 1, ONE), B("p", 1, "Clase | Daño", align="table-head:cebra")]
    blocks += [B("p", 1, f"Mago{n} | Golpe{n} <b>doble{n}</b> si ataca", align="table:cebra") for n in range(4)]
    with _render("tabla", blocks, (0,), cover=False, contents=False) as pdf:
        lines = {}
        for block in pdf[0].get_text("dict")["blocks"]:
            for line in block.get("lines", ()):
                for span in line["spans"]:
                    lines[span["text"].strip()] = span["origin"][1]
        fills = [d["rect"] for d in pdf[0].get_drawings() if d.get("fill") and min(d["fill"]) > 0.8 and d["rect"].height > 8]
    for n in range(4):
        assert abs(lines[f"Golpe{n}"] - lines[f"doble{n}"]) < 0.1, (n, lines)
    shaded = {text for text, y in lines.items() if any(r.y0 < y < r.y1 for r in fills)}
    assert {"Clase", "Mago1", "Mago3"} <= shaded and not {"Mago0", "Mago2"} & shaded, (shaded, fills)


def test_table_row_taller_than_a_page_goes_on_at_the_top():
    """Una fila más alta que la página, con dos columnas de letra distinta: cada una sigue arriba en la siguiente, sin repetir ni
    perder líneas, y cada subrayado y cada enlace, con su palabra."""
    left = " ".join((f'<u>izq{n:03}</u>' if n % 7 else f'<a href="https://a.example/{n}">izq{n:03}</a>') + " palabra corriente" for n in range(150))
    right = " ".join(f'<span style="font-size:1.35em">der{n:03} letra mayor</span>' for n in range(90))
    blocks = [B("heading", 1, ONE), B("p", 1, "Clase | Daño", align="table-head:cebra"), B("p", 1, f"{left} | {right}", align="table:cebra")]
    out = TMP / "fila_alta.pdf"
    convert.write_pdf(convert.Book("Libro", "", b"", blocks, [0]), [(0, ONE)], out, contents=False)
    seen, tops = [], []
    with pymupdf.open(out) as pdf:
        for page in pdf:
            words = [w for w in page.get_text("words") if w[4][:3] in ("izq", "der")]
            seen += [w[4] for w in words]
            lines = [(span["origin"][1] - .8 * span["size"], span["origin"][0] > page.rect.width / 2) for b in page.get_text("dict")["blocks"]
                     for line in b.get("lines", ()) for span in line["spans"] if span["size"] > 9 and span["origin"][1] < page.rect.height - 45]
            tops.append([min((y for y, side in lines if side == right), default=None) for right in (False, True)])
            at = {w[4]: pymupdf.Rect(w[:4]) for w in words}
            strokes = [item[1] for d in page.get_drawings() for item in d["items"] if item[0] == "l"]
            for word, box in at.items():
                if word[0] == "i" and int(word[3:]) % 7:
                    assert any(abs(s.x - box.x0) < 2 and box.y0 + 8 < s.y < box.y1 + 1 for s in strokes), (page.number, word, box)
            for link in page.get_links():
                word = f"izq{int(link['uri'].rsplit('/', 1)[1]):03}"
                assert abs(link["from"].y0 - at[word].y0) < 3 and abs(link["from"].x0 - at[word].x0) < 2, (page.number, link, at[word])
    assert sorted(seen) == sorted([f"izq{n:03}" for n in range(150)] + [f"der{n:03}" for n in range(90)])
    assert len(tops) > 2 and all(abs(a - b) < 2 for a, b in tops[1:] if a and b), tops


def test_pdf_opening_illustration_before_prose():
    blocks = [B("heading", 1, ONE), B("image", 1, image=jpeg(600, 900)), B("p", 2, "Inicio del texto. " + TEXT * 80)]
    with _render("portadilla", blocks, (0,), cover=False, contents=False, hyphenate=False) as pdf:
        assert pdf[0].get_image_info() and "Inicio del texto" not in pdf[0].get_text()
        assert "Inicio del texto" in pdf[1].get_text()


def test_text_fills_its_page_before_an_illustration():
    """El texto no se corta donde hay una ilustración: llena su página y la ilustración va en la siguiente (cada una
    dejaba una página casi vacía delante). Ni el texto ni las ilustraciones cambian de orden ni se pierden: la de antes
    del título sigue abriendo el capítulo, y la del final, cerrándolo."""
    pictures = [jpeg(600 + 10 * n, 900) for n in range(5)]
    blocks = [B("image", 1, image=pictures[0]), B("heading", 1, ONE)]
    for n in range(12):
        blocks.append(B("p", 1, f"Párrafo{n}a. {TEXT * 4}"))
        blocks += [B("image", 1, image=pictures[i]) for i, after in ((1, 1), (2, 6), (3, 6), (4, 11)) if after == n]
    with _render("ilustraciones", blocks, (1,), cover=False, contents=False, size="Bunkobon", hyphenate=False) as pdf:
        height = pdf[0].rect.height
        ends = [max((box.y1 for box in _body(page)), default=0) for page in pdf]
        order = [page.get_image_info()[0]["width"] - 600 if page.get_images() else
                 [int(n) for n in re.findall(r"Párrafo(\d+)a", page.get_text())] for page in pdf]
    shown = [item for item in order if isinstance(item, int)]
    assert shown == [0, 10, 20, 30, 40] and order[0] == 0 and order[-1] == 40, order
    assert sum((item for item in order if isinstance(item, list)), []) == list(range(12)), order
    full = max(ends)
    before = [ends[n - 1] for n, item in enumerate(order) if item in (10, 20)]
    assert min(before) > full - 0.12 * height, (before, full, order)
    for picture, after in ((10, 1), (20, 6), (30, 6)):
        seen = [n for item in order[:order.index(picture)] if isinstance(item, list) for n in item]
        assert after in seen, (picture, order)


def test_pdf_keeps_the_styles_of_a_sheet_linked_with_a_query():
    """«style.css?v=1» es style.css: el PDF salía sin sus estilos y sin decirlo. Si la hoja falta de verdad, se avisa."""
    whole, seen = TMP / "hoja.epub", {}
    blocks, chapters = _two_chapters(2)
    convert.write_epub(convert.Book("Mi novela", "", b"", blocks, list(chapters)), [(0, ONE), (chapters[1], TWO)], whole)
    with zipfile.ZipFile(whole) as z:
        files = {n: z.read(n) for n in z.namelist()}
    for href in ("style.css", "style.css?v=1", "falta.css"):
        epub, out = TMP / "hoja-enlazada.epub", TMP / "hoja.pdf"
        with zipfile.ZipFile(epub, "w") as z:
            for name, data in files.items():
                if name.endswith("style.css"):
                    data += b"\np { font-size: 30px; }"
                    z.writestr("OEBPS/stylesheet.css", "p { font-size: 5px; }")
                z.writestr(name, data.replace(b'href="style.css"', f'href="{href}"'.encode()).replace(
                    b"</head>", b'<link rel="preload" as="style" href="stylesheet.css"/></head>'))
        book = convert.analyze(epub)
        warnings = convert.write_pdf(book, [(k, convert.TAGS.sub("", book.blocks[k].html)) for k in book.candidates], out)
        with pymupdf.open(out) as pdf:
            seen[href] = ([[(s["text"], round(s["size"], 1), [round(v) for v in s["bbox"]]) for b in page.get_text("dict")["blocks"]
                            for line in b.get("lines", []) for s in line["spans"]] for page in pdf],
                          [[(link["kind"], link.get("page")) for link in page.get_links()] for page in pdf], pdf.get_toc(), warnings)
    assert seen["style.css"] == seen["style.css?v=1"], seen
    assert seen["falta.css"][0] != seen["style.css"][0], "la hoja no cambiaba nada: la prueba no vale"
    told = [[w for w in seen[href][3] if "Falta la hoja" in w] for href in ("style.css", "falta.css")]
    assert told[0] == [] and len(told[1]) == 1 and "OEBPS/falta.css" in told[1][0], told


def test_epub_input_numbers_its_own_contents_and_frames_keep_their_border():
    """PDF de un EPUB abierto: su propia página de índice lleva también el número y el enlace de cada capítulo. El borde
    derecho de un recuadro, que MuPDF dibuja fuera de la caja del texto, no se corta."""
    blocks, chapters = _two_chapters(4)
    blocks += [B("p", 4, f"Aviso {n}", align="frame-doble") for n in range(4)]
    book = convert.Book("Mi novela", "Autora X", jpeg(400, 600), blocks, list(chapters))
    epub, out = TMP / "entrada.epub", TMP / "entrada.pdf"
    convert.write_epub(book, [(0, ONE), (chapters[1], TWO)], epub)
    book = convert.analyze(epub)
    convert.write_pdf(book, [(k, convert.TAGS.sub("", book.blocks[k].html)) for k in book.candidates], out)
    with pymupdf.open(out) as pdf:
        starts = {title.split()[-1]: page for _, title, page in pdf.get_toc() if "Capítulo" in title}
        numbers = [sorted({int(w[4]) for w in page.get_text("words") if w[4].isdigit() and w[0] > page.rect.width - 60})
                   for page in pdf.pages(1, min(starts.values()) - 1)]
        frame = next(page for page in pdf if "Aviso 1" in page.get_text())
        image = frame.get_pixmap(dpi=144, colorspace=pymupdf.csGRAY)
        y = int(frame.search_for("Aviso 1")[0].y0 * 2)
        dark = [x / 2 for x in range(image.width) if image.pixel(x, y)[0] < 170]
    assert len(starts) == 2 and numbers and all(found[-2:] == sorted(starts.values()) for found in numbers), (starts, numbers)
    left, right = [x for x in dark if x < 60], [x for x in dark if x > 360]
    assert len(right) >= len(left) > 1, (left, right)  # doble a los dos lados


def test_long_book_drops_its_drawings_and_paints_the_same_pages():
    """Un ómnibus suelta el dibujo de cada sección al paginarla y lo rehace al pintarla: las páginas, con notas, enlaces, ilustración,
    furigana e índice, salen iguales que las de un libro corto, y no queda ningún dibujo guardado al acabar."""
    from lnc.motor.typeset import paginate
    blocks, chapters = _two_chapters()
    blocks[2] = B("p", 1, TEXT + '<ruby>葵<rt>Aoi</rt></ruby> llamó<span class="nota">Una nota al pie.</span>. ' + TEXT * 9)
    blocks[4] = B("p", 1, f'Vuelve al <a href="lnc:cap:{ONE}">principio</a>.')
    kept, maps, real = paginate.KEEP_PAGES, [], paginate.Assembler.__init__
    shots = []
    paginate.Assembler.__init__ = lambda self, document, options, page_map: (maps.append(page_map), real(self, document, options, page_map))[1]
    try:
        for limit in (10_000, 0):
            paginate.KEEP_PAGES = limit
            with _render(f"dibujos-{limit}", blocks, chapters) as pdf:
                shots.append([(page.get_text(), [str(link.get("from")) for link in page.get_links()], page.get_pixmap(dpi=60).samples)
                              for page in pdf])
    finally:
        paginate.KEEP_PAGES, paginate.Assembler.__init__ = kept, real
    assert len(shots[0]) > 6 and shots[0] == shots[1]
    assert not maps[0].redraws and len(maps[1].redraws) > 2
    held = [segment for again in maps[1].redraws.values() for segment in again.segments if segment.drawing]
    assert len(held) <= 1, len(held)  # la última sección pintada
