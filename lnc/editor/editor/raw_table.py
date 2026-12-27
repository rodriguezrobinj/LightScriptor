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
    QTextTableCellFormat,
    QTextTableFormat,
)

from lnc.motor import convert

from . import formats
from .document import _plain_lines, _qt_align, look_format, paragraph_look, visual
from .formats import (
    CANON,
    CELL_INDENT,
    CELL_LETTERS,
    CELL_PART,
    ORIGINAL,
    RAW_CELLS,
    RAW_TABLE,
    SOURCE,
    SPACE,
    TABLE_GLOW,
    TABLE_PAD,
    TAG,
    _style,
    css_color,
)
from .objects import CELL_ROOM, _insert_marked
from .raw_table_look import dress, shown, solid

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
_HEX_RE = re.compile(r"#[0-9a-fA-F]{6}\b")
_DARK_INK = QColor(26, 26, 26)
_LIGHT_INK = QColor(236, 236, 236)


def is_raw_table(table):
    """¿Es una tabla de Qt creada desde un bloque HTML/CSS preservado (<table …>)?"""
    return table is not None and bool(table.format().property(RAW_TABLE))


class Row(list):
    """Las celdas de una fila, con los atributos de su <tr> y su sección (("tbody", atributos) o None): el CSS de un EPUB
    las distingue («tr.par td»)."""

    def __init__(self, cells=(), attrs=None, section=None):
        super().__init__(cells)
        self.attrs, self.section = attrs or {}, section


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
        self._section = None

    def _offset(self):
        _, col = self.getpos()
        return col

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        ad = {k.lower(): v or "" for k, v in attrs}
        if t == "table" and not self.table_attrs and self._cur_cell is None:
            self.table_attrs = ad
            return
        if t in ("thead", "tbody", "tfoot") and self._cur_cell is None:
            self.has_thead |= t == "thead"
            self._section = (t, ad)
            return
        if t == "col" and self._cur_cell is None:
            st = _style(ad.get("style", ""))
            m = re.match(r"(\d+(?:\.\d+)?)\s*%", st.get("width", ""))
            if m:
                self.col_widths.append(float(m[1]))
            return
        if t == "tr" and self._cur_cell is None:
            self._cur_row = Row((), ad, self._section)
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
        elif t in ("thead", "tbody", "tfoot") and self._cur_cell is None:
            self._section = None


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
        elif css_color(part).isValid():
            color = css_color(part)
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
        elif css_color(part).isValid():
            color = css_color(part).name()
    if style in ("none", "hidden") or width <= 0:
        return 0, "none", ""
    return width, style, color


def cell_parts(inner):
    """[(a, b, c, d)] de los trozos de texto del HTML de una celda: inner[b:c] es lo escrito en un párrafo que ocupa
    inner[a:d] (<p class="x">…</p>) o, si va suelto, todo (a == b y c == d). Siempre hay uno."""
    out, at, opened = [], 0, None

    def loose(end):
        piece = inner[at:end]
        if piece.strip():
            a = at + len(piece) - len(piece.lstrip())
            out.append((a, a, at + len(piece.rstrip()), at + len(piece.rstrip())))

    for m in TAG.finditer(inner):
        if m[2].lower() not in ("p", "div"):
            continue
        if opened and m[1]:
            out.append((opened.start(), at, m.start(), m.end()))
        else:
            loose(m.start())
        opened, at = None if m[1] or m[4] else m, m.end()
    loose(len(inner))
    return out or [(0, 0, len(inner), len(inner))]


def _cell_texts(cell, count):
    """[[(texto, alineación) de cada párrafo] de cada uno de los count trozos de la celda (cell_parts)]: un párrafo nuevo
    es del trozo en que se escribió."""
    from .table_doc import cell_blocks
    out, n = [[] for _ in range(count)], 0
    for b in cell_blocks(cell):
        n = min(max(n, b.blockFormat().intProperty(CELL_PART)), count - 1)
        al = b.blockFormat().alignment()
        out[n].append((" ".join(_plain_lines(b, bare="celda")).strip(),
                       "center" if al & Qt.AlignmentFlag.AlignHCenter else "right" if al & Qt.AlignmentFlag.AlignRight
                       else "justify" if al & Qt.AlignmentFlag.AlignJustify else ""))
    return out


