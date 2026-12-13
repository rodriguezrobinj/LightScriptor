"""Renderizado HTML de cambios, tablas y recuadros para «Todos los cambios»."""

import difflib
import html
import re

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from lnc.editor import editor
from lnc.motor import convert
from lnc.qt import theme
from lnc.ventana import versions

_P_CELL = re.compile(r"<p\b[^>]*>(.*?)</p>", re.I | re.S)


def _contrast_ink(color):
    """Tinta legible (#1a1a1a sobre fondos claros, #ececec sobre oscuros) o '' si el color no es válido."""
    c = QColor(color or "")
    if not c.isValid() or not c.alpha():
        return ""
    lum = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
    return "#1a1a1a" if lum >= 150 else "#ececec"


def _raw_cell_plain(inner):
    """Texto plano de una celda HTML preservada, conservando saltos entre párrafos y <br/>."""
    text = _P_CELL.sub(lambda m: m[1] + "\n", inner or "")
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = convert.NOTE.sub(r"[Nota: \1]", text)
    text = html.unescape(convert.TAGS.sub("", text))
    return "\n".join(part.strip() for part in text.splitlines()).strip()


def _raw_cell_rich(inner):
    """HTML interior de una celda preservada adaptado a QTextBrowser (sin <p> anidados que añadan márgenes)."""
    if _P_CELL.search(inner or ""):
        parts = [m[1].strip() for m in _P_CELL.finditer(inner)]
        body = "<br/>".join(parts)
    else:
        body = (inner or "").strip()
    return convert.NOTE.sub(r"[Nota: \1]", body)


def _diff_text_html(pieces, skip, tint):
    """Trozos de word_diff -> HTML con tintado y saltos de línea como <br/>."""
    out = []
    for t, tag in pieces:
        if tag == skip:
            continue
        esc = html.escape(t).replace("\n", "<br/>")
        out.append(f'<span style="background-color:{tint[tag]}">{esc}</span>' if tag else esc)
    return "".join(out)


