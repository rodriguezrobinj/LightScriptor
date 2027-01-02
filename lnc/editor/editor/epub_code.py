"""El capítulo como va al EPUB («Código HTML» y los XHTML del explorador): sus líneas, tal como las escribe
convert.write_epub, y lo editado en ellas de vuelta a las líneas de la hoja. Sin Qt."""

import difflib
import re

from lnc.motor import convert

from .document import validate_line
from .html_code import CODE_LINE, MARKUP_TOKEN, _read_line, _tag_kind, _without_comments, split_page

STAMP = re.compile(r'\sdata-lnc="(\d+)"')
PAGEBREAK = re.compile(r'<span\b[^>]*epub:type="pagebreak"[^>]*(?:/>|>\s*</span>)')
IMAGE = re.compile(r'(?:src|href)="[^"]*?img/b(\d+)(?:_\d+)?\.\w+"')
SOURCE = re.compile(r'<(?:img|image)\b[^>]*?\b(?:src|xlink:href|href)="([^"]+)"')
NOTE_REF = re.compile(r'<a\b[^>]*\bhref="[^"#]*#nota(\d+)"[^>]*>.*?</a>', re.S)
NOTE_BODY = re.compile(r'<(aside|div)\b[^>]*\bid="nota(\d+)"[^>]*>(.*)</\1>', re.S)
# Lo que envuelve el texto o lo rodea: no es una línea de la hoja
STRUCTURE = re.compile(r"</?(?:html|head|body|section|div|ul|ol|nav|aside|figure|table|tbody|thead|tr|blockquote|"
                       r"article|main|header|footer)\b[^>]*>|<\?xml[^>]*>|<!DOCTYPE[^>]*>|<(?:meta|link)\b[^>]*>"
                       r"|<title>.*</title>|<style\b.*</style>|<a\b[^>]*>\s*</a>", re.S)
# Elementos de texto que pueden ocupar varias líneas en un EPUB de entrada (un <h1> con <br/>): van enteros
GROUPED = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "dt", "dd", "pre", "figcaption", "caption", "td", "th"}
WRAPPER = re.compile(r'<div\b(?: data-lnc="\d+")? style="page-break-after: always">')
_BLOCK = r"(?:p|h[1-6]|li|dt|dd|pre|div|figure|section|article|main|blockquote|table|ul|ol|hr|img|svg)"
# Dos elementos de la hoja en la misma línea del archivo (un EPUB sin saltos de línea)
SAME_LINE = re.compile(rf'(</{_BLOCK}>|<(?:body|section|article|main|div)\b[^>]*>|<(?:hr|img)\b[^>]*/>)(?=<{_BLOCK}\b[^>]*\sdata-lnc=")')
PAGE_END = re.compile(r"(?:\s*</(?:section|article|main|div|body|html)>)+\s*$")
SPANS = re.compile(r'<span class="(?:num|name(?: long)?)">(.*?)</span>', re.S)


def unwrap_preview(xhtml):
    """Sin los <div> que la vista previa de un EPUB de entrada pone alrededor de cada ilustración (faithful, con
    preview): el sello pasa a lo de dentro. shortcut: se reconocen por su estilo exacto; si faithful cambia esos
    <div>, cambiarlos aquí."""
    xhtml = xhtml.replace('<div style="page-break-after: always"></div>', "")
    while m := WRAPPER.search(xhtml):
        depth, end = 0, None
        for t in re.finditer(r"<(/?)div\b[^>]*?(/?)>", xhtml[m.start():]):
            if t[2]:
                continue
            depth += -1 if t[1] else 1
            if depth == 0:
                end = m.start() + t.start()
                break
        if end is None:
            break
        inner = xhtml[m.end():end]
        stamp = STAMP.search(m[0])
        if stamp:
            inner = re.sub(r"^(\s*<[A-Za-z][\w:.-]*)", rf'\1 data-lnc="{stamp[1]}"', inner, count=1)
        xhtml = xhtml[:m.start()] + inner + xhtml[end + len("</div>"):]
    return xhtml


