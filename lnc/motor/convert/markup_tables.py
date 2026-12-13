"""Opciones, rejilla, bordes, colores y renderizado HTML de tablas nativas de LightScriptor."""

import html
import re
from typing import NamedTuple

from .markup import (
    ALIGN_PREFIX,
    BORDER_PRESETS,
    BORDER_SIDES,
    BOX_KINDS,
    CELL_ALIGN,
    CELL_ALIGNS,
    CELL_BGS,
    CELL_BORDERS,
    CELL_ROWSPANS,
    CELL_SPANS,
    CELL_VALIGN,
    CELL_VALIGNS,
    COL_WIDTHS,
    FRAME_COLOR,
    FRAME_COLORS,
    FRAME_PREFIX,
    NO_GLOW,
    TABLE_ALIGNS,
    TABLE_BORDERS,
    TABLE_BORDER_STYLES,
    TABLE_CELL,
    TABLE_NEW,
    TABLE_OPTIONS,
    TABLE_POS,
    TABLE_PREFIX,
    TABLE_STYLES,
    TABLE_WIDTH,
    _ALIGN_LETTER,
    _BORDER_SIDE_CODE,
    _BORDER_STYLE_CODE,
    _CODE_BORDER_SIDE,
    _CODE_BORDER_STYLE,
    _SIDE_BORDER_RE,
    _TABLE_BORDER_CSS,
    _unclosed,
    box_border,
    box_kind,
    frame_align,
    frame_prefix,
    frame_style,
)

def table_starts(align):
    """¿La fila de tabla empieza una tabla nueva? Sí con cabecera o con «nueva»."""
    head, options = table_options(align)
    return head or TABLE_NEW in options


def table_align(head=False, options=()):
    """Alineación (Block.align) de una fila de tabla: "table", "table-head" y sus opciones tras «:»."""
    colors = {m[1]: m[0] for o in options if (m := FRAME_COLOR.fullmatch(o))}
    no_glow = NO_GLOW in options and "brillo" not in colors
    widths = [o for o in options if TABLE_WIDTH.fullmatch(o) and 20 <= int(o[6:]) < 100][:1]
    chosen = ([TABLE_NEW] * (TABLE_NEW in options and not head)
              + [o for o in TABLE_ALIGNS if o in options] + [o for o in options if CELL_ALIGN.fullmatch(o)][:1]
              + [o for o in options if CELL_VALIGN.fullmatch(o)][:1] + [o for o in options if CELL_SPANS.fullmatch(o)][:1]
              + [o for o in options if CELL_ROWSPANS.fullmatch(o)][:1]
              + [o for o in options if CELL_BGS.fullmatch(o)][:1]
              + [o for o in options if CELL_BORDERS.fullmatch(o)][:1]
              + [o for o in TABLE_BORDERS if o in options] + [o for o in options if COL_WIDTHS.fullmatch(o)][:1]
              + [o for o in options if o in TABLE_STYLES][:1]
              + [o for o in options if o in TABLE_BORDER_STYLES][:1]
              + widths + [o for o in options if o in TABLE_POS][:1]
              + [NO_GLOW] * no_glow + [colors[name] for name in FRAME_COLORS if name in colors])
    return ("table-head" if head else "table") + (":" + " ".join(chosen) if chosen else "")


def table_kept(options):
    """Conserva las opciones de tabla completa (bordes, anchos, estilo, posición y colores) al editar una fila."""
    return [o for o in options if o in TABLE_BORDERS or o in TABLE_STYLES or o in TABLE_BORDER_STYLES
            or o in TABLE_POS or o == NO_GLOW or COL_WIDTHS.fullmatch(o) or TABLE_WIDTH.fullmatch(o)
            or FRAME_COLOR.fullmatch(o)]


def table_colors(options):
    """{nombre de FRAME_COLORS: '#rrggbb'} de las opciones de una tabla; 'brillo': 'none' si lleva sin-brillo."""
    colors = {m[1]: "#" + m[2] for o in options if (m := FRAME_COLOR.fullmatch(o))}
    if NO_GLOW in options and "brillo" not in colors:
        colors["brillo"] = "none"
    return colors


def table_width(options):
    """Ancho de la tabla en % (20..99), o 100 si no se indicó."""
    for o in options:
        if m := TABLE_WIDTH.fullmatch(o):
            val = int(m[1])
            if 20 <= val < 100:
                return val
    return 100


def table_pos(options):
    """Posición de la tabla ('pos-centro', 'pos-derecha' o '')."""
    return next((o for o in options if o in TABLE_POS), "")


