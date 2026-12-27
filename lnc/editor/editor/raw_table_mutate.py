"""Operaciones de mutación sobre tablas HTML fieles (filas, columnas, fusiones y bordes)."""

import re

from PySide6.QtGui import QColor

from lnc.motor import convert

from .formats import _with_style, paragraph_look
from .raw_table import (
    _ALIGN_TO_CODE,
    _CODE_TO_ALIGN,
    _CODE_TO_VALIGN,
    _OPT_TO_BSTYLE,
    _VALIGN_TO_CODE,
    Row,
    _border_parts,
    _cell_border_side,
    _grid_layout,
    cell_parts,
    dialog_text,
    parse_raw_table,
    serialize_raw_table,
)
from .raw_table_look import drop, shown, solid


def _blank_cell(ref, tag="td"):
    """Celda vacía con el aspecto de ref (su style y su clase), o el de siempre sin ella."""
    if ref is None:
        style = {"padding": "4px 6px", "border": "1px solid"}
        return {"tag": tag, "colspan": 1, "rowspan": 1, "attrs": {}, "style": style, "look": style, "css": {}, "chain": (), "inner": ""}
    style = dict(ref["style"])
    return {**ref, "tag": tag, "colspan": 1, "rowspan": 1, "attrs": _class_of(ref["attrs"]), "style": style,
            "look": style if ref["look"] is ref["style"] else ref["look"], "inner": ""}


def _class_of(attrs):
    return {k: v for k, v in attrs.items() if k == "class"}


def _set_align(cell, side):
    """Alineación («left», «center»…) de una celda, también de sus párrafos con otra propia; a la izquierda no se escribe,
    salvo que el libro diga otra cosa."""
    if side == "left":
        drop(cell, "text-align", "left")
    else:
        cell["style"]["text-align"] = side
    for a, b, *_ in reversed(cell_parts(cell["inner"])):
        opening = cell["inner"][a:b]
        if opening and paragraph_look(opening, chain=cell["chain"])[1].get("align") not in ("", None, side):
            cell["inner"] = cell["inner"][:a] + _with_style(opening, "text-align", side) + cell["inner"][b:]


def _set_back(cell, color):
    """Fondo de una celda; "" lo quita."""
    if solid(color):
        cell["style"]["background-color"] = solid(color)
    else:
        drop(cell, "background-color", "transparent")


def mutate_insert_row(line, at, ref_row):
    """Inserta una fila vacía en at copiando estilos visuales de ref_row y ajustando rowspans."""
    model = parse_raw_table(line)
    rows = model["rows"]
    num_cols, placed, occupied = _grid_layout(rows)
    ref_row = max(0, min(ref_row, len(rows) - 1))
    # Celdas que atraviesan el punto de inserción (empezaron antes de at y siguen en at) crecen en rowspan
    covered_cols = set()
    if 0 < at < len(rows):
        for c in range(num_cols):
            orig = occupied.get((at, c))
            if orig and orig[0] < at:
                covered_cols.add(c)
                if orig[1] == c:
                    orig[2]["rowspan"] += 1
    new_row, c = Row((), _class_of(rows[ref_row].attrs), rows[ref_row].section), 0
    while c < num_cols:
        if c in covered_cols:
            c += 1
            continue
        r0, _, ref = occupied.get((ref_row, c)) or (0, c, None)
        # «<th>Nivel</th><td>5</td>»: la columna de nombres sigue; la fila de cabecera, no
        new_row.append(_blank_cell(ref, ref["tag"] if ref and not (model["has_head"] and r0 == 0) else "td"))
        c += 1
    rows.insert(at, new_row)
    return serialize_raw_table(model)


