"""Tablas HTML/CSS preservadas (<table …>…) en la hoja de Qt: vista real y edición completa sin perder CSS."""

import html
import json
import re
from html.parser import HTMLParser

from PySide6.QtCore import Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QTextBlockFormat,
    QTextCharFormat,
    QTextFormat,
    QTextFrameFormat,
    QTextLength,
    QTextTableFormat,
)

from lnc.motor import convert

from .document import _insert_marked, _plain_lines
from .formats import CANON, HEAD_CELL, ORIGINAL, RAW_CELLS, RAW_TABLE, SOURCE, SPACE, TABLE_GLOW, TABLE_PAD, _style, css_color

_ALIGN_MAP = {
    "left": Qt.AlignmentFlag.AlignLeft, "start": Qt.AlignmentFlag.AlignLeft,
    "center": Qt.AlignmentFlag.AlignHCenter,
    "right": Qt.AlignmentFlag.AlignRight, "end": Qt.AlignmentFlag.AlignRight,
    "justify": Qt.AlignmentFlag.AlignJustify,
}
_ALIGN_TO_CODE = {"left": "i", "start": "i", "center": "c", "right": "d", "end": "d", "justify": "j"}
_CODE_TO_ALIGN = {"i": "left", "c": "center", "d": "right", "j": "justify"}
_VALIGN_MAP = {
    "top": QTextCharFormat.VerticalAlignment.AlignTop,
    "middle": QTextCharFormat.VerticalAlignment.AlignMiddle,
    "bottom": QTextCharFormat.VerticalAlignment.AlignBottom,
}
_VALIGN_TO_CODE = {"top": "a", "middle": "m", "bottom": "b"}
_CODE_TO_VALIGN = {"a": "top", "m": "middle", "b": "bottom"}
_BORDER_STYLE_MAP = {
    "none": QTextFrameFormat.BorderStyle.BorderStyle_None,
    "hidden": QTextFrameFormat.BorderStyle.BorderStyle_None,
    "solid": QTextFrameFormat.BorderStyle.BorderStyle_Solid,
    "double": QTextFrameFormat.BorderStyle.BorderStyle_Double,
    "dashed": QTextFrameFormat.BorderStyle.BorderStyle_Dashed,
    "dotted": QTextFrameFormat.BorderStyle.BorderStyle_Dotted,
    "groove": QTextFrameFormat.BorderStyle.BorderStyle_Groove,
    "ridge": QTextFrameFormat.BorderStyle.BorderStyle_Ridge,
    "inset": QTextFrameFormat.BorderStyle.BorderStyle_Inset,
    "outset": QTextFrameFormat.BorderStyle.BorderStyle_Outset,
}
_BSTYLE_TO_OPT = {"double": "borde-doble", "dotted": "borde-punteado", "dashed": "borde-discontinuo"}
_OPT_TO_BSTYLE = {v: k for k, v in _BSTYLE_TO_OPT.items()}
_SIDES = (("top", "Top"), ("bottom", "Bottom"), ("left", "Left"), ("right", "Right"))
_P_BLOCK = re.compile(r'<p\b([^>]*)>(.*?)</p>', re.I | re.S)
_HEX_RE = re.compile(r"#[0-9a-fA-F]{6}\b")
_DARK_INK = QColor(26, 26, 26)
_LIGHT_INK = QColor(236, 236, 236)


def is_raw_table(table):
    """¿Es una tabla de Qt creada desde un bloque HTML/CSS preservado (<table …>)?"""
    return table is not None and bool(table.format().property(RAW_TABLE))


