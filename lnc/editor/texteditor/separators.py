"""«Analizar…» de separadores del editor: detecta separadores actuales y párrafos candidatos en todo el libro,
los agrupa por variante y aplica en bloque la decisión del usuario (separador o párrafo)."""

import html
import re
import unicodedata
from dataclasses import dataclass, field

import shiboken6
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QKeySequence, QPixmap, QShortcut, QTextDocument
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from lnc.editor import editor
from lnc.motor import convert
from lnc.qt import theme
from lnc.qt.qtk import Dialog
from lnc.qt.qtk import button as _button, label as _label, row as _row


# Diálogos silenciosos o reacciones sueltas frecuentes en novelas ligeras: no proponerlos solos como separador
_SILENT_DIALOGUE = re.compile(
    r"^(?:[—–-]\s*[….\?!¿¡\s]+|[«「『\"“'‘]\s*[….\?!¿¡\s]+[»」』\"”'’]|[\(\[]\s*[….\?!¿¡\s]+[\)\]]|[….\?!¿¡]+)$"
)
# Puntos espaciados (". . .") o largos ("......"): sí suelen usarse como separador de escena
_SPACED_DOTS = re.compile(r"^(?:\.\s+){2,}\.$|^\.{5,}$")
# Símbolos decorativos que bastan incluso solos (un único carácter) para proponer separador
_ORNAMENT_CHARS = frozenset("~*＊※❖✦✧★☆◆◇●○■□♦♢◈•·◎◯♠♣♥♤♧♡◊⌘⁂❦❧✿❀❁❄✽✾❋§†‡∞°º¤ø")
_DECOR_ART_CHARS = _ORNAMENT_CHARS | frozenset("-–—_=+─━═▬/\\|")
# Patrones clásicos con letras/cifras cortas (oOo, o0o, xXx, ~o~, -o-, o o o, 000, xxx)
_CLASSIC_WORD_SEP = re.compile(
    # una letra por vuelta: con «[oOxX0]+» dentro del grupo repetido, «000…0!» tardaba exponencial (ReDoS)
    r"^[\s\-–—_~*=+·•・.:/\\|<>«»\[\]【】()]*(?:[oOxX0][\s\-–—_~*=+·•・.:/\\|<>«»\[\]【】()]*)+$"
)
# Adorno simétrico que envuelve un texto corto ("=== Cambio ===", "~ FIN ~", "— ❖ —", "--- o ---")
_WRAPPED_SEP = re.compile(
    r"^([\-–—_~*=+·•・/\\|─━═▬❖✦✧★☆◆◇●○■□♦♢※✿❀❄❦⁂#]{1,12})\s*(.{1,24}?)\s*\1$"
)
# Diálogo español normal: raya seguida de letra o signo de apertura
DRAWN_TIP = ("Un adorno dibujado del original es siempre separador: su aspecto (el dibujo, un icono o el del estilo) "
             "se elige en «Diseño → Separadores»")
_DIALOGUE_START = re.compile(r"^[—–-]\s*[¿¡«\"“'‘A-Za-zÁÉÍÓÚÜÑáéíóúüñ]")
_SENTENCE_END = (".", "?", "!", ":", ",", ";", "»", "”", '"')


@dataclass
class Occurrence:
    """Una aparición concreta (separador o párrafo) dentro de un capítulo."""
    section: tuple          # (start, end) de la sección en TextEditor.sections
    chapter: str            # título visible del capítulo
    block_num: int | None   # índice QTextBlock si la sección ya estaba abierta; None si viene de book.blocks
    source_k: int | None    # índice del bloque en book.blocks (si existe)
    page: int               # página aproximada del original
    is_separator: bool      # True si actualmente se trata como separador de escena
    raw_line: str           # línea actual de section_text
    markup_body: str        # contenido sin prefijo de bloque (conserva <i>/<b> si había)
    plain: str              # texto plano visible
    key: str                # clave normalizada de variante (" ".join(plain.split()))
    before: str = ""        # párrafo anterior para vista previa en contexto
    after: str = ""         # párrafo siguiente para vista previa en contexto
    centered: bool = False  # True si el párrafo va centrado
    image: bytes = b""      # adorno dibujado (separador con imagen): sus bytes, para la vista previa


@dataclass
class Variant:
    """Agrupación de todas las apariciones con la misma forma textual."""
    key: str
    reason: str
    occurrences: list = field(default_factory=list)
    decision: str | None = None  # "separator" | "paragraph" | None (sin cambios en variantes mixtas)
    label: str = ""              # nombre visible si no es el texto (adorno dibujado)
    image: bytes = b""           # adorno dibujado: siempre separador, su aspecto se elige en «Diseño → Separadores»

    @property
    def sep_count(self):
        return sum(1 for o in self.occurrences if o.is_separator)

    @property
    def para_count(self):
        return len(self.occurrences) - self.sep_count

    @property
    def current_role(self):
        """'separator', 'paragraph' o 'mixed' según el estado actual de sus apariciones."""
        seps = self.sep_count
        if seps == len(self.occurrences):
            return "separator"
        if seps == 0:
            return "paragraph"
        return "mixed"

    @property
    def initial_decision(self):
        role = self.current_role
        return None if role == "mixed" else role

    def pending_changes(self):
        """Cuántas apariciones cambiarán con la decisión elegida."""
        if self.decision not in ("separator", "paragraph"):
            return 0
        want_sep = self.decision == "separator"
        return sum(1 for o in self.occurrences if o.is_separator != want_sep)

    def chapters_count(self):
        return len({o.section for o in self.occurrences})


def normalize_variant(plain):
    """Clave comparable de variante: conserva espacios internos como uno solo y distingue «***» de «* * *»."""
    return " ".join((plain or "").replace("\ufffc", "").split())