def _raw_table_html(line, other_line, side, tint):
    """Tabla HTML preservada (<table …>…) dibujada con sus estilos en «Todos los cambios», resaltando solo lo cambiado."""
    model = editor.parse_raw_table(line)
    other = editor.parse_raw_table(other_line) if other_line and convert.is_raw_table(other_line) else None
    t_style = dict(model["style"])
    t_bg = t_style.get("background-color", "")
    t_fg = t_style.get("color", "")
    w_attr = ' width="100%"'
    if w_val := t_style.get("width", ""):
        if m := re.match(r"(\d+(?:\.\d+)?)\s*%", w_val):
            w_attr = f' width="{m[1]}%"'
    align_attr = ""
    margin = t_style.get("margin", "")
    if "auto" in margin:
        parts = margin.split()
        if len(parts) == 2 or (len(parts) == 4 and parts[1] == "auto" and parts[3] == "auto"):
            align_attr = ' align="center"'
        elif len(parts) == 4 and parts[3] == "auto":
            align_attr = ' align="right"'
    t_bg_attr = f' bgcolor="{html.escape(t_bg, quote=True)}"' if t_bg and QColor(t_bg).isValid() else ""
    t_css = ["border-collapse: collapse"]
    for key in ("background-color", "color", "border", "border-color", "border-style", "border-width"):
        if key in t_style:
            t_css.append(f"{key}: {t_style[key]}")
    if t_bg and not t_fg and (ink := _contrast_ink(t_bg)):
        t_css.append(f"color: {ink}")
    skip = "new" if side == "old" else "old"
    rows_html = []
    for r, row in enumerate(model["rows"]):
        cells_html = []
        for c, cell in enumerate(row):
            other_cell = (other["rows"][r][c]
                          if other and r < len(other["rows"]) and c < len(other["rows"][r]) else None)
            my_plain = _raw_cell_plain(cell["inner"])
            other_plain = _raw_cell_plain(other_cell["inner"]) if other_cell is not None else None
            if other_cell is not None and my_plain != other_plain:
                pieces = versions.word_diff(my_plain, other_plain) if side == "old" else versions.word_diff(other_plain, my_plain)
                body = _diff_text_html(pieces, skip, tint)
            elif other is not None and other_cell is None:
                esc = html.escape(my_plain).replace("\n", "<br/>")
                body = f'<span style="background-color:{tint[side]}">{esc}</span>' if esc else ""
            else:
                body = _raw_cell_rich(cell["inner"])
            cs = dict(cell["style"])
            bg = cs.get("background-color", "") or t_bg
            fg = cs.get("color", "") or t_fg
            if bg and not fg and (ink := _contrast_ink(bg)):
                cs["color"] = ink
            bg_attr = f' bgcolor="{html.escape(bg, quote=True)}"' if bg and QColor(bg).isValid() else ""
            span_attr = (f' colspan="{cell["colspan"]}"' if cell["colspan"] > 1 else "") + (
                f' rowspan="{cell["rowspan"]}"' if cell["rowspan"] > 1 else "")
            c_css = "; ".join(f"{k}: {v}" for k, v in cs.items() if k != "padding" and v)
            style_attr = f' style="{html.escape(c_css, quote=True)}"' if c_css else ""
            tag = "th" if cell["tag"] == "th" else "td"
            cells_html.append(f"<{tag}{span_attr}{bg_attr}{style_attr}>{body}</{tag}>")
        rows_html.append(f"<tr>{''.join(cells_html)}</tr>")
    table_html = (f'<table{w_attr}{align_attr}{t_bg_attr} cellspacing="0" cellpadding="4" '
                  f'style="{html.escape("; ".join(t_css), quote=True)}">{"".join(rows_html)}</table>')
    # Si solo cambiaron anchos o estilo visual, indicarlo de forma breve bajo la tabla
    if other is not None:
        notes = []
        if model["col_widths"] != other["col_widths"] and model["col_widths"]:
            fmt_w = [f"{round(w)} %" for w in model["col_widths"]]
            other_w = [f"{round(w)} %" for w in other["col_widths"]]
            shown_w = [
                f'<span style="background-color:{tint[side]}">{w}</span>'
                if i >= len(other_w) or w != other_w[i] else w
                for i, w in enumerate(fmt_w)
            ]
            notes.append("Anchos: " + " · ".join(shown_w))
        elif model["style"] != other["style"]:
            notes.append(f'<span style="background-color:{tint[side]}">Estilo de tabla actualizado</span>')
        if notes:
            table_html += f'<div style="font-size: 85%; margin-top: 2px">{" · ".join(notes)}</div>'
    return table_html


def _diff_sides(before, after, tint):
    """(html_antes, html_ahora) para una pareja de «Todos los cambios», dibujando tablas Word/nativas con sus estilos."""
    b_lines = before.split("\n") if before else []
    a_lines = after.split("\n") if after else []
    has_raw = any(convert.is_raw_table(x) for x in b_lines + a_lines)
    if not has_raw:
        pieces = versions.word_diff(_shown(before), _shown(after))
        old_marks, new_marks, kinds = _format_marks(pieces, before, after)
        note = (f'<div style="font-size: 85%">Formato cambiado: {", ".join(sorted(kinds))}</div>' if kinds else "")
        return (_change_html(pieces, before, "new", tint, _char_stacks(before), old_marks),
                _change_html(pieces, after, "old", tint, _char_stacks(after), new_marks) + note)
    if len(b_lines) <= 1 and len(a_lines) <= 1:
        b_one = b_lines[0] if b_lines else ""
        a_one = a_lines[0] if a_lines else ""
        old_h = (_raw_table_html(b_one, a_one, "old", tint) if convert.is_raw_table(b_one)
                 else (_change_html(versions.word_diff(_shown(b_one), ""), b_one, "new", tint) if b_one else ""))
        new_h = (_raw_table_html(a_one, b_one, "new", tint) if convert.is_raw_table(a_one)
                 else (_change_html(versions.word_diff("", _shown(a_one)), a_one, "old", tint) if a_one else ""))
        return old_h, new_h

    def render_many(lines, side):
        out = []
        for line in lines:
            if convert.is_raw_table(line):
                out.append(_raw_table_html(line, "", side, tint))
            else:
                pieces = versions.word_diff(_shown(line), "") if side == "old" else versions.word_diff("", _shown(line))
                out.append(_change_html(pieces, line, "new" if side == "old" else "old", tint))
        return "".join(out)

    return render_many(b_lines, "old"), render_many(a_lines, "new")


