"""Rotular ilustraciones: encontrar el texto, taparlo sin tocar lo demás, escribir y poder seguir otro día."""
import io
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageStat

from lnc import ROOT
from lnc.motor import artwork, convert
from lnc.motor.artwork import lettering
from lnc.motor.ocr.reading import read_boxes

TMP = None


def _scene():
    """Un degradado con un globo blanco que dice «HELLO THERE» y un rótulo suelto sobre el dibujo."""
    im = Image.linear_gradient("L").resize((600, 800)).convert("RGB")
    im = ImageChops.multiply(im, Image.new("RGB", im.size, (150, 190, 255)))
    draw, font = ImageDraw.Draw(im), ImageFont.truetype(str(ROOT / "fonts" / "liberation-700-normal.ttf"), 34)
    draw.ellipse((150, 80, 450, 280), fill="white", outline="black", width=4)
    draw.multiline_text((300, 180), "HELLO\nTHERE", fill="black", font=font, anchor="mm", align="center")
    draw.text((300, 560), "BOOM", fill="black", font=font, anchor="mm")
    return im


def _zone(im, box, **more):
    return {"box": [box[0] / im.width, box[1] / im.height, box[2] / im.width, box[3] / im.height]} | more


def _outside(a, b, *boxes):
    """La caja de lo que cambió fuera de boxes, o None."""
    apart = ImageChops.difference(a.convert("RGB"), b.convert("RGB"))
    for box in boxes:
        apart.paste((0, 0, 0), box)
    return apart.getbbox()


def test_lettering_covers_the_text_and_nothing_else():
    im = _scene()
    found = lettering.find(im)
    assert len(found) == 1 and found[0][0] < .37 and found[0][2] > .63 and found[0][1] < .19 and found[0][3] > .26, found
    wide = (160, 90, 440, 270)  # con el contorno del globo dentro: se lee y se tapa el texto, y el contorno se queda
    assert read_boxes(artwork.raster.png(im), [_zone(im, wide)["box"], found[0]], ["es"]) == ["HELLO THERE"] * 2
    kept, _ = lettering.compose(im, [_zone(im, wide)], text=False)
    assert _outside(im, kept, (225, 130, 375, 230)) is None and ImageStat.Stat(kept.crop((225, 130, 375, 230)).convert("L")).extrema == [(255, 255)]
    assert [lettering.starting(im, _zone(im, b)["box"])["fill"] for b in ((200, 130, 400, 230), (240, 430, 360, 690))] == [lettering.FLAT, lettering.SMOOTH]
    globe, sign = (200, 130, 400, 230), (240, 530, 360, 590)
    zones = [_zone(im, globe, text="¿Quién anda ahí?"), _zone(im, sign, text="", fill=lettering.SMOOTH)]
    bare, _ = lettering.compose(im, zones, text=False)
    assert ImageStat.Stat(bare.crop(globe).convert("L")).extrema == [(255, 255)]  # ni rastro en el globo
    clean = Image.linear_gradient("L").resize((600, 800)).convert("RGB")
    clean = ImageChops.multiply(clean, Image.new("RGB", im.size, (150, 190, 255)))
    assert max(e[1] for e in ImageStat.Stat(ImageChops.difference(bare.crop(sign), clean.crop(sign))).extrema) <= 12  # el fondo sigue el degradado
    out, over = lettering.compose(im, zones)
    assert not over and _outside(im, out, globe, sign) is None and out.crop(globe).tobytes() != bare.crop(globe).tobytes()
    # por la receta, en un PNG, los píxeles de fuera también vuelven iguales; y sin zonas, la imagen es la misma
    data = artwork.raster.png(im)
    again = Image.open(io.BytesIO(artwork.apply_recipe(data, [["lettering", {"zones": lettering.clean(zones)}]])))
    assert again.tobytes() == out.tobytes()
    grey = im.convert("L")
    assert lettering.compose(grey, [zones[0]])[0].mode == "L" and lettering.compose(grey, [zones[0] | {"color": "#ff0000"}])[0].mode == "RGB"
    # el pincel quita de la máscara y añade
    kept = lettering.mask(im, lettering.clean([zones[0] | {"strokes": [[.5, .225, .2, 0]]}])[0])
    assert kept.getbbox() is None


