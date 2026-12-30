"""Comparación de dos PDF, el original y el resultado. Empareja las páginas por su contenido, no por su número, y separa
lo comprobado (texto extraído, imágenes, hoja) de lo estimado (coincidencia de tinta, desplazamiento)."""
import re
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher

import pymupdf
from PIL import Image, ImageChops, ImageOps

from lnc.motor.compare import changes, tokens

WIDTH = 384          # px del lado mayor con que se mide la tinta
SHIFT = 24           # px que se busca un desplazamiento de la mancha
BLANK = 0.0004       # fracción de tinta por debajo de la cual una hoja está vacía
SAME = 0.55          # parecido desde el que dos páginas son la misma
GAP = 60_000         # pares de páginas que se comparan entre dos páginas ya emparejadas
EDGE = 0.12          # franja de arriba y de abajo donde se buscan encabezados y folios
LEVELS = ("Grave", "Revisar", "Menor", "Igual")
STATUS = {"same": "Igual", "changed": "Con diferencias", "missing": "Falta en el resultado", "added": "Página añadida",
          "blank-missing": "Hoja vacía retirada", "blank-added": "Hoja vacía añadida"}


@dataclass
class Page:
    """Una fila del informe. left y right: páginas desde 1, o None. facts está comprobado; estimates se calcula de la
    imagen y puede fallar."""
    left: int | None
    right: int | None
    status: str
    level: str = "Igual"
    score: float = 100.0
    shift: tuple = (0, 0)      # puntos que se desplazó la mancha
    facts: list = field(default_factory=list)
    estimates: list = field(default_factory=list)

    @property
    def label(self):
        return f"{self.left or '—'} → {self.right or '—'}"


@dataclass
class Report:
    pages: list
    missing: list    # [(página del original, texto)]
    added: list      # [(página del resultado, texto)]
    moved: list      # [(página del original, página del resultado, texto)]
    words: tuple     # palabras de cada lado
    pairs: list      # avisos del libro entero

    @property
    def text_score(self):
        """Porcentaje de palabras del original que están en el resultado, o None sin texto que leer."""
        if not self.words[0] or not self.words[1]:
            return None
        return 100 * (1 - min(1, sum(len(t.split()) for _, t in self.missing) / self.words[0]))


@dataclass
class _Sheet:
    """Lo que se mide de una página."""
    size: tuple
    rotation: int
    words: list
    dropped: int
    fonts: tuple
    images: list
    ink: Image.Image
    blank: bool


def raster(page, width=WIDTH):
    rect = page.rect
    scale = width / max(rect.width, rect.height)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB)
    image = Image.new("RGB", (width, width), "white")
    image.paste(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
    return image


def difference(a, b):
    return ImageChops.difference(a, b).convert("L")


def _mass(image):
    return sum(i * n for i, n in enumerate(image.histogram()))


def similarity(a, b):
    """Coincidencia de color relativa a la tinta de las dos hojas: el blanco común no cuenta."""
    ink = ImageOps.invert(ImageChops.darker(a, b).convert("L"))
    return round(max(0.0, 100 * (1 - _mass(difference(a, b)) / max(1, _mass(ink)))), 2)


def _profile(ink, vertical):
    size = (1, ink.height) if vertical else (ink.width, 1)
    return list(ink.resize(size, Image.Resampling.BOX).tobytes())


def _best_shift(a, b):
    def error(d):
        return sum(abs(x - (b[i + d] if 0 <= i + d < len(b) else 0)) for i, x in enumerate(a))
    return min(range(-SHIFT, SHIFT + 1), key=lambda d: (error(d), abs(d)))


def displacement(a, b):
    """(dx, dy) en píxeles de la mancha de b respecto de la de a."""
    a, b = ImageOps.invert(a.convert("L")), ImageOps.invert(b.convert("L"))
    return tuple(_best_shift(_profile(a, v), _profile(b, v)) for v in (False, True))


def moved_back(image, shift):
    """image con la mancha devuelta a su sitio."""
    out = Image.new("RGB", image.size, "white")
    out.paste(image, (-shift[0], -shift[1]))
    return out


def _lines(page):
    """[(texto, y central como fracción de la hoja)] en el orden de lectura del PDF."""
    height = max(page.rect.height, 1)
    out = []
    for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]:
        for row in block.get("lines", ()):
            text = "".join(s["text"] for s in row["spans"]).strip()
            if text:
                box = pymupdf.Rect(row["bbox"]) * page.rotation_matrix
                out.append((text, (box.y0 + box.y1) / 2 / height))
    return out


