"""Hoja de edición Qt y resaltado del texto."""

import collections
import contextlib
import difflib


from PySide6.QtCore import QEvent, QMimeData, QUrl, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QTextBlockFormat,
    QTextCursor,
    QTextDocument,
    QTextOption,
    QKeySequence,
)
from PySide6.QtWidgets import QApplication, QTextEdit, QToolTip

from lnc.motor import convert
from lnc.motor.design.qt_model import paragraph_geometry

from .changes import (
    removed_tip,
    settle,
)
from .document import (
    block_look,
    inherited_of,
    shape_format,
    DocumentMixin,
    _canonical,
    _is_text,
    _look_of,
    _qt_align,
    dump,
    flow_changes,
    hidden_title,
    insert_lines,
    load,
    objects_of,
    set_flow,
    source_of,
)
from . import formats
from .formats import (
    BOOK_LOOK,
    CANON,
    CENTERED,
    FONT_SIZE,
    FRAMED,
    HEADING,
    INHERITED,
    LETTERS,
    LEVEL,
    MIME,
    NAMED_PARA,
    OPENING,
    ORIGINAL,
    RIGHTED,
    SPACE,
    VOID,
    VOID_CHAR,
    WHOLE,
    _name,
    _stack_of,
    _wanted,
    relaid,
    visual,
)
from .objects import PictureMixin, _insert_object, _symbol
from .heading_style import title_geometry, title_look
from .paste_tables import html_paste_lines, tsv_paste_lines
from .sheet_drawing import DrawingMixin
from .sheet_editing import EditingMixin
from .sheet_formatting import FormattingMixin
from .sheet_frames import FrameMixin
from .sheet_lists import ListMixin
from .sheet_links import LinkMixin
from .sheet_look import Look
from .sheet_painter import PainterMixin
from .sheet_paragraphs import ParagraphMixin
from .sheet_tables import TableMixin
from .raw_table import is_raw_table, restyled
from .table_doc import canonical_row, table_of


def _own_shape(block):
    """¿Párrafo de texto cuya alineación y márgenes salen de su etiqueta (<p class="x">)? No en un recuadro, una lista o
    centrado con la cinta."""
    f = block.blockFormat()
    return bool(f.property(OPENING)) and _is_text(block) and f.objectIndex() == -1 and not any(
        f.property(p) for p in (FRAMED, CENTERED, RIGHTED))


