"""Lectura del EPUB, su manifiesto, sus metadatos y sus estilos."""
import functools
import logging
import html
import posixpath
import re
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
import zlib

from lnc.motor import artwork, convert
from lnc.util import registro

from .markup import (
    EMPTY_MARK, HEADINGS, TEXT_LEAVES, TRAILING_MARKS, _attr, _descendants, _fragment, _normal, _plain, _resolve, _start_tag,
    leaves, parse, table_html,
)

MAX_ZIP_ENTRY_BYTES = convert.MAX_ZIP_ENTRY_BYTES
MAX_ZIP_TOTAL_BYTES = convert.MAX_ZIP_TOTAL_BYTES
MAX_IMAGE_PIXELS = convert.MAX_IMAGE_PIXELS
decode_xml = convert.decode_xml
xml_to_utf8 = convert.xml_to_utf8

OPF_NS = "{http://www.idpf.org/2007/opf}"
DC = "{http://purl.org/dc/elements/1.1/}"


def package(z):
    """(ruta del OPF, árbol del OPF, {id: (ruta, media-type, properties)}, [ids del spine], id del toc NCX)."""
    container = ET.fromstring(decode_xml(z.read("META-INF/container.xml")))
    path = next(e.get("full-path") for e in container.iter() if e.tag.endswith("rootfile"))
    opf = ET.fromstring(decode_xml(z.read(path)))
    # Acepta prefijos opcionales en el tag (<opf:item> o <item>)
    items = {i.get("id"): (_resolve(path, i.get("href", "")), i.get("media-type", ""), i.get("properties", ""))
             for i in opf.iter() if i.tag.split("}")[-1] == "item" and i.get("id")}
    spine = next((e for e in opf.iter() if e.tag.split("}")[-1] == "spine"), None)
    order = [r.get("idref") for r in spine.iter() if r.tag.split("}")[-1] == "itemref" and r.get("idref") in items] if spine is not None else []
    order = list(dict.fromkeys(order))  # un archivo repetido en el spine se leía dos veces y el libro no se podía guardar
    return path, opf, items, order, (spine.get("toc", "") if spine is not None else "")


