"""Lo que el PDF no dice de sus líneas: cada caso es un fallo que sacó el laboratorio (benchmarks/) o un libro real."""
import re
import tempfile
from pathlib import Path

import pymupdf

import lnc
from lnc.motor import convert
from tests.helpers import add_page

PROSE = ["El viajero dejó la mochila junto al fuego y miró", "hacia la puerta, que seguía abierta de par en par",
         "aunque nadie había entrado desde el mediodía.", "Afuera, el viento arrastraba las hojas secas por",
         "el patio y las amontonaba contra la muralla vieja", "de piedra. Nadie dijo una sola palabra más."]
LEFT, SIZE, STEP = 72, 12, 17


def prose(y, lines=PROSE, x=LEFT, size=SIZE, font="cour", step=STEP):
    return [(x, y + n * step, text, size, font) for n, text in enumerate(lines)]


def book(*pages, chapter=True):
    """Un libro con esas páginas detrás de una con su capítulo; pages: listas de (x, y, texto, tamaño, fuente)."""
    doc = pymupdf.open()
    if chapter:
        add_page(doc, 1, [(LEFT, 100, "Capítulo 1: La posada", 20, "hebo"), *prose(150), *prose(300)])
    for n, lines in enumerate(pages, 2):
        add_page(doc, n, lines)
    return doc


def read(tmp, doc):
    with tempfile.TemporaryDirectory(prefix="lnepub-") as folder:
        path = Path(folder) / f"{tmp}.pdf"
        doc.save(path)
        doc.close()
        found = convert.analyze(path)
    return found, [convert._plain(b) for b in found.blocks if b.kind in ("p", "heading") and b.keep]


def test_pdf_rotated_pages_read_like_the_others():
    """Un PDF con las páginas giradas (/Rotate) y el texto derecho para el lector perdía el capítulo y se leía de abajo arriba."""
    straight = book(prose(250), prose(400))
    doc = pymupdf.open()
    for page in straight:
        new = doc.new_page(width=595, height=842)
        new.show_pdf_page(new.rect, straight, page.number, rotate=180)
        new.set_rotation(180)
    _, texts = read("giro", doc)
    assert any("Capítulo 1" in t for t in texts) and sum("Nadie dijo una sola palabra más." in t for t in texts) == 4, texts


def test_pdf_ligatures_and_loose_accents_are_plain_letters():
    """«ﬁnal» en un solo signo y «é» en dos: el buscador, la ortografía y el lector en voz alta no encontraban la palabra."""
    doc = book()
    page, font = doc[0], pymupdf.Font(fontfile=str(Path(lnc.ROOT) / "fonts" / "literata-400-normal.ttf"))
    writer = pymupdf.TextWriter(page.rect)
    writer.append((LEFT, 460), "Al ﬁnal, el cafe\u0301 se enfrio\u0301 en el oﬁcio.", font=font, fontsize=SIZE)
    writer.write_text(page)
    _, texts = read("ligaduras", doc)
    assert any("Al final, el café se enfrió en el oficio." in t for t in texts), texts


def test_pdf_running_title_goes_and_the_end_of_a_paragraph_stays():
    """El título del capítulo repetido en letra pequeña arriba de cada página se colaba en la prosa. Mitsuha 1: la última
    línea de un párrafo, «Mitsuha.”», es el título de un capítulo y no una cabecera."""
    names = ["Mitsuha", "Colette", "Sabine", "Beatrice", "Adelaide", "Leuhen"]
    pages = []
    for n, name in enumerate(names):
        pages += [[(LEFT, 100, name, 24, "hebo"), *prose(150), *prose(300)],
                  [(LEFT, 62, name, 10, "helv"), *prose(210 + 5 * n), *prose(400)]]
    pages[-1] += prose(764, ["\"No pares hasta que todas sean tuyas, Lady", "Mitsuha.\""], step=16)
    _, texts = read("cabecera", book(*pages, chapter=False))
    assert [t for t in texts if t in names] == names and not any(t.startswith("Colette ") for t in texts), texts
    assert any("Lady Mitsuha." in t for t in texts), texts


