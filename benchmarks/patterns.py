"""Páginas patrón de la maquetación. Un libro pequeño, guardado entero en el patrón, se vuelve a maquetar y se compara con lo que
salió el día que una persona lo revisó: primero el texto, después el sitio de cada línea y al final los píxeles.

    python -m benchmarks.patterns <nombre>     crea corpus/patterns/<nombre>/ con el motor de este árbol

Nunca se sobrescribe un patrón: si la maquetación cambia a propósito, se crea otro con otro nombre, se miran sus páginas y se
cambia CURRENT a mano."""
import base64
import io
import json
import random
import sys
import tempfile
from pathlib import Path

import pymupdf
from PIL import Image, ImageChops, ImageFilter

FOLDER, CURRENT = Path(__file__).parent / "corpus" / "patterns", "2026-12-29"
OPTIONS = {"novela": dict(size="A5", footnote_mode="page"), "bolsillo": dict(size="Bunkobon", footnote_mode="chapter", mirror_margins=True),
           "grande": dict(size="A4", footnote_mode="end", running_headers=False)}
DPI, SHIFT, NOISE = 50, 0.6, 0.004  # puntos que puede moverse una línea; parte de píxeles que cambia el suavizado


def renderer():
    """Lo que decide los píxeles además de nuestro código."""
    from benchmarks.report import environment
    from lnc import ROOT
    env = environment(ROOT, {})
    return {"pymupdf": env["versions"]["pymupdf"], "fonts": env["fonts"]}


def sample():
    """El libro del patrón, como datos: [(clase, texto o imagen en base64)]."""
    from benchmarks.generators import books
    book, rows = books.book(random.Random("patrón"), chapters=2, paragraphs=9)
    blocks = [[b.kind, base64.b64encode(b.image).decode() if b.kind == "image" else b.html] for b in book.blocks]
    blocks.append(["p", "<table><tr><th>Rasgo</th><th>Valor</th></tr><tr><td>Fuerza</td><td>12</td></tr><tr><td>Maná</td><td>340</td></tr></table>"])
    return {"blocks": blocks, "rows": [list(r) for r in rows]}


def compose(data, options, out):
    """Maqueta el libro del patrón y devuelve su PDF abierto."""
    from lnc.motor import convert
    blocks = [convert.Block(kind, 1, "" if kind == "image" else text, image=base64.b64decode(text) if kind == "image" else b"")
              for kind, text in data["blocks"]]
    rows = [tuple(r) for r in data["rows"]]
    convert.write_pdf(convert.Book("Patrón", "Nadie", b"", blocks, [k for k, _ in rows]), rows, out, **options)
    return pymupdf.open("pdf", Path(out).read_bytes())


def lines(page):
    """[[texto, x0, y0, x1]] de una página, y las cajas de sus imágenes."""
    found = [["".join(s["text"] for s in line["spans"]).strip(), *(round(v, 1) for v in line["bbox"][:3])]
             for block in page.get_text("dict")["blocks"] for line in block.get("lines", [])]
    return ([row for row in found if row[0]],
            [[round(v, 1) for v in info["bbox"]] for info in page.get_image_info()])


def picture(page):
    pix = page.get_pixmap(dpi=DPI, colorspace=pymupdf.csGRAY, alpha=False)
    return Image.frombytes("L", (pix.width, pix.height), pix.samples)


def changed(before, after):
    """Parte de los píxeles que cambian de verdad: el suavizado de una letra no cuenta."""
    if before.size != after.size:
        return 1.0
    soft = ImageFilter.GaussianBlur(1)
    difference = ImageChops.difference(before.filter(soft), after.filter(soft)).point(lambda v: 255 if v > 40 else 0)
    return difference.histogram()[255] / (before.width * before.height)


def beside(before, after):
    """PNG con el patrón, lo de ahora y la diferencia."""
    wide = Image.new("L", (before.width * 3, max(before.height, after.height)), 255)
    for n, image in enumerate((before, after, ImageChops.invert(ImageChops.difference(before, after.resize(before.size))))):
        wide.paste(image, (n * before.width, 0))
    out = io.BytesIO()
    wide.save(out, "PNG")
    return out.getvalue()


def create(name):
    place = FOLDER / name
    if place.exists():
        sys.exit(f"Ya hay un patrón «{name}». Dale otro nombre: un patrón revisado no se pisa.")
    place.mkdir(parents=True)
    data = {"renderer": renderer(), "book": sample(), "pages": {}}
    with tempfile.TemporaryDirectory(prefix="lnepub-") as temp:
        for kind, options in OPTIONS.items():
            with compose(data["book"], options, Path(temp) / "p.pdf") as pdf:
                data["pages"][kind] = [lines(p) for p in pdf]
                for n, page in enumerate(pdf):
                    picture(page).save(place / f"{kind}-{n + 1}.png", optimize=True)
    (place / "patron.json").write_text(json.dumps(data, ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"Patrón en {place}. Mira sus páginas y pon CURRENT = «{name}».")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    create(sys.argv[1])
