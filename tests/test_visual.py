"""Regresión visual: un libro sintético en tres estilos, en PDF y en EPUB, contra las imágenes guardadas en tests/datos/visual.

    python -m tests.test_visual            compara y dice cuánto cambia cada página
    python -m tests.test_visual --aceptar  guarda lo de ahora como referencia, después de mirarlo

Todo se dibuja con MuPDF y las letras que van con la aplicación, sin pantalla ni letras del sistema: el mismo código da los mismos píxeles.
Tolerancia: 0,05 % de píxeles que cambian más de 40 niveles de 255. El mismo libro dos veces da 0. Mover un renglón 3 píxeles (un cuarto de
cuadratín, lo mínimo que se nota al leer) da entre 0,2 y 0,4 %. En medio queda sitio para un redondeo distinto en otro procesador.
Si falla, deja en %TEMP%/lnepub-visual una imagen por página: la referencia, la de ahora y las diferencias en rojo."""
import shutil
import sys
import tempfile
from pathlib import Path

import pymupdf
from PIL import Image, ImageChops, ImageDraw

from lnc.motor import convert
from lnc.sesion import cli

TMP = None
KEPT = Path(__file__).parent / "datos" / "visual"
SEEN = Path(tempfile.gettempdir()) / "lnepub-visual"
LEVEL, SHARE = 40, 0.0005
STYLES = {"clasico": "Clásico", "novela": "Novela ligera", "fantasia": "Fantasía"}
WORDS = ("El faro se encendía cada noche a la misma hora, y nadie en el puerto recordaba quién subía a hacerlo. Lunaria contó los escalones "
         "por tercera vez: ciento doce, como siempre, y uno más cuando llovía. ")
TEXT = f"""---
title: El faro de Lunaria
author: Autora de prueba
lang: es
---

# Capítulo 1: La escalera

{WORDS * 2}

—¿Quién anda ahí? —preguntó, con la mano en la *barandilla fría*.

{WORDS}

***

Al alba quedaba una **lista** clavada en la puerta:

- aceite para la lámpara
- dos barcas sin nombre

> Quien apague la luz, que sepa volver a oscuras.

{WORDS}

![El faro](faro.png)

# Capítulo 2: Marea baja

{WORDS * 3}
"""


def draw(folder):
    """{nombre: imagen} de las páginas del libro en cada estilo."""
    folder.mkdir(parents=True, exist_ok=True)
    picture = Image.new("RGB", (300, 200), "#dfe8f0")
    pen = ImageDraw.Draw(picture)
    pen.polygon([(130, 180), (170, 180), (160, 50), (140, 50)], fill="#b23a48")
    pen.ellipse([125, 20, 175, 60], fill="#f2c14e")
    picture.save(folder / "faro.png")
    source = folder / "faro.md"
    source.write_text(TEXT, encoding="utf-8")
    out = {}
    for short, style in STYLES.items():
        for ext in (".pdf", ".epub"):
            made = folder / f"{short}{ext}"
            assert cli.main(["convertir", str(source), "-o", str(made), "--estilo", style]) == 0
            with pymupdf.open(made) as doc:
                if ext == ".epub":
                    doc.layout(width=360, height=560, fontsize=12)
                for n in range(1, min(6, len(doc))):  # el índice, los dos capítulos y la ilustración
                    pix = doc[n].get_pixmap(dpi=80, alpha=False)
                    out[f"{short}-{ext[1:]}-{n + 1}"] = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    return out


def changed(a, b):
    """(parte de los píxeles que cambian, máscara)."""
    if a.size != b.size:
        return 1.0, Image.new("L", b.size, 255)
    mask = ImageChops.difference(a, b).convert("L").point(lambda v: 255 if v > LEVEL else 0)
    return mask.histogram()[255] / (a.width * a.height), mask


def compare(now, folder=SEEN):
    """[(página, parte que cambia)] de las que se pasan; sus tres imágenes, en folder."""
    kept = {p.stem: Image.open(p).convert("RGB") for p in KEPT.glob("*.png")}
    shutil.rmtree(folder, ignore_errors=True)
    out = []
    for name in sorted(kept.keys() | now.keys()):
        a, b = kept.get(name), now.get(name)
        a, b = a or Image.new("RGB", b.size, "white"), b or Image.new("RGB", a.size, "white")
        share, mask = changed(a, b)
        if share <= SHARE and name in kept and name in now:
            continue
        sheet = Image.new("RGB", (a.width + 2 * b.width + 20, max(a.height, b.height)), "gray")
        red = Image.composite(Image.new("RGB", b.size, "red"), Image.blend(b, Image.new("RGB", b.size, "white"), 0.6), mask)
        for x, image in ((0, a), (a.width + 10, b), (a.width + b.width + 20, red)):
            sheet.paste(image, (x, 0))
        folder.mkdir(exist_ok=True)
        sheet.save(folder / f"{name}.png")
        out.append((name, share))
    return out


def test_books_look_the_same():
    now = draw(TMP / "visual")
    wrong = compare(now)
    assert not wrong, f"cambian {[f'{n} {share:.2%}' for n, share in wrong]}: míralas en {SEEN} y, si es a propósito, --aceptar"
    # y la comparación ve un cambio pequeño: una línea que baja un píxel
    name, page = "clasico-pdf-3", now["clasico-pdf-3"]
    moved = page.copy()
    moved.paste(page.crop((0, 100, page.width, 200)), (0, 101))
    assert [n for n, _ in compare({**now, name: moved}, TMP / "visual-cambio")] == [name]
    assert (TMP / "visual-cambio" / f"{name}.png").is_file()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="lnepub-visual-") as temp:
        pages = draw(Path(temp))
        if "--aceptar" in sys.argv:
            shutil.rmtree(KEPT, ignore_errors=True)
            KEPT.mkdir(parents=True)
            for page_name, image in pages.items():
                image.quantize(64).save(KEPT / f"{page_name}.png", optimize=True)
            print(f"{len(pages)} páginas guardadas en {KEPT}")
        for page_name, part in compare(pages):
            print(f"{page_name}: {part:.2%} · {SEEN / page_name}.png")