def test_pdf_hyphen_at_line_end_of_a_compound_word_stays():
    """«medio-/elfo» salía «medioelfo»; la palabra partida («inespe-/rada») y el prefijo sí van unidos. Partida en un título
    («espe-/jo»), su final abría el primer párrafo."""
    lines = ["La muchacha del arco largo era una chica medio-", "elfo que había llegado con una visita inespe-",
             "rada y con esa curiosidad de la gente semi-", "humana que no conoce todavía la ciudad de noche."]
    title = [(LEFT, 100, "Capítulo 2: Al otro lado del espe-", 20, "hebo"), (LEFT, 124, "jo", 20, "hebo")]
    _, texts = read("guiones", book([*prose(100, lines), *prose(300)], [*title, *prose(180)]))
    found = " ".join(texts)
    assert "Capítulo 2: Al otro lado del espejo" in texts, texts
    assert "medio-elfo" in found and "inesperada" in found and "semihumana" in found, found


def test_pdf_verses_keep_their_lines_and_a_speech_tag_does_not():
    """Un poema se unía en un párrafo. World Project 7: la acotación en su línea («“¿Qué es eso…?”» / «murmuró…») sigue al diálogo."""
    poem = ["Luna,", "sobre el tejado blanco", "duermes", "con la lluvia de otoño", "y nadie vela."]
    talk = ["\"¿Qué es eso?\"", "murmuró ella.", "\"No lo sé.\"", "\"¿Seguro?\"", "\"Seguro.\""]
    _, texts = read("versos", book([*prose(100), *prose(230, poem), *prose(340)], [*prose(100), *prose(230, talk), *prose(340)]))
    assert all(verse in texts for verse in poem), texts
    assert any("murmuró ella." in t and "¿Qué es eso?" in t for t in texts), texts


def test_pdf_quote_inside_a_paragraph_does_not_open_another():
    """Barbarian Raider, Dorky NPC: el libro separa los párrafos con aire, y una cita a principio de línea los partía en dos."""
    page = []
    for n in range(5):
        page += prose(200 + n * 90, ["El guardia levantó la lanza y habló muy despacio.", "\"No pienso volver\", añadió después de un momento.",
                                     "Nadie supo contestarle."])
    page += [(LEFT, 200 + 5 * 90, "\"¿Y ahora?\"", SIZE, "cour"), (LEFT, 200 + 5 * 90 + 40, "\"Ahora, nada.\"", SIZE, "cour")]
    _, texts = read("citas", book(page, page))
    assert sum(t.startswith("El guardia") and "No pienso volver" in t for t in texts) == 10, texts
    assert "\"¿Y ahora?\"" in texts and "\"Ahora, nada.\"" in texts, texts


def test_pdf_letters_drawn_apart_are_still_words():
    """Un párrafo con las letras separadas salía con palabras partidas («C a pítulo»)."""
    doc = book()
    font = pymupdf.Font("tiro")
    for n, text in enumerate(PROSE):
        x = LEFT
        for c in text:
            doc[0].insert_text((x, 500 + n * STEP), c, fontsize=SIZE, fontname="tiro")
            x += font.text_length(c, SIZE) + 0.15 * SIZE
    _, texts = read("separadas", doc)
    assert sum("El viajero dejó la mochila junto al fuego y miró hacia la puerta" in t for t in texts) == 3, texts


def test_pdf_pale_watermark_stays_out_of_the_sentences():
    """«limpió la hoja lunaria.example con un paño»: la marca clara, a la altura de una línea, entraba en ella."""
    pages = [[*prose(100), *prose(260), *prose(420)] for _ in range(6)]
    doc = book(*pages)
    for page in doc:
        page.insert_text((300, 300), "lunaria.example", fontsize=44, color=(0.93, 0.93, 0.93), overlay=False)
    _, texts = read("marca", doc)
    assert not any("lunaria" in t for t in texts) and any("Capítulo 1" in t for t in texts), texts


def test_pdf_small_lonely_picture_and_shout_between_paragraphs():
    """Un dibujo pequeño solo en su página se perdía sin decirlo. «¡A CUBIERTO!», grande entre dos párrafos, era un capítulo.
    La fecha de una carta, a la derecha, no se une a lo que sigue."""
    doc = book([*prose(100), (220, 240, "¡A CUBIERTO!", 16, "hebo"), *prose(280)], [],
               [(330, 100, "Lunaria, 3 de marzo.", SIZE, "cour"), *prose(117), *prose(300)])
    doc[2].clean_contents()
    blank = doc.new_page(pno=2, width=595, height=842)
    blank.insert_image((250, 380, 340, 470), pixmap=pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 60), False))
    found, texts = read("dibujo", doc)
    assert any(b.kind == "image" and b.page == 3 for b in found.blocks), [(b.kind, b.page) for b in found.blocks]
    assert "Lunaria, 3 de marzo." in texts, texts
    shout = next(n for n, b in enumerate(found.blocks) if "CUBIERTO" in b.html)
    assert shout not in found.candidates and found.blocks[shout].kind == "p", found.blocks[shout]


