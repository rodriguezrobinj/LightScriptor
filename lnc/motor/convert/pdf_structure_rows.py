"""Detección estructural previa a los párrafos: marcadores, índice impreso, columnas, marcos y perfiles."""

import collections
import html
import re
import unicodedata
from dataclasses import dataclass, field

import pymupdf

from .markup import SCENE_BREAK
from .model import Row
from .pdf_headings import (
    CHAPTER_LABEL,
    DOT_LEADER,
    HEADING_DECOR,
    KEYWORDS,
    LABEL_DECOR,
    SHOUT,
    TOC_TITLE,
    _initial,
    _is_heading,
    _is_toc,
    _key,
    _links_only,
    _title_prefix,
    _toc_entries,
)
from .pdf_layout import _borderless_tables, _column_layout, _frames, _word_tables
from .pdf_ocr import _image_lines, _image_title, _renumber
from .pdf_paragraphs import dialogue_indent
from .pdf_profile import _document_profile
from .pdf_title_art import VECTOR_MAX_BANDS, band_digest, ocr_title, remove_band_drawings, vector_title_bands
from .sections import BARE_PART, LINKS
from .structure import title_role


EXTRA_SUBTITLE = re.compile(r"historia extra\s*:", re.I)
BROKEN_SMALL_CAPS = re.compile(r"\w*[\u0100-\u024f]\w*[\u0100-\u024f]\w*(?: \d+)?")
GLUED_CHAPTER = re.compile(r"(?:chapter|cap[ií]tulo)\s+\d+(?=[^\W\d_])", re.I)


@dataclass
class StructurePlan:
    """Estructura previa a los párrafos: marcadores, índice, columnas, marcos, perfiles y bordes."""

    outline_entries: list
    marked_pages: set
    bookmarks: dict
    toc_pages: set
    toc_sub: set
    columns: dict
    frames: list
    first_chapter: int
    inside_pages: list
    profiles: list
    indent_style: bool
    dialogue_left: tuple | None
    apart: set
    borders: set
    pages: list
    page_infos: list
    tables: list
    ocr_cache: dict = field(default_factory=dict)
    ocr_titles: set = field(default_factory=set)
    ocr_blocks: dict = field(default_factory=dict)
    drawings: list = field(default_factory=list)
    body: float = 0.0
    subtitle_keys: dict = field(default_factory=dict)
    drawn_breaks: set = field(default_factory=set)


def in_contents(r, toc_exact, toc_long):
    """¿Coincide la fila con una entrada del índice impreso sin ser un enlace ni un grito de diálogo?"""
    key = _key(r.text)
    # un enlace del índice («PATREON.COM/…», Mitsuha 11) es publicidad, no un título
    # empieza como un título (mayúscula o cifra): «inicio» a media frase es prosa
    initial = r.text.lstrip(LABEL_DECOR + HEADING_DECOR)[:1]
    # una clave corta con «!», «?» o comillas al final es un grito del diálogo («¡VAN!», Easygoing 1 A5)
    shout = len(key) < 10 and r.text.rstrip()[-1:] in "!?»\"”’)…"
    return (bool(key) and not (r.drop_cap or _initial(r.text)) and len(r.text) <= 90
            and not r.text.endswith((".", ",", ";")) and not LINKS.search(r.text)
            and (initial.isupper() or initial.isdigit()) and not shout) and (
        key in toc_exact or (len(key) >= 10 and any(
            len(key) <= len(tk) + 20 and (_title_prefix(tk, key) or _title_prefix(key, tk)) for tk in toc_long)))


