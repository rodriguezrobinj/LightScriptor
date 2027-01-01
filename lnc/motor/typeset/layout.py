"""Maquetar un trozo de HTML en una tira continua (pymupdf.Story) y pintar franjas de ella en las páginas.

La tira se mide una vez, sin cortes: así el paginado conoce cada línea, título, fila y recuadro antes de decidir. Con
Story.place página a página, MuPDF dejaba abiertos los recuadros partidos y repetía su relleno arriba de las siguientes."""

import re
from bisect import bisect_right
from dataclasses import dataclass, field

import pymupdf

from lnc.motor.convert.language import mostly_japanese

from . import japanese

mupdf = pymupdf.mupdf
_raw = mupdf._mupdf  # las funciones sin envolver: aceptan el color tal como lo da el dispositivo, un puntero

STRIP = 200_000  # alto de la tira: más que el capítulo más largo, y aún exacto en coma flotante
SLACK = 12         # puntos de más a la derecha de la tira
ASCENT, DESCENT = 0.8, 0.22  # caja de una línea, en em desde su base: la de la fuente (1,47 em) solapa las vecinas
ROW_SHARE = 0.6  # una fila de tabla más alta que esto de la página se puede partir

_VOID = {"br", "img", "hr", "wbr", "image", "meta", "link", "col", "area", "source", "input"}
_TAG = re.compile(r"""<([A-Za-z][\w:.-]*)((?:[^<>"']|"[^"]*"|'[^']*')*?)(/?)>""")
_ID = re.compile(r"""(?:^|\s)id\s*=\s*["']([^"']+)["']""")
_DATA_LNC = re.compile(r"""(?:^|\s)data-lnc\s*=\s*["'](\d+)["']""")
_CLASS = re.compile(r"""(?:^|\s)class\s*=\s*["']([^"']*)["']""")
_RUBY = re.compile(r"<ruby\b[^>]*>(.*?)</ruby>", re.S)
_RT = re.compile(r"(.*?)<rt\b[^>]*>(.*?)</rt>", re.S)
_TAGS = re.compile(r"<[^>]*>")
_CELL_END = re.compile(r"</(?:[\w.-]+:)?t[dh]\s*>", re.I)
OWN_ID = "lnc-t"  # prefijo de los id que pone el motor: no son anclas del libro


def _kind(tag, classes):
    """Papel del elemento en el paginado, o "" si da igual."""
    if tag == "hr" or tag in ("p", "div") and any(c == "brk" or c.startswith("brk-") for c in classes):
        return "brk"
    if tag == "div" and "marco" in classes:
        return "frame"
    if re.fullmatch("h[1-6]", tag):
        return "head"
    return {"p": "p", "li": "p", "tr": "row", "td": "cell", "th": "cell", "img": "img"}.get(tag, "")