class _RawTableParser(HTMLParser):
    """Extrae filas, celdas, estilos y posiciones exactas del contenido de cada <td>/<th> dentro de la línea."""

    def __init__(self, source):
        super().__init__(convert_charrefs=False)
        self.source = source
        self.table_attrs = {}
        self.col_widths = []
        self.has_thead = False
        self.rows = []
        self._cur_row = None
        self._cur_cell = None
        self._depth = 0

    def _offset(self):
        _, col = self.getpos()
        return col

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        ad = {k.lower(): v or "" for k, v in attrs}
        if t == "table" and not self.table_attrs and self._cur_cell is None:
            self.table_attrs = ad
            return
        if t == "thead" and self._cur_cell is None:
            self.has_thead = True
            return
        if t == "col" and self._cur_cell is None:
            st = _style(ad.get("style", ""))
            m = re.match(r"(\d+(?:\.\d+)?)\s*%", st.get("width", ""))
            if m:
                self.col_widths.append(float(m[1]))
            return
        if t == "tr" and self._cur_cell is None:
            self._cur_row = []
            self.rows.append(self._cur_row)
            return
        if t in ("td", "th") and self._cur_row is not None and self._cur_cell is None:
            start = self._offset() + len(self.get_starttag_text() or "")
            try:
                colspan = max(1, int(ad.get("colspan", "1")))
            except ValueError:
                colspan = 1
            try:
                rowspan = max(1, int(ad.get("rowspan", "1")))
            except ValueError:
                rowspan = 1
            self._cur_cell = {
                "tag": t, "attrs": ad, "colspan": colspan, "rowspan": rowspan,
                "start": start, "end": start,
            }
            self._depth = 1
            return
        if self._cur_cell is not None and t in ("td", "th"):
            self._depth += 1

    def handle_endtag(self, tag):
        t = tag.lower()
        if self._cur_cell is not None and t in ("td", "th"):
            self._depth -= 1
            if self._depth == 0:
                self._cur_cell["end"] = self._offset()
                self._cur_row.append(self._cur_cell)
                self._cur_cell = None
        elif t == "tr" and self._cur_cell is None:
            self._cur_row = None


def _parse_border_decl(val):
    """Declaración CSS de borde ('2px double red' o '0') -> (width_px, BorderStyle, QColor|None)."""
    val = (val or "").strip().lower()
    if not val or val in ("0", "none", "0px"):
        return 0, QTextFrameFormat.BorderStyle.BorderStyle_None, None
    width, style, color = 1, QTextFrameFormat.BorderStyle.BorderStyle_Solid, None
    for part in val.split():
        if part in _BORDER_STYLE_MAP:
            style = _BORDER_STYLE_MAP[part]
        elif m := re.fullmatch(r"(\d+(?:\.\d+)?)(px|pt)?", part):
            num = float(m[1])
            width = 0 if num <= 0 else max(1, round(num * (1.33 if m[2] == "pt" else 1)))
        elif QColor(part).isValid():
            color = QColor(part)
    if style == QTextFrameFormat.BorderStyle.BorderStyle_None or width <= 0:
        return 0, QTextFrameFormat.BorderStyle.BorderStyle_None, None
    return width, style, color


def _border_parts(val):
    """Declaración CSS de borde -> (width_px, css_style, color_hex_o_str)."""
    val = (val or "").strip().lower()
    if not val or val in ("0", "none", "0px"):
        return 0, "none", ""
    width, style, color = 1, "solid", ""
    for part in val.split():
        if part in _BORDER_STYLE_MAP:
            style = part
        elif m := re.fullmatch(r"(\d+(?:\.\d+)?)(px|pt)?", part):
            num = float(m[1])
            width = 0 if num <= 0 else max(1, round(num * (1.33 if m[2] == "pt" else 1)))
        elif QColor(part).isValid():
            color = QColor(part).name()
    if style in ("none", "hidden") or width <= 0:
        return 0, "none", ""
    return width, style, color


def _cell_paragraphs(inner):
    """Divide el HTML de una celda en [(texto_html, align_o_'')] o [inner] si es texto directo."""
    stripped = inner.strip()
    if not stripped:
        return [("", "")], False
    matches = list(_P_BLOCK.finditer(stripped))
    if matches and not _P_BLOCK.sub("", stripped).strip():
        out = []
        for m in matches:
            st = _style(re.search(r'style="([^"]*)"', m[1])[1]) if 'style="' in m[1] else {}
            out.append((m[2].strip(), st.get("text-align", "").lower()))
        return out, True
    return [(stripped, "")], False