def test_pdf_font_without_letters_is_read_from_the_page():
    """Una fuente sin mapa de letras daba un libro entero de galimatías («?kVqr_c»), sin aviso."""
    from types import SimpleNamespace
    from lnc.motor.convert.pdf_lines import unreadable

    def rows(text):
        return [[SimpleNamespace(text=text) for _ in range(30)]]
    assert unreadable(rows("?kVqr_c {]b^ x|Vd \ufffd\ufffd~ a$c<m >_[ }Kq")) and not unreadable(rows(PROSE[0]))
    numbers = "".join(PROSE).translate({n: chr(n - 29) for n in range(33, 127)}).replace(" ", "")
    assert unreadable(rows(numbers)), f"el número de cada letra por la letra: {numbers}"


def _scanned(pages, layer=None):
    """Escaneado de esas páginas: su foto a toda hoja, con su texto invisible (layer=3) o sin él."""
    out = pymupdf.open()
    for page in pages:
        new = out.new_page(width=page.rect.width, height=page.rect.height)
        new.insert_image(new.rect, pixmap=page.get_pixmap(dpi=150))
        if layer:
            for block in page.get_text("dict")["blocks"]:
                for row in block.get("lines", []):
                    for span in row["spans"]:
                        new.insert_text(span["origin"], span["text"], fontsize=span["size"], fontname="cour", render_mode=layer)
    return out


def test_scan_with_its_text_does_not_become_a_picture_book_and_keeps_its_drawings():
    """Un escaneado con su texto invisible sacaba cada página, además, como ilustración. Y sin ese texto, el dibujo de una
    página con prosa desaparecía sin aviso."""
    plain = book([(72, 90, "Capítulo 1: El faro", 20, "hebo"), *prose(130), *prose(230), *prose(330)], [*prose(100), *prose(200), *prose(300)],
                 [(72, 100, "que dejó de oír los pasos.", SIZE, "cour")])
    plain[1].draw_rect((150, 470, 450, 770), color=None, fill=(0.85, 0.85, 0.8))  # un dibujo de fondo pálido: uno, no sus trozos
    for x, y in ((220, 550), (380, 690)):
        plain[1].draw_circle((x, y), 65, color=None, fill=(0.2, 0.2, 0.2))
    found, texts = read("capa", _scanned(plain, 3))
    assert [(b.page, b.keep) for b in found.blocks if b.kind == "image"] == [(2, True)] and len(texts) >= 6, texts
    assert any("dejó de oír los pasos." in t for t in texts), f"el final de una frase, solo en su página: {texts}"
    with pymupdf.open("pdf", convert.pdf_ocr._ocr_page(_scanned(plain)[1])) as own:
        drawn = own[0].get_image_info()
        assert len(drawn) == 1 and pymupdf.Rect(drawn[0]["bbox"]).contains((160, 480, 440, 760)), drawn
        assert drawn[0]["bbox"][1] > 400 and len(own[0].get_text().split()) > 60, own[0].get_text()


def test_small_drawing_of_a_scan_goes_into_the_book_but_not_a_letterhead():
    """Un dibujo de un quinto de la hoja de ancho, en una página escaneada con prosa, quedaba descartado. Ahora entra en su sitio,
    una vez. El membrete que se repite en cada hoja no: sigue para recuperarlo."""
    def sheet(draw):
        plain = book(*([*prose(130, [f"{word} {n} {t[:44]}" for n, t in enumerate(PROSE)])] for word in ("Mar", "Sol", "Luz")))
        for n, page in enumerate(plain):
            draw(n, page)
        found, texts = read("pequeno", _scanned(plain, 3))
        assert all(any(word in t for t in texts) for word in ("Mar", "Sol", "Luz")), texts
        return [(b.page, b.keep) for b in found.blocks if b.kind == "image"]

    def flower(page, dark):
        page.draw_circle((300, 600), 62, color=None, fill=(0.75, 0.75, 0.7))
        page.draw_circle((300, 600), dark, color=None, fill=(0.2, 0.2, 0.2))
    assert sheet(lambda n, page: flower(page, 40) if n == 1 else None) == [(2, True)]
    assert sheet(lambda n, page: flower(page, 40 + n)) == [(n, False) for n in (1, 2, 3, 4)]  # cada foto sale algo distinta


