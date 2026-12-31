"""Estructuras y detección geométrica de bordes y fondos de tablas en páginas PDF."""

import collections
from bisect import bisect_left, bisect_right
from dataclasses import dataclass

import pymupdf

from .markup import TABLE_NEW, table_align
from .model import Block, Row

BAND = 0.12
COLUMN_TOLERANCE = 4

@dataclass
class _TableRow:
    cells: list[list[Row]]
    box: tuple
    backgrounds: tuple = ()
    options: tuple = ()  # celdas unidas y alineación de cada celda

    def signature(self):
        return tuple(" ".join(r.text for r in cell) for cell in self.cells)


@dataclass
class _Table:
    box: pymupdf.Rect
    columns: tuple
    rows: list[_TableRow]
    head: bool
    borders: tuple
    style: tuple = ()  # ancho, posición y borde (color, doble) de toda la tabla

    def ends(self, height):
        """¿Llega al pie de su página?"""
        return self.box.y1 >= (1 - BAND) * height

    def starts(self, height):
        """¿Empieza en la cabeza de su página?"""
        return self.box.y0 <= BAND * height

    def follows(self, previous, previous_height, height):
        return (bool(self.columns) and previous.ends(previous_height) and self.starts(height)
                and len(self.columns) == len(previous.columns)
                and all(abs(a - b) <= COLUMN_TOLERANCE for a, b in zip(self.columns, previous.columns)))

    def match(self, other):
        """Una fila suelta no dice si la tabla lleva rayas entre filas: lo dice el resto, en la página de al lado."""
        if len(self.rows) == 1:
            inside = "sin-horizontales"
            self.borders = tuple(b for b in self.borders if b != inside) + ((inside,) if inside in other.borders else ())

    def blocks(self, page, first=True, repeated=False):
        blocks = []
        for i, row in enumerate(self.rows):
            if i == 0 and repeated:
                continue
            head = first and i == 0 and self.head
            options = list(self.borders) + list(self.style) + list(row.options)
            if first and i == 0 and not head:
                options.append(TABLE_NEW)
            if any(row.backgrounds):
                options.append("fondos-" + "-".join(c or "_" for c in row.backgrounds))
            text = " | ".join("<br/>".join(r.html for r in cell).replace("|", "&#124;") for cell in row.cells)
            blocks.append(Block("p", page, text, align=table_align(head, options), rect=row.box))
        return blocks


def _grid_edges(drawings):
    """Separa bordes y fondos para pedir la malla y conservar su aspecto."""
    horizontal, vertical, fills = [], [], []
    for drawing in drawings:
        stroke = "s" in drawing["type"]
        fill = drawing.get("fill")
        for kind, *points in drawing["items"]:
            if kind == "re":
                r = points[0]
                if not r.width or not r.height:
                    continue
                if fill is not None:
                    fills.append((r, fill))
                for length, thickness, low, high, start, end, edges in (
                    (r.width, r.height, r.y0, r.y1, r.x0, r.x1, horizontal),
                    (r.height, r.width, r.x0, r.x1, r.y0, r.y1, vertical),
                ):
                    # Las tiras de Witch 1 forman bordes aunque el PDF las dibuje rellenas.
                    if fill is not None and thickness <= 3 < length:
                        edges.append(((low + high) / 2, start, end))
                    elif stroke and min(length, thickness) > 3:
                        edges.extend((p, start, end) for p in (low, high))
            elif kind == "l" and stroke:
                a, b = points
                if abs(a.y - b.y) < 1 and abs(a.x - b.x) > 3:
                    horizontal.append(((a.y + b.y) / 2, min(a.x, b.x), max(a.x, b.x)))
                elif abs(a.x - b.x) < 1 and abs(a.y - b.y) > 3:
                    vertical.append(((a.x + b.x) / 2, min(a.y, b.y), max(a.y, b.y)))
    return horizontal, vertical, fills


def _tile_strokes(infos):
    """Word pinta el borde discontinuo de una celda con imágenes diminutas en fila (5,8 × 0,7 pt en el Archivista de
    Lunaria), no con trazos. Junta cada fila de piezas en una tira, como las rellenas que lee _grid_edges."""
    runs = collections.defaultdict(list)
    for info in infos:
        r = pymupdf.Rect(info["bbox"])
        if 0 < min(r.width, r.height) <= 1.5 and max(r.width, r.height) <= 12:
            flat = r.width > r.height
            runs[flat, round(r.y0 if flat else r.x0), round(r.y1 if flat else r.x1)].append(r)
    strips = []
    for (flat, _, _), pieces in runs.items():
        pieces.sort(key=lambda r: r.x0 if flat else r.y0)
        strip = pieces[0]
        for r in pieces[1:]:
            if (r.x0 - strip.x1 if flat else r.y0 - strip.y1) <= 1.5:
                strip = strip | r
            else:
                strips.append(strip)
                strip = r
        strips.append(strip)
    return [{"type": "f", "fill": (0, 0, 0), "rect": s, "items": [("re", s, 1)]}
            for s in strips if max(s.width, s.height) > 3]


