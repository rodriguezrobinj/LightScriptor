"""OCR por zonas: orden de lectura, preparación de la imagen, dudas, correcciones que llegan al libro y la ventana «Escaneo y texto»."""
import io
import json
import math
from pathlib import Path
from unittest.mock import patch

import pymupdf
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from lnc import ROOT
from lnc.motor import convert, ocr
from lnc.motor.ocr import languages, layout, prepare, reading

TMP = None
PAPER = (244, 240, 228)
LINES = ("Aquella noche el guardián subió las escaleras de la torre sin encender el farol, porque sabía de memoria cada peldaño.",
         "—¿Quién anda ahí? —preguntó una voz desde lo alto, y el eco repitió la pregunta tres veces.",
         "Al llegar arriba encontró la puerta abierta, una vela consumida y un libro con las páginas arrancadas.")


def _font(size, bold=False):
    return ImageFont.truetype(str(ROOT / "fonts" / f"liberation-{'700' if bold else '400'}-normal.ttf"), size)


def _wrap(draw, text, font, width):
    out = [""]
    for word in text.split():
        if draw.textlength(f"{out[-1]} {word}", font=font) > width and out[-1]:
            out.append("")
        out[-1] = f"{out[-1]} {word}".strip()
    return out


def _page(title="Capítulo 3: La torre", columns=2, picture=True):
    """(hoja dibujada a 250 ppp, su texto en orden)."""
    im = Image.new("RGB", (1450, 2050), PAPER)
    draw, font, good = ImageDraw.Draw(im), _font(32), [title]
    draw.text((400, 110), title, font=_font(56, True), fill=(20, 20, 20))
    wide = 560 if columns == 2 else 1210
    for c in range(columns):
        x, y = 110 + c * 650, 260
        for text in LINES if c or not picture else LINES[:2]:
            for n, line in enumerate(_wrap(draw, text, font, wide - 50)):
                draw.text((x + (50 if n == 0 else 0), y), line, font=font, fill=(25, 25, 25))
                y += 46
            good.append(text)
        if picture and c == 0:
            im.paste(Image.effect_noise((560, 560), 90).convert("RGB").filter(ImageFilter.GaussianBlur(12)), (x, y + 60))
    draw.text((710, 1950), "27", font=font, fill=(25, 25, 25))
    return im, "\n".join(good)


def _pdf(name, *images):
    path = Path(TMP) / name
    with pymupdf.open() as doc:
        for im in images:
            page, data = doc.new_page(width=im.width * 72 / 250, height=im.height * 72 / 250), io.BytesIO()
            im.save(data, "JPEG", quality=85)
            page.insert_image(page.rect, stream=data.getvalue())
        doc.save(path)
    return path


def _spoiled(im):
    """Torcida y con la sombra del lomo a un lado."""
    shade = Image.linear_gradient("L").rotate(90).resize(im.size).point(lambda v: 90 + int(v * .65))
    return Image.composite(im.rotate(1.3, Image.Resampling.BICUBIC, fillcolor=PAPER), Image.new("RGB", im.size), shade)


def test_ocr_reads_columns_in_order_on_a_bad_scan():
    im, good = _page()
    with pymupdf.open(_pdf("columnas.pdf", _spoiled(im))) as doc:
        page = ocr.read_page(doc[0], ocr.clean_settings({}))
    assert [r["kind"] for r in page["regions"]] == ["título", "texto", "ilustración", "texto", "margen"]
    by_letter, by_word = ocr.error_rates(ocr.text_of(page), good)
    assert by_letter < .01 and by_word < .06, (by_letter, ocr.text_of(page))
    title, picture = page["regions"][0], page["regions"][2]
    assert abs(picture["box"][0] - 32) < 6 and abs(title["box"][1] - 34) < 8  # en su sitio del original, no del enderezado


