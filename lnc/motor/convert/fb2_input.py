"""Lee FictionBook 2.0 en bloques editables."""

import base64
import html
import xml.etree.ElementTree as ET
import zipfile
import zlib
from functools import cache
from itertools import groupby
from pathlib import Path

from .images import to_jpeg, to_picture
from .language import source_language
from .markup import _plain
from .model import Block, Book, BookError, _series_volume
from .storage import MAX_ZIP_ENTRY_BYTES

FB2_EXTS = (".fb2", ".fb2.zip")
NS = "{http://www.gribuser.ru/xml/fictionbook/2.0}"
HREF = "{http://www.w3.org/1999/xlink}href"
INLINE = {NS + "emphasis": "i", NS + "strong": "b"}


def _root(path):
    try:
        if path.name.lower().endswith(".fb2.zip"):
            with zipfile.ZipFile(path) as archive:
                entry = next((i for i in archive.infolist()
                              if not i.is_dir() and i.filename.lower().endswith(".fb2")), None)
                if entry is None:
                    raise BookError("No se pudo leer el FB2: el ZIP no contiene ningún archivo .fb2.")
                if entry.file_size > MAX_ZIP_ENTRY_BYTES:
                    raise BookError("No se pudo leer el FB2: el archivo descomprimido supera los 300 MB.")
                with archive.open(entry) as stream:
                    root = ET.parse(stream).getroot()
        else:
            if path.stat().st_size > MAX_ZIP_ENTRY_BYTES:
                raise BookError("No se pudo leer el FB2: el archivo supera los 300 MB.")
            root = ET.parse(path).getroot()
    except BookError:
        raise
    except (ET.ParseError, OSError, zipfile.BadZipFile, EOFError, RuntimeError, ValueError, LookupError, zlib.error) as e:
        raise BookError("No se pudo leer el FB2: el archivo está dañado o protegido.") from e
    if root.tag != NS + "FictionBook":
        raise BookError("No se pudo leer el FB2: el archivo no es un FictionBook 2.0.")
    return root


def _text(node):
    return " ".join("".join(node.itertext()).split()) if node is not None else ""


def _inline(node):
    yield html.escape(node.text or "", quote=False)
    for child in node:
        tag = INLINE.get(child.tag)
        if child.tag == NS + "image":
            yield child
        elif tag:
            for is_text, parts in groupby(_inline(child), key=lambda part: isinstance(part, str)):
                if is_text:
                    yield f"<{tag}>{''.join(parts)}</{tag}>"
                else:
                    yield from parts
        else:
            yield from _inline(child)
        yield html.escape(child.tail or "", quote=False)


def _lines(node, tag, separator):
    return separator.join("".join(p for p in _inline(line) if isinstance(p, str)).strip()
                          for line in node.findall(NS + tag) if _text(line))


def read_fb2(path, progress=None):
    """Lee el XML, su portada y sus ilustraciones sin extraer archivos del ZIP."""
    path = Path(path)
    root = _root(path)
    meta = root.find(f"{NS}description/{NS}title-info")
    if meta is None:
        meta = ET.Element(NS + "title-info")
    stem = path.with_suffix("").stem if path.name.lower().endswith(".fb2.zip") else path.stem
    title = _text(meta.find(NS + "book-title")) or stem
    authors = []
    for author in meta.findall(NS + "author"):
        name = " ".join(filter(None, (_text(author.find(NS + part))
                                      for part in ("first-name", "middle-name", "last-name"))))
        authors.append(name or _text(author.find(NS + "nickname")))
    annotation = meta.find(NS + "annotation")
    description = "\n".join(filter(None, map(_text, annotation.findall(".//" + NS + "p")))) if annotation is not None else ""
    binaries = {node.get("id"): node.text for node in root.findall(NS + "binary") if node.text}

    @cache
    def image_data(ref):
        if not ref.startswith("#") or ref[1:] not in binaries:
            return b""
        try:
            encoded = "".join(binaries[ref[1:]].split())
            return to_picture(base64.b64decode(encoded, validate=True))
        except ValueError:
            return b""

    cover = meta.find(f"{NS}coverpage/{NS}image")
    cover = image_data(cover.get(HREF, "")) if cover is not None else b""
    if cover:
        cover = to_jpeg(cover)
    blocks, candidates, page = [], [], 1

    def add_image(node):
        data = image_data(node.get(HREF, ""))
        if data:
            blocks.append(Block("image", page, image=data))

    def paragraph(text, opening):
        block = Block("p", page, text.strip(), opening=opening)
        if _plain(block):
            blocks.append(block)

    def walk(parent, depth=0, opening=""):
        nonlocal page
        for node in parent:
            tag = node.tag
            if tag == NS + "section":
                heading = node.find(NS + "title")
                text = _lines(heading, "p", " ") if heading is not None else ""
                if text:
                    if not depth:
                        candidates.append(len(blocks))
                        page = len(candidates)
                    level = f"<h{min(depth + 1, 6)}>" if depth else ""
                    blocks.append(Block("heading", page, text, opening=level))
                walk(node, depth + bool(text), opening)
            elif tag in (NS + "p", NS + "text-author", NS + "subtitle"):
                for is_text, parts in groupby(_inline(node), key=lambda part: isinstance(part, str)):
                    if is_text:
                        paragraph("".join(parts), opening)
                    else:
                        for part in parts:
                            add_image(part)
            elif tag == NS + "empty-line" and not opening:
                if blocks and blocks[-1].kind != "break":
                    blocks.append(Block("break", page))
            elif tag == NS + "image":
                add_image(node)
            elif tag in (NS + "epigraph", NS + "cite", NS + "poem"):
                poem_title = node.find(NS + "title")
                if poem_title is not None:
                    paragraph(_lines(poem_title, "p", " "), '<p class="cita">')
                walk(node, depth, '<p class="cita">')
            elif tag == NS + "stanza":
                paragraph(_lines(node, "v", "<br/>"), opening)
            elif tag == NS + "table":
                for row in node.findall(NS + "tr"):
                    cells = [html.escape(_text(cell), quote=False) for cell in row if cell.tag in (NS + "td", NS + "th")]
                    paragraph(" · ".join(cells), opening)

    for body in root.findall(NS + "body"):
        walk(body)
    if not blocks:
        raise BookError("No se pudo leer el FB2: el libro está vacío.")
    series, volume = _series_volume(stem, title)
    if progress:
        progress(1, 1)
    return Book(title, " & ".join(filter(None, authors)), cover, blocks, candidates, series=series, volume=volume,
                description=description, language=source_language(_text(meta.find(NS + "lang")), blocks))
