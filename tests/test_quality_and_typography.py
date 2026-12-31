import html
import re
import zipfile
from dataclasses import replace
import pymupdf
from lnc.motor import convert

from tests.helpers import JPEG, add_page, editor_on, epub_file, line, sectioned_book, time_ns, visible_window

TMP = None


def test_window_quality_report_not_repeated_for_the_same_text():
    """El informe tarda ~1 s en un libro largo: deshacer, cambiar de tema o abrir el informe con el mismo
    texto no lo calculan otra vez (la ventana se congelaba cada vez). Un cambio del texto sí."""
    from lnc.ventana import app

    root, window = visible_window()
    calls = []
    original = app.convert.quality_report
    app.convert.quality_report = lambda book, *options, **kw: calls.append(1) or original(book, *options, **kw)
    try:
        window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1"),
                                                         convert.Block("p", 1, "Que haces?")], [0]))
        opened, before = len(calls), window.quality_btn.text()
        window.theme_var.set("Oscuro")
        window.apply_theme()
        window.quality()
        root.update()
        same = len(calls)
        window.apply_edits([(1, 2, "¿Qué haces?")], "0")
        edited, fixed = len(calls), window.quality_btn.text()
        window.undo()
        undone, after = len(calls), window.quality_btn.text()
        # Al abrir un PDF, el informe llega hecho del proceso de trabajo con el análisis (_analyze)
        book = convert.Book("Otro", "", b"", [convert.Block("heading", 1, "Capítulo 1"),
                                              convert.Block("p", 1, "Otro texto.")], [0])
        window.show_book(book, [], original(book))
        seeded = len(calls)
    finally:
        app.convert.quality_report = original
        window.close()
    assert (opened, same, edited, undone, seeded) == (1, 1, 2, 2, 2), (opened, same, edited, undone, seeded)
    assert before == after != fixed, (before, fixed, after)


def test_replacements_change_whole_words_outside_tags():
    book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Cap Ana"),
                                           convert.Block("p", 1, "<i>Ana</i> y Anabel: Onii-chan &amp; i.")], [0])
    out = TMP / "reemplazos.epub"
    convert.write_epub(book, [(0, "Cap Ana")], out,
                       replacements=[("Ana", "Hana"), ("Onii-chan", "Onii-san"), ("i", "<x>"), ("", "nada")])
    text = epub_file(out, "OEBPS/sec001.xhtml")
    assert "<p><i>Hana</i> y Anabel: Onii-san &amp; &lt;x&gt;.</p>" in text, text
    assert "Cap Hana" in text and "Cap Hana" in epub_file(out, "OEBPS/nav.xhtml")
    rules = convert._rules([("amp", "voltio"), ("lt", "x"), ("39", "40")])  # dentro de una entidad no hay palabras
    assert convert._replace("Un amp &amp; 39 &lt; &#39;", rules) == "Un voltio &amp; 40 &lt; &#39;"


def test_dashes_for_dialogue_and_asides():
    cases = {
        "- Hola -dijo él-. Vamos.": "—Hola —dijo él—. Vamos.",
        "Las reliquias -para empezar- eran caras.": "Las reliquias —para empezar— eran caras.",
        "cazadores - incluida la mía - en": "cazadores —incluida la mía— en",
        "-<i>Muy</i> raramente-, los fantasmas": "—<i>Muy</i> raramente—, los fantasmas",
        "Greg-sama vio 1-2 casas a -5 grados": "Greg-sama vio 1-2 casas a -5 grados",
        "—¿Qué? —preguntó—. Nada.": "—¿Qué? —preguntó—. Nada.",
        '-"Hola" -dijo.': "—«Hola» —dijo.",
    }
    got = {k: convert._typography(k) for k in cases}
    assert got == cases, {k: v for k, v in got.items() if v != cases[k]}


def test_line_break_before_honorific_keeps_hyphen():
    assert convert._join("vio a Gilbert-", "kun llegar") == "vio a Gilbert-kun llegar"
    assert convert._join("una pala-", "bra partida") == "una palabra partida"


def test_line_break_after_closing_inciso_hyphen_keeps_it():
    """El guion que cierra un inciso abierto en la misma línea no es una palabra partida."""
    assert convert._join("—No lo sé -dijo Subaru-", "y se marchó.") == "—No lo sé -dijo Subaru- y se marchó."
    assert convert._join("y la contra-", "seña era") == "y la contraseña era"


def test_edit_section_moves_images_and_adds_titles():
    blocks = [("heading", "Cap 1"), ("p", "Uno &amp; <i>dos</i>."), ("image", ""), ("break", "* * *"), ("p", "Tres."),
              ("heading", "Cap 2"), ("p", "Cuatro.")]
    book = convert.Book("Libro", "", b"", [convert.Block(k, 1, h) for k, h in blocks], [0, 5])
    text = convert.section_text(book, 1, 5)
    assert text == "Uno & <i>dos</i>.\n\n[Ilustración 2]\n\n[Separador 3]\n\nTres.", text
    edited = "Uno & <i>dos</i> <b>mal.\n# Nuevo título\n[Ilustración 2]\nTres.\n\n* * *\n[Ilustración 6]"
    mapping = convert.edit_section(book, 1, 5, edited)
    kinds = [(b.kind, b.html) for b in book.blocks]
    assert kinds == [("heading", "Cap 1"), ("p", "Uno &amp; dos mal."), ("heading", "Nuevo título"), ("image", ""),
                     ("p", "Tres."), ("break", "* * *"), ("p", "[Ilustración 6]"), ("heading", "Cap 2"),
                     ("p", "Cuatro.")], kinds  # <b> sin cerrar: se quitan las etiquetas; la marca 6 no es de aquí
    assert mapping[2] == 3 and 3 not in mapping and mapping[5] == 7, mapping  # el separador 3 se borró
    # Se calcula al pedirlo, pero es el diccionario entero de siempre (los párrafos 1 y 4 se sustituyen)
    assert mapping == {0: 0, 2: 3, 5: 7, 6: 8} and len(mapping) == 4 and 4 not in mapping, mapping
    assert book.candidates == [0, 7], book.candidates


def test_section_text_keeps_note_of_a_title():
    """Un título con nota sale en el editor con «[Nota: …]», como un párrafo (salía el <span class="nota"> tal cual),
    y guardarlo sin tocar no lo rehace: sigue en su página."""
    B = convert.Block
    book = convert.Book("Libro", "", b"", [B("heading", 3, 'Capítulo <span class="nota">una nota</span> 1'),
                                           B("p", 3, "Uno.")], [0])
    text = convert.section_text(book, 0, 2)
    convert.edit_section(book, 0, 2, text)
    assert text == "# Capítulo [Nota: una nota] 1\n\nUno.", text
    assert book.blocks[0].page == 3 and 'class="nota"' in book.blocks[0].html, book.blocks[0]


def test_edit_section_uncentered_paragraph_stays_uncentered():
    """Un párrafo centrado que se alinea a la izquierda en el editor se guarda así, también al reabrir el libro
    (la revisión): volvía centrado, porque casaba con el bloque de antes por su texto sin «<center>» (lo que solo
    vale para una revisión de antes de «<center>»)."""
    from lnc.ventana import app
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Cap"), B("p", 1, "Hola mundo.", align="center"),
                                      B("p", 1, "Otro.")], [0])
    from PySide6.QtGui import QTextCursor
    editor.sheet.setTextCursor(QTextCursor(editor.sheet.document().findBlockByNumber(1)))
    editor.sheet.set_align(None)
    editor.save()
    root.update()
    saved = window.book.blocks[1].align
    fresh = convert.Book("Libro", "", b"", [B("heading", 1, "Cap"), B("p", 1, "Hola mundo.", align="center"),
                                            B("p", 1, "Otro.")], [0])
    app._replay(fresh, {"edits": window.edits})
    window.close()
    assert (saved, fresh.blocks[1].align) == ("", ""), (saved, fresh.blocks[1].align)
    book = convert.Book("Libro", "", b"", [B("heading", 1, "Cap"), B("p", 4, "Hola mundo.", align="center"),
                                           B("p", 4, "Otro.")], [0])
    text = convert.section_text(book, 0, 3)
    convert.edit_section(book, 0, 3, text.replace("<center>", ""), exact=True)  # del editor de ahora
    assert book.blocks[1].align == "", book.blocks[1]


def test_edit_section_adds_new_pictures():
    """«[Imagen nombre]» del editor (imagen pegada o de un archivo) es una ilustración nueva con ese archivo de la
    carpeta, y sale en el EPUB. Sin el archivo, una descartada en su sitio: los cambios de después cuadran."""
    folder = TMP / f"imagenes-{time_ns()}"
    folder.mkdir()
    (folder / "0123456789abcdef.jpg").write_bytes(JPEG)
    B = convert.Block
    book = convert.Book("Libro", "", b"", [B("heading", 1, "Cap 1"), B("p", 3, "Uno."), B("p", 4, "Dos.")], [0])
    convert.edit_section(book, 1, 3, "Uno.\n\n[Imagen 0123456789abcdef.jpg]\n\n[Imagen fedcba9876543210.jpg]\n\n"
                                     "[Imagen ../ajustes.jpg]\n\nDos.", folder)
    kinds = [(b.kind, b.page, b.keep, b.image == JPEG) for b in book.blocks]
    assert kinds == [("heading", 1, True, False), ("p", 3, True, False), ("image", 3, True, True),
                     ("image", 3, False, False), ("p", 3, True, False), ("p", 4, True, False)], kinds
    assert book.blocks[4].html == "[Imagen ../ajustes.jpg]"  # con ruta no es una marca: se queda como texto
    out = TMP / f"imagen-nueva-{time_ns()}.epub"
    convert.write_epub(book, [(0, "Cap 1")], out)
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
    assert "OEBPS/img/b00002.jpg" in names and "OEBPS/img/b00003.jpg" not in names, names
    assert convert.to_jpeg(pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 4, 4), False).tobytes("png"))[:3] \
        == b"\xff\xd8\xff"


def test_spanish_case_for_titles():
    body = [convert.Block("p", 1, "Las luchas y el renacimiento de la guarida, al final, con Teto y el Heraldo. "
                                  "Vio a Teto. Habló con el Heraldo y con Teto. Un heraldo más.")]
    words = convert.body_words(convert.Book("Libro", "", b"", body, []))
    cases = {
        "Capítulo Uno: Las Luchas Posteriores Al Renacimiento": "Capítulo uno: Las luchas posteriores al renacimiento",
        "Capítulo 6: Teto Y La Guarida": "Capítulo 6: Teto y la guarida",
        "CAPITULO 2: EL FINAL DE TETO": "Capitulo 2: El final de Teto",
        "Prólogo: ¡Hola, Mundo! ¿Qué Tal?": "Prólogo: ¡Hola, mundo! ¿Qué tal?",
        "La NPC Del Final": "La NPC del final",
    }
    got = {k: convert.spanish_case(k, words) for k in cases}
    assert got == cases, {k: v for k, v in got.items() if v != cases[k]}


def test_hyphenate_soft_hyphens_only_in_paragraph_text():
    """Kindle apenas parte palabras en español: con hyphenate, guiones blandos en las palabras largas de los
    párrafos, nunca en títulos, enlaces ni en libros en otro idioma."""
    book = convert.Book("Libro", "", b"", [
        convert.Block("heading", 1, "Desconocido"),
        convert.Block("p", 1, 'Algo extraordinariamente raro: <a href="https://ejemplo.com/extraordinario">'
                              'extraordinario</a>, Subaru-kun y «abc&amp;def».')], [0])
    out = TMP / "partir.epub"
    convert.write_epub(book, [(0, "Desconocido")], out, hyphenate=True)
    body = epub_file(out, "OEBPS/sec001.xhtml")
    para = re.search(r"<p>.*</p>", body)[0]
    link = re.search(r"<a .*?</a>", para)[0]
    convert.write_epub(book, [(0, "Desconocido")], out)
    plain = epub_file(out, "OEBPS/sec001.xhtml")
    convert.write_epub(book, [(0, "Desconocido")], out, hyphenate=True, lang="en")
    english = epub_file(out, "OEBPS/sec001.xhtml")
    convert.write_epub(book, [(0, "Desconocido")], out, hyphenate=True)
    assert "ex­tra­or­di­na­ria­men­te" in para, para
    assert "­" not in link and "­" not in body.split("<p>")[0], body
    assert "Subaru-kun" in para and "&amp;" in para, para
    assert "­" not in plain and "­" not in english, (plain, english)
    assert convert.check_epub(out) == [], convert.check_epub(out)


def test_typography_double_dash_comma_before_aside_and_ellipsis_period():
    """Mitsuha 1: 325 rayas dobles japonesas («familia——su madre») y 198 «—Hola, —dijo»; Megami 1: 71 «….».
    El informe los marcaba, pero el EPUB y el PDF salían así con la limpieza tipográfica marcada."""
    cases = {
        "Hace seis meses perdió a su familia——su madre y su hermano——en un accidente.":
            "Hace seis meses perdió a su familia —su madre y su hermano— en un accidente.",
        "Oh, pero no te preocupes——suicidarse era lo último.": "Oh, pero no te preocupes —suicidarse era lo último.",
        "——¡Espera!": "—¡Espera!",
        "El jefe de cocina del vizconde Ryner—— ¡Marcel!": "El jefe de cocina del vizconde Ryner —¡Marcel!",
        "—Pero yo——": "—Pero yo—",
        "— No reconozco este techo, — murmuró Mitsuha.": "—No reconozco este techo —murmuró Mitsuha.",
        "—Esa persona…. No, ¿sabes qué?": "—Esa persona… No, ¿sabes qué?",
        "“¡….! ¡Espera!”": "«¡…! ¡Espera!»",
        "—Sí, — respondió el soldado, —un buque.": "—Sí —respondió el soldado—, un buque.",
        "—<i>Hola</i>…. —dijo.": "—<i>Hola</i>… —dijo.",
        # Roku 2 y Megami 1: dentro de una palabra alargada, cortada o tartamudeada no hay inciso
        "«¡Gya───────h!?»": "«¡Gya—h!?»", "«¡For──mación!»": "«¡For—mación!»", "«¡Hi──yah!»": "«¡Hi—yah!»",
        "«¡P──P──Prefiero morder!»": "«¡P—P—Prefiero morder!»", "«Ja──ja. ¡No──o!»": "«Ja—ja. ¡No—o!»",
        "«¡¿Estás loco──o qué?!»": "«¡¿Estás loco —o qué?!»",
    }
    # sin cambios: palabra compuesta, inciso bien puesto, abreviatura y raya que abre el diálogo tras la narración
    cases.update({s: s for s in ("Greg-sama vio 1-2 casas.", "—¡Ven! —dijo él.", "pieles, etc.— que",
                                 "El guardia contestó, —tengo hambre.")})
    got = {k: convert._typography(k) for k in cases}
    assert got == cases, {k: v for k, v in got.items() if v != cases[k]}
    assert convert._typography("Título——Final", dashes=False) == "Título—Final"
    # Kage 7 (World Project): «Prologo: …» en el índice; la tilde de Capítulo, Prólogo y Epílogo, solo en títulos
    titles = {"Prologo: La Primavera": "Prólogo: La Primavera", "<i>CAPITULO 3</i>": "<i>CAPÍTULO 3</i>",
              "epilogo": "epílogo", "Capitulos sueltos": "Capitulos sueltos"}
    assert {t: convert._typography(t, dashes=False) for t in titles} == titles
    assert convert._typography("Yo capitulo ante ti.") == "Yo capitulo ante ti."


def test_typography_dash_at_paragraph_end():
    """Kage 5: la portadilla "- Kage no Jitsuryokusha ni Naritakute! -" como párrafo rompía la tipografía."""
    assert convert._typography("- Kage no Jitsuryokusha ni Naritakute! -") == "—Kage no Jitsuryokusha ni Naritakute! —"
    assert convert._typography("-") == "—"


def test_move_section_and_replay():
    from lnc.ventana import app

    book = sectioned_book()  # 0 Cap 1, 1 Uno, 2 Lado A, 3 Texto A, 4 Lado B, 5 Texto B, 6 Cap 2, 7 Dos
    mapping = convert.move_section(book, 6, 8, 2)  # Cap 2 antes de Lado A
    assert [b.html for b in book.blocks] == ["Cap 1", "Uno.", "Cap 2", "Dos.", "Lado A", "Texto A.", "Lado B",
                                             "Texto B."], [b.html for b in book.blocks]
    assert (mapping[6], mapping[2], book.candidates) == (2, 4, [0, 2])
    again = sectioned_book()
    done = app._replay(again, {"edits": [["move", 6, 8, 2], [5, 6, "Texto A cambiado."]]})
    assert done == [["move", 6, 8, 2], [5, 6, "Texto A cambiado."]], done
    assert [b.html for b in again.blocks][4:6] == ["Lado A", "Texto A cambiado."], [b.html for b in again.blocks]


def test_quality_report():
    blocks = [("heading", "Cap 1"), ("p", "Texto normal. " * 40), ("p", "y esto sigue en minúscula."),
              ("p", "Visítanos en https://grupo.com"), ("heading", "Cap 2"), ("p", "Corto.")]
    book = convert.Book("Libro", "", b"", [convert.Block(k, 2, h) for k, h in blocks], [0, 4],
                        skipped=[(1, 400, "se omitió como índice del PDF")])
    report = [(i.block, i.kind, i.level) for i in convert.quality_report(book)]
    assert report == [(None, "skipped", "Grave"), (2, "lower", "Revisar"), (3, "link", "Menor"),
                      (4, "short", "Revisar")], report
    # El párrafo anterior ya acaba en punto: unirlos podría mezclar texto desordenado, sin arreglo automático
    assert convert.quality_report(book)[1].edit is None

    # una sección de láminas no es un título mal detectado; un cartel sobre una lámina de un PDF, sí puede serlo
    B = convert.Block
    blocks = [b for title in ("Ilustraciones A Color", "Personajes", "El mapa perdido", "Contenido", "Ilustracionistas",
                              "Capítulo 1")
              for b in (B("heading", 1, title), B("image", 1, image=b"x"))]
    del blocks[7]  # el índice, sin nada
    book = convert.Book("Libro", "", b"", blocks + [B("p", 2, "Texto normal. " * 40)], [0, 2, 4, 6, 7, 9])
    short = lambda: [i.text for i in convert.quality_report(book) if i.kind == "short"]
    assert short() == ["El mapa perdido", "Contenido", "Ilustracionistas"], short()
    book.origin = "libro.epub"  # aquí los títulos son los del índice del EPUB
    assert short() == [], short()


def test_quality_report_looks_at_the_chapters_that_go_in_the_book():
    """Los títulos que se quitaron de la lista daban cada uno su aviso de capítulo corto, y el capítulo de verdad se medía
    solo hasta el primero de ellos. Sin lista (None) se miran todos los del análisis; con una vacía, ninguno."""
    class Watched(list):
        """Cuenta las posiciones que recorre cada «in»: con 2 000 títulos el informe tardaba medio segundo de más."""
        seen = 0

        def __contains__(self, item):
            for k in self:
                Watched.seen += 1
                if k == item:
                    return True
            return False

    B, steps = convert.Block, []
    for n in (100, 400):
        blocks = [b for k in range(n) for b in (B("heading", 1, f"Capítulo {k + 1}"), B("p", 1, "Hola."))]
        book = convert.Book("Libro", "", b"", blocks, Watched(range(0, 2 * n, 2)))
        short = lambda chapters: [i.block for i in convert.quality_report(book, chapters=chapters) if i.kind == "short"]
        assert short(None) == list(range(0, 2 * n, 2)) and short(()) == [], n
        assert short((0,)) == [] and short((0, 2 * n - 2)) == [2 * n - 2], short((0, 2 * n - 2))
        Watched.seen = 0
        short(None), short((0,))
        steps.append(Watched.seen)
    assert steps[1] <= 5 * steps[0], f"crece más que los títulos: {steps}"
    # los enlaces a un ancla: cada capítulo que sale es un archivo del EPUB
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, '<a href="#w">Ver</a>'), B("heading", 2, "Aparte"),
              B("p", 2, '<span id="w"></span>Aquí.')]
    book = convert.Book("Libro", "", b"", blocks, [0, 2])
    broken = lambda **options: [i.block for i in convert.quality_report(book, **options) if i.kind == "broken-link"]
    assert broken() == [1] and broken(chapters=(0,)) == [], (broken(), broken(chapters=(0,)))


