"""Conversión entre el texto del libro y el documento Qt."""

import base64
import bisect
import binascii
import contextlib
import difflib
import html
import re

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QPainter,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextFormat,
    QTextImageFormat,
    QTextLength,
)

from lnc.motor import convert

from . import formats
from .formats import (
    BOOK_LOOK,
    BREAK_TAG,
    CANON,
    CENTERED,
    FONT_SIZE,
    FRAMED,
    FRAME_BORDER,
    FRAME_GAP,
    FRAME_KIND,
    FRAME_PAD,
    HEADING,
    ICON,
    IMG_ALIGN,
    INHERITED,
    LEVEL,
    LINE_BREAK,
    LETTERS,
    LISTS,
    OBJECT,
    OPENING,
    ORIGINAL,
    RIGHTED,
    SCENE,
    SCENE_TITLE,
    SOURCE,
    SPACE,
    STACK,
    STACK_SEP,
    SUB,
    UNSEEN,
    VOID,
    VOID_CHAR,
    _attr,
    _look_plain,
    _plain_format,
    _serialize,
    _stack_of,
    _style,
    _wanted,
    css_number,
    link_format,
    look_format,
    NAMED_PARA,
    named_style_id,
    paragraph_look,
    parse_inline,
    visual,
)
from .objects import _insert_object, _insert_title
from .spelling import WORD


def is_heading_line(line):
    """¿Es un título? «# Nombre» o una línea con su etiqueta <h1>…<h6>."""
    m = convert.OPENING.match(line)
    return line.startswith("# ") or bool(m and m[1].lower() in convert.HEADING_TAGS)


def inherited_of(f):
    """INHERITED de un párrafo, o "" si no le toca: un recuadro, una lista, un separador o lo centrado con la cinta
    llevan su propia alineación y van sin sangría. Tampoco si el libro ya no lleva el CSS del original («Estilo de la
    aplicación», elegido con la hoja abierta)."""
    value = f.property(INHERITED)
    if not value or value == "|" or formats.CSS is None or f.objectIndex() != -1 or any(
            f.property(p) for p in (FRAMED, CENTERED, RIGHTED, SCENE)):
        return ""
    return value


def _look_of(f):
    """paragraph_look de un formato de párrafo con lo que hereda. Sin etiqueta propia (<p> o <h1> a secas), solo la
    alineación y la sangría: sus letras son las de siempre."""
    opening, inherited = f.property(OPENING) or "", inherited_of(f)
    if opening:
        return paragraph_look(opening, inherited)
    if not inherited:
        return _look_plain(f), {}
    bare = "<p>" if not f.property(HEADING) else "<h1>" if f.property(LEVEL) in (None, "Capítulo") else "<h2>"
    shape = paragraph_look(bare, inherited)[1]
    return _look_plain(f), {key: shape[key] for key in ("align", "indent")}


def block_look(block):
    """paragraph_look del párrafo de la hoja (su etiqueta de apertura, si la tiene); sus letras, como se pusieron."""
    f = block.blockFormat()
    para, shape = _look_of(f)
    painted = f.property(LETTERS) if f.property(OPENING) else None
    return (painted if isinstance(painted, dict) else para), shape


def char_format(italic=False, bold=False, href="", sup=False, sc=False):
    """Formato de carácter de un trozo de _runs."""
    f = link_format(href) if href else QTextCharFormat()
    f.setFontItalic(italic)
    f.setFontWeight(QFont.Weight.Bold if bold else QFont.Weight.Normal)
    f.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignSuperScript if sup
                           else QTextCharFormat.VerticalAlignment.AlignNormal)
    f.setFontCapitalization(QFont.Capitalization.SmallCaps if sc else QFont.Capitalization.MixedCase)
    return f


def _insert_marked(cursor, text, color="#888888", para=None):
    """Texto de una línea del editor como se ve en el libro (visual): cursiva, negrita, enlaces, furigana… y las
    etiquetas que no se ven guardadas en cada letra (STACK); los iconos (convert.ICON) como imagen de la altura de
    la letra, del color del texto como los separadores. para: aspecto del párrafo (paragraph_look)."""
    for kind, value, stack in parse_inline(text):
        f = look_format(visual(stack, para))
        if stack:
            f.setProperty(STACK, STACK_SEP.join(stack))
        if kind == "text":
            cursor.insertText(value, f)
            continue
        if kind == "br":
            f.setProperty(BREAK_TAG, value)
            cursor.insertText(LINE_BREAK, f)
            continue
        picture = _icon_image(value) if kind == "icon" else None
        if kind == "void" or picture is None:
            f.setProperty(VOID, value)
            cursor.insertText(VOID_CHAR, f)
            continue
        m = convert.ICON.fullmatch(value)
        marks = f
        tinted = QPainter(picture)
        tinted.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        tinted.fillRect(picture.rect(), QColor(color))
        tinted.end()
        name = f"icono:{hash(m[1])}"
        cursor.document().addResource(QTextDocument.ResourceType.ImageResource, QUrl(name), picture)
        f = QTextImageFormat()
        f.merge(marks)
        f.setName(name)
        height = QFontMetrics(cursor.document().defaultFont()).height() * 0.8
        f.setHeight(height)
        f.setWidth(picture.width() * height / max(picture.height(), 1))
        f.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignMiddle)
        f.setProperty(ICON, value)
        cursor.insertImage(f)


def _icon_image(tag):
    """Un icono inválido del libro conserva su etiqueta, aunque la hoja no pueda dibujarlo."""
    try:
        picture = QImage.fromData(base64.b64decode(convert.ICON.fullmatch(tag)[1], validate=True))
    except binascii.Error:
        return None
    return None if picture.isNull() else picture


