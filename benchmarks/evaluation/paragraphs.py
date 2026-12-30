"""Límites de párrafo: qué líneas del PDF siguen el párrafo y cuáles abren otro."""
import re

from benchmarks.core import family
from benchmarks.evaluation import metrics
from benchmarks.evaluation.pdf import analyze, texts
from benchmarks.generators import paper
from benchmarks.generators.paper import Look, Paper, random_look
from benchmarks.generators.text import SHOUTS, Item, Prose, capital

PLAIN = {"header": "", "footer": ""}


def judge(case, items, look, min_f1=1.0, writer=Paper, toc=True, **options):
    """Maqueta, analiza y compara. min_f1 por debajo de 1 solo donde la página no trae toda la información."""
    data = writer(look).book(items).save(case.dir / "x.pdf", toc=toc)
    found, _ = metrics.blocks_text(analyze(case, data))
    case.apply("diseño", f"{look.font} {look.size} sangría {look.indent} aire {look.gap} {'justificado' if look.justify else 'suelto'}")
    return metrics.judge(case, texts(items), [t for k, t in found if k in ("heading", "p")], min_f1=min_f1, **options)


def chapter(case, paragraphs, dialogue=0.35):
    prose = Prose(case.rng)
    return [Item("heading", "Capítulo 1: " + prose.title())] + [Item("p", t) for t in prose.story(paragraphs, dialogue)]


def around(case, special, before=4, after=4):
    """special entre narración normal, para que el diseño del libro quede claro."""
    prose = Prose(case.rng)
    return ([Item("heading", "Capítulo 1: " + prose.title())] + [Item("p", prose.paragraph(3)) for _ in range(before)] + special
            + [Item("p", prose.paragraph(3)) for _ in range(after)])


@family("paragraphs", "sangria", "control")
def indented(case):
    """Sangría en cada párrafo, sin aire entre ellos."""
    judge(case, chapter(case, 14), random_look(case.rng, indent=case.pick("sangría", (12, 18, 24, 36)), gap=0, **PLAIN))


@family("paragraphs", "aire", "control")
def spaced(case):
    """Aire entre párrafos, sin sangría."""
    judge(case, chapter(case, 14), random_look(case.rng, indent=0, gap=case.pick("aire", (5, 7, 9, 12)), **PLAIN))


@family("paragraphs", "sin-marcas", "extrema")
def unmarked(case):
    """Justificado, sin sangría ni aire: solo lo dice la última línea corta. Un párrafo que acaba en el margen no se distingue
    del que sigue, así que basta con F1 0,9."""
    judge(case, chapter(case, 16), random_look(case.rng, indent=0, gap=0, justify=True, **PLAIN), min_f1=0.9)


@family("paragraphs", "entre-paginas", "media")
def across_pages(case):
    """Párrafos que siguen en la página siguiente, en hojas pequeñas para que haya muchos."""
    look = random_look(case.rng, width=360, height=case.pick("alto", (300, 360, 420)), left=36, right=36, top=40, bottom=36, **PLAIN)
    judge(case, chapter(case, 14, 0.25), look)


@family("paragraphs", "guiones-de-particion", "media")
def hyphenated(case):
    """Palabras partidas con guion a final de línea y de página: vuelven a ser una."""
    look = random_look(case.rng, width=340, height=420, left=36, right=36, top=40, bottom=36, hyphenate=True, justify=True, **PLAIN)
    judge(case, chapter(case, 12, 0.2), look)


COMPOUNDS = ("medio-elfo", "norte-sur", "teórico-práctico", "franco-japonés", "cazador-recolector", "físico-químico", "ex-capitán",
             "Aoi-chan", "Tomás-san", "anti-magia", "semi-dios", "político-militar", "Ryo-kun", "hombre-lobo")


@family("paragraphs", "guiones-de-compuesto", "difícil")
def compounds(case):
    """Compuestos con guion propio que caen a final de línea: el guion se queda. Muchos de cada línea, para que caigan."""
    prose, r = Prose(case.rng), case.rng
    items = [Item("heading", "Capítulo 1: " + prose.title())]
    for _ in range(8):
        words = prose.paragraph(2).split()
        for _ in range(5):
            words.insert(r.randrange(1, len(words)), r.choice(COMPOUNDS))
        items.append(Item("p", " ".join(words)))

    class Splits(Paper):
        def wrap(self, text, width, first, size, font):
            """Word parte por el guion del compuesto y no añade otro."""
            lines, line, limit = [], "", width - first
            for piece in re.findall(r"[^\s-]+-|\S+", text.replace("- ", "-\u0000 ")):
                glue = "" if line.endswith("-") and self._glued(text, line, piece) else " " if line else ""
                if paper.measure(font, line + glue + piece, size) <= limit:
                    line += glue + piece
                else:
                    lines.append((line, False))
                    line, limit = piece, width
            return [*lines, (line, False)]

        @staticmethod
        def _glued(text, line, piece):
            return line.split(" ")[-1] + piece in text
    judge(case, items, random_look(case.rng, justify=False, **PLAIN), writer=Splits)


