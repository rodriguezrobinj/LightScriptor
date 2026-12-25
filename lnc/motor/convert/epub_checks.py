"""Comprobaciones de estructura y accesibilidad del EPUB final."""

import collections
import copy
import os
import posixpath
import re
import shutil
import tempfile
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from lnc.util import registro

from .sections import PART_TITLE
from .storage import decode_xml


XHTML = "{http://www.w3.org/1999/xhtml}"

IMAGE_MAGIC = {"image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG", "image/gif": b"GIF8"}  # primeros bytes

_HTML_EXTS = (".xhtml", ".html", ".htm")
_FONT_TYPES = {"application/font-sfnt", "application/font-woff", "application/font-woff2", "application/vnd.ms-opentype",
               "application/x-font-ttf", "application/x-font-opentype", "application/x-font-otf",
               "application/x-font-woff", "application/x-font-truetype"}
_XLINK = "{http://www.w3.org/1999/xlink}href"
_CSS_STRING = r"""(?:"(?:\\[\s\S]|[^"\\])*"|'(?:\\[\s\S]|[^'\\])*')"""
_CSS_COMMENT = r"/\*.*?(?:\*/|\Z)"
_CSS_ESCAPE = re.compile(r"\\(?:([0-9a-fA-F]{1,6})(?:\r\n|[ \t\r\n\f])?|(\r\n|[\s\S]))")
_CSS_REF = re.compile(
    rf"""{_CSS_COMMENT}|(?<![\w-])(?:@import\s*(?:{_CSS_COMMENT}\s*)*(?P<import>{_CSS_STRING})"""
    rf"""|url\(\s*(?P<url>{_CSS_STRING}|(?:{_CSS_ESCAPE.pattern}|[^\s"'()\\])*)\s*\))|{_CSS_STRING}""",
    re.I | re.S,
)
_CSS_TOKEN = re.compile(rf"{_CSS_COMMENT}|{_CSS_STRING}|\\[\s\S]|[{{}}();,\[\]]", re.S)
_CSS_NAME = re.compile(r"([.#])([\w\u0080-\U0010ffff-]+)")
_OPF_TAG = re.compile(
    r"""<!--.*?-->|<!\[CDATA\[.*?\]\]>|<\?.*?\?>|<!DOCTYPE(?:[^>\[]|\[.*?\])*?>"""
    r"""|<(/?)([^\s<>/"'=]+)(?=[\s/>])((?:[^<>"']|"[^"]*"|'[^']*')*)>""",
    re.ASCII | re.S,
)


def _zip_path(base, href):
    """Ruta dentro del zip de href (relativo, con %20…) escrito en el archivo base."""
    href = urllib.parse.unquote(href.split("#")[0])
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), href)) if href else base


def _local_path(base, href):
    href = href.strip()
    if href and not re.match(r"^(?:[a-z][\w+.-]*:|//)", href, re.I):
        return _zip_path(base, href.split("?", 1)[0]).lstrip("/")
    return ""


def _tag(element):
    return element.tag.rsplit("}", 1)[-1]


def _css_text(raw):
    """Conserva la codificación para escribir los tramos que quedan."""
    if raw.startswith(b"\xff\xfe"):
        return raw.decode("utf-16-le", "surrogatepass"), "utf-16-le"
    if raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16-be", "surrogatepass"), "utf-16-be"
    charset = re.match(rb'@charset "([\w.-]+)";', raw, re.I)
    encodings = ([charset[1].decode("ascii")] if charset else []) + ["utf-8", "cp1252"]
    for encoding in encodings:
        try:
            return raw.decode(encoding), encoding
        except (LookupError, UnicodeError):
            continue
    return raw.decode("utf-8", "surrogateescape"), "utf-8"


