"""Reconocimiento y reconstrucción de títulos dibujados en el PDF."""

import collections
import contextlib
import difflib
import functools
import io
import itertools
import json
import logging
import os
from pathlib import Path
import re
import statistics
import sys
import threading
import unicodedata

import pymupdf
from PIL import Image, ImageChops, ImageOps

from lnc import ROOT

from .fonts import FONT_DIR
from . import pdf_scan
from .images import _rgb
from .language import _EN_COMPOUND_TOKEN
from .model import BookError
from .pdf_headings import CHAPTER_LABEL, KEYWORDS
from .pdf_pictures import _ReadingSpace
from .typography import LABEL_START, _label_accent


LOG = logging.getLogger("convert")
OCR_DIR = ROOT / "tessdata"  # modelo de español de Tesseract (tessdata_fast); en el .exe, junto a los módulos
OCR_SATURATION = 60  # de 255: por encima, letra de color; el gris de la sombra y el blanco del fondo quedan debajo
OCR_BORDER = 20  # píxeles de blanco alrededor: pegado al borde, Tesseract leía «El Btague» por «El Ataque»
OCR_SHADOW = 0.05  # gris oscuro por píxel de color: Mitsuha 4 a 6, 0,18 o más; Farming Life 2 y Oukoku, 0


def has_ocr_data():
    """Comprueba que existe spa.traineddata en OCR_DIR antes de invocar Tesseract (evita ruido en stderr)."""
    return (Path(OCR_DIR) / "spa.traineddata").is_file()


_STDERR_LOCK = threading.Lock()
_INVALID_WIN_HANDLES = {-1, -2, (1 << 64) - 1, (1 << 64) - 2, (1 << 32) - 1, (1 << 32) - 2}


def _can_silence_fd2():
    """Solo se redirige el descriptor 2 si corresponde a un sys.stderr real, abierto y con handle válido."""
    if sys.stderr is None:
        return False
    try:
        if sys.stderr.fileno() != 2:
            return False
    except (OSError, ValueError, AttributeError):
        return False
    if os.name == "nt":
        import msvcrt
        try:
            if msvcrt.get_osfhandle(2) in _INVALID_WIN_HANDLES:
                return False
        except OSError:
            return False
    return True


@contextlib.contextmanager
def _quiet_c_stderr():
    """Calla el stderr de C (descriptor 2) mientras dura el bloque; sin stderr real (el .exe sin consola), nada."""
    with _STDERR_LOCK:
        if not _can_silence_fd2():
            yield
            return
        try:
            saved = os.dup(2)
        except OSError:
            yield
            return
        try:
            with contextlib.suppress(OSError, ValueError, AttributeError):
                sys.stderr.flush()  # lo que Python ya escribió no se pierde
            with open(os.devnull, "wb") as null:
                os.dup2(null.fileno(), 2)
                try:
                    yield
                finally:
                    os.dup2(saved, 2)
        finally:
            os.close(saved)


@contextlib.contextmanager
def ocr_scan(pix, language="spa", tessdata=None):
    """PDF de una página con el texto que Tesseract lee en pix. Su segmentador escribe en el stderr de C avisos que no
    son errores («Image too small to scale!!», «Line cannot be recognized!!», 10 por muestra de 23 libros)."""
    with _quiet_c_stderr():
        data = pix.pdfocr_tobytes(language=language, tessdata=str(tessdata or OCR_DIR))
    with pymupdf.open("pdf", data) as scan:
        yield scan


def _ocr(page, clip):
    """Texto de una zona de la página con el Tesseract que trae MuPDF, o "" si no se puede leer."""
    if not has_ocr_data():
        return ""
    try:
        pix = _ReadingSpace(page).pixmap(clip, 300)
        # Mitsuha 4 a 6: letras doradas con sombra gris se leían «fircipreste», «Vegenerada». Con sombra, solo lo
        # de color, en negro sobre blanco. Sin sombra se lee tal cual: así, Farming Life 2 perdía espacios
        _, sat, value = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).convert("HSV").split()
        color = sat.point(lambda v: 255 if v > OCR_SATURATION else 0)
        shadow = ImageChops.multiply(ImageChops.invert(color), value.point(lambda v: 255 if v < 200 else 0))
        colored = color.histogram()[255]
        if colored > 0.01 * pix.width * pix.height and shadow.histogram()[255] > OCR_SHADOW * colored:
            mask = ImageOps.expand(ImageChops.invert(color), border=OCR_BORDER, fill=255)
            pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.Pixmap(pymupdf.csGRAY, mask.width, mask.height, mask.tobytes(),
                                                               False))  # en gris, el OCR de MuPDF no lee nada
        with ocr_scan(pix) as scan:
            return " ".join(scan[0].get_text().split())
    except Exception:  # sin modelo o sin OCR en este MuPDF: el título se queda sin leer, como antes
        return ""


