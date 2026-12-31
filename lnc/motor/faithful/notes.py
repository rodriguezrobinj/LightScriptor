"""Notas de un EPUB de entrada, de «llamada que enlaza con otro párrafo» a la nota dentro del texto que usa la app: así Word,
HTML y Markdown las escriben como notas de verdad y no como un número pegado a la palabra y un párrafo suelto al final."""
import re
import zipfile
from dataclasses import replace
from pathlib import Path

from lnc.motor import convert
from lnc.motor.convert.epub_paths import zip_path as _resolve

from .markup import TOKEN, _attr, _fragment

LINK = re.compile(r"<a\b([^>]*)>((?:(?!</a>).)*)</a>", re.S)
CALL = re.compile(r"\W*(?:\d{1,4}|[ivxlc]{1,6}|[a-z])?\W*", re.I)  # «1», «[2]», «*», «(iv)»: lo que se lee en una llamada
OUTSIDE = re.compile(r"[a-z][a-z0-9+.-]*:", re.I)


def _spots(book, files):
    """{(archivo, id): bloque} de cada ancla de unos archivos: el bloque que la lleva dentro, o el que sigue."""
    found = {}
    with zipfile.ZipFile(book.origin) as z:
        for name, own in files.items():
            for m in TOKEN.finditer(convert.decode_xml(z.read(name))):
                if m[3] and (ident := _attr(m[3], "id")):
                    k = next((k for k in own if book.blocks[k].src[4] > m.start()), None)
                    if k is not None:
                        found.setdefault((name, ident), k)
    return found


def with_notes(book):
    """(copia del libro con cada nota dentro de su párrafo, bloques que ya no van aparte). Solo las seguras: la nota enlaza de
    vuelta con su llamada y ningún párrafo suelto la continúa; las demás se quedan como estaban."""
    files = {}
    for k, b in enumerate(book.blocks):
        if b.src and b.src[3] >= 0:
            files.setdefault(b.src[0], []).append(k)
    if not Path(book.origin).is_file() or not any("<a" in b.html for b in book.blocks):
        return book, set()
    for own in files.values():
        own.sort(key=lambda k: book.blocks[k].src[3])
    spots = _spots(book, files)

    def target(k, attrs):
        href, src = _attr(attrs, "href"), book.blocks[k].src
        return spots.get((_resolve(src[0], href), _fragment(href))) if src and "#" in href and not OUTSIDE.match(href) else None

    links = {k: [(m, to) for m in LINK.finditer(b.html) if (to := target(k, m[1])) not in (None, k)]
             for k, b in enumerate(book.blocks) if b.kind in ("p", "heading") and "<a" in b.html}
    # una nota es un párrafo que empieza o acaba con el enlace de vuelta y al que llama otro de antes con una cifra
    calls = {}
    for k, found in links.items():
        for m, to in found:
            if to > k and CALL.fullmatch(convert.TAGS.sub("", m[2])) and any(back == k for _, back in links.get(to, ())):
                calls.setdefault(to, k)
    notes = {}
    for to, k in calls.items():
        b = book.blocks[to]
        backs = [m for m, back in links[to] if back == k]
        text = b.html
        for m in reversed(backs):
            text = text[:m.start()] + text[m.end():]
        if b.kind == "p" and any(not convert.TAGS.sub("", b.html[:m.start()]).strip(" [(") or not convert.TAGS.sub("", b.html[m.end():]).strip()
                                 for m in backs):
            notes[to] = re.sub(r"^\s*(?:\d{1,4}\s*)?[.\])):]*\s+", "", text.strip() if text[:1].isspace() else " " + text.strip()).strip()
    for own in files.values():  # un párrafo detrás de una nota la continúa: sin ella se quedaría sin dueño
        for a, b in zip(own, own[1:]):
            if a in notes and b not in notes and book.blocks[b].kind == "p":
                for k in own:
                    notes.pop(k, None)
                break
    notes = {k: text for k, text in notes.items() if text}
    if not notes:
        return book, set()
    out, gone = replace(book, blocks=list(book.blocks)), set(notes)
    for k, found in links.items():
        if k not in notes and any(to in notes for _, to in found):
            text = book.blocks[k].html
            for m, to in reversed(found):
                if to in notes and CALL.fullmatch(convert.TAGS.sub("", m[2])):
                    # el <sup> puede ir fuera del enlace: la nota escribe el suyo
                    before, after = text[:m.start()], text[m.end():]
                    if before.endswith("<sup>") and after.startswith("</sup>"):
                        before, after = before[:-5], after[6:]
                    text = f'{before}<span class="nota">{notes[to]}</span>{after}'
            out.blocks[k] = replace(book.blocks[k], html=text)
    heads = [k for k, b in enumerate(book.blocks) if b.kind == "heading"]
    for k, end in zip(heads, [*heads[1:], len(book.blocks)]):  # «Notas», si no le queda ninguna
        if end > k + 1 and gone.issuperset(range(k + 1, end)):
            gone.add(k)
    return out, gone
