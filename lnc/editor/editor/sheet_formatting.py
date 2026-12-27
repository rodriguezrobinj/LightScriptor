"""Formato de letras y párrafos de la hoja."""

import html
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextCursor, QTextFormat

from lnc.motor import convert

from .document import (
    _insert_marked,
    block_look,
)
from . import formats as _formats
from .formats import (
    BREAK_TAG,
    highlight_ink,
    LINE_BREAK,
    MARKED,
    MONO,
    NAMED_SIZE,
    size_of,
    size_step,
    SIZES,
    STACK,
    STACK_SEP,
    USER_STYLE,
    VOID,
    _attr,
    _name,
    _stack_of,
    _style,
    link_format,
    look_format,
    visual,
)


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
        def change(f, block):
            own = block_look(block)[0].get("size", 1.0) if f.property(NAMED_SIZE) else 1.0  # el de su párrafo
            new = max(-2, min(4, size_step(size_of(f) / own) + step))
            if f.property(NAMED_SIZE):
                f.setProperty(NAMED_SIZE, own * SIZES[new + 2])
            else:
                f.setProperty(QTextFormat.Property.FontSizeAdjustment, new)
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
               or visual(_stack_of(f), block_look(block)[0], f).get("color"))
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
            own = _style(f.property(USER_STYLE) or "").get("color") or visual(_stack_of(f), f=f).get("color")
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
        css_fam = clean_fam(visual(_stack_of(f), block_look(block)[0], f).get("family", ""))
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

    def is_sup(self):
        return self.currentCharFormat().verticalAlignment() == QTextCharFormat.VerticalAlignment.AlignSuperScript

    def is_small_caps(self):
        return self.currentCharFormat().fontCapitalization() == QFont.Capitalization.SmallCaps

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
