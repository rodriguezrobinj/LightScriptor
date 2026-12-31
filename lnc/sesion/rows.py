"""Tipos de fila de la lista de títulos (capítulo, subtítulo, quitar, separador, ilustración…) y lo que hacen
con el libro: plan da los capítulos, lo quitado y los separadores; title_text, el nombre de una fila."""
import html
import re

from lnc.motor import convert

ON, OFF, CUT = "Capítulo", "Subtítulo", "Quitar"  # tipo de cada título de la lista

SEP = "Separador"                                   # título que se escribe como separador de escena
SEP_SUB = "Sep. + Subtítulo"                        # separador de escena marcado manualmente también como subtítulo en el índice

IMG, DROPPED = "Ilustración", "Descartada"           # tipo de las filas de imagen

SPLIT, ROTATED = "Dividida", "Girada"                # ilustración doble: en dos páginas o girada 90°

LAYOUT = {SPLIT: "split", ROTATED: "rotate"}         # tipo de la fila -> Block.layout

# Etiquetas de formato en un título: en la lista (y en el índice del EPUB) el título va sin ellas. Solo estas: un
# título como «<Interludio>» se queda como está
TITLE_TAGS = re.compile(r"</?(?:b|i|em|strong|span|sup|sub|small|sc|u|s|mark|code|br|a)\b[^>]*>", re.I)
# la llamada a una nota (EPUB) no es parte del nombre: «saisen-box❮01❯» con la etiqueta a la vista en la lista
NOTE_CALL = re.compile(r'<a\b[^>]*noteref[^>]*>.*?</a>', re.I | re.S)


def title_text(text):
    """Título de una fila sin etiquetas de formato («<b>La Tienda</b>» -> «La Tienda»)."""
    cut = TITLE_TAGS.sub(lambda m: " " if m[0][1:3].lower() == "br" else "", NOTE_CALL.sub("", text))  # «Capí<i>tulo</i>» sin espacio
    return " ".join(html.unescape(cut).split()) if "<" in text or "&" in text else text


def plan(book, rows):
    """Capítulos, secciones quitadas y títulos que van como separador según los tipos de la lista
    ({fila: (tipo, título)}); marca también qué ilustraciones entran y cómo."""
    chapters, removed, breaks = [], [], []
    for item, (kind, title, *_) in rows.items():  # el tercer valor, si está, es la marca de revisado
        k = int(item)
        if not 0 <= k < len(book.blocks):  # fila de una edición que _replay ya no pudo aplicar
            continue
        if book.blocks[k].kind == "break":  # separador: si el usuario lo marcó como subtítulo, entra al índice con su nombre
            book.blocks[k].title = title_text(title) if kind in (SEP_SUB, OFF) else ""
            continue
        if book.blocks[k].kind == "image":
            book.blocks[k].keep = kind in (IMG, SPLIT, ROTATED)
            book.blocks[k].layout = LAYOUT.get(kind, "")
        elif kind == ON:
            chapters.append((k, title_text(title)))  # sin «<b>» de revisiones de antes
        elif kind == CUT:
            removed.append(k)
        elif kind == SEP:
            breaks.append(k)
    return chapters, removed, breaks


NEXT = {ON: OFF, OFF: SEP, SEP: CUT, CUT: ON}       # cada clic pasa al siguiente
BREAK_NEXT = {SEP: SEP_SUB, SEP_SUB: SEP}            # separador manual: alterna entre solo Separador y Separador + Subtítulo
IMAGE_NEXT = {IMG: CUT, CUT: IMG, DROPPED: IMG}      # clic en una imagen: se quita o se recupera
WIDE_NEXT = {IMG: SPLIT, SPLIT: ROTATED, ROTATED: CUT, CUT: IMG, DROPPED: IMG}
INDEX = "Índice"  # tipo de la fila «Contenido» cuando el EPUB la lleva (si no, CUT)
KEYS = {"c": ON, "s": OFF, "q": CUT, "i": IMG, "d": SPLIT, "g": ROTATED, "x": SEP}  # atajos de teclado en la lista


def _block_title(block):
    """El nombre de la fila de un título: el del índice del EPUB de entrada o su texto, sin etiquetas."""
    return block.title or title_text(block.html)


def _new_row_kinds(book, saved):
    """Propuestas de apertura solo para filas que el usuario aún no ha revisado."""
    missing = {k for k, b in enumerate(book.blocks) if b.kind in ("heading", "image") and str(k) not in saved}
    kinds = {k: ON for k in book.candidates if k in missing}
    if any(book.blocks[k].kind == "heading" for k in missing):
        kinds.update((k, CUT) for k in convert.link_sections(book) if k in missing)
    if any(book.blocks[k].kind == "image" for k in missing):
        kinds.update((k, DROPPED) for k in convert.duplicate_images(book) if k in missing)
    return kinds


HIDDEN_TIP = "Título oculto: sale en el índice del EPUB, no en la página"