@family("paragraphs", "incisos", "media")
def dashes(case):
    """Incisos entre rayas en la narración: una raya a principio de línea no es un diálogo."""
    prose, r = Prose(case.rng), case.rng
    items = [Item("heading", "Capítulo 1: " + prose.title())]
    asides = ("que nadie había visto nunca", "o eso decían todos", "la misma de siempre", "si es que aquello era un camino",
              "y no era la primera vez", "ese era su nombre", "por llamarlo de algún modo")
    for _ in range(12):
        parts = [prose.clause() for _ in range(3)]
        items.append(Item("p", capital(f"{parts[0]} —{r.choice(asides)}—, {parts[1]} —{r.choice(asides)}— y {parts[2]}.")))
    judge(case, items, random_look(case.rng, **PLAIN))


@family("paragraphs", "dialogos", "media")
def dialogues(case):
    """Réplicas cortas seguidas, con y sin acotación."""
    judge(case, chapter(case, 26, 0.9), random_look(case.rng, **PLAIN))


@family("paragraphs", "comillas-a-mitad", "difícil")
def quotes_inside(case):
    """Citas entre comillas dentro del párrafo: una línea que empieza por «“» o «—» puede seguir la anterior."""
    prose, r = Prose(case.rng), case.rng
    left, right = case.cycle("comillas", ("“”", "«»", '""'))
    items = [Item("heading", "Capítulo 1: " + prose.title())]
    for _ in range(12):
        items.append(Item("p", " ".join(part for _ in range(3) for part in (prose.sentence(), f"{left}{prose.reply()}{right}"))))
    judge(case, items, random_look(case.rng, indent=18, gap=0, **PLAIN))


@family("paragraphs", "silencios", "media")
def silences(case):
    """Párrafos de solo puntos suspensivos o una palabra."""
    pieces = ["…", "—…", "—¿…?", "—¡…!", "Silencio.", "Nada.", "—… ¿Y tú?", "……", "No.", "—Ah.", "Uno. Dos. Tres."]
    case.rng.shuffle(pieces)
    items = around(case, [Item("p", t) for t in pieces[:7]])
    judge(case, items, random_look(case.rng, **PLAIN))


@family("paragraphs", "carta", "difícil")
def letter(case):
    """Carta con fecha a la derecha, saludo, cuerpo y firma."""
    prose, r = Prose(case.rng), case.rng
    special = [Item("p", f"{r.randrange(1, 29)} de marzo, año 312", "right"), Item("p", f"Querida {r.choice(('Mira', 'Inés', 'Aoi'))}:"),
               Item("p", prose.paragraph(3)), Item("p", prose.paragraph(2)), Item("p", "Con cariño,", "right"),
               Item("p", r.choice(("Tomás", "Kenji", "Tu hermano mayor")), "right")]
    judge(case, around(case, special), random_look(case.rng, **PLAIN))


@family("paragraphs", "poema", "difícil")
def poem(case):
    """Versos sin sangría entre la prosa: cada uno en su línea."""
    r = case.rng
    verses = ["Bajo la nieve duerme el reloj", "y nadie cuenta ya las horas", "la torre calla, la noche no", "se lleva el viento las palomas",
              "Vuelve la luna sobre el tejado", "vuelve despacio, sin avisar", "lo que perdimos está enterrado", "donde termina de hablar el mar"]
    kind = case.cycle("versos", ("centrados", "a la izquierda"))
    special = [Item("p", v, "center" if kind == "centrados" else "verse") for v in verses[:r.choice((4, 6, 8))]]
    judge(case, around(case, special), random_look(case.rng, **PLAIN))


@family("paragraphs", "mensajes", "media")
def messages(case):
    """Conversación de chat: un mensaje por línea."""
    r = case.rng
    kind = case.cycle("forma", ("nombre", "hora", "usuario"))
    names = ("Mira", "Kenji", "Aoi_99")
    said = ("¿Dónde estás?", "llego en 5 minutos", "ok", "jajaja", "No te muevas de ahí.", "¿Seguro?", "sí", "xD", "Trae la llave",
            "Vale, pero date prisa que hace frío")
    make = {"nombre": lambda: f"{r.choice(names)}: {r.choice(said)}",
            "hora": lambda: f"[{r.randrange(10, 23)}:{r.randrange(10, 59)}] {r.choice(names)}: {r.choice(said)}",
            "usuario": lambda: f"@{r.choice(names).lower()} {r.choice(said)}"}[kind]
    judge(case, around(case, [Item("p", make()) for _ in range(8)]), random_look(case.rng, **PLAIN))


