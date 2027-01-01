"""Del libro al documento de maquetación: capítulos con su HTML, sus notas y sus ilustraciones a página completa.

El HTML lo escribe write_epub en un EPUB de paso: el PDF sale con las mismas opciones, estilos, tablas y fuentes que
el EPUB, y también un EPUB de entrada con sus cambios. Aquí se separa en piezas que el paginado coloca."""

import base64
import html as html_lib
import io
import re
import unicodedata
import zipfile
import posixpath
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree

import pymupdf

from lnc.motor.convert.epub_output import write_epub
from lnc.motor.convert.epub_paths import resolve
from lnc.motor.convert.fonts import (
    JAPANESE_FONT, READER_FONTS, _sfnt_family_name, embedded_system_fonts, find_system_font, font_data, restricted_font_options,
    screen_epub_fonts,
)
from lnc.motor.convert.images import is_strip
from lnc.motor.convert.named_styles import clean_named_styles
from lnc.motor.convert.storage import decode_xml
from lnc.motor.design.compile_css import degrade
from lnc.motor.design.cssrules import luminance
from lnc.motor.design.reference import ALONE, MARKS, ROLES, THICK, contents_look, on_paper
from lnc.motor.design.template import clean_template

from . import japanese
from .footnotes import NOTE_CSS, extract_notes
from .glyphs import adapted
from .layout import OWN_ID, lay_out, mark
from .tight import drop_cap, tighten

ILLUSTRATION_SHARE = 0.25  # una imagen que ocupa más de esto de la página es una ilustración, no un adorno
KEPT = {"body", "table", "thead", "tbody", "tfoot", "tr", "td", "th"}  # no se van con la ilustración que envuelven

# Solo del PDF, detrás del CSS del libro. MuPDF no centra con márgenes auto, y los márgenes son de PageGeometry
PDF_CSS = """@page { margin: 0; }
body { margin: 0; padding: 0; }
div.img, div.tp-img { page-break-before: auto; page-break-after: auto; }
div.aparte { margin: 0; page-break-after: always; }
hr.brk { width: auto; margin: 1.2em 33%; }
a.nref, div.lnc-nota a, .nota a, ol.toc a, ol.notes a { color: inherit; text-decoration: none; }
ol.toc { padding-right: 2.5em; }
"""  # el relleno de ol.toc: el hueco del número de página
# Sin versalitas de verdad en la fuente, mayúsculas algo menores: se ven casi igual
BLANK = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGBgAAAABQABeqhXUAAAAABJRU5ErkJggg==")  # un punto transparente
_SELECTORS = {"p": "p", "h1": "h1", "name": "h1 .name, h1 .name.long", "h2": "h2"}
CAPS_CSS = "{ font-variant: normal; text-transform: uppercase; }"
SERIF = "Charis SIL"  # la letra con remates de MuPDF, que sí las tiene

_BODY = re.compile(r"<body\b([^>]*)>(.*)</body>", re.S | re.I)
_LANG = re.compile(r"""<html\b[^>]*?\blang\s*=\s*["']([^"']+)["']""", re.I)
_HTML_CLASS = re.compile(r"""<html\b[^>]*?\bclass\s*=\s*["']([^"']+)["']""", re.I)
_CSS_LINK = re.compile(r"<link\b[^>]*>", re.I)
_MIDDLE = re.compile(r"(\bimg\b[^{}]*\{[^}]*?vertical-align\s*:\s*)middle\b", re.I)  # MuPDF no le hace sitio: pisa la línea siguiente
_IMPORT = re.compile(r"""@import\s+(?:url\(\s*)?["']?([^"')\s;]+)["']?[^;]*;""", re.I)
_STYLE = re.compile(r"<style\b[^>]*>(.*?)</style>", re.S | re.I)
_URL = re.compile(r"""url\(\s*["']?([^"')]+)["']?\s*\)""", re.I)
_SVG_IMAGE = re.compile(r"""<svg\b(?:(?!</svg>).)*?<(?:\w+:)?image\b[^>]*?\bhref\s*=\s*["']([^"']+)["'](?:(?!</svg>).)*</svg>""",
                        re.S | re.I)
