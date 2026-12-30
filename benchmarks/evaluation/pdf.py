"""Extracción de texto e imágenes de un PDF: lo que entra en la página tiene que salir una vez, entero y en orden."""
import re
import unicodedata

import pymupdf

from benchmarks.core import family
from benchmarks.evaluation import metrics
from benchmarks.generators import paper
from benchmarks.generators.paper import Look, Paper, random_look
from benchmarks.generators.text import Item, Prose


def analyze(case, data, name="libro.pdf", **options):
    from lnc.motor import convert
    path = case.dir / name
    path.write_bytes(data)
    case.content(data if len(data) < 5_000_000 else len(data))
    case.keep("libro.pdf", data)
    return case.engine(convert.analyze, path, **options)


def texts(items, kinds=("heading", "p")):
    return [i.text for i in items if i.kind in kinds]


def judge_book(case, items, book, **options):
    """Compara todo el texto del libro, títulos incluidos, y cuántas ilustraciones salieron."""
    found, _ = metrics.blocks_text(book)
    d = metrics.judge(case, texts(items), [t for k, t in found if k in ("heading", "p")], **options)
    pictures = sum(i.kind == "image" for i in items)
    if pictures:
        kept = sum(b.kind == "image" and b.keep for b in book.blocks)
        case.count("ilustraciones conservadas", min(kept, pictures), pictures)
        case.check("ilustraciones: no falta ninguna", kept >= pictures, pictures, kept, critical=True)
        case.check("ilustraciones: ninguna de más", kept <= pictures, pictures, kept)
    return d


def small_book(case, chapters=5, paragraphs=5, **look):
    """Libro corto. Con menos de cinco páginas no lleva cabecera ni pie: una franja que no se repite no se puede reconocer."""
    items = Prose(case.rng).book(chapters, paragraphs)
    if chapters < 5:
        look = {"header": "", "footer": "", **look}
    k = random_look(case.rng, **look)
    case.apply("diseño", f"{k.font} {k.size} sangría {k.indent} aire {k.gap} {'justificado' if k.justify else 'suelto'}")
    return items, k


@family("pdf", "limpio", "control")
def clean(case):
    """Libro digital sin defectos: todo el texto, en orden, con sus párrafos."""
    items, look = small_book(case)
    data = Paper(look).book(items).save(case.dir / "x.pdf", toc=case.n % 2 == 0)
    judge_book(case, items, analyze(case, data))


@family("pdf", "imagenes", "control")
def pictures(case):
    """Ilustraciones distintas entre párrafos: salen todas y en su sitio."""
    items, look = small_book(case)
    for at in (3, 9, 16):
        items.insert(at, Item("image", data={"image": paper.picture(case.rng)}))
    book = analyze(case, Paper(look).book(items).save(case.dir / "x.pdf"))
    judge_book(case, items, book)
    order = [b.kind for b in book.blocks if b.kind in ("image", "heading")]
    case.equal("ilustraciones: en su capítulo", [i.kind for i in items if i.kind in ("image", "heading")], order)


@family("pdf", "imagenes-pequenas", "media", variants=40)
def small_pictures(case):
    """Ilustraciones de menos a más tamaño, solas en su página o entre párrafos. Las pequeñas pueden quedar fuera del libro, pero
    apuntadas como descartadas: ninguna desaparece sin rastro."""
    side = case.cycle("lado (pt)", (90, 140, 180, 220, 260))
    alone = case.cycle("sola en su página", (True, False))
    items, look = small_book(case, 3, 4)
    items.insert(3, Item("image", data={"image": paper.picture(case.rng)}))
    p = Paper(look)
    for n, item in enumerate(items):
        if item.kind == "image":
            if alone:
                p.new_page()
            p.picture(item, side, side)
            if alone:
                p.new_page()
        elif item.kind == "heading":
            p.heading(item)
        else:
            p.paragraph(item)
    book = analyze(case, p.save(case.dir / "x.pdf"))
    judge_book(case, [i for i in items if i.kind != "image"], book)
    found = [b for b in book.blocks if b.kind == "image"]
    case.count("ilustraciones pequeñas apuntadas", min(1, len(found)), 1)
    case.check("la ilustración está, o consta como descartada", found, "1 bloque de imagen", "ninguno", critical=True)