def _cell_edits(cell, rec, raw):
    """[(principio, fin, HTML nuevo)] de los trozos de una celda que ya no dicen lo de al cargar (rec, de RAW_CELLS). Lo
    demás de la línea raw no se toca; un párrafo partido repite la etiqueta del suyo."""
    edits = []
    for (a, b, c, d), was, now in zip(rec["parts"], rec["init"], _cell_texts(cell, len(rec["parts"]))):
        if [text for text, _ in now] == was:
            continue
        a, b, c, d = (rec["start"] + n for n in (a, b, c, d))
        now = [(text, side) for text, side in now if text]
        if a == b and len(now) > 1:
            new = "".join('<p style="margin: 0.15em 0; text-indent: 0' + (f"; text-align: {side}" if side else "") + f'">{text}</p>'
                          for text, side in now)
        else:
            again = re.sub(r'\sid="[^"]*"', "", raw[a:b])
            new = "".join((again if n else raw[a:b]) + text + raw[c:d] for n, (text, _) in enumerate(now))
        edits.append((a, d, new))
    return edits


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


def _frame_format(fmt, model):
    """Ancho, sitio, brillo y columnas de la tabla en su formato de Qt."""
    from .table_doc import encode_table_glow, parse_border_radius, parse_box_shadow
    look, cols = model["look"], model["columns"]
    w_pct = 100.0
    if m := re.match(r"(\d+(?:\.\d+)?)\s*%", look.get("width", "")):
        w_pct = max(10.0, min(100.0, float(m[1])))
    fmt.setWidth(QTextLength(QTextLength.Type.PercentageLength, w_pct))
    fmt.setAlignment({"pos-centro": Qt.AlignmentFlag.AlignHCenter, "pos-derecha": Qt.AlignmentFlag.AlignRight}.get(
        _place(look) if w_pct < 100 else "", Qt.AlignmentFlag.AlignLeft))
    shadows = parse_box_shadow(look.get("box-shadow", ""))
    if shadows:
        fmt.setProperty(TABLE_GLOW, encode_table_glow(shadows, parse_border_radius(look.get("border-radius", ""))))
    else:
        fmt.clearProperty(TABLE_GLOW)
    widths = model["col_widths"]
    fmt.setColumnWidthConstraints([QTextLength(QTextLength.Type.PercentageLength, w) for w in (
        widths if len(widths) == cols and sum(widths) > 0 else [100 / cols] * cols)])
    return fmt


def _place(look):
    """«pos-centro» o «pos-derecha» de una tabla estrecha según sus márgenes; "" a la izquierda."""
    parts = look.get("margin", "").lower().split()
    parts = parts + parts[1:2] if len(parts) == 3 else (parts * 4)[:4]
    left, right = (look.get(f"margin-{side}", "").strip().lower() or (parts[n] if parts else "")
                   for side, n in (("left", 3), ("right", 1)))
    return ("pos-centro" if right == "auto" else "pos-derecha") if left == "auto" else ""


def _cell_format(cell, model, info):
    """Bordes, fondo, tinta y alineación vertical de una celda en su formato de Qt, que también es el de lo que se escriba
    en ella si está vacía."""
    from .table_doc import BORDER
    cf, old = QTextTableCellFormat(), cell.format().toTableCellFormat()
    start, end = cell_parts(info["inner"])[0][:2]
    letters = _paragraph_format(QTextBlockFormat(), info, info["inner"][start:end], 0).property(CELL_LETTERS) or {}
    if letters:
        cf.merge(look_format(visual((), letters)))
    cf.setTableCellRowSpan(old.tableCellRowSpan())
    cf.setTableCellColumnSpan(old.tableCellColumnSpan())
    look, table = info["look"], model["look"]
    base_border = _parse_border_decl(look.get("border", "")) if "border" in look else (
        1, QTextFrameFormat.BorderStyle.BorderStyle_Solid, BORDER)
    for css_side, qt_side in _SIDES:
        bw, bstyle, bcol = (_parse_border_decl(look[f"border-{css_side}"]) if f"border-{css_side}" in look else base_border)
        getattr(cf, f"set{qt_side}Border")(bw)
        getattr(cf, f"set{qt_side}BorderStyle")(bstyle)
        getattr(cf, f"set{qt_side}BorderBrush")(QBrush(bcol or BORDER))
    # con el CSS de un EPUB, lo de la tabla y la fila ya está en look, y el color de las letras, en letters
    back, ink = ([css_color(look.get(key, ""))] if formats.CSS else [css_color(look.get(key, "")), css_color(table.get(key, ""))]
                 for key in ("background-color", "color"))
    back, ink = (next((c for c in colors if c.isValid() and c.alpha()), None) for colors in (back, ink))
    if back is not None:
        cf.setBackground(QBrush(back))
    if ink is not None:
        cf.setForeground(QBrush(ink))
    elif back is not None and back.alpha() > 127 and not letters.get("color"):
        # Contraste legible tanto en tema claro como oscuro sobre celdas con color propio
        cf.setForeground(QBrush(_DARK_INK if _luma(back) > 140 else _LIGHT_INK))
    cf.setVerticalAlignment(_VALIGN_MAP.get(look.get("vertical-align", "top").lower(), _VALIGN_MAP["top"]))
    return cf


