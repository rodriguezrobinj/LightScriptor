"""La lectura de una hoja o de una zona: qué dice cada renglón, dónde está y cuánto fiarse.

El Tesseract que trae MuPDF no da su confianza. La de aquí es una estimación: cada zona se lee dos veces, la segunda más pequeña, y vale
la parte de cada renglón en que las dos dicen lo mismo. Un renglón que cambia de una a otra es una duda."""
import difflib
import re
from statistics import median

import pymupdf
from PIL import Image

from lnc.motor.convert.pdf_headings import CHAPTER_LABEL
from lnc.motor.convert.pdf_ocr import SCAN_DPI, SCAN_TEXT, ocr_scan

from .languages import VERTICAL, data_for, models_for
from .layout import MARGIN, PICTURE, TEXT, TITLE, is_vertical, zones
from .prepare import Prepared

DOUBT = .9     # por debajo, el renglón se enseña como duda
SECOND = .72   # tamaño de la segunda lectura
PAD = 20       # píxeles de blanco alrededor: pegado al borde, Tesseract lee mal
CJK = "　-ヿ㐀-鿿\uf900-\ufaff＀-￯"
JOINED = re.compile(f"(?<=[{CJK}]) (?=[{CJK}])")
DASHES = re.compile("—[-–—]+")  # una raya algo torcida se lee como dos
CJK_TITLE = re.compile(r"第.{1,5}[章話部巻卷节節回]|プロローグ|エピローグ|序章|終章|あとがき|后记|後記")
FOLIO = re.compile(r"\W*[\dIVXLivxl]{1,5}\W*")


def _words(image, models, scale=1.0):
    """[(caja en píxeles de image, texto, renglón)] que lee Tesseract."""
    if scale != 1:
        image = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.Resampling.LANCZOS)
    sheet = Image.new("RGB", (image.width + 2 * PAD, image.height + 2 * PAD), "white")
    sheet.paste(image, (PAD, PAD))
    pix = pymupdf.Pixmap(pymupdf.csRGB, sheet.width, sheet.height, sheet.tobytes(), False)
    with ocr_scan(pix, "+".join(models), data_for(models)) as scan:
        points = scan[0].rect.width / sheet.width
        return [([(v / points - PAD) / scale for v in w[:4]], w[4], (w[5], w[6])) for w in scan[0].get_text("words")]


def _lines(words):
    """[(caja, texto)] de arriba abajo. Tesseract parte a veces un renglón en dos: se juntan los que van a la misma altura."""
    rows = []
    for box, text, _ in sorted(words, key=lambda w: (w[0][1] + w[0][3]) / 2):
        middle = (box[1] + box[3]) / 2
        row = next((r for r in reversed(rows[-3:]) if r[0] < middle < r[1]), None)
        if row is None:
            rows.append([box[1], box[3], [(box, text)]])
        else:
            row[2].append((box, text))
            if box[3] - box[1] > row[1] - row[0]:
                row[:2] = box[1], box[3]
    out = []
    for *_, found in rows:
        found.sort(key=lambda w: w[0][0])
        text = DASHES.sub("—", JOINED.sub("", " ".join(t for _, t in found))).strip()
        boxes = [b for b, _ in found]
        if text:
            out.append(([min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)], text))
    return sorted(out, key=lambda r: r[0][1])


def _agreement(lines, other):
    """Por renglón, la parte de sus letras que la otra lectura también da y en el mismo orden."""
    whole, marks = "", []
    for text in lines:
        text = "".join(text.split())
        marks.append((len(whole), len(whole) + len(text)))
        whole += text
    same = bytearray(len(whole))
    for a, _, n in difflib.SequenceMatcher(None, whole, "".join("".join(other).split()), autojunk=False).get_matching_blocks():
        same[a:a + n] = b"\1" * n
    return [round(sum(same[a:b]) / (b - a), 2) if b > a else 0 for a, b in marks]


def _read(image, box, models, check):
    """[(caja en image, texto, confianza)] de un trozo de la hoja."""
    x0, y0, x1, y1 = (round(v) for v in box)
    part = image.crop((x0, y0, x1, y1))
    lines = _lines(_words(part, models))
    again = [text for _, text in _lines(_words(part, models, SECOND))] if check and lines else None
    sure = _agreement([t for _, t in lines], again) if again is not None else [None] * len(lines)
    return [([b[0] + x0, b[1] + y0, b[2] + x0, b[3] + y0], text, s) for (b, text), s in zip(lines, sure)]


def _plugin(image, settings, vertical):
    from lnc.motor import plugins
    return plugins.read_image(settings["reader"], image, settings["langs"], vertical)