def validate_line(line):
    """Comprueba lo que la hoja interpreta antes de reemplazar texto."""
    if convert.is_raw_table(line):
        return
    prefix, body = convert.split_prefix(line)
    items = parse_inline(body)
    stack_tags = {tag for _, _, stack in items for tag in stack}
    for tag in (prefix, *sorted(stack_tags)):
        style = _style(_attr(tag, "style"))
        for key, units in (("font-size", "(em|rem|%)"), ("text-indent", "(em|px|%)?")):
            value = style.get(key, "").lower().removesuffix("!important").strip()
            css_number(value, units, strict=True)
    for kind, value, _ in items:
        if kind == "icon" and _icon_image(value) is None:
            raise ValueError("El icono en línea no contiene una imagen válida.")


def _strip(line):
    """La línea sin su prefijo de section_text: "# ", "<center>", "<marco>" o "<derecha>"."""
    return convert.split_prefix(line)[1]


def align_format(f, how=None):
    """Párrafo centrado ("center"), a la derecha ("right") o a la izquierda (None): se excluyen entre sí."""
    for prop, name in ((CENTERED, "center"), (RIGHTED, "right")):
        if how == name:
            f.setProperty(prop, True)
        else:
            f.clearProperty(prop)
    default = (Qt.AlignmentFlag.AlignHCenter
               if f.property(FRAMED) and f.property(FRAME_KIND) == "cita" else Qt.AlignmentFlag.AlignLeft)
    f.setAlignment({"center": Qt.AlignmentFlag.AlignHCenter, "right": Qt.AlignmentFlag.AlignRight}.get(how, default))
    return f


def align_of(line):
    """Alineación de una línea de section_text, como Block.align: "", "center", "frame-right", "list-decimal"…"""
    return convert.prefix_align(convert.split_prefix(line)[0])


def side_of(align):
    """"center", "right" o None (izquierda) de una alineación, también dentro de un recuadro ("frame-center:carta")."""
    base = align.partition(":")[0]
    return next((side for side in ("center", "right") if base.endswith(side)), None)


def list_style(block):
    """Estilo (nombre de CSS) de la lista del párrafo, o None si no está en una."""
    group = block.textList()
    if group is None:
        return None
    style = group.format().style()
    return next((name for name, qt in LISTS.items() if qt == style), "disc")  # pegada de fuera, con otro estilo


def frame_format(f, first=False, last=False, sub=False, kind=None, border=None):
    """Formato de un párrafo en recuadro: cerca unos de otros y con sitio para el borde. Conserva su alineación.
    kind: tipo del recuadro (convert.BOX_KINDS, "" el de siempre); border: borde (convert.FRAME_BORDERS, "" el del tipo).
    None los deja como estaban."""
    f.setProperty(FRAMED, True)
    if kind is not None:
        f.setProperty(FRAME_KIND, kind)
    if border is not None:
        if border:
            f.setProperty(FRAME_BORDER, border)
        else:
            f.clearProperty(FRAME_BORDER)
    actual = f.property(FRAME_KIND) or ""
    if actual == "cita" and not f.property(RIGHTED):
        f.setAlignment(Qt.AlignmentFlag.AlignHCenter)
    elif not f.property(CENTERED) and not f.property(RIGHTED):
        f.setAlignment(Qt.AlignmentFlag.AlignLeft)
    f.setLeftMargin(FRAME_PAD + (SUB if sub else 0))
    f.setRightMargin(FRAME_PAD)
    f.setTopMargin(FRAME_PAD if first else FRAME_GAP)
    f.setBottomMargin(FRAME_PAD + SPACE if last else 0)
    return f


def unframe_format(f):
    """Saca el párrafo del recuadro: sus márgenes de párrafo normal."""
    f.clearProperty(FRAMED)
    f.clearProperty(FRAME_KIND)
    f.clearProperty(FRAME_BORDER)
    if not f.property(CENTERED) and not f.property(RIGHTED):
        f.setAlignment(Qt.AlignmentFlag.AlignLeft)
    f.setLeftMargin(0)
    f.setRightMargin(0)
    f.setTopMargin(0)
    f.setBottomMargin(SPACE)
    return f


def _frame_runs(lines):
    """{posición en lines: (primera de su recuadro, última, sangrada)} de las líneas con <marco>."""
    out, run = {}, []

    def key(align):
        return convert.box_kind(align), convert.box_border(align)

    for i, (_, line) in enumerate(lines + [(None, "")]):
        align = align_of(line)
        # seguidas y del mismo tipo y borde: un recuadro; otro tipo o borde empieza otro
        if align.startswith("frame") and (not run or key(align) == key(align_of(lines[run[0]][1]))):
            run.append(i)
            continue
        bulleted = any(_strip(lines[j][1]).lstrip()[:1] in convert.BULLETS for j in run)
        for j in run:
            out[j] = (j == run[0], j == run[-1],
                      bulleted and _strip(lines[j][1]).lstrip()[:1] not in convert.BULLETS)
        run = [i] if align.startswith("frame") else []
    return out


