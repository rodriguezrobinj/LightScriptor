"""Formato de letras y párrafos de la hoja."""

import html
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextFormat
from PySide6.QtWidgets import QApplication

from lnc.motor import convert

from .document import (
    _insert_marked,
    _is_text,
    align_format,
    block_look,
    first_line_indent,
    frame_format,
    indent_px,
    is_scene_block,
    objects_of,
    original_of,
    shape_format,
    unframe_format,
)
from .objects import _object_size, object_image
from .table_doc import table_of
from . import formats as _formats
from .formats import (
    BOOK_LOOK,
    BREAK_TAG,
    CENTERED,
    FRAMED,
    FRAME_BORDER,
    FRAME_KIND,
    FRAME_PAD,
    HEADING,
    HIGHLIGHT_INK,
    highlight_ink,
    IMG_ALIGN,
    LEVEL,
    LINE_BREAK,
    MARKED,
    MONO,
    NAMED_PARA,
    NAMED_SIZE,
    OBJECT,
    OPENING,
    RIGHTED,
    SIZES,
    SPACE,
    STACK,
    STACK_SEP,
    USER_STYLE,
    VOID,
    _attr,
    _name,
    _retag,
    _stack_of,
    _style,
    _wanted,
    _with_style,
    link_format,
    look_format,
    named_style_id,
    paragraph_look,
    visual,
    with_named_style,
)


def _plain_opening(block, old):
    """Etiqueta de «párrafo normal» del párrafo (antes con old): "" si viene de un PDF; de un EPUB, <p> a secas (con
    su id, por los enlaces que llegan a él), que sustituye a la del original: con "" faithful dejaba su clase."""
    loaded = convert.OPENING.match(original_of(block) or "")
    if not loaded:
        bare = block.text().strip()
        return "<p>" if bare and convert.SCENE_BREAK.fullmatch(bare) else ""
    ident = re.search(r'\sid\s*=\s*"[^"]*"', old) or re.search(r'\sid\s*=\s*"[^"]*"', loaded[0])
    return f"<p{ident[0] if ident else ''}>"


SPACING = "1.5em"  # «Espaciado»: el hueco de una línea y media, como un cambio suave de escena


def _without_captured_format(tags, capture):
    simple = {"b": "bold", "strong": "bold", "i": "italic", "em": "italic",
              "sc": "small_caps", "small": "font_size", "big": "font_size"}
    keys = convert.named_style_declarations(capture)
    kept = []
    for tag in tags:
        name = _name(tag)
        if tag == f"<{name}>" and (simple.get(name) in capture
                                   or (name in ("code", "tt", "kbd", "samp")
                                       and capture.get("font_family") == "monospace")):
            continue
        if name == "span":
            for key in keys.keys() & _style(_attr(tag, "style")).keys():
                tag = _with_style(tag, key, None)
            if tag == "<span>":
                continue
        kept.append(tag)
    return tuple(kept)