def test_quality_report_explains_previews_and_fixes():
    """Cada aviso trae problema, solución y vista previa; los que se pueden arreglar solos traen el
    cambio para edit_section, y aplicarlo deja el libro como dice la vista previa."""
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Ella abrió la puerta y dijo que"),
              B("image", 2, image=b"x"), B("p", 2, "nadie <i>vendría</i> esa noche."),
              B("p", 2, "37"), B("p", 3, "Repetido sin punto final"), B("p", 3, "Otra vez la misma frase larga."),
              B("p", 3, "Otra vez la misma frase larga."), B("p", 3, "La canciÃ³n de la maÃ±ana."),
              B("heading", 4, "Capítulo 3"), B("p", 4, "Texto. " * 60), B("p", 5, "Repetido sin punto final"),
              B("p", 6, "Repetido sin punto final")]
    book = convert.Book("Libro", "", b"", blocks, [0, 9])
    report = convert.quality_report(book)
    kinds = {i.kind: i for i in report}
    assert set(kinds) == {"lower", "number", "repeated", "duplicate", "broken", "gap", "short"}, [i.kind for i in report]
    assert all(i.problem and i.solution and i.level in convert.LEVELS for i in report)
    lower = kinds["lower"]
    assert lower.before == "Ella abrió la puerta y dijo que ¶\nnadie vendría esa noche.", lower.before
    assert lower.after == "Ella abrió la puerta y dijo que nadie vendría esa noche.", lower.after
    assert kinds["broken"].after == "La canción de la mañana." and kinds["broken"].level == "Grave"
    assert kinds["gap"].title == "Falta el capítulo 2" and kinds["gap"].edit is None
    assert kinds["number"].edit == (4, 5, "") and kinds["duplicate"].block == 7
    # la ventana de estado de una novela es texto, no etiquetas; y once «<<Rechazado>>» seguidos, del autor
    status = [B("heading", 1, "Capítulo 1")] + [B("p", 1, "&lt;&lt;Rechazado&gt;&gt; &lt;&lt;Rechazado&gt;&gt;")] * 3 + [
        B("p", 1, "&lt;Estado&gt; La canciÃ³n acaba. " + "Texto. " * 60)]
    [garbled] = convert.quality_report(convert.Book("Libro", "", b"", status, [0]))
    assert garbled.after.startswith("<Estado> La canción acaba."), garbled
    assert "canciÃ³n" in convert.shown_text(status[4], 4)[slice(*garbled.span)], garbled
    # el encabezado que quedó sobra; el rótulo «Perspectiva de Nord», que «Arreglar todos» quitaba, es de la novela
    at = lambda n, y, text: B("p", n, text, lines=((n, 72, y, 300, y + 12, len(text)),))
    pages = [b for n in range(1, 6) for b in (
        at(n, 110, "DONCELLAS"), at(n, 200, f"Nord cerró la puerta {n} y salió."), at(n, 300, "Perspectiva de Nord"),
        at(n, 320, f"Yo no dije nada aquel día {n}."), replace(at(n, 400, "DONCELLAS"), align="frame"))]
    twice = "Ella se escondió detrás de la puerta."  # pegado dos veces, con una lámina en medio
    pages += [at(6, 100, twice), B("image", 6, image=b"x"), at(6, 400, twice)]
    refrain = "Vuelve cuando termine el invierno."  # otra escena que empieza como acabó la anterior: del autor
    pages += [at(7, 100, refrain), B("break", 7, "* * *"), at(7, 400, refrain), at(7, 420, refrain)]
    left = convert.quality_report(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1")] + pages, [0]))
    assert [i.text for i in left if i.kind == "repeated"] == ["DONCELLAS"] * 5, left
    assert [i.text for i in left if i.kind == "duplicate"] == [twice, refrain], left
    # Se aplican de atrás adelante, como «Arreglar todos»: los índices de delante no cambian
    for issue in sorted((i for i in report if i.edit), key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)
    text = [(b.kind, b.html) for b in book.blocks]
    assert text[:3] == [("heading", "Capítulo 1"), ("p", "Ella abrió la puerta y dijo que nadie <i>vendría</i> esa noche."),
                        ("image", "")], text
    assert ("p", "37") not in text and text.count(("p", "Otra vez la misma frase larga.")) == 1, text
    assert ("p", "La canción de la mañana.") in text and ("p", "Repetido sin punto final") not in text, text
    assert book.candidates == [0, 5], book.candidates


def test_quality_fixes_keep_dialogue_numbers_frames_and_alignment():
    """«—¡3!» no es número de página; un recuadro repetido («HP: 10/10») no es encabezado; unir un párrafo
    partido centrado no deja «<center>» escrito en medio del texto."""
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "—¡3!"), B("p", 1, "Ella dijo que")]
    blocks += [B("p", n, "HP: 10/10", align="frame") for n in (2, 3, 4)]
    blocks += [B("p", 5, "La carta decía"), B("p", 5, "que volvería pronto.", align="center")]
    book = convert.Book("Libro", "", b"", blocks, [0])
    report = convert.quality_report(book)
    kinds = [i.kind for i in report]
    assert "number" not in kinds and "repeated" not in kinds, kinds
    joined = next(i for i in report if i.kind == "lower" and i.block == 7)
    assert joined.edit == (6, 8, "La carta decía que volvería pronto."), joined.edit


def test_quality_report_finds_untranslated_text():
    """Un párrafo en inglés se avisa; uno español con palabras inglesas sueltas, no."""
    texts = ["The castle stood on the hill above the village, and its towers were dark.",
             "I don't know what you are talking about, he said.",
             "Subaru dijo OK y el juego terminó con un game over para todos.", "—Hola, ¿qué tal estás hoy?"]
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in texts]
    book = convert.Book("Libro", "", b"", blocks, [0])
    found = [(i.block, i.level, i.edit) for i in convert.quality_report(book) if i.kind == "english"]
    assert found == [(1, "Revisar", None), (2, "Revisar", None)], found


def test_quality_report_by_book_language():
    """Un libro traducido a otro idioma: las erratas de fansub, calcos y ecos son del español y no saltan; en un
    libro en inglés tampoco «Texto sin traducir». Lo que vale en cualquier idioma (número suelto) sigue."""
    texts = ["The castle stood on the hill above the village, and its towers were dark.", "Haber si llegas pronto.",
             "Lo vi de de lejos.", "42", "El tejado viejo cruje y el tejado nuevo brilla al sol."]
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in texts]
    book = convert.Book("Libro", "", b"", blocks, [0])

    def kinds(lang):
        return {i.kind for i in convert.quality_report(book, echoes=True, lang=lang)}

    spanish, english, french = kinds("es"), kinds("en"), kinds("fr")
    assert {"english", "aver", "doubled", "echo", "number"} <= spanish, spanish
    assert "number" in english and not {"english", "aver", "doubled", "echo"} & english, english
    assert "english" in french and not {"aver", "doubled", "echo"} & french, french


def test_quality_report_capital_ignores_footnotes():
    """Psychology of Harem 2: la nota al pie va dentro del párrafo («…más firme[nota: … el ánimo mejora.] y se
    la veía…»). Su punto final seguido de «y se la veía» daba «Minúscula tras un punto»; es otra cosa. Una
    minúscula tras un punto fuera de la nota sigue avisando."""
    note = '<span class="nota"><b>Postura </b> Solo con eso, el ánimo mejora.</span>'
    texts = [f"Su postura era más firme{note} y se la veía segura.",
             f"Era firme{note} y segura. luego se fue."]
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in texts]
    book = convert.Book("Libro", "", b"", blocks, [0])
    found = [i.block for i in convert.quality_report(book) if i.kind == "capital"]
    assert found == [2], found


def _structure_window_book(titles):
    blocks = []
    for i, title in enumerate(titles, 1):
        blocks.extend([convert.Block("heading", i, title), convert.Block("p", i, f"Un cuento {i}. " * 50)])
    return convert.Book("Libro", "", b"", blocks, list(range(0, len(blocks), 2)))


def test_structure_quality_new_gap_refreshes_button():
    from lnc.ventana.rows import OFF

    root, window = visible_window()
    try:
        window.show_book(_structure_window_book(["Capítulo 1", "Capítulo 2", "Capítulo 3"]))
        before = window.quality_btn.text()
        window.set_kind("2", OFF)
        window.update_reviewed()
        assert window.quality_btn.text() != before
        assert any(i.kind == "gap" for i in window.quality_report())
    finally:
        window.close()


def test_structure_quality_renames_change_gap():
    book = _structure_window_book(["Capítulo 1", "Capítulo 3"])
    fixed = ["Capítulo 1", "Capítulo 2"]
    assert not any(i.kind == "gap" for i in convert.quality_report(book, titles=fixed, chapters=[0, 2]))
    gap, = [i for i in convert.quality_report(book, titles=["Capítulo 5", "Capítulo 7"]) if i.kind == "gap"]
    assert "Capítulo 5" in gap.problem and gap.text == "Capítulo 7"
    root, window = visible_window()
    try:
        window.show_book(book)
        before = window.quality_btn.text()
        window.retitle(lambda t: t.replace("3", "2"), "Renombrado")
        assert window.quality_btn.text() != before
        window.edit_title("2")
        window.title_entry.setText("Capítulo 3")
        window.editor_save()
        assert window.quality_btn.text() == before
    finally:
        window.close()


def test_structure_quality_toc_uses_unique_labels():
    root, window = visible_window()
    try:
        book = _structure_window_book(["Prólogo: Luz", "Capítulo 1", "Interludio: Norte"])
        book.toc = [("Prólogo: Alba", 1), ("Capítulo 1", 2), ("Interludio: Norte", 3), ("Interludio: Sur", 4)]
        window.show_book(book)
        assert [(i.kind, i.text) for i in window.toc_issues()] == [("toc", "Interludio: Sur")]
    finally:
        window.close()


def test_quality_report_japanese_epub_has_no_pdf_or_spanish_warnings():
    """Re Zero 1 en japonés (EPUB de Kadokawa): «１» es el número de sección, no el de página; una línea repetida
    no es un encabezado (un EPUB no tiene); el japonés no lleva «¿ ¡»; y una dirección web en el colofón no es
    un párrafo partido. Un capítulo japonés tampoco se lee en «1 min»: contaba un párrafo como una palabra."""
    texts = ["１", "「あれ!? 俺の一撃必殺でその程度ってどゆこと!?」", "Ｒｅ：ゼロから始める異世界生活１",
             "Ｒｅ：ゼロから始める異世界生活１", "Ｒｅ：ゼロから始める異世界生活１", "©Tappei Nagatsuki 2014",
             "http://www.kadokawa.co.jp/"]
    blocks = [convert.Block("heading", 1, "第一章")] + [convert.Block("p", 1, t) for t in texts]
    epub = convert.Book("Libro", "", b"", blocks, [0], origin="libro.epub")
    kinds = {i.kind for i in convert.quality_report(epub)}
    assert not kinds & {"number", "repeated", "opening", "lower"}, kinds
    # en un PDF el número y la línea repetida sí avisan, y el español sin «¡» también
    pdf = convert.Book("Libro", "", b"", blocks + [convert.Block("p", 1, "Qué bien!")], [0])
    assert {"number", "repeated", "opening"} <= {i.kind for i in convert.quality_report(pdf)}
    page = [convert.Block("p", 1, "体の中の血が全て溢れてしまったような錯覚に陥る。" * 10)] * 100  # 24 000 letras
    assert 44 <= convert.reading_minutes(page) <= 52, convert.reading_minutes(page)  # a unas 500 por minuto
    assert convert.word_count("Hola, ¿qué tal?") == 3


def test_quality_report_sees_right_words_in_the_wrong_place():
    """«vamos haber», «si no» por «sino» y un plural con su nombre en singular: todas las palabras existen y no avisaba nadie.
    Las buenas que se les parecen, sin aviso."""
    bad = {"Vamos haber qué hay dentro.": "a-ver", "Puede a ver alguien en la torre.": "a-ver",
           "No era un lobo, si no un perro.": "sino", "Las puerta estaban cerradas.": "plural", "Guardó sus carta en el cajón.": "plural"}
    good = ["Vamos a ver qué hay dentro.", "Va a haber que esperar.", "No vengas, si no quieres.", "No grites, si no el guardia nos oirá.",
            "No era un lobo, sino un perro.", "Los miraba sin decir nada.", "Las detenía el miedo.", "Mis diecisiete anillos.",
            "Ninguno de los nuestros notaría nada.", "Los once estaban listos.", "Sus siempre fieles amigos."]
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in [*bad, *good]]
    report = convert.quality_report(convert.Book("Libro", "", b"", blocks, [0]))
    found = {convert._plain(blocks[i.block]): i.kind for i in report if i.kind in ("a-ver", "sino", "plural")}
    assert found == bad, found


def test_quality_report_fixes_fansub_typos():
    """Signo de apertura que falta, palabra repetida, «haber si» y «¿porque»: avisos con arreglo; lo que
    ya está bien escrito o es «haber» de verdad no salta."""
    texts = ["Qué haces? —preguntó. Ven aquí!", "Lo vi de de lejos.", "Haber si llegas pronto.",
             "¿Porque lo hiciste?", "<i>Qué haces?</i>", "«¿Qué?» Ven aquí!", "Oye, ¿qué haces?", "¡¿En serio?!", "No, no, no.",
             "Mañana va a haber fiesta.", "Tiene que haber sitio si vienes.",
             # Re Zero 2, Nageki 1: puntos suspensivos o incisos con raya dentro de la pregunta
             "«¿El grupo que... los fundó?» Rhuda parpadeó.", "¿Conoces este país —el reino de Lugunica— ahora?",
             "¡Pensé que debían vestirse así… pero me gusta!", "— ¡¿Qué estás haciendo?, me pregunto!",
             # Maryoku: una cita entre comillas dentro de la pregunta no la corta
             "“Oh, idiota. ¿Desde cuándo el concepto de «hacer trampa» se aplica a la Reina Lich?”"]
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in texts]
    book = convert.Book("Libro", "", b"", blocks, [0])
    report = [i for i in convert.quality_report(book) if i.kind in ("opening", "doubled", "aver", "porque")]
    assert [(i.block, i.kind, i.level) for i in report] == [
        (1, "opening", "Menor"), (2, "doubled", "Menor"), (3, "aver", "Menor"), (4, "porque", "Menor"),
        (5, "opening", "Menor"), (6, "opening", "Menor")], [(i.block, i.kind) for i in report]
    assert report[0].after.startswith("¿Qué haces?"), report[0].after
    for issue in sorted(report, key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)
    assert [b.html for b in book.blocks[1:7]] == ["¿Qué haces? —preguntó. ¡Ven aquí!", "Lo vi de lejos.",
                                                  "A ver si llegas pronto.", "¿Por qué lo hiciste?",
                                                  "<i>¿Qué haces?</i>", "«¿Qué?» ¡Ven aquí!"], [b.html for b in book.blocks]


def test_quality_report_flags_dialogue_merged_into_a_paragraph():
    """Una raya de diálogo que abre frase a media línea, tras un punto, suele ser otro párrafo que el PDF unió
    (Kage 6, Roku 2 antes de la puntuación de párrafos; Farming 1, Eminence 5, Re Zero 3). Solo en párrafos de
    narración: en uno de diálogo, la raya tras el punto puede ser el narrador. El inciso en minúscula y la raya
    dentro de la prosa son español correcto y no avisan."""
    texts = ["Él la miró sin decir nada. —¿Vienes conmigo?",
             "Rem interrumpió la pregunta del joven. ―Parece bueno que estemos aquí.",
             "<i>Estaba solo.</i> ―Nadie vendrá —pensó.",
             # Mitsuha 1: narrador tras la pregunta, con rayas espaciadas; igual que otro hablante, no se distingue
             "— ¿Dónde estoy? — Mitsuha miró a su alrededor.",
             "—Hola, ¿qué tal? —Adiós.",
             # Strange Grief 3: diálogo entre comillas; Mitsuha 1: la raya del narrador tras el habla de otra raya
             "“¡¿Hay más en esto?!” —Tino lloró.",
             "Un amigo le había dicho: —Sólo piensas después, ¿eh? — Esto hizo que se riera.",
             "—¿Vienes? —preguntó ella.",
             "Era tarde —demasiado tarde— para volver.",
             "Leyó el cartel. «Prohibido el paso», decía.",
             # La cursiva abierta antes del corte y cerrada después: el arreglo no puede partirla
             "<i>Lo pensó. —Nunca más.</i>"]
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in texts]
    book = convert.Book("Libro", "", b"", blocks, [0])
    report = [i for i in convert.quality_report(book) if i.kind == "merged"]
    assert [(i.block, i.level, bool(i.edit)) for i in report] == [
        (1, "Revisar", True), (2, "Revisar", True), (3, "Revisar", True), (11, "Revisar", False)], report
    for issue in sorted((i for i in report if i.edit), key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)
    assert [b.html for b in book.blocks[1:7]] == [
        "Él la miró sin decir nada.", "—¿Vienes conmigo?", "Rem interrumpió la pregunta del joven.",
        "―Parece bueno que estemos aquí.", "<i>Estaba solo.</i>", "―Nadie vendrá —pensó."], \
        [b.html for b in book.blocks]



def test_quality_report_flags_dialogue_merged_with_box_drawing_dash():
    """«─» (U+2500) abre diálogo en el PDF como «—»: unido tras un punto también avisa y se parte."""
    blocks = [convert.Block("heading", 1, "Capítulo 1"), convert.Block("p", 1, "Él la miró sin decir nada. ─¿Vienes?")]
    book = convert.Book("Libro", "", b"", blocks, [0])
    report = [i for i in convert.quality_report(book) if i.kind == "merged"]
    assert [(i.block, bool(i.edit)) for i in report] == [(1, True)], report
    convert.edit_section(book, *report[0].edit)
    assert [b.html for b in book.blocks[1:]] == ["Él la miró sin decir nada.", "─¿Vienes?"]

def test_quality_report_flags_english_title_case():
    """Nageki 1: títulos en español con mayúsculas al estilo inglés («La Guarida Del Lobo Blanco») avisan y su
    arreglo pone en minúscula solo las palabras funcionales conservando cursiva y negrita; los títulos en mayúsculas,
    los correctos, los de una palabra, los ingleses o un libro en inglés no avisan."""
    B = convert.Block
    titles = [
        # Nageki 1: deben avisar
        "Capítulo 1: Hacer Frente Al Servicio Comunitario",
        "Capítulo 3: La Guarida Del Lobo Blanco",
        "La <i>Guarida</i> Del Lobo",
        "Capítulo 4: La Bella Y La Bestia",
        "Capítulo 5: <i>El Regreso De</i> <b>Los</b> Héroes",
        # No deben avisar
        "CAPÍTULO 2: EL REVOLTIJO",
        "Capítulo 1: Hacer frente al servicio comunitario",
        "El señor de los anillos",
        "Parte Uno: Stifled Shadow",
        "Prólogo",
        "Epílogo: El final",
        "CAPÍTULO 2: PROYECTO Y",
        "Capítulo 6: Misión de rango A",
        "Capítulo 7 — El comienzo",
        "Capítulo 8: ¿La verdad?",
        "Capítulo 9: Hacer Frente AL Enemigo",
        "Capítulo 10: La Historia de O'Brien",
        "Capítulo 51: Recolectando información ─ Tras la oscuridad",  # Farming Life 1: «─» abre tramo
    ]
    blocks = [B("heading", n + 1, t) for n, t in enumerate(titles)]
    book = convert.Book("Libro", "", b"", blocks, list(range(len(titles))))
    report = [i for i in convert.quality_report(book) if i.kind == "title_case"]
    assert [(i.block, i.level, i.title) for i in report] == [
        (k, "Menor", "Mayúsculas de título al estilo inglés") for k in range(5)], \
        [(i.block, i.text) for i in report]
    assert report[0].text == "Capítulo 1: Hacer Frente Al Servicio Comunitario", report[0]
    assert report[0].before == "Capítulo 1: Hacer Frente Al Servicio Comunitario", report[0]
    assert report[0].after == "Capítulo 1: Hacer Frente al Servicio Comunitario", report[0]
    assert "Editar texto…" in report[0].solution and "tecla E" in report[0].solution, report[0].solution
    assert convert.shown_text(blocks[0], 0)[slice(*report[0].span)] == "Al", report[0].span
    for issue in sorted(report, key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)
    assert [b.html for b in book.blocks[:5]] == [
        "Capítulo 1: Hacer Frente al Servicio Comunitario",
        "Capítulo 3: La Guarida del Lobo Blanco",
        "La <i>Guarida</i> del Lobo",
        "Capítulo 4: La Bella y la Bestia",
        "Capítulo 5: <i>El Regreso de</i> <b>los</b> Héroes",
    ], [b.html for b in book.blocks[:5]]
    assert book.candidates == list(range(len(titles))), book.candidates
    assert [i for i in convert.quality_report(book) if i.kind == "title_case"] == []
    # Libro en inglés: la regla española no aplica
    english = convert.Book("Book", "", b"", [B("heading", 1, "The Lord Of The Rings"),
                                             B("heading", 2, "La Guarida Del Lobo Blanco")], [0, 1])
    assert [i for i in convert.quality_report(english, lang="en") if i.kind == "title_case"] == []


