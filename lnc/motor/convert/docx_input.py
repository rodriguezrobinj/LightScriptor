"""Lectura de archivos Word (.docx) en bloques editables, con soporte híbrido de tablas."""

import base64
import collections
import colorsys
import html
import io
import os
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from urllib.parse import quote

from PIL import Image

from lnc.util import registro

from .images import _jpeg
from .markup import (
    SCENE_BREAK,
    TABLE_BORDERS,
    WORD_BOOKMARK,
    _inline,
    _letters,
    _plain,
    align_options,
    frame_align,
    frame_style,
    rowspans_options,
    spans_options,
    table_align,
    table_options,
    valign_options,
    widths_option,
)
from .model import Block, Book, BookError, _series_volume
from .pdf_headings import CHAPTER_LABEL, HEADING_DECOR, KEYWORDS, LABEL_DECOR, printed_contents, repeated_subparts
from .sections import WORD_DRAWING, _credits, is_subpart
from .structure import FRONT_MATTER

from .docx_styles import (
    DocxZip,
    A,
    A_NS,
    BORDER_CSS_STYLE,
    BORDER_SIDES,
    CP_NS,
    DC_NS,
    DCTERMS_NS,
    DEFAULT_THEME,
    HEADING_ID,
    HEX6,
    HIGHLIGHT_COLORS,
    MC,
    NUM_LIST_STYLE,
    OLE2_MAGIC,
    OWN_ANCHOR,
    OWN_BREAK,
    OWN_FRAMES,
    OWN_ICON,
    OWN_ORNAMENT,
    OWN_TABLES,
    R,
    R_NS,
    REL_NS,
    THEME_ALIAS,
    V,
    V_NS,
    W,
    W14,
    W14_NS,
    W_NS,
    _StyleBook,
    _bool_prop,
    _decode_image,
    _drawing_name,
    _live_drawings,
    _free_boxes,
    _image_rids,
    _media_path,
    _one_line,
    _parse_border,
    _parse_borders_box,
    _parse_ppr,
    _parse_rpr,
    _parse_shd,
    _parse_text_glow,
    _parse_w14_color,
    _read_rels,
    _read_theme,
    _resolve_color,
    _tint_shade,
    _wattr,
    _wrap_run,
)

def _read_notes(z, path, elem_name, theme, styles, rels):
    """Lee word/footnotes.xml o word/endnotes.xml -> {id: xhtml_de_nota}."""
    notes = {}
    if path not in z.namelist():
        return notes
    try:
        root = ET.fromstring(z.read(path))
    except ET.ParseError:
        return notes
    # sus enlaces y sus iconos cuelgan de sus propias relaciones, con otra numeración que las del texto
    own = path.replace("word/", "word/_rels/") + ".rels"
    rels = _read_rels(z, own) if own in z.namelist() else rels
    for item in root.findall(W + elem_name):
        nid = _wattr(item, "id")
        ntype = _wattr(item, "type")
        if not nid or ntype in ("separator", "continuationSeparator", "continuationNotice"):
            continue
        try:
            if int(nid) <= 0:
                continue
        except ValueError:
            pass
        parts = []
        for p in item.findall(W + "p"):
            _, base_rpr, _ = styles.para_props(p.find(W + "pPr"))
            frag, _, _ = _extract_para_runs(p, base_rpr, styles, theme, rels, {}, {}, z)
            if frag.strip():
                parts.append(frag.strip())
        if parts:
            notes[nid] = " ".join(parts)
    return notes


