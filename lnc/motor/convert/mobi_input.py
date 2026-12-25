"""Abre libros Mobipocket y Kindle sin DRM."""

import contextlib
import hashlib
import html
import io
import os
import re
import shutil
import struct
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from urllib.parse import unquote

from lnc.util import sidefiles

from .markup import _plain
from .model import Block, Book, BookError, _series_volume, _source_language
from .pdf_headings import TOC_TITLE
from .storage import MAX_ZIP_ENTRY_BYTES, MAX_ZIP_TOTAL_BYTES
from .text_input import _HtmlBookParser, _is_txt_chapter, _try_image

MOBI_EXTS = (".mobi", ".azw3", ".azw")
NCX = "{http://www.daisy.org/z3986/2005/ncx/}"


class _MobiHtmlParser(_HtmlBookParser):
    def __init__(self, folder, labels, contents):
        super().__init__(folder)
        self.labels = labels
        self.contents = contents
        self.starts = {}
        self.contents_start = self.contents_end = None
        self.contents_entries = set()
        self.toc_link = False
        self.link_text = []

    def _flush(self):
        index = len(self.blocks)
        super()._flush()
        if len(self.blocks) > index and self.contents_start is not None and self.contents_end is None:
            text = " ".join(_plain(self.blocks[-1]).split())
            linked = " ".join("".join(self.link_text).split())
            heading = re.sub(r"\s+(?:impreso|general)$", "", text, flags=re.I)
            if (linked and linked == text) or (index == self.contents_start and TOC_TITLE.fullmatch(heading)):
                self.contents_entries.add(index)
        self.link_text.clear()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        anchor = attrs.get("id") or attrs.get("name")
        if anchor and anchor == self.contents:
            self._flush()
            self.contents_start = len(self.blocks)
        elif anchor in self.labels:
            self._flush()
            if self.contents_start is not None and self.contents_end is None:
                self.contents_end = len(self.blocks)
            self.starts[len(self.blocks)] = self.labels[anchor]
        if tag == "a":
            path, _, target = attrs.get("href", "").partition("#")
            self.toc_link = not path and unquote(target) in self.labels
        super().handle_starttag(tag, attrs.items())

    def handle_endtag(self, tag):
        if tag == "a" and self.toc_link:
            self.toc_link = False
            self.link_text.append(" ")
        super().handle_endtag(tag)

    def handle_data(self, data):
        if self.toc_link:
            self.link_text.append(data)
        super().handle_data(data)

    def finalize(self):
        super().finalize()
        if self.starts:
            blocks, candidates, page = [], [], 1
            for k, block in enumerate(self.blocks):
                if self.contents_end is not None and k in self.contents_entries:
                    continue
                if k in self.starts:
                    title, depth = self.starts[k]
                    if not depth:
                        candidates.append(len(blocks))
                        page = len(candidates)
                    opening = f"<h{min(depth + 1, 6)}>" if depth else ""
                    if _plain(block).casefold() == title.casefold() and block.kind in ("p", "heading"):
                        block.kind, block.opening = "heading", opening
                    else:
                        blocks.append(Block("heading", page, html.escape(title, quote=False), opening=opening))
                block.page = page
                blocks.append(block)
            self.blocks, self.candidates = blocks, candidates
        elif not self.candidates:
            for k, block in enumerate(self.blocks):
                if block.kind == "p" and block.html.startswith("<b>") and _is_txt_chapter(_plain(block)):
                    block.kind = "heading"
                    self.candidates.append(k)


def _ncx_labels(path):
    labels = {}

    def walk(node, depth):
        for entry in node.findall(NCX + "navPoint"):
            title = " ".join(entry.findtext(f"{NCX}navLabel/{NCX}text", "").split())
            link = entry.find(NCX + "content")
            anchor = unquote(link.get("src", "").partition("#")[2]) if link is not None else ""
            if anchor and title:
                labels.setdefault(anchor, (title, depth))
            walk(entry, depth + 1)

    try:
        nav = ET.parse(path).getroot().find(NCX + "navMap")
    except (OSError, ET.ParseError):
        return labels
    if nav is not None:
        walk(nav, 0)
    return labels


def _read_html(path, source):
    from lnc.motor.faithful.reader import DC, OPF_NS, _meta

    opf = ET.parse(path.with_name("content.opf")).getroot()
    toc = next((ref.get("href", "").partition("#")[2]
                for ref in opf.findall(f"{OPF_NS}guide/{OPF_NS}reference") if ref.get("type") == "toc"), "")
    labels = _ncx_labels(path.with_name("toc.ncx"))
    markup = path.read_text(encoding="utf-8")
    parser = _MobiHtmlParser(path.parent, labels, toc)
    parser.feed(markup)
    parser.close()
    parser.finalize()
    if not parser.blocks:
        raise BookError("No se pudo leer el MOBI: el libro está vacío.")
    book = Book("", "", b"", parser.blocks, parser.candidates)
    _meta(opf, book)
    book.title = book.title or parser.title.strip() or source.stem
    book.language = _source_language(opf.findtext(f"{OPF_NS}metadata/{DC}language", "").strip())
    cover = next((m.get("content") for m in opf.iter(OPF_NS + "meta") if m.get("name") == "cover"), None)
    if cover:
        href = next((item.get("href", "") for item in opf.iter(OPF_NS + "item") if item.get("id") == cover), "")
        book.cover = _try_image(path.parent, href)
    if not book.cover and book.blocks[0].kind == "image":
        book.cover = book.blocks[0].image
    return book