def classify_candidate(plain, centered=False):
    """Motivo en español si un párrafo parece posible separador de escena, o '' si parece texto normal."""
    norm = normalize_variant(plain)
    if not norm:
        return ""
    compact = "".join(norm.split())
    if not compact:
        return ""
    # Ya está hecho solo de símbolos de separador (p. ej. <p>* * *</p> o <center>***</center>)
    if convert.SCENE_BREAK.fullmatch(norm.replace("・", "")):
        return "Símbolos de separador (actualmente párrafo)"
    has_alnum = any(ch.isalnum() for ch in norm)
    if not has_alnum:
        if len(norm) > 120:
            return ""
        if _SPACED_DOTS.fullmatch(norm):
            return "Puntos espaciados o largos"
        if _SILENT_DIALOGUE.fullmatch(norm):
            return "Puntos centrados" if centered and norm in ("...", "…") else ""
        if len(compact) == 1:
            ch = compact[0]
            if ch in _ORNAMENT_CHARS or unicodedata.category(ch) == "So":
                return "Adorno o símbolo suelto"
            return ""
        return "Símbolos o rayas sin letras"
    if len(norm) > 40:
        return ""
    if len(compact) >= 3 and _CLASSIC_WORD_SEP.fullmatch(norm):
        return "Adorno corto de separador"
    if m := _WRAPPED_SEP.fullmatch(norm):
        wrapper, inner = m.group(1), m.group(2).strip()
        single_dash = len(wrapper) == 1 and wrapper in "-–—"
        if inner and len(inner.split()) <= 3 and not any(c in inner for c in "¿¡?!;"):
            if not single_dash or centered or not any(ch.isalpha() for ch in inner):
                return "Texto corto entre símbolos"
    # Arte tipográfico con algún carácter alfanumérico suelto (p. ej. «°º¤ø,¸¸,ø¤º°»)
    decor = sum(1 for c in compact if c in _DECOR_ART_CHARS or unicodedata.category(c) == "So")
    non_alnum = sum(1 for c in compact if not c.isalnum())
    if (decor >= 3 and non_alnum * 10 >= len(compact) * 6 and not any(c in norm for c in "¿¡")
            and not _DIALOGUE_START.match(norm)):
        return "Línea decorativa con símbolos"
    # Línea corta centrada con adorno Unicode (sin diálogo ni frase terminada)
    if (centered and len(norm) <= 30 and len(norm.split()) <= 4 and not _DIALOGUE_START.match(norm)
            and not norm.endswith(_SENTENCE_END)
            and any(c in _ORNAMENT_CHARS or unicodedata.category(c) == "So" for c in compact)):
        return "Línea corta centrada con adorno"
    return ""


def _is_centered_repeated_candidate(plain, centered):
    """Párrafo corto centrado sin puntuación de frase que puede ser separador si se repite en el libro."""
    norm = normalize_variant(plain)
    if not centered or not norm or len(norm) > 30 or len(norm.split()) > 4:
        return False
    if _DIALOGUE_START.match(norm) or norm.endswith(_SENTENCE_END):
        return False
    if any(c in norm for c in "¿¡"):
        return False
    return True


def _snippet(text, limit=180):
    clean = " ".join((text or "").replace("\ufffc", "").split())
    return clean if len(clean) <= limit else clean[:limit].rstrip() + "…"


def _drawn_entry(blk, k, block_num):
    """Entrada de un separador dibujado (un adorno con imagen): se agrupa por su dibujo y no cambia a párrafo."""
    return {"eligible": True, "is_separator": True, "block_num": block_num, "source_k": k, "page": blk.page,
            "raw_line": f"[Separador {k}]", "markup_body": "", "plain": "", "image": blk.image,
            "key": "dibujo:" + convert.image_key(blk.image), "centered": True, "has_rich_ref": False,
            "ctx": "[Adorno dibujado]"}


