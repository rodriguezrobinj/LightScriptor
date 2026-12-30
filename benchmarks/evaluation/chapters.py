"""Capítulos: dónde empieza cada uno, su nivel y el texto de su título, por separado."""
import re
import unicodedata

from benchmarks.core import family
from benchmarks.evaluation import metrics
from benchmarks.evaluation.pdf import analyze
from benchmarks.generators import paper
from benchmarks.generators.paper import Paper, random_look
from benchmarks.generators.text import SHOUTS, Item, Prose

SPECIAL = ("Prólogo", "Epílogo", "Interludio", "Palabras del autor", "Capítulo extra", "Historia corta", "Capítulo final", "Intermedio")
ROMAN = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII")
WORDS = "uno dos tres cuatro cinco seis siete ocho nueve diez once doce".split()


def same(a, b):
    """Dos títulos dicen lo mismo: sin mayúsculas, signos ni espacios, pero con sus acentos y cifras."""
    key = lambda t: "".join(c for c in unicodedata.normalize("NFKC", t).casefold() if c.isalnum())
    return key(a) == key(b)


def judge(case, book, chapters, *, exact=True, name="capítulos"):
    """chapters: [(título, primeras palabras de su texto)]. Un límite acierta si tras él viene el texto de ese capítulo."""
    found = []
    for n, k in enumerate(book.candidates):
        end = book.candidates[n + 1] if n + 1 < len(book.candidates) else len(book.blocks)
        body = next((metrics.visible(b.html) for b in book.blocks[k + 1:end] if b.kind == "p"), "")
        found.append((metrics.visible(book.blocks[k].html) or book.blocks[k].title, body))
    left, hits, named = list(found), 0, 0
    missing = []
    for title, body in chapters:
        spot = next((f for f in left if f[1][:len(body[:30])] == body[:30] and (body or same(f[0], title))), None)
        if spot is None:
            missing.append(title)
            continue
        left.remove(spot)
        hits += 1
        named += same(spot[0], title)
        if not same(spot[0], title):
            case.check(f"{name}: texto del título", not exact, title, spot[0])
    case.count("límites de capítulo: precisión", hits, len(found))
    case.count("límites de capítulo: exhaustividad", hits, len(chapters))
    case.count("título reconocido", named, len(chapters))
    case.check(f"{name}: están todos", not missing, " / ".join(missing), " / ".join(t for t, _ in found))
    case.check(f"{name}: ninguno inventado", not left, " / ".join(t for t, _ in chapters), " / ".join(t for t, _ in left))
    return found


def novel(case, titles, paragraphs=4, style="heading", toc=False, center=False, look=None, extra=None, writer=Paper):
    """PDF con esos títulos y texto detrás de cada uno. extra(paper, n): algo que añadir tras el capítulo n."""
    prose = Prose(case.rng)
    look = look or random_look(case.rng, header="", footer="", heading=case.pick("título (veces el texto)", (1.3, 1.6, 2.0)))
    p, chapters, items = writer(look), [], []
    for n, title in enumerate(titles):
        head = Item("heading", title)
        body = [Item("p", prose.paragraph(3))] + [Item("p", t) for t in prose.story(paragraphs - 1)]
        chapters.append((title, body[0].text))
        items += [head, *body]
        if style == "heading":
            p.heading(head, center=center)
        elif style == "bold":  # del tamaño del texto, en negrita y en página nueva
            p.new_page()
            p.y += look.size * 2
            p.put(look.left, p.y, title, look.size, paper.BOLD[look.font])
            p.outline.append([1, title, p.page.number + 1])
            p.y += look.size * 1.5
        for item in body:
            p.paragraph(item)
        if extra:
            extra(p, n)
    return p.save(case.dir / "x.pdf", toc=toc), chapters, items


def numbered(case, count, label=None):
    prose = Prose(case.rng)
    names = case.rng.sample([prose.title() for _ in range(60)], count)
    return [(label or (lambda n, t: f"Capítulo {n}: {t}"))(n + 1, t) for n, t in enumerate(names)]


@family("chapters", "arabigos", "control")
def arabic(case):
    """«Capítulo 1: Nombre» en letra grande, con o sin marcadores."""
    toc = case.cycle("marcadores", (False, True))
    data, chapters, _ = novel(case, numbered(case, 5), toc=toc, center=case.pick("centrado", (False, True)))
    judge(case, analyze(case, data), chapters)