def _extract_para_runs(p, base_rpr, styles, theme, rels, footnotes, endnotes, z, body_color="#000000"):
    """Extrae (html_del_párrafo, [bytes_de_imágenes], saltos_de_página) de un <w:p>, respetando control de cambios."""
    pieces, images, breaks = [], [], 0
    sizes = []

    def walk(node, link_href=""):
        nonlocal breaks
        for child in node:
            tag = child.tag
            if tag in (W + "del", W + "moveFrom", W + "commentRangeStart", W + "commentRangeEnd",
                       W + "bookmarkEnd", W + "proofErr", W + "pPr", W + "fldSimple"):
                if tag == W + "fldSimple":
                    walk(child, link_href)
                continue
            if tag == W + "bookmarkStart":
                href, ident = rels.get((W + "anchor", _wattr(child, "name")), ("", ""))
                if href.startswith("#") and ident == _wattr(child, "id"):
                    pieces.append(f'<span id="{href[1:]}"></span>')
                continue
            if tag in (W + "ins", W + "moveTo", W + "sdt", W + "sdtContent", W + "smartTag"):
                walk(child, link_href)
                continue
            if tag == W + "hyperlink":
                rid = child.get(R + "id", "")
                href = rels.get((W + "anchor", _wattr(child, "anchor")), ("", ""))[0]
                if rid and rid in rels:
                    target, mode = rels[rid]
                    if mode == "External" and target.lower().startswith(("http://", "https://", "mailto:")):
                        href = target
                saved = len(pieces)
                walk(child, href)
                if href and len(pieces) > saved:
                    joined = "".join(pieces[saved:])
                    pieces[saved:] = [f'<a href="{html.escape(href, quote=True)}">{joined}</a>']
                continue
            if tag != W + "r":
                continue
            props = styles.run_props(child.find(W + "rPr"), base_rpr)
            if "size" in props:
                sizes.append(props["size"])
            run_buf = []
            for part in child:
                pt = part.tag
                if pt == W + "ruby":
                    base, reading = (html.escape("".join(t.text or "" for t in part.findall(f"{W}{name}//{W}t")), quote=False)
                                     for name in ("rubyBase", "rt"))
                    run_buf.append(f"<ruby>{base}<rt>{reading}</rt></ruby>" if base and reading else base or reading)
                elif pt == W + "t":
                    if part.text:
                        run_buf.append(html.escape(part.text, quote=False))
                elif pt == W + "tab":
                    run_buf.append(" ")
                elif pt == W + "br":
                    if _wattr(part, "type") == "page":
                        breaks += 1
                    else:
                        run_buf.append("<br/>")
                elif pt == W + "cr":
                    run_buf.append("<br/>")
                elif pt == W + "lastRenderedPageBreak":
                    breaks += 1
                elif pt == W + "noBreakHyphen":
                    run_buf.append("&#8209;")
                elif pt == W + "softHyphen":
                    pass
                elif pt == W + "footnoteReference":
                    note = footnotes.get(_wattr(part, "id"), "")
                    if note:
                        if run_buf:
                            pieces.append(_wrap_run("".join(run_buf), props, body_color))
                            run_buf.clear()
                        pieces.append(f'<span class="nota">{note}</span>')
                elif pt == W + "endnoteReference":
                    note = endnotes.get(_wattr(part, "id"), "")
                    if note:
                        if run_buf:
                            pieces.append(_wrap_run("".join(run_buf), props, body_color))
                            run_buf.clear()
                        pieces.append(f'<span class="nota">{note}</span>')
                elif pt in (W + "drawing", W + "pict", W + "object", MC + "AlternateContent"):
                    part = next(iter(part), part) if pt.startswith(MC) else part
                    for rid in _image_rids(part):
                        if rid in rels:
                            mpath = _media_path(rels[rid][0])
                            if mpath in z.namelist():
                                data = z.read(mpath)
                                if data.startswith(b"\x89PNG") and _drawing_name(part) == OWN_ICON:
                                    code = base64.b64encode(data).decode("ascii")
                                    run_buf.append(f'<img class="icono" src="data:image/png;base64,{code}" alt=""/>')
                                elif img := _decode_image(data):
                                    images.append(img)
            if run_buf:
                pieces.append(_wrap_run("".join(run_buf), props, body_color))

    walk(p)
    # Limpiar espacios múltiples fuera de etiquetas, conservando el orden
    joined = "".join(pieces).strip()
    return joined, images, breaks


def _border_css(border):
    """dict de _parse_border -> valor CSS ('1px solid #000000' o '0')."""
    if not border or border["style"] == "none" or border["width"] <= 0:
        return "0"
    return f"{border['width']}px {border['style']} {border['color']}"


def _is_standard_border(border):
    """¿El borde encaja en el borde estándar de <tabla> (sin estilo especial ni color llamativo)?"""
    if border is None:
        return True
    if border["style"] == "none" or border["width"] <= 0:
        return True
    return border["style"] == "solid" and border["width"] <= 2 and border["color"] in ("#000000", "#888888", "#808080", "#666666", "#777777", "#999999", "#cccccc", "#d9d9d9", "#bfbfbf")


def _read_table(tbl, page, styles, *context):
    """[Block] de un <w:tbl>. Una tabla que exportó la app con uno de sus estilos vuelve a ser la <tabla> que era; si
    en Word se le dio otro aspecto, se lee como cualquiera."""
    style = tbl.find(f"{W}tblPr/{W}tblStyle")
    option = OWN_TABLES.get(styles.name(_wattr(style, "val")))
    if option is not None:
        blocks = _parse_table(tbl, page, styles, *context, plain=True)
        if blocks and not blocks[0].opening:
            for b in blocks if option else ():
                head, options = table_options(b.align)
                b.align = table_align(head, [option, *options])
            return blocks
    return _parse_table(tbl, page, styles, *context)