def _css_references(text):
    def unescape(match):
        if match[1]:
            code = int(match[1], 16)
            return chr(code) if 0 < code <= 0x10ffff else "\ufffd"
        return "" if match[2] in ("\n", "\r", "\r\n", "\f") else match[2]

    for match in _CSS_REF.finditer(text):
        value = match["url"] or match["import"]
        if value:
            if value[0] in "\"'":
                value = value[1:-1]
            yield _CSS_ESCAPE.sub(unescape, value)

    depth = 0
    previous = 0
    for match in _CSS_TOKEN.finditer(text):
        token = match[0]
        if token == "(":
            if depth:
                depth += 1
            elif re.search(r"(?<![\w-])(?:-webkit-)?image-set\s*$", text[previous:match.start()], re.I):
                depth = 1
        elif token == ")" and depth:
            depth -= 1
        elif depth == 1 and token.startswith(("\"", "'")):
            yield _CSS_ESCAPE.sub(unescape, token[1:-1])
        previous = match.end()


def _style_spans(text):
    """Delimita reglas de primer nivel para dejar intactos comentarios y bloques @."""
    start = 0
    braces = parens = brackets = 0
    for match in _CSS_TOKEN.finditer(text):
        token = match[0]
        if token == "(":
            parens += 1
        elif token == ")":
            parens -= 1
        elif token == "[":
            brackets += 1
        elif token == "]":
            brackets -= 1
        elif parens == brackets == 0:
            if token == "{":
                if braces == 0:
                    opening = match.start()
                    selector = re.match(rf"(?:[\s\ufeff]|{_CSS_COMMENT})*", text[start:opening], re.S)
                    start += selector.end()
                braces += 1
            elif token == "}" and braces:
                braces -= 1
                if braces == 0:
                    selector = text[start:opening].strip()
                    if selector and not selector.startswith("@"):
                        yield start, match.end(), selector
                    start = match.end()
            elif token == ";" and braces == 0:
                start = match.end()


def _unused_selector(selector, classes, ids):
    """Solo cuenta clases e ids obligatorios de cada alternativa."""
    from lnc.motor.faithful.reader import SIMPLE_SELECTOR

    if simple := SIMPLE_SELECTOR.fullmatch(selector):
        return any(name not in classes for name in simple[2].split(".")[1:])
    if "\\" in selector:
        return False  # una clase escapada podría corresponder a un nombre presente
    start = depth = 0
    parts = []
    for match in _CSS_TOKEN.finditer(selector):
        token = match[0]
        if depth == 0:
            parts.append(selector[start:match.start()])
            parts.append("," if token == "," else " ")
        if token in ("(", "["):
            depth += 1
        elif token in (")", "]"):
            depth -= 1
        start = match.end()
    parts.append(selector[start:])
    names = {".": classes, "#": ids}
    return all(any(name not in names[prefix] for prefix, name in _CSS_NAME.findall(part))
               for part in "".join(parts).split(","))


def _resource_group(name, kind):
    if (name == "mimetype" or name.lower().startswith("meta-inf/")
            or name.lower().endswith((*_HTML_EXTS, ".opf", ".ncx"))
            or kind in ("application/xhtml+xml", "application/x-dtbncx+xml")):
        return ""
    if kind == "text/css":
        return "styles"
    if (kind.startswith("font/") or kind in _FONT_TYPES or
            (kind == "application/octet-stream" and name.lower().endswith((".ttf", ".otf", ".woff", ".woff2")))):
        return "fonts"
    if kind in IMAGE_MAGIC or kind.startswith("image/"):
        return "images"
    return ""