def _grid_tracks(rows, columns):
    """Barre las filas manteniendo un bit por columna activa, sin enumerar todos los cruces."""
    xs = sorted({x for x, _, _ in columns})
    rounded = [round(x) for x in xs]
    positions = {x: i for i, x in enumerate(xs)}
    starts = sorted((a - 3, positions[x]) for x, a, _ in columns)
    ends = sorted((b + 3, positions[x]) for x, _, b in columns)
    counts = [0] * len(xs)
    active = start = end = 0
    tracks = []
    last, crossings = None, 0
    for y, a, b in sorted(rows):
        while start < len(starts) and starts[start][0] <= y:
            i = starts[start][1]
            counts[i] += 1
            active |= 1 << i
            start += 1
        while end < len(ends) and ends[end][0] < y:
            i = ends[end][1]
            counts[i] -= 1
            if not counts[i]:
                active &= ~(1 << i)
            end += 1
        if last != round(y):
            last, crossings = round(y), 0
        if tracks and last <= tracks[-1] + 3:
            continue
        left, right = bisect_left(xs, a - 3), bisect_right(xs, b + 3)
        crossings |= active & ((1 << right) - (1 << left))
        if crossings:
            # La doble línea de Witch 1 cuenta como un solo borde: exige otro a más de 3 pt de ambos extremos.
            low = rounded[(crossings & -crossings).bit_length() - 1]
            high = rounded[crossings.bit_length() - 1]
            lo, hi = bisect_right(rounded, low + 3), bisect_left(rounded, high - 3)
            if lo < hi and crossings & ((1 << hi) - (1 << lo)):
                tracks.append(last)
                if len(tracks) == 3:
                    return True
    return False


def _has_grid(horizontal, vertical):
    # Tres ejes en cada sentido dejan sitio para 2 × 2. Las esquinas de un marco solo dan dos.
    return (len(horizontal) >= 3 and len(vertical) >= 3 and _grid_tracks(horizontal, vertical)
            and _grid_tracks(vertical, horizontal))


def _cell_grid_boxes(fills):
    """Encuentra fondos contiguos en 2 × 2. Las bandas de Re Zero y World Project quedan fuera."""
    bands = collections.defaultdict(list)
    for box, color in fills:
        if min(box.width, box.height) > 3:
            bands[round(box.y0), round(box.y1)].append((box, color))
    pairs = collections.defaultdict(list)
    for band in bands.values():
        band.sort(key=lambda pair: pair[0].x0)
        for (a, ca), (b, cb) in zip(band, band[1:]):
            if abs(a.x1 - b.x0) <= 3:
                pairs[round(a.x0), round(a.x1), round(b.x1)].append((a, b, ca != (1, 1, 1) or cb != (1, 1, 1)))
    boxes = set()
    for stack in pairs.values():
        stack.sort(key=lambda pair: pair[0].y0)
        start = 0
        for end, following in enumerate([*stack[1:], None], 1):
            if following is not None and abs(stack[end - 1][0].y1 - following[0].y0) <= 3:
                continue
            group = stack[start:end]
            if len(group) >= 2 and any(colored for _, _, colored in group):
                boxes.update(tuple(box) for a, b, _ in group for box in (a, b))
            start = end
    return sorted(boxes)


def _table_borders(box, horizontal, vertical):
    def strokes(edges, low, high, start, end):
        return [p for p, a, b in edges if low - 3 <= p <= high + 3 and a < end and b > start]

    ys = strokes(horizontal, box.y0, box.y1, box.x0, box.x1)
    xs = strokes(vertical, box.x0, box.x1, box.y0, box.y1)
    return tuple(option for positions, low, high, before, after, inside in (
        (ys, box.y0, box.y1, "sin-arriba", "sin-abajo", "sin-horizontales"),
        (xs, box.x0, box.x1, "sin-izquierda", "sin-derecha", "sin-verticales"),
    ) for option, present in (
        (before, any(abs(p - low) <= 3 for p in positions)), (after, any(abs(p - high) <= 3 for p in positions)),
        (inside, any(low + 3 < p < high - 3 for p in positions)),
    ) if not present)


def _cell_background(box, fills, table):
    for rect, rgb in reversed(fills):
        # 0,8: Word deja el relleno dentro del borde de la celda (89 % en la matriz del Archivista de Lunaria)
        if not rect.contains(table) and abs(rect & box) >= abs(box) * 0.8:
            color = "".join(f"{round(c * 255):02x}" for c in rgb)
            return color if color != "ffffff" else None
    return None


def _table_header(rows):
    first, *rest = rows
    filled = [cell for cell in first.cells if cell]
    bold = len(filled) >= 2 and all(r.bold for cell in filled for r in cell)
    body_bold = all(r.bold for row in rest for cell in row.cells for r in cell)
    # Una primera fila sin fondo sobre filas sombreadas (totales) no es cabecera
    shaded = (None not in first.backgrounds and len(set(first.backgrounds)) == 1
              and all(row.backgrounds != first.backgrounds for row in rest))
    return bold and not body_bold or shaded