def _dump_cell(cell, multi_p):
    """Texto editado de una celda Qt -> HTML para parchear RAW_TABLE."""
    from .table_doc import cell_blocks
    blocks = cell_blocks(cell)
    items = []
    for b in blocks:
        txt = " ".join(_plain_lines(b, bare="celda")).strip()
        al = b.blockFormat().alignment()
        css_a = ("center" if al & Qt.AlignmentFlag.AlignHCenter else
                 "right" if al & Qt.AlignmentFlag.AlignRight else
                 "justify" if al & Qt.AlignmentFlag.AlignJustify else "")
        items.append((txt, css_a))
    if multi_p or len(items) > 1:
        non_empty = [(ln, a) for ln, a in items if ln]
        if len(non_empty) <= 1 and not multi_p:
            return non_empty[0][0] if non_empty else ""
        return "".join(
            f'<p style="margin: 0.15em 0; text-indent: 0' + (f'; text-align: {a}' if a else '') + f'">{ln}</p>'
            for ln, a in non_empty
        )
    return items[0][0] if items else ""


def _luma(col):
    return 0.299 * col.red() + 0.587 * col.green() + 0.114 * col.blue()


def _grid_layout(rows):
    """Posiciones (col, colspan, rowspan, cell) y mapa occupied[(r, c)] = (r_orig, c_orig, cell) de las filas."""
    occupied, placed = {}, []
    for r, row in enumerate(rows):
        prow, col = [], 0
        for cell in row:
            while (r, col) in occupied:
                col += 1
            cs, rs = cell["colspan"], min(cell["rowspan"], len(rows) - r)
            prow.append((col, cs, rs, cell))
            for rr in range(r, r + rs):
                for cc in range(col, col + cs):
                    occupied[rr, cc] = (r, col, cell)
            col += cs
        placed.append(prow)
    num_cols = max((c + 1 for _, c in occupied), default=1)
    return num_cols, placed, occupied


