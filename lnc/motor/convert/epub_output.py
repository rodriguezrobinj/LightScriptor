"""Escritura del libro y empaquetado de los recursos del EPUB."""

import base64
import contextlib
import html
import os
import re
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from lnc.motor import artwork
from lnc.util import registro

from .epub_render import (
    APPLE_OPTIONS,
    BASE_CSS,
    BOX_STYLES,
    CONTAINER,
    GENERATOR,
    NOTE_STYLES,
    ORIGINAL,
    STYLES,
    TITLE_STYLES,
    TOC_STYLES,
    toc_css,
    toc_nav_has_subtitles,
    toc_reading_html,
    toc_reading_total_text,
    toc_subtitles_html,
    _accessibility,
    file_key,
    merge_edits,
    own_css,
    indent_css,
    _chapter_heading,
    _fit_style,
    _kepub,
    _full_page,
    _full_page_block,
    _metadata,
    _rich,
    _section_kind,
    _separator,
    model_mark,
    _separator_toc_icon,
    separator_subtitle_label,
    _stamp,
    _title_page,
    _xhtml,
    separator_color_css,
)
from .extra_files import (
    inject_css_links,
    is_extra_xhtml,
    place_extra_in_spine,
    prepare_extra_entries,
)
from .fonts import (
    FONTS,
    FONT_DIR,
    HEADING_FONTS,
    HEADING_FONT_CHOICES,
    _needed_chars,
    _subset_font,
    font_data,
    inline_font_faces,
    restricted_font_options,
    screen_epub_fonts,
)
from .images import IMAGE_MEDIA, SHRINK, _gray, _shrink, _spread, _trim, image_extension, image_key, to_jpeg
from .language import reading_minutes
from .markup import (
    BAD_XML,
    BULLETS,
    HEADING_TAGS,
    HIDDEN_TITLE,
    ICON,
    IMAGE_ALIGNS,
    LIST_STYLES,
    NOTE,
    OPENING,
    TAGS,
    WORD_BOOKMARK,
    _plain,
    _unhtml,
    box_border,
    box_kind,
    frame_css,
    style_border,
    double_quoted,
    group_table_blocks,
    is_rule,
    link_targets,
    table_options,
    table_parts,
)
from .model import Block
from .named_styles import named_style_fonts, named_styles_css
from .pdf_ocr import title_picture
from .sections import BACK_MATTER, CARD_TITLE, skipped
from .storage import partial_path
from .structure import ART_SECTION
from .templates import clean_template, template_css
from lnc.motor.design.compile_css import degrade, font_faces, sheet_css
from lnc.motor.design.stylesheets import separator_choice
from .typography import _hyphenate, _replace, _rules, _typography

# Perfil de salida -> opciones que fija; la ventana (Opciones) y la línea de comandos usan esta misma tabla
OUTPUT_PROFILES = {
    "Móvil": {"gray": False, "shrink": True, "shrink_size": 1200, "epub2": False, "kepub": False, "hyphenate": False},
    "E-reader de tinta": {"gray": True, "shrink": True, "shrink_size": 1400, "epub2": False, "kepub": False,
                          "hyphenate": False},
    "Tablet": {"gray": False, "shrink": True, "shrink_size": 2000, "epub2": False, "kepub": False, "hyphenate": False},
    # Kindle en color: Amazon convierte el EPUB y la app del móvil y el Colorsoft lo muestran
    "Kindle": {"gray": False, "shrink": True, "shrink_size": 1600, "epub2": False, "kepub": False, "hyphenate": True},
    "Kobo": {"gray": True, "shrink": True, "shrink_size": 1400, "epub2": False, "kepub": True, "hyphenate": False},
    "Lector antiguo (EPUB 2)": {"gray": False, "shrink": True, "shrink_size": 1400, "epub2": True, "kepub": False,
                                "hyphenate": False},
}


class _SectionStarts(dict):
    """Conserva los avisos de fuentes para la maquetación del PDF de paso."""

    def __init__(self, firsts, restricted_fonts):
        super().__init__(firsts)
        self.restricted_fonts = restricted_fonts


READING = re.compile(r"<r([tp])\b[^>]*>.*?</r\1>", re.S)  # la lectura de un furigana y sus paréntesis
_WORD_ID = re.compile(rf'\bid="({WORD_BOOKMARK}[0-9a-f]+)"')
_WORD_HREF = re.compile(rf'\bhref="#({WORD_BOOKMARK}[0-9a-f]+)"')
_WORD_SPOT = re.compile(rf'<span id="{WORD_BOOKMARK}[0-9a-f]+"></span>')