@family("paragraphs", "estadisticas", "difícil")
def stats(case):
    """Ficha de personaje: una característica por línea, con cifras exactas."""
    r = case.rng
    rows = [f"Nombre: {r.choice(('Mira', 'Kenji'))}", f"Nivel: {r.randrange(1, 99)}", f"PV: {r.randrange(10, 900)}/{r.randrange(900, 1200)}",
            f"PM: {r.randrange(1000, 9999)}", f"Fuerza: {r.randrange(5, 99)} (+{r.randrange(1, 9)})", f"Agilidad: {r.randrange(5, 99)}",
            "Habilidades: Sigilo Nv. 3, Fuego Nv. 1", f"Experiencia: {r.randrange(10, 99)},{r.randrange(100, 999)} %"]
    judge(case, around(case, [Item("p", t) for t in rows]), random_look(case.rng, **PLAIN))


@family("paragraphs", "habilidades", "media")
def skills(case):
    """Avisos del sistema entre corchetes o ángulos: enteros y cada uno en su párrafo."""
    r = case.rng
    a, b = case.cycle("signos", ("[]", "<>", "【】", "《》", "〈〉"))
    if a not in "[<":  # las letras latinas del libro no traen esos signos
        case.apply("fuente", "la de MuPDF para los signos")
    names = ("Bola de fuego", "Paso sombrío", "Ojo del halcón", "Curación menor")
    rows = [f"{a}Has obtenido la habilidad «{r.choice(names)}» Nv. {r.randrange(1, 9)}.{b}" for _ in range(3)]
    rows += [f"{a}Has subido al nivel {r.randrange(2, 90)}.{b}", f"{a}{r.choice(names)}{b}"]

    class Brackets(Paper):
        def put(self, x, y, text, size, font, color=(0, 0, 0), render_mode=0):
            for part in re.findall("[【】《》〈〉]|[^【】《》〈〉]+", text):
                used = "japan" if part in "【】《》〈〉" else font
                super().put(x, y, part, size, used, color, render_mode)
                x += paper.measure(used, part, size)
    judge(case, around(case, [Item("p", t) for t in rows]), random_look(case.rng, justify=False, **PLAIN), writer=Brackets)


@family("paragraphs", "onomatopeyas", "media")
def sounds(case):
    """Ruidos en su propio párrafo, en mayúsculas o repetidos: no son títulos ni separadores."""
    pieces = ["¡¡BOOOM!!", "Clac. Clac. Clac.", "¡CRAAASH!", "Tic, tac. Tic, tac.", "¡¡¡GROOOAR!!!", "Shhh…", "PUM.", "Ding-dong.", "¡Zas!"]
    case.rng.shuffle(pieces)
    judge(case, around(case, [Item("p", t) for t in pieces[:6]]), random_look(case.rng, **PLAIN))


@family("paragraphs", "gritos-centrados", "media")
def shouts(case):
    """Gritos centrados del mismo tamaño que el texto: párrafos, no capítulos."""
    special = [Item("p", f"¡{case.rng.choice(SHOUTS).upper()}!", "center") for _ in range(2)]
    items = around(case, special[:1]) + special[1:] + [Item("p", Prose(case.rng).paragraph(3))]
    judge(case, items, random_look(case.rng, **PLAIN))


@family("paragraphs", "ilustracion-en-medio", "difícil")
def picture_between(case):
    """Una lámina a página completa en mitad de un párrafo: la frase sigue detrás. Se admite el corte en la lámina, pero no
    perder texto ni otros cortes."""
    prose = Prose(case.rng)
    look = random_look(case.rng, width=400, height=520, left=40, right=40, top=50, bottom=40, **PLAIN)
    long = " ".join(prose.sentence() for _ in range(26))
    items = [Item("heading", "Capítulo 1: " + prose.title()), Item("p", prose.paragraph(3)), Item("p", long), Item("p", prose.paragraph(2))]
    p = Paper(look).book(items)
    pages = [line.page for line in p.placed[2][1]]
    if pages[0] == pages[-1]:
        case.unknown("el párrafo cupo en una página")
    at = pages[0] + 1
    page = p.doc.new_page(at, width=look.width, height=look.height)
    page.insert_image(page.rect, stream=paper.picture(case.rng, 400, 520))
    book = analyze(case, p.save(case.dir / "x.pdf"))
    found, _ = metrics.blocks_text(book)
    d = metrics.judge(case, texts(items), [t for k, t in found if k in ("heading", "p")], boundaries=False)
    hit, more, less = d.starts
    case.count("límites de párrafo: precisión", hit, hit + more)
    case.count("límites de párrafo: exhaustividad", hit, hit + less)
    case.check("como mucho, el corte de la lámina", more <= 1 and not less, "1 corte de más", " ‖ ".join(d.wrong_starts))
    case.equal("la lámina sigue", 1, sum(b.kind == "image" and b.keep for b in book.blocks), critical=True)
    joined = next((t for _, t in found if long[:40] in t), "")
    case.count("frase unida tras la lámina", joined == long, 1)