def build_raw_table(cursor, k, line, color=None, remember=False):
    """Inserta en la hoja Qt una tabla visual que conserva intacta la línea HTML/CSS <table …>…."""
    from .table_doc import BORDER
    color = color or BORDER.name()
    clean_line = line.replace("\r", " ").replace("\n", " ")
    parser = _RawTableParser(clean_line + "</table>")
    parser.feed(clean_line + "</table>")
    parser.close()
    rows = [r for r in parser.rows if r]
    if not rows:
        f = QTextBlockFormat()
        f.setBottomMargin(SPACE)
        if k is not None:
            f.setProperty(SOURCE, k)
        if remember:
            f.setProperty(ORIGINAL, line)
            f.setProperty(CANON, line)
        cursor.setBlockFormat(f)
        cursor.insertText("[Tabla]", QTextCharFormat())
        return None

    num_cols, placed, _ = _grid_layout(rows)
    t_style = _style(parser.table_attrs.get("style", ""))
    fmt = QTextTableFormat()
    fmt.setProperty(RAW_TABLE, clean_line)
    fmt.setBorder(0)
    fmt.setBorderCollapse(True)
    fmt.setCellSpacing(0)
    fmt.setCellPadding(TABLE_PAD / 2)
    fmt.setMargin(0)
    fmt.setTopMargin(SPACE / 2)
    fmt.setBottomMargin(SPACE)

    w_pct = 100.0
    if m := re.match(r"(\d+(?:\.\d+)?)\s*%", t_style.get("width", "")):
        w_pct = max(10.0, min(100.0, float(m[1])))
    fmt.setWidth(QTextLength(QTextLength.Type.PercentageLength, w_pct))
    margin = t_style.get("margin", "")
    m_left = t_style.get("margin-left", "").strip().lower()
    m_right = t_style.get("margin-right", "").strip().lower()
    if w_pct < 100:
        if m_left == "auto" and m_right == "auto":
            fmt.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        elif m_left == "auto":
            fmt.setAlignment(Qt.AlignmentFlag.AlignRight)
        elif "auto" in margin:
            parts = margin.split()
            if len(parts) == 2 or (len(parts) == 4 and parts[1] == "auto" and parts[3] == "auto"):
                fmt.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            elif len(parts) == 4 and parts[3] == "auto":
                fmt.setAlignment(Qt.AlignmentFlag.AlignRight)
    from .table_doc import encode_table_glow, parse_border_radius, parse_box_shadow
    shadows = parse_box_shadow(t_style.get("box-shadow", ""))
    if shadows:
        fmt.setProperty(TABLE_GLOW, encode_table_glow(shadows, parse_border_radius(t_style.get("border-radius", ""))))
    if len(parser.col_widths) == num_cols and sum(parser.col_widths) > 0:
        fmt.setColumnWidthConstraints([QTextLength(QTextLength.Type.PercentageLength, w) for w in parser.col_widths])
    else:
        fmt.setColumnWidthConstraints([QTextLength(QTextLength.Type.PercentageLength, 100 / num_cols)] * num_cols)

    table_bg = QColor(t_style["background-color"]) if QColor(t_style.get("background-color", "")).isValid() else None
    table_fg = QColor(t_style["color"]) if QColor(t_style.get("color", "")).isValid() else None
    table = cursor.insertTable(len(rows), num_cols, fmt)

    cell_records = []
    for r, prow in enumerate(placed):
        for col, cs, rs, info in prow:
            if cs > 1 or rs > 1:
                table.mergeCells(r, col, rs, cs)
            cell = table.cellAt(r, col)
            cst = _style(info["attrs"].get("style", ""))
            cf = cell.format().toTableCellFormat()
            base_border = _parse_border_decl(cst.get("border", "")) if "border" in cst else (
                1, QTextFrameFormat.BorderStyle.BorderStyle_Solid, BORDER)
            for css_side, qt_side in _SIDES:
                bw, bstyle, bcol = (_parse_border_decl(cst[f"border-{css_side}"])
                                    if f"border-{css_side}" in cst else base_border)
                getattr(cf, f"set{qt_side}Border")(bw)
                getattr(cf, f"set{qt_side}BorderStyle")(bstyle)
                if bcol is not None:
                    getattr(cf, f"set{qt_side}BorderBrush")(QBrush(bcol))
            bg_val = cst.get("background-color", "")
            bg_col = QColor(bg_val) if bg_val and QColor(bg_val).isValid() else table_bg
            if bg_col is not None:
                cf.setBackground(QBrush(bg_col))
            fg_val = cst.get("color", "")
            if fg_val and QColor(fg_val).isValid():
                cf.setForeground(QBrush(QColor(fg_val)))
            elif table_fg is not None:
                cf.setForeground(QBrush(table_fg))
            elif bg_col is not None:
                # Contraste legible tanto en tema claro como oscuro sobre celdas con color propio
                cf.setForeground(QBrush(_DARK_INK if _luma(bg_col) > 140 else _LIGHT_INK))
            va = _VALIGN_MAP.get(cst.get("vertical-align", "top").lower(), _VALIGN_MAP["top"])
            cf.setVerticalAlignment(va)
            cell.setFormat(cf)

            inner = clean_line[info["start"]:info["end"]]
            paras, multi_p = _cell_paragraphs(inner)
            cell_align_flag = _ALIGN_MAP.get(cst.get("text-align", "left").lower(), Qt.AlignmentFlag.AlignLeft)
            ccur = cell.firstCursorPosition()
            for pi, (p_html, p_align) in enumerate(paras):
                if pi:
                    ccur.insertBlock()
                bf = QTextBlockFormat(ccur.blockFormat())
                bf.setAlignment(_ALIGN_MAP.get(p_align, cell_align_flag) if p_align else cell_align_flag)
                if info["tag"] == "th":
                    bf.setProperty(HEAD_CELL, True)
                ccur.setBlockFormat(bf)
                text_line = convert.line_unescape(
                    convert.NOTE.sub(r"[Nota: \1]", p_html)
                    .replace(convert.SC_OPEN, "<sc>").replace(convert.SC_CLOSE, "</sc>")
                )
                _insert_marked(ccur, text_line, color)
                if info["tag"] == "th":
                    sel = cell.firstCursorPosition()
                    sel.setPosition(cell.lastPosition(), sel.MoveMode.KeepAnchor)
                    bold_fmt = QTextCharFormat()
                    bold_fmt.setFontWeight(700)
                    sel.mergeCharFormat(bold_fmt)
            cell_records.append({
                "r": r, "c": col, "start": info["start"], "end": info["end"],
                "multi_p": multi_p, "init": _dump_cell(cell, multi_p),
            })

    from .table_doc import table_margins
    fmt = table.format()
    top_m, bottom_m = table_margins(table)
    fmt.setTopMargin(top_m)
    fmt.setBottomMargin(bottom_m)
    fmt.setProperty(RAW_CELLS, json.dumps(cell_records, ensure_ascii=False))
    table.setFormat(fmt)

    first_cur = table.cellAt(0, 0).firstCursorPosition()
    bf = first_cur.blockFormat()
    if k is not None:
        bf.setProperty(SOURCE, k)
    if remember:
        bf.setProperty(ORIGINAL, line)
        bf.setProperty(CANON, clean_line)
    first_cur.setBlockFormat(bf)
    cursor.setPosition(table.lastPosition() + 1)
    return table


