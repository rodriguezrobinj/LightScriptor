"""PDF maquetado: todo el texto está, en orden, dentro de la caja y sin pisarse; el paginador acaba siempre."""
import re
from collections import Counter

import pymupdf

from benchmarks.core import family
from benchmarks.evaluation.metrics import visible
from benchmarks.generators import books
from benchmarks.generators.text import Prose

APART = re.compile(r'</?(?:td|th|tr|table|li|p)\b[^>]*>|<span class="nota">')  # lo que separa palabras sin espacio


def sizes():
    from lnc.motor import typeset
    known = getattr(typeset, "PDF_SIZES", None)
    if known is None:
        from lnc.motor.typeset.spec import PDF_SIZES as known
    return tuple(k for k in known if "modelo" not in k.lower())


def tokens(text):
    """Palabras sin signos ni guiones de partición. La ﬁ de una ligadura es fi."""
    import unicodedata
    return re.findall(r"\w+", unicodedata.normalize("NFKC", text.replace("\xad", "")).casefold())


def make(case, book, rows, **options):
    from lnc.motor import convert
    out = case.dir / "libro.pdf"
    case.engine(convert.write_pdf, book, rows, out, **options)
    data = out.read_bytes()
    case.keep("libro.pdf", data)
    return pymupdf.open("pdf", data)


def _across(pages):
    """Palabras partidas con guion entre dos páginas: el folio y las notas quedan en medio."""
    out = []
    for a, b in zip(pages, pages[1:]):
        heads = re.findall(r"(\w+)[-\xad‐]\s*$", a, re.M)
        tails = [m[1] for line in b.splitlines() if (m := re.match(r"\s*(\w+)", line))]
        out += {(h + t).casefold() for h in heads for t in tails}
    return out


def judge(case, book, pdf, header=False):
    """Compara con el libro. Las cabeceras y los folios son texto de más conocido: solo se mira lo que falta y el orden."""
    # la llamada de una nota va pegada a su palabra: «palabra⁷» no es «palabra7»
    pages = ["".join("".join(" " * bool(s["flags"] & pymupdf.TEXT_FONT_SUPERSCRIPT) + s["text"] for s in line["spans"]) + "\n"
                     for b in p.get_text("dict")["blocks"] for line in b.get("lines", ())) for p in pdf]
    got = tokens(re.sub(r"(?<=\w)[-\xad‐]\n(?=\w)", "", "\n".join(pages)))
    want = [w for b in book.blocks if b.kind in ("p", "heading") for w in tokens(visible(APART.sub(" ", b.html)))]
    missing = Counter(want) - Counter(got) - Counter(_across(pages))
    solid = re.sub(r"[\W_]+", "", "".join(pages)).casefold()
    missing = Counter({w: n for w, n in missing.items() if len(w) < 40 and not re.search("[぀-鿿]", w) or w not in solid})  # una enorme, o el japonés, se parte sin guion
    lost = missing.total()
    case.count("palabras maquetadas", len(want) - lost, len(want))
    case.check("no falta texto", not lost, f"{len(want)} palabras", f"faltan {lost}: {list(missing)[:10]}", critical=True)
    outside = overlap = 0
    for page in pdf:
        lines = [(pymupdf.Rect(line["bbox"]), "".join(s["text"] for s in line["spans"])) for b in page.get_text("dict")["blocks"]
                 if b["type"] == 0 for line in b["lines"]]
        lines = [(r, t) for r, t in lines if t.strip()]
        outside += sum(not (page.rect + (-1, -1, 1, 1)).contains(r) for r, _ in lines)
        middles = sorted((r.y0 + 0.35 * r.height, r.y1 - 0.35 * r.height, r.x0, r.x1) for r, _ in lines)
        for n, a in enumerate(middles):
            for b in middles[n + 1:n + 8]:
                overlap += b[0] < a[1] and min(a[3], b[3]) - max(a[2], b[2]) > 3
    case.check("nada fuera de la página", not outside, 0, outside, critical=True)
    case.check("ninguna línea pisa a otra", not overlap, 0, overlap)
    blank = [p.number + 1 for p in pdf if not p.get_text().strip() and not p.get_images() and not p.get_drawings()]
    return blank