def mark(html, start=0, block_ids=None):
    """(html, {id: papel}, {id: lectura}) con un id en cada elemento que el paginado debe localizar. Si se pasa
    block_ids (dict), apunta además {id: bloque_instantánea} de cada elemento sellado con data-lnc. Las etiquetas
    vacías de XHTML (<a id="x"/>) se cierran: Story lee HTML 5 y las dejaría abiertas. La lectura de un <ruby> sale
    del texto y se pinta encima (MuPDF la escribe al lado); si es mucho más ancha que su base, se queda al lado. Lo de
    dentro de una celda va en un <div>: MuPDF aplica el vertical-align de la celda también a su texto suelto, pero no
    a la negrita ni a la cursiva, que quedaban más abajo que el resto de la línea."""
    kinds, readings, count = {}, {}, start

    def new_id():
        nonlocal count
        count += 1
        return f"{OWN_ID}{count}"

    def ruby(m):
        def pair(part):
            base, reading = part[1], _TAGS.sub("", part[2]).strip()
            plain = _TAGS.sub("", base).strip()
            wide = lambda s: sum(1 if ord(ch) > 0x2e80 else 0.5 for ch in s)
            if not plain or not reading or wide(reading) * 0.5 > wide(plain) + 1:
                return f"{base}<small>({reading})</small>" if plain and reading else base
            ident = new_id()
            readings[ident] = reading
            return f'<span id="{ident}">{base}</span>'
        inner = re.sub(r"<rp\b[^>]*>.*?</rp>|</?r(?:b|tc)\b[^>]*>", "", m[1], flags=re.S)
        return _RT.sub(pair, inner)

    def tag(m):
        name, attrs, empty = m[1].split(":")[-1].lower(), m[2], m[3]
        kind = _kind(name, (_CLASS.search(attrs) or ("", ""))[1].split())
        lnc_match = _DATA_LNC.search(attrs) if block_ids is not None else None
        if kind or lnc_match:
            own = _ID.search(attrs)
            ident = own[1] if own else new_id()
            if kind:
                kinds[ident] = kind
            if lnc_match:
                block_ids[ident] = (int(lnc_match[1]), kind or ("table" if name == "table" else name))
            if not own:
                attrs = f' id="{ident}"{attrs}'
        if empty and name not in _VOID:
            return f"<{m[1]}{attrs}></{m[1]}>"
        return f"<{m[1]}{attrs}{empty}>" + "<div>" * (name in ("td", "th"))

    return _TAG.sub(tag, _CELL_END.sub(r"</div>\g<0>", _RUBY.sub(ruby, html))), kinds, readings


@dataclass
class Atom:
    """Lo que no se corta entre páginas: una línea, una imagen, un título entero, una fila de tabla."""
    y0: float
    y1: float
    kind: str = "line"
    lines: list = field(default_factory=list)
    para: int = -1    # párrafo de la línea, y cuál es de cuántas
    line: int = 0
    count: int = 1
    frame: object = None
    notes: list = field(default_factory=list)  # claves de las notas a las que llama (las pone el paginado)


@dataclass
class Frame:
    """Recuadro: su borde de fuera (y0, y1) y dónde empieza y acaba lo de dentro."""
    y0: float
    y1: float
    inner0: float
    inner1: float
    first: int
    last: int


@dataclass
class Cut:
    """Lo que toca a una franja que parte una fila de tabla más alta que la página: las líneas con su base entre lo y hi, y de cada
    celda partida, cuánto sube para que lo que sigue empiece arriba, como en las demás."""
    lo: float
    hi: float
    cells: list = field(default_factory=list)  # [(Rect, puntos)]

    def rise(self, rect, whole=False):
        """Lo que sube algo de una celda partida, o None si no está en ninguna. whole: solo si cabe entero en ella; la caja de un
        texto es la de su letra, más ancha que él."""
        middle = (rect.x0 + rect.x1) / 2
        return next((up for cell, up in self.cells if cell.x0 < middle < cell.x1 and rect.y1 > cell.y0 and rect.y0 < cell.y1
                     and not (whole and (rect.x0 < cell.x0 - 1 or rect.x1 > cell.x1 + 1))), None)


@dataclass
class Line:
    y0: float
    y1: float
    base: float
    size: float
    x0: float
    x1: float


class _Strokes(mupdf.FzPathWalker2):
    """Los tramos rectos de un trazo: MuPDF junta en uno los subrayados de todas las líneas de un párrafo."""

    def __init__(self, path):
        super().__init__()
        self.found, self.at = [], None
        self.use_virtual_moveto()
        self.use_virtual_lineto()
        mupdf.fz_walk_path(mupdf.FzPath(mupdf.ll_fz_keep_path(path)), self, self.m_internal)

    def moveto(self, ctx, x, y):
        self.at = x, y

    def lineto(self, ctx, x, y):
        path = mupdf.FzPath()
        path.fz_moveto(*self.at)
        path.fz_lineto(x, y)
        self.found.append(path)
        self.at = x, y