def mutate_delete_row(line, row_idx):
    """Elimina la fila row_idx conservando celdas que cruzan desde arriba o bajan hacia abajo. None si era la última."""
    model = parse_raw_table(line)
    rows = model["rows"]
    if len(rows) <= 1 or not 0 <= row_idx < len(rows):
        return None
    num_cols, placed, occupied = _grid_layout(rows)
    # 1. Celdas que empezaron antes de row_idx y llegan hasta row_idx: reducir rowspan en 1
    seen = set()
    for c in range(num_cols):
        orig = occupied.get((row_idx, c))
        if orig and orig[0] < row_idx and id(orig[2]) not in seen:
            orig[2]["rowspan"] = max(1, orig[2]["rowspan"] - 1)
            seen.add(id(orig[2]))
    # 2. Celdas que empiezan en row_idx con rowspan > 1: bajarlas a row_idx + 1 con rowspan - 1
    carrying = []
    for col, cs, rs, cell in placed[row_idx]:
        if rs > 1:
            carried = dict(cell, rowspan=rs - 1)
            carrying.append((col, carried))
    if carrying and row_idx + 1 < len(rows):
        next_placed = [(col, cell) for col, _, _, cell in placed[row_idx + 1]]
        merged = sorted(next_placed + carrying, key=lambda item: item[0])
        rows[row_idx + 1][:] = [cell for _, cell in merged]
    del rows[row_idx]
    if row_idx == 0:
        model["has_head"] = False
    return serialize_raw_table(model)


def mutate_insert_col(line, at, neighbour):
    """Inserta una columna vacía en la columna de cuadrícula at copiando el estilo visual de neighbour."""
    model = parse_raw_table(line)
    rows = model["rows"]
    num_cols, placed, occupied = _grid_layout(rows)
    neighbour = max(0, min(neighbour, num_cols - 1))
    seen_span = set()
    for r, prow in enumerate(placed):
        # ¿Alguna celda abarca desde antes de at hasta después de at? Si es así, crece su colspan
        crossing = occupied.get((r, at)) if 0 < at < num_cols else None
        if crossing and crossing[1] < at:
            if id(crossing[2]) not in seen_span:
                crossing[2]["colspan"] += 1
                seen_span.add(id(crossing[2]))
            continue
        ref = occupied.get((r, neighbour))
        new_cell = _blank_cell(ref and ref[2], "th" if model["has_head"] and r == 0 else "td")
        insert_pos = next((i for i, (col, _, _, _) in enumerate(prow) if col >= at), len(rows[r]))
        rows[r].insert(insert_pos, new_cell)
    if len(model["col_widths"]) == num_cols:
        ws = model["col_widths"]
        half = ws[neighbour] / 2
        model["col_widths"] = ws[:neighbour] + [half, ws[neighbour] - half] + ws[neighbour + 1:]
    return serialize_raw_table(model)


def mutate_delete_col(line, col_idx):
    """Elimina la columna col_idx; None si era la última columna."""
    model = parse_raw_table(line)
    rows = model["rows"]
    num_cols, placed, occupied = _grid_layout(rows)
    if num_cols <= 1 or not 0 <= col_idx < num_cols:
        return None
    seen = set()
    for r in range(len(rows)):
        orig = occupied.get((r, col_idx))
        if not orig or id(orig[2]) in seen:
            continue
        seen.add(id(orig[2]))
        cell = orig[2]
        if cell["colspan"] > 1:
            cell["colspan"] -= 1
        else:
            rows[orig[0]].remove(cell)
    rows[:] = [r for r in rows if r]
    if not rows:
        return None
    if len(model["col_widths"]) == num_cols:
        rest = model["col_widths"][:col_idx] + model["col_widths"][col_idx + 1:]
        total = sum(rest)
        model["col_widths"] = [w * 100 / total for w in rest] if total else [100 / len(rest)] * len(rest)
    return serialize_raw_table(model)


def mutate_merge(line, r0, height, c0, width):
    """Une las celdas en el rectángulo (r0..r0+height-1, c0..c0+width-1) conservando su estilo y contenido."""
    model = parse_raw_table(line)
    rows = model["rows"]
    _, _, occupied = _grid_layout(rows)
    anchor_info = occupied.get((r0, c0))
    if not anchor_info:
        return line
    anchor = anchor_info[2]
    texts, to_remove = [], []
    seen = set()
    for r in range(r0, r0 + height):
        for c in range(c0, c0 + width):
            orig = occupied.get((r, c))
            if not orig or id(orig[2]) in seen:
                continue
            seen.add(id(orig[2]))
            cell = orig[2]
            if cell["inner"].strip():
                texts.append(cell["inner"].strip())
            if cell is not anchor:
                to_remove.append((orig[0], cell))
    anchor["colspan"] = width
    anchor["rowspan"] = height
    whole = any(a != b for text in texts for a, b, _, _ in cell_parts(text))  # párrafos: ya van en su línea
    anchor["inner"] = ("" if whole else "<br/>" if height > 1 else " ").join(texts)
    for r, cell in to_remove:
        if cell in rows[r]:
            rows[r].remove(cell)
    return serialize_raw_table(model)


