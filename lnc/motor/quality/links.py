"""Comprobación de enlaces internos rotos dentro del libro y del EPUB de entrada."""

import bisect
import collections
import html
import re
import zipfile
from urllib.parse import unquote

from lnc.motor.convert.epub_paths import zip_path
from lnc.motor.convert.markup import WORD_BOOKMARK, _plain

from .model import Issue, _cut
from .structure import active_chapters


# Con comillas dobles o simples, e id o xml:id (válidos en XHTML): con solo «id="…"» salían enlaces rotos falsos
_HREF = re.compile(r"""<a\b[^>]*?\bhref\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
_ID = re.compile(r"""(?<![\w:-])(?:xml:)?id\s*=\s*(?:"([^"]+)"|'([^']+)')""")


def _values(pattern, text):
    """Los valores de los atributos de pattern (_HREF o _ID) en text, con las comillas que lleven."""
    return [double or single for double, single in pattern.findall(text)]


_APP_ANCHOR = re.compile(r"titulo|lnc-.*")  # anclas que write_epub pone siempre (título del capítulo, notas)


def _origin_ids(origin):
    """{archivo: sus id} de los textos del EPUB de entrada: una nota en otro archivo («notas.xhtml#n1») no es un
    bloque del libro, pero existe."""
    try:
        with zipfile.ZipFile(origin) as z:
            return {name: set(_values(_ID, z.read(name).decode("utf-8", "replace"))) for name in z.namelist()
                    if name.lower().endswith((".xhtml", ".html", ".htm"))}
    except (OSError, zipfile.BadZipFile):
        return {}


def broken_links(book, titles=None, chapters=None):
    """Enlaces internos que no llegan: «lnc:cap:Título» de un capítulo que ya no se llama así (renombrado o unido)
    y «#id» que no está en su archivo del EPUB. En el EPUB salían a «#» o a ninguna parte. chapters: los que salen en el
    libro (active_chapters)."""
    blocks = book.blocks
    hrefs = [(k, h) for k, b in enumerate(blocks) if "href" in b.html for h in _values(_HREF, b.html)]
    if not hrefs:
        return []
    heads = active_chapters(book, chapters)
    names = set(titles) if titles is not None else {_plain(blocks[k]).strip() for k in heads}
    # El archivo del EPUB de cada bloque: el suyo en un EPUB de entrada; con un PDF, uno por capítulo
    file_of = ((lambda k: blocks[k].src[0] if blocks[k].src else "") if book.origin
               else (lambda k: bisect.bisect_right(heads, k)))
    ids = collections.defaultdict(set)
    for k, b in enumerate(blocks):
        ids[file_of(k)].update(_values(_ID, b.html + b.opening))
    files = _origin_ids(book.origin) if book.origin and any("#" in h for _, h in hrefs) else {}
    for name, found_ids in files.items():
        ids[name] |= found_ids
    found = []
    for k, href in hrefs:
        href = html.unescape(href)
        if href.startswith("lnc:cap:"):
            target = unquote(href[8:])
            if target in names:
                continue
            what, shown = f"el capítulo «{target}», que ya no hay con ese título", f"lnc:cap:{target}"
        elif "#" in href and not re.match(r"[a-z][\w+.-]*:", href, re.I):  # http:, mailto:… no son del libro
            path, _, anchor = href.partition("#")
            anchor = unquote(anchor)
            if not anchor or _APP_ANCHOR.fullmatch(anchor):
                continue
            if path:  # otro archivo: solo se sabe en un EPUB de entrada (con un PDF, los nombres los pone write_epub)
                if not book.origin or not blocks[k].src:
                    continue
                where = zip_path(blocks[k].src[0], path)
                if where not in files:
                    continue  # imagen, archivo sin leer…: lo mira check_epub
            elif anchor.startswith(WORD_BOOKMARK) and not book.origin:
                if any(anchor in there for there in ids.values()):  # write_epub pone el archivo de otro capítulo
                    continue
                where = file_of(k)
            else:
                where = file_of(k)
            sub = re.fullmatch(r"t(\d+)", anchor)  # subtítulo: write_epub le pone t y el número de su bloque
            if anchor in ids[where] or (sub and int(sub[1]) < len(blocks) and blocks[int(sub[1])].kind == "heading"
                                        and file_of(int(sub[1])) == where):
                continue
            what, shown = f"«#{anchor}», que no está en {'ese archivo' if path else 'su capítulo'}", f"#{anchor}"
        else:
            continue
        plain = _plain(blocks[k])
        found.append(Issue("broken-link", k, blocks[k].page, "Revisar", "Enlace interno roto",
                           f"El enlace va a {what}: en el EPUB no lleva a ninguna parte. Pasa al renombrar o unir "
                           "capítulos, o al borrar el párrafo de destino.",
                           "Ábrelo con «Editar texto…» (tecla E), elige el enlace y, en Insertar → Enlace, ponle "
                           "otro capítulo de la lista o quítalo.", _cut(plain), text=shown))
    return found