class _Band(mupdf.FzDevice2):
    """Pasa a otro dispositivo el texto con la base entre lo y hi, y todo lo demás tal cual (lo recorta quien llama).
    Un párrafo es un solo objeto de texto en la tira: recortarlo sin repartir sus letras dejaba en cada página el
    párrafo entero, oculto pero copiable y encontrable."""

    def __init__(self, target, lo, hi, cut=None, base=None, stretches=()):
        super().__init__()
        self.target, self.lo, self.hi, self.cut, self.base, self.stretches = target, lo, hi, cut, base, stretches
        for name in ("fill_text", *_FORWARDED):
            getattr(self, "use_virtual_" + name)()

    def fill_text(self, ctx, text, ctm, colorspace, color, alpha, params):
        if self.hi <= self.lo:
            return
        box = mupdf.ll_fz_bound_text(text, None, ctm)
        moved = self.raised(ctm, self.cut and self.cut.rise(box))
        rows = [s for s in self.stretches if box.y0 < s.base < box.y1]
        if box.y0 >= self.lo and box.y1 <= self.hi and not rows:
            _raw.ll_fz_fill_text(self.target, text, moved, colorspace, color, alpha, params)
            return
        part, span, found = mupdf.FzText(), text.head, False
        out, at, row = part.m_internal, None, None
        while span:
            items, trm = mupdf.FzTextSpan(span), span.trm
            low, high = (self.lo - ctm.f) / ctm.d, (self.hi - ctm.f) / ctm.d
            count = span.len
            # Las letras van por líneas, de arriba abajo, y casi cada tramo es una palabra: con su principio y su final
            # basta para saltarlo o para acabar
            if items.items(0).y >= high:
                break
            if items.items(count - 1).y >= low:
                matrix = mupdf.ll_fz_make_matrix(trm.a, trm.b, trm.c, trm.d, 0, 0)
                font, wmode, bidi, markup, language = (span.font, span.wmode, span.bidi_level, span.markup_dir,
                                                       span.language)
                for n in range(count):
                    item = items.items(n)
                    y = item.y
                    if low <= y < high:
                        if rows and y != at:
                            at, row = y, japanese.find(rows, y * ctm.d + ctm.f)
                        x = item.x
                        matrix.e, matrix.f = (row.moved(x * ctm.a + ctm.e) - ctm.e) / ctm.a if row else x, y
                        _raw.ll_fz_show_glyph(out, font, matrix, item.gid, item.ucs, wmode, bidi, markup, language)
                        found = True
            span = span.next
        if found:
            _raw.ll_fz_fill_text(self.target, out, moved, colorspace, color, alpha, params)

    @staticmethod
    def raised(ctm, up):
        return mupdf.ll_fz_make_matrix(ctm.a, ctm.b, ctm.c, ctm.d, ctm.e, ctm.f - up) if up else ctm

    def drawn(self, name, box, ctm):
        """Dónde se pinta un dibujo de una celda partida (un subrayado, un icono): con su línea. None si va en otra página."""
        up = self.cut.rise(box, True) if box.y1 - box.y0 < (self.hi - self.lo) / 2 else None
        if up is None:  # los bordes y el fondo de la celda: los recorta la franja
            return ctm
        y = self.base(pymupdf.Rect(box.x0, box.y0, box.x1, box.y1)) if name == "stroke_path" else (box.y0 + box.y1) / 2
        return self.raised(ctm, up) if self.lo <= y < self.hi else None


_FORWARDED = ("fill_path", "stroke_path", "clip_path", "clip_stroke_path", "stroke_text", "clip_text",
              "clip_stroke_text", "ignore_text", "fill_shade", "fill_image", "fill_image_mask", "clip_image_mask",
              "pop_clip", "begin_mask", "end_mask", "begin_group", "end_group")