FORMS = {
    "romanos": lambda n, t: f"Capítulo {ROMAN[n - 1]}: {t}", "palabras": lambda n, t: f"Capítulo {WORDS[n - 1]}: {t}",
    "punto": lambda n, t: f"{n}. {t}", "solo etiqueta": lambda n, t: f"Capítulo {n}", "mayúsculas": lambda n, t: f"CAPÍTULO {n}: {t.upper()}",
    "raya": lambda n, t: f"Capítulo {n} – {t}", "parte": lambda n, t: f"Parte {n}: {t}", "inglés": lambda n, t: f"Chapter {n}: {t}",
    "decimal": lambda n, t: f"Capítulo {n / 2 + 0.5:g}: {t}", "desde cero": lambda n, t: f"Capítulo {n - 1}: {t}",
    "negativo": lambda n, t: f"Capítulo {n - 2}: {t}", "acto": lambda n, t: f"Acto {n}: {t}", "sin número": lambda n, t: t,
    "extra": lambda n, t: f"EX {n:02d}: {t}", "arco": lambda n, t: f"Arco {n}: {t}", "corchetes": lambda n, t: f"[Capítulo {n}] {t}",
}


@family("chapters", "numeracion", "media", variants=2000)
def numbering(case):
    """Dieciséis maneras de numerar, con y sin marcadores."""
    form = case.cycle("numeración", tuple(FORMS))
    toc = case.cycle("marcadores", (False,) * len(FORMS) + (True,) * len(FORMS))
    data, chapters, _ = novel(case, numbered(case, 5, FORMS[form]), toc=toc)
    judge(case, analyze(case, data), chapters)


@family("chapters", "especiales", "media")
def special(case):
    """Prólogo, interludios, extras y epílogos entre los capítulos numerados."""
    titles = numbered(case, 4)
    first, middle, last = case.rng.sample(SPECIAL, 3)
    titles = [first, *titles[:2], middle, *titles[2:], last]
    data, chapters, _ = novel(case, titles, toc=case.cycle("marcadores", (False, True)))
    case.apply("especiales", f"{first}, {middle}, {last}")
    judge(case, analyze(case, data), chapters)


@family("chapters", "japones", "difícil", "ja", variants=600)
def japanese(case):
    """プロローグ, 第十二章, 幕間 y エピローグ con texto japonés."""
    from benchmarks.evaluation.pdf import CJK, cjk_lines
    import pymupdf
    numbers = "一二三四五六七八九十"
    titles = ["プロローグ", *(f"第{numbers[n]}章　{t}" for n, t in enumerate(case.rng.sample(("銀の鍵", "雪の夜", "時計塔", "旅立ち", "約束"), 3))),
              "幕間", f"第十{numbers[case.rng.randrange(4)]}章", "エピローグ"]
    doc, chapters = pymupdf.open(), []
    for title in titles:
        page, y = doc.new_page(), 90
        page.insert_text((72, y), title, fontsize=20, fontname="japan")
        y += 44
        for n in range(5):
            text = "".join(case.rng.choice(CJK["ja"]) for _ in range(4))
            if not n:
                chapters.append((title, "　" + text))
            for row in cjk_lines("　" + text, 36):
                page.insert_text((72, y), row, fontsize=12, fontname="japan")
                y += 19
    if case.cycle("marcadores", (False, True)):
        doc.set_toc([[1, t, n + 1] for n, t in enumerate(titles)])
    book = analyze(case, doc.tobytes(garbage=1, deflate=True))
    strip = [(t, b.strip()[:20]) for t, b in chapters]
    for b in book.blocks:  # la comparación mira el principio del texto: los espacios de unión se juzgan en pdf.asiatico
        b.html = b.html.strip()
    judge(case, book, strip)