def insert_lines(cursor, lines, pictures, remember=False, raw=False, color="#888888", levels=None, objects=True):
    """Pone lines ([(bloque, línea de section_text)]) en el cursor. La primera línea de texto va dentro del
    párrafo del cursor (pegar una palabra no parte el párrafo); el resto, en párrafos nuevos. remember: carga
    del editor, cada párrafo recuerda su línea. raw: texto de fuera, sin leer marcas. levels: {bloque: tipo
    de su fila} de los títulos. objects=False: "[Ilustración N]" queda como texto (pegado de fuera)."""
    frames = {} if raw else _frame_runs(list(lines))
    before = None  # estilo de lista de la línea anterior: las seguidas del mismo estilo son una sola lista
    lines, done, fresh, last_table = list(lines), -1, False, None
    for i, (k, line) in enumerate(lines):
        if i <= done:  # fila de una tabla ya puesta
            continue
        if not raw and convert.is_raw_table(line):
            from . import raw_table, table_doc
            if table_doc.table_of(cursor.block()) is None:
                last_table = raw_table.build_raw_table(cursor, k, line, color, remember)
                before, fresh = None, True
                continue
        if not raw and convert.split_prefix(line)[0].startswith("<tabla"):
            from . import table_doc
            if table_doc.table_of(cursor.block()) is None:  # dentro de una celda va su texto, sin otra tabla
                done = i
                while done + 1 < len(lines):
                    next_align = align_of(lines[done + 1][1])
                    if not next_align.startswith("table") or convert.table_starts(next_align):
                        break
                    done += 1
                last_table = table_doc.build_table(cursor, lines[i:done + 1], color, remember)
                before, fresh = None, True  # el párrafo de detrás de la tabla, para la línea siguiente
                continue
        bare = line.strip()
        sep_match = None if raw else (convert.BREAK_PREFIX.match(bare) if bare.startswith("<separador") else None)
        sep_title = html.unescape(sep_match[1]).strip() if sep_match and sep_match[1] else ""
        sep_rest = bare[sep_match.end():].strip() if sep_match else bare
        img_align, img_tok, img_pic = ("", None, None) if raw or not objects or sep_match else convert.split_image_token(bare)
        token = None if raw or not objects else (img_tok or img_pic or convert.TOKEN.fullmatch(sep_rest)
                                                 or convert.PICTURE.fullmatch(sep_rest))
        opened = None if raw or token else convert.OPENING.match(line)  # <p class="no-indent">, <h3>: su etiqueta
        heading = not raw and not token and (line.startswith("# ") or bool(opened and opened[1].lower() in convert.HEADING_TAGS))
        para, shape = paragraph_look(opened[0]) if opened else ({"named_size": True} if heading else {}, {})
        align = "" if raw or token else align_of(line)
        centered, right = side_of(align) == "center", side_of(align) == "right"
        listed = align[5:] if align.startswith("list-") else None
        framed = i in frames
        explicit_scene = not raw and not token and bool(sep_match)
        scene = explicit_scene or (not raw and not token and not opened and not heading and not align and not framed
                                   and bool(bare) and bool(convert.SCENE_BREAK.fullmatch(bare)))
        ruler = not raw and bool(convert.RULE_LINE.fullmatch(bare))  # <hr>: se ve como una raya
        drawn = pictures.get(f"título {k}") if heading and k is not None else None
        special = bool(token or heading or scene or centered or framed or right or listed or opened or ruler)
        if (i and not fresh) or (special and cursor.block().length() > 1):
            cursor.insertBlock(QTextBlockFormat(), _plain_format())
        fresh = False
        if i or special or remember:
            f = QTextBlockFormat()
            f.setBottomMargin(SPACE)
            if opened and named_style_id(opened[0]):
                f.setProperty(NAMED_PARA, para)
            if k is not None:
                f.setProperty(SOURCE, k)
            if token:
                f.setAlignment({"left": Qt.AlignmentFlag.AlignLeft,
                                "right": Qt.AlignmentFlag.AlignRight}.get(img_align, Qt.AlignmentFlag.AlignHCenter))
                if img_align:
                    f.setProperty(IMG_ALIGN, img_align)
            elif scene or centered:
                f.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            if explicit_scene:
                f.setProperty(SCENE, True)
            if sep_title and (explicit_scene or (token and token.group(1) == "Separador")):
                f.setProperty(SCENE_TITLE, sep_title)
            if centered or right:
                align_format(f, "center" if centered else "right")
            if framed:
                frame_format(f, *frames[i], kind=convert.box_kind(align), border=convert.box_border(align))
            if ruler:  # la raya que Qt dibuja para el <hr> de HTML, a lo ancho de la hoja
                f.setProperty(QTextFormat.Property.BlockTrailingHorizontalRulerWidth,
                              QTextLength(QTextLength.Type.PercentageLength, 100))
            if heading:
                f.setProperty(HEADING, True)
                if drawn is not None:  # el dibujo del título va centrado, como en el libro
                    f.setAlignment(Qt.AlignmentFlag.AlignHCenter)
                f.setTopMargin(SPACE * 2)
                if levels and levels.get(k):
                    f.setProperty(LEVEL, levels[k])
            if opened:
                f.setProperty(OPENING, opened[0])
                f.setProperty(BOOK_LOOK, True)
                f.setProperty(LETTERS, para)
                shape_format(f, shape)
            cursor.setBlockFormat(f)
            if framed:
                from . import table_doc
                if last_table is not None:
                    table_doc.sync_table_margins(last_table)
                cur_b = cursor.block()
                for nb in (cur_b.previous(), cur_b.next()):
                    if nb.isValid() and (tbl := table_doc.table_of(nb)) is not None and tbl != last_table:
                        table_doc.sync_table_margins(tbl)
        last_table = None
        if listed:
            group = cursor.block().previous().textList() if listed == before else None
            if group is not None:
                group.add(cursor.block())
            else:
                cursor.createList(LISTS[listed])
        before = listed
        if token:
            n = token.group(2)
            _insert_object(cursor, token.group(1), int(n) if n.isdigit() else n, pictures, color,
                           justify=(img_align == "justify"))
        elif drawn is not None:  # título dibujado (Witch 1): se ve el dibujo y vuelve a section_text como su texto
            _insert_title(cursor, drawn, _strip(line), k)
        elif ruler:  # raya <hr/>: solo se ve la línea de Qt, sin enseñar la etiqueta HTML en la hoja
            vf = _plain_format()
            vf.setProperty(VOID, bare)
            cursor.insertText(VOID_CHAR, vf)
        elif raw:
            cursor.insertText(line, _plain_format())
        else:
            _insert_marked(cursor, line if raw else (" | ".join(convert.table_cells(_strip(line)))
                                                     if convert.split_prefix(line)[0].startswith("<tabla")
                                                     else _strip(line)), color, para)
        if remember:
            f = cursor.blockFormat()
            f.setProperty(ORIGINAL, line)
            f.setProperty(CANON, _canonical(line))
            cursor.setBlockFormat(f)