def table_border_style(options):
    """Estilo de borde de tabla ('borde-doble', 'borde-punteado', 'borde-discontinuo' o '')."""
    return next((o for o in options if o in TABLE_BORDER_STYLES), "")


def cell_bgs(options, count):
    """['#rrggbb' o ''] de las count celdas de una fila según su «fondos-…»."""
    raw = next((o.split("-")[1:] for o in options if CELL_BGS.fullmatch(o)), [])
    return [("" if v == "_" else "#" + v) for v in (raw + ["_"] * count)[:count]]


def cell_bgs_options(colors):
    """Opción «fondos-…» para una fila con esos colores de celda ('#rrggbb' o '')."""
    clean = [(c or "").lstrip("#").lower() for c in colors]
    clean = [c if len(c) == 6 and all(ch in "0123456789abcdef" for ch in c) else "_" for c in clean]
    while clean and clean[-1] == "_":
        clean.pop()
    return ["fondos-" + "-".join(clean)] if clean else []


def parse_cell_border_token(token):
    """Token de bordes propios de una celda ('_' o 't0_bd3ffd700') -> {lado: {style, width, color}}."""
    if not token or token == "_":
        return {}
    out = {}
    for part in token.split("_"):
        if m := _SIDE_BORDER_RE.fullmatch(part):
            side = _CODE_BORDER_SIDE[m[1]]
            if m[2] == "0":
                out[side] = {"style": "none", "width": 0, "color": ""}
            else:
                st = _CODE_BORDER_STYLE[m[3]]
                w = int(m[4]) if m[4] else 0
                col = "#" + m[5] if m[5] else ""
                if st or w or col:
                    out[side] = {"style": st, "width": w, "color": col}
    return out


def encode_cell_border(spec):
    """{lado: {style, width, color}} de una celda -> token canónico ('_' si no lleva bordes propios)."""
    if not isinstance(spec, dict) or not spec:
        return "_"
    parts = []
    for side in BORDER_SIDES:
        entry = spec.get(side)
        if not isinstance(entry, dict):
            continue
        code = _BORDER_SIDE_CODE[side]
        st = (entry.get("style") or "").lower()
        if st == "none":
            parts.append(f"{code}0")
            continue
        if st not in _BORDER_STYLE_CODE:
            st = ""
        try:
            w = int(entry.get("width") or 0)
        except (TypeError, ValueError):
            w = 0
        w = w if 1 <= w <= 10 else 0
        raw_col = (entry.get("color") or "").lstrip("#").lower()
        col = raw_col if len(raw_col) == 6 and all(ch in "0123456789abcdef" for ch in raw_col) else ""
        if st or w or col:
            parts.append(f"{code}{_BORDER_STYLE_CODE[st]}{str(w) if w else ''}{col}")
    return "_".join(parts) if parts else "_"


def cell_borders(options, count):
    """[{lado: {style, width, color}}, …] de las count celdas de una fila según su «bordes-…»."""
    raw = next((o.split("-")[1:] for o in options if CELL_BORDERS.fullmatch(o)), [])
    return [parse_cell_border_token(v) for v in (raw + ["_"] * count)[:count]]


def cell_borders_options(borders):
    """Opción «bordes-…» para una fila con esos bordes propios por celda."""
    clean = [encode_cell_border(spec) for spec in (borders or ())]
    while clean and clean[-1] == "_":
        clean.pop()
    return ["bordes-" + "-".join(clean)] if clean else []


def effective_cell_border(options, side, first, last, left, right, override=None, colors=None, style=""):
    """(ancho_px, estilo_css, color_hex) efectivo de un lado de celda, combinando el borde global y el propio."""
    colors = table_colors(options) if colors is None else colors
    t_style = style or next((o for o in options if o in TABLE_STYLES), "")
    base_style = _TABLE_BORDER_CSS.get(table_border_style(options), "solid")
    base_width = 3 if base_style == "double" else 1
    base_color = colors.get("borde") or ("#00219b" if t_style == "juego" else "#888888")
    if isinstance(override, dict) and override:
        ov_style = (override.get("style") or "").lower()
        if ov_style == "none":
            return 0, "none", ""
        eff_style = ov_style if ov_style in ("solid", "double", "dotted", "dashed") else base_style
        eff_width = int(override.get("width") or 0) or (3 if eff_style == "double" else 1)
        if eff_style == "double" and eff_width < 3:
            eff_width = 3
        eff_color = override.get("color") or base_color
        return eff_width, eff_style, eff_color
    gone = {
        "top": ("sin-arriba" if first else "sin-horizontales") in options,
        "bottom": ("sin-abajo" if last else "sin-horizontales") in options,
        "left": ("sin-izquierda" if left else "sin-verticales") in options,
        "right": ("sin-derecha" if right else "sin-verticales") in options,
    }[side]
    if gone:
        return 0, "none", ""
    return base_width, base_style, base_color


