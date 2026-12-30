"""EPUB 3 con Media Overlays: el EPUB del libro, con su audio dentro y un SMIL por página que dice qué párrafo suena en cada momento."""
import difflib
import html
import os
import posixpath
import re
import tempfile
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from xml.sax.saxutils import quoteattr

from .chapters import seconds
from .files import BITRATE, _run
from .voices import VoiceError

ACTIVE = "-epub-media-overlay-active"
READ = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li"}
CSS = f"\n.{ACTIVE} {{ background-color: rgba(255, 213, 79, .45); }}\n"


def _key(text):
    return "".join(re.findall(r"[^\W_]+", html.unescape(text))).casefold()


class _Page(HTMLParser):
    """[(posición de la etiqueta, texto, id o "")] de lo que se lee en una página."""

    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.lines = [0]
        for line in text.splitlines(keepends=True):
            self.lines.append(self.lines[-1] + len(line))
        self.found, self.open, self.silent = [], [], 0
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        if tag in ("rt", "rp", "script", "style"):
            self.silent += 1
        if tag in READ:
            line, column = self.getpos()
            self.open.append([tag, self.lines[line - 1] + column, [], dict(attrs).get("id") or ""])

    def handle_startendtag(self, tag, attrs):
        pass

    def handle_endtag(self, tag):
        if tag in ("rt", "rp", "script", "style"):
            self.silent -= 1
        if self.open and self.open[-1][0] == tag:
            _, at, text, ident = self.open.pop()
            self.found.append((at, "".join(text), ident))

    def handle_data(self, data):
        if self.open and not self.silent:
            self.open[-1][2].append(data)


def _attribute(tag, name):
    found = re.search(rf'\s{name}\s*=\s*(["\'])(.*?)\1', tag)
    return html.unescape(found[2]) if found else ""


def _clock(value):
    return f"{int(value // 3600)}:{int(value % 3600 // 60):02}:{value % 60:06.3f}"