def title_tip(block, hidden=False):
    """Ayuda del nombre de una fila de título: si no se ve en el libro y por qué el análisis lo tomó por capítulo; las
    señales en contra no ayudan a revisarlo."""
    signs = [convert.EVIDENCE_LABELS.get(code, code) for code, weight, *_ in block.evidence if weight > 0]
    return "\n".join([HIDDEN_TIP] * hidden + ["Señales de capítulo: " + " · ".join(signs)] * bool(signs))


def wide_items(book):
    """Filas de ilustración doble (dos páginas en una): admiten Dividida y Girada."""
    return {str(i) for i, b in enumerate(book.blocks) if b.kind == "image" and b.image and convert.is_wide(b.image)}


def break_label(block):
    """Nombre por defecto de una fila de separador en la lista."""
    symbol = convert._plain(block).strip() or ("Adorno" if block.image else "Separador")
    return f"{symbol} · página {block.page}"


def row_cycle(book, item, wide):
    """Tipos que admite la fila, en el orden en que pasan con cada clic."""
    block = book.blocks[int(item)]
    if block.kind == "break":
        return BREAK_NEXT
    if block.kind != "image":
        return NEXT
    return WIDE_NEXT if item in wide else IMAGE_NEXT


def list_rows(book, rows, defaults=None):
    """Filas de la lista en su orden: [{"item", "kind", "title", "reading", "page", "done", "tip"}]. rows:
    {fila: [tipo, título, revisado]} de las que ya tienen tipo; las demás salen como las dejó el análisis (los
    capítulos detectados como capítulo, los demás títulos como subtítulo, las ilustraciones que el análisis
    descartó como «Descartada»); defaults: {bloque: tipo} propuesto al abrir."""
    blocks, defaults = book.blocks, defaults or {}
    chapters, wide = set(book.candidates), wide_items(book)
    heads = [i for i, b in enumerate(blocks) if b.kind == "heading"]
    on = {k for k in heads if rows.get(str(k), [defaults.get(k, ON if k in chapters else OFF)])[0] == ON}
    # Un capítulo se lee con sus subtítulos: sus minutos llegan hasta el siguiente capítulo. De atrás adelante: cada
    # tramo se cuenta una vez
    minutes, chapter, end = {}, 0, len(blocks)
    for k in reversed(heads):
        words = convert.total_words(blocks[k + 1:end])
        chapter += words
        minutes[k] = convert.minutes_of(chapter if k in on else words)
        chapter, end = 0 if k in on else chapter + convert.block_words(blocks[k]), k
    out = []
    for i, block in enumerate(blocks):
        if block.kind == "heading":
            mark, title = (ON if i in chapters else OFF), _block_title(block)
        elif block.kind == "image":
            double = " doble" if str(i) in wide else ""
            mark, title = (IMG if block.keep else DROPPED), f"Ilustración{double} · página {block.page}"
        elif block.kind == "break" and not convert.is_rule(block):  # separador de escena: símbolo o con subtítulo
            mark, title = (SEP_SUB, block.title) if block.title else (SEP, break_label(block))
        else:
            continue
        own = title
        mark, title, *done = rows.get(str(i), (defaults.get(i, mark), title))
        if block.kind == "image":  # no se renombra, y pasa de simple a doble al unir una lámina (y al deshacerlo)
            title = own
        if block.kind == "break" and mark == OFF:  # revisiones anteriores usaban «Subtítulo»
            mark = SEP_SUB
        if block.kind == "heading":  # revisiones de antes guardaron «<b>…» como título
            title = title_text(title)
        out.append({"item": str(i), "kind": mark, "title": title,
                    "reading": f"{minutes[i]} min" if minutes.get(i) else "", "page": block.page,
                    "done": done[0] if done else "", "tip": title_tip(block) if block.kind == "heading" else ""})
    return out


def row_items(book):
    """Bloques que tienen fila en la lista."""
    return {str(i) for i, b in enumerate(book.blocks)
            if b.kind in ("heading", "image") or (b.kind == "break" and not convert.is_rule(b))}


def saved_rows(book, saved, wide):
    """Filas guardadas en una revisión que aún valen: la fila existe y su tipo es uno que admite. {fila: [tipo,
    título, revisado]}. Una fila rota (escrita a mano, de otra versión) no impide abrir."""
    items, out = row_items(book), {}
    for item, row in saved.items():
        if not isinstance(row, list) or len(row) < 2 or item not in items:
            continue
        kind, title, *done = row
        if not isinstance(kind, str) or not isinstance(title, str):
            continue
        if book.blocks[int(item)].kind == "break" and kind == OFF:  # revisiones anteriores usaban «Subtítulo»
            kind = SEP_SUB
        if kind in row_cycle(book, item, wide):
            mark = done[0] if done and isinstance(done[0], str) else ""
            out[item] = [kind, title, mark]
    return out