_OPP_SIDE = {"top": "bottom", "bottom": "top", "left": "right", "right": "left"}


def apply_selection_borders(rects, borders_map, selected, edge, spec=None):
    """Aplica spec ({style, width, color} o None para heredar) a los bordes edge ('top'|'bottom'|'left'|'right'|
    'outer'|'inner_h'|'inner_v'|'all'|'reset') de las celdas selected (conjunto de (r, c)) y sincroniza el lado
    compartido de las celdas vecinas para que border-collapse pinte el trazo pedido en Qt y en cualquier lector."""
    if not selected:
        return borders_map
    if edge == "reset":
        for rc in selected:
            borders_map[rc] = {}
        return borders_map
    occ = {}
    for r, c, rs, cs in rects:
        for rr in range(r, r + rs):
            for cc in range(c, c + cs):
                occ[rr, cc] = (r, c, rs, cs)

    def neighbors_of(r, c, rs, cs, side):
        if side == "top":
            return {occ[r - 1, cc] for cc in range(c, c + cs) if (r - 1, cc) in occ}
        if side == "bottom":
            return {occ[r + rs, cc] for cc in range(c, c + cs) if (r + rs, cc) in occ}
        if side == "left":
            return {occ[rr, c - 1] for rr in range(r, r + rs) if (rr, c - 1) in occ}
        return {occ[rr, c + cs] for rr in range(r, r + rs) if (rr, c + cs) in occ}

    def put(rc, side, value):
        cell_d = dict(borders_map.get(rc) or {})
        if value is None:
            cell_d.pop(side, None)
        else:
            cell_d[side] = dict(value)
        borders_map[rc] = cell_d

    for r, c, rs, cs in rects:
        if (r, c) not in selected:
            continue
        for side in BORDER_SIDES:
            nbs = neighbors_of(r, c, rs, cs, side)
            has_in = any((nr, nc) in selected for nr, nc, _, _ in nbs)
            has_out = not nbs or any((nr, nc) not in selected for nr, nc, _, _ in nbs)
            want = (
                edge == "all"
                or (edge == side and has_out)
                or (edge == "outer" and has_out)
                or (edge == "inner_h" and side in ("top", "bottom") and has_in)
                or (edge == "inner_v" and side in ("left", "right") and has_in)
            )
            if not want:
                continue
            put((r, c), side, spec)
            opp = _OPP_SIDE[side]
            for nr, nc, nrs, ncs in nbs:
                if (nr, nc) in selected:
                    continue
                # Si la celda vecina no sobrepasa nuestra selección en ese eje, reflejamos exactamente el mismo borde;
                # si es una celda unida más ancha/alta, suprimimos su lado para no pisar el nuestro.
                if side in ("top", "bottom"):
                    boundary_row = r if side == "top" else r + rs - 1
                    fits = all((boundary_row, cc) in occ and occ[boundary_row, cc][:2] in selected
                               for cc in range(nc, nc + ncs))
                else:
                    boundary_col = c if side == "left" else c + cs - 1
                    fits = all((rr, boundary_col) in occ and occ[rr, boundary_col][:2] in selected
                               for rr in range(nr, nr + nrs))
                if fits:
                    put((nr, nc), opp, spec)
                elif spec is not None:
                    put((nr, nc), opp, {"style": "none", "width": 0, "color": ""})
    return borders_map


def table_css(options, style=""):
    """CSS en línea del elemento <table class="tabla …"> según su ancho, posición, colores y brillo."""
    rules = []
    w = table_width(options)
    pos = table_pos(options)
    if w < 100:
        rules.append(f"width: {w}%")
        if pos == "pos-centro":
            rules.append("margin: 0.8em auto")
        elif pos == "pos-derecha":
            rules.append("margin: 0.8em 0 0.8em auto")
    colors = table_colors(options)
    if "fondo" in colors:
        rules.append(f"background-color: {colors['fondo']}")
    if "texto" in colors:
        rules.append(f"color: {colors['texto']}")
    if colors.get("brillo") == "none":
        rules.append("box-shadow: none; text-shadow: none")
    elif "brillo" in colors:
        glow = colors["brillo"]
        rules.append(f"box-shadow: 0 0 10px 1px {glow}")
        if style == "juego":
            rules.append(f"text-shadow: -1px 0 10px {glow}, -1px 0 6px {glow}")
    return "; ".join(rules)