def _section_items(ed, title, start, end):
    """Recorre una sección (hoja abierta o bloques del libro) y devuelve (entradas, separadores_de_imagen).
    Cada entrada es un dict con datos del bloque; los que no son convertibles van con eligible=False solo para contexto."""
    book = ed.app.book
    entries, image_breaks = [], 0
    page_data = ed.pages.get((start, end))
    if page_data is not None:
        doc = page_data["doc"]
        block = doc.firstBlock()
        while block.isValid():
            if editor.table_of(block) is not None:
                # Las celdas de tabla no son separadores ni deben partirse
                tbl = editor.table_of(block)
                entries.append({"eligible": False, "ctx": "[Tabla]"})
                while block.isValid() and editor.table_of(block) == tbl:
                    block = block.next()
                continue
            bnum = block.blockNumber()
            objs = editor.objects_of(block)
            k = editor.source_of(block)
            page_num = book.blocks[k].page if k is not None and 0 <= k < len(book.blocks) else (
                book.blocks[start].page if 0 <= start < len(book.blocks) else 1)
            if objs:
                plain_extra = block.text().replace("\ufffc", "").strip()
                if len(objs) == 1 and objs[0].startswith("Separador ") and not plain_extra:
                    arg = objs[0].split(" ", 1)[1]
                    if arg.isdigit() and 0 <= int(arg) < len(book.blocks):
                        blk = book.blocks[int(arg)]
                        if blk.image:
                            image_breaks += 1
                            entries.append(_drawn_entry(blk, int(arg), bnum))
                        else:
                            markup_body = convert.line_unescape(blk.html).strip() or "* * *"
                            plain = convert._plain(blk).strip() or "* * *"
                            entries.append({
                                "eligible": True, "is_separator": True, "block_num": bnum, "source_k": int(arg),
                                "page": blk.page, "raw_line": f"[Separador {arg}]", "markup_body": markup_body,
                                "plain": plain, "key": normalize_variant(plain), "centered": True,
                                "has_rich_ref": False, "ctx": plain,
                            })
                    else:
                        image_breaks += 1
                        entries.append({"eligible": False, "ctx": "[Separador dibujado]"})
                else:
                    entries.append({"eligible": False, "ctx": "[Ilustración]"})
                block = block.next()
                continue
            f = block.blockFormat()
            lines = editor.block_lines(block)
            raw_line = lines[0] if lines else ""
            plain = block.text().replace("\ufffc", "").strip()
            if not plain or not raw_line:
                block = block.next()
                continue
            if (f.property(editor.HEADING) or editor.is_heading_line(raw_line) or f.property(editor.FRAMED)
                    or block.textList() is not None or convert.RULE_LINE.fullmatch(raw_line.strip())
                    or convert.is_raw_table(raw_line)):
                entries.append({"eligible": False, "ctx": plain})
                block = block.next()
                continue
            is_sep = editor.is_scene_block(block)
            _, body = convert.split_prefix(raw_line)
            markup_body = body.strip()
            centered = bool(f.property(editor.CENTERED)) or (
                bool(f.property(editor.OPENING)) and editor.block_look(block)[1].get("align") == "center")
            has_rich_ref = bool(convert.NOTE_MARK.search(markup_body) or "<a " in markup_body)
            entries.append({
                "eligible": True, "is_separator": is_sep, "block_num": bnum, "source_k": k, "page": page_num,
                "raw_line": raw_line, "markup_body": markup_body, "plain": plain,
                "key": normalize_variant(plain), "centered": centered, "has_rich_ref": has_rich_ref,
                "ctx": plain,
            })
            block = block.next()
        return entries, image_breaks

    # Sección sin abrir: leer directo de book.blocks sin construir QTextDocument
    for k in range(start, end):
        blk = book.blocks[k]
        if blk.kind == "image":
            entries.append({"eligible": False, "ctx": "[Ilustración]"})
            continue
        if blk.kind == "heading":
            entries.append({"eligible": False, "ctx": convert._plain(blk).strip()})
            continue
        if blk.kind == "break":
            if convert.is_rule(blk):
                entries.append({"eligible": False, "ctx": "———"})
            elif blk.image:
                image_breaks += 1
                entries.append(_drawn_entry(blk, k, None))
            else:
                markup_body = convert.line_unescape(blk.html).strip() or "* * *"
                plain = convert._plain(blk).strip() or "* * *"
                entries.append({
                    "eligible": True, "is_separator": True, "block_num": None, "source_k": k, "page": blk.page,
                    "raw_line": f"[Separador {k}]", "markup_body": markup_body, "plain": plain,
                    "key": normalize_variant(plain), "centered": True, "has_rich_ref": False, "ctx": plain,
                })
            continue
        # Párrafo normal
        if (blk.align.startswith(("frame", "table", "list-")) or convert.is_raw_table(blk)
                or (blk.opening and convert.OPENING.match(blk.opening)
                    and convert.OPENING.match(blk.opening)[1].lower() in (*convert.HEADING_TAGS, "li", "table"))):
            entries.append({"eligible": False, "ctx": convert._plain(blk).strip()})
            continue
        plain = convert._plain(blk).strip()
        if not plain:
            continue
        raw_line = convert._line(blk, k)
        _, body = convert.split_prefix(raw_line)
        markup_body = body.strip()
        centered = blk.align == "center" or (
            bool(blk.opening) and editor.paragraph_look(blk.opening)[1].get("align") == "center")
        has_rich_ref = bool(convert.NOTE.search(blk.html) or "<a " in blk.html)
        entries.append({
            "eligible": True, "is_separator": False, "block_num": None, "source_k": k, "page": blk.page,
            "raw_line": raw_line, "markup_body": markup_body, "plain": plain,
            "key": normalize_variant(plain), "centered": centered, "has_rich_ref": has_rich_ref,
            "ctx": plain,
        })
    return entries, image_breaks


def analyze_book(ed, extra_keys=()):
    """Analiza todos los capítulos del libro y devuelve un diccionario con:
    - variants: [Variant] ordenadas (mixtas, candidatas a separador, separadores existentes)
    - image_breaks: n.º de separadores con imagen (no convertibles a texto)
    - cursor_info: datos del párrafo bajo el cursor (o None si no aplica)."""
    extra = {normalize_variant(k) for k in extra_keys if normalize_variant(k)}
    all_sections = []
    image_breaks = 0
    centered_counts = {}
    for title, start, end, _ in ed.sections:
        if start < 0:
            continue
        entries, imgs = _section_items(ed, title, start, end)
        image_breaks += imgs
        all_sections.append((title, (start, end), entries))
        for item in entries:
            if item["eligible"] and not item["is_separator"] and not item["has_rich_ref"]:
                if _is_centered_repeated_candidate(item["plain"], item["centered"]):
                    centered_counts[item["key"]] = centered_counts.get(item["key"], 0) + 1

    # Datos del bloque donde está el cursor actualmente en la hoja
    cursor_info = None
    if ed.current and ed.current[0] >= 0:
        cur_block = ed.sheet.textCursor().block()
        cur_num = cur_block.blockNumber()
        for _, section, entries in all_sections:
            if section == ed.current:
                for item in entries:
                    if item["eligible"] and item["block_num"] == cur_num and item["key"]:
                        cursor_info = {
                            "section": section, "block_num": cur_num, "key": item["key"],
                            "plain": item["plain"], "is_separator": item["is_separator"],
                            "has_rich_ref": item["has_rich_ref"],
                        }
                break

    # Primero reunir qué claves entran en el análisis (separadores existentes, candidatas o extra_keys)
    reasons = {}
    for _, _, entries in all_sections:
        for item in entries:
            if not item["eligible"] or not item["key"]:
                continue
            key = item["key"]
            if item.get("image"):
                reasons.setdefault(key, "Adorno dibujado del original")
                continue
            if item["is_separator"]:
                reasons.setdefault(key, "Separador actual del libro")
                continue
            if item["has_rich_ref"] and key not in extra:
                continue
            if key in extra:
                reasons.setdefault(key, "Añadido desde el cursor")
                continue
            why = classify_candidate(item["plain"], item["centered"])
            if not why and centered_counts.get(key, 0) >= 2 and _is_centered_repeated_candidate(item["plain"], item["centered"]):
                why = "Línea corta centrada repetida"
            if why:
                reasons[key] = why

    # Reunir TODAS las apariciones de cada clave seleccionada (también si una está como separador y otra como párrafo)
    grouped = {key: Variant(key=key, reason=why) for key, why in reasons.items()}
    drawn = 0  # los adornos dibujados se nombran por orden de aparición: «Adorno dibujado 1», «2»…
    for title, section, entries in all_sections:
        for idx, item in enumerate(entries):
            if not item["eligible"] or item["key"] not in grouped:
                continue
            if item["has_rich_ref"] and not item["is_separator"] and item["key"] not in extra:
                continue
            before = entries[idx - 1]["ctx"] if idx > 0 else ""
            after = entries[idx + 1]["ctx"] if idx + 1 < len(entries) else ""
            var = grouped[item["key"]]
            if item.get("image") and not var.image:
                drawn += 1
                var.image, var.label = item["image"], f"Adorno dibujado {drawn}"
            var.occurrences.append(Occurrence(
                section=section, chapter=title, block_num=item["block_num"], source_k=item["source_k"],
                page=item["page"], is_separator=item["is_separator"], raw_line=item["raw_line"],
                markup_body=item["markup_body"], plain=item["plain"], key=item["key"],
                before=before, after=after, centered=item["centered"], image=item.get("image", b""),
            ))

    variants = [v for v in grouped.values() if v.occurrences]
    for v in variants:
        v.decision = v.initial_decision

    # Orden: mixtas primero, luego párrafos candidatos (más repetidos antes), luego separadores existentes
    order = {"mixed": 0, "paragraph": 1, "separator": 2}
    variants.sort(key=lambda v: (order[v.current_role], -len(v.occurrences), v.key))
    if cursor_info is not None:
        cursor_info["in_list"] = cursor_info["key"] in grouped
    return {"variants": variants, "image_breaks": image_breaks, "cursor": cursor_info}