def load(document, lines, pictures, color="#888888", levels=None, indent_rule=("0", False), inherited=None,
         headings=True, unseen=()):
    """Llena la hoja con las líneas de section_text de cada bloque ([(k, línea)]); pictures: {N: QImage o
    texto del separador}; levels: {k: tipo de fila} de los títulos; indent_rule: (base, flat_after) de
    first_line_indent; inherited, headings: los de flow_changes; unseen: bloques UNSEEN. Deshacer empieza vacío."""
    document.clear()
    cursor = QTextCursor(document)
    cursor.beginEditBlock()  # un solo aviso de cambio: Qt rehacía la maquetación en cada párrafo (−30 % al abrir)
    insert_lines(cursor, lines, pictures, remember=True, color=color, levels=levels)
    cursor.endEditBlock()
    cursor.beginEditBlock()  # ya cerrada la carga: dentro, las celdas aún no se veían en su tabla y sangraban
    set_flow(cursor, flow_changes(document, *indent_rule, inherited, headings))
    block = document.firstBlock()
    while unseen and block.isValid():
        f = block.blockFormat()
        if f.property(HEADING) and source_of(block) in unseen:
            f.setProperty(UNSEEN, True)
            set_flow(cursor, [(block, f)])
        block = block.next()
    cursor.endEditBlock()
    document.clearUndoRedoStacks()


def _qt_align(shape):
    return {"center": Qt.AlignmentFlag.AlignHCenter, "right": Qt.AlignmentFlag.AlignRight,
            "justify": Qt.AlignmentFlag.AlignJustify}.get(shape.get("align"), Qt.AlignmentFlag.AlignLeft)


def shape_format(f, shape):
    """Formato de párrafo de un aspecto de paragraph_look: alineación, sangría de primera línea y cita."""
    f.setAlignment(_qt_align(shape))
    scale = shape.get("size", 1.0)
    indent = indent_px(shape.get("indent", ""), scale)
    f.setTextIndent(indent)
    # con sangría francesa (text-indent negativo) la primera línea empieza a la izquierda del margen: sin él, se cortaba
    f.setLeftMargin(max(36 if shape.get("quote") else 0, min(120, indent_px(shape.get("left", ""), scale)), -indent))
    f.setRightMargin(36 if shape.get("quote") else 0)
    if not f.property(FRAMED):  # el recuadro lleva sus propios márgenes
        f.setTopMargin(_css_px(shape.get("above"), scale) or (SPACE * 2 if f.property(HEADING) else 0))
        f.setBottomMargin(SPACE + _css_px(shape.get("below"), scale))
    return f


def indent_px(value, scale=1.0):
    """Píxeles de la hoja de un text-indent de CSS (1.5em, 12px, 0)."""
    value = value or ""
    indent, unit = css_number(value.lstrip("-"), "(em|px|%)?")
    return indent * {"em": FONT_SIZE * 1.33 * scale, "%": 4.2}.get(unit, 1) * (-1 if value.startswith("-") else 1)


def breaks_indent(block):
    """¿El párrafo siguiente empieza sin sangría? Tras un título, un separador o una ilustración (h1 + p, p.brk + p,
    div.img + p en epub_render.BASE_CSS)."""
    return bool(block.blockFormat().property(HEADING) or objects_of(block) or is_scene_block(block))


def _own_indent(f, base):
    """(text-indent del propio párrafo, el de un párrafo normal en su sitio) con lo que hereda del EPUB."""
    if not f.property(OPENING) and not inherited_of(f):
        return "", base
    own = _look_of(f)[1].get("indent", "")
    return (own, base) if f.property(OPENING) or f.property(HEADING) else ("", own or base)


def first_line_indent(block, base="0", flat_after=False, after_break=None, explicit=None):
    """text-indent con que el párrafo sale en el EPUB: el suyo (explicit; None lo lee de su etiqueta) si lo dice; si
    no, el de un párrafo normal en el CSS del libro (base, convert.paragraph_indent: «0» salvo «Sangría en todos»).
    Títulos, centrados, recuadros, listas, tablas y separadores, sin sangría; con flat_after (h1 + p en el CSS), el
    primero tras un título, separador o ilustración (after_break; None mira hacia atrás) tampoco."""
    from .table_doc import table_of
    f = block.blockFormat()
    if explicit is None:
        explicit, base = _own_indent(f, base)
    if explicit:
        return explicit
    if ((block.text().strip() and not _is_text(block)) or f.property(HEADING) or f.property(CENTERED)
            or f.property(RIGHTED) or f.property(FRAMED) or f.objectIndex() != -1 or table_of(block) is not None):
        return "0"
    if flat_after:
        if after_break is None:
            before = block.previous()
            while before.isValid() and not before.text().strip():
                before = before.previous()
            after_break = before.isValid() and breaks_indent(before)
        if after_break:
            return "0"
    return base


def flow_changes(document, base="0", flat_after=False, inherited=None, headings=True):
    """[(párrafo, formato)] de los párrafos cuya sangría en la hoja no es la de first_line_indent, o que no se alinean
    como heredan del EPUB: la hoja los dibuja como saldrán en él, también la sangría que pone el estilo del libro.
    inherited: {bloque: INHERITED} al cargar; un párrafo nuevo toma lo del anterior, que es donde se escribirá.
    headings: también los títulos sin etiqueta propia (con aspecto de títulos los alinea Sheet.refresh_headings)."""
    from .table_doc import table_of
    changes, after_break, block, last = [], False, document.firstBlock(), None
    # Sin sangría en el libro solo cuenta la que diga la etiqueta del párrafo. Se recorre la hoja en cada paso de
    # deshacer: mirar de cada párrafo si es título, separador o tabla tardaba 0,15 s en un capítulo de 800
    plain = indent_px(base) == 0
    while block.isValid():
        f, changed = block.blockFormat(), False
        known = f.property(INHERITED)
        if not known and (last or inherited) and table_of(block) is None:
            known = (inherited or {}).get(source_of(block), last)
            if known:
                f.setProperty(INHERITED, known)
                changed = True
        last = known or last
        indent, normal = _own_indent(f, base)
        if not (indent or (plain if normal == base else indent_px(normal) == 0)):
            indent = first_line_indent(block, normal, flat_after, after_break, indent)
        px = indent_px(indent, (f.property(NAMED_PARA) or {}).get("size", 1.0))
        if f.textIndent() != px:
            f.setTextIndent(px)
            f.setLeftMargin(max(f.leftMargin(), -px))
            changed = True
        if (known and inherited_of(f).partition("|")[0] and not objects_of(block)
                and (headings or f.property(BOOK_LOOK) if f.property(HEADING) else _is_text(block))):
            align = _qt_align(_look_of(f)[1])
            if f.alignment() != align:
                f.setAlignment(align)
                changed = True
        if changed:
            changes.append((block, f))
        if flat_after and not plain and block.text().strip():
            after_break = breaks_indent(block)
        block = block.next()
    return changes