def _parse_table(tbl, page, styles, theme, rels, footnotes, endnotes, z, plain=False):
    """Convierte un <w:tbl> en [Block]: nativo <tabla> si es simple, o <table style=...> preservado si tiene diseño.
    plain: sin contar el aspecto que le da su estilo."""
    tbl_pr = tbl.find(W + "tblPr")
    tbl_style_id = _wattr(tbl_pr.find(W + "tblStyle"), "val") if tbl_pr is not None else ""
    st_borders, st_bg, st_conds = ({}, "", {}) if plain else styles.table_props(tbl_style_id)

    tbl_borders = dict(st_borders)
    if tbl_pr is not None:
        tbl_borders.update(_parse_borders_box(tbl_pr.find(W + "tblBorders"), theme))
    tbl_bg = (_parse_shd(tbl_pr.find(W + "shd"), theme) if tbl_pr is not None else "") or st_bg

    # Ancho y posición de la tabla
    width_pct = None
    if tbl_pr is not None and (tw := tbl_pr.find(W + "tblW")) is not None:
        wtype, wval = _wattr(tw, "type"), _wattr(tw, "w")
        try:
            n = int(wval)
            if wtype == "pct" and n > 0:
                width_pct = min(100, max(10, round(n / 50)))
            elif wtype == "dxa" and n > 0:
                # Ancho útil estándar de una página Word (6.5 in = 9360 dxa)
                width_pct = min(100, max(15, round(n * 100 / 9360)))
        except ValueError:
            pass
    tbl_jc = _wattr(tbl_pr.find(W + "jc"), "val", "").lower() if tbl_pr is not None else ""

    # Márgenes internos (padding) de celda por defecto
    pad_css = "0.25em 0.45em"
    if tbl_pr is not None and (cm := tbl_pr.find(W + "tblCellMar")) is not None:
        sides = []
        for side, default_px in (("top", 4), ("right", 6), ("bottom", 4), ("left", 6)):
            m = cm.find(W + side)
            if m is not None and _wattr(m, "type") == "dxa":
                try:
                    sides.append(f"{max(0, round(int(_wattr(m, 'w')) / 15))}px")
                    continue
                except ValueError:
                    pass
            sides.append(f"{default_px}px")
        pad_css = " ".join(sides)

    # Anchos de columna desde tblGrid
    grid_cols = []
    tbl_grid = tbl.find(W + "tblGrid")
    if tbl_grid is not None:
        for gc in tbl_grid.findall(W + "gridCol"):
            try:
                w = int(_wattr(gc, "w", "0"))
                if w > 0:
                    grid_cols.append(w)
            except ValueError:
                pass

    # Parsear filas y resolver gridSpan + vMerge (rowspan)
    raw_rows = tbl.findall(W + "tr")
    if not raw_rows:
        return []
    parsed_rows = []
    has_complex = False
    if tbl_bg or (width_pct is not None and width_pct < 95) or tbl_jc in ("center", "right"):
        has_complex = True
    if any(not _is_standard_border(b) for b in tbl_borders.values()):
        has_complex = True

    first_row_style = st_conds.get("firstRow", {})
    band_row_style = st_conds.get("band1Horz", {})
    if first_row_style.get("bg") or band_row_style.get("bg"):
        has_complex = True

    active_vmerge = {}  # col -> cell_dict (celda origen abierta verticalmente)
    explicit_head = False

    for r_idx, tr in enumerate(raw_rows):
        tr_pr = tr.find(W + "trPr")
        is_header = tr_pr is not None and _bool_prop(tr_pr.find(W + "tblHeader")) is True
        if r_idx == 0 and is_header:
            explicit_head = True
        row_cells = []
        col = 0
        for tc in tr.findall(W + "tc"):
            tc_pr = tc.find(W + "tcPr")
            span = 1
            if tc_pr is not None and (gs := tc_pr.find(W + "gridSpan")) is not None:
                try:
                    span = max(1, int(_wattr(gs, "val", "1")))
                except ValueError:
                    span = 1
            vmerge_el = tc_pr.find(W + "vMerge") if tc_pr is not None else None
            vmerge_val = _wattr(vmerge_el, "val", "") if vmerge_el is not None else None
            if vmerge_el is not None and vmerge_val != "restart":
                # Continuación de celda fusionada verticalmente
                origin = active_vmerge.get(col)
                if origin is not None:
                    origin["rowspan"] += 1
                col += span
                continue
            for c in range(col, col + span):
                active_vmerge.pop(c, None)

            # Color de fondo y bordes efectivos de la celda
            cell_bg = _parse_shd(tc_pr.find(W + "shd"), theme) if tc_pr is not None else ""
            if not cell_bg:
                if r_idx == 0 and (explicit_head or first_row_style.get("bg")):
                    cell_bg = first_row_style.get("bg", "")
                elif r_idx > 0 and r_idx % 2 == 1 and band_row_style.get("bg"):
                    cell_bg = band_row_style.get("bg", "")
                elif tbl_bg:
                    cell_bg = tbl_bg
            cell_borders = _parse_borders_box(tc_pr.find(W + "tcBorders"), theme) if tc_pr is not None else {}
            if cell_bg:
                has_complex = True
            if cell_borders and any(not _is_standard_border(b) for b in cell_borders.values()):
                has_complex = True
            if cell_borders:
                # Bordes específicos en una celda distinta al resto de la tabla
                has_complex = True

            # Alineación vertical
            valign_raw = _wattr(tc_pr.find(W + "vAlign"), "val", "").lower() if tc_pr is not None else ""
            valign = {"center": "middle", "bottom": "bottom", "top": "top"}.get(valign_raw, "top")

            # Contenido de la celda (párrafos e imágenes)
            paras, para_aligns, cell_has_shadow = [], [], False
            extra_rpr = first_row_style.get("rpr", {}) if r_idx == 0 else {}
            for p in tc.findall(W + "p"):
                ppr, base_rpr, _ = styles.para_props(p.find(W + "pPr"))
                merged_rpr = {**base_rpr, **extra_rpr}
                frag, imgs, _ = _extract_para_runs(p, merged_rpr, styles, theme, rels, footnotes, endnotes, z)
                if "text-shadow:" in frag:
                    cell_has_shadow = True
                if frag:
                    paras.append(frag)
                    para_aligns.append(ppr.get("align", "left"))
                if imgs:
                    has_complex = True  # imagen dentro de celda (simplificada como texto vacío si no cabe)
            if len(paras) > 1 or cell_has_shadow:
                has_complex = True
            if tc.find(W + "tbl") is not None:
                has_complex = True
            unique_aligns = set(para_aligns)
            cell_align = next(iter(unique_aligns)) if len(unique_aligns) == 1 else "left"

            cell = {
                "col": col, "colspan": span, "rowspan": 1,
                "paras": paras, "para_aligns": para_aligns, "align": cell_align, "valign": valign,
                "bg": cell_bg, "borders": cell_borders, "is_head": is_header,
                "has_shadow": cell_has_shadow,
            }
            row_cells.append(cell)
            if vmerge_el is not None and vmerge_val == "restart":
                for c in range(col, col + span):
                    active_vmerge[c] = cell
            col += span
        parsed_rows.append((is_header, row_cells))

    num_cols = max((c["col"] + c["colspan"] for _, cells in parsed_rows for c in cells), default=1)
    if len(grid_cols) == num_cols and sum(grid_cols) > 0:
        total = sum(grid_cols)
        col_pcts = [max(1, round(w * 100 / total)) for w in grid_cols]
        diff = 100 - sum(col_pcts)
        col_pcts[col_pcts.index(max(col_pcts))] += diff
    else:
        col_pcts = None

    # ¿Tabla simple -> formato nativo <tabla>?
    if not has_complex:
        hidden = []
        for side, opt in (("top", "sin-arriba"), ("bottom", "sin-abajo"), ("left", "sin-izquierda"),
                          ("right", "sin-derecha"), ("insideH", "sin-horizontales"), ("insideV", "sin-verticales")):
            b = tbl_borders.get(side)
            if b is not None and b["style"] == "none":
                hidden.append(opt)
        common = list(hidden)
        if col_pcts and len(set(col_pcts)) > 1:
            common.append(widths_option(col_pcts))
        align_letter = {"left": "i", "center": "c", "right": "d", "justify": "j"}
        valign_letter = {"top": "a", "middle": "m", "bottom": "b"}
        blocks = []
        for r_idx, (is_head, cells) in enumerate(parsed_rows):
            if not cells:
                continue
            codes = "".join(align_letter.get(c["align"], "i") for c in cells)
            vcodes = "".join(valign_letter.get(c["valign"], "a") for c in cells)
            spans = [c["colspan"] for c in cells]
            heights = [c["rowspan"] for c in cells]
            opts = (common + align_options(codes) + valign_options(vcodes)
                    + spans_options(spans) + rowspans_options(heights))
            body = " | ".join((c["paras"][0] if c["paras"] else "").replace("|", "&#124;") for c in cells)
            blocks.append(Block("p", page, body, align=table_align(r_idx == 0 and explicit_head, opts)))
        if blocks:
            return blocks

    # Tabla con diseño personalizado -> HTML/CSS preservado (<table style="...">)
    t_styles = ["border-collapse: collapse"]
    w_val = width_pct if width_pct is not None else 100
    t_styles.append(f"width: {w_val}%")
    if w_val < 100 and tbl_jc == "center":
        t_styles.append("margin: 0.8em auto")
    elif w_val < 100 and tbl_jc == "right":
        t_styles.append("margin: 0.8em 0 0.8em auto")
    else:
        t_styles.append("margin: 0.8em 0")
    if tbl_bg:
        t_styles.append(f"background-color: {tbl_bg}")
    # Si alguna celda tiene glow en el texto y la tabla tiene borde de color, añadir brillo sutil a la caja
    outer_colors = {b["color"] for s, b in tbl_borders.items() if s in BORDER_SIDES and b["style"] != "none"}
    any_glow = any(c["has_shadow"] for _, cells in parsed_rows for c in cells)
    if any_glow and len(outer_colors) == 1 and next(iter(outer_colors)) not in ("#000000", "#888888", "#808080"):
        t_styles.append(f"box-shadow: 0 0 10px 1px {next(iter(outer_colors))}")

    opening = f'<table class="lnc-word" style="{"; ".join(t_styles)}">'
    parts = []
    if col_pcts:
        parts.append("<colgroup>" + "".join(f'<col style="width: {w}%"/>' for w in col_pcts) + "</colgroup>")

    default_border = {"style": "solid", "width": 1, "color": "#888888"}
    total_rows = len(parsed_rows)
    head_rows = [r for r in parsed_rows[:1] if explicit_head and all(c["rowspan"] == 1 for c in r[1])]
    body_rows = parsed_rows[len(head_rows):]

    def render_row(r_idx, cells, tag):
        tds = []
        for c in cells:
            attrs = ""
            if c["colspan"] > 1:
                attrs += f' colspan="{c["colspan"]}"'
            if c["rowspan"] > 1:
                attrs += f' rowspan="{c["rowspan"]}"'
            c_styles = [f"padding: {pad_css}", f"vertical-align: {c['valign']}"]
            if c["align"] != "left":
                c_styles.append(f"text-align: {c['align']}")
            if c["bg"]:
                c_styles.append(f"background-color: {c['bg']}")
            # Resolver cada lado del borde: celda > tabla (borde exterior o interior) > por defecto
            side_map = {
                "top": "top" if r_idx == 0 else "insideH",
                "bottom": "bottom" if r_idx + c["rowspan"] >= total_rows else "insideH",
                "left": "left" if c["col"] == 0 else "insideV",
                "right": "right" if c["col"] + c["colspan"] >= num_cols else "insideV",
            }
            resolved = {}
            for side, tbl_key in side_map.items():
                b = c["borders"].get(side)
                if b is None:
                    b = tbl_borders.get(tbl_key)
                if b is None and not tbl_borders:
                    b = default_border
                resolved[side] = _border_css(b)
            if len(set(resolved.values())) == 1:
                c_styles.append(f"border: {resolved['top']}")
            else:
                for side in BORDER_SIDES:
                    c_styles.append(f"border-{side}: {resolved[side]}")
            if len(c["paras"]) <= 1:
                content = c["paras"][0] if c["paras"] else ""
            else:
                parts_p = []
                for p_html, pa in zip(c["paras"], c["para_aligns"]):
                    extra = f"; text-align: {pa}" if pa != c["align"] else ""
                    parts_p.append(f'<p style="margin: 0.15em 0; text-indent: 0{extra}">{p_html}</p>')
                content = "".join(parts_p)
            tds.append(f'<{tag}{attrs} style="{"; ".join(c_styles)}">{content}</{tag}>')
        return f"<tr>{''.join(tds)}</tr>"

    if head_rows:
        parts.append("<thead>" + render_row(0, head_rows[0][1], "th") + "</thead>")
    if body_rows:
        offset = len(head_rows)
        parts.append("<tbody>" + "".join(render_row(offset + i, cells, "td")
                                         for i, (_, cells) in enumerate(body_rows)) + "</tbody>")
    return [Block("p", page, "".join(parts), tag="table", opening=opening)]