def col_widths(options, count):
    """[% de cada una] de las count columnas según su «anchos-…», o None si no lleva o es de otro número de ellas."""
    widths = next(([int(n) for n in o.split("-")[1:]] for o in options if COL_WIDTHS.fullmatch(o)), None)
    return widths if widths and len(widths) == count and all(widths) else None


def widths_option(widths):
    """«anchos-…» de esos % (enteros que suman 100)."""
    return "anchos-" + "-".join(str(w) for w in widths)


def cell_aligns(options, count):
    """Letras de CELL_ALIGNS de las count celdas de una fila: las de su «alinear-…», si no la de toda la fila."""
    codes = next((o[8:] for o in options if CELL_ALIGN.fullmatch(o)), None)
    if codes is None:
        codes = _ALIGN_LETTER[next((o for o in options if o in TABLE_ALIGNS), "")] * count
    return (codes + "i" * count)[:count]


def cell_valigns(options, count):
    """Letras de CELL_VALIGNS de las count celdas de una fila (las que faltan, arriba)."""
    codes = next((o[9:] for o in options if CELL_VALIGN.fullmatch(o)), "")
    return (codes + "a" * count)[:count]


def valign_options(codes):
    """Opción de alineación vertical de una fila con esas letras: ninguna si todas arriba."""
    return ["vertical-" + codes.rstrip("a")] if codes.strip("a") else []


def cell_spans(options, count):
    """Columnas que ocupa cada una de las count celdas de una fila (las que faltan, una)."""
    spans = next(([max(1, int(n)) for n in o.split("-")[1:]] for o in options if CELL_SPANS.fullmatch(o)), [])
    return (spans + [1] * count)[:count]


def spans_options(spans):
    """Opción de celdas unidas de una fila con esos anchos en columnas: ninguna si ninguna está unida."""
    return ["unir-" + "-".join(map(str, spans))] if any(s > 1 for s in spans) else []


def cell_rowspans(options, count):
    """Filas que ocupa cada celda de la fila; las que faltan ocupan una."""
    heights = next(([max(1, int(n)) for n in o.split("-")[1:]] for o in options if CELL_ROWSPANS.fullmatch(o)), [])
    return (heights + [1] * count)[:count]


def rowspans_options(heights):
    """Omite los unos finales, que ya son el alto por defecto."""
    end = max((i for i, height in enumerate(heights, 1) if height > 1), default=0)
    return ["alto-" + "-".join(map(str, heights[:end]))] if end else []


def table_row(body, options):
    cells = table_cells(body)
    return cells, cell_spans(options, len(cells)), cell_rowspans(options, len(cells))


class TableCell(NamedTuple):
    index: int | None
    column: int
    colspan: int
    rowspan: int


def table_grid(rows):
    """Columnas, celdas propias y origen de posiciones ocupadas. Cada fila trae (celdas, anchos, altos)."""
    grid, occupied = [], {}
    for r, (cells, spans, heights) in enumerate(rows):
        placed, col = [], 0
        # Un cuerpo vacío solo necesita celda si al final queda una columna libre.
        if cells != [""] or any(s > 1 for s in (*spans, *heights)):
            for n in range(len(cells)):
                span = spans[n] if n < len(spans) else 1
                height = min(heights[n] if n < len(heights) else 1, len(rows) - r)
                while any((r, c) in occupied for c in range(col, col + span)):
                    col += 1
                placed.append(TableCell(n, col, span, height))
                for rr in range(r, r + height):
                    for c in range(col, col + span):
                        occupied[rr, c] = r, col
                col += span
        grid.append(placed)
    cols = max((c + 1 for _, c in occupied), default=1)
    for r, placed in enumerate(grid):
        free = [c for c in range(cols) if (r, c) not in occupied]
        if not placed and free and rows[r][0] == [""]:
            placed.append(TableCell(0, free.pop(0), 1, 1))
        placed.extend(TableCell(None, c, 1, 1) for c in free)
        placed.sort(key=lambda cell: cell.column)
    return cols, grid, occupied