def _forward(name):
    call = getattr(_raw, "ll_fz_" + name)
    bound = {"fill_path": lambda path, _, ctm: mupdf.ll_fz_bound_path(path, None, ctm),
             "stroke_path": lambda path, stroke, ctm: mupdf.ll_fz_bound_path(path, stroke, ctm),
             "fill_image": lambda _, ctm: mupdf.ll_fz_transform_rect(mupdf.ll_fz_make_rect(0, 0, 1, 1), ctm)}.get(name)
    if not bound:
        return lambda self, ctx, *args: call(self.target, *args)
    at = 1 if name == "fill_image" else 2  # qué argumento es su matriz

    def draw(self, ctx, *args):
        for path in _Strokes(args[0]).found if self.cut and name == "stroke_path" else [None]:
            here = args if path is None else (path.m_internal, *args[1:])
            if self.cut:
                ctm = self.drawn(name, bound(*here[:at + 1]), here[at])
                if ctm is None:
                    continue
                here = *here[:at], ctm, *here[at + 1:]
            call(self.target, *here)
    return draw


for _name in _FORWARDED:
    setattr(_Band, _name, _forward(_name))


@dataclass
class Segment:
    """Un tramo de la tira hasta un salto de página forzado por el CSS."""
    drawing: object
    width: float
    atoms: list
    lines: list
    anchors: dict  # id -> altura; los que empiezan por OWN_ID no son del libro
    links: list    # (href, Rect), uno por línea
    readings: list  # (lectura, Rect de su base, color)
    sizes: dict    # id de imagen -> (ancho, alto)
    cells: list    # la caja de cada celda de tabla
    block_boxes: list = field(default_factory=list)  # [(block_id, Rect en tira, kind)] para mapa bidireccional
    stretches: list = field(default_factory=list)  # [japanese.Stretch] de los renglones que se abren hasta el margen

    def cut(self, first, last):
        """El Cut de la franja de esos átomos, o None si no parte ninguna celda entre dos líneas que se pisan."""
        def between(n):
            """Por dónde se separan el átomo n y el anterior, si uno empieza antes de que acabe el otro."""
            if not 0 < n < len(self.atoms):
                return None
            before, after = self.atoms[n - 1], self.atoms[n]
            if before.y1 <= after.y0 or not before.lines or not after.lines:
                return None
            return (max(line.base for line in before.lines) + min(line.base for line in after.lines)) / 2
        lo, hi, y0 = between(first), between(last + 1), self.atoms[first].y0
        inside = lambda y: [cell for cell in self.cells if cell.y0 < y < cell.y1]
        open_cells = inside(lo or y0) if first else []
        if lo is None and hi is None and not open_cells:
            return None
        cut, seen = Cut(y0 if lo is None else lo, self.atoms[last].y1 if hi is None else hi), []
        for cell in open_cells:
            lines = [line for line in self.lines if cell.x0 <= (line.x0 + line.x1) / 2 <= cell.x1 and cell.y0 < line.base < cell.y1]
            old = max((line.base for line in lines if line.base < cut.lo), default=None)
            new = min((line for line in lines if cut.lo <= line.base < cut.hi), key=lambda line: line.base, default=None)
            # una celda con su texto en medio o abajo no sigue: empieza aquí
            going = old is not None and new and 0 < new.y0 - y0 < new.base - old
            cut.cells.append((cell, new.y0 - y0 if going else 0))
            seen.append(cell)
        cut.cells += [(cell, 0) for cell in inside(cut.hi) if cell not in seen]
        return cut

    def base(self, rect):
        """La base de la línea en la que está un trozo de texto."""
        middle = (rect.y0 + rect.y1) / 2
        near = [line for line in self.lines if line.x0 - 1 <= (rect.x0 + rect.x1) / 2 <= line.x1 + 1]
        return min(near, key=lambda line: abs((line.y0 + line.y1) / 2 - middle)).base if near else middle

    def draw(self, device, x, y, y0, y1, above=0, below=0, text=True, cut=None):
        """Pinta la franja y0..y1 con su esquina en (x, y) de la página. above y below: puntos de más para lo que
        asoma (acentos, trazos); el texto, solo el de la franja, o el de cut."""
        target, clip = device.this.m_internal, mupdf.FzRect(0, y - above, 100_000, y + y1 - y0 + below)
        path = mupdf.FzPath()
        path.fz_rectto(clip.x0, clip.y0, clip.x1, clip.y1)
        mupdf.fz_clip_path(device.this, path, 0, mupdf.FzMatrix(), clip)
        if cut and text:
            dy = y - y0
            here = Cut(cut.lo + dy, cut.hi + dy, [(cell + (x, dy, x, dy), up) for cell, up in cut.cells])
            band = _Band(target, here.lo, here.hi, here, lambda rect: self.base(rect - (x, dy, x, dy)) + dy)
        else:
            wide = [s.at(x, y - y0) for s in self.stretches if y0 <= s.base <= y1]
            band = _Band(target, y, y + y1 - y0 if text else y, stretches=wide)
        mupdf.fz_run_display_list(self.drawing, band, mupdf.FzMatrix(1, 0, 0, 1, x, y - y0), clip, mupdf.FzCookie())
        mupdf.fz_close_device(band)
        mupdf.fz_pop_clip(device.this)


