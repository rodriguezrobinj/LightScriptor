"""OCR: páginas dibujadas con texto conocido, estropeadas como un escaneo o una foto, y leídas por el motor entero. CER y WER sin
mayúsculas ni signos (metrics.loose). Lo grave no es leer mal una página ilegible, sino darla por buena sin avisar."""
import hashlib
import io
import math
import os
from pathlib import Path
from unittest.mock import patch

import pymupdf
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from benchmarks.core import family
from benchmarks.evaluation import metrics
from benchmarks.evaluation.pdf import analyze
from benchmarks.generators.paper import Look, Paper, grain, picture
from benchmarks.generators.text import Item, Prose

PAGE = dict(width=420, height=300, left=40, right=40, top=40, bottom=36, size=12, header="", footer="", indent=16)
CONFUSING = ("Il era il primo. Ilse leyó 1 carta y 11 líneas.", "O sea, el 0 y la O: 100 Olmos, 10 Osos.", "modernas carnes tiernas, corno un caiman",
             "clara dama cedió el clavo; diezmo y clemencia", "vino y uvas, nueve navíos nuevos", "El 5 de septiembre a las 8:35 salió el tren 558.",
             "¿Qué señor añejó el piñón? ¡Ningún niño!", "público, publicó, publico; río y rio; sé y se", "Ünder Göring, façade, Zürich",
             "S5 B8 Z2 G6 q9 rnm vvw cld", "«Sí», dijo; “no”, pensó… —Vale —añadió.", "1.250,75 € al 21 % en 3 h 05 min")

# Escritas para el laboratorio, como lo demás
ENGLISH = ("The keeper climbed the tower before dawn.", "Nobody answered when she knocked twice.", "Three boats were missing from the harbor.",
           "He folded the letter and left it on the table.", "Rain had washed the names off the stones.")
JAPANESE = ("朝になると町は静かだった。", "彼女は古い手紙を机の上に置いた。", "港には三そうの船が見えた。", "門の前で兄が待っていた。", "雨の音だけが聞こえる夜だった。")


def pages(case, texts, **look):
    p = Paper(Look(**{**PAGE, "font": case.pick("letra", ("serif", "bitter", "liberation")), **look}))
    p.book([Item("p", t) for t in texts])
    return p.doc


def render(page, dpi):
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def scan(images, size, quality=None):
    """PDF sin texto con esas imágenes a toda página."""
    doc = pymupdf.open()
    for image in images:
        out = io.BytesIO()
        image.save(out, "JPEG", quality=quality) if quality else image.save(out, "PNG")
        doc.new_page(width=size[0], height=size[1]).insert_image(pymupdf.Rect(0, 0, *size), stream=out.getvalue())
    return doc.tobytes(deflate=True)


# --- defectos: cada uno (imagen, generador, fuerza de 0 a 1) -> imagen ---

def noise(im, r, k):
    return Image.blend(im, Image.merge("RGB", (grain(r, im.size, 20 + 100 * k),) * 3), 0.08 + 0.27 * k)


def blur(im, r, k):
    return im.filter(ImageFilter.GaussianBlur(im.width / 1700 * (0.6 + 2.2 * k)))


