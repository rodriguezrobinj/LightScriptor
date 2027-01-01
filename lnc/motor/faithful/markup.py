"""Análisis de XHTML y adaptación del marcado a EPUB 2."""
import base64
import copy
import functools
import html
import itertools
import posixpath
import re
import urllib.parse
import uuid
import zipfile
from dataclasses import replace
from pathlib import Path

from PIL import Image

from lnc.motor import artwork, convert
from lnc.motor.artwork.raster import MAX_IMAGE_PIXELS, fitted, has_alpha, lighter_jpeg, load, png
from lnc.motor.convert.epub_paths import zip_path as _resolve

# Etiqueta, comentario, CDATA o instrucción: el resto es texto
TOKEN = re.compile(r"<!--.*?-->|<!\[CDATA\[.*?\]\]>|<[?!][^>]*>|<(/?)([A-Za-z][\w:.-]*)((?:\s+[^\s=>/<]+(?:\s*=\s*(?:\"[^\"]*\"|'[^']*'))?)*)\s*(/?)>",
                   re.S)
INLINE_TAGS = {"a", "abbr", "b", "bdi", "bdo", "br", "cite", "code", "data", "dfn", "em", "i", "kbd", "mark", "q",
               "rp", "rt", "rtc", "ruby", "rb", "s", "samp", "small", "span", "strong", "sub", "sup", "time", "u",
               "var", "wbr", "img", "del", "ins", "font", "big", "tt"}
TEXT_LEAVES = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "pre"}
IMAGES = {"img", "svg"}
TABLE_FRAME = {"thead", "tbody", "tfoot", "tr", "colgroup", "col"}
CELL_TAGS = {"a", "p", "div", *convert.RAW_TAG_NAMES}  # las que una línea del editor conserva dentro de una celda
CELL_PROSE = 30  # párrafos: una celda con más no es de una tabla de datos, sino de una página maquetada con ella
HEADINGS = {f"h{n}" for n in range(1, 7)}
EMPTY_MARK = re.compile(r"\s*<(span|a)\b[^>]*?(?:/>|>\s*</\1>)")  # <span epub:type="pagebreak" …></span>, <a id=…/>
# Lo que no se ve: con el U+FFFC que Google Docs deja junto a cada imagen, una lámina parecía un párrafo con dibujo
BLANK = " \t\r\n\xa0\u200b\ufeff\ufffc"
CLOSES_P = re.compile(r"(?:(?!<p[\s>]).)*?</p\s*>", re.S)  # el </p> llega antes que otro <p>
TRAILING_MARKS = re.compile(r"(?:<(span|a)\b[^>]*?(?:/>|>\s*</\1>)\s*)+$")


class Node:
    """Elemento del XHTML con sus posiciones en el texto del archivo."""

    def __init__(self, tag, attrs, start, inner):
        self.tag, self.attrs, self.start, self.inner = tag, attrs, start, inner
        self.inner_end = self.end = inner
        self.children, self.text = [], False  # text: lleva texto directo (no solo espacios)
        self.loose = []  # (inicio, fin) de cada trozo de ese texto directo

    def has_text(self):
        return self.text or any(c.has_text() for c in self.children)

    def blocky(self):
        """Lleva dentro algún elemento de bloque (no en línea)."""
        return any(c.tag not in INLINE_TAGS and c.tag != "svg" or c.blocky() for c in self.children)

    def images(self):
        return [self] if self.tag in IMAGES else [n for c in self.children for n in c.images()]


def _local(tag):
    return tag.split(":")[-1].lower()