def strips(html, css, archive, width, em, measured=False):
    """El dibujo de cada tramo del cuerpo html (con sus <html> y <body>) en una caja de width puntos; con measured,
    (dibujo, posiciones de sus elementos)."""
    # Story recorta lo que pasa de su caja, y MuPDF dibuja fuera de ella el borde derecho de un recuadro: con holgura
    story = pymupdf.Story(html, f"{css}\nhtml {{ margin: 0 {SLACK}pt 0 0; }}", em, archive)
    more = 1
    while more:
        more, filled = story.place(pymupdf.Rect(0, 0, width + SLACK, STRIP))
        events = []
        if measured:  # antes de dibujar: después, Story ya no las da
            story.element_positions(lambda p: events.append((p.open_close, p.id, p.href, pymupdf.Rect(p.rect))))
        box = mupdf.FzRect(-50, -50, width + 50, filled[3] + 50)
        drawing = mupdf.FzDisplayList(box)
        device = mupdf.fz_new_list_device(drawing)
        mupdf.fz_draw_story(story.this, device, mupdf.FzMatrix())
        mupdf.fz_close_device(device)
        yield (drawing, events) if measured else drawing


def lay_out(html, css, archive, width, em, room, kinds=None, readings=None, block_ids=None):
    """[Segment] del cuerpo html en una caja de width puntos. room: alto de la página."""
    return [_segment(drawing, events, width, em, room, kinds or {}, readings or {}, block_ids or {}, japanese.justified(css))
            for drawing, events in strips(html, css, archive, width, em, True)]


class Redraw:
    """Suelta los dibujos de los tramos de un flujo (~0,5 MB por página) y los rehace iguales para pintarlos."""

    def __init__(self, segments, *flow):
        self.segments, self.flow = segments, flow

    def release(self):
        for segment in self.segments:
            segment.drawing = None

    def draw(self):
        for segment, drawing in zip(self.segments, strips(*self.flow)):
            segment.drawing = drawing