def set_flow(cursor, changes):
    """Pone los formatos de flow_changes, dentro del paso de deshacer que tenga abierto cursor."""
    for block, f in changes:
        cursor.setPosition(block.position())
        cursor.setBlockFormat(f)


def _css_px(value, scale=1.0):
    """Píxeles de la hoja de un margen de CSS (1.5em, 12px); lo demás (%, auto), 0. Con tope: un 10em no deja la
    hoja vacía."""
    number, unit = css_number((value or "").strip(), "(em|rem|px)?")
    return min(120, round(number * (1 if unit == "px" else FONT_SIZE * 1.33 * (scale if unit == "em" else 1))))


def _canonical(line):
    """Lo que _lines daría de la línea recién cargada, sin recorrer el documento (cargar el libro entero)."""
    bare = line.strip()
    if convert.object_match(bare) or convert.RULE_LINE.fullmatch(bare):
        return bare
    if convert.is_raw_table(line):
        return line.replace("\r", " ").replace("\n", " ")
    head, body = convert.split_prefix(line)
    if head.startswith("<tabla"):
        from .table_doc import canonical_row
        return canonical_row(line)
    text = _serialize(parse_inline(body))
    if not head.startswith(("<pre>", "<pre ")):
        text = text.strip()
    text = convert.HASH + text[1:] if not head and text.startswith("# ") else text  # como _lines
    return head + text if text else ""


def _lines(block):
    """Líneas de section_text de un párrafo de la hoja: su texto con sus etiquetas (las que tenía y las que pide
    lo puesto con la cinta), y cada objeto en su línea. En una tabla, la fila entera o nada (table_doc)."""
    from . import table_doc
    if table_doc.table_of(block) is not None:
        return table_doc.row_lines(block)
    return _plain_lines(block)


def _plain_lines(block, bare=False):
    """Como _lines, para un párrafo que no está en una tabla. bare: solo el texto con sus etiquetas, sin prefijo
    (el de una celda); "celda": además sin la negrita que pone un <th>."""
    f = block.blockFormat()
    heading = bool(f.property(HEADING))
    scene = False if bare else bool(f.property(SCENE))
    scene_title = "" if bare else (f.property(SCENE_TITLE) or "")
    img_align = "" if bare else (f.property(IMG_ALIGN) or "")
    side = "center" if f.property(CENTERED) else "right" if f.property(RIGHTED) else ""
    kind, border = f.property(FRAME_KIND) or "", f.property(FRAME_BORDER) or ""
    align = (convert.frame_align(side, kind, border) if f.property(FRAMED)
             else f"list-{list_style(block)}" if block.textList() else side)
    opening = None if bare else f.property(OPENING)
    prefix = ("" if bare else convert.break_prefix(scene_title) if scene_title and not opening and not heading
              else convert.BREAK if scene else opening if opening else "# " if heading
              else convert.align_prefix(align))
    para = block_look(block)[0] if opening or bare == "celda" else {}
    out, seq = [], []

    def flush():
        text = _serialize(seq)
        if not prefix.startswith(("<pre>", "<pre ")):
            text = text.strip()
        seq.clear()
        if text:  # un párrafo que empieza por «# » escrito no es un título
            out.append(prefix + (convert.HASH + text[1:] if not prefix and not bare and text.startswith("# ")
                                 else text))

    it = block.begin()
    while not it.atEnd():
        fragment = it.fragment()
        f = fragment.charFormat()
        it += 1
        name = f.property(OBJECT) if f.isImageFormat() else None
        if name:
            flush()
            if name.startswith("Separador ") and scene_title:
                out.append(f"{convert.break_prefix(scene_title)}[{name}]")
            else:
                prefix_img = convert.IMAGE_ALIGNS.get(img_align, "") if name.startswith(("Ilustración ", "Imagen ")) else ""
                out.append(f"{prefix_img}[{name}]")
            continue
        tags = _wanted(f, _stack_of(f), para)
        icon = f.property(ICON) if f.isImageFormat() else None
        if icon:
            seq.append(("icon", icon, tags))
            continue
        if f.isImageFormat():
            continue
        text = fragment.text()
        void = f.property(VOID)
        markers = LINE_BREAK + (VOID_CHAR if void else "")
        pieces = re.split(f"([{markers}])", text) if void or LINE_BREAK in text else (text,)
        for piece in pieces:
            if piece == LINE_BREAK:
                seq.append(("br", f.property(BREAK_TAG) or "<br/>", tags))
            elif void and piece == VOID_CHAR:
                seq.append(("void", void, tags))
            elif piece:
                seq.append(("text", piece, tags))
    flush()
    return out


def block_lines(block):
    """Como _lines, pero un párrafo que vuelve a estar como al cargar da su línea original (mismo texto
    para edit_section: conserva su página y su recuadro)."""
    lines = _lines(block)
    f = block.blockFormat()
    original = original_of(block)
    if original is not None:
        canon = f.property(CANON) or ""
        if "\n\n".join(lines) == canon:
            return [original]
        # Las filas tapadas comparten párrafo con la anterior, que sí tiene una línea original propia.
        if len(lines) > 1 and lines[0] == canon and convert.TABLE_PREFIX.match(original):
            return [original, *lines[1:]]
    return lines


def dump(document):
    """El texto de la hoja en el formato de section_text."""
    out, block = [], document.firstBlock()
    while block.isValid():
        out += [line for line in block_lines(block) if line.strip()]
        block = block.next()
    return "\n\n".join(out)