def _cell_tag(line):
    """"th" o "td" si la línea es una fila de tabla (cabecera o no); None si no lo es."""
    prefix = convert.split_prefix(line)[0]
    return ("th" if " cabecera" in prefix else "td") if prefix.startswith("<tabla") else None


def _shown(text):
    """Líneas del editor (una por «\\n») como se leen: sin marcas, y las celdas de una fila separadas por un
    tabulador, que _change_html vuelve a poner en su casilla."""
    return "\n".join("\t".join(editor.plain_line(c) for c in convert.table_cells(convert.split_prefix(line)[1]))
                     if _cell_tag(line) else editor.plain_line(line) for line in text.split("\n"))


_TAG_FORMATS = {"b": "negrita", "strong": "negrita", "i": "cursiva", "em": "cursiva", "u": "subrayado", "s": "tachado",
                "del": "tachado", "strike": "tachado", "sup": "superíndice", "sub": "subíndice", "sc": "versalitas",
                "a": "enlace"}
_STYLE_FORMATS = {"color": "color de letra", "background-color": "resaltado", "font-family": "fuente",
                  "font-size": "tamaño de letra", "font-weight": "negrita", "font-style": "cursiva"}
# Etiquetas que el rich text de Qt dibuja; <a> no: su enlace se confundiría con el n.º que lleva al párrafo
INK = re.compile(r"(?<![\w-])color\s*:")  # color de letra, no el de fondo
_SHOWN_TAGS = {"b", "strong", "i", "em", "u", "s", "del", "strike", "ins", "sup", "sub", "span", "small", "big", "code"}


def _format_names(raw):
    """Nombres de formato de una etiqueta abierta: '<span style="color: #c00000">' -> {"color de letra"}."""
    name = editor._name(raw)
    style = re.search(r'style="([^"]*)"', raw)
    return ({_TAG_FORMATS[name]} if name in _TAG_FORMATS else set()) | {
        _STYLE_FORMATS[p] for p in re.findall(r"([\w-]+)\s*:", style[1] if style else "") if p in _STYLE_FORMATS}


def _char_stacks(text):
    """Etiquetas abiertas sobre cada letra de _shown(text); las filas de tabla, sin formato."""
    out = []
    for n, line in enumerate(text.split("\n")):
        if n:
            out.append(())
        if _cell_tag(line):
            out += [()] * len(_shown(line))
        else:
            for kind, value, stack in editor.parse_inline(convert.split_prefix(line)[1]):
                out += [stack] * (len(value) if kind == "text" else 1)
    return out


def _format_marks(pieces, before, after):
    """Lo que no cambió de texto pero sí de formato (negrita, color, fuente…): (letras de antes, letras de ahora,
    nombres del formato). Sin esto, poner una palabra en negrita salía como un cambio sin nada marcado."""
    a, b = _char_stacks(before), _char_stacks(after)
    old, new, kinds, i, j = set(), set(), set(), 0, 0
    for t, tag in pieces:
        for n in range(len(t)) if not tag else ():
            if i + n < len(a) and j + n < len(b) and set(a[i + n]) != set(b[j + n]):
                old.add(i + n)
                new.add(j + n)
                kinds |= {k for raw in set(a[i + n]) ^ set(b[j + n]) for k in _format_names(raw)} or {"formato"}
        i += len(t) if tag != "new" else 0
        j += len(t) if tag != "old" else 0
    return old, new, kinds