def mutate_split(line, r0, c0):
    """Separa una celda unida en (r0, c0) en celdas 1x1 copiando su estilo visual."""
    model = parse_raw_table(line)
    rows = model["rows"]
    _, placed, occupied = _grid_layout(rows)
    orig = occupied.get((r0, c0))
    if not orig:
        return line
    r_start, c_start, cell = orig
    cs, rs = cell["colspan"], cell["rowspan"]
    if cs <= 1 and rs <= 1:
        return line
    cell["colspan"], cell["rowspan"] = 1, 1
    for rr in range(r_start, r_start + rs):
        row_items = [(col, item) for col, _, _, item in placed[rr]]
        for cc in range(c_start, c_start + cs):
            if rr == r_start and cc == c_start:
                continue
            row_items.append((cc, _blank_cell(cell, cell["tag"])))
        row_items.sort(key=lambda item: item[0])
        rows[rr][:] = [item for _, item in row_items]
    return serialize_raw_table(model)


def mutate_cells_style(line, coords, *, align=None, valign=None, bg=...):
    """Actualiza alineación horizontal/vertical o color de fondo en las celdas coords=[(r, c), ...]."""
    model = parse_raw_table(line)
    _, _, occupied = _grid_layout(model["rows"])
    touched = set()
    for r, c in coords:
        orig = occupied.get((r, c))
        if not orig or id(orig[2]) in touched:
            continue
        touched.add(id(orig[2]))
        if align is not None:
            _set_align(orig[2], _CODE_TO_ALIGN.get(align, "left"))
        if valign is not None:
            orig[2]["style"]["vertical-align"] = _CODE_TO_VALIGN.get(valign, "top")
        if bg is not ...:
            _set_back(orig[2], bg)
    return serialize_raw_table(model)


def mutate_toggle_head(line):
    model = parse_raw_table(line)
    model["has_head"] = not model["has_head"]
    for cell in model["rows"][0]:
        cell["tag"] = "th" if model["has_head"] else "td"
    return serialize_raw_table(model)


def _apply_border_changes(model, *, hidden=None, bstyle=None, bcolor=None):
    """Aplica bordes ocultos, estilo de borde o color de borde en todas las celdas del modelo."""
    from .table_doc import BORDER
    rows = model["rows"]
    num_cols, placed, _ = _grid_layout(rows)
    for r, prow in enumerate(placed):
        for col, cs, rs, cell in prow:
            st = cell["style"]
            sides = {s: _cell_border_side(shown(cell), s) for s in ("top", "bottom", "left", "right")}
            st.pop("border", None)
            for s in ("top", "bottom", "left", "right"):
                bw, bs, bc = sides[s]
                if hidden is not None:
                    is_off = (
                        ("sin-arriba" if r == 0 else "sin-horizontales") in hidden if s == "top" else
                        ("sin-abajo" if r + rs >= len(rows) else "sin-horizontales") in hidden if s == "bottom" else
                        ("sin-izquierda" if col == 0 else "sin-verticales") in hidden if s == "left" else
                        ("sin-derecha" if col + cs >= num_cols else "sin-verticales") in hidden
                    )
                    if is_off:
                        bw, bs = 0, "none"
                    elif bw <= 0 or bs == "none":
                        bw = 3 if bstyle == "double" else 1
                        bs = bstyle or "solid"
                        bc = bc or bcolor or BORDER.name()
                if bstyle is not None and bw > 0 and bs != "none":
                    bs = bstyle or "solid"
                    bw = 3 if bs == "double" else max(1, bw if bw <= 2 else 1)
                if bcolor is not None and bw > 0 and bs != "none":
                    bc = bcolor or BORDER.name()
                st[f"border-{s}"] = "0" if (bw <= 0 or bs == "none") else f"{bw}px {bs} {bc or BORDER.name()}"
            vals = [st[f"border-{s}"] for s in ("top", "bottom", "left", "right")]
            if len(set(vals)) == 1:
                for s in ("top", "bottom", "left", "right"):
                    st.pop(f"border-{s}", None)
                st["border"] = vals[0]