def test_lettering_says_what_does_not_fit():
    im = Image.new("RGB", (400, 400), "white")
    box = (100, 100, 200, 160)
    long = "Una frase larguísima que de ninguna manera cabe con esta letra en un globo tan pequeño"
    out, over = lettering.compose(im, [_zone(im, box, text=long, size=40), _zone(im, (0, 0, 90, 90), text="Sí")])
    assert over == [0] and _outside(im, out, box, (0, 0, 90, 90)) is None  # se corta en su zona y se dice
    assert lettering.compose(im, [_zone(im, (20, 20, 380, 380), text=long)])[1] == []  # la mayor que quepa
    # en vertical se lee de derecha a izquierda, y cada letra debajo de la anterior
    tall = (150, 50, 250, 350)
    one, two = (lettering.compose(im, [_zone(im, tall, text=t, vertical=True, size=40, align="derecha")])[0].convert("L") for t in ("言", "言葉\n力"))
    first, both = ImageChops.invert(one).getbbox(), ImageChops.invert(two).getbbox()
    assert first[0] > 200 and both[3] - both[1] > 70 and both[0] < 206 and both[2] > 200, (first, both)
    wrong = [{"box": [0, 0, 5]}, "x", {"box": [0, 0, 1, 1], "font": "../../x", "color": "rojo", "size": -3, "fill": 7, "strokes": [["a"]]}]
    assert lettering.clean(wrong) == [lettering.ZONE | {"box": [0, 0, 1, 1]}]


def test_lettering_window_can_be_reopened_undone_and_removed():
    from lnc.ventana import lettering as window
    from tests.helpers import visible_window, wait_for
    root, app = visible_window()
    data = artwork.raster.png(_scene())
    folder = Path(TMP) / "rotulos"
    folder.mkdir()
    (folder / "a.png").write_bytes(data)
    (folder / "libro.md").write_text("# Uno\n\nTexto.\n\n![](a.png)\n", "utf-8")
    app.pdf = folder / "libro.md"
    app.show_book(convert.analyze(app.pdf))
    k = app.image_blocks()[0]
    before = app.book.blocks[k].image
    ed = window.show(app, k)
    ed.find()
    assert len(ed.zones) == 1
    ed.source_text.setPlainText("HELLO THERE")
    app.settings["translate"] = {"engine": "Google (gratis, sin clave)"}
    asked = []
    with patch.object(window.messagebox, "askyesno", lambda title, text, **_: asked.append(text) or True), \
            patch("lnc.motor.translate.attempt", lambda name, texts, *a, **_: (["¡Hola!"], {})):
        ed.translate()
        assert wait_for(lambda: not ed.asking)
    assert "gratis" in asked[0] and ed.text.toPlainText() == "¡Hola!"
    ed.accept()
    lettered = app.book.blocks[k].image
    assert lettered != before
    app.load_review(app.review_state())
    ed = window.show(app, k)  # otro día: la zona sigue ahí, sobre la original
    assert [z["text"] for z in ed.zones] == ["¡Hola!"] and ed.source == before
    ed.list.setCurrentRow(0)
    ed.text.setPlainText("¿Hola?")
    ed.accept()
    assert app.book.blocks[k].image not in (before, lettered)
    app.undo()
    assert app.book.blocks[k].image == lettered
    ed = window.show(app, k)
    ed.list.setCurrentRow(0)
    ed.drop()
    ed.accept()
    assert app.book.blocks[k].image == before  # sin zonas, vuelve la original, byte a byte
    app.close()