def test_scan_letter_read_twice_is_confirmed_by_a_second_look():
    """El OCR leía «—YAa lo sabía», y «kk» o «ES» en un separador «* * *». Solo se corrige lo que otra lectura o la tinta
    confirman: las siglas, los nombres así escritos y un «No, no.» suelto se quedan."""
    from lnc.motor.convert.fonts import FONT_DIR
    plain = pymupdf.open()
    page = plain.new_page(width=595, height=842)
    for n, text in enumerate(("—No mires atrás...", "—Ha dejado de llover.", "—Ya lo sabía.", "—No mires atrás —preguntó Mira.",
                              "Las ONGs y AAron, con OOtaki.")):
        page.insert_text((90, 150 + n * 16.5), text, fontsize=11, fontname="F0", fontfile=str(FONT_DIR / "literata-400-normal.ttf"))
    for n, (x, text) in enumerate(((283, "* * *"), (90, "No, no."), (283, "* * *"), (283, "SSS"), (283, "...")), 1):
        page.insert_text((x, 216 + 40 * n), text, fontsize=9 + n, fontname="F0", fontfile=str(FONT_DIR / "literata-400-normal.ttf"))
    scan = pymupdf.open()
    scan.new_page(width=595, height=842).insert_image(page.rect, pixmap=page.get_pixmap(dpi=200))
    with convert.pdf_ocr.ocr_scan(scan[0].get_pixmap(dpi=convert.pdf_ocr.SCAN_DPI)) as raw:
        raw_lines = raw[0].get_text().splitlines()
        assert "—YAa lo sabía." in raw_lines and raw_lines.count("***") < 2, ("el caso ya no se reproduce con este Tesseract", raw_lines)
    with pymupdf.open("pdf", convert.pdf_ocr._ocr_page(scan[0])) as read_page:
        lines = read_page[0].get_text().splitlines()
    assert "—Ya lo sabía." in lines and "Las ONGs y AAron, con OOtaki." in lines, lines
    assert lines[5:] == ["***" if n in (0, 2) else text for n, text in enumerate(raw_lines[5:])], (raw_lines, lines)


