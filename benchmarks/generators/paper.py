"""Maqueta un libro conocido en un PDF: parte las líneas y las páginas él mismo, sin usar el compositor de la aplicación, para
que el motor evaluado no decida la respuesta correcta."""
import io
import random
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from statistics import NormalDist

import pymupdf
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
FACES = {"serif": "literata-400-normal", "italic": "literata-400-italic", "bold": "literata-700-normal",
         "bitter": "bitter-400-normal", "bitterb": "bitter-700-normal", "liberation": "liberation-400-normal",
         "liberationb": "liberation-700-normal"}
BOLD = {"serif": "bold", "bitter": "bitterb", "liberation": "liberationb"}


@lru_cache(maxsize=None)
def face(name):
    if name in FACES:
        return pymupdf.Font(fontfile=str(ROOT / "fonts" / f"{FACES[name]}.ttf"))
    return pymupdf.Font(name)  # las de MuPDF: cjk, japan…


@lru_cache(maxsize=None)
def _advance(name, letter):
    return face(name).text_length(letter, 1)


def measure(name, text, size):
    """Ancho de un texto. Letra a letra y con memoria: preguntárselo entero a MuPDF era casi todo el tiempo de generar."""
    return sum(_advance(name, c) for c in text) * size


def font_file(name):
    return str(ROOT / "fonts" / f"{FACES[name]}.ttf")


@dataclass(frozen=True)
class Look:
    """El diseño de la página: lo que cambia entre grupos de traducción."""
    width: float = 595
    height: float = 842
    left: float = 72
    right: float = 72
    top: float = 80
    bottom: float = 80
    font: str = "serif"
    size: float = 11
    leading: float = 1.4
    indent: float = 18
    gap: float = 0
    justify: bool = False
    hyphenate: bool = False
    heading: float = 1.6  # tamaño del título respecto al texto
    header: str = ""
    footer: str = ""  # {} es el número de página
    break_before_heading: bool = True


@dataclass
class Line:
    page: int
    x: float
    y: float
    text: str
    size: float


class Paper:
    """Escribe items de text.Item. Guarda en placed dónde quedó cada uno: [(item, [Line…])]."""

    def __init__(self, look, doc=None):
        self.look, self._doc, self.page, self.y, self.placed = look, doc or pymupdf.open(), None, 0.0, []
        self.outline, self._waiting = [], {}

    @property
    def doc(self):
        """El documento con todo escrito. put() solo apunta: escribir palabra a palabra releía la página cada vez."""
        waiting, self._waiting = self._waiting, {}
        for (number, color, mode), writer in waiting.items():
            writer.write_text(self._doc[number], color=color, render_mode=mode)
        return self._doc

    # Páginas
    def new_page(self):
        k = self.look
        self.page = self._doc.new_page(width=k.width, height=k.height)
        self.y = k.top
        if k.header:
            self.put(k.left, 40, k.header, 9, k.font)
        if k.footer:
            self.put(k.width / 2 - 20, k.height - 32, k.footer.format(self.page.number + 1), 9, k.font)
        return self.page

    def put(self, x, y, text, size, font, color=(0, 0, 0), render_mode=0):
        key = self.page.number, color, render_mode
        if key not in self._waiting:
            self._waiting[key] = pymupdf.TextWriter(self.page.rect)
        self._waiting[key].append((x, y), text, font=face(font), fontsize=size)

    def room(self, height):
        return self.y + height <= self.look.height - self.look.bottom

    # Líneas
    def wrap(self, text, width, first, size, font):
        """[(texto de la línea, ¿acaba con el guion de partición?)]."""
        lines, line = [], ""
        limit = width - first
        for word in text.split(" "):
            tried = f"{line} {word}" if line else word
            if measure(font, tried, size) <= limit:
                line = tried
                continue
            rest = word
            if self.look.hyphenate:
                for head, tail in _splits(word):
                    if measure(font, f"{line} {head}-" if line else head + "-", size) <= limit:
                        lines.append((f"{line} {head}-" if line else head + "-", True))
                        line, rest, limit = "", tail, width
                        break
            if rest is word and line:
                lines.append((line, False))
                line, limit = "", width
            while measure(font, rest, size) > limit:  # una palabra más ancha que la columna
                cut = max(1, next((i for i in range(len(rest), 0, -1) if measure(font, rest[:i], size) <= limit), 1))
                lines.append((rest[:cut], True))
                rest, limit = rest[cut:], width
            line = rest
        if line or not lines:
            lines.append((line, False))
        return lines

    def write_line(self, x, y, text, size, font, width=0):
        """Una línea; con width, justificada: cada palabra en su sitio, con su espacio, como hace Word."""
        words = text.split(" ")
        if width and len(words) > 1:
            extra = (width - measure(font, text, size)) / (len(words) - 1)
            if 0 < extra < size * 1.2:
                space = measure(font, " ", size)
                for n, word in enumerate(words):
                    self.put(x, y, word + (" " if n < len(words) - 1 else ""), size, font)
                    x += measure(font, word, size) + space + extra
                return
        self.put(x, y, text, size, font)

    def paragraph(self, item, **changes):
        k = replace(self.look, **changes) if changes else self.look
        size, step = k.size, k.size * k.leading
        width = k.width - k.left - k.right
        align, lines = item.style, []
        indent = 0 if align in ("center", "right", "verse") else k.indent
        if self.page is None:
            self.new_page()
        wrapped = self.wrap(item.text, width, indent, size, k.font)
        for n, (text, _) in enumerate(wrapped):
            if not self.room(step):
                self.new_page()
            self.y += step
            wide = measure(k.font, text, size)
            x = k.left + (indent if not n else 0)
            if align == "center":
                x = k.left + (width - wide) / 2
            elif align == "right":
                x = k.left + width - wide
            full = width - (indent if not n else 0) if k.justify and n < len(wrapped) - 1 and not align else 0
            self.write_line(x, self.y, text, size, k.font, full)
            lines.append(Line(self.page.number, x, self.y, text, size))
        self.y += k.gap
        self.placed.append((item, lines))
        return lines

    def heading(self, item, mark=False, center=False, font=None):
        k = self.look
        size, font = k.size * k.heading, font or BOLD.get(k.font, k.font)
        if self.page is None or (k.break_before_heading and self.y > k.top) or not self.room(size * 4):
            self.new_page()
        lines = []
        self.y += size * 1.2
        for text, _ in self.wrap(item.text, k.width - k.left - k.right, 0, size, font):
            x = k.left + (k.width - k.left - k.right - measure(font, text, size)) / 2 if center else k.left
            self.put(x, self.y, text, size, font)
            lines.append(Line(self.page.number, x, self.y, text, size))
            self.y += size * 1.25
        self.y += k.size
        self.outline.append([1, item.text, lines[0].page + 1])
        self.placed.append((item, lines))
        return lines

    def picture(self, item, width=300, height=390):
        if self.page is None or not self.room(height + 20):
            self.new_page()
        x = (self.look.width - width) / 2
        box = pymupdf.Rect(x, self.y + 10, x + width, self.y + 10 + height)
        self.page.insert_image(box, stream=item.data["image"])
        self.y = box.y1 + 10
        self.placed.append((item, [Line(self.page.number, box.x0, box.y1, "", 0)]))

    def scene_break(self, item):
        k = self.look
        if self.page is None or not self.room(k.size * 4):
            self.new_page()
        self.y += k.size * 2
        self.put(k.width / 2 - 15, self.y, item.text or "* * *", k.size, k.font)
        self.placed.append((item, [Line(self.page.number, k.width / 2 - 15, self.y, item.text, k.size)]))
        self.y += k.size

    def book(self, items, center=False):
        for item in items:
            if item.kind == "heading":
                self.heading(item, center=center)
            elif item.kind == "image":
                self.picture(item)
            elif item.kind == "break":
                self.scene_break(item)
            else:
                self.paragraph(item)
        return self

    def save(self, path, toc=False, **options):
        if toc:
            self.doc.set_toc(self.outline)
        data = self.doc.tobytes(garbage=options.pop("garbage", 1), deflate=True, **options)
        Path(path).write_bytes(data)
        return data