class Sheet(DrawingMixin, DocumentMixin, PictureMixin, FormattingMixin, ParagraphMixin, FrameMixin, ListMixin,
            LinkMixin, PainterMixin, EditingMixin, TableMixin, QTextEdit):
    """La hoja: un QTextEdit con atajos de Word en español, pegar solo texto de fuera y objetos únicos."""
    command = Signal(str)  # atajos que resuelve la ventana: "link" (Ctrl+Alt+K), "find" (Ctrl+F), "replace" (Ctrl+H)
    stepped = Signal(int, int)  # posición en el historial antes y después de deshacer o rehacer
    released = Signal()    # al soltar el botón izquierdo del ratón en la hoja (brocha de copiar formato)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sheet")
        self.document().setDocumentMargin(48)
        self.look = Look(self.document())
        self.tags, self.unknown = {}, set()  # colores y palabras desconocidas de cada hoja nueva
        self.pictures, self.color = {}, "#888888"
        self.bars, self.bar_color = [], QColor("#2e9d4a")  # párrafos cambiados: barrita en el margen
        self.flags, self.flag_color = [], QColor()  # el color lo pone set_flags, del tema  # marcadores «por revisar»: bandera en el margen
        # Fondo tenue del párrafo del cursor: el original lo recuadra, y en la hoja no se veía dónde se estaba.
        # Del acento del tema, casi transparente: sigue al tema aunque cambie con el editor abierto
        self.mark_current = False  # TextEditor lo enciende
        self.column_drag = None  # (tabla, columna, x) del borde de columna que se arrastra (TableMixin)
        self.column_hover = None  # el cursor del ratón de antes de pasar sobre ese borde, para devolverlo
        self.viewport().setMouseTracking(True)  # el cursor de ensanchar al pasar sobre ese borde
        self.foreign = None  # k -> bytes de la ilustración k si es de otro capítulo, o None (TextEditor), para adopt
        self.cursorPositionChanged.connect(lambda: self.mark_current and self.viewport().update())
        self.origins = {}  # documento -> [(bloque, línea)] tal como se cargó
        self.known = {}  # documento -> {párrafo: (revisión, ¿cambiado?)} de changed_blocks, hasta que cambie
        self.lines_known = {}  # documento -> {párrafo: (revisión, [líneas])} de all_lines, hasta que cambie
        self.halfway = {}  # documento -> {paso de deshacer donde no se para: dónde acaba lo unido} (joined)
        # documento -> lo que heredan sus párrafos (flow_changes) con el CSS cambiado con el editor abierto, y los que
        # han deshecho desde entonces: ahí vuelven las letras de antes (refresh_styles)
        self.restyled, self.outdated = {}, set()
        self.trails, self.last_edit = {}, {}  # documento -> {párrafo: [cómo quedó en cada vuelta]} y el último tocado
        self.trail_hold = False  # lo de la hoja web: sus vueltas las apunta TextEditor.web_trail
        self.paints = collections.deque(maxlen=60)  # últimos repintados (zona, desplazamiento), para diagnose
        self.marks = False  # Vista → «Marcas de formato» (¶): espacios, saltos y anclas a la vista
        self.box_style = "Sencillo"  # aspecto del recuadro por defecto (convert.BOX_STYLES)
        self.separator_color = ""  # color #rrggbb de los separadores de escena ("" = el del tema)
        self.dark = None  # None: se deduce del fondo del tema; TextEditor lo fija al abrir o cambiar tema
        self.indent_rule = ("0", False)  # sangría del libro (document.first_line_indent): TextEditor la fija
        self.indenting = False  # refresh_indents en marcha: su propio paso de deshacer no lo vuelve a llamar
        self.relinking = False  # deshacer, rehacer o relink en marcha: lo que cambia no es una edición
        self.heading_style = None  # aspecto EPUB de los títulos (heading_style.book_heading_style)
        self.heading_styling = False  # refresh_headings en marcha: evita reentrada en undoCommandAdded
        self.set_zoom(100)

    def is_dark(self):
        return (self.palette().color(self.backgroundRole()).lightness() < 128
                if self.dark is None else bool(self.dark))

    def set_content(self, lines, pictures, color="#888888", levels=None, toc_sheet=False, inherited=None, unseen=(),
                    plain_h1=(), letters=None):
        """Hoja nueva con lines; la de antes sigue viva (con su deshacer) para volver con use(). levels: {k:
        tipo de fila} de los títulos; inherited: {k: INHERITED} de un EPUB; letters: Look.letters; unseen: los
        que solo están en su índice (UNSEEN); plain_h1: los que él escribe como <h1> a secas, sea cual sea el tipo de su
        fila (title_tag). Devuelve (documento, aspecto)."""
        quiet, self.quiet = self.quiet, False  # vale para esta carga: tras un error no se queda puesto
        self.pictures.update(pictures)
        self.color = color
        document = QTextDocument(self)
        document.setUseDesignMetrics(True)
        document.setDocumentMargin(48)
        document.setProperty("toc_sheet", bool(toc_sheet))
        document.setProperty("plain_h1", tuple(plain_h1))
        load(document, lines, self.pictures, color, levels, self.indent_rule, inherited, not self.heading_style,
             unseen)
        if self.separator_color:
            self.refresh_separator_objects(document)
        # cada paso de deshacer nuevo (tecla, título, recuadro, pegar…) puede cambiar la sangría de su párrafo o del
        # siguiente y el aspecto de títulos nuevos: se rehace en ese mismo paso. Deshacer y rehacer vuelven con el suyo
        document.undoCommandAdded.connect(lambda: self.edited(document))
        self.origins[document] = list(lines)
        loaded = {}  # cómo se volcaba cada párrafo al cargar -> [(bloque, línea)], para reconocerlo si vuelve
        for k, line in lines:
            if k is not None and not convert.TOKEN.fullmatch(line.strip()):
                loaded.setdefault(_canonical(line), []).append((k, line))
        document.contentsChange.connect(lambda pos, removed, added: self.relink(document, loaded, pos, added))
        self.known[document], self.lines_known[document] = {}, {}
        document.contentsChange.connect(lambda pos, removed, added: self.forget(document, pos, added))
        document.contentsChange.connect(lambda pos, removed, added: self.trail(document, pos))
        # Letra y hoja antes del aspecto: con él puesto, cambiarlas volvía a colorear todo (3 veces al abrir)
        self.setDocument(document)
        document.setDefaultFont(self.book_font())
        if self.zoom_scale != 1:
            self.refresh_indents(document)
        self.refresh_headings(document)
        self.apply_marks(document)  # antes de maquetarla: si no, otra vez
        # Strange Grief 1 (432 párrafos): al llegar las palabras del corrector un párrafo de arriba cambiaba de alto,
        # los de abajo se movían y Qt no volvía a pintar lo visible: huecos con el texto «debajo» hasta mover el
        # divisor. Con cada cambio de alto se pinta la hoja entera
        document.documentLayout().documentSizeChanged.connect(lambda size: self.viewport().update())
        document.documentLayout().update.connect(lambda rect: self.viewport().update())
        look = self.look = Look(document)  # después de cargar: colorea una vez, no párrafo a párrafo
        look.baseline = [line for _, line in lines]
        look.tags = self.tags
        look.dark = self.is_dark()
        look.box_style = self.box_style
        look.separator_color = self.separator_color
        look.heading_style = self.heading_style
        look.toc_sheet = bool(toc_sheet)
        look.letters = letters or {}
        look.set_unknown(self.unknown)
        # Maqueta la hoja entera ya: Qt lo hace a trozos y pintaba con ella a medias. Sin mostrar todavía (el editor
        # que se abre), no: al mostrarse toma su ancho y resizeEvent la maqueta entera otra vez (dos veces, 0,1 s)
        if self.isVisible() and not quiet:
            settle(document)
        # Recién cargados, ningún párrafo ha cambiado: changed_blocks volcaba los 440 de un capítulo al abrirlo para
        # saberlo (0,1 s). Lo que se toque cambia de revisión (o lo olvida forget) y se compara entonces
        known, block = self.known[document], document.firstBlock()
        while block.isValid():
            if block.blockFormat().property(ORIGINAL) is not None:
                known[block.fragmentIndex()] = (block.revision(), False)
            block = block.next()
        self.moveCursor(QTextCursor.MoveOperation.Start)
        return document, look

    def refresh_separator_objects(self, document=None):
        """Repinta los separadores guardados como objeto ([Separador N]) con el color actual: los de texto se dibujan
        aquí; los adornos dibujados vienen ya teñidos en pictures (TextEditor.apply_separator_color los rehace)."""
        document = document or self.document()
        ink = self.separator_color or self.color
        block = document.firstBlock()
        while block.isValid():
            for name in objects_of(block):
                if name.startswith("Separador "):
                    arg = name.split(" ", 1)[1]
                    key = int(arg) if arg.isdigit() else arg
                    raw = self.pictures.get(key)
                    if isinstance(raw, str) and raw:
                        picture = _symbol(raw, ink)
                    elif isinstance(raw, QImage) and not raw.isNull():
                        picture = raw
                    else:
                        continue
                    document.addResource(QTextDocument.ResourceType.ImageResource, QUrl(f"bloque:{arg}"), picture)
            block = block.next()

    def edited(self, document):
        """Un paso nuevo en el deshacer de document: con él van la sangría y el margen de sus títulos."""
        if self.adjusting():
            return
        now = document.availableUndoSteps()
        # sin lo unido que ya no está debajo de este paso (deshecho, o puesto al abrir la hoja)
        self.halfway[document] = {n: end for n, end in self.halfway.get(document, {}).items() if end < now}
        if document in self.outdated & self.restyled.keys():
            self.refresh_styles(document, self.restyled[document])
        self.refresh_indents(document)
        self.refresh_headings(document)

    def adjusting(self):
        """¿Lo que cambia en la hoja es suyo (sangría, título, origen de un párrafo) y no una edición?"""
        return self.indenting or self.heading_styling or self.relinking

    def refresh_indents(self, document=None, ruled=False):
        """La sangría de primera línea de cada párrafo como saldrá en el EPUB (document.first_line_indent), y la
        alineación que hereda en uno de entrada, en el último paso de deshacer: con la regla del libro nueva (ruled: indent_rule) o tras un cambio."""
        document = document or self.document()
        # Con algo por rehacer no se pone (Qt lo borraría): la toma con la próxima edición. Una regla nueva la eligió
        # el usuario y se ve al momento
        if self.adjusting() or document.isRedoAvailable() and not ruled:
            return
        changes = flow_changes(document, *self.indent_rule, headings=not self.heading_style, zoom=self.zoom_scale)
        if not changes:
            return
        fresh = not document.isUndoAvailable() and not document.isRedoAvailable()
        self.indenting = True
        try:
            with self.joined(document) as cursor:
                set_flow(cursor, changes)
        finally:
            self.indenting = False
        if fresh:  # recién cargada: ponerla no es algo que deshacer
            document.clearUndoRedoStacks()

    def refresh_styles(self, document, inherited):
        """Las letras, la alineación, los márgenes y la sangría de cada párrafo con el CSS de ahora (formats.CSS), como
        recién cargados: cambia, o cambia el diseño, con el editor abierto. inherited: el de flow_changes. dump da el
        mismo texto: lo puesto con la cinta sigue."""
        if document.property("toc_sheet"):
            return
        self.restyled[document] = inherited
        if self.adjusting() or document.isRedoAvailable():  # Qt borraría lo que queda por rehacer: con la próxima edición
            self.outdated.add(document)
            return
        self.outdated.discard(document)
        changes, block, last = [], document.firstBlock(), None
        tables = [(table, *restyled(table)) for table in document.rootFrame().childFrames() if is_raw_table(table)]
        cells = {n: f for *_, found in tables for n, f in found.items()}
        while block.isValid():
            f, old = cells.get(block.blockNumber()) or block.blockFormat(), block_look(block)[0]
            was = f.property(INHERITED) or None
            now = inherited.get(source_of(block), last) if (inherited or was) and table_of(block) is None else was
            last = now or last
            if now != was:
                f.setProperty(INHERITED, now) if now else f.clearProperty(INHERITED)
                if _is_text(block) and f.objectIndex() == -1 and not any(f.property(p) for p in (FRAMED, CENTERED, RIGHTED)):
                    f.setAlignment(_qt_align(_look_of(f)[1]))
            new, letters, it = _look_of(f)[0], [], block.begin()
            while not it.atEnd():
                piece = it.fragment()
                g, stack = piece.charFormat(), _stack_of(piece.charFormat())
                it += 1
                if (stack or new != old) and not g.isImageFormat() and (
                        {**visual(stack, new), "sheet": 0} != {**visual(stack, old, g), "sheet": 0}):
                    letters.append((piece.position(), piece.length(), relaid(g, _wanted(g, stack, old), new)))
            if f.property(OPENING) and new != old:
                f.setProperty(LETTERS, new)
                if f.property(NAMED_PARA):
                    f.setProperty(NAMED_PARA, new)
            if letters or f != block.blockFormat():
                changes.append((block, f, letters))
            block = block.next()
        if changes or tables:
            fresh = not document.isUndoAvailable()
            self.heading_styling = True
            try:
                with self.joined(document) as cursor:
                    for table, look, formats_, _ in tables:
                        table.setFormat(look)
                        for cell, dressed in formats_:
                            cell.setFormat(dressed)
                    set_flow(cursor, [(block, f) for block, f, _ in changes])
                    for at, size, g in (letter for _, _, letters in changes for letter in letters):
                        cursor.setPosition(at)
                        cursor.setPosition(at + size, QTextCursor.MoveMode.KeepAnchor)
                        cursor.setCharFormat(g)
            finally:
                self.heading_styling = False
            if fresh:
                document.clearUndoRedoStacks()
        self.refresh_indents(document)
        self.refresh_headings(document, restore=True)

    def refresh_headings(self, document=None, restore=False):
        """Alineación, márgenes e interlineado de títulos y párrafos según el estilo EPUB del libro
        (sin alterar lo que devuelve dump ni añadir pasos de deshacer). restore: también los que ya no lo llevan y los
        párrafos con su etiqueta, como recién cargados (otro CSS, u otro diseño, con el editor abierto)."""
        document = document or self.document()
        # shortcut: con algo por rehacer no se pone, como la sangría (refresh_indents)
        if (not (self.heading_style or restore) or self.adjusting() or document.isRedoAvailable()
                or document.property("toc_sheet")):
            return
        base_pt = self.font().pointSizeF() or FONT_SIZE
        paragraph = (self.heading_style or {}).get("p", {})
        em = base_pt * 96 / 72
        kinds = QTextBlockFormat.LineHeightTypes
        changes = []
        cell = False
        block = document.firstBlock()
        while block.isValid():
            # Durante la inserción Qt aún no reconoce currentTable(), igual que en flow_changes.
            if (edge := document.characterAt(block.position() - 1)) in "\ufdd0\ufdd1":
                cell = edge == "\ufdd0"
            bf = block.blockFormat()
            cur = (bf.alignment(), bf.topMargin(), bf.bottomMargin(), bf.leftMargin(),
                   bf.rightMargin(), bf.textIndent(), bf.lineHeight() or 100)
            want = (*cur[:6], 100)
            minimum = False
            if look := title_look(self.heading_style, block):
                box = look[0]
                side = inherited_of(bf).partition("|")[0]
                align = _qt_align({"align": side if side and not box["aligned"] else box["align"]})
                top, bottom, left, right, tall = title_geometry(self.heading_style, look, block.text(), base_pt)
                indent = 0 if formats.REBUILT or not bf.property(BOOK_LOOK) and not side else cur[5]
                want = (align, top, bottom, left, right, indent, tall)
            elif restore and (bf.property(HEADING) and not objects_of(block) or _own_shape(block)):
                was = shape_format(QTextBlockFormat(bf), block_look(block)[1])
                if not bf.property(HEADING):  # la sangría de un párrafo es cosa de refresh_indents
                    was.setTextIndent(bf.textIndent())
                    was.setLeftMargin(max(was.leftMargin(), -bf.textIndent()))
                want = (was.alignment(), was.topMargin(), was.bottomMargin(), was.leftMargin(),
                        was.rightMargin(), was.textIndent(), 100)
            if (paragraph and not cell and not bf.property(HEADING) and not bf.property(FRAMED)
                    and bf.objectIndex() == -1 and _is_text(block)):
                align, top, bottom, left, right, indent, _ = want
                own = block_look(block)[1] if bf.property(OPENING) or inherited_of(bf) else {}
                if not (bf.property(CENTERED) or bf.property(RIGHTED) or own.get("align")):
                    align = _qt_align(paragraph)
                top, bottom, tall = paragraph_geometry(paragraph, own, em)
                minimum = tall is not None
                want = (align, top, bottom, left, right, indent, tall or 100)
            mode = kinds.MinimumHeight if minimum else kinds.SingleHeight if want[-1] == 100 else kinds.ProportionalHeight
            if cur != want or bf.lineHeightType() != mode.value:
                changes.append((block, want, mode))
            block = block.next()
        if not changes:
            return
        fresh = not document.isUndoAvailable() and not document.isRedoAvailable()
        self.heading_styling = True
        try:
            with self.joined(document) as cursor:
                for block, (align, top_m, bot_m, left_m, right_m, indent, tall), mode in changes:
                    f = block.blockFormat()
                    f.setAlignment(align)
                    f.setTopMargin(top_m)
                    f.setBottomMargin(bot_m)
                    f.setLeftMargin(left_m)
                    f.setRightMargin(right_m)
                    f.setTextIndent(indent)
                    f.setLineHeight(0 if mode == kinds.SingleHeight else tall, mode.value)
                    cursor.setPosition(block.position())
                    cursor.setBlockFormat(f)
        finally:
            self.heading_styling = False
        if fresh:
            document.clearUndoRedoStacks()

    def refresh_picture(self, n, picture, *, restoring=False):
        """Actualiza la miniatura. Al deshacer, Qt ya recuperó el tamaño pero no los píxeles del recurso."""
        self.pictures[n] = picture
        changed = set()
        for document in list(self.origins):
            if restoring:
                document.addResource(QTextDocument.ResourceType.ImageResource, QUrl(f"bloque:{n}"), picture)
                continue
            cursor = None
            block = document.firstBlock()
            while block.isValid():
                if f"Ilustración {n}" in objects_of(block):
                    if cursor is None:
                        cursor = QTextCursor(block)
                        cursor.beginEditBlock()  # también las copias de la ilustración en un solo paso
                    cursor.setPosition(block.position())
                    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
                    cursor.removeSelectedText()
                    _insert_object(cursor, "Ilustración", n, self.pictures, self.color)
                block = block.next()
            if cursor is not None:
                cursor.endEditBlock()
                changed.add(document)
        self.viewport().update()
        return changed

    def set_draft(self, lines, text, levels):
        """Pone text (un borrador de dump) en la hoja, ya cargada con lines, en un solo deshacer: lo de otras veces
        sigue detrás. levels: {k: tipo de fila} de sus títulos. Un párrafo igual conserva su origen y su original;
        uno cambiado en su sitio recuerda el que reemplaza (F7 lo encuentra y «Volver al original» lo deshace); uno
        nuevo toma el origen de la línea vieja de su sitio o la anterior."""
        old = [line for _, line in lines]
        new = [line for line in text.split("\n\n") if line.strip()]
        pairs, originals = [], []
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
            for n in range(j2 - j1):
                if op == "equal" or (op == "replace" and i2 - i1 == j2 - j1):
                    pairs.append((lines[i1 + n][0], new[j1 + n]))
                    originals.append(old[i1 + n])
                    continue
                at = min(i1 + n, i2 - 1) if i2 > i1 else i1 - 1
                pairs.append((lines[at][0] if 0 <= at < len(lines) else None, new[j1 + n]))
                originals.append(None)
        document = self.document()
        changed = old != new and self.set_text(text, pairs, levels, check=False)
        # Con el texto puesto solo falta lo que recuerda cada párrafo, en ese mismo paso: no es otra edición
        self.relinking = changed
        try:
            with self.joined(document) if changed else contextlib.nullcontext(QTextCursor(document)) as cursor:
                cursor.beginEditBlock()
                block, n = document.firstBlock(), 0
                for group in self.all_lines(document):  # una fila de tabla, en el primer párrafo de la fila
                    f, table = block.blockFormat(), table_of(block)
                    if group and not (table is not None and is_raw_table(table)):
                        want = f.property(HEADING) and levels.get(source_of(block)) or f.property(LEVEL)
                        if (f.property(ORIGINAL), f.property(LEVEL)) != (originals[n], want):
                            canon = originals[n] and (canonical_row if table else _canonical)(originals[n])
                            for key, value in ((ORIGINAL, originals[n]), (CANON, canon), (LEVEL, want)):
                                f.clearProperty(key) if value is None else f.setProperty(key, value)
                            cursor.setPosition(block.position())
                            cursor.setBlockFormat(f)
                    block, n = block.next(), n + len(group)
                cursor.endEditBlock()
        finally:
            self.relinking = False

    def use(self, document, look):
        """Muestra otra hoja ya cargada, con el tamaño de letra de ahora."""
        quiet, self.quiet = self.quiet, False
        self.setDocument(document)
        font = self.book_font()
        font_changed = document.defaultFont() != font
        document.setDefaultFont(font)
        self.look = look
        look.heading_style = self.heading_style
        if font_changed:
            self.refresh_indents(document)
        self.refresh_headings(document)
        if font_changed and (self.heading_style or formats.NAMED_LOOK):  # tamaños en puntos: no siguen a la letra
            look.rehighlight()
        self.apply_marks(document)
        if not quiet:  # de paso por Reemplazar todo, no: se maqueta al volver a verla
            settle(document)  # maquetada entera, como al cargarla

    def show_marks(self, on):
        """Marcas de formato, como ¶ de Word: · cada espacio, ° el espacio duro, ↵ el salto de línea, ¶ el final del
        párrafo y # las anclas (id) a las que llegan enlaces. Solo se ven en la hoja."""
        self.marks = bool(on)
        self.apply_marks(self.document())
        settle(self.document())
        self.viewport().update()

    def apply_marks(self, document):
        option = document.defaultTextOption()
        marks = QTextOption.Flag.ShowTabsAndSpaces | QTextOption.Flag.ShowLineAndParagraphSeparators
        flags = option.flags() | marks if self.marks else option.flags() & ~marks
        if flags != option.flags():
            option.setFlags(flags)
            document.setDefaultTextOption(option)

    quiet = False  # la próxima carga (set_content o use) es de paso, por Reemplazar todo: sin maquetarla

    def book_font(self):
        """El zoom viene de la interfaz, la familia del CSS que usan EPUB y Hoja web."""
        font = self.font()
        if families := (self.heading_style or {}).get("p", {}).get("families"):
            font.setFamilies(families)
            font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        return font

    def set_zoom(self, percent):
        self.zoom_scale = percent / 100
        # En la hoja de estilo: la QSS de la ventana (9 pt para todo) pisaría un setFont o la fuente del documento
        self.setStyleSheet(f"QTextEdit#sheet {{ font-size: {FONT_SIZE * percent / 100:.1f}pt; }}")
        self.document().setDefaultFont(self.book_font())
        if self.heading_style and not self.document().property("toc_sheet"):
            self.refresh_indents(self.document())
            self.refresh_headings(self.document())
        if formats.NAMED_LOOK or (self.heading_style and not self.document().property("toc_sheet")):
            self.look.rehighlight()
        self.settle_shown()  # otra letra, otra maquetación: entera

    def undo(self):
        self._step(super().undo)

    def redo(self):
        self._step(super().redo)

    def event(self, event):
        """Al pasar el ratón por una nota, su texto entero (en la hoja puede ser largo); por lo quitado, lo quitado."""
        if event.type() == QEvent.Type.ToolTip and removed_tip(self, event):
            return True
        if event.type() == QEvent.Type.ToolTip:
            if sub_title := self.subtitle_at(self.viewport().mapFromGlobal(event.globalPos())):
                QToolTip.showText(event.globalPos(), f"Subtítulo en el índice: {sub_title}", self)
                return True
            if veiled := self.hidden_title_at(self.viewport().mapFromGlobal(event.globalPos())):
                QToolTip.showText(event.globalPos(), veiled, self)
                return True
            note = self.note_at(self.cursorForPosition(self.viewport().mapFromGlobal(event.globalPos())).position())
            if note:
                QToolTip.showText(event.globalPos(), f"Nota: {note[2]}", self)
                return True
        return super().event(event)

    def keyPressEvent(self, event):
        # Ctrl+Z y Ctrl+Y, a la ventana: con «Todo el libro» deshacen lo de otro capítulo (TextEditor.do)
        if getattr(self, "route_undo", False) and (event.matches(QKeySequence.StandardKey.Undo)
                                                    or event.matches(QKeySequence.StandardKey.Redo)):
            self.command.emit("redo" if event.matches(QKeySequence.StandardKey.Redo) else "undo")
            return
        mods = event.modifiers()
        start = (self.document().revision(), self.document().findBlock(self.textCursor().selectionStart()).blockNumber())
        ctrl, alt = mods & Qt.KeyboardModifier.ControlModifier, mods & Qt.KeyboardModifier.AltModifier
        key = event.key()
        actions = {Qt.Key.Key_K: self.toggle_italic, Qt.Key.Key_I: self.toggle_italic,
                   Qt.Key.Key_N: self.toggle_bold, Qt.Key.Key_B: self.toggle_bold,
                   Qt.Key.Key_T: self.toggle_heading, Qt.Key.Key_J: self.join_next, Qt.Key.Key_E: self.toggle_center,
                   Qt.Key.Key_D: self.toggle_right,
                   Qt.Key.Key_F: lambda: self.command.emit("find"), Qt.Key.Key_H: lambda: self.command.emit("replace")}
        typed = event.text()
        symbols = {Qt.Key.Key_Minus: lambda: self.insert_symbol("—"), Qt.Key.Key_Period: lambda: self.insert_symbol("…"),
                   Qt.Key.Key_Q: lambda: self.wrap("«", "»"), Qt.Key.Key_D: lambda: self.wrap("—", "—")}
        if (typed and typed.isprintable() and not ctrl) or key in (
                Qt.Key.Key_Backspace, Qt.Key.Key_Delete, Qt.Key.Key_Return, Qt.Key.Key_Enter) \
                or event.matches(QKeySequence.StandardKey.Cut) or event.matches(QKeySequence.StandardKey.Paste):
            self.keep_objects_apart()
        self.skip_end_break(key, typed and typed.isprintable() and not ctrl)
        if not mods and key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete) and (self.table_key(key)
                                                                               or self.object_key(key)):
            return
        if ctrl and alt and key == Qt.Key.Key_K:  # como Word en español: Ctrl+K ya es cursiva
            self.command.emit("link")
        elif ctrl and alt and key == Qt.Key.Key_V and not (typed and typed.isprintable()):
            self.paste_plain()  # Ctrl+Mayús+V ya es pegar formato
        elif ctrl and alt and key in symbols and not (typed and typed.isprintable()):
            symbols[key]()  # AltGr es Ctrl+Alt: si escribe un carácter (AltGr+2 = @), se deja escribir
        elif ctrl and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.command.emit("reviewed")
        elif ctrl and not alt and mods & Qt.KeyboardModifier.ShiftModifier and key == Qt.Key.Key_Space:
            self.insert_symbol("\u00a0")  # espacio duro, como Ctrl+Mayús+Espacio en Word
        elif key == Qt.Key.Key_F2:  # como los marcadores de Notepad++: Ctrl+F2 marca o desmarca, F2 va al siguiente
            self.command.emit("toggle_bookmark" if ctrl else "next_bookmark")
        elif key == Qt.Key.Key_F7 and alt:  # como Word: Alt+F7, la siguiente falta de ortografía
            self.command.emit("next_misspelling")
        elif key == Qt.Key.Key_F7:
            self.command.emit("next_change")
        elif key == Qt.Key.Key_F8:
            self.command.emit("next_issue")
        elif key == Qt.Key.Key_F9:
            self.command.emit("nav")
        elif key == Qt.Key.Key_F11:
            self.command.emit("focus")
        elif key == Qt.Key.Key_F12 and ctrl and mods & Qt.KeyboardModifier.ShiftModifier:
            self.command.emit("diagnose")
        elif ctrl and not alt and key in (Qt.Key.Key_Equal, Qt.Key.Key_Plus) and mods & Qt.KeyboardModifier.ShiftModifier:
            self.toggle_sup()  # Ctrl+Mayús+= de Word; en el teclado español «=» es Mayús+0
        elif ctrl and not alt and key == Qt.Key.Key_Equal:
            self.toggle_sub()  # Ctrl+= de Word
        elif ctrl and not alt and key in (Qt.Key.Key_Greater, Qt.Key.Key_Less):
            self.grow_font(1 if key == Qt.Key.Key_Greater else -1)  # Ctrl+Mayús+> y < de Word
        elif ctrl and not alt and mods & Qt.KeyboardModifier.ShiftModifier and key == Qt.Key.Key_C:
            self.command.emit("copy_format")  # Ctrl+Mayús+C: copiar formato
        elif ctrl and not alt and mods & Qt.KeyboardModifier.ShiftModifier and key == Qt.Key.Key_V:
            self.command.emit("paste_format")  # Ctrl+Mayús+V: pegar formato
        elif ctrl and not alt and key == Qt.Key.Key_S:
            self.toggle_underline()  # Ctrl+S de Word en español
        elif ctrl and not alt and key in actions:
            actions[key]()
        elif key == Qt.Key.Key_F3 and mods & Qt.KeyboardModifier.ShiftModifier:
            self.change_case()
        elif key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab) and not ctrl and table_of(self.textCursor().block()):
            self.next_cell(back=key == Qt.Key.Key_Backtab)  # como en Word: de celda en celda
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and mods & Qt.KeyboardModifier.ShiftModifier:
            self.insert_line_break()  # Mayús+Intro: nueva línea en el mismo párrafo (<br/>)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.split_here()
            self.refit_typed(start)
        elif ((not mods and self.joins_blocks(key)) or (event.matches(QKeySequence.StandardKey.Cut)
                                                         and self.joins_blocks())):
            if self.isReadOnly() or not self.textCursor().hasSelection():
                with self.lists_joined():  # solo entonces: los Retroceso sueltos siguen juntándose en un deshacer
                    super().keyPressEvent(event)
            elif event.matches(QKeySequence.StandardKey.Cut):
                self.cut()
            elif key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete) or typed.isprintable() and typed:
                self.replace_paragraphs(typed if typed.isprintable() else "")
            else:  # Inicio, flechas: solo mueven el cursor
                super().keyPressEvent(event)
            self.refit_typed(start)
        else:
            super().keyPressEvent(event)
            if not (event.matches(QKeySequence.StandardKey.Undo) or event.matches(QKeySequence.StandardKey.Redo)):
                self.refit_typed(start)

    def skip_end_break(self, key, writes):
        """El cursor salta el <br/> final, que no se ve: Retroceso y Supr borraban solo él (la tecla no hacía nada a la
        vista) y lo escrito detrás tomaba su formato."""
        cursor = self.textCursor()
        back = bool(writes) or key == Qt.Key.Key_Backspace
        if cursor.hasSelection() or not (back or key == Qt.Key.Key_Delete):
            return
        at = cursor.position() - back
        after = QTextCursor(cursor)
        after.setPosition(min(at + 1, self.document().characterCount() - 1))  # charFormat es el de la letra de antes
        if (self.document().characterAt(at) != VOID_CHAR
                or _name(after.charFormat().property(VOID) or "") != "br"):
            return
        f = self.currentCharFormat()  # la negrita recién puesta con la cinta sigue
        f.clearProperty(VOID)
        cursor.setPosition(at if back else at + 1)
        self.setTextCursor(cursor)
        self.setCurrentCharFormat(f)

    def refit_typed(self, start):
        """Tras una tecla que parte, junta, pega o borra párrafos: los bordes de los recuadros de alrededor
        (Intro dentro de uno copiaba el margen de abajo del último y dejaba un hueco dentro), en el mismo deshacer.
        start: (revisión del documento, primer bloque tocado) de antes de la tecla."""
        revision, first = start
        doc = self.document()
        if doc.revision() == revision:
            return
        last = self.textCursor().block().blockNumber()
        blocks = [doc.findBlockByNumber(n) for n in range(min(first, last), max(first, last) + 1)]
        self.refit_frames([b for b in blocks if b.isValid()], join=True)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self.released.emit()

    def cut(self):
        self.keep_objects_apart()
        if self.joins_blocks() and not self.isReadOnly():
            self.copy()
            self.replace_paragraphs()
        else:
            super().cut()

    # Portapapeles
    def createMimeDataFromSelection(self):
        cursor = self.textCursor()
        copy = QTextDocument()
        QTextCursor(copy).insertFragment(cursor.selection())
        mime = QMimeData()
        mime.setText(cursor.selection().toPlainText().replace("￼", "").replace(" ", "\n"))
        mime.setData(MIME, dump(copy).encode("utf-8"))
        if cursor.selectedText().endswith("\u2029"):  # dump no guarda el último salto
            mime.setData(WHOLE, b"1")
        # La imagen, para pegarla fuera (Paint, historial de Windows): solo con el texto salía vacía. Dentro de la
        # hoja manda MIME, así que no se duplica
        block = copy.firstBlock()
        while block.isValid() and not mime.hasImage():
            for name in objects_of(block):
                n = name.split()[1]
                picture = self.pictures.get(int(n) if n.isdigit() else n)
                if isinstance(picture, QImage) and not picture.isNull():
                    mime.setImageData(picture)
                    break
            block = block.next()
        return mime

    def canInsertFromMimeData(self, source):
        return source.hasFormat(MIME) or source.hasHtml() or source.hasText() or source.hasImage() or source.hasUrls()

    def insertFromMimeData(self, source, *, plain=False):
        """Conserva el formato de la hoja y reconoce tablas de HTML y de texto tabulado."""
        self.keep_objects_apart()
        raw, objects = False, True
        if source.hasFormat(MIME):
            present = self.objects()
            lines = [self.adopt(line) for line in bytes(source.data(MIME)).decode("utf-8").split("\n\n")
                     if not ((m := convert.object_match(line)) and m[0][1:-1] in present)]
        elif source.hasHtml():
            lines, objects = html_paste_lines(source.html()), False
        else:
            text = source.text()
            lines = [] if plain else tsv_paste_lines(text)
            if not lines:
                lines, raw = [line.strip() for line in text.splitlines() if line.strip()], True
        if not source.hasFormat(MIME) and (not lines or source.hasUrls()):
            pictures = self.pasted_pictures(source)
            if pictures:
                group = self.textCursor()
                group.beginEditBlock()  # varias imágenes: un solo Ctrl+Z
                for data in pictures:
                    self.insert_picture(data)
                group.endEditBlock()
                return
        if not lines:
            return
        cursor = self.textCursor()
        cursor.beginEditBlock()
        cursor.removeSelectedText()
        whole = source.hasFormat(WHOLE)
        objects_only = all(convert.object_match(line) for line in lines)
        if objects_only and not cursor.atBlockStart():  # una ilustración soltada en medio de un párrafo: tras él
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            whole = False
        before = whole and cursor.atBlockStart() and cursor.block().previous().isValid()
        if before:  # párrafos enteros al principio de uno: tras el de arriba, y este queda como estaba
            cursor.movePosition(QTextCursor.MoveOperation.PreviousCharacter)
            lines = [""] + lines  # el primero, en un párrafo nuevo
        k = self.current_source(cursor.block())
        insert_lines(cursor, [(k, line) for line in lines], self.pictures, raw=raw, color=self.color,
                     objects=objects)
        if before:
            cursor.movePosition(QTextCursor.MoveOperation.NextBlock)
        elif whole:  # en medio de un párrafo: lo que sigue va en el suyo, no pegado al último
            cursor.insertBlock()
        self.join_lists(self.document(), cursor.position())  # lo pegado encima pudo dejar dos listas pegadas
        cursor.endEditBlock()
        self.setTextCursor(cursor)

    def paste_plain(self):
        """Pegar sin formato (Ctrl+Alt+V): solo el texto del portapapeles, sin cursiva, colores ni enlaces de
        Word o la web; cada línea, un párrafo."""
        text = QApplication.clipboard().text()
        if not text.strip():
            QApplication.beep()
            return
        mime = QMimeData()
        mime.setText(text)
        self.insertFromMimeData(mime, plain=True)