def test_ocr_separates_a_picture_from_lines_joined_by_the_scan_edge():
    """Un borde negro y motas de papel no convierten un grabado y los párrafos que lo rodean en una sola zona."""
    im = Image.new("L", (740, 1100), "white")
    draw = ImageDraw.Draw(im)
    draw.rectangle((737, 0, 739, 1099), fill=0)
    for y in (*range(100, 340, 32), *range(735, 1010, 32)):
        draw.text((70, y), "La noche caía sobre las casas del pueblo.", font=_font(23), fill=0)
    draw.rectangle((90, 396, 630, 666), fill=60)
    for y in range(350, 720, 6):
        draw.point((25 + y % 19, y), fill=0)
    zones = layout.zones(im)
    assert [kind for _, kind in zones] == [layout.TEXT, layout.PICTURE, layout.TEXT], zones
    box = zones[1][0]
    assert 350 < box[1] <= 396 and 666 <= box[3] < 735, box


def test_ocr_preserves_short_headings_inside_speckled_whitespace():
    """El espacio alrededor de un título no basta para descartarlo. En un dibujo grande se conserva la imagen."""
    im = Image.new("RGB", (740, 1100), "white")
    zones = [([0, 0, 740, 160], layout.TITLE), ([0, 300, 740, 940], layout.TEXT)]
    with pymupdf.open(_pdf("encabezado.pdf", im)) as doc, patch.object(reading, "_image", return_value=im), \
            patch.object(reading, "zones", return_value=zones), patch.object(reading, "_read", side_effect=[
                [([220, 65, 520, 90], "LA TORRE", .98)], [([220, 600, 520, 625], "EL MAPA", .99)]]):
        result = ocr.read_page(doc[0], ocr.clean_settings({}))
    assert [r["kind"] for r in result["regions"]] == [layout.TITLE, layout.PICTURE]
    assert ocr.text_of(result) == "LA TORRE"


def test_ocr_flattens_the_curve_of_the_spine():
    im, _ = _page(columns=1, picture=False)
    w, h = im.size
    cuts = [round(n * w / 40) for n in range(41)]

    def drop(x):
        return 30 * math.sin(math.pi * x / w)
    bent = im.transform((w, h), Image.Transform.MESH, [((a, 0, b, h), (a, drop(a), a, h + drop(a), b, h + drop(b), b, drop(b)))
                                                       for a, b in zip(cuts, cuts[1:])], Image.Resampling.BICUBIC, fillcolor=PAPER)
    flat = prepare.Prepared(bent, {"dewarp": True, "deskew": False})
    left = max(flat.shifts) - min(flat.shifts)
    assert 15 < left < 35, flat.shifts
    assert not any(prepare.curve(prepare.flatten(im))), "una hoja plana se queda como está"
    again = prepare.curve(flat.image)
    assert max(again) - min(again) < 8, again


def test_ocr_vertical_page_reads_from_the_right():
    """Las columnas se leen de derecha a izquierda y cada renglón vuelve a su sitio en la hoja sin girar."""
    im = Image.new("RGB", (1000, 1400), "white")
    draw = ImageDraw.Draw(im)
    for c in range(5):
        for r in range(20):
            x, y = 840 - c * 90, 120 + r * 50
            draw.rectangle((x, y, x + 36, y + 14), fill="black")
            draw.rectangle((x + 14, y, x + 22, y + 38), fill="black")

    def words(image, models, scale=1.0):
        assert models == ["jpn_vert"] and image.width > image.height
        return [([10, 10 + 90 * n, 900, 46 + 90 * n], f"第{n}行" + "あ" * 15, (0, n)) for n in range(5)]
    with pymupdf.open(_pdf("vertical.pdf", im)) as doc, patch.object(reading, "_words", words):
        page = ocr.read_page(doc[0], ocr.clean_settings({"langs": ["ja"]}))
        plain = ocr.read_page(doc[0], ocr.clean_settings({"langs": ["ja"], "direction": "vertical", "check": False}))
    assert page["vertical"] and ocr.text_of(page).split() == [f"第{n}行" + "あ" * 15 for n in range(5)] == ocr.text_of(plain).split()
    boxes = [line["box"] for r in page["regions"] for line in r["lines"]]
    assert [b[0] for b in boxes] == sorted((b[0] for b in boxes), reverse=True) and all(b[3] - b[1] > 5 * (b[2] - b[0]) for b in boxes)