_IMG_SRC = re.compile(r"""(<img\b[^>]*?\bsrc\s*=\s*)["']([^"']*)["']""", re.I)
_LOOSE_MARK = re.compile(r"(<span\b[^>]*\bpagebreak\b[^>]*></span>)\s*(<h[1-6]\b[^>]*>)", re.I)
_ID_ATTR = re.compile(r"""(\s)id\s*=\s*["']([^"']+)["']""")
_DATA_LNC_ATTR = re.compile(r"""\bdata-lnc\s*=\s*["'](\d+)["']""")
_HREF_ATTR = re.compile(r"""\bhref\s*=\s*["']([^"']+)["']""")


@dataclass
class Flow:
    """HTML que corre de página en página."""
    html: str
    css: str
    kinds: dict
    readings: dict
    block_ids: dict = field(default_factory=dict)


@dataclass
class Picture:
    """Ilustración en su propia página: los bytes tal como están en el libro, el id de lo que la sigue en el texto ("" si
    nada) y las anclas del libro que se fueron con ella."""
    data: bytes
    before: str = ""
    anchors: tuple = ()
    block_index: int | None = None
    opening: bool = False

    def position(self, segments):
        if self.opening:
            return -1, 0
        return next(((n, s.anchors[self.before]) for n, s in enumerate(segments) if self.before in s.anchors),
                    (len(segments), 0))


@dataclass
class Section:
    """Un archivo del libro. kind: cover, front (preliminares), contents, chapter o back (notas del final)."""
    file: str
    kind: str
    title: str = ""
    starts: bool = False  # abre capítulo (no es la continuación de otro archivo)
    flow: Flow = None
    pictures: list = field(default_factory=list)
    first_block: int | None = None


@dataclass
class TypesetDocument:
    sections: list
    toc: list        # [(nivel, título, archivo, ancla)]
    notes: dict      # (archivo, id) -> Flow, con las notas al pie de página
    archive: object  # pymupdf.Archive con las imágenes y fuentes del libro
    details: dict    # title, author, series, subjects
    missing: list    # familias de los estilos con nombre que no están en el equipo
    locked: dict     # archivo -> familia de las fuentes que prohíben incrustarse
    fonts: list = field(default_factory=list)  # [EmbeddedFont] del equipo que lleva el libro
    source: io.BytesIO = None  # el EPUB de paso: el archivo lee de él
    absent: dict = field(default_factory=dict)  # {hoja de estilos que no está en el libro: archivo que la pide}
    note_owners: dict = field(default_factory=dict)  # (archivo, id_nota) -> bloque de instantánea que la llama


def _contents_of(z, items, ncx_id):
    """[(nivel, título, archivo, ancla)] del índice: toc.ncx (el que escribe la app) o, si no hay, el nav."""
    if ncx_id in items:
        ncx, out = items[ncx_id][0], []

        def walk(node, level):
            for point in node:
                if not point.tag.endswith("navPoint"):
                    continue
                label = next((t.text for t in point.iter() if t.tag.endswith("text")), "") or ""
                src = next((c.get("src") for c in point if c.tag.endswith("content")), "") or ""
                target = resolve(ncx, src)
                if target and label.strip():
                    out.append((level, " ".join(label.split()), *target))
                walk(point, level + 1)
        try:
            root = ElementTree.fromstring(decode_xml(z.read(ncx)))
            walk(next(n for n in root.iter() if n.tag.endswith("navMap")), 1)
        except (KeyError, StopIteration, ElementTree.ParseError):
            out = []  # índice roto: sin marcadores, pero con PDF
        if out:
            return out
    from lnc.motor.faithful.reader import toc_labels
    labels = toc_labels(z, items, "")
    # un índice que lleva a un punto del archivo nombra también el archivo: es la misma entrada
    return [(2 if "#" in key else 1, title, *key.partition("#")[::2]) for key, title in labels.items()
            if "#" not in key or labels.get(key.partition("#")[0]) != title]


