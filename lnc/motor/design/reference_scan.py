"""Un escaneo pasado a un PDF de texto limpio, para medirlo como a cualquier otro: cada hoja enderezada, sus palabras (las lee
el OCR) escritas en su sitio con la letra más parecida del equipo, y lo que no es letra, en imágenes."""
from collections import Counter
import io
import re
from statistics import median

import pymupdf
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps, ImageStat

from lnc.motor.convert.pdf_headings import CHAPTER_LABEL

from .reference import stage
from .reference_fonts import EM, like_drawing

SCALE = 72 / 200  # puntos por píxel: las hojas se leen a 200 ppp
REAL = 1200    # puntos: una hoja más alta no es papel, sino una foto a un punto por píxel, y se toma por una A4
PAGES = 20     # hojas que se leen (~2 s de OCR por hoja)…
LATE = 40      # …y hasta cuántas se sigue si el primer capítulo empieza tarde, detrás de láminas y créditos
BODY = 10      # hojas de texto que se leen desde ese principio
LETTERS = 200  # menos letras que estas en todo el documento: no hay texto que medir
KINDS = 8      # aspectos distintos de línea a los que se les busca la letra
INK = 70       # de 255: lo que se aparta del papel algo que está impreso
CELL = 6       # píxeles de la rejilla en que se buscan los dibujos
FOLIO = re.compile(r"\W{0,3}\d{1,4}\W{0,3}")
HANGING = set("gjpqyQçÇ,;()[]{}|_/«»¿@$—–-\"'“”‘’·•*")  # no se apoyan en la línea


def is_scan(pages):
    """¿Estas hojas son fotos? Las que traen el texto del OCR invisible encima, también: esa letra no es la que se ve."""
    seen = hidden = 0
    for page in pages:
        for span in page.get_texttrace():
            seen += len(span["chars"])
            hidden += len(span["chars"]) * (span["type"] == 3)
        if seen > 20 * LETTERS:
            break
    return any(page.get_images() for page in pages) and (seen < LETTERS or hidden > .9 * seen)


def _straight(im):
    """La hoja sin la inclinación del escáner: derecha, las filas con letra y las vacías se distinguen más que torcida."""
    small = im.convert("L").resize((500, round(500 * im.height / im.width)))
    small = ImageChops.invert(small).point(lambda v: v if v > INK else 0)

    def contrast(angle):
        rows = small.rotate(angle, Image.Resampling.BILINEAR).resize((1, small.height), Image.Resampling.BOX)
        return ImageStat.Stat(rows).var[0]
    best = max((a / 4 for a in range(-12, 13)), key=contrast)
    best = max((best + a / 20 for a in range(-4, 5)), key=contrast)
    return im.rotate(best, Image.Resampling.BICUBIC, fillcolor=_paper(im)) if abs(best) > .04 else im


def _paper(im):
    return max(im.resize((200, 280)).quantize(16).convert("RGB").getcolors(256))[1]


def _ink(im, paper):
    """Lo impreso, en blanco sobre negro. Cuenta el color que más se aparta: en gris, un naranja casi no se distingue."""
    red, green, blue = ImageChops.difference(im, Image.new("RGB", im.size, paper)).split()
    return ImageChops.lighter(ImageChops.lighter(red, green), blue)


def _words(im):
    """[(línea, caja en píxeles, texto)] de una hoja."""
    from lnc.motor.convert.pdf_ocr import ocr_scan
    pix = pymupdf.Pixmap(pymupdf.csRGB, im.width, im.height, im.tobytes(), False)
    with ocr_scan(pix) as scan:
        points = scan[0].rect.width / im.width
        found = [((w[5], w[6]), [v / points for v in w[:4]], w[4]) for w in scan[0].get_text("words")]
    out = []
    for line, (x0, y0, x1, y1), text in sorted(found, key=lambda w: w[1][0] - w[1][2]):
        # un título de adorno puede salir leído dos veces, una encima de otra
        if not any((min(x1, b.x1) - max(x0, b.x0)) * (min(y1, b.y1) - max(y0, b.y0)) > .4 * (x1 - x0) * (y1 - y0) and b.x0 < x1 and b.x1 > x0
                   for other, b, _ in out if other != line):
            out.append((line, pymupdf.Rect(x0, y0, x1, y1), text))
    return sorted(out, key=lambda w: (w[0], w[1].x0))