def _image(page):
    pix = page.get_pixmap(dpi=SCAN_DPI, alpha=False, colorspace=pymupdf.csRGB)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def _as_written(settings, grey):
    """¿Vertical? Lo dicho en los ajustes o, en automático, lo que se ve; solo en los idiomas que se escriben así."""
    if not set(settings["langs"]) & set(VERTICAL) or settings["direction"] == "horizontal":
        return False
    return settings["direction"] == "vertical" or is_vertical(grey)


def _is_title(text):
    return len(text) < 60 and bool(CHAPTER_LABEL.match(text) or CJK_TITLE.match(text))


def _heading(lines, width):
    """Un encabezado en mayúsculas puede ocupar muy poco de su zona si hay manchas en los márgenes."""
    return any(text.isupper() and sum(c.isalpha() for c in text) >= 6 and box[2] - box[0] >= width / 4
               for box, text, _ in lines)


def _region(kind, box, lines, prepared, points):
    return {"kind": kind, "box": [round(v * points, 2) for v in prepared.back(box)],
            "lines": [{"text": text, "box": [round(v * points, 2) for v in prepared.back(b)]} | ({} if sure is None else {"sure": sure})
                      for b, text, sure in lines]}


def read_page(page, settings):
    """La hoja leída: {"size", "vertical", "regions": [{"kind", "box", "lines": [{"text", "box", "sure"}]}]}, en puntos de la página
    como se ve y en orden de lectura."""
    im = _image(page)
    vertical = _as_written(settings, im.convert("L"))
    prepared, models = Prepared(im, settings["steps"], vertical), models_for(settings["langs"], vertical)
    found, points = zones(prepared.image), page.rect.width / im.width
    # Los párrafos seguidos de una columna se leen de una vez: arrancar Tesseract cuesta lo que leer media página
    groups = []
    for n, (box, kind) in enumerate(found):
        if kind == PICTURE:
            continue
        last = groups[-1] if groups else None
        if last and last[0][-1] == n - 1 and min(last[1][2], box[2]) - max(last[1][0], box[0]) > .5 * min(last[1][2] - last[1][0], box[2] - box[0]) \
                and box[1] >= last[1][3] - 2:
            last[0].append(n)
            last[1] = [min(last[1][0], box[0]), last[1][1], max(last[1][2], box[2]), box[3]]
        else:
            groups.append([[n], list(box)])
    lines = {n: [] for n in range(len(found))}
    if settings.get("reader"):  # un complemento lee la hoja entera: cada renglón, a la zona que tiene más cerca
        said, groups = _plugin(prepared.image, settings, vertical), []
        found = found or [([0, 0, *prepared.image.size], TEXT)]
        lines = lines or {0: []}
        for line in said:
            x, y = (line[0][0] + line[0][2]) / 2, (line[0][1] + line[0][3]) / 2
            lines[min(range(len(found)), key=lambda n: max(found[n][0][0] - x, x - found[n][0][2], 0) + max(
                found[n][0][1] - y, y - found[n][0][3], 0))].append(line)
        found = [(box, TEXT if kind == PICTURE and sum(len(t) for _, t, _ in lines[n]) >= SCAN_TEXT else kind)
                 for n, (box, kind) in enumerate(found)]
    for members, box in groups:
        around = [max(0, box[0] - 6), max(0, box[1] - 6), min(prepared.image.width, box[2] + 6), min(prepared.image.height, box[3] + 6)]
        for line in _read(prepared.image, around, models, settings["check"]):
            middle = (line[0][1] + line[0][3]) / 2
            lines[min(members, key=lambda n: max(found[n][0][1] - middle, middle - found[n][0][3], 0))].append(line)
    if not settings.get("reader") and all(kind == PICTURE for _, kind in found):  # sin preparar, una sombra lo tapa todo: la hoja entera, a ver si dice algo
        whole = [0, 0, *prepared.image.size]
        said = _read(prepared.image, whole, models, settings["check"])
        if sum(len(t) for _, t, _ in said) >= SCAN_TEXT:
            found, lines = [(whole, TEXT)], {0: said}
    regions = []
    for n, (box, kind) in enumerate(found):
        if kind != PICTURE:
            letters = sum(len(t) for _, t, _ in lines[n])
            tall = median(b[3] - b[1] for b, *_ in lines[n]) if letters else 1
            width, height = box[2] - box[0], box[3] - box[1]
            sparse = letters * tall * tall < .2 * width * height and min(width, height) > im.height / 12
            if sparse and not (height < prepared.image.height / 4 and _heading(lines[n], width)):
                kind = PICTURE  # grande y casi sin letras: un dibujo a línea
            elif not letters:
                continue
        # un título pegado a su texto va en su zona
        if kind == TEXT and len(lines[n]) > 1 and _is_title(lines[n][0][1]) and not _is_title(lines[n][1][1]):
            head, under = lines[n].pop(0), lines[n][0][0][1]
            regions.append(_region(TITLE, [box[0], box[1], box[2], min(head[0][3], under)], [head], prepared, points))
            box = [box[0], min(head[0][3], under), *box[2:]]
        said = " ".join(t for _, t, _ in lines[n]) if kind != PICTURE else ""
        if kind in (TEXT, TITLE) and _is_title(said):
            kind = TITLE
        elif kind in (TEXT, TITLE) and FOLIO.fullmatch(said) and (box[1] > .85 * prepared.image.height or box[3] < .12 * prepared.image.height):
            kind = MARGIN
        regions.append(_region(kind, box, lines[n] if kind != PICTURE else [], prepared, points))
    return {"size": [round(page.rect.width, 2), round(page.rect.height, 2)], "vertical": vertical, "regions": regions}