def _style_sheet(z, file, head, cache, absent):
    """El CSS que usa un XHTML, con las rutas de sus url() desde la raíz del EPUB: Story solo lee esas. absent: {hoja que
    falta: archivo que la pide}, donde se apunta."""
    def rooted(css, base):
        return _URL.sub(lambda m: m[0] if m[1].startswith("data:") else f'url("{resolve(base, m[1])[0]}")'
                        if resolve(base, m[1]) else m[0], css)
    def sheet(path, seen=()):
        """Una hoja con las que importa en su sitio: la principal de un EPUB japonés solo importa las demás."""
        css = re.sub(r"/\*.*?\*/", "", decode_xml(z.read(path)), flags=re.S)

        def imported(m):
            target = resolve(path, m[1])
            try:
                return sheet(target[0], (*seen, path)) if target and target[0] not in (*seen, path) else ""
            except KeyError:
                return ""
        return "".join(map(imported, _IMPORT.finditer(css))) + rooted(_MIDDLE.sub(r"\1baseline", _IMPORT.sub("", css)), path)
    out = []
    for link in _CSS_LINK.findall(head):
        href = re.search(r"""\bhref\s*=\s*["']([^"']+)["']""", link)
        rel = re.search(r"""\brel\s*=\s*["'][^"']*\bstylesheet\b""", link, re.I)  # no «preload» de stylesheet.css
        target = resolve(file, html_lib.unescape(href[1])) if href and rel else None
        if target:
            if target[0] not in cache:
                try:
                    cache[target[0]] = sheet(target[0])
                except KeyError:
                    cache[target[0]] = ""
                    absent[target[0]] = file
            out.append(cache[target[0]])
    return "\n".join(out + [rooted(css, file) for css in _STYLE.findall(head)])


def _has_small_caps(data):
    from fontTools.ttLib import TTFont, TTLibError
    try:
        with TTFont(io.BytesIO(data), lazy=True) as font:
            table = font["GSUB"].table if "GSUB" in font else None
            return bool(table and table.FeatureList
                        and any(r.FeatureTag == "smcp" for r in table.FeatureList.FeatureRecord))
    except (TTLibError, AssertionError, KeyError, ValueError):
        return False


def _locked(data):
    """Familia de una fuente que prohíbe incrustarse, o "". MuPDF no la escribe en un PDF, y con ella se perdían, sin aviso,
    su texto y el que lo sigue en la página."""
    try:
        font = pymupdf.Font(fontbuffer=data)
    except Exception:  # la que MuPDF no lee tampoco la usa
        return ""
    return (_sfnt_family_name(data) or font.name) if font.flags["never-embed"] else ""


def _reader_faces(generic, archive, name="", **change):
    """MuPDF resuelve serif y sans-serif como Charis y Nimbus. Usa la misma familia que el editor si se permite. name: otro
    nombre para la misma letra con un cambio (glyphs.adapted)."""
    name = name or generic
    for family in (READER_FONTS[generic][:-1] if generic in READER_FONTS else (generic,)):
        faces = find_system_font(family)
        if not faces:
            continue
        rules, upright = [], [f for f in faces if f[1] != "italic"]
        if change.get("slant") and upright:  # se tuerce la recta, que es lo que hizo el modelo, y responde como cursiva
            faces = [(weight, "italic", path, face) for weight, _, path, face in upright]
        for n, (weight, slant, path, face) in enumerate(faces):
            src = f"lnc-reader/{name.replace(' ', '_')}-{n}.ttf"
            try:
                _, denied, whole = screen_epub_fonts({src: (path, face)}, "")
                if denied or whole:  # El PDF se guarda con las fuentes reducidas.
                    continue
                data = font_data(path, face)
            except OSError:
                continue
            if _locked(data):
                continue
            archive.add(adapted(data, **change), src)
            rules.append(f'@font-face {{ font-family: "{name}"; font-weight: {weight or 400}; '
                         f'font-style: {slant or "normal"}; src: url("{src}"); }}\n')
        if rules:
            return "".join(rules)
    return ""