def _title_words(pix):
    """Líneas de palabras que el OCR lee en el dibujo de un título: [(caja en píxeles, texto)] por línea. Solo
    las seguidas desde la izquierda: el muñeco de al lado (Witch 1) se leía «5», «EE»."""
    if not has_ocr_data():
        return []
    with ocr_scan(pix) as scan:
        scale = pix.width / scan[0].rect.width
        words = [(pymupdf.Rect(w[:4]) * scale, w[4]) for w in scan[0].get_text("words")]
    if not words:
        return []
    tall = sorted(box.height for box, _ in words)[len(words) // 2] * 0.6
    lines = []
    for box, text in sorted((w for w in words if w[0].height >= tall), key=lambda w: (w[0].y0, w[0].x0)):
        if lines and abs(box.y0 - lines[-1][-1][0].y0) < box.height / 2:
            lines[-1].append((box, text))
        else:
            lines.append([(box, text)])
    runs = []
    for line in lines:
        line.sort(key=lambda w: w[0].x0)
        run = line[:1]
        for box, text in line[1:]:
            if box.x0 - run[-1][0].x1 > 2 * box.height:  # tras un hueco grande, el dibujo
                break
            run.append((box, text))
        runs.append(run)
    # Las líneas que empiezan dentro del ancho de la de más a la izquierda (Witch 1, cap. 2: dos líneas)
    first = min(runs, key=lambda run: run[0][0].x0)
    return [run for run in runs if run[0][0].x0 < first[-1][0].x1]


TITLE_FONTS = ("arial.ttf", "arialbd.ttf")  # letra de palo, como los títulos dibujados; sin Arial, la del EPUB


@functools.lru_cache(maxsize=64)
def title_picture(image, title):
    """El dibujo de un título (Witch 1) con su texto: el original si dice title; si no (traducido o corregido),
    el mismo dibujo con el texto del OCR tapado con el fondo y title escrito en su sitio, la etiqueta
    («Capítulo 1») en negrita. Sin texto que leer, el dibujo tal cual."""
    from PIL import ImageDraw, ImageFont
    if not title.strip():
        return image
    try:
        pix = _rgb(pymupdf.Pixmap(image))
        lines = _title_words(pix)
    except Exception:
        return image
    loose = lambda text: re.sub(r"\W", "", text.lower())
    read = " ".join(text for line in lines for _, text in line)
    if not lines or difflib.SequenceMatcher(None, loose(read), loose(title)).ratio() >= 0.75:
        return image
    picture = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    area = pymupdf.Rect(lines[0][0][0])
    for line in lines:
        for box, _ in line:
            area |= box
    height = area.height / len(lines)
    inside = picture.crop(tuple(round(v) for v in area))
    ink = min(inside.getdata(), key=sum)  # el color de la letra: lo más oscuro
    ring = area + (-4, -4, 4, 4)
    edge = [picture.getpixel((round(x), round(y))) for x in range(int(ring.x0), int(ring.x1), 2)
            for y in (ring.y0, ring.y1) if 0 <= x < pix.width and 0 <= y < pix.height]
    paper = collections.Counter(edge).most_common(1)[0][0] if edge else (255, 255, 255)
    draw = ImageDraw.Draw(picture)
    draw.rectangle(tuple(round(v) for v in area + (-2, -2, 2, 2)), fill=paper)

    def font(bold, size):
        try:
            return ImageFont.truetype(TITLE_FONTS[bold], size)
        except OSError:
            return ImageFont.truetype(str(FONT_DIR / f"bitter-{700 if bold else 400}-normal.ttf"), size)

    # (palabra, negrita, espacios detrás): tras la etiqueta, dos, como en el dibujo
    label, _, name = title.partition(": ")
    if name and CHAPTER_LABEL.fullmatch(label):
        words = [(w, True, 1) for w in label.split()] + [(w, False, 1) for w in name.split()]
        words[len(label.split()) - 1] = (words[len(label.split()) - 1][0], True, 2)
    else:
        words = [(w, True, 1) for w in title.split()]

    def advance(word, size):
        text, bold, gap = word
        return draw.textlength(text + " " * gap, font=font(bold, size))

    size = round(height * 0.8)
    while True:  # en tantas líneas como el original como mucho; si no cabe, letra menor
        # las siguientes van bajo el nombre, como en el dibujo (Witch 1, cap. 2)
        indent = sum(advance(w, size) for w in words if w[1]) if not words[-1][1] else 0
        rows, row = [], []
        for word in words:
            if row and (indent if rows else 0) + sum(advance(w, size) for w in row) + advance(word, size) > area.width:
                rows.append(row)
                row = []
            row.append(word)
        rows.append(row)
        if len(rows) <= len(lines) or size <= 8:
            break
        size -= 2
    top = area.y0 + (area.height - len(rows) * height) / 2
    for n, row in enumerate(rows):
        x = area.x0 + (indent if n else 0)
        for word in row:
            draw.text((x, top + n * height + height / 2), word[0], fill=ink, font=font(word[1], size), anchor="lm")
            x += advance(word, size)
    out = io.BytesIO()
    picture.save(out, "PNG" if image[:4] == b"\x89PNG" else "JPEG", quality=92)
    return out.getvalue()


def _image_lines(page, rows, infos, body):
    """Dónde puede haber un título hecho imagen (Oukoku e Tsuzuku Michi 3 y 4: texto rojo pasado a imagen, en
    trozos de una franja sobre el texto, sin texto ni marcador): la línea de imágenes de alto de un renglón
    grande, ancha, centrada y por encima del texto; o a media página pegada al margen izquierdo del texto, como
    un párrafo más (Farming Life 2). No ilustraciones ni adornos, que van centrados. Devuelve (caja, corta): una
    palabra sola en la imagen (el «Epílogo» de Mitsuha 4, 5 y 6) no se distingue de un logo hasta leerla."""
    width = _ReadingSpace(page).rect.width
    text = [r for r in rows if abs(r.size - body) < 0.5]
    if not text:
        return []
    first = min(r.y for r in text)
    left = min(r.x0 for r in text)
    lines = []
    for b in sorted((pymupdf.Rect(i["bbox"]) for i in infos), key=lambda b: b.y0):
        # Mismo alto y misma altura: la misma línea. La barra de la cabecera de Oukoku 4 cruza el título y no es él
        if lines and abs(b.y0 - lines[-1].y0) < 0.2 * b.height and abs(b.y1 - lines[-1].y1) < 0.2 * b.height:
            lines[-1] |= b
        else:
            lines.append(pymupdf.Rect(b))
    found = []
    for b in lines:
        short = b.width < 3 * b.height
        centered = b.y1 < first and abs((b.x0 + b.x1) / 2 - width / 2) < 0.15 * width
        if (body <= b.height <= 3 * body and (centered or abs(b.x0 - left) < 0.5 * body)
                and (not short or b.y1 < first and b.width >= 2 * b.height)
                and not any(b.y0 - r.size < r.y < b.y1 + r.size for r in rows)):  # el texto no la pisa
            # Mitsuha 5: título de dos o tres líneas; Farming Life 2 deja un renglón vacío entre ellas
            last = next((line for line in reversed(found) if not line[1]), None)
            if last and not short and b.y0 - last[0].y1 < 1.1 * b.height:
                last[0] |= b
            else:
                found.append([b, short])
    return found


def _image_title(page, box):
    """Título leído por OCR en box, o "" si lo que hay no se lee como texto (un dibujo da «E =— 5»)."""
    text = _ocr(page, box + (-2, -2, 2, 2))
    letters = sum(c.isalpha() for c in text)
    if len(text) <= 120 and (KEYWORDS.match(text) or 3 <= letters >= 0.6 * len(text.replace(" ", ""))):
        return text
    return ""


CARD_DPI = 100  # la búsqueda de recuadros: a 50 se perdían las etiquetas pequeñas («CAPÍTULO 1»)
CARD_STEP = 24  # grises del mismo escalón: un recuadro liso (con el ruido del JPEG) es una racha de un solo escalón
# Sobre el texto sin tildes: el OCR lee «PROLOGÓ», «CAPÍTULO1»
CARD_LABEL = re.compile(
    r"(capitulo|chapter|prologo|prologue|epilogo|epilogue|interludio|interlude|parte|part)"
    rf"(?:\b|(?=\d+\b))(?:\s*({_EN_COMPOUND_TOKEN}|\d+[.,]\d+\b|\w+))?",
    re.I,
)


CARD_INK = 60  # de 255: lo que se aparta tanto del gris del recuadro es letra; el ruido del JPEG, no
CARD_MANY = re.compile(r"capitulo|chapter|prologo|prologue|epilogo|epilogue|interludio|interlude|tulo \d", re.I)
CARD_WORDS = {"final", "extra", "especial"}  # en lugar del número: «CAPÍTULO FINAL»


def _card_boxes(page, preview_cache=None):
    """Recuadros lisos de una ilustración, de alto de una etiqueta, con letra dentro: [(caja en puntos, gris)] de
    arriba abajo. Las rachas de un mismo gris se buscan con una expresión regular sobre los bytes (rápido), con los
    escalones de gris dos veces, desplazados medio escalón: un gris en el borde de uno partía el recuadro."""
    space = _ReadingSpace(page)
    pix = space.pixmap(space.rect, CARD_DPI, colorspace=pymupdf.csGRAY)
    w, h = pix.width, pix.height
    # Mismo espacio de lectura (_ReadingSpace) que borderless_card_title para reutilizar la vista previa también con giro.
    if preview_cache is not None:
        preview_cache["card_preview"] = page.number, Image.frombytes("L", (w, h), pix.samples)
    run = re.compile(rb"(.)\1{%d,}" % int(0.08 * w), re.S)
    near = max(2, round(0.005 * w))
    found = []
    for shift in (0, CARD_STEP // 2):
        steps = pix.samples.translate(bytes((v + shift) // CARD_STEP for v in range(256)))
        lines = {y: [(m.start() - y * w, m.end() - y * w, m[1][0]) for m in run.finditer(steps, y * w, (y + 1) * w)]
                 for y in range(h)}
        boxes = []  # [x0, x1, y0, y1, escalón]
        alive = []  # los que aún pueden crecer: una ilustración con ruido abre miles, y se miraban todos en cada racha
        for y, runs in lines.items():
            alive = [b for b in alive if y - b[3] <= 0.03 * h]
            for s, e, step in runs:
                if s == 0 or e == w or e - s > 0.6 * w:  # el fondo liso de toda la página no es una etiqueta
                    continue
                box = next((b for b in alive if b[4] == step and abs(b[0] - s) <= near and abs(b[1] - e) <= near), None)
                if box:  # la fila más ancha da el borde: el ruido del JPEG acorta alguna racha
                    box[0], box[1], box[3] = min(box[0], s), max(box[1], e), y
                else:
                    boxes.append([s, e, y, y, step])
                    alive.append(boxes[-1])
        for x0, x1, y0, y1, step in boxes:
            # Hacia arriba y abajo, sus filas de letra: con los dos bordes del gris del recuadro y sin racha propia
            # (la de otra etiqueta pegada). La tilde de la Ñ corta la única fila lisa sobre «COMPAÑEROS DE»
            def grows(y):
                return (0 <= y < h and steps[y * w + x0] == step == steps[y * w + x1 - 1]
                        and not any(abs(s - x0) <= near for s, _, _ in lines[y]))
            while grows(y0 - 1):
                y0 -= 1
            while grows(y1 + 1):
                y1 += 1
            if not 0.012 * h <= y1 - y0 <= 0.08 * h:
                continue
            inside = b"".join(steps[y * w + x0:y * w + x1] for y in range(y0, y1 + 1))
            rect = pymupdf.Rect(x0, y0, x1, y1 + 1) * (72 / CARD_DPI)
            if (0.05 < 1 - inside.count(step) / len(inside) < 0.6  # con letra, pero no un dibujo
                    and not any(abs(rect & other) > 0.5 * min(abs(rect), abs(other)) for other, _ in found)):
                found.append((rect, step * CARD_STEP - shift + CARD_STEP // 2))
    return sorted(found, key=lambda box: (box[0].y0, box[0].x0))


def _card_texts(page, boxes):
    """Texto de cada recuadro, con un solo OCR: cada uno en negro sobre blanco, uno debajo de otro. [(caja, gris,
    texto)]"""
    if not boxes or not has_ocr_data():
        return []
    crops = []
    space = _ReadingSpace(page)
    for box, paper in boxes:
        pix = space.pixmap(box, 300, colorspace=pymupdf.csGRAY)
        crop = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        letters = crop.point(lambda v: 0 if abs(v - paper) > CARD_INK else 255)  # letra negra sobre blanco
        crops.append(ImageOps.expand(letters, border=OCR_BORDER, fill=255))
    sheet = Image.new("L", (max(c.width for c in crops), sum(c.height for c in crops)), 255)
    tops = []
    for crop in crops:
        tops.append(sum(c.height for c in crops[:len(tops)]))
        sheet.paste(crop, (0, tops[-1]))
    rgb = sheet.convert("RGB")
    pix = pymupdf.Pixmap(pymupdf.csRGB, rgb.width, rgb.height, rgb.tobytes(), False)  # en gris, MuPDF no lee nada
    texts = [[] for _ in crops]
    with ocr_scan(pix) as scan:
        if scan[0].rect.width <= 0:
            return []
        scale = pix.width / scan[0].rect.width
        for word in scan[0].get_text("words", sort=True):
            middle = (word[1] + word[3]) / 2 * scale
            texts[max((k for k, top in enumerate(tops) if top <= middle), default=0)].append(word[4])
    return [(box, paper, " ".join(words)) for (box, paper), words in zip(boxes, texts)]


def _parse_card_labels(labels, page_width):
    """Analiza [(caja, gris o None, texto)] leídos por OCR de una portadilla y devuelve «Capítulo N: Nombre»,
    o "" si no hay etiqueta de capítulo o si parece un índice ilustrado con varios capítulos."""
    from .language import EN_NUMBER_WORDS, LABEL_FIX, NUMBER_WORDS, _fold, _roman, numbered
    # Un índice ilustrado nombra varios capítulos (Easygoing 1, Megami 1: «CHAPTER 3», «Epílogo», «…tulo 7»)
    bare = lambda text: "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))
    if len(CARD_MANY.findall(bare(" ".join(text for *_, text in labels)))) > 1:
        return ""
    phrases = 0
    for k, (box, paper, text) in enumerate(labels):
        text = re.sub(r"^\W+", "", unicodedata.normalize("NFC", text))
        m = CARD_LABEL.match(bare(text))
        if not m:
            phrases += paper is not None and len(re.findall(r"[^\W\d_]{2,}", text)) >= 3
            continue
        number = m[2] or ""
        en_num = re.sub(r"[\s-]+", "-", bare(number).lower())
        # «CAPÍTULO DOS», «CHAPTER THREE», «CAPÍTULO FINAL»; en «PRÓLOGO LA LLEGADA» lo de detrás ya es el nombre
        if not (re.fullmatch(r"\d+(?:[.,]\d+)?", number) or _fold(number) in NUMBER_WORDS or en_num in EN_NUMBER_WORDS
                or _roman(number) or _fold(number) in CARD_WORDS):
            number = ""
        if phrases >= 3 and not number:  # Megami 2: índice dibujado; el OCR lee los nombres y solo un «Epílogo»
            return ""
        name = re.sub(r"^\W+|[\s\-–—:.|]+$", "", text[m.end(1) + (m.end() - m.end(1) if number else 0):])
        last = box
        for other, gray, more in labels[k + 1:] if not name else ():  # el nombre: los recuadros de debajo, seguidos
            more = re.sub(r"^\W+|\W+$", "", more)
            if paper is not None and gray is not None:
                if abs(other.x0 - box.x0) >= 0.05 * page_width:  # otro recuadro del dibujo, al lado
                    continue
                if (not 0 <= other.y0 - last.y1 < last.height or abs(gray - paper) > CARD_STEP or not more
                        or CARD_LABEL.match(_fold(more))):
                    break
            elif (not -0.2 * last.height <= other.y0 - last.y1 < 2.2 * max(last.height, other.height)
                  or not more or CARD_LABEL.match(_fold(more))):
                break
            name, last = f"{name} {more}".strip(), other
        shown_num = number if _roman(number) else number.lower()
        label = numbered(f"{LABEL_FIX.get(m[1].lower(), m[1].capitalize())} {shown_num}".strip())
        if sum(c.isupper() for c in name) > 0.7 * sum(c.isalpha() for c in name):  # «ALBOROTO EN El EXTERIOR»
            name = name[:1] + name[1:].lower()
        return f"{label}: {name}" if name else label
    return ""


def card_title(page, preview_cache=None):
    """Farming Life 1: título de capítulo que solo está en su portadilla, una ilustración a página completa con
    «CAPÍTULO 1» y el nombre en recuadros lisos. «Capítulo 1: El comienzo…», o "" si no hay etiqueta de
    capítulo (un cartel de un mapa no lo es)."""
    if not has_ocr_data():
        return ""
    try:
        boxes = _card_boxes(page, preview_cache)
        labels = _card_texts(page, boxes) if boxes else []
    except Exception:  # sin modelo o sin OCR en este MuPDF: la ilustración se queda como estaba
        return ""
    return _parse_card_labels(labels, _ReadingSpace(page).rect.width)


OCR_NUMBER = re.compile(r"(cap[ií]tulo\s*)(\d+)\b(\)?)", re.I)


def _renumber(titles):
    """Arregla los números de capítulo que el OCR lee mal en letra decorativa (Mitsuha 4 a 6): «3)» es 31, y un
    número entre dos que se siguen de dos en dos es el de en medio («39, 49, 41» -> 40), y el 0 que lee 8 o 9 tras
    el número de antes («49, 58» -> 50) si con lo que sigue no hace secuencia."""
    # y la tilde que el OCR pierde en «Capitulo», como la pone la tipografía del EPUB
    titles = [OCR_NUMBER.sub(lambda m: m[1] + m[2] + ("1" if m[3] else ""), LABEL_START.sub(_label_accent, t), count=1)
              for t in titles]
    numbered = [(k, int(m[2])) for k, t in enumerate(titles) if (m := OCR_NUMBER.match(t))]
    for j in range(1, len(numbered)):
        a, (k, n) = numbered[j - 1][1], numbered[j]
        b = numbered[j + 1][1] if j + 1 < len(numbered) else None
        want = a + 1
        wrong = [(x, y) for x, y in zip(str(want), str(n)) if x != y]
        zero = len(str(n)) == len(str(want)) and len(wrong) == 1 and wrong[0][0] == "0" and wrong[0][1] in "89"
        if n != want and (b == a + 2 or zero and b != n + 1):
            titles[k] = OCR_NUMBER.sub(lambda m: m[1] + str(want), titles[k], count=1)
            numbered[j] = (k, want)
    return titles


SCAN_DPI = 250  # resolución del OCR de un escaneado: la letra de cuerpo se lee bien y cada página tarda ~1 s
SCAN_TEXT = 200  # letras: una página escaneada con más es de texto (se quita la imagen); con menos, ilustración


def is_comic(doc):
    """¿Es un escaneado de viñetas? Se leen hasta 12 páginas, de dos en dos (una novela con una lámina cada dos páginas
    enseñaba solo las láminas), y se para en la tercera con prosa: un renglón de novela pasa de 25 letras y un bocadillo
    no (los créditos del grupo, sí). Con dos, la duda, se leen otras 12. Con menos de 8 páginas no se decide."""
    if doc.page_count < 8 or not has_ocr_data():
        return False
    prose = 0
    step = max(2, -(-doc.page_count // 6))
    # cada pareja, un paso más allá dentro de su tramo (sin salirse: con 8 páginas se saltaba las de prosa): a saltos
    # iguales, una novela con un ritmo fijo de láminas las enseñaba siempre a ellas
    starts = [n + i % (step - 1) for i, n in enumerate(range(0, doc.page_count, step))]
    first = sorted({n for start in starts for n in (start, start + 1) if n < doc.page_count})
    others = [n for n in range(doc.page_count) if n not in first]
    for at, n in enumerate(first + others[::max(1, -(-len(others) // 12))]):
        if at >= len(first) and prose < 2:
            break
        try:
            with ocr_scan(doc[n].get_pixmap(dpi=SCAN_DPI, alpha=False)) as scan:
                lines = [sum(c.isalpha() for c in line) for line in scan[0].get_text().splitlines()]
        except Exception:  # sin modelo o sin OCR en este MuPDF: lo dice ocr_document
            return False
        prose += sum(lines) >= 2 * SCAN_TEXT or any(letters >= 25 for letters in lines)
        if prose > 2:
            return False
    return True


OCR_FAILED = "la página es una imagen y el OCR falló al leerla"  # motivo en Book.skipped


def _ink(image, page, least=60):
    """Lo que se ve en la imagen de la página además de sus palabras: 255 donde hay algo, 0 donde es papel. least: cuánto se
    aparta del tono del papel."""
    image = image.convert("L").reduce(max(1, round(image.width / page.rect.width * 72 / 62)))  # a unos 62 ppp, sin las motas
    paper = max(enumerate(image.histogram()), key=lambda tone: tone[1])[0]
    ink = image.point(lambda v: 255 if abs(v - paper) > least else 0)
    scale = image.width / page.rect.width
    words = page.get_text("words")
    tall = 4 * statistics.median([w[3] - w[1] for w in words if len(w[4]) > 2] or [page.rect.height])
    for x0, y0, x1, y1, *_ in words:
        if y1 - y0 > tall:  # un dibujo entero leído como «9»
            continue
        pad = (y1 - y0) / 2
        ink.paste(0, [round(side * scale) for side in (x0 - pad, y0 - pad, x1 + pad, y1 + pad)])
    return ink


def _only_text(ink, page):
    """¿Es prosa todo lo que se ve en la página? Algún renglón de novela o un par de réplicas, y fuera de sus palabras, papel:
    la última de un capítulo, con cuatro líneas, una réplica o el final de una frase, no llega a SCAN_TEXT."""
    letters = lambda line: sum(map(str.isalpha, line))
    lines = [line.strip() for line in page.get_text().splitlines() if line.strip()]
    prose = any(letters(line) >= 25 for line in lines) or sum(line.startswith(("—", "–", "-")) for line in lines) > 1
    tail = any((line[0].islower() or line[0] in "—–") and line.endswith((".", "!", "?", "…", "»", "”")) and letters(line) >= 10 for line in lines)
    return (prose or tail) and ink.histogram()[255] < 0.003 * ink.width * ink.height


def _spots(cells):
    """Las manchas de esas casillas (x, y) que se tocan: [(casillas, su rectángulo)]."""
    left, spots = set(cells), []
    while left:
        spot, todo = set(), [left.pop()]
        while todo:
            x, y = todo.pop()
            spot.add((x, y))
            near = {(x + a, y + b) for a in (-1, 0, 1) for b in (-1, 0, 1)} & left
            left -= near
            todo += near
        spots.append((spot, pymupdf.Rect(min(x for x, _ in spot), min(y for _, y in spot),
                                         max(x for x, _ in spot) + 1, max(y for _, y in spot) + 1)))
    return spots


def _drawings(ink, faint, page):
    """Los rectángulos con dibujo de una página de texto escaneada: manchas de tinta de buen tamaño fuera de las palabras.
    Ni la sombra del borde (estrecha) ni una textura en toda la hoja. faint: la tinta con sus tonos claros; un dibujo de
    fondo pálido salía en trozos."""
    side = max(1, ink.width // 40)
    tones = [mask.reduce(side).tobytes() for mask in (ink, faint)]
    width, height = ink.reduce(side).size
    dark, pale = ({(n % width, n // width) for n, v in enumerate(grid) if v > 30} for grid in tones)

    def drawing(spot, box):
        return (box.width >= 0.2 * width and box.height >= 0.1 * height and abs(box) < 0.7 * width * height
                and len(spot) >= 0.35 * abs(box))

    def solid(spot, box):  # los bordes de unas palabras mal tapadas son tonos claros, con huecos y casi sin tinta
        return (len(spot & dark) >= 0.1 * abs(box)
                and (len(spot) >= 0.7 * abs(box) or sum(tones[0][y * width + x] for x, y in spot) >= 0.2 * 255 * abs(box)))
    found = [(spot, box) for spot, box in _spots(pale) if drawing(spot, box) and solid(spot, box)]
    found += [(spot, box) for spot, box in _spots(dark.difference(*(spot for spot, _ in found))) if drawing(spot, box)]
    return [box * (side * page.rect.width / ink.width) & page.rect for _, box in found]


def _keep_text(page, image, original):
    """Quita la imagen de una página escaneada de texto: ya no hace falta. Los dibujos que tuviera se quedan, cada uno en su
    sitio, recortados de original. En una de poca letra (portada, ilustración) no toca nada. ¿La quitó?"""
    ink = _ink(image, page)
    if sum(c.isalpha() for c in page.get_text()) < SCAN_TEXT and not _only_text(ink, page):
        return False
    drawn, scale = _drawings(ink, _ink(image, page, 20), page), original.width / page.rect.width
    for box in drawn:  # lo que el OCR creyó leer en el dibujo
        page.add_redact_annot(box)
    if drawn:
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    page.add_redact_annot(page.rect)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE, text=pymupdf.PDF_REDACT_TEXT_NONE,
                          graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    for box in drawn:
        photo = io.BytesIO()
        original.crop([round(side * scale) for side in box]).save(photo, "JPEG", quality=90)
        page.insert_image(box, stream=photo.getvalue())
    return True


def uncover(page, infos):
    """Un escaneado que ya trae su texto, invisible sobre la imagen o tapado por ella, no es un libro de ilustraciones: se
    queda el texto. infos: page.get_image_info(). ¿Cambió la página?"""
    if page.rotation or not any(abs(pymupdf.Rect(info["bbox"]) & page.rect) >= 0.85 * abs(page.rect) for info in infos):
        return False
    unseen = seen = 0
    for kind, box in page.get_bboxlog():
        if kind == "ignore-text":
            unseen += 1
        elif "text" in kind:
            seen += 1
        elif kind == "fill-image" and abs(pymupdf.Rect(box) & page.rect) >= 0.85 * abs(page.rect):
            unseen, seen = unseen + seen, 0
    if unseen <= seen:
        return False
    image = _picture(page.get_pixmap(dpi=150, alpha=False))
    gray, scale, words = image.convert("L"), image.width / page.rect.width, page.get_text("words")
    # si su texto no se ve en ella, no es su foto: es la lámina que tapa un título
    tones = [gray.crop([round(side * scale) for side in w[:4]]).getextrema() or (0, 0) for w in words]
    if 2 * sum(high - low >= 60 for low, high in tones) < len(words):
        return False
    return _keep_text(page, image, image)


def _picture(pix):
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


TWICE = re.compile(r"\W*[^\W\d_a-záéíóúüñ]{2,}[a-záéíóúüñ]+\W*")  # «YAa»: así no se escribe una palabra, salvo «ONGs»
OCR_WORD = re.compile(rb"([\d.]+)( Tz[^<>]*)<([0-9a-f]+)>")  # así escribe MuPDF cada palabra del OCR: ancho y texto


def _mend(page, image):
    """Arregla en page, la hoja recién leída, lo que el OCR lee mal de forma reconocible: letras repetidas, un separador
    «* * *» leído como «kk» o «ES», la tilde de «Capitulo 2» y la mota suelta que esa tilde deja en otro renglón."""
    words, lines = page.get_text("words"), collections.defaultdict(list)
    if not words:
        return
    fixes = _read_twice(page, image, words)
    for k, w in enumerate(words):
        lines[w[5:7]].append(k)
    size = sorted(w[3] - w[1] for w in words)[len(words) // 2]
    for line in lines.values():
        first, text = line[0], "".join(words[k][4] for k in line)
        box = (*words[first][:2], words[line[-1]][2], words[first][3])
        if len(text) == 1 and not text.isalnum() and box[3] - box[1] < size / 2:
            fixes[first] = ""
        elif len(text) <= 7 and _marks(image, box, image.width / page.rect.width, size):
            fixes |= dict.fromkeys(line, "") | {first: "***"}
        elif len(line) > 1 and re.match(r"[\dIVX]", words[line[1]][4]):
            fixes.setdefault(first, LABEL_START.sub(_label_accent, words[first][4]))
    data = page.read_contents()
    if not fixes or len(OCR_WORD.findall(data)) != len(words):
        return
    count = itertools.count()

    def written(m):
        old = words[k := next(count)][4]
        if (new := fixes.get(k, old)) == old:
            return m[0]
        # con una letra menos, más ancha cada una: ocupa lo mismo y el renglón no se parte ahí
        return b"%.2f%s<%s>" % (float(m[1]) * len(old) / max(1, len(new)), m[2], new.encode("utf-16-be").hex().encode())
    page.parent.update_stream(page.get_contents()[0], OCR_WORD.sub(written, data))


def _marks(image, box, scale, size):
    """¿Hay en box (puntos), solas en su renglón, de 3 a 5 marcas iguales, pequeñas y separadas por igual? scale: píxeles por
    punto; size: alto de una palabra corriente."""
    room = 1.5 * size  # el OCR a veces solo ve una de las marcas
    ink = image.crop([min(max(0, round(v * scale)), side) for v, side in zip(
        (box[0] - room, box[1] - size / 5, box[2] + room, box[3] + size / 5), 2 * image.size)])
    ink = ink.convert("L").point([255 * (v < 140) for v in range(256)])
    if not ink.getbbox():
        return False
    ink = ink.crop(ink.getbbox())
    runs = [(m.start(), m.end()) for m in re.finditer(rb"[^\0]+", ink.reduce((1, ink.height)).tobytes())]
    widths, gaps = [b - a for a, b in runs], [b[0] - a[1] for a, b in zip(runs, runs[1:])]
    return (3 <= len(runs) <= 5 and 0.2 * size <= ink.height / scale <= 0.7 * size
            and max(widths) - min(widths) <= 0.35 * max(widths) and max(gaps) - min(gaps) <= 0.35 * max(gaps)
            and min(gaps) >= 0.4 * max(widths))


def _read_twice(page, image, words):
    """{número de palabra: corregida}. Tesseract lee a veces la misma letra grande y pequeña («Ya» como «YAa»). Una palabra así se lee
    otra vez a otro tamaño, y vale la segunda lectura solo si es la primera sin la letra repetida: una sigla («ONGs») o un
    nombre se leen igual las dos veces, y lo dudoso se queda como estaba."""
    odd, fixes = [(k, *w[:5]) for k, w in enumerate(words) if TWICE.fullmatch(w[4])], {}
    if not odd:
        return fixes
    bigger = image.resize([round(1.2 * side) for side in image.size], Image.Resampling.LANCZOS).convert("RGB")
    pix = pymupdf.Pixmap(pymupdf.csRGB, *bigger.size, bigger.tobytes(), False)
    with ocr_scan(pix) as scan:
        scale = scan[0].rect.width / page.rect.width
        again = [(pymupdf.Rect(w[:4]) / scale, w[4]) for w in scan[0].get_text("words")]
    once = lambda text: re.sub(r"(.)\1+", r"\1", text.lower())
    for k, *box, text in odd:
        middle = pymupdf.Point((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        said = next((t for b, t in again if middle in b), "")
        if len(said) == len(text) - 1 and once(said) == once(text) and not TWICE.fullmatch(said):
            fixes[k] = said
    return fixes


def _ocr_page(page):
    """El PDF de una página escaneada con su texto. Con sombra del lomo o torcida se lee arreglada; una ilustración se queda
    como estaba."""
    pix = page.get_pixmap(dpi=SCAN_DPI, alpha=False)
    image = _picture(pix)
    gray = image.convert("L")
    flat = pdf_scan.even(gray)
    angle = pdf_scan.skew(flat)
    if flat is not gray or angle:
        ready = flat.rotate(angle, Image.Resampling.BICUBIC, fillcolor=pdf_scan.edge(flat)).convert("RGB")
        fixed = pymupdf.Pixmap(pymupdf.csRGB, *ready.size, ready.tobytes(), False)
        fixed.set_dpi(SCAN_DPI, SCAN_DPI)
        with ocr_scan(fixed) as scan:
            _mend(scan[0], ready)
            if _keep_text(scan[0], ready, image.rotate(angle, Image.Resampling.BICUBIC, fillcolor=pdf_scan.edge(image))):
                return scan.tobytes(garbage=3, deflate=True)
            if not angle:  # poca letra: lo que se leyó, con la imagen sin tocar
                scan[0].replace_image(scan[0].get_images()[0][0], pixmap=pix)
                return scan.tobytes(garbage=3, deflate=True)
    with ocr_scan(pix) as scan:
        _mend(scan[0], image)
        _keep_text(scan[0], image, image)
        return scan.tobytes(garbage=3, deflate=True)


def _ocr_works():
    """¿El OCR lee una palabra de prueba? Distingue una página que no puede leer de un OCR que no funciona."""
    try:
        with pymupdf.open() as sample:
            page = sample.new_page(width=200, height=60)
            page.insert_text((20, 40), "Capítulo", fontsize=24)
            with ocr_scan(page.get_pixmap(dpi=150, alpha=False)) as scan:
                return any(c.isalpha() for c in scan[0].get_text())
    except Exception:  # justo lo que se pregunta
        return False


def _corrected_page(page, n, work, store):
    """La página n según lo que se decidió en «Escaneo y texto» (work: ocr.Corrections): la hoja corregida, la que ya traía su
    texto, o la leída con los ajustes del libro."""
    from lnc.motor.ocr import clean_page, compose, reading
    read = work.pages.get(n)
    if read is None and not work.everything and sum(c.isalpha() for c in page.get_text()) >= SCAN_TEXT:
        with pymupdf.open() as same:
            same.insert_pdf(page.parent, from_page=n, to_page=n)
            return same.tobytes(garbage=3, deflate=True)
    if read is None:
        kept = store and store.get(f"hoja-{n}")
        read = clean_page(json.loads(kept)) if kept else reading.read_page(page, work.settings)
        if store and not kept:
            store.put(f"hoja-{n}", json.dumps(read, ensure_ascii=False).encode())
    return compose.page_pdf(page, read)


def ocr_document(doc, progress=None, store=None, work=None):
    """Un PDF escaneado (solo imágenes), con el texto leído por el Tesseract de MuPDF en cada página, del mismo tamaño
    que el original: así el análisis y el panel «Original» casan. Devuelve (los bytes del PDF, [páginas que no se
    pudieron leer]): esas quedan como estaban, en su sitio. None si no se pudo leer nada.

    store (UnitStore): cada página leída se guarda ahí al momento, y las que ya estén no se vuelven a leer (~1 s cada
    una). work: los ajustes y las correcciones del libro, si las tiene. Si el OCR deja de funcionar a mitad, BookError; lo leído queda."""
    if not has_ocr_data():
        return None
    out, letters, failed = pymupdf.open(), 0, []
    try:
        for i, page in enumerate(doc):
            data = store and not work and store.get(i)
            try:
                if work:
                    data = _corrected_page(page, i, work, store)
                elif not data:
                    data = _ocr_page(page)
                    if store:
                        store.put(i, data)
                with pymupdf.open("pdf", data) as scan:
                    letters += sum(c.isalpha() for c in scan[0].get_text())
                    out.insert_pdf(scan)
            except Exception as e:
                if work and isinstance(e, BookError):  # falta un idioma por descargar: no es una página dañada
                    raise
                if not _ocr_works():
                    if len(failed) == i:  # ni una página: sin modelo o sin OCR en este MuPDF
                        return None
                    raise BookError(f"El OCR dejó de funcionar en la página {i + 1} de {doc.page_count}. " + (
                        "Lo leído hasta ahí está guardado: cierra otros programas y vuelve a abrir el libro para seguir."
                        if store and not store.failed else "Cierra otros programas y vuelve a abrir el libro.")) from e
                LOG.warning("El OCR no pudo leer la página %d", i + 1, exc_info=True)
                failed.append(i + 1)
                while out.page_count > i:  # se añadió a medias
                    out.delete_page(-1)
                try:
                    out.insert_pdf(doc, from_page=i, to_page=i)
                except Exception:  # tan dañada que tampoco se copia: su hueco, para no correr las demás
                    out.new_page(width=page.rect.width, height=page.rect.height)
            if progress:
                progress(i + 1, doc.page_count)
        return (out.tobytes(garbage=3, deflate=True), failed) if letters else None
    finally:
        out.close()
