"""Resaltado y medidas de tablas de la hoja."""

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat, QTextFormat

from lnc.motor import convert
from lnc.qt import theme
from lnc.qt.qtk import u16

from .changes import Changes, group_changes, mark_changes, original_group, removed_pieces, settle, watch_groups
from .document import (
    _matches,
    block_look,
    block_lines,
    compared,
    deleted_paragraphs,
    format_spans,
    hidden_title,
    is_scene_block,
    objects_of,
    plain_line,
    removed_text,
    source_of,
)
from .formats import (
    _css,
    _stack_of,
    own_look,
    look_format,
    visual,
    BOOK_LOOK,
    FONT_SIZE,
    FRAMED,
    FRAME_BORDER,
    FRAME_KIND,
    HEADING,
    LEVEL,
    MONO,
    NAMED_PARA,
    NAMED_SIZE,
    NOTE,
    size_of,
    size_step,
)
from .heading_style import PX_PER_PT, resolve_heading_color, title_look, title_parts, two_lines
from .table_doc import GAME_BG, GAME_INK, cell_blocks, row_cells, row_start, table_of, table_options

REPAINT_BATCH = 40  # párrafos subrayados por tanda (Look._repaint)


def cell_changes(block, text, firsts=None):
    """(puestos, quitados) del párrafo block de una celda frente a esa celda en la línea con que se cargó su fila
    (la recuerda el primer párrafo de la fila): se marca lo cambiado de cada celda, no la fila entera. None si
    nada."""
    from .raw_table import is_raw_table
    table = table_of(block)
    if is_raw_table(table):
        return None
    cell = table.cellAt(block.position())
    n = next((i for i, c in enumerate(row_cells(table, cell.row())) if c.column() == cell.column()), 0)
    original = compared(row_start(block), firsts)
    olds = convert.table_cells(convert.split_prefix(original)[1]) if original is not None else []
    base = plain_line(olds[n]) if n < len(olds) else None  # celda nueva (o fila nueva): todo puesto
    blocks = cell_blocks(cell)
    index = next((i for i, b in enumerate(blocks) if b == block), 0)
    adds, gone = group_changes(base, [b.text() if b != block else text for b in blocks], index)
    return (adds, gone) if adds or gone else None


def _with_rows(blocks):
    """blocks y, por cada párrafo de una tabla, los de toda su fila: solo el primero sabe si la fila cambió."""
    out = []
    for block in blocks:
        table = table_of(block)
        if table is None:
            out.append(block)
        else:
            out += [b for cell in row_cells(table, table.cellAt(block.position()).row()) for b in cell_blocks(cell)]
    return out

WIDER_THAN_ANY_LINE = 5000  # px