def _with_initial(body, css, drop=lambda letter, rest: ""):
    """Story ignora ::first-letter. Aplica la regla de la plantilla a la inicial sin tocar el EPUB. drop: escribe un párrafo cuya
    inicial baja varias líneas."""
    rule = re.search(r"(?:^|})\s*h1\s*\+\s*p::first-letter[^{}]*\{([^{}]+)\}", css, re.I)
    if not rule:
        return body
    style = html_lib.escape(rule[1], quote=True)

    def wrap(match):
        prefix, text, tail = match.groups()
        # «Ella» y —¿Quién? llevan la apertura junto a la letra. Conserva las entidades del XHTML.
        end = 0
        found = False
        for token in re.finditer(r"&#?\w+;|.", text):
            char = (html_lib.unescape(token[0]) or token[0])[0]
            category = unicodedata.category(char)
            if found and not category.startswith("M"):
                break
            if not char.isspace() and not category.startswith("P"):
                found = True
            end = token.end()
        if not found:
            return match[0]
        if fallen := drop(text[:end], text[end:] + tail):
            return re.sub(r"<p\b(?![^>]*style=)", '<p style="text-indent:0"', prefix) + fallen
        return f'{prefix}<span style="{style}">{text[:end]}</span>{text[end:]}{tail}'

    # Puede haber anclas de página y formato en línea antes de la letra.
    return re.sub(r"(</h1>\s*(?:<div class=\"adorno\">.*?</div>\s*)?<p\b[^>]*>(?:\s*<(?:span|a|em|strong|i|b)\b[^>]*>|\s*</(?:span|a)>)*\s*)"
                  r"([^<]+)(.*?)(?=</p>)", wrap, body, flags=re.I | re.S)


def _uppercase(body, ref):
    """Story tampoco pone mayúsculas: los títulos de un modelo que los lleva así se escriben ya en ellas."""
    def upper(html, role):
        if not ref.get(role, {}).get("caps"):
            return html
        return re.sub(r"<[^>]*>|&#?\w+;|[^<&]+", lambda m: m[0] if m[0][0] in "<&" else m[0].upper(), html)

    def title(m):
        number, name, rest = m[0].partition('<span class="name')
        return upper(number, "h1") + name + upper(rest, "name")
    body = re.sub(r"<h1\b.*?</h1>", title, body, flags=re.S)
    return re.sub(r"<h2\b.*?</h2>", lambda m: upper(m[0], "h2"), body, flags=re.S)


def _caps_css(css, z, styles):
    """Dónde no puede haber versalitas de verdad: donde la letra no las trae MuPDF pondría minúsculas normales."""
    def real(selector):
        families = re.findall(rf"(?:^|[}}\n])\s*{selector}\s*\{{[^}}]*?font-family:\s*([^;}}]+)", css)
        family = families[-1].split(",")[0].strip(" \"'") if families else "serif"
        if family == "serif":
            return True
        for block in re.findall(r"@font-face\s*\{([^}]*)\}", css):
            if re.search(rf"""font-family:\s*["']?{re.escape(family)}["']?\s*;""", block) and (src := _URL.search(block)):
                try:
                    return _has_small_caps(z.read(src[1]))
                except KeyError:
                    return False
        return False
    # Con otra letra dentro del texto; y la negrita y la cursiva, que ni en Charis las traen
    plain = [f"{place} small.sc" for place in ("div.marco", "span", "b", "strong", "i", "em", "h1", "h2", "h3")]
    plain += [f".{style['id']} small.sc" for style in styles if "font_family" in style["props"]]
    if not real("body"):
        plain.append("small.sc")
    # Un estilo con nombre en versalitas, con otra letra o en negrita o cursiva
    plain += [f".{style['id']}" for style in styles if style["props"].get("small_caps")
              and ({"font_family", "bold", "italic"} & style["props"].keys() or not real("body"))]
    title = real("h1, h1 span, h2") if 'font-family: "Titulos"' in css else real("body")
    if not title:
        plain += ["h1 .num", "h1.toc"] if re.search(r"h1 \.num\s*\{[^}]*small-caps", css) else []
    return f"{', '.join(plain)} {CAPS_CSS}\n" + (f"{', '.join(p for p in plain if 'small.sc' in p)} {{ font-size: 0.8em; }}\n")