@registro.timed
def write_epub(book, chapters, out_path, lang=None, removed=(), typography=False, style="Clásico", contents=True,
               separator="Según el estilo", shrink=False, replacements=(), credits=False, gray=False,
               breaks=(), trim=False, font="", epub2=False, reading=False, kepub=False, hyphenate=False, alts=None,
               progress=None, fit=None, whole_words=False, css_extra="", synopsis=False, title_image=None, logo="",
               endnotes=False, note_style="1", heading_font="", box_style="Sencillo", horizontal=True, preview=False,
               separator_icon="", separator_color="", stamp=False, indent_all=False, title_style="Según el estilo", toc_style="Clásico",
               toc_subtitles=True, toc_title="Contenido", toc_nav_subtitles="Igual que la página",
               toc_heading_align="Según el diseño", toc_sub_layout="Según el diseño",
               toc_sub_style="Según el diseño", toc_reading_format="Junto al título", toc_reading_total=False,
               toc_inc_synopsis=False, toc_inc_credits=False, toc_inc_front_imgs=True, toc_inc_notes=False,
               full_page=False, before=(), template=None, subset_fonts=None, target="epub3", size_budget_mb=0,
               title_cover=True, rebuild_epub=False, pdf_layout=False):
    """Escribe el EPUB. chapters: [(índice de bloque, título)] elegidos por el usuario.
    before: los bloques del libro de antes de book, cuando book es un capítulo suelto (la vista del editor): sus
    imágenes, anclas, notas y marcas de página siguen la numeración del libro entero, como en su EPUB.
    full_page: cada ilustración centrada va sola en su archivo, a pantalla completa (_full_page), y el
    capítulo sigue en otro (sec005-1.xhtml…); con stamp (la pestaña EPUB del editor, que dibuja un archivo) no se
    parte: la ilustración es un bloque del tamaño de la vista (_full_page_block).
    horizontal: un EPUB japonés en vertical sale de izquierda a derecha (faithful.HORIZONTAL_CSS).
    preview: para la vista previa de una sección: un EPUB de entrada se copia sin las imágenes que no usa.
    title_cover: un libro sin portada lleva una con su título (artwork.text_cover); en la vista previa no se dibuja.
    removed: índices de títulos cuya sección se quita (agradecimientos, enlaces del grupo…).
    Un capítulo se lleva todo hasta el siguiente capítulo, subtítulos incluidos; un subtítulo,
    hasta el siguiente título.
    typography: aplica la limpieza tipográfica al estilo RAE (_typography) a textos y títulos.
    style: uno de STYLES. contents: añade la página "Contenido" tras la portada (la vista previa
    la omite para dibujar directamente la sección). separator: una de SEPARATOR_CHOICES.
    shrink: reduce las imágenes y la portada (_shrink); True a SHRINK píxeles o un número de píxeles.
    size_budget_mb: peso máximo del EPUB en MB (0, sin límite): si no cabe, las imágenes ceden lo justo
    (artwork.limit_book), primero las de blanco y negro y la portada la última.
    replacements: [(buscar, reemplazo)] del usuario, en textos y títulos (nombres, honoríficos…).
    credits: añade tras la portada una página "Créditos" con los datos del libro.
    gray: ilustraciones en escala de grises (la portada no: en la biblioteca del lector se ve en color).
    breaks: títulos que se escriben como separador de escena ("Parte 1" sin nombre).
    trim: recorta el margen blanco de las ilustraciones (_trim). font: una de FONTS o la ruta de un .ttf/.otf, incrustada.
    epub2: paquete EPUB 2 para lectores antiguos. reading: minutos de lectura en la página "Contenido".
    kepub: secciones en formato Kobo (_kepub); el archivo debe acabar en .kepub.epub.
    hyphenate: guiones blandos en los párrafos (_hyphenate), solo en libros en español.
    indent_all: sangría en todos los párrafos, también tras un título o separador; sin él, en ninguno (indent_css).
    whole_words: ninguna palabra se parte con guion al final de línea; la que no cabe pasa entera a la siguiente.
    alts: {image_key: descripción} de las ilustraciones que describió el usuario; las demás van sin descripción
    (alt=""): el lector de pantalla las salta como decorativas, en vez de leer un texto que no dice nada.
    Cada página del PDF deja una marca invisible (page-list): el lector puede mostrar su número.
    progress(hechos, total): avanza por sección e ilustración escritas (reducir las imágenes es lo lento).
    fit: (ancho, alto) de la página de la vista previa: cada ilustración lleva un tamaño que cabe en ella
    (_fit_style). Solo para MuPDF; el EPUB de verdad no lo lleva. css_extra: reglas al final de la hoja (write_pdf).
    synopsis: página «Sinopsis» tras la portada, si el libro tiene sinopsis. credits: página de título (ilustración
    title_image, su image_key; título, volumen, créditos con furigana, enlaces y fechas). logo: ruta de una
    imagen PNG/JPG, en su propia página tras la de título. endnotes: todas las notas en «Notas», al final del libro.
    note_style: una de NOTE_STYLES. heading_font: una de HEADING_FONTS o la ruta de un .ttf/.otf, para los títulos.
    box_style: uno de BOX_STYLES, el aspecto de los recuadros. separator_icon: el SVG (trace_svg) del separador
    «Icono propio». stamp: la pestaña EPUB del editor: cada elemento lleva data-lnc con el n.º de su bloque (_stamp),
    y la hoja y la vista se encuentran por él, sin adivinar por las letras ni contar imágenes.
    Devuelve {archivo de sección: su primer bloque} (None con un EPUB de entrada: ahí lo dice Block.src).
    Un libro leído de un EPUB (book.origin) se escribe parcheando el original (faithful.write_faithful), salvo en
    EPUB 2, que no puede llevar su HTML de EPUB 3 y se rehace. rebuild_epub: se rehace también en EPUB 3, con el aspecto de
    la app y sin el CSS ni el HTML del original (faithful.flattened), ni su página de portada (faithful.cover_page: va la
    de la app); book.css_overrides son entonces archivos de este EPUB nuevo. Con otro libro no cambia nada.
    target: destino de compatibilidad CSS (design.TARGETS); con epub2=True se fuerza "epub2"."""
    if lang is None:
        lang = book.language or "es"
    if book.origin and Path(book.origin).is_file():
        from lnc.motor import faithful
        if not epub2 and not rebuild_epub:
            options = {k: v for k, v in locals().items()
                       if k not in ("book", "chapters", "out_path", "faithful", "epub2", "before", "rebuild_epub", "pdf_layout")}
            options.update(dict.fromkeys(restricted_font_options(font, heading_font), ""))
            return faithful.write_faithful(book, chapters, out_path, **options)
        own_cover = faithful.cover_page(book) if rebuild_epub else 0
        own_pages = faithful.app_pages(
            book, synopsis=synopsis and bool(_rich(book.description)), credits=credits) if rebuild_epub else set()
        book = faithful.flattened(book, keep_ruby=not epub2)
        if not rebuild_epub:  # lo editado a mano era de los archivos del original: su «OEBPS/style.css» no es el de la app
            book.css_overrides = {}
    else:
        own_cover, own_pages = 0, set()
    if style == ORIGINAL:  # solo lo tiene un EPUB que sale con su CSS
        style = "Clásico"
    rules = _rules(replacements)
    hyphenate = hyphenate and not whole_words and lang.split("-")[0].lower() == "es"
    typo = (lambda s, dashes=False: _typography(s, dashes)) if typography else (lambda s, dashes=False: s)
    fix = lambda s, dashes=False: typo(_replace(s, rules) if rules else s, dashes)  # títulos: sin rayas
    limit = SHRINK if shrink is True else int(shrink or 0)
    starts, breaks = dict(chapters), set(breaks)
    skip = skipped(book, chapters, removed)
    if own_cover < len(book.blocks):  # en la vista previa de esa página sola, se enseña
        skip.update(range(own_cover))
    if len(skip | own_pages) < len(book.blocks):
        skip |= own_pages
    sections = []  # [título, es_capítulo, [(índice, bloque)]]
    drawn = {}  # número de sección -> (bloque, imagen) de su título dibujado (Witch 1)
    veiled = set()  # números de sección con el título oculto del editor
    firsts = {}  # archivo de cada sección -> su primer bloque: el explorador de archivos del editor abre ese capítulo
    styled = {}  # número de sección -> HTML de su título con formato (cursiva, versalitas) puesto en el editor
    spots = {}  # número de sección -> anclas de su título, a las que llevan enlaces del libro
    for k, b in enumerate(book.blocks):
        if k in skip or (b.kind == "image" and not b.keep):  # sección quitada o imagen descartada
            continue
        if k in starts:
            sections.append([starts[k], True, []])
            firsts[f"sec{len(sections):03d}.xhtml"] = k
            if b.kind == "heading" and b.image:
                drawn[len(sections)] = k, b.image
            if b.kind == "heading" and b.opening == HIDDEN_TITLE:
                veiled.add(len(sections))
            if b.kind == "heading":  # aparte: delante del texto, «Capítulo 1: Alba» no salía en sus dos líneas
                spots[len(sections)] = "".join(_WORD_SPOT.findall(b.html))
            # el título de la fila es texto; si dice lo mismo que el bloque, el del bloque, con su formato
            if (b.kind == "heading" and "<" in b.html and not NOTE.search(b.html)
                    and " ".join(starts[k].split()) in {" ".join(_unhtml(text).split())  # el índice dice «橘», sin su lectura
                                                        for text in (b.html, READING.sub("", b.html))}):
                styled[len(sections)] = _WORD_SPOT.sub("", b.html)
        else:
            if not sections:
                sections.append(["Inicio", False, []])
                firsts["sec001.xhtml"] = k
            sections[-1][2].append((k, b))

    if sections and not sections[0][1] and sections[0][2] and all(b.kind == "image" for _, b in sections[0][2]):
        sections[0][0] = "Ilustraciones"  # las láminas a color del principio, con su nombre en el índice
    files, images, kinds = {}, {}, {}  # kinds: archivo -> (materia, epub:type, role)
    svg_images = {} if epub2 else None
    note_mark = NOTE_STYLES.get(note_style, "{}").format
    all_notes = []  # con endnotes: (número, html, archivo de la llamada)

    def icon_file(m):
        """El icono de ICON como archivo: el mismo ♡ en todo el libro, uno solo."""
        data = base64.b64decode(m[1])
        src = f"img/icono-{image_key(data)}.png"
        images[src] = data
        return f'<img class="icono" src="{src}" alt=""/>'

    # enlaces internos del editor (lnc:cap:Título): el archivo de cada capítulo, por su título
    chapter_file = {}
    for n, (title, is_chapter, _) in enumerate(sections, 1):
        if is_chapter:
            chapter_file.setdefault(title, f"sec{n:03d}.xhtml")
    imported = clean_template(template)
    model = imported.get("reference", {})
    continuous_title = pdf_layout and "h1" in model and "name" not in model and "number" not in imported
    subtitles = {}  # archivo de la sección -> [(archivo del ancla, ancla, título escapado)]: subentradas del índice
    more, fixed, trimmed = {}, set(), set()  # sección -> [(archivo, xhtml)] tras el suyo; páginas fijas; ya recortadas
    pages, marked = [], {b.page for b in before}  # [(archivo, página)] de la lista de páginas; páginas ya marcadas
    noted = sum(len(NOTE.findall(b.html)) for b in before)  # notas al pie escritas: numeración seguida, ids únicos
    first = len(before)  # n.º en el libro del primer bloque: el de los nombres de imágenes y anclas
    for n, (title, is_chapter, blocks) in enumerate(sections, 1):
        name = here = f"sec{n:03d}.xhtml"  # here: el archivo que se escribe; con full_page cambia tras cada ilustración
        kinds[name] = _section_kind(title, is_chapter)
        chunks = []  # [(archivo, partes o (src, imagen, alt), es_ilustración)] ya cerrados de esta sección
        # quote=False: la limpieza tipográfica ve las comillas («"Hola"» -> «“Hola”»), no &quot;
        heading, spot = fix(styled.get(n) or html.escape(title, quote=False)), spots.get(n, "")
        if "h1" in model and (bold := re.fullmatch(r"<b>([^<]*)</b>", re.sub(r"</b>(\s*)<b>", r"\1", heading))):
            heading = bold[1]  # el grosor lo pone el modelo; con las etiquetas no se repartía en número y nombre
        heading_html = f"<h1>{heading}</h1>" if continuous_title else _chapter_heading(heading, model.get("h1", {}).get("colon", False))
        parts = [heading_html.replace("<h1>", f'<h1 id="titulo">{spot}', 1)] if is_chapter else []
        if n in veiled:  # en el índice y para los lectores de voz, pero no se ve
            parts = [f'<h1 id="titulo" class="oculto" style="display: none">{spot}{heading}</h1>']
        if n in drawn:  # el dibujo del PDF en lugar del texto; el nombre queda para el índice y los lectores de voz
            k, data = drawn[n]
            data = title_picture(data, title)  # traducido o corregido: el dibujo dice el título de ahora
            src = f"img/t{k + first:05d}.{image_extension(data)}"
            images[src] = data
            parts = [f'<h1 class="imagen" id="titulo">{spot}<img src="{src}" alt="{html.escape(title)}"/></h1>']
        if stamp and is_chapter:  # el título del capítulo es su primer bloque
            parts = [_stamp(part, firsts[name]) for part in parts]
        if "ornament" in model and is_chapter and n not in drawn and n not in veiled:
            parts.insert(0 if model["ornament"].get("above") else 1, model_mark(model["ornament"], images, "adorno", ""))
        pending = None  # página que empieza en este tramo: su marca va en el siguiente párrafo o título
        notes = []  # (número, html) de las notas de esta sección: van al final, tras el texto

        def noteref(m):
            nonlocal noted
            noted += 1
            notes.append((noted, m[1], here))
            kind = "" if epub2 else ' epub:type="noteref" role="doc-noteref"'
            where = "notas.xhtml" if endnotes else ""
            return f'<a class="nref"{kind} href="{where}#nota{noted}" id="ref{noted}">{note_mark(noted)}</a>'

        def mark():
            nonlocal pending
            if pending is None or epub2:
                return ""
            page, pending = pending, None
            pages.append((here, page))
            return f'<span epub:type="pagebreak" role="doc-pagebreak" id="pg{page}" title="{page}"></span>'

        def flush_notes():
            """Las notas de lo escrito hasta aquí: a «Notas» (endnotes) o al final de este archivo, junto a su llamada.
            Los lectores con notas emergentes (Kobo, Kindle, Apple Books) ocultan el aside y lo muestran al tocar la
            llamada; los demás lo dejan al final, con enlace de vuelta."""
            done = list(notes)
            notes.clear()
            if endnotes:
                all_notes.extend(done)
                return []
            tag, kind = ("div", "") if epub2 else ("aside", ' epub:type="footnote" role="doc-footnote"')
            return [f'<{tag}{kind} class="nota" id="nota{k}"><p><a href="#ref{k}">{note_mark(k)}</a>'
                    f'{"." if note_style == "1" else ""} {text}</p></{tag}>' for k, text, _ in done]

        def paragraph(b, frame=False):
            body = NOTE.sub(noteref, ICON.sub(icon_file, fix(b.html, dashes=not frame)))
            return _hyphenate(body) if hyphenate else body

        table_ends = {k: k == group[-1][0] for table, group in group_table_blocks(blocks, breaks) if table
                      for k, _ in group}
        rows, row_marks, row_keys = [], [], []
        framed = [b.kind == "p" and b.align.startswith("frame") for _, b in blocks]
        # estilo de la lista de cada párrafo ("" si no es de una): los seguidos del mismo estilo son una lista
        listed = [b.align[5:] if b.kind == "p" and b.align.startswith("list-") else "" for _, b in blocks]
        # Con viñetas en el recuadro, las líneas sin viñeta son sus datos y van sangradas (Witch 1: «HP: 10/10»)
        bulleted, run = set(), []
        for at, inside in enumerate(framed):
            if inside:
                run.append(at)
            if not inside or at == len(blocks) - 1:
                if any(_plain(blocks[j][1])[:1] in BULLETS for j in run):
                    bulleted |= set(run)
                run = []
        for at, (k, b) in enumerate(blocks):
            if b.page not in marked:
                marked.add(b.page)
                pending = b.page
            if k in table_ends:
                rows.append((paragraph(b), *table_options(b.align)))
                row_marks.append(mark())
                row_keys.append(k)
                if table_ends[k]:
                    pieces = table_parts(rows, row_marks, epub2=epub2)
                    if stamp:
                        pieces = [_stamp(piece, key) for piece, key in zip(pieces, row_keys)]
                    parts.extend(pieces)
                    rows, row_marks, row_keys = [], [], []
                continue
            frame_key = (box_kind(b.align), box_border(b.align)) if framed[at] else None
            if framed[at] and (at == 0 or not framed[at - 1]
                               or (box_kind(blocks[at - 1][1].align), box_border(blocks[at - 1][1].align)) != frame_key):
                classes = " ".join(c for c in ("marco", frame_key[0], style_border(frame_key[1])) if c)
                colors = frame_css(frame_key[1], frame_key[0])  # los colores elegidos: en línea, cada recuadro los suyos
                parts.append(f'<div class="{classes}"' + (f' style="{colors}"' if colors else "") + ">")
            if listed[at] and (at == 0 or listed[at - 1] != listed[at]):
                tag = "ul" if listed[at] in LIST_STYLES[:3] else "ol"
                parts.append(f'<{tag} class="lista" style="list-style-type: {listed[at]}">')
            own = len(parts)  # los elementos de este bloque, sin los de recuadro y lista que lo envuelven
            if b.kind == "image":
                alt = (alts or {}).get(image_key(b.image)) or ""
                for i, data in enumerate(_spread(b.image, b.layout) if b.layout else [b.image]):
                    if limit or gray or size_budget_mb:  # antes de darle nombre: el manifiesto dice el tipo por él
                        data = artwork.lighter_jpeg(data)
                    ext = image_extension(data)
                    src = f"img/b{k + first:05d}{'_' + str(i) if b.layout else ''}.{ext}"  # por bloque: una página puede tener varias
                    centered = b.align not in ("left", "right", "justify")
                    if full_page and stamp and centered and not epub2:  # la pestaña EPUB del editor: un archivo, sin partir
                        images[src] = data
                        parts.append(_full_page_block(src, data, alt))
                        continue
                    if full_page and centered:
                        if trim and ext != "gif":  # su página lleva el tamaño de la imagen que va en el libro
                            data = _trim(data)
                            trimmed.add(src)
                        images[src] = data
                        parts += flush_notes()
                        if parts:  # lo de antes de la ilustración, en su archivo
                            chunks.append((here, parts, False))
                            here = f"sec{n:03d}-{len(chunks)}.xhtml"
                        chunks.append((here, (src, data, alt), True))
                        here, parts = f"sec{n:03d}-{len(chunks)}.xhtml", []
                        continue
                    images[src] = data
                    sized = "" if b.align == "justify" else (_fit_style(data, fit) if fit else "")
                    cls = f"img img-{b.align}" if b.align in IMAGE_ALIGNS else "img"
                    parts.append(f'<div class="{cls}"><img src="{src}" alt="{html.escape(alt)}"{sized}/></div>')
            elif b.kind == "break" or k in breaks:
                if "break" in model and separator_choice(separator) == "Según el estilo" and not (b.kind == "break" and is_rule(b)):
                    sep_html = model_mark(model["break"], images)
                else:
                    sep_html = _separator(b if b.kind == "break" else Block("break", b.page), k + first, style, separator, images,
                                          separator_icon, separator_color, svg_images)
                if b.kind == "break" and not is_rule(b) and b.title:
                    anchor = f"t{k + first}"
                    sep_html = re.sub(r"<([a-zA-Z][\w:.-]*)\b", lambda m: f'<{m[1]} id="{anchor}"', sep_html, count=1)
                    parts.append(f"{mark()}{sep_html}")
                    text_label = fix(html.escape(b.title, quote=False))
                    page_label = text_label
                    if b.title.strip() == separator_subtitle_label(b, style, separator):
                        page_label = _separator_toc_icon(sep_html) or text_label
                    subtitles.setdefault(name, []).append((here, anchor, text_label, page_label))
                else:
                    parts.append(sep_html)
            elif b.kind == "heading":  # título que no es capítulo: subtítulo ("El lado de la bruja")
                level = b.tag if b.tag in HEADING_TAGS - {"h1"} else "h2"  # «Título 3» del editor: <h3>
                parts.append(f'{mark()}<{level} id="t{k + first}">{NOTE.sub(noteref, fix(b.html))}</{level}>')  # fuera: el título queda limpio
                # en el índice, texto solo: <i> no vale en el <text> del NCX y la nota no es del título
                head_label = TAGS.sub("", READING.sub("", NOTE.sub("", fix(b.html))))
                subtitles.setdefault(name, []).append((here, f"t{k + first}", head_label, head_label))
            else:
                if framed[at]:
                    bullet = _plain(b)[:1] in BULLETS  # un apartado nuevo del recuadro («◆ Equipment») se separa
                    css = ("sub" if at in bulleted and not bullet else "head" if bullet and at and framed[at - 1]
                           else "")
                    css = f"{css} {b.align.partition(':')[0][6:]}".strip()  # "frame-center": centrado dentro
                elif listed[at]:
                    css = ""
                else:
                    # Sin «ventana de estado» adivinada por los corchetes («【Nivel】 5»): la hoja no la enseñaba y
                    # partía una misma ventana en líneas con recuadro y sin él. La de verdad es un recuadro
                    css = "right" if b.align == "right" else "center" if b.align else ""
                attr = f' class="{css}"' if css else ""
                body = paragraph(b, framed[at])
                item = "li" if listed[at] else "p"
                if b.opening and not listed[at] and not framed[at]:  # estilo del editor: justificado, cita, sin sangría
                    opened = OPENING.match(double_quoted(b.opening))
                    if opened:
                        if opened[1].lower() == "table":  # en XHTML un <span> de página no puede ser hijo directo de <table>
                            parts.append(f"{mark()}{opened[0]}{body}</{opened[1]}>")
                        else:
                            parts.append(f"{opened[0]}{mark()}{body}</{opened[1]}>")
                    else:  # una etiqueta que no se entiende: el párrafo de siempre (antes, TypeError al generar)
                        parts.append(f"<{item}{attr}>{mark()}{body}</{item}>")
                else:
                    parts.append(f"<{item}{attr}>{mark()}{body}</{item}>")
                if b.image:  # lámina dentro de un párrafo de un EPUB (faithful.with_pictures)
                    images[src := f"img/b{k + first:05d}.{image_extension(b.image)}"] = b.image
                    parts.append(f'<div class="img"><img src="{src}" alt=""/></div>')
            if stamp:
                parts[own:] = [_stamp(part, k) for part in parts[own:]]
            if listed[at] and (at == len(blocks) - 1 or listed[at + 1] != listed[at]):
                parts.append("</ul>" if listed[at] in LIST_STYLES[:3] else "</ol>")
            if framed[at] and (at == len(blocks) - 1 or not framed[at + 1]
                               or (box_kind(blocks[at + 1][1].align), box_border(blocks[at + 1][1].align)) != frame_key):
                parts.append("</div>")
        parts += flush_notes()
        if parts or not chunks:
            chunks.append((here, parts, False))
        shell = book.blocks[firsts[name]].shell if name in firsts else ()
        for at, (where, content, whole) in enumerate(chunks):
            if whole:
                page = _full_page(*content, html.unescape(heading), lang, epub2, kinds[name], fit)
                fixed.add(where)
            elif shell and not shell[0] and not epub2 and not at:
                # cabecera editada (EPUB 3: en EPUB 2 no valdría); shortcut: solo en el primer archivo de texto, los
                # que siguen a una ilustración a página completa llevan la de siempre
                page = BAD_XML.sub("", shell[1] + "\n".join(content) + shell[2])
            else:
                page = _xhtml(html.unescape(heading), "\n".join(content), lang, epub2, kinds[name])
            page = link_targets(page, chapter_file.get)
            if at:
                more.setdefault(name, []).append((where, page))
            else:
                files[name] = page

    title_src = logo_src = ""  # ilustración de la página de título y logo, si van
    # por su image_key: el índice del bloque cambia al editar, la ilustración no
    data = next((b.image for b in book.blocks if title_image and b.kind == "image" and b.image
                 and image_key(b.image) == title_image), b"") if credits else b""
    if data:
        data = artwork.lighter_jpeg(data) if limit or gray or size_budget_mb else data
        title_src = f"img/titulo.{image_extension(data)}"
        images[title_src] = data
    if logo:
        try:
            data = Path(logo).read_bytes()
        except OSError:
            data = b""  # el archivo ya no está: el libro sale sin la página del logo
        if data[:4] == b"\x89PNG" or data[:3] == b"\xff\xd8\xff":
            logo_src = f"img/logo.{'png' if data[:4] == b'\x89PNG' else 'jpg'}"
            images[logo_src] = data
    synopsis = bool(synopsis and _rich(book.description))
    endnotes = bool(endnotes and all_notes)

    # el mismo libro exportado otra vez conserva su identificador: el lector no lo duplica ni pierde la posición
    uid = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, f'{book.series}|{book.volume}|{book.title}|{book.author}')}"
    title = html.escape(book.title)
    meta = _metadata(book, epub2) + [GENERATOR]
    if not epub2:
        meta.append(f'<meta property="dcterms:modified">{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}</meta>')
        described = any(b.kind == "image" and image_key(b.image) in (alts or {}) for b in book.blocks)
        meta += _accessibility(bool(images), described)
    nav_props, cover_props = ("", "") if epub2 else (' properties="nav"', ' properties="cover-image"')
    manifest = [] if epub2 else [f'<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml"{nav_props}/>']
    manifest += [  # EPUB 2 no tiene nav.xhtml: su índice es toc.ncx
        '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
        '<item id="css" href="style.css" media-type="text/css"/>',
        f'<item id="cover-image" href="cover.jpg" media-type="image/jpeg"{cover_props}/>',
        '<item id="cover" href="cover.xhtml" media-type="application/xhtml+xml"/>',
    ]
    # un separador hecho icono es SVG dentro del XHTML: EPUB 3 pide la propiedad svg en su archivo
    manifest += [f'<item id="s{k}" href="{name}" media-type="application/xhtml+xml"'
                 f'{" properties=\"svg\"" if not epub2 and "<svg" in files[name] else ""}/>' for k, name in enumerate(files)]
    ids = {name: f"s{k}" for k, name in enumerate(files)}
    manifest += [f'<item id="{ids[name]}p{j}" href="{where}" media-type="application/xhtml+xml"'
                 f'{" properties=\"svg\"" if not epub2 and "<svg" in page else ""}/>'
                 for name in files for j, (where, page) in enumerate(more.get(name, ()), 1)]
    manifest += [f'<item id="i{k}" href="{src}" media-type="{IMAGE_MEDIA[src.rsplit(".", 1)[1]]}"/>'
                 for k, src in enumerate((*images, *(svg_images or ())))]
    eff_target = "epub2" if epub2 else target
    faces, fonts = font_faces(font, heading_font)
    css = sheet_css(
        style, title_style,
        (toc_style, toc_heading_align, toc_sub_layout, toc_sub_style,
         toc_reading_format if reading else "Junto al título"),
        toc_reading_total, indent_all, whole_words, faces, box_style,
        template, separator_color, css_extra, target=eff_target,
    )
    # El CSS propio del editor, detrás: gana sobre el de la app y Estilo, Letra y Perfil siguen cambiándolo; una hoja
    # completa (con las reglas de la app tocadas o quitadas) la sustituye entera (no se degrada css_overrides)
    css = own_css(css, (book.css_overrides or {}).get("OEBPS/style.css", ""))
    style_fonts, style_faces = named_style_fonts(book.named_styles, fonts, css)
    fonts.update(style_fonts)
    if style_css := named_styles_css(book.named_styles):
        css += "\n" + degrade(style_faces + style_css, eff_target)
    own = book.css_overrides or {}

    def mine(name, text):
        """Un archivo editado a mano en el explorador del editor (la portada, una página de ilustración). Si la app
        escribe ahora otra cosa en ese nombre que cuando se editó (own[name + "#base"]), lo editado se lleva a lo
        nuevo (merge_edits); si ya no casa (otro capítulo o ilustración), va el de la app."""
        if name == "OEBPS/style.css" or name not in own:
            return text
        base = own.get(name + "#base")
        if base is None or base == text:
            return own[name]
        if re.fullmatch(r"[0-9a-f]{16}", base):  # revisión de antes: solo su huella
            return own[name] if base == file_key(text.encode("utf-8")) else text
        merged = merge_edits(base.split("\n"), own[name].split("\n"), text.split("\n"))
        return text if merged is None else "\n".join(merged)

    # Fuentes seleccionadas en el texto (<span style="font-family: …">): incrustarlas para que se vean en lectores y MuPDF
    section_texts = [mine(f"OEBPS/{name}", text) for name, text in files.items()]
    section_texts += [mine(f"OEBPS/{where}", page) for name in files for where, page in more.get(name, ())]
    inline_css, inline_fonts = inline_font_faces(section_texts, css)
    if inline_css:
        css = inline_css + css
        fonts.update(inline_fonts)

    css, denied_fonts, whole_fonts = screen_epub_fonts(fonts, css)
    manifest += [f'<item id="f{k}" href="{src}" media-type="application/vnd.ms-opentype"/>' for k, src in enumerate(fonts)]
    # Orden de la referencia (Sigil): portada, sinopsis, láminas, página de título, logo, índice, lectura, notas
    front = [next(iter(files))] if sections and sections[0][0] == "Ilustraciones" else []
    # 86: tras las láminas del principio viene su capítulo «Ilustraciones»; el índice decía el nombre dos veces
    doubled = bool(front) and len(sections) > 1 and sections[1][0].strip().casefold() == "ilustraciones"
    extra = [("synopsis", "sinopsis.xhtml", synopsis)] + [(name, name, True) for name in front] + [
        ("credits", "credits.xhtml", credits), ("logo", "logo.xhtml", bool(logo_src)),
        ("contents", "contents.xhtml", contents)]
    spine_pairs = [("OEBPS/cover.xhtml", '<itemref idref="cover"/>')]

    def refs(name):
        """Las entradas del spine de una sección: su archivo y los que siguen a sus ilustraciones a página completa,
        que en EPUB 3 son de página fija: Apple Books, Kobo y Thorium las muestran sin márgenes."""
        own = [(ids[name], name)] + [(f"{ids[name]}p{j}", where) for j, (where, _) in enumerate(more.get(name, ()), 1)]
        props = ' properties="rendition:layout-pre-paginated rendition:spread-none"'
        return [(f"OEBPS/{where}", f'<itemref idref="{ident}"{props if where in fixed and not epub2 else ""}/>')
                for ident, where in own]
    contents_svg = (not epub2 and contents and toc_subtitles
                    and any("<svg" in shown_html for subs in subtitles.values() for _, _, _, shown_html in subs))
    for ident, href, on in extra:
        if on and href in files:
            spine_pairs += refs(href)
        elif on:
            props = ' properties="svg"' if ident == "contents" and contents_svg else ""
            manifest.append(f'<item id="{ident}" href="{href}" media-type="application/xhtml+xml"{props}/>')
            spine_pairs.append((f"OEBPS/{href}", f'<itemref idref="{ident}"/>'))
    spine_pairs += [pair for name in files if name not in front for pair in refs(name)]
    if endnotes:
        manifest.append('<item id="notas" href="notas.xhtml" media-type="application/xhtml+xml"/>')
        spine_pairs.append(("OEBPS/notas.xhtml", '<itemref idref="notas"/>'))
    taken_paths = {f"OEBPS/{n}" for n in (
        "content.opf", "nav.xhtml", "toc.ncx", "style.css", "cover.jpg", "cover.xhtml",
        "contents.xhtml", "credits.xhtml", "sinopsis.xhtml", "logo.xhtml", "notas.xhtml",
        *files, *(w for items in more.values() for w, _ in items), *images, *(svg_images or ()), *fonts)}
    extra_entries, linked_css = prepare_extra_entries(book.extra_files, taken_paths, "OEBPS", epub2=epub2)
    extra_spine = []
    for k, (zip_path, href, data, media, props, entry) in enumerate(extra_entries):
        ident = f"ext{k}"
        manifest.append(f'<item id="{ident}" href="{href}" media-type="{media}"{props}/>')
        if is_extra_xhtml(zip_path):
            extra_spine.append((zip_path, f'<itemref idref="{ident}"/>', entry.get("spine", "end")))
    spine = [ref for _, ref in place_extra_in_spine(spine_pairs, extra_spine)]
    # Inicio de la lectura: el primer capítulo (no "Inicio", que son las láminas del principio)
    reading_start = next((name for name, sec in zip(files, sections) if sec[1]), next(iter(files), "cover.xhtml"))
    manifest_xml, spine_xml, meta_xml = "\n".join(manifest), "\n".join(spine), "\n".join(meta)
    opf_ns = ' xmlns:opf="http://www.idpf.org/2007/opf"' if epub2 else ""
    opf = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="{'2.0' if epub2 else '3.0'}" unique-identifier="uid">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"{opf_ns}>