def test_ocr_marks_what_two_readings_disagree_on():
    lines = ["El gato negro", "salta la valla"]
    assert reading._agreement(lines, ["El gato negro", "salta la va11a"]) == [1.0, .83]
    assert reading._agreement(lines, ["xx", "salta la valla"])[0] < .5


def test_ocr_corrections_reach_every_format():
    """Una corrección, una zona ignorada y el orden cambiado llegan al EPUB, a Word y al PDF; sin ellas, el libro sale como siempre."""
    from lnc.motor import typeset
    from lnc.sesion.conversion import _cached_analysis
    pdf = _pdf("correcciones.pdf", *(_page(f"Capítulo {n}: Prueba", 1, False)[0] for n in (1, 2, 3)))
    plain = _cached_analysis(pdf, None, convert.PARAGRAPH_SCORE)
    work = ocr.Corrections(pdf)
    with pymupdf.open(pdf) as doc:
        page = ocr.read_page(doc[1], work.settings)
    body = [r for r in page["regions"] if r["kind"] == "texto"]
    line = next(x for r in body for x in r["lines"] if "guardián" in x["text"])
    line["text"] = line["text"].replace("guardián", "FAROLERO")
    last = next(x for r in body for x in r["lines"] if "arrancadas" in x["text"])
    last["text"] = ""
    work.pages[1] = page
    work.save()
    assert ocr.Corrections.load(pdf).pages == {1: page}
    book = _cached_analysis(pdf, None, convert.PARAGRAPH_SCORE)  # el análisis guardado de antes ya no vale
    said = "\n".join(convert._plain(b) for b in book.blocks)
    assert said.count("FAROLERO") == 1 and said.count("guardián") == 2 and said.count("arrancadas") == 2, said
    assert "\n".join(convert._plain(b) for b in plain.blocks).count("guardián") == 3
    chapters = [(k, convert._plain(book.blocks[k])) for k in book.candidates]
    assert len(chapters) == 3, chapters
    out = {ext: Path(TMP) / f"corregido{ext}" for ext in (".epub", ".docx", ".pdf")}
    convert.write_epub(book, chapters, out[".epub"])
    convert.write_docx(book, chapters, out[".docx"])
    typeset.write_pdf(book, chapters, out[".pdf"])
    from lnc.motor.compare.elements import read as elements
    for ext, path in out.items():
        with pymupdf.open(path) as made:
            assert any("FAROLERO" in p.get_text() for p in made), (ext, elements)
    pdf.write_bytes(pdf.read_bytes() + b"\n%otro")
    assert ocr.Corrections.load(pdf) is None  # las hojas de otro archivo no valen


def test_ocr_rereads_only_pages_without_text():
    """Con ajustes guardados, una hoja con su texto se queda como está salvo que se pida releer todo."""
    im, _ = _page("Capítulo 1: Prueba", 1, False)
    pdf = _pdf("mixto.pdf", im, im)
    with pymupdf.open(pdf) as doc:
        box = pymupdf.Rect(40, 60, 380, 500)
        doc[1].insert_textbox(box, "Texto que ya venía en la hoja del archivo. " * 12, fontsize=11, render_mode=3)
        doc.saveIncr()
    work, seen = ocr.Corrections(pdf), []
    real = reading.read_page
    with patch.object(reading, "read_page", side_effect=lambda page, s: seen.append(page.number) or real(page, s)):
        work.save()
        text = " ".join(convert._plain(b) for b in convert.analyze(pdf).blocks)
        assert seen == [0] and "ya venía" in text
        work.everything = True
        work.save()
        text = " ".join(convert._plain(b) for b in convert.analyze(pdf).blocks)
        assert seen == [0, 1] and "ya venía" not in text  # la 0 ya estaba leída
        assert text.count("guardián") == 2, text  # la 1 se lee de su foto, aunque ya trajera texto


