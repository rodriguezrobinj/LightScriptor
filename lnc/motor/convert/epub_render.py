"""Convenciones de XHTML, estilos, metadatos y marcado Kobo para escribir EPUB."""

import base64
import difflib
import hashlib
import html
import io
import re
import uuid
from dataclasses import replace
from datetime import datetime

from PIL import Image

from lnc.motor.design.stylesheets import (
    AFTER_BREAK,
    BASE_CSS,
    BOX_STYLES,
    MARKUP_CLASS,
    MARKUP_CSS,
    ORIGINAL,
    SEPARATORS,
    SEPARATOR_CHOICES,
    SEPARATOR_COLOR,
    STYLES,
    TITLE_STYLES,
    TITLE_STYLE_CHOICES,
    TOC_ALIGN_CHOICES,
    TOC_NAV_CHOICES,
    TOC_READING_FORMATS,
    TOC_STYLES,
    TOC_STYLE_CHOICES,
    TOC_SUB_LAYOUT_CHOICES,
    TOC_SUB_STYLE_CHOICES,
    TOC_TITLE_CHOICES,
    _TOC_CENTERED_STYLES,
    indent_css,
    indent_everywhere,
    paragraph_indent,
    separator_choice,
    separator_color_css,
    separator_color_value,
    toc_css,
)
from lnc.util.updater import APP_VERSION

from .images import image_extension, image_key
from .markup import BAD_XML, TAGS, VOID_ELEMENTS, _MARKUP_TAG, _balanced, is_rule
from .storage import MAX_IMAGE_PIXELS
from .svg import icon_html, trace_svg


def toc_nav_has_subtitles(toc_subtitles=True, toc_nav_subtitles="Igual que la página"):
    """Si el índice del lector (nav.xhtml / toc.ncx) incluye subtítulos."""
    if toc_nav_subtitles == "Solo capítulos":
        return False
    if toc_nav_subtitles == "Capítulos y subtítulos":
        return True
    return bool(toc_subtitles)


def toc_reading_html(minutes, fmt="Junto al título"):
    """Fragmento XHTML con los minutos de lectura de un capítulo para «Contenido»."""
    if not minutes:
        return ""
    if fmt == "Entre paréntesis":
        return f' <span class="min">({minutes} min)</span>'
    if fmt == "Alineado a la derecha":
        return f' <span class="min min-right">{minutes} min</span>'
    return f' <span class="min">· {minutes} min</span>'


def toc_reading_total_text(minutes):
    """Resumen del tiempo estimado de lectura del tomo entero."""
    if not minutes or minutes <= 0:
        return ""
    hours, rem = divmod(int(minutes), 60)
    if hours and rem:
        return f"Lectura estimada: {hours} h {rem} min"
    if hours:
        return f"Lectura estimada: {hours} h"
    return f"Lectura estimada: {rem} min"


def toc_subtitles_html(entries, sub_layout="Según el diseño"):
    """Elementos <li> de subtítulos para la página «Contenido»; entries es [(href, text_html)]."""
    if not entries:
        return ""
    if sub_layout == "Con raya (—)":
        return "".join(f'<li><span class="toc-mark">— </span><a href="{href}">{text}</a></li>' for href, text in entries)
    if sub_layout == "Con viñeta (•)":
        return "".join(f'<li><span class="toc-mark">• </span><a href="{href}">{text}</a></li>' for href, text in entries)
    if sub_layout == "En línea (·)":
        return "".join(
            f'<li>{"" if i == 0 else "<span class=\"toc-sep\"> · </span>"}<a href="{href}">{text}</a></li>'
            for i, (href, text) in enumerate(entries)
        )
    return "".join(f'<li><a href="{href}">{text}</a></li>' for href, text in entries)


CHAPTER_NUMBER = re.compile(  # "Capítulo 3: Nombre" -> número y nombre, para el inicio de capítulo
    r"((?:cap[ií]tulo|chapter|pr[oó]logo|prologue|ep[ií]logo|epilogue|interludio|interlude|parte|part"
    r"|historia (?:paralela|adicional|corta))(?: [\w.]+|\d+(?:[.,]\d+)?\b)?)\s*[:.\-–—]\s*(.+)", re.I)


def chapter_parts(title):
    """(número, lo que los separa, nombre, clase del nombre) de un título de capítulo que se escribe en dos líneas, con
    sus etiquetas; None si va en una."""
    m = CHAPTER_NUMBER.fullmatch(title)
    if not m or not (_balanced(m.group(1)) and _balanced(m.group(2))):
        return None
    # los nombres largos, algo menores
    return m[1], title[m.end(1):m.start(2)], m[2], "name long" if len(html.unescape(m[2])) > 45 else "name"