@family("chapters", "titulo-en-dos-lineas", "media")
def two_lines(case):
    """La etiqueta en una línea y el nombre en la siguiente, o un nombre tan largo que se parte."""
    kind = case.cycle("título", ("etiqueta y nombre", "nombre largo"))
    if kind == "nombre largo":
        prose = Prose(case.rng)
        titles = [f"Capítulo {n}: {prose.clause()} {prose.rng.choice(('y otros cuentos del camino', 'o el arte de no volver'))}" for n in range(1, 5)]
        data, chapters, _ = novel(case, titles, toc=False)
    else:
        class Split(Paper):
            def heading(self, item, **options):
                label, name = item.text.split(": ", 1)
                k = self.look
                self.new_page()
                self.y += 30
                self.put(k.left, self.y, label, k.size * k.heading, "bold")
                self.y += k.size * k.heading * 1.5
                self.put(k.left, self.y, name, k.size * k.heading, "bold")
                self.y += k.size * 2
        data, chapters, _ = novel(case, numbered(case, 5), writer=Split)
    judge(case, analyze(case, data), chapters)


@family("chapters", "a-media-pagina", "media")
def midpage(case):
    """Capítulos seguidos, sin salto de página."""
    look = random_look(case.rng, header="", footer="", break_before_heading=False)
    data, chapters, _ = novel(case, numbered(case, 6), look=look, toc=case.cycle("marcadores", (False, True)))
    judge(case, analyze(case, data), chapters)


@family("chapters", "negrita-del-cuerpo", "difícil")
def bold_titles(case):
    """Título del mismo tamaño que el texto, solo en negrita, en página nueva."""
    data, chapters, _ = novel(case, numbered(case, 5), style="bold", toc=case.cycle("marcadores", (False, True)))
    judge(case, analyze(case, data), chapters)


@family("chapters", "indice-impreso", "media")
def printed_contents(case):
    """Página «Contenido» con puntos y números: no es texto del libro ni crea capítulos."""
    titles = numbered(case, 6)

    class Contents(Paper):
        def heading(self, item, **options):
            if self.page is None:
                k = self.look
                self.new_page()
                self.y += 20
                self.put(k.left, self.y, "Contenido", k.size * k.heading, "bold")
                for n, title in enumerate(titles):
                    self.y += k.size * 2
                    dots = "." * 20
                    self.put(k.left, self.y, f"{title} {dots} {n + 2}", k.size, k.font)
            return super().heading(item, **options)
    data, chapters, _ = novel(case, titles, writer=Contents)
    judge(case, analyze(case, data), chapters)


@family("chapters", "marcadores-equivocados", "extrema")
def wrong_bookmarks(case):
    """Marcadores corridos una página, con otro nombre o a páginas sin capítulo: mandan los títulos que se ven."""
    kind = case.cycle("marcadores", ("corridos", "genéricos", "de más", "falta uno"))
    titles = numbered(case, 5)
    data, chapters, _ = novel(case, titles, paragraphs=12, toc=True)
    import pymupdf
    doc = pymupdf.open("pdf", data)
    toc = doc.get_toc()
    if kind == "corridos":
        toc = [[lvl, t, min(len(doc), page + 1)] for lvl, t, page in toc]
    elif kind == "genéricos":
        toc = [[1, f"Página {page}", page] for _, _, page in toc]
    elif kind == "de más":
        toc = sorted([*toc, [1, "Publicidad", 2]], key=lambda e: e[2])
        toc = [e for e in toc if e[2] <= len(doc)]
    else:
        del toc[2]
    doc.set_toc(toc)
    judge(case, analyze(case, doc.tobytes()), chapters)


@family("chapters", "numeros-raros", "difícil")
def odd_numbers(case):
    """Capítulo repetido, saltado o que reinicia la cuenta en un recopilatorio: se respetan tal como están."""
    kind = case.cycle("rareza", ("duplicado", "salto", "reinicio", "salto grande"))
    numbers = {"duplicado": (1, 2, 2, 3, 4), "salto": (1, 2, 4, 5, 6), "reinicio": (1, 2, 3, 1, 2), "salto grande": (1, 2, 30, 31, 32)}[kind]
    prose = Prose(case.rng)
    names = case.rng.sample(sorted({prose.title() for _ in range(60)}), 5)
    data, chapters, _ = novel(case, [f"Capítulo {n}: {t}" for n, t in zip(numbers, names)], toc=case.pick("marcadores", (False, True)))
    judge(case, analyze(case, data), chapters)


