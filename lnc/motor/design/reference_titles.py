"""Los títulos que el análisis dejó como texto en un modelo. Allí manda no romper el libro; aquí solo se aprende su estilo, y
«Capítulo 1» con su nombre debajo es un título aunque sea poco mayor que el texto."""
import re
from collections import Counter, defaultdict

PAGES = 6  # páginas de texto con las que se sabe su letra


def _look(line):
    return tuple(line.props.get(key) for key in ("size", "family", "bold"))


def _body_look(blocks, lines_of):
    full, looks = Counter(), Counter()
    for block in blocks:
        full[block.page - 1] += len(block.html) * (block.kind == "p")
    for page, _ in full.most_common(PAGES):
        for line in lines_of(page):
            looks[_look(line)] += len(line.text)
    return looks.most_common(1)[0][0] if looks else None


def _lines(block, lines_of):
    x0, y0, x1, y1 = block.rect
    return [ln for ln in lines_of(block.page - 1) if y0 - 1 <= (ln.rect.y0 + ln.rect.y1) / 2 <= y1 + 1
            and ln.rect.x0 < x1 and ln.rect.x1 > x0]


def promote_titles(book, lines_of):
    """Convierte en título las etiquetas de capítulo, si el libro no tiene ninguno, y les une su nombre. lines_of: página -> sus líneas."""
    from lnc.motor.convert.markup import _plain
    from lnc.motor.convert.pdf_headings import CHAPTER_LABEL, starts_numbered_chapter

    def label(block):
        text = _plain(block).strip().rstrip(":.")
        return bool(CHAPTER_LABEL.fullmatch(text) or CHAPTER_LABEL.fullmatch("".join(text.split())))  # «CAP ÍT U LO 1», muy separado

    blocks, body = book.blocks, _body_look(book.blocks, lines_of)
    titles = {id(blocks[i]) for i in book.candidates}
    if not titles:
        pages = defaultdict(list)
        for block in blocks:
            if block.kind == "p" and block.rect and (label(block) or len(block.html) < 120 and starts_numbered_chapter(_plain(block))):
                pages[block.page].append(block)
        for found in pages.values():
            if len(found) < 3:  # una página llena de ellas es el índice
                found[0].kind = "heading"
                titles.add(id(found[0]))
    for block in blocks:
        # en un libro corto, «Capítulo 1» siempre a la misma altura parece una cabecera y el título se queda en su nombre
        if id(block) in titles and block.rect and not label(block) and not starts_numbered_chapter(_plain(block)):
            x0, y0, x1, y1 = block.rect
            for line in lines_of(block.page - 1):
                text = line.text.strip().rstrip(":.")
                if (0 <= y0 - line.rect.y1 + .3 * line.props["size"] < 1.5 * line.props["size"] and starts_numbered_chapter(text)
                        and CHAPTER_LABEL.fullmatch(text)):
                    block.html = f"{text}: {_plain(block)}"
                    block.rect = min(x0, line.rect.x0), line.rect.y0, max(x1, line.rect.x1), y1
    kept = []
    for block in blocks:
        above = kept[-1] if kept else None
        if (above and id(above) in titles and above.rect and label(above) and block.kind == "p" and block.rect and block.page == above.page
                and len(block.html) < 200 and body and (rows := _lines(block, lines_of))
                and _look(rows[0]) != body and block.rect[1] - above.rect[3] < 2 * rows[0].props["size"]):
            text = _plain(above).strip().rstrip(":.")
            text = text if CHAPTER_LABEL.fullmatch(text) else re.sub(r"(?<=\D)(?=\d)", " ", "".join(text.split()), count=1)
            above.html = f"{text}: {_plain(block)}"
            above.rect = (min(above.rect[0], block.rect[0]), above.rect[1], max(above.rect[2], block.rect[2]), block.rect[3])
        else:
            kept.append(block)
    blocks[:] = kept
    book.candidates[:] = [i for i, block in enumerate(blocks) if id(block) in titles]