def chapter_code(xhtml, frame):
    """(líneas del texto, marcas) del XHTML sellado de un capítulo: lo de entre su cabecera y su pie (frame: las
    líneas de la cabecera y del pie de la página, como frame_of), sin data-lnc; marcas: la línea de la hoja de cada
    una (data-lnc) o None (lo que envuelve, las notas)."""
    # Cada elemento en su línea: con la página entera en una, el texto se tomaba por la cabecera y se perdía
    xhtml = SAME_LINE.sub(r"\1\n", unwrap_preview(xhtml))
    # La cabecera y el pie, sin mirar los saltos de línea («<div><img/></div>») ni la declaración, que se reescribe
    head, foot = (r"\s*".join(re.escape(x) for x in part if not x.startswith("<?xml")) for part in frame)
    first = re.search(head, xhtml) if head else None
    last = re.search(rf"{foot}\s*$", xhtml) if foot else None
    if first and last and first.end() <= last.start():
        lines = [line.strip() for line in xhtml[first.end():last.start()].split("\n") if line.strip()]
        h, f = 0, len(lines)
        plain = [STAMP.sub("", line) for line in lines]
    else:
        # un capítulo nuevo de un EPUB acaba en «</h1></body>»: en una línea, el título se tomaba por el pie
        xhtml = PAGE_END.sub(lambda m: re.sub(r"\s*(?=</)", "\n", m[0]), xhtml)
        lines = [line.strip() for line in xhtml.split("\n") if line.strip()]
        plain = [STAMP.sub("", line) for line in lines]
        h, f = split_page(plain)
        while f > h and STRUCTURE.fullmatch(plain[f - 1]) and plain[f - 1].startswith("</"):
            f -= 1  # el cierre de <section>: del pie
    if h >= f:  # un capítulo sin nada en su página
        return [""], [None]
    return plain[h:f], [int(m[1]) if (m := STAMP.search(line)) else None for line in lines[h:f]]


def segments(lines):
    """[(primera, última + 1)] de las líneas: un párrafo o título que sigue en otras líneas (un EPUB de entrada) va
    entero; lo demás, una línea cada uno."""
    out, i = [], 0
    while i < len(lines):
        j = i + 1
        first = re.match(r"\s*<([A-Za-z][\w:.-]*)", lines[i])
        if first and first[1].lower() in GROUPED:
            depth = 0
            for k in range(i, len(lines)):
                for m in MARKUP_TOKEN.finditer(lines[k]):
                    depth += {"open": 1, "close": -1}.get(_tag_kind(m[0])[0], 0)
                if depth <= 0:
                    j = k + 1
                    break
            else:
                j = i + 1  # sin cerrar: la línea sola (validate_xml lo avisa)
        out.append((i, j))
        i = j
    return out


def _flat(lines):
    """Las líneas de un elemento en una: como las une el HTML (un espacio), salvo <pre>."""
    if len(lines) == 1:
        return lines[0].strip()
    joined = "\n".join(lines) if lines[0].lstrip().startswith("<pre") else " ".join(x.strip() for x in lines)
    return joined.strip()


def notes_of(lines):
    """{n.º: texto} de las notas al pie escritas en el capítulo (<aside id="notaN">)."""
    out = {}
    for m in NOTE_BODY.finditer("\n".join(lines)):
        body = re.sub(r"^\s*<p>\s*<a\b[^>]*>.*?</a>\.?\s*", "", m[3], flags=re.S)
        out[m[2]] = re.sub(r"</p>\s*$", "", body).strip()
    return out


def _expand(text, notes):
    """La llamada a una nota, con su texto dentro (<span class="nota">, como la línea de la hoja); sin su nota, fuera."""
    return NOTE_REF.sub(lambda m: f'<span class="nota">{notes[m[1]]}</span>' if m[1] in notes else "", text)


def _clean(text):
    return " ".join(PAGEBREAK.sub("", STAMP.sub("", text)).split()) if "<pre" not in text else \
        PAGEBREAK.sub("", STAMP.sub("", text)).strip()