def _para_frame_align(ppr, kind=None):
    """Si un párrafo de Word tiene bordes o sombreado propio (recuadro), devuelve su align <marco …>; si no, ''.
    kind: el tipo de recuadro de la app que dice su estilo; ppr trae entonces solo lo que ese párrafo cambia."""
    if kind is not None and not (ppr.get("borders") or ppr.get("bg")):
        return frame_align(ppr.get("align", "") if ppr.get("align") in ("center", "right") else "", kind)
    borders = ppr.get("borders") or {}
    bg = ppr.get("bg", "")
    visible = [b for s, b in borders.items() if s in BORDER_SIDES and b["style"] != "none"]
    if not visible and not bg:
        return ""
    # Un solo borde inferior en párrafo vacío es raya horizontal, no recuadro (se trata aparte)
    if kind is None and len(visible) == 1 and "bottom" in borders and not bg:
        return ""
    side = ppr.get("align", "")
    side = side if side in ("center", "right") else ""
    colors = []
    if bg:
        colors.append(f"fondo-{bg.lstrip('#')}")
    if visible and visible[0]["color"] not in ("#000000", "#777777", "#888888"):
        colors.append(f"borde-{visible[0]['color'].lstrip('#')}")
    border_opt = "simple" if visible else "sin-borde"
    return frame_align(side, kind or "", frame_style([border_opt, *colors]))


