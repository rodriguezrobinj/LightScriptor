"""Escritura del EPUB con parches sobre el contenido original."""
import copy
import functools
import html
import posixpath
import re
import urllib.parse
import zipfile

from lnc.motor import artwork, convert
from lnc.motor.design.compile_css import degrade, faithful_css
from lnc.util import registro

from .markup import (
    HEADINGS, LOOSE, OPENING_TAG, TOKEN, _add_class, _anchor_ids, _attr, _descendants, _fragment, _rel, _resolve, _set_attr,
    _start_tag, _with_css, _without_attr, _without_ids, parse, read_tree,
    restore_emphasis, shell_span,
)
from .opf import _own_opf, _patch_opf
from .reader import (
    HORIZONTAL_CSS, _cover_path, _image_ref, _member, _readable, _turned, decode_xml, package, xml_to_utf8,
)

# ---------------------------------------------------------------- escritura

ORIGINAL = convert.ORIGINAL  # estilo y separador: el aspecto del EPUB de entrada, sin tocar su CSS
LNC = "lnc"  # carpeta junto al OPF con lo que añade la app: páginas, hoja de estilo, imágenes y fuentes
NOTE_NS = 'xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"'
XMLNS = re.compile(r"""\sxmlns:[\w.-]+\s*=\s*(?:"[^"]*"|'[^']*')""")


def _retitle(inner, title):
    """Contenido de un título renombrado: «Número: Nombre» en dos líneas, cada parte en la suya, si el título original
    las tenía (<br/>); si no, el texto nuevo tal cual."""
    parts = re.split(r"(<br\b[^>]*>)", inner)
    m = re.match(r"(.+?)\s*:\s*(.+)", title)
    if m and len(parts) == 3:
        return _swap_text(parts[0], m[1]) + parts[1] + _swap_text(parts[2], m[2])
    return html.escape(title, quote=False)


def _swap_text(fragment, text):
    """fragment con su texto cambiado por text y sus etiquetas tal cual (el texto va en el primer hueco con letras)."""
    pieces = re.split(r"(<[^>]+>)", fragment)
    done = False
    for n, piece in enumerate(pieces):
        if not piece.startswith("<") and piece.strip():
            pieces[n] = "" if done else html.escape(text, quote=False)
            done = True
    return "".join(pieces) if done else html.escape(text, quote=False)


# Cada elemento de lista del editor va en su propia lista, con una marca de su estilo tras el cierre: las seguidas del
# mismo estilo se juntan en una (la numeración sigue) y las marcas que quedan se quitan
LIST_JOIN = re.compile(r'</(ul|ol)><!--lnc-lista ([\w-]+)-->\s*<\1 class="lista" style="list-style-type: \2">')
LIST_MARK = re.compile(r"<!--lnc-lista [\w-]+-->")


def _cut_tree(text, container, remove, rename, missing=lambda href: False):
    """Quita de un índice (nav o toc.ncx) las entradas (li, navPoint) que llevan a un archivo de remove y cambia el
    nombre de las que llevan a un archivo de rename ({archivo: nombre}). remove(href) y rename(href) resuelven.
    missing(href): su ancla ya no está (la marca de página de un párrafo borrado en el editor): la entrada se quita,
    o, si lleva otras dentro, va al archivo; si no, el enlace quedaba roto."""
    root = parse(text, container)
    if root is None:
        return text
    edits = []  # (inicio, fin, texto nuevo)

    def walk(node):
        for child in node.children:
            if child.tag in ("li", "navpoint"):
                link = next((n for n in _descendants(child) if n.tag in ("a", "content")), None)
                href = (_attr(link.attrs, "href") or _attr(link.attrs, "src")) if link else ""
                if href and remove(href):
                    edits.append((child.start, child.end, ""))
                    continue
                if href and "#" in href and missing(href):
                    if not any(n.tag in ("li", "navpoint") for n in _descendants(child)):
                        edits.append((child.start, child.end, ""))
                        continue
                    opening = text[link.start:link.inner]
                    edits.append((link.start, link.inner, opening.replace(href, href.partition("#")[0])))
                name = rename(href) if href and "#" not in href else None
                label = next((n for n in _descendants(child) if n.tag in ("a", "text")), None) if name else None
                if label is not None:
                    edits.append((label.inner, label.inner_end, html.escape(name, quote=False)))
            walk(child)

    walk(root)
    for start, end, new in sorted(edits, reverse=True):
        text = text[:start] + new + text[end:]
    # una lista sin entradas no vale en el nav (la de un subtítulo quitado)
    return re.sub(r"\s*<ol\b[^>]*>\s*</ol>", "", text) if edits else text


def _inject_subtitles(text, is_nav, toc_path, sep_subtitles):
    """Pone los separadores marcados como subtítulo en nav.xhtml o toc.ncx, bajo su capítulo. Uno que ya tiene su
    entrada (un EPUB hecho por la app, vuelto a abrir) solo toma el nombre de ahora: no se duplica."""
    root = parse(text, "body" if is_nav else "navMap")
    if root is None or not sep_subtitles:
        return text
    titles = {(target, anchor): title for target, subs in sep_subtitles.items() for anchor, title in subs}
    edits, used, have = [], set(), set()
    play = max((int(m) for m in re.findall(r'playOrder="(\d+)"', text)), default=0)
    counter = 0

    def entries(node):
        """(entrada, su href) del índice, sin landmarks ni page-list: solo el nav de tipo toc."""
        for child in node.children:
            if child.tag == "nav" and "toc" not in _attr(child.attrs, "type").split():
                continue
            if child.tag in ("li", "navpoint"):
                link = next((n for n in _descendants(child) if n.tag in ("a", "content")), None)
                yield child, (_attr(link.attrs, "href") or _attr(link.attrs, "src")) if link else ""
            yield from entries(child)

    for child, href in entries(root):  # las que ya están: con el nombre de ahora
        key = (_resolve(toc_path, href), _fragment(href)) if "#" in href else None
        if key in titles and key not in have:
            have.add(key)
            label = next((n for n in _descendants(child) if n.tag in ("a", "text")), None)
            if label is not None:
                edits.append((label.inner, label.inner_end, titles[key]))
    for child, href in entries(root):  # las que faltan: bajo la entrada de su capítulo
        if not href or "#" in href:
            continue
        target = _resolve(toc_path, href)
        subs = [(a, title) for a, title in sep_subtitles.get(target, ()) if (target, a) not in have]
        if not subs or target in used:
            continue
        used.add(target)
        rel = _rel(toc_path, target)
        if is_nav:
            items_html = "".join(f'<li><a href="{rel}#{anchor}">{title}</a></li>' for anchor, title in subs)
            sub_ol = next((c for c in child.children if c.tag == "ol"), None)
            if sub_ol is not None:
                edits.append((sub_ol.inner_end, sub_ol.inner_end, items_html))
            else:
                edits.append((child.inner_end, child.inner_end, f"<ol>{items_html}</ol>"))
        else:
            points = []
            for anchor, title in subs:
                play += 1
                counter += 1
                points.append(f'<navPoint id="lnc-sub-np-{counter}" playOrder="{play}">'
                              f'<navLabel><text>{title}</text></navLabel>'
                              f'<content src="{rel}#{anchor}"/></navPoint>')
            edits.append((child.inner_end, child.inner_end, "".join(points)))
    for start, end, extra in sorted(edits, reverse=True):
        text = text[:start] + extra + text[end:]
    return text