def raw_table_line(table):
    """Devuelve la línea <table …>… actualizada si alguna celda se editó en Qt, o intacta si no cambió nada."""
    raw = table.format().property(RAW_TABLE) or ""
    meta = table.format().property(RAW_CELLS)
    if not meta:
        return raw
    try:
        records = json.loads(meta)
    except ValueError:
        return raw
    edits = []
    for rec in records:
        if rec["r"] >= table.rows() or rec["c"] >= table.columns():
            continue
        cell = table.cellAt(rec["r"], rec["c"])
        now = _dump_cell(cell, rec["multi_p"])
        if now != rec["init"]:
            edits.append((rec["start"], rec["end"], now))
    if not edits:
        return raw
    out = raw
    for start, end, replacement in sorted(edits, reverse=True):
        out = out[:start] + replacement + out[end:]
    return out


# ------------------------------------------------------------------ modelo editable y serialización

def _format_style(decls):
    return "; ".join(f"{k}: {v}" for k, v in decls.items() if k and v)


def parse_raw_table(line):
    """Parsea una línea <table …>… en un modelo mutable conservando todos sus estilos CSS."""
    clean_line = line.replace("\r", " ").replace("\n", " ")
    parser = _RawTableParser(clean_line + "</table>")
    parser.feed(clean_line + "</table>")
    parser.close()
    t_attrs = {k: v for k, v in parser.table_attrs.items() if k != "style"}
    t_style = _style(parser.table_attrs.get("style", ""))
    rows = []
    for row in parser.rows:
        if not row:
            continue
        out_row = []
        for c in row:
            c_attrs = {k: v for k, v in c["attrs"].items() if k not in ("style", "colspan", "rowspan")}
            out_row.append({
                "tag": c["tag"], "colspan": c["colspan"], "rowspan": c["rowspan"],
                "attrs": c_attrs, "style": _style(c["attrs"].get("style", "")),
                "inner": clean_line[c["start"]:c["end"]],
            })
        rows.append(out_row)
    has_head = parser.has_thead or (bool(rows) and all(c["tag"] == "th" for c in rows[0]))
    return {
        "attrs": t_attrs, "style": t_style, "col_widths": list(parser.col_widths),
        "has_head": has_head, "rows": rows,
    }


def serialize_raw_table(model):
    """Serializa el modelo de parse_raw_table en una línea <table …>… válida en XHTML."""
    t_style = dict(model["style"])
    t_style.setdefault("border-collapse", "collapse")
    t_attrs = dict(model["attrs"])
    t_attrs.setdefault("class", "lnc-word")
    attr_str = "".join(f' {k}="{html.escape(v, quote=True)}"' for k, v in t_attrs.items() if v)
    if s := _format_style(t_style):
        attr_str += f' style="{html.escape(s, quote=True)}"'
    parts = [f"<table{attr_str}>"]
    if model["col_widths"]:
        cols = "".join(f'<col style="width: {w:.6g}%"/>' for w in model["col_widths"])
        parts.append(f"<colgroup>{cols}</colgroup>")
    rows = [r for r in model["rows"] if r]
    if not rows:
        return ""
    can_thead = model["has_head"] and all(c["rowspan"] == 1 for c in rows[0])

    def render_row(row, as_head):
        tag_default = "th" if as_head else "td"
        cells = []
        for c in row:
            tag = tag_default
            a = "".join(f' {k}="{html.escape(v, quote=True)}"' for k, v in c["attrs"].items() if v)
            if c["colspan"] > 1:
                a += f' colspan="{c["colspan"]}"'
            if c["rowspan"] > 1:
                a += f' rowspan="{c["rowspan"]}"'
            if cs := _format_style(c["style"]):
                a += f' style="{html.escape(cs, quote=True)}"'
            cells.append(f"<{tag}{a}>{c['inner']}</{tag}>")
        return f"<tr>{''.join(cells)}</tr>"

    if can_thead:
        parts.append("<thead>" + render_row(rows[0], True) + "</thead>")
        body_rows = rows[1:]
    else:
        body_rows = rows
    if body_rows:
        parts.append("<tbody>" + "".join(render_row(r, model["has_head"] and i == 0 and not can_thead)
                                         for i, r in enumerate(body_rows)) + "</tbody>")
    return "".join(parts)