def _unused_report(z, opf_path, opf, items, order, ncx):
    report = {"images": [], "fonts": [], "styles": [], "rules": []}
    names = set(z.namelist())
    kinds = {name: kind for name, kind, _ in items.values()}
    roots = {items[key][0] for key in order}
    roots.update(name for name, kind, props in items.values()
                 if {"nav", "cover-image"} & set(props.split()) or kind == "application/x-dtbncx+xml")
    root_ids = {ncx}
    for element in opf.iter():
        tag = _tag(element)
        if tag == "meta" and element.get("name", "").lower() == "cover":
            root_ids.add(element.get("content"))
        if tag == "item":
            root_ids.update(element.get(key) for key in ("fallback", "fallback-style", "media-overlay"))
        elif href := element.get("href"):
            roots.add(_local_path(opf_path, href))
    roots.update(items[key][0] for key in root_ids if key in items)

    # También cuentan las clases de XHTML fuera del spine, aunque sus enlaces no sean alcanzables.
    classes, ids, links = set(), set(), {}
    for name in names:
        if name.lower().endswith(_HTML_EXTS) or kinds.get(name) == "application/xhtml+xml":
            links[name] = _markup_references(z, name, classes, ids)
    sheets = {}
    for name in sorted(names & kinds.keys()):
        if kinds[name] == "text/css":
            raw = z.read(name)
            css, encoding = _css_text(raw)
            sheets[name] = css
            # Una codificación que cambia bytes al recodificar impediría conservar la hoja intacta.
            if _encode_css(css, encoding) == raw:
                report["rules"].extend((name, selector) for selector in dict.fromkeys(
                    selector for _, _, selector in _style_spans(css) if _unused_selector(selector, classes, ids)))

    used = set()
    pending = list(roots & names)
    while pending:
        name = pending.pop()
        if name in used:
            continue
        used.add(name)
        if name not in links:
            if name in sheets or name.lower().endswith(".css"):
                css = sheets[name] if name in sheets else _css_text(z.read(name))[0]
                links[name] = {_local_path(name, href) for href in _css_references(css)}
            elif (kinds.get(name) in ("image/svg+xml", "application/x-dtbncx+xml", "application/smil+xml")
                  or name.lower().endswith((".svg", ".ncx", ".smil"))):
                links[name] = _markup_references(z, name, set(), set())
        pending.extend((links.get(name, set()) & names) - used)
    for name in sorted((names & kinds.keys()) - used - {opf_path}):
        if group := _resource_group(name, kinds[name]):
            report[group].append(name)
    return report


def _markup_references(z, name, classes, ids):
    tree = ET.fromstring(decode_xml(z.read(name)))
    refs = set()
    for element in tree.iter():
        classes.update(element.get("class", "").split())
        if value := element.get("id") or element.get("{http://www.w3.org/XML/1998/namespace}id"):
            ids.add(value)
        refs.update(element.get(key, "") for key in ("src", "href", _XLINK, "poster"))
        refs.update(candidate.split()[0] for candidate in element.get("srcset", "").split(",") if candidate.split())
        if _tag(element) == "object":
            refs.add(element.get("data", ""))
        for value in element.attrib.values():
            if "url(" in value.lower():
                refs.update(_css_references(value))
        if _tag(element) == "style":
            refs.update(_css_references("".join(element.itertext())))
    return {_local_path(name, href) for href in refs}


def unused_files(path):
    """Informa de recursos sin referencias y reglas CSS sin clases o ids presentes."""
    from lnc.motor.faithful.reader import package

    with zipfile.ZipFile(path) as z:
        return _unused_report(z, *package(z))


def _prune_manifest(raw, opf, opf_path, files):
    """Recorta solo las etiquetas elegidas para conservar los bytes del OPF."""
    items = [item for item in opf.iter()
             if _tag(item) == "item" and _zip_path(opf_path, item.get("href", "")) in files]
    removed_ids = {item.get("id") for item in items}
    # Latin-1 permite usar los índices como posiciones de bytes en XML compatible con ASCII.
    encoding = ("utf-16-le" if raw.startswith(b"\xff\xfe") else
                "utf-16-be" if raw.startswith(b"\xfe\xff") else "latin-1")
    original = raw.decode(encoding)
    elements = iter(opf.iter())
    pieces, parents = [], []
    end = removed_count = 0
    for span in _OPF_TAG.finditer(original):
        closing, name, attrs = span.groups()
        if name is None:
            continue
        name = name.rsplit(":", 1)[-1]
        if closing:
            _, start, remove = parents.pop()
            if remove:  # <item …></item>: la entrada entera, de la apertura al cierre
                pieces.append(original[end:start])
                end = span.end()
            continue
        element = next(elements, None)
        if element is None or (name.isascii() and name != _tag(element)):
            raise ValueError("No se pudieron localizar las etiquetas del paquete EPUB.")
        parent = parents[-1][0] if parents else ""
        remove = False
        if parent == "manifest" and name == "item":
            remove = _zip_path(opf_path, element.get("href", "")) in files
            removed_count += remove
        elif parent == "metadata" and name == "meta":
            remove = element.get("name", "").lower() == "cover" and element.get("content") in removed_ids
        elif parent == "guide" and name == "reference":
            remove = _local_path(opf_path, element.get("href", "")) in files
        if not attrs.endswith("/"):
            parents.append((name, span.start(), remove))
        elif remove:
            pieces.append(original[end:span.start()])
            end = span.end()
    if removed_count != len(items) or next(elements, None) is not None:
        raise ValueError("No se pudieron quitar todas las entradas elegidas del manifiesto EPUB.")
    pieces.append(original[end:])
    return "".join(pieces).encode(encoding)


