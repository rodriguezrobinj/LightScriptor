"""Comparación de ediciones en varios formatos y edición en páginas."""
import json
from dataclasses import replace
from pathlib import Path

from lnc.motor import convert
from lnc.motor.compare import changes, elements, pages, report, sequence

from tests.helpers import jpeg

TMP = None

NAMES = ("Aldara", "Bruno", "Celia", "Damián", "Elisa", "Fermín")


def _book(paragraphs=None, picture=True):
    blocks, starts = [], []
    texts = paragraphs or [f"{name} cruzó el puente {n} con una lámpara <i>encendida {n}</i> y contó {n * 7} pasos hasta la orilla."
                           for n, name in enumerate(NAMES, 1)]
    for n, text in enumerate(texts):
        if n % 3 == 0:
            starts.append(len(blocks))
            blocks.append(convert.Block("heading", n + 1, f"Capítulo {n // 3 + 1}: Orilla {n}"))
        blocks.append(convert.Block("p", n + 1, text))
    if picture:
        blocks.append(convert.Block("image", 9, image=jpeg(300, 420)))
    return convert.Book("Libro", "Autora", b"", blocks, starts), [(k, convert._plain(blocks[k])) for k in starts]


def _write(name, book, chapters):
    path = Path(TMP) / name
    if name.endswith(".epub"):
        convert.write_epub(book, chapters, path, title_cover=False, contents=False)
    elif name.endswith(".docx"):
        convert.write_docx(book, chapters, path)
    elif name.endswith(".html"):
        convert.write_html(book, chapters, path)
    else:
        convert.write_text(book, chapters, path, markdown=name.endswith(".md"), export_images=name.endswith(".md"))
    return path


def test_sequence_finds_losses_and_moves_in_long_texts():
    words = [f"p{n % 977}x{n % 89}" for n in range(40_000)]
    cut = words[:9000] + words[9003:20_000] + words[30_000:30_050] + words[20_000:30_000] + ["nueva"] + words[30_050:]
    found = changes(words, cut)
    assert [(c.kind, c.a[1] - c.a[0], c.b[1] - c.b[0]) for c in found if c.kind != "movido"] == [("falta", 3, 0), ("añadido", 0, 1)]
    assert [c.kind for c in found].count("movido") == 1


def test_korean_split_inside_a_word_is_not_a_loss():
    """Un PDF en coreano parte la línea a media palabra: el comparador daba por perdida cada una."""
    text = "여행자는 다리를 건너 조용히 웃었다"
    assert sequence.tokens(text) == sequence.tokens(text.replace("조용히", "조용\n히")) != sequence.tokens(text.replace("조용히", "조용하"))


def test_same_book_in_every_format_loses_nothing():
    book, chapters = _book()
    base = elements.read(_write("base.epub", book, chapters))
    for name in ("libro.docx", "libro.html", "libro.md", "libro.txt"):
        found = report.compare(base[0], elements.read(_write(name, book, chapters))[0], base[1], {"format": name[-4:]})
        score = {s.name: s.value for s in found.scores}
        assert score["Contenido"] == 100 and not found.lost or name.endswith(".txt"), (name, found.differences)
        assert score["Contenido"] == 100, name
        if not name.endswith(".txt"):  # el texto plano pierde de verdad las cursivas y las láminas, y se dice
            assert score["Tipografía"] == 100 and score["Imágenes"] == 100, (name, score)
        else:
            assert score["Tipografía"] == 0 and any(d.kind == "formato" for d in found.differences)
    assert len({e.uid for e in base[0]}) == len(base[0])


def test_differences_are_told_apart():
    book, chapters = _book()
    left = elements.from_document(elements.ir.build_document(book, chapters))

    def against(change):
        blocks = [replace(b) for b in book.blocks]
        change(blocks)
        starts = [k for k, b in enumerate(blocks) if b.kind == "heading"]
        other = replace(book, blocks=blocks, candidates=starts)
        right = elements.from_document(elements.ir.build_document(other, [(k, convert._plain(blocks[k])) for k in starts]))
        return report.compare(left, right)

    gone = against(lambda b: b.pop(2))
    assert [d.kind for d in gone.lost] == ["omitido"] and "Bruno" in gone.lost[0].text.title() and gone.lost[0].page == 2
    moved = against(lambda b: b.insert(1, b.pop(3)))
    assert not moved.lost and {d.kind for d in moved.differences} == {"movido"}

    def split(b):
        text = b[1].html
        b[1:2] = [replace(b[1], html=text[:28]), replace(b[1], html=text[28:])]
    assert {d.kind for d in against(split).differences} == {"dividido"} and not against(split).lost

    def merge(b):
        b[1:3] = [replace(b[1], html=b[1].html + " " + b[2].html)]
    assert {d.kind for d in against(merge).differences} == {"fusionado"}
    twice = against(lambda b: b.insert(7, replace(b[1])))
    assert any(d.kind == "duplicado" for d in twice.differences) and not [d for d in twice.lost if d.kind == "omitido"]
    image = against(lambda b: b.pop())
    assert [d.text for d in image.differences] == ["Imagen de 300 × 420 px"] and image.scores[0].value == 100

    # un cambio de diseño a propósito (otra alineación, sin cursivas) no es una pérdida de texto
    def design(b):
        for n, x in enumerate(b):
            b[n] = replace(x, html=x.html.replace("<i>", "").replace("</i>", ""), align="center" if x.kind == "p" else x.align)
    look = against(design)
    assert not look.lost and look.scores[0].value == 100 and {d.kind for d in look.differences} == {"formato"}
    out = Path(TMP) / "c.json"
    report.export(gone, out)
    assert json.loads(out.read_text(encoding="utf-8"))["differences"][0]["kind"] == "omitido"
    report.export(gone, out.with_suffix(".html"))
    assert "No medible" not in out.with_suffix(".html").read_text(encoding="utf-8")


def test_paged_editions_are_repeatable_and_say_who_drew_them():
    book, chapters = _book()
    a, b = _write("uno.epub", book, chapters), _write("dos.epub", *_book([f"{n} habló poco." for n in NAMES]))
    result, paged, editions = pages.audit(str(a), str(a))
    assert "pantalla de 420 × 560" in editions[0].engine and {p.level for p in paged.pages} == {"Igual"}
    assert {s.name for s in result.scores if s.value is None} == {"Márgenes", "Distribución"}  # los decide el lector
    result, paged, _ = pages.audit(str(a), str(b))
    assert result.lost and any(p.level != "Igual" for p in paged.pages)


def test_compare_window_lists_and_filters():
    from PySide6.QtWidgets import QComboBox, QListWidget, QTreeWidget
    from lnc.ventana import compare
    from tests.helpers import visible_window
    book, chapters = _book()
    a = _write("ventana.epub", book, chapters)
    b = _write("ventana.txt", *_book([t.html for t in book.blocks if t.kind == "p"][1:], picture=False))
    root, app = visible_window()
    try:
        win = compare.show(app, [str(a), str(b)], str(Path(TMP) / "nada"), *pages.audit(str(a), str(b), visual=False))
        listing, only = win.findChild(QListWidget), win.findChild(QComboBox)
        assert win.findChild(QTreeWidget).topLevelItemCount() == 6 and listing.count() > 1
        only.setCurrentIndex(next(n for n in range(only.count()) if only.itemText(n).startswith("Omitido")))
        assert "aldara" in listing.item(0).text().lower()
        win.close()
        ask = compare.choose(app, str(b))
        ask.close()
    finally:
        app.close()