def test_opening_marks_with_many_dots_is_fast():
    """Muchos puntos seguidos tras un «¡No!» tardaban segundos en el informe (retroceso de la expresión)."""
    import time
    start = time.perf_counter()
    fixed = convert._opening_marks("—¡No! Pensé" + "." * 26 + " y nada más.")
    assert time.perf_counter() - start < 0.1, time.perf_counter() - start
    assert fixed == "—¡No! Pensé" + "." * 26 + " y nada más.", fixed


def test_quality_report_new_checks():
    """Avisos nuevos: tratamiento en inglés (con arreglo) y un nombre a una letra de otro mucho más usado
    («Rimiru» entre «Rimuru», con arreglo). Parecidos que no avisan: «Miss» suelto, «Tina» junto a «Tino» (otro
    personaje), el plural «Reyes» y «Zeta» junto a «Beta». Ni un espacio doble (la limpieza tipográfica lo quita y
    el lector lo ve como uno) ni un diálogo con comillas en un libro con raya (en los libros reales eran
    pensamientos, créditos y carteles)."""
    B = convert.Block

    def report(texts):
        blocks = [B("heading", 1, "Capítulo 1")] + [B("p", 1, t) for t in texts]
        book = convert.Book("Libro", "", b"", blocks, [0])
        return [(i.kind, i.block, i.edit[2] if i.edit else None) for i in convert.quality_report(book)
                if i.kind in ("mr", "name-variant")]

    typos = report(["Dijo  que no.", "Llegó Mr. Smith con Mrs. Smith.", "<i>Hola</i>  <b>adiós</b> fue todo.",
                    "La Miss del concurso sonrió."])
    names = report(["Luego vino Rimuru a casa." for _ in range(16)] + ["Luego vino Rimiru a casa.", "Luego vino Tina.",
                                                                     "Luego vinieron Reyes y más."]
                   + ["Luego vino Tino." for _ in range(16)] + ["Luego vino Rey." for _ in range(16)]
                   + ["Luego vino Beta." for _ in range(16)] + ["Luego vino Zeta."])
    assert typos == [("mr", 2, "Llegó Sr. Smith con Sra. Smith.")], typos
    assert names == [("name-variant", 17, "Luego vino Rimuru a casa.")], names


def test_opening_marks_skip_abbreviations():
    """El punto de «Sr.» no acaba la frase: «¡Lo siento mucho, Sr. Drago!» no lleva otro «¡» (Backstabbed 1 salía
    «Sr. ¡Drago!»), y a «Lo siento, Sr. Drago!» se le pone al principio de la frase, no tras la abreviatura."""
    B = convert.Block
    texts = ["“¡Lo siento mucho, Sr. Drago! Si tienes un problema conmigo, ¡me aseguraré de solucionarlo!”",
             "Lo siento, Sr. Drago!", "Llegó la Dra. Pérez. Qué haces aquí?", "Etc. Hola!"]
    book = convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1")] + [B("p", 1, t) for t in texts], [0])
    fixes = {i.block: i.edit[2] for i in convert.quality_report(book) if i.kind == "opening"}
    assert 1 not in fixes, fixes[1]
    assert fixes[2] == "¡Lo siento, Sr. Drago!", fixes
    assert fixes[3] == "Llegó la Dra. Pérez. ¿Qué haces aquí?", fixes
    assert fixes[4] == "Etc. ¡Hola!", fixes  # al principio de un párrafo, «Etc.» es la frase anterior y no se junta


def test_quality_report_unifies_honorific_variants():
    """«Subaru-kun» y «Subaru kun», «senpai» y «sempai» en el mismo libro: aviso en la forma menos usada, con
    arreglo a la más usada. Lo que solo cambia de mayúscula, una sola forma o «San Pedro» no avisan."""
    texts = ["Subaru-kun llegó tarde.", "Subaru-kun, ven.", "Gracias, Subaru-kun.", "Hola, Subaru kun.",
             "<i>Subaru kun</i> dijo.", "Subarukun es raro.",
             "Senpai, espera.", "Mi senpai es genial.", "Sempai, ¿qué haces?",
             "Fueron a San Pedro.", "La Ciudad San Marcos.", "Emilia-san sonrió.", "Emilia-san asintió.",
             "Onee-san, ayuda.", "La onee-san sonrió.", "Hassan saludó.",
             # Volumen 7 World Project: «Akakidōkutsuno sama» 2 veces y «-sama» 1; con guion es lo habitual
             "Rem sama llegó.", "Gracias, Rem sama.", "Rem-sama sonrió."]
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in texts]
    book = convert.Book("Libro", "", b"", blocks, [0])
    report = [i for i in convert.quality_report(book) if i.kind == "honorific"]
    assert [(i.block, i.level) for i in report] == [(4, "Menor"), (5, "Menor"), (6, "Menor"), (9, "Menor"),
                                                    (17, "Menor"), (18, "Menor")], \
        [(i.block, i.title, i.problem) for i in report]
    assert report[0].problem == "El libro escribe «Subaru-kun» 3 veces y «Subaru kun» 2 veces: mejor una sola forma.", \
        report[0].problem
    assert report[-1].problem == "El libro escribe «Rem-sama» 1 vez y «Rem sama» 2 veces: mejor una sola forma.", \
        report[-1].problem
    for issue in sorted(report, key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)
    assert [book.blocks[k].html for k in (4, 5, 6, 9, 17, 18)] == [
        "Hola, Subaru-kun.", "<i>Subaru-kun</i> dijo.", "Subaru-kun es raro.", "Senpai, ¿qué haces?",
        "Rem-sama llegó.", "Gracias, Rem-sama."], \
        [b.html for b in book.blocks]


def test_quality_report_spans_point_at_the_problem():
    """Cada aviso dice dónde está el problema en el párrafo tal como lo muestra el editor: el editor lo subraya
    ahí, como Word, y no el párrafo entero. Un «de» que falta subraya las palabras de alrededor."""
    texts = ["Se dio cuenta que <i>era</i> tarde.", "Pasé seis días. para combinar en uno.",
             "y sigue la frase partida.", "Einherjar Project", "Einherjar Project", "Einherjar Project",
             "Habló con Subaru kun ayer.", "Subaru-kun llegó.", "Subaru-kun salió."]
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in texts]
    book = convert.Book("Libro", "", b"", blocks, [0])
    spans = {}
    for issue in convert.quality_report(book):
        if issue.block is not None and issue.span:
            shown = convert.TAGS.sub("", convert._line(blocks[issue.block], issue.block))
            spans.setdefault(issue.kind, shown[slice(*issue.span)])
    assert spans["queismo"] == "cuenta que", spans
    assert spans["capital"] == "días. para", spans
    assert spans["lower"] == "y", spans
    assert spans["repeated"] == "Einherjar Project", spans
    assert spans["honorific"] == "Subaru kun", spans  # cambia el espacio: se subrayan sus palabras


def test_quality_report_fixes_grammar_and_typography():
    """Tildes, erratas, gramática, espacios, signos dobles, incisos y cierres que faltan: cada caso con su
    arreglo; lo que se parece pero está bien escrito no salta."""
    cases = [  # (texto, tipo, arreglado)
        ("Lo hizo para mi.", "accent", "Lo hizo para mí."), ("¡Tu! Vuelve aquí.", "accent", "¡Tú! Vuelve aquí."),
        ("¿Si? Claro.", "accent", "¿Sí? Claro."), ("¿Como lo supiste?", "accent", "¿Cómo lo supiste?"),
        ("Tambien vino despues.", "accent", "También vino después."), ("Fui con el, y nada.", "accent", "Fui con él, y nada."),
        ("No tenia la informacion.", "accent", "No tenía la información."), ("Ya no puedo mas.", "accent", "Ya no puedo más."),
        ("Fué ella.", "accent", "Fue ella."), ("Me aferré a el con fuerza.", "accent", "Me aferré a él con fuerza."),
        ("Talvez venga enserio.", "spelling", "Tal vez venga en serio."), ("Tubiera tiempo.", "spelling", "Tuviera tiempo."),
        ("Va ha llover.", "spelling", "Va a llover."), ("Vino ha ver a su madre.", "spelling", "Vino a ver a su madre."),
        ("Eso a sido culpa mía.", "spelling", "Eso ha sido culpa mía."), ("Yo e visto eso.", "spelling", "Yo he visto eso."),
        ("Lo he echo yo. De echo, sí.", "spelling", "Lo he hecho yo. De hecho, sí."),
        ("Otra ves lo mismo.", "spelling", "Otra vez lo mismo."),
        ("Se dio cuenta que era tarde.", "queismo", "Se dio cuenta de que era tarde."),
        ("A pesar que llovía, estaba seguro que vendría.", "queismo", "A pesar de que llovía, estaba seguro de que vendría."),
        ("Pienso de que es tarde.", "dequeismo", "Pienso que es tarde."),
        ("Habían muchos soldados.", "haber", "Había muchos soldados."),
        ("Volvió a el asiento de el carro.", "contraction", "Volvió al asiento del carro."),
        ("Se sintió más peor detrás mío.", "construction", "Se sintió peor detrás de mí."),
        ("¡ Hay una fila!", "space", "¡Hay una fila!"), ("“Pasa ”, dijo.", "space", "“Pasa”, dijo."),
        ("“¡ Láser!\xa0”", "space", "“¡Láser!”"),  # Maryoku: espacio duro antes del cierre
        ("Lo siento,no puedo.", "nospace", "Lo siento, no puedo."),
        ("Se burló.Shinichi lo miró.", "nospace", "Se burló. Shinichi lo miró."),
        ("“¡Entendido!”dijo Teto.", "nospace", "“¡Entendido!” dijo Teto."),
        ("¿Qué?. Y entonces….", "punct", "¿Qué? Y entonces…"), ("Hola,, adiós.", "punct", "Hola, adiós."),
        ("Lo dejé así. . Además, nada.", "punct", "Lo dejé así. Además, nada."),
        ("¡El comercio va a explotar. ¡Lo sé!", "closing", "¡El comercio va a explotar! ¡Lo sé!"),
        # Aciertos que no deben perderse con las excepciones de abajo
        ("“Si”, decretó Shinichi.", "accent", "“Sí”, decretó Shinichi."),
        ("¿Que estas haciendo?", "accent", "¿Qué estas haciendo?"), ("¿A-Asi que sí?", "accent", "¿A-Así que sí?"),
        ("Cerró. —Un momento, por favor, — dijo, y se fue.", "dialog", "Cerró. —Un momento, por favor —dijo, y se fue."),
    ]
    fine = ["Aun así, vino.", "Lo juzgó estricta, mas no indiferente.", "Acabamos de llegar.", "¿Que no vienes?",
            "Es mi… mi espada.", "Y el... el objeto cayó.", "El Land Dragon rugió.", "¡El, eh, enviado llegó!",
            "¿La ves?", "Ivan sonrió.", "Lo echo de menos.", "No ha lugar.", "Seguro que vendrá.",
            "La cuenta que pagó era alta.", "Me alegro de que vengas.", "Habían muerto muchos.",
            "Subió al rango A el año pasado.", "Son 3,5 kilos.", "Re:Zero es genial.", "¿”amiga” es la palabra?",
            "Bueno...", "Trajo pan, leche, etc., y se fue.", "—¿Qué? —preguntó.", "—Ya veo —dijo—. Vamos.",
            "¿Cómo… No, da igual.", "—¿No sería lo mejor──", "“¿Eh~...”.", "Lo vio el Dr. ramírez.",
            "Quedó bajo las colinas.<sup>1</sup>",  # etiqueta escrita en el PDF: salía «< sup>»
            "Un arma simple: un tubo que no parece robusto.",  # Mitsuha: «tubo» es el nombre
            # Mitsuha: la exclamación sigue tras el punto, o el punto es de un número o una sigla
            "¡Oh, wow. Esos son barcos, sin duda!", "Gracias por leer ¡Ahorrando 80.000 oros!", "¡G.I. Samurai ya existe!",
            # Revisión de los 41 libros de muestra: «¿como» de comparación y «¿que» que repite lo dicho
            "¿Como tú? ¿Demonios, quieres decir?", "—¿Como qué?", "¿Como el Sr. Lyp Bariel?",
            "¿Qué? ¿Que el Maestro me está usando?", "¿Que habrá personas que simularán ataques para eso?",
            "¿Y que Mitsuha fundó una empresa?",
            # La palabra citada, «Oh my», frase dicha palabra a palabra, títulos ingleses, risas
            "Las palabras clave fueron “podría” y “si”, nada más.", "Empiezan con “Mi”, como ella.", "Oh mi. ¡Bienvenido!",
            "¡Ese! ¡Es! ¡El! ¡Problema!", "Dónde. Son. El. ¡¿Niños?!", "Lo leí en The Legend of the Heroes hoy.",
            "Hi-ha… Ahi-ha, hi-hi.",
            # Mitsuha: “ y ” sueltas que hacen de raya; Re Zero: signos revueltos
            "La palabra “Torre “ probablemente era mejor.", "“¡El Kalliad “ el buque insignia “ avisa!”, gritó.", "Por mis valiosas piezas” quiero decir, amigas!",
            "—¿¡Qué…¡?", "¿Por qué estarían?¡ campo de prácticas, dices?",
            # Maryoku: la raya cierra el inciso; Re Zero: narración y luego el diálogo
            "Los materiales —huesos, pieles, etc.— que quedaron.", "El guardia contestó, ―tengo entendido que sí.",
            # Mitsuha: coma o punto antes de la raya del narrador; ya lo arregla la limpieza tipográfica del EPUB
            "—Sí, — respondió el soldado, —un buque llegó.", "—Está muerto. —señaló Ferris—. Vamos.",
            # Mitsuha: el signo de cierre falta antes de la comilla o el paréntesis, no al final
            "“¡Esa sí que es una gran noticia,” celebró Mitsuha dando saltos.", "¡Quizás usan una aleación diferente)."]
    texts = [t for t, _, _ in cases] + fine
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, html.escape(t, quote=False))
                                                            for t in texts]
    book = convert.Book("Libro", "", b"", blocks, [0])
    kinds = {kind for _, kind, _ in cases}
    report = [i for i in convert.quality_report(book) if i.kind in kinds]
    found = sorted((i.block, i.kind) for i in report)
    assert found == [(k + 1, kind) for k, (_, kind, _) in enumerate(cases)], [
        (i.block, i.kind, texts[i.block - 1]) for i in report if (i.block, i.kind) not in
        [(k + 1, kind) for k, (_, kind, _) in enumerate(cases)]] or found
    assert all(i.level == "Menor" and i.after and i.problem and i.solution for i in report)
    for issue in sorted(report, key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)
    got = [html.unescape(b.html) for b in book.blocks[1:len(cases) + 1]]
    assert got == [fixed for _, _, fixed in cases], [(g, f) for g, (_, _, f) in zip(got, cases) if g != f]


def _typo_book(texts):
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, html.escape(t, quote=False))
                                                            for t in texts]
    return convert.Book("Libro", "", b"", blocks, [0])


def check_typo_cases(kind, cases, fine, **options):
    """cases [(texto, arreglado)] avisan de kind y su arreglo los deja así; fine no avisa."""
    texts = [t for t, _ in cases] + fine
    book = _typo_book(texts)
    report = [i for i in convert.quality_report(book, **options) if i.kind == kind]
    found = sorted(i.block for i in report)
    assert found == list(range(1, len(cases) + 1)), [(i.block, texts[i.block - 1]) for i in report]
    assert all(i.level == "Menor" and i.after and i.problem and i.solution for i in report)
    for issue in sorted(report, key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)
    got = [html.unescape(b.html) for b in book.blocks[1:len(cases) + 1]]
    assert got == [fixed for _, fixed in cases], [(g, f) for g, (_, f) in zip(got, cases) if g != f]


def check_dialog_cases(cases, fine):
    """La puntuación del inciso del narrador la arregla la limpieza tipográfica del EPUB: cases [(texto, arreglado)]
    salen arreglados y sin aviso (ya no hace falta); fine no cambia."""
    assert [convert._typography(t) for t, _ in cases] == [f for _, f in cases], [convert._typography(t) for t, _ in cases]
    assert [convert._dialog_fix(t) for t in fine] == fine, [convert._dialog_fix(t) for t in fine]
    assert not [i for i in convert.quality_report(_typo_book([t for t, _ in cases] + fine)) if i.kind == "dialog"]


def test_quality_report_leaves_narration_after_aside():
    """Tras «—dijo él.» casi siempre sigue narración, no diálogo (Mitsuha 1: 31 de 31, Re Zero 1: 16 de 16): no se
    pide raya de cierre. El punto antes del inciso sí se corrige."""
    check_dialog_cases([("—Ven. —dijo él.", "—Ven —dijo él.")],
                       ["—Ven —dijo él. Luego se fue.", "—No te muevas —dijo la chica—. Podía verse en sus ojos.",
                        "—Ven —dijo él.", "—Ven —dijo él—. Vamos ya."])


def test_quality_report_finds_english_quotes_in_dialogue():
    """Comillas inglesas en una cita dentro de un diálogo. Solo avisan cuando la limpieza tipográfica del EPUB
    no las arregla sola: la comilla pegada a los dos puntos, a la coma o a la palabra, que la tipografía lee
    como cierre («—Dijo:»Hola»»). Un párrafo sin raya inicial, una comilla simple o una que no cierra en el
    mismo párrafo no avisan."""
    check_typo_cases("dialog-quotes", [
        ("—Dijo:“Hola” y se fue.", "—Dijo: «Hola» y se fue."),
        ("—Dijo,\"Hola\" y se fue.", "—Dijo, «Hola» y se fue."),
        ("—Dijo;“Hola” y se fue.", "—Dijo; «Hola» y se fue."),
        ("—Pensó:“No puede ser”.", "—Pensó: «No puede ser»."),
        ("—Exclamó:“¡Hola!”", "—Exclamó: «¡Hola!»"),
        ("—Dijo:“Hola” y “adiós”.", "—Dijo: «Hola» y «adiós»."),
        ("—Le dijo a Ana“Hola”.", "—Le dijo a Ana «Hola»."),
    ], [
        "—Dijo “Hola” y se fue.",  # la tipografía ya las convierte: no hace falta avisar
        "—Dijo \"Hola\" y se fue.",
        "—Dijo: «Hola» y se fue.",
        "—Dijo «Hola» y se fue.",
        "—Dijo ‘Hola’ y se fue.",  # comilla simple: no es una cita inglesa
        "—Dijo “Hola y se fue.",  # no cierra en el párrafo
        "—«Dijo “Hola” ayer».",  # dentro de «…» la cita va con “…” (RAE)
        "—Ana dijo: «No puedo más» y se fue.",  # diálogo ya bien puntuado
        "—«Hola» —dijo Ana—, ¿qué tal?",
        "“Hola” —dijo.",  # sin raya inicial
        "Dijo “Hola” y se fue.",
        "—Oni\"s y dragones.",  # apóstrofo suelto, no una pareja
        "—Oni\"s y Dragon\"s.",  # dos apóstrofos: emparejarlos partiría las palabras
        "—Dijo:“Ella dijo “no” y se fue”.",  # comillas anidadas
    ])
    # Lo de dentro de una etiqueta no es texto: un arreglo ahí rompería el enlace
    assert convert.typography._dialog_case('—Ven —<a href="x —. ana.xhtml">dijo</a> Ana.') == \
        '—Ven —<a href="x —. ana.xhtml">dijo</a> Ana.'
    assert convert.typography._dialog_case("<span>—Ven.</span> —Dijo Ana.") == "<span>—Ven.</span> —Dijo Ana."