def mutate_borders(line, *, hidden=None, bstyle=None, bcolor=None):
    model = parse_raw_table(line)
    css_bs = _OPT_TO_BSTYLE.get(bstyle, bstyle) if bstyle is not None else None
    _apply_border_changes(model, hidden=hidden, bstyle=css_bs, bcolor=bcolor)
    return serialize_raw_table(model)


def mutate_table_style(line, *, colors=None, width=None, pos=None, col_widths=None, preset_style=None):
    """Cambia colores, brillo, ancho, posición, anchos de columna o estilo rápido de una RAW_TABLE."""
    from .table_doc import GAME_BG, GAME_BORDER, GAME_HEAD, GAME_INK, ZEBRA_TINT
    model = parse_raw_table(line)
    t_style = model["style"]
    if width is not None:
        w = max(20, min(100, int(width)))
        t_style["width"] = f"{w}%"
        if w >= 100:
            t_style["margin"] = "0.8em 0"
    if pos is not None:
        w = 100
        if m := re.match(r"(\d+(?:\.\d+)?)\s*%", t_style.get("width", "")):
            w = round(float(m[1]))
        if w < 100 and pos == "pos-centro":
            t_style["margin"] = "0.8em auto"
        elif w < 100 and pos == "pos-derecha":
            t_style["margin"] = "0.8em 0 0.8em auto"
        else:
            t_style["margin"] = "0.8em 0"
    if col_widths is not None:
        total = sum(col_widths)
        model["col_widths"] = [round(100 * w / total, 2) for w in col_widths] if total > 0 else []
    if colors is not None:
        if "fondo" in colors:
            _set_back(model, colors["fondo"])
        if "texto" in colors:
            if colors["texto"]:
                t_style["color"] = QColor(colors["texto"]).name()
            else:
                drop(model, "color", "inherit")
        if "brillo" in colors:
            if colors["brillo"] == "none":
                t_style["box-shadow"] = "none"
            elif colors["brillo"]:
                t_style["box-shadow"] = f"0 0 10px 1px {QColor(colors['brillo']).name()}"
            else:
                drop(model, "box-shadow", "none")
        if "borde" in colors:
            _apply_border_changes(model, bcolor=QColor(colors["borde"]).name() if colors["borde"] else "")
    if preset_style is not None:
        if preset_style == "juego":
            t_style["background-color"] = GAME_BG.name()
            t_style["color"] = GAME_INK.name()
            t_style["box-shadow"] = f"0 0 10px 1px {GAME_BORDER.name()}"
            _apply_border_changes(model, bcolor=GAME_BORDER.name())
            for r, row in enumerate(model["rows"]):
                for c in row:
                    c["style"]["background-color"] = GAME_HEAD.name() if (model["has_head"] and r == 0) else GAME_BG.name()
                    c["style"]["color"] = GAME_INK.name()
        elif preset_style == "compacta":
            for row in model["rows"]:
                for c in row:
                    c["style"]["padding"] = "0.1em 0.25em"
                    c["style"]["font-size"] = "0.85em"
        elif preset_style == "cebra":
            for r, row in enumerate(model["rows"]):
                if (r if model["has_head"] else r + 1) % 2 == 0 and (not model["has_head"] or r > 0):
                    for c in row:
                        c["style"]["background-color"] = f"rgba({ZEBRA_TINT.red()}, {ZEBRA_TINT.green()}, {ZEBRA_TINT.blue()}, 0.08)"
    return serialize_raw_table(model)


def _collapse_cell_border_style(st):
    vals = [st[f"border-{s}"] for s in ("top", "bottom", "left", "right") if f"border-{s}" in st]
    if len(vals) == 4 and len(set(vals)) == 1:
        for s in ("top", "bottom", "left", "right"):
            st.pop(f"border-{s}", None)
        st["border"] = vals[0]