@family("paragraphs", "sangria-francesa", "difícil")
def hanging(case):
    """Sangría francesa: la primera línea sale a la izquierda de las demás."""
    step = case.pick("sangría", (14, 20, 28))

    class Hanging(Paper):
        def paragraph(self, item, **changes):
            text, k = item.text, self.look
            if self.page is None:
                self.new_page()
            for n, (row, _) in enumerate(self.wrap(text, k.width - k.left - k.right - step, -step, k.size, k.font)):
                if not self.room(k.size * k.leading):
                    self.new_page()
                self.y += k.size * k.leading
                self.put(k.left + (step if n else 0), self.y, row, k.size, k.font)
    judge(case, chapter(case, 14, 0.2), random_look(case.rng, gap=0, indent=0, justify=False, **PLAIN), writer=Hanging)


@family("paragraphs", "cifras-al-empezar", "media")
def numbers(case):
    """Líneas que empiezan por una cifra o por mayúscula de nombre propio a mitad de frase."""
    prose, r = Prose(case.rng), case.rng
    items = [Item("heading", "Capítulo 1: " + prose.title())]
    for _ in range(10):
        words = prose.paragraph(3).split()
        for _ in range(7):
            words.insert(r.randrange(1, len(words)), r.choice(("Lunaria", "1998", "Nº 7", "Kenji", "3.500", "Brumas", "XIV")))
        items.append(Item("p", " ".join(words)))
    judge(case, items, random_look(case.rng, **PLAIN))


@family("paragraphs", "interlineado-irregular", "difícil")
def uneven(case):
    """El alto de línea varía unos puntos dentro de la página, como en los PDF con letras de reserva: no son párrafos."""
    prose = Prose(case.rng)
    items = [Item("heading", "Capítulo 1: " + prose.title())] + [Item("p", prose.paragraph(4)) for _ in range(10)]
    spread = case.cycle("variación (pt)", (1.0, 2.0, 3.0))
    rng = case.rng

    class Uneven(Paper):
        def write_line(self, x, y, text, size, font, width=0):
            shift = rng.random() * spread
            self.y += shift
            super().write_line(x, y + shift, text, size, font, width)
    judge(case, items, random_look(case.rng, indent=20, gap=0, **PLAIN), writer=Uneven)


@family("paragraphs", "margenes-alternos", "media")
def alternate(case):
    """Márgenes distintos en páginas pares e impares, de libro encuadernado."""
    shift = case.pick("diferencia (pt)", (18, 36, 54))

    class Mirror(Paper):
        def put(self, x, y, text, size, font, color=(0, 0, 0), render_mode=0):
            super().put(x + (shift if self.page.number % 2 else 0), y, text, size, font, color, render_mode)
    look = random_look(case.rng, width=420, height=480, left=36, right=90, top=50, bottom=40, **PLAIN)
    judge(case, chapter(case, 20, 0.3), look, writer=Mirror)


@family("paragraphs", "tamano-mixto", "media")
def mixed_size(case):
    """Un tramo en letra menor (carta, nota del traductor) entre la narración."""
    prose = Prose(case.rng)
    small = case.pick("letra menor", (0.8, 0.85, 0.9))
    look = random_look(case.rng, **PLAIN)
    p = Paper(look)
    items = around(case, [Item("p", prose.paragraph(3), "", {"small": True}) for _ in range(3)])
    for item in items:
        if item.kind == "heading":
            p.heading(item)
        else:
            p.paragraph(item, **({"size": round(look.size * small, 1)} if item.data else {}))
    found, _ = metrics.blocks_text(analyze(case, p.save(case.dir / "x.pdf", toc=True)))
    metrics.judge(case, texts(items), [t for k, t in found if k in ("heading", "p")])