FILE_GROUPS = (("Texto", (".xhtml", ".html", ".htm")), ("Estilos", (".css",)),
               ("Imágenes", (".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".bmp")),
               ("Tipos de letra", (".ttf", ".otf", ".woff", ".woff2")))


def file_groups(z):
    """Archivos del EPUB en los grupos del explorador de Calibre: [(grupo, [rutas])], sin los vacíos. El texto en
    orden de lectura (spine) y lo demás por nombre; «mimetype» no es del libro, es la marca del zip."""
    try:
        _, _, items, order, _ = package(z)
        rank = {items[i][0]: n for n, i in enumerate(order)}
    except Exception:  # sin OPF legible: todo por nombre
        rank = {}
    groups = {name: [] for name, _ in FILE_GROUPS} | {"Miscelánea": []}
    names = (n for n in z.namelist() if not n.endswith("/") and n != "mimetype")
    for name in sorted(names, key=lambda n: (rank.get(n, len(rank)), n)):
        groups[next((g for g, ends in FILE_GROUPS if name.lower().endswith(ends)), "Miscelánea")].append(name)
    return [(group, files) for group, files in groups.items() if files]


def toc_labels(z, items, ncx_id):
    """{archivo: nombre en el índice}: del nav de EPUB 3 o, si no hay, del toc.ncx. El primero de cada archivo.
    También {archivo#ancla: nombre}: un separador con id al que lleva el índice es un subtítulo (los marcados así en
    la app vuelven a serlo al abrir su EPUB). Un nav o toc.ncx roto o ausente no impide abrir el libro (se ignora la
    tabla)."""
    labels = {}
    nav = next((p for p, kind, props in items.values() if "nav" in props.split()), None)
    if nav:
        try:
            text = decode_xml(z.read(nav))
            toc = re.search(r"<nav\b[^>]*epub:type=\"[^\"]*\btoc\b[^\"]*\"[^>]*>(.*?)</nav>", text, re.S)
            for href, label in re.findall(r"<a\b[^>]*href=\"([^\"]*)\"[^>]*>(.*?)</a>", toc.group(1) if toc else "", re.S):
                href = html.unescape(href)
                labels.setdefault(_resolve(nav, href), _plain(label))
                if anchor := _fragment(href):
                    labels.setdefault(f"{_resolve(nav, href)}#{anchor}", _plain(label))
        except (KeyError, *ZIP_ERRORS):
            pass  # nav ausente o roto: el libro se abre sin sus nombres
    if not labels and ncx_id in items:
        ncx = items[ncx_id][0]
        try:
            for point in ET.fromstring(decode_xml(z.read(ncx))).iter():
                if point.tag.endswith("navPoint"):
                    text = next((t.text for t in point.iter() if t.tag.endswith("text")), "") or ""
                    content = next((c.get("src") for c in point if c.tag.endswith("content")), "")
                    if content:
                        labels.setdefault(_resolve(ncx, content), " ".join(text.split()))
                        if anchor := _fragment(content):
                            labels.setdefault(f"{_resolve(ncx, content)}#{anchor}", " ".join(text.split()))
        except (KeyError, ET.ParseError, ValueError, *ZIP_ERRORS):
            pass  # NCX ausente o roto (KeyError «There is no item named…»): el libro se abre sin sus nombres
    return labels


def _meta(opf, book):
    """Datos del OPF al libro: lo que la ventana muestra en «Editar datos» y «Más datos…»."""
    meta = opf.find(OPF_NS + "metadata")
    refines = {}  # id -> {propiedad: [valores]}
    for m in meta.iter(OPF_NS + "meta"):
        if m.get("refines"):
            refines.setdefault(m.get("refines")[1:], {}).setdefault(m.get("property"), []).append(
                ((m.text or "").strip(), m.get("{http://www.w3.org/XML/1998/namespace}lang", "")))
    names = {m.get("name"): m.get("content", "") for m in meta.iter(OPF_NS + "meta") if m.get("name")}
    role = lambda e: (refines.get(e.get("id"), {}).get("role", [("", "")])[0][0]
                      or e.get(OPF_NS + "role", "") or e.get("role", ""))
    people = {}
    for e in list(meta.iter(DC + "creator")) + list(meta.iter(DC + "contributor")):
        value = (e.text or "").strip()
        r = role(e) or ("aut" if e.tag == DC + "creator" else "")
        if value:
            people.setdefault(r, []).append((value, e))
    native = lambda r: " & ".join(next((v for v, lang in refines.get(e.get("id"), {}).get("alternate-script", [])
                                        if lang.startswith("ja") and lang != "ja-Latn"), "")
                                  for _, e in people.get(r, [])).strip(" &")
    for field, r in (("author", "aut"), ("translator", "trl"), ("illustrator", "ill"), ("proofreader", "pfr"),
                     ("editor", "edt"), ("epub_by", "mrk"), ("distributor", "dst")):
        setattr(book, field, " & ".join(v for v, _ in people.get(r, [])))
    book.author_native, book.illustrator_native = native("aut"), native("ill")
    title = meta.find(DC + "title")
    if title is not None and (title.text or "").strip():
        book.title = title.text.strip()
        for value, lang in refines.get(title.get("id"), {}).get("alternate-script", []):
            if lang == "ja-Latn":
                book.romaji_title = value
            elif lang.startswith("ja"):
                book.original_title = value
    book.publisher = " & ".join((e.text or "").strip() for e in meta.iter(DC + "publisher") if (e.text or "").strip())
    description = meta.find(DC + "description")
    if description is not None and description.text:
        text = re.sub(r"<br\s*/?>|</p>", "\n", description.text)
        text = re.sub(r"</?(?:b|strong)>", "**", text)
        text = re.sub(r"</?(?:i|em)>", "*", text)
        book.description = "\n".join(line.strip() for line in html.unescape(convert.TAGS.sub("", text)).splitlines()
                                     if line.strip())
    book.subjects = ", ".join((e.text or "").strip() for e in meta.iter(DC + "subject") if (e.text or "").strip())
    date = meta.find(DC + "date")
    book.date = (date.text or "").strip()[:10] if date is not None else ""
    kind = meta.find(DC + "type")
    book.book_type = (kind.text or "").strip() if kind is not None and (kind.text or "").strip() != "Novela ligera" else ""
    for e in meta.iter(DC + "identifier"):
        value = (e.text or "").strip()
        if value.lower().startswith("urn:isbn:") or e.get(OPF_NS + "scheme", "").upper() == "ISBN":
            if len(convert._isbn(value.split(":")[-1])) >= len(convert._isbn(book.isbn)):  # el de 13 cifras gana
                book.isbn = value.split(":")[-1]
        elif value.lower().startswith("urn:amazon:"):
            book.asin = value.split(":")[-1]
        elif re.match(r"https?://", value):
            book.source_url = value
    collections = {m.get("id"): ((m.text or "").strip(), m.get("refines")) for m in meta.iter(OPF_NS + "meta")
                   if m.get("property") == "belongs-to-collection"}
    for ident, (name, parent) in collections.items():
        props = refines.get(ident, {})
        if parent:
            book.franchise = name
        elif props.get("collection-type", [("", "")])[0][0] == "series" or not book.series:
            book.series = name
            book.volume = props.get("group-position", [("", "")])[0][0]
    book.series = names.get("calibre:series") or book.series
    book.volume = names.get("calibre:series_index", "").removesuffix(".0") or book.volume
    try:
        stars = float(names.get("calibre:rating", "0")) / 2
        book.rating = (f"{stars:g}".replace(".", ",")) if stars else ""
    except ValueError:
        pass


# Texto en horizontal sobre un EPUB japonés en vertical: se lee de izquierda a derecha, como un libro en español
HORIZONTAL_CSS = """
html, body, html * { writing-mode: horizontal-tb !important; -epub-writing-mode: horizontal-tb !important;
                     -webkit-writing-mode: horizontal-tb !important; }
"""
VERTICAL = re.compile(r"writing-mode\s*:\s*(?:tb-rl|vertical-rl)", re.I)
ORNAMENT_USES = 3  # una imagen que sale tantas veces o más en el texto es un adorno: separador de escena


def _repeated(z, items, order, names):
    """(imágenes que salen ORNAMENT_USES veces o más en el spine: los separadores dibujados (区切り), <title> que se
    repiten en tres archivos o más: el nombre del libro en cada página, que no nombra ningún capítulo)."""
    import collections
    uses, titles, most = collections.Counter(), collections.Counter(), collections.Counter()
    for ident in order:
        name, kind, _ = items[ident]
        if "html" in kind and name in names:
            text = decode_xml(z.read(name))
            here = collections.Counter(_resolve(name, href) for href in
                                       re.findall(r"<(?:img|image)\b[^>]*?(?:src|href)=\"([^\"]+)\"", text))
            uses.update(here)
            for ref, n in here.items():
                most[ref] = max(most[ref], n)
            titles[_file_title(text)] += 1

    def ornament(ref):
        """Entre escenas: sale dos veces en un mismo archivo, o es una raya. La misma ilustración una vez por
        capítulo (una cabecera) no lo es."""
        if most[ref] >= 2:
            return True
        try:
            from PIL import Image
            import io
            with Image.open(io.BytesIO(z.read(ref))) as im:
                w, h = im.size
                if w * h > MAX_IMAGE_PIXELS:
                    return False  # imagen descomunal tratada como no procesable
                return max(w, h) >= 4 * min(w, h)
        except Exception:
            return False
    return ({ref for ref, n in uses.items() if n >= ORNAMENT_USES and ref in names and ornament(ref)},
            {title for title, n in titles.items() if n >= 3})


# Lo que zipfile lanza con una entrada rota, cifrada o con otra compresión: su texto va en inglés
ZIP_ERRORS = (zipfile.BadZipFile, zlib.error, OSError, RuntimeError, NotImplementedError, EOFError)


def _zip_problem(e):
    """La causa de un fallo del zip, en español, para BookError."""
    if isinstance(e, NotImplementedError):
        return "No se pudo abrir el EPUB: usa un método de compresión que la aplicación no admite."
    if isinstance(e, RuntimeError) and ("encrypted" in str(e).lower() or "password" in str(e).lower()):
        return "No se pudo abrir el EPUB: está cifrado con contraseña."
    return "No se pudo abrir el EPUB: no es un EPUB o está dañado."


def _turned(image):
    """La imagen de un separador alto y estrecho (una raya vertical) girada un cuarto de vuelta, en su formato; o b""
    si no es alta (ya va bien en horizontal). Lee solo la cabecera para no decodificar bombas en memoria."""
    try:
        from PIL import Image
        import io
        with Image.open(io.BytesIO(image)) as picture:
            w, h = picture.size
            if w * h > MAX_IMAGE_PIXELS or h < 2 * w:
                return b""
            out = io.BytesIO()
            picture.rotate(90, expand=True).save(out, format=picture.format or "PNG")
            return out.getvalue()
    except Exception:
        return b""


def _file_title(text):
    m = re.search(r"<title>(.*?)</title>", text, re.S)
    return _plain(m.group(1)) if m else ""


def _image_ref(name, node):
    href = _attr(node.attrs, "src") or next(
        (_attr(c.attrs, "href") for c in _descendants(node) if c.tag == "image"), "")
    return _resolve(name, href) if href and not href.startswith("data:") else ""


@registro.timed
def read_epub(path, progress=None):
    """Libro de un EPUB: cada párrafo, título, ilustración y separador del spine como un bloque que recuerda su
    elemento (Block.src). Cada archivo del spine es un capítulo, con el nombre de su índice; si el EPUB tiene índice,
    un archivo que no sale en él ni empieza con título es la continuación del anterior (el texto de un capítulo tras
    su portadilla, una ilustración suelta). Una imagen repetida es un separador."""
    try:
        z = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as e:
        # el texto de zipfile va en inglés («File is not a zip file»): al usuario, la causa en español
        raise convert.BookError("No se pudo abrir el EPUB: no es un EPUB o está dañado.") from e
    with z:
        total_size = 0
        for info in z.infolist():
            if info.file_size > MAX_ZIP_ENTRY_BYTES:
                raise convert.BookError(
                    f"No se pudo abrir el EPUB: la entrada '{info.filename}' supera el tamaño máximo permitido (300 MB)."
                )
            total_size += info.file_size
            if total_size > MAX_ZIP_TOTAL_BYTES:
                raise convert.BookError(
                    "No se pudo abrir el EPUB: el tamaño total descomprimido supera el límite de 1 GB."
                )
        try:
            opf_path, opf, items, order, ncx_id = package(z)
        except convert.BookError:
            raise
        except (KeyError, StopIteration, ET.ParseError, AttributeError) as e:
            raise convert.BookError("El EPUB está dañado: no se puede leer su lista de archivos.") from e
        except ZIP_ERRORS as e:
            raise convert.BookError(_zip_problem(e)) from e
        names = set(z.namelist())
        labels = toc_labels(z, items, ncx_id)
        ornaments, generic = _repeated(z, items, order, names)
        starts = _first_pages(path, len(order))
        blocks, candidates = [], []
        tables = {}  # tabla -> sus celdas como un bloque cada una, que es como las cuentan las revisiones de antes
        for n, ident in enumerate(order):
            name, kind, props = items[ident]
            if "html" not in kind or name not in names or "nav" in props.split():
                continue
            try:
                text = decode_xml(z.read(name))
            except ZIP_ERRORS as e:
                raise convert.BookError(_zip_problem(e)) from e
            root = parse(text)
            if root is None:
                continue
            page = starts[n] + 1
            found = []

            def named(node, name=name):
                """Nombre en el índice del separador node, si el índice lleva a su id: es un subtítulo."""
                ident = _attr(node.attrs, "id")
                return labels.get(f"{name}#{ident}", "") if ident else ""

            def read(what, node, found):
                i0, i1 = node.inner, node.inner_end
                if what == "text":  # marcas vacías al borde (página, ancla): con la etiqueta, no en el texto editable
                    while m := EMPTY_MARK.match(text, i0, i1):
                        i0 = m.end()
                    if m := TRAILING_MARKS.search(text[i0:i1]):
                        i1 = i0 + m.start()
                inner = text[i0:i1]
                spot = (name, i0, i1, node.start, node.end)
                if what == "image":
                    ref = _image_ref(name, node)
                    if ref in ornaments:  # el mismo dibujo entre escenas: separador, con su imagen
                        found.append(convert.Block("break", page, "", image=_member(z, ref), tag=node.tag, src=spot,
                                                   orig="", ref=ref, title=named(node)))
                    elif ref in names:
                        found.append(convert.Block("image", page, image=_member(z, ref), tag=node.tag, src=spot, ref=ref))
                elif what == "break":
                    # tag: «hr» es una raya (convert.is_rule); un párrafo con un icono es un separador de escena
                    found.append(convert.Block("break", page, "", tag=node.tag, src=spot, orig="",
                                               title="" if node.tag == "hr" else named(node)))
                else:
                    table = node.tag == "table"
                    html_ = table_html(inner) if table else _normal(inner)
                    plain = _plain(inner)
                    heading = node.tag in HEADINGS
                    # «※ ・ ※ ・ ※», «* * *»: solo símbolos de separador, aunque vaya en un <h2> (ocho «capítulos»
                    # «※» en un libro real); «—…» o «— ¡…!» son diálogo
                    if plain and not table and convert.SCENE_BREAK.fullmatch(plain.replace("・", "")):
                        found.append(convert.Block("break", page, html_, tag=node.tag, src=spot, orig=html_,
                                                   title=named(node)))
                    else:
                        opening = _start_tag(text[node.start:node.inner])
                        # Un <p> o <h1> sin atributos es el de siempre: sin prefijo en la línea, como uno de un PDF
                        # (la hoja web y la vista de código lo devuelven así)
                        opening = "" if opening in ("<p>", "<h1>") else opening
                        found.append(convert.Block("heading" if heading else "p", page, html_, tag=node.tag, src=spot,
                                                   orig=html_, title=plain if heading else "", opening=opening))
            for what, node in leaves(root):
                read(what, node, found)
                if what == "text" and node.tag == "table":
                    cells = tables[id(found[-1])] = []
                    for leaf in leaves(node):
                        read(*leaf, cells)
            if not found:
                continue
            label = labels.get(name) or (found[0].title if found[0].kind == "heading" else "")
            scene = convert.SCENE_BREAK.fullmatch(label or "-")  # «※» en el índice: un corte de escena en su propio archivo
            label = "" if scene else label
            # fuera del índice, sin título y con el <title> de todas las páginas: sigue el capítulo de antes
            if not label and labels and candidates and (scene or _file_title(text) in generic | {""}):
                blocks += found
                if progress:
                    progress(n + 1, len(order))
                continue
            # sin título al principio, o con otro que no es el del índice: uno sintético, que no se escribe
            if found[0].kind != "heading" or label and _says_more(found[0].html, label):
                title = label or _plain(re.search(r"<title>(.*?)</title>", text, re.S).group(1)
                                        if re.search(r"<title>(.*?)</title>", text, re.S) else "") or posixpath.basename(name)
                found.insert(0, convert.Block("heading", page, html.escape(title, quote=False), tag="h1",
                                              src=(name, -1, -1, -1, -1), orig=html.escape(title, quote=False),
                                              title=title))
            else:
                found[0].title = label or found[0].title or posixpath.basename(name)
            candidates.append(len(blocks))
            blocks += found
            if progress:
                progress(n + 1, len(order))
        if not any(b.kind in ("p", "heading") for b in blocks):
            raise convert.BookError("El EPUB no tiene texto.")
        book = convert.Book("", "", b"", blocks, candidates, origin=str(path),
                            credit_pages=[(k, tables[id(b)], []) for k, b in enumerate(blocks) if id(b) in tables])
        # En vertical: el spine de derecha a izquierda o alguna hoja de estilo con writing-mode vertical
        book.vertical = 'page-progression-direction="rtl"' in decode_xml(z.read(opf_path)) or any(
            VERTICAL.search(z.read(n).decode("utf-8", "replace")) for n in names if n.lower().endswith(".css"))
        _meta(opf, book)
        if not book.series:
            book.series, book.volume = convert._series_volume(convert.Path(path).stem, book.title)
        book.title = book.title or convert.Path(path).stem
        book.language = convert.source_language(opf.findtext(f"{OPF_NS}metadata/{DC}language") or "", blocks)
        cover = _cover_path(opf, items)
        # Sin portada o con la portada vacía o dañada, el libro se abre igual: con la primera ilustración que se pueda leer
        pictures = [(cover, _member(z, cover))] if cover and cover in names else []
        book.cover_src, book.cover = next(
            ((ref, data) for ref, raw in pictures + [(b.ref, b.image) for b in blocks if b.kind == "image"]
             if (data := _readable(raw))), ("", b""))
        return book


def _says_more(heading, label):
    """¿Tiene el título de la página palabras que su nombre en el índice no dice? «Frase Final» y la cita entera en
    un <h2>: con el nombre en su lugar, la cita no llegaba a Word ni a un EPUB 2. Las cifras no cuentan («Part Six»),
    y una palabra partida por sus etiquetas («C<small>APÍTULO</small>») sigue siendo la del índice."""
    words = lambda text: {convert._fold(w) for w in re.findall(r"[^\W\d_]+", unicodedata.normalize("NFKC", text))}
    letters = lambda text: convert._fold(re.sub(r"[\W\d_]+", "", unicodedata.normalize("NFKC", text)))
    if letters(_plain(heading)) == letters(label):  # «Ａ Ω» y «ＡΩ»: solo cambian los espacios
        return False
    known = words(label)
    joined = html.unescape(convert.TAGS.sub("", re.sub(r"<br\b[^>]*>", " ", heading)))
    return bool(words(_plain(heading)) - known and words(joined) - known)


def _cover_path(opf, items):
    """Ruta de la imagen de portada: la de EPUB 3 (properties) o la de EPUB 2 (<meta name="cover">), o None."""
    cover = next((p for p, kind, props in items.values() if "cover-image" in props.split()), None)
    meta_cover = next((m.get("content") for m in opf.iter(OPF_NS + "meta") if m.get("name") == "cover"), None)
    return cover or (items[meta_cover][0] if meta_cover in items else None)


def cover_data(path):
    """Los bytes de la portada del EPUB path, o b"" si no tiene o no se puede leer."""
    try:
        with zipfile.ZipFile(path) as z:
            _, opf, items, _, _ = package(z)
            cover = _cover_path(opf, items)
            return _member(z, cover) if cover in z.namelist() else b""
    except (*ZIP_ERRORS, ET.ParseError, KeyError, StopIteration, ValueError):
        return b""


def _member(z, name):
    """Los bytes de una imagen del EPUB, o b"" si el zip la tiene dañada (CRC mal, datos cortados): el libro abre
    sin ella en vez de no abrir."""
    try:
        return z.read(name)
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError, ValueError) as e:
        logging.getLogger(registro.part(__name__)).warning("Imagen dañada en el EPUB: %s (%s)", name, e)
        return b""


def _readable(data):
    """La imagen en JPEG, o b"" si está vacía o no se puede leer."""
    try:
        return convert.to_jpeg(artwork.portable(data)) if data else b""  # una portada en SVG o WebP también
    except convert.BookError:
        return b""


def _first_pages(path, count):
    """Primera página de cada archivo del spine en MuPDF: la que muestra la vista del original."""
    try:
        with convert.open_pdf(path) as doc:
            sizes = [doc.chapter_page_count(i) for i in range(doc.chapter_count)]
    except Exception:
        sizes = []
    if len(sizes) != count:
        return [0] * count
    starts, total = [], 0
    for size in sizes:
        starts.append(total)
        total += size
    return starts


# ---------------------------------------------------------------- aspecto (para la hoja del editor)

CSS_STATEMENT = re.compile(r"""@(?:charset|import|namespace)\b(?:[^;"'{}]|"[^"]*"|'[^']*')*;""", re.I)
CSS_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
SIMPLE_SELECTOR = re.compile(r"([a-z][\w-]*)?((?:\.[\w-]+)*)", re.I)
FLOW = ("text-align", "text-indent", "font-weight", "font-style", "color")  # lo que un párrafo recibe de lo que lo rodea


def _over(look, decls):
    """look (valores de FLOW) con las declaraciones decls encima."""
    return tuple(before if value in ("", "inherit", "unset") else value for before, value in
                 zip(look, (decls.get(k, "").lower() for k in FLOW)))


def _steps(selector):
    """«table.tabla > tr td» como ((etiqueta, clases, ¿hijo directo del anterior?), …); () si lleva algo que la hoja no
    entiende (:hover, [lang], +)."""
    out, child = [], False
    for word in selector.replace(">", " > ").split():
        m = SIMPLE_SELECTOR.fullmatch(word)
        if m:
            out.append(((m[1] or "").lower(), tuple(c for c in m[2].split(".") if c), child))
        elif word != ">":
            return ()
        child = word == ">"
    return tuple(out)


def _fits(steps, chain):
    """¿Toca el selector de _steps al último elemento de chain ((etiqueta, clases), …), de fuera adentro?"""
    (tag, classes, child), (name, own) = steps[-1], chain[-1]
    if tag and tag != name or not all(c in own for c in classes):
        return False
    return len(steps) == 1 or any(_fits(steps[:-1], chain[:n]) for n in range(len(chain) - 1 if child else 1, len(chain)) if n)


class BookStyle:
    """Lo que la hoja del editor sabe dibujar del CSS de un EPUB: reglas de etiqueta y de clase (h1, .lucida,
    p.no-indent), las de dentro de una tabla (table.tabla td) y sus fuentes incrustadas. Los @media se ignoran. edited:
    {archivo: CSS} de sus hojas cambiadas en el editor."""

    def __init__(self, path, edited=()):
        edited = dict(edited)
        self.path, self.flows = path, {}  # flows: {archivo: {posición de un elemento: sus valores de FLOW}} (_flow)
        self.rules, self.fonts = [], {}  # [(especificidad, orden, selector de _steps, declaraciones)]; {familia: bytes}
        try:
            with zipfile.ZipFile(path) as z:
                _, _, items, _, _ = package(z)
                names = set(z.namelist())
                seen_css = set()
                for href, kind, _ in items.values():
                    if kind == "text/css" and href in names:
                        seen_css.add(href)
                        self._read(z, href, edited.get(href) or z.read(href).decode("utf-8", "replace"), names)
                for href, text in edited.items():
                    if href not in seen_css and href.lower().endswith(".css"):
                        self._read(z, href, text, names)
        except (*ZIP_ERRORS, KeyError, StopIteration, ET.ParseError, AttributeError):
            pass  # sin su aspecto: la hoja se ve como la de un PDF
        self.rules.sort(key=lambda rule: rule[:2])
        self.cache = {}  # chain -> nested: se pide por cada trozo de texto de la hoja

    def _read(self, z, href, text, names):
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        text = CSS_STATEMENT.sub("", text)  # pegada a la primera regla, la dejaba sin leer (la del <body>, a menudo)
        text = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", text)  # Kindle, Kobo: no son la pantalla
        for selectors, body in CSS_RULE.findall(text):
            decls = {k.strip().lower(): v.strip() for k, _, v in (d.partition(":") for d in body.split(";")) if v.strip()}
            if selectors.strip().lower() == "@font-face":
                family = decls.get("font-family", "").strip("\"' ")
                url = re.search(r"url\(\s*['\"]?([^'\")]+)", decls.get("src", ""))
                target = _resolve(href, url[1]) if url else ""
                if family and target in names and family not in self.fonts:
                    self.fonts[family] = z.read(target)
                continue
            for selector in selectors.split(","):
                if steps := _steps(selector):
                    weight = sum(bool(tag) + 10 * len(classes) for tag, classes, _ in steps)
                    self.rules.append((weight, len(self.rules), steps, decls))

    def props(self, tag, classes):
        """Declaraciones que tocan a <tag class="classes">, esté donde esté, de menos a más específicas."""
        return self.nested(((tag, tuple(classes)),))

    def nested(self, chain):
        """Declaraciones que tocan al último elemento de chain, ((etiqueta, clases), …) de fuera adentro: también las de
        los selectores compuestos, como se escribe el CSS de las tablas."""
        if chain not in self.cache:
            out = {}
            for _, _, steps, decls in self.rules:
                if _fits(steps, chain):
                    for key, value in decls.items():
                        out.pop(key, None)  # «border» detrás de «border-color» lo borra: cuenta el orden
                        out[key] = value
            self.cache[chain] = out
        return self.cache[chain]

    def inherited(self, name, start):
        """«alineación|sangría» con que se ve el elemento que empieza en start del archivo name sin contar la etiqueta que
        lleva su línea en el editor: la de su <body> y sus <div> (muchos EPUB de editorial las ponen ahí y no en cada
        párrafo) o, si no la lleva (<p> a secas, una celda, un pie), la suya. «|»: nada."""
        return "|".join(self._flow(name, start)[:2])

    def letters(self, name, start):
        """{"font-weight", "font-style", "color"} con que se ven las letras de ese elemento sin contar la etiqueta que
        lleva su línea en el editor: lo que hereda y, si no la lleva (<p> a secas, una celda, un pie), lo suyo."""
        return {k: value for k, value in zip(FLOW[2:], self._flow(name, start)[2:]) if value}

    def _flow(self, name, start):
        if name not in self.flows:
            self.flows[name] = flow = {}

            def declared(node):
                own = dict(self.props(node.tag, _attr(node.attrs, "class").split()))
                own.update((k.strip().lower(), v.strip()) for k, _, v in
                           (d.partition(":") for d in _attr(node.attrs, "style").split(";")))
                return own

            def walk(node, look):
                look = _over(look, declared(node))
                for child in node.children:
                    shown = child.tag != "table" and convert.OPENING.match(f"<{child.tag}>")  # su línea ya la dice
                    flow[child.start] = _over(look, self.props("p", []) if child.tag == "p" else
                                              {} if shown else declared(child))
                    if child.tag not in TEXT_LEAVES:
                        walk(child, look)
            try:
                with zipfile.ZipFile(self.path) as z:
                    root = parse(decode_xml(z.read(name)))
            except (KeyError, *ZIP_ERRORS):
                root = None  # sin el original: como si no heredara nada
            if root is not None:
                walk(root, _over(("",) * len(FLOW), self.props("html", [])))
        return self.flows[name].get(start, ("",) * len(FLOW))


@functools.lru_cache(maxsize=4)
def book_style(path, stamp, edited=()):
    """BookStyle de un EPUB, recordado mientras no cambie (stamp: su fecha y tamaño): leerlo al abrir cada vez el
    editor tardaba un segundo. edited: ((archivo, CSS), …) de sus hojas cambiadas a mano."""
    return BookStyle(path, edited)


def _book_meta(opf, path):
    """Datos del OPF como los deja read_epub (con lo que se deduce del nombre si falta)."""
    book = convert.Book("", "", b"", [], [])
    _meta(opf, book)
    if not book.series:
        book.series, book.volume = convert._series_volume(convert.Path(path).stem, book.title)
    book.title = book.title or convert.Path(path).stem
    return book