@family("pdf", "repeticiones", "control")
def repeats(case):
    """Repeticiones de la narración («No. No. No.», un estribillo, dos réplicas iguales): no son texto duplicado."""
    prose = Prose(case.rng)
    refrain = prose.sentence()
    reply = prose.dialogue(False)
    items = [Item("heading", "Capítulo 1: " + prose.title()), Item("p", refrain), Item("p", prose.paragraph(3)), Item("p", refrain),
             Item("p", reply), Item("p", reply), Item("p", "No. No. No."), Item("p", prose.paragraph(2)), Item("p", refrain)]
    look = random_look(case.rng, header="", footer="")
    judge_book(case, items, analyze(case, Paper(look).book(items).save(case.dir / "x.pdf")))


LIGATURES = {"ffi": "ﬃ", "ffl": "ﬄ", "fi": "ﬁ", "fl": "ﬂ", "ff": "ﬀ"}


@family("pdf", "ligaduras", "fácil")
def ligatures(case):
    """«fi», «fl» y «ff» dibujadas con su ligadura: el libro lleva las letras sueltas."""
    prose = Prose(case.rng)
    words = "fin flor afinado conflicto oficio efluvio difícil reflejo filo flotante afirmó infinito".split()
    items = [Item("heading", "Capítulo 1: El fin")]
    items += [Item("p", f"{prose.sentence()} El {case.rng.choice(words)} y la {case.rng.choice(words)} de {case.rng.choice(words)} "
                        f"seguían allí. {prose.sentence()}") for _ in range(6)]
    drawn = []
    for i in items:
        text = i.text
        for plain, tied in LIGATURES.items():
            text = text.replace(plain, tied)
        drawn.append(Item(i.kind, text))
    if not any("ﬁ" in i.text or "ﬂ" in i.text for i in drawn):
        case.unknown("el texto no lleva ligaduras")
    look = random_look(case.rng, font="liberation", header="", footer="")
    judge_book(case, items, analyze(case, Paper(look).book(drawn).save(case.dir / "x.pdf")))


@family("pdf", "combinantes", "media")
def combining(case):
    """Acentos en dos piezas (e + ´): el texto sale con sus letras acentuadas, no roto."""
    items, look = small_book(case, font="liberation", justify=False)
    drawn = [Item(i.kind, unicodedata.normalize("NFD", i.text)) for i in items]
    book = analyze(case, Paper(look).book(drawn).save(case.dir / "x.pdf"))
    found, _ = metrics.blocks_text(book)
    judged = [unicodedata.normalize("NFC", t) for k, t in found if k in ("heading", "p")]
    metrics.judge(case, texts(items), judged)
    case.check("sale compuesto (NFC)", all(unicodedata.is_normalized("NFC", t) for _, t in found), "NFC", "queda en piezas sueltas")


@family("pdf", "sin-espacios", "difícil")
def missing_spaces(case):
    """El PDF no lleva espacios: cada palabra va en su sitio y el hueco se ve. Las palabras no se pegan."""
    items, look = small_book(case, justify=False)

    class NoSpaces(Paper):
        def write_line(self, x, y, text, size, font, width=0):
            for word in text.split(" "):
                self.put(x, y, word, size, font)
                x += paper.measure(font, word + " ", size)
    judge_book(case, items, analyze(case, NoSpaces(look).book(items).save(case.dir / "x.pdf")))


@family("pdf", "letras-separadas", "difícil")
def spaced_letters(case):
    """Títulos con las letras separadas («C a p í t u l o») por espaciado, no por espacios."""
    items, look = small_book(case, justify=False)
    gap = case.cycle("separación (em)", (0.06, 0.1, 0.15, 0.2))

    class Spaced(Paper):
        def heading(self, item, **options):
            text, self.spread = item.text, True
            try:
                return super().heading(item, **options)
            finally:
                self.spread = False

        def put(self, x, y, text, size, font, color=(0, 0, 0), **options):
            if not getattr(self, "spread", False):
                return super().put(x, y, text, size, font, color, **options)
            for c in text:
                if c != " ":
                    super().put(x, y, c, size, font, color, **options)
                x += paper.measure(font, c, size) + gap * size
            return None
    judge_book(case, items, analyze(case, Spaced(look).book(items).save(case.dir / "x.pdf")))