def _chapter_heading(title, colon=False):
    """<h1> de un capítulo: si empieza por "Capítulo 3:" o similar, número y nombre en dos líneas. Con formato
    (<i>), solo si cada parte cierra sus etiquetas. colon: el número conserva sus dos puntos, como en la plantilla importada."""
    if not (parts := chapter_parts(title)):
        return f"<h1>{title}</h1>"
    num, _, name, kind = parts
    return f'<h1><span class="num">{num}{":" * colon}</span> <span class="{kind}">{name}</span></h1>'


def model_mark(row, images, kind="brk-img", alt="* * *"):
    """El separador de escena de una plantilla importada, su texto o su dibujo; con kind «adorno», el de sus títulos."""
    if "image" not in row:
        return f'<p class="brk">{html.escape(row["text"], quote=False)}</p>'
    data = base64.b64decode(row["image"])
    src = f"img/{kind}-{image_key(data)}.png"
    images[src] = data
    return f'<div class="{kind}"><img src="{src}" alt="{alt}"/></div>'


CONTAINER = """<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>
"""


# qué versión hizo el libro, para los reportes de errores: en el <head>, que ningún lector enseña
GENERATOR = f'<meta name="generator" content="LightScriptor {APP_VERSION}"/>'


_XHTML11_TAGS = frozenset("""
    a abbr acronym address area b bdo big blockquote br button caption cite code col colgroup dd del dfn div
    dl dt em fieldset form h1 h2 h3 h4 h5 h6 hr i img input ins kbd label legend li map noscript object ol
    optgroup option p param pre q samp script select small span strong sub sup table tbody td textarea tfoot
    th thead tr tt ul var
""".split())
_LEGACY_BLOCKS = frozenset("article aside details figcaption figure footer header hgroup main nav section summary".split())
_LEGACY_STYLES = {"u": "text-decoration: underline", "s": "text-decoration: line-through",
                  "strike": "text-decoration: line-through", "mark": "background-color: yellow",
                  "bdi": "unicode-bidi: embed"}
_TAG_NAME = re.compile(r"<(/?)([\w:.-]+)")
_TAG_ATTR = re.compile(r"""\s+([\w:.-]+)\s*=\s*("[^"]*"|'[^']*')""")


def _epub2_body(body):
    """Adapta las etiquetas del editor al XHTML 1.1 sin perder el formato ni el texto."""
    body = re.sub(r"<rp\b[^>]*>.*?</rp>", "", body, flags=re.I | re.S)
    body = re.sub(r"<rt\b[^>]*>(.*?)</rt>", r" (\1)", body, flags=re.I | re.S)

    def legacy(match):
        tag = _TAG_NAME.match(match[0])
        closing, name = tag[1], tag[2].lower()
        if name == "wbr":
            return "&#8203;" if not closing else ""
        known = name in _XHTML11_TAGS
        replacement = name if known else "div" if name in _LEGACY_BLOCKS else "span"
        if closing:
            return f"</{replacement}>"
        attrs, default = [], _LEGACY_STYLES.get(name, "")
        for attr in _TAG_ATTR.finditer(match[0], tag.end()):
            key = attr[1].lower()
            if key in ("role", "hidden", "lang") or key.startswith(("aria-", "data-", "epub:")):
                continue
            if not known and key not in ("class", "id", "style", "title", "dir", "xml:lang"):
                continue
            if key == "style" and default:
                attrs.append(f" style={attr[2][0]}{default}; {attr[2][1:]}")
                default = ""
            else:
                attrs.append(attr[0])
        if default:
            attrs.append(f' style="{default}"')
        end = "/>" if match[0].endswith("/>") or name in VOID_ELEMENTS else ">"
        return f"<{replacement}{''.join(attrs)}{end}"

    return _MARKUP_TAG.sub(legacy, body)


def _xhtml(title, body, lang, epub2=False, kind=None, css="style.css"):
    """Página XHTML del libro. epub2: XHTML 1.1, como pide EPUB 2 (sin <meta charset> ni lang, que no existen en él).
    kind: (frontmatter|bodymatter|backmatter, epub:type, role) de EPUB 3: el lector y el lector de pantalla saben
    qué es la página (prólogo, notas…). El contenido va en un <section> con el nombre de su título."""
    if kind and not epub2:
        matter, etype, role = kind
        label = ' aria-labelledby="titulo"' if 'id="titulo"' in body else f' aria-label="{html.escape(title)}"'
        attrs = (f' epub:type="{etype}"' if etype else "") + (f' role="{role}"' if role else "") + label
        body = f"<section{attrs}>\n{body}\n</section>"
        return _xhtml(title, body, lang, css=css).replace("<body>", f'<body epub:type="{matter}">', 1)
    if epub2:
        body = _epub2_body(body)
    head = (('<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">\n'
             f'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="{lang}">\n'
             '<head><meta http-equiv="Content-Type" content="text/html; charset=utf-8"/>') if epub2 else
            ('<!DOCTYPE html>\n<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"'
             f' lang="{lang}" xml:lang="{lang}">\n<head><meta charset="utf-8"/>'))
    return ('<?xml version="1.0" encoding="utf-8"?>\n' + head + GENERATOR
            + f'<title>{html.escape(BAD_XML.sub("", title))}</title>'
            f'<link rel="stylesheet" type="text/css" href="{css}"/></head>\n'
            f'<body>\n{BAD_XML.sub("", body)}\n</body>\n</html>\n')  # un carácter de control rompe el XML


