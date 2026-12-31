"""Lectores propios de EPUB, Word y PDF: lo que de verdad se lee en un archivo, sin preguntárselo a la aplicación."""
import io
import posixpath
import re
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import unquote

import pymupdf
from PIL import Image

BLOCKS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "td", "th", "div", "figcaption", "caption", "blockquote", "section", "aside", "dt", "dd"}
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"


@dataclass
class Got:
    paragraphs: list = field(default_factory=list)  # títulos y celdas incluidos, en orden
    headings: list = field(default_factory=list)
    marks: dict = field(default_factory=lambda: {"i": [], "b": []})
    images: list = field(default_factory=list)      # color medio de cada una, en orden
    links: list = field(default_factory=list)       # direcciones de fuera del libro
    broken: list = field(default_factory=list)      # enlaces de dentro que no llevan a nada
    toc: list = field(default_factory=list)         # nombres del índice de navegación
    notes: str = ""                                 # texto de las notas, si el formato las guarda aparte
    pages: int = 0


def color(data):
    """Huella de una imagen que aguanta recompresión y cambio de tamaño."""
    with Image.open(io.BytesIO(data)) as image:
        return tuple(image.convert("RGB").resize((1, 1), Image.Resampling.BOX).getpixel((0, 0)))


def same_images(want, got, margin=12):
    """(cuántas siguen, ¿en orden?)."""
    left, order = list(enumerate(got)), []
    for image in want:
        found = min(left, key=lambda g: max(abs(a - b) for a, b in zip(image, g[1])), default=None)
        if found and max(abs(a - b) for a, b in zip(image, found[1])) <= margin:
            left.remove(found)
            order.append(found[0])
    return len(order), order == sorted(order)


class _Page(HTMLParser):
    def __init__(self, got, name, files):
        super().__init__(convert_charrefs=True)
        self.got, self.name, self.files, self.text, self.open = got, name, files, [], []
        self.head, self.marks, self.skip, self.refs, self.heading = True, [], 0, [], False

    def flush(self):
        line = " ".join("".join(self.text).split())
        self.text = []
        if line:
            self.got.paragraphs.append(line)
            if self.heading:
                self.got.headings.append(line)

    def handle_starttag(self, tag, attrs, closed=False):
        a = dict(attrs)
        if tag == "body":
            self.head = False
        if self.head:
            return
        if tag in BLOCKS:
            self.flush()
            self.heading = tag[0] == "h" and tag != "hr"
        if tag == "br":
            self.text.append(" ")
        if tag in ("img", "image"):
            src = a.get("src") or a.get("xlink:href") or a.get("href") or ""
            target = posixpath.normpath(posixpath.join(posixpath.dirname(self.name), unquote(src)))
            if target in self.files:
                try:
                    self.got.images.append(color(self.files[target]))
                except OSError:
                    self.got.broken.append(f"imagen ilegible: {target}")
            else:
                self.got.broken.append(f"imagen que falta: {src}")
        if tag == "a" and (href := a.get("href")):
            (self.got.links if re.match(r"\w+:", href) else self.refs).append(href)
        call = tag == "a" and "noteref" in (a.get("epub:type") or "") or tag in ("sup", "rt", "rp")
        if not closed and tag not in ("img", "image", "br", "hr", "col"):
            style = "i" if tag in ("i", "em") else "b" if tag in ("b", "strong") else ""
            self.open.append((tag, style, call))
            self.skip += call
            if style:
                self.marks.append((style, []))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs, closed=True)

    def handle_endtag(self, tag):
        if self.head or tag not in {t for t, _, _ in self.open}:
            return
        while self.open:
            name, style, call = self.open.pop()
            self.skip -= call
            if style:
                self.got.marks[style].append(" ".join("".join(self.marks.pop()[1]).split()))
            if name == tag:
                break
        if tag in BLOCKS:
            self.flush()
            self.heading = False

    def handle_data(self, data):
        if self.head or self.skip:
            return
        self.text.append(data)
        for _, words in self.marks:
            words.append(data)