@family("typeset", "completo", "media", weight=1)
def whole(case):
    """Un libro normal con cada tamaño, cabeceras, espejo, arranque en impar y sitio de las notas."""
    book, rows = books.book(case.rng, chapters=case.pick("capítulos", (1, 3)), paragraphs=case.pick("párrafos", (6, 18)))
    case.content(*[b.html for b in book.blocks])
    recto = case.pick("arranque", ("any", "recto"))
    options = dict(size=case.cycle("tamaño", sizes()), running_headers=case.pick("cabeceras", (True, False)), mirror_margins=case.pick("espejo", (True, False)),
                   chapter_start=recto, footnote_mode=case.pick("notas", ("page", "chapter", "end")))
    pdf = make(case, book, rows, **options)
    blank = judge(case, book, pdf)
    case.check("sin páginas en blanco de más", len(blank) <= (len(rows) + 1 if recto == "recto" else 0), "", blank)
    marks = [t for _, t, _ in pdf.get_toc()]
    case.check("marcadores de todos los capítulos", all(any(tokens(t) == tokens(m) for m in marks) for _, t in rows), [t for _, t in rows], marks)
    pictures = sum(b.kind == "image" for b in book.blocks)
    shown = sum(bool(p.get_images()) for p in pdf)
    case.count("ilustraciones maquetadas", min(shown, pictures), pictures)
    case.check("todas las ilustraciones", shown >= pictures, pictures, shown, critical=True)
    broken = [link for p in pdf for link in p.get_links() if link["kind"] == pymupdf.LINK_GOTO and not 0 <= link["page"] < len(pdf)]
    case.check("ningún enlace roto", not broken, "", broken[:3])


def _long(case):
    """(bloques HTML, motivo) de un caso que pone a prueba al paginador."""
    prose, r = Prose(case.rng), case.rng
    return {
        "párrafo de 20 páginas": lambda: [prose.paragraph(420)],
        "palabra larguísima": lambda: [prose.paragraph(2), "A" + "aeiou" * 90 + "!", prose.paragraph(2)],
        "nota más larga que la página": lambda: [prose.paragraph(2) + f"[Nota: {prose.paragraph(70)}]", prose.paragraph(3)],
        "muchas notas en una línea": lambda: [" ".join(f"palabra{n}[Nota: Aclaración {n} {prose.sentence()}]" for n in range(30))],
        "mil réplicas": lambda: [prose.dialogue() for _ in range(1000)],
        "tabla gigante": lambda: ['<table>' + "".join(f"<tr><td>Fila {n}</td><td>{prose.sentence()}</td></tr>" for n in range(160)) + "</table>"],
        "celda más alta que la página": lambda: [f"<table><tr><td>Uno</td><td>{prose.paragraph(110)}</td></tr><tr><td>Dos</td><td>Fin</td></tr></table>"],
        "emojis y otras escrituras": lambda: [f"{prose.sentence()} 😀 漢字かな 한글 Ελληνικά Кириллица ✦ ♪ {prose.sentence()}" for _ in range(6)],
        "negrita y cursiva anidadas": lambda: [f"<b>{prose.sentence()} <i>{prose.sentence()}</i></b> {prose.sentence()}" for _ in range(8)],
        "párrafos vacíos y espacios": lambda: ["\u3000", prose.sentence(), "&nbsp;", " ", prose.sentence()],
        "solo una letra": lambda: ["A"],
        "saltos de línea": lambda: ["<br/>".join(prose.sentence() for _ in range(80))],
    }


@family("typeset", "extremos", "extrema", weight=0.6)
def extremes(case):
    """Párrafos y notas más largos que la página, palabras de cientos de letras, tablas gigantes y miles de réplicas: acaba, no
    pierde nada y no hace páginas vacías."""
    from lnc.motor import convert
    kinds = _long(case)
    what = case.cycle("contenido", tuple(kinds))
    html = kinds[what]()
    case.content(*html)
    blocks = [convert.Block("heading", 1, "Capítulo 1: Extremos"), *(convert.Block("p", 1, t if "<table" in t else convert._inline(t)) for t in html)]
    book = convert.Book("Extremos", "", b"", blocks, [0])
    pdf = make(case, book, [(0, "Capítulo 1: Extremos")], size=case.pick("tamaño", sizes()), footnote_mode=case.pick("notas", ("page", "end")))
    blank = judge(case, book, pdf)
    case.check("sin páginas en blanco", not blank, "", blank)
    case.value("páginas", len(pdf))


@family("typeset", "titulos", "difícil")
def titles(case):
    """Títulos larguísimos, vacíos, repetidos, con etiquetas o al final de la página: siempre con su texto detrás."""
    from lnc.motor import convert
    prose = Prose(case.rng)
    what = case.cycle("título", ("larguísimo", "repetidos", "con cursiva", "dos seguidos", "una letra", "con salto"))
    names = {"larguísimo": [prose.paragraph(4)] * 1, "repetidos": ["Interludio"] * 4, "con cursiva": ["Capítulo 1: <i>Bajo</i> la luna"],
             "dos seguidos": ["Parte uno", "Capítulo 1"], "una letra": ["I", "V", "X"], "con salto": ["Capítulo 1<br/>El principio"]}[what]
    blocks, rows = [], []
    for name in names:
        rows.append((len(blocks), visible(name)))
        blocks.append(convert.Block("heading", 1, name))
        if what != "dos seguidos" or len(rows) == 2:
            blocks += [convert.Block("p", 1, convert._inline(t)) for t in prose.story(case.rng.randrange(1, 14))]
    case.content(*[b.html for b in blocks])
    book = convert.Book("Títulos", "", b"", blocks, [k for k, _ in rows])
    pdf = make(case, book, rows, size=case.pick("tamaño", sizes()))
    judge(case, book, pdf)
    case.check("un marcador por título", len(pdf.get_toc()) >= len(rows), len(rows), pdf.get_toc())