def page_shell(title, lang="es", is_chapter=True):
    """(antes, después) del texto en la página de una sección de write_epub (EPUB 3): lo que el editor enseña y deja
    cambiar en «Código HTML». Un capítulo lleva su <h1 id="titulo">, y su <section> se nombra con él."""
    tail = ' id="titulo"' if is_chapter else ""
    mark = ""  # uso privado: BAD_XML quitaría un carácter de control
    before, after = _xhtml(title, mark + tail, lang, False, _section_kind(title, is_chapter)).split(mark)
    return before, after[len(tail):]


def set_shell(book, k, shell):
    """Cabecera editada (Block.shell) de la sección que empieza en el bloque k; () vuelve a la de siempre. Lista
    nueva: la de antes sigue en el deshacer de la ventana."""
    book.blocks = list(book.blocks)
    book.blocks[k] = replace(book.blocks[k], shell=tuple(shell))


KOBO_BLOCK = re.compile(r"(<((?P<prefix>[\w.-]+:)?(?:p|h1|h2))\b[^>]*>)(.*?)(</\2\s*>)", re.S)


def _sentences(text):
    """Trozos de text, cada uno una frase con su espacio final: juntos dan text sin cambios."""
    return [s for s in re.findall(r"[^.!?…]*(?:[.!?…]+[»\"”’)\]]*\s*|$)", text) if s]


def _kepub(xhtml):
    """Sección en formato Kobo (KEPUB): cada frase en un koboSpan, con el que el Kobo cuenta páginas,
    tiempo de lectura y subraya, y el cuerpo en los div que espera su motor (como kepubify).
    Solo se envuelven nodos de texto: las etiquetas quedan igual y el anidado sigue siendo válido."""
    paragraph = 0

    def wrap(m):
        nonlocal paragraph
        paragraph += 1
        n, out = 0, []
        span = (m["prefix"] or "") + "span"
        for piece in re.split(r"(<[^>]+>)", m[4]):
            if piece.startswith("<") or not piece.strip():
                out.append(piece)
                continue
            for s in _sentences(piece):
                n += 1
                out.append(f'<{span} class="koboSpan" id="kobo.{paragraph}.{n}">{s}</{span}>')
        return m[1] + "".join(out) + m[5]

    def columns(m):
        div = (m["prefix"] or "") + "div"
        return (f'{m[1]}\n<{div} id="book-columns"><{div} id="book-inner">\n'
                f'{m[4]}\n</{div}></{div}>\n{m[5]}')

    return re.sub(r'(<(?P<body>(?P<prefix>[\w.-]+:)?body)(?=[\s>])[^>]*>)\n?(.*?)\n?(</(?P=body)\s*>)',
                  columns, KOBO_BLOCK.sub(wrap, xhtml), count=1, flags=re.S)



def _stamp(part, k):
    """part con data-lnc="k" en su primer elemento (tras la marca de página, que no es del bloque)."""
    return re.sub(r'^(\s*(?:<span [^>]*></span>)?<[A-Za-z][\w:]*)', rf'\1 data-lnc="{k}"', part, count=1)


MAX_SEP_EM = 15.0  # ancho máximo aproximado de un separador de texto en em (cabe en 1 línea en móvil)
MIN_SEP_FONT = 0.35  # tope inferior de escala para que los símbolos sigan siendo legibles
_SEP_BREAK = re.compile(r"<br\s*/?>|[\r\n]+", re.I)
_SEP_SPACE = frozenset(" \t\u00a0\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a")
_SEP_NARROW = frozenset("_-~*·•.#|!,:;'\"`^")


def _single_line_separator(content):
    """Quita saltos de línea y <br/> de un separador de texto para que nunca ocupe más de una línea."""
    return _SEP_BREAK.sub(" ", content).strip()


