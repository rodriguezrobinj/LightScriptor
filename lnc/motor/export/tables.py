"""Tablas del libro (las del editor, <tabla …>, y las HTML preservadas) como TableNode."""

from html.parser import HTMLParser

from lnc.motor.convert.markup import CELL_ALIGNS, CELL_VALIGNS, OPENING, TABLE_STYLES
from lnc.motor.convert.markup_tables import (
    cell_aligns,
    cell_bgs,
    cell_borders,
    cell_valigns,
    col_widths,
    effective_cell_border,
    table_colors,
    table_grid,
    table_options,
    table_pos,
    table_row,
    table_width,
)
from lnc.motor.design.cssrules import _split_css_values

from .inline import attributes, css_align, css_background, css_color, declarations
from .nodes import ParagraphNode, TableCell, TableNode

SIDES = ("top", "left", "bottom", "right")
NO_BORDER = (0, "none", "")
BORDER_STYLES = frozenset({"none", "hidden", "solid", "double", "dotted", "dashed", "groove", "ridge", "inset", "outset"})


def default_border(style):
    """Borde de una tabla de ese estilo si nadie lo cambia (el de BASE_CSS)."""
    return 1, "solid", "#00219b" if style == "juego" else "#888888"


def border_at(node, cell, row, side):
    """Borde efectivo de un lado de la celda: el suyo o el de la tabla, exterior o interior."""
    if side in cell.borders:
        return cell.borders[side]
    outer = {"top": row == 0, "bottom": row + cell.rowspan >= len(node.rows), "left": cell.column == 0,
             "right": cell.column + cell.colspan >= len(node.col_widths)}[side]
    return node.borders[side if outer else "insideH" if side in ("top", "bottom") else "insideV"]


def _paragraphs(source, inline, align=""):
    return [ParagraphNode(runs, own or align) for runs, own in inline(source)]


def native_table(rows, inline):
    """TableNode de las filas [(html, alineación)] de una tabla del editor. inline: html -> [(fragmentos, alineación)]."""
    rows = [(body, *table_options(align)) for body, align in rows]
    parsed = [table_row(body, options) for body, _, options in rows]
    columns, grid, _ = table_grid(parsed)
    head, options = rows[0][1:]
    style, colors = next((o for o in options if o in TABLE_STYLES), ""), table_colors(options)

    def border(side, edge):
        return effective_cell_border(options, side, edge, edge, edge, edge, None, colors, style)

    node = TableNode([], col_widths(options, columns) or [100 / columns] * columns, style,
                     {**{side: border(side, True) for side in SIDES}, "insideH": border("top", False),
                      "insideV": border("left", False)},
                     int(head), table_width(options), {"pos-centro": "center", "pos-derecha": "right"}.get(table_pos(options), ""),
                     colors.get("fondo", ""), colors.get("texto", ""))
    for r, ((cells, _, _), placed, (_, _, own)) in enumerate(zip(parsed, grid, rows)):
        count = len(cells)
        aligns, valigns = cell_aligns(own, count), cell_valigns(own, count)
        backs, borders = cell_bgs(own, count), cell_borders(own, count)
        line = []
        for n, column, colspan, rowspan in placed:
            cell = TableCell(column, colspan, rowspan, [], bool(head and r == 0))
            if n is not None:  # None: el hueco de una fila más corta que las demás
                cell.align = CELL_ALIGNS[aligns[n]] if aligns[n] != "i" else ""
                cell.valign, cell.background = CELL_VALIGNS[valigns[n]], backs[n]
                cell.paragraphs = _paragraphs(cells[n], inline, cell.align)
                cell.borders = {side: effective_cell_border(options, side, r == 0, r + rowspan == len(rows), column == 0,
                                                            column + colspan == columns, spec, colors, style)
                                for side, spec in borders[n].items()}
            line.append(cell)
        node.rows.append(line)
    return node


class _RawTable(HTMLParser):
    """Filas y celdas del contenido de un <table>, con el HTML de cada celda tal cual (también una tabla anidada)."""

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.rows, self.caption, self.columns = [], [], []
        self.target, self.depth, self.head, self.row = None, 0, False, {}

    def handle_starttag(self, tag, attrs):
        if self.depth or (tag == "table" and self.target is not None):
            self.depth += tag == "table"
            self.keep(self.get_starttag_text())
            return
        attrs = {name: value or "" for name, value in attrs}
        if tag in ("thead", "tbody", "tfoot"):
            self.head = tag == "thead"
        elif tag == "tr":
            self.target, self.row = None, declarations(attrs.get("style", ""))
            self.rows.append((self.head, []))
        elif tag in ("td", "th"):
            if not self.rows:
                self.rows.append((self.head, []))
            self.target = []
            self.rows[-1][1].append((tag == "th", attrs, self.row, self.target))
        elif tag == "caption":
            self.target = self.caption
        elif tag == "col":
            width = declarations(attrs.get("style", "")).get("width", attrs.get("width", ""))
            self.columns += [_percent(width)] * _span(attrs.get("span"))
        else:
            self.keep(self.get_starttag_text())

    def handle_startendtag(self, tag, attrs):
        if tag == "col":
            self.handle_starttag(tag, attrs)
        else:
            self.keep(self.get_starttag_text())

    def handle_endtag(self, tag):
        if self.depth:
            self.depth -= tag == "table"
            self.keep(f"</{tag}>")
        elif tag in ("td", "th", "caption", "tr"):
            self.target = None
        elif tag in ("thead", "tbody", "tfoot"):
            self.head = False
        else:
            self.keep(f"</{tag}>")

    def handle_data(self, data):
        self.keep(data)

    def handle_entityref(self, name):
        self.keep(f"&{name};")

    def handle_charref(self, name):
        self.keep(f"&#{name};")

    def keep(self, text):
        if self.target is not None:
            self.target.append(text)