def _is_horizontal_rule(p, ppr, plain):
    """Párrafo vacío con borde inferior o línea de dibujo -> raya horizontal <hr/>."""
    if plain.strip():
        return False
    borders = ppr.get("borders") or {}
    bottom = borders.get("bottom")
    if bottom and bottom["style"] != "none" and not any(
            borders.get(s) and borders[s]["style"] != "none" for s in ("top", "left", "right")):
        return True
    return any(rect.find(f".//{W}txbxContent") is None for rect in p.iter(V + "rect"))


def _read_core_meta(z):
    """Metadatos básicos de docProps/core.xml."""
    meta = {}
    if "docProps/core.xml" not in z.namelist():
        return meta
    try:
        root = ET.fromstring(z.read("docProps/core.xml"))
    except ET.ParseError:
        return meta
    for key, tag in (("title", f"{DC_NS and f'{{{DC_NS}}}'}title"),
                     ("author", f"{DC_NS and f'{{{DC_NS}}}'}creator"),
                     ("description", f"{DC_NS and f'{{{DC_NS}}}'}description"),
                     ("category", f"{{{CP_NS}}}category"),
                     ("subjects", f"{DC_NS and f'{{{DC_NS}}}'}subject"),
                     ("date", f"{DCTERMS_NS and f'{{{DCTERMS_NS}}}'}created")):
        el = root.find(tag)
        if el is not None and el.text and el.text.strip():
            val = el.text.strip()
            if key == "date" and len(val) >= 10:
                val = val[:10]
            meta[key] = val
    return meta


