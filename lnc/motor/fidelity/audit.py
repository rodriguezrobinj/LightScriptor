"""La comparación de dos PDF, en cuatro pasos: leer cada página, emparejarlas, repartir las diferencias de texto y mirar el
aspecto. Las imágenes de las páginas se dibujan de una en una y no se guardan: un libro de mil páginas no pesa más que uno de
cien."""
from collections import Counter, defaultdict

import pymupdf

from lnc.motor.artwork import ArtworkError, inspect_image, phash_distance
from lnc.motor.compare import changes, equal_runs, opcodes

from . import ink
from .align import Aligner, spreads
from .model import (ASPECT, EDGES, PAGING, PICTURES, SPACE, STRICT, TEXT, TOLERANT, TYPE, Finding, Page, Report, grade)
from .sheet import measure, read_lines, running

NEAR = 0.8           # parte del texto que dos páginas comparten para poder compararlas a la vista
SAME_PICTURE = 12    # bits de phash_distance
REPEATED = 8         # palabras seguidas desde las que un añadido que ya estaba es una repetición
MARGIN, LEADING, SIZE = 3.0, 0.03, 0.03   # lo que puede cambiar un margen (pt), el interlineado y el cuerpo en el modo tolerante


def _open(path):
    doc = pymupdf.open(path)
    if not doc.is_pdf or doc.needs_pass or not len(doc):
        doc.close()
        raise ValueError("Elige dos PDF con páginas y sin contraseña.")
    return doc


def _read(doc, tick):
    lines = []
    for page in doc:
        lines.append(read_lines(page))
        tick()
    repeated, sheets = running(lines), []
    for page, rows in zip(doc, lines):
        sheets.append(measure(page, rows, repeated))
        tick()
    return sheets


def audit(original, result, progress=None, mode=TOLERANT):
    """Report de los dos PDF. mode: con qué vara se pone la gravedad; grade la cambia sin repetir la comparación."""
    with _open(original) as a, _open(result) as b:
        # la vista cuenta triple: dibujar y encajar una página cuesta mucho más que leerla
        total, done = 2 * (len(a) + len(b)) + 3 * max(len(a), len(b)), 0

        def tick(steps=1):
            nonlocal done
            done += steps
            if progress:
                progress(min(done, total), total)
        left, right = (_read(doc, tick) for doc in (a, b))
        report, rows = _text(left, right, (a, b))
        step = 3 * max(len(a), len(b)) / max(1, len(rows))
        photos = _Photos(a, b)
        for n, row in enumerate(rows, 1):
            if row.left and row.right:
                _compare(left[row.left - 1], right[row.right - 1], row, (a[row.left - 1], b[row.right - 1]), photos)
            tick(int(step * n) - int(step * (n - 1)))
        report.pictures = _pictures(left, right, photos, report.scanned)
    if report.scanned[0]:
        report.pairs.append("El original es un escaneo: sus páginas son fotos y no se cuentan como ilustraciones.")
    return grade(report, mode)


def _owner(sheets):
    """Página (desde 0) de cada palabra del libro."""
    return [n for n, s in enumerate(sheets) for _ in s.words]


def _scanned(sheets):
    return sum(s.photo for s in sheets) > len(sheets) / 2