def epub(path):
    got = Got()
    with zipfile.ZipFile(path) as z:
        files = {n: z.read(n) for n in z.namelist()}
    opf_path = re.search(rb'full-path="([^"]+)"', files["META-INF/container.xml"])[1].decode()
    opf, base = ET.fromstring(files[opf_path]), posixpath.dirname(opf_path)
    place = lambda href, where=base: posixpath.normpath(posixpath.join(where, unquote(href)))
    items = {i.get("id"): (place(i.get("href")), i.get("properties") or "", i.get("media-type")) for i in opf.iter("{http://www.idpf.org/2007/opf}item")}
    order = [items[i.get("idref")] for i in opf.iter("{http://www.idpf.org/2007/opf}itemref")]
    refs = []
    for name, kind, _ in order:
        text = files[name].decode("utf-8")
        if "nav" in kind.split() or re.search(r'epub:type="(cover|toc)"', text) or posixpath.basename(name).startswith("cover"):
            continue
        page = _Page(got, name, files)
        page.feed(text)
        page.flush()
        refs += [(name, r) for r in page.refs]
    for name, ref in refs:
        target, _, anchor = ref.partition("#")
        target = place(target, posixpath.dirname(name)) if target else name
        if target not in files or anchor and not re.search(rf'\b(?:id|name)="{re.escape(unquote(anchor))}"', files[target].decode("utf-8", "replace")):
            got.broken.append(f"{posixpath.basename(name)} → {ref}")
    nav = next((files[n].decode() for n, kind, _ in items.values() if "nav" in kind.split()), "")
    if nav := re.search(r'(?s)<nav\b[^>]*epub:type="toc".*?</nav>', nav):
        got.toc = [" ".join(re.sub(r"<[^>]+>", " ", t).split()) for t in re.findall(r"(?s)<a\b[^>]*>(.*?)</a>", nav[0])]
    elif ncx := next((files[n].decode() for n, _, kind in items.values() if kind == "application/x-dtbncx+xml"), ""):
        got.toc = [" ".join(t.split()) for t in re.findall(r"(?s)<navLabel>\s*<text>(.*?)</text>", ncx)]
    return got


def docx(path):
    got, cap = Got(), ""
    with zipfile.ZipFile(path) as z:
        files = {n: z.read(n) for n in z.namelist()}
    rels = {r.get("Id"): r for r in ET.fromstring(files["word/_rels/document.xml.rels"])}
    styles = {s.get(W + "styleId"): (s.find(W + "name").get(W + "val") or "").casefold()
              for s in ET.fromstring(files["word/styles.xml"]).iter(W + "style") if s.find(W + "name") is not None}
    document = ET.fromstring(files["word/document.xml"])
    for choice in list(document.iter(MC + "AlternateContent")):  # cada forma va dos veces: la de ahora y la de Word 2007
        for old in choice.findall(MC + "Fallback"):
            choice.remove(old)
    marks = {b.get(W + "name") for b in document.iter(W + "bookmarkStart")}
    toc = {id(p) for box in document.iter(W + "sdt") for p in box.iter(W + "p")}
    for p in document.iter(W + "p"):
        for blip in p.iter("{http://schemas.openxmlformats.org/drawingml/2006/main}blip"):
            got.images.append(color(files["word/" + rels[blip.get(R + "embed")].get("Target")]))
        words, last = [], ""
        inside = {id(r) for box in p.iter(W + "txbxContent") for r in box.iter(W + "r")}  # se leen con su propio párrafo
        for r in (r for r in p.iter(W + "r") if id(r) not in inside):
            line = "".join(t.text or "" if t.tag == W + "t" else " " for t in r if t.tag in (W + "t", W + "tab", W + "br"))
            look = r.find(W + "rPr")
            if look is not None and (v := look.find(W + "vertAlign")) is not None and v.get(W + "val") == "superscript":
                continue
            words.append(line)
            now = "".join(k for k in "ib" if look is not None and (m := look.find(W + k)) is not None and m.get(W + "val") not in ("0", "false"))
            for k in now:
                got.marks[k].append(got.marks[k].pop() + line if k in last and got.marks[k] else line)
            last = now
        for link in p.iter(W + "hyperlink"):
            if link.get(R + "id"):
                got.links.append(rels[link.get(R + "id")].get("Target"))
            elif link.get(W + "anchor") not in marks:
                got.broken.append(link.get(W + "anchor"))
        line = " ".join("".join(words).split())
        style = p.find(f"{W}pPr/{W}pStyle")
        name = styles.get(style.get(W + "val"), "") if style is not None else ""
        if id(p) in toc or name.startswith("toc"):
            if line:
                got.toc.append(line)
            continue
        frame = p.find(f"{W}pPr/{W}framePr")
        if frame is not None and frame.get(W + "dropCap"):
            cap = line
            continue
        line, cap = cap + line, ""
        if line:
            got.paragraphs.append(line)
            if name.startswith("heading"):
                got.headings.append(line)
    if "word/footnotes.xml" in files:
        got.notes = " ".join("".join(t.text or "" for t in p.iter(W + "t")) for p in ET.fromstring(files["word/footnotes.xml"]).iter(W + "p"))
    return got