def _encode_css(css, encoding):
    errors = "surrogatepass" if encoding in ("utf-16-le", "utf-16-be") else "surrogateescape"
    return css.encode(encoding, errors)


def _prune_css(raw, selectors):
    css, encoding = _css_text(raw)
    parts, end = [], 0
    for first, last, selector in _style_spans(css):
        if selector in selectors:
            parts.append(css[end:first])
            end = last
    parts.append(css[end:])
    return _encode_css("".join(parts), encoding)


def remove_unused(path, files=(), rules=()):
    """Revalida la selección, sustituye el EPUB y devuelve (archivos, reglas) quitados."""
    from lnc.motor.faithful.reader import package

    files, rules = set(files), set(rules)
    if not (files or rules):
        return [], []
    path = Path(path)
    original = path.stat()
    temp = None
    try:
        with zipfile.ZipFile(path) as source:
            opf_path, opf, items, order, ncx = package(source)
            report = _unused_report(source, opf_path, opf, items, order, ncx)
            files.intersection_update(report["images"] + report["fonts"] + report["styles"])
            rules.intersection_update(report["rules"])
            if not (files or rules):
                return [], []
            selectors = collections.defaultdict(set)
            for css, selector in rules:
                selectors[css].add(selector)
            fd, temp = tempfile.mkstemp(prefix=".lnc-unused-", suffix=".tmp", dir=path.parent)
            os.close(fd)
            with zipfile.ZipFile(temp, "w") as target:
                target.comment = source.comment
                target.writestr("mimetype", source.read("mimetype"), compress_type=zipfile.ZIP_STORED)
                for info in source.infolist():
                    name = info.filename
                    if name == "mimetype" or name in files:
                        continue
                    entry = copy.copy(info)
                    if files and name == opf_path:
                        target.writestr(entry, _prune_manifest(source.read(info), opf, opf_path, files))
                    elif name in selectors:
                        target.writestr(entry, _prune_css(source.read(info), selectors[name]))
                    else:
                        with source.open(info) as reader, target.open(entry, "w") as writer:
                            shutil.copyfileobj(reader, writer)
        current = path.stat()
        if (original.st_ino, original.st_size, original.st_mtime_ns) != (current.st_ino, current.st_size, current.st_mtime_ns):
            raise OSError("El EPUB cambió mientras se limpiaba.")
        os.replace(temp, path)
    finally:
        if temp is not None:
            Path(temp).unlink(missing_ok=True)
    return sorted(files), sorted(rules)