@lru_cache(maxsize=None)
def _dictionary():
    import pyphen
    return pyphen.Pyphen(lang="es")


def _splits(word):
    """Particiones de una palabra, la más larga primero, solo de letras."""
    core = word.strip(".,;:!?¡¿…—«»“”()\"")
    if len(core) < 5 or not core.isalpha():
        return []
    at = word.index(core)
    return [(word[:at] + head, tail + word[at + len(core):]) for head, tail in _dictionary().iterate(core)
            if len(head) > 1 and len(tail) > 1]


def picture(rng, width=300, height=380, label=""):
    """PNG con un dibujo irrepetible: franjas y discos de colores al azar."""
    image = Image.new("RGB", (width, height), tuple(rng.randrange(60, 230) for _ in range(3)))
    draw = ImageDraw.Draw(image)
    for _ in range(14):
        x, y, r = rng.randrange(width), rng.randrange(height), rng.randrange(10, max(12, width // 4))
        draw.ellipse((x - r, y - r, x + r, y + r), fill=tuple(rng.randrange(256) for _ in range(3)))
    for _ in range(8):
        draw.line([(rng.randrange(width), rng.randrange(height)) for _ in range(2)],
                  fill=tuple(rng.randrange(256) for _ in range(3)), width=rng.randrange(1, 6))
    if label:
        from PIL import ImageFont
        draw.text((10, 10), label, fill="black", font=ImageFont.truetype(font_file("bold"), 20))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def grain(rng, size, sigma):
    """Ruido gris de media 128. El de Pillow (effect_noise) no admite semilla: el mismo caso salía distinto cada vez."""
    own = random.Random()
    own.setstate(rng.getstate())  # sin gastar el azar del caso: lo que se elige después no cambia
    bell = NormalDist(128, sigma)
    level = [min(255, max(0, round(bell.inv_cdf((v + 0.5) / 256)))) for v in range(256)]
    return Image.frombytes("L", size, own.randbytes(size[0] * size[1])).point(level)


def random_look(rng, **fixed):
    """Un diseño verosímil: con sangría, con aire entre párrafos o con las dos cosas."""
    style = rng.choice(("indent", "indent", "gap", "both"))
    look = dict(font=rng.choice(("serif", "bitter", "liberation")), size=rng.choice((10, 11, 12, 13)),
                leading=rng.choice((1.25, 1.4, 1.6)), left=rng.choice((56, 72, 85)), right=rng.choice((56, 72, 85)),
                justify=rng.random() < 0.6, indent=0 if style == "gap" else rng.choice((14, 18, 24, 32)),
                gap=0 if style == "indent" else rng.choice((6, 8, 11)), header=rng.choice(("", "Crónicas de Lunaria", "Volumen 3")),
                footer=rng.choice(("", "{}", "Página {}", "— {} —")))
    return Look(**{**look, **fixed})