def _separator_font_size(content, style=""):
    """Tamaño CSS (p. ej. '0.45em') para que un separador largo quepa en una línea en pantallas estrechas, o ''."""
    plain = html.unescape(TAGS.sub("", content)).strip()
    if not plain:
        return ""
    em = sum(0.3 if c in _SEP_SPACE else 0.55 if c in _SEP_NARROW else 0.65 if ord(c) < 128 else 1.0 for c in plain)
    base = 1.2 if style == "Novela ligera" else 1.0  # STYLES["Novela ligera"] pone p.brk a 1.2em
    if em * base <= MAX_SEP_EM:
        return ""
    scale = max(MIN_SEP_FONT, min(1.0, MAX_SEP_EM / em))
    return f"{scale:.2f}".rstrip("0").rstrip(".") + "em"


def separator_subtitle_label(block, style="Clásico", choice="Según el estilo"):
    """Símbolo de texto del separador cuando se usa como subtítulo sin escribir un nombre personalizado."""
    choice = separator_choice(choice)
    if choice in ("Icono del original", "Imagen del original"):
        if block is not None and not block.image:
            plain = html.unescape(TAGS.sub("", _single_line_separator(block.html or ""))).strip()
            if plain:
                return plain
        return SEPARATORS.get(style, "* * *")
    if choice == "Línea":
        return "— — —"
    if choice in ("Según el estilo", "Icono propio", "Espacio en blanco", ""):
        return SEPARATORS.get(style, "* * *")
    return _single_line_separator(choice) or SEPARATORS.get(style, "* * *")


def _separator_toc_icon(sep_html):
    """Icono SVG (o imagen) de un separador ajustado al alto de línea del índice «Contenido», o ''."""
    m = re.search(r"<svg\b.*?</svg>", sep_html or "", re.S)
    if m:
        svg = m.group(0)
        mh = re.search(r'height="([\d.]+)em"', svg)
        mw = re.search(r'width="([\d.]+)em"', svg)
        if mh and mw:
            h, w = float(mh[1]), float(mw[1])
            if h > 0.95:
                scale = 0.95 / h
                w_str = f"{w * scale:.2f}".rstrip("0").rstrip(".")
                svg = svg.replace(mw.group(0), f'width="{w_str}em"', 1).replace(mh.group(0), 'height="0.95em"', 1)
        return svg
    m_img = re.search(r'<img\b[^>]*\bsrc="([^"]+)"[^>]*/>', sep_html or "")
    if m_img:
        alt = "" if m_img[1].endswith(".svg") else "* * *"
        return f'<img class="icono" src="{m_img[1]}" alt="{alt}"/>'
    return ""


def _separator(block, index, style, choice, images, icon="", color="", svg_images=None):
    """XHTML de un separador de escena según la opción elegida (SEPARATOR_CHOICES). Con "Imagen del original" usa
    el adorno dibujado o el texto que traía (una raya <hr> sigue siéndolo); si no trae nada, el del estilo. "Icono del
    original": el adorno dibujado como icono (trace_svg), y los demás como "Imagen del original"; "Icono propio": icon
    (el SVG de la imagen elegida). color (#rrggbb) tiñe los iconos SVG también en motores sin currentColor."""
    if is_rule(block):  # una raya <hr> no es un separador: ninguna opción la cambia
        return "<hr/>"

    def _brk(content):
        size = _separator_font_size(content, style)
        return f'<p class="brk" style="font-size: {size}">{content}</p>' if size else f'<p class="brk">{content}</p>'

    def _icon(svg):
        if svg_images is None:
            return icon_html(svg, color=sep_color)
        standalone = svg.replace('fill="currentColor"', f'fill="{sep_color or "#000000"}"')
        data = standalone.encode("utf-8")
        src = f"img/icono-{image_key(data)}.svg"
        svg_images[src] = data
        inline = icon_html(svg)
        width, height = re.search(r'\bwidth="([\d.]+em)" height="([\d.]+em)"', inline).groups()
        return f'<img src="{src}" alt="" style="width: {width}; height: {height}"/>'

    sep_color = separator_color_value(color)
    choice = separator_choice(choice)
    if choice == "Icono propio":
        if icon:
            return f'<p class="brk">{_icon(icon)}</p>'
        choice = "Según el estilo"
    if choice == "Icono del original":
        if block.image and (svg := trace_svg(block.image)):
            return f'<p class="brk">{_icon(svg)}</p>'
        choice = "Imagen del original"
    if choice == "Imagen del original":
        if block.image:
            ext = image_extension(block.image)
            src = f"img/b{index:05d}.{ext}"
            images[src] = block.image
            return f'<div class="brk-img"><img src="{src}" alt="* * *"/></div>'
        if block.html and (clean := _single_line_separator(block.html)):
            return _brk(clean)
        choice = "Según el estilo"
    if choice == "Línea":
        return '<hr class="brk"/>'
    if choice == "Espacio en blanco":
        return '<div class="brk-gap"></div>'
    symbol = SEPARATORS.get(style, "* * *") if choice == "Según el estilo" else _single_line_separator(html.escape(choice))
    return _brk(symbol or SEPARATORS.get(style, "* * *"))