def _cell_border_side(cstyle, side):
    """(width, css_style, color) efectivo de un lado de celda."""
    key = f"border-{side}"
    if key in cstyle:
        return _border_parts(cstyle[key])
    if "border" in cstyle:
        return _border_parts(cstyle["border"])
    return 1, "solid", ""


def raw_table_info(table):
    """Extrae (rows_text, head, options, aligns, valigns, spans, heights, cell_bgs) de una RAW_TABLE para el diálogo."""
    model = parse_raw_table(raw_table_line(table))
    rows = model["rows"]
    num_cols, placed, _ = _grid_layout(rows)
    t_style = model["style"]

    options = []
    # Ancho y posición
    w_pct = 100
    if m := re.match(r"(\d+(?:\.\d+)?)\s*%", t_style.get("width", "")):
        w_pct = max(20, min(100, round(float(m[1]))))
    if w_pct < 100:
        options.append(f"ancho-{w_pct}")
        margin = t_style.get("margin", "")
        m_left = t_style.get("margin-left", "").strip().lower()
        m_right = t_style.get("margin-right", "").strip().lower()
        parts = margin.split()
        if m_left == "auto" and m_right == "auto":
            options.append("pos-centro")
        elif m_left == "auto":
            options.append("pos-derecha")
        elif "auto" in parts:
            if len(parts) == 2 or (len(parts) == 4 and parts[1] == "auto" and parts[3] == "auto"):
                options.append("pos-centro")
            elif len(parts) == 4 and parts[3] == "auto":
                options.append("pos-derecha")
    if len(model["col_widths"]) == num_cols and sum(model["col_widths"]) > 0:
        from .table_doc import _whole_widths
        options.append(convert.widths_option(_whole_widths(model["col_widths"])))

    # Colores de tabla
    if bg := t_style.get("background-color", ""):
        if QColor(bg).isValid():
            options.append("fondo-" + QColor(bg).name().lstrip("#"))
    if fg := t_style.get("color", ""):
        if QColor(fg).isValid():
            options.append("texto-" + QColor(fg).name().lstrip("#"))
    if bs := t_style.get("box-shadow", ""):
        if bs.strip().lower() == "none":
            options.append(convert.NO_GLOW)
        elif m := _HEX_RE.search(bs):
            options.append("brillo-" + m[0].lstrip("#").lower())
        else:
            from .table_doc import parse_box_shadow
            parsed_bs = parse_box_shadow(bs)
            if parsed_bs:
                col = css_color(parsed_bs[0][4])
                if col.isValid():
                    options.append("brillo-" + col.name().lstrip("#").lower())

    # Detectar borde dominante (color y estilo) y lados ocultos
    b_styles, b_colors = [], []
    side_on = {"top": False, "bottom": False, "left": False, "right": False, "h": False, "v": False}
    has_h = len(rows) > 1
    has_v = num_cols > 1
    for r, prow in enumerate(placed):
        for col, cs, rs, cell in prow:
            st = cell["style"]
            for side in ("top", "bottom", "left", "right"):
                bw, bstyle, bcol = _cell_border_side(st, side)
                visible = bw > 0 and bstyle != "none"
                if visible:
                    b_styles.append(bstyle)
                    if bcol:
                        b_colors.append(bcol)
                if side == "top":
                    side_on["top" if r == 0 else "h"] |= visible
                elif side == "bottom":
                    side_on["bottom" if r + rs >= len(rows) else "h"] |= visible
                elif side == "left":
                    side_on["left" if col == 0 else "v"] |= visible
                elif side == "right":
                    side_on["right" if col + cs >= num_cols else "v"] |= visible
    for zone, opt in (("top", "sin-arriba"), ("bottom", "sin-abajo"), ("left", "sin-izquierda"),
                      ("right", "sin-derecha")):
        if not side_on[zone]:
            options.append(opt)
    if has_h and not side_on["h"]:
        options.append("sin-horizontales")
    if has_v and not side_on["v"]:
        options.append("sin-verticales")
    if b_styles:
        dom_style = max(set(b_styles), key=b_styles.count)
        if dom_style in _BSTYLE_TO_OPT:
            options.append(_BSTYLE_TO_OPT[dom_style])
    if b_colors:
        dom_col = max(set(b_colors), key=b_colors.count)
        options.append("borde-" + dom_col.lstrip("#"))

    rows_text, aligns, valigns, spans, heights, cell_bgs = [], [], [], [], [], []
    for row in rows:
        r_text, r_a, r_v, r_s, r_h, r_bg = [], "", "", [], [], []
        for c in row:
            paras, multi = _cell_paragraphs(c["inner"])
            raw_text = "<br/>".join(p for p, _ in paras) if multi else c["inner"]
            txt = convert.line_unescape(
                convert.NOTE.sub(r"[Nota: \1]", raw_text)
                .replace(convert.SC_OPEN, "<sc>").replace(convert.SC_CLOSE, "</sc>")
            )
            r_text.append(txt)
            r_a += _ALIGN_TO_CODE.get(c["style"].get("text-align", "left").lower(), "i")
            r_v += _VALIGN_TO_CODE.get(c["style"].get("vertical-align", "top").lower(), "a")
            r_s.append(c["colspan"])
            r_h.append(c["rowspan"])
            bg = c["style"].get("background-color", "")
            r_bg.append(QColor(bg).name() if bg and QColor(bg).isValid() else "")
        rows_text.append(r_text)
        aligns.append(r_a)
        valigns.append(r_v)
        spans.append(r_s)
        heights.append(r_h)
        cell_bgs.append(r_bg)
    return rows_text, model["has_head"], options, aligns, valigns, spans, heights, cell_bgs