def _text(left, right, docs):
    """(Report, filas): empareja las páginas y reparte por ellas las palabras que faltan, sobran o cambiaron de sitio."""
    a, b = ([w for s in side for w in s.words] for side in (left, right))
    own, other = _owner(left), _owner(right)
    ops = opcodes(a, b) if a and b else []
    runs = equal_runs(a, b, ops=ops) if a and b else []
    flow, kept, size, dozen = Counter(), Counter(), Counter(), Counter()
    looks = [[style for s in side for style in s.styles] for side in (left, right)]
    for i, j, n in runs:
        for k in range(n):
            flow[own[i + k], other[j + k]] += 1
            x, y = looks[0][i + k], looks[1][j + k]
            if x and y:
                dozen[x, y] += 1
    for (x, y), n in dozen.items():
        size["todas"] += n
        kept["familia"] += n * (x[0] == y[0])
        kept["cuerpo"] += n * (abs(x[1] - y[1]) <= max(0.2, SIZE * x[1]))
        kept["énfasis"] += n * (x[2:] == y[2:])
    aligner = Aligner(left, right, docs)
    into, out = defaultdict(Counter), defaultdict(Counter)  # de qué páginas viene cada una del resultado, y adónde va cada una
    for (i, j), n in flow.items():
        into[j][i] = out[i][j] = n
    pages = [_row(i, j, left, right, into, out) for i, j in spreads(aligner.pairs(), into, out, aligner)]
    by_left = {n: p for p in pages for n in filter(None, (p.left, *p.more_left))}
    by_right = {n: p for p in pages for n in filter(None, (p.right, *p.more_right))}
    known = {tuple(a[n:n + REPEATED]) for n in range(len(a) - REPEATED + 1)}
    missing, added, moved, repeated = [], [], [], 0
    for c in changes(a, b, ops=ops) if a and b else ():
        old, new = " ".join(a[slice(*c.a)]), " ".join(b[slice(*c.b)])
        if c.kind == "movido":
            at = own[c.a[0]] + 1, other[c.b[0]] + 1
            row = by_left[at[0]]
            if at[1] not in (row.right, *row.more_right):  # a otra página: dentro de la misma es solo otro orden de lectura
                moved.append((*at, old))
                row.findings.append(Finding(TEXT, "Revisar", f"Texto movido a la página {at[1]} · {_short(old)}"))
            continue
        if old and new and _same_capital(left[own[c.a[0]]], right[other[c.b[0]]], old, new):
            continue
        if old:
            missing.append((own[c.a[0]] + 1, old))
            by_left[own[c.a[0]] + 1].findings.append(Finding(TEXT, "Grave", f"Falta · {_short(old)}" if not new else
                                                             f"Cambió · {_short(old)} → {_short(new)}", loss=True))
        if new:
            added.append((other[c.b[0]] + 1, new))
            again = c.b[1] - c.b[0] >= REPEATED and tuple(b[c.b[0]:c.b[0] + REPEATED]) in known
            repeated += again * (c.b[1] - c.b[0])
            if not old or again:
                by_right[other[c.b[0]] + 1].findings.append(
                    Finding(TEXT, "Grave" if again else "Revisar", f"{'Repetido' if again else 'Añadido'} · {_short(new)}", loss=again))
    notes = []
    if not a or not b:
        notes.append("Uno de los PDF no tiene texto extraíble: solo se comparó la imagen de sus páginas.")
    dropped = [sum(s.dropped for s in side) for side in (left, right)]
    if any(dropped):
        notes.append(f"Encabezados, pies y folios fuera de la comparación · {dropped[0]} líneas en el original y "
                     f"{dropped[1]} en el resultado.")
    scanned = _scanned(left), _scanned(right)
    told = [s for s in left if not s.blank and (s.words or scanned[0] or not s.photo)]
    readable = sum(bool(s.words) for s in told) / len(told) if told else 0.0
    return Report(pages, missing, added, moved, (len(a), len(b)), notes, repeated, readable, scanned,
                  {**kept, "todas": size["todas"]}), pages


def _same_capital(x, y, old, new):
    """«L» y «a viajera» son «La viajera»: la capitular va suelta y se lee aparte de su palabra."""
    return (x.capital or y.capital) and old.replace(" ", "") == new.replace(" ", "") and min(map(len, (old.split()[0], new.split()[0]))) <= 2