def _frame_table(prefix):
    """Apertura de la caja de un recuadro («<marco carta>…») como la pinta la hoja (Sheet.paint_frames y Look): fondo,
    borde y letra de su tipo o los elegidos; la raya a la izquierda de la nota y las de arriba y abajo de la cita."""
    align = convert.prefix_align(prefix)
    kind, look = convert.box_kind(align), convert.box_border(align)
    palette = theme.frame_colors(QApplication.palette().color(QPalette.ColorRole.Base).lightness() < 128)
    style = dict(palette.get(kind, palette[""]))
    border, chosen = convert.style_border(look), convert.style_colors(look)
    if border in ("simple", "redondeado") and "borde" not in chosen:
        style["border"] = palette[""]["border"]
    style.update({key: chosen[name] for name, key in (("fondo", "bg"), ("borde", "border"), ("texto", "ink"))
                  if chosen.get(name, "none") != "none"})
    line = style.get("border", palette[""]["border"])
    if border:  # el elegido pisa el del tipo; «sin borde», nada
        css = [] if border == "sin-borde" else [f"border: 1px solid {line}"]
    else:
        css = {"carta": [f"border: 1px solid {line}"], "nota": [f"border-left: 4px solid {line}"],
               "cita": [f"border-top: 1px solid {line}", f"border-bottom: 1px solid {line}"],
               "": [f"border: 3px double {line}"]}.get(kind, [])
    ink = style.get("ink") or _contrast_ink(style.get("bg"))
    css += [f"color: {ink}"] * bool(ink) + [f"background-color: {style.get('bg')}"] * bool(style.get("bg"))
    css += {"carta": ["font-family: Georgia, serif", "font-style: italic"], "nota": ["font-size: small"],
            "cita": ["font-family: Georgia, serif", "font-style: italic", "font-size: large"]}.get(kind, [])
    side = editor.side_of(align) or ("center" if kind == "cita" else "")
    css += [f"text-align: {side}"] * bool(side)
    # todo en la celda: dentro de otra tabla, Qt no pinta el fondo de la tabla, y los bordes por lado solo en celdas
    return ('<table width="100%" cellspacing="0" cellpadding="8" style="border-collapse: collapse">'
            f'<tr><td style="{"; ".join(css)}">')