def _segment(drawing, events, width, em, room, kinds, readings, block_ids=None, justified=False):
    lines, spans, asian = [], [], set()
    page = pymupdf.TextPage(mupdf.FzStextPage(drawing, mupdf.FzStextOptions()))
    for block in page.extractDICT()["blocks"]:
        for line in block.get("lines", ()):
            inked = [s for s in line["spans"] if s["text"].strip()]
            if inked:
                spans += [(pymupdf.Rect(s["bbox"]), s["color"]) for s in inked]
                big = max(inked, key=lambda s: s["size"])
                base, size = big["origin"][1], big["size"]
                lines.append(Line(base - ASCENT * size, base + DESCENT * size, base, size,
                                  inked[0]["bbox"][0], inked[-1]["bbox"][2]))
                if justified and mostly_japanese(text := "".join(s["text"] for s in inked)):
                    asian.add(id(lines[-1]))
                    lines[-1].x1 -= size * (len(text) - len(text.rstrip("\u3000")))  # el espacio de «！　» no llena el renglón
    shapes = []  # [(operación, caja)] de todo lo pintado
    device = pymupdf.JM_new_bbox_device(shapes, False)
    mupdf.fz_run_display_list(drawing, device, mupdf.FzMatrix(), mupdf.FzRect(mupdf.FzRect.Fixed_INFINITE), mupdf.FzCookie())
    mupdf.fz_close_device(device)
    paths = [pymupdf.Rect(box) for code, box in shapes if code in ("fill-path", "stroke-path", "fill-shade")]
    images = [pymupdf.Rect(box) for code, box in shapes if code.startswith("fill-image")]

    boxes, anchors, links, bases, sizes = {}, {}, [], {}, {}
    for state, ident, href, rect in events:
        if ident:
            anchors.setdefault(ident, rect.y0)
            if kinds.get(ident) == "img":  # MuPDF da bien su tamaño, pero no su altura en la tira
                if rect.width > sizes.get(ident, (0, 0))[0]:
                    sizes[ident] = rect.width, rect.height
                continue
            if ident in readings:
                if rect.width > 0:
                    bases.setdefault(ident, []).append(rect)
                continue
            if state != 3:  # el bloque entero; los trozos de texto que lleva repiten su id
                boxes[ident] = rect if ident not in boxes else boxes[ident] | rect
        if href and rect.width > 0:
            if links and links[-1][0] == href and abs(links[-1][1].y0 - rect.y0) < 1:
                links[-1][1].include_rect(rect)
            else:
                links.append((href, pymupdf.Rect(rect)))
    wide = japanese.stretches(lines, asian, [box for ident, box in boxes.items() if kinds.get(ident) == "p"],
                              images + paths) if asian else []
    for rect in [rect for _, rect in links] + [part for parts in bases.values() for part in parts] if wide else ():
        if row := japanese.find(wide, rect.y1 - .25 * rect.height):
            rect.x0, rect.x1 = row.moved(rect.x0), row.moved(rect.x1)
    shown = []
    for ident, parts in bases.items():
        rect = pymupdf.Rect(parts[0])
        for part in parts[1:]:
            if abs(part.y0 - rect.y0) < 1:  # partida entre líneas: la lectura va sobre el primer trozo
                rect |= part
        middle = pymupdf.Point((rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2)
        shown.append((readings[ident], rect, next((color for box, color in spans if middle in box), 0)))
    atoms = _atoms(lines, images, boxes, paths, shown, kinds, em, room)
    cells = [box for ident, box in boxes.items() if kinds.get(ident) == "cell"]
    block_boxes = []
    if block_ids:
        for ident, (blk_id, blk_kind) in block_ids.items():
            if ident in boxes and boxes[ident].height > 0:
                block_boxes.append((blk_id, boxes[ident], blk_kind))
            elif ident in anchors and ident in sizes:
                y = anchors[ident]
                sw, sh = sizes[ident]
                block_boxes.append((blk_id, pymupdf.Rect(0, y, sw, y + sh), blk_kind))
        block_boxes.sort(key=lambda item: (item[1].y0, item[1].x0))
    return Segment(drawing, width, atoms, lines, anchors, links, shown, sizes, cells, block_boxes, wide)


def _atoms(lines, images, boxes, paths, readings, kinds, em, room):
    """Los Atom de la tira, de arriba abajo, con su párrafo y su recuadro."""
    raw = [Atom(line.y0, line.y1, "line", [line]) for line in lines]
    raw += [Atom(box.y0, box.y1, "image") for box in images]
    of_kind = lambda kind: [box for ident, box in boxes.items() if kinds.get(ident) == kind]
    for box in of_kind("brk"):
        raw.append(Atom(box.y0 - 1, max(box.y1, box.y0) + 1, "brk"))
    for box in of_kind("row"):
        if 0 < box.height < ROW_SHARE * room:
            raw.append(Atom(box.y0 - 0.4, box.y1 + 0.4, "row"))
    for box in of_kind("head"):
        if box.height <= 0:  # título oculto
            continue
        around = pymupdf.Rect(box)
        for path in paths:  # su filete, su fondo o su recuadro
            if path.y0 >= box.y0 - 1.2 * em and path.y1 <= box.y1 + 1.2 * em:
                around |= path
        raw.append(Atom(around.y0, around.y1, "head"))
    for _, box, _ in readings:  # la lectura del furigana sobresale de su línea
        raw.append(Atom(box.y0 - 0.5 * box.height, box.y1, "line"))
    raw.sort(key=lambda a: (a.y0, a.y1))
    atoms = []
    rank = {"head": 3, "row": 2, "image": 1, "brk": 1, "line": 0}
    for atom in raw:
        last = atoms[-1] if atoms else None
        if last and last.y1 - atom.y0 > 0.4 * min(last.y1 - last.y0, atom.y1 - atom.y0):
            last.y1 = max(last.y1, atom.y1)
            last.lines += atom.lines
            last.kind = max(last.kind, atom.kind, key=rank.get)
        else:
            atoms.append(atom)
    # Más alto que la página (una celda larguísima): se corta entre sus líneas
    atoms = [part for atom in atoms for part in (_lines_of(atom) if atom.y1 - atom.y0 > room and atom.lines else [atom])]

    paragraphs = sorted((box for box in of_kind("p") if box.height > 0), key=lambda box: box.y0)
    tops, groups = [box.y0 for box in paragraphs], {}
    for atom in atoms:
        middle = (atom.y0 + atom.y1) / 2
        n = bisect_right(tops, middle) - 1
        if atom.kind == "line" and n >= 0 and middle <= paragraphs[n].y1 + 1:
            atom.para = n
            groups.setdefault(n, []).append(atom)
    for group in groups.values():
        for n, atom in enumerate(group):
            atom.line, atom.count = n, len(group)

    for box in sorted(of_kind("frame"), key=lambda box: box.y0):
        inside = [n for n, atom in enumerate(atoms) if box.y0 - 1 <= (atom.y0 + atom.y1) / 2 <= box.y1 + 1]
        if not inside:
            continue
        # Su borde y su fondo: lo pintado a su alrededor, sin llegar al recuadro vecino
        margin, y0, y1 = 0.9 * em + 2, box.y0, box.y1
        for path in paths:
            if path.y0 >= box.y0 - margin and path.y1 <= box.y1 + margin:
                y0, y1 = min(y0, path.y0), max(y1, path.y1)
        first, last = atoms[inside[0]], atoms[inside[-1]]
        frame = Frame(y0, y1, first.y0, last.y1, inside[0], inside[-1])
        first.y0, last.y1 = min(y0, first.y0), max(y1, last.y1)
        for n in inside:
            atoms[n].frame = frame
    return atoms


def _lines_of(atom):
    """El átomo partido en sus líneas; las de la misma altura, juntas."""
    parts = []
    for line in sorted(atom.lines, key=lambda line: line.base):
        if parts and line.base - parts[-1].lines[0].base < 0.5 * line.size:
            parts[-1].lines.append(line)
            parts[-1].y0 = min(parts[-1].y0, line.y0)
            parts[-1].y1 = max(parts[-1].y1, line.y1)
        else:
            parts.append(Atom(line.y0, max(line.y1, parts[-1].y1 if parts else line.y1), "line", [line]))
    parts[0].y0, parts[-1].y1 = atom.y0, atom.y1
    return parts