def _separator_line_for(body):
    """Línea de section_text para un separador con el contenido body."""
    clean = convert._single_line_separator(body)
    if not clean:
        return "* * *"
    if "<" not in clean and "&lt;" not in clean and convert.SCENE_BREAK.fullmatch(clean):
        return clean
    return f"{convert.BREAK}{clean}"


def _convert_block(sheet, edit, block, want_separator, occ):
    """Convierte block dentro de un edit block activo de sheet al rol elegido conservando SOURCE/ORIGINAL/CANON."""
    from PySide6.QtGui import QTextBlockFormat, QTextCursor
    old_f = block.blockFormat()
    source = old_f.property(editor.SOURCE)
    original = editor.original_of(block)
    canon = old_f.property(editor.CANON)

    edit.setPosition(block.position())
    edit.setPosition(block.position() + block.length() - 1, QTextCursor.MoveMode.KeepAnchor)
    edit.removeSelectedText()

    f = QTextBlockFormat()
    f.setBottomMargin(editor.SPACE)
    f.setObjectIndex(-1)
    if source is not None:
        f.setProperty(editor.SOURCE, source)
    if original is not None:
        f.setProperty(editor.ORIGINAL, original)
    if canon is not None:
        f.setProperty(editor.CANON, canon)

    if want_separator:
        # Si el bloque se cargó como [Separador N] y su recurso sigue disponible, restaurar el objeto exacto
        orig_m = convert.object_match(original.strip()) if isinstance(original, str) else None
        if orig_m and orig_m.group(1) == "Separador" and orig_m.group(2).isdigit() and int(orig_m.group(2)) in sheet.pictures:
            f.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            sm = convert.BREAK_PREFIX.match(original.strip()) if original.strip().startswith("<separador") else None
            if sm and sm[1]:
                f.setProperty(editor.SCENE_TITLE, html.unescape(sm[1]).strip())
            edit.setBlockFormat(f)
            editor._insert_object(edit, "Separador", int(orig_m.group(2)), sheet.pictures, sheet.color)
            sheet.look.rehighlightBlock(block)
            return
        line = _separator_line_for(occ.markup_body or occ.plain)
        f.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        if line.startswith(convert.BREAK):
            f.setProperty(editor.SCENE, True)
            body = line[len(convert.BREAK):]
        else:
            body = line
        edit.setBlockFormat(f)
        editor._insert_marked(edit, body, sheet.color)
        sheet.look.rehighlightBlock(block)
        return

    # Convertir a párrafo normal (si el texto coincide con SCENE_BREAK, llevar <p> para que no vuelva a separador)
    body = (occ.markup_body or occ.plain or "* * *").strip()
    plain = editor.plain_line(body).strip()
    needs_opening = bool(plain and convert.SCENE_BREAK.fullmatch(plain)) or bool(convert.SCENE_BREAK.fullmatch(body))
    if needs_opening:
        f.setProperty(editor.OPENING, "<p>")
        f.setProperty(editor.BOOK_LOOK, True)
        para, shape = editor.paragraph_look("<p>")
        editor.shape_format(f, shape)
    else:
        para = {}
        f.setAlignment(Qt.AlignmentFlag.AlignLeft)
    edit.setBlockFormat(f)
    editor._insert_marked(edit, body, sheet.color, para)
    sheet.look.rehighlightBlock(block)