def mark_headings(i, rows, hits, body, bookmarks, frames, widths, heights, toc_pages, first_marked_chapter,
                  subtitle_styles, toc_long):
    """Marca qué filas de la página i son títulos o subtítulos usando marcadores, índice impreso y estilos."""
    normal = [r for r in rows if abs(r.size - body) < 0.5]
    left, right = min((r.x0 for r in normal), default=0), max((r.x1 for r in normal), default=0)
    page_marks = bookmarks[i]
    # Jitsu wa Ore 3 enmarca solo el título de portada, y Kage 5 enmarca toda la portadilla.
    local_frames = [f for f in frames[i] if abs(f) < widths[i] * heights[i] * 0.7 and any(
        f.x0 <= (r.x0 + r.x1) / 2 <= f.x1 and f.y0 <= r.y - r.size * 0.35 <= f.y1 for r in normal)]
    infer_subtitles = i not in toc_pages
    run = ""  # clave del título del índice que van formando las líneas de arriba (toc_hit y las que lo siguen)
    for j, r in enumerate(rows):
        if r.drop_cap or _initial(r.text):
            run = ""
            # «Al otro lado del espe-» / «jo»: no es una capitular, sino el final de una palabra del título
            above = rows[j - 1] if j else r
            r.heading = (above.heading and above.text.endswith("-") and r.text[:1].islower() and above.typeface == r.typeface
                         and abs(above.size - r.size) < 0.5 and r.y - above.y < 2 * r.size)
            continue
        key = _key(r.text) if page_marks else ""
        marked = key in page_marks or (r.bold and len(key) >= 4 and any(
            _title_prefix(key, mark) if mark.startswith(key) else key in mark for mark in page_marks))
        # Eminence 7 A5 en inglés pega al índice fragmentos de prosa como «CHAPTER 5Was it …».
        if i < first_marked_chapter and not marked and GLUED_CHAPTER.match(r.text):
            continue
        toc_hit = id(r) in hits
        r.starts = toc_hit or (len(key) >= 4 and any(_title_prefix(key, mark) for mark in page_marks))
        r.subtitle = False
        # The World's Strongest Witch: «Obtained Title: …» va en negrita algo más grande, pero con la sangría
        # del párrafo y sin centrar: es texto destacado. Los subtítulos van al margen o centrados
        heading = (_is_heading(r, body) and not (
            normal and r.size < body * 1.3 and r.x0 > left + body * 0.8 and not KEYWORDS.match(r.text)
            and abs((r.x0 + r.x1 - left - right) / 2) > (right - left) * 0.05)
            or (r.bold and bool(BARE_PART.fullmatch(r.text.strip()))))
        # Maryoku 1, pág. 171: «Historia extra: …» comparte tamaño con la narración y lleva aire.
        if ((subtitle_styles or r.bold) and infer_subtitles and len(r.text) <= 100
                and j + 1 < len(rows) and not (marked or toc_hit)):
            known_style = (r.size, r.typeface) in subtitle_styles
            extra = r.bold and abs(r.size - body) < 0.5 and EXTRA_SUBTITLE.match(r.text)
            if (known_style or extra) and (abs(r.x0 - left) <= body * 0.5
                    or abs((r.x0 + r.x1 - left - right) / 2) <= (right - left) * 0.05):
                following = rows[j + 1]
                before = r.y - rows[j - 1].y if j else float("inf")
                r.subtitle = (len(following.text) >= 30 and bool(_key(r.text)) and following.typeface != r.typeface
                              and before >= body * 1.45 and following.y - r.y >= body * 1.45)
        # The World's Strongest Witch: la cabecera de una ventana de estado pertenece al marco.
        if (heading or r.subtitle) and not (marked or toc_hit) and (
                any(f.x0 <= (r.x0 + r.x1) / 2 <= f.x1 and f.y0 <= r.y - r.size * 0.35 <= f.y1
                    for f in local_frames) or SHOUT.fullmatch(r.text)
                # «¡A CUBIERTO!» centrado y grande entre dos párrafos es un grito, no un capítulo
                or 0 < j < len(rows) - 1 and r.text[:1] in "¡«“\"—" and r.text.rstrip("»”\"")[-1:] == "!"
                and r.text.isupper() and all(abs(rows[k].size - body) < 0.5 for k in (j - 1, j + 1))):
            heading = r.subtitle = False
        r.heading = marked or toc_hit or heading or r.subtitle
        # Nia Liston 4, pág. 183: un título del índice en dos líneas con letra solo algo mayor que la del texto
        # es título por el índice, y su segunda línea sola no casa con la entrada: la sigue si es pegada, de su
        # misma letra y juntas son el principio de una entrada del índice
        prev = rows[j - 1] if j else None
        joined = _key(run + r.text) if run and prev is not None else ""
        if (not r.heading and joined and abs(prev.size - r.size) < 0.5 and prev.typeface == r.typeface
                and r.y - prev.y < 2 * r.size and any(_title_prefix(joined, tk) for tk in toc_long)):
            r.heading = True
        run = (run + r.text if joined and r.heading else r.text if toc_hit else "")