def parse(text, container="body"):
    """Árbol de elementos dentro de <container> (el <body> de un XHTML, el <navMap> de un toc.ncx), o None si no
    lo tiene. Tolerante: un cierre sin abrir se ignora."""
    tags = TOKEN.finditer(text)
    body = next((m for m in tags if m[2] and not m[1] and m[2].rsplit(":", 1)[-1] == container), None)
    if not body:
        return None
    root = Node(container.lower(), body[3], body.start(), body.end())
    stack, pos = [root], body.end()
    void = () if container == "metadata" else ("br", "img", "hr", "wbr", "image", "meta", "link", "col", "area", "source")
    end = len(text)

    def loose(start, stop):
        """Apunta en el elemento abierto su texto directo de text[start:stop]."""
        if text[start:stop].strip() and html.unescape(text[start:stop]).strip(BLANK):
            stack[-1].text = True
            piece = text[start:stop]
            stack[-1].loose.append((start + len(piece) - len(piece.lstrip()), start + len(piece.rstrip())))

    for m in tags:
        loose(pos, m.start())
        pos = m.end()
        if not m.group(2):  # comentario, CDATA
            if m.group(0).startswith("<![CDATA[") and m.group(0)[9:-3].strip():
                stack[-1].text = True
            continue
        tag = _local(m.group(2))
        if m.group(1):  # cierre: hasta el elemento que cierra
            for depth in range(len(stack) - 1, 0, -1):
                if stack[depth].tag == tag:
                    for node in stack[depth:]:
                        node.inner_end = node.end = m.start()  # los de dentro, sin cerrar: hasta aquí
                    stack[depth].end = m.end()
                    del stack[depth:]
                    break
            else:
                if m[2] == body[2]:
                    end = m.start()
                    break
            continue
        # <p>uno<p>dos, sin cerrar (HTML pasado a EPUB a mano): un párrafo no lleva otro dentro. Sin cortarlo ahí, el
        # capítulo entero quedaba en un párrafo sin fin y se abría vacío, sin aviso
        if tag not in INLINE_TAGS and tag != "svg" and (
                opened := next((d for d in range(len(stack) - 1, 0, -1) if stack[d].tag not in INLINE_TAGS), 0)) and (
                stack[opened].tag == "p") and (tag in TEXT_LEAVES or not CLOSES_P.match(text, m.end())):
            for node in stack[opened:]:
                node.inner_end = node.end = m.start()
            del stack[opened:]
        node = Node(tag, m.group(3), m.start(), m.end())
        stack[-1].children.append(node)
        if not m.group(4) and tag not in void:
            stack.append(node)
    loose(pos, end)
    for node in stack:  # lo que nadie cerró acaba con su contenedor
        node.inner_end = node.end = end
    return root


@functools.lru_cache(maxsize=512)  # la vista previa de cada fila volvía a analizar todos los archivos del libro
def _tree(text, tables=True):
    """(árbol, nodos de sus bloques) de un XHTML; el árbol no cambia después de parse."""
    root = parse(text)
    return root, [n for _, n in leaves(root, tables)] if root else []


def read_tree(text, starts):
    """_tree con las tablas como las leyó el libro, cuyos bloques de este archivo empiezan en starts: con una revisión
    de antes que cambió celdas, cada una sigue siendo un bloque (review._fit_review)."""
    tree = _tree(text)
    return _tree(text, False) if set(starts) - {-1} - {n.start for n in tree[1]} else tree


def table_html(inner):
    """html de una tabla entera: sin comentarios, que la línea del editor enseñaría, y sin celdas vacías de una sola
    etiqueta (<td/>): lo escrito en una quedaba fuera de ella."""
    return re.sub(r"<(t[dh])\b([^<>]*?)\s*/>", r"<\1\2></\1>", _normal(re.sub(r"<!--.*?-->", "", inner, flags=re.S)))


def _whole_table(node):
    """¿Es una tabla que cabe en una línea del editor (convert.is_raw_table)? No con un título, una lista u otra tabla en
    una celda, ni con un <caption>, que la hoja no enseña. De una sola celda, no es una tabla: es un recuadro."""
    if node.tag != "table" or not convert.is_raw_table(_start_tag(f"<table{node.attrs or ''}>")):
        return False
    cells = [n for n in _descendants(node) if n.tag in ("td", "th")]
    inside = [list(_descendants(cell)) for cell in cells]
    held = {id(n) for n in (*cells, *itertools.chain(*inside))}
    return (sum(n.has_text() for n in cells) > 1
            and all(n.tag in CELL_TAGS for part in inside for n in part)
            and all(sum(n.tag in ("p", "div") for n in part) <= CELL_PROSE for part in inside)
            and all(id(n) in held or n.tag in TABLE_FRAME and not n.text for n in _descendants(node)))


LOOSE = "#text"  # etiqueta del texto que va suelto junto a otros bloques: no tiene elemento propio


def _with_loose(node):
    """Los hijos de node y, en su sitio, un nodo LOOSE por cada trozo de texto suelto con lo que lleva en línea: el
    «Uno» de <li>Uno<ul>…</ul></li> no era de ningún bloque y se perdía al rehacer el libro."""
    if not node.loose:
        return node.children
    parts = sorted([(c.start, c.end, c) for c in node.children] + [(a, b, None) for a, b in node.loose],
                   key=lambda part: part[:2])
    out = []
    for inline, run in itertools.groupby(parts, lambda part: part[2] is None or (
            part[2].tag in INLINE_TAGS and part[2].tag not in IMAGES and not part[2].blocky() and not part[2].images())):
        run = list(run)
        if not inline or all(child is not None for _, _, child in run):
            out += [child for _, _, child in run]
            continue
        while run[-1][2] is not None and not run[-1][2].has_text():  # el <br/> de antes de una lista
            run.pop()
        piece = Node(LOOSE, None, run[0][0], run[0][0])
        piece.inner_end = piece.end = run[-1][1]
        piece.children, piece.text = [child for _, _, child in run if child is not None], True
        out.append(piece)
    return out