def _row(lefts, rights, left, right, into, out):
    """La fila de las páginas lefts y rights (desde 0; la primera, la principal)."""
    first = [side[n[0]] if n else None for side, n in ((left, lefts), (right, rights))]
    row = Page(lefts[0] + 1 if lefts else None, rights[0] + 1 if rights else None, "same", size=max((first[0] or first[1]).size),
               more_left=tuple(sorted(n + 1 for n in lefts[1:])), more_right=tuple(sorted(n + 1 for n in rights[1:])))
    if not lefts or not rights:
        only = first[0] or first[1]
        row.status = ("blank-" if only.blank else "") + ("missing" if lefts else "added")
        text = f"{len(only.words)} palabras y {len(only.images)} imágenes sin pareja" if not only.blank else "Hoja sin contenido"
        row.findings.append(Finding(PAGING, "Menor" if only.blank else "Grave" if lefts else "Revisar", text,
                                    loss=bool(lefts) and not only.blank))
        return row
    x, y = first
    if x.words and y.words:
        row.shared = out[lefts[0]][rights[0]] / max(len(x.words), len(y.words))
    else:  # emparejadas por su imagen
        row.shared, row.by_sight = float(not x.words and not y.words), bool(x.words or y.words)
    whole = all(sum(into[j][i] for i in lefts) >= 0.9 * len(right[j].words) for j in rights)
    if len(rights) > 1 or len(lefts) > 1:
        row.status = "spread" if not whole else "split" if len(rights) > 1 else "joined"
        what = {"split": f"La página se divide en {len(rights)}", "joined": f"Une {len(lefts)} páginas del original",
                "spread": "Su texto se reparte de otra forma entre las páginas"}[row.status]
        row.findings.append(Finding(PAGING, "Menor", what))
    elif x.words and y.words and row.shared < NEAR:
        to = [f"{j + 1} ({100 * n / len(x.words):.0f} %)" for j, n in out[lefts[0]].most_common(4) if n >= 3]
        if len(to) > 1:
            row.status = "spread"
            row.findings.append(Finding(PAGING, "Menor", f"Su texto se reparte entre las páginas {', '.join(to)}"))
    return row


def _shift_text(value):
    return f"{value:+.1f}".replace("+0.0", "0").replace("-0.0", "0").replace(".", ",")


def _number(value):
    return f"{value:g}".replace(".", ",")


def _compare(x, y, row, pages, photos):
    """Rellena row con lo que cambia entre dos páginas emparejadas."""
    add = row.findings.append
    if x.size != y.size:
        small = max(abs(p - q) for p, q in zip(x.size, y.size)) <= 1.5
        add(Finding(SPACE, "Menor" if small else "Revisar", f"Hoja · {_number(x.size[0])} × {_number(x.size[1])} pt → "
                    f"{_number(y.size[0])} × {_number(y.size[1])} pt", only=STRICT if small else ""))
        row.checks["hoja"] = small
    else:
        row.checks["hoja"] = True
    if x.rotation != y.rotation:
        add(Finding(SPACE, "Revisar", f"Rotación · {x.rotation}° → {y.rotation}°"))
    same = row.shared >= NEAR
    _type(x, y, same, row)
    _space(x, y, same, row)
    _edges(x, y, row)
    _images(x, y, row, pages, photos)
    row.strict = ink.similarity(*(ink.raster(p) for p in pages))
    if row.strict < 99.5:
        add(Finding(ASPECT, "Revisar" if row.strict < 60 else "Menor", f"Coincidencia de tinta · {_number(row.strict)} %",
                    sure=False, only=STRICT))
    if not same and x.words and y.words:
        add(Finding(ASPECT, "Menor", f"Aspecto sin medir: las dos páginas solo comparten el {100 * row.shared:.0f} % del texto",
                    sure=False, only=TOLERANT))
        return
    if row.strict >= 99.5:
        row.tolerant = 100.0
        return
    seen = ink.look(*pages)
    row.tolerant, (row.scale, *shift) = seen.tolerant, seen.fit
    row.shift = tuple(shift)
    if max(map(abs, row.shift)) > 1 and abs(row.scale - 1) < 0.005:
        far = max(map(abs, row.shift)) > MARGIN
        add(Finding(SPACE, "Menor", f"La mancha se desplazó unos {_shift_text(shift[0])} pt en horizontal y "
                    f"{_shift_text(shift[1])} pt en vertical", sure=False, only="" if far else STRICT))
    elif abs(row.scale - 1) >= 0.005 and x.size == y.size:
        add(Finding(SPACE, "Menor", f"La mancha mide el {_number(round(100 * row.scale, 1))} % de la original", sure=False))
    if seen.boxes:
        add(Finding(ASPECT, "Revisar" if row.tolerant < 90 else "Menor",
                    f"Coincide el {_number(int(10 * row.tolerant) / 10)} % de la página. Distinto en "
                    + _places(seen.boxes, x.size), sure=False, only=TOLERANT, boxes=tuple(seen.boxes)))