def dump_levels(document, known=None):
    """Las líneas de dump con el tipo de cada título ("Capítulo", "Subtítulo"…; None en lo demás). known: las líneas
    de cada párrafo, si ya se tienen (Sheet.all_lines)."""
    out, block, n = [], document.firstBlock(), 0
    while block.isValid():
        f = block.blockFormat()
        level = (f.property(LEVEL) or "Capítulo") if f.property(HEADING) else None
        lines = known[n] if known is not None else [line for line in block_lines(block) if line.strip()]
        out += [(line, level if is_heading_line(line) else None) for line in lines]
        block, n = block.next(), n + 1
    return out


def objects_of(block):
    """Marcas de los objetos del párrafo ("Ilustración 3")."""
    if "￼" not in block.text():  # cada objeto es un U+FFFC: sin él, nada que recorrer (1 s en un capítulo largo)
        return []
    found, it = [], block.begin()
    while not it.atEnd():
        f = it.fragment().charFormat()
        if f.isImageFormat() and f.property(OBJECT):
            found.append(f.property(OBJECT))
        it += 1
    return found


def original_of(block):
    """Línea con que se cargó el párrafo, o None si es nuevo. PySide da [] por una propiedad "" (párrafo vacío)."""
    value = block.blockFormat().property(ORIGINAL)
    return "" if value == [] else value


def compared(block, firsts=None):
    """Línea con que «Mostrar cambios» compara el párrafo: la del principio si se aceptaron cambios otras veces
    (firsts: {línea: la del principio, None si el párrafo es nuevo desde entonces}), si no la cargada."""
    original = original_of(block)
    was = convert.object_match(original) if original is not None else None
    if was and (was[1] == "Separador") not in [name.startswith("Separador ") for name in objects_of(block)]:
        return None  # era una ilustración o un separador y ya no la tiene: lo puesto en su sitio es nuevo
    return firsts.get(original, original) if firsts and original is not None else original


def _same(line):
    """Línea comparable: sin el número de las marcas («[Separador 7]»), que cambia con otros capítulos."""
    return convert.TOKEN.sub(r"[\1]", line.strip())


def removed_text(line):
    """Cómo se enseña tachado lo quitado entero: el texto, o «[Ilustración]» y «[Separador]» sin su número."""
    if m := convert.object_match(line):
        return "[Separador]" if m[1] == "Separador" else "[Ilustración]"
    return plain_line(line)


def deleted_paragraphs(doc, baseline, firsts=None):
    """{n.º de párrafo: ([quitados delante], [quitados detrás], [unidos a él])} frente a baseline: los párrafos,
    ilustraciones y separadores quitados enteros, que «Mostrar cambios» no marcaba (no queda texto en que
    marcarlos). Van en el párrafo de texto que seguía (o tras el último). Uno unido al de antes (Retroceso al
    principio o Supr al final) no se quitó: su texto sigue al final de ese, y se marca solo la unión. Se alinea en
    orden: todos los separadores son «[Separador]», y uno quitado no se veía si quedaba otro."""
    blocks, keys, markable = [], [], []
    block = doc.firstBlock()
    while block.isValid():
        line = compared(block, firsts)
        parts = [x for x in _lines(block) if x.strip()] if objects_of(block) else []
        if len(parts) > 1:  # objeto y texto en un párrafo (pegados): cada línea con la suya, como los guarda dump
            for part in parts[:-1]:
                keys.append(_same(part))
                blocks.append(block)
            line = parts[-1]
        # uno nuevo no casa con nada; uno vaciado tampoco (recuerda su original, pero no se guarda: está quitado)
        empty = not block.text().strip() and bool(line and line.strip())
        keys.append(_same(line) if line is not None and not empty else ("nuevo", len(blocks)))
        if block.text().strip():  # también una ilustración: lo quitado justo antes va con ella, no con el texto de tras ella
            markable.append(block.blockNumber())
        blocks.append(block)
        block = block.next()
    out = {}

    def put(n, slot, lines):
        out.setdefault(n, ([], [], []))[slot].extend(lines)
    before_keys = [_same(line) for line in baseline]
    first, end_before, end_after = 0, len(before_keys), len(keys)
    while first < min(end_before, end_after) and before_keys[first] == keys[first]:
        first += 1
    while end_before > first and end_after > first and before_keys[end_before - 1] == keys[end_after - 1]:
        end_before -= 1
        end_after -= 1
    ops = difflib.SequenceMatcher(None, before_keys[first:end_before], keys[first:end_after],
                                  autojunk=False).get_opcodes()
    for op, i1, i2, j1, j2 in ops:
        i1, i2, j1 = i1 + first, i2 + first, j1 + first
        pending = [line for line in baseline[i1:i2] if line.strip()] if op in ("delete", "replace") else []
        before = blocks[j1 - 1] if j1 else None
        if before is not None and pending and before.blockNumber() in markable:
            rest, joined = before.text().rstrip(), []
            while pending and not convert.TOKEN.fullmatch(pending[-1].strip()):
                text = plain_line(pending[-1]).strip()
                if not text or not rest.endswith(text) or len(rest) == len(text):
                    break
                joined.insert(0, pending.pop())
                rest = rest[:-len(text)].rstrip()
            if joined:
                put(before.blockNumber(), 2, joined)
        if pending and markable:
            n = bisect.bisect_left(markable, blocks[j1].blockNumber()) if j1 < len(blocks) else len(markable)
            if n < len(markable):
                put(markable[n], 0, pending)
            else:
                put(markable[-1], 1, pending)
        elif pending and blocks:  # el capítulo entero quitado: debajo del párrafo vacío que queda
            put(blocks[0].blockNumber(), 1, pending)
    return out


def source_of(block):
    """Bloque del libro del que viene el párrafo: el de su objeto, o el que recuerda su formato."""
    objects = [name for name in objects_of(block) if name.split()[1].isdigit()]  # una imagen nueva no es del libro
    if objects:
        return int(objects[0].split()[1])
    value = block.blockFormat().property(SOURCE)
    return int(value) if value is not None else None