def write_epub(source, out, chapters, texts, meta):
    """Escribe en out el EPUB source con el audio de chapters ([(título, WAV, horas)]). texts: {párrafo: texto}. Devuelve
    [aviso]: los párrafos que no se encontraron en el libro suenan igual al final del anterior, pero no se iluminan."""
    with zipfile.ZipFile(source) as z:
        files = {name: z.read(name) for name in z.namelist()}
    opf = re.search(r'full-path="([^"]+)"', files["META-INF/container.xml"].decode("utf-8"))[1]
    package, base = files[opf].decode("utf-8"), posixpath.dirname(opf)
    if not re.search(r'<package[^>]*version="3', package):
        raise VoiceError("El EPUB con audio tiene que ser EPUB 3: desactiva «EPUB 2» en las opciones.")
    path = lambda href: posixpath.normpath(posixpath.join(base, href))  # noqa: E731
    items = {_attribute(tag, "id"): tag for tag in re.findall(r"<item\s[^>]*>", package)}
    order = [ident for tag in re.findall(r"<itemref\s[^>]*>", package) if (ident := _attribute(tag, "idref")) in items
             and "nav" not in _attribute(items[ident], "properties").split()]

    # Cada párrafo leído, con el elemento del libro que dice lo mismo
    pages = {ident: files[path(_attribute(items[ident], "href"))].decode("utf-8") for ident in order}
    places = [(ident, at, _key(text), mark) for ident in order if 'epub:type="toc"' not in pages[ident] for at, text, mark in _Page(pages[ident]).found]
    places = [p for p in places if p[2]]
    spoken = [(n, block, start, end) for n, (_, _, times) in enumerate(chapters) for block, start, end in times]
    pairs = [(places[i + k], spoken[j + k]) for i, j, size in difflib.SequenceMatcher(
        None, [p[2] for p in places], [_key(texts.get(s[1], "")) for s in spoken], False).get_matching_blocks() for k in range(size)]
    if not pairs:
        raise VoiceError("Ningún párrafo del audio está en el EPUB: vuelve a grabarlo con el libro como está ahora.")

    added, marks, total = [], {}, 0.0
    lengths = [seconds(wav) for _, wav, _ in chapters]
    bodies = {}
    for n, ((ident, at, _, mark), (chapter, _, start, end)) in enumerate(pairs):
        after = pairs[n + 1][1] if n + 1 < len(pairs) else None
        # hasta que empieza el siguiente: el silencio y lo que no se encontró van con él, y el lector no salta
        end = max(end, after[2]) if after and after[0] == chapter else lengths[chapter]
        if not mark:
            mark = f"audio-{n + 1}"
            marks.setdefault(ident, []).append((at, mark))
        page = posixpath.basename(_attribute(items[ident], "href"))
        bodies.setdefault(ident, []).append(
            (end - start, f'<par id="p{n + 1}"><text src={quoteattr(f"../{_attribute(items[ident], "href")}#{mark}")}/><audio src="../audio/{chapter + 1:03}.mp3" '
             f'clipBegin="{_clock(start)}" clipEnd="{_clock(end)}"/></par>', page))
    for ident, found in marks.items():
        text = pages[ident]
        for at, mark in sorted(found, reverse=True):
            cut = at + re.match(r"<[\w:]+", text[at:]).end()
            text = f'{text[:cut]} id="{mark}"{text[cut:]}'
        files[path(_attribute(items[ident], "href"))] = text.encode("utf-8")
    metas = []
    for n, (ident, pars) in enumerate(bodies.items(), 1):
        length = sum(p[0] for p in pars)
        total += length
        href = _attribute(items[ident], "href")
        files[path(f"smil/{n:03}.smil")] = (
            '<?xml version="1.0" encoding="utf-8"?>\n<smil xmlns="http://www.w3.org/ns/SMIL" xmlns:epub="http://www.idpf.org/2007/ops" version="3.0">'
            f'<body><seq id="s{n}" epub:textref={quoteattr("../" + href)} epub:type="bodymatter chapter">\n' + "\n".join(p[1] for p in pars)
            + "\n</seq></body></smil>\n").encode("utf-8")
        added.append(f'<item id="smil-{n}" href="smil/{n:03}.smil" media-type="application/smil+xml"/>')
        metas.append(f'<meta property="media:duration" refines="#smil-{n}">{_clock(length)}</meta>')
        package = package.replace(items[ident], re.sub(r"\s*/?>$", f' media-overlay="smil-{n}"/>', items[ident]))
    used = sorted({chapter for _, (chapter, *_) in pairs})
    added += [f'<item id="audio-{n + 1}" href="audio/{n + 1:03}.mp3" media-type="audio/mpeg"/>' for n in used]
    metas += [f'<meta property="media:duration">{_clock(total)}</meta>', f'<meta property="media:active-class">{ACTIVE}</meta>']
    if meta.get("narrator"):
        metas.append(f'<meta property="media:narrator">{html.escape(meta["narrator"], quote=False)}</meta>')
    package = package.replace("</manifest>", "\n".join(added) + "\n</manifest>").replace("</metadata>", "\n".join(metas) + "\n</metadata>")
    files[opf] = package.encode("utf-8")
    for name in files:
        if name.endswith(".css"):
            files[name] += CSS.encode("utf-8")
    out = Path(out)
    part = out.with_name(out.name + ".tmp")
    with tempfile.TemporaryDirectory(prefix="lnepub-overlay-") as temp:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("mimetype", files.pop("mimetype", b"application/epub+zip"), zipfile.ZIP_STORED)
            for name, data in files.items():
                z.writestr(name, data)
            for n in used:
                sound = Path(temp) / f"{n + 1:03}.mp3"
                _run("ffmpeg", "-y", "-i", chapters[n][1], "-c:a", "libmp3lame", "-b:a", BITRATE, sound)
                z.write(sound, path(f"audio/{sound.name}"), zipfile.ZIP_STORED)
    os.replace(part, out)
    lost = len(spoken) - len(pairs)
    return [f"{lost} de {len(spoken)} párrafos suenan sin iluminarse: no se encontraron tal cual en el EPUB."] if lost else []