# Marca de una hoja de estilo completa del editor: sustituye a la de la app (sin ella, lo propio va detrás)
FULL_CSS = "/* LightScriptor: hoja completa */\n"


def file_key(data):
    """Huella de un archivo escrito por la app: un archivo editado a mano se usa solo sobre el mismo de entonces."""
    return hashlib.sha1(data).hexdigest()[:16]


def merge_edits(base, mine, theirs):
    """theirs con lo cambiado de base a mine (texto o lista de líneas): un archivo editado a mano sobre lo que la app
    escribía entonces, llevado a lo que escribe ahora. None si un cambio cae donde theirs ya no es como base."""
    if mine == base:
        return theirs
    if theirs == base:
        return mine
    where = {}  # posición en base -> en theirs, de lo que sigue igual
    for a, b, n in difflib.SequenceMatcher(None, base, theirs, autojunk=False).get_matching_blocks():
        where.update((a + i, b + i) for i in range(n))
    out, done = theirs[:0], 0
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, base, mine, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if i2 > i1:  # lo cambiado de base sigue entero y seguido en theirs
            if any(i not in where for i in range(i1, i2)) or where[i2 - 1] - where[i1] != i2 - 1 - i1:
                return None
            t1, t2 = where[i1], where[i2 - 1] + 1
        else:  # algo nuevo entre base[i1 - 1] y base[i1]: va delante del segundo, o detrás del primero
            right = where.get(i1) if i1 < len(base) else len(theirs)
            left = where.get(i1 - 1) if i1 > 0 else -1
            if right is None and left is None:
                return None
            t1 = t2 = right if right is not None else left + 1
        if t1 < done:
            return None
        out += theirs[done:t1] + mine[j1:j2]
        done = t2
    return out + theirs[done:]


def own_css(css, extra):
    """La hoja de la app css con el CSS propio extra: detrás, o en su lugar si es una hoja completa (FULL_CSS)."""
    return extra[len(FULL_CSS):] if extra.startswith(FULL_CSS) else css + extra


def _accessibility(illustrated, described=False):
    """Metadatos de accesibilidad de EPUB 3 (schema.org): las tiendas los piden desde la Ley Europea de
    Accesibilidad. Sin dcterms:conformsTo: nadie ha verificado el libro contra WCAG. described: alguna ilustración
    lleva descripción del usuario (si no, no se anuncia texto alternativo)."""
    features = ["tableOfContents", "readingOrder", "structuralNavigation"] + (["alternativeText"] if described else [])
    summary = ("Texto que se adapta a la pantalla, con índice, capítulos navegables y un orden de lectura lógico. "
               + ("Las ilustraciones descritas llevan una descripción breve. " if described else "")
               + "Sin destellos, movimiento ni sonido.")
    return ([f'<meta property="schema:accessMode">{mode}</meta>' for mode in ["textual"] + ["visual"] * illustrated]
            + ['<meta property="schema:accessModeSufficient">textual</meta>']
            + [f'<meta property="schema:accessibilityFeature">{f}</meta>' for f in features]
            + ['<meta property="schema:accessibilityHazard">none</meta>',
               f'<meta property="schema:accessibilitySummary">{summary}</meta>'])


def _file_as(author):
    """Autor para ordenar: "Tappei Nagatsuki" -> "Nagatsuki, Tappei" (si ya lleva coma, tal cual)."""
    words = author.split()
    return author if "," in author or len(words) < 2 else f"{words[-1]}, {' '.join(words[:-1])}"


PEOPLE = re.compile(r"\s*(?:&|,|/|;|\s+y\s+)\s*")


def _people(text):
    """«Jorelex & AddLu y Neo» -> ["Jorelex", "AddLu", "Neo"]: el OPF lleva un dc:contributor por persona."""
    return [p for p in PEOPLE.split(text or "") if p.strip()]


