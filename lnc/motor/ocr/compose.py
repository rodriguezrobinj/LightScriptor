"""Una hoja leída, escrita como la página de un PDF con texto: así el conversor la trata como a cualquier otra y saca de ella capítulos,
párrafos e ilustraciones."""
import re

import pymupdf

from lnc.motor.convert.fonts import FONT_DIR

from .layout import PICTURE, TEXT, TITLE

BODY, HEADING = 10, 16  # tamaño de la letra: lo único que el conversor mira para separar títulos y texto
CJK_RUN = re.compile("([　-ヿ㐀-鿿\uf900-\ufaff＀-￯가-힣]+)")
_FONTS = {}


def _font(cjk):
    if cjk not in _FONTS:
        _FONTS[cjk] = pymupdf.Font("cjk") if cjk else pymupdf.Font(fontfile=str(FONT_DIR / "liberation-400-normal.ttf"))
    return _FONTS[cjk]


def _write(page, text, box, size):
    """Escribe text en box con letras de ese tamaño, estrechadas o ensanchadas hasta ocupar su ancho."""
    runs = [(run, bool(n % 2)) for n, run in enumerate(CJK_RUN.split(text)) if run]
    natural = sum(_font(cjk).text_length(run, size) for run, cjk in runs)
    if not natural or box[2] - box[0] < 1:
        return
    writer = pymupdf.TextWriter(page.rect)
    at = pymupdf.Point(box[0], box[3] - .22 * (box[3] - box[1]))
    start = at
    for run, cjk in runs:
        _, at = writer.append(at, run, font=_font(cjk), fontsize=size)
    writer.write_text(page, morph=(start, pymupdf.Matrix((box[2] - box[0]) / natural, 1)))


def page_pdf(page, read):
    """El PDF de una sola página, del tamaño de page (la original), con lo que dice read. La escritura vertical queda en renglones: la
    hoja girada, con su primera columna arriba."""
    width, height = page.rect.width, page.rect.height

    def place(box):
        if not read["vertical"]:
            return box
        x0, y0, x1, y1 = box
        return [y0 * width / height, (width - x1) * height / width, y1 * width / height, (width - x0) * height / width]
    with pymupdf.open() as out:
        new = out.new_page(width=width, height=height)
        for region in read["regions"]:
            if region["kind"] == PICTURE:
                clip = pymupdf.Rect(region["box"]) & page.rect
                if not clip.is_empty and min(clip.width, clip.height) > 2:
                    turned = pymupdf.Rect(place(region["box"])) if read["vertical"] else clip
                    # rect sin deformar: insert_image centra la imagen en el hueco girado
                    new.insert_image(turned, stream=page.get_pixmap(clip=clip, dpi=200, alpha=False).tobytes("jpeg", jpg_quality=88))
            elif region["kind"] in (TEXT, TITLE):
                for line in region["lines"]:
                    if line["text"].strip():
                        _write(new, line["text"].strip(), place(line["box"]), HEADING if region["kind"] == TITLE else BODY)
        return out.tobytes(garbage=3, deflate=True)