def _apply_individual_cell_borders(model, options, cell_borders):
    """Aplica los bordes individuales (cell_borders[r][i]) encima de los bordes ya puestos en model."""
    from .table_doc import BORDER
    rows = model["rows"]
    num_cols, placed, _ = _grid_layout(rows)
    tcolors = convert.table_colors(options)
    for r, prow in enumerate(placed):
        row_cb = cell_borders[r] if r < len(cell_borders) else []
        for idx, (col, cs, rs, cell) in enumerate(prow):
            cb = row_cb[idx] if idx < len(row_cb) else {}
            if not cb:
                continue
            st = cell["style"]
            sides = {s: _cell_border_side(shown(cell), s) for s in convert.BORDER_SIDES}
            st.pop("border", None)
            first_r, last_r = r == 0, r + rs >= len(rows)
            first_c, last_c = col == 0, col + cs >= num_cols
            for s in convert.BORDER_SIDES:
                if s in cb:
                    bw, bs, bc = convert.effective_cell_border(
                        options, s, first_r, last_r, first_c, last_c, cb[s], tcolors
                    )
                    st[f"border-{s}"] = "0" if (bw <= 0 or bs == "none") else f"{bw}px {bs} {bc or BORDER.name()}"
                else:
                    bw, bs, bc = sides[s]
                    st[f"border-{s}"] = "0" if (bw <= 0 or bs == "none") else f"{bw}px {bs} {bc or BORDER.name()}"
            _collapse_cell_border_style(st)


def mutate_cells_borders(line, coords, edge, spec=None):
    """Cambia o restablece bordes individuales de las celdas coords=[(r, c), ...] en una RAW_TABLE."""
    from .table_doc import BORDER
    model = parse_raw_table(line)
    rows = model["rows"]
    num_cols, placed, occupied = _grid_layout(rows)
    rects, cell_by_rc, bmap = [], {}, {}
    for r, prow in enumerate(placed):
        for col, cs, rs, cell in prow:
            rects.append((r, col, rs, cs))
            cell_by_rc[(r, col)] = cell
            bmap[(r, col)] = {}
    selected = {occupied[rc][:2] for rc in coords if rc in occupied}
    if not selected:
        return line
    if edge == "reset":
        # Restablecer a 1px solid del color dominante
        reset_spec = {"style": "solid", "width": 1, "color": BORDER.name()}
        convert.apply_selection_borders(rects, bmap, selected, "all", reset_spec)
    else:
        convert.apply_selection_borders(rects, bmap, selected, edge, spec)
    for rc, ov in bmap.items():
        if not ov:
            continue
        cell = cell_by_rc[rc]
        st = cell["style"]
        sides = {s: _cell_border_side(shown(cell), s) for s in convert.BORDER_SIDES}
        st.pop("border", None)
        for s in convert.BORDER_SIDES:
            if s in ov:
                entry = ov[s]
                bs = (entry.get("style") or "solid").lower()
                if bs == "none":
                    st[f"border-{s}"] = "0"
                else:
                    bw = int(entry.get("width") or 0) or (3 if bs == "double" else 1)
                    if bs == "double" and bw < 3:
                        bw = 3
                    bc = entry.get("color") or sides[s][2] or BORDER.name()
                    st[f"border-{s}"] = f"{bw}px {bs} {bc}"
            else:
                bw, bs, bc = sides[s]
                st[f"border-{s}"] = "0" if (bw <= 0 or bs == "none") else f"{bw}px {bs} {bc or BORDER.name()}"
        _collapse_cell_border_style(st)
    return serialize_raw_table(model)


