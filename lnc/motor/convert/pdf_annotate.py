"""PDF anotado: las correcciones del libro sobre las páginas del PDF original, para enviarlas al grupo."""

import difflib
import os
import re

import pymupdf

from .markup import _plain
from .storage import partial_path


def _word_key(word):
    return re.sub(r"\W+", "", word).lower()


def word_edits(words, text):
    """words: [(página, Rect, palabra)] del PDF en orden; text: el párrafo de la hoja. Las palabras del PDF quitadas
    o cambiadas en la hoja, y cuántas de la hoja no están en el PDF. Una palabra partida con guion al final de
    línea (y minúscula después) cuenta entera; la puntuación y las mayúsculas no cuentan como cambio."""
    joined = []
    for page, rect, word in words:
        if joined and joined[-1][2].endswith("-") and joined[-1][2][:-1][-1:].isalpha() and word[:1].islower():
            last = joined.pop()
            joined.append((last[0], last[1] + [rect], last[2][:-1] + word))
        else:
            joined.append((page, [rect], word))
    joined = [(page, rects, key) for page, rects, word in joined if (key := _word_key(word))]
    sheet = [k for k in map(_word_key, text.split()) if k]
    changed, added = [], 0
    matcher = difflib.SequenceMatcher(None, [key for *_, key in joined], sheet, autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op in ("replace", "delete"):
            changed += [(page, rect) for page, rects, _ in joined[i1:i2] for rect in rects]
        if op in ("replace", "insert"):  # una palabra cambiada por otra no es añadida
            added += max(0, (j2 - j1) - (i2 - i1))
    return changed, added


def page_words(doc, lines, cache=None):
    """[(página desde 0, Rect, palabra)] del PDF que caen en estas líneas (Block.lines), en orden. Por el centro: la
    caja de la palabra de algunas fuentes abarca tres líneas (Oukoku 2, Cambria en Farming Life 1); por eso cada
    caja se recorta a su línea, que sale de la línea base."""
    cache = {} if cache is None else cache
    words = []
    for num in sorted({line[0] for line in lines}):
        rects = [pymupdf.Rect(line[1:5]) for line in lines if line[0] == num]
        if num not in cache:
            cache[num] = doc[num - 1].get_text("words")
        for w in cache[num]:
            centre = pymupdf.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2)
            if line := next((r for r in rects if r.contains(centre)), None):
                words.append((num - 1, pymupdf.Rect(w[0], max(w[1], line.y0), w[2], min(w[3], line.y1)), w[4]))
    return words


ANNOTATION_AUTHOR = "LightScriptor"
NOTE_COLOR = (0.84, 0.2, 0.42)  # el mismo rosa que marca lo cambiado en el panel «Original»


def annotate_pdf(book, pdf_path, out, progress=None):
    """Copia del PDF con un subrayado en las palabras que el libro cambió y una nota con el párrafo como quedó; un
    párrafo nuevo (sin líneas del PDF) va como nota tras el párrafo de antes. Devuelve cuántas notas puso."""
    notes, cache, last = 0, {}, None
    with pymupdf.open(pdf_path) as doc:
        blocks = [b for b in book.blocks if b.kind == "p"]
        for n, b in enumerate(blocks):
            if progress and n % 200 == 0:
                progress(n, len(blocks))
            text = " ".join(_plain(b).split())
            if not b.lines:
                if last and text:
                    page = doc[last[0] - 1]
                    spot = pymupdf.Point(min(last[3], page.rect.width - 20), last[4])
                    _note(page, spot, f"Añadido: {text}")
                    notes += 1
                continue
            last = b.lines[-1]
            changed, added = word_edits(page_words(doc, b.lines, cache), text)
            if not changed and not added:
                continue
            pages = {}  # la página viva mientras se anota: suelta, MuPDF desliga la anotación
            for num, rect in changed:
                mark = pages.setdefault(num, doc[num]).add_highlight_annot(rect)
                mark.set_colors(stroke=NOTE_COLOR)
                mark.set_info(title=ANNOTATION_AUTHOR)
                mark.update()
            first = b.lines[0]
            _note(pages.setdefault(first[0] - 1, doc[first[0] - 1]), pymupdf.Point(max(first[1] - 18, 2), first[2]),
                  f"Corregido: {text}" if text else "Párrafo eliminado")
            notes += 1
        doc.save(partial_path(out), garbage=3, deflate=True)  # a medio escribir, nunca un PDF roto con su nombre
    os.replace(partial_path(out), out)
    return notes


def _note(page, spot, text):
    note = page.add_text_annot(spot, text, icon="Comment")
    note.set_colors(stroke=NOTE_COLOR)
    note.set_info(title=ANNOTATION_AUTHOR)
    note.update()