def _places(boxes, size):
    """Dónde están las zonas distintas, en palabras."""
    names = []
    for left, top, right, bottom in boxes[:3]:
        at = (top + bottom) / 2 / size[1]
        names.append("arriba" if at < 0.2 else "abajo" if at > 0.8 else "el centro")
    rest = f" y {len(boxes) - 3} zonas más" if len(boxes) > 3 else ""
    return ", ".join(dict.fromkeys(names)) + rest


def _type(x, y, same, row):
    add = row.findings.append
    if x.fonts != y.fonts:
        gone, new = sorted(set(x.fonts) - set(y.fonts)), sorted(set(y.fonts) - set(x.fonts))
        add(Finding(TYPE, "Revisar", f"Fuentes · {', '.join(gone) or 'las mismas'} → {', '.join(new) or 'las demás'}"))
    if x.body and y.body and x.body != y.body:
        big = abs(x.body - y.body) > SIZE * x.body
        add(Finding(TYPE, "Revisar" if big else "Menor", f"Cuerpo de letra · {_number(x.body)} → {_number(y.body)} pt",
                    only="" if big else STRICT))
    if same and x.capital != y.capital:
        add(Finding(TYPE, "Revisar", "Capitular · " + ("falta en el resultado" if x.capital else "solo en el resultado")))


def _space(x, y, same, row):
    add = row.findings.append
    if x.leading and y.leading:
        change = abs(x.leading - y.leading) / x.leading
        row.checks["interlineado"] = change <= LEADING
        if change > 0.005:
            add(Finding(SPACE, "Revisar" if change > LEADING else "Menor", f"Interlineado · {_number(x.leading)} → "
                        f"{_number(y.leading)} pt", only="" if change > LEADING else STRICT))
    if same and min(x.lines, y.lines) >= 3:  # con una o dos líneas, el margen es donde acaba el texto
        far = max(abs(p - q) for p, q in zip(x.margins, y.margins))
        row.checks["márgenes"] = far <= MARGIN
        if far > 0.5:
            old, new = (" · ".join(_number(round(v)) for v in side.margins) for side in (x, y))
            add(Finding(SPACE, "Revisar" if far > MARGIN else "Menor", f"Márgenes (izq., sup., der., inf.) · {old} → {new} pt",
                        only="" if far > MARGIN else STRICT))


def _edges(x, y, row):
    for name, old, new in (("Encabezado", x.header, y.header), ("Pie", x.footer, y.footer)):
        if old or new:
            row.checks[name.lower()] = old == new
        if old != new:
            row.findings.append(Finding(EDGES, "Menor", f"{name} · {' / '.join(old) or 'ninguno'} → {' / '.join(new) or 'ninguno'}"))