def leaves(node, tables=True):
    """(kind, nodo) de los bloques del árbol en orden: "text" (párrafo, título o tabla entera), "image" o "break" (hr).
    tables: False, cada celda con texto es un bloque."""
    out = []
    for child in _with_loose(node):
        if child.tag == "hr":
            out.append(("break", child))
        elif child.tag in IMAGES:
            out.append(("image", child))
        elif child.tag in TEXT_LEAVES and not child.has_text() and _drawn(child):
            # <p class="brk"><svg …/></p>, el icono de separador que escribe la app: sin imagen que leer no era bloque
            # y al guardar el EPUB otra vez se quitaba (el separador salía vacío)
            out.append(("break", child))
        elif child.tag in TEXT_LEAVES or child.tag == LOOSE or (child.tag not in INLINE_TAGS and not child.blocky()) or (
                child.tag in INLINE_TAGS and child.has_text()) or tables and _whole_table(child):
            if child.has_text():
                out.append(("text", child))
            else:
                out += [("image", n) for n in child.images()]
        else:
            out += leaves(child, tables)
    return out


def _drawn(node):
    """¿Solo lleva dibujos SVG en línea (sin imagen enlazada dentro)?"""
    found = node.images()
    return bool(found) and all(n.tag == "svg" and not any(c.tag == "image" for c in _descendants(n)) for n in found)


def _descendants(node):
    for child in node.children:
        yield child
        yield from _descendants(child)


ATTRIBUTE = re.compile(r"""\s+([\w:.-]+)\s*=\s*("[^"]*"|'[^']*')""")


def _attribute(attrs, name, local=False):
    return next((m for m in ATTRIBUTE.finditer(attrs or "")
                 if (m[1].rsplit(":", 1)[-1] if local else m[1]) == name), None)


def _attr(attrs, name):
    m = _attribute(" " + (attrs or ""), name, local=":" not in name)
    return html.unescape(m[2][1:-1]) if m else ""


def _fragment(href):
    """Ancla de un enlace con sus atributos XML ya decodificados. Su archivo: _resolve."""
    return urllib.parse.unquote(href.partition("#")[2])


def _rel(base, target):
    """href de target (ruta del zip) desde el archivo base."""
    return urllib.parse.quote(posixpath.relpath(target, posixpath.dirname(base) or "."))


SPACES = re.compile(r"[^\S\u3000]+")


def _one_line(text):
    """text en una línea: el editor trabaja con un párrafo por línea. El espacio japonés de «！　» es una letra más, no se junta."""
    return SPACES.sub(" ", text.strip())


def _normal(inner):
    """html de un bloque: <em>/<strong> como <i>/<b>, que el editor y las herramientas entienden."""
    inner = re.sub(r"<(/?)em\b[^>]*>", r"<\1i>", inner)
    inner = re.sub(r"<(/?)strong\b[^>]*>", r"<\1b>", inner)
    return convert.double_quoted(_one_line(inner))


EMPHASIS = re.compile(r"<(/?)(em|strong|i|b)\b[^>]*>")


def restore_emphasis(new, original):
    """new, el texto cambiado de un bloque, con sus <i> y <b> como estaban en original: <em class="…">, que _normal
    simplificó para el editor. Tal cual si ya no son los mismos y en el mismo orden."""
    theirs = [m[0] for m in EMPHASIS.finditer(original)]
    ours = EMPHASIS.findall(new)
    if ours != EMPHASIS.findall(_normal(original)):
        return new
    left = iter(theirs)
    return EMPHASIS.sub(lambda m: next(left), new)


def _plain(inner):
    """Texto de un título: sin etiquetas, el salto de línea como espacio y sin lo que va en <rt>."""
    inner = re.sub(r"<rt\b.*?</rt>|<rp\b.*?</rp>", "", inner, flags=re.S)
    return " ".join(html.unescape(convert.TAGS.sub(" ", re.sub(r"<br\b[^>]*>", " ", inner))).split())


def shell_span(text, root=None, found=None):
    """(a, b): la cabecera de un XHTML del EPUB es text[:a] y su pie text[b:]. Se corta en los hijos del elemento
    que envuelve todos sus bloques: así lo de antes solo abre y lo de después solo cierra (un <figure> de en medio
    queda dentro). None sin bloques."""
    if root is None:
        root, found = _tree(text)
    if not found:
        return None
    first, last, node = found[0], found[-1], root
    while True:
        inside = lambda c: c.start <= first.start and last.end <= c.end
        child = next((c for c in node.children if inside(c)), None)
        if child is None or child in (first, last):
            break
        node = child
    holds = lambda leaf: next((c for c in node.children if c.start <= leaf.start and leaf.end <= c.end), leaf)
    return holds(first).start, holds(last).end