class _Row:
    """Una línea leída: sus palabras con la caja de su tinta, su línea base y su color."""

    def __init__(self, page, words, ink, im):
        self.page, self.words, floors, colors = page, [], [], []
        for box, text in words:
            area = tuple(round(v) for v in (box.x0 - 2, box.y0 - 4, box.x1 + 2, box.y1 + 6))
            mask = ink.crop(area).point(lambda v: 255 * (v > INK))
            if found := mask.getbbox():
                x, y = area[:2]
                self.words.append((pymupdf.Rect(x + found[0], y + found[1], x + found[2], y + found[3]), text))
                if not HANGING & set(text):
                    floors.append(y + found[3])
                strong = .8 * ink.crop(area).getextrema()[1]  # el borde de cada letra se mezcla con el papel
                colors.append(ImageStat.Stat(im.crop(area), ink.crop(area).point(lambda v: 255 * (v >= strong))).median)
        self.text = " ".join(text for _, text in self.words)
        self.y = median(floors) if floors else median([box.y1 for box, _ in self.words]) if self.words else 0
        # la tinta de cada palabra, sin lo que baja de la línea: ahí va el subrayado
        self.inked = [ImageStat.Stat(ink.crop((round(box.x0) - 2, round(box.y0) - 3, round(box.x1) + 2, max(round(self.y), round(box.y0))))).sum[0]
                      for box, _ in self.words]
        self.heavy = [False] * len(self.words)  # las que van en negrita dentro de un texto que no lo es
        color = [median(c[n] for c in colors) for n in range(3)] if colors else [0, 0, 0]
        # la tinta negra de un escáner sale gris oscura
        self.color = (0, 0, 0) if max(color) < 110 and max(color) - min(color) < 28 else tuple(color)

    def size(self, drawn):
        """Tamaño, en píxeles, con el que sus palabras miden lo mismo en esa letra (la de _drawn)."""
        sizes = []
        for box, text in self.words:
            left, top, right, bottom = drawn.getbbox(text)
            if len(text) > 3:
                sizes += [box.width * EM / max(right - left, 1)] * len(text)
            elif text.isalnum():  # un número de página: su ancho son dos píxeles
                sizes.append(box.height * EM / max(bottom - top, 1))
        return median(sizes) if sizes else 0


def _drawn(font):
    """Una letra de pymupdf abierta para medir la tinta de sus palabras."""
    return ImageFont.truetype(io.BytesIO(font.buffer), EM)


def _groups(rows, drawn):
    """Las líneas por aspecto, de más a menos letras: parecido tamaño y color."""
    groups = []
    for row in sorted(rows, key=lambda r: -len(r.text)):
        row.guess = row.size(drawn)
        for group in groups:
            first = group[0]
            if abs(row.guess / first.guess - 1) < .09 and sum(abs(a - b) for a, b in zip(row.color, first.color)) < 110:
                group.append(row)
                break
        else:
            if row.guess:
                groups.append([row])
    return sorted(groups, key=lambda g: -sum(len(r.text) for r in g))