def _span(value):
    return max(1, min(1000, int(value))) if value and value.isdecimal() else 1


def _percent(value):
    number = value.strip().removesuffix("%")
    return float(number) if value.strip().endswith("%") and number.replace(".", "", 1).isdecimal() else 0


def _border(value):
    """«1px solid #888» como (ancho en px, estilo, color)."""
    width, style, color = 3, "none", "#000000"
    for token in _split_css_values(value.lower()):
        if token in BORDER_STYLES:
            style = token
        elif token in ("thin", "medium", "thick"):
            width = {"thin": 1, "medium": 3, "thick": 5}[token]
        elif token[0].isdigit() or token[0] == ".":
            number = token.rstrip("abcdefghijklmnopqrstuvwxyz%")
            width = float(number) * (4 / 3 if token.endswith("pt") else 16 if token.endswith("em") else 1)
            width = max(1, round(width)) if width else 0
        else:
            color = css_color(token) or color
    return (width, style, color) if width and style not in ("none", "hidden") else NO_BORDER


def _borders(css):
    found = dict.fromkeys(SIDES, _border(css["border"])) if "border" in css else {}
    return found | {side: _border(css[f"border-{side}"]) for side in SIDES if f"border-{side}" in css}


def raw_table(opening, source, inline):
    """(párrafos del <caption>, TableNode o None si no tiene celdas) de una tabla HTML preservada."""
    parser = _RawTable()
    parser.feed(source)
    parser.close()
    caption = inline("".join(parser.caption))
    raw = [(head, cells) for head, cells in parser.rows if cells]
    if not raw:
        return caption, None
    spans = [([0] * len(cells), [_span(attrs.get("colspan")) for _, attrs, _, _ in cells],
              [_span(attrs.get("rowspan")) for _, attrs, _, _ in cells]) for _, cells in raw]
    columns, grid, _ = table_grid(spans)
    attrs = attributes(OPENING.match(opening)[2])
    css = declarations(attrs.get("style", ""))
    edges = _borders(css)
    ruled = (default_border("") if attrs.get("border", "0") not in ("", "0")
             or "tabla" in attrs.get("class", "").split() else NO_BORDER)  # table.tabla: la app le dibuja la rejilla
    widths = parser.columns if len(parser.columns) == columns and all(parser.columns) else [100 / columns] * columns
    margin = _split_css_values(css.get("margin", ""))
    left = css.get("margin-left") or (margin[3] if len(margin) == 4 else margin[1] if len(margin) > 1 else "")
    right = css.get("margin-right") or (margin[1] if len(margin) > 1 else "")
    header_rows = 0
    for head, cells in raw:
        if not head and not all(th for th, _, _, _ in cells):
            break
        header_rows += 1
    node = TableNode(
        [], widths, "", {**{side: edges.get(side, ruled) for side in SIDES}, "insideH": ruled, "insideV": ruled},
        header_rows if header_rows < len(raw) or raw[0][0] else 1, round(_percent(css.get("width", ""))) or 100,
        ("center" if right == "auto" else "right") if left == "auto" else "", css_background(css), css_color(css.get("color")))
    for (_, cells), placed in zip(raw, grid):
        line = []
        for n, column, colspan, rowspan in placed:
            cell = TableCell(column, colspan, rowspan, [])
            if n is not None:
                th, own, row_css, content = cells[n]
                look = declarations(own.get("style", ""))
                align = css_align(look) or own.get("align", "").lower()
                cell.header, cell.align = th, align if align in ("center", "right", "justify") else ""
                valign = look.get("vertical-align", own.get("valign", "")).lower()
                cell.valign = valign if valign in ("middle", "bottom") else "top"
                cell.background = css_background(look) or css_background(row_css)
                cell.borders = _borders(look)
                cell.paragraphs = _paragraphs("".join(content), inline, cell.align)
                if color := css_color(look.get("color", row_css.get("color"))):
                    for run in (run for p in cell.paragraphs for run in p.runs if run.text):
                        run.color = run.color or color
            line.append(cell)
        node.rows.append(line)
    return caption, node