def apply_decisions(ed, variants):
    """Aplica todas las decisiones con cambios en todos los capítulos afectados (un paso de deshacer por capítulo y
    en book_undo). Devuelve (n_cambios, n_capitulos)."""
    by_section = {}
    for var in variants:
        if var.decision not in ("separator", "paragraph"):
            continue
        want_sep = var.decision == "separator"
        for occ in var.occurrences:
            if occ.is_separator != want_sep:
                by_section.setdefault(occ.section, []).append((occ, want_sep))
    if not by_section:
        return 0, 0

    from PySide6.QtGui import QTextCursor
    here = ed.current
    here_pos = ed.sheet.textCursor().position() if here and here[0] >= 0 else 0
    changed, chapters, batch = 0, 0, []
    order = [s[1:3] for s in ed.sections if s[1:3] in by_section]
    for section in order:
        tasks = by_section[section]
        ed.open_section(*section, quiet=True)
        doc = ed.sheet.document()
        # Mapa source_k -> bloque fuera de tabla para capítulos que acababan de abrirse desde book.blocks
        by_source = {}
        blk = doc.firstBlock()
        while blk.isValid():
            if editor.table_of(blk) is None:
                sk = editor.source_of(blk)
                if sk is not None and sk not in by_source:
                    by_source[sk] = blk
            blk = blk.next()

        targets = []
        for occ, want_sep in tasks:
            target = doc.findBlockByNumber(occ.block_num) if occ.block_num is not None else by_source.get(occ.source_k)
            if target is not None and target.isValid() and editor.table_of(target) is None:
                targets.append((target, want_sep, occ))
        if not targets:
            continue

        edit = QTextCursor(doc)
        ed._batch_undo = batch
        edit.beginEditBlock()
        try:
            for target, want_sep, occ in targets:
                _convert_block(ed.sheet, edit, target, want_sep, occ)
                changed += 1
        finally:
            try:
                edit.endEditBlock()
            finally:
                ed._batch_undo = None
        chapters += 1

    if batch:
        ed.book_undo.append(batch if len(batch) > 1 else batch[0])
        ed.book_redo.clear()
    if here is not None:
        ed.open_section(*here)
        if here[0] >= 0:
            cur = ed.sheet.textCursor()
            cur.setPosition(min(here_pos, max(0, ed.sheet.document().characterCount() - 1)))
            ed.sheet.setTextCursor(cur)
    ed.files_written = False
    ed.mark_changed()
    ed.sync_undo()
    ed.update_tools()
    if ed.web_shown():
        ed.later("web", 0, ed.draw_web)
    if ed.web is not None and not ed.web_on and ed.web_tab():
        ed.later("webview", 0, ed.refresh_web)
    return changed, chapters


def _preview_separator_html(ed, occ):
    """Representación fiel en la vista previa del separador según el estilo y color actuales del libro."""
    choice = convert.separator_choice(ed.app.separator_var.get())
    style = ed.app.style_var.get()
    color = convert.separator_color_value(ed.app.separator_color_var.get())
    ink = f' style="color: {color}"' if color else ""
    if choice == "Línea":
        rule = f' style="border-top-color: {color}"' if color else ""
        return f'<div class="sep-wrap"><hr class="sep-rule"{rule}/></div>'
    if choice == "Espacio en blanco":
        return '<div class="sep-gap">· espacio en blanco ·</div>'
    if choice == "Icono propio":
        return f'<p class="sep"{ink}>❖ <span class="sep-note">(icono propio)</span></p>'
    if choice in ("Imagen del original", "Icono del original", convert.ORIGINAL):
        shown = convert._single_line_separator(occ.plain) or "* * *"
        return f'<p class="sep"{ink}>{html.escape(shown)}</p>'
    if choice == "Según el estilo":
        shown = convert.SEPARATORS.get(style, "* * *")
        return f'<p class="sep"{ink}>{html.escape(shown)}</p>'
    shown = convert._single_line_separator(choice) or "* * *"
    return f'<p class="sep"{ink}>{html.escape(shown)}</p>'