def raw_table_cell_borders(table):
    """[[{lado: {style, width, color}} de cada celda]] que difieren del borde global detectado en una RAW_TABLE."""
    from .table_doc import BORDER
    model = parse_raw_table(raw_table_line(table))
    rows = model["rows"]
    num_cols, placed, _ = _grid_layout(rows)
    _, _, options, *_ = raw_table_info(table)
    tcolors = convert.table_colors(options)
    out = []
    for r, prow in enumerate(placed):
        row_out = []
        for col, cs, rs, cell in prow:
            st = cell["style"]
            first_r, last_r = r == 0, r + rs >= len(rows)
            first_c, last_c = col == 0, col + cs >= num_cols
            overrides = {}
            for side in convert.BORDER_SIDES:
                bw, bs, bc = _cell_border_side(st, side)
                ebw, ebs, ebc = convert.effective_cell_border(
                    options, side, first_r, last_r, first_c, last_c, None, tcolors
                )
                act_off = bw <= 0 or bs == "none"
                exp_off = ebw <= 0 or ebs == "none"
                if act_off and exp_off:
                    continue
                if act_off and not exp_off:
                    overrides[side] = {"style": "none", "width": 0, "color": ""}
                    continue
                norm_bc = bc.lower() if bc else BORDER.name().lower()
                if exp_off or bs != ebs or bw != ebw or norm_bc != ebc.lower():
                    overrides[side] = {
                        "style": bs if bs in ("solid", "double", "dotted", "dashed") else "solid",
                        "width": min(10, bw) if bw >= 1 else 1,
                        "color": norm_bc if QColor(norm_bc).isValid() else "",
                    }
            row_out.append(overrides)
        out.append(row_out)
    return out



from .raw_table_mutate import (
    _apply_border_changes,
    _apply_individual_cell_borders,
    _clone_cell_style,
    _collapse_cell_border_style,
    mutate_borders,
    mutate_cells_borders,
    mutate_cells_style,
    mutate_delete_col,
    mutate_delete_row,
    mutate_from_dialog,
    mutate_insert_col,
    mutate_insert_row,
    mutate_merge,
    mutate_split,
    mutate_table_style,
    mutate_toggle_head,
)