def mutate_from_dialog(line, rows_data, head, options, aligns, valigns, spans, heights, cell_bgs, cell_borders=None):
    """Aplica los cambios del diálogo «Editar tabla…» sobre una RAW_TABLE conservando su estructura HTML/CSS."""
    from .table_doc import BORDER
    old = parse_raw_table(line)
    old_rows = old["rows"]
    _, _, old_occ = _grid_layout(old_rows)
    model = {
        **old,
        "attrs": dict(old["attrs"]),
        "col_widths": list(old["col_widths"]),
        "has_head": bool(head),
        "rows": [],
    }
    # Actualizar celdas manteniendo el padding/bordes extra de las existentes cuando coinciden
    for r, row_vals in enumerate(rows_data):
        codes = aligns[r] if aligns and r < len(aligns) else "i" * len(row_vals)
        vcodes = valigns[r] if valigns and r < len(valigns) else "a" * len(row_vals)
        r_spans = spans[r] if spans and r < len(spans) else [1] * len(row_vals)
        r_heights = heights[r] if heights and r < len(heights) else [1] * len(row_vals)
        r_bgs = cell_bgs[r] if cell_bgs and r < len(cell_bgs) else [""] * len(row_vals)
        out_row, col = Row((), old_rows[r].attrs if r < len(old_rows) else None), 0
        for i, text in enumerate(row_vals):
            ref = old_occ.get((r, col))
            tag = "th" if head and r == 0 else ref[2]["tag"] if ref and r and ref[0] else "td"
            cell = _blank_cell(ref and ref[2], tag)
            if ref:
                cell["attrs"] = dict(ref[2]["attrs"])
            else:
                cell["style"]["border"] = f"1px solid {BORDER.name()}"
            raw_txt = str(text).strip()
            if ref and raw_txt == dialog_text(ref[2]["inner"]).strip():  # con sus párrafos
                cell["inner"] = ref[2]["inner"]
            else:
                cell["inner"] = convert._inline_table(raw_txt) if "<" in raw_txt else convert._inline(raw_txt)
            was = shown(cell)  # lo que no se tocó en el diálogo sigue siendo del libro
            align, valign = codes[i] if i < len(codes) else "i", vcodes[i] if i < len(vcodes) else "a"
            if align != _ALIGN_TO_CODE.get(was.get("text-align", "left").lower(), "i"):
                _set_align(cell, _CODE_TO_ALIGN.get(align, "left"))
            if valign != _VALIGN_TO_CODE.get(was.get("vertical-align", "top").lower(), "a"):
                cell["style"]["vertical-align"] = _CODE_TO_VALIGN.get(valign, "top")
            bg = r_bgs[i] if i < len(r_bgs) else ""
            if solid(bg) != solid(was.get("background-color", "")):
                _set_back(cell, bg)
            cs = r_spans[i] if i < len(r_spans) else 1
            rs = r_heights[i] if i < len(r_heights) else 1
            out_row.append({**cell, "colspan": cs, "rowspan": rs})
            col += cs
        model["rows"].append(out_row)

    # Aplicar opciones de tabla (ancho, posición, colores, brillo, bordes, anchos de columna)
    num_cols, _, _ = _grid_layout(model["rows"])
    cw = convert.col_widths(options, num_cols)
    if cw:
        model["col_widths"] = cw
    elif len(model["col_widths"]) != num_cols:
        model["col_widths"] = []
    w_pct = convert.table_width(options)
    pos = convert.table_pos(options)
    model["style"]["width"] = f"{w_pct}%"
    model["style"]["margin"] = ("0.8em auto" if w_pct < 100 and pos == "pos-centro"
                                else "0.8em 0 0.8em auto" if w_pct < 100 and pos == "pos-derecha"
                                else "0.8em 0")
    tcolors = convert.table_colors(options)
    for key, css_key, neutral in (("fondo", "background-color", "transparent"), ("texto", "color", "inherit")):
        if key in tcolors:
            model["style"][css_key] = tcolors[key]
        elif solid(shown(model).get(css_key, "")):  # tenía uno, y se quitó
            drop(model, css_key, neutral)
    if tcolors.get("brillo") == "none":
        model["style"]["box-shadow"] = "none"
    elif "brillo" in tcolors:
        model["style"]["box-shadow"] = f"0 0 10px 1px {tcolors['brillo']}"
    else:
        drop(model, "box-shadow", "none")

    hidden = [o for o in options if o in convert.TABLE_BORDERS]
    bstyle_opt = convert.table_border_style(options)
    css_bs = _OPT_TO_BSTYLE.get(bstyle_opt, "solid")
    _apply_border_changes(model, hidden=hidden, bstyle=css_bs, bcolor=tcolors.get("borde"))
    if cell_borders:
        _apply_individual_cell_borders(model, options, cell_borders)
    return serialize_raw_table(model)