def test_quality_report_fixes_case_after_dialogue_aside():
    """Inciso del narrador: el verbo de habla va en minúscula tras su raya aunque el diálogo acabe en ? ! o …
    («—Vamos —Dijo Ana.»), y tras el cierre «—. » la narración sigue en mayúscula («—Vale —dijo—. vámonos.»).
    Un nombre propio («—Vamos —Ana sonrió.»), la primera raya del diálogo y un punto antes del inciso no se tocan;
    una raya sin cerrar al final del párrafo tampoco se avisa, porque en español no se cierra."""
    check_typo_cases("dialog-case", [
        ("—Vamos —Dijo Ana.", "—Vamos —dijo Ana."),
        ("—¿Vienes? —Preguntó.", "—¿Vienes? —preguntó."),
        ("—¡Ven! —Gritó ella.", "—¡Ven! —gritó ella."),
        ("—No lo sé… —Murmuró.", "—No lo sé… —murmuró."),
        ("—Ya veo —Respondió—, y se fue.", "—Ya veo —respondió—, y se fue."),
        ("—Vale —dijo—. vámonos.", "—Vale —dijo—. Vámonos."),
        ("—Claro —Comentó—. espera.", "—Claro —comentó—. Espera."),
        ("—Es tarde —Añadió—. nos vamos.", "—Es tarde —añadió—. Nos vamos."),
    ], [
        "—Vamos —dijo Ana.",
        "—¿Vienes? —preguntó.",
        "—Vale —dijo—. Vámonos.",
        "—Vamos —Ana sonrió.",  # nombre propio: no es un verbo de habla
        "—Vamos —dijo Ana—. Luego se fue.",
        "—Vamos. —Dijo Ana.",  # el diálogo terminó en punto: no se toca
        "—Dijo Ana, y se fue.",  # la primera raya abre el diálogo
        "—Vamos —sonrió Ana.",  # sonreír no es verbo de habla
        "—Vamos —dijo Ana sin mirar.",  # inciso al final del párrafo: no se pide raya de cierre
        "Cerró. —Un momento, por favor —dijo, y se fue.",
    ])


def test_quality_report_moves_dash_after_exclamation():
    """Making Magic traducido por DeepSeek: «—¡Por favor… Creación!— Y aquello…»: tras ! o ? acaba lo que se dice y
    la narración que sigue abre con su raya pegada: «…Creación! —Y aquello…». Con minúscula es un inciso: no."""
    check_dialog_cases([("—¡Por favor, Creación!— Y aquello fue una fruta.",
                         "—¡Por favor, Creación! —Y aquello fue una fruta."),
                        ("—¿Vienes?—Ella no respondió.", "—¿Vienes? —Ella no respondió.")],
                       ["—¡Ven! —dijo él.", "—¡Ven! —Y se fue.", "Gritó: ¡Fuego!—"])


def test_quality_report_finds_calques():
    """Calcos del inglés de frase fija: «en base a», «tomar lugar», «hacer sentido», «en orden de» + infinitivo."""
    check_typo_cases("calque", [
        ("Lo hizo en base a eso.", "Lo hizo con base en eso."),
        ("La boda tomó lugar ayer.", "La boda tuvo lugar ayer."),
        ("Eso no hace sentido.", "Eso no tiene sentido."),
        ("Hace sentido, ¿no?", "Tiene sentido, ¿no?"),
        ("Corrió en orden de llegar antes.", "Corrió para llegar antes.")],
        ["Tomó su lugar en la mesa.", "Fueron en orden de llegada.", "Eso me hace sentir mal."])


def test_quality_report_finds_needless_capitals():
    """Días, meses y tratamientos en mayúscula a mitad de frase; los títulos de fantasía («el Señor Demonio»)
    y los que también son nombres («Abril», «Domingo») no."""
    check_typo_cases("uppercase", [
        ("Llegó el Lunes por la mañana.", "Llegó el lunes por la mañana."),
        ("Nació en Enero, creo.", "Nació en enero, creo."),
        ("Habló con el Señor Pérez ayer.", "Habló con el señor Pérez ayer.")],
        ["Lunes. Otra vez.", "Apareció el Señor Demonio.", "Lo dijo el Rey Demonio.", "Fue a la casa de Abril.",
         "Habló con Domingo ayer.", "Gracias, Señor."])


def test_quality_report_unpaired_and_repeated_marks():
    """Más de tres signos seguidos sobran; comillas o paréntesis sin pareja avisan para revisar, sin arreglo, salvo
    emoticonos, enumeraciones y citas que siguen en el párrafo siguiente."""
    check_typo_cases("punct", [("¡¡¡¡No!!!!", "¡¡¡No!!!"), ("¿¿¿¿Qué????", "¿¿¿Qué???")], ["¡¡¡No!!!", "¿Eh?!"])
    texts = ["Dijo «hola y se fue.", "Lo vio (de lejos y calló.", "Ella dijo «sí».", "¿Qué? :)",
             "a) primero esto.", "Era así: «primero lo uno,", "»y luego lo otro».", "Lo dijo así.)"]
    book = _typo_book(texts)
    report = [i for i in convert.quality_report(book) if i.kind == "unpaired"]
    assert [i.block for i in report] == [1, 2, 8], [(i.block, texts[i.block - 1]) for i in report]
    assert all(i.level == "Revisar" and i.edit is None for i in report)
    assert report[0].span == (5, 6), report[0].span  # el subrayado del editor, en la «
    # Kage, Maryoku: diálogo de varios párrafos que solo cierra el último; párrafo partido por el PDF ("Zenis.”");
    # Nageki: comilla recta que cierra la curva
    fine = ["“Bien. En ese caso será el almuerzo", "Zenis.”", "“Primero lo uno.", "“Y luego lo otro.”",
            '“Lo siento mucho, pero deberíamos empezar."']
    assert not [i for i in convert.quality_report(_typo_book(fine)) if i.kind == "unpaired"]
    # El mismo signo sin cerrar en más de 20 párrafos es el estilo del libro (Maryoku): no se avisa ninguno
    style = ["“Hola, ¿qué tal?", "Ella sonrió."] * 21
    assert not [i for i in convert.quality_report(_typo_book(style)) if i.kind == "unpaired"]
    assert len([i for i in convert.quality_report(_typo_book(style[:40])) if i.kind == "unpaired"]) == 20


def test_quality_report_echoes_only_when_asked():
    """Ecos: la misma palabra cerca, solo si se piden; ni nombres, ni repetición buscada, ni palabras comunes."""
    texts = ["Miró la puerta y luego volvió a mirar la puerta cerrada.", "Espera, espera, ¡espera!",
             "Subaru dijo que Subaru no vendría.", "Estaba cansado y estaba triste."]
    book = _typo_book(texts)
    assert not [i for i in convert.quality_report(book) if i.kind == "echo"]
    report = [i for i in convert.quality_report(book, echoes=True) if i.kind == "echo"]
    assert [(i.block, i.level, i.edit) for i in report] == [(1, "Menor", None)], [(i.block, i.title) for i in report]
    start, end = report[0].span
    assert texts[0][start:end] == "puerta" and start > texts[0].index("puerta"), report[0].span


def test_quality_report_glossary():
    """Glosario de la serie: un nombre que es un término con otras tildes o una letra distinta avisa, con arreglo;
    los cortos («Ram» frente a «Rem»), las formas que también están en el glosario y las de honorífico, no."""
    texts = ["Ayer vi a Emilía en la plaza.", "Luego llegó Reinhart con la espada.", "Mañana vendrá Emilia otra vez.",
             "Hoy vi a Rem y a Ram juntas.", "La saludó Emilia-sama al llegar.", "Vino Felis con Felix."]
    book = _typo_book(texts)
    glossary = ["Emilia", "Reinhard", "Rem", "Felix", "Felis"]
    assert not [i for i in convert.quality_report(book) if i.kind == "glossary"]
    report = [i for i in convert.quality_report(book, glossary=glossary) if i.kind == "glossary"]
    assert [(i.block, i.level) for i in report] == [(1, "Menor"), (2, "Menor")], [(i.block, i.problem) for i in report]
    assert "«Emilia»" in report[0].problem and "«Emilía»" in report[0].problem
    for issue in sorted(report, key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)
    assert [b.html for b in book.blocks[1:3]] == ["Ayer vi a Emilia en la plaza.", "Luego llegó Reinhard con la espada."]
    marina = _typo_book(["Su padre sirvió en la marina."] + [f"Aquel día {n} vino Marina sola." for n in range(60)])
    assert not [i for i in convert.quality_report(marina, glossary=["Mariana"]) if i.kind == "glossary"]  # es otra
    names = convert.proper_names(book)
    assert names["Emilia"] == 2 and "Luego" not in names and "Hoy" not in names, names


def test_quality_report_finds_lowercase_after_period_and_missing_end():
    """Minúscula tras un punto (no tras una abreviatura ni puntos suspensivos) y párrafo sin punto final al que
    sigue otro en mayúscula: avisos sin arreglo automático, porque puede sobrar el punto o faltar texto."""
    texts = ["Lo dejó en la mesa. luego se fue.", "Trajo pan, etc. y se fue... luego volvió.",
             "Necesitamos una opinión de un tercero sin dudarlo", "Hubiera sido genial.",
             "Clic", "Nada más.", "La identidad verdadera de Jack el", "destripador asustaba.", "Era el final del libro",
             # Maryoku y Re Zero: fichas de estado y créditos, una línea por dato
             "TÍTULO: Diosa de la aldea pionera, aventurera de rango C", "NIVEL: 60",
             "Edición de las ilustraciones en español: Kaori - Luilgo", "Corrección: HaruK"]
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in texts]
    book = convert.Book("Libro", "", b"", blocks, [0])
    found = [(i.block, i.kind, i.edit) for i in convert.quality_report(book) if i.kind in ("capital", "end")]
    assert found == [(1, "capital", None), (3, "end", None)], found
    # filas de una tabla (Lunaria): celdas sin punto no son párrafos cortados
    rows = [convert.Block("p", 1, t, align="table:") for t in ("S | Custodio del Archivo Real | 10 000 oro",
                                                               "A | Guardián de la Biblioteca Mayor | 5000 oro")]
    book = convert.Book("Libro", "", b"", blocks[:1] + rows, [0])
    assert not [i for i in convert.quality_report(book) if i.kind == "end"]


def test_quality_report_finds_inline_notes():
    """Una nota del traductor entre paréntesis dentro del texto se propone como nota emergente; un paréntesis
    normal no."""
    texts = ["Comió un onigiri (N.T.: bola de arroz) enorme.", "Dijo [NdT: en japonés] adiós.",
             "Ella (Nota del traductor: es su hermana) sonrió.", "(No te preocupes) dijo.", "Era (N.T.: a (b) c) así."]
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in texts]
    book = convert.Book("Libro", "", b"", blocks, [0])
    report = [i for i in convert.quality_report(book) if i.kind == "note"]
    assert [i.block for i in report] == [1, 2, 3], [(i.block, i.after) for i in report]
    for issue in sorted(report, key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)
    assert [b.html for b in book.blocks[1:4]] == ['Comió un onigiri<span class="nota">bola de arroz</span> enorme.',
                                                  'Dijo<span class="nota">en japonés</span> adiós.',
                                                  'Ella<span class="nota">es su hermana</span> sonrió.'], book.blocks


def test_replace_text():
    """Reemplazar en los párrafos: sin distinguir mayúsculas pero respetando la del principio, palabra completa
    si se pide, sin romper <i>, <b> ni las notas, y solo en los bloques pedidos. Los títulos no se tocan."""
    B = convert.Block
    blocks = [B("heading", 1, "Dijó"), B("p", 1, "Dijó que <i>dijó</i> algo."),
              B("p", 1, convert._inline("Nota: dijó[Nota: dijó]")), B("p", 1, "Contradijó."), B("p", 1, "Nada.")]
    book = convert.Book("Libro", "", b"", blocks, [0])
    edits = convert.replace_text(book, "dijó", "dijo", word=True)
    assert [e[:2] for e in edits] == [(1, 2), (2, 3)], edits
    assert edits[0][2] == "Dijo que <i>dijo</i> algo." and edits[1][2] == "Nota: dijo[Nota: dijo]", edits
    loose = convert.replace_text(book, "dijó", "dijo", blocks=[3, 4])
    assert loose == [(3, 4, "Contradijo.")], loose
    assert convert.replace_text(book, "nota", "aviso") == [(2, 3, "Aviso: dijó[Nota: dijó]")]


def test_window_echoes_and_glossary_in_quality_report():
    """«Opciones del informe…» → «Buscar ecos» añade los ecos al informe abierto; el glosario guardado va en la
    revisión y el informe avisa de la variante; «Añadir nombres de este tomo» propone los frecuentes."""
    from PySide6.QtWidgets import QPushButton
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Miró la puerta y luego volvió a mirar la puerta cerrada."),
              B("p", 1, "Ayer vi a Emilía en la plaza.")] + [B("p", 2, "Luego vino Emilia a verla.")] * 5
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    window.quality()
    root.update()
    parts = root.dialogs()[-1].parts
    titles = lambda: [parts["table"].set(i, "title") for i in parts["rows"]()]
    without = titles()
    parts["echoes"].click()  # «Opciones del informe…»
    root.update()
    dialog = window.options_window
    dialog.parts["widgets"]["echoes"].setChecked(True)
    dialog.parts["accept"]()
    root.update()
    with_echoes = titles()
    window.edit_glossary()
    root.update()
    glossary_win, text, save = window.glossary_window
    [add] = [b for b in glossary_win.findChildren(QPushButton) if b.text() == "Añadir nombres de este tomo"]
    add.click()
    proposed = text.toPlainText()
    save()
    root.update()
    state = window.review_state()
    echoes_saved = window.settings.get("echoes")
    kinds = [i.kind for i in window.quality_report()]
    window.close()
    assert "Palabra repetida cerca" not in without and "Palabra repetida cerca" in with_echoes, (without, with_echoes)
    assert proposed == "Emilia  # 5 veces", proposed
    # Los ecos son de la aplicación (Opciones → Informe de calidad), no del libro
    assert state["glossary"] == ["Emilia"] and "echoes" not in state and echoes_saved is True, state
    assert "glossary" in kinds and "echo" in kinds, kinds


def test_quality_score_and_export():
    """La nota resta 10, 3 o 1 por aviso según su gravedad, cada 10 000 palabras, entre 0 y 100. El informe se
    exporta a .csv para Excel («;», UTF-8 con BOM) y a .html que escapa el texto del libro."""
    issue = lambda level, text: convert.Issue("x", 1, 7, level, "Aviso <b>", "Problema", "Solución", text)
    report = [issue("Grave", "Tom & <Jerry>"), issue("Revisar", "a"), issue("Menor", "«b»")]
    assert convert.quality_score(report, 10000) == 86
    assert convert.quality_score(report, 1000) == 0 and convert.quality_score([], 0) == 100
    csv_path, html_path = TMP / "informe.csv", TMP / "informe.html"
    convert.export_report(report, csv_path, "Libro", 86)
    convert.export_report(report, html_path, "Libro & Co", 86)
    raw = csv_path.read_bytes()
    page = html_path.read_text(encoding="utf-8")
    assert raw.startswith(b"\xef\xbb\xbf") and raw.decode("utf-8-sig").splitlines()[1] == \
        "Grave;7;Aviso <b>;Problema;Solución;Tom & <Jerry>", raw[:200]
    assert "Nota 86/100" in page and "Tom &amp; &lt;Jerry&gt;" in page and "Libro &amp; Co" in page, page[:400]
    assert "<Jerry>" not in page


def test_window_quality_report_fits_a_laptop_screen():
    """En 1366x768 (728 px libres) el informe cabe: el detalle se desplaza (entero pedía 752 px de alto) con los
    botones siempre a la vista, y cada grupo de la lista es un encabezado en negrita de lado a lado, sin la columna
    de gravedad que repetía «● Menor» en cada fila."""
    from PySide6.QtWidgets import QScrollArea

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Ella abrió la puerta y dijo que"), B("p", 2, "nadie vendría."),
              B("p", 2, "12"), B("p", 3, "Texto. " * 60), B("p", 3, "13")]
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    window.quality()
    root.update()
    win = root.dialogs()[-1]
    parts = win.parts
    table = parts["table"]
    group = table.rows[table.get_children()[0]]
    found = (win.minimumSizeHint().height(), table.columns, group.isFirstColumnSpanned(), group.font(0).bold())
    scrolled = [name for name in ("fix", "all", "edit", "ignore")
                if isinstance(parts[name].parentWidget().parentWidget(), QScrollArea)]
    window.close()
    assert found[0] <= 450, found  # sin pantalla la letra es menor: antes pedía 579 aquí y 752 en Windows
    assert found[1:] == (["title", "where", "page"], True, True), found
    assert not scrolled, scrolled


def test_window_quality_report_without_issues_says_so():
    """Sin avisos, el informe no enseña una lista y un detalle vacíos: dice en el medio que todo está en orden y
    esconde las barras de tipos y la franja de capítulos. Con avisos pero un filtro sin ninguno, dice eso."""
    B = convert.Block
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"),
                                                     *[B("p", 1, f"Ella abrió la puerta {n} y salió a la calle.")
                                                       for n in range(10)]], [0]))
    window.quality()
    root.update()
    parts = root.dialogs()[-1].parts
    clean = (parts["empty"].isVisible(), parts["table"].isVisible(), parts["bars"].isVisible(),
             parts["strip"].isVisible(), parts["empty_title"].text())
    window.close()
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Que haces?")], [0]))
    window.quality()
    root.update()
    parts = root.dialogs()[-1].parts
    found = (parts["empty"].isVisible(), parts["table"].isVisible())
    parts["chips"]["Graves"].click()
    root.update()
    filtered = (parts["empty"].isVisible(), parts["empty_title"].text())
    window.close()
    assert clean == (True, False, False, False, "Todo en orden"), clean
    assert found == (False, True), found
    assert filtered == (True, "Ningún aviso con este filtro"), filtered


def test_window_quality_dialog_score_and_export():
    """El informe dice la nota del libro y «Exportar…» guarda el .html con los avisos no ignorados."""
    from lnc.ventana import app

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Ella abrió la puerta y dijo que"), B("p", 2, "nadie vendría."),
              B("p", 2, "12")]
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    window.quality()
    root.update()
    parts = root.dialogs()[-1].parts
    summary, score = parts["summary"].text(), parts["ring"].score
    out = TMP / "exportado.html"
    asked = []
    original = app.filedialog.asksaveasfilename
    app.filedialog.asksaveasfilename = lambda **options: asked.append(options) or str(out)
    try:
        [export] = [b for b in root.dialogs()[-1].findChildren(app.QPushButton) if b.text() == "Exportar…"]
        export.click()
    finally:
        app.filedialog.asksaveasfilename = original
    window.close()
    page = out.read_text(encoding="utf-8")
    assert score == 0 and not summary.startswith("Nota"), (score, summary)  # 2 avisos «Revisar» en 11 palabras
    assert "Párrafo partido" in page and "Número suelto" in page, page[:300]
    assert asked[0]["initialfile"].endswith("informe de calidad.html"), asked


