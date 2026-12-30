"""Libros en memoria con de todo, para exportar, guardar y volver a leer."""
import io

from PIL import Image, ImageDraw

from benchmarks.generators.text import Prose


def picture(rng, size=(320, 420), mode="RGB", fmt="PNG", **options):
    """Una ilustración sencilla y distinta cada vez: formas sobre un degradado."""
    image = Image.new("RGB", size, tuple(rng.randrange(120, 256) for _ in range(3)))
    draw = ImageDraw.Draw(image)
    for _ in range(12):
        x, y = rng.randrange(size[0]), rng.randrange(size[1])
        w, h = rng.randrange(10, max(11, size[0] // 2)), rng.randrange(10, max(11, size[1] // 2))
        color = tuple(rng.randrange(256) for _ in range(3))
        (draw.ellipse if rng.random() < 0.5 else draw.rectangle)((x, y, x + w, y + h), fill=color)
    out = io.BytesIO()
    image.convert(mode).save(out, fmt, **options)
    return out.getvalue()


def book(rng, chapters=3, paragraphs=6, pictures=1, title="El faro de sal", marks=True):
    """(Book, [(bloque, título)]) con cursivas, notas, separadores, enlaces e ilustraciones."""
    from lnc.motor import convert
    prose, blocks, rows = Prose(rng), [], []
    for c in range(chapters):
        name = f"Capítulo {c + 1}: {prose.title()}"
        rows.append((len(blocks), name))
        blocks.append(convert.Block("heading", c + 1, convert._inline(name)))
        for n, text in enumerate(prose.story(paragraphs)):
            words = text.split(" ")
            if marks and n % 3 == 1 and len(words) > 4:
                words[2] = f"<i>{words[2]}</i>"
                text = " ".join(words)
            if marks and n == 2:
                text += f"[Nota: Aclaración {c + 1} del traductor.]"
            blocks.append(convert.Block("p", c + 1, convert._inline(text)))
            if n == 3:
                blocks.append(convert.Block("break", c + 1))
        for _ in range(pictures):
            blocks.append(convert.Block("image", c + 1, image=picture(rng, fmt="JPEG")))
    return convert.Book(title, "Autora Inventada", picture(rng, (600, 900), fmt="JPEG"), blocks, [k for k, _ in rows]), rows