def _read_kf8(path, source, progress):
    from lnc.motor import faithful
    from lnc.motor.faithful.markup import _resolve
    from lnc.motor.faithful.reader import DC, OPF_NS, package, toc_labels

    book = faithful.read_epub(path, progress)
    with zipfile.ZipFile(path) as archive:
        opf_path, opf, items, _, ncx = package(archive)
        labels = toc_labels(archive, items, ncx)
    contents = {_resolve(opf_path, ref.get("href", ""))
                for ref in opf.findall(f"{OPF_NS}guide/{OPF_NS}reference") if ref.get("type") == "toc"}
    # El índice impreso sigue en el EPUB, pero no es un capítulo de la novela.
    book.candidates = [k for k in book.candidates
                       if book.blocks[k].src[0] not in contents or book.blocks[k].src[0] in labels]
    if not opf.findtext(f"{OPF_NS}metadata/{DC}title", "").strip():
        book.title = source.stem
    book.language = _source_language(opf.findtext(f"{OPF_NS}metadata/{DC}language", "").strip())
    return book


def _keep_epub(extracted, cached):
    cached.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cached.parent) as folder:
        part = Path(folder) / cached.name
        shutil.copyfile(extracted, part)
        try:
            os.replace(part, cached)
        except PermissionError:
            if not cached.is_file():
                raise


def _check_header(source):
    """Antes de desempaquetar: el archivo y el texto que dice traer (cabecera PalmDOC del registro 0) con los
    mismos topes que un EPUB, para que un MOBI enorme o manipulado no llene el disco ni la memoria."""
    if source.stat().st_size > MAX_ZIP_TOTAL_BYTES:
        raise BookError("No se pudo leer el MOBI: el archivo supera 1 GB.")
    with source.open("rb") as stream:
        head = stream.read(86)
        if len(head) < 86 or head[60:68] not in (b"BOOKMOBI", b"TEXtREAd"):
            return  # que lo diga KindleUnpack con su error
        stream.seek(struct.unpack(">L", head[78:82])[0])
        record = stream.read(12)
    if len(record) == 12:
        length, count, size = struct.unpack(">LHH", record[4:12])
        if max(length, count * size) > MAX_ZIP_ENTRY_BYTES:
            raise BookError("No se pudo leer el MOBI: su texto supera los 300 MB.")


def _check_unpacked(folder):
    """Tras desempaquetar: ningún HTML, OPF o NCX por encima del tope de un archivo y todo junto bajo el total."""
    total = 0
    for item in Path(folder).rglob("*"):
        if item.is_file():
            size = item.stat().st_size
            total += size
            if item.suffix.lower() in (".html", ".xhtml", ".opf", ".ncx") and size > MAX_ZIP_ENTRY_BYTES:
                raise BookError("No se pudo leer el MOBI: su texto supera los 300 MB.")
    if total > MAX_ZIP_TOTAL_BYTES:
        raise BookError("No se pudo leer el MOBI: desempaquetado supera 1 GB.")


def read_mobi(path, progress=None):
    """Conserva el EPUB de KF8 para que el escritor fiel pueda volver a abrirlo."""
    from loguru import logger

    logger.remove()
    from mobi.kindleunpack import unpackBook, unpackException

    source = Path(path)
    try:
        with source.open("rb") as stream:
            key = hashlib.file_digest(stream, "sha256").hexdigest()
        cached = sidefiles.data_dir() / "kindle" / (key + ".epub")
        if cached.is_file():
            book = _read_kf8(cached, source, progress)
        else:
            # Con el desempaquetador de mobi.extract podemos borrar el temporal incluso si falla.
            _check_header(source)
            with tempfile.TemporaryDirectory(prefix="lnc-mobi-") as folder:
                with contextlib.redirect_stdout(io.StringIO()):  # KindleUnpack escribe su avance con print
                    unpackBook(str(source), folder, epubver="A")
                _check_unpacked(folder)
                epub = Path(folder) / "mobi8" / (source.stem + ".epub")
                if epub.is_file():
                    book = _read_kf8(epub, source, progress)
                    _keep_epub(epub, cached)
                    book.origin = str(cached)
                else:
                    book = _read_html(Path(folder) / "mobi7" / "book.html", source)
                    if progress:
                        progress(1, 1)
        if not book.series:
            book.series, book.volume = _series_volume(source.stem, book.title)
        return book
    except unpackException as e:
        if str(e) == "Book is encrypted":
            raise BookError("El libro tiene DRM: LightScriptor no puede abrirlo") from e
        raise BookError("No se pudo leer el MOBI: el archivo no es válido o está dañado.") from e
    except BookError as e:
        if str(e).startswith("No se pudo leer el MOBI:"):
            raise
        raise BookError(f"No se pudo leer el MOBI: {e}") from e
    except Exception as e:
        raise BookError("No se pudo leer el MOBI: el archivo no es válido, está dañado o no está disponible.") from e