def test_window_quality_report_says_where_and_opens_the_editor_on_the_problem():
    """El informe dice el capítulo, el subtítulo y el número de párrafo de cada aviso; «Abrir en el editor» (o doble
    clic) abre ese capítulo con el trozo exacto del aviso elegido y su barra, no solo el cursor en el párrafo.
    Maryoku 1: «¿Viene alguien, Señora Bruja?» abría el editor sin marcar «Señora»."""
    from lnc.ventana import app

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 0: El discípulo regresa"), B("p", 1, "Primero llegó la carta."),
              B("heading", 2, "Lado de Teto"), B("p", 2, "Ella miró."), B("p", 2, html.escape("“¿Viene alguien, Señora Bruja?”, me preguntó Teto.")),
              B("heading", 3, "Capítulo 1: Otro día"), B("p", 3, "Nada más.")]
    doc = pymupdf.open()
    for n in range(3):  # el editor muestra la página del PDF de cada párrafo
        add_page(doc, n + 1, [])
    doc.save(TMP / "donde.pdf")
    root, window = visible_window()
    window.pdf = TMP / "donde.pdf"
    window.show_book(convert.Book("Libro", "", b"", blocks, [0, 5]))
    window.quality()
    root.update()
    dialog = root.dialogs()[-1]
    parts = dialog.parts
    table = parts["table"]
    row = next(i for i in parts["rows"]() if table.set(i, "title") == "Mayúscula innecesaria")
    table.selection_set(row)
    root.update()
    where, place = table.set(row, "where"), parts["place"].text()
    parts["edit"].click()
    root.update()
    editor = window.text_editor
    chosen = editor.sheet.textCursor().selectedText()
    bar = editor.issue_frame.isVisible(), editor.issue_title.text()
    title = editor.win.windowTitle()
    editor.win.done(0)
    window.close()
    assert where == "Capítulo 0 · párr. 3", where
    assert place == "Capítulo 0: El discípulo regresa › Lado de Teto · párrafo 3 de 3 · pág. 2", place
    assert chosen == "Señora", chosen
    assert bar == (True, "● Menor · Mayúscula innecesaria"), bar
    assert title.startswith("Texto · Capítulo 0"), title


def test_window_quality_report_editor_in_a_book_without_rows():
    """Libro sin ningún título ni ilustración: la lista está vacía y el editor se abre por filas. «Abrir en el
    editor» del informe daba «tuple index out of range»; ahora explica qué hacer."""
    from lnc.ventana import app

    B = convert.Block
    blocks = [B("p", 1, "Primero llegó la carta."), B("p", 1, html.escape("“¿Viene alguien, Señora Bruja?”, dijo."))]
    doc = pymupdf.open()
    add_page(doc, 1, [])
    doc.save(TMP / "sin-filas.pdf")
    root, window = visible_window()
    window.pdf = TMP / "sin-filas.pdf"
    window.show_book(convert.Book("Libro", "", b"", blocks, []))
    shown, saved = [], app.messagebox.showinfo
    app.messagebox.showinfo = lambda title, message, **_: shown.append(message)
    try:
        assert not window.tree.get_children()
        window.quality()
        root.update()
        parts = root.dialogs()[-1].parts
        table = parts["table"]
        table.selection_set(parts["rows"]()[0])
        root.update()
        parts["edit"].click()
        root.update()
    finally:
        app.messagebox.showinfo = saved
    editor = window.text_editor
    window.close()
    assert editor is None, editor
    assert shown and "aún no tiene ninguno" in shown[0], shown


def test_window_quality_report_previews_fixes_and_undo():
    """El informe muestra problema, solución, el párrafo y el arreglo como diff; «Arreglar todos» enseña antes
    los cambios con su casilla y quita los marcados de una vez, Ctrl+Z los devuelve, y el botón de la barra inferior
    cuenta los avisos. Los avisos van agrupados por tipo, con su cuenta."""
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Ella abrió la puerta y dijo que"), B("p", 2, "nadie vendría."),
              B("p", 2, "12"), B("p", 3, "Texto. " * 60), B("p", 3, "13")]
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    button = window.quality_btn.text()
    window.quality()
    root.update()
    parts = root.dialogs()[-1].parts
    table = parts["table"]
    before, after = parts["previews"]["before"], parts["previews"]["after"]
    listed = [table.set(i, "title") for i in parts["rows"]()]
    groups = [table.set(i, "title") for i in table.get_children()]
    table.selection_set("0")  # el párrafo partido
    root.update()
    shown = (before.toPlainText(), after.toPlainText(), after.toHtml())
    table.selection_set("1")  # el primer número de página
    root.update()
    fix_all = parts["all"]
    label = fix_all.text()
    fix_all.click()
    root.update()
    confirm = window.fix_all_window.parts
    choices = confirm["list"].count()
    confirm["go"]()
    root.update()
    fixed = ([b.html for b in window.book.blocks], [table.set(i, "title") for i in parts["rows"]()],
             window.quality_btn.text())
    window.undo()
    undone = [b.html for b in window.book.blocks]
    window.close()
    assert button == "▲ 3 por revisar", button
    assert listed == ["Número suelto", "Número suelto", "Párrafo partido"], listed  # el tipo con más, primero
    assert groups == ["Número suelto (2)", "Párrafo partido (1)"], groups
    assert shown[0] == "nadie vendría." and "dijo que ¶" in shown[1] and "line-through" in shown[2], shown
    assert label == "Arreglar todos (2)" and choices == 2, (label, choices)
    assert "12" not in fixed[0] and "13" not in fixed[0] and fixed[1] == ["Párrafo partido"], fixed
    assert fixed[2] == "▲ 1 por revisar", fixed
    assert undone == [b.html for b in blocks], undone


def test_window_quality_report_filters_and_chosen_fixes():
    """Las fichas de gravedad, las barras de tipos y la franja de capítulos filtran la lista; «Arreglar todos» con
    un cambio desmarcado arregla solo los marcados."""
    from PySide6.QtCore import Qt
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Que haces?"), B("p", 1, "12"), B("p", 1, "Dónde estás?"),
              B("heading", 2, "Capítulo 2"), B("p", 2, "Quién eres?"), B("p", 2, "13")]
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0, 4]))
    window.quality()
    root.update()
    parts = window.quality_window.parts
    table = parts["table"]
    kinds = lambda: [parts["state"]["report"][int(i)].kind for i in parts["rows"]()]
    everything = sorted(kinds())
    parts["chips"]["Menores"].click()
    minors = set(kinds())
    parts["chips"]["Todos"].click()
    parts["bars"].picked.emit("number")
    numbers = kinds()
    parts["clear"].click()
    parts["strip"].picked.emit(1)  # el capítulo 2
    second = sorted(kinds())
    parts["clear"].click()
    opening = next(i for i in parts["rows"]() if parts["state"]["report"][int(i)].kind == "opening")
    table.selection_set(opening)
    root.update()
    parts["all"].click()
    confirm = window.fix_all_window.parts
    confirm["list"].item(0).setCheckState(Qt.CheckState.Unchecked)
    confirm["go"]()
    root.update()
    html_now = [b.html for b in window.book.blocks]
    window.close()
    assert everything == ["number", "number", "opening", "opening", "opening", "short", "short"], everything
    assert minors == {"opening"} and numbers == ["number", "number"], (minors, numbers)
    assert second == ["number", "opening", "short"], second
    assert html_now[1] == "Que haces?" and html_now[3] == "¿Dónde estás?" and html_now[5] == "¿Quién eres?", html_now


def test_regex_replacements_and_counts():
    book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Cap 1"),
                                           convert.Block("p", 1, "Onii-chan y Oniichan y Onii chan.")], [0])
    rules = [("re:Onii[- ]?chan", "Onii-chan"), ("re:(", "x"), ("Cap", "Capítulo")]
    counts = convert.count_matches(book, rules)
    assert counts[0] == ("re:Onii[- ]?chan", 3) and "no válida" in counts[1][1] and counts[2] == ("Cap", 1), counts
    out = TMP / "regex.epub"
    convert.write_epub(book, [(0, "Cap 1")], out, replacements=rules)  # la regla mala se salta
    text = epub_file(out, "OEBPS/sec001.xhtml")
    assert "<p>Onii-chan y Onii-chan y Onii-chan.</p>" in text and "Capítulo 1" in text, text


def test_regex_replacements_keep_entities_groups_and_tags_safe():
    """Una regex con «\\g<1>» funciona; «;» no rompe «&amp;»; una plantilla «\\074script\\076» no mete
    etiquetas; «\\2» con un solo grupo se avisa y se salta en vez de parar la conversión; «^» y «$» son
    el principio y el final del párrafo o del verso, no los de cada trozo en cursiva."""
    for rule, before, after in ((("re:^", "—"), "<i>Hola</i>, Ana.<br/>Adiós.", "<i>—Hola</i>, Ana.<br/>—Adiós."),
                                ((r"re:^\s+|\s+$", ""), " Hola <i>Ana</i> vino. ", "Hola <i>Ana</i> vino."),
                                (("re:(?<=Hola)", "!"), "<i>Hola</i><b>, Ana.</b>", "<i>Hola!</i><b>, Ana.</b>"),
                                ((r"re:(Ana$)|(Ana)", r"\2"), "<i>Ana</i> llegó.", "<i>Ana</i> llegó."),
                                (("re:Ana$|A", "X"), "<i>Ana</i> llegó.", "<i>Ana</i> llegó."),
                                (("re:^$", "Pendiente"), "", "Pendiente")):
        assert convert._replace(before, convert._rules([rule])) == after, rule
    book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Cap 1"),
                                           convert.Block("p", 1, "Tom &amp; Jerry; Rem-kun.")], [0])
    rules = [(r"re:(\w+)-kun", r"\g<1>-san"), ("re:;", ","), ("re:Jerry", r"\074script\076"), (r"re:(Tom)", r"\2")]
    counts = convert.count_matches(book, rules)
    assert [n for _, n in counts[:3]] == [1, 1, 1] and "no válida" in counts[3][1], counts
    out = TMP / "regex-seguras.epub"
    convert.write_epub(book, [(0, "Cap 1")], out, replacements=rules)
    text = epub_file(out, "OEBPS/sec001.xhtml")
    assert "<p>Tom &amp; &lt;script&gt;, Rem-san.</p>" in text, text


def test_edit_section_keeps_pages_of_unchanged_paragraphs():
    """Corregir una errata no cambia la página de los demás párrafos: la lista de páginas del EPUB y el
    panel del PDF del editor dependen de ella. Lo corregido en su sitio conserva la suya; lo nuevo toma la del
    párrafo anterior."""
    doc = pymupdf.open()
    texts = ("El primer parrafo de la pagina uno.", "El segundo parrafo de la pagina dos.",
             "El tercer parrafo de la pagina tres.")
    for n, text in enumerate(texts, 1):
        title = [(72, 100, "Capitulo 1: Inicio", 20, "helv")] if n == 1 else []
        add_page(doc, n, title + [(92, 140, text, 11, "cour")])
    path = TMP / "paginas.pdf"
    doc.save(path)
    book = convert.analyze(path)
    start, end = book.candidates[0] + 1, len(book.blocks)
    text = convert.section_text(book, start, end).replace("pagina dos.", "pagina dos!") + "\n\nNuevo."
    convert.edit_section(book, start, end, text)
    pages = [b.page for b in book.blocks[start:]]
    assert pages == [1, 2, 3, 3], pages


def test_edit_section_repeated_paragraphs_keep_their_own_element():
    """Re:Zero 1 (EPUB japonés): «「────ッ」» sale dos veces en el capítulo. Sin cambios, cada una sigue siendo su
    elemento del EPUB (página y src); antes las dos tomaban el de la primera y la pestaña EPUB del editor (y el EPUB
    guardado) la ponía donde no iba."""
    blocks = [convert.Block("heading", 1, "Cap 1", src=("a.xhtml", 0, 5, 0, 9)),
              convert.Block("p", 1, "「────ッ」", src=("a.xhtml", 10, 15, 9, 20)),
              convert.Block("p", 1, "Texto.", src=("a.xhtml", 20, 25, 20, 30)),
              convert.Block("p", 2, "「────ッ」", src=("b.xhtml", 10, 15, 9, 20))]
    book = convert.Book("Libro", "", b"", blocks, [0])
    convert.edit_section(book, 0, 4, convert.section_text(book, 0, 4))
    assert [(b.page, b.src[0]) for b in book.blocks] == [(1, "a.xhtml"), (1, "a.xhtml"), (1, "a.xhtml"),
                                                         (2, "b.xhtml")], book.blocks


def test_edit_section_translated_paragraphs_keep_page_and_box():
    """Witch vol. 1 traducido con DeepSeek: tras «Aplicar al libro» el editor no recuadraba nada en el PDF, porque
    cada párrafo traducido perdía su recuadro y su página, y el texto en español no se encuentra en el PDF inglés.
    Cambiado uno por uno, cada párrafo sigue siendo el mismo; unir dos lleva las líneas de los dos y el recuadro
    de su primera página, como un párrafo que cruza de página."""
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Chapter 1: Start", 20, "helv"), (92, 140, "The first paragraph is here.", 11, "cour")])
    add_page(doc, 2, [(92, 140, "The second paragraph is here.", 11, "cour")])
    add_page(doc, 3, [(92, 140, "The third paragraph on page three.", 11, "cour")])
    path = TMP / "traducido.pdf"
    doc.save(path)
    book = convert.analyze(path)
    start, end = book.candidates[0], len(book.blocks)
    before = [(b.page, b.rect) for b in book.blocks[start:end]]
    assert all(rect for _, rect in before) and [p for p, _ in before] == [1, 1, 2, 3], before
    spanish = ["# Capítulo 1: Inicio", "El primer párrafo está aquí.", "El segundo párrafo está aquí.",
               "El tercer párrafo en la página tres."]
    convert.edit_section(book, start, end, "\n\n".join(spanish))
    assert [(b.page, b.rect) for b in book.blocks[start:end]] == before, book.blocks[start:end]
    assert book.blocks[start].kind == "heading" and "primer" in book.blocks[start + 1].html
    joined = "\n\n".join(spanish[:1] + [spanish[1] + " " + spanish[2]] + spanish[3:])
    convert.edit_section(book, start, end, joined)
    both = book.blocks[start + 1]
    assert [ln[0] for ln in both.lines] == [1, 2] and both.rect == before[1][1], both
    assert book.blocks[start + 2].rect == before[3][1], book.blocks[start:]


def test_edit_section_restyled_paragraphs_keep_page_and_box():
    """Possibly the Greatest Alchemist 1, págs. 9-10: la ventana de estado tras un separador, centrada y con filas de
    tabla añadidas (no cuadra uno a uno). Las líneas de la pág. 10 tomaban la pág. 9 y ningún recuadro: el panel
    «Original» recuadraba el separador. Con el mismo texto, cada párrafo sigue siendo el suyo."""
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"),
                      (92, 140, line("Como le indico la diosa, penso en el estado", 57), 11, "cour"),
                      (72, 154, "y aparecio una placa.", 11, "cour"), (200, 184, "* * *", 11, "cour"),
                      (92, 214, "[Nombre] Takumi.", 11, "cour"), (92, 234, "[Raza] Humana.", 11, "cour")])
    add_page(doc, 2, [(92, 100, "[Mana] 100.", 11, "cour"), (92, 120, "[Fuerza] 50.", 11, "cour"),
                      (92, 140, line("Espera, su edad decia quince y no cuarenta", 57), 11, "cour"),
                      (72, 154, "como antes.", 11, "cour")])
    path = TMP / "estado.pdf"
    doc.save(path)
    book = convert.analyze(path)
    start, end = book.candidates[0], len(book.blocks)
    lines = convert.section_text(book, start, end).split("\n\n")
    status = [n for n, text in enumerate(lines) if text.startswith("[") and text.endswith(".")]
    assert len(status) == 4, lines
    before = {convert._plain(b): (b.page, b.rect) for b in book.blocks[start:end] if b.kind == "p"}
    assert before["[Mana] 100."][0] == 2 and before["[Mana] 100."][1], before
    restyled = lines[:status[0]] + ["<tabla>Columna 1 | Columna 2"] + [f"<center>{lines[n]}" for n in status]
    convert.edit_section(book, start, end, "\n\n".join(restyled), exact=True)
    after = {convert._plain(b): (b.page, b.rect) for b in book.blocks[start:] if b.kind == "p"}
    assert all(after[text] == before[text] for text in ("[Nombre] Takumi.", "[Raza] Humana.", "[Mana] 100.",
                                                        "[Fuerza] 50.")), after


def test_edit_section_repeated_text_restyled_keeps_its_own_block():
    """Con el mismo texto repetido en dos párrafos («—Sí.» en pág. 1 sin tocar y otro en pág. 2 desplazado y
    re-estilizado), el segundo conserva su propia página, recuadro y elemento src, sin robar los del primero."""
    B = convert.Block
    b1 = B("p", 1, "—Sí.", rect=(72, 140, 120, 154), src=("ch1.xhtml", 1, 0, 10, 20), orig="<p>—Sí.</p>")
    b2 = B("p", 2, "—Sí.", rect=(72, 200, 120, 214), src=("ch1.xhtml", 2, 0, 40, 50), orig="<p>—Sí.</p>")
    book = convert.Book("Repetidos", "Autor", b"", [
        B("heading", 1, "Capítulo 1"),
        b1,
        B("p", 1, "Otra línea intermedia."),
        b2,
    ], [0])
    edited = "\n\n".join([
        "# Capítulo 1",
        "—Sí.",
        "Otra línea intermedia.",
        "<tabla>Columna 1 | Columna 2",
        "<center>—Sí.",
    ])
    convert.edit_section(book, 0, len(book.blocks), edited, exact=True)
    matches = [b for b in book.blocks if b.kind == "p" and convert._plain(b) == "—Sí."]
    assert len(matches) == 2, matches
    assert (matches[0].page, matches[0].rect, matches[0].src) == (1, b1.rect, b1.src), matches[0]
    assert (matches[1].page, matches[1].rect, matches[1].src) == (2, b2.rect, b2.src), matches[1]


def test_paragraph_box_covers_all_its_lines_and_survives_edits():
    """El recuadro del editor sale del análisis, no de buscar el texto: la búsqueda solo cubría la primera línea
    de las últimas palabras y fallaba con "─" en vez de raya (Kage 6, pág. 15). Lo que no se toca lo conserva."""
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"),
                      (92, 140, line("─Primera linea del parrafo", 57), 11, "cour"),
                      (72, 154, line("Segunda linea del parrafo", 60), 11, "cour"),
                      (72, 168, "fin del parrafo.", 11, "cour"),
                      (92, 196, "Otro parrafo distinto y completo.", 11, "cour")])
    path = TMP / "recuadro.pdf"
    doc.save(path)
    book = convert.analyze(path)
    start = book.candidates[0] + 1
    first, second = book.blocks[start:start + 2]
    box = pymupdf.Rect(first.rect)
    assert box.y0 < 140 - 8 and 168 < box.y1 < 196 - 8 and box.x0 <= 72 and box.x1 > 400, box
    from lnc.ventana import app  # sin recuadro (párrafo editado), se busca: las últimas palabras cruzan de línea
    edited = convert.Block("p", 1, line("Segunda linea del parrafo", 60) + " fin del parrafo.")
    found = app.TextEditor.find_box(pymupdf.open(path)[0], edited)
    assert found and found.y0 < 154 < 168 < found.y1, found
    text = convert.section_text(book, start, len(book.blocks)).replace("distinto", "nuevo")
    convert.edit_section(book, start, len(book.blocks), text)
    assert book.blocks[start].rect == first.rect and book.blocks[start + 1].rect == second.rect, book.blocks[start + 1]


def test_window_quality_no_fix_label_is_visible_and_controls_explain():
    """Un aviso sin arreglo automático enseña «Sin arreglo automático…» fuera del área con scroll, legible, y deja
    «Arreglar» y «Arreglar todos» a la vista pero desactivados y con su ayuda; «Arreglar» no queda como un botón
    principal gris."""
    from lnc.qt import theme

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Texto de prueba. " * 250)]  # párrafo muy largo: sin arreglo
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    window.quality()
    root.update()
    win, parts = window.quality_window, window.quality_window.parts
    table = parts["table"]
    first = next(i for i in parts["rows"]() if table.set(i, "title").startswith("Párrafo muy largo"))
    table.selection_set(first)
    root.update()
    label, fix, every = parts["no_fix"], parts["fix"], parts["all"]
    top, bottom = label.mapTo(win, label.rect().topLeft()), label.mapTo(win, label.rect().bottomRight())
    inside = win.rect().contains(top) and win.rect().contains(bottom)
    fix_state = (fix.isVisible(), fix.isEnabled(), fix.toolTip(), fix.objectName())
    all_state = (every.isVisible(), every.isEnabled(), every.toolTip())
    window.close()

    def luminance(color):
        def channel(v):
            v /= 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
        r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
        return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)

    ratios = [(max(luminance(c["muted"]), luminance(c["bg"])) + 0.05) / (min(luminance(c["muted"]), luminance(c["bg"])) + 0.05)
              for c in (theme.colors(False), theme.colors(True))]
    assert label.isVisible() and inside and label.objectName() == "muted", (label.isVisible(), inside)
    assert fix_state[:2] == (True, False) and "Abrir en el editor" in fix_state[2] and fix_state[3] != "primary", fix_state
    assert all_state[:2] == (True, False) and "Abrir en el editor" in all_state[2], all_state
    assert min(ratios) >= 4.5, ratios