def _paragraph_format(f, info, opening, part):
    """Formato f de un párrafo de una celda: el de la celda y, encima, el de su etiqueta (<p class="x">, o "")."""
    side, letters = info["look"].get("text-align", "left").lower(), dict(info["letters"])
    f.clearProperty(CELL_INDENT)
    if opening:
        own, shape = paragraph_look(opening, f"{side}|", info["chain"])
        letters |= own | ({"size": letters.get("size", 1.0) * own["size"]} if "size" in own else {})
        side = shape.get("align") or side
        if formats.CSS and shape.get("indent"):
            f.setProperty(CELL_INDENT, shape["indent"])
    f.setAlignment(_qt_align({"align": {"end": "right"}.get(side, side)}))
    f.setProperty(CELL_PART, part)
    if letters:
        f.setProperty(CELL_LETTERS, letters)
    else:
        f.clearProperty(CELL_LETTERS)
    return f


def restyled(table):
    """(formato de la tabla, [(celda, su formato)], {n.º de párrafo: el suyo}) de una tabla preservada con el CSS de
    ahora: cambió con el editor abierto."""
    from .table_doc import cell_blocks
    raw = table.format().property(RAW_TABLE)
    model, cells, blocks = parse_raw_table(raw), [], {}
    for r, spots in enumerate(model["placed"]):
        for col, _, _, info in spots:
            cell, parts = table.cellAt(r, col), cell_parts(info["inner"])
            cells.append((cell, _cell_format(cell, model, info)))
            for b in cell_blocks(cell):
                part = min(b.blockFormat().intProperty(CELL_PART), len(parts) - 1)
                blocks[b.blockNumber()] = _paragraph_format(b.blockFormat(), info, info["inner"][slice(*parts[part][:2])], part)
    return _frame_format(table.format(), model), cells, blocks


def build_raw_table(cursor, k, line, color=None, remember=False, pictures=None):
    """Inserta en la hoja Qt una tabla visual que conserva intacta la línea HTML/CSS <table …>…. pictures: {src de un
    <img>: QImage} de las de sus celdas."""
    from .table_doc import BORDER, table_margins
    color = color or BORDER.name()
    clean_line = line.replace("\r", " ").replace("\n", " ")
    model = parse_raw_table(clean_line)
    if not model["rows"]:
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

    fmt = QTextTableFormat()
    fmt.setProperty(RAW_TABLE, clean_line)
    fmt.setBorder(0)
    fmt.setBorderCollapse(True)
    fmt.setCellSpacing(0)
    fmt.setCellPadding(TABLE_PAD / 2)
    fmt.setMargin(0)
    fmt.setTopMargin(SPACE / 2)
    fmt.setBottomMargin(SPACE)
    table = cursor.insertTable(len(model["rows"]), model["columns"], _frame_format(fmt, model))

    cell_records = []
    for r, prow in enumerate(model["placed"]):
        for col, cs, rs, info in prow:
            if cs > 1 or rs > 1:
                table.mergeCells(r, col, rs, cs)
            cell, inner = table.cellAt(r, col), info["inner"]
            cell.setFormat(_cell_format(cell, model, info))
            parts, ccur = cell_parts(inner), cell.firstCursorPosition()
            share = sum(w.rawValue() for w in fmt.columnWidthConstraints()[col:col + cs]) / 100
            room = CELL_ROOM * share * fmt.width().rawValue() / 100
            for part, (a, b, c, _) in enumerate(parts):
                bf = _paragraph_format(QTextBlockFormat(), info, inner[a:b], part)
                letters = bf.property(CELL_LETTERS) or {}
                if part:
                    ccur.insertBlock(bf, look_format(visual((), letters)))
                else:
                    ccur.setBlockFormat(bf)
                _insert_marked(ccur, _editor_text(inner[b:c]), color, letters, pictures, room)
            cell_records.append({"r": r, "c": col, "start": info["start"], "parts": parts,
                                 "init": [[text for text, _ in part] for part in _cell_texts(cell, len(parts))]})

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
        edits += _cell_edits(table.cellAt(rec["r"], rec["c"]), rec, raw)
    if not edits:
        return raw
    out = raw
    for start, end, replacement in sorted(edits, reverse=True):
        out = out[:start] + replacement + out[end:]
    return out