def _images(x, y, row, pages, photos):
    add = row.findings.append
    if x.photo != y.photo and (x.words or y.words):
        add(Finding(PICTURES, "Menor", "Una de las dos páginas es una foto y la otra tiene texto", sure=False))
        return
    left, right = {p.digest: p for p in x.images}, {p.digest: p for p in y.images}
    steady = True
    pairs = [(left[d], right[d]) for d in left.keys() & right.keys()]
    gone, new = [p for d, p in left.items() if d not in right], [p for d, p in right.items() if d not in left]
    for old in list(gone):  # otros datos: vuelta a comprimir, o de verdad otra imagen
        twin = next((p for p in new if photos.alike((0, row.left - 1, old), (1, row.right - 1, p))), None)
        if twin:
            pairs.append((old, twin))
            gone.remove(old)
            new.remove(twin)
    for old, now in pairs:
        if (far := max(abs(p - q) for p, q in zip(old.box, now.box))) > 1:
            steady = steady and far <= MARGIN
            add(Finding(PICTURES, "Revisar" if far > MARGIN else "Menor", f"Imagen movida · {tuple(map(round, old.box))} → "
                        f"{tuple(map(round, now.box))} pt", only="" if far > MARGIN else STRICT, boxes=(old.box,)))
        if now.pixels[0] < 0.6 * old.pixels[0]:
            add(Finding(PICTURES, "Revisar", f"Imagen con menos resolución · {old.pixels[0]} × {old.pixels[1]} → "
                        f"{now.pixels[0]} × {now.pixels[1]} px", boxes=(old.box,)))
    if x.images or y.images:
        row.checks["imágenes"] = steady and not gone and not new
    # las de otra página ya las sigue _pictures: aquí, lo que cambia en esta pareja
    if gone:
        add(Finding(PICTURES, "Grave", f"Imágenes · {len(x.images)} → {len(y.images)}: {len(gone)} sin pareja en su página",
                    loss=True, boxes=tuple(p.box for p in gone)))
    elif new:
        add(Finding(PICTURES, "Revisar", f"Imágenes · {len(x.images)} → {len(y.images)}"))


class _Photos:
    """La huella de cada imagen como se ve en su página, con sus máscaras y colores; una vez cada una."""

    def __init__(self, *docs):
        self.docs, self.known = docs, {}

    def mark(self, side, n, picture):
        key = side, picture.digest
        if key not in self.known:
            page, box = self.docs[side][n], pymupdf.Rect(picture.box)
            scale = 160 / max(box.width, box.height)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=box, colorspace=pymupdf.csRGB)
            try:
                self.known[key] = inspect_image(pix.tobytes("png")).phash
            except (ArtworkError, OSError, ValueError, RuntimeError):
                self.known[key] = None
        return self.known[key]

    def alike(self, one, other):
        """¿La misma imagen, aunque esté comprimida de otra forma? one y other: (lado, página, Picture)."""
        a, b = self.mark(*one), self.mark(*other)
        ratio = [(p.box[2] - p.box[0]) / (p.box[3] - p.box[1]) for _, _, p in (one, other)]
        return a is not None and b is not None and phash_distance(a, b) <= SAME_PICTURE and 0.8 < ratio[0] / ratio[1] < 1.25


def _pictures(left, right, photos, scanned):
    """Las ilustraciones del libro entero: cuántas siguen, cuántas en su orden y cuántas con menos resolución. Una que sale en
    muchas páginas es un adorno y cuenta una vez."""
    if scanned[0]:
        return {}
    sides = []
    for side in (left, right):
        first = {}
        for n, sheet in enumerate(side):
            for p in sheet.images:
                first.setdefault(p.digest, (n, p))
        sides.append(first)
    kept, order, poorer, free = 0, [], 0, dict(sides[1])
    by_shape = defaultdict(list)
    for digest, (n, p) in sides[1].items():
        by_shape[round(4 * p.pixels[0] / max(1, p.pixels[1]))].append(digest)
    for digest, (n, p) in sides[0].items():
        twin = digest if digest in free else None
        if twin is None:
            shape = round(4 * p.pixels[0] / max(1, p.pixels[1]))
            twin = next((d for s in (shape, shape - 1, shape + 1) for d in by_shape[s] if d in free
                         and photos.alike((0, n, p), (1, *free[d]))), None)
        if twin is not None:
            at, now = free.pop(twin)
            kept += 1
            order.append(at)
            poorer += now.pixels[0] < 0.6 * p.pixels[0]
    return {"todas": len(sides[0]), "siguen": kept, "en orden": sum(x <= y for x, y in zip(order, order[1:])) + bool(order),
            "menos resolución": poorer, "nuevas": len(free)}


def _short(text, limit=160):
    return text if len(text) <= limit else text[:limit - 1] + "…"