@family("pdf", "espaciado-cuerpo", "difícil")
def tracked_body(case):
    """Cuerpo con las letras algo separadas para llenar la línea: siguen siendo palabras enteras."""
    items, look = small_book(case, justify=False)
    gap = case.cycle("separación (em)", (0.02, 0.05, 0.08))

    class Tracked(Paper):
        def write_line(self, x, y, text, size, font, width=0):
            for c in text:
                self.put(x, y, c, size, font)
                x += paper.measure(font, c, size) + gap * size
    narrow = Look(**{**look.__dict__, "right": look.right + 60})
    judge_book(case, items, analyze(case, Tracked(narrow).book(items).save(case.dir / "x.pdf")))


@family("pdf", "sin-mapa-unicode", "extrema")
def no_unicode_map(case):
    """Fuente sin mapa a Unicode: no hay manera de saber las letras. O se leen bien, o se dice que no se puede."""
    from lnc.motor.convert import BookError
    items, look = small_book(case, 1, 5)
    p = Paper(look).book(items)
    doc = pymupdf.open("pdf", p.doc.tobytes())
    removed = 0
    for xref in range(1, doc.xref_length()):
        if doc.xref_get_key(xref, "ToUnicode")[0] != "null":
            doc.xref_set_key(xref, "ToUnicode", "null")
            removed += 1
    if not removed:
        case.unknown("el PDF no llevaba mapa que quitar")
    try:
        book = analyze(case, doc.tobytes())
    except BookError as e:
        case.check("error comprensible", len(str(e)) > 20, "", e)
        return
    found, _ = metrics.blocks_text(book)
    d = metrics.compare(texts(items), [t for _, t in found])
    case.count("palabras recuperadas", d.matched, d.truth)
    good = d.matched / d.truth > 0.95
    # un aviso cualquiera (una coma suelta en el galimatías) no dice que la página no se pudo leer
    case.check("texto ilegible, avisado", good or book.skipped, "texto correcto o un aviso", (found[1][1] if len(found) > 1 else "")[:80], critical=True)


@family("pdf", "versalitas", "media")
def small_caps(case):
    """Falsas versalitas: la primera línea en mayúsculas, con la inicial más grande. Una palabra no se parte en dos."""
    prose = Prose(case.rng)
    items = [Item("heading", "Capítulo 1: " + prose.title())] + [Item("p", prose.paragraph(3)) for _ in range(4)]
    look = random_look(case.rng, justify=False, indent=18, gap=0, header="", footer="")
    p = Paper(look)
    p.heading(items[0])
    first = items[1].text.split()
    head = " ".join(first[:3]).upper()
    items[1] = Item("p", head + " " + " ".join(first[3:]))
    x, p.y = look.left, p.y + look.size * look.leading
    for word in head.split():
        p.put(x, p.y, word[0], look.size, look.font)
        x += paper.measure(look.font, word[0], look.size)
        p.put(x, p.y, word[1:], look.size * 0.8, look.font)
        x += paper.measure(look.font, word[1:], look.size * 0.8) + look.size * 0.28
    rest, lines = " ".join(first[3:]), []
    width = look.width - look.left - look.right
    for text, _ in p.wrap(rest, width, x - look.left, look.size, look.font):
        if lines:
            p.y += look.size * look.leading
        p.put(look.left if lines else x, p.y, text, look.size, look.font)
        lines.append(text)
    for item in items[2:]:
        p.paragraph(item)
    found, _ = metrics.blocks_text(analyze(case, p.save(case.dir / "x.pdf")))
    # el motor las guarda como versalitas de verdad (minúsculas con su estilo): aquí las mayúsculas no cuentan
    metrics.judge(case, [t.casefold() for t in texts(items)], [t.casefold() for k, t in found if k in ("heading", "p")])


@family("pdf", "giro", "media")
def rotation(case):
    """Páginas con /Rotate y el contenido puesto derecho para el lector: se leen igual."""
    items, look = small_book(case)
    turn = case.cycle("giro", (90, 180, 270))
    p = Paper(look).book(items)
    out = pymupdf.open()
    for page in p.doc:
        size = (page.rect.height, page.rect.width) if turn in (90, 270) else (page.rect.width, page.rect.height)
        new = out.new_page(width=size[0], height=size[1])
        new.show_pdf_page(new.rect, p.doc, page.number, rotate=turn)
        new.set_rotation(turn)
    judge_book(case, items, analyze(case, out.tobytes()))