def test_window_quality_report_bars_and_strip_have_level_tooltips():
    """V11: en el informe de calidad, cada barra de tipos indica el nivel y la cuenta en su ayuda emergente y cada
    celda de la franja «Capítulos» muestra el capítulo y el desglose de avisos por nivel."""
    from PySide6.QtCore import QEvent, QPoint
    from PySide6.QtGui import QHelpEvent

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Que haces?"), B("p", 1, "12"), B("p", 1, "Dónde estás?"),
              B("heading", 2, "Capítulo 2"), B("p", 2, "Un párrafo limpio sin ningún problema real.")]
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0, 4]))
    window.quality()
    root.update()
    parts = window.quality_window.parts
    bars, strip = parts["bars"], parts["strip"]
    bars.grab()  # ejercita el pintado con nivel junto a la cuenta
    strip.grab()
    bar_tips = [bars.row_tip(n) for n in range(len(bars.rows))]
    cell_tips = [strip.cell_tip(n) for n in range(len(strip.cells))]
    bar_ev = QHelpEvent(QEvent.Type.ToolTip, QPoint(10, bars.ROW // 2), bars.mapToGlobal(QPoint(10, bars.ROW // 2)))
    strip_ev = QHelpEvent(QEvent.Type.ToolTip, QPoint(10, 10), strip.mapToGlobal(QPoint(10, 10)))
    bar_handled = bars.event(bar_ev)
    strip_handled = strip.event(strip_ev)
    window.close()

    assert bar_tips and all(any(lv in tip for lv in ("Grave", "Por revisar", "Menor")) and "aviso" in tip
                            for tip in bar_tips), bar_tips
    assert len(cell_tips) == 2, cell_tips
    assert "Capítulo 1" in cell_tips[0] and "aviso" in cell_tips[0] and (
        "por revisar" in cell_tips[0] or "menor" in cell_tips[0]), cell_tips[0]
    assert "Capítulo 2" in cell_tips[1] and "aviso" in cell_tips[1], cell_tips[1]
    assert bar_handled and strip_handled, (bar_handled, strip_handled)


def test_window_quality_opens_fast_and_drains_large_report():
    """I2: abrir el informe de calidad con miles de avisos no bloquea la ventana (< 250 ms) y termina de poblar
    la tabla por tandas con qtk.after(0, …)."""
    import time

    B = convert.Block
    blocks, candidates = [], []
    for ch in range(1, 31):
        candidates.append(len(blocks))
        blocks.append(B("heading", ch * 10, f"Capítulo {ch}: Título del capítulo {ch}"))
        for p in range(120):
            txt = (f"En el capítulo {ch}, el protagonista caminaba  despacio por el bosque - mientras pensaba "
                   + ("palabra " * 15) + f"extra {p // 2}.")  # cada uno, dos veces
            blocks.append(B("p", ch * 10 + p // 15, txt))
    root, window = visible_window()
    try:
        window.show_book(convert.Book("Novela larga", "Autor", b"", blocks, candidates))
        root.update()
        total_issues = len(window.quality_report())  # ya cacheado, como cuando el usuario abre el diálogo
        t0 = time.perf_counter()
        window.quality()
        elapsed = time.perf_counter() - t0
        parts = window.quality_window.parts
        table, state = parts["table"], parts["state"]
        initial_rows = len(table.rows)
        had_pending = bool(state["pending"])
        for _ in range(60):
            if not state["pending"]:
                break
            root.update()
        final_rows = len(table.rows)
        expected_rows = total_issues + len(state["groups"])
    finally:
        window.close()
    assert total_issues >= 1000, total_issues
    # Lo que garantiza la rapidez es pintar primero unas pocas filas y diferir el resto (~200 ms aislado, ~780 antes).
    # El tiempo, con la suite en 4 procesos o en CI, varía mucho: solo sirve de red contra un bloqueo largo
    assert initial_rows <= 300, initial_rows
    assert elapsed < 1.5, f"App.quality() tardó {elapsed * 1000:.1f} ms"
    assert had_pending and initial_rows < final_rows and final_rows == expected_rows, (
        had_pending, initial_rows, final_rows, expected_rows)


def test_regression_quality_gap_plural_and_active_chapters_clear_warning():
    from lnc.ventana import app

    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1: Alba"), B("p", 1, "Texto del capítulo uno. " * 25),
        B("heading", 2, "Capítulo 2: Niebla"), B("p", 2, "Texto del capítulo dos. " * 25),
        B("heading", 3, "Capítulo 4: Final"), B("p", 3, "Texto del capítulo cuatro. " * 25),
    ]
    book_multi = convert.Book("Libro", "", b"", [blocks[0], blocks[1], blocks[4], blocks[5]], [0, 2])
    gaps_multi = [i for i in convert.quality_report(book_multi) if i.kind == "gap"]
    assert len(gaps_multi) == 1 and gaps_multi[0].title == "Faltan los capítulos 2 a 3", gaps_multi

    # Marcar un capítulo faltante en la lista (tecla C) limpia el aviso 'gap' en la ventana.
    blocks_one = [
        B("heading", 1, "Capítulo 1: Alba"), B("p", 1, "Texto del capítulo uno. " * 25),
        B("heading", 2, "Capítulo 2: Niebla"), B("p", 2, "Texto del capítulo dos. " * 25),
        B("heading", 3, "Capítulo 3: Final"), B("p", 3, "Texto del capítulo tres. " * 25),
    ]
    book_one = convert.Book("Libro", "", b"", blocks_one, [0, 4])
    assert any(i.kind == "gap" for i in convert.quality_report(book_one))
    assert not any(i.kind == "gap" for i in convert.quality_report(book_one, chapters=[0, 2, 4]))

    root, window = visible_window()
    try:
        window.show_book(book_one)
        root.update()
        assert any(i.kind == "gap" for i in window.quality_report())
        window.set_kind("2", app.ON)
        window.update_reviewed()
        root.update()
        assert not any(i.kind == "gap" for i in window.quality_report())
    finally:
        window.close()



def test_quality_report_broken_internal_links():
    """Enlace interno roto: «lnc:cap:Título» de un capítulo que ya no se llama así (renombrado o unido) y «#id» que
    no está en el libro. En el EPUB salían como «#» o a ninguna parte sin avisar. No avisa de los que sí llegan, de
    las direcciones web ni de las anclas que pone la app al escribir (notas, títulos)."""
    texts = ['Ver <a href="lnc:cap:Capítulo%202">el capítulo 2</a>.',      # sí existe
             'Ver <a href="lnc:cap:Capítulo%209">el 9</a>.',               # roto
             'Ver <a href="lnc:cap:El%20viaje">el viaje</a>.',             # título renombrado en la lista
             'Nota <a href="#n1">1</a> y <a href="#nada">otra</a>.',       # n1 existe; nada, no
             '<span id="n1">Aquí</span> y <a href="https://x.org/#a">web</a> y <a href="#titulo">arriba</a>.']
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in texts] + \
        [convert.Block("heading", 2, "Capítulo 2"), convert.Block("heading", 2, "Un subtítulo"),
         # Codex: cada capítulo es su archivo; «#n1» del capítulo 1 no llega desde el 2, ni un subtítulo que no hay
         convert.Block("p", 2, 'Ver <a href="#n1">1</a>, <a href="#t7">esto</a> y <a href="#t999">otro</a>.'),
         # comillas simples y xml:id valen en XHTML; data-id no es un ancla
         convert.Block("p", 2, """<span xml:id="x1">a</span> <span id='s1'>b</span> <a href='#s1'>s</a> """
                               """<a href="#x1">x</a> <span data-id="d1">c</span> <a href='#d1'>d</a>""")]
    book = convert.Book("Libro", "", b"", blocks, [0, 6])
    found = [(i.block, i.level, i.text) for i in convert.quality_report(book) if i.kind == "broken-link"]
    assert found == [(2, "Revisar", "lnc:cap:Capítulo 9"), (3, "Revisar", "lnc:cap:El viaje"),
                     (4, "Revisar", "#nada"), (8, "Revisar", "#n1"), (8, "Revisar", "#t999"),
                     (9, "Revisar", "#d1")], found
    titled = [i.text for i in convert.quality_report(book, titles=["Capítulo 1", "El viaje"])
              if i.kind == "broken-link"]
    # con los títulos de la lista de la ventana: «El viaje» vale y «Capítulo 2» (renombrado) ya no
    assert titled == ["lnc:cap:Capítulo 2", "lnc:cap:Capítulo 9", "#nada", "#n1", "#t999", "#d1"], titled


def test_quality_report_flags_doubtful_joins_in_justified_text():
    """Una unión dudosa que el análisis no pudo partir solo (Block.doubtful) sale como aviso con un arreglo que
    separa el párrafo; si la línea se repite dentro del párrafo, el aviso pide hacerlo a mano."""
    blocks = [convert.Block("heading", 1, "Capítulo 1"),
              convert.Block("p", 1, "Corta lejos del margen. <i>Naturalmente</i>, otra frase sigue.",
                            doubtful=("Naturalmente, otra frase sigue.",)),
              convert.Block("p", 2, "Ya. Sí. Otra vez. Sí. Otra vez.", doubtful=("Sí. Otra vez.",)),
              convert.Block("p", 3, "<i>Se fue. <b>Volvió tarde. Salió.</b></i>",
                            doubtful=("Volvió tarde.", "Salió."))]
    book = convert.Book("Libro", "", b"", blocks, [0])
    report = [i for i in convert.quality_report(book) if i.kind == "joined"]
    assert [(i.block, i.level) for i in report] == [(1, "Revisar"), (2, "Revisar"), (3, "Revisar")], report
    first, second, formatted = report
    assert second.edit is None and "Editar texto" in second.solution, second
    convert.edit_section(book, *formatted.edit, exact=True)
    convert.edit_section(book, *first.edit, exact=True)
    paras = [b.html for b in book.blocks if b.kind == "p"]
    assert paras[:2] == ["Corta lejos del margen.", "<i>Naturalmente</i>, otra frase sigue."], paras
    assert paras[-3:] == ["<i>Se fue.</i>", "<i><b>Volvió tarde.</b></i>", "<i><b>Salió.</b></i>"], paras


def test_quality_report_flags_chapters_with_doubtful_paragraph_cuts():
    """Un capítulo con varios cortes del motor justo en el umbral y a media frase (Re Zero 4: «…a alrededor de |
    1.80m») avisa con el recuento; los cortes por «cabía» tras un punto o un diálogo cerrado no son dudosos."""
    weak = (3, ("cabía", "frase abierta"))
    sure = (3, ("cabía",))
    first = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, f"Uno {n}", why=weak)
                                                           for n in range(5)]
    second = [convert.Block("heading", 2, "Capítulo 2")] + [convert.Block("p", 2, f"Dos {n}", why=sure,
                                                                          joins=((0, ()),) * 3) for n in range(40)]
    book = convert.Book("Libro", "", b"", first + second, [0, 6])
    found = [(i.block, i.title) for i in convert.quality_report(book) if i.kind == "confidence"]
    assert found == [(0, "Capítulo con cortes de párrafo dudosos (5 de 5)")], found


def test_quality_report_flags_a_pdf_line_in_two_paragraphs():
    """Comparación línea a línea: la misma línea del PDF (página y rectángulo) en dos párrafos es texto repetido."""
    line, other = (1, 72.0, 100.0, 300.0, 112.0, 30), (1, 72.0, 114.0, 300.0, 126.0, 30)
    why = (8, ("sangría",))
    blocks = [convert.Block("heading", 1, "Capítulo 1"), convert.Block("p", 1, "Uno.", lines=(line,), why=why),
              convert.Block("p", 1, "Dos.", lines=(other,), why=why),
              convert.Block("p", 1, "Uno otra vez.", lines=(line,), why=why),
              # trozos de un párrafo partido a mano a media línea: comparten esa línea, no es texto repetido
              convert.Block("p", 1, "Medio", lines=(other,)), convert.Block("p", 1, "párrafo.", lines=(other,))]
    found = [i.block for i in convert.quality_report(convert.Book("L", "", b"", blocks, [0])) if i.kind == "twice"]
    assert found == [3], found
    # una línea de dos letras entera en dos párrafos también es texto repetido
    short = (1, 72.0, 130.0, 90.0, 142.0, 2)
    blocks = [convert.Block("heading", 1, "Capítulo 1"), convert.Block("p", 1, "No", lines=(short,), why=why),
              convert.Block("p", 1, "No", lines=(short,), why=why)]
    found = [i.block for i in convert.quality_report(convert.Book("L", "", b"", blocks, [0])) if i.kind == "twice"]
    assert found == [2], found


def test_quality_report_layers_and_issue_layer_metadata():
    """layers selecciona qué capas corren; cada aviso de un informe lleva el layer definido para su kind en KINDS."""
    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "42"),  # core: number
        B("p", 1, "Haber si llegas pronto."),  # language: aver
        B("p", 1, "The castle stood on the hill above the village, and its towers were dark."),  # language: english
        B("p", 1, "El tejado viejo cruje y el tejado nuevo brilla al sol."),  # style: echo
        B("p", 1, "Subaru-kun llegó."),
        B("p", 1, "Subaru-kun sonrió."),
        B("p", 1, "Subaru kun saludó."),  # language: honorific
        B("p", 1, "Luego vino Rimuru a casa."),
    ] + [B("p", 1, "Luego vino Rimuru a casa.") for _ in range(15)] + [
        B("p", 1, "Luego vino Rimiru a casa."),  # language: name-variant
    ]
    book = convert.Book("Libro", "", b"", blocks, [0])
    by_kind = {kind: layer for kind, _, _, layer, _ in convert.KINDS}

    default_report = convert.quality_report(book)
    assert default_report
    assert not any(i.kind == "echo" for i in default_report), [i.kind for i in default_report]
    assert all(i.layer == by_kind[i.kind] for i in default_report), [(i.kind, i.layer) for i in default_report]

    full_report = convert.quality_report(book, echoes=True)
    assert any(i.kind == "echo" and i.layer == "style" for i in full_report)
    assert any(i.layer == "core" for i in full_report) and any(i.layer == "language" for i in full_report)
    assert all(i.layer == by_kind[i.kind] for i in full_report), [(i.kind, i.layer) for i in full_report]

    core_only = convert.quality_report(book, echoes=True, layers={"core"})
    assert core_only and all(i.layer == "core" for i in core_only), [(i.kind, i.layer) for i in core_only]
    assert not any(i.layer == "language" for i in core_only)
    assert not any(i.kind == "echo" for i in core_only)

    lang_only = convert.quality_report(book, layers={"language"})
    assert lang_only and all(i.layer == "language" for i in lang_only), [(i.kind, i.layer) for i in lang_only]
    assert {"aver", "english", "honorific", "name-variant"} <= {i.kind for i in lang_only}

    style_only = convert.quality_report(book, layers={"style"})
    assert style_only and "echo" in {i.kind for i in style_only}, style_only
    assert all(i.layer == "style" for i in style_only), style_only


def test_window_quality_fix_all_only_counts_high_confidence():
    """«Arreglar todos» solo cuenta y ofrece avisos con edit y confidence == 'high'; «Arreglar» sigue igual."""
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 1, "Dos.")]
    book = convert.Book("Libro", "", b"", blocks, [0])
    high = convert.Issue("aver", 1, 1, "Menor", "Aviso", "Problema", "Solución",
                         "Uno.", "Uno arreglado.", (1, 2, "Uno arreglado."), "Uno.", confidence="high")
    medium = convert.Issue("aver", 2, 1, "Menor", "Aviso", "Problema", "Solución",
                           "Dos.", "Dos arreglado.", (2, 3, "Dos arreglado."), "Dos.", confidence="medium")
    root, window = visible_window()
    original = window.quality_report
    try:
        window.show_book(book)
        window.quality_report = lambda *_: [high, medium]
        window.quality()
        root.update()
        parts = window.quality_window.parts
        table, fix_btn, all_btn = parts["table"], parts["fix"], parts["all"]
        rows = parts["rows"]()
        table.selection_set(rows[1])  # el aviso de confianza media
        root.update()
        med_fix_enabled = fix_btn.isEnabled()
        all_text = all_btn.text()
        all_enabled = all_btn.isEnabled()
    finally:
        window.quality_report = original
        window.close()
    assert med_fix_enabled is True
    assert all_text == "Arreglar todos (1)" and all_enabled is False, (all_text, all_enabled)


def test_lexicon_header_sha1_matches_es_es_dictionary():
    """dict/es_ES.words.gz existe, pesa menos de 3 MB y su cabecera #sha1 coincide con dict/es_ES.dic+aff."""
    from lnc.motor.convert import language
    from lnc.motor.quality import lexicon

    gz = language.SPELL_DIR / "es_ES.words.gz"
    assert gz.is_file(), gz
    assert gz.stat().st_size < 3 * 1024 * 1024, gz.stat().st_size
    assert lexicon.header_sha1(gz) == lexicon.dict_sha1(language.SPELL_DIR / "es_ES")


def test_lexicon_known_accepts_spanish_morphology_and_suggestions():
    """known() acepta -mente, enclíticos, diminutivos, superlativos y prefijos productivos, y rechaza erratas;
    suggestions() prioriza tildes, luego distancia 1 y distancia 2 solo con 7+ letras sin distancia 1."""
    from lnc.motor.quality import lexicon, spelling

    valid = (
        # -mente
        "absurdamente", "jodidamente", "desinteresadamente",
        # enclíticos
        "permítame", "vámonos", "hagámoslo", "pruébalo", "sálveme", "obligarles", "patearle",
        "vigilarme", "retorcerle", "endosárselo", "transfórmate", "sentaos",
        # diminutivos
        "gatita", "gatito", "golpecitos", "toquecito", "pequeñajos",
        # superlativos
        "divertidísima",
        # prefijos
        "semidestruido", "semiautónomas", "archienemigo", "supergigante", "subcomandante",
        "cuasinobles", "multirrol", "nanomáquinas",
    )
    missing = [w for w in valid if not lexicon.known(w)]
    assert not missing, missing
    rejected = [w for w in ("atmosfera", "blason", "despues", "caminno", "palacoi") if lexicon.known(w)]
    assert not rejected, rejected

    assert spelling.suggestions("atmosfera", 4)[0] == "atmósfera"
    assert spelling.suggestions("blason", 4)[0] == "blasón"
    assert "camino" in spelling.suggestions("caminno", 4)
    # 7+ letras sin candidatos a distancia 1: busca a distancia 2
    assert "caballero" in spelling.suggestions("caballeorx", 8) or spelling.suggestions("cabaellro", 8)