@registro.timed
def check_epub(path):
    """Revisa un EPUB ya escrito: XML válido, mimetype el primero y sin comprimir, ningún archivo, imagen
    ni enlace (también «#ancla» del mismo archivo) que falte, imágenes del tipo declarado y ningún capítulo
    vacío (salvo portadillas como "Parte uno"). Devuelve los problemas, en español."""
    problems = []
    manifest = {}
    with zipfile.ZipFile(path) as z:
        raw_names = z.namelist()
        names = set(raw_names)
        counts = collections.Counter(raw_names)
        for name, count in counts.items():
            if count > 1:
                problems.append(f"Entrada duplicada en el zip: {name}")

        first = z.infolist()[0] if z.infolist() else None
        if first is None or first.filename != "mimetype" or first.compress_type != zipfile.ZIP_STORED:
            problems.append("El archivo mimetype no va el primero y sin comprimir: algunos lectores no abren el libro")

        # El OPF donde diga container.xml (Sigil y Calibre no usan OEBPS/content.opf); las rutas, desde cada archivo
        try:
            container = ET.fromstring(decode_xml(z.read("META-INF/container.xml")))
            opf_path = next(e.get("full-path") for e in container.iter() if e.tag.endswith("rootfile"))
        except (KeyError, StopIteration, ET.ParseError):
            opf_path = "OEBPS/content.opf"
        base = posixpath.dirname(opf_path) + "/" if "/" in opf_path else ""

        trees = {}
        if opf_path in names:
            try:
                opf = ET.fromstring(decode_xml(z.read(opf_path)))
                trees[opf_path] = opf
                for item in opf.iter():
                    if item.tag.split("}")[-1] == "item":
                        href, kind = _zip_path(opf_path, item.get("href", "")), item.get("media-type", "")
                        manifest[href] = kind
                        if href not in names:
                            problems.append(f"Falta {item.get('href')}, declarado en content.opf")
                        elif kind in IMAGE_MAGIC and not (head := z.open(href).read(4)).startswith(IMAGE_MAGIC[kind]):
                            problems.append(f"{item.get('href')} no es una imagen {kind[6:].upper()}, aunque así se declara"
                                            if head else f"{item.get('href')} está vacío: la imagen no se verá")
            except ET.ParseError as e:
                problems.append(f"{opf_path}: XML no válido ({e})")

        # Validar XML de .xhtml, .opf, .ncx y archivos declarados como application/xhtml+xml (.html, .htm)
        xml_targets = sorted({n for n in names if n.endswith((".xhtml", ".opf", ".ncx"))} |
                             {href for href, kind in manifest.items() if kind == "application/xhtml+xml" and href in names})
        for name in xml_targets:
            if name not in trees:
                try:
                    trees[name] = ET.fromstring(decode_xml(z.read(name)))
                except ET.ParseError as e:
                    problems.append(f"{name}: XML no válido ({e})")

        # Avisar de los XHTML del zip que no están en el manifiesto
        if opf_path in trees:
            for name in sorted(n for n in names if n.endswith(".xhtml")):
                if name not in manifest:
                    problems.append(f"El archivo {name} no está en el manifiesto")

    ids = {name: {e.get("id") for e in tree.iter() if e.get("id")} for name, tree in trees.items()}
    for name, tree in trees.items():
        if not (name.endswith((".xhtml", ".html", ".htm")) or manifest.get(name) == "application/xhtml+xml"):
            continue
        shown = name.removeprefix(base)
        for img in tree.iter(XHTML + "img"):
            if not img.get("src", "").startswith("data:") and _zip_path(name, img.get("src", "")) not in names:
                problems.append(f"{shown}: falta la imagen {img.get('src')}")
        for a in tree.iter(XHTML + "a"):
            target, _, anchor = a.get("href", "").partition("#")
            file = _zip_path(name, target) if target else name  # «#nota3»: ancla del mismo archivo
            if ((target or anchor) and not re.match(r"[a-z][\w+.-]*:", target)  # https:, mailto:
                    and (file not in names or (anchor and anchor not in ids.get(file, ())))):
                problems.append(f"{shown}: enlace roto a {a.get('href')}")
        h1 = next(tree.iter(XHTML + "h1"), None)
        if (re.fullmatch(r"OEBPS/sec\d+\.xhtml", name) and h1 is not None
                and name.replace(".xhtml", "-1.xhtml") not in trees  # su ilustración, en la página de al lado
                and not any(True for tag in ("p", "img", "td", "th") for _ in tree.iter(XHTML + tag))):  # una tabla sola no está vacía
            title = " ".join("".join(h1.itertext()).split())
            if not PART_TITLE.match(title):
                problems.append(f"Capítulo vacío: {title}")
    return problems