def _banner_titles(doc, image_lines, marked_pages, cache=None):
    # Varias portadillas pueden ocupar el mismo sitio. Solo entonces hace falta comparar sus imágenes.
    spots = collections.Counter(tuple(round(v) for v in b) for boxes in image_lines for b, _ in boxes)
    wanted = {tuple(round(v) for v in b) for i, boxes in enumerate(image_lines, 1) if i not in marked_pages
              for b, _ in boxes}
    bands, counts = [], collections.Counter()
    # Más títulos cortos en el mismo sitio no trae un libro; el número de página dibujado sale en casi todas
    repeats = max(15, len(doc) // 10)
    for i, boxes in enumerate(image_lines):
        infos = None
        for b, short in boxes:
            spot = tuple(round(v) for v in b)
            # Una imagen corta en el mismo sitio de muchas páginas es su número o un logo: leerla solo gasta tiempo
            if spot not in wanted or short and spots[spot] > repeats:
                continue
            if spots[spot] > 2:
                if infos is None:
                    infos = doc[i].get_image_info(hashes=True)
                spot = spot, tuple(info["digest"] for info in infos if b.contains(pymupdf.Rect(info["bbox"])))
            counts[spot] += 1
            bands.append((i, b, short, spot))
    return [(i, b, text) for i, b, short, spot in bands if i + 1 not in marked_pages and counts[spot] <= 2
            and (text := ocr_title(doc[i], b, cache, reader=_image_title)) and (not short or KEYWORDS.match(text))]


def _vector_titles(doc, pages, drawings, tables, frames, body, marked_pages, toc_pages, cache):
    """Títulos vectoriales por encima del primer texto de cuerpo o en páginas sin cuerpo (máx. 2 bandas/página)."""
    raw, counts = [], collections.Counter()
    for i, (page, rows) in enumerate(zip(doc, pages)):
        if i + 1 in marked_pages or i in toc_pages or not drawings[i]:
            continue
        body_rows = [r for r in rows if abs(r.size - body) < 0.5]
        first_body = min((r.y - r.size for r in body_rows), default=None)
        avoid = [t.box for t in tables[i]] + frames[i]
        bands = vector_title_bands(page, drawings[i], rows, body, avoid, cache=cache)
        if first_body is not None:
            bands = [b for b in bands if b.y1 <= first_body + body * 0.5]
        for b in bands[:VECTOR_MAX_BANDS]:
            # Una plantilla fija puede llevar números distintos sobre la misma caja.
            spot = tuple(round(v) for v in b), band_digest(page, b, cache)
            counts[spot] += 1
            raw.append((i, b, spot))
    # Un encabezado vectorial repetido en el mismo sitio de muchas páginas no es un título de capítulo.
    return [(i, b, text) for i, b, spot in raw if counts[spot] <= 2
            and (text := ocr_title(doc[i], b, cache, reader=_image_title))]


def _normalize_outline(entries):
    """Si hay un único marcador raíz de nivel 1 (título del libro/volumen, no un capítulo) y varios de nivel 2
    que parecen capítulos, descarta la raíz y sube un nivel a sus hijos."""
    first_child = next((i for i, (lvl, _, _) in enumerate(entries) if lvl == 2), len(entries))
    # «Portada» u otro marcador sin hijos antes del primer hijo no es la raíz: se queda en nivel 1. Un capítulo
    # sí cuenta como raíz: si el nivel 1 ya tiene capítulos, el esquema no se toca.
    loose = {i for i in range(first_child - 1) if entries[i][0] == 1 and entries[i + 1][0] == 1
             and not TOC_TITLE.fullmatch(entries[i][1].strip()) and title_role(entries[i][1]) != "chapter"}
    root = [t for i, (lvl, t, _) in enumerate(entries)
            if lvl == 1 and i not in loose and not TOC_TITLE.fullmatch(t.strip())]
    level2 = [t for lvl, t, _ in entries if lvl == 2 and not TOC_TITLE.fullmatch(t.strip())]
    if (len(root) == 1 and title_role(root[0]) != "chapter" and len(level2) >= 2
            and sum(title_role(t) in ("chapter", "back") for t in level2) >= 2):
        return [(max(1, lvl - 1), t, p) for i, (lvl, t, p) in enumerate(entries) if lvl > 1 or i in loose]
    return entries


def prepare_structure(doc, pages, page_infos, fragments, tables, drawings, heights, widths, body, n):
    """Analiza marcadores, índice impreso, columnas, marcos, títulos, tablas sin borde y perfiles antes de armar
    los párrafos."""
    outline_entries = _normalize_outline([(level, title, p) for level, title, p in doc.get_toc() if 1 <= p <= n])
    for level, title, p in outline_entries:
        label, _, name = title.partition(":")
        rows = pages[p - 1]
        if level != 1 or not name or not CHAPTER_LABEL.fullmatch(label):
            continue
        # Eminence 7 A5: la etiqueta en versalitas tiene un mapa de glifos dañado; el marcador la completa.
        for r, following in zip(rows[:3], rows[1:4]):
            if (BROKEN_SMALL_CAPS.fullmatch(r.text) and 0 < following.y - r.y < 2.2 * following.size
                    and abs(r.x0 + r.x1 - following.x0 - following.x1) < 2 * body
                    and (key := _key(unicodedata.normalize("NFKC", following.text)))
                    and _key(unicodedata.normalize("NFKC", name)).startswith(key)):
                r.text = label
                r.html = html.escape(label)
                break
    # Oukoku 3: el título está en una imagen. En Mitsuha 7 el marcador de esa página lo lee mejor.
    ocr_cache, ocr_titles = {}, set()
    marked_pages = {p for _, _, p in outline_entries}
    image_lines = [_image_lines(page, rows, infos, body) if infos else []
                   for page, rows, infos in zip(doc, pages, page_infos)]
    found = _banner_titles(doc, image_lines, marked_pages, ocr_cache)
    # Con huecos entre títulos del OCR, no se puede deducir la numeración de sus vecinos.
    titles = [_renumber([text])[0] for *_, text in found] if marked_pages else _renumber([text for *_, text in found])
    for (i, b, _), text in zip(found, titles):
        pages[i] = sorted(pages[i] + [Row(text, html.escape(text), b.x0, b.x1, b.y1, round(body * 1.5, 1), True,
                                          box=tuple(b), from_ocr=True)], key=lambda r: r.y)
        ocr_titles.add((i + 1, _key(text)))
        # Sus trozos ya son texto: el guion o adorno centrado entre dos líneas de un título alineado a la izquierda
        # (Farming Life 2) queda dentro de la franja vertical de b aunque caiga a la derecha de b.x1.
        page_infos[i] = [
            info for info in page_infos[i]
            if not (
                b.contains(r := pymupdf.Rect(info["bbox"]))
                or (b.y0 - 2 <= r.y0 and r.y1 <= b.y1 + 2 and r.height <= 2 * body and r.width <= 0.3 * widths[i])
            )
        ]
    # Título por tamaño o negrita, o porque el PDF lo marca: hay subtítulos del tamaño del texto
    # ("El lado de la bruja") que solo se distinguen por su marcador de nivel 2.
    bookmarks = collections.defaultdict(set)
    subtitle_keys = collections.defaultdict(set)
    for level, title, p in outline_entries:
        if key := _key(title):
            bookmarks[p - 1].add(key)
            if level > 1:
                subtitle_keys[p - 1].add(key)
    # Strongest Exorcist 2-6 («Acto 1»), Kage 5: títulos del índice impreso en letra de texto, sin negrita
    toc_pages, toc_keys, toc_sub, in_toc = set(), [], set(), False
    toc_main, toc_left = set(), float("inf")
    for i, (page, rows) in enumerate(zip(doc, pages)):
        if not rows:
            continue
        opens = _is_toc(rows)
        in_toc = opens or (in_toc and _links_only(page, rows))
        if not in_toc:
            toc_left = float("inf")
            continue
        toc_pages.add(i)
        toc_keys += [k for title, _ in _toc_entries(rows, split_indent=not opens) if (k := _key(title))]
        # Entrada sangrada: un subtítulo colgado de su capítulo («Lado de la bruja» en el «Contenido» que
        # escribe write_pdf, Maryoku 1 A5). Es título, pero no capítulo. En la continuación solo-enlaces
        # sin puntos suspensivos se hereda el margen izquierdo del índice.
        page_left = min((r.x0 for r in rows if DOT_LEADER.search(r.text)), default=float("inf"))
        if page_left < float("inf"):
            toc_left = min(toc_left, page_left)
        elif toc_left == float("inf"):
            page_left = min((r.x0 for r in rows if not TOC_TITLE.fullmatch(r.text.strip())), default=float("inf"))
            toc_left = page_left
        left = page_left if page_left < float("inf") else toc_left
        for r in rows:
            target = toc_sub if r.x0 > left + body * 0.8 else toc_main
            target.update(k for title, _ in _toc_entries([r]) if (k := _key(title)))
    toc_sub -= toc_main
    toc_exact = set(toc_keys)
    toc_sub &= toc_exact  # una línea suelta de una entrada partida no identifica un subtítulo
    toc_long = [k for k in dict.fromkeys(toc_keys) if len(k) >= 10]

    # Maryoku 8: los marcadores de nivel 2 enseñan la firma de «El lado de Beretta».
    subtitle_styles = collections.defaultdict(set)
    for i in subtitle_keys.keys() | (set(range(n)) if toc_sub else set()):
        if i in toc_pages:
            continue
        for r in pages[i]:
            if abs(r.size - body) <= body * 0.2:
                key = _key(r.text)
                if key and (key in subtitle_keys.get(i, ()) or key in toc_sub):
                    subtitle_styles[r.size, r.typeface].add(key)
    subtitle_styles = {style for style, keys in subtitle_styles.items() if len(keys) >= 2}
    first_marked_chapter = min((p - 1 for level, title, p in outline_entries
                                if level == 1 and KEYWORDS.match(title)), default=0)

    frames = [[b for b in _frames(page, d) if not any(t.box.intersects(b) for t in ts)]
              for page, d, ts in zip(doc, drawings, tables)]
    repeats = collections.Counter(tuple(round(v) for v in b) for page_frames in frames for b in page_frames)
    frames = [[b for b in page_frames if repeats[tuple(round(v) for v in b)] <= max(3, n // 5)]
              for page_frames in frames]

    # Títulos pasados a curvas: se leen tras conocer tablas y marcos (avoid) y se quitan de drawings[i]
    # para que _drawn/_ornaments no los conviertan en separadores de escena.
    vector_found = _vector_titles(doc, pages, drawings, tables, frames, body, marked_pages, toc_pages, ocr_cache)
    vector_names = ([_renumber([text])[0] for *_, text in vector_found] if marked_pages
                    else _renumber([text for *_, text in vector_found]))
    for (i, b, _), text in zip(vector_found, vector_names):
        pages[i] = sorted(pages[i] + [Row(text, html.escape(text), b.x0, b.x1, b.y1, round(body * 1.5, 1), True,
                                          box=tuple(b), from_ocr=True)], key=lambda r: r.y)
        ocr_titles.add((i + 1, _key(text)))
        remove_band_drawings(doc[i], drawings[i], b)

    columns, gutter, gutters = {}, None, set()
    for i, rows in enumerate(pages):
        layout = None if i in toc_pages else _column_layout(rows, fragments[i], widths[i], heights[i], gutter)
        gutter = None
        if layout:
            gutter, columns[i] = layout
            gutters.add(gutter)
    for i, rows in enumerate(pages) if gutters else ():  # la última hoja de un capítulo, con la derecha casi vacía
        if i not in columns and i not in toc_pages and (layout := _column_layout(rows, fragments[i], widths[i], heights[i], known=sorted(gutters))):
            columns[i] = layout[1]

    for i, rows in enumerate(pages):
        # Eminence 7 repite el índice en inglés: tres coincidencias forman otra lista de capítulos.
        hits = {id(r) for r in rows if in_contents(r, toc_exact, toc_long)} if toc_exact and i not in toc_pages else set()
        mark_headings(i, rows, hits if len(hits) < 3 else set(), body, bookmarks, frames, widths, heights,
                      toc_pages, first_marked_chapter, subtitle_styles, toc_long)
        if i in columns:
            groups = columns[i]
            hits = {id(r) for group in groups for r in group
                    if in_contents(r, toc_exact, toc_long)} if toc_exact else set()
            for group in groups:
                mark_headings(i, group, hits if len(hits) < 3 else set(), body, bookmarks, frames, widths, heights,
                              toc_pages, first_marked_chapter, subtitle_styles, toc_long)

    # Primera página con un capítulo: lo anterior son preliminares (portadilla, créditos, logos)
    first_chapter = next((i for i, rows in enumerate(pages) if rows and not _is_toc(rows) and any(
        r.heading and KEYWORDS.match(r.text.strip(LABEL_DECOR)) for r in rows)), 0)  # sin capítulos: nada
    for i, row_fragments in enumerate(fragments):
        if i in toc_pages or i in columns:
            continue
        plain_tables, consumed = _borderless_tables(pages[i], row_fragments, widths[i], body, frames[i])
        if not plain_tables:
            plain_tables, consumed = _word_tables(doc[i], pages[i], body, frames[i])
        if plain_tables:
            tables[i] = sorted(tables[i] + plain_tables, key=lambda t: t.box.y0)
            pages[i] = [r for r in pages[i] if id(r) not in consumed]
    inside_pages = [{id(r): f for r in rows if not r.heading for f in page_frames
                     if pymupdf.Point((r.x0 + r.x1) / 2, r.y - r.size * 0.35) in f}
                    for rows, page_frames in zip(pages, frames)]
    # Las dos columnas intercalan líneas y márgenes: cada columna lleva su perfil (_column_profile)
    apart = toc_pages | columns.keys()  # índice y dos columnas: fuera de márgenes y sangría de diálogos
    profiles, indent_style = _document_profile(pages, body, inside_pages, apart)
    dialogue_left = dialogue_indent(pages, profiles, body, inside_pages, apart, indent_style)
    # Devidan 2: dos filas iguales de símbolos al margen izquierdo y a pocas líneas enmarcan una ficha de estado;
    # un corte de escena va centrado o lejos del siguiente. Dos fichas seguidas comparten la fila del medio
    flat = [(i, r) for i, rows in enumerate(pages) if i not in apart for r in rows]
    borders = set()
    for k, (i, r) in enumerate(flat):
        if not r.text.strip() or not SCENE_BREAK.fullmatch(r.text) or abs(r.x0 - profiles[i].left) > 2:
            continue
        twin = next((t for j, t in flat[k + 1:k + 17] if t.text.strip() == r.text.strip()
                     and abs(t.x0 - profiles[j].left) <= 2), None)
        if twin is not None:
            borders |= {id(r), id(twin)}
    return StructurePlan(
        outline_entries=outline_entries,
        marked_pages=marked_pages,
        bookmarks=bookmarks,
        toc_pages=toc_pages,
        toc_sub=toc_sub,
        columns=columns,
        frames=frames,
        first_chapter=first_chapter,
        inside_pages=inside_pages,
        profiles=profiles,
        indent_style=indent_style,
        dialogue_left=dialogue_left,
        apart=apart,
        borders=borders,
        pages=pages,
        page_infos=page_infos,
        tables=tables,
        ocr_cache=ocr_cache,
        ocr_titles=ocr_titles,
        drawings=drawings,
        body=body,
        subtitle_keys=subtitle_keys,
    )