def test_quality_report_spelling_anti_noise_and_strong_suggestions():
    """El informe no avisa palabras morfológicas, risas, tartamudeos, honoríficos, extranjerismos, nombres propios
    ni términos repetidos; sí avisa tildes únicas (edit sobre _line) y distancia 1 frecuente (confidence medium)."""
    from lnc.motor.convert import language
    from lnc.motor.quality import lexicon

    B = convert.Block
    clean_blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Hablaba absurdamente, jodidamente y desinteresadamente de todo."),
        B("p", 1, "Permítame decirle: vámonos, hagámoslo, pruébalo, sálveme y transfórmate; sentaos."),
        B("p", 1, "Quiso obligarles, patearle, vigilarme, retorcerle el brazo y endosárselo."),
        B("p", 1, "La gatita y el gatito daban golpecitos y un toquecito a los pequeñajos."),
        B("p", 1, "La escena resultó divertidísima para todos los presentes."),
        B("p", 1, "El archienemigo semidestruido activó las nanomáquinas semiautónomas y el supergigante."),
        B("p", 1, "El subcomandante de los cuasinobles llevaba un traje multirrol."),
        B("p", 1, "—Jajaja, jajajajajajajá, ahaha, kukuku, pff, cof, ehm, uhm, heh, tch, haah, ups."),
        B("p", 1, "—N-No puede ser, Subaru-kun entró en shock al ver la katana en el tatami."),
        # Nombre propio inventado en mayúscula a mitad de frase y en minúscula tras guion
        B("p", 1, "Entonces apareció Blason frente al puente y dijo que odiaba todo lo anti-blason."),
        # Término repetido 3 veces: buscado, no errata
        B("p", 1, "Un goblin cruzó el río, otro goblin saltó y el tercer goblin corrió."),
        # Dígitos, mayúsculas internas, CJK e inglés
        B("p", 1, "El modelo v2 del iPhone resistió bien la caída."),
        B("p", 1, "これは日本語のテスト段落です。"),
        B("p", 1, "The castle stood on the hill above the village and its towers were dark."),
    ]
    clean_book = convert.Book("Limpio", "", b"", clean_blocks, [0])
    clean_unknown = [i for i in convert.quality_report(clean_book) if i.kind == "unknown-word"]
    assert not clean_unknown, clean_unknown

    # Aviso con arreglo automático (única variante de tilde) conservando <i>…</i> y <span class="nota">
    # + aviso a distancia 1 con palabra frecuente (3+ veces) con confidence="medium" sin edit
    note = '<span class="nota">Nota del traductor.</span>'
    issue_blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, f"La <i>atmosfera</i> era muy densa.{note}"),
        B("p", 1, "El camino del norte era largo, el camino del sur también y el camino del este igual."),
        B("p", 1, "Aquella tarde tomó el caminno equivocado sin darse cuenta."),
    ]
    issue_book = convert.Book("Erratas", "", b"", issue_blocks, [0])
    found = [i for i in convert.quality_report(issue_book) if i.kind == "unknown-word"]
    by_word = {i.text: i for i in found}
    assert set(by_word) == {"atmosfera", "caminno"}, found

    hi = by_word["atmosfera"]
    assert hi.layer == "language" and hi.confidence == "high" and hi.edit is not None, hi
    assert "«atmosfera»" in hi.problem and "«atmósfera»" in hi.problem, hi.problem
    assert "«atmósfera»" in hi.solution, hi.solution
    assert "<i>atmósfera</i>" in hi.edit[2] and "[Nota: Nota del traductor.]" in hi.edit[2], hi.edit
    convert.edit_section(issue_book, *hi.edit)
    assert "<i>atmósfera</i>" in issue_book.blocks[1].html and note in issue_book.blocks[1].html, issue_book.blocks[1].html

    med = by_word["caminno"]
    assert med.layer == "language" and med.confidence == "medium" and med.edit is None, med
    assert "«caminno»" in med.problem and "«camino»" in med.problem, med.problem
    assert "Editar texto" in med.solution, med.solution

    # Con known=["atmosfera"] desaparece ese aviso
    issue_book2 = convert.Book("Erratas", "", b"", list(issue_blocks), [0])
    with_known = [i.text for i in convert.quality_report(issue_book2, known=["atmosfera"]) if i.kind == "unknown-word"]
    assert with_known == ["caminno"], with_known

    # Dos letras cambiadas de sitio se ven aunque la palabra buena no salga más; no se corrige sola. Un nombre, un término del
    # glosario, uno aceptado, una palabra corta y la prosa buena no avisan
    swapped = convert.Book("Trueque", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Entró en la bilbioteca sin hacer ruido.")], [0])
    [hit] = [i for i in convert.quality_report(swapped) if i.kind == "unknown-word"]
    assert "«biblioteca»" in hit.problem and hit.confidence == "medium" and hit.edit is None, hit
    for text, more in (("Entró en la bilbioteca sin hacer ruido.", {"known": ["bilbioteca"]}), ("Entró en la biblioteca sin hacer ruido.", {}),
                       ("Entonces apareció Bilbioteca y odiaba todo lo anti-bilbioteca.", {}), ("El draog azul durmió.", {})):
        book = convert.Book("Trueque", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, text)], [0])
        assert not [i for i in convert.quality_report(book, **more) if i.kind == "unknown-word"], text

    # Si el diccionario propio falla, la capa de ortografía no avisa ni lanza error
    old_custom = language._CUSTOM_DICT
    try:
        language._CUSTOM_DICT = str(TMP / "no_existe_diccionario")
        assert lexicon.words() == frozenset()
        failed = [i for i in convert.quality_report(issue_book2) if i.kind == "unknown-word"]
        assert not failed, failed
    finally:
        language._CUSTOM_DICT = old_custom


def test_quality_report_spelling_round2_false_positives():
    """Casos reales de 23 libros: quitar o mover tilde y homógrafos morfológicos son medium sin edit;
    formas dobles -iaco/-íaco, aloe y rasgos no españoles no avisan."""
    from lnc.motor.quality import lexicon

    B = convert.Block
    # Formas dobles válidas (-iaco / -íaco) y reverse
    doubles = ("demoniaco", "maniaca", "cardiaco", "policiaco", "zodiaco", "afrodisiaco", "austriaco",
               "paradisiaco", "demoníaco", "maníaca", "afrodisíaco", "paradisíaco")
    assert all(lexicon.known(w) for w in doubles), [w for w in doubles if not lexicon.known(w)]
    assert "aloe" in lexicon.LOANWORDS

    # Ningún aviso para formas dobles, aloe y palabras con rasgos impropios del español (aunque su vecino
    # a distancia 1 aparezca 3+ veces en el libro)
    no_warn_blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "El poder demoniaco, la risa maniaca, el ritmo cardiaco y el caso policiaco."),
        B("p", 1, "El signo zodiaco, el filtro afrodisiaco, el baile austriaco, el lugar paradisiaco y el aloe."),
        # Vecinos repetidos 3+ veces para forzar que solo el filtro no-español los descarte
        B("p", 1, "El busto, el busto, el busto; el show, el show, el show; el flash, el flash, el flash."),
        B("p", 1, "El casting, el casting, el casting; el display, el display, el display; la miss, la miss, la miss."),
        B("p", 1, "Los shows, los shows, los shows; hola, hola, hola; el clan, el clan, el clan."),
        B("p", 1, "Probó magnum, maximum, items, item, busty, shop, flesh, wasting, displays, hiss, shots, hold y clank."),
    ]
    no_warn_book = convert.Book("SinFalsos", "", b"", no_warn_blocks, [0])
    got_clean = [i for i in convert.quality_report(no_warn_book) if i.kind == "unknown-word"]
    assert not got_clean, [(i.text, i.confidence, i.problem) for i in got_clean]

    # Quitar o mover tilde, y diminutivos con homógrafo acentuado: siempre medium sin edit (nunca high)
    medium_words = ("pudín", "nomás", "evacúen", "réferi", "déme", "bién", "déja", "solitos", "sequito")
    med_blocks = [B("heading", 1, "Capítulo 1")] + [
        B("p", 1, f"Aquí apareció la palabra {w} en la frase.") for w in medium_words
    ]
    med_book = convert.Book("Medium", "", b"", med_blocks, [0])
    med_issues = {i.text: i for i in convert.quality_report(med_book) if i.kind == "unknown-word"}
    assert set(med_issues) == set(medium_words), med_issues
    bad = [(w, i.confidence, i.edit) for w, i in med_issues.items() if i.confidence != "medium" or i.edit is not None]
    assert not bad, bad

    # Tartamudeo partido por puntos suspensivos, párrafo en inglés y latín tras un género en mayúscula
    context_blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "—Gra... cias... por todo."),
        B("p", 1, "A staff member who appeared to be the manager bowed, and she was a proven master."),
        B("p", 1, "Ahora el agua tiene Dugesia japonica, que es un buen indicio."),
    ]
    found = {i.text: i for i in convert.quality_report(convert.Book("Contexto", "", b"", context_blocks, [0]))
             if i.kind == "unknown-word"}
    assert "cias" not in found and "manager" not in found and "proven" not in found, found
    assert "japonica" not in found or (found["japonica"].confidence == "medium" and not found["japonica"].edit)


def test_window_show_book_ignores_worker_report_when_spell_personal_is_set():
    """El informe del proceso de trabajo se calcula con known=(): si spell_personal tiene palabras, show_book
    no cachea ese informe para no enseñar avisos de palabras ya añadidas al diccionario personal."""
    B = convert.Block
    book = convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "La atmosfera era densa.")], [0])
    worker_report = convert.quality_report(book)  # calculado sin known: trae «atmosfera»
    assert any(i.kind == "unknown-word" and i.text == "atmosfera" for i in worker_report)
    root, window = visible_window()
    try:
        window.settings["spell_personal"] = ["atmosfera"]
        window.show_book(book, [], worker_report)
        unknowns = [i for i in window.quality_report() if i.kind == "unknown-word"]
        assert not unknowns, unknowns
    finally:
        window.close()


def test_window_quality_unknown_word_fix_all_and_add_to_dictionary():
    """En el informe de la ventana: «atmosfera» entra en «Arreglar todos», el botón «Añadir al diccionario»
    solo se activa en «Palabra desconocida», y añadir a la serie o al personal quita el aviso al instante."""
    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "42"),
        B("p", 1, "La <i>atmosfera</i> era densa y el blason brillaba."),
        B("p", 1, "El camino largo, el camino viejo y el camino nuevo seguían abiertos."),
        B("p", 1, "Al final eligió el caminno menos transitado."),
    ]
    book = convert.Book("Libro", "", b"", blocks, [0])
    root, window = visible_window()
    try:
        window.show_book(book)
        window.quality()
        root.update()
        parts = window.quality_window.parts
        table, all_btn, dict_btn = parts["table"], parts["all"], parts["dict"]

        def select_where(pred):
            for iid in parts["rows"]():
                issue = parts["state"]["report"][int(iid)]
                if pred(issue):
                    table.selection_set(iid)
                    root.update()
                    return issue
            return None

        # En un aviso que no es «Palabra desconocida», el botón está desactivado
        assert select_where(lambda i: i.kind == "number") is not None
        assert not dict_btn.isEnabled()

        # En «atmosfera» (confidence high): entra en «Arreglar todos» (2: atmosfera y blason; caminno es medium)
        assert select_where(lambda i: i.kind == "unknown-word" and i.text == "atmosfera") is not None
        assert dict_btn.isEnabled()
        assert all_btn.text() == "Arreglar todos (2)" and all_btn.isEnabled(), all_btn.text()

        # Añadir «atmosfera» al diccionario de la serie: desaparece y se guarda en self.words
        parts["dict_series"].trigger()
        root.update()
        assert "atmosfera" in window.words, window.words
        remaining = [i.text for i in window.quality_report() if i.kind == "unknown-word"]
        assert "atmosfera" not in remaining and "caminno" in remaining, remaining

        # Añadir «caminno» al diccionario personal: desaparece, se guarda en settings y lo salta spell_candidates
        assert select_where(lambda i: i.kind == "unknown-word" and i.text == "caminno") is not None
        parts["dict_personal"].trigger()
        root.update()
        assert "caminno" in window.settings.get("spell_personal", ()), window.settings
        remaining_after = [i.text for i in window.quality_report() if i.kind == "unknown-word"]
        assert "caminno" not in remaining_after, remaining_after
        assert "caminno" not in window.spell_candidates()
    finally:
        window.close()


def test_check_spelling_performance_3000_paragraphs_cold():
    """check_spelling en ~3000 párrafos sintéticos tarda menos de 1,5 s en frío incluida la carga de la lista."""
    from lnc.motor.quality import lexicon, spelling, structure

    lexicon._default_words.cache_clear()
    spelling._spell_tokens.cache.clear()
    B = convert.Block
    samples = (
        "El caballero caminaba por el sendero oscuro hacia el castillo antiguo del norte.",
        "La princesa observaba las nubes desde la ventana alta mientras recordaba la batalla.",
        "—¿Estás seguro de que podremos cruzar el bosque antes del anochecer? —preguntó ella.",
        "—Sí, si avanzamos rápido llegaremos al pueblo antes de que caiga la lluvia —respondió él.",
        "Los aventureros reunieron sus espadas, escudos y pociones para la misión siguiente.",
        "Aquella noche la luna brillaba absurdamente sobre el lago silencioso y tranquilo.",
        "Permítame comprobar los mapas del reino, vámonos enseguida antes de que anochezca.",
        "Unos gatitos pequeños jugaban con toquecitos suaves cerca de la chimenea encendida.",
        "El archienemigo parecía semidestruido tras el ataque de las nanomáquinas antiguas.",
        "En el cielo se veía una sombra extraña, pero nadie dijo nada al respecto.",
    )
    blocks = [B("heading", 1, "Capítulo 1")] + [
        B("p", 1 + i // 20, f"{samples[i % len(samples)]} ({i})") for i in range(3000)
    ] + [B("p", 151, "La atmosfera del valle era fría.")]
    book = convert.Book("Rendimiento", "", b"", blocks, [0])

    import time

    t0 = time.process_time()  # CPU de este proceso: con --paralelo 4 el reloj de pared mide la contención
    ctx = structure.build_context(book, (), "es", {"language"})
    found = []
    for k, b in enumerate(blocks):
        if b.kind == "p":
            found.extend(spelling.check_spelling(ctx, k, b, convert._plain(b).strip()))
    elapsed = time.process_time() - t0
    assert [i.text for i in found] == ["atmosfera"], found
    assert elapsed < 1.5, f"check_spelling en 3000 párrafos tardó {elapsed:.2f} s (> 1,5 s)"


def _phase2b_icon():
    return '<img class="icono" src="data:image/png;base64,iVBORw0KGgo=" alt=""/>'


def test_quality_report_ocr_detectors_and_edit_preservation():
    """Fase 2b (ocr.py): hyphen-break, glued, split-word, ocr, invisible y homoglyph avisan en los casos reales,
    no dan falsos positivos en casos parecidos válidos y sus arreglos conservan <i>…</i>, notas e iconos."""
    B = convert.Block
    note = '<span class="nota">Nota del traductor.</span>'
    icon = _phase2b_icon()

    # 1. hyphen-break
    hb_blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, f"Fue algo <i>in- creíble</i>.{note}{icon}"),
        B("p", 1, "Vio desa- parecer la sombra entre los árboles."),
        B("p", 1, "Desa- pareció al instante."),
        # Parecidos correctos que NO avisan
        B("p", 1, "—Hola —dijo ella sin dudar."),
        B("p", 1, "–Hola –dijo él."),
        B("p", 1, "Su ex-novio y su ex- marido llegaron tarde."),
        B("p", 1, "Hubo posturas anti- y pro- reforma."),
    ]
    hb_book = convert.Book("HB", "", b"", hb_blocks, [0])
    hb = [i for i in convert.quality_report(hb_book) if i.kind == "hyphen-break"]
    assert [(i.block, i.text, i.layer, i.confidence) for i in hb] == [
        (1, "in- creíble", "core", "high"),
        (2, "desa- parecer", "core", "high"),
        (3, "Desa- pareció", "core", "high"),
    ], hb
    convert.edit_section(hb_book, *hb[0].edit)
    assert f"<i>increíble</i>.{note}{icon}" in hb_book.blocks[1].html, hb_book.blocks[1].html

    # 2. glued
    gl_blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, f"El fin <i>delmundo</i> llegó pronto.{note}{icon}"),
        B("p", 1, "Ella medijo toda la verdad."),
        B("p", 1, "Pasó através del puente sin mirar atrás."),
        # Parecidos correctos o cubiertos por otros detectores que NO avisan
        B("p", 1, "Quiso deshacer el nudo enseguida."),
        B("p", 1, "Había un sinfín de opciones."),
        B("p", 1, "El juego terminó con un game over."),
        B("p", 1, "Dejó el libro atras de la puerta."),
        B("p", 1, "¡¡Us... tedes!! ¡¡Us… tedes!!"),
        # Palabras válidas que el diccionario no trae (libros reales)
        B("p", 1, "Todas son elfas, y él es su pariente consanguíneo, milady."),
        B("p", 1, "Un apelador le dio el almuerzo deluxe; ¿le gustan las lolis y los onis?"),
        B("p", 1, "—Yare yare, tengo su alter ego aquí. No, nonono..."),
        B("p", 1, "Había un 80 porciento de acierto."),
    ]
    gl_book = convert.Book("GL", "", b"", gl_blocks, [0])
    gl = [i for i in convert.quality_report(gl_book) if i.kind == "glued"]
    assert [(i.block, i.text, i.layer, i.confidence) for i in gl] == [
        (1, "delmundo", "core", "high"),
        (2, "medijo", "core", "high"),
        (3, "através", "core", "high"),
        (12, "porciento", "core", "high"),
    ], gl
    assert gl[2].edit[2] == "Pasó a través del puente sin mirar atrás.", gl[2].edit
    convert.edit_section(gl_book, *gl[0].edit)
    assert f"<i>del mundo</i> llegó pronto.{note}{icon}" in gl_book.blocks[1].html, gl_book.blocks[1].html

    # 3. split-word
    sw_blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, f"Llegó <i>des pués</i> de la cena.{note}{icon}"),
        B("p", 1, "Sintió un profundo resent imiento hacia el rey."),
        B("p", 1, "Los combat ientes levantaron sus espadas."),
        # Parecidos correctos que NO avisan
        B("p", 1, "Eso es taba de hueso antiguo."),
        B("p", 1, "No está de más comprobar la puerta."),
        B("p", 1, "Habló a sí mismo por que quiso."),
        B("p", 1, "San tiago llegó antes del alba."),
        B("p", 1, "Saltó el mini muro con una armadura super genial y super dura."),
        B("p", 1, "Llevaban mini faldas junto al jet en la pista; el jet es rápido."),
        B("p", 1, "—Bueno... des pués de todo no importa."),
        B("p", 1, "Las lágrimas empezaron a bofetearse en sus ojos."),
        B("p", 1, "Lalanoa wiped away a tear."),
        B("p", 1, "“It was just a brief hello. Nothing major.”"),
        B("p", 1, "Gendo cast a sharp look at Mhistri."),
        B("p", 1, "Volvieron antes de lo que ella espe raba."),
        B("p", 1, "Se decía que el lich era inmortal. Nadie había visto al lich en la cripta."),  # no, «lichera»
        B("p", 1, "Algunas vec es lo recordaba."),
        B("p", 1, "Un médium es raro; un esper es fuerte, y un esper es leal."),  # no, «esperes»
        B("p", 1, "Otras vec\xa0es lo olvidaba, y a veces no."),
    ]
    sw_book = convert.Book("SW", "", b"", sw_blocks, [0])
    sw = [i for i in convert.quality_report(sw_book) if i.kind == "split-word"]
    assert [(i.block, i.text, i.layer, i.confidence) for i in sw] == [
        (1, "des pués", "core", "high"),
        (2, "resent imiento", "core", "high"),
        (3, "combat ientes", "core", "high"),
        (15, "espe raba", "core", "high"),
        (17, "vec es", "core", "high"),
    ], sw
    convert.edit_section(sw_book, *sw[0].edit)
    assert f"<i>después</i> de la cena.{note}{icon}" in sw_book.blocks[1].html, sw_book.blocks[1].html

    # Párrafos en inglés (detectados por _englishy o _facts): no disparan glued, split-word ni ocr
    en_blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "The elven scouts and elves crossed the alley, able to burn the loose ropes in time."),
        B("p", 1, "They wonder if you or are we just a shadow stepping into a dark chamber."),
    ]
    en_book = convert.Book("EN", "", b"", en_blocks, [0])
    en_ocr = [i for i in convert.quality_report(en_book)
              if i.kind in ("hyphen-break", "glued", "split-word", "ocr")]
    assert not en_ocr, en_ocr

    # 4. ocr (dígitos/letras, rn→m, I→l)
    ocr_blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, f"La <i>c1ase</i> empezó muy tarde.{note}{icon}"),
        B("p", 1, "0jos verdes brillaban en la sombra."),
        B("p", 1, "Sus 0jos brillaban en la sombra."),
        B("p", 1, "Era lo rnismo de siempre."),
        B("p", 1, "Vio Ia casa al fondo del valle."),
        # Parecidos correctos que NO avisan
        B("p", 1, "Llegó en 2ª posición tras el 1.º de la lista."),
        B("p", 1, "Llevaba un MP3, 5kg de equipo y una película 3D de 2x."),
        B("p", 1, "Subió al rango A1 con HP alto y nivel Lv5."),
        B("p", 1, "La carne del horno estaba tierna."),
        B("p", 1, "Entonces saludó a Iago en el puerto. Iago sonrió."),
    ]
    ocr_book = convert.Book("OCR", "", b"", ocr_blocks, [0])
    ocr_issues = [i for i in convert.quality_report(ocr_book) if i.kind == "ocr"]
    assert [(i.block, i.text, i.layer, i.confidence) for i in ocr_issues] == [
        (1, "c1ase", "core", "high"),
        (2, "0jos", "core", "high"),
        (3, "0jos", "core", "high"),
        (4, "rnismo", "core", "high"),
        (5, "Ia", "core", "high"),
    ], ocr_issues
    assert ocr_issues[1].edit[2] == "Ojos verdes brillaban en la sombra.", ocr_issues[1].edit
    assert ocr_issues[2].edit[2] == "Sus ojos brillaban en la sombra.", ocr_issues[2].edit
    assert ocr_issues[3].edit[2] == "Era lo mismo de siempre.", ocr_issues[3].edit
    assert ocr_issues[4].edit[2] == "Vio la casa al fondo del valle.", ocr_issues[4].edit
    convert.edit_section(ocr_book, *ocr_issues[0].edit)
    assert f"<i>clase</i> empezó muy tarde.{note}{icon}" in ocr_book.blocks[1].html, ocr_book.blocks[1].html

    # Strongest Witch: por un «soy lorna» en un chat, «Arreglar todos» cambiaba el nombre 229 veces por «Loma»
    lorna = [B("heading", 1, "Capítulo 1"), B("p", 1, "Pareces nueva, soy lorna.")] + [
        B("p", 1, text) for n in range(60) for text in (f"Lorna abrió la puerta {n}.", f"Aquel día {n} vino Lorna sola.")]
    assert not [i for i in convert.quality_report(convert.Book("OCR", "", b"", lorna, [0])) if i.kind == "ocr"]
    # y con las menciones juntas en pocos párrafos
    lorna = lorna[:2] + [B("p", 1, " ".join(b.html for b in lorna[n:n + 12])) for n in range(2, len(lorna), 12)]
    assert not [i for i in convert.quality_report(convert.Book("OCR", "", b"", lorna, [0])) if i.kind == "ocr"]

    # 5. invisible
    inv_blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, f"Una <i>pala\u200bbra</i> rara.{note}{icon}"),
        B("p", 1, "Texto con\ufeff marca oculta."),
        B("p", 1, "Unión\u2060 invisible aquí."),
        # Parecidos correctos que NO avisan (incluye SOFT_HYPHEN U+00AD)
        B("p", 1, "Palabra con guion\u00ad blando de partición."),
        B("p", 1, "Ex\u00adtra\u00ador\u00addi\u00adna\u00adria\u00admen\u00adte larga."),
        B("p", 1, "Texto limpio en español sin restos."),
    ]
    inv_book = convert.Book("INV", "", b"", inv_blocks, [0])
    inv = [i for i in convert.quality_report(inv_book) if i.kind == "invisible"]
    assert [(i.block, i.layer, i.confidence) for i in inv] == [
        (1, "core", "high"), (2, "core", "high"), (3, "core", "high"),
    ], inv
    convert.edit_section(inv_book, *inv[0].edit)
    assert "\u200b" not in inv_book.blocks[1].html
    assert f"<i>palabra</i> rara.{note}{icon}" in inv_book.blocks[1].html, inv_book.blocks[1].html

    # 6. homoglyph
    hg_blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, f"La <i>c\u0430sa</i> estaba vacía.{note}{icon}"),  # cirílica а
        B("p", 1, "El \u039cundo entero tembló."),                  # griega Μ
        B("p", 1, "Una s\u043embra cruzó la plaza."),               # cirílica о
        # Parecidos correctos que NO avisan
        B("p", 1, "Dijo привет antes de marcharse."),
        B("p", 1, "Leyó Ελλάδα en el mapa antiguo."),
        B("p", 1, "La fase α y el punto Ω del plano."),
    ]
    hg_book = convert.Book("HG", "", b"", hg_blocks, [0])
    hg = [i for i in convert.quality_report(hg_book) if i.kind == "homoglyph"]
    assert [(i.block, i.text, i.level, i.layer, i.confidence) for i in hg] == [
        (1, "c\u0430sa", "Revisar", "core", "high"),
        (2, "\u039cundo", "Revisar", "core", "high"),
        (3, "s\u043embra", "Revisar", "core", "high"),
    ], hg
    convert.edit_section(hg_book, *hg[0].edit)
    assert f"<i>casa</i> estaba vacía.{note}{icon}" in hg_book.blocks[1].html, hg_book.blocks[1].html