def table_rectangle(top, left, height, width, cells):
    """Amplía la selección hasta incluir enteras las celdas que toca; None si abarca una sola."""
    bottom, right = top + height, left + width
    while True:
        touched = [(r, c, h, w) for r, c, h, w in cells if r < bottom and c < right and r + h > top and c + w > left]
        if len(touched) < 2:
            return None
        bounds = (min(r for r, _, _, _ in touched), min(c for _, c, _, _ in touched),
                  max(r + h for r, _, h, _ in touched), max(c + w for _, c, _, w in touched))
        if bounds == (top, left, bottom, right):
            return top, left, bottom - top, right - left
        top, left, bottom, right = bounds


def cell_widths(options, count, *, placed=None, columns=None):
    """Suma los anchos de las columnas de cada celda para la hoja web, que muestra las filas por separado."""
    if placed is None:
        columns, (placed,), _ = table_grid([([None] * count, cell_spans(options, count), [])])
        widths = col_widths(options, columns) or ([100 / columns] * columns if columns > count else None)
        if not widths or not count:
            return [None] * count
    else:
        widths = col_widths(options, columns) or [100 / columns] * columns
        total = sum(widths)
        widths = [100 * width / total for width in widths]
    return [round(sum(widths[col:col + span]), 2) for _, col, span, _ in placed]


def align_options(codes):
    """Opciones de alineación de una fila con esas letras: ninguna si todas a la izquierda, la de la fila si son
    todas iguales y «alinear-…» si no."""
    if not codes.strip("i"):
        return []
    if len(set(codes)) == 1:
        return [next(word for word, letter in _ALIGN_LETTER.items() if letter == codes[0])]
    return ["alinear-" + codes.rstrip("i")]


def with_cell_aligns(options, codes):
    """Cambia la alineación de las celdas y conserva el formato de la tabla."""
    return table_kept(options) + align_options(codes)


def table_options(align):
    """(cabecera, [opciones]) de la alineación de una fila de tabla."""
    kind, _, chosen = align.partition(":")
    return kind == "table-head", chosen.split()


def align_prefix(align):
    """Prefijo de línea de una alineación (ALIGN_PREFIX, y las tablas con sus opciones); "" si no lleva."""
    if align.startswith("table"):
        head, options = table_options(align)
        return "<tabla" + " cabecera" * head + "".join(" " + o for o in options) + ">"
    if align in ALIGN_PREFIX:
        return ALIGN_PREFIX[align]
    return frame_prefix(align) if align.startswith("frame") else ""


def prefix_align(prefix):
    """Alineación de un prefijo de línea, al revés que align_prefix; "" si no es de una."""
    if m := TABLE_PREFIX.fullmatch(prefix):
        words = m[1].split()
        return table_align("cabecera" in words, words)
    if m := FRAME_PREFIX.fullmatch(prefix):
        words = m[1].split()
        side = "center" if "centro" in words else "right" if "derecha" in words else ""
        return frame_align(side, next((w for w in words if w in BOX_KINDS), ""), frame_style(words))
    return next((a for a, p in ALIGN_PREFIX.items() if p == prefix), "")


def group_table_blocks(blocks, breaks=()):
    """Agrupa las filas contiguas y deja los demás bloques sueltos; cada cabecera abre otra tabla."""
    run = []
    for k, block in blocks:
        table = block.kind == "p" and block.align.startswith("table") and k not in breaks
        # un hueco en k (una ilustración quitada) también separa: en el editor eran dos tablas
        if run and (not table or table_starts(block.align) or k != run[-1][0] + 1):
            yield True, run
            run = []
        if table:
            run.append((k, block))
        else:
            yield False, [(k, block)]
    if run:
        yield True, run