def test_ocr_languages_download_checked_and_whole():
    folder = Path(TMP) / "idiomas-ocr"

    class Reply(io.BytesIO):
        def __init__(self, request, timeout):
            super().__init__(b"modelo" if "eng" in request.full_url else b"otra cosa")
    good = __import__("hashlib").sha256(b"modelo").hexdigest()
    with patch.object(languages, "folder", lambda: folder), patch.dict(languages.SHA256, eng=good):
        assert ocr.missing(["es"]) == [] and ocr.missing(["es", "en", "ja"]) == ["eng", "jpn", "jpn_vert"]
        languages.download(["eng"], opener=Reply)
        assert languages.described("en").endswith("instalado") and languages.described("ja").endswith("por descargar (6 MB)")
        assert ocr.missing(["en"]) == [] and languages.data_for(["spa", "eng"]) == folder and (folder / "spa.traineddata").is_file()
        try:
            languages.download(["jpn"], opener=Reply)
            raise AssertionError("un modelo distinto del oficial no se usa")
        except ocr.OcrError:
            pass
        assert not [p for p in folder.iterdir() if "jpn" in p.name]
        try:
            languages.data_for(["jpn"])
            raise AssertionError
        except ocr.OcrError as e:
            assert "Falta descargar" in str(e)


def test_ocr_damaged_corrections_do_not_break_the_book():
    pdf = _pdf("roto.pdf", _page("Capítulo 1: Prueba", 1, False)[0])
    path = Path(TMP) / "roto.lnepub.ocr.json"
    good = {"format": 1, "source": ocr.corrections.identity(pdf), "settings": {"langs": ["xx", 3], "steps": 5}, "pages": {
        "0": {"size": [417.6, 590.4], "regions": [{"box": [1, 2, 3]}, "x", {"box": [10, 10, 90, 20], "kind": "raro", "lines": [{"text": "Hola", "box": [10, 10, 90, 20]}]}]},
        "a": {}, "1": {"size": "x", "regions": []}}}
    path.write_text(json.dumps(good), "utf-8")
    work = ocr.Corrections.load(pdf)
    assert work.settings == ocr.clean_settings({}) and list(work.pages) == [0]
    assert [(r["kind"], r["lines"][0]["text"]) for r in work.pages[0]["regions"]] == [(layout.TEXT, "Hola")]
    path.write_text("{roto", "utf-8")
    assert ocr.Corrections.load(pdf) is None and convert.analyze(pdf).candidates


def test_ocr_window_corrects_and_reopens():
    from lnc.ventana import scan_editor
    from tests.helpers import visible_window, wait_for
    pdf = _pdf("ventana.pdf", *(_page(f"Capítulo {n}: Prueba", 1, False)[0] for n in (1, 2)))
    root, app = visible_window()
    try:
        app.open_path(str(pdf))
        assert wait_for(lambda: app.done is None)
        ed = scan_editor.show(app)
        assert ed.langs_btn.text() == "Español" and "por descargar" in next(a.text() for a in ed.langs.actions() if a.data() == "ja")
        ed.read_btn.click()
        assert ed.busy and wait_for(lambda: not ed.busy) and ed.page["regions"]
        n, m = next((n, m) for n, r in enumerate(ed.page["regions"]) for m, x in enumerate(r["lines"]) if "guardián" in x["text"])
        x0, y0, x1, y1 = ed.page["regions"][n]["lines"][m]["box"]
        ed.pick_at((x0 + x1) / 2, (y0 + y1) / 2)
        assert (ed.region_index(), ed.line_index()) == (n, m)
        item = ed.tree.currentItem()
        ed.page["regions"][n]["lines"][m]["sure"] = .2
        ed.fill(0)
        ed.doubt(1)
        assert (ed.region_index(), ed.line_index()) == (n, m)
        item = ed.tree.currentItem()
        item.setText(0, item.text(0).replace("guardián", "FAROLERO"))
        wait_for(lambda: "100 %" in ed.tree.currentItem().text(1))
        # solo esa zona otra vez, y otra zona nueva que se quita
        ed.zone_drawn([60, 60, 120, 90])
        assert wait_for(lambda: not ed.busy)
        ed.drop_btn.click()
        assert ed.dirty()
        ed.save_btn.click()
        assert wait_for(lambda: app.done is None)
        assert wait_for(lambda: app.book)
        assert sum("FAROLERO" in convert._plain(b) for b in app.book.blocks) == 1
        again = scan_editor.show(app)
        assert "Corregida a mano" in again.status.text() and not again.dirty()
        again.win.close()
    finally:
        app.close()