def _find_heavy(group, normal, bold):
    """Marca las palabras en negrita de unas líneas: las que llevan más tinta de la que gastaría la cara normal, contando con que el
    escáner aclara u oscurece todas por igual."""
    def spent(drawn, text):
        box = drawn.getbbox(text, anchor="ls")
        canvas = Image.new("L", (max(box[2] - box[0], 1), max(-box[1], 1)))
        ImageDraw.Draw(canvas).text((-box[0], -box[1]), text, fill=255, font=drawn, anchor="ls")
        return ImageStat.Stat(canvas).sum[0]
    seen = []
    words = {text for row in group for _, text in row.words if sum(map(str.isalnum, text)) > 2}
    plain, dark = ({text: spent(drawn, text) for text in words} for drawn in (_drawn(normal), _drawn(bold)))
    for row in group:
        for n, (_, text) in enumerate(row.words):
            if plain.get(text) and dark[text] > 1.15 * plain[text]:
                seen.append((row, n, row.inked[n] / plain[text], (dark[text] / plain[text]) ** .5))
    if len(seen) < 20:
        return
    usual = median(ink for *_, ink, _ in seen)
    spread = median(abs(ink / usual - 1) for *_, ink, _ in seen)
    marks = {}
    for row, n, ink, limit in seen:
        marks.setdefault(row, {})[n] = ink / usual > max(limit, 1 + 5 * spread)
    for row, sure in marks.items():
        for n in range(len(row.words)):  # las cortas, como las de al lado
            before, after = [k for k in sure if k <= n], [k for k in sure if k >= n]
            row.heavy[n] = all(sure[k] for k in (before[-1:] + after[:1]))