def test_scan_with_the_shadow_of_the_spine_is_read():
    """La sombra del lomo se comía media página; torcida, las palabras de los extremos cambiaban de renglón."""
    from PIL import Image, ImageChops
    from lnc.motor.convert import pdf_scan
    pix = book([*prose(100), *prose(200)])[0].get_pixmap(dpi=120)
    page = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).convert("L")
    dark = Image.linear_gradient("L").rotate(90, expand=True).resize(page.size).point(lambda v: 60 + v * 195 // 255)
    fixed = pdf_scan.even(ImageChops.multiply(page, dark))
    tones = sorted(pdf_scan.paper(fixed).tobytes())
    assert tones[len(tones) // 50] > 235, "todo el papel, claro"
    assert pdf_scan.even(page) is page and pdf_scan.skew(page) == 0, "una página buena no se toca"
    assert abs(pdf_scan.skew(page.rotate(4, Image.Resampling.BICUBIC, fillcolor=255)) + 4) < 0.5


def test_pdf_web_links_stay_on_their_words():
    """Los enlaces web del PDF se perdían en todas las salidas. Uno cubre su tramo entero; otro, solo tres palabras de su línea."""
    doc = book([*prose(150, PROSE[:3]), (LEFT, 320, "Encuentra el mapa completo aquí", SIZE, "cour")])
    wide = pymupdf.get_text_length("a", "cour", SIZE)
    for y, first, last, uri in ((150, 0, 50, "https://example.org/a?x=1&y=2"), (320, 13, 26, "https://example.org/mapa")):
        doc[1].insert_link({"kind": pymupdf.LINK_URI, "uri": uri, "from": pymupdf.Rect(LEFT + first * wide - 1, y - 10, LEFT + last * wide + 1, y + 3)})
    found, texts = read("enlaces", doc)
    text = " ".join(b.html for b in found.blocks)
    assert '<a href="https://example.org/a?x=1&amp;y=2">El viajero dejó la mochila junto al fuego y miró</a> hacia' in text, text
    assert 'Encuentra el <a href="https://example.org/mapa">mapa completo</a> aquí' in text, text
    assert "Encuentra el mapa completo aquí" in texts


def test_pdf_made_by_the_app_gives_back_its_note_calls():
    """La llamada de los PDF de la app mide el 83 % del texto: se leía como otro renglón, abría un párrafo y quedaba delante."""
    lines = ["Espera junto al pozo.", "Nadie te ha visto entrar."]
    page = [row for n, y, text in zip("12", (150, 170), lines) for row in (
        (LEFT, y, text, SIZE, "helv"), (LEFT + pymupdf.get_text_length(text, "helv", SIZE), y - 4, n, SIZE * 0.83, "helv"))]
    found, texts = read("llamadas", book([*page, *prose(300)]))
    got = [b.html for b in found.blocks if b.page == 2][:2]
    assert got == [f"{lines[0]}<sup>1</sup>", f"{lines[1]}<sup>2</sup>"], got


def test_pdf_japanese_in_vertical_columns_is_read_in_order():
    """Con sus letras y todo, una novela japonesa en vertical se leía con OCR en español: salía basura y sin aviso. La lectura
    de un kanji va detrás de él, y la ilustración, derecha."""
    texts = ["時計台の鐘が鳴ると、町の人々はみな足を止めた。雪が降り始めていた。彼は黙って銀の鍵を取り出した。",
             "「準備はいい？」とミラが聞いた。", "誰もその名前を知らない。窓の外では、風が木々を揺らしている。"] * 3
    doc = pymupdf.open()
    page, x = doc.new_page(width=420, height=595), 370
    art = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 100, 200), False)
    art.set_rect(art.irect, (0, 0, 200))
    art.set_rect(pymupdf.IRect(0, 0, 100, 60), (200, 0, 0))
    for text in texts:
        for start in range(0, len(text) + 1, 34):
            row = ("　" + text)[start:start + 34]
            page.insert_text((x, 70), row, fontsize=12, fontname="japan")
            if "鐘" in row:
                for n, reading in enumerate("かね"):
                    page.insert_text((x + 13, 75.25 + 12 * row.index("鐘") + 6 * n), reading, fontsize=6, fontname="japan")
            x -= 18
    page.insert_image((30, 300, 80, 400), pixmap=art)
    for xref in range(1, doc.xref_length()):  # en un PDF, escribir en vertical es la codificación «…-V» de la fuente
        kind, name = doc.xref_get_key(xref, "Encoding")
        if kind == "name" and name.endswith("-H"):
            doc.xref_set_key(xref, "Encoding", name[:-1] + "V")
    found, got = read("vertical", pymupdf.open("pdf", doc.tobytes()))
    assert got == [t.replace("鐘", "鐘（かね）") for t in texts], got
    picture = pymupdf.Pixmap(next(b.image for b in found.blocks if b.kind == "image"))
    top, bottom = (picture.pixel(picture.width // 2, y) for y in (5, picture.height - 6))
    assert picture.height > picture.width and top[0] > 150 > bottom[0], (picture.irect, top, bottom)


def test_pdf_cut_short_says_which_pages_are_damaged():
    """Una descarga cortada se abría como un libro entero: faltaba casi todo y no avisaba nadie."""
    data = book([*prose(100), *prose(300)], [*prose(100), *prose(300)]).tobytes()
    streams = [m.start() for m in re.finditer(rb"stream\r?\n", data) if data[m.start() - 3:m.start()] != b"end"]
    with tempfile.TemporaryDirectory(prefix="lnepub-") as folder:
        path = Path(folder) / "cortado.pdf"
        for cut, damaged in ((len(data), []), (streams[-1] + 60, [3])):
            path.write_bytes(data[:cut])
            found = convert.analyze(path)
            told = [i.page for i in convert.quality_report(found) if i.title == "Página dañada"]
            assert told == damaged, (cut, len(data), told, found.skipped)