def _lift(text, images):
    """El XHTML sin sus ilustraciones, y [(imagen, su sitio en el texto que queda, anclas del libro que se van con ella,
    bloque_id o None)]. images: [(imagen, sus ancestros)]. Lo que solo la envuelve se va también, con sus márgenes."""
    lifted, out, pieces, done = {image for image, _ in images}, [], [], 0
    for image, parents in images:
        hull = next((p for p in parents if p.tag not in KEPT and not p.has_text() and set(p.images()) <= lifted
                     and "<hr" not in text[p.start:p.end]), image)
        if hull.start >= done:
            pieces.append(text[done:hull.start])
            done = hull.end
        chunk = text[hull.start:hull.end]
        ids = _ID_ATTR.findall(chunk)
        blk = _DATA_LNC_ATTR.search(chunk)
        blk_idx = int(blk[1]) if blk else None
        out.append((image, sum(map(len, pieces)), tuple(ident for _, ident in ids if not ident.startswith(OWN_ID)), blk_idx))
    return "".join(pieces) + text[done:], out


def _collect_note_owners(file, body, note_owners):
    """Registra qué bloque sellado (data-lnc="k") llama a cada nota (#id o archivo#id)."""
    # Cada bloque de primer nivel lleva data-lnc="k"; localizamos sus enlaces internos hacia notas
    starts = [(m.start(), int(m[1])) for m in _DATA_LNC_ATTR.finditer(body)]
    if not starts:
        return
    for i, (pos, blk_id) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(body)
        chunk = body[pos:end]
        for hm in _HREF_ATTR.finditer(chunk):
            href = hm[1]
            if "#" not in href:
                continue
            target = resolve(file, html_lib.unescape(href))
            if target and target[1]:
                note_owners.setdefault(target, blk_id)


def _images(root):
    """[(nodo de <img>, [ancestros])] en orden de lectura."""
    out = []

    def walk(node, parents):
        for child in node.children:
            if child.tag == "img":
                out.append((child, parents))
            else:
                walk(child, [*parents, child])
    walk(root, [])
    return out


def compose(book, chapters, options, folder, progress=lambda share: None):
    """TypesetDocument del libro. folder: carpeta temporal del EPUB de paso. progress(0..1)."""
    epub = Path(folder) / "libro.epub"
    book = options.styled(book)
    epub_options = options.epub_options()
    restricted = (restricted_font_options(options.font, options.heading_font)
                  if book.origin and Path(book.origin).is_file() else {})
    epub_options.update(dict.fromkeys(restricted, ""))
    firsts = write_epub(book, chapters, epub, **epub_options, pdf_layout=True,
                        progress=lambda done, total: progress(0.8 * done / total))
    # En memoria: recién escrito, Windows (el antivirus) a veces no deja abrirlo dos veces
    source = io.BytesIO(epub.read_bytes())
    styles = clean_named_styles(book.named_styles)
    with zipfile.ZipFile(source) as z:
        document = _split(z, book, dict(chapters), firsts, options, styles, progress)
        document.fonts = [font for font in embedded_system_fonts(z) if not document.locked.keys() & set(font.files)]
    document.source = source
    document.locked.update(restricted)
    document.locked.update(getattr(firsts, "restricted_fonts", {}))
    document.missing = sorted({s["props"]["font_family"] for s in styles if "font_family" in s["props"]
                               and not find_system_font(s["props"]["font_family"])}, key=str.casefold)
    return document