def read_zone(page, box, settings, kind=TEXT):
    """Lee solo esa caja (en puntos) otra vez, con estos ajustes. La zona, con lo que dice."""
    im = _image(page)
    scale = im.width / page.rect.width
    part = [round(v * scale) for v in box]
    cut = im.crop((max(0, part[0] - 4), max(0, part[1] - 4), min(im.width, part[2] + 4), min(im.height, part[3] + 4)))
    vertical = _as_written(settings, cut.convert("L"))
    # en un trozo pequeño no hay con qué medir la inclinación ni la curva
    steps = settings["steps"] | ({"deskew": False, "dewarp": False} if cut.height < im.height / 8 else {})
    prepared = Prepared(cut, steps, vertical)
    lines = _plugin(prepared.image, settings, vertical) if settings.get("reader") else _read(
        prepared.image, (0, 0, *prepared.image.size), models_for(settings["langs"], vertical), settings["check"])
    region = _region(kind, (0, 0, *prepared.image.size), lines, prepared, 1)
    x, y = max(0, part[0] - 4), max(0, part[1] - 4)
    for item in region["lines"]:
        b = item["box"]
        item["box"] = [round(v / scale, 2) for v in (b[0] + x, b[1] + y, b[2] + x, b[3] + y)]
    region["box"] = [round(v, 2) for v in box]
    return region


def text_of(page):
    """El texto de la hoja leída, sin lo de los márgenes: un renglón por línea."""
    return "\n".join(line["text"] for r in page["regions"] if r["kind"] in (TEXT, TITLE) for line in r["lines"])


def read_file(pdf, number, settings, box=None, kind=TEXT, download=()):
    """read_page o, con box, read_zone de la hoja number de un archivo; antes baja los idiomas que falten. Proceso de trabajo."""
    from . import languages
    if download:
        languages.download(download)
    with pymupdf.open(pdf) as doc:
        return read_zone(doc[number], box, settings, kind) if box else read_page(doc[number], settings)


def read_boxes(data, boxes, langs, download=()):
    """[texto] de cada caja (de 0 a 1) de una imagen suelta, tal como está: en una ilustración no hay nada que enderezar. Proceso de
    trabajo."""
    from lnc.motor.artwork import lettering

    from . import languages
    from .corrections import clean_settings
    if download:
        languages.download(download)
    settings = clean_settings({"langs": langs, "check": False, "steps": dict.fromkeys(("shadows", "deskew", "dewarp", "denoise"), False)})
    out = []
    with pymupdf.open(stream=data, filetype="png" if data[:4] == b"\x89PNG" else "jpg") as doc:
        page = doc[0]
        wide, high, whole = page.rect.width, page.rect.height, _image(page)
        for x0, y0, x1, y1 in boxes:
            cut = lettering.alone(whole.crop((round(x0 * whole.width), round(y0 * whole.height), round(x1 * whole.width), round(y1 * whole.height))))
            pix = pymupdf.Pixmap(pymupdf.csRGB, cut.width, cut.height, cut.tobytes(), False)
            with pymupdf.open() as single:
                sheet = single.new_page(width=cut.width * wide / whole.width, height=cut.height * high / whole.height)
                sheet.insert_image(sheet.rect, pixmap=pix)
                region = read_zone(sheet, tuple(sheet.rect), settings)
            asian = any(code in ("ja", "zh-Hans", "zh-Hant") for code in langs)
            out.append(("" if asian else " ").join(line["text"] for line in region["lines"]).strip())
    return out