def docx_cover(docx_path):
    """Extrae rápido la primera imagen (portada) de un .docx para la miniatura de recientes; b'' si no tiene."""
    try:
        with DocxZip(docx_path) as z:
            if "word/document.xml" not in z.namelist():
                return b""
            rels = _read_rels(z, "word/_rels/document.xml.rels")
            root = ET.fromstring(z.read("word/document.xml"))
            body = root.find(W + "body")
            if body is None:
                return b""
            for child in body:
                if child.tag != W + "p":
                    break
                rids = _image_rids(child)
                if rids:
                    mpath = _media_path(rels.get(rids[0], ("", ""))[0])
                    if mpath in z.namelist():
                        return _decode_image(z.read(mpath))
                if "".join(t.text or "" for t in child.findall(f".//{W}t")).strip():
                    break
    except Exception:
        return b""
    return b""


def _flatten_body(node):
    """Devuelve los párrafos y tablas de body en orden, desplegando controles de contenido <w:sdt>."""
    out = []
    for child in node:
        if child.tag in (W + "p", W + "tbl"):
            out.append(child)
        elif child.tag == W + "sdt":
            content = child.find(W + "sdtContent")
            if content is not None:
                out.extend(_flatten_body(content))
    return out


@registro.timed
def read_docx(docx_path, progress=None):
    """Lee un archivo Word (.docx) y devuelve un Book listo para editar y convertir a EPUB/PDF."""
    path = Path(docx_path)
    if path.suffix.lower() == ".doc":
        raise BookError("Los archivos .doc antiguos (Word 97-2003) no están soportados. "
                        "Ábrelo en Word o LibreOffice y guárdalo como .docx.")
    if not path.is_file():
        raise BookError(f"No se encontró el archivo Word: {path.name}")
    if path.stat().st_size == 0:
        raise BookError("No se pudo abrir el documento Word: el archivo está vacío.")
    with open(path, "rb") as f:
        head = f.read(8)
    if head.startswith(OLE2_MAGIC):
        raise BookError("El archivo es un documento Word antiguo (.doc) o está protegido con contraseña. "
                        "Guárdalo como .docx sin contraseña desde Word o LibreOffice.")
    try:
        z = DocxZip(path)
    except zipfile.BadZipFile as e:
        raise BookError("No se pudo abrir el documento Word: no es un .docx válido o está dañado.") from e

    with z:
        if "word/document.xml" not in z.namelist():
            raise BookError("No se pudo abrir el documento Word: le falta word/document.xml.")
        try:
            doc_root = ET.fromstring(z.read("word/document.xml"))
        except ET.ParseError as e:
            raise BookError("No se pudo leer el documento Word: su XML está dañado.") from e

        body = doc_root.find(W + "body")
        if body is None:
            raise BookError("El documento Word no tiene contenido.")
        _free_boxes(body)

        theme = _read_theme(z)
        styles = _StyleBook(z, theme)
        rels = _read_rels(z, "word/_rels/document.xml.rels")
        footnotes = _read_notes(z, "word/footnotes.xml", "footnote", theme, styles, rels)
        endnotes = _read_notes(z, "word/endnotes.xml", "endnote", theme, styles, rels)
        meta = _read_core_meta(z)
        for p in body.findall(W + "p"):  # los enlaces entre capítulos de la app van por el título
            for mark in p.findall(W + "bookmarkStart"):
                if (name := _wattr(mark, "name")).startswith(OWN_ANCHOR):
                    rels[W + "anchor", name] = ("lnc:cap:" + quote("".join(t.text or "" for t in p.iter(W + "t"))), "")
        used = {_wattr(link, "anchor") for link in body.iter(W + "hyperlink")} - {""}
        for mark in body.iter(W + "bookmarkStart"):
            name = _wattr(mark, "name")
            if name in used:
                # El nombre de Word es estable aunque se renumeren sus marcadores.
                href = "#" + WORD_BOOKMARK + name.encode("utf-8").hex()
                rels.setdefault((W + "anchor", name), (href, _wattr(mark, "id")))

        # Tamaño dominante del texto del cuerpo (para heurística de títulos cuando no usan estilos Heading)
        size_counts = collections.Counter()
        for p in body.findall(W + "p"):
            _, base_rpr, _ = styles.para_props(p.find(W + "pPr"))
            for r in p.findall(W + "r"):
                txt = "".join(t.text or "" for t in r.findall(W + "t"))
                if txt.strip():
                    rp = styles.run_props(r.find(W + "rPr"), base_rpr)
                    size_counts[round(rp.get("size", 11.0), 1)] += len(txt)
        body_size = size_counts.most_common(1)[0][0] if size_counts else 11.0

        elements = _flatten_body(body)
        total = max(1, len(elements))
        blocks, skipped, heading_levels = [], [], {}  # block_index -> nivel (1..6)
        has_explicit_headings = ours = styles.ours()
        page = 1
        after_break, initial = True, ""  # principio del documento; la letra capital que espera su párrafo

        for idx, el in enumerate(elements):
            if progress and (idx % 25 == 0 or idx == total - 1):
                progress(idx + 1, total)
            skipped += [(page, 0, WORD_DRAWING)] * _live_drawings(el)

            if el.tag == W + "tbl":
                tbl_blocks = _read_table(el, page, styles, theme, rels, footnotes, endnotes, z)
                blocks.extend(tbl_blocks)
                after_break = False
                continue

            if el.tag != W + "p":
                continue

            ppr_el = el.find(W + "pPr")
            ppr, base_rpr, level = styles.para_props(ppr_el)
            style_name = styles.name(ppr.get("pstyle", ""))
            if ours and style_name == "Adorno Título":
                continue
            own_frame = OWN_FRAMES.get(style_name)
            if own_frame is not None:  # la letra del recuadro la pone su tipo: aquí, solo lo que cambia el párrafo
                ppr, base_rpr = _parse_ppr(ppr_el, theme), styles.default_rpr
            elif ours and level:  # la de los títulos es la de la plantilla
                base_rpr = {key: value for key, value in base_rpr.items() if key not in ("bold", "italic", "underline", "color")}
            if ppr.get("page_break_before") and blocks:
                page += 1
                after_break = True

            frag, imgs, breaks = _extract_para_runs(el, base_rpr, styles, theme, rels, footnotes, endnotes, z)
            plain = html.unescape(re.sub(r"<[^>]+>", "", frag)).strip()
            if 0 < len(plain) < 4 and (box := el.find(f"{W}pPr/{W}framePr")) is not None and _wattr(box, "dropCap", "none") != "none":
                initial = html.escape(plain, quote=False)
                continue
            if frag and initial:
                frag, plain, initial = initial + frag, html.unescape(initial) + plain, ""

            if imgs and not plain and (mark := _drawing_name(el)) in (OWN_BREAK, OWN_ORNAMENT):
                if mark == OWN_BREAK:  # el adorno de los títulos es de la plantilla, no del libro
                    blocks.append(Block("break", page, image=imgs[0]))
                    after_break = False
                continue
            if _is_horizontal_rule(el, ppr, plain):
                blocks.append(Block("break", page, "", tag="hr"))
                after_break = False
            elif plain and SCENE_BREAK.fullmatch(plain) and not imgs:
                blocks.append(Block("break", page, html.escape(plain, quote=False)))
                after_break = False
            elif frag:
                # Heurística de título si el autor no usó estilos Heading de Word
                inferred = level
                if level is not None:
                    has_explicit_headings = True
                visual_subtitle = False
                if inferred is None and not ours and len(plain) <= 120 and not plain.endswith((".", ",", ";")):
                    runs = [styles.run_props(r.find(W + "rPr"), base_rpr) for r in el.findall(W + "r")
                            if any(t.text and t.text.strip() for t in r.findall(W + "t"))]
                    max_sz = max((r.get("size", body_size) for r in runs), default=body_size)
                    all_bold = bool(runs) and all(r.get("bold") for r in runs)
                    clean_plain = plain.strip(LABEL_DECOR + HEADING_DECOR).strip()
                    kw = bool(KEYWORDS.match(clean_plain))
                    if kw and (max_sz >= body_size * 1.15 or all_bold or ppr.get("align") == "center" or after_break):
                        inferred = 1
                    elif max_sz >= body_size * 1.35 and (all_bold or ppr.get("align") == "center" or after_break):
                        inferred = 1 if after_break or max_sz >= body_size * 1.5 else 2
                    # El apartado lleva aire propio en Maryoku 1 y Easygoing 1.
                    elif (heading_levels and runs and not imgs and abs(max_sz - body_size) < 0.5
                          and (all_bold or ppr.get("align") == "center")
                          and min(ppr.get("space_before", 0), ppr.get("space_after", 0)) >= body_size * 0.4
                          and not (styles.list_style(ppr) or _para_frame_align(ppr))
                          and plain[0].isupper() and not plain.endswith(("!", "?", "…", ":"))):
                        inferred = 2
                        visual_subtitle = True

                if inferred is not None:
                    frag = _one_line(frag, ours)
                    tag = f"h{min(6, max(1, inferred))}"
                    if not visual_subtitle:
                        heading_levels[len(blocks)] = inferred
                    blocks.append(Block("heading", page, frag, tag=tag))
                else:
                    lst = styles.list_style(ppr)
                    frame = "" if lst else _para_frame_align(ppr, own_frame)
                    if lst:
                        align = f"list-{lst}"
                    elif frame:
                        align = frame
                    elif ppr.get("align") in ("center", "right"):
                        align = ppr["align"]
                    else:
                        align = ""
                    opening = "<blockquote>" if style_name.lower() == "quote" and not align else ""
                    blocks.append(Block("p", page, frag, align=align, opening=opening))
                after_break = False

            for img_data in imgs:
                blocks.append(Block("image", page, image=img_data))
                after_break = False

            if breaks:
                page += breaks
                after_break = True
            if ppr_el is not None and ppr_el.find(W + "sectPr") is not None:
                page += 1
                after_break = True

        if not blocks:
            raise BookError("El documento Word no contiene texto ni imágenes.")

        # Portada: si el primer bloque antes del texto es una imagen, pasa a ser la portada del libro
        cover = b""
        if blocks and blocks[0].kind == "image" and blocks[0].image:
            cover = blocks[0].image
            blocks.pop(0)
            heading_levels = {k - 1: v for k, v in heading_levels.items() if k > 0}

        for k in printed_contents(blocks):
            heading_levels.pop(k, None)

        # Unir la etiqueta de capítulo separada de su nombre. Con estilos Heading, los dos del mismo nivel o la etiqueta
        # con dos puntos: «CAPÍTULO DOS:» en Título 1 y su nombre en Título 2
        j = 0
        while j + 1 < len(blocks):
            a, b = blocks[j], blocks[j + 1]
            if (a.kind == "heading" and b.kind == "heading" and a.page == b.page
                    and j in heading_levels and j + 1 in heading_levels
                    and (not has_explicit_headings or heading_levels[j] == heading_levels[j + 1]
                         or _plain(a).rstrip().endswith(":"))):
                label = _plain(a).strip(LABEL_DECOR + HEADING_DECOR).rstrip(":").strip()
                name = _plain(b).strip()
                if (label and name and CHAPTER_LABEL.fullmatch(label) and not is_subpart(label)
                        and not is_subpart(name) and not KEYWORDS.match(name.strip(LABEL_DECOR + HEADING_DECOR))):
                    anchors = "".join(re.findall(r'<span id="[^"]*"></span>', a.html))  # los enlaces van a ellas
                    a.html = f"{anchors}{html.escape(label, quote=False)}: {b.html}"
                    a.tag = "h1"
                    del blocks[j + 1]
                    heading_levels = {
                        (k - 1 if k > j + 1 else k): (1 if k == j and not has_explicit_headings else lvl)
                        for k, lvl in heading_levels.items()
                        if k != j + 1
                    }
                    continue
            j += 1

        # Capítulos candidatos: los de nivel 1 (o el nivel más alto presente si no hay h1)
        candidates = [k for k, lvl in sorted(heading_levels.items()) if lvl == 1]
        if not candidates and heading_levels:
            top = min(heading_levels.values())
            candidates = [k for k, lvl in sorted(heading_levels.items()) if lvl == top]
        label_of = lambda k: _plain(blocks[k]).strip(LABEL_DECOR + HEADING_DECOR).strip()
        first_kw = next((k for k in candidates if KEYWORDS.match(label_of(k))), None)
        # El título del libro repetido encima de las láminas (Nageki 1) no abre un capítulo cada vez
        times = collections.Counter(map(label_of, candidates))
        demoted = {k for k in candidates if first_kw is not None and times[label_of(k)] > 2
                   and label_of(k) == label_of(candidates[0]) and candidates[0] < first_kw}
        if any(b.kind == "p" and _letters(_plain(b)) > 200 for k in demoted for b in blocks[k + 1:k + 2]):
            demoted = set()  # con prosa debajo son capítulos de verdad con el mismo nombre
        # Sin estilos Heading: fuera los preliminares antes del primer capítulo y los apartados repetitivos
        # («Parte 1», «Parte 2»)
        if not has_explicit_headings:
            demoted |= {k for k in candidates if first_kw is not None and k < first_kw
                        and FRONT_MATTER.match(_plain(blocks[k]).strip())}
            demoted |= set(repeated_subparts((k, _plain(blocks[k])) for k in candidates if k not in demoted))
        for k in demoted:
            blocks[k].tag = "h2"
        candidates = [k for k in candidates if k not in demoted]

        # Metadatos desde core.xml, nombre de archivo y créditos preliminares
        meta_title = meta.get("title", "").strip()
        series, volume = _series_volume(path.stem, meta_title)
        if own := re.fullmatch(r"(.+), volumen (\S+)", meta.get("category", "")):  # como la escribe la app
            series, volume = own.groups()
        title = meta_title or path.stem
        front_end = candidates[0] if candidates else min(20, len(blocks))
        credits = _credits(blocks[:front_end])
        author = meta.get("author") or credits.get("author", "")

        return Book(
            title=title,
            author=author,
            cover=cover,
            blocks=blocks,
            candidates=candidates,
            skipped=skipped,
            series=series,
            volume=volume,
            translator=credits.get("translator", ""),
            illustrator=credits.get("illustrator", ""),
            proofreader=credits.get("proofreader", ""),
            editor=credits.get("editor", ""),
            description=meta.get("description", ""),
            subjects=meta.get("subjects", ""),
            date=meta.get("date", ""),
        )