def show(ed):
    """Abre el diálogo modal de análisis de separadores y párrafos del libro completo."""
    win = Dialog(ed.win)
    win.setWindowTitle("Separadores y párrafos")
    win.resize(*theme.DIALOG["l"])
    dark = bool(ed.app.dark)
    colors = theme.colors(dark)
    kind_colors = theme.KINDS[dark]

    extra_keys = []
    analysis = analyze_book(ed, extra_keys)

    # Barra superior en tarjeta: resumen, filtro y botón para añadir el párrafo del cursor
    summary_lbl = _label("", "muted")
    filter_box = QComboBox()
    filter_box.addItems(["Todas las variantes", "Solo párrafos candidatos", "Solo separadores", "Con cambios"])
    filter_box.setMinimumWidth(175)
    add_cursor_btn = _button("+ Párrafo del cursor", lambda: add_cursor_variant())
    header = QFrame(objectName="card")
    header.setLayout(_row(summary_lbl, 1, _label("Ver:", "muted"), filter_box, add_cursor_btn,
                          spacing=8, margins=(12, 10, 12, 10)))

    # Columna izquierda en tarjeta: tabla de variantes con decisión rápida por variante
    table = QTableWidget(0, 4)
    table.setHorizontalHeaderLabels(["Variante", "Actual", "Veces", "Formato elegido"])
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setAlternatingRowColors(True)
    table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    table.setStyleSheet(f"QTableWidget {{ gridline-color: {colors['line']}; }}")
    hdr = table.horizontalHeader()
    hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
    hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
    hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
    table.setColumnWidth(3, 178)

    left_card = QFrame(objectName="card")
    left_col = QVBoxLayout(left_card)
    left_col.setContentsMargins(12, 10, 12, 10)
    left_col.setSpacing(6)
    left_col.addWidget(_label("Variantes encontradas en el libro", "muted"))
    left_col.addWidget(table, 1)
    hint = _label("Cambiar el formato de una variante lo aplica a todas sus apariciones. Espacio alterna la elegida.",
                  "muted")
    hint.setWordWrap(True)
    left_col.addWidget(hint)

    # Columna derecha en tarjeta: detalle de variante, lista de apariciones y vista previa en contexto
    detail_title = _label("Sin variante seleccionada")
    title_font = QFont(detail_title.font())
    title_font.setBold(True)
    title_font.setPointSize(title_font.pointSize() + 1)
    detail_title.setFont(title_font)
    detail_meta = _label("", "muted")
    detail_meta.setWordWrap(True)

    decision_group = QButtonGroup(win)
    decision_group.setExclusive(False)
    sep_btn = QPushButton(f"{theme.ICONS['scene']}  Separador", objectName="chip", checkable=True)
    para_btn = QPushButton(f"{theme.ICONS['style']}  Párrafo", objectName="chip", checkable=True)
    sep_btn.setToolTip("Tratar todas las apariciones de esta variante como separador de escena")
    para_btn.setToolTip("Tratar todas las apariciones de esta variante como párrafo normal")
    decision_group.addButton(sep_btn, 0)
    decision_group.addButton(para_btn, 1)

    occurrences_list = QListWidget()
    occurrences_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    occurrences_list.setTextElideMode(Qt.TextElideMode.ElideRight)

    preview_caption = _label("Vista previa en contexto", "muted")
    preview = QTextBrowser()
    preview.setOpenLinks(False)
    preview.setMinimumHeight(185)
    preview.setStyleSheet(
        f"QTextBrowser {{ background: #ffffff; color: #1a1a1a; border: 1px solid {colors['line']}; border-radius: 8px; }}"
    )
    preview.document().setDocumentMargin(18)
    preview.document().setDefaultStyleSheet(
        "body { font-family: Georgia, serif; font-size: 10.5pt; color: #1a1a1a; }"
        "p.ctx { text-indent: 1.5em; text-align: justify; margin: 0.45em 0; color: #8c8c8c; }"
        "p.ctx-flat { text-indent: 0; text-align: justify; margin: 0.45em 0; color: #8c8c8c; }"
        "p.para { text-indent: 1.5em; text-align: justify; margin: 0.55em 0; color: #16181b; "
        "background-color: #eef3fa; padding: 4px 6px; }"
        "p.sep { text-indent: 0; text-align: center; margin: 0.9em 0; color: #16181b; font-size: 1.1em; "
        "background-color: #fbf6e9; padding: 5px 6px; }"
        "span.sep-note { font-size: 0.85em; color: #6d5c46; }"
        "div.sep-wrap { margin: 0.9em 0; padding: 8px 20%; background-color: #fbf6e9; }"
        "hr.sep-rule { border: 0; border-top: 1px solid #666666; }"
        "div.sep-gap { text-align: center; margin: 0.9em 0; padding: 7px 6px; color: #6d5c46; "
        "background-color: #fbf6e9; font-family: 'Segoe UI', sans-serif; font-size: 8.5pt; }"
        "p.empty { text-align: center; color: #8c8c8c; font-family: 'Segoe UI', sans-serif; margin-top: 32px; }"
    )

    right_card = QFrame(objectName="card")
    right_col = QVBoxLayout(right_card)
    right_col.setContentsMargins(12, 10, 12, 10)
    right_col.setSpacing(8)
    right_col.addLayout(_row(detail_title, 1, sep_btn, para_btn, spacing=6))
    right_col.addWidget(detail_meta)
    right_col.addWidget(_label("Apariciones (elige una para ver su contexto)", "muted"))
    right_col.addWidget(occurrences_list, 1)
    right_col.addWidget(preview_caption)
    right_col.addWidget(preview, 1)

    splitter = QSplitter(Qt.Orientation.Horizontal)
    splitter.addWidget(left_card)
    splitter.addWidget(right_card)
    splitter.setStretchFactor(0, 11)
    splitter.setStretchFactor(1, 12)
    splitter.setSizes([460, 500])

    # Pie: resumen de cambios pendientes y botones
    footer_lbl = _label("", "muted")
    reset_btn = _button("Restablecer", lambda: reset_all())
    ok_btn = _button("Aplicar", win.accept, "primary")
    ok_btn.setMinimumWidth(116)
    cancel_btn = _button("Cancelar", win.reject)
    cancel_btn.setMinimumWidth(90)

    state = {"visible": [], "selected": None, "row_buttons": {}}

    def visible_variants():
        mode = filter_box.currentIndex()
        items = analysis["variants"]
        if mode == 1:
            return [v for v in items if v.current_role in ("paragraph", "mixed")]
        if mode == 2:
            return [v for v in items if v.current_role in ("separator", "mixed")]
        if mode == 3:
            return [v for v in items if v.pending_changes() > 0]
        return list(items)

    def role_label(role):
        return {"separator": "Separador", "paragraph": "Párrafo", "mixed": "Mixto"}[role]

    def update_summary():
        variants = analysis["variants"]
        total_occ = sum(len(v.occurrences) for v in variants)
        chapters = len({o.section for v in variants for o in v.occurrences})
        if variants:
            text = (f"{convert.counted(len(variants), 'variante')} · "
                    f"{convert.counted(total_occ, 'aparición', 'apariciones')} en "
                    f"{convert.counted(chapters, 'capítulo')}")
        else:
            text = "No se encontraron separadores de texto ni párrafos candidatos"
        if analysis["image_breaks"]:
            text += f" · {convert.counted(analysis['image_breaks'], 'adorno dibujado', 'adornos dibujados')}"
        summary_lbl.setText(text)

        cur = analysis["cursor"]
        if cur is None:
            add_cursor_btn.setEnabled(False)
            add_cursor_btn.setToolTip("Sitúa el cursor en un párrafo de texto del editor para añadirlo aquí")
        elif cur["in_list"]:
            add_cursor_btn.setEnabled(False)
            add_cursor_btn.setToolTip(f"«{_snippet(cur['plain'], 40)}» ya está en la lista")
        elif cur["has_rich_ref"]:
            add_cursor_btn.setEnabled(False)
            add_cursor_btn.setToolTip("El párrafo del cursor tiene una nota o enlace y no puede ser separador")
        else:
            add_cursor_btn.setEnabled(True)
            add_cursor_btn.setToolTip(
                f"Añadir «{_snippet(cur['plain'], 50)}» y todas sus repeticiones en el libro")

        pending = sum(v.pending_changes() for v in variants)
        mod_vars = sum(1 for v in variants if v.pending_changes() > 0)
        mod_chaps = len({o.section for v in variants if v.decision in ("separator", "paragraph")
                         for o in v.occurrences if o.is_separator != (v.decision == "separator")})
        ok_btn.setEnabled(pending > 0)
        reset_btn.setEnabled(pending > 0)
        ok_btn.setText(f"Aplicar ({pending})" if pending else "Aplicar")
        if pending:
            footer_lbl.setText(
                f"{convert.counted(mod_vars, 'variante modificada', 'variantes modificadas')} · "
                f"{convert.counted(pending, 'cambio')} en {convert.counted(mod_chaps, 'capítulo')}"
            )
        else:
            footer_lbl.setText("Elige «Separador» o «Párrafo» en las variantes que quieras cambiar")

    def sync_row_style(row_idx, var):
        """Actualiza los botones de la fila y resalta en negrita/acento si tiene cambios pendientes."""
        pair = state["row_buttons"].get(var.key)
        if pair is not None:
            b_sep, b_para = pair
            if shiboken6.isValid(b_sep) and shiboken6.isValid(b_para):
                b_sep.setChecked(var.decision == "separator")
                b_para.setChecked(var.decision == "paragraph")
        changed = var.pending_changes() > 0
        it_name = table.item(row_idx, 0)
        if it_name is not None:
            f = it_name.font()
            f.setBold(changed)
            it_name.setFont(f)
            it_name.setForeground(QColor(colors["acc"]) if changed else QColor(colors["ink"]))

    def set_decision(var, decision):
        """Fija la decisión de var ('separator' | 'paragraph') y refresca tabla, detalle y vista previa."""
        if var is None or decision not in ("separator", "paragraph") or (var.image and decision == "paragraph"):
            return
        var.decision = decision
        if var in state["visible"]:
            row_idx = state["visible"].index(var)
            if table.currentRow() != row_idx:
                table.selectRow(row_idx)
            sync_row_style(row_idx, var)
        elif filter_box.currentIndex() == 3:
            populate_table(keep_key=var.key)
        update_summary()
        if state["selected"] is var:
            sync_detail_controls()
            render_preview()

    def toggle_selected():
        var = state["selected"]
        if var is None:
            return
        target = "paragraph" if var.decision == "separator" else "separator"
        set_decision(var, target)

    def sync_detail_controls():
        var = state["selected"]
        has = var is not None
        sep_btn.setEnabled(has)
        para_btn.setEnabled(has and not var.image)
        para_btn.setToolTip(DRAWN_TIP if has and var.image else "Tratar todas las apariciones de esta variante como párrafo normal")
        sep_btn.setChecked(has and var.decision == "separator")
        para_btn.setChecked(has and var.decision == "paragraph")
        if not has:
            detail_title.setText("Sin variante seleccionada")
            detail_meta.setText("Usa «+ Párrafo del cursor» si quieres convertir un párrafo concreto del texto.")
            return
        detail_title.setText(var.label or _snippet(var.key, 60))
        detail_title.setToolTip(var.label or var.key)
        parts = [var.reason]
        if var.current_role == "mixed":
            parts.append(f"actualmente {convert.counted(var.sep_count, 'separador', 'separadores')} y "
                         f"{convert.counted(var.para_count, 'párrafo')}")
        else:
            parts.append(f"actualmente {role_label(var.current_role).lower()}")
        parts.append(f"{convert.counted(len(var.occurrences), 'vez', 'veces')} en "
                     f"{convert.counted(var.chapters_count(), 'capítulo')}")
        if pend := var.pending_changes():
            parts.append(f"{convert.counted(pend, 'cambio')} al aplicar")
        detail_meta.setText(" · ".join(parts))

    def render_preview():
        var = state["selected"]
        if var is None or not var.occurrences:
            preview_caption.setText("Vista previa en contexto")
            preview.setHtml('<p class="empty">Selecciona una variante para ver sus apariciones en contexto.</p>')
            return
        idx = occurrences_list.currentRow()
        occ = var.occurrences[idx] if 0 <= idx < len(var.occurrences) else var.occurrences[0]
        effective_sep = occ.is_separator if var.decision is None else (var.decision == "separator")
        sep_choice = convert.separator_choice(ed.app.separator_var.get())
        if effective_sep:
            shown_style = (convert.SEPARATORS.get(ed.app.style_var.get(), "* * *")
                           if sep_choice == "Según el estilo" else sep_choice)
            preview_caption.setText(f"Vista previa como separador (estilo actual: «{shown_style}»)")
            center_html = _preview_separator_html(ed, occ)
            if occ.image and sep_choice in ("Imagen del original", "Icono del original", convert.ORIGINAL):
                # el dibujo tal cual: así sale en el EPUB con esta opción
                preview.document().addResource(QTextDocument.ResourceType.ImageResource, QUrl("lnc:dibujo"),
                                               QImage.fromData(occ.image))
                center_html = '<p class="sep"><img src="lnc:dibujo" height="28"/></p>'
            elif occ.image:
                preview_caption.setText(f"Vista previa: el adorno dibujado sale como «{shown_style}» con el "
                                        "separador elegido (Diseño → Separadores)")
        else:
            preview_caption.setText("Vista previa como párrafo normal")
            center_html = f'<p class="para">{html.escape(occ.plain)}</p>'
        parts = []
        if occ.before:
            parts.append(f'<p class="{"ctx" if ed.app.indent_all_var.get() else "ctx-flat"}">'
                         f'{html.escape(_snippet(occ.before, 220))}</p>')
        parts.append(center_html)
        if occ.after:
            after_cls = "ctx" if ed.app.indent_all_var.get() else "ctx-flat"  # como el EPUB (convert.indent_css)
            parts.append(f'<p class="{after_cls}">{html.escape(_snippet(occ.after, 220))}</p>')
        preview.setHtml("".join(parts))

    def select_variant(var, focus_occ=None):
        state["selected"] = var
        occurrences_list.blockSignals(True)
        occurrences_list.clear()
        picked = 0
        if var is not None:
            for n, occ in enumerate(var.occurrences):
                role = "Adorno dibujado" if occ.image else "Separador" if occ.is_separator else "Párrafo"
                ctx = _snippet(occ.before or occ.after, 55)
                tail = f" · «{ctx}»" if ctx else ""
                item = QListWidgetItem(f"{occ.chapter} · pág. {occ.page} · {role}{tail}")
                item.setToolTip(f"{occ.chapter} (pág. {occ.page})\nAntes: {occ.before or '—'}\n"
                                f"Texto: {occ.plain}\nDespués: {occ.after or '—'}")
                occurrences_list.addItem(item)
                if focus_occ is not None and (occ.section, occ.block_num) == focus_occ:
                    picked = n
            if occurrences_list.count():
                occurrences_list.setCurrentRow(picked)
        occurrences_list.blockSignals(False)
        sync_detail_controls()
        render_preview()

    def populate_table(keep_key=None, focus_occ=None):
        rows = visible_variants()
        state["visible"] = rows
        state["row_buttons"] = {}
        table.blockSignals(True)
        table.clearContents()
        table.setRowCount(len(rows))
        picked_row = 0
        for r, var in enumerate(rows):
            if keep_key is not None and var.key == keep_key:
                picked_row = r
            it_text = QTableWidgetItem(var.label or _snippet(var.key, 48))
            it_text.setToolTip(f"{var.label or var.key}\n{var.reason}")
            if var.image:
                it_text.setIcon(QIcon(QPixmap.fromImage(QImage.fromData(var.image))))
            it_role = QTableWidgetItem(role_label(var.current_role))
            it_role.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if var.current_role == "separator":
                it_role.setForeground(QColor(kind_colors["separator"]))
            elif var.current_role == "mixed":
                it_role.setForeground(QColor(colors["acc"]))
            else:
                it_role.setForeground(QColor(colors["muted"]))
            it_count = QTableWidgetItem(str(len(var.occurrences)))
            it_count.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_count.setToolTip(
                f"{convert.counted(len(var.occurrences), 'aparición', 'apariciones')} en "
                f"{convert.counted(var.chapters_count(), 'capítulo')}")
            table.setItem(r, 0, it_text)
            table.setItem(r, 1, it_role)
            table.setItem(r, 2, it_count)

            # Botones compactos de decisión directa en la fila
            cell = QWidget()
            b_sep = QPushButton("Separador", objectName="chip", checkable=True)
            b_para = QPushButton("Párrafo", objectName="chip", checkable=True)
            for btn in (b_sep, b_para):
                btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                btn.setStyleSheet("padding: 2px 8px; font-size: 8.5pt; border-radius: 10px;")
            b_sep.setChecked(var.decision == "separator")
            b_para.setChecked(var.decision == "paragraph")
            if var.image:
                b_para.setEnabled(False)
                b_para.setToolTip(DRAWN_TIP)
            b_sep.clicked.connect(lambda _=False, v=var: set_decision(v, "separator"))
            b_para.clicked.connect(lambda _=False, v=var: set_decision(v, "paragraph"))
            box = QHBoxLayout(cell)
            box.setContentsMargins(4, 2, 4, 2)
            box.setSpacing(4)
            box.addWidget(b_sep)
            box.addWidget(b_para)
            table.setCellWidget(r, 3, cell)
            table.setRowHeight(r, 32)
            state["row_buttons"][var.key] = (b_sep, b_para)
            sync_row_style(r, var)
        table.blockSignals(False)
        if rows:
            table.selectRow(picked_row)
            select_variant(rows[picked_row], focus_occ=focus_occ)
        else:
            select_variant(None)
        update_summary()

    def reset_all():
        for var in analysis["variants"]:
            var.decision = var.initial_decision
        populate_table(keep_key=state["selected"].key if state["selected"] else None)

    def add_cursor_variant():
        cur = analysis["cursor"]
        if not cur or cur["in_list"] or cur["has_rich_ref"]:
            return
        # Conservar decisiones ya tomadas antes de reanalizar con la variante del cursor añadida
        kept = {v.key: v.decision for v in analysis["variants"]}
        extra_keys.append(cur["key"])
        updated = analyze_book(ed, extra_keys)
        analysis.clear()
        analysis.update(updated)
        for v in analysis["variants"]:
            if v.key in kept:
                v.decision = kept[v.key]
        if filter_box.currentIndex() != 0:
            filter_box.blockSignals(True)
            filter_box.setCurrentIndex(0)
            filter_box.blockSignals(False)
        populate_table(keep_key=cur["key"], focus_occ=(cur["section"], cur["block_num"]))

    table.currentCellChanged.connect(lambda row, *_: select_variant(
        state["visible"][row] if 0 <= row < len(state["visible"]) else None))
    table.cellDoubleClicked.connect(lambda row, *_: 0 <= row < len(state["visible"]) and toggle_selected())
    occurrences_list.currentRowChanged.connect(lambda _: render_preview())
    filter_box.currentIndexChanged.connect(lambda _: populate_table(
        keep_key=state["selected"].key if state["selected"] else None))
    sep_btn.clicked.connect(lambda: set_decision(state["selected"], "separator"))
    para_btn.clicked.connect(lambda: set_decision(state["selected"], "paragraph"))
    QShortcut(QKeySequence(Qt.Key.Key_Space), table, toggle_selected)

    column = QVBoxLayout(win)
    m = theme.SPACE["pad"]
    column.setContentsMargins(m, m, m, m)
    column.setSpacing(theme.SPACE["gap"])
    column.addWidget(header)
    column.addWidget(splitter, 1)
    column.addLayout(_row(footer_lbl, 1, reset_btn, ok_btn, cancel_btn, spacing=8))

    cur = analysis["cursor"]
    init_key = cur["key"] if cur and cur["in_list"] else None
    init_occ = (cur["section"], cur["block_num"]) if cur and cur["in_list"] else None
    populate_table(keep_key=init_key, focus_occ=init_occ)

    def apply():
        changed, chapters = apply_decisions(ed, analysis["variants"])
        if changed:
            ed.tell(f"Separadores actualizados: {convert.counted(changed, 'cambio')} en "
                    f"{convert.counted(chapters, 'capítulo')} · Ctrl+Z para deshacer")
        return changed, chapters

    win.parts = {
        "table": table, "occurrences": occurrences_list, "preview": preview, "filter": filter_box,
        "sep_btn": sep_btn, "para_btn": para_btn, "add_cursor": add_cursor_btn, "reset": reset_btn,
        "ok": ok_btn, "cancel": cancel_btn, "summary": summary_lbl, "footer": footer_lbl,
        "analysis": analysis, "state": state, "set_decision": set_decision,
        "add_cursor_fn": add_cursor_variant, "reset_fn": reset_all, "apply_fn": apply,
    }
    ed.separators_window = win
    if not win.exec():
        return 0, 0
    return apply()