@family("chapters", "trampas", "difícil")
def traps(case):
    """Gritos centrados y grandes, separadores, letreros en mayúsculas y menciones a «el capítulo 3»: no son capítulos."""
    prose, r = Prose(case.rng), case.rng
    kind = case.cycle("trampa", ("grito", "letrero", "mención", "mayúsculas", "hora y lugar", "cifra sola"))

    def trap(p, n):
        k = p.look
        if n not in (1, 3):
            return
        text, size, align = {
            "grito": (f"¡{r.choice(SHOUTS).upper()}!", k.size * 1.35, "center"), "letrero": ("POSADA DEL CIERVO", k.size, "center"),
            "mención": ("Capítulo 3 del reglamento, decía la hoja que nadie había leído.", k.size, ""),
            "mayúsculas": ("NADIE SALE VIVO DE AQUÍ", k.size, ""), "hora y lugar": ("Puerto viejo, 22:40", k.size, ""),
            "cifra sola": (str(r.randrange(100, 999)), k.size, "center")}[kind]
        p.paragraph(Item("p", text, align), size=size)
        for _ in range(2):
            p.paragraph(Item("p", prose.paragraph(3)))
    data, chapters, _ = novel(case, numbered(case, 5), extra=trap)
    judge(case, analyze(case, data), chapters)


@family("chapters", "titulo-dibujado", "difícil", variants=4000, weight=0.3)
def drawn_title(case):
    """El título es una imagen sin texto: se lee con OCR o queda el hueco avisado."""
    from lnc.motor import convert
    titles, drawn = numbered(case, 5), case.rng.randrange(1, 4)
    how = case.cycle("dibujo", ("franja", "página entera"))
    import io
    import pymupdf
    from PIL import Image, ImageDraw, ImageFont

    class Drawn(Paper):
        count = 0

        def heading(self, item, **options):
            self.count += 1
            if self.count - 1 != drawn:
                return super().heading(item, **options)
            self.new_page()
            size = (900, 140) if how == "franja" else (900, 1270)
            image = Image.new("RGB", size, "white")
            pen, font = ImageDraw.Draw(image), ImageFont.truetype(paper.font_file("bold"), 48)
            pen.text((size[0] / 2, size[1] / 2), item.text, fill=(25, 25, 60), font=font, anchor="mm")
            out = io.BytesIO()
            image.save(out, "PNG")
            k = self.look
            if how == "franja":
                self.page.insert_image(pymupdf.Rect(k.left, 80, k.width - k.right, 80 + (k.width - k.left - k.right) * 140 / 900),
                                       stream=out.getvalue())
                self.y = 170
            else:
                self.page.insert_image(self.page.rect, stream=out.getvalue())
                self.new_page()
    data, chapters, _ = novel(case, titles, writer=Drawn)
    book = analyze(case, data)
    names = [metrics.visible(book.blocks[k].html) for k in book.candidates]
    number = re.search(r"\d+", titles[drawn])[0]
    there = any(re.search(rf"\b{number}\b", t) for t in names)
    gap = [i for i in convert.quality_report(book) if i.kind == "gap"]
    case.count("título dibujado recuperado", there, 1)
    case.check("está o se avisa del hueco", there or gap, titles[drawn], " / ".join(names))
    case.check("ninguno inventado", len(names) <= len(titles), len(titles), " / ".join(names))


@family("chapters", "subtitulos", "difícil")
def subtitles(case):
    """Capítulos con partes dentro («Parte 1»): los capítulos se distinguen de sus apartados."""
    toc = case.cycle("marcadores de dos niveles", (False, True))
    prose = Prose(case.rng)

    def inner(p, n):
        k = p.look
        for part in (1, 2):
            p.y += k.size
            p.put(k.left, p.y + k.size, f"Parte {part}", k.size * 1.15, paper.BOLD[k.font])
            p.outline.append([2, f"Parte {part}", p.page.number + 1])
            p.y += k.size * 2
            for _ in range(2):
                p.paragraph(Item("p", prose.paragraph(3)))
    look = random_look(case.rng, header="", footer="", heading=1.8, height=1100)
    data, chapters, _ = novel(case, numbered(case, 4), extra=inner, toc=toc, look=look)
    judge(case, analyze(case, data), chapters)