class Look(QSyntaxHighlighter):
    """Aspecto que no se guarda: títulos grandes, notas en gris, separadores escritos y palabras desconocidas
    subrayadas. Solo pinta: no cambia el texto ni entra en deshacer."""

    def __init__(self, document):
        super().__init__(document)
        self.unknown = set()
        self.jobs = {"spell": 0, "changes": 0}  # tanda de repintado en curso de cada cosa (_repaint)
        self.tags = {}
        self.dark = False  # tema oscuro de la hoja: colores de los recuadros como en el EPUB oscuro
        self.box_style = "Sencillo"  # aspecto del recuadro por defecto (convert.BOX_STYLES)
        self.separator_color = ""  # color #rrggbb de los separadores de escena ("" = el del tema)
        self.heading_style = None  # aspecto EPUB de los títulos (heading_style.book_heading_style)
        self.letters = {}  # {bloque: BookStyle.letters} de un EPUB de entrada (_draw_inherited)
        self.toc_sheet = False  # True en la hoja «Contenido» (lista de títulos, no cabeceras de capítulo)
        self.changes = None  # color con que se subraya lo puesto en cada párrafo cambiado; None: no se marca
        self.removed = None  # color de lo quitado, tachado en su sitio (theme.mark_colors)
        self.painting = False  # repintando: el documento avisa de un cambio que no lo es (Sheet.forget)
        self.firsts = {}  # compared: lo aceptado otras veces se sigue viendo como cambio al reabrir
        # Párrafos quitados enteros (deleted_paragraphs): baseline, las líneas con que se compara (las cargadas o,
        # con historial, las del principio); deleted, lo que devuelve deleted_paragraphs
        self.baseline, self.deleted, self.deleted_due = [], {}, False
        document.contentsChange.connect(self.deleted_later)
        watch_groups(self, original_group)

    def rehighlight(self):
        self.painting = True
        try:
            super().rehighlight()
        finally:
            self.painting = False

    def rehighlightBlock(self, block):
        self.painting = True
        try:
            super().rehighlightBlock(block)
        finally:
            self.painting = False

    def show_changes(self, color, removed=None, blocks=None):
        """«Mostrar cambios», como GitHub: fondo del color dado (None lo quita) en lo que se puso frente al original,
        y lo que se quitó tachado sobre fondo removed, donde estaba. blocks: solo esos párrafos (los cambiados, los
        de la vista primero), por tandas; repintar la hoja entera congelaba la ventana segundos."""
        self.changes = color
        self.removed = removed or self.removed
        old, self.deleted = self.deleted, self.deleted_now()
        if blocks is None:
            self.rehighlight()
            return
        doc = self.document()  # y los párrafos con quitados delante, los de antes y los de ahora
        anchors = [doc.findBlockByNumber(n) for n in old.keys() | self.deleted.keys()]
        self.jobs["changes"] += 1
        self._repaint("changes", self.jobs["changes"], _with_rows(blocks) + [b for b in anchors if b.isValid()])

    def deleted_now(self):
        return deleted_paragraphs(self.document(), self.baseline, self.firsts) if self.changes else {}

    def deleted_later(self, *_):
        """Tras cada cambio, una vez: los párrafos quitados se vuelven a buscar al acabar el cambio."""
        if self.changes and not self.deleted_due:
            self.deleted_due = True
            QTimer.singleShot(0, self, self.update_deleted)

    def update_deleted(self):
        """Repinta los párrafos cuyos quitados de delante cambiaron (borrar uno solo repinta el de al lado). Se mira lo
        que cada uno tiene pintado (Changes.deleted), no su número: al volver una ilustración con Ctrl+Z los números
        se corren y el párrafo de al lado seguía con ella tachada."""
        self.deleted_due = False
        self.deleted = self.deleted_now()
        block = self.document().firstBlock()
        while block.isValid():
            data = block.userData()
            painted = data.deleted if isinstance(data, Changes) else None
            if painted != self.deleted.get(block.blockNumber()):
                self.rehighlightBlock(block)
            block = block.next()

    def set_tags(self, tags):
        """Colores de theme.editor_tags del tema actual."""
        self.tags = tags
        self.rehighlight()

    def set_unknown(self, words, changed=None):
        """Palabras que se subrayan. changed: solo se repintan los párrafos con esas (las nuevas o las que dejan
        de estarlo); repintar la hoja entera tardaba 1 s en un capítulo largo. Un conjunto, no una expresión con
        todas: con un libro sin traducir son miles y la ventana se congelaba (Eminence 7)."""
        self.unknown = {w.lower() for w in words}
        if changed is None:
            self.rehighlight()
            return
        changed, blocks = {w.lower() for w in changed}, []
        block = self.document().firstBlock()
        while changed and block.isValid():
            if any(True for _ in _matches(block.text(), changed)):
                blocks.append(block)
            block = block.next()
        self.jobs["spell"] += 1
        self._repaint("spell", self.jobs["spell"], blocks)

    def _repaint(self, kind, job, blocks):
        """Repinta de REPAINT_BATCH en REPAINT_BATCH párrafos y deja respirar a la ventana entre tandas: los ~600
        de un capítulo sin traducir, de golpe, la congelaban 1 s. Una llamada nueva de lo mismo (kind) cancela esta."""
        if job != self.jobs[kind]:
            return
        settle(self.document())  # maquetada entera antes de tocar unos párrafos (ver Sheet.changeEvent)
        for block in blocks[:REPAINT_BATCH]:
            if block.isValid():  # borrado mientras tanto: ya no hay nada que pintar
                self.rehighlightBlock(block)
        if blocks[REPAINT_BATCH:]:
            QTimer.singleShot(0, self, lambda: self._repaint(kind, job, blocks[REPAINT_BATCH:]))  # sin hoja, no corre

    def matches(self, text):
        """Las palabras subrayadas de text, como re.Match."""
        return _matches(text, self.unknown)

    def color(self, tag):
        return QColor(self.tags.get(tag, {}).get("foreground", "#888888"))

    def _highlight_styled_heading(self, block, text, at, look):
        """Aplica al título en la hoja lo que lleva en el EPUB (look: title_look): letra, tamaño, peso, versalitas,
        mayúsculas, color, espaciado y sus tramos .num y .name, en dos líneas; lo elegido en la cinta se respeta."""
        box, _, split = look
        base_pt = self.document().defaultFont().pointSizeF() or float(FONT_SIZE)
        ink = QColor(theme.colors(self.dark)["ink"])
        parts = title_parts(self.heading_style, text) if split else None
        if parts and not parts[0][2]["hidden"] and not two_lines(parts, text):  # en una: con lo que los separa
            parts = [(parts[0][0], parts[1][0], parts[0][2]), parts[1]]
        for start, end, spec in parts or [(0, len(text), {**box, "effective_em": box["size_em"]})]:
            self._draw_title_part(block, at(start), at(end), spec, base_pt, ink)
        if not parts:
            return
        (first, end, num), (name, *_) = parts
        gone = QTextCharFormat()  # lo que el EPUB no escribe: sin ancho y sin color
        gone.setFontPointSize(1)
        gone.setFontLetterSpacingType(QFont.SpacingType.AbsoluteSpacing)
        gone.setFontLetterSpacing(-1)
        gone.setForeground(QColor(0, 0, 0, 0))
        start = first if num["hidden"] else end
        self.setFormat(at(start), at(name) - at(start), gone)
        if end < name and two_lines(parts, text):
            # Un espacio que no cabe en la línea: el nombre pasa a la siguiente, sin un salto en el texto
            wide = QTextCharFormat()
            wide.setFontPointSize(1)
            wide.setFontWordSpacing(WIDER_THAN_ANY_LINE)
            self.setFormat(at(name - 1), at(name) - at(name - 1), wide)

    def _draw_title_part(self, block, start, end, spec, base_pt, ink):
        # lo que su etiqueta (<h1 class="x">) puso a las letras ya está en spec: no es de quien edita
        own = (look_format(visual((), block_look(block)[0])) if block.blockFormat().property(BOOK_LOOK)
               else QTextCharFormat())
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            it += 1
            cf = frag.charFormat()
            a = max(frag.position() - block.position(), start)
            b = min(frag.position() - block.position() + frag.length(), end)
            if a >= b or cf.isImageFormat():
                continue
            piece = QTextCharFormat()
            if spec["letter_spacing"]:  # Qt lo redondea a píxeles enteros: un título largo partía antes que en el EPUB
                piece.setFontHintingPreference(QFont.HintingPreference.PreferNoHinting)
            if not cf.property(MONO) and cf.fontFamilies() == own.fontFamilies() and spec["families"]:
                piece.setFontFamilies(spec["families"])
            pt = base_pt * spec["effective_em"] * size_of(cf) / size_of(own)
            piece.setFontPointSize(max(1.0, pt))
            if cf.fontWeight() == own.fontWeight():
                piece.setFontWeight(spec["weight"])
            if cf.fontItalic() == own.fontItalic():
                piece.setFontItalic(spec["italic"])
            if cf.fontCapitalization() == own.fontCapitalization():
                piece.setFontCapitalization(
                    {"uppercase": QFont.Capitalization.AllUppercase, "lowercase": QFont.Capitalization.AllLowercase}.get(
                        spec["transform"], QFont.Capitalization.SmallCaps if spec["small_caps"]
                        else QFont.Capitalization.MixedCase))
            piece.setFontLetterSpacingType(QFont.SpacingType.AbsoluteSpacing)
            piece.setFontLetterSpacing(spec["letter_spacing"] * pt * PX_PER_PT)
            if cf.foreground() == own.foreground() and not cf.isAnchor():
                piece.setForeground(resolve_heading_color(spec["color"], ink, self.dark))
            self.setFormat(a, b - a, piece)

    def _letters_of(self, block):
        """Lo de letters de un párrafo; uno nuevo, lo del anterior, que es donde se escribirá."""
        while self.letters and source_of(block) is None and block.previous().isValid():
            block = block.previous()
        return self.letters.get(source_of(block)) or {}

    def _draw_inherited(self, block):
        """Negrita, cursiva y color que un párrafo de un EPUB recibe de su <body>, de un <div> o de «p { … }», donde ni
        sus etiquetas ni la cinta dicen otra cosa. Solo pintados, como los títulos: escritos en cada letra, pasarían al
        texto al unir o copiar párrafos."""
        from .raw_table import is_raw_table
        table, fill, look = table_of(block), False, {}
        if table is not None:
            if not is_raw_table(table):  # hecha en el editor: con sus colores
                return
            fill = table.cellAt(block.position()).format().foreground().style() != Qt.BrushStyle.NoBrush
        _css(look, self._letters_of(block if table is None else table.firstCursorPosition().block()))
        if not look:
            return
        para, ink = block_look(block)[0], QColor(theme.colors(self.dark)["ink"])
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            it += 1
            cf, piece = frag.charFormat(), QTextCharFormat()
            own = visual(_stack_of(cf), para, cf)
            if look.get("bold") and "bold" not in own:
                piece.setFontWeight(QFont.Weight.Bold)
            if look.get("italic") and "italic" not in own:
                piece.setFontItalic(True)
            if (look.get("color") and "color" not in own and not fill and not cf.isAnchor()
                    and cf.foreground().style() == Qt.BrushStyle.NoBrush):
                piece.setForeground(resolve_heading_color(look["color"], ink, self.dark))
            if not piece.isEmpty() and not cf.isImageFormat():
                self.setFormat(frag.position() - block.position(), frag.length(), piece)

    def highlightBlock(self, text):
        block = self.currentBlock()
        # setFormat cuenta en UTF-16 y text en caracteres: tras un emoji (dos posiciones) se subrayaba otra cosa
        wide = len(text.encode("utf-16-le")) != 2 * len(text)  # letra a letra en Python era 0,05 s por capítulo

        def at(i):
            return u16(text, i) if wide else i
        styled = None if self.toc_sheet else title_look(self.heading_style, block, self._letters_of(block))
        if styled:
            self._highlight_styled_heading(block, text, at, styled)
        elif (hidden_title(block) or ("",))[0] == "oculto":  # tenue y del tamaño del texto: en la página no se ve
            piece = QTextCharFormat()
            piece.setFontPointSize(self.document().defaultFont().pointSizeF() or float(FONT_SIZE))
            piece.setFontWeight(QFont.Weight.Normal)
            piece.setForeground(QColor(theme.colors(self.dark)["hint"]))
            self.setFormat(0, at(len(text)), piece)
        elif block.blockFormat().property(HEADING) and not own_look(block.blockFormat()):
            # Capítulo grande; subtítulo un punto menor, como Título 1 y Título 2 en Word.
            # Se aplica tramo a tramo para respetar color, resaltado, subrayado, negrita o tamaño elegidos por el usuario.
            subtitle = block.blockFormat().property(LEVEL) not in (None, "Capítulo")
            base_adj = 1 if subtitle else 2
            heading_color = self.color("subheading" if subtitle else "heading")
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                it += 1
                cf = frag.charFormat()
                if cf.isImageFormat():
                    continue
                piece = QTextCharFormat()
                if cf.fontWeight() < QFont.Weight.DemiBold:
                    piece.setFontWeight(QFont.Weight.DemiBold)
                adj = size_step(size_of(cf))
                piece.setProperty(QTextFormat.Property.FontSizeAdjustment, max(-2, min(4, base_adj + adj)))
                if cf.foreground().style() == Qt.BrushStyle.NoBrush and not cf.isAnchor():
                    piece.setForeground(heading_color)
                self.setFormat(frag.position() - block.position(), frag.length(), piece)
        elif is_scene_block(block):
            scene_color = (QColor(self.separator_color)
                           if self.separator_color and QColor(self.separator_color).isValid()
                           else self.color("scene"))
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                it += 1
                cf = frag.charFormat()
                if cf.isImageFormat() or cf.foreground().style() != Qt.BrushStyle.NoBrush or cf.isAnchor():
                    continue
                piece = QTextCharFormat()
                piece.setForeground(scene_color)
                self.setFormat(frag.position() - block.position(), frag.length(), piece)
        elif block.blockFormat().property(FRAMED):
            kind = block.blockFormat().property(FRAME_KIND) or (
                "juego" if self.box_style == "Pantalla de juego" else "")
            style = theme.frame_colors(self.dark).get(kind, {})
            ink = convert.style_colors(block.blockFormat().property(FRAME_BORDER)).get("texto") or style.get("ink")
            f = QTextCharFormat()
            if ink:
                f.setForeground(QColor(ink))
            if kind == "carta":
                f.setFontFamilies(["Georgia", "Times New Roman", "serif"])
                f.setFontItalic(True)
            elif kind == "nota":
                f.setProperty(QTextFormat.Property.FontSizeAdjustment, -1)
            elif kind == "cita":
                f.setFontFamilies(["Georgia", "Times New Roman", "serif"])
                f.setFontItalic(True)
                f.setProperty(QTextFormat.Property.FontSizeAdjustment, 1)
            if not f.isEmpty():
                # Conserva el color explícito (enlace, color elegido) y la letra monoespaciada (<code>)
                it = block.begin()
                while not it.atEnd():
                    frag = it.fragment()
                    it += 1
                    cf = frag.charFormat()
                    if cf.isImageFormat():
                        continue
                    piece = QTextCharFormat(f)
                    if cf.foreground().style() != Qt.BrushStyle.NoBrush:
                        piece.clearForeground()
                    if cf.property(MONO) or cf.fontFamilies():
                        piece.clearProperty(QTextFormat.Property.FontFamilies)
                    if not piece.isEmpty():
                        self.setFormat(frag.position() - block.position(), frag.length(), piece)
        elif self.letters and not block.blockFormat().property(HEADING):
            self._draw_inherited(block)
        named = block.blockFormat().property(NAMED_PARA)
        if named and named.get("named_size") or not styled and own_look(block.blockFormat()):
            size = self.document().defaultFont().pointSizeF()
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                it += 1
                if relative := frag.charFormat().property(NAMED_SIZE):
                    a = frag.position() - block.position()
                    f = QTextCharFormat(self.format(a))
                    f.setFontPointSize(size * relative)
                    self.setFormat(a, frag.length(), f)
        for m in NOTE.finditer(text):
            f = QTextCharFormat(self.format(at(m.start()))) if named or self.letters else QTextCharFormat()
            f.setForeground(self.color("mark"))
            self.setFormat(at(m.start()), at(m.end()) - at(m.start()), f)
        broken = self.color("broken")  # fuera del bucle: se pinta letra a letra
        for m in self.matches(text):
            # Encima de lo que ya tenga (título, nota), por tramos del mismo formato: letra a letra se perdía el
            # ajuste entre letras, la palabra se ensanchaba y el párrafo ganaba una línea al llegar el corrector
            c, end = at(m.start()), at(m.end())
            while c < end:
                base, stop = self.format(c), c + 1
                while stop < end and self.format(stop) == base:
                    stop += 1
                f = QTextCharFormat(base)
                f.setUnderlineStyle(QTextCharFormat.UnderlineStyle.SpellCheckUnderline)
                f.setUnderlineColor(broken)
                self.setFormat(c, stop - c, f)
                c = stop
        original = compared(block, self.firsts)
        # en una tabla la línea es de la fila (su primera celda): se marca celda a celda (cell_changes)
        in_table = table_of(block) is not None
        changed = (self.changes and text.strip() and not objects_of(block) and not in_table
                   and block_lines(block) != [original])
        # quitados enteros (deleted_paragraphs): tachados delante de este o, tras el último, detrás; los unidos a
        # este se comparan con él, y solo se marca la unión
        before, after, joined = (self.deleted.get(block.blockNumber(), ((), (), ())) if self.changes and not in_table
                                 else ((), (), ()))
        def lost(lines):
            return " ¶ ".join(removed_text(line) for line in lines)
        pieces = (removed_pieces(before), removed_pieces(after))
        cell = (cell_changes(block, text, self.firsts) if self.changes and in_table and text.strip()
                and not objects_of(block) else None)
        if cell:
            mark_changes(self, text, cell, at, QColor(self.changes))
        elif (before or after) and (objects_of(block) or not text.strip()):  # una ilustración (o nada): a su lado
            data = block.userData() if isinstance(block.userData(), Changes) else Changes()
            data.gone, data.below, data.pieces = [], lost(after), pieces
            data.above = [(None, "", False, lost(before), self.document().defaultFont(), None)] if before else []
            self.setCurrentBlockUserData(data)
        elif (changed or before or after or joined) and not objects_of(block):
            group, n = original_group(block)
            base = None if original is None else "\n".join([plain_line(original)] + [plain_line(x) for x in joined])
            adds, gone = group_changes(base, [b.text() if b != block else text for b in group], n) if changed \
                else ([], [])
            if changed and not adds and not gone and len(group) == 1 and original is not None and not joined:
                adds = format_spans(original, block_lines(block)[0])  # mismo texto: lo que cambió de formato
            for line in joined:  # el salto de párrafo quitado, tachado donde empieza el unido
                at_join = text.rfind(plain_line(line).strip())
                if at_join > 0:
                    gone.append((at_join, "¶"))
            mark_changes(self, text, (adds, gone), at, QColor(self.changes), lost(before), lost(after), pieces)
        elif isinstance(block.userData(), Changes):
            block.userData().gone, block.userData().above, block.userData().below = [], [], ""
            block.userData().pieces = ([], [])
        if isinstance(block.userData(), Changes):
            block.userData().deleted = self.deleted.get(block.blockNumber()) if self.changes else None
        from .raw_table import is_raw_table
        table = table_of(block)
        if table is not None and is_raw_table(table):
            cell_fg = table.cellAt(block.position()).format().foreground()
            if cell_fg.style() != Qt.BrushStyle.NoBrush:
                it = block.begin()
                while not it.atEnd():
                    frag = it.fragment()
                    it += 1
                    cf = frag.charFormat()
                    if cf.isImageFormat() or cf.foreground().style() != Qt.BrushStyle.NoBrush:
                        continue
                    c, end = frag.position() - block.position(), frag.position() - block.position() + frag.length()
                    while c < end:
                        base, stop = self.format(c), c + 1
                        while stop < end and self.format(stop) == base:
                            stop += 1
                        if base.foreground().style() == Qt.BrushStyle.NoBrush:
                            f = QTextCharFormat(base)
                            f.setForeground(cell_fg)
                            self.setFormat(c, stop - c, f)
                        c = stop
        elif table is not None:
            head, options = table_options(table)
            style = next((o for o in options if o in convert.TABLE_STYLES), "")
            t_ink = convert.table_colors(options).get("texto")
            cell = table.cellAt(block.position())
            is_head = head and cell.row() == 0
            if not t_ink and style != "juego":
                # fondo propio opaco (tablas de Word en PDF): la tinta del tema no se leía encima en oscuro
                bg = cell.format().background()
                if bg.style() != Qt.BrushStyle.NoBrush and bg.color().alpha() == 255:
                    t_ink = (GAME_BG if bg.color().lightnessF() > 0.5 else GAME_INK).name()  # negro o blanco
            if is_head or style in ("compacta", "juego") or t_ink:
                it = block.begin()
                while not it.atEnd():
                    frag = it.fragment()
                    it += 1
                    cf = frag.charFormat()
                    if cf.isImageFormat():
                        continue
                    c = frag.position() - block.position()
                    end = c + frag.length()
                    keep_fg = cf.foreground().style() != Qt.BrushStyle.NoBrush
                    while c < end:
                        base, stop = self.format(c), c + 1
                        while stop < end and self.format(stop) == base:
                            stop += 1
                        f = QTextCharFormat(base)
                        if is_head:
                            f.setFontWeight(QFont.Weight.Bold)
                        if style == "compacta":
                            f.setProperty(QTextFormat.Property.FontSizeAdjustment, -1)
                        if (t_ink or style == "juego") and not keep_fg and base.foreground().style() == Qt.BrushStyle.NoBrush:
                            f.setForeground(QColor(t_ink) if t_ink else GAME_INK)
                        self.setFormat(c, stop - c, f)
                        c = stop
