"""Análisis de XHTML y adaptación del marcado a EPUB 2."""
import copy
import functools
import html
import posixpath
import re
import urllib.parse
from dataclasses import replace

from lnc.motor import artwork, convert

# Etiqueta, comentario, CDATA o instrucción: el resto es texto
TOKEN = re.compile(r"<!--.*?-->|<!\[CDATA\[.*?\]\]>|<[?!][^>]*>|<(/?)([A-Za-z][\w:.-]*)((?:\s+[^\s=>/<]+(?:\s*=\s*(?:\"[^\"]*\"|'[^']*'))?)*)\s*(/?)>",
                   re.S)
INLINE_TAGS = {"a", "abbr", "b", "bdi", "bdo", "br", "cite", "code", "data", "dfn", "em", "i", "kbd", "mark", "q",
               "rp", "rt", "rtc", "ruby", "rb", "s", "samp", "small", "span", "strong", "sub", "sup", "time", "u",
               "var", "wbr", "img", "del", "ins", "font", "big", "tt"}
TEXT_LEAVES = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "pre"}
IMAGES = {"img", "svg"}
HEADINGS = {f"h{n}" for n in range(1, 7)}
EMPTY_MARK = re.compile(r"\s*<(span|a)\b[^>]*?(?:/>|>\s*</\1>)")  # <span epub:type="pagebreak" …></span>, <a id=…/>
TRAILING_MARKS = re.compile(r"(?:<(span|a)\b[^>]*?(?:/>|>\s*</\1>)\s*)+$")


class Node:
    """Elemento del XHTML con sus posiciones en el texto del archivo."""

    def __init__(self, tag, attrs, start, inner):
        self.tag, self.attrs, self.start, self.inner = tag, attrs, start, inner
        self.inner_end = self.end = inner
        self.children, self.text = [], False  # text: lleva texto directo (no solo espacios)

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
    for m in tags:
        if text[pos:m.start()].strip() and html.unescape(text[pos:m.start()]).strip():
            stack[-1].text = True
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
                        node.inner_end, node.end = m.start(), m.end()
                    del stack[depth:]
                    break
            else:
                if m[2] == body[2]:
                    end = m.start()
                    break
            continue
        node = Node(tag, m.group(3), m.start(), m.end())
        stack[-1].children.append(node)
        if not m.group(4) and tag not in void:
            stack.append(node)
    if text[pos:end].strip() and html.unescape(text[pos:end]).strip():
        stack[-1].text = True
    root.inner_end = root.end = end
    return root


@functools.lru_cache(maxsize=512)  # la vista previa de cada fila volvía a analizar todos los archivos del libro
def _tree(text):
    """(árbol, nodos de sus bloques) de un XHTML; el árbol no cambia después de parse."""
    root = parse(text)
    return root, [n for _, n in leaves(root)] if root else []


def leaves(node):
    """(kind, nodo) de los bloques del árbol en orden: "text" (párrafo o título), "image" o "break" (hr)."""
    out = []
    for child in node.children:
        if child.tag == "hr":
            out.append(("break", child))
        elif child.tag in IMAGES:
            out.append(("image", child))
        elif child.tag in TEXT_LEAVES and not child.has_text() and _drawn(child):
            # <p class="brk"><svg …/></p>, el icono de separador que escribe la app: sin imagen que leer no era bloque
            # y al guardar el EPUB otra vez se quitaba (el separador salía vacío)
            out.append(("break", child))
        elif child.tag in TEXT_LEAVES or (child.tag not in INLINE_TAGS and not child.blocky()) or (
                child.tag in INLINE_TAGS and child.has_text()):
            if child.has_text():
                out.append(("text", child))
            else:
                out += [("image", n) for n in child.images()]
        else:
            out += leaves(child)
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
    """Ancla de un enlace con sus atributos XML ya decodificados."""
    return urllib.parse.unquote(href.partition("#")[2])


def _rel(base, target):
    """href de target (ruta del zip) desde el archivo base."""
    return urllib.parse.quote(posixpath.relpath(target, posixpath.dirname(base) or "."))


def _resolve(base, href):
    """Ruta dentro del zip de href, relativa al archivo base."""
    href = urllib.parse.unquote(href.split("#")[0])
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), href)) if href else base


def _normal(inner):
    """html de un bloque: <em>/<strong> como <i>/<b>, que el editor y las herramientas entienden."""
    inner = re.sub(r"<(/?)em\b[^>]*>", r"<\1i>", inner)
    inner = re.sub(r"<(/?)strong\b[^>]*>", r"<\1b>", inner)
    return convert.double_quoted(" ".join(inner.split()))  # una línea: el editor trabaja con un párrafo por línea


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


def file_shell(text):
    """(antes, después) del texto de un XHTML del EPUB: su cabecera y su pie (shell_span)."""
    span = shell_span(text)
    return (text[:span[0]], text[span[1]:]) if span else (text, "")


OPENING_TAG = re.compile(r"<([\w:.-]+)")


def _start_tag(tag):
    """Etiqueta de apertura en una línea y sin espacios de sobra: así se compara la del editor con la del original."""
    return convert.double_quoted(" ".join(tag.split()))  # <p class='x'> como <p class="x">


def flattened(book):
    """Copia del libro para rehacerlo con el escritor normal (EPUB 2, recopilatorio): sin el original, con solo el HTML
    y las imágenes que admiten todos los lectores; el furigana pasa a «base (lectura)»."""
    out = copy.copy(book)
    out.origin, out.cover = "", book.cover and artwork.portable(book.cover)
    styles = {s["id"] for s in convert.clean_named_styles(book.named_styles)}
    out.blocks = []
    for block in book.blocks:
        if block.kind in ("p", "heading"):
            classes = " ".join(key for key in convert.named_style_ids(block.opening) if key in styles)
            opening = f'<p class="{classes}">' if classes and block.kind == "p" else ""
            block = replace(block, html=_flat(block.html, "<br/>" if block.kind == "p" else " "), opening=opening)
        elif block.image:
            block = replace(block, image=artwork.portable(block.image))
        out.blocks.append(block)
    return out


FLAT_TAGS = {"i", "b", "em", "strong", "u", "s", "small", "sup", "sub"}


def _flat(inner, br=" "):
    """inner con solo FLAT_TAGS, sin sus atributos, los enlaces a la web y br en cada salto de línea. Cada cierre va con
    su apertura: quitar «<i class="x">» y dejar su «</i>» daba un capítulo que ningún lector abre."""
    inner = re.sub(r"<rt\b[^>]*>(.*?)</rt>", r" (\1)", inner, flags=re.S)
    inner = re.sub(r"<rp\b.*?</rp>", " ", inner, flags=re.S)
    opened = []  # (etiqueta, ¿se conserva?)

    def tag(m):
        name = (m[2] or "").rsplit(":", 1)[-1].lower()
        if name == "br":
            return br
        if not name or m[4]:  # comentario o etiqueta vacía
            return ""
        if not m[1]:
            href = _attr(m[3], "href") if name == "a" else ""
            kept = name in FLAT_TAGS or href.lower().startswith(("http://", "https://"))  # los demás, notas y anclas
            opened.append((name, kept))
            return (f'<a href="{html.escape(href)}">' if href else f"<{name}>") if kept else ""
        out = ""
        while any(name == other for other, _ in opened):
            other, kept = opened.pop()
            out += f"</{other}>" * kept
            if other == name:
                break
        return out

    inner = TOKEN.sub(tag, inner)
    return " ".join((inner + "".join(f"</{name}>" for name, kept in reversed(opened) if kept)).split())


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