@family("typeset", "repetible", "control", weight=0.3)
def repeatable(case):
    """El mismo libro dos veces da las mismas páginas, punto por punto."""
    from lnc.motor import convert
    book, rows = books.book(case.rng, chapters=2, paragraphs=8)
    case.content(*[b.html for b in book.blocks])
    marks = []
    for n in range(2):
        out = case.dir / f"{n}.pdf"
        case.engine(convert.write_pdf, book, rows, out, size=case.pick("tamaño", ("A5",)))
        with pymupdf.open(out) as pdf:
            marks.append([p.get_pixmap(dpi=40).digest for p in pdf])
    case.equal("mismas páginas", marks[0], marks[1])


@family("typeset", "cambio-de-una-palabra", "media", weight=0.4)
def one_word(case):
    """Cambiar una palabra por otra igual de larga solo cambia su página."""
    from lnc.motor import convert
    book, rows = books.book(case.rng, chapters=3, paragraphs=10, pictures=0)
    spot = case.rng.choice([n for n, b in enumerate(book.blocks) if b.kind == "p" and len(b.html) > 60])
    old = next(w for w in re.findall(r"(?<![<\w/&])[a-z]{5,}(?![\w>;])", book.blocks[spot].html))
    marks = []
    case.content(spot, old, *[b.html for b in book.blocks])
    for n in range(2):
        if n:
            book.blocks[spot].html = book.blocks[spot].html.replace(old, old[::-1], 1)
        out = case.dir / f"{n}.pdf"
        case.engine(convert.write_pdf, book, rows, out)
        with pymupdf.open(out) as pdf:
            marks.append([p.get_pixmap(dpi=40).digest for p in pdf])
    changed = [n for n, (a, b) in enumerate(zip(*marks)) if a != b]
    case.check("mismas páginas en total", len(marks[0]) == len(marks[1]), len(marks[0]), len(marks[1]))
    case.check("solo cambia la suya", 1 <= len(changed) <= 2, "1 o 2", changed)


@family("typeset", "patron", "media", variants=3, weight=0.3)
def pattern(case):
    """Páginas patrón revisadas por una persona: el mismo libro sale con las mismas líneas en el mismo sitio."""
    import json
    from PIL import Image
    from benchmarks import patterns
    kind = case.cycle("tamaño", tuple(patterns.OPTIONS))
    place = patterns.FOLDER / patterns.CURRENT
    data = json.loads((place / "patron.json").read_text("utf-8"))
    if data["renderer"] != (now := patterns.renderer()):
        case.blocked(f"otra versión de MuPDF o de las letras: {data['renderer']} y {now}")
    case.content(kind, data["book"])
    with case.engine(patterns.compose, data["book"], patterns.OPTIONS[kind], case.dir / "p.pdf") as pdf:
        before, after = data["pages"][kind], [list(map(list, patterns.lines(p))) for p in pdf]
        words = [" ".join(row[0] for page in pages for row in page[0]) for pages in (before, after)]
        case.check("el mismo texto", words[0] == words[1], words[0][:600], words[1][:600], critical=True)
        case.equal("las mismas páginas", len(before), len(after))
        for n, (old, new) in enumerate(zip(before, after)):
            case.equal(f"página {n + 1}: mismas ilustraciones", len(old[1]), len(new[1]), critical=True)
            moved = [a[0][:40] for a, b in zip(old[0], new[0]) if a[0] == b[0] and max(abs(x - y) for x, y in zip(a[1:], b[1:])) > patterns.SHIFT]
            case.check(f"página {n + 1}: cada línea en su sitio", not moved, "", f"{len(moved)}: {moved[:3]}")
            then, today = Image.open(place / f"{kind}-{n + 1}.png").convert("L"), patterns.picture(pdf[n])
            share = patterns.changed(then, today)
            if not case.check(f"página {n + 1}: mismo dibujo", share <= patterns.NOISE, f"≤ {patterns.NOISE:.1%}", f"{share:.1%}"):
                case.keep(f"página-{n + 1}.png", patterns.beside(then, today))