def pdf(path, notes=()):
    """notes: el texto de las que se esperan; así una línea pequeña del pie se cuenta como nota y no como texto."""
    got, lines, small = Got(), [], []
    known = letters(" ".join(notes))
    with pymupdf.open(path) as doc:
        got.pages, got.toc = len(doc), [t for _, t, _ in doc.get_toc()]
        sizes = {}
        pages = [[line for b in page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_LIGATURES)["blocks"] for line in b.get("lines", ())] for page in doc]
        for line in (line for page in pages for line in page):
            for s in line["spans"]:
                sizes[round(s["size"], 1)] = sizes.get(round(s["size"], 1), 0) + len(s["text"])
        body = max(sizes, key=sizes.get, default=10)
        for page, found in zip(doc, pages):
            for image in page.get_image_info(xrefs=True):
                if image["width"] > 60 and image["xref"]:
                    got.images.append(color(doc.extract_image(image["xref"])["image"]))
            got.links += [link["uri"] for link in page.get_links() if link.get("uri")]
            got.broken += [str(link) for link in page.get_links() if link["kind"] == pymupdf.LINK_GOTO and not 0 <= link["page"] < len(doc)]
            rows = [line for line in found if any(s["text"].strip() for s in line["spans"])]
            folio = next((line for line in (max(rows, key=lambda r: r["bbox"][3], default=None), min(rows, key=lambda r: r["bbox"][1], default=None))
                          if line and re.fullmatch(r"\W*\d+\W*", "".join(s["text"] for s in line["spans"]))
                          and not page.rect.height * 0.1 < line["bbox"][1] < page.rect.height * 0.85), None)
            for line in rows:
                spans = [s for s in line["spans"] if not (s["flags"] & pymupdf.TEXT_FONT_SUPERSCRIPT or s["size"] < body * 0.75 and s["text"].strip().isdigit())]
                text = "".join(s["text"] for s in spans).strip()
                if not text or line is folio or notes and text in ("Notas", "Notes"):
                    continue
                for s in spans:
                    for k, on in (("i", s["flags"] & pymupdf.TEXT_FONT_ITALIC), ("b", s["flags"] & pymupdf.TEXT_FONT_BOLD)):
                        if on:
                            got.marks[k].append(s["text"].strip())
                plain = letters(re.sub(r"^\W*\d+\W*", "", text))
                if plain in known and (len(plain) > 14 or plain and spans[0]["size"] < body * 0.93):
                    small.append(text)
                else:
                    lines.append(text)
    got.notes = _joined(small)
    got.paragraphs = [_joined(lines)] if lines else []
    return got


def _joined(lines):
    """Las líneas seguidas, con las palabras partidas por un guion otra vez enteras."""
    return re.sub(r"(?<=\w)[-\xad‐]\n(?=\w)", "", "\n".join(lines)).replace("\n", " ")


def letters(text):
    """Solo lo que se lee: sin espacios ni signos y con las ligaduras deshechas. Los acentos se quedan."""
    return "".join(c for c in unicodedata.normalize("NFKC", text.replace("\xad", "")) if c.isalnum())


READ = {"epub": epub, "docx": docx, "pdf": pdf}