<dc:identifier id="uid">{uid}</dc:identifier>
<dc:title id="title">{title}</dc:title>
{meta_xml}
<dc:language>{lang}</dc:language>
<meta name="cover" content="cover-image"/>
</metadata>
<manifest>
{manifest_xml}
</manifest>
<spine toc="ncx">
{spine_xml}
</spine>
<guide>
<reference type="cover" title="Portada" href="cover.xhtml"/>
{'<reference type="toc" title="Índice" href="contents.xhtml"/>' if contents else ''}
<reference type="text" title="Inicio de la lectura" href="{reading_start}"/>
</guide>
</package>
"""
    # Índice en dos niveles: cada sección y, dentro, sus subtítulos con enlace a su ancla; bajo la portadilla de un
    # capítulo, también los capítulos que la siguen
    nav_subs_on = toc_nav_has_subtitles(toc_subtitles, toc_nav_subtitles)
    items, front_shown, shown, points, order, total_minutes = [], [], [], [], 0, 0
    card = None  # portadilla abierta: (su entrada en el índice y en «Contenido», sus hijos en cada uno, su navPoint)

    def close():
        head, head_shown, kids, kids_shown, point = card
        items.append(head + (f"<ol>{kids}</ol>" if kids else "") + "</li>")
        shown.append(head_shown + (f"<ol>{kids_shown}</ol>" if kids_shown else "") + "</li>")
        points.append(point + "</navPoint>")

    for (name, sec) in zip(files, sections):
        t = sec[0]
        if doubled and name in front:
            continue
        # Farming Life 1: el capítulo es una portadilla sin texto y los marcadores del PDF, sus episodios
        opens = sec[1] and CARD_TITLE.match(t) and not any(b.kind == "p" for _, b in sec[2])
        if card and (opens or BACK_MATTER.match(t)):
            close()
            card = None
        subs_page = subtitles.get(name, []) if toc_subtitles else []
        subs_nav = subtitles.get(name, []) if nav_subs_on else []
        children_nav = "".join(f'<li><a href="{where}#{anchor}">{text}</a></li>' for where, anchor, text, _ in subs_nav)
        children_shown = toc_subtitles_html([(f"{where}#{anchor}", shown_html) for where, anchor, _, shown_html in subs_page],
                                            toc_sub_layout)
        minutes = reading_minutes([b for _, b in sec[2]]) if (reading or toc_reading_total) else 0
        if sec[1]:
            total_minutes += minutes
        extra = toc_reading_html(minutes, toc_reading_format) if (reading and minutes) else ""
        order += 1  # playOrder: el capítulo antes que sus subtítulos, todos correlativos
        point = (f'<navPoint id="n{order}" playOrder="{order}"><navLabel><text>{fix(html.escape(t, quote=False))}</text></navLabel>'
                 f'<content src="{name}"/>')
        for where, anchor, text, _ in subs_nav:
            order += 1
            point += (f'<navPoint id="n{order}" playOrder="{order}"><navLabel><text>{text}</text></navLabel>'
                      f'<content src="{where}#{anchor}"/></navPoint>')
        label = fix(html.escape(t, quote=False))
        head = f'<li><a href="{name}">{label}</a>'
        head_shown = (f'<li>{extra.lstrip()}<a href="{name}">{label}</a>'
                      if (extra and toc_reading_format == "Alineado a la derecha") else head + extra)
        if opens:  # sus hijos: los subtítulos que tenga y los capítulos que la siguen
            card = [head, head_shown, children_nav, children_shown, point]
            continue
        nested_nav = f"<ol>{children_nav}</ol>" if subs_nav else ""
        nested_shown = f"<ol>{children_shown}</ol>" if subs_page else ""
        entry, entry_shown, point = head + nested_nav + "</li>", head_shown + nested_shown + "</li>", point + "</navPoint>"
        if card:
            card[2] += entry
            card[3] += entry_shown
            card[4] += point
        else:
            items.append(entry)
            if name in front:
                if toc_inc_front_imgs:
                    front_shown.append(entry_shown)
            else:
                shown.append(entry_shown)
            points.append(point)
    if card:
        close()
    # El índice del lector también lleva las páginas preliminares, en el orden del libro; toc.ncx no: es el índice
    # del PDF (write_pdf) y su «Contenido» numera solo la lectura
    toc_heading = (toc_title or "").strip() or "Contenido"
    toc_heading_html = html.escape(toc_heading, quote=False)
    entry = lambda href, text: f'<li><a href="{href}">{text}</a></li>'
    items = ([entry("cover.xhtml", "Cubierta")] + [entry("sinopsis.xhtml", "Sinopsis")] * synopsis
             + items[:len(front) - doubled] + [entry("credits.xhtml", "Página de título")] * bool(credits)
             + [entry("contents.xhtml", toc_heading_html)] * bool(contents) + items[len(front) - doubled:]
             + [entry("notas.xhtml", "Notas")] * endnotes)
    shown_all = ([entry("sinopsis.xhtml", "Sinopsis")] * bool(toc_inc_synopsis and synopsis)
                 + front_shown
                 + [entry("credits.xhtml", "Página de título")] * bool(toc_inc_credits and credits)
                 + shown
                 + [entry("notas.xhtml", "Notas")] * bool(toc_inc_notes and endnotes))
    items, shown, points = "\n".join(items), "\n".join(shown_all), "\n".join(points)
    # Puntos de referencia: los botones "Ir a la portada / al índice / al inicio" de los lectores
    marks = [("cover", "cover.xhtml", "Portada")] + [("titlepage", "credits.xhtml", "Página de título")] * bool(credits)
    # Sin página «Contenido», ninguna: nav.xhtml no está en el spine y enlazarlo es un error de epubcheck (RSC-011)
    marks += [("toc", "contents.xhtml", "Índice")] * bool(contents) + [("bodymatter", reading_start, "Inicio de la lectura")]
    for etype, label in (("prologue", "Prólogo"), ("epilogue", "Epílogo"), ("afterword", "Palabras del autor")):
        found = next((name for name in files if kinds[name][1] == etype), None)
        marks += [(etype, found, label)] if found else []
    marks += [("endnotes", "notas.xhtml", "Notas")] * endnotes
    landmarks = ('<nav epub:type="landmarks" id="landmarks" hidden="hidden"><ol>'
                 + "".join(f'<li><a epub:type="{etype}" href="{href}">{label}</a></li>' for etype, href, label in marks)
                 + '</ol></nav>')
    page_list = ('\n<nav epub:type="page-list" id="page-list" hidden="hidden"><ol>'
                 + "".join(f'<li><a href="{name}#pg{page}">{page}</a></li>' for name, page in pages)
                 + "</ol></nav>") if pages else ""
    nav = _xhtml("Índice", f'<nav epub:type="toc" role="doc-toc" id="toc"><h1>Índice</h1><ol>\n{items}\n</ol></nav>\n{landmarks}'
                 f"{page_list}", lang)
    total_html = (f'<p class="toc-total">{toc_reading_total_text(total_minutes)}</p>\n'
                  if (toc_reading_total and total_minutes) else "")
    contents_page = _xhtml(toc_heading, f'<h1 class="toc" id="titulo">{toc_heading_html}</h1>\n{total_html}<ol class="toc">\n{shown}\n</ol>',
                           lang, epub2, ("frontmatter", "", ""))
    ncx = f"""<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