@family("pdf", "recorte", "media")
def cropped(case):
    """Caja de recorte desplazada: el texto de fuera del recorte (marcas de imprenta) no es del libro."""
    items, look = small_book(case, header="", footer="")
    p = Paper(look).book(items)
    for page in p.doc:
        page.insert_text((4, 14), "MARCA DE CORTE lunaria.indd", fontsize=7)
        page.set_cropbox(pymupdf.Rect(20, 30, look.width - 20, look.height - 20))
    judge_book(case, items, analyze(case, p.save(case.dir / "x.pdf")))


@family("pdf", "columnas", "difícil")
def columns(case):
    """Dos columnas: primero la izquierda entera y después la derecha."""
    prose = Prose(case.rng)
    shuffle = case.cycle("dibujo", ("en orden", "por filas"))
    look = Look(left=50, right=50, size=10, indent=12, justify=case.n % 4 < 2)
    items = [Item("p", t) for t in prose.story(26, 0.3)]
    middle, draw = look.width / 2, []

    class Columns(Paper):
        side = 0

        def new_page(self):
            if self.page is not None and self.side == 0:
                self.side, self.y = 1, look.top
                return self.page
            self.side = 0
            return super().new_page()

        def put(self, x, y, text, size, font, color=(0, 0, 0), **options):
            draw.append((self.page.number, y, x + (middle - look.left + 12) * self.side, text, size, font))
    narrow = Look(**{**look.__dict__, "right": look.width - middle + 12})
    p = Columns(narrow)
    for item in items:
        p.paragraph(item)
    if shuffle == "por filas":
        draw.sort(key=lambda d: (d[0], round(d[1]), d[2]))
    for page, y, x, text, size, font in draw:
        p.page = p.doc[page]
        Paper.put(p, x, y, text, size, font)
    judge_book(case, items, analyze(case, p.save(case.dir / "x.pdf")))


@family("pdf", "orden-de-dibujo", "media")
def drawing_order(case):
    """Las líneas de cada página se dibujan en desorden: manda el sitio, no el orden del archivo."""
    items, look = small_book(case, 2, 7)
    draw = []

    class Later(Paper):
        def put(self, x, y, text, size, font, color=(0, 0, 0), **options):
            draw.append((self.page.number, x, y, text, size, font))
    p = Later(look).book(items)
    case.rng.shuffle(draw)
    for page, x, y, text, size, font in draw:
        p.page = p.doc[page]
        Paper.put(p, x, y, text, size, font)
    judge_book(case, items, analyze(case, p.save(case.dir / "x.pdf")))


@family("pdf", "marca-de-agua", "media")
def watermark(case):
    """Marca de agua en diagonal o clara detrás del texto de cada página: no se mezcla con las frases."""
    items, look = small_book(case)
    kind = case.cycle("marca", ("diagonal", "clara", "pie girado"))
    p = Paper(look).book(items)
    for page in p.doc:
        if kind == "diagonal":
            at = pymupdf.Point(150, 560)
            page.insert_text(at, "TRADUCCIONES LUNARIA", fontsize=36, color=(0.85, 0.85, 0.85), morph=(at, pymupdf.Matrix(45)),
                             overlay=False)
        elif kind == "clara":
            page.insert_text((120, 420), "lunaria.example", fontsize=48, color=(0.93, 0.93, 0.93), overlay=False)
        else:
            page.insert_text((24, 600), "Descargado de lunaria.example", fontsize=8, rotate=90)
    book = analyze(case, p.save(case.dir / "x.pdf"))
    judge_book(case, items, book)


@family("pdf", "texto-doblado", "difícil")
def doubled(case):
    """Negrita falsa y sombra: el mismo texto dibujado dos veces casi encima. Sale una vez."""
    items, look = small_book(case, justify=False)
    shift = case.cycle("desplazamiento", (0.0, 0.2, 0.4, 0.8))
    where = case.cycle("dónde", ("títulos", "todo", "títulos", "todo", "sombra gris"))

    class Twice(Paper):
        def put(self, x, y, text, size, font, color=(0, 0, 0), **options):
            title = size > look.size * 1.2
            if where == "sombra gris" and title:
                super().put(x + 1, y + 1, text, size, font, (0.7, 0.7, 0.7), **options)
            elif where == "todo" or title:
                super().put(x + shift, y, text, size, font, color, **options)
            super().put(x, y, text, size, font, color, **options)
    judge_book(case, items, analyze(case, Twice(look).book(items).save(case.dir / "x.pdf")))