def table_parts(rows, marks=None, *, epub2=False):
    """Una pieza XHTML por fila (texto, cabecera, opciones), para colocar su sello y sus marcas de página."""
    if not rows:
        return []
    parsed = [table_row(body, options) for body, _, options in rows]
    cols, grid, occupied = table_grid(parsed)
    head, options = rows[0][1:]
    # XHTML 1.1 exige al menos una fila de cuerpo si hay thead.
    # Un alto que sale de la cabecera necesita compartir el grupo de filas con el cuerpo.
    thead = head and (len(rows) > 1 or not epub2) and all(cell.rowspan == 1 for cell in grid[0])
    style = next((o for o in options if o in TABLE_STYLES), "")
    widths = col_widths(options, cols) or [100 / cols] * cols
    columns = "".join(f'<col style="width: {width:.6g}%"/>' for width in widths)
    t_css, colors = table_css(options, style), table_colors(options)
    t_style_attr = f' style="{t_css}"' if t_css else ""
    opening = f'<table class="tabla{" " + style if style else ""}"{t_style_attr}><colgroup>{columns}</colgroup>'
    anchors = {}
    if marks is not None:
        for r, (placed, mark) in enumerate(zip(grid, marks)):
            if mark:
                # Una fila tapada conserva su ancla dentro de una celda que la abarca.
                key = (r, placed[0].column) if placed else occupied[r, 0]
                anchors[key] = anchors.get(key, "") + mark
    parts = []
    for r, ((cells, _, _), placed, (_, _, row_options)) in enumerate(zip(parsed, grid, rows)):
        first, last = r == 0, r == len(parsed) - 1
        tag = "th" if head and first else "td"
        codes, vcodes = cell_aligns(row_options, len(cells)), cell_valigns(row_options, len(cells))
        bgs = cell_bgs(row_options, len(cells))
        cborders = cell_borders(row_options, len(cells))
        rendered = []
        for n, col, span, height in placed:
            cell, code, vcode, cbg, cb = (
                (cells[n], codes[n], vcodes[n], bgs[n], cborders[n]) if n is not None else ("", "i", "a", "", {})
            )
            colspan = f' colspan="{span}"' if span > 1 else ""
            rowspan = f' rowspan="{height}"' if height > 1 else ""
            css = _cell_style(options, first, r + height == len(rows), col == 0, col + span == cols, code, vcode, cbg,
                              colors, cb, style)
            mark = anchors.get((r, col), "")
            rendered.append(f"<{tag}{colspan}{rowspan}{css}>{mark}{cell}</{tag}>")
        body_number = r if head else r + 1
        stripe = ' class="par"' if style == "cebra" and body_number > 0 and body_number % 2 == 0 else ""
        part = f'<tr{stripe}>{"".join(rendered)}</tr>'
        if first:
            part = opening + ("<thead>" if thead else "<tbody>") + part
            if thead:
                part += "</thead>" if last else "</thead><tbody>"
        if last:
            part += ("" if thead and first else "</tbody>") + "</table>"
        parts.append(part)
    return parts


def table_cells(body):
    """Celdas de una fila de tabla del editor («Nivel | <b>5</b>»), cada una con sus etiquetas cerradas: una negrita
    que cruza celdas («<b>A | B</b>», Ctrl+B en la fila entera) se cierra y se reabre en cada una (partida tal cual
    daba <td><b>A</td><td>B</b></td>, XHTML roto)."""
    cells, carried = [], ""
    for cell in TABLE_CELL.split(body):
        cell = carried + cell.strip()
        opened = _unclosed(cell)
        cells.append(cell + "".join(f"</{name}>" for name, _ in reversed(opened)))
        carried = "".join(whole for _, whole in opened)
    return cells


def _cell_style(options, first, last, left, right, code, vcode, bg="", colors=None, borders=None, style=""):
    """Quita ambos lados de cada borde interior oculto y aplica color/estilo de borde, texto, fondo y bordes propios
    de celda. colors: table_colors(options), calculado una vez por tabla."""
    rules = ([f"text-align: {CELL_ALIGNS[code]}"] if code != "i" else []) + (
        [f"vertical-align: {CELL_VALIGNS[vcode]}"] if vcode != "a" else [])
    colors = table_colors(options) if colors is None else colors
    if bg:
        rules.append(f"background-color: {bg}")
    if "texto" in colors:
        rules.append(f"color: {colors['texto']}")
    bstyle = _TABLE_BORDER_CSS.get(table_border_style(options), "")
    if bstyle:
        rules.append(f"border-style: {bstyle}")
        if bstyle == "double":
            rules.append("border-width: 3px")
    if "borde" in colors:
        rules.append(f"border-color: {colors['borde']}")
    gone = {"top": ("sin-arriba" if first else "sin-horizontales") in options,
            "bottom": ("sin-abajo" if last else "sin-horizontales") in options,
            "left": ("sin-izquierda" if left else "sin-verticales") in options,
            "right": ("sin-derecha" if right else "sin-verticales") in options}
    borders = borders or {}
    for side in BORDER_SIDES:
        if side in borders:
            bw, bs, bc = effective_cell_border(options, side, first, last, left, right, borders[side], colors, style)
            rules.append(f"border-{side}: 0" if bw <= 0 or bs == "none" else f"border-{side}: {bw}px {bs} {bc}")
        elif gone[side]:
            rules.append(f"border-{side}: 0")
    return f' style="{"; ".join(rules)}"' if rules else ""