def _edge_key(text):
    return re.sub(r"\d+", "#", " ".join(text.split()).casefold())


def _running(pages):
    """Encabezados, pies y folios: líneas del borde que se repiten, sin contar sus números. El resultado los pone o los
    quita a propósito, así que no son texto del libro."""
    count = Counter()
    for lines in pages:
        count.update({_edge_key(t) for t, y in lines if y < EDGE or y > 1 - EDGE})
    least = max(3, len(pages) // 5)
    return {k for k, n in count.items() if n >= least}


def _joined(lines):
    """El texto de la página, con las palabras partidas a final de línea otra vez enteras."""
    text = ""
    for line in lines:
        if re.search(r"\w[-\u00ad\u2010]$", text) and line[:1].islower():
            text = text[:-1] + line
        else:
            text += ("\n" if text else "") + line
    return text


def _sheet(page, lines, running):
    kept = [t for t, y in lines if not ((y < EDGE or y > 1 - EDGE) and _edge_key(t) in running)]
    ink = raster(page)
    fonts = sorted({f[3].split("+")[-1] for f in page.get_fonts()}) if lines else []
    images = [(i["digest"].hex(), tuple(round(v, 1) for v in pymupdf.Rect(i["bbox"]) * page.rotation_matrix))
              for i in page.get_image_info(hashes=True)]
    dark = _mass(ImageOps.invert(ink.convert("L"))) / (255 * ink.width * ink.height)
    return _Sheet((round(page.rect.width, 1), round(page.rect.height, 1)), page.rotation, tokens(_joined(kept)),
                  len(lines) - len(kept), tuple(fonts), images, ink, not kept and not images and dark < BLANK)


def _alike(a, b):
    """Parecido de 0 a 1. Con texto en las dos, por sus palabras; si no (escaneos, láminas), por la imagen reducida."""
    if a.blank or b.blank:
        return 1.0 if a.blank and b.blank else 0.0
    if a.words and b.words:
        left, right = Counter(a.words), Counter(b.words)
        return 2 * (left & right).total() / (len(a.words) + len(b.words))
    if {d for d, _ in a.images} & {d for d, _ in b.images}:
        return 1.0
    small = [s.ink.convert("L").resize((24, 24), Image.Resampling.BOX) for s in (a, b)]
    return max(0.0, similarity(*(ImageOps.autocontrast(s).convert("RGB") for s in small)) / 100)


def _align(a, b):
    """[(i | None, j | None)]: qué página de b es cada una de a, sin cruzarlas. Primero las idénticas; en los huecos, el
    emparejamiento que más parecido suma."""
    keys = [[(tuple(s.words) if s.words else ("img", *(d for d, _ in s.images)) if s.images else ("blank", s.blank, n))
             for n, s in enumerate(side)] for side in (a, b)]
    count = [Counter(k) for k in keys]
    marks = [[k if count[0][k] == count[1][k] == 1 else (side, n) for n, k in enumerate(ks)] for side, ks in enumerate(keys)]
    out, i, j = [], 0, 0
    for block in SequenceMatcher(None, *marks, autojunk=False).get_matching_blocks():
        out += _gap(a, b, i, block.a, j, block.b)
        out += [(block.a + n, block.b + n) for n in range(block.size)]
        i, j = block.a + block.size, block.b + block.size
    return out


def _gap(a, b, i1, i2, j1, j2):
    n, m = i2 - i1, j2 - j1
    if not n or not m or n * m > GAP:
        same = min(n, m) if n * m > GAP else 0
        return ([(i1 + k, j1 + k) for k in range(same)] + [(i, None) for i in range(i1 + same, i2)]
                + [(None, j) for j in range(j1 + same, j2)])
    like = [[_alike(a[i], b[j]) for j in range(j1, j2)] for i in range(i1, i2)]
    if n == m == 1:  # la única que queda entre dos seguras: es ella aunque haya cambiado, salvo que no se parezca en nada
        return [(i1, j1)] if like[0][0] > 0 or a[i1].blank == b[j1].blank else [(i1, None), (None, j1)]
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            pair = best[i + 1][j + 1] + like[i][j] if like[i][j] >= SAME / 2 else -1
            best[i][j] = max(pair, best[i + 1][j], best[i][j + 1])
    out, i, j = [], 0, 0
    while i < n and j < m:
        if like[i][j] >= SAME / 2 and best[i][j] == best[i + 1][j + 1] + like[i][j]:
            out.append((i1 + i, j1 + j))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            out.append((i1 + i, None))
            i += 1
        else:
            out.append((None, j1 + j))
            j += 1
    return out + [(k, None) for k in range(i1 + i, i2)] + [(None, k) for k in range(j1 + j, j2)]


def _compare(x, y, row):
    """Rellena row con lo que cambia entre dos páginas emparejadas."""
    if x.size != y.size:
        row.facts.append(f"Hoja · {x.size[0]:g} × {x.size[1]:g} pt → {y.size[0]:g} × {y.size[1]:g} pt")
    if x.rotation != y.rotation:
        row.facts.append(f"Rotación · {x.rotation}° → {y.rotation}°")
    if x.fonts != y.fonts:
        gone, new = sorted(set(x.fonts) - set(y.fonts)), sorted(set(y.fonts) - set(x.fonts))
        row.facts.append(f"Fuentes · {', '.join(gone) or 'las mismas'} → {', '.join(new) or 'las demás'}")
    left, right = dict(x.images), dict(y.images)
    for digest in left.keys() & right.keys():
        if max(abs(p - q) for p, q in zip(left[digest], right[digest])) > 3:
            old, new = (tuple(round(v) for v in side[digest]) for side in (left, right))
            row.facts.append(f"Imagen movida · {old} → {new} pt")
    gone, new = len(left.keys() - right.keys()), len(right.keys() - left.keys())
    if gone and gone == new:  # el mismo número con otros datos: casi siempre, la misma vuelta a comprimir
        row.estimates.append(f"{gone} {'imagen tiene' if gone == 1 else 'imágenes tienen'} otros datos: puede ser otra "
                             "compresión o una sustitución")
    elif gone or new:
        row.facts.append(f"Imágenes · {len(x.images)} → {len(y.images)}")
    row.score = similarity(x.ink, y.ink)
    if row.score < 99.5:
        shift = displacement(x.ink, y.ink)
        if shift != (0, 0):
            back = similarity(x.ink, moved_back(y.ink, shift))
            if back > row.score + 3:
                scale = max(x.size) / WIDTH
                row.shift = tuple(round(v * scale, 1) for v in shift)
                row.estimates.append(f"La mancha se desplazó unos {row.shift[0]:g} pt en horizontal y {row.shift[1]:g} pt "
                                     f"en vertical. Sin ese desplazamiento coincide el {back:g} % de la tinta")
        row.estimates.insert(0, f"Coincidencia de tinta · {row.score:g} %")


def _owner(sheets):
    """Página (desde 1) de cada palabra del libro."""
    return [n for n, s in enumerate(sheets, 1) for _ in s.words]


def audit(original, result, progress=None):
    """Report de los dos PDF."""
    with pymupdf.open(original) as a, pymupdf.open(result) as b:
        if not a.is_pdf or not b.is_pdf or a.needs_pass or b.needs_pass or not len(a) or not len(b):
            raise ValueError("Elige dos PDF con páginas y sin contraseña.")
        total, done, sides = 2 * (len(a) + len(b)), 0, []
        for doc in (a, b):
            lines = []
            for page in doc:
                lines.append(_lines(page))
                done += 1
                if progress:
                    progress(done, total)
            running, sheets = _running(lines), []
            for page, rows in zip(doc, lines):
                sheets.append(_sheet(page, rows, running))
                done += 1
                if progress:
                    progress(done, total)
            sides.append(sheets)
    left, right = sides
    pages = []
    for i, j in _align(left, right):
        x, y = None if i is None else left[i], None if j is None else right[j]
        if x is None or y is None:
            only = x or y
            status = ("blank-" if only.blank else "") + ("missing" if y is None else "added")
            row = Page(None if i is None else i + 1, None if j is None else j + 1, status,
                       "Menor" if only.blank else "Grave" if y is None else "Revisar", 0.0)
            if not only.blank:
                row.facts.append(f"{len(only.words)} palabras y {len(only.images)} imágenes sin pareja")
        else:
            row = Page(i + 1, j + 1, "same")
            _compare(x, y, row)
        pages.append(row)
    return _with_text(pages, left, right)


def _with_text(pages, left, right):
    """Reparte por las páginas las palabras que faltan, sobran o cambiaron de sitio y pone la gravedad."""
    a, b = ([w for s in side for w in s.words] for side in (left, right))
    own, other = _owner(left), _owner(right)
    by_left, by_right = {p.left: p for p in pages if p.left}, {p.right: p for p in pages if p.right}
    missing, added, moved = [], [], []
    for c in changes(a, b) if a and b else ():
        old, new = " ".join(a[slice(*c.a)]), " ".join(b[slice(*c.b)])
        if c.kind == "movido":
            at = own[c.a[0]], other[c.b[0]]
            if by_left[at[0]].right != at[1]:  # a otra página: dentro de la misma es solo otro orden de lectura
                moved.append((*at, old))
                by_left[at[0]].facts.append(f"Texto movido a la página {at[1]} · {_short(old)}")
            continue
        if old:
            missing.append((own[c.a[0]], old))
            by_left[own[c.a[0]]].facts.append(f"Falta · {_short(old)}" if not new else f"Cambió · {_short(old)} → {_short(new)}")
        if new:
            added.append((other[c.b[0]], new))
            if not old:
                by_right[other[c.b[0]]].facts.append(f"Añadido · {_short(new)}")
    lost = {n for n, _ in missing}
    for p in pages:
        if p.status != "same":
            continue
        if p.left in lost or any(f.startswith("Imágenes") for f in p.facts):
            p.level = "Grave"
        elif p.facts or p.score < 60:
            p.level = "Revisar"
        elif p.score < 99.5 or p.estimates:
            p.level = "Menor"
        if p.level != "Igual":
            p.status = "changed"
    notes = []
    if not a or not b:
        notes.append("Uno de los PDF no tiene texto extraíble: solo se comparó la imagen de sus páginas.")
    dropped = [sum(s.dropped for s in side) for side in (left, right)]
    if any(dropped):
        notes.append(f"Encabezados, pies y folios fuera de la comparación · {dropped[0]} líneas en el original y "
                     f"{dropped[1]} en el resultado.")
    return Report(pages, missing, added, moved, (len(a), len(b)), notes)


VIEWS = ("Lado a lado", "Diferencias en rojo", "Superposición")


def view(original, result, left, right, mode, width, opacity=0.5, shift=(0, 0)):
    """Las imágenes de una fila para el visor: [(ancho, alto, píxeles RGB)], dos lado a lado o una compuesta. shift:
    puntos que se devuelve la mancha del resultado antes de compararla."""
    images = []
    for path, number in ((original, left), (result, right)):
        with pymupdf.open(path) as doc:
            if number:
                images.append(raster(doc[number - 1], width))
                size = max(doc[number - 1].rect.width, doc[number - 1].rect.height)
            else:
                images.append(Image.new("RGB", (width, width), "white"))
                size = None
    a, b = images
    if size and shift != (0, 0):
        b = moved_back(b, tuple(round(v * width / size) for v in shift))
    out = (a, b) if mode == VIEWS[0] else (
        ImageOps.colorize(difference(a, b), "white", "red") if mode == VIEWS[1] else Image.blend(a, b, opacity),)
    return [(i.width, i.height, i.tobytes()) for i in out]


def _short(text, limit=160):
    return text if len(text) <= limit else text[:limit - 1] + "…"


def by_severity(pages):
    return sorted(pages, key=lambda p: (LEVELS.index(p.level), p.score))