def _inner(inner, tag="p"):
    """El contenido de un elemento del EPUB como texto de una línea de la hoja."""
    if not convert._balanced(inner):
        raise ValueError(f"una etiqueta no se cierra o se cierra fuera de orden: {inner[:60]}")
    text = convert.line_unescape(convert.NOTE.sub(r"[Nota: \1]", inner).replace(convert.SC_OPEN, "<sc>")
                                 .replace(convert.SC_CLOSE, "</sc>"))
    return text if tag == "pre" else text.strip()


def _is_separator(text):
    return bool(re.match(r'<(?:p|div|hr)\b[^>]*class="brk', text))


def _is_object(unit):
    return bool(unit) and bool(convert.object_match(unit) or convert.RULE_LINE.fullmatch(unit.strip()))


def read_segment(text, old=None, unit=None, images=None, kept=()):
    """Un elemento del capítulo (text, ya con sus notas dentro) como línea de la hoja; None si no es del texto. old y
    unit: el elemento de antes en su sitio y su línea de la hoja: con la misma etiqueta, lo cambiado se lleva a esa
    línea (convert.merge_edits) y se queda su prefijo (título, alineación, recuadro, el elemento del EPUB). images:
    {archivo: línea de la hoja} de las ilustraciones de antes. ValueError si no se entiende."""
    text = _clean(text)
    if not text or STRUCTURE.fullmatch(text) or NOTE_BODY.fullmatch(text):
        return None
    if _is_separator(text) or text == "<hr/>":
        if unit is not None and _is_object(unit) or unit and convert.split_prefix(unit)[0] == convert.BREAK:
            return unit  # su aspecto es una opción del libro: el separador sigue siendo el suyo
        if not re.search(r">[^<\s]", text):
            return "<hr/>" if text == "<hr/>" else "* * *"
    elif re.search(r"<(?:img|svg|image)\b", text) and not re.search(r">[^<]*[^\s<][^<]*<", text):
        side = re.search(r'class="img img-(left|center|right|justify)"', text)
        prefix = convert.IMAGE_ALIGNS.get(side[1], "") if side else ""
        src = SOURCE.search(text)
        if src and images and src[1] in images:
            known = convert.object_match(images[src[1]])
            if known:
                return prefix + known[0]
        if m := IMAGE.search(text):
            return f"{prefix}[Ilustración {int(m[1])}]"
    m = CODE_LINE.fullmatch(text)
    if m and unit is not None and old is not None and (om := CODE_LINE.fullmatch(_clean(old))) \
            and (om[1], om[2]) == (m[1], m[2]) and not _is_object(unit):
        prefix, rest = convert.split_prefix(unit)
        before, after = om[3], m[3]
        if prefix == "# " and SPANS.search(after):  # «Capítulo 1» y su nombre en dos <span>: el título de la hoja
            parts = [_inner(x) for x in SPANS.findall(after)]
            fallback = ": ".join(parts)
            before, after = SPANS.sub(r"\1", before), SPANS.sub(r"\1", after)
        else:
            fallback = None
        old_text, new_text = _inner(before, m[1]), _inner(after, m[1])
        merged = convert.merge_edits(old_text, new_text, rest)
        body = merged if merged is not None else (fallback or new_text)
        if not prefix and body.startswith("# "):
            body = convert.HASH + body[1:]
        line = prefix + body
        validate_line(line)
        return line
    return _read_line(text, kept)