def file_shell(text, starts=()):
    """(antes, después) del texto de un XHTML del EPUB: su cabecera y su pie (shell_span). starts: ver read_tree."""
    span = shell_span(text, *read_tree(text, starts))
    return (text[:span[0]], text[span[1]:]) if span else (text, "")


OPENING_TAG = re.compile(r"<([\w:.-]+)")


def _start_tag(tag):
    """Etiqueta de apertura en una línea y sin espacios de sobra: así se compara la del editor con la del original."""
    return convert.double_quoted(" ".join(tag.split()))  # <p class='x'> como <p class="x">


PICTURE = re.compile(r"<(?:\w+:)?(?:img|image)\b[^>]*>")
SMALL_PICTURE = 8  # em: hasta este alto, un dibujo va en la línea de su párrafo
ICON_SIDE = 120  # px: hasta aquí, un dibujo dentro de un párrafo es un icono del texto; más grande, una lámina


def _stacked(plates):
    """Las láminas de un mismo párrafo en una sola imagen, una debajo de otra: el bloque solo lleva una."""
    images = [load(data) for data in plates]
    clear = any(map(has_alpha, images))
    side = max(max(im.size) for im in images)
    while sum(im.height for im in images) * max(im.width for im in images) > MAX_IMAGE_PIXELS:  # más, no se podría abrir
        side = side * 3 // 4
        images = [fitted(im, side) for im in images]
    images = [im.convert("RGBA") for im in images]
    out = Image.new("RGBA", (max(im.width for im in images), sum(im.height for im in images)), (255, 255, 255, 0))
    top = 0
    for im in images:
        out.paste(im, ((out.width - im.width) // 2, top))
        top += im.height
    return lighter_jpeg(png(out if clear else out.convert("RGB")))


def with_css(book):
    """Copia de un libro de EPUB con lo que decía el CSS de su original (cursiva, negrita y párrafos centrados o a la
    derecha), para sacarlo sin ese CSS (EPUB 2, Word…): un libro entero con sus pensamientos en
    <span class="calibre4"> salía sin una cursiva, y las fichas de estado, a la izquierda."""
    from .reader import book_style  # reader importa este módulo

    out = copy.copy(book)
    try:
        stat = Path(book.origin).stat()
    except OSError:
        return out
    props = book_style(book.origin, (stat.st_mtime_ns, stat.st_size)).props

    def look(name, attrs):
        """([«i», «b»] que faltan en una etiqueta, «center» o «right») para que se vea como en el original."""
        own = (d.partition(":") for d in _attr(attrs, "style").split(";"))
        css = props(name, tuple(_attr(attrs, "class").split())) | {k.strip().lower(): v.strip() for k, _, v in own}
        says = lambda prop, values: re.match(values, css.get(prop, "").lower())
        align = name != "li" and says("text-align", "center|right")  # una lista con alineación dejaría de serlo
        return (["i"] * bool(name not in ("i", "em") and says("font-style", "italic|oblique"))
                + ["b"] * bool(name not in ("b", "strong") and says("font-weight", "bold|[6-9]00")), align[0] if align else "")

    def marked(inner):
        opened = []  # (etiqueta, marcas puestas dentro)

        def tag(m):
            name = (m[2] or "").lower()
            if name not in INLINE_TAGS or m[4] or name in convert.VOID_ELEMENTS:
                return m[0]
            if not m[1]:
                opened.append((name, look(name, m[3])[0]))
                return m[0] + "".join(f"<{mark}>" for mark in opened[-1][1])
            closing = ""
            while any(name == other for other, _ in opened):
                other, inside = opened.pop()
                closing += "".join(f"</{mark}>" for mark in reversed(inside))
                if other == name:
                    break
            return closing + m[0]

        inner = TOKEN.sub(tag, inner)
        return inner + "".join(f"</{mark}>" for _, inside in reversed(opened) for mark in reversed(inside))

    out.blocks = []
    for b in book.blocks:
        if b.kind == "p":  # un título lleva el aspecto que le da el libro nuevo
            source = marked(b.html) if "<" in b.html else b.html
            m = TOKEN.match(b.opening or "<p>") if source and not convert.is_raw_table(b) else None
            whole, align = look(m[2].lower(), m[3]) if m and m[2] else ([], "")
            source = "".join(f"<{mark}>" for mark in whole) + source + "".join(f"</{mark}>" for mark in reversed(whole))
            b = replace(b, html=source, align=b.align or align)
        out.blocks.append(b)
    return out


def with_pictures(book):
    """Copia de un libro de EPUB con los dibujos de sus párrafos dentro del bloque, para sacarlo sin su original (EPUB 2,
    Word…): los iconos («♥ Vida») en el texto, como los de un PDF; una lámina, en Block.image del párrafo. Se perdían."""
    out = copy.copy(book)
    if not any(b.src and b.kind in ("p", "heading") and PICTURE.search(b.html) for b in book.blocks) \
            or not Path(book.origin).is_file():
        return out
    with zipfile.ZipFile(book.origin) as z:
        @functools.lru_cache(maxsize=None)
        def drawing(ref):
            """(etiqueta del icono, lámina) de un archivo del EPUB: una de las dos, o ninguna si no se puede leer."""
            try:
                data = z.read(ref)
                im = load(data)
            except (KeyError, artwork.ArtworkError, zipfile.BadZipFile, OSError):
                return "", b""
            if max(im.size) > ICON_SIDE and im.height > ICON_SIDE / 2:
                return "", artwork.portable(data)
            icon = base64.b64encode(png(fitted(im, ICON_SIDE))).decode()
            return f'<img class="icono" src="data:image/png;base64,{icon}" alt=""/>', b""

        out.blocks = []
        for b in book.blocks:
            if b.src and b.kind in ("p", "heading") and PICTURE.search(b.html):
                large = []

                def place(m, base=b.src[0]):
                    ref = _attr(m[0], "src") or _attr(m[0], "href")
                    if not ref or ref.startswith("data:"):
                        return m[0]
                    icon, plate = drawing(_resolve(base, ref))
                    large.extend([plate] if plate else [])
                    return icon
                b = replace(b, html=PICTURE.sub(place, b.html))
                if large and b.kind == "p":
                    b = replace(b, image=large[0] if len(large) == 1 else _stacked(large))
            out.blocks.append(b)
    return out


def picture_heights(book):
    """{bloque: alto en em} de los dibujos que el CSS del EPUB deja pequeños dentro de su párrafo: un logotipo no es una lámina."""
    from .reader import book_style  # reader importa este módulo
    try:
        stat = Path(book.origin).stat()
    except OSError:
        return {}
    out, props = {}, book_style(book.origin, (stat.st_mtime_ns, stat.st_size)).props
    for k, b in enumerate(book.blocks):
        if b.src and b.kind == "p" and len(tags := PICTURE.findall(b.html)) == 1:
            own = _decls(_attr(tags[0], "style"))
            tall = own.get("height") or props("img", tuple(_attr(tags[0], "class").split())).get("height", "")
            if (m := re.match(r"([\d.]+)em\b", tall)) and 0 < float(m[1]) <= SMALL_PICTURE:
                out[k] = float(m[1])
    return out


def table_pictures(book, block):
    """{src de un <img>: bytes} de las imágenes de las celdas de una tabla de un EPUB, que no son ilustraciones suyas."""
    found = {_attr(m[0], "src") for m in PICTURE.finditer(block.html)} if block.src else ()
    if not found or not Path(book.origin).is_file():
        return {}
    with zipfile.ZipFile(book.origin) as z:
        names = set(z.namelist())
        return {src: z.read(ref) for src in found if (ref := _resolve(block.src[0], src)) in names}


def _anchored(book):
    """(enlace, anclas) de un libro de EPUB que se rehace: enlace(bloque, href) es el href nuevo de una llamada a nota o a
    otro sitio del libro («» si no lleva a ninguno) y anclas {posición del bloque: marcas que van delante de su texto}."""
    targets, files = {}, {}
    for k, b in enumerate(book.blocks):
        if b.src and b.kind in ("p", "heading"):  # también el título que da el índice a un archivo con solo su portadilla
            files.setdefault(b.src[0], []).append(k)
            for m in TOKEN.finditer(b.html) if "<a" in b.html else ():
                href = _attr(m[3], "href") if m[2] == "a" else ""
                if href and not re.match(r"[a-z][a-z0-9+.-]*:", href, re.I):
                    targets[_resolve(b.src[0], href), _fragment(href)] = ""
    marks = {}
    if targets and Path(book.origin).is_file():
        with zipfile.ZipFile(book.origin) as z:
            for name in {name for name, _ in targets} & set(files):
                own = sorted(files[name], key=lambda k: book.blocks[k].src[3])
                spots = {"": 0}
                for m in TOKEN.finditer(convert.decode_xml(z.read(name))):
                    if m[3] and (ident := _attr(m[3], "id")):
                        spots.setdefault(ident, m.start())
                for ident, at in spots.items():
                    if (name, ident) in targets:  # el bloque que lo lleva dentro, o el que sigue
                        k = next((k for k in own if book.blocks[k].src[4] > at), own[-1])
                        key = convert.WORD_BOOKMARK + uuid.uuid5(uuid.NAMESPACE_URL, f"{book.origin}|{name}#{ident}").hex
                        targets[name, ident] = "#" + key
                        marks[k] = marks.get(k, "") + f'<span id="{key}"></span>'
    return lambda b, href: targets.get((_resolve(b.src[0], href), _fragment(href)), "") if b.src else "", marks


def flattened(book, keep_ruby=False):
    """Copia del libro para rehacerlo con el escritor normal (EPUB 2, recopilatorio): sin el original, con solo el HTML
    y las imágenes que admiten todos los lectores; el furigana pasa a «base (lectura)». keep_ruby: rehecho en EPUB 3
    («Estilo de la aplicación»), que además conserva el furigana, los colores y tamaños puestos en el texto y lo que
    escribe el editor de la app: versalitas, notas, tablas, títulos ocultos y el formato de un párrafo."""
    out = with_pictures(with_css(book))
    link, marks = _anchored(book)
    out.origin, out.cover = "", book.cover and artwork.portable(book.cover)
    styles = {s["id"] for s in convert.clean_named_styles(book.named_styles)}
    hidden = hidden_titles(book)
    openings = _openings(book) if keep_ruby else {}
    blocks, out.blocks = out.blocks, []
    for k, block in enumerate(blocks):
        if convert.is_raw_table(block):
            if block.src:  # la del original; una puesta en el editor va tal cual
                flat = _flat(block.html, "<br/>", functools.partial(link, block), keep_ruby, block.orig, table=True)
                if k in marks:  # dentro de una celda: en <table> no cabe un <span>
                    flat = re.sub(r"<t[dh]\b[^>]*>", lambda m, k=k: m[0] + marks[k], flat, count=1)
                block = replace(block, html=flat, opening=_add_class(FOREIGN.sub("", block.opening), "tabla"))
        elif block.kind in ("p", "heading"):
            classes = " ".join(key for key in convert.named_style_ids(block.opening) if key in styles)
            opening = f'<p class="{classes}">' if classes and block.kind == "p" else ""
            if k in hidden:  # «c93», que solo estaba en el índice, salía impreso en la página de su ilustración
                opening = convert.HIDDEN_TITLE
            flat = _flat(block.html, "<br/>" if block.kind == "p" or keep_ruby else " ", functools.partial(link, block), keep_ruby,
                         block.orig)
            if keep_ruby and block.kind == "p" and (style := _attr(block.opening, "style")):
                theirs = _decls(_attr(openings.get(k, ""), "style"))
                own = {name: value for name, value in _decls(style).items() if theirs.get(name) != value}
                if look := _kept_look("; ".join(f"{n}: {v}" for n, v in theirs.items() if n not in own)):
                    flat = f'<span style="{html.escape(look)}">{flat}</span>'  # el párrafo entero de un color
                if own:  # puesto en el editor
                    if block.align in ("center", "right"):  # con style propio no lleva la clase de su alineación
                        own.setdefault("text-align", block.align)
                    opening = _set_attr(opening or "<p>", "style", "; ".join(f"{n}: {v}" for n, v in own.items()))
            block = replace(block, html=marks.get(k, "") + flat, opening=opening)
        elif block.image:
            block = replace(block, image=artwork.portable(block.image))
        out.blocks.append(block)
    return out


TABLE_PARTS = {*TABLE_FRAME, "td", "th", "p", "div"}
FOREIGN = re.compile(r'\s+(?:id|[\w.-]+:[\w.-]+)\s*=\s*"[^"]*"')  # de una tabla rehecha: sus anclas van en marks
FLAT_TAGS = {"i", "b", "em", "strong", "u", "s", "small", "sup", "sub"}
RUBY_TAGS = {"ruby", "rb", "rt", "rp"}
APP_CLASSES = {("small", "sc"), ("span", "nota")}  # versalitas y nota al pie, como las escribe el editor (convert.NOTE)
HIDDEN = re.compile(r"display\s*:\s*none")
COLOR = re.compile(r"#[0-9a-f]{3,8}|[a-z]+|(?:rgb|hsl)a?\([\d\s.,%/]+\)")
PLAIN_COLORS = {"black", "#000", "#000000", "white", "#fff", "#ffffff", "windowtext", "inherit", "initial", "currentcolor",
                "transparent", "auto"}
RELATIVE_SIZE = re.compile(r"[\d.]+(?:em|rem|%)|smaller|larger")


def _decls(style):
    """{propiedad: valor} de un atributo style."""
    parts = (d.partition(":") for d in style.split(";"))
    return {name.strip().lower(): value.strip() for name, _, value in parts if name.strip() and value.strip()}


def _kept_look(style):
    """De un style del original, lo que dice algo del texto: su color, su fondo, su tamaño relativo y su subrayado. El
    resto es su maqueta; un negro o un blanco sueltos no se leerían en modo oscuro o claro."""
    said = {name: " ".join(value.lower().split()) for name, value in _decls(style).items()}
    out = {}
    back = said.get("background-color") or said.get("background", "")
    if COLOR.fullmatch(back) and back not in PLAIN_COLORS - {"black", "#000", "#000000"}:
        out["background-color"] = back
    color = said.get("color", "")
    if COLOR.fullmatch(color) and (out or color not in PLAIN_COLORS):
        out["color"] = color
    size = said.get("font-size", "")
    if RELATIVE_SIZE.fullmatch(size) and size not in ("1em", "1rem", "100%"):
        out["font-size"] = size
    line = said.get("text-decoration") or said.get("text-decoration-line", "")
    if line in ("underline", "line-through"):
        out["text-decoration"] = line
    return "; ".join(f"{name}: {value}" for name, value in out.items())


def hidden_titles(book, edited=()):
    """Bloques de los títulos que salen en el índice pero no se ven en la página: el oculto que escribe la app y, de un
    EPUB de entrada, el que solo está en su índice y el que oculta su hoja de estilo (también si se rehace). edited: sus
    hojas cambiadas en el editor (book_style)."""
    from .reader import book_style  # reader importa este módulo

    props = None
    if book.origin:
        try:
            stat = Path(book.origin).stat()
            props = book_style(book.origin, (stat.st_mtime_ns, stat.st_size), edited).props
        except (OSError, zipfile.BadZipFile):  # el EPUB ya no está: sin su hoja de estilo
            pass
    out = set()
    for k, b in enumerate(book.blocks):
        if b.kind != "heading":
            continue
        unwritten = bool(book.origin) and b.src[3:4] == (-1,)
        styled = props and props(b.tag, tuple(_attr(b.opening, "class").split())).get("display", "").lower() == "none"
        if unwritten or styled or HIDDEN.search(_attr(b.opening, "style")):
            out.add(k)
    return out


def _openings(book):
    """{bloque: etiqueta de apertura que tenía en el original} de los párrafos con style: lo demás se puso en el editor."""
    wanted, out = {}, {}
    for k, b in enumerate(book.blocks):
        if b.kind == "p" and b.src and b.src[3] >= 0 and "style" in b.opening:
            wanted.setdefault(b.src[0], []).append(k)
    if wanted and Path(book.origin).is_file():
        with zipfile.ZipFile(book.origin) as z:
            for name, found in wanted.items():
                text = convert.decode_xml(z.read(name))
                for k in found:
                    m = TOKEN.match(text, book.blocks[k].src[3])
                    out[k] = m[0] if m else ""
    return out


def cover_page(book):
    """Cuántos bloques del principio son la página de portada del original (su imagen, con o sin título): rehecho, la
    portada la escribe la app y salía dos veces. 0 si no la tiene, o si se cambió su imagen o se le añadió algo."""
    first = book.blocks[0].src[:1] if book.blocks else ()
    if not (first and book.cover and book.cover_src and Path(book.origin).is_file()):
        return 0
    page = list(itertools.takewhile(lambda b: b.src[:1] == first, book.blocks))
    pictures = [b for b in page if b.kind == "image"]
    if len(pictures) != 1 or pictures[0].ref != book.cover_src or any(b.kind not in ("image", "heading") for b in page):
        return 0
    with zipfile.ZipFile(book.origin) as z:
        return len(page) if pictures[0].image == z.read(book.cover_src) else 0


# Páginas que añade la app: opción -> lo que lleva dentro la suya
APP_PAGES = {"contents": '<h1 class="toc" id="titulo">', "synopsis": '<h1 id="titulo">Sinopsis</h1>',
             "credits": 'class="tp-credits"'}
APP_NAMES = {"contents.xhtml": "contents", "contenido.xhtml": "contents", "sinopsis.xhtml": "synopsis",
             "credits.xhtml": "credits", "titulo.xhtml": "credits"}


def app_pages(book, **written):
    """Bloques de las páginas que escribió la app en el original y va a escribir otra vez (written: opción -> bool): al
    rehacerlo quedaban como un capítulo más, otro en cada vuelta. «Contenido», siempre; una editada a mano se queda."""
    files = {}
    for k, b in enumerate(book.blocks):
        if b.src and posixpath.basename(b.src[0]) in APP_NAMES:
            files.setdefault(b.src[0], []).append(k)
    if not files or not Path(book.origin).is_file():
        return set()
    out = set()
    with zipfile.ZipFile(book.origin) as z:
        for name, blocks in files.items():
            page = APP_NAMES[posixpath.basename(name)]
            same = all(book.blocks[k].src[3] < 0 or book.blocks[k].html == book.blocks[k].orig for k in blocks)
            if (page == "contents" or written.get(page) and same) and APP_PAGES[page] in convert.decode_xml(z.read(name)):
                out.update(blocks)
    return out


def _flat(inner, br=" ", link=lambda href: "", keep_ruby=False, orig="", table=False):
    """inner con solo FLAT_TAGS, sin sus atributos, los iconos, los enlaces a la web y al propio libro (link(href)) y br en
    cada salto de línea. Cada cierre va con su apertura: quitar «<i class="x">» y dejar su «</i>» daba un capítulo que
    ningún lector abre. keep_ruby: también RUBY_TAGS, APP_CLASSES y el style: de uno del original (orig, el html leído),
    solo _kept_look; de uno puesto en el editor, todo. Sin él, el furigana va entre paréntesis. table: inner es el de
    una tabla entera, con sus filas y sus celdas."""
    if not keep_ruby:
        inner = re.sub(r"<rt\b[^>]*>(.*?)</rt>", r" (\1)", inner, flags=re.S)
        inner = re.sub(r"<rp\b.*?</rp>", " ", inner, flags=re.S)
    opened = []  # (etiqueta, ¿se conserva?)

    def tag(m):
        name = (m[2] or "").rsplit(":", 1)[-1].lower()
        if name == "br":
            return br
        if convert.ICON.fullmatch(m[0]):
            return m[0]
        if table and name in TABLE_PARTS:
            return FOREIGN.sub("", m[0])
        if not name or m[4]:  # comentario o etiqueta vacía
            return ""
        if not m[1]:
            href = _attr(m[3], "href") if name == "a" else ""
            if href and not href.lower().startswith(("http://", "https://")):
                href = link(href)
            own = next((c for c in _attr(m[3], "class").split() if (name, c) in APP_CLASSES), "") if keep_ruby else ""
            style = _attr(m[3], "style") if keep_ruby else ""
            if style and m[3] in orig:
                style = _kept_look(style)
            kept = (name in FLAT_TAGS or bool(href or own) or name == "span" and bool(style)
                    or keep_ruby and name in RUBY_TAGS)
            opened.append((name, kept))
            said = (("href", href), ("class", own), ("style", style))
            return f"<{name}{''.join(f' {key}="{html.escape(value)}"' for key, value in said if value)}>" if kept else ""
        out = ""
        while any(name == other for other, _ in opened):
            other, kept = opened.pop()
            out += f"</{other}>" * kept
            if other == name:
                break
        return out

    inner = TOKEN.sub(tag, inner)
    return _one_line(inner + "".join(f"</{name}>" for name, kept in reversed(opened) if kept))


# ---------------------------------------------------------------- cambios en una etiqueta

def _with_css(tag, css):
    """Etiqueta de apertura con css añadido al final de su style (lo pone la cinta: gana a lo que ya tenía)."""
    old = _attr(tag, "style").strip().rstrip(";")
    return _set_attr(tag, "style", (old + "; " if old else "") + css)


def _set_attr(tag, name, value):
    """Etiqueta de apertura con el atributo name cambiado (o añadido)."""
    value = html.escape(value)
    if m := _attribute(tag, name):
        return tag[:m.start(2)] + f'"{value}"' + tag[m.end(2):]
    return re.sub(r"\s*(/?)>$", lambda m: f' {name}="{value}"{m[1]}>', tag, count=1)


def _add_class(tag, name):
    """Etiqueta de apertura con la clase name añadida si no la tenía ya."""
    classes = _attr(tag, "class").split()
    return tag if name in classes else _set_attr(tag, "class", " ".join(classes + [name]))


def _without_attr(tag, name):
    m = _attribute(tag, name)
    return tag[:m.start()] + tag[m.end():] if m else tag


def _without_ids(piece):
    """Una copia conserva el marcado, pero sus anclas pertenecen al original."""
    return TOKEN.sub(lambda m: _without_attr(_without_attr(m[0], "id"), "xml:id")
                     if m[2] and not m[1] else m[0], piece)


def _anchor_ids(text):
    return {anchor for m in TOKEN.finditer(text) if m[3] and not m[1]
            if (anchor := _attr(m[3], "id"))}