# ------------------------------------------------------------------ modelo editable y serialización

def _format_style(decls):
    return "; ".join(f"{k}: {v}" for k, v in decls.items() if k and v)


def _editor_text(piece):
    """El HTML de un trozo de celda como lo escribe el editor en una línea."""
    return convert.line_unescape(convert.NOTE.sub(r"[Nota: \1]", piece.strip())
                                 .replace(convert.SC_OPEN, "<sc>").replace(convert.SC_CLOSE, "</sc>"))


def dialog_text(inner):
    """El contenido de una celda como lo enseña «Editar tabla…»: sus párrafos, en líneas."""
    return _editor_text("<br/>".join(inner[b:c].strip() for _, b, c, _ in cell_parts(inner)))


def parse_raw_table(line):
    """Parsea una línea <table …>… en un modelo mutable conservando todos sus estilos CSS. Con lo que se ve de cada celda
    (raw_table_look.dress), su sitio en la línea (start) y el de la cuadrícula (placed, columns)."""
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
        out_row = Row((), row.attrs, row.section)
        for c in row:
            c_attrs = {k: v for k, v in c["attrs"].items() if k not in ("style", "colspan", "rowspan")}
            out_row.append({
                "tag": c["tag"], "colspan": c["colspan"], "rowspan": c["rowspan"],
                "attrs": c_attrs, "style": _style(c["attrs"].get("style", "")),
                "inner": clean_line[c["start"]:c["end"]], "start": c["start"],
            })
        rows.append(out_row)
    has_head = parser.has_thead or (bool(rows) and all(c["tag"] == "th" for c in rows[0]))
    columns, placed, _ = _grid_layout(rows)
    model = {
        "attrs": t_attrs, "style": t_style, "col_widths": list(parser.col_widths),
        "has_head": has_head, "rows": rows, "columns": columns, "placed": placed,
    }
    dress(model, placed)
    return model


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
        cells = []
        for c in row:
            tag = "th" if as_head else c["tag"]
            a = "".join(f' {k}="{html.escape(v, quote=True)}"' for k, v in c["attrs"].items() if v)
            if c["colspan"] > 1:
                a += f' colspan="{c["colspan"]}"'
            if c["rowspan"] > 1:
                a += f' rowspan="{c["rowspan"]}"'
            if cs := _format_style(c["style"]):
                a += f' style="{html.escape(cs, quote=True)}"'
            cells.append(f"<{tag}{a}>{c['inner']}</{tag}>")
        own = "".join(f' {k}="{html.escape(v, quote=True)}"' for k, v in row.attrs.items() if v)
        return f"<tr{own}>{''.join(cells)}</tr>"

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
    t_style = shown(model)

    options = []
    # Ancho y posición
    w_pct = 100
    if m := re.match(r"(\d+(?:\.\d+)?)\s*%", t_style.get("width", "")):
        w_pct = max(20, min(100, round(float(m[1]))))
    if w_pct < 100:
        options.append(f"ancho-{w_pct}")
        if place := _place(t_style):
            options.append(place)
    if len(model["col_widths"]) == num_cols and sum(model["col_widths"]) > 0:
        from .table_doc import _whole_widths
        options.append(convert.widths_option(_whole_widths(model["col_widths"])))

    # Colores de tabla
    if bg := solid(t_style.get("background-color", "")):
        options.append("fondo-" + bg.lstrip("#"))
    if fg := solid(t_style.get("color", "")):
        options.append("texto-" + fg.lstrip("#"))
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
            st = shown(cell)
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
            look = shown(c)
            r_text.append(dialog_text(c["inner"]))
            r_a += _ALIGN_TO_CODE.get(look.get("text-align", "left").lower(), "i")
            r_v += _VALIGN_TO_CODE.get(look.get("vertical-align", "top").lower(), "a")
            r_s.append(c["colspan"])
            r_h.append(c["rowspan"])
            r_bg.append(solid(look.get("background-color", "")))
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
            st = shown(cell)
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