@registro.timed
def write_faithful(book, chapters, out_path, lang="es", removed=(), typography=False, style=ORIGINAL, contents=False,
                   separator=ORIGINAL, shrink=False, replacements=(), credits=False, gray=False, breaks=(), trim=False,
                   font="", reading=False, kepub=False, hyphenate=False, alts=None, progress=None, fit=None,
                   whole_words=False, css_extra="", synopsis=False, title_image=None, logo="", endnotes=False,
                   note_style="1", heading_font="", box_style="Sencillo", horizontal=True, preview=False,
                   separator_icon="", separator_color="", stamp=False, indent_all=False, title_style="Según el estilo",
                   toc_style="Clásico", toc_subtitles=True, toc_title="Contenido",
                   toc_nav_subtitles="Igual que la página", toc_heading_align="Según el diseño",
                   toc_sub_layout="Según el diseño", toc_sub_style="Según el diseño",
                   toc_reading_format="Junto al título", toc_reading_total=False,
                   toc_inc_synopsis=False, toc_inc_credits=False, toc_inc_front_imgs=True, toc_inc_notes=False,
                   full_page=False, template=None, subset_fonts=None, target="epub3", size_budget_mb=0,
                   title_cover=True):
    """Escribe el libro leído por read_epub copiando su EPUB original (book.origin) y parcheando solo lo que cambió:
    un XHTML sin cambios sale con los mismos bytes. Mismas opciones que convert.write_epub; style, font y separator
    con ORIGINAL (o vacíos) dejan el aspecto del original; indent_all no: su CSS es suyo. full_page no se usa
    (shortcut: las ilustraciones quedan donde las puso el original; partir sus XHTML si se pide para EPUB de entrada).
    stamp: como en write_epub, cada elemento con data-lnc.
    target: destino de compatibilidad CSS (design.TARGETS); solo degrada las hojas añadidas por la app, jamás el
    CSS original del EPUB ni css_overrides."""
    rules = convert._rules(replacements)
    separator = convert.separator_choice(separator)  # «Original del PDF» de antes: el adorno como icono
    sep_color = convert.separator_color_value(separator_color)
    hyphenate = hyphenate and not whole_words and lang.split("-")[0].lower() == "es"
    note_mark = convert.NOTE_STYLES.get(note_style, "{}").format
    limit = convert.SHRINK if shrink is True else int(shrink or 0)
    skip, titles, breaks = convert.skipped(book, chapters, removed), dict(chapters), set(breaks)

    def fix(s):
        s = convert._replace(s, rules) if rules else s
        s = convert._typography(s, True) if typography else s
        return convert._hyphenate(s) if hyphenate else s

    with zipfile.ZipFile(book.origin) as z:
        names = list(dict.fromkeys(z.namelist()))
        opf_path, opf, items, order, ncx_id = package(z)
        old_opf = not opf.get("version", "").startswith("3")  # EPUB 2: su XHTML no conoce role, aria ni epub:type
        backlink = "" if old_opf else ' role="doc-backlink"'
        root_dir = posixpath.dirname(opf_path)
        # La numeración identifica las entradas añadidas en exportaciones anteriores.
        own_paths = {path for ident, (path, _, _) in items.items() if re.fullmatch(r"lnc-\d+", ident)}
        foreign_dirs = {posixpath.relpath(path, root_dir or ".").split("/", 1)[0]
                        for path in set(names) | {p for p, _, _ in items.values()}
                        if path not in own_paths and not path.endswith("/")}
        folder, suffix = LNC, 1
        while folder in foreign_dirs:
            suffix += 1
            folder = f"{LNC}-{suffix}"
        lnc = posixpath.join(root_dir, folder)
        kinds = {path: kind for path, kind, _ in items.values()}
        nav_path = next((p for p, kind, props in items.values() if "nav" in props.split()), None)
        spine = [items[i][0] for i in order]
        originals = {}  # archivo -> texto original

        def source(name):
            if name not in originals:
                originals[name] = decode_xml(z.read(name))
            return originals[name]

        # Archivos con bloques en el original: los que read_epub convirtió en secciones
        spans, trees, starts, loose = {}, {}, {}, {}
        for b in book.blocks:
            if b.src:
                starts.setdefault(b.src[0], set()).add(b.src[3])
        for name in spine:
            if "html" in kinds.get(name, "") and name in names and name != nav_path:
                _, found = trees[name] = read_tree(source(name), starts.get(name, ()))
                loose[name] = {node.start for node in found if node.tag == LOOSE}
                # Los SVG que el lector no puede representar quedan entre los bloques editables.
                editable = [node for node in found if node.tag != "svg" or _image_ref(name, node) in names]
                if editable:
                    spans[name] = editable
        first = next(iter(spans), None)
        # Bloque nuevo (sin elemento) al principio de una sección: va a su archivo, no al de la anterior. Unir el
        # título con su primer párrafo lo mandaba al final del prólogo, y con él el ancla de la nota
        cuts, ahead, coming = set(book.candidates) | {k for k, _ in chapters}, {}, None
        for k in range(len(book.blocks) - 1, -1, -1):
            src_ = book.blocks[k].src
            coming = src_[0] if src_ and src_[0] in spans else coming
            ahead[k] = coming
            coming = None if k in cuts else coming
        per_file, file_order, current, fresh = {}, [], None, True
        for k, b in enumerate(book.blocks):
            fresh = fresh or k in cuts
            if b.src and b.src[0] in spans:
                name, fresh = b.src[0], False
            else:
                name = (ahead[k] if fresh else None) or current or first
            current = name
            if name not in per_file:
                per_file[name] = []
                file_order.append(name)
            if k not in skip and not (b.kind == "image" and not b.keep):
                per_file[name].append((k, b))
        gone = {name for name in spans if not any(b.src[3:4] != (-1,) for _, b in per_file.get(name, []))}

        added, new_items = {}, []  # ruta del zip -> bytes; (id, ruta, media-type) que van al manifiesto
        all_notes, counter = [], [0]
        item_ids, next_id = {element.get("id") for element in opf.iter()}, 1

        def add(path, data, media):
            nonlocal next_id
            if path not in added and path not in kinds:
                while f"lnc-{next_id}" in item_ids:
                    next_id += 1
                new_items.append((f"lnc-{next_id}", path, media))
                next_id += 1
            added[path] = data
            return path

        def picture(data, base, alt):
            """Ilustración nueva (añadida, cambiada o partida en dos): archivo en lnc/ y su <img>."""
            ext = convert.image_extension(data)
            path = add(f"{lnc}/img-{convert.image_key(data)}.{ext}", data, convert.IMAGE_MEDIA[ext])
            return f'<img src="{_rel(base, path)}" alt="{html.escape(alt)}"/>'

        def notes_in(new, base, notes):
            def ref(m):
                counter[0] += 1
                n = counter[0]
                (all_notes if endnotes else notes).append((n, m[1], base))
                target = _rel(base, f"{lnc}/notas.xhtml") if endnotes else ""
                kind = "" if old_opf else f' epub:type="noteref" role="doc-noteref" {NOTE_NS}'
                return (f'<a href="{target}#lnc-nota{n}" id="lnc-ref{n}"{kind}>'
                        f'<sup>{note_mark(n)}</sup></a>')
            return convert.NOTE.sub(ref, new)

        def rebreak(b, original):
            if convert.is_rule(b):  # una raya <hr> no es un separador: ninguna opción la cambia
                return "<hr/>"
            # el dibujo solía ir dentro de un párrafo, y ahí no cabe otro: lo mismo con un <span>
            tag, shown = ("span", "display: block; ") if original and b.tag in ("img", "svg") else ("p", "")
            cls = ' class="lnc-sep-color"' if sep_color else ""
            color_decl = f"; color: {sep_color}" if sep_color else ""
            icon = separator_icon if separator == "Icono propio" else (
                convert.trace_svg(b.image) if separator == "Icono del original" and b.image else "")
            if icon:  # SVG en el texto, del color de la letra (o el elegido en sep_color)
                return (f'<{tag}{cls} style="{shown}text-align: center; text-indent: 0; margin: 1em 0{color_decl}">'
                        f'{convert.icon_html(icon, color=sep_color, epub2=old_opf)}</{tag}>')
            if separator == "Línea":
                if shown:
                    return (f'<span{cls} style="{shown}border-top: 1px solid {sep_color or "currentColor"}; '
                            'width: 33%; margin: 1.2em auto"></span>')
                if sep_color:
                    return f'<hr{cls} style="border: 0; border-top: 1px solid {sep_color}; width: 33%; margin: 1.2em auto"/>'
                return "<hr/>"
            if separator == "Espacio en blanco":
                return f'<{tag} style="{shown}margin: 1.5em 0; text-indent: 0">&#160;</{tag}>'
            symbol = (html.escape(separator, quote=False)
                      if separator not in (ORIGINAL, "Imagen del original", "Según el estilo", "", "Icono propio",
                                           "Icono del original") else b.html or "* * *")
            symbol = convert._single_line_separator(symbol) or "* * *"
            size = convert._separator_font_size(symbol, style)
            font = f"; font-size: {size}" if size else ""
            return (f'<{tag}{cls} style="{shown}text-align: center; text-indent: 0; margin: 1em 0; white-space: nowrap; '
                    f'overflow: hidden; overflow-wrap: normal; word-wrap: normal{font}{color_decl}">{symbol}</{tag}>')

        def render(k, b, base, notes, original, duplicate, table):
            """XHTML del bloque; la primera aparición conserva sus anclas aunque se mueva."""
            if k in table:
                return table[k]
            alt = (alts or {}).get(convert.image_key(b.image)) if b.kind == "image" and b.image else None
            if b.kind == "image":
                if original:
                    raw = source(base)[b.src[3]:b.src[4]]
                    if b.layout:
                        return "".join(f'<div style="text-align: center; page-break-before: always">'
                                       f'{picture(part, base, alt or "")}</div>' for part in convert._spread(b.image, b.layout))
                    if b.ref and b.ref in names and b.image != _member(z, b.ref):  # «Cambiar ilustración»
                        ext = convert.image_extension(b.image)
                        path = add(f"{lnc}/img-{convert.image_key(b.image)}.{ext}", b.image, convert.IMAGE_MEDIA[ext])
                        raw = re.sub(r"((?:src|href)\s*=\s*\")[^\"]*(\")", lambda m: m[1] + _rel(base, path) + m[2], raw)
                    if alt:
                        raw = re.sub(r"<img\b[^>]*>", lambda m: _set_attr(m[0], "alt", alt), raw, count=1)
                    if b.align == "center":
                        # La imagen original puede estar dentro de un <p>, donde no cabe otro <div>.
                        raw = f'<span class="img img-center">{raw}</span>'
                    elif b.align in ("left", "right", "justify"):
                        raw = f'<div class="img img-{b.align}">{raw}</div>'
                    if preview:  # en la vista previa, sola en su página: ni texto ni otra ilustración al lado. Dentro
                        # de <section> o <figure> MuPDF no hace caso de page-break-before: un bloque vacío que salta
                        # después; la página en blanco que deja al empezar un archivo no se enseña (App.preview_epub)
                        # (sellada, la pestaña EPUB del editor: sin el vacío, que se llevaba el sello)
                        return (("" if stamp else '<div style="page-break-after: always"></div>')
                                + f'<div style="page-break-after: always">{raw}</div>')
                    return raw
                cls = f' class="img img-{b.align}"' if b.align in convert.IMAGE_ALIGNS else ""
                align_css = "" if cls else "text-align: center; "
                return "".join(f'<div{cls} style="{align_css}page-break-before: always; page-break-after: always">'
                               f'{picture(part, base, alt or "")}</div>'
                               for part in (convert._spread(b.image, b.layout) if b.layout else [b.image]) if part)
            if b.kind == "break" or k in breaks:
                if original and b.kind == "break" and (convert.is_rule(b)
                                                  or separator in (ORIGINAL, "Imagen del original", "Según el estilo", "")
                                                  or separator == "Icono del original" and not b.image):
                    piece = source(base)[b.src[3]:b.src[4]]
                    if sep_color and not convert.is_rule(b):
                        m_open = re.match(r"<([a-zA-Z][\w:.-]*)\b[^>]*>", piece)
                        if m_open:
                            decl = f"border-color: {sep_color}; color: {sep_color}" if m_open[1].lower() == "hr" else f"color: {sep_color}"
                            piece = _add_class(_with_css(m_open[0], decl), "lnc-sep-color") + piece[m_open.end():]
                        if 'fill="currentColor"' in piece:
                            piece = piece.replace('fill="currentColor"', f'fill="{sep_color}"')
                else:
                    piece = rebreak(b, original and b.kind == "break")
                m_open = re.match(r"<[a-zA-Z][\w:.-]*\b[^>]*>", piece)
                existing = _attr(m_open[0], "id") if m_open else ""
                if m_open and not existing and original and b.kind == "break":  # rehecho: con el id del original, que
                    first = re.match(r"<[a-zA-Z][\w:.-]*\b[^>]*>", source(base)[b.src[3]:b.src[4]])  # el índice
                    if existing := (_attr(first[0], "id") if first else ""):  # o un enlace pueden llevar a él
                        piece = _set_attr(m_open[0], "id", existing) + piece[m_open.end():]
                        m_open = re.match(r"<[a-zA-Z][\w:.-]*\b[^>]*>", piece)
                if b.kind == "break" and not convert.is_rule(b) and b.title:
                    anchor = existing or f"lnc-sub-{k}"
                    if m_open and not existing:
                        piece = _set_attr(m_open[0], "id", anchor) + piece[m_open.end():]
                    sep_subtitles.setdefault(base, []).append((anchor, fix(html.escape(b.title, quote=False))))
                    sep_rows.append((k, base, anchor, sep_subtitles[base][-1][1]))
                elif b.kind == "break" and not convert.is_rule(b) and existing:
                    sep_plain.add((base, existing))  # ya no es subtítulo: su entrada del índice se quita
                return piece
            new = fix(b.html)
            if b.kind == "heading" and k in titles and b.title and titles[k] != b.title:
                new = _retitle(new, titles[k])
            if b.src and b.src[3] >= 0 and new != b.orig:
                new = restore_emphasis(new, source(b.src[0])[b.src[1]:b.src[2]])
            if duplicate:
                new = _without_ids(new)
            new = notes_in(new, base, notes)
            if b.src and b.src[3] >= 0:
                text = source(b.src[0])
                name, i0, i1, o0, o1 = b.src
                if o0 in loose[name]:  # texto suelto junto a una lista: sin etiqueta; lo puesto en la cinta va dentro
                    if new == b.orig and not b.opening and not b.align:
                        return _without_ids(text[o0:o1]) if duplicate else text[o0:o1]
                    if b.opening or b.align:
                        first = b.opening or "<p>"
                        first, last, before, after = shape(b, first, f"</{OPENING_TAG.match(first)[1]}>")
                        new = before + first + new + last + after
                    return text[o0:i0] + new + text[i1:o1]
                start = TOKEN.match(text, o0)[0]
                retag = b.opening and _start_tag(b.opening) != _start_tag(start)  # estilo cambiado en el editor
                shaped = b.kind == "p" and bool(b.align)  # lista, recuadro o alineación puestos con la cinta
                if new == b.orig and not retag and not shaped:
                    raw = text[o0:o1]
                    return _without_ids(raw) if duplicate else raw
                opening, closing = (b.opening if retag else start), text[i1:o1]
                prefix = text[o0 + len(start):i0]
                if duplicate:
                    opening, prefix, closing = map(_without_ids, (opening, prefix, closing))
                if not convert.OPENING.match(_start_tag(start)):  # <td>, <figcaption>, <a>…: su etiqueta no se cambia
                    if retag or shaped:  # lo puesto en la cinta va dentro
                        first = b.opening if retag else "<p>"
                        first, last, before, after = shape(b, first, f"</{OPENING_TAG.match(first)[1]}>")
                        new = before + first + new + last + after
                    if convert.line_element(_start_tag(start))[0] and (retag or not b.opening):  # va en el texto editado
                        alone = parse(f"<body>{new}</body>")
                        new = new if len(alone.children) == 1 and not alone.text else f"<p>{new}</p>"  # sin su <a>
                        return prefix + new + re.sub(r"</[\w:.-]+>\s*$", "", closing)
                    return (_without_ids(start) if duplicate else start) + prefix + new + closing
                if retag:  # otra etiqueta (p -> h3): también el cierre
                    closing = re.sub(r"</[\w:.-]+>\s*$", f"</{OPENING_TAG.match(b.opening)[1]}>", closing)
                if b.kind == "heading" and k in titles and titles[k] != b.title and re.search(r"\stitle=", opening):
                    opening = _set_attr(opening, "title", titles[k])
                if shaped:  # antes se escribía el elemento de siempre: la lista o el recuadro no llegaban al EPUB
                    opening, closing, before, after = shape(b, opening, closing)
                    return before + opening + prefix + new + closing + after
                return opening + prefix + new + closing
            if b.opening:  # párrafo nuevo con el estilo que le dio el editor
                return f"{b.opening}{new}</{OPENING_TAG.match(b.opening)[1]}>"
            if b.kind == "heading":
                tag = b.tag if b.tag in HEADINGS else ("h1" if k in titles else "h2")
                return f"<{tag}>{new}</{tag}>"
            opening, closing, before, after = shape(b, "<p>", "</p>")
            return before + opening + new + closing + after

        def shape(b, opening, closing):
            """(apertura, cierre, antes, después) del párrafo b con lo puesto en la cinta (b.align): centrado, a la
            derecha o recuadro en su style; un elemento de lista pasa a <li> dentro de su <ul>/<ol> (las listas seguidas
            iguales se juntan luego, LIST_JOIN)."""
            side = b.align.partition(":")[0]
            if side.startswith("list-"):
                kind = side[5:]
                tag = "ul" if kind in convert.LIST_STYLES[:3] else "ol"
                opening = re.sub(r"^<[\w:.-]+", "<li", opening)
                closing = re.sub(r"</[\w:.-]+>\s*$", "</li>", closing)
                return (opening, closing, f'<{tag} class="lista" style="list-style-type: {kind}">',
                        f"</{tag}><!--lnc-lista {kind}-->")
            css = {"center": "text-align: center; text-indent: 0", "right": "text-align: right; text-indent: 0"}.get(
                side.removeprefix("frame-"), "")
            if b.align.startswith("frame"):  # recuadro: el de siempre o el de su tipo (convert.BOX_INLINE) y su borde
                css = (css + "; " if css else "") + convert.BOX_INLINE.get(
                    convert.box_kind(b.align), "border: 1px solid #777777; padding: 0.4em 0.8em")
                style = convert.box_border(b.align)
                for extra in (convert.BORDER_INLINE.get(convert.style_border(style), ""), convert.frame_css(style, convert.box_kind(b.align))):
                    css += "; " + extra if extra else ""
                css += "; overflow-wrap: break-word"  # una palabra muy larga se salía del recuadro
            return (_with_css(opening, css) if css else opening), closing, "", ""

        chapter_src = {title: book.blocks[k].src[0] for k, title in chapters if book.blocks[k].src}
        shells = {b.shell[0]: b.shell for b in book.blocks if b.shell and b.shell[0] in spans}
        texts, sep_subtitles = {}, {}  # archivo -> texto nuevo; archivo -> [(ancla, subtítulo)] de separadores manuales
        sep_plain = set()  # (archivo, id) de separadores que no son subtítulo: fuera del índice
        sep_rows = []  # (bloque, archivo, ancla, subtítulo): «Contenido» los pone bajo su capítulo, no bajo su archivo

        def row_marks(text, block, node):
            """Lleva las anclas del elemento sustituido a la primera celda para conservar los enlaces."""
            ident = _attr(node.attrs, "id")
            marks = text[node.inner:block.src[1]] + text[block.src[2]:node.inner_end]
            # un xmlns:epub declarado en el elemento quitado: sin él, las marcas de página no serían XML válido
            spaces = "".join(XMLNS.findall(node.attrs or ""))
            if not ident and not spaces:
                return marks
            return f'<span{f' id="{html.escape(ident)}"' if ident else ""}{spaces}>{marks}</span>'

        def in_list(pos):
            """¿El elemento del original en pos es un <li>? Una tabla en su sitio quedaría suelta dentro del <ul>."""
            return pos in nodes and nodes[pos].tag == "li"

        for name in file_order:
            if name is None or name in gone:
                continue
            text = source(name)
            found = spans[name]
            nodes = {n.start: n for n in found}
            placed, inserts, last, notes, seen = {}, {}, None, [], set()
            blocks = ((k, b) for k, b in per_file[name] if b.src[3:4] != (-1,))  # sin títulos sintéticos
            for is_table, group in convert.group_table_blocks(blocks, breaks):
                entries, last_pos = [], last
                for k, b in group:
                    pos = b.src[3] if b.src and b.src[0] == name else None
                    original = pos in nodes and pos not in seen
                    duplicate = pos in seen
                    own = original and (last_pos is None or pos > last_pos)
                    entries.append((k, b, own, original, duplicate))
                    if original:
                        seen.add(pos)
                    if own:
                        last_pos = b.src[3]
                table = {}
                if is_table:
                    rows = [(notes_in(_without_ids(fix(b.html)) if duplicate else fix(b.html), name, notes),
                             *convert.table_options(b.align)) for _, b, _, _, duplicate in entries]
                    marks = [row_marks(text, b, nodes[b.src[3]]) if original else ""
                             for _, b, _, original, _ in entries]
                    table = dict(zip((k for k, *_ in entries), convert.table_parts(rows, marks)))
                pieces = []
                for k, b, _, original, duplicate in entries:
                    piece = render(k, b, name, notes, original, duplicate, table)
                    pieces.append(convert._stamp(piece, k) if stamp else piece)
                # Los elementos de origen pueden tener envoltorios distintos: la tabla entera va en el primer hueco.
                piece = "".join(pieces)
                _, first_block, first_own, *_ = entries[0]
                if is_table and in_list(first_block.src[3] if first_own else last):
                    piece = f'<li style="list-style-type: none">{piece}</li>'  # <ul> solo admite <li>
                if first_own:
                    placed[first_block.src[3]] = piece
                else:
                    inserts.setdefault(last, []).append(piece)
                last = last_pos
            out, cursor = [], 0
            if None in inserts:
                at = found[0].start
                out += [text[:at], "\n".join(inserts[None])]
                cursor = at
            for n in found:
                piece, more = placed.get(n.start, ""), "".join("\n" + p for p in inserts.get(n.start, []))
                if more and piece and n.tag in ("td", "th", "caption"):  # Intro en una celda: en <tr> no cabe un párrafo
                    cut = piece.rindex("</")
                    piece, more = piece[:cut] + more + piece[cut:], ""
                out += [text[cursor:n.start], piece, more]
                cursor = n.end
            out.append(text[cursor:])
            if name in shells:  # cabecera editada en «Código HTML»: en lugar de lo de antes y después de los bloques
                a, b = shell_span(text, *trees[name])
                pre, post = text[:a], text[b:]
                body = "".join(out)
                out = [shells[name][1], body[len(pre):len(body) - len(post)], shells[name][2]]
            # enlaces internos del editor (lnc:cap:Título): el archivo del capítulo con ese título, desde este
            new = convert.link_targets("".join(out), lambda title, base=name: _rel(base, chapter_src[title])
                                       if title in chapter_src else "#")
            if notes and (body_node := parse(new)):
                tag, kind = ("div", ' class="nota"') if old_opf else ("aside", f' epub:type="footnote" {NOTE_NS}')
                asides = "".join(f'\n<{tag} id="lnc-nota{n}"{kind}><p><a href="#lnc-ref{n}"{backlink}>{note_mark(n)}</a> '
                                 f'{body}</p></{tag}>' for n, body, _ in notes)
                cut = body_node.inner_end
                new = new[:cut] + asides + "\n" + new[cut:]
            new = LIST_MARK.sub("", LIST_JOIN.sub("", new))
            if new != text:
                texts[name] = new

        # Hoja de la app sobre el original: solo si se eligió otro aspecto o un estilo de títulos propio
        css, fonts = faithful_css(style, title_style, font, heading_font, box_style, template,
                                  markup=any(convert.MARKUP_CLASS.search(text) for text in texts.values()))
        sep_css = (convert.separator_color_css(sep_color)
                   + f".lnc-sep-color, .lnc-sep-color * {{ color: {sep_color} !important; }}\n"
                   + f"hr.lnc-sep-color {{ border-top-color: {sep_color} !important; border-color: {sep_color} !important; }}\n"
                   if sep_color else "")
        css += sep_css + css_extra
        orig_css = "\n".join(z.read(n).decode("utf-8", "ignore") for n in names if n.lower().endswith(".css"))
        style_fonts, style_faces = convert.named_style_fonts(book.named_styles, fonts, orig_css + "\n" + css)
        fonts.update(style_fonts)
        css += style_faces + convert.named_styles_css(book.named_styles)
        turned = {}  # separadores dibujados en vertical (区切り), girados para el texto en horizontal
        if horizontal and book.vertical:
            css += HORIZONTAL_CSS
            turned = {b.ref: _turned(b.image) for b in book.blocks if b.kind == "break" and b.image and b.ref}
            turned = {ref: data for ref, data in turned.items() if data}
            # girado, el separador es una raya ancha y baja: con el alto de página de su clase («fit») ocupaba una
            # página en blanco
            # página en blanco. Clase propia en su <img> (MuPDF no entiende [src$=…]), sin la del original
            if turned:
                css += ("img.lnc-sep { width: 60% !important; height: auto !important; max-height: none !important; "
                        "display: block !important; margin: 1em auto !important; }\n")
                sep = re.compile(r'<img\b[^>]*?src="[^"]*?(?:%s)"[^>]*>'
                                 % "|".join(re.escape(posixpath.basename(ref)) for ref in turned))

                def as_sep(m):
                    return re.sub(r'\sclass="[^"]*"', "", m[0]).replace("<img", '<img class="lnc-sep"', 1)
                for name in spine:
                    if "html" in kinds.get(name, "") and name in names and name not in gone:
                        text = texts.get(name) or source(name)
                        new = sep.sub(as_sep, text)
                        if new != text:
                            texts[name] = new
        # Fuentes seleccionadas en el texto editado (<span style="font-family: …">): incrustarlas si el EPUB no las trae
        inline_css, inline_fonts = convert.inline_font_faces(texts.values(), orig_css + "\n" + css)
        if inline_css:
            css = inline_css + css
            fonts.update(inline_fonts)
        do_subset = (not preview) if subset_fonts is None else bool(subset_fonts)
        subset_chars = None
        if fonts and do_subset:
            kept_texts = [texts.get(n) or source(n) for n in spine
                          if "html" in kinds.get(n, "") and n in names and n not in gone]
            subset_chars = convert._needed_chars(kept_texts)
        reduced = {}
        for src, font_target in fonts.items():
            path, ttc_idx = font_target if isinstance(font_target, tuple) else (font_target, 0)
            key = (path, ttc_idx)
            if key not in reduced:
                reduced[key] = convert.font_data(path, ttc_idx, subset_chars)
            add(f"{lnc}/{src}", reduced[key], "font/ttf" if src.endswith(".ttf") else "font/otf")
        if css:
            css = degrade(css, target)
            sheet = add(f"{lnc}/estilo.css", css.encode(), "text/css")
            for name in spine:
                if "html" in kinds.get(name, "") and name in names and name not in gone:
                    text = texts.get(name) or source(name)
                    link = f'<link href="{_rel(name, sheet)}" rel="stylesheet" type="text/css"/>'
                    if link not in text:
                        texts[name] = re.sub(r"</(\w+:)?head>", lambda m, link=link: link.replace("<link", f"<{m[1] or ''}link")
                                             + m[0], text, count=1)

        # Páginas de la app: van en lnc/ con su propia hoja, en el XHTML de la versión del libro
        page = functools.partial(convert._xhtml, lang=lang, epub2=old_opf, css="lnc.css")
        page_css = (convert.BASE_CSS + (convert.STYLES.get(style) or convert.STYLES["Clásico"])
                    + convert.TITLE_STYLES.get(title_style, "")
                    + convert.toc_css(toc_style, toc_heading_align, toc_sub_layout, toc_sub_style,
                                      toc_reading_format if reading else "Junto al título", toc_reading_total)
                    + convert.BOX_STYLES.get(box_style, "") + convert.template_css(template)
                    + convert.separator_color_css(sep_color))
        pages = []  # (ruta, texto) en el orden en que van tras la portada
        if synopsis and convert._rich(book.description):
            pages.append((f"{lnc}/sinopsis.xhtml", page("Sinopsis", '<h1 id="titulo">Sinopsis</h1>\n' + "\n".join(
                f"<p>{line}</p>" for line in convert._rich(book.description)), kind=("frontmatter", "abstract", "doc-abstract"))))
        if credits:
            image = next((b.image for b in book.blocks if title_image and b.kind == "image" and b.image
                          and convert.image_key(b.image) == title_image), b"")
            src = ""
            if image:
                ext = convert.image_extension(image)
                src = posixpath.basename(add(f"{lnc}/titulo.{ext}", image, convert.IMAGE_MEDIA[ext]))
            pages.append((f"{lnc}/titulo.xhtml", convert._title_page(book, src, lang, old_opf).replace(
                'href="style.css"', 'href="lnc.css"')))
        if logo:
            try:
                data = convert.Path(logo).read_bytes()
            except OSError:
                data = b""
            if data[:4] == b"\x89PNG" or data[:3] == b"\xff\xd8\xff":
                ext = "png" if data[:4] == b"\x89PNG" else "jpg"
                add(f"{lnc}/logo.{ext}", data, f"image/{'png' if ext == 'png' else 'jpeg'}")
                pages.append((f"{lnc}/logo.xhtml", page("Logo", f'<div class="logo"><img src="logo.{ext}" alt="Logo"/></div>',
                                                      kind=("frontmatter", "colophon", "doc-colophon"))))
        keep_files = [n for n in file_order if n and n not in gone]
        if contents:
            toc_heading = (toc_title or "").strip() or "Contenido"
            toc_heading_html = html.escape(toc_heading, quote=False)
            rows, total_minutes = [], 0
            if toc_inc_synopsis and synopsis and convert._rich(book.description):
                rows.append(f'<li><a href="{_rel(f"{lnc}/contenido.xhtml", f"{lnc}/sinopsis.xhtml")}">Sinopsis</a></li>')
            if toc_inc_credits and credits:
                rows.append(f'<li><a href="{_rel(f"{lnc}/contenido.xhtml", f"{lnc}/titulo.xhtml")}">Página de título</a></li>')
            chap_indices = sorted(k for k, _ in chapters)
            for k, title in chapters:
                if not (book.blocks[k].src and book.blocks[k].src[0] in keep_files):
                    continue
                src_file = book.blocks[k].src[0]
                if src_file == f"{lnc}/contenido.xhtml":
                    continue
                nxt = next((j for j in chap_indices if j > k), len(book.blocks))
                # los del capítulo, aunque compartan archivo con otro o el capítulo siga en otro archivo
                subs = [(f'{_rel(f"{lnc}/contenido.xhtml", base)}#{anchor}', sub_text)
                        for j, base, anchor, sub_text in sep_rows if k <= j < nxt] if toc_subtitles else []
                sub_items = convert.toc_subtitles_html(subs, toc_sub_layout)
                nested = f"<ol>{sub_items}</ol>" if subs else ""
                mins = convert.reading_minutes(book.blocks[k + 1:nxt]) if (reading or toc_reading_total) else 0
                total_minutes += mins
                extra = convert.toc_reading_html(mins, toc_reading_format) if (reading and mins) else ""
                href = _rel(f"{lnc}/contenido.xhtml", src_file)
                label = html.escape(title, quote=False)
                head = (f'<li>{extra.lstrip()}<a href="{href}">{label}</a>'
                        if (extra and toc_reading_format == "Alineado a la derecha")
                        else f'<li><a href="{href}">{label}</a>{extra}')
                rows.append(f'{head}{nested}</li>')
            if toc_inc_notes and all_notes:
                rows.append(f'<li><a href="{_rel(f"{lnc}/contenido.xhtml", f"{lnc}/notas.xhtml")}">Notas</a></li>')
            total_html = (f'<p class="toc-total">{convert.toc_reading_total_text(total_minutes)}</p>\n'
                          if (toc_reading_total and total_minutes) else "")
            pages.append((f"{lnc}/contenido.xhtml", page(
                toc_heading, f'<h1 class="toc" id="titulo">{toc_heading_html}</h1>\n{total_html}'
                f'<ol class="toc">\n' + "\n".join(rows) + "\n</ol>",
                kind=("frontmatter", "", ""))))
        notes_page = None
        if all_notes:
            notes_page = (f"{lnc}/notas.xhtml", page("Notas", '<h1 id="titulo">Notas</h1>\n<ol class="notes">\n' + "\n".join(
                f'<li id="lnc-nota{n}"><p><a href="{_rel(f"{lnc}/notas.xhtml", base)}#lnc-ref{n}"{backlink}>'
                f'{note_mark(n)}</a> {body}</p></li>' for n, body, base in all_notes) + "\n</ol>",
                kind=("backmatter", "endnotes", "doc-endnotes")))
        cover = book.cover or (convert.text_cover(book) if title_cover and not preview else b"")
        cover_item, cover_page = _cover_path(opf, items), None
        chosen = not (preview or cover_item) and cover != _readable(book.cover_src and _member(z, book.cover_src))
        # sin la primera página del original (o en la vista previa de una sección), o sin portada donde poner la elegida
        if cover and (spine and spine[0] in gone or chosen):
            cover_page = (f"{lnc}/portada.xhtml", page(book.title, '<div class="img"><img src="portada.jpg" alt="Portada"/></div>',
                                                       kind=("frontmatter", "cover", "")))
            add(f"{lnc}/portada.jpg", convert.to_jpeg(cover), "image/jpeg")
        app_pages = ([cover_page] if cover_page else []) + pages + ([notes_page] if notes_page else [])
        if app_pages:
            add(f"{lnc}/lnc.css", degrade(page_css, target).encode(), "text/css")
        for path, text in app_pages:
            add(path, (convert._kepub(text) if kepub else text).encode(), "application/xhtml+xml")
        gone.difference_update(added)
        if kepub:
            texts = {name: convert._kepub(text) for name, text in texts.items()}
            for name in spine:
                if "html" in kinds.get(name, "") and name not in texts and name in names and name not in gone:
                    texts[name] = convert._kepub(source(name))

        # Se quitan solo los destinos perdidos durante esta exportación.
        ids = {name: _anchor_ids(text) for name, text in texts.items()}
        lost = {name: _anchor_ids(source(name)) - anchors for name, anchors in ids.items()}
        lost = {name: anchors for name, anchors in lost.items() if anchors}
        if gone or lost:
            for name in spine:
                if "html" not in kinds.get(name, "") or name not in names or name in gone or name == nav_path:
                    continue
                text = texts.get(name, source(name))
                root = parse(text)
                if root is None:
                    continue
                edits = []
                for node in _descendants(root):
                    href = _attr(node.attrs, "href") if node.tag == "a" else ""
                    if not href or re.match(r"(?:[a-z][\w+.-]*:|//)", href, re.I):
                        continue
                    target = _resolve(name, href)
                    if target in gone or _fragment(href) in lost.get(target, ()):
                        if _attr(node.attrs, "id"):
                            edits.append((node.start, node.inner, _without_attr(text[node.start:node.inner], "href")))
                        else:
                            edits += [(node.start, node.inner, ""), (node.inner_end, node.end, "")]
                if edits:
                    for start, end, replacement in sorted(edits, reverse=True):
                        text = text[:start] + replacement + text[end:]
                    texts[name] = text

        # Índices: sin los archivos quitados y con los títulos renombrados
        retitle = {book.blocks[k].src[0]: title for k, title in chapters
                   if book.blocks[k].src and title != book.blocks[k].title and book.blocks[k].title}

        def missing(href, base):
            target, anchor = _resolve(base, href), _fragment(href)
            return bool(anchor and target in ids and target not in gone and anchor not in ids[target])

        for path in [p for p in (nav_path, items.get(ncx_id, ("",))[0]) if p and p in names]:
            text = texts.get(path) or source(path)
            new = _cut_tree(text, "body" if path == nav_path else "navMap",
                            lambda href, p=path: _resolve(p, href) in gone or (
                                "#" in href and (_resolve(p, href), _fragment(href)) in sep_plain),
                            lambda href, p=path: retitle.get(_resolve(p, href)),
                            lambda href, p=path: missing(href, p))
            if convert.toc_nav_has_subtitles(toc_subtitles, toc_nav_subtitles) and sep_subtitles:
                new = _inject_subtitles(new, path == nav_path, path, sep_subtitles)
            if new != source(path):
                texts[path] = new

        # Archivos añadidos manualmente desde el explorador «Archivos»
        extra_entries, linked_css = convert.prepare_extra_entries(
            book.extra_files, (set(names) - gone) | set(added), root_dir, epub2=old_opf)
        extra_paths, extra_spine, item_props = set(), [], {}
        for zip_path, _, data, media, props, entry in extra_entries:
            add(zip_path, data, media)
            extra_paths.add(zip_path)
            if props:
                item_props[zip_path] = props
            if convert.is_extra_xhtml(zip_path):
                extra_spine.append((zip_path, entry.get("spine", "end")))
        if linked_css:
            for name in spine:
                if "html" in kinds.get(name, "") and name in names and name not in gone:
                    text = texts.get(name) or source(name)
                    new = convert.inject_css_links(text, name, linked_css)
                    if new != text:
                        texts[name] = new
        # OPF: spine, manifiesto, guía y, si cambiaron, los datos del libro
        opf_text = decode_xml(z.read(opf_path))
        new_opf = _patch_opf(opf_text, opf, opf_path, items, order, gone, file_order, new_items,
                             cover_page and cover_page[0], [p for p, _ in pages], notes_page and notes_page[0], book, lang,
                             extra_spine=extra_spine, item_props=item_props)
        for ident, (path, kind, props) in items.items():  # un separador hecho icono: SVG en el XHTML (EPUB 3)
            if (opf.get("version", "").startswith("3") and path in texts and "svg" not in props.split()
                    and "<svg" in texts[path] and "<svg" not in source(path)):
                new_opf = re.sub(rf'(<(?:\w+:)?item\b(?=[^>]*\bid=[\"\']{re.escape(ident)}[\"\'])[^>]*?)(\s*/?>)',
                                 lambda m: (re.sub(r'properties=(["\'])([^"\']*)\1', r'properties="\2 svg"', m[1])
                                            if "properties=" in m[1] else m[1] + ' properties="svg"') + m[2],
                                 new_opf, count=1)
        if cover_page and not cover_item:  # el original no declara portada: esta, para la biblioteca del lector
            cover_path = f"{lnc}/portada.jpg"
            ident = next((i for i, path, _ in new_items if path == cover_path), None)
            if ident is None:
                ident = next(i for i, (path, _, _) in items.items() if path == cover_path)
            new_opf = re.sub(r"</(\w+:)?metadata>", lambda m: f'<{m[1] or ""}meta name="cover" content="{ident}"/>{m[0]}',
                             new_opf, count=1)
            if opf.get("version", "").startswith("3"):
                new_opf = new_opf.replace(f'id="{ident}"', f'id="{ident}" properties="cover-image"', 1)
        nav_id = next((i for i, (p, *_) in items.items() if p == nav_path), None) if nav_path else None
        if preview and nav_id:  # el índice del libro en el spine (linear="no"): MuPDF lo dibujaba tras la sección
            new_opf = re.sub(rf'\s*<(?:\w+:)?itemref\b[^>]*\bidref=[\"\']{re.escape(nav_id)}[\"\'][^>]*/>', "", new_opf)
        if horizontal and book.vertical:  # las páginas se pasan de izquierda a derecha
            new_opf = new_opf.replace('page-progression-direction="rtl"', 'page-progression-direction="ltr"')
            new_opf = re.sub(r'(<meta\b[^>]*name="primary-writing-mode"[^>]*content=")[^"]*', r"\1horizontal-lr", new_opf)

        images = {p for p, kind, _ in items.values() if kind in ("image/jpeg", "image/png") and p in names}
        unused = set()
        if preview:  # la sección empieza a mitad de archivo: sin las líneas en blanco de lo que se quitó delante
            blank = re.compile(r"(<body\b[^>]*>(?:\s|<div\b[^>]*>)*)(?:<p\b[^>]*>\s*(?:<br\s*/?>)?\s*</p>\s*)+")
            for name in spine:
                if "html" in kinds.get(name, "") and name in names and name not in gone:
                    text = texts.get(name) or source(name)
                    new = blank.sub(r"\1", text, count=1)
                    if new != text:
                        texts[name] = new
        if preview:  # solo una sección: sin las imágenes que no usa ninguno de sus archivos ni sus hojas de estilo
            used = {cover_item}
            for name in spine:
                if "html" in kinds.get(name, "") and name in names and name not in gone:
                    used.update(_resolve(name, href) for href in re.findall(
                        r'(?:src|href)="([^"#]+)', texts.get(name) or source(name)))
            for name in names:
                if name.lower().endswith(".css"):
                    used.update(_resolve(name, url) for url in re.findall(
                        r"url\(\s*[\"']?([^\"')]+)", z.read(name).decode("utf-8", "replace")))
            unused = images - used
        tmp = convert.partial_path(out_path)
        total, done = len(names) + len(added) + 100 * bool(size_budget_mb), 0
        held = {}  # con size_budget_mb: las imágenes, que van al final con lo que les quede del límite
        try:
            # la vista previa sin comprimir: comprimir era más de un tercio de lo que tardaba al escribir
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED if preview else zipfile.ZIP_DEFLATED) as out:
                out.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
                for name in names:
                    done += 1
                    if progress:
                        progress(done, total)
                    if name == "mimetype" or name in gone or name in unused or name in added:
                        continue
                    if name == opf_path:
                        patched = _own_opf(book.css_overrides or {}, name, new_opf)
                        data = z.read(name) if patched == opf_text else xml_to_utf8(patched)
                        out.writestr(z.getinfo(name), data)
                    elif name in (book.css_overrides or {}):
                        out.writestr(name, book.css_overrides[name])
                    elif name in texts:
                        out.writestr(name, xml_to_utf8(texts[name]))
                    elif name in turned:
                        out.writestr(name, turned[name])
                    elif name in images and (gray or trim or limit or size_budget_mb or name == cover_item):
                        data = _member(z, name)  # dañada en el zip: b"", y la portada toma la del libro
                        new = data
                        if name == cover_item and cover and _readable(data) != cover:
                            new = cover  # cambiada en la ventana, o la del original no se puede leer
                        if trim and name != cover_item and new:
                            new = convert._trim(new)
                        if gray and name != cover_item and new:
                            new = convert._gray(new)
                        if limit and new and not size_budget_mb:
                            new = convert._shrink(new, limit)
                        new = artwork.in_format(new, data) if new is not data else data
                        if size_budget_mb and new:
                            held[name] = new
                        else:
                            out.writestr(name, new)
                    else:
                        info = z.getinfo(name)
                        if preview:  # sin volver a comprimir lo que no cambia: la mitad de lo que tardaba
                            info = copy.copy(info)
                            info.compress_type = zipfile.ZIP_STORED
                        out.writestr(info, _member(z, name) if name in images else z.read(name))
                for path, data in added.items():
                    done += 1
                    if progress:
                        progress(done, total)
                    if size_budget_mb and path.lower().endswith((".jpg", ".png")) and path not in extra_paths:
                        held[path] = data
                        continue
                    out.writestr(path, xml_to_utf8(data) if isinstance(data, str) else data)
                if fonts and "META-INF/com.apple.ibooks.display-options.xml" not in names:
                    out.writestr("META-INF/com.apple.ibooks.display-options.xml", convert.APPLE_OPTIONS)
                if held:
                    front = cover_item if cover_item in held else f"{lnc}/portada.jpg"
                    overhead = artwork.zip_overhead(out.infolist(), held)
                    (ready, _), _ = artwork.limit_book(held.pop(front, b""), held, size_budget_mb, overhead, limit,
                                                       progress and (lambda n, of: progress(done + 100 * n // of, total)))
                    for path, data in ready.items():
                        out.writestr(front if path == "cover" else path, data, compress_type=zipfile.ZIP_STORED)
            convert.os.replace(tmp, out_path)
        except Exception:
            if convert.os.path.exists(tmp):
                convert.os.remove(tmp)
            raise