def stains(im, r, k):
    draw = ImageDraw.Draw(im, "RGBA")
    for _ in range(3 + round(8 * k)):
        x, y, s = r.randrange(im.width), r.randrange(im.height), r.randrange(im.width // 40, im.width // 8)
        draw.ellipse((x, y, x + s, y + s * r.uniform(0.5, 1.3)), fill=(120, 90, 40, round(40 + 90 * k)))
    return im


def pale(im, r, k):
    return ImageEnhance.Contrast(im).enhance(0.6 - 0.45 * k)


def inverted(im, r, k):
    return ImageOps.invert(im)


def shadow(im, r, k):
    """La sombra del lomo: un lado de la foto casi negro."""
    ramp = Image.linear_gradient("L").rotate(90, expand=True).resize(im.size)
    ramp = ramp.point(lambda v: round(255 * (1 - (0.35 + 0.4 * k)) + v * (0.35 + 0.4 * k)))
    return ImageChops.multiply(im, Image.merge("RGB", (ramp,) * 3))


def yellow(im, r, k):
    return ImageChops.multiply(im, Image.new("RGB", im.size, (240, round(225 - 40 * k), round(180 - 80 * k))))


def curved(im, r, k):
    """La página de un libro abierto: las líneas hacen una curva."""
    out, depth, step = Image.new("RGB", im.size, "white"), im.height * (0.01 + 0.035 * k), max(1, im.width // 200)
    for x in range(0, im.width, step):
        out.paste(im.crop((x, 0, x + step, im.height)), (x, round(depth * math.sin(math.pi * x / im.width))))
    return out


def texture(im, r, k):
    paper = grain(r, (im.width // 6 + 1, im.height // 6 + 1), 30 + 60 * k).resize(im.size, Image.Resampling.BICUBIC)
    return ImageChops.multiply(im, Image.merge("RGB", (paper.point(lambda v: min(255, 150 + v)),) * 3))


def bleed(im, r, k):
    """El dorso se transparenta."""
    back = ImageOps.mirror(im).filter(ImageFilter.GaussianBlur(im.width / 900))
    return ImageChops.multiply(im, Image.blend(Image.new("RGB", im.size, "white"), back, 0.12 + 0.25 * k))


def speckle(im, r, k):
    draw = ImageDraw.Draw(im)
    for _ in range(round(300 + 2500 * k)):
        x, y = r.randrange(im.width), r.randrange(im.height)
        draw.rectangle((x, y, x + 1, y + 1), fill=r.choice(("black", "white")))
    return im


DEFECTS = {"ruido": noise, "desenfoque": blur, "manchas": stains, "poco contraste": pale, "invertida": inverted, "sombra del lomo": shadow,
           "amarillenta": yellow, "curvada": curved, "textura": texture, "dorso": bleed, "motas": speckle}


def read(case, data, texts, metric, cer=0.02, wer=0.05):
    """Analiza el escaneo y compara. Si el motor se niega o avisa, no es un error callado."""
    from lnc.motor import convert
    try:
        book = analyze(case, data)
    except convert.BookError as e:
        case.count(f"CER {metric}", len(metrics.loose(" ".join(texts)).replace(" ", "")), len(metrics.loose(" ".join(texts)).replace(" ", "")))
        case.check("lo lee", False, " ".join(texts)[:200], f"BookError: {e}")
        return
    found, _ = metrics.blocks_text(book)
    got = " ".join(t for k, t in found if k in ("p", "heading"))
    wrong, letters, wrong_words, words = metrics.error_rates(" ".join(texts), got)
    case.count(f"CER {metric}", wrong, letters)
    case.count(f"WER {metric}", wrong_words, words)
    case.value("CER", wrong / letters)
    case.count("dibujos falsos en páginas de texto", len({b.page for b in book.blocks if b.kind == "image" and b.keep}
                                                         & {b.page for b in book.blocks if b.kind == "p"}), 1)
    told = bool(book.skipped) or any(b.kind == "image" and b.keep for b in book.blocks)
    case.check("CER", wrong <= cer * letters, f"≤ {cer:.0%} de {letters} letras: {' '.join(texts)[:300]}", f"{wrong / letters:.1%}: {got[:300]}")
    case.check("WER", wrong_words <= wer * words, f"≤ {wer:.0%}", f"{wrong_words / words:.1%}")
    case.check("no pierde media página sin avisar", len(got) > len(" ".join(texts)) * 0.6 or told, len(" ".join(texts)), len(got), critical=True)


@family("ocr", "limpio", "control", weight=1)
def clean(case):
    """Una página bien escaneada, de 72 a 600 ppp."""
    dpi = case.cycle("ppp", (300, 150, 200, 400, 100, 600, 72))
    texts = Prose(case.rng).story(4)
    doc = pages(case, texts)
    case.healthy = dpi >= 150
    read(case, scan([render(p, dpi) for p in doc], (420, 300)), texts, f"a {dpi} ppp", *((0.02, 0.05) if dpi >= 150 else (0.06, 0.15)))


@family("ocr", "inclinada", "media")
def skewed(case):
    """Girada entre 0,5 y 10 grados a cada lado."""
    angle = case.cycle("grados", (1, -2, 3, -5, 0.5, 7, -10, 10, -3, 5)) + case.rng.uniform(-0.3, 0.3)
    texts = Prose(case.rng).story(4)
    doc = pages(case, texts)
    images = [render(p, 200).rotate(angle, Image.Resampling.BICUBIC, expand=False, fillcolor="white") for p in doc]
    bent = "hasta 3°" if abs(angle) < 3.5 else "de 4 a 10°"
    read(case, scan(images, (420, 300)), texts, f"inclinada {bent}", *((0.03, 0.08) if abs(angle) < 3.5 else (0.06, 0.15)))


@family("ocr", "degradada", "difícil")
def degraded(case):
    """Un defecto: ruido, desenfoque, manchas, contraste, inversión, sombra, papel amarillo, curvatura, textura, dorso o motas."""
    name = case.cycle("defecto", tuple(DEFECTS))
    strength = case.cycle("fuerza", (0.2, 0.5, 0.9))
    texts = Prose(case.rng).story(4)
    doc = pages(case, texts)
    images = [DEFECTS[name](render(p, 200), case.rng, strength) for p in doc]
    read(case, scan(images, (420, 300)), texts, name, *((0.03, 0.08) if strength < 0.6 else (0.08, 0.2)))


@family("ocr", "compresion", "media")
def compressed(case):
    """JPEG de calidad 95 a 10."""
    quality = case.cycle("calidad", (95, 75, 50, 30, 20, 10))
    texts = Prose(case.rng).story(4)
    doc = pages(case, texts)
    read(case, scan([render(p, 200) for p in doc], (420, 300), quality), texts, f"JPEG {quality}", *((0.02, 0.05) if quality > 15 else (0.05, 0.12)))


@family("ocr", "confusiones", "difícil")
def confusing(case):
    """I l 1, O 0, rn m, cl d, vv w, ñ, tildes, cifras, fechas y signos."""
    texts = [t if t.endswith((".", "!", "?")) else t + "." for t in case.rng.sample(CONFUSING, 5)]
    texts.append(Prose(case.rng).paragraph(3))  # una página de novela, no cinco renglones sueltos
    doc = pages(case, texts, indent=0, gap=8)
    read(case, scan([render(p, 300) for p in doc], (420, 300)), texts, "letras parecidas", 0.04, 0.12)


@family("ocr", "combinada", "extrema")
def combined(case):
    """Dos a cuatro defectos a la vez, inclinación y compresión."""
    names = case.rng.sample(sorted(DEFECTS), case.cycle("defectos", (2, 3, 4)))
    texts = Prose(case.rng).story(4)
    doc, images = pages(case, texts), []
    angle = case.rng.uniform(-3, 3)
    for name in names:
        case.apply("defecto", name)
    for page in doc:
        im = render(page, case.pick("ppp", (150, 200, 300)))
        for name in names:
            im = DEFECTS[name](im, case.rng, 0.3)
        images.append(im.rotate(angle, Image.Resampling.BICUBIC, fillcolor="white" if "invertida" not in names else "black"))
    read(case, scan(images, (420, 300), case.pick("JPEG", (90, 60, 35))), texts, "varios defectos", 0.1, 0.25)


@family("ocr", "tamano-de-letra", "media")
def letter_size(case):
    """Letra de 6 a 26 puntos."""
    size = case.cycle("puntos", (12, 9, 7, 16, 20, 26, 6))
    texts = Prose(case.rng).story(4 if size < 18 else 2)
    doc = pages(case, texts, size=size)
    read(case, scan([render(p, 200) for p in doc], (420, 300)), texts, f"letra de {'≤ 7' if size <= 7 else '≥ 9'} pt",
         *((0.02, 0.06) if size > 7 else (0.06, 0.15)))


@family("ocr", "mezcla", "media")
def mixed(case):
    """Un libro digital con una página escaneada en medio: su texto entra o se avisa de que falta."""
    prose = Prose(case.rng)
    texts = [prose.story(5) for _ in range(3)]
    docs = [pages(case, t) for t in texts]
    middle = scan([render(p, 200) for p in docs[1]], (420, 300))
    out = pymupdf.open()
    out.insert_pdf(docs[0])
    with pymupdf.open("pdf", middle) as sheet:
        out.insert_pdf(sheet)
    out.insert_pdf(docs[2])
    book = analyze(case, out.tobytes(deflate=True))
    got = " ".join(t for _, t in metrics.blocks_text(book)[0])
    for n in (0, 2):
        case.check("lo digital sale igual", texts[n][0][:40] in got, texts[n][0][:40], got[:200], critical=True)
    shown = sum(b.kind == "image" for b in book.blocks)
    case.check("la escaneada no desaparece", texts[1][1][:25] in got or shown or book.skipped, "texto, imagen o aviso",
               f"{len(book.blocks)} bloques, {shown} imágenes, {book.skipped}", critical=True)


@family("ocr", "pagina-con-dibujo", "media", weight=0.5)
def drawing_and_text(case):
    """Páginas escaneadas de solo texto, de solo dibujo y de texto con dibujo, sin texto dentro del PDF o con él invisible: cada
    dibujo sale una vez, en su página, y ninguna página de texto sale además como ilustración."""
    prose, layer = Prose(case.rng), case.cycle("capa de texto", ("sin ella", "invisible", "debajo de la imagen"))
    kinds = ["texto", *case.rng.sample(["texto", "dibujo", "texto y dibujo", "texto y dibujo"], 4), "texto"]
    out, texts = pymupdf.open(), []
    box = pymupdf.Rect(90, 330, 90 + case.pick("ancho del dibujo", (110, 180, 240)), 560)
    for kind in kinds:
        plain = pymupdf.open()
        page = plain.new_page(width=420, height=595)
        art = picture(case.rng, 300, 300)
        lines = []
        if kind != "dibujo":
            p = Paper(Look(**{**PAGE, "font": "serif", "height": 320}))
            story = prose.story(4, 0)
            p.book([Item("p", t) for t in story])
            page = plain[0]
            page.show_pdf_page(pymupdf.Rect(0, 0, 420, 320), p.doc, 0)
            lines = [(s["origin"], s["text"], s["size"]) for b in p.doc[0].get_text("dict")["blocks"] for ln in b.get("lines", []) for s in ln["spans"]]
            texts.append(p.doc[0].get_text())
        if kind != "texto":
            page.insert_image(box if lines else pymupdf.Rect(30, 40, 390, 560), stream=art, keep_proportion=False)
        sheet = out.new_page(width=420, height=595)
        photo = page.get_pixmap(dpi=150, alpha=False).tobytes("jpg", jpg_quality=85)
        if layer == "invisible":
            sheet.insert_image(sheet.rect, stream=photo)
        for spot, text, size in lines if layer != "sin ella" else ():
            sheet.insert_text(spot, text, fontsize=size, fontname="tiro", render_mode=3 if layer == "invisible" else 0)
        if layer != "invisible":
            sheet.insert_image(sheet.rect, stream=photo)
        case.apply("página", kind)
    book = analyze(case, out.tobytes(deflate=True))
    got = " ".join(t for _, t in metrics.blocks_text(book)[0])
    wrong, letters, _, _ = metrics.error_rates(" ".join(texts), got)
    case.check("texto", wrong <= 0.03 * letters, " ".join(texts)[:300], f"{wrong / letters:.1%}: {got[:300]}", critical=True)
    wanted = [n + 1 for n, kind in enumerate(kinds) if kind != "texto"]
    shown = [b.page for b in book.blocks if b.kind == "image" and b.keep]
    offered = [b.page for b in book.blocks if b.kind == "image"]
    case.count("dibujos conservados", len(set(shown) & set(wanted)), len(wanted))
    case.count("dibujos conservados o recuperables", len(set(offered) & set(wanted)), len(wanted))
    case.check("ningún dibujo desaparece", set(wanted) <= set(offered), wanted, offered, critical=True)
    case.check("ninguna página de texto sale además como ilustración", set(offered) <= set(wanted), wanted, offered)
    # uno de 110 puntos queda por debajo del 15 % de la hoja: se aparta para recuperarlo, como en un PDF digital
    case.check("los grandes, puestos en el libro", box.width < 120 or shown == wanted, wanted, shown)


@family("ocr", "otros-idiomas", "media", lang="varios", variants=3)
def other_languages(case):
    """Inglés, japonés y coreano escaneados. Sus modelos no van con la aplicación: el caso los busca en la carpeta de
    LNC_OCR_MODELS y, sin ellos, queda bloqueado. Solo cuenta con el modelo oficial, comprobado con su SHA-256."""
    from lnc.motor import ocr
    from lnc.motor.convert.pdf_ocr import OCR_DIR
    from lnc.motor.ocr import languages, reading
    code = case.cycle("idioma", ("eng", "jpn", "kor"))
    folders = [Path(p) for p in (os.environ.get("LNC_OCR_MODELS"), OCR_DIR) if p]
    where = next((f for f in folders if (f / f"{code}.traineddata").is_file()), None)
    if code not in languages.SHA256:
        case.blocked(f"la aplicación no ofrece este idioma: no hay modelo {code} fijado con su SHA-256")
    if where is None:
        case.blocked(f"falta tessdata/{code}.traineddata: la aplicación solo trae el español")
    if hashlib.sha256((where / f"{code}.traineddata").read_bytes()).hexdigest() != languages.SHA256[code]:
        case.blocked(f"{code}.traineddata no es el modelo oficial")
    lang, texts, font = {"eng": ("en", ENGLISH, "tiro"), "jpn": ("ja", JAPANESE, "japan")}[code]
    lines = case.rng.sample(texts, len(texts))
    with pymupdf.open() as plain:
        page = plain.new_page(width=420, height=300)
        for n, text in enumerate(lines):
            page.insert_text((40, 60 + 24 * n), text, fontsize=13, fontname=font)
        photo = render(page, 200)
    case.content(code, lines)
    settings = ocr.clean_settings({"langs": [lang], "direction": "horizontal"})
    with patch.object(languages, "folder", lambda: where), pymupdf.open(stream=scan([photo], (420, 300)), filetype="pdf") as doc:
        got = reading.text_of(case.engine(reading.read_page, doc[0], settings))
    wrong, letters, _, _ = metrics.error_rates(" ".join(lines), got)
    case.count(f"letras bien leídas: {code}", letters - wrong, letters)
    case.check("texto", wrong <= 0.05 * letters, " ".join(lines), f"{wrong / letters:.1%}: {got}", critical=True)