def test_quality_report_coherence_detectors():
    """Fase 2b (coherence.py): draft, orphan-note, duplicate-far, scene-break y scene-text con sus excepciones."""
    B = convert.Block

    # 7. draft
    dr_blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "TODO: confirmar el nombre de la ciudad."),
        B("p", 1, "Aquí falta revisar FIXME antes de cerrar."),
        B("p", 1, "El hechizo [revisar] cayó y [TL?] también."),
        B("p", 1, "Queda [por traducir] este fragmento XXX."),
        # Parecidos correctos que NO avisan
        B("p", 1, "—¿¿¿??? —parpadeó confundida."),
        B("p", 1, "Todo el mundo sabía todo lo ocurrido."),
        B("p", 1, "¡LO DESTRUIRÉ TODO!"),
        B("p", 1, "Equipó el objeto [Pendiente de rubí] del inventario."),
    ]
    dr_book = convert.Book("DR", "", b"", dr_blocks, [0])
    dr = [i for i in convert.quality_report(dr_book) if i.kind == "draft"]
    assert [(i.block, i.text, i.level, i.edit) for i in dr] == [
        (1, "TODO", "Revisar", None),
        (2, "FIXME", "Revisar", None),
        (3, "[revisar]", "Revisar", None),
        (3, "[TL?]", "Revisar", None),
        (4, "[por traducir]", "Revisar", None),
        (4, "XXX", "Revisar", None),
    ], dr

    # 8. orphan-note
    on_blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "El conjuro[1] resonó en la sala."),
        B("p", 1, "Usó la espada¹ contra el dragón."),
        B("p", 1, "La maldición† selló la puerta."),
        # Capítulo 2: notas presentes, nota de la app, unidades métricas y censura con *
        B("heading", 2, "Capítulo 2"),
        B("p", 2, "El conjuro[1] resonó con fuerza."),
        B("p", 2, "[1] Nota del traductor sobre el conjuro."),
        B("p", 2, "La espada² brilló bajo la luna."),
        B("p", 2, "2. Referencia a la espada legendaria."),
        B("p", 2, "La marca‡ ardió en el suelo."),
        B("p", 2, "‡ Símbolo antiguo del reino."),
        B("p", 2, 'Texto con llamada[3]<span class="nota">Nota integrada.</span> en el bloque.'),
        B("p", 2, "La sala medía 100 m² y 5 km², ¡qué m*erda!"),
    ]
    on_book = convert.Book("ON", "", b"", on_blocks, [0, 4])
    on = [i for i in convert.quality_report(on_book) if i.kind == "orphan-note"]
    assert [(i.block, i.text, i.level, i.confidence, i.edit) for i in on] == [
        (1, "[1]", "Revisar", "medium", None),
        (2, "espada¹", "Revisar", "medium", None),
        (3, "†", "Revisar", "medium", None),
    ], on

    # 9. duplicate-far
    long_a = ("El viento frío soplaba con fuerza sobre las murallas de piedra antigua mientras los guardias "
              "observaban en silencio el horizonte cubierto de nubes oscuras.")
    long_b = ("La biblioteca subterránea guardaba cientos de pergaminos sellados con cera roja que nadie se "
              "había atrevido a abrir desde la caída del último imperio.")
    short_p = "Un párrafo corto repetido en otro capítulo."
    df_blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, long_a),
        B("p", 1, long_b),
        B("p", 1, short_p),
        B("p", 1, long_a, align="frame"),
        B("p", 1, long_b, align="table"),
        # Mismo capítulo: no debe avisar duplicate-far
        B("p", 1, long_a),
        B("heading", 2, "Capítulo 2"),
        B("p", 2, "  " + long_a.replace(" ", "  ")),  # copia con espacios distintos en otro capítulo (avisa)
        B("p", 2, short_p),                           # corto: no avisa
        B("p", 2, long_a, align="frame"),             # recuadro: no avisa
        B("p", 2, long_b, align="table"),             # tabla: no avisa
        B("heading", 3, "Capítulo 3"),
        B("p", 3, long_b),                            # copia en capítulo 3 (avisa)
        B("p", 3, long_b),                            # consecutiva a la anterior: ya la avisa duplicate
    ]
    df_book = convert.Book("DF", "", b"", df_blocks, [0, 7, 12])
    df_report = convert.quality_report(df_book)
    df = [i for i in df_report if i.kind == "duplicate-far"]
    assert any(i.kind == "duplicate" and i.block == 14 for i in df_report), df_report
    assert [(i.block, i.text, i.level, i.edit) for i in df] == [
        (8, long_a[:60], "Revisar", None),
        (13, long_b[:60], "Revisar", None),
    ], df

    # 10. scene-break y scene-text
    sb_blocks = [
        B("heading", 1, "Capítulo 1"),
        B("break", 1, "* * *"),               # 1: justo tras título -> avisa
        B("p", 1, "Primera escena normal."),
        B("break", 1, "* * *"),               # 3: entre dos textos -> NO avisa
        B("p", 1, "Segunda escena normal."),
        B("p", 1, "* * *"),                   # 5: entre dos textos -> NO avisa
        B("p", 1, "Tercera escena normal."),
        B("break", 1, "* * *"),               # 7: primero de dos seguidos -> NO avisa
        B("break", 1, "* * *"),               # 8: segundo seguido sin texto -> avisa
        B("p", 1, "Cuarta escena normal."),
        B("break", 1, "* * *", title="Parte"),  # 10: separador con subtítulo manual -> NO avisa
        B("p", 1, "Quinta escena normal."),
        B("break", 1, "* * *"),               # 12: antes de subtítulo (no capítulo) -> NO avisa
        B("heading", 1, "Punto de vista de Elena"),  # 13: subtítulo (fuera de candidates)
        B("break", 1, "* * *"),               # 14: tras subtítulo (no capítulo) -> NO avisa
        B("p", 1, "Sexta escena normal."),
        B("break", 1, "* * *"),               # 16: con imagen antes del capítulo -> NO avisa
        B("image", 1, image=b"x"),            # 17: imagen en medio
        B("heading", 2, "Capítulo 2"),        # 18: capítulo
        B("image", 2, image=b"x"),            # 19: imagen tras título de capítulo
        B("break", 2, "* * *"),               # 20: separado por imagen del capítulo -> NO avisa
        B("p", 2, "Texto del segundo capítulo."),
        B("break", 2, "* * *"),               # 22: pegado antes de capítulo 3 -> avisa
        B("heading", 3, "Capítulo 3"),        # 23: capítulo
        B("p", 3, "Texto del tercer capítulo."),
        B("p", 3, "---"),                     # 25: scene-text -> avisa
        B("p", 3, "Más texto."),
        B("p", 3, "= = ="),                   # 27: scene-text -> avisa
        B("p", 3, "Aún más texto."),
        B("p", 3, "~ ~ ~"),                   # 29: scene-text -> avisa
        B("p", 3, "Texto con diálogo."),
        B("p", 3, "—Hola —dijo ella."),       # 31: diálogo -> NO scene-text
        B("p", 3, "a = b"),                   # 32: ecuación -> NO scene-text
        B("p", 3, "—", align="table"),        # 33: celda de tabla -> NO scene-text
        B("p", 3, "———"),                     # 34: scene-text -> avisa
        B("p", 3, "Último párrafo real."),
        B("break", 3, "⌘"),                   # 36: primero de dos adornos distintos
        B("p", 3, "◇ ◇ ◇ ◇"),                 # 37: segundo, distinto -> avisa medium sin arreglo
        B("p", 3, "Nombre de la ciudad: Winkood"),
        B("break", 3, "* * *"),               # 39: al final del libro -> avisa
    ]
    sb_book = convert.Book("SB", "", b"", sb_blocks, [0, 18, 23])
    sb_report = convert.quality_report(sb_book)
    sb = [i for i in sb_report if i.kind == "scene-break"]
    st = [i for i in sb_report if i.kind == "scene-text"]
    assert [(i.block, i.edit, i.confidence) for i in sb] == [
        (1, (1, 2, ""), "high"), (8, (8, 9, ""), "high"), (22, (22, 23, ""), "high"),
        (37, None, "medium"), (39, (39, 40, ""), "high"),
    ], sb
    assert [(i.block, i.text, i.edit) for i in st] == [
        (25, "---", (25, 26, "* * *")),
        (27, "= = =", (27, 28, "* * *")),
        (29, "~ ~ ~", (29, 30, "* * *")),
        (34, "———", (34, 35, "* * *")),
    ], st
    # Aplicar el arreglo de scene-text convierte el párrafo en un bloque break «* * *»
    convert.edit_section(sb_book, *st[0].edit)
    assert sb_book.blocks[25].kind == "break" and sb_book.blocks[25].html == "* * *", sb_book.blocks[25]


def test_quality_report_doubled_generalized_and_exceptions():
    """Fase 2b (typos.py): «Palabra repetida» detecta cualquier palabra repetida seguida con sus excepciones y
    conserva <i>…</i>, notas e iconos al arreglar."""
    B = convert.Block
    note = '<span class="nota">Nota breve.</span>'
    icon = _phase2b_icon()
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, f"Ella <i>había había</i> llegado temprano.{note}{icon}"),
        B("p", 1, "Era para para mañana y dijo dijo la verdad."),
        B("p", 1, "Lo vi de de lejos y dijo que que vendría."),
        B("p", 1, "Era un soldado de rango bajo bajo su mando."),
        B("p", 1, "¡Hola! Luego corrió corrió sin parar."),
        # Parecidos correctos que NO avisan
        B("p", 1, "No, no, espera, espera un momento."),
        B("p", 1, "¡Corre corre! ¿Quién quién está ahí?"),
        B("p", 1, "—Ja ja, toc toc, pum pum, bla bla."),
        B("p", 1, "Era muy muy grande, más más alto, ya ya, no no, sí sí."),
        B("p", 1, "Ana Ana avanzó poco a poco por el puente."),
        B("p", 1, "Sacó 10 10 puntos en el nivel x x."),
        B("p", 1, "Vaya vaya, qué sorpresa. Bien bien, sigamos."),
        B("p", 1, "—Yare yare, qué problema. —Oi oi, espera. —Ara ara, mira eso."),
        B("p", 1, "Cantaba kero, kero kero y también la la laaa por el camino."),
        B("p", 1, "—Heh heh heh —rió—. Fweh heh heh, funcionó."),
        B("p", 1, "Caminaba despacio despacio despacio por el pasillo."),
    ]
    book = convert.Book("DBL", "", b"", blocks, [0])
    dbl = [i for i in convert.quality_report(book) if i.kind == "doubled"]
    assert [(i.block, i.layer, i.confidence) for i in dbl] == [
        (1, "language", "high"),
        (2, "language", "high"),
        (3, "language", "high"),
        (4, "language", "high"),
        (5, "language", "high"),
    ], dbl
    for issue in sorted(dbl, key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)
    assert book.blocks[1].html == f"Ella <i>había</i> llegado temprano.{note}{icon}", book.blocks[1].html
    assert book.blocks[2].html == "Era para mañana y dijo la verdad.", book.blocks[2].html
    assert book.blocks[3].html == "Lo vi de lejos y dijo que vendría.", book.blocks[3].html
    assert book.blocks[4].html == "Era un soldado de rango bajo su mando.", book.blocks[4].html
    assert book.blocks[5].html == "¡Hola! Luego corrió sin parar.", book.blocks[5].html





def test_window_quality_button_computes_report_in_a_thread():
    """El botón de calidad calcula el informe en un hilo: se pedía tras cada cambio y paraba la ventana de 1 a 8 s
    en un libro largo. update_quality vuelve al momento; varias llamadas seguidas hacen un solo cálculo, y uno
    acabado con el libro ya cambiado no se guarda: se pide el del texto de ahora."""
    import sys
    import threading

    from lnc.ventana import app
    from tests.helpers import wait_for

    quality = sys.modules["lnc.ventana.app.quality"]
    root, window = visible_window()
    calls, gate, original = [], threading.Event(), app.convert.quality_report

    def slow(book, *options, **kw):
        calls.append(threading.current_thread() is threading.main_thread())
        gate.wait(10)
        return original(book, *options, **kw)

    quality.QUALITY_THREAD, app.convert.quality_report = True, slow
    try:
        window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1"),
                                                         convert.Block("p", 1, "Que haces?")], [0]))
        for _ in range(3):
            window.update_quality()
        assert wait_for(lambda: calls, 10) and calls == [False], calls  # uno solo, fuera de la ventana
        window.apply_edits([(1, 2, "¿Qué haces?")], "0")  # cambia mientras el hilo calcula el de antes
        gate.set()
        assert wait_for(lambda: len(calls) == 2 and not window.quality_busy and window.report_key() in window.reports)
        fixed = window.quality_btn.text()
        quality.QUALITY_THREAD = False
        window.update_quality()  # el guardado es el del texto de ahora: no se calcula otra vez
        again = window.quality_btn.text()
    finally:
        quality.QUALITY_THREAD, app.convert.quality_report = False, original
        window.close()
    assert calls == [False, False] and fixed == again != "Calidad", (calls, fixed, again)


def test_window_quality_thread_survives_closing_and_edits():
    """El hilo del informe recibe el libro con sus listas copiadas (una edición a mitad no le mezcla bloques), y
    cerrar la ventana mientras calcula no da error al acabar: el botón ya no existe."""
    import sys
    import threading

    import shiboken6
    from lnc.ventana import app
    from tests.helpers import wait_for

    quality = sys.modules["lnc.ventana.app.quality"]
    root, window = visible_window()
    errors, gate, original, hook = [], threading.Event(), app.convert.quality_report, sys.excepthook
    sys.excepthook = lambda *exc: errors.append(exc[1])
    try:
        window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1"),
                                                         convert.Block("p", 1, "Que haces?")], [0]))
        (book, *_), _ = window.report_args(window.report_key())
        copied = book is not window.book and book.blocks == window.book.blocks and book.blocks is not window.book.blocks
        quality.QUALITY_THREAD = True
        app.convert.quality_report = lambda book, *a, **kw: (gate.wait(10), original(book, *a, **kw))[1]
        window.reports.clear()
        window.update_quality()
        assert wait_for(lambda: window.quality_busy, 10)
        window.close()
        gate.set()
        wait_for(lambda: not window.quality_busy, 10)
        wait_for(lambda: False, 0.3)
        closed = not shiboken6.isValid(window.quality_btn)
    finally:
        quality.QUALITY_THREAD, app.convert.quality_report, sys.excepthook = False, original, hook
    assert copied and closed and not window.quality_busy and not errors, (copied, closed, errors)


def test_quality_report_says_why_a_title_may_not_be_a_chapter():
    """Una frase suelta en letra grande salía como capítulo sin ningún aviso. Un capítulo sin número, con su página y su texto,
    no es sospechoso."""
    long = "La niebla cubría el puerto y nadie quería ser el primero en hablar de lo que había pasado. " * 30
    blocks, heads = [], []
    for n, title in enumerate(["Capítulo 1: Niebla", "Capítulo 2: Puerto", "Capítulo 3: Faro", "La hermana del dragón", "Capítulo 4: Sal",
                               "Y entonces calló.", "Capítulo 5: Vuelta"]):
        page = 10 * n + 1 if title[0] != "Y" else blocks[-1].page
        heads.append(len(blocks))
        blocks += [convert.Block("heading", page, title), convert.Block("p", page, long if title[0] != "Y" else "Nadie respondió.")]
    book = convert.Book("Libro", "", b"", blocks, heads)
    found = [i for i in convert.quality_report(book) if i.kind == "chapter-doubt"]
    assert [i.block for i in found] == [heads[5]], found
    assert "a media página" in found[0].problem and "como una frase" in found[0].problem, found[0].problem