@registro.timed
def check_accessibility(path):
    """Revisa la accesibilidad de un EPUB ya escrito: texto alternativo de las imágenes, idioma de cada página,
    títulos que no saltan de nivel, role en las notas y el índice de EPUB 3, y los metadatos de accesibilidad
    (schema:accessMode). Son avisos, no errores: el libro abre igual. Devuelve los avisos, en español, sin
    repetir ninguno."""
    warnings = []
    seen = set()
    epub_type = "{http://www.idpf.org/2007/ops}type"
    xml_lang = "{http://www.w3.org/XML/1998/namespace}lang"
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        try:
            container = ET.fromstring(decode_xml(z.read("META-INF/container.xml")))
            opf_path = next(e.get("full-path") for e in container.iter() if e.tag.endswith("rootfile"))
        except (KeyError, StopIteration, ET.ParseError):
            opf_path = "OEBPS/content.opf"
        base = posixpath.dirname(opf_path) + "/" if "/" in opf_path else ""
        manifest, opf = {}, None
        if opf_path in names:
            try:
                opf = ET.fromstring(decode_xml(z.read(opf_path)))
            except ET.ParseError:
                pass  # XML roto: lo dice check_epub
        if opf is not None:
            for item in opf.iter():
                if item.tag.split("}")[-1] == "item":
                    manifest[_zip_path(opf_path, item.get("href", ""))] = item.get("media-type", "")
        epub3 = (opf.get("version") or "").strip().startswith("3") if opf is not None else False
        targets = sorted({n for n in names if n.endswith((".xhtml", ".html", ".htm"))} |
                         {href for href, kind in manifest.items()
                          if kind == "application/xhtml+xml" and href in names})
        for name in targets:
            try:
                tree = ET.fromstring(decode_xml(z.read(name)))
            except ET.ParseError:
                continue  # XML roto: lo dice check_epub
            shown = name.removeprefix(base)
            # Los enlaces de <nav epub:type="landmarks"> no son notas ni el índice: no llevan role
            landmarks = set()
            for nav in tree.iter():
                tokens = (nav.get(epub_type) or nav.get("epub:type") or "").split()
                if nav.tag.rsplit("}", 1)[-1] == "nav" and "landmarks" in tokens:
                    landmarks.update(id(e) for e in nav.iter())

            def add(message):
                if message not in seen:  # un aviso por archivo y tipo, no por elemento
                    seen.add(message)
                    warnings.append(message)

            last = 0  # nivel del título anterior en este archivo
            for e in tree.iter():
                if id(e) in landmarks:
                    continue
                tag = e.tag.rsplit("}", 1)[-1]
                if tag == "html" and not (e.get("lang") or e.get(xml_lang)):
                    add(f"{shown}: sin idioma (lang)")
                elif tag == "img" and e.get("alt") is None:  # alt="" sí vale: es decorativa
                    add(f"{shown}: imagen sin texto alternativo ({e.get('src', '')})")
                elif re.fullmatch(r"h[1-6]", tag):
                    level = int(tag[1])
                    if last and level > last + 1:
                        add(f"{shown}: el título salta de h{last} a h{level}")
                    last = level
                if epub3:  # epub:type es una lista: «bodymatter chapter», «footnote rearnote»
                    for etype in (e.get(epub_type) or e.get("epub:type") or "").split():
                        if (etype in ("noteref", "footnote", "endnote", "endnotes", "backlink", "toc")
                                and not e.get("role")):
                            add(f'{shown}: epub:type="{etype}" sin role (los lectores de pantalla usan role)')
        if epub3 and not any((e.get("property") or "").strip() == "schema:accessMode" for e in opf.iter()):
            if "Faltan los metadatos de accesibilidad (schema:accessMode)" not in seen:
                warnings.append("Faltan los metadatos de accesibilidad (schema:accessMode)")
    return warnings