def is_scene_block(block):
    """¿Es un separador de escena escrito (explícito con <separador> o solo símbolos sin etiqueta <p>)?"""
    f = block.blockFormat()
    if f.property(SCENE):
        return True
    if (f.property(OPENING) or f.property(HEADING) or f.property(FRAMED) or f.property(CENTERED)
            or f.property(RIGHTED) or block.textList() or objects_of(block)):
        return False
    bare = block.text().strip()
    return bool(bare) and bool(convert.SCENE_BREAK.fullmatch(bare))


def is_separator_block(block):
    """¿Es un separador de escena (escrito o marca [Separador …])?"""
    return is_scene_block(block) or any(name.startswith("Separador ") for name in objects_of(block))


def hidden_title(block):
    """("oculto" | "dibujado", nombre) del título que el EPUB no enseña como texto: oculto (en el índice, no en la
    página) o dibujado (se ve su imagen); None en un título normal o un párrafo."""
    f = block.blockFormat()
    if not f.property(HEADING):
        return None
    # igual que write_epub: con otro estilo ya se ve; el que solo está en el índice del original, nunca
    if f.property(UNSEEN) or f.property(OPENING) == convert.HIDDEN_TITLE:
        return "oculto", block.text()
    it = block.begin()
    while not it.atEnd():
        image = it.fragment().charFormat()
        if image.isImageFormat() and image.toImageFormat().name().startswith("titulo:"):  # _insert_title
            return "dibujado", image.toolTip()
        it += 1
    return None


def _is_text(block):
    """Párrafo de texto normal (ni título, ni objeto, ni separador escrito, ni vacío)."""
    bare = block.text().strip()
    return (bool(bare) and not block.blockFormat().property(HEADING) and not objects_of(block)
            and not is_scene_block(block))


def _matches(text, words):
    """Las palabras de text que están en words (en minúscula), sin distinguir mayúsculas: «Fin» si está «fin»."""
    return (m for m in WORD.finditer(text) if m[0].lower() in words) if words else iter(())


def format_spans(before, after):
    """[(inicio, largo)] de las letras de after con otro formato (cursiva, negrita, enlace…) que en before, si las dos
    líneas dicen lo mismo. Sin esto, poner una palabra en cursiva solo encendía la barra del margen."""
    def stacks(line):
        out = []
        for kind, value, stack in parse_inline(_strip(line)):
            out += [stack] * (len(value) if kind == "text" else 1)
        return out
    a, b = stacks(before), stacks(after)
    if len(a) != len(b):
        return []
    spans, start = [], None
    for i, (x, y) in enumerate(zip(a + [None], b + [None])):
        if x != y and start is None:
            start = i
        elif x == y and start is not None:
            spans.append((start, i - start))
            start = None
    return spans


def trail_key(block):
    """Clave del párrafo en Sheet.trail: su bloque del libro, que sigue aunque set_text (hoja web, código) rehaga el
    párrafo; uno nuevo (Intro, pegado) no tiene: su QTextBlock."""
    k, before = source_of(block), block.previous()
    return k if k is not None and not (before.isValid() and source_of(before) == k) else ("nuevo", block.fragmentIndex())


def plain_line(line):
    """Texto de una línea de section_text como se ve en la hoja: sin su prefijo ni sus marcas de formato."""
    # el icono es un objeto: un carácter; una etiqueta vacía, el invisible que la lleva
    shown = {"text": None, "br": LINE_BREAK, "void": VOID_CHAR, "icon": "￼"}
    return "".join(shown[kind] or value for kind, value, _ in parse_inline(_strip(line)))