@family("pdf", "cabeceras-variables", "difícil")
def running_heads(case):
    """Cabecera con el título del capítulo en las páginas impares y el del libro en las pares, y folio pegado."""
    prose = Prose(case.rng)
    items = prose.book(4, 45)
    look = random_look(case.rng, header="", footer="")
    p = Paper(look).book(items)
    chapter, pages = "", {}
    for item, lines in p.placed:
        if item.kind == "heading":
            chapter = item.text
            pages.setdefault(lines[0].page, chapter)
        for line in lines:
            pages.setdefault(line.page, chapter)
    for page in p.doc:
        p.page = page
        head = pages.get(page.number, chapter) if page.number % 2 else "Crónicas de Lunaria"
        p.put(look.left, 40, f"{head}  {page.number + 1}" if case.n % 2 else head, 9, look.font)
        p.put(look.width / 2, look.height - 30, str(page.number + 1), 9, look.font)
    case.apply("folio", "en la cabecera y al pie" if case.n % 2 else "al pie")
    judge_book(case, items, analyze(case, p.save(case.dir / "x.pdf")))


@family("pdf", "paginas-vacias", "fácil")
def blank_pages(case):
    """Hojas en blanco entre capítulos y a mitad de un párrafo: no cortan el texto ni dejan ilustraciones."""
    items, look = small_book(case, 2, 9)
    p = Paper(look).book(items)
    for at in sorted(case.rng.sample(range(1, len(p.doc) + 1), min(2, len(p.doc))), reverse=True):
        p.doc.new_page(at, width=look.width, height=look.height)
    book = analyze(case, p.save(case.dir / "x.pdf"))
    judge_book(case, items, book)
    case.equal("ninguna ilustración inventada", 0, sum(b.kind == "image" and b.keep for b in book.blocks))


@family("pdf", "ocr-invisible", "difícil")
def invisible_text(case):
    """Escaneado con su texto invisible encima: el texto sale una vez, con sus párrafos."""
    items, look = small_book(case, 1, 9, justify=False)
    hidden = []

    class Both(Paper):
        def put(self, x, y, text, size, font, color=(0, 0, 0), **options):
            hidden.append((self.page.number, x, y, text, size, font))
            super().put(x, y, text, size, font, color, **options)
    p = Both(look).book(items)
    scan = pymupdf.open()
    for page in p.doc:
        new = scan.new_page(width=look.width, height=look.height)
        new.insert_image(new.rect, stream=page.get_pixmap(dpi=100).tobytes("jpg"))
    writer = Paper(look, scan)
    for page, x, y, text, size, font in hidden:
        writer.page = scan[page]
        writer.put(x, y, text, size, font, render_mode=3)
    book = analyze(case, writer.save(case.dir / "x.pdf"))
    judge_book(case, items, book)