def read_code(units, old, new, marks, with_marks=False):
    """units (las líneas de la hoja del capítulo) con lo cambiado de old a new: las líneas del código como se
    escribió (old, con marks: la línea de units de cada una o None) y como están ahora. Lo quitado se quita, lo nuevo
    entra detrás de la línea de antes, y una nota se cambia en su <aside>. ValueError «Línea N: …» (de new). Con
    with_marks, (líneas, marcas de new): así lo escrito sirve de código de antes sin volver a escribir el capítulo."""
    old_segs = [(_flat(old[i:j]), next((marks[k] for k in range(i, j) if marks[k] is not None), None))
                for i, j in segments(old)]
    new = _without_comments("\n".join(new)).split("\n")  # lo comentado no va a la hoja ni al libro
    new_spans = [(i, j) for i, j in segments(new) if _flat(new[i:j])]
    new_segs = [_flat(new[i:j]) for i, j in new_spans]
    old_notes, new_notes = notes_of(old), notes_of(new)
    a = [_expand(text, old_notes) for text, _ in old_segs]
    b = [_expand(text, new_notes) for text in new_segs]
    images = {}
    for text, mark in old_segs:
        if mark is not None and (src := SOURCE.search(text)) and _is_object(units[mark]):
            images.setdefault(src[1], units[mark])
    kept = {m[0] for unit in units if (m := convert.OPENING.match(unit))}
    removed, inserts, same = set(), {}, {}
    known = [mark for _, mark in old_segs if mark is not None]
    first = min(known) - 1 if known else len(units) - 1

    def anchor(i):
        return next((old_segs[n][1] for n in range(i - 1, -1, -1) if old_segs[n][1] is not None), first)

    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            same.update((j1 + t, old_segs[i1 + t][1]) for t in range(i2 - i1))
            continue
        pairs = [n for n in range(i1, i2) if old_segs[n][1] is not None]
        removed.update(old_segs[n][1] for n in pairs)
        added = []
        for n in range(j1, j2):
            pair = pairs.pop(0) if pairs and not STRUCTURE.fullmatch(_clean(b[n])) else None
            try:
                line = read_segment(b[n], a[pair] if pair is not None else None,
                                    units[old_segs[pair][1]] if pair is not None else None, images, kept)
            except ValueError as e:
                raise ValueError(f"Línea {new_spans[n][0] + 1}: {e}") from None
            if line is not None:
                added.append((line, n))
        if added:
            inserts.setdefault(anchor(i1), []).extend(added)
    out, at = [], {}  # at: segmento de new -> su línea en out

    def put(items):
        for line, n in items:
            at[n] = len(out)
            out.append(line)
    put(inserts.get(-1, []))
    kept = {}
    for j, unit in enumerate(units):
        if j not in removed:
            kept[j] = len(out)
            out.append(unit)
        put(inserts.get(j, []))
    if not with_marks:
        return out
    new_marks = [None] * len(new)
    for n, (i, _) in enumerate(new_spans):
        new_marks[i] = at[n] if n in at else kept.get(same.get(n))
    return out, new_marks


def stamp_lines(real, stamped):
    """[línea de la hoja (data-lnc) o None] de cada línea de real (un archivo del EPUB), por las de stamped (el
    capítulo sellado, todos sus archivos) que son iguales sin el sello y sin el n.º de la imagen."""
    def same(line):
        return re.sub(r"img/b\d+", "img/b#", STAMP.sub("", line)).strip()

    marks = [None] * len(real)
    plain = [same(line) for line in stamped]
    matcher = difflib.SequenceMatcher(None, [same(line) for line in real], plain, autojunk=False)
    for a, b, size in matcher.get_matching_blocks():
        for i in range(size):
            m = STAMP.search(stamped[b + i])
            if m and plain[b + i]:
                marks[a + i] = int(m[1])
    return marks


def line_stamps(lines):
    """Las líneas de un XHTML con data-lnc="n.º de línea" en el primer elemento de cada una del cuerpo: la vista
    previa del explorador recuadra la línea del cursor y un clic en ella lleva a su línea (EpubView.mark, lined)."""
    out, body = [], False
    for n, line in enumerate(lines):
        m = re.match(r"(\s*<)([A-Za-z][\w:.-]*)(?=[\s/>])", line)
        if body and m and m[2].lower() not in ("section", "body") and "data-lnc=" not in line:
            line = f'{m[0]} data-lnc="{n}"{line[m.end():]}'
        body = body or bool(re.search(r"<body\b", line))
        out.append(line)
    return out