class DocumentMixin:
    """Mantiene las líneas, los orígenes y las tablas del documento."""

    def dumped(self, document=None):
        """Como dump, con las líneas recordadas por all_lines: aceptar volcaba cada capítulo visitado cuatro veces
        (1,6 s con uno de 900 párrafos)."""
        return "\n\n".join(line for lines in self.all_lines(document) for line in lines)

    def forget(self, document, pos, added):
        """Los párrafos tocados (texto, formato o deshacer) se vuelven a comparar en changed_blocks. Lo que repinta el
        aspecto (subrayar la ortografía) avisa igual y no toca nada: se recuerda."""
        if getattr(self.look, "painting", False) and self.look.document() is document:
            return
        known, block, last = self.known[document], document.findBlock(pos), document.findBlock(pos + added)
        lines = self.lines_known.setdefault(document, {})
        from .table_doc import table_blocks, table_of
        while block.isValid():
            known.pop(block.fragmentIndex(), None)
            lines.pop(block.fragmentIndex(), None)
            table = table_of(block)
            if table is not None:  # la línea de una fila la da su primera celda: tocar otra también la cambia
                for cell in table_blocks(table):
                    known.pop(cell.fragmentIndex(), None)
                    lines.pop(cell.fragmentIndex(), None)
            if block == last:
                # la tabla de detrás también: su primera fila lleva «nueva» si queda pegada a otra (table_doc.follows_table)
                after = last.next()
                while after.isValid() and table_of(after) is None and not after.text().strip():
                    after = after.next()
                if after.isValid() and table_of(after) is not None:
                    for cell in table_blocks(table_of(after)):
                        known.pop(cell.fragmentIndex(), None)
                        lines.pop(cell.fragmentIndex(), None)
                break
            block = block.next()

    def all_lines(self, document=None):
        """[[líneas de dump] de cada párrafo] de la hoja (o de document, otro capítulo ya cargado), en orden. Cada
        párrafo se recuerda hasta que se toca (forget): volcar la hoja entera en cada tecla tardaba 50 ms en un
        capítulo largo."""
        doc = document or self.document()
        known, out, block = self.lines_known.setdefault(doc, {}), [], doc.firstBlock()
        while block.isValid():
            seen = known.get(block.fragmentIndex())
            if seen is None or seen[0] != block.revision():
                seen = known[block.fragmentIndex()] = (block.revision(),
                                                       [line for line in block_lines(block) if line.strip()])
            out.append(seen[1])
            block = block.next()
        return out

    def trail(self, document, pos):
        """Volver a un párrafo tras cambiar otro es otro cambio: al pasar a otro párrafo se guarda cómo quedó el de
        antes, y «Todos los cambios» enseña cada vuelta aparte (A, B y otra vez A salía como un solo cambio de A).
        Con trail_hold (lo de la hoja web, que llega de golpe), lo apunta quien lo pone (TextEditor.web_trail)."""
        if self.trail_hold or (getattr(self.look, "painting", False) and self.look.document() is document):
            return
        block, last = document.findBlock(pos), self.last_edit.get(document)
        key = trail_key(block)
        self.last_edit[document] = (key, block)
        if last is not None and last[0] != key:
            self.trail_note(document, last[0], self.trail_lines(document, *last))

    def trail_lines(self, document, key, block):
        """Líneas de ahora del párrafo key (block: donde estaba), unidas por saltos; "" si ya no está."""
        if not block.isValid() or trail_key(block) != key:  # rehecho (hoja web, código): se busca por su clave
            block = document.firstBlock()
            while block.isValid() and trail_key(block) != key:
                block = block.next()
        return "\n".join(line for line in block_lines(block) if line.strip()) if block.isValid() else ""

    def trail_note(self, document, key, lines):
        """Apunta cómo quedó el párrafo key al acabar una vuelta (si cambió desde la anterior)."""
        trail = self.trails.setdefault(document, {}).setdefault(key, [])
        if lines and trail[-1:] != [lines]:
            trail.append(lines)

    @contextlib.contextmanager
    def joined(self, document):
        """Un cambio que va con el último paso de deshacer. Qt no lo une a lo recién tecleado y queda como otro paso,
        que Ctrl+Z gastaba sin que se viera nada: se apunta dónde empieza y _step no se para ahí."""
        start, cursor = document.availableUndoSteps(), QTextCursor(document)
        cursor.joinPreviousEditBlock()
        try:
            yield cursor
        finally:
            cursor.endEditBlock()
            if document.availableUndoSteps() != start:
                self.halfway.setdefault(document, {})[start] = document.availableUndoSteps()

    def rests_at(self, document, steps):
        """¿Está el deshacer de document en steps, sin contar lo que se le unió después (joined)?"""
        ends = {end: start for start, end in self.halfway.get(document, {}).items()}
        now = document.availableUndoSteps()
        while now != steps and now in ends:
            now = ends[now]
        return now == steps

    def whole_step(self, document, run):
        """run (el undo o el redo de document) sin pararse a medias de un paso (joined). Cada párrafo vuelve ya con
        su bloque y su sangría: rehacerlos sería un paso nuevo (relink)."""
        self.relinking = True
        self.outdated.add(document)
        try:
            at = None
            while at is None or at != document.availableUndoSteps() in self.halfway.get(document, ()):
                at = document.availableUndoSteps()
                run()
        finally:
            self.relinking = False

    def relink(self, document, loaded, pos, added):
        """Al partir un párrafo, el nuevo copia el formato del de arriba y con él su origen. Si el trozo nuevo
        vuelve a ser un párrafo cargado cuyo bloque ya no tiene párrafo (se unió y se vuelve a separar),
        recupera ese bloque: el PDF lo recuadra a él y se guarda tal cual. En el mismo paso de deshacer. Al deshacer
        (queda algo por rehacer), no: cada párrafo vuelve con el suyo, y un cambio más borraba lo que quedaba."""
        if self.relinking or document.isRedoAvailable():
            return
        block, last = document.findBlock(pos), document.findBlock(pos + added)
        before = source_of(block.previous()) if block.previous().isValid() else None
        used = None  # orígenes en la hoja: se miran una vez por cambio, no por párrafo (pegar 300 tardaba 86 s)
        while block.isValid():
            k = source_of(block)
            # el del de arriba de antes de recuperar el suyo: si no, solo se recuperaba un párrafo de cada dos
            if before is not None and k == before and not objects_of(block):
                if used is None:
                    used, other = set(), document.firstBlock()
                    while other.isValid():
                        used.add(source_of(other))
                        other = other.next()
                text = "\n\n".join(_lines(block))
                match = next(((j, line) for j, line in loaded.get(text, ()) if j not in used), None)
                if match:
                    used.add(match[0])
                    f = block.blockFormat()
                    f.setProperty(SOURCE, match[0])
                    f.setProperty(ORIGINAL, match[1])
                    f.setProperty(CANON, text)
                    self.relinking = True
                    try:
                        with self.joined(document) as cursor:
                            cursor.setPosition(block.position())
                            cursor.setBlockFormat(f)
                    finally:
                        self.relinking = False
            before = k
            if block == last:
                break
            block = block.next()

    def fix_typography(self):
        """La limpieza tipográfica del EPUB (convert._typography) escrita en la hoja: rayas de diálogo,
        comillas «», puntos suspensivos. Conserva cursiva, notas y enlaces. Devuelve cuántos párrafos cambió."""
        doc, changed = self.document(), 0
        edit = QTextCursor(doc)
        edit.beginEditBlock()
        block = doc.firstBlock()
        while block.isValid():
            lines = [] if objects_of(block) or not block.text().strip() else _lines(block)
            if len(lines) == 1:
                heading = bool(block.blockFormat().property(HEADING))
                body = _strip(lines[0])
                typed = convert._typography(convert._inline(body), dashes=not heading)
                new = convert.line_unescape(convert.NOTE.sub(r"[Nota: \1]", typed))
                if new != body:
                    self._set_block_text(block, new)
                    changed += 1
            block = block.next()
        edit.endEditBlock()
        return changed

    def _set_block_text(self, block, line):
        """Cambia el texto del párrafo por line (con <i>/<b>/<a href>), sin tocar su formato de párrafo."""
        cursor = QTextCursor(self.document())
        cursor.setPosition(block.position())
        cursor.setPosition(block.position() + block.length() - 1, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        _insert_marked(cursor, line, self.color, block_look(block)[0])  # los iconos, del color de los de la hoja