def _rich(text):
    """Sinopsis escrita a mano -> párrafos HTML: cada línea uno, **negrita** y *cursiva*. Lo demás, escapado."""
    out = []
    for line in (text or "").splitlines():
        line = html.escape(line.strip(), quote=False)
        if line:
            line = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", line)
            out.append(re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", line))
    return out


def _isbn(text):
    """Cifras de un ISBN-10 o ISBN-13 escrito con guiones o espacios; "" si no lo es."""
    digits = re.sub(r"[\s\-‐–]", "", text or "").upper()
    return digits if re.fullmatch(r"\d{13}|\d{9}[\dX]", digits) else ""


def _links(text):
    """«Texto = https://…» por línea -> [(texto, url o "")]: sin url válida, la línea va como texto."""
    out = []
    for line in (text or "").splitlines():
        label, _, url = line.partition("=")
        label, url = label.strip(), url.strip()
        if not url and re.match(r"https?://\S+$", label):  # solo la dirección
            url = label
        if label or url:
            out.append((label or url, url if re.match(r"https?://\S+$", url) else ""))
    return out


AFTERWORD = re.compile(r"(?:palabras|notas?|ep[ií]logo|comentarios?|mensaje)\s+del?\s+(?:la\s+)?(?:autor|autora)\b"
                       r"|afterword|pos(?:t)?facio", re.I)


def _section_kind(title, is_chapter):
    """(materia, epub:type, role) de una sección por su título: prólogo, epílogo, palabras del autor o capítulo."""
    plain = TAGS.sub("", html.unescape(title)).strip()
    if not is_chapter:
        return "frontmatter", "", ""
    if AFTERWORD.search(plain):
        return "backmatter", "afterword", "doc-afterword"
    if re.match(r"(?:pr[oó]logo|prologue)\b", plain, re.I):
        return "bodymatter", "prologue", "doc-prologue"
    if re.match(r"(?:ep[ií]logo|epilogue)\b", plain, re.I):
        return "bodymatter", "epilogue", "doc-epilogue"
    return "bodymatter", "chapter", "doc-chapter"


def _ruby(name, native, epub2):
    """Nombre con su escritura japonesa encima (furigana) en la página de título; EPUB 2 no tiene <ruby>."""
    name, native = html.escape(name), html.escape(native)
    if not native:
        return name
    if epub2:
        return f"{name} ({native})"
    return f"<ruby>{native}<rp>(</rp><rt>{name}</rt><rp>)</rp></ruby>"


def _title_page(book, image, lang, epub2):
    """Página de título, como en los EPUB hechos a mano: ilustración (image, ruta en el EPUB, o ""), título y
    subtítulo, volumen y tipo, créditos por rol con furigana, enlaces y fechas."""
    esc = html.escape
    parts = [f'<div class="tp-img"><img src="{image}" alt=""/></div>'] if image else []
    sub = f'<br/><span class="tp-sub">{esc(book.subtitle.strip())}</span>' if book.subtitle.strip() else ""
    parts.append(f'<h1 class="tp-title" id="titulo">{esc(book.title)}{sub}</h1>')
    volume = f"Volumen {esc(book.volume)}<br/>" if book.volume else ""
    parts.append(f'<p class="tp-vol">{volume}<small>[{esc(book.book_type.strip() or "Novela ligera")}]</small></p>')
    serie = f"{book.series}, volumen {book.volume}" if book.series and book.volume else book.series
    groups = [[("Autor", _ruby(book.author, book.author_native, epub2)),
               ("Ilustraciones", _ruby(book.illustrator, book.illustrator_native, epub2))],
              [("Título original", esc(book.original_title)), ("Serie", esc(serie))],
              [("Traducción intermedia", esc(book.relay)), ("Traducción", esc(book.translator)),
               ("Corrección", esc(book.proofreader)), ("Edición", esc(book.editor))],
              [("Maquetación EPUB", esc(book.epub_by)), ("Grupo", esc(book.publisher)),
               ("Distribuye", esc(book.distributor))]]
    lines = []
    for group in groups:
        rows = [f"<b>{label}:</b> {value}" for label, value in group if value.strip()]
        lines += [(n == 0, row) for n, row in enumerate(rows)]
    links = [f'<a href="{esc(url)}">{esc(text)}</a>' if url else esc(text) for text, url in _links(book.links)]
    lines += [(n == 0, link) for n, link in enumerate(links)]
    dates = ([f"<b>Última corrección:</b> {esc(book.revised.strip())}"] if book.revised.strip() else []) + [
        f"EPUB creado el {datetime.now():%d/%m/%Y}"]
    lines += [(n == 0, line) for n, line in enumerate(dates)]
    parts.append('<div class="tp-credits">\n' + "\n".join(
        f'<p{" class=\"gap\"" if gap else ""}>{line}</p>' for gap, line in lines) + "\n</div>")
    return _xhtml("Página de título", "\n".join(parts), lang, epub2, ("frontmatter", "titlepage", ""))



NOTE_STYLES = {"1": "{}", "[1]": "[{}]", "❮01❯": "❮{:02d}❯"}  # cómo se ve la llamada de nota
# Apple Books solo usa las fuentes incrustadas si el libro lo pide
APPLE_OPTIONS = """<?xml version="1.0" encoding="utf-8"?>
<display_options>
<platform name="*">
<option name="specified-fonts">true</option>
</platform>
</display_options>
"""


def _fit_style(data, page):
    """Tamaño de una ilustración para la vista previa, que cabe en la página (ancho, alto en pt). MuPDF no entiende
    max-height: una más alta que la página pasaba entera a la siguiente y dejaba la primera en blanco con un borde
    de la imagen abajo (Eminence 7, pág. 23). Solo encoge: una pequeña se ve a su tamaño, como en un lector."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            width, height = im.size
            if width * height > MAX_IMAGE_PIXELS:
                return ""
    except Exception:
        return ""
    scale = min(1, page[0] * 0.78 / width, page[1] * 0.85 / height)  # dentro de los márgenes de MuPDF (~8 %)
    return f' style="width: {width * scale:.0f}px; height: {height * scale:.0f}px"'


def _page_svg(src, data, alt):
    """(SVG que encaja la ilustración en lo que lo contiene sin deformarla, ancho, alto), o None si no se puede medir."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            width, height = im.size
    except Exception:
        return None
    if not width or not height:
        return None
    return (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" version="1.1" '
            f'width="100%" height="100%" viewBox="0 0 {width} {height}" preserveAspectRatio="xMidYMid meet">'
            + (f'<title>{html.escape(alt)}</title>' if alt else "")  # sin descripción: decorativa, sin título
            + f'<image width="{width}" height="{height}" xlink:href="{src}"/></svg>',
            width, height)


def _full_page_block(src, data, alt):
    """La ilustración a página completa dentro del capítulo, para la pestaña EPUB del editor (un solo archivo, con
    desplazamiento): un bloque del ancho y alto de la vista, fuera de los márgenes, como su página en el lector."""
    drawn = _page_svg(src, data, alt)
    if not drawn:
        return f'<div class="img"><img src="{src}" alt="{html.escape(alt)}"/></div>'
    return ('<div class="img pagina-completa" style="width: 100vw; height: 100vh; margin: 0 0 0 calc(50% - 50vw); '
            f'display: flex; align-items: center; justify-content: center">{drawn[0]}</div>')


def _full_page(src, data, alt, title, lang, epub2=False, kind=None, fit=None):
    """Página de una ilustración sola, a pantalla completa como una página del PDF: un SVG del tamaño de la imagen
    que el lector encaja sin márgenes, con el viewport de su página fija (EPUB 3). La vista previa de MuPDF la hace
    una página del tamaño de la imagen (preview.device_image la encaja en la pantalla). Una imagen que no se puede
    medir: la <img> de siempre."""
    drawn = None if epub2 else _page_svg(src, data, alt)
    if not drawn:
        sized = _fit_style(data, fit) if fit else ""
        body = f'<div class="img"><img src="{src}" alt="{html.escape(alt)}"{sized}/></div>'
        return _xhtml(title, body, lang, epub2, kind)
    svg, width, height = drawn
    page = _xhtml(title, svg, lang, epub2, kind).replace("<body", '<body class="pagina"', 1)
    # La página entera de alto, como las portadas de Calibre: un lector que la maqueta como texto (Readest, sin
    # página fija) dejaba el SVG de su alto natural, pegado arriba; así queda centrado en la página. Sin «>»: Readest
    # reescribe el <style> como «&gt;» y descartaba la regla entera (la ilustración ancha quedaba arriba)
    page = page.replace("</head>", '<style type="text/css">html, body, section { height: 100%; margin: 0; '
                                   'padding: 0; } svg { display: block; }</style></head>', 1)
    if epub2:
        return page
    return page.replace('<meta charset="utf-8"/>',
                        f'<meta charset="utf-8"/><meta name="viewport" content="width={width}, height={height}"/>', 1)

def _metadata(book, epub2=False):
    """Metadatos del OPF salvo identificador, título, idioma, fecha de cambio y accesibilidad: personas (una por
    nombre), grupos, sinopsis, géneros, tipo, fecha, identificadores, serie, franquicia y valoración."""
    meta = []  # metadatos: en EPUB 3 los roles y el orden van en <meta refines>; en EPUB 2, como atributos opf:

    def person(tag, ident, value, role, file_as="", native=""):
        value = html.escape(value)
        if epub2:
            extra = f' opf:file-as="{html.escape(file_as)}"' if file_as else ""
            meta.append(f'<dc:{tag} opf:role="{role}"{extra}>{value}</dc:{tag}>')
            return
        meta.append(f'<dc:{tag} id="{ident}">{value}</dc:{tag}>')
        meta.append(f'<meta refines="#{ident}" property="role" scheme="marc:relators">{role}</meta>')
        if file_as:
            meta.append(f'<meta refines="#{ident}" property="file-as">{html.escape(file_as)}</meta>')
        if native:
            meta.append(f'<meta refines="#{ident}" property="alternate-script" xml:lang="ja">{html.escape(native)}</meta>')

    def people(tag, ident, value, role, native="", file_as=False):
        """Una persona por nombre; el nombre japonés va con ella si hay tantos como nombres."""
        names, natives = _people(value), _people(native)
        for n, name in enumerate(names):
            person(tag, ident if n == 0 else f"{ident}{n + 1}", name, role, _file_as(name) if file_as else "",
                   natives[n] if len(natives) == len(names) else "")

    if not epub2:
        meta.append('<meta refines="#title" property="title-type">main</meta>')
        for value, script in ((book.original_title, "ja"), (book.romaji_title, "ja-Latn")):
            if value:
                meta.append(f'<meta refines="#title" property="alternate-script" xml:lang="{script}">'
                            f'{html.escape(value)}</meta>')
    people("creator", "aut", book.author, "aut", book.author_native, file_as=True)
    for ident, value, role, native in (("trl", book.translator, "trl", ""),
                                       ("ill", book.illustrator, "ill", book.illustrator_native),
                                       ("pfr", book.proofreader, "pfr", ""), ("edt", book.editor, "edt", ""),
                                       ("mrk", book.epub_by, "mrk", ""), ("dst", book.distributor, "dst", "")):
        people("contributor", ident, value, role, native)
    meta += [f"<dc:publisher>{html.escape(p)}</dc:publisher>" for p in _people(book.publisher)]
    if book.description:
        rich = _rich(book.description)
        # con formato o varios párrafos va como HTML (Calibre lo muestra así); si no, texto tal cual
        plain = len(rich) == 1 and rich[0] == html.escape(book.description.strip(), quote=False)
        meta.append(f"<dc:description>{html.escape(book.description.strip() if plain else '<br/>'.join(rich))}"
                    "</dc:description>")
    meta += [f"<dc:subject>{html.escape(s.strip())}</dc:subject>" for s in book.subjects.split(",") if s.strip()]
    meta.append(f"<dc:type>{html.escape(book.book_type.strip() or 'Novela ligera')}</dc:type>")
    if book.date:
        meta.append(f"<dc:date>{html.escape(book.date)}</dc:date>")
    isbn = _isbn(book.isbn)
    if isbn:
        if epub2:
            meta.append(f'<dc:identifier opf:scheme="ISBN">{isbn}</dc:identifier>')
        else:  # código ONIX: 15 = ISBN-13, 02 = ISBN-10
            meta.append(f'<dc:identifier id="isbn">urn:isbn:{isbn}</dc:identifier>\n<meta refines="#isbn" '
                        f'property="identifier-type" scheme="onix:codelist5">{"15" if len(isbn) == 13 else "02"}</meta>')
    if book.asin.strip():
        meta.append(f'<dc:identifier id="asin">urn:amazon:{html.escape(book.asin.strip())}</dc:identifier>')
    if re.match(r"https?://\S+$", book.source_url.strip()):
        meta.append(f'<dc:identifier id="fuente">{html.escape(book.source_url.strip())}</dc:identifier>')
    if book.original_title and not epub2:
        meta.append(f'<meta property="dcterms:alternative">{html.escape(book.original_title)}</meta>')
    if book.series:  # serie en EPUB 3 (belongs-to-collection) y en el formato de Calibre
        name, number = html.escape(book.series), html.escape(book.volume)
        if not epub2:
            meta.append(f'<meta property="belongs-to-collection" id="serie">{name}</meta>\n'
                        '<meta refines="#serie" property="collection-type">series</meta>\n'
                        f'<meta refines="#serie" property="dcterms:identifier">urn:uuid:'
                        f'{uuid.uuid5(uuid.NAMESPACE_URL, "serie|" + book.series)}</meta>')
            if number:
                meta.append(f'<meta refines="#serie" property="group-position">{number}</meta>')
        meta.append(f'<meta name="calibre:series" content="{name}"/>')
        if number:
            meta.append(f'<meta name="calibre:series_index" content="{number}"/>')
    if book.franchise.strip() and not epub2:  # la franquicia contiene la serie (o el libro, si no hay serie)
        refines = ' refines="#serie"' if book.series else ""
        meta.append(f'<meta property="belongs-to-collection" id="coleccion"{refines}>{html.escape(book.franchise.strip())}'
                    f'</meta>\n<meta refines="#coleccion" property="dcterms:identifier">urn:uuid:'
                    f'{uuid.uuid5(uuid.NAMESPACE_URL, "coleccion|" + book.franchise.strip())}</meta>')
    try:  # estrellas de 0 a 5 (admite medias); Calibre cuenta de 0 a 10
        stars = float((book.rating or "").strip().replace(",", "."))
    except ValueError:
        stars = 0
    if 0 < stars <= 5:
        meta.append(f'<meta name="calibre:rating" content="{round(stars * 2)}"/>')
    return meta