<head><meta name="dtb:uid" content="{uid}"/></head>
<docTitle><text>{title}</text></docTitle>
<navMap>
{points}
</navMap>
</ncx>
"""
    doc_cover = "" if epub2 else ' role="doc-cover"'
    cover = _xhtml(book.title, f'<div class="img"><img{doc_cover} src="cover.jpg" alt="Portada"/></div>', lang, epub2,
                   ("frontmatter", "cover", ""))
    credits_page = _title_page(book, title_src, lang, epub2)
    synopsis_page = _xhtml("Sinopsis", '<h1 id="titulo">Sinopsis</h1>\n'
                           + "\n".join(f"<p>{line}</p>" for line in _rich(book.description)), lang, epub2,
                           ("frontmatter", "abstract", "doc-abstract"))
    logo_page = _xhtml("Logo", f'<div class="logo"><img src="{logo_src}" alt="Logo"/></div>', lang, epub2,
                       ("frontmatter", "colophon", "doc-colophon"))
    back = "" if epub2 else ' role="doc-backlink"'
    notes_page = _xhtml("Notas", '<h1 id="titulo">Notas</h1>\n<ol class="notes">\n' + "\n".join(
        f'<li id="nota{k}"><p><a href="{where}#ref{k}"{back}>{note_mark(k)}</a> {text}</p></li>'
        for k, text, where in all_notes) + "\n</ol>", lang, epub2, ("backmatter", "endnotes", "doc-endnotes"))

    # Solo se escriben estas páginas: sus caracteres (y los del índice y las notas) son los que necesita la fuente.
    pieces = dict(files)  # todos los archivos de las secciones, los que siguen a una ilustración incluidos
    pieces.update((where, page) for name in files for where, page in more.get(name, ()))
    bookmark_files = {key: name for name, page in pieces.items() for key in _WORD_ID.findall(page)}
    for name, page in pieces.items():
        pieces[name] = _WORD_HREF.sub(  # sin su destino (párrafo borrado, sección quitada), texto sin enlace
            lambda m: "" if m[1] not in bookmark_files
            else m[0] if bookmark_files[m[1]] == name else f'href="{bookmark_files[m[1]]}#{m[1]}"', page)
    written = [cover, nav, *pieces.values()]
    if contents:
        written.append(contents_page)
    written.extend(page for on, _, page in ((credits, "credits.xhtml", credits_page),
                                            (synopsis, "sinopsis.xhtml", synopsis_page),
                                            (logo_src, "logo.xhtml", logo_page), (endnotes, "notas.xhtml", notes_page))
                   if on)
    written.extend(data.decode("utf-8", "ignore") for _, _, data, media, _, _ in extra_entries
                   if media == "application/xhtml+xml")
    chars = _needed_chars(written)

    tmp = partial_path(out_path)
    try:
        # la vista previa sin comprimir: comprimir era más de un tercio de lo que tardaba al escribir
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED if preview else zipfile.ZIP_DEFLATED) as z:
            z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
            z.writestr("META-INF/container.xml", CONTAINER)
            z.writestr("OEBPS/content.opf", mine("OEBPS/content.opf", BAD_XML.sub("", opf)))  # controles pegados fuera
            if not epub2:  # en EPUB 2 el índice es toc.ncx
                z.writestr("OEBPS/nav.xhtml", mine("OEBPS/nav.xhtml", nav))
            if contents:
                z.writestr("OEBPS/contents.xhtml", inject_css_links(mine("OEBPS/contents.xhtml", contents_page), "OEBPS/contents.xhtml", linked_css))
            for on, name, text in ((credits, "credits.xhtml", credits_page), (synopsis, "sinopsis.xhtml", synopsis_page),
                                   (logo_src, "logo.xhtml", logo_page), (endnotes, "notas.xhtml", notes_page)):
                if on:
                    text = inject_css_links(mine(f"OEBPS/{name}", text), f"OEBPS/{name}", linked_css)
                    z.writestr(f"OEBPS/{name}", _kepub(text) if kepub else text)
            z.writestr("META-INF/com.apple.ibooks.display-options.xml", APPLE_OPTIONS)
            z.writestr("OEBPS/toc.ncx", mine("OEBPS/toc.ncx", BAD_XML.sub("", ncx)))
            z.writestr("OEBPS/style.css", css)
            z.writestr("OEBPS/cover.xhtml", inject_css_links(mine("OEBPS/cover.xhtml", cover), "OEBPS/cover.xhtml", linked_css))
            cover_data = book.cover or (artwork.text_cover(book) if title_cover and not preview else b"")
            if cover_data and image_extension(cover_data) != "jpg":
                with contextlib.suppress(ValueError):  # BookError, dañada: el libro sale igual y check_epub la señala
                    cover_data = to_jpeg(cover_data)
            if not size_budget_mb:
                z.writestr("OEBPS/cover.jpg", _shrink(cover_data, limit) if limit and cover_data else cover_data)
            total, done = len(pieces) + len(images) + 1, 1
            if progress:
                progress(done, total)
            for name, text in pieces.items():  # una página fija no tiene frases que contar: sin koboSpan
                text = inject_css_links(mine(f"OEBPS/{name}", text), f"OEBPS/{name}", linked_css)
                z.writestr(f"OEBPS/{name}", _kepub(text) if kepub and name not in fixed else text)
                done += 1
                if progress:
                    progress(done, total)
            for zip_path, _, data, _, _, _ in extra_entries:
                z.writestr(zip_path, data)
            for src, original in list(images.items()):
                if src.endswith(".gif"):  # las operaciones de preprensa descartarían los fotogramas
                    z.writestr(f"OEBPS/{src}", original)
                    if size_budget_mb:
                        del images[src]
                    done += 1
                    if progress:
                        progress(done, total)
                    continue
                data = _trim(original) if trim and src not in trimmed else original
                data = _gray(data) if gray else data
                if size_budget_mb:  # al final: cuánto les toca depende de lo que pese todo lo demás
                    images[src] = artwork.in_format(data, original)
                    continue
                z.writestr(f"OEBPS/{src}", artwork.in_format(_shrink(data, limit) if limit else data, original))
                done += 1
                if progress:
                    progress(done, total)
            for src, data in (svg_images or {}).items():
                z.writestr(f"OEBPS/{src}", data)
            do_subset = (not preview) if subset_fonts is None else bool(subset_fonts)
            reduced = {}  # una misma fuente puede servir de texto y de títulos: reducirla una sola vez
            for src, font_target in fonts.items():
                path, ttc_idx = font_target if isinstance(font_target, tuple) else (font_target, 0)
                key = (path, ttc_idx)
                if key not in reduced:
                    # la vista previa no se lleva a ningún lector: reducir eran ~0,3 s por fuente cada vez
                    reduced[key] = font_data(path, ttc_idx, chars if do_subset and src not in whole_fonts else None)
                z.writestr(f"OEBPS/{src}", reduced[key])
            if size_budget_mb:
                (ready, _), _ = artwork.limit_book(
                    cover_data, images, size_budget_mb, artwork.zip_overhead(z.infolist(), ["OEBPS/cover.jpg", *(
                        f"OEBPS/{src}" for src in images)]), limit,
                    progress and (lambda n, of: progress(done + (total - done) * n // of, total)))
                z.writestr("OEBPS/cover.jpg", ready.pop("cover", b""), compress_type=zipfile.ZIP_STORED)
                for src, data in ready.items():
                    z.writestr(f"OEBPS/{src}", data, compress_type=zipfile.ZIP_STORED)
        os.replace(tmp, out_path)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    return _SectionStarts(firsts, denied_fonts) if denied_fonts else firsts