def _split(z, book, chapters, firsts, options, styles, progress):
    from lnc.motor.faithful.markup import parse  # dentro: faithful importa convert, que nos importa
    from lnc.motor.faithful.reader import package

    _, _, items, order, ncx_id = package(z)
    toc = _contents_of(z, items, ncx_id)
    titles = {}
    for _, title, file, anchor in toc:
        if not anchor:
            titles.setdefault(file, title)
    archive, locked = pymupdf.Archive(), {}
    for name in z.namelist():
        if found := re.search(r"\.(?:jpe?g|png|gif|svg|webp|bmp|(ttf|otf|woff2?))$", name, re.I):
            data = z.read(name)
            if found[1] and (family := _locked(data)):
                locked[name] = family
            else:
                archive.add(data, name)
    geometry = options.geometry
    box = geometry.box(1)
    own_css = PDF_CSS + NOTE_CSS + f"img {{ max-height: {0.9 * box.height:.0f}pt; }}\n"
    if geometry.line_height:
        own_css += f"body {{ line-height: {geometry.line_height}; }}\n"
    sheets, absent, pages, notes = {}, {}, [], {}
    ref = clean_template(options.template).get("reference", {})
    if ref.get("p", {}).get("paper_width") and not options.hyphenate:
        own_css += "p { -webkit-hyphens: none; hyphens: none; }\n"
    families = {ref[k]["family"] for k in (*ROLES, *MARKS, "toc") if "family" in ref.get(k, {})}
    for role, selector in _SELECTORS.items():
        row = ref.get(role, {})
        thick = row.get("thick") and find_system_font(row.get("family", ""))
        if thick or role == "name" and row and ref.get("h1", {}).get("thick"):  # el nombre hereda el trazo del número
            own_css += (f"{selector} {{ -webkit-text-stroke-width: {THICK if thick else 0}em; "
                        f"-webkit-text-stroke-color: {on_paper(row).get('color', '#000000')}; }}\n")
    main, cap, head = ref.get("p", {}), ref.get("cap", {}), ref.get("h1", {})
    if head.get("space_before", 0) > ALONE and geometry.height == main.get("paper_height"):
        own_css += f"h1 {{ margin-top: {head['space_before']}pt; }}\n"
    for role, selector in _SELECTORS.items():
        # sobre un fondo oscuro, la letra clara del modelo sí se lee; y en papel el negro es negro, no el color del título que lo envuelve
        color = ref.get(role, {}).get("color")
        if color and (luminance(color) < .8 or "page" in ref or role in ("h1", "name") and "opening_page" in ref):
            own_css += f"{selector} {{ color: {color}; }}\n"
    if book.origin and main.get("indent"):  # el CSS de un EPUB japonés la quita con «div > p», que gana a la regla del modelo
        own_css += f"body p {{ text-indent: {main['indent'] / main.get('size', geometry.fontsize):.4g}em; }}\n"
    if "toc" in ref:
        own_css += f"ol.toc > li {{ {contents_look(ref)} font-size: {ref['toc'].get('size', geometry.fontsize)}pt; margin: 0; padding: 0; }}\n"
    archive.add(BLANK, "lnc-reader/blank.png")
    archive.add(JAPANESE_FONT.read_bytes(), japanese.FONT)
    signs = defaultdict(set)  # archivo del EPUB -> signos de sus separadores de escena
    for b in book.blocks if main else ():
        if b.kind == "break" and b.src and (sign := html_lib.unescape(re.sub(r"<[^>]*>", "", b.html)).strip()):
            signs[b.src[0]].add(sign)
    kern = main.get("kern", True)  # las parejas de letras (AV, To): Word no las junta, y MuPDF siempre si la letra trae sus tablas
    imported_faces = "".join(_reader_faces(name, archive, kern=kern) for name in sorted(families))
    for role, selector in _SELECTORS.items():
        row = ref.get(role, {})
        if (row.get("tracking") or row.get("slant")) and "family" in row:
            alias = f"{row['family']} {role}"
            faces = _reader_faces(row["family"], archive, alias, kern=kern, tracking=row.get("tracking", 0), slant=row.get("slant", 0))
            imported_faces += faces
            own_css += f'{selector} {{ font-family: "{alias}"; }}\n' if faces else ""
    bodies, called = {}, set()

    @lru_cache(maxsize=None)
    def reader_faces(generic):
        return _reader_faces(generic, archive)

    @lru_cache(maxsize=None)
    def full_css(css):
        # MuPDF no lee rgba(): las tablas salían sin el fondo de su cabecera ni de sus filas alternas
        defaults = "".join(reader_faces(generic) for generic in READER_FONTS
                           if not (generic == "serif" and "CharisSIL" in families) and re.search(rf"font-family\s*:\s*{generic}(?=[\s,;}}])", css, re.I))
        return degrade(defaults + imported_faces + japanese.CSS + css + "\n" + _caps_css(css, z, styles) + own_css, "preview")

    # Primero las notas de todos los archivos: en un EPUB de entrada pueden ir en otro que sus llamadas
    for ident in order:
        file, media, props = items[ident]
        try:
            text = decode_xml(z.read(file))
        except KeyError:
            continue
        found = _BODY.search(text)
        if "html" not in media or not found:
            continue
        css = full_css(_style_sheet(z, file, text[:found.start()], sheets, absent))
        lang = (_LANG.search(text) or ("", book.language or "es"))[1]
        # las clases de <html>, que usan las reglas de un EPUB japonés; el PDF va en horizontal
        classes = f' class="{m[1].replace("vrtl", "hltr")}"' if (m := _HTML_CLASS.search(text)) else ""
        root = f'<html lang="{lang}"{classes}>'
        body = _LOOSE_MARK.sub(r"\2\1", found[2])  # suelta entre dos títulos, MuPDF sumaría sus márgenes
        body = _SVG_IMAGE.sub(lambda m: f'<img src="{m[1]}" alt=""/>', body)
        body = _IMG_SRC.sub(lambda m: f'{m[1]}"{html_lib.escape((resolve(file, html_lib.unescape(m[2])) or ("",))[0])}"', body)
        body = japanese.dress(japanese.center_breaks(body, signs[file]), japanese.in_mincho(css), bool(main.get("indent")))
        opening = f"<body{found[1]}>"
        # El índice que escribe la app (contenido.xhtml, en un EPUB de entrada) o su nav, si se lee como una página más
        index = posixpath.basename(file) in ("contents.xhtml", "contenido.xhtml") or "nav" in props.split()
        if options.footnote_mode == "page":
            whole = f"<body>{body}</body>"
            extracted, links = extract_notes(whole, parse(whole))
            if extracted:
                bodies[file] = extracted
            if not index:
                called.update(resolve(file, href) for href in links)
        pages.append((file, css, root, opening, body, index))

    document = TypesetDocument([], toc, notes, archive,
                               {"title": book.title, "author": book.author, "series": book.series,
                                "subjects": book.subjects}, [], locked, absent=absent)
    chapter = ""  # el que corre: un archivo sin entrada en el índice es la continuación del anterior
    for n, (file, css, root, opening, body, index) in enumerate(pages):
        progress(0.8 + 0.2 * n / len(pages))
        name = posixpath.basename(file)
        title = titles.get(file, "")
        if firsts is None:  # EPUB de entrada: capítulo es lo que nombra su índice
            is_chapter = bool(title) and n > 0
        else:
            is_chapter = firsts.get(name) in chapters
        section = Section(file, "chapter" if is_chapter or chapter else "front", title if is_chapter else chapter,
                          is_chapter)
        if firsts is not None:
            section.first_block = firsts.get(name)
        if index:
            section.kind, section.title, section.starts = "contents", "", False
        elif firsts is not None and name == "notas.xhtml":
            section.kind, section.title = "back", "Notas"
        elif is_chapter:
            chapter = title
        document.sections.append(section)
        if file in bodies:
            _collect_note_owners(file, body, document.note_owners)
            whole = f"<body>{body}</body>"
            for key, (start, end, note) in sorted(bodies[file].items(), key=lambda item: item[1][0], reverse=True):
                if (file, key) in called:
                    whole = whole[:start] + whole[end:]
                    marked, kinds, readings = mark(note)
                    notes[file, key] = Flow(f"{root}{opening}{marked}</body></html>", css, kinds, readings)
            body = whole[len("<body>"):-len("</body>")]
        else:
            _collect_note_owners(file, body, document.note_owners)
        fall = (lambda letter, rest: drop_cap(letter, rest, cap, main, geometry.fontsize, box.width)) if (
            cap.get("lines", 1) > 1 and "family" in main and not options.hyphenate) else (lambda letter, rest: "")
        body = _uppercase(_with_initial(body, css, fall), ref)
        if head.get("alone"):  # el título llena su página y el texto empieza en la siguiente; «adorno»: con la sangría de detrás de un título
            body = re.sub(r"</h1>\s*(?:<div class=\"adorno\">.*?</div>)?(?=\s*<)", r'\g<0><div class="adorno aparte"></div>', body, count=1, flags=re.S)
        if main.get("shrink") and "family" in main and not options.hyphenate:
            body = tighten(body, main["family"], geometry.fontsize, box.width, main.get("indent", 0), main["shrink"],
                           main.get("tracking", 0), main.get("first_indent"))
        block_ids = {}
        marked, kinds, readings = mark(body, block_ids=block_ids)
        wrap = lambda part: f"{root}{opening}{part}</body></html>"
        whole = f"<body>{marked}</body>"
        images = _images(parse(whole)) if "<img" in marked else []
        if images:
            sizes, placed = {}, set()
            for segment in lay_out(wrap(marked), css, archive, box.width, geometry.fontsize, box.height, kinds):
                sizes.update(segment.sizes)
                placed.update(segment.anchors)
            alone = n == 0 and not re.sub(r"<[^>]*>|\s|&#?\w+;", "", marked)  # la portada: siempre a página completa
            limit = 0 if alone else ILLUSTRATION_SHARE * geometry.width * geometry.height

            def large(node):
                width, height = sizes.get(_ID_ATTR.search(node.attrs)[2], (0, 0))
                # un rótulo alto y estrecho no cabe en la caja del texto: también va en su hoja
                return width * height > limit or height > box.height / 2 and is_strip((width / .75, height / .75), geometry.width)
            images = [(node, parents) for node, parents in images if large(node)]
            if alone:
                section.kind = "cover"
            text, lifted = _lift(whole, images)
            opening_art = section.starts
            for image, place, anchors, blk_idx in lifted:
                src = html_lib.unescape(_IMG_SRC.search(whole, image.start)[2])
                following = (m[2] for m in _ID_ATTR.finditer(text, place) if m[2] in placed)
                before = next((ident for ident in following if kinds.get(ident, "img") != "img"), "")
                # Una portadilla tras el h1 precede a la prosa, incluso si su ancla cae dentro de la primera línea.
                if opening_art:
                    prefix = re.sub(r"<h1\b[^>]*>.*?</h1>", "", text[:place], flags=re.I | re.S)
                    opening_art = not html_lib.unescape(re.sub(r"<[^>]*>", "", prefix)).strip()
                section.pictures.append(Picture(z.read(src), before, anchors, blk_idx, opening_art))
            whole = text
        section.flow = Flow(wrap(whole[6:-7]), css, kinds, readings, block_ids)
    return document