def _change_html(pieces, text, skip, tint, stacks=None, marked=frozenset()):
    """HTML de un lado de «Todos los cambios»: los trozos de word_diff (sin los de skip) con lo cambiado tintado; cada
    línea en su renglón y las filas de tabla en una tabla, celda a celda (antes salía «A | B <tabla>C | D»).
    stacks: etiquetas de cada letra (_char_stacks), para ver la negrita, el color…; marked: letras con otro formato,
    tintadas como lo cambiado."""
    if stacks is not None and len(stacks) != sum(len(t) for t, tag in pieces if tag != skip):
        stacks = None  # no casan: sin formato antes que en la letra equivocada
    runs, pos = [], 0  # [texto, (tag, etiquetas, ¿formato cambiado?)]; None: salto de línea o de celda
    for t, tag in pieces:
        if tag == skip:
            continue
        for ch in t:
            key = (tag, stacks[pos] if stacks else (), pos in marked)
            if ch in "\n\t":
                runs.append([ch, None])
            elif runs and runs[-1][1] == key:
                runs[-1][0] += ch
            else:
                runs.append([ch, key])
            pos += 1
    lines = [[""]]
    for bit, key in runs:
        if key is None:
            if bit == "\n":
                lines.append([""])
            else:
                lines[-1].append("")
            continue
        tag, stack, mark = key
        shown = [raw for raw in stack if editor._name(raw) in _SHOWN_TAGS]
        if any("background-color" in raw for raw in shown) and not any(INK.search(raw) for raw in shown):
            shown.append(f'<span style="color: {theme.HIGHLIGHT_INK}">')  # resaltado con letra oscura, como en la hoja
        bit = "".join(shown) + html.escape(bit) + "".join(f"</{editor._name(raw)}>" for raw in reversed(shown))
        if tag or mark:
            bit = f'<span style="background-color:{tint[tag or ("old" if skip == "new" else "new")]}">{bit}</span>'
        lines[-1][-1] += bit
    out, table, t_meta, box = [], False, {}, None
    for cells, line in zip(lines, text.split("\n")):
        kind = _cell_tag(line)
        prefix = convert.split_prefix(line)[0]
        framed = prefix if not kind and convert.FRAME_PREFIX.fullmatch(prefix) else None
        if box and framed != box:  # acaba el recuadro: otro tipo, o ya no va en uno
            out.append("</td></tr></table>")
            box = None
        opts = convert.table_options(convert.prefix_align(prefix))[1] if kind else []
        if table and kind == "th":  # una cabecera empieza otra tabla
            out.append("</table>")
            table = False
        if kind and not table:
            t_style = next((o for o in opts if o in convert.TABLE_STYLES), "")
            t_colors = convert.table_colors(opts)
            t_w = convert.table_width(opts)
            t_pos = convert.table_pos(opts)
            t_bstyle = {"borde-doble": "double", "borde-punteado": "dotted",
                        "borde-discontinuo": "dashed"}.get(convert.table_border_style(opts), "")
            styled = bool(t_style or t_colors or t_w < 100 or t_bstyle)
            t_meta = {"style": t_style, "colors": t_colors, "bstyle": t_bstyle, "styled": styled}
            if not styled:
                out.append('<table width="100%" cellspacing="0" cellpadding="3" border="1" '
                           'style="border-collapse: collapse; border-color: #888888">')
            else:
                game = t_style == "juego"
                bg = t_colors.get("fondo") or ("#000000" if game else "")
                fg = t_colors.get("texto") or ("#ffffff" if game else _contrast_ink(bg))
                bcol = t_colors.get("borde") or ("#00219b" if game else "#888888")
                bcss = f"border-style: {t_bstyle}; " if t_bstyle else ""
                align_attr = (' align="center"' if t_w < 100 and t_pos == "pos-centro"
                              else ' align="right"' if t_w < 100 and t_pos == "pos-derecha" else "")
                bg_attr = f' bgcolor="{bg}"' if bg else ""
                css = f"border-collapse: collapse; border-color: {bcol}; {bcss}" + (f"color: {fg}; " if fg else "")
                out.append(f'<table width="{t_w}%"{align_attr}{bg_attr} cellspacing="0" cellpadding="3" border="1" '
                           f'style="{css.strip()}">')
        elif table and not kind:
            out.append("</table>")
        table = bool(kind)
        if framed and not box:
            out.append(_frame_table(framed))
            box = framed
        if not kind:
            out.append(f"<div>{'&#9;'.join(cells)}</div>")
            continue
        spans = convert.cell_spans(opts, len(cells))
        bgs = convert.cell_bgs(opts, len(cells))
        aligns = convert.cell_aligns(opts, len(cells))
        row_cells = []
        for c, s, cbg, al in zip(cells, spans, bgs, aligns):
            span_attr = f" colspan='{s}'" if s > 1 else ""
            c_bg = cbg or ("#001248" if kind == "th" and t_meta.get("style") == "juego" and not t_meta.get("colors", {}).get("fondo") else "")
            bg_attr = f' bgcolor="{c_bg}"' if c_bg else ""
            c_css = []
            if al != "i":
                c_css.append(f"text-align: {convert.CELL_ALIGNS[al]}")
            if c_bg and not t_meta.get("colors", {}).get("texto") and (ink := _contrast_ink(c_bg)):
                c_css.append(f"color: {ink}")
            st_attr = f' style="{"; ".join(c_css)}"' if c_css else ""
            row_cells.append(f"<{kind}{span_attr}{bg_attr}{st_attr}>{c}</{kind}>")
        out.append("<tr>" + "".join(row_cells) + "</tr>")
    return "".join(out) + "</table>" * table + "</td></tr></table>" * bool(box)


def _paired(old, new, at):
    """Trozo cambiado con distinto n.º de párrafos: [(antes, ahora, línea)] con cada párrafo de antes frente al de
    ahora que más se le parece, en orden, y lo demás quitado o puesto aparte. Una tabla puesta junto a un párrafo
    cambiado salía dentro del cambio de ese párrafo."""
    def apart(gone, put, line):
        return [("\n".join(gone), "\n".join(put), line)] if gone or put else []
    out, j, gone = [], 0, []
    for line in old:
        scores = [difflib.SequenceMatcher(None, line, now, autojunk=False).ratio() for now in new[j:]]
        best = max(range(len(scores)), key=scores.__getitem__, default=None)
        if best is None or scores[best] < 0.5:
            gone.append(line)
            continue
        k = j + best
        out += apart(gone, new[j:k], at + j)
        out.append((line, new[k], at + k))
        gone, j = [], k + 1
    return out + apart(gone, new[j:], at + j)


def _duration(minutes):
    """«45 min», «1 h 05 min»."""
    minutes = round(minutes)
    return f"{minutes // 60} h {minutes % 60:02d} min" if minutes >= 60 else f"{minutes} min"