class FormattingMixin:
    """Aplica formatos y estilos a la selección."""

    # Acciones de la cinta: cada una es un solo paso de deshacer
    def _selected_chars(self, cursor):
        """El formato de cada trozo con letras de la selección (sin espacios ni imágenes). Por fragmentos: letra a
        letra, quitar la negrita de un capítulo entero tardaba 0,2 s."""
        doc, start, end = self.document(), cursor.selectionStart(), cursor.selectionEnd()
        block = doc.findBlock(start)
        piece = QTextCursor(doc)
        while block.isValid() and block.position() < end:
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                it += 1
                a, b = max(start, fragment.position()), min(end, fragment.position() + fragment.length())
                f = fragment.charFormat()
                if a < b and not f.isImageFormat():
                    piece.setPosition(a)
                    piece.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
                    if piece.selectedText().strip(" ￼\u2060\u2028"):
                        yield f
            block = block.next()

    def _toggle(self, has, make):
        cursor = self.textCursor()
        if cursor.hasSelection():
            selected = list(self._selected_chars(cursor))
            if not selected:
                return
            on = not all(has(f) for f in selected)

            def change(f, _block):
                make(f, on)
                return f

            self._each_piece(change)
        else:  # sin selección, como Word: lo que se escriba a continuación
            f = QTextCharFormat()
            make(f, not has(self.currentCharFormat()))
            self.mergeCurrentCharFormat(f)

    def toggle_italic(self):
        self._toggle(lambda f: f.fontItalic(), lambda f, on: f.setFontItalic(on))

    def toggle_bold(self):
        self._toggle(lambda f: f.fontWeight() >= QFont.Weight.DemiBold,
                     lambda f, on: f.setFontWeight(QFont.Weight.Bold if on else QFont.Weight.Normal))

    def toggle_sup(self):
        """Superíndice (1.ᵉʳ, m²), como Ctrl+Mayús+= de Word."""
        sup, normal = QTextCharFormat.VerticalAlignment.AlignSuperScript, QTextCharFormat.VerticalAlignment.AlignNormal
        self._toggle(lambda f: f.verticalAlignment() == sup, lambda f, on: f.setVerticalAlignment(sup if on else normal))

    def toggle_small_caps(self):
        """Versalitas: rangos, nombres de habilidades y sonidos que el PDF pone en letra pequeña."""
        sc, mixed = QFont.Capitalization.SmallCaps, QFont.Capitalization.MixedCase
        self._toggle(lambda f: f.fontCapitalization() == sc, lambda f, on: f.setFontCapitalization(sc if on else mixed))

    def toggle_underline(self):
        self._toggle(lambda f: f.fontUnderline() and not f.isAnchor(), lambda f, on: f.setFontUnderline(on))

    def toggle_strike(self):
        self._toggle(lambda f: f.fontStrikeOut(), lambda f, on: f.setFontStrikeOut(on))

    def toggle_sub(self):
        """Subíndice (H₂O), como Ctrl+= de Word."""
        sub, normal = QTextCharFormat.VerticalAlignment.AlignSubScript, QTextCharFormat.VerticalAlignment.AlignNormal
        self._toggle(lambda f: f.verticalAlignment() == sub, lambda f, on: f.setVerticalAlignment(sub if on else normal))

    def is_sub(self):
        return self.currentCharFormat().verticalAlignment() == QTextCharFormat.VerticalAlignment.AlignSubScript

    def _each_piece(self, change):
        """change(formato) -> formato nuevo en cada trozo de la selección (o en lo que se escriba, sin selección).
        Un deshacer."""
        cursor = self.textCursor()
        if not cursor.hasSelection():
            self.setCurrentCharFormat(change(QTextCharFormat(self.currentCharFormat()), cursor.block()))
            return
        start, end = cursor.selectionStart(), cursor.selectionEnd()
        piece = QTextCursor(self.document())
        block = self.document().findBlock(start)
        changes = []
        while block.isValid() and block.position() < end:
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                it += 1
                a, b = max(start, fragment.position()), min(end, fragment.position() + fragment.length())
                if a < b and not fragment.charFormat().isImageFormat():
                    f = fragment.charFormat()
                    new_f = change(QTextCharFormat(f), block)
                    # solo los trozos donde el formato cambia realmente para no añadir pasos vacíos
                    if new_f != f:
                        changes.append((a, b, new_f))
            block = block.next()
        if not changes:
            return
        piece.beginEditBlock()
        for a, b, new_f in changes:
            piece.setPosition(a)
            piece.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
            piece.setCharFormat(new_f)
        piece.endEditBlock()

    def _user_style(self, f, key, value):
        """f con la declaración key: value (None la quita) en lo puesto con la cinta (USER_STYLE)."""
        decls = _style(f.property(USER_STYLE) or "")
        if value is None:
            decls.pop(key, None)
        else:
            decls[key] = value
        text = "; ".join(f"{k}: {v}" for k, v in decls.items())
        if text:
            f.setProperty(USER_STYLE, text)
        else:
            f.clearProperty(USER_STYLE)
        return f

    def grow_font(self, step):
        """Letra un paso más grande (1) o más pequeña (-1), como Ctrl+Mayús+> y < de Word: sale como font-size."""
        def change(f, _block):
            now = f.property(QTextFormat.Property.FontSizeAdjustment) or 0
            new = max(-2, min(4, int(now) + step))
            f.setProperty(QTextFormat.Property.FontSizeAdjustment, new)
            if f.property(NAMED_SIZE):
                f.setProperty(NAMED_SIZE, SIZES[new + 2])
            return self._user_style(f, "font-size", None if new == 0 else f"{SIZES[new + 2]:g}em")
        self._each_piece(change)

    def _strip_stack_style(self, f, *keys):
        """Quita las declaraciones keys de cualquier <span style="…"> sin otros atributos en STACK (al reabrir,
        los estilos guardados llegan en STACK y no en USER_STYLE)."""
        stack = _stack_of(f)
        if not stack:
            return
        updated, changed = [], False
        for tag in stack:
            if re.fullmatch(r'<span\s+style\s*=\s*"[^"]*"\s*>', tag, re.I):
                decls = _style(_attr(tag, "style"))
                had = any(k in decls for k in keys)
                if had:
                    changed = True
                    for k in keys:
                        decls.pop(k, None)
                    if decls:
                        text = "; ".join(f"{k}: {v}" for k, v in decls.items())
                        updated.append(f'<span style="{html.escape(text)}">')
                    continue
            updated.append(tag)
        if changed:
            if updated:
                f.setProperty(STACK, STACK_SEP.join(updated))
            else:
                f.clearProperty(STACK)

    def text_color(self):
        """Color explícito del texto en el cursor (#rrggbb), o None si usa el automático del libro."""
        f = self.currentCharFormat()
        block = self.textCursor().block()
        own = (_style(f.property(USER_STYLE) or "").get("color")
               or visual(_stack_of(f), block_look(block)[0]).get("color"))
        if own and QColor(own).isValid():
            return QColor(own).name()
        return None

    def set_color(self, color):
        """Color del texto (QColor) o el de siempre (None): sale como color en un <span style>."""
        def change(f, _block):
            if color is None:
                self._strip_stack_style(f, "color")
                if f.background().style() != Qt.BrushStyle.NoBrush and not f.isAnchor():
                    f.setForeground(QColor(highlight_ink(f.background().color())))
                else:
                    f.clearForeground()
            else:
                f.setForeground(QColor(color))
            return self._user_style(f, "color", QColor(color).name() if color is not None else None)
        self._each_piece(change)

    def toggle_mono(self):
        """Letra monoespaciada (<code>): pantallas de estado, mensajes de chat, texto del sistema en LitRPG."""
        def make(f, on):
            if on:
                f.setProperty(MONO, True)
                f.setFontFamilies(["Consolas"])
                return
            f.clearProperty(MONO)
            family = _style(f.property(USER_STYLE) or "").get("font-family", "").strip().strip("\"'")
            if family:  # la letra puesta con la cinta sigue
                f.setFontFamilies([family])
            else:
                f.clearProperty(QTextFormat.Property.FontFamilies)
        self._toggle(lambda f: bool(f.property(MONO)), make)

    def is_mono(self):
        return bool(self.currentCharFormat().property(MONO))

    def set_highlight(self, color):
        """Resaltado (color de fondo) de lo elegido, o sin él (None): sale como background-color en un <span style>;
        «Sin resaltado» también quita el <mark> del libro. Sin color propio, ajusta la tinta para que se lea bien."""
        def change(f, _block):
            own = _style(f.property(USER_STYLE) or "").get("color") or visual(_stack_of(f)).get("color")
            if color is None:
                f.clearBackground()
                f.clearProperty(MARKED)
                if not own and not f.isAnchor():
                    f.clearForeground()
                return self._user_style(f, "background-color", None)
            f.setBackground(QColor(color))
            if not own and not f.isAnchor():
                f.setForeground(QColor(highlight_ink(color)))
            return self._user_style(f, "background-color", QColor(color).name())
        self._each_piece(change)

    def highlight(self):
        """Color del resaltado en el cursor, o None."""
        f = self.currentCharFormat()
        return f.background().color().name() if f.background().style() != Qt.BrushStyle.NoBrush else None

    def font_family(self):
        """Tipo de letra explícito en el cursor (del formato de texto, <code> o CSS del libro), o "" si usa la del libro."""
        _GENERIC = frozenset(("", "inherit", "initial", "unset", "revert", "serif", "sans-serif", "cursive", "fantasy"))

        def clean_fam(raw):
            for part in (raw or "").split(","):
                fam = part.strip().strip("\"'")
                low = fam.lower()
                if low == "monospace":
                    return "Consolas"
                if low not in _GENERIC:
                    return _formats.FAMILIES.get(fam, fam)
            return ""

        f = self.currentCharFormat()
        own = clean_fam(_style(f.property(USER_STYLE) or "").get("font-family", ""))
        if own:
            return own
        if f.property(MONO):
            return "Consolas"
        block = self.textCursor().block()
        css_fam = clean_fam(visual(_stack_of(f), block_look(block)[0]).get("family", ""))
        if css_fam:
            return css_fam
        families = f.fontFamilies()
        if families:
            fam = clean_fam(str(families[0]))
            if fam:
                return fam
        if _formats.CSS:
            body_fam = clean_fam(_formats.CSS.props("body", []).get("font-family", ""))
            if body_fam:
                return body_fam
        return ""

    def set_family(self, family):
        """Tipo de letra (nombre) o la del libro (None): sale como font-family en un <span style>."""
        def change(f, _block):
            if family:
                f.setFontFamilies([family])
            else:
                self._strip_stack_style(f, "font-family")
                f.clearProperty(QTextFormat.Property.FontFamilies)
            return self._user_style(f, "font-family", f'"{family}"' if family else None)
        self._each_piece(change)

    def clear_format(self):
        """«Borrar formato» de Word: sin cursiva, negrita, subrayado, tamaño ni color; los enlaces y lo que no se
        dibuja (furigana, notas del libro) se quedan."""
        def change(f, block):
            keep = tuple(t for t in _stack_of(f) if _name(t) not in ("i", "em", "b", "strong", "u", "ins", "s", "del",
                                                                     "strike", "sup", "sub", "sc", "small", "big",
                                                                     "code", "tt", "kbd", "samp", "mark"))
            new = look_format(visual(keep, block_look(block)[0]))
            if f.isAnchor():
                link_format(f.anchorHref(), new)
            if keep:
                new.setProperty(STACK, STACK_SEP.join(keep))
            for prop in (VOID, BREAK_TAG):
                if f.property(prop):
                    new.setProperty(prop, f.property(prop))
            return new
        self._each_piece(change)

    def insert_line_break(self):
        """Salto de línea dentro del párrafo (Mayús+Intro): en el libro, <br/>."""
        cursor = self.textCursor()
        f = cursor.charFormat()
        f.clearProperty(BREAK_TAG)
        cursor.insertText(LINE_BREAK, f)

    def insert_ruby(self, base, reading):
        """Furigana: base con su lectura encima (<ruby>), en el cursor."""
        cursor = self.textCursor()
        cursor.beginEditBlock()
        cursor.removeSelectedText()
        base, reading = (convert.LITERAL_LT.sub("&lt;", value) for value in (base, reading))
        _insert_marked(cursor, f"<ruby>{base}<rp>(</rp><rt>{reading}</rt><rp>)</rp></ruby>", self.color,
                       block_look(cursor.block())[0])
        cursor.endEditBlock()

    @staticmethod
    def _ruby_tag(f):
        return next((t for t in _stack_of(f) if _name(t) == "ruby"), "")

    def _ruby_pieces(self, position):
        """Trozos [(inicio, fin, nombres de etiquetas, formato)] del <ruby> que contiene position, o []. Un trozo de
        texto base tras uno de lectura (rt/rp) empieza otro ruby: dos seguidos tienen las mismas etiquetas."""
        block, runs = self.document().findBlock(position), []
        it = block.begin()
        while not it.atEnd():
            fragment = it.fragment()
            it += 1
            f = fragment.charFormat()
            stack = _stack_of(f)
            names = [_name(t) for t in stack]
            start, end = fragment.position(), fragment.position() + fragment.length()
            if "ruby" not in names:
                continue
            annot = "rt" in names or "rp" in names
            last = runs[-1] if runs else None
            if (last and last[-1][1] == start and stack[names.index("ruby")] == self._ruby_tag(last[-1][3])
                    and (annot or not ("rt" in last[-1][2] or "rp" in last[-1][2]))):  # otro <ruby id> es otro
                last.append((start, end, names, f))
            else:
                runs.append([(start, end, names, f)])
        # entre dos seguidos, el de la letra siguiente; al final de uno, ese
        return (next((run for run in runs if run[0][0] <= position < run[-1][1]), None)
                or next((run for run in runs if run[-1][1] == position), []))

    def ruby_at(self, position):
        """(inicio, fin, base, lectura) del furigana que contiene position, o None."""
        pieces = self._ruby_pieces(position)
        if not pieces:
            return None
        doc = self.document()

        def text(a, b):
            c = QTextCursor(doc)
            c.setPosition(a)
            c.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
            return c.selectedText()
        base = "".join(text(a, b) for a, b, names, _ in pieces if "rt" not in names and "rp" not in names)
        reading = "".join(text(a, b) for a, b, names, _ in pieces if "rt" in names and "rp" not in names)
        return pieces[0][0], pieces[-1][1], base, reading

    def set_ruby(self, position, reading):
        """Cambia la lectura del furigana en position (su formato se queda) o, vacía, lo quita y deja el texto base
        con su formato. Un paso de deshacer."""
        pieces = self._ruby_pieces(position)
        if not pieces:
            return
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        first_rt = next((p for p in pieces if "rt" in p[2] and "rp" not in p[2]), None)
        for a, b, names, f in reversed(pieces):  # del final al principio: las posiciones de antes no se mueven
            cursor.setPosition(a)
            cursor.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
            if reading and "rt" in names and "rp" not in names:  # la lectura nueva en el primer <rt>; los demás, fuera
                if (a, b) == first_rt[:2]:
                    cursor.insertText(reading, f)
                else:
                    cursor.removeSelectedText()
            elif not reading and ("rt" in names or "rp" in names):
                cursor.removeSelectedText()
            elif not reading:  # el texto base, igual pero fuera del <ruby> (y de sus <rb>)
                g = QTextCharFormat(f)
                keep = tuple(t for t in _stack_of(f) if _name(t) not in ("ruby", "rb"))
                if keep:
                    g.setProperty(STACK, STACK_SEP.join(keep))
                else:
                    g.clearProperty(STACK)
                cursor.setCharFormat(g)
        if reading and first_rt is None:  # un <ruby> sin <rt>: se le pone al final, dentro del mismo <ruby>
            stack = _stack_of(pieces[-1][3])
            stack = stack[:[_name(t) for t in stack].index("ruby") + 1] + ("<rt>",)
            g = look_format(visual(stack, block_look(cursor.block())[0]))
            g.setProperty(STACK, STACK_SEP.join(stack))
            cursor.setPosition(pieces[-1][1])
            cursor.insertText(reading, g)
        cursor.endEditBlock()

    # Estilo de párrafo con su etiqueta: Título 3, Cita, justificado, sin sangría
    def paragraph_style(self):
        """«Normal», «Capítulo», «Subtítulo», «Título 3», «Título 4» o «Cita» del párrafo del cursor."""
        f = self.textCursor().blockFormat()
        if key := named_style_id(f.property(OPENING)):
            return key
        tag = (convert.OPENING.match(f.property(OPENING) or "") or [None, ""])[1].lower()
        if tag == "blockquote":
            return "Cita"
        if tag in ("h3", "h4", "h5", "h6") and f.property(HEADING):
            return "Título 3" if tag == "h3" else "Título 4"
        level = self.heading_level()  # el tipo de su fila: también «Quitar», «Separador» o «Índice», que son títulos
        return "Subtítulo" if level == "Subtítulo" else "Capítulo" if level else "Normal"

    def set_paragraph_style(self, name, selection=True):
        """Cambia el estilo de los párrafos, conservando los demás atributos de sus etiquetas."""
        if convert.STYLE_ID.fullmatch(name):
            return self.apply_named_style(name)
        cursor = self.textCursor()
        if not selection or not cursor.hasSelection():
            self._set_fixed_paragraph_style(cursor.block(), name)
            return
        block = self.document().findBlock(cursor.selectionStart())
        cursor.beginEditBlock()
        while block.isValid() and block.position() < cursor.selectionEnd():
            self._set_fixed_paragraph_style(block, name)
            block = block.next()
        cursor.endEditBlock()

    def _set_fixed_paragraph_style(self, block, name):
        f = block.blockFormat()
        if objects_of(block) or not block.text().strip() or table_of(block) is not None:
            return
        opening = f.property(OPENING) or ""
        tag = (convert.OPENING.match(opening) or [None, ""])[1].lower()
        heading = tag in convert.HEADING_TAGS
        new_tag = {"Normal": "p", "Cita": "blockquote", "Título 3": "h3", "Título 4": "h4",
                   "Capítulo": tag if heading else "h1", "Subtítulo": tag if heading and tag != "h1" else "h2"}[name]
        level = {"Capítulo": "Capítulo", "Subtítulo": "Subtítulo", "Título 3": "Subtítulo", "Título 4": "Subtítulo"}.get(name)
        if opening or name in ("Título 3", "Título 4", "Cita"):
            new = _retag(with_named_style(opening), new_tag)
            cur_level = f.property(LEVEL) if f.property(HEADING) else None
            # si ni la etiqueta ni el nivel cambian, no hay edición que registrar
            if new == opening and cur_level == level:
                return
            cursor = QTextCursor(block)
            cursor.beginEditBlock()
            self._restyle(block, opening, new)
            f = block.blockFormat()
            if level:
                f.setProperty(HEADING, True)
                f.setProperty(LEVEL, level)
            else:
                f.clearProperty(HEADING)
                f.clearProperty(LEVEL)
            f.setTopMargin(SPACE * 2 if level else 0)
            cursor.setBlockFormat(f)
            cursor.endEditBlock()
            self.refresh_headings()
            self.look.rehighlightBlock(block)
            self.viewport().update()
        else:
            self.set_heading(level, block)

    def apply_named_style(self, style_id, current_only=False, capture=()):
        """Aplica un estilo a los párrafos de texto en un paso de deshacer."""
        selection = self.textCursor()
        blocks = [selection.block()] if current_only else self._selected_text_blocks()
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        for block in blocks:
            if not current_only and selection.hasSelection() and block.position() == selection.selectionEnd():
                break
            f = block.blockFormat()
            old = f.property(OPENING) or ""
            if (not _is_text(block) or f.property(FRAMED) or block.textList() or table_of(block) is not None
                    or (convert.OPENING.match(old) or [None, "p"])[1].lower() not in ("p", "blockquote")):
                continue
            new = _retag(with_named_style(old, style_id), "p")
            for key in ("font-family", "font-size", "font-weight", "font-style", "font-variant",
                        "color", "text-align", "text-indent", "margin-top", "margin-bottom"):
                if key in _style(_attr(new, "style")):
                    new = _with_style(new, key, None)
            if old != new:
                f.clearProperty(CENTERED)
                f.clearProperty(RIGHTED)
                edit.setPosition(block.position())
                edit.setBlockFormat(f)
                self._restyle(block, old, new, capture=capture)
        edit.endEditBlock()

    def paragraph_style_source(self):
        """Aspecto de párrafo y formato de letra común a todo su texto."""
        block = self.textCursor().block()
        f = block.blockFormat()
        if (not _is_text(block) or f.property(FRAMED) or block.textList() or table_of(block) is not None
                or (convert.OPENING.match(f.property(OPENING) or "") or [None, "p"])[1].lower() not in ("p", "blockquote")):
            return None
        para, shape = block_look(block)
        props = {}
        align = f.alignment()
        props["align"] = next((name for name, flag in (("center", Qt.AlignmentFlag.AlignHCenter),
                                                      ("right", Qt.AlignmentFlag.AlignRight),
                                                      ("justify", Qt.AlignmentFlag.AlignJustify)) if align & flag), "left")
        for prop, value in (("indent", first_line_indent(block, *self.indent_rule)),
                            ("space_before", shape.get("above")), ("space_after", shape.get("below"))):
            if value and re.fullmatch(r"-?\d+(?:\.\d+)?em", value):
                props[prop] = float(value[:-2])
            elif value == "0":
                props[prop] = 0
        it, looks = block.begin(), []
        while not it.atEnd():
            fragment = it.fragment()
            fmt = fragment.charFormat()
            if fragment.text().strip() and not fmt.isImageFormat():
                looks.append(visual(_wanted(fmt, _stack_of(fmt), para), para))
            it += 1
        body_family = ""
        if _formats.CSS:
            bv = {}
            _formats._css(bv, {k: v for k, v in _formats.CSS.props("body", []).items() if k == "font-family"})
            body_family = bv.get("family", "")
        style_id = named_style_id(f.property(OPENING))
        style_generic = (_formats.NAMED_LOOK.get(style_id, {}).get("font-family")
                         if style_id else None)
        if style_generic not in convert.GENERIC_FONT_FAMILIES:
            style_generic = None
        capture = {}
        for prop, key, default in (("font_family", "family", ""), ("font_size", "size", 1),
                                   ("bold", "bold", False), ("italic", "italic", False),
                                   ("small_caps", "smallcaps", False), ("color", "color", "")):
            value = looks[0].get(key, default) if looks else default
            if all(look.get(key, default) == value for look in looks):
                if prop == "color" and value:
                    color = QColor(value)
                    value = color.name() if color.isValid() else ""
                elif prop == "font_family" and value:
                    if looks and all(look.get("mono") for look in looks) and value == "Consolas":
                        value = "monospace"
                    elif style_generic and value == para.get("family"):
                        value = style_generic
                    elif body_family and value == body_family:
                        value = ""
                capture[prop] = value
            elif key in para:
                val = para[key]
                if prop == "font_family":
                    if style_generic and val == para.get("family"):
                        val = style_generic
                    elif body_family and val == body_family:
                        val = ""
                if val != default or prop != "font_family":
                    props[prop] = val
        return props | capture, capture

    def set_opening(self, opening):
        """Estilo del original (EPUB): la etiqueta de apertura opening («<p class="no-indent">», o "" para un párrafo
        normal) en los párrafos elegidos o el del cursor, en un deshacer. Títulos, ilustraciones y separadores no."""
        cursor = self.textCursor()
        first = self.document().findBlock(cursor.selectionStart())
        last = self.document().findBlock(cursor.selectionEnd())
        changes = []
        block = first
        while block.isValid():
            f = block.blockFormat()
            old = f.property(OPENING) or ""
            tag = (convert.OPENING.match(old) or [None, "p"])[1].lower()
            if (not objects_of(block) and block.text().strip() and not f.property(HEADING)
                    and not is_scene_block(block) and tag == "p"):
                new = opening or _plain_opening(block, old)
                if old != new:
                    changes.append((block, old, new))
            if block == last:
                break
            block = block.next()
        if not changes:
            return
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        for block, old, new in changes:
            self._restyle(block, old, new)
            self.look.rehighlightBlock(block)
        edit.endEditBlock()

    def _restyle(self, block, old, new, old_para=None, capture=()):
        """Pone al párrafo la etiqueta de apertura new (antes old): su aspecto nuevo, también en sus letras, que
        conservan sus etiquetas (las que pedía lo puesto con la cinta pasan a ser suyas)."""
        old_para = block_look(block)[0] if old_para is None else old_para
        new_para = paragraph_look(new)
        cursor = QTextCursor(block)
        pieces = []
        it = block.begin()
        while not it.atEnd():
            fragment = it.fragment()
            f = fragment.charFormat()
            if not f.isImageFormat():
                pieces.append((fragment.position(), fragment.length(), f))
            it += 1
        for position, length, f in pieces:
            tags = _wanted(f, _stack_of(f), old_para)
            if capture:
                tags = _without_captured_format(tags, capture)
            g = look_format(visual(tags, new_para[0]))
            if tags:
                g.setProperty(STACK, STACK_SEP.join(tags))
            for prop in (VOID, BREAK_TAG):
                if f.property(prop):
                    g.setProperty(prop, f.property(prop))
            cursor.setPosition(position)
            cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
            cursor.setCharFormat(g)
        f = block.blockFormat()
        f.setProperty(OPENING, new)
        f.setProperty(BOOK_LOOK, True)
        if named_style_id(new):
            f.setProperty(NAMED_PARA, new_para[0])
        else:
            f.clearProperty(NAMED_PARA)
        shape_format(f, new_para[1])
        f.setObjectIndex(-1)  # ni en una lista
        cursor.setPosition(block.position())
        cursor.setBlockFormat(f)

    def set_paragraph_css(self, key, value):
        """Una declaración de CSS en el style de los párrafos elegidos (text-align: justify, text-indent: 0); value
        None la quita. Un párrafo sin etiqueta propia (PDF) la recibe: <p style="…">."""
        self.set_paragraph_styles({key: value})

    def set_paragraph_styles(self, decls):
        """Como set_paragraph_css con varias declaraciones a la vez ({clave: valor o None}), en un deshacer."""
        blocks = self._selected_text_blocks() or ([self.textCursor().block()]
                                                  if self.textCursor().blockFormat().property(OPENING) else [])
        # una fila de tabla con <p style="…"> dejaba de ser fila: su tabla perdía la fila al aceptar
        blocks = [b for b in blocks if table_of(b) is None]
        if not blocks:
            QApplication.beep()
            return
        changes = []
        for block in blocks:
            f = block.blockFormat()
            old = f.property(OPENING) or ""
            new = old or "<p>"
            for key, value in decls.items():
                new = _with_style(new, key, value)
            if (new == "<p>" and not convert.OPENING.match(original_of(block) or "")
                    and not (block.text().strip() and convert.SCENE_BREAK.fullmatch(block.text().strip()))):
                new = ""  # de un PDF y sin nada en su style: sin etiqueta, como al cargarlo
            if new == old or (not old and new == "<p>"):
                continue
            changes.append((block, old, new))
        if not changes:
            return
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        for block, old, new in changes:
            f = block.blockFormat()
            if not old:  # un párrafo de un PDF: deja su centrado o su recuadro y pasa a llevar su etiqueta
                f.clearProperty(CENTERED)
                f.clearProperty(RIGHTED)
                edit.setPosition(block.position())
                edit.setBlockFormat(f)
            self._restyle(block, old, new)
        edit.endEditBlock()
        self.viewport().update()

    def paragraph_css(self, key):
        """Valor de key en el aspecto del párrafo del cursor (su CSS y su style), o ""."""
        return block_look(self.textCursor().block())[1].get({"text-align": "align", "text-indent": "indent",
                                                             "margin-top": "above", "margin-bottom": "below"}[key], "")

    def set_spacing(self, above, below):
        """Espacio arriba y abajo de los párrafos elegidos (dedicatorias, cartas, cambios suaves de escena), en su
        style: así no hacen falta párrafos vacíos. False quita el de ese lado."""
        self.set_paragraph_styles({"margin-top": SPACING if above else None, "margin-bottom": SPACING if below else None})

    def spacing(self):
        """(¿espacio arriba?, ¿abajo?) del párrafo del cursor, por su style."""
        decls = _style(_attr(self.textCursor().blockFormat().property(OPENING) or "", "style"))
        return bool(decls.get("margin-top")), bool(decls.get("margin-bottom"))

    def reset_paragraph(self):
        """«Restablecer a párrafo normal»: los párrafos elegidos sin recuadro, lista, alineación, espaciado, clase del
        original ni formato de letra (el enlace, el furigana y el id del párrafo se quedan). Un deshacer."""
        blocks = self._selected_text_blocks()
        if not blocks:
            QApplication.beep()
            return
        cursor = self.textCursor()
        anchor, position = cursor.anchor(), cursor.position()
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        for block in blocks:
            old = block.blockFormat().property(OPENING) or ""
            new = _plain_opening(block, old)
            if new != old:
                self._restyle(block, old, new)
            f = block.blockFormat()
            if f.property(FRAMED):
                unframe_format(f)
            align_format(f)
            f.setObjectIndex(-1)
            if f != block.blockFormat():
                edit.setPosition(block.position())
                edit.setBlockFormat(f)
        for block in blocks:  # de uno en uno: de corrido también borraba el formato de un subtítulo de en medio
            edit.setPosition(block.position())
            edit.setPosition(block.position() + block.length() - 1, QTextCursor.MoveMode.KeepAnchor)
            self.setTextCursor(edit)
            self.clear_format()
        self.refit_frames(blocks)
        edit.endEditBlock()
        for block in blocks:
            self.look.rehighlightBlock(block)
        cursor.setPosition(anchor)
        cursor.setPosition(position, QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(cursor)
        self.viewport().update()

    def toggle_justify(self):
        if self.cell_align():  # en una tabla, la celda: el párrafo de la fila no cambia (perdía su tabla)
            self.align_cells("i" if self.cell_align() == "j" else "j")
            return
        images = self._selected_image_blocks()
        blocks = [b for b in self._selected_text_blocks() if table_of(b) is None]
        if images and not blocks:
            cur = self.textCursor().block().blockFormat().property(IMG_ALIGN) or ""
            self._set_image_align(images, "" if cur == "justify" else "justify")
            return
        want = None if self.paragraph_css("text-align") == "justify" else "justify"
        if images:
            self._set_image_align(images, "justify" if want else "")
        self.set_paragraph_css("text-align", want)

    def is_justified(self):
        if self.cell_align():
            return self.cell_align() == "j"
        block = self.textCursor().block()
        if self._is_image_block(block):
            return (block.blockFormat().property(IMG_ALIGN) or "") == "justify"
        return self.paragraph_css("text-align") == "justify"

    def toggle_indent(self, base="0", flat_after=False):
        """Con sangría de primera línea o sin ella (text-indent), al revés de como se ve ahora (has_indent). Si lo
        pedido es lo que el párrafo ya llevaría sin nada dicho, se quita su text-indent: vuelve a lo del libro.
        base, flat_after: la regla del libro (document.first_line_indent)."""
        block = self.textCursor().block()
        want = not self.has_indent(base, flat_after)
        bare = paragraph_look(_with_style(block.blockFormat().property(OPENING) or "<p>", "text-indent", None))
        default = indent_px(first_line_indent(block, base, flat_after, explicit=bare[1].get("indent", ""))) > 0
        self.set_paragraph_css("text-indent", None if want == default else "1.5em" if want else "0")

    def has_indent(self, base="0", flat_after=False):
        """¿El párrafo del cursor sale con sangría en el EPUB?"""
        return indent_px(first_line_indent(self.textCursor().block(), base, flat_after)) > 0

    def is_sup(self):
        return self.currentCharFormat().verticalAlignment() == QTextCharFormat.VerticalAlignment.AlignSuperScript

    def is_small_caps(self):
        return self.currentCharFormat().fontCapitalization() == QFont.Capitalization.SmallCaps

    def heading_level(self):
        """Estilo del párrafo del cursor: None (normal), "Capítulo" o "Subtítulo" (o el tipo de su fila)."""
        f = self.textCursor().blockFormat()
        return (f.property(LEVEL) or "Capítulo") if f.property(HEADING) else None

    def set_heading(self, level, block=None):
        """Párrafo normal (None/False), capítulo ("Capítulo" o True) o subtítulo ("Subtítulo"); no en un
        párrafo vacío ni en una ilustración. Un título no va centrado."""
        level = "Capítulo" if level is True else level or None
        block = self.textCursor().block() if block is None else block
        cursor = QTextCursor(block)
        if objects_of(block) or not block.text().strip():
            QApplication.beep()
            return
        if block.blockFormat().property(OPENING):  # con su etiqueta: <p class="x"> pasa a <h2 class="x"> y al revés,
            self._set_fixed_paragraph_style(block, level or "Normal")
            return
        cur_f = block.blockFormat()
        cur_level = cur_f.property(LEVEL) if cur_f.property(HEADING) else None
        # si ya tiene ese nivel y no está en recuadro ni lista, no-op para no añadir paso de deshacer
        if level == cur_level and (not level or (not cur_f.property(FRAMED) and cur_f.objectIndex() == -1)):
            return
        cursor.beginEditBlock()
        f = block.blockFormat()
        if level:
            f.setProperty(HEADING, True)
            f.setProperty(LEVEL, level)
            if f.property(FRAMED):  # un título no va en recuadro
                unframe_format(f)
            f.setObjectIndex(-1)  # ni en una lista
            align_format(f)
        else:
            f.clearProperty(HEADING)
            f.clearProperty(LEVEL)
            align_format(f)
            f.setLeftMargin(0)
            f.setRightMargin(0)
            f.setBottomMargin(SPACE)
        f.setTopMargin(SPACE * 2 if level else 0)
        cursor.setBlockFormat(f)
        self.refit_frames([block])
        cursor.endEditBlock()
        self.refresh_headings()
        self.look.rehighlightBlock(block)
        self.viewport().update()

    def _unopen(self, block):
        """Quita la etiqueta del libro del párrafo (<p class="x">) al ponerlo en una lista o un recuadro: al volcar
        ganaba ella y la lista o el recuadro se perdían al aceptar. En un EPUB de entrada el elemento conserva su clase
        (faithful usa la etiqueta del original); en la hoja se ve sin ella, y la de la cinta (sin sangría) no hace falta."""
        old = block.blockFormat().property(OPENING)
        if not old:
            return
        self._restyle(block, old, "")  # sus letras, sin el aspecto de su clase
        f = block.blockFormat()
        f.clearProperty(OPENING)
        f.clearProperty(BOOK_LOOK)
        QTextCursor(block).setBlockFormat(f)

    def toggle_heading(self):
        self.set_heading(None if self.heading_level() else "Capítulo")

    def _selected_text_blocks(self):
        """Párrafos de texto que no son título de la selección (o el del cursor), en orden."""
        cursor, doc = self.textCursor(), self.document()
        block, last = doc.findBlock(cursor.selectionStart()), doc.findBlock(cursor.selectionEnd())
        blocks = []
        while block.isValid():
            if _is_text(block):
                blocks.append(block)
            if block == last:
                break
            block = block.next()
        return blocks

    @staticmethod
    def _is_image_block(block):
        return any(name.startswith(("Ilustración ", "Imagen ")) for name in objects_of(block))

    def _selected_image_blocks(self):
        """Párrafos con ilustración o imagen (no separador) de la selección o el cursor."""
        cursor, doc = self.textCursor(), self.document()
        block, last = doc.findBlock(cursor.selectionStart()), doc.findBlock(cursor.selectionEnd())
        blocks = []
        while block.isValid():
            if self._is_image_block(block):
                blocks.append(block)
            if block == last:
                break
            block = block.next()
        return blocks

    def _apply_image_align(self, edit, blocks, align):
        """Aplica align ('left'|''|'right'|'justify') a bloques de imagen dentro de edit (ya en beginEditBlock)."""
        doc = self.document()
        qt_align = {"left": Qt.AlignmentFlag.AlignLeft,
                    "right": Qt.AlignmentFlag.AlignRight}.get(align, Qt.AlignmentFlag.AlignHCenter)
        for block in blocks:
            f = QTextBlockFormat(block.blockFormat())
            if align:
                f.setProperty(IMG_ALIGN, align)
            else:
                f.clearProperty(IMG_ALIGN)
            f.setAlignment(qt_align)
            edit.setPosition(block.position())
            edit.setBlockFormat(f)
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                it += 1
                cf = frag.charFormat()
                name = cf.property(OBJECT) if cf.isImageFormat() else None
                if name and name.startswith(("Ilustración ", "Imagen ")):
                    pic = object_image(doc, name.split(" ", 1)[1])
                    if pic is not None:
                        img_f = cf.toImageFormat()
                        w, h = _object_size(pic, align == "justify")
                        img_f.setWidth(w)
                        img_f.setHeight(h)
                        edit.setPosition(frag.position())
                        edit.setPosition(frag.position() + frag.length(), QTextCursor.MoveMode.KeepAnchor)
                        edit.setCharFormat(img_f)

    def _set_image_align(self, blocks, align):
        changed = [b for b in blocks if (b.blockFormat().property(IMG_ALIGN) or "") != align]
        if not changed:
            return
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        self._apply_image_align(edit, changed, align)
        edit.endEditBlock()

    def set_align(self, how):
        """Alinea los párrafos o imágenes elegidos: "center", "right" o None (izquierda); también dentro de un recuadro.
        Un elemento de lista que se centra o va a la derecha sale de ella (la lista va a la izquierda). Un deshacer."""
        # las filas de tabla alinean sus celdas: centrar el párrafo descolocaba sus columnas y sus bordes
        tables = self.align_cells({"center": "c", "right": "d"}.get(how, "i"))
        images = self._selected_image_blocks()
        blocks = [b for b in self._selected_text_blocks() if table_of(b) is None]
        if not blocks and not images:
            if not tables:
                QApplication.beep()
            return
        img_align = {"center": "", "right": "right"}.get(how, "left")
        img_changes = [b for b in images if (b.blockFormat().property(IMG_ALIGN) or "") != img_align]
        changes = []
        for block in blocks:
            old = block.blockFormat().property(OPENING)
            if old:  # con su etiqueta (EPUB, o estilo de la cinta): en su style, que gana a sus clases
                new = _with_style(old, "text-align", how)
                if not how and paragraph_look(new)[1]["align"] not in ("", "left", "start"):
                    new = _with_style(old, "text-align", "left")
                if new != old:
                    changes.append((block, old, new, None))
                continue
            cur = block.blockFormat()
            cur_align = "center" if cur.property(CENTERED) else ("right" if cur.property(RIGHTED) else None)
            if cur_align == how and (not how or cur.objectIndex() == -1):
                continue
            f = align_format(QTextBlockFormat(cur), how)
            if how:
                f.setObjectIndex(-1)
            if f != cur:
                changes.append((block, None, None, f))
        if not changes and not img_changes:
            return
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        if img_changes:
            self._apply_image_align(edit, img_changes, img_align)
        for block, old, new, f in changes:
            if old is not None:
                self._restyle(block, old, new)
            else:
                edit.setPosition(block.position())
                edit.setBlockFormat(f)
        edit.endEditBlock()

    def toggle_center(self):
        """Ctrl+E: centra el párrafo o imagen (carta, cartel) o lo devuelve a la izquierda."""
        self.set_align(None if self.is_centered() else "center")

    def toggle_right(self):
        """Ctrl+D, como Word en español: el párrafo o imagen a la derecha (firma, fecha) o a la izquierda."""
        self.set_align(None if self.is_right() else "right")

    def is_centered(self):
        if self.cell_align():
            return self.cell_align() == "c"
        block = self.textCursor().block()
        if self._is_image_block(block):
            return (block.blockFormat().property(IMG_ALIGN) or "") == ""
        f = block.blockFormat()
        return self.paragraph_css("text-align") == "center" if f.property(OPENING) else bool(f.property(CENTERED))

    def is_right(self):
        if self.cell_align():
            return self.cell_align() == "d"
        block = self.textCursor().block()
        if self._is_image_block(block):
            return (block.blockFormat().property(IMG_ALIGN) or "") == "right"
        f = block.blockFormat()
        return self.paragraph_css("text-align") == "right" if f.property(OPENING) else bool(f.property(RIGHTED))

    def toggle_frame(self):
        """Mete en un recuadro los párrafos de la selección (ventana de estado, cartel) o los saca. Solo texto."""
        self.set_frame(None if self.is_framed() else "")

    def set_frame(self, kind, border=None):
        """Los párrafos de la selección en un recuadro del tipo kind (convert.BOX_KINDS, "" el de siempre), o fuera
        de él con None. border: convert.FRAME_BORDERS ("" el del tipo); None conserva el que tenga cada párrafo.
        Vale también en párrafos vacíos para empezar a escribir dentro; un deshacer."""
        cursor, doc = self.textCursor(), self.document()
        first, last = doc.findBlock(cursor.selectionStart()), doc.findBlock(cursor.selectionEnd())
        blocks, block = [], first
        while block.isValid():
            if not block.blockFormat().property(HEADING) and not objects_of(block) and not is_scene_block(block):
                blocks.append(block)
            if block == last:
                break
            block = block.next()
        if not blocks:
            QApplication.beep()
            return
        on, selected = kind is not None, {b.blockNumber() for b in blocks}

        def key_of(other):  # otro tipo o borde vecino es un recuadro aparte, con sus propios márgenes
            if not other.isValid():
                return None
            bf = other.blockFormat()
            if other.blockNumber() in selected:
                return (kind, (bf.property(FRAME_BORDER) or "") if border is None else border) if on else None
            return (bf.property(FRAME_KIND) or "", bf.property(FRAME_BORDER) or "") if bf.property(FRAMED) else None

        # si se pide quitar recuadro y ninguno lo lleva, o ponerlo y ya lo llevan exactamente igual, no-op
        if not on and all(not b.blockFormat().property(FRAMED) for b in blocks):
            return
        if on and all(not b.blockFormat().property(OPENING) and not b.blockFormat().property(HEADING)
                     and b.blockFormat().objectIndex() == -1
                     and frame_format(QTextBlockFormat(b.blockFormat()),
                                      key_of(b.previous()) != key_of(b), key_of(b.next()) != key_of(b),
                                      sub=b.blockFormat().leftMargin() > FRAME_PAD,
                                      kind=kind, border=border) == b.blockFormat()
                     for b in blocks):
            return
        edit = QTextCursor(doc)
        edit.beginEditBlock()
        for block in blocks:
            if on:
                self._unopen(block)
            f = block.blockFormat()
            if on:
                f.clearProperty(HEADING)
                f.clearProperty(LEVEL)
                f.setObjectIndex(-1)  # un elemento de lista sale de ella
                my_key = key_of(block)
                frame_format(f, key_of(block.previous()) != my_key, key_of(block.next()) != my_key,
                             sub=f.leftMargin() > FRAME_PAD, kind=kind, border=border)
            else:
                unframe_format(f)
            if f != block.blockFormat():
                edit.setPosition(block.position())
                edit.setBlockFormat(f)
        self.refit_frames(blocks)  # los vecinos: el recuadro de al lado empieza o acaba ahora en otro sitio
        edit.endEditBlock()
        for block in blocks:
            self.look.rehighlightBlock(block)
        self.viewport().update()

    def set_frame_border(self, border):
        """Cambia el borde (convert.FRAME_BORDERS, "" el del tipo) de todos los párrafos del recuadro del cursor
        (o de los recuadros tocados por la selección), en un solo deshacer."""
        border = border if border in convert.FRAME_BORDERS else ""
        cursor, doc = self.textCursor(), self.document()
        first, last = doc.findBlock(cursor.selectionStart()), doc.findBlock(cursor.selectionEnd())

        def frame_key(other):
            bf = other.blockFormat()
            return (bf.property(FRAME_KIND) or "", bf.property(FRAME_BORDER) or "") if other.isValid() and bf.property(FRAMED) else None

        blocks, seen, block = [], set(), first
        while block.isValid():
            key = frame_key(block)
            if key is not None and block.blockNumber() not in seen:
                start = block
                while frame_key(start.previous()) == key:
                    start = start.previous()
                while frame_key(start) == key:
                    seen.add(start.blockNumber())
                    blocks.append(start)
                    start = start.next()
            if block == last:
                break
            block = block.next()
        if not blocks:
            QApplication.beep()
            return
        if all(convert.style_border(b.blockFormat().property(FRAME_BORDER)) == border for b in blocks):
            return

        def key_of(other):  # el borde nuevo con los colores que ya tenía cada recuadro
            key = frame_key(other)
            return (key[0], convert.with_border(key[1], border)) if other.blockNumber() in seen else key
        edge = list({nb.blockNumber(): nb for b in blocks for nb in (b.previous(), b.next())
                     if frame_key(nb) is not None and nb.blockNumber() not in seen}.values())
        edit = QTextCursor(doc)
        edit.beginEditBlock()
        for b in blocks + edge:
            f = QTextBlockFormat(b.blockFormat())
            my_key = key_of(b)
            frame_format(f, key_of(b.previous()) != my_key, key_of(b.next()) != my_key,
                         sub=f.leftMargin() > FRAME_PAD, border=my_key[1] if b.blockNumber() in seen else None)
            if f != b.blockFormat():
                edit.setPosition(b.position())
                edit.setBlockFormat(f)
        edit.endEditBlock()
        for b in blocks + edge:
            self.look.rehighlightBlock(b)
        self.viewport().update()

    def frame_border(self):
        """Borde del recuadro del cursor (convert.FRAME_BORDERS) o "" si no lleva o usa el del tipo."""
        f = self.textCursor().blockFormat()
        return convert.style_border(f.property(FRAME_BORDER)) if f.property(FRAMED) else ""

    def is_framed(self):
        return bool(self.textCursor().blockFormat().property(FRAMED))

    def change_case(self):
        """Mayús+F3, como Word: la selección pasa de minúsculas a Primera Mayúscula y a MAYÚSCULAS. Conserva
        la cursiva, la negrita y los enlaces de cada letra."""
        cursor = self.textCursor()
        if not cursor.hasSelection():
            cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        text = cursor.selectedText()
        if not text.strip():
            return
        if text == text.lower():
            starts = {m.start() for m in re.finditer(r"(?<![\w'’])\w", text)}
            mapped = (c.upper() if n in starts else c for n, c in enumerate(text))
        elif text == text.upper():
            mapped = (c.lower() for c in text)
        else:
            mapped = (c.upper() for c in text)
        start, end, doc = cursor.selectionStart(), cursor.selectionEnd(), self.document()
        at = start  # posición de Qt: un emoji ocupa dos
        cursor.beginEditBlock()
        try:
            for c, new in zip(text, mapped):
                size = 2 if ord(c) > 0xFFFF else 1
                # «ß» → «SS» o «ﬁ» → «FI» cambiarían el largo: esas letras se quedan como están
                if (new != c and len(new) == 1 and (ord(new) > 0xFFFF) == (size == 2)
                        and doc.characterAt(at) not in (" ", "￼")):
                    one = QTextCursor(doc)
                    one.setPosition(at)
                    one.setPosition(at + size, QTextCursor.MoveMode.KeepAnchor)
                    one.insertText(new, one.charFormat())
                at += size
        finally:
            cursor.endEditBlock()
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(cursor)