@family("pdf", "fondo-decorativo", "media")
def background(case):
    """Fondo de página repetido detrás del texto: el texto sale entero y el fondo no se vuelve ilustración."""
    items, look = small_book(case)
    art = paper.picture(case.rng, 300, 424)
    from PIL import Image
    import io
    pale = Image.open(io.BytesIO(art)).convert("RGB").point(lambda v: 225 + v // 9)
    out = io.BytesIO()
    pale.save(out, "PNG")
    p = Paper(look).book(items)
    for page in p.doc:
        page.insert_image(page.rect, stream=out.getvalue(), overlay=False, keep_proportion=False)
    book = analyze(case, p.save(case.dir / "x.pdf"))
    judge_book(case, items, book)


@family("pdf", "danado", "extrema")
def damaged(case):
    """PDF cortado, con el índice estropeado o con basura delante: o sale el libro, o un error que se entiende."""
    from lnc.motor.convert import BookError
    items, look = small_book(case, 2, 6)
    data = Paper(look).book(items).save(case.dir / "x.pdf")
    kind = case.cycle("daño", ("cortado a la mitad", "sin xref", "basura delante", "cortado al 95 %", "vacío", "objeto roto"))
    data = {"cortado a la mitad": data[:len(data) // 2], "sin xref": data[:data.rfind(b"startxref")],
            "basura delante": b"\r\nHTTP/1.1 200 OK\r\n\r\n" + data, "cortado al 95 %": data[:int(len(data) * 0.95)], "vacío": b"",
            "objeto roto": data.replace(b"/Type/Pages", b"/Type/Pagex", 1).replace(b"/Type /Pages", b"/Type /Pagex", 1)}[kind]
    try:
        book = analyze(case, data)
    except BookError as e:
        case.check("error en español y con causa", "PDF" in str(e) and len(str(e)) > 25, "", e)
        return
    found, _ = metrics.blocks_text(book)
    d = metrics.compare(texts(items), [t for k, t in found if k in ("heading", "p")])
    share = d.matched / d.truth
    case.check("si falta texto, se avisa", share > 0.999 or book.skipped, "libro entero o aviso", f"{share:.0%} del texto, sin avisos", critical=True)


CJK = {
    "ja": ("時計台の鐘が鳴ると、町の人々はみな足を止めた。", "雪が降り始めていた。", "「準備はいい？」とミラが聞いた。", "彼は黙って銀の鍵を取り出した。",
           "誰もその名前を知らない。", "窓の外では、風が木々を揺らしている。", "「もう戻れないよ」", "彼女は小さく笑って、手を振った。"),
    "zh": ("鐘聲響起時，鎮上的人都停下了腳步。", "雪開始下了。", "「準備好了嗎？」米拉問。", "他默默地拿出了銀鑰匙。", "沒有人知道那個名字。",
           "窗外的風搖動著樹木。", "「已經回不去了。」", "她輕輕一笑，揮了揮手。"),
    "ko": ("종소리가 울리자 마을 사람들은 모두 걸음을 멈췄다.", "눈이 내리기 시작했다.", "“준비됐어?” 미라가 물었다.", "그는 말없이 은 열쇠를 꺼냈다.",
           "아무도 그 이름을 알지 못한다.", "창밖에서는 바람이 나무를 흔들고 있다.", "“이제 돌아갈 수 없어.”", "그녀는 작게 웃으며 손을 흔들었다."),
}


def cjk_lines(text, count):
    return [text[i:i + count] for i in range(0, len(text), count)]


def squeeze(text):
    """El chino y el japonés no llevan espacios: los que el motor añade al unir líneas se cuentan aparte."""
    return "".join(text.split())


@family("pdf", "asiatico-horizontal", "difícil", "ja/zh/ko")
def cjk(case):
    """Japonés, chino tradicional o coreano en horizontal: todas las letras y ningún espacio metido al unir líneas."""
    lang = case.cycle("idioma", ("ja", "zh", "ko"))
    font = {"ja": "japan", "zh": "china-t", "ko": "korea"}[lang]
    paragraphs = ["".join(case.rng.choice(CJK[lang]) + (" " if lang == "ko" else "") for _ in range(case.rng.randrange(2, 6))).strip()
                  for _ in range(8)]
    doc = pymupdf.open()
    page, y = doc.new_page(), 90
    for text in paragraphs:
        for n, row in enumerate(cjk_lines("　" + text if lang != "ko" else text, 36)):
            if y > 760:
                page, y = doc.new_page(), 90
            page.insert_text((72, y), row, fontsize=12, fontname=font)
            y += 19
        y += 6
    book = analyze(case, doc.tobytes(garbage=1, deflate=True))
    found = [t for k, t in metrics.blocks_text(book)[0] if k in ("heading", "p")]
    truth, got = squeeze("".join(paragraphs)), squeeze("".join(found))
    wrong = metrics.edit_distance(truth, got)
    case.count("letras (CJK)", max(0, len(truth) - wrong), len(truth))
    case.check("no falta ninguna letra", wrong == 0, truth[:200], got[:200], critical=True)
    if lang != "ko":
        case.equal("sin espacios al unir líneas", 0, sum(t.strip("　 ").count(" ") for t in found))
    case.equal("idioma reconocido", lang, book.language[:2])
    case.equal("párrafos", len(paragraphs), len(found))


@family("pdf", "japones-vertical", "extrema", "ja")
def vertical(case):
    """Japonés en columnas de arriba abajo y de derecha a izquierda, con o sin furigana."""
    ruby = case.cycle("furigana", (False, True))
    paragraphs = ["".join(case.rng.choice(CJK["ja"]) for _ in range(case.rng.randrange(2, 5))) for _ in range(6)]
    doc = pymupdf.open()
    page, x = doc.new_page(width=420, height=595), 370
    for text in paragraphs:
        for row in cjk_lines("　" + text, 34):
            if x < 50:
                page, x = doc.new_page(width=420, height=595), 370
            page.insert_text((x, 70), row, fontsize=12, fontname="japan")
            for n, c in enumerate(row):
                if ruby and c == "鐘":
                    page.insert_text((x + 13, 64 + 12 * n), "か", fontsize=6, fontname="japan")
                    page.insert_text((x + 13, 70 + 12 * n), "ね", fontsize=6, fontname="japan")
            x -= 22
    turned = 0
    for xref in range(1, doc.xref_length()):  # la escritura vertical de un PDF es su codificación, «…-V»
        kind, name = doc.xref_get_key(xref, "Encoding")
        if kind == "name" and name.endswith("-H"):
            doc.xref_set_key(xref, "Encoding", name[:-1] + "V")
            turned += 1
    doc = pymupdf.open("pdf", doc.tobytes())
    if not turned or not any(line["wmode"] for b in doc[0].get_text("dict")["blocks"] for line in b.get("lines", [])):
        case.unknown("el PDF no salió en vertical")
    book = analyze(case, doc.tobytes(garbage=1, deflate=True))
    found = [t for k, t in metrics.blocks_text(book)[0] if k in ("heading", "p")]
    # la lectura de un kanji puede salir detrás de él: 鐘（かね）
    truth, got = squeeze("".join(paragraphs)), re.sub("（[ぁ-ん]+）", "", squeeze("".join(found)))
    case.count("letras presentes (vertical)", sum((metrics.Counter(truth) & metrics.Counter(got)).values()), len(truth))
    wrong = metrics.edit_distance(truth, got)
    case.count("letras en orden (vertical)", max(0, len(truth) - wrong), len(truth))
    case.check("se lee en orden o se avisa", wrong <= 0.02 * len(truth) or book.skipped, truth[:120], got[:120], critical=True)


@family("pdf", "varios-idiomas", "media", "es/en/ja")
def mixed(case):
    """Español, inglés y japonés en el mismo párrafo: nada se pierde ni se pega."""
    prose = Prose(case.rng)
    doc = pymupdf.open()
    page, y, truth = doc.new_page(), 90, []
    for _ in range(8):
        ja = case.rng.choice(CJK["ja"]).strip("「」。？")
        text = f"{prose.sentence()} «{ja}» significa «the silver key» en su idioma."
        truth.append(text)
        x = 90
        for word in text.split(" "):
            asian = any(c > "⺀" for c in word)
            width = paper.measure("japan" if asian else "liberation", word, 11)
            if x + width > 523:
                x, y = 72, y + 16
            if y > 760:
                page, y = doc.new_page(), 90
            writer = pymupdf.TextWriter(page.rect)
            writer.append((x, y), word, font=paper.face("japan" if asian else "liberation"), fontsize=11)
            writer.append((x + width, y), " ", font=paper.face("liberation"), fontsize=11)
            writer.write_text(page)
            x += width + paper.measure("liberation", " ", 11)
        y += 16
    book = analyze(case, doc.tobytes(garbage=1, deflate=True))
    found = [t for k, t in metrics.blocks_text(book)[0] if k in ("heading", "p")]
    metrics.judge(case, truth, found)


@family("pdf", "invariante-margenes", "fácil")
def same_words(case):
    """El mismo libro con otros márgenes, letra y tamaño de hoja da las mismas palabras y los mismos párrafos."""
    prose = Prose(case.rng)
    items = prose.book(2, 6)
    results = []
    for _ in range(2):
        look = random_look(case.rng)
        found, _ = metrics.blocks_text(analyze(case, Paper(look).book(items).save(case.dir / "x.pdf")))
        results.append([t for k, t in found if k in ("heading", "p")])
    d = metrics.compare(*results)
    case.check("mismas palabras", not d.lost and not d.added and not d.spaces, " / ".join(d.lost[:5]), " / ".join(d.added[:5]), critical=True)
    case.check("mismos párrafos", d.f1 == 1, "", " ‖ ".join(d.wrong_starts[:5]))