def _face_of(group, sheets, main=""):
    """(familia, negrita, cursiva) de unas líneas, por la forma de sus palabras largas. main: la familia del texto; sin ella, es
    la que se busca."""
    pool = [(row.page, box, text) for row in group for box, text in row.words if len(text) > 2 and text[0].isalnum()]
    pool.sort(key=lambda w: -len(w[2]))
    picked = list({w[2]: w for w in pool[:300:max(1, min(len(pool), 300) // 12)]}.values())
    if len(picked) < 4:  # un título dice siempre «Capítulo»: varias veces la misma, por si una se leyó a medias
        picked = pool[:6]
    found = like_drawing(sheets, [(page, box + (-3, -3, 3, 3), text) for page, box, text in picked], 1, not main, main.casefold())
    return found and found[:3]


def _drawings(ink, rows):
    """Cajas, en píxeles, de lo impreso que no es letra leída."""
    rest = ink.point(lambda v: 255 * (v > INK))
    pen = ImageDraw.Draw(rest)
    for row in rows:
        for box, _ in row.words:
            pen.rectangle((box.x0 - 5, box.y0 - 5, box.x1 + 5, box.y1 + 5), fill=0)
    pen.rectangle((0, 0, *rest.size), outline=0, width=2 * CELL)  # la sombra del borde de la hoja
    grid = rest.resize((rest.width // CELL, rest.height // CELL), Image.Resampling.BOX).filter(ImageFilter.MaxFilter(3))
    data, wide = grid.load(), grid.width
    cells, boxes = {(x, y) for y in range(grid.height) for x in range(wide) if data[x, y] > 40}, []
    while cells:
        edge = [cells.pop()]
        x0, y0, x1, y1 = *edge[0], *edge[0]
        while edge:
            x, y = edge.pop()
            x0, y0, x1, y1 = min(x0, x), min(y0, y), max(x1, x), max(y1, y)
            near = {(x + a, y + b) for a in (-1, 0, 1) for b in (-1, 0, 1)} & cells
            cells -= near
            edge += near
        if max(x1 - x0, y1 - y0) > 4:  # algo menor es una mancha
            boxes.append((x0 * CELL, y0 * CELL, (x1 + 1) * CELL, (y1 + 1) * CELL))
    return boxes


def _strokes(ink, box):
    """Las rayas de un dibujo que solo es eso: una o dos, tumbadas. En imagen, cada hoja del escáner trae la suya algo distinta y
    no se vería que es siempre la misma."""
    piece = ink.crop(box).point(lambda v: 255 * (v > INK))
    found = piece.getbbox()
    if not found or found[2] - found[0] < 10 * (found[3] - found[1]) or found[3] - found[1] > 4 * CELL:
        return []
    x0, x1 = box[0] + found[0], box[0] + found[2]
    filled = piece.crop((found[0], 0, found[2], piece.height)).resize((1, piece.height), Image.Resampling.BOX).tobytes()
    out = []
    for y, share in enumerate(filled, box[1]):
        if share < 128:
            continue
        if out and out[-1][3] == y:
            out[-1][3] = y + 1
        else:
            out.append([x0, y, x1, y + 1])
    return out


def _rows(number, im, ink):
    """Las líneas de una hoja. Las que el OCR se salta, casi siempre títulos con letra de adorno, se leen recortadas."""
    def lines(words):
        found = {}
        for line, box, text in words:
            found.setdefault(line, []).append((box, text))
        rows = [_Row(number, words, ink, im) for words in found.values()]
        # un dibujo leído como letra da sobre todo signos
        return [row for row in rows if FOLIO.fullmatch(row.text) or sum(map(str.isalnum, row.text)) * 2 > len("".join(row.text.split()))]
    rows, strips = lines(_words(im)), []
    for x0, y0, x1, y1 in sorted(_drawings(ink, rows)):
        if not 3 * CELL < y1 - y0 < .1 * im.height:
            continue
        for strip in strips:
            if min(y1, strip[3]) - max(y0, strip[1]) > .6 * min(y1 - y0, strip[3] - strip[1]) and x0 - strip[2] < y1 - y0:
                strip[:] = min(x0, strip[0]), min(y0, strip[1]), max(x1, strip[2]), max(y1, strip[3])
                break
        else:
            strips.append([x0, y0, x1, y1])
    read = [box for row in rows for box, _ in row.words]
    for x0, y0, x1, y1 in strips:
        if x1 - x0 < 2 * (y1 - y0) or any(box.intersects((x0, y0, x1, y1)) for box in read):
            continue
        piece = ImageOps.expand(ImageOps.invert(ink.crop((x0, y0, x1, y1))), border=40, fill=255).convert("RGB")
        words = [(line, box + (x0 - 40, y0 - 40, x0 - 40, y0 - 40), text) for line, box, text in _words(piece)]
        # en una letra que solo tiene mayúsculas, el OCR no las distingue
        words = [(line, box, text.upper()) for line, box, text in words] if not any(c.isupper() for *_, t in words for c in t) else words
        rows += [row for row in lines(words) if sum(map(str.isalpha, row.text)) > 4 and
                 row.words[-1][0].x1 - row.words[0][0].x0 > .7 * (x1 - x0)]
    return rows


def _draw(page, im, ink, paper, rows, known):
    """Copia los dibujos de una hoja. known: [(caja, muestra, imagen o color)] de las anteriores: uno que se repite en su sitio
    es siempre el mismo, aunque el escáner lo mueva o lo manche un poco."""
    clean = ImageChops.add(im, Image.new("RGB", im.size, tuple(255 - c for c in paper)))  # el papel, blanco
    pen = ImageDraw.Draw(clean)
    for row in rows:
        for box, _ in row.words:
            pen.rectangle((box.x0 - 4, box.y0 - 4, box.x1 + 4, box.y1 + 4), fill="white")
    lines = [(min(b.x0 for b, _ in row.words), min(b.y0 for b, _ in row.words), max(b.x1 for b, _ in row.words), max(b.y1 for b, _ in row.words))
             for row in rows]
    for box in _drawings(ink, rows):
        middle, tall = (box[1] + box[3]) / 2, box[3] - box[1]
        if any(y0 < middle < y1 and x0 - tall < box[2] and box[0] < x1 + tall and tall < 1.5 * (y1 - y0) and box[2] - box[0] < 2 * tall
               for x0, y0, x1, y1 in lines):
            continue  # una letra que el OCR no contó en su palabra
        for part in (strokes := _strokes(ink, box)) or [box]:
            piece = clean.crop(part)
            look = piece.resize((1, 1) if strokes else (24, 24), Image.Resampling.BOX)
            twin = next((k for k in known if k[1].size == look.size and all(abs(a - b) < 9 for a, b in zip(k[0], part))
                         and max(ImageStat.Stat(ImageChops.difference(k[1], look)).mean) < 24), None)
            if not twin:
                data = io.BytesIO()
                piece.save(data, "PNG")
                twin = part, look, [c / 255 for c in ImageStat.Stat(piece).median] if strokes else data.getvalue()
                known.append(twin)
            rect = pymupdf.Rect(twin[0]) * SCALE
            if strokes:
                page.draw_rect(rect, color=None, fill=twin[2], width=0)
            else:
                page.insert_image(rect, stream=twin[2])


def as_text(doc, target, progress=None):
    """Guarda en target las primeras hojas del escaneo, rehechas con texto. False si el OCR no saca nada de ellas."""
    from lnc.motor.convert.pdf_ocr import has_ocr_data
    from lnc.motor.typeset.tight import faces_of, pick
    if not has_ocr_data():
        return False
    known, rows, start = [], [], None
    reading, matching = stage(progress, 0, 60), stage(progress, 60, 100)
    tall = max(max(page.rect.br) for page in doc.pages(0, min(len(doc), PAGES)))
    zoom = (1 if tall <= REAL else 842 / tall) / SCALE
    with pymupdf.open() as sheets, pymupdf.open() as out:
        for page in doc.pages(0, min(len(doc), LATE)):
            if page.number >= PAGES and start is not None and page.number >= start + BODY:
                break
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False, colorspace=pymupdf.csRGB)
            im = _straight(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
            paper = _paper(im)
            ink = _ink(im, paper)
            read = _rows(page.number, im, ink)
            data = io.BytesIO()
            im.save(data, "JPEG", quality=92)
            sheet = sheets.new_page(width=im.width, height=im.height)  # un punto por píxel
            sheet.insert_image(sheet.rect, stream=data.getvalue())
            new = out.new_page(width=page.rect.width * zoom * SCALE, height=page.rect.height * zoom * SCALE)
            _draw(new, im, ink, paper, read, known)
            rows += read
            if start is None and sum(CHAPTER_LABEL.match(row.text) is not None for row in read) == 1:  # con varios, es el índice
                start = page.number
            if reading:  # sin principio a la vista puede llegar a LATE; al encontrarlo, el total baja y la barra solo avanza
                reading(page.number + 1, min(len(doc), LATE if start is None else max(PAGES, start + BODY)))
        if sum(len(row.text) for row in rows) < LETTERS:
            return False
        groups = _groups(rows, _drawn(pymupdf.Font("tiro")))
        body = _face_of(groups[0], sheets) or ("Times New Roman", False, False)
        for n, group in enumerate(groups):
            if matching and n <= KINDS:  # buscar la letra de cada grupo tarda casi como leer las hojas
                matching(n + 1, min(len(groups), KINDS + 1) + 1)
            # de los grupos pequeños del final, casi todos restos mal leídos, no se busca la letra
            face = body if not n or n > KINDS else _face_of(group, sheets, body[0]) or body
            family, bold, italic = face
            faces = faces_of(family)
            face, thick = pick(faces, bold, italic), faces.get((1, int(italic)))
            if thick and thick is not face:
                _find_heavy(group, face.font, thick.font)
                # una línea entera en negrita es un título, y puede medir algo más que el texto
                titles = [row for row in group if all(row.heavy)]
                group = [row for row in group if not all(row.heavy)]
                if titles:
                    _write(out, titles, thick.font)
            if group:
                _write(out, group, face.font if face else pymupdf.Font("tiro"), thick and thick.font)  # sin Times New Roman en el equipo
        out.save(target)
    return True


def _write(out, group, font, thick=None):
    """Las palabras de un grupo de líneas, en su sitio de la hoja, con una letra. thick: la de las que van en negrita."""
    drawn = _drawn(font)
    heavy = thick and _drawn(thick)
    size = median([size for row in group for size in [row.size(drawn)] * len(row.text)]) * SCALE
    if abs(round(size * 2) / 2 / size - 1) < .03:
        size = round(size * 2) / 2
    color = tuple(median(row.color[n] for row in group) / 255 for n in range(3))
    for number in {row.page for row in group}:
        writer = pymupdf.TextWriter(out[number].rect)
        for row in group:
            for (box, text), bold in zip(row.words, row.heavy) if row.page == number else ():
                bold = bold and thick
                left = (heavy if bold else drawn).getbbox(text)[0]
                writer.append((box.x0 * SCALE - left / EM * size, row.y * SCALE), text, thick if bold else font, size)
        writer.write_text(out[number], color=color)
