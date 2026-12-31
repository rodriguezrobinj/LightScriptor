"""Análisis del documento y ensamblado de sus páginas en un libro editable."""

import collections
import hashlib
import html
import os
import re
import tempfile
from dataclasses import replace
from pathlib import Path

import pymupdf

from lnc.util import registro
from lnc.util.unitstore import UnitStore

from .document_io import open_pdf
from .fb2_input import FB2_EXTS, read_fb2
from .images import _image_uses, _jpeg
from .language import source_language
from .markup import BULLETS, SCENE_BREAK, _letters, _plain
from .mobi_input import MOBI_EXTS, read_mobi
from .model import Block, Book, BookError, _series_volume
from .pdf_credits import _credit_pages_as_images
from .pdf_headings import (
    CHAPTER_LABEL,
    HEADING_DECOR,
    NUMBERED_CHAPTER,
    _first_group,
    _is_toc,
    _join_labels,
    _key,
    _label,
    _links_only,
    _rect,
    _strip_margins,
    _title,
    _title_prefix,
    _toc_entries,
    repeats_title,
    starts_numbered_chapter,
)
from .pdf_layout import (
    _attach_notes,
    _footnotes,
    _grid_tables,
    _join,
    _join_drop_caps,
    _list_item,
    _note_rule,
    _rows,
)
from .pdf_ocr import OCR_DIR, OCR_FAILED, SCAN_DPI, SCAN_TEXT, is_comic, ocr_document, uncover
from .pdf_lines import Hyphens, Stamps, lay_columns, unreadable, verses
from .pdf_paragraphs import PARAGRAPH_SCORE, Decision, _sentence_end, decide, resplit
from .pdf_pictures import (
    _ReadingSpace,
    _caption,
    _covered_width,
    _drawn,
    _hidden,
    SCAN_SHARE,
    SHARE,
    _illustration,
    _letterheads,
    _image_coverage,
    _image_info,
    _images,
    _ornament_image,
    _ornaments,
    _picture_image,
    _render,
    _scene_pictures,
)
from .pdf_profile import _column_profile
from .pdf_structure_blocks import dropped_titles, finalize_structure
from .pdf_structure_rows import prepare_structure
from .pdf_tables import _Table, _table_header
from .sections import TOC_SKIPPED, _credits
from .structure import ART_SECTION, ART_SHEET, KEYWORDS, chapter_number


def _repeats_card(text, title, expected_num=None):
    """El nombre puede ir en varias líneas, pero la etiqueta debe repetir el número completo (arábigo o romano)."""
    key = _key(text)
    if not key:
        return False
    if expected_num is not None and (got := chapter_number(text)) is not None and got[0] == expected_num[0]:
        return got == expected_num and _title_prefix(key, title)
    return _title_prefix(key, title) if NUMBERED_CHAPTER.match(text) else key in title


@registro.timed
def analyze(pdf_path, progress=None, threshold=PARAGRAPH_SCORE):
    """Lee un libro compatible y lo devuelve como bloques, con los títulos de capítulo candidatos."""
    book = _read_book(pdf_path, progress, threshold)
    if not book.language and (found := source_language("", book.blocks)) != "es":
        book.language = found  # un PDF no lo dice; si es español, queda el de las opciones, con su región
    return book


def _picture_book(doc, pdf_path, progress):
    """Un cómic escaneado: una ilustración por página. El OCR sacaba de sus dibujos cien capítulos de letras sueltas y
    se perdían las páginas."""
    blocks = []
    for n, page in enumerate(doc, 1):
        blocks.append(Block("image", n, image=_jpeg(page.get_pixmap(dpi=200, alpha=False), 85)))
        if progress:
            progress(n, doc.page_count)
    stem = Path(pdf_path).stem
    title = (doc.metadata.get("title") or "").strip() or stem
    series, volume = _series_volume(stem, title)
    blocks.insert(0, Block("heading", 1, html.escape(title, quote=False)))
    return Book(title, (doc.metadata.get("author") or "").strip(), blocks[1].image, blocks, [0], series=series,
                volume=volume)


OTHER_WAY = "Si no está en español, elige su idioma en Herramientas → «Escaneo y texto…»."


def _ocr_store(pdf_path, settings=""):
    """Las páginas ya leídas de este escaneado, con este motor y estos ajustes: otro archivo u otra versión empiezan de cero."""
    try:
        with open(pdf_path, "rb") as f:
            source = hashlib.file_digest(f, "sha256").hexdigest()
        model = (Path(OCR_DIR) / "spa.traineddata").stat().st_size
    except OSError:
        return None
    return UnitStore("ocr", 4, source, model, pymupdf.__version__, SCAN_DPI, SCAN_TEXT, *filter(None, [settings]))


def _read_book(pdf_path, progress, threshold, scanned=False):
    """El libro de analyze, aún sin el idioma de su texto.
    threshold: puntos para abrir párrafo en un PDF (el perfil del grupo de traducción, aprendido de sus correcciones).
    scanned: pdf_path es la copia con OCR de un escaneado (no se vuelve a leer con OCR)."""
    lower = str(pdf_path).lower()
    if lower.endswith(".epub"):  # su HTML tal cual: el libro sale igual, con lo que se cambie
        from lnc.motor import faithful
        return faithful.read_epub(pdf_path, progress)
    if lower.endswith((".docx", ".doc")):
        from . import docx_input
        return docx_input.read_docx(pdf_path, progress)
    if lower.endswith(MOBI_EXTS):
        return read_mobi(pdf_path, progress)
    if lower.endswith(FB2_EXTS):
        return read_fb2(pdf_path, progress)
    if Path(pdf_path).is_dir() or lower.endswith((".txt", ".md", ".markdown", ".html", ".htm")):
        from . import text_input
        return text_input.read_text(pdf_path, progress)
    kind = "PDF"
    try:
        doc = open_pdf(pdf_path)
    except Exception as e:
        # el texto de MuPDF va en inglés («Failed to open file… as type pdf»): al usuario, la causa en español
        empty = os.path.isfile(pdf_path) and os.path.getsize(pdf_path) == 0
        raise BookError(f"No se pudo abrir el {kind}: " + ("el archivo está vacío." if empty
                                                          else "no es un PDF o está dañado.")) from e
    with doc:
        if doc.needs_pass:
            raise BookError(f"El {kind} está protegido con contraseña.")
        if not doc.page_count:  # cortado (descarga a medias): MuPDF lo repara sin páginas; no es un escaneado
            raise BookError(f"No se pudo abrir el {kind}: está dañado o incompleto (¿una descarga a medias?).")
        n = doc.page_count
        pages, page_infos, cap_spans = [], [], {}  # page_infos evita pedir dos veces los datos de imagen
        fragments, tables, drawings, heights, widths = [], [], [], [], []
        stamps, broken = Stamps(), []
        cut, small = set(range(n)) if scanned else set(), []  # hojas cuyos dibujos recortó el OCR; los pequeños que se ponen
        from lnc.motor.ocr import Corrections, settings_key  # aquí: ese paquete usa módulos de este
        work = None if scanned else Corrections.load(pdf_path)
        for i, page in enumerate(doc):
            pymupdf.TOOLS.reset_mupdf_warnings()
            page_infos.append(page.get_image_info())
            # las dos siempre; con «Escaneo y texto…», ninguna: esa lectura necesita la foto de la hoja como estaba
            uncovered = not work and uncover(page, page_infos[-1])
            if uncovered:
                cut.add(i)
            if uncovered | (not work and lay_columns(page)):
                page_infos[-1] = page.get_image_info()
            fragments.append({})
            rows = _rows(page, page_infos[-1], cap_spans, fragments[-1], stamps=stamps)
            if doc.is_repaired and re.search(r"premature end|may not be correct|cannot load", pymupdf.TOOLS.mupdf_warnings()):
                broken.append((i + 1, 0, DAMAGED))
            drawings.append(page.get_drawings())
            bounds = _ReadingSpace(page).rect
            heights.append(bounds.height)
            widths.append(bounds.width)
            tables.append(_grid_tables(page, drawings[-1], rows, page_infos[-1]) if rows else [])
            again = [i] if tables[-1] else []
            # Una tabla partida puede dejar una sola fila en una de las dos páginas: vale si casa con el resto
            if rows and i:
                above, below = tables[-2], tables[-1]
                if above and above[-1].ends(heights[-2]) and not (below and below[0].follows(above[-1], *heights[-2:])):
                    tables[-1] = _grid_tables(page, drawings[-1], rows, page_infos[-1],
                                              lambda t: t.follows(above[-1], *heights[-2:]))
                    if tables[-1]:
                        tables[-1][0].match(above[-1])
                        again = [i]
                elif below and pages[-1] and below[0].starts(heights[-1]) and not (above and below[0].follows(above[-1], *heights[-2:])):
                    found = _grid_tables(doc[i - 1], drawings[-2], pages[-1], page_infos[-2],
                                         lambda t: below[0].follows(t, *heights[-2:]))
                    if len(found) > len(above):
                        found[-1].match(below[0])
                        if len(found[-1].rows) == 1:
                            found[-1].head = _table_header(found[-1].rows + below[0].rows)
                        tables[-2] = found
                        again.insert(0, i - 1)
            pages.append(rows)
            for k in again:
                for r in pages[k]:
                    cap_spans.pop(id(r), None)
                fragments[k].clear()
                pages[k] = _rows(doc[k], page_infos[k], cap_spans, fragments[k], exclude=[t.box for t in tables[k]])
            if progress:
                progress(i + 1, 2 * n)
        for i in stamps.find():  # marca de agua: la página se lee otra vez sin ella
            for r in pages[i]:
                cap_spans.pop(id(r), None)
            fragments[i].clear()
            pages[i] = _rows(doc[i], page_infos[i], cap_spans, fragments[i],
                             exclude=[t.box for t in tables[i]], stamps=stamps)
        if not scanned and unreadable(pages):
            pages, tables = [[] for _ in pages], [[] for _ in tables]
        pages = _strip_margins(pages, heights)
        if work or not any(pages) and not any(tables):
            # Escaneado: se lee con OCR en una copia temporal (nunca junto al PDF del usuario) y se analiza esa
            # Una sola barra sin retrocesos: lectura 0-50 %, OCR (lo lento) 50-90 %, análisis de la copia 90-100 %
            def stage(start, share):  # de start a start + share décimas de la barra
                return progress and (lambda done, total: progress(start * total + share * done, 10 * total))

            if not scanned and not work and is_comic(doc):
                return _picture_book(doc, pdf_path, stage(5, 5))
            read = None if scanned else ocr_document(
                doc, stage(5, 4), _ocr_store(pdf_path, work and settings_key(work.settings)), work)
            if read is None:
                raise BookError(f"El {kind} no tiene texto (parece escaneado) y el OCR no pudo leerlo. {OTHER_WAY}")
            with tempfile.TemporaryDirectory(prefix="lnepub-ocr-") as folder:
                copy = Path(folder) / Path(pdf_path).name  # el mismo nombre: serie y volumen salen de él
                copy.write_bytes(read[0])
                try:
                    book = _read_book(copy, stage(9, 1), threshold, scanned=True)
                    book.skipped += [(page, 0, OCR_FAILED) for page in read[1]]
                    return book
                except BookError:  # el OCR leyó manchas o cuatro palabras: el aviso debe decir que fue el OCR
                    raise BookError(f"El {kind} parece escaneado y el OCR no sacó texto de novela. {OTHER_WAY}") from None

        sizes = collections.Counter()  # tamaño de letra -> caracteres
        for rows in pages:
            for r in rows:
                sizes[r.size] += len(r.text)
        if not sizes:  # Un PDF puede tener solo texto dentro de celdas.
            sizes.update(r.size for ts in tables for t in ts for row in t.rows for cell in row.cells for r in cell)
        body = sizes.most_common(1)[0][0]
        pages = [_join_drop_caps(rows, body, cap_spans) for rows in pages]
        plan = prepare_structure(doc, pages, page_infos, fragments, tables, drawings, heights, widths, body, n)
        pages, page_infos, tables = plan.pages, plan.page_infos, plan.tables
        bookmarks, columns, first_chapter = plan.bookmarks, plan.columns, plan.first_chapter
        inside_pages, profiles, indent_style = plan.inside_pages, plan.profiles, plan.indent_style
        dialogue_left, apart, borders = plan.dialogue_left, plan.apart, plan.borders

        uses, hyphens = _image_uses(doc), Hyphens(pages)
        blocks, skipped = [], []
        heading_size = {}  # id del bloque de título -> tamaño de su letra: los subtítulos van menores
        inferred_subtitles = {}
        para, last_room, last_text = None, 0.0, ""
        joins = []  # (párrafo, hueco que dejó la línea anterior, tamaño, ¿acababa frase?, línea que siguió, página)
        toc = False  # la página anterior era el índice
        contents = []  # títulos del índice impreso
        repeated = ""  # título que la página anterior ya emitió junto a su ilustración
        follow, follow_num = "", None  # título (y número) de la portadilla anterior: la página siguiente lo repite
        digests, last_boxes = {}, []
        scene_pictures = _scene_pictures(doc, pages, page_infos, digests)
        previous_table, table_tail, table_header = None, None, None
        for i, (page, rows) in enumerate(zip(doc, pages)):
            num = i + 1
            groups, page_tables = columns.get(i), tables[i]
            if groups:
                rows = [r for group in groups for r in group]
            if progress:
                progress(n + num, 2 * n)
            pending, repeated = repeated, ""
            # Eminence 7: tras la portadilla, la página repite etiqueta (pequeña) y nombre encima del texto
            if follow and rows and _repeats_card(rows[0].text, follow, follow_num):
                # La repetición puede acabar ante otra etiqueta, antes de la primera línea de prosa.
                lead = next((j for j, r in enumerate(rows) if abs(r.size - body) < 0.5
                             or (r.starts or starts_numbered_chapter(r.text))
                             and not _repeats_card(r.text, follow, follow_num)),
                            len(rows))
                lost = sum(_letters(r.text) for r in rows[:lead] if _key(r.text) not in follow)  # lo ya dicho no avisa
                if lost:
                    skipped.append((num, lost, "título repetido tras su portadilla, omitido"))
                if groups:
                    removed = {id(r) for r in rows[:lead]}
                    groups = [[r for r in group if id(r) not in removed] for group in groups]
                rows = rows[lead:]
            follow, follow_num = "", None
            # Eminence 7: portadilla con el nombre arriba, «Chapter 1» enorme abajo y la marca del libro en letra
            # diminuta. La marca se quita y la etiqueta se une al nombre: eran tres capítulos con la repetición
            if not (groups or page_tables) and any(r.heading for r in rows) and all(
                    r.heading or r.size < body * 0.6 for r in rows):
                rows = [r for r in rows if r.heading]
                label = _label(rows[-1])
                if len(rows) >= 2 and label and CHAPTER_LABEL.fullmatch(label) and not _label(rows[0]):
                    group = _first_group(rows[:-1]) + rows[-1:]
                    text = f"{label}: {' '.join(r.text for r in group[:-1])}"
                    rows = [replace(rows[-1], text=text, html=html.escape(text), box=_rect(group),
                                    x0=min(r.x0 for r in group), x1=max(r.x1 for r in group),
                                    from_ocr=any(r.from_ocr for r in group))]
                    follow, follow_num = _key(text), chapter_number(text)
            headings = [r for r in rows if r.heading]
            infos = _image_info(page, digests, page_infos[i])
            table_boxes = [t.box + (-3, -3, 3, 3) for t in page_tables]
            page_drawings = drawings[i] if not table_boxes else [d for d in drawings[i] if not any(
                box.contains(d["rect"]) for box in table_boxes)]
            rule = _note_rule(page_drawings, rows, heights[i])
            if rule is not None:  # la raya del pie no es un adorno de escena
                page_drawings = [d for d in page_drawings if d is not rule]
            drawn = _drawn(page, page_drawings)
            before, last_boxes = last_boxes, [info["bbox"] for info in infos + drawn]  # las de la anterior: cabeceras
            images = _images(page, infos, uses)
            short = sum(len(r.text) for r in rows) < 200
            # Kage 5 repite una lámina negra entre capítulos, en páginas sin texto.
            boxes = [p.box for p in images if not rows or not p.repeated]
            coverage = _image_coverage(page, boxes) if short else 0
            covered = coverage > 0.5
            sheet_boxes = [box * page.derotation_matrix for box in boxes]  # las líneas van en la hoja sin girar
            # una línea que cruza el borde de la lámina también se cortaba con ella
            outside = covered and any(_covered_width(r, sheet_boxes) < 0.9 * (r.x1 - r.x0) for r in rows)
            if covered and not page_tables and not headings and not outside:
                blocks.append(Block("image", num, image=_render(page, crop=True, images=images)))
                para = None
                continue
            # Se guarda la portadilla si el título se repite o anuncia una lámina (Strongest Exorcist 1–6).
            repeat_title = covered and i + 1 < n and _title(rows) == _title(pages[i + 1])
            label = rows[0].text.strip() if len(rows) == 1 else ""
            plate = coverage >= 0.85 and (ART_SECTION.fullmatch(label)
                                          or ART_SHEET.match(label) and not KEYWORDS.match(label))
            # Leadale 6: la lámina de cada capítulo tapa su «Capítulo 1», y se descartaba como fondo del título
            hidden = (covered and headings and not page_tables and len(headings) == len(rows)
                      and _hidden(page, _rect(headings)))
            if hidden and not i and not repeat_title and not KEYWORDS.match(label):  # «Portada» bajo la portada
                blocks.append(Block("image", num, image=_render(page, crop=True, images=images)))
                continue
            if covered and rows and not page_tables and len(headings) == len(rows) and (repeat_title or plate or hidden):
                group = _first_group(rows)
                if not pending or _title(rows) != pending:  # dos portadillas seguidas del mismo capítulo: un título
                    blocks.append(Block("heading", num, html.escape(" ".join(r.text for r in group)), rect=_rect(group)))
                    if any(r.from_ocr for r in group):
                        plan.ocr_blocks[id(blocks[-1])] = blocks[-1]
                # la de la página 1, ya es la portada; repetida en el capítulo solo si el PDF repite el título
                blocks.append(Block("image", num, image=_render(page, crop=True, images=images),
                                    keep=bool(i or repeat_title or plate)))
                para, repeated = None, _title(rows) if repeat_title else ""
                continue
            if not rows and not page_tables:
                art = pymupdf.Rect()
                for picture in images:
                    if not picture.repeated:
                        art |= picture.box
                if abs(art) >= 0.15 * abs(page.rect):  # Witch 1: la portadilla con el logo ocupa el 45 %
                    blocks.append(Block("image", num, image=_jpeg(page.get_pixmap(dpi=150, clip=art), 85)))
                    para = None
                else:  # pequeña y sola en su página: descartada, pero a la vista para recuperarla
                    blocks += [Block("image", num, image=_picture_image(doc, page, picture), keep=False)
                               for picture in images if picture.share >= 0.005 and picture.xrefs and not picture.repeated]
                continue
            opens = _is_toc(rows)
            toc = opens or (toc and _links_only(page, rows))
            if toc:  # se apunta: si no era el índice, se habría perdido una página de texto
                skipped.append((num, sum(map(_letters, (r.text for r in rows))), TOC_SKIPPED))
                contents += _toc_entries(rows, split_indent=not opens)
                continue
            # Página de diseño de los preliminares (portadilla con logo y créditos): poco texto y alguna
            # imagen propia. Se conserva entera, como imagen, para no perder su composición.
            if i < first_chapter and short and not page_tables and any(
                    picture.xrefs and picture.share >= 0.02 and not picture.repeated for picture in images):
                blocks.append(Block("image", num, image=_render(page)))
                para = None
                continue
            heading_only = bool(rows) and not (groups or page_tables) and len(headings) == len(rows)
            if heading_only:
                kept = _first_group(rows)
                rest = rows[len(kept):]
                if rest and not repeats_title(kept, rest):  # la cita de «Frase Final», en letra más grande, se perdía
                    rows, heading_only = kept + [replace(r, heading=False) for r in rest], False
                else:
                    if dropped := sum(_letters(r.text) for r in rest):
                        skipped.append((num, dropped, "títulos repetidos de una página de título, omitidos"))
                    rows = kept
            profile = profiles[i]
            column_profiles = {}
            if groups:
                joined = [_join_labels(group, plan.toc_sub) for group in groups]
                for k, group in enumerate(joined):
                    local = _column_profile(group, body, profile) if k in (1, 2) and group else profile
                    column_profiles.update((id(r), (k, local)) for r in group)
                rows = [r for group in joined for r in group]
            else:
                rows = _join_labels(rows, plan.toc_sub)
            rows, notes = _footnotes(rows, body, heights[i], rule and rule["rect"].y1)
            start = len(blocks)
            inside = inside_pages[i]
            # Dentro de un recuadro cuentan sus márgenes para la sangría y el ajuste de palabras.
            edges = {}
            for r in rows:
                if id(r) in inside and not r.heading:
                    key = id(inside[id(r)])
                    lo, hi = edges.get(key, (r.x0, r.x1))
                    edges[key] = (min(lo, r.x0), max(hi, r.x1))
            figures, overlay = _illustration(page, images, rows, SCAN_SHARE if i in cut else SHARE)
            if heading_only:  # lo que va debajo de la letra es el fondo del título, y lo pequeño, un logo
                figures, overlay = [p for p in figures if p.share >= 0.25], None
            prev = None
            verse = set() if groups else verses([r for r in rows if id(r) not in inside], profile.right, body)
            column = None
            # Las piezas del borde discontinuo de una tabla (el Archivista de Lunaria) no separan escenas
            ornaments = _ornaments(page, rows, [x for x in infos + drawn if not any(
                box.contains(pymupdf.Rect(x["bbox"])) for box in table_boxes)], before, scene_pictures)
            # Solo el primer adorno al pie abre escena en la página siguiente (Eminence 7, pág. 58).
            bottom = max((r.y for r in rows), default=0)  # bajo la raya puede haber solo notas
            end = next((j + 1 for j, (y, _) in enumerate(ornaments) if y >= bottom), len(ornaments))
            # En dos columnas, una tabla o un adorno de la derecha sale entre las líneas de su columna
            gutter = None
            if groups and groups[1] and groups[2]:  # mitad del canal entre las dos columnas
                gutter = (max(r.x1 for r in groups[1]) + min(r.x0 for r in groups[2])) / 2

            def place(y, box):
                if gutter is None:
                    return 0, y
                inner = [r.y for group in groups[1:3] for r in group]
                top, bottom = min(inner, default=y), max(inner, default=y)
                return (0 if box.y1 <= top else 3 if box.y0 >= bottom else 2 if box.x0 >= gutter else 1), y

            def order(r):
                return (column_profiles[id(r)][0] if groups else 0), r.y

            items = collections.deque(sorted(
                [(place(y, pymupdf.Rect(o["bbox"])), o) for y, o in ornaments[:end]]
                # la página es del título: su lámina, detrás de él aunque esté encima (si no, iría al capítulo anterior).
                # p.box va en la página como se ve, y las líneas en la hoja sin girar
                + [((0, heights[i]) if heading_only else place((box := p.box * page.derotation_matrix).y1, box), p) for p in figures]
                + [(place(t.box.y0, t.box), t) for t in page_tables], key=lambda item: item[0]))
            figure = None  # la ilustración cuyo pie se está leyendo: un pie puede tener varias líneas
            for r in [*rows, None]:
                if r is not None and groups:
                    k, profile = column_profiles[id(r)]
                    if k != column:
                        # La columna derecha sigue a la izquierda, y la primera a la página anterior, como una página nueva
                        prev, figure = None, None
                        para = para if column is None or (column, k) == (1, 2) else None
                        column = k
                while items and (r is None or items[0][0] < order(r)):
                    _, item = items.popleft()
                    if isinstance(item, _Table):
                        continues = (previous_table is not None and blocks and blocks[-1] is table_tail
                                     and table_tail.page == num - 1
                                     and item.follows(previous_table, heights[i - 1], heights[i]))
                        repeated_header = continues and table_header == item.rows[0].signature()
                        blocks.extend(item.blocks(num, first=not continues, repeated=repeated_header))
                        if not continues:
                            table_header = item.rows[0].signature() if item.head else None
                        previous_table, table_tail = item, blocks[-1]
                        prev, figure = None, None
                    elif isinstance(item, dict):  # conserva el original del adorno para el editor
                        if blocks and blocks[-1].kind != "break":
                            blocks.append(Block("break", num, image=_ornament_image(doc, page, item),
                                                rect=tuple(item["bbox"])))
                            if item.get("drawn"):
                                plan.drawn_breaks.add(id(blocks[-1]))
                        figure = None
                    else:
                        figure = item
                        sheet = caption_box = item.box * page.derotation_matrix
                        blocks.append(Block("image", num, image=_picture_image(doc, page, figure), rect=tuple(figure.box)))
                        if figure.share < SHARE:
                            small.append((tuple(figure.box), blocks[-1]))
                        prev = None
                    para = None
                if r is None:
                    break
                # Un separador o un título bajo la ilustración no son su pie; con aire de párrafo, el pie ya acabó
                first_line = figure is not None and caption_box is sheet
                if figure is not None and not (r.heading or SCENE_BREAK.fullmatch(r.text)) and (
                        first_line or r.y - caption_box.y1 <= profile.split) and (
                        align := _caption(r, caption_box, profile.right)) is not None:
                    if first_line:
                        blocks.append(Block("p", num, r.html, align=align, rect=_rect([r]), lines=(_line_box(num, r),)))
                    else:  # la línea siguiente del mismo pie, con la palabra partida por guion unida
                        before = blocks[-1].html
                        blocks[-1].html = _join(before, r.html)
                        blocks[-1].rect = _rect([blocks[-1], r])
                        blocks[-1].lines += (_line_box(num, r),)  # el «Original» recuadra el pie entero
                        # «ca-» y «minos» sin espacio: la segunda línea empieza a media palabra
                        hyphen = ("guion",) if len(blocks[-1].html) <= len(before) + len(r.html) else ()
                        blocks[-1].joins += ((float("-inf"), ("pie de ilustración",) + hyphen),)
                    caption_box = pymupdf.Rect(sheet.x0, sheet.y0, sheet.x1, r.y)
                    prev = None
                    continue
                figure = None
                # Las líneas en blanco nunca son separador de escena, en ningún libro: en Maryoku 2 el aire de un
                # subtítulo salía como ❖. Solo cuentan los símbolos y los adornos
                if SCENE_BREAK.fullmatch(r.text) and id(r) not in borders:  # solo símbolos: separador aunque vaya en letra de título (Mitsuha 6)
                    blocks.append(Block("break", num, r.html, rect=_rect([r])))  # guarda el texto original ("☆", "* * *")
                    para = None
                elif r.heading:
                    # Se une a la línea anterior si es el mismo título partido: mismo tamaño y pegada
                    # (un subtítulo justo debajo del capítulo queda más lejos, o lo abre un marcador).
                    if (prev is not None and prev.heading and abs(prev.size - r.size) < 0.5
                            and r.y - prev.y < 2 * r.size
                            and not (r.starts or r.subtitle or starts_numbered_chapter(r.text))):
                        blocks[-1].html = _join(blocks[-1].html, html.escape(r.text), hyphens)
                        blocks[-1].rect = _rect([blocks[-1], r])  # el rectángulo abarca todas sus líneas
                        if r.from_ocr:
                            plan.ocr_blocks[id(blocks[-1])] = blocks[-1]
                    else:
                        # Psychology of Harem 2: «◆Capítulo 1: El Discurso»; el rombo es adorno, no título
                        blocks.append(Block("heading", num, html.escape(r.text.strip(HEADING_DECOR) or r.text),
                                            rect=_rect([r])))
                        heading_size[id(blocks[-1])] = r.size
                        if r.from_ocr:
                            plan.ocr_blocks[id(blocks[-1])] = blocks[-1]
                        if r.subtitle:
                            inferred_subtitles[id(blocks[-1])] = blocks[-1]
                    para = None
                else:
                    frame = inside.get(id(r))
                    framed = frame is not None
                    lo, hi = edges[id(frame)] if framed else (profile.left, profile.right)
                    # con sangría francesa abre la línea que sale a la izquierda de las que siguen el párrafo
                    indented = not r.cap_inset and (r.x0 < profile.hang - body * 0.8 if profile.hang and not framed
                                                    else r.x0 > lo + (profile.indent or body * 0.8))
                    flush = (not framed and dialogue_left is not None and i not in apart
                             and r.x0 <= dialogue_left[i % 2] + (profile.indent or body * 0.8))
                    # Línea centrada (carta, cartel, aviso): lejos de los dos márgenes y con el centro en el
                    # del texto. La última línea corta de un párrafo empieza en el margen: no cuenta.
                    width = hi - lo
                    centered = not (framed or r.cap_inset) and (width > 0 and r.x0 > lo + width * 0.1
                               and r.x1 < hi - width * 0.1 and abs((r.x0 + r.x1) / 2 - (lo + hi) / 2) < width * 0.05)
                    # Entrar, salir o pasar a otro recuadro abre un párrafo.
                    switch = para is not None and ((para.align == "frame") != framed
                                                   or framed and frame is not inside.get(id(prev)))
                    # Una viñeta abre línea solo en un recuadro: en la prosa, un ♡ al principio de línea sigue la frase
                    if para is None or switch or (framed and r.text[:1] in BULLETS):
                        choice = None
                    elif prev is None:  # primera línea de la página: ¿sigue el párrafo anterior?
                        # Witch 1: el Afterword (título solo en imagen) empieza sin sangría en una página que el
                        # índice marca; unido, quedaba al final del capítulo anterior. Witch 1, pág. 11: con el título
                        # solo en imagen, el capítulo empieza arriba aunque lo anterior (créditos, «…chat with») acabe
                        # sin punto; con título de texto, lo de antes de él sí puede seguir el párrafo
                        marked = bool(bookmarks.get(i)) and column != 2  # el marcador es de la página, no de la columna
                        page_start = (_sentence_end(last_text) and (not indent_style or marked)
                                      or marked and not headings)
                        choice = decide(last_text, r, last_room, indented=indented, centered=centered, across=True,
                                        page_start=page_start, threshold=threshold,
                                        flush=flush and len(dialogue_left) == 2)  # el aire no se ve entre páginas
                    else:
                        spaced = r.y - prev.y > profile.split and id(r) not in profile.wide_spacing
                        choice = decide(prev.text, r, last_room, indented=indented, centered=centered, spaced=spaced,
                                        style=prev.italic != r.italic, threshold=threshold,
                                        flush=flush, wide=r.y - prev.y > 1.5 * profile.split)
                    if choice is not None and not choice.new and id(r) in verse:
                        choice = Decision(True, float("inf"), ("verso",))
                    item = None if framed else _list_item(fragments[i].get(id(r)))
                    if choice is None or choice.new or item:
                        text, align = item or (r.html, "frame" if framed else "center" if centered else "")
                        para = Block("p", num, text, align=align, rect=_rect([r]), lines=(_line_box(num, r),),
                                     why=(choice.score, choice.reasons) if choice else ())
                        blocks.append(para)
                    else:
                        para.html = _join(para.html, r.html, hyphens)
                        para.lines += (_line_box(num, r),)
                        para.joins += ((choice.score, choice.reasons),)
                        joins.append((para, last_room, r.size, _sentence_end(last_text), r.text, num,
                                      len(para.lines) - 1))
                        if para.page == num:  # el recuadro, solo en la página donde empieza el párrafo
                            para.rect = _rect([para, r])
                    # Se conserva el hueco al cambiar de página para probar la primera palabra real de la siguiente.
                    # la fecha o la firma de una carta, a la derecha: su hueco queda delante
                    last_room = max(hi - r.x1, r.x0 - lo if r.x0 > lo + 0.35 * width else 0)
                    last_text = r.text
                prev = r
            if groups and column != 2:  # acabó en la columna derecha: el párrafo puede seguir en la página siguiente
                para = None
            # Desde el párrafo que venía abierto de la página anterior: también puede llevar llamadas de esta
            lost = _attach_notes(blocks[max(start - 1, 0):], notes)
            if lost:
                blocks.append(Block("p", num, lost))
            if overlay:
                blocks.append(Block("image", num, image=_picture_image(doc, page, overlay)))
            # Imágenes que no entran solas, apuntadas como descartadas para poder recuperarlas en la
            # ventana: las de dentro del texto y el fondo de una página de título. Los fondos y barras
            # que se repiten en muchas páginas y las diminutas no: serían ruido.
            discarded = set()
            for picture in images:
                background = heading_only and short and picture is images[0] and picture.share >= 0.5
                if (picture is not overlay and picture not in figures and picture.share >= 0.01
                        and picture.xrefs - discarded and (not picture.repeated or background)):
                    blocks.append(Block("image", num, image=_picture_image(doc, page, picture), keep=False))
                    discarded.update(picture.xrefs)
            if pending:  # quitar el título repetido: ya salió con la ilustración de la página anterior
                k = next((k for k in range(start, len(blocks)) if blocks[k].kind == "heading"), None)
                if k is not None and _key(html.unescape(blocks[k].html)) == pending:
                    heading_size.pop(id(blocks[k]), None)
                    del blocks[k]

        for block in _letterheads(small):
            block.keep = False

        if not indent_style:  # con sangría, una línea sin ella sigue el párrafo: no hay duda
            blocks, _ = resplit(blocks, joins, threshold)

        if not any(b.kind in ("p", "heading") for b in blocks):
            raise BookError("No se encontró texto de la novela en el PDF (¿solo tiene el índice?).")

        if blocks and blocks[0].kind == "image" and blocks[0].page == 1 and not blocks[0].rect:
            cover = blocks.pop(0).image
        else:
            cover = _render(doc[0], crop=True)

        candidates, untitled = finalize_structure(
            doc, blocks, plan, contents, heading_size, inferred_subtitles, pages, uses)

        meta = doc.metadata or {}
        meta_title = meta.get("title") or ""
        title = meta_title or Path(pdf_path).stem
        series, volume = _series_volume(Path(pdf_path).stem, meta_title)
        # Sin el volumen en el título, todos los tomos se llamarían igual en lectores que no muestran la serie.
        # Sin ninguna palabra de la serie es de otro libro: Oukoku e Tsuzuku Michi 1 trae «Amagi Brilliant Park»
        words = lambda text: set(re.findall(r"[^\W\d_]{3,}", text.lower()))
        if series and volume and (not re.search(rf"(?<!\d)0*{re.escape(volume)}(?!\d)", meta_title)
                                  or not words(series) & words(meta_title)):
            title = f"{series} - Volumen {volume}"
        credits = _credits(blocks[:candidates[0]] if candidates else [])
        # El autor de los metadatos suele ser quien maquetó el PDF: manda la página de créditos
        book = Book(title, credits.get("author") or meta.get("author") or "", cover, blocks, candidates, series,
                    volume, translator=credits.get("translator", ""), illustrator=credits.get("illustrator", ""),
                    proofreader=credits.get("proofreader", ""), editor=credits.get("editor", ""), skipped=skipped,
                    toc=contents)
        _credit_pages_as_images(book, doc)
        book.skipped += _unused_text(book, doc) + broken
        book.threshold = threshold
        book.dropped_titles = dropped_titles(book, untitled)
        return book


DAMAGED = "la página está dañada en el PDF"  # motivo en Book.skipped: descarga cortada que MuPDF recompone como puede
UNUSED_LETTERS = 20  # una línea del PDF fuera de todo párrafo con menos letras es un número, una firma o un adorno
UNUSED_PAGES = 3     # la que sale igual en tantas páginas es una cabecera o un pie
UNUSED_MARGIN = 0.1  # la que cae en esta franja de arriba o de abajo de la página, también (Nageki 10: grupo y tomo)
UNUSED_WHY = "texto del PDF que no entró en ningún párrafo"


def _unused_text(book, doc):
    """Comparación línea a línea con el PDF: lo que hay en las páginas con párrafos y no está en ninguno (ni en sus
    líneas, ni en un título, ni como nota) [(página, letras, motivo)] para Book.skipped. Las cabeceras y los pies que
    se repiten y lo de las páginas ya apuntadas no cuentan."""
    boxes, done = collections.defaultdict(list), {s[0] for s in book.skipped}
    near = collections.defaultdict(set)  # palabras de los párrafos de cada página
    key = lambda word: re.sub(r"\W+", "", word.lower())
    for b in book.blocks:
        for page in {b.page} | {line[0] for line in b.lines}:
            near[page].update(map(key, _plain(b).split()))
        for line in b.lines:  # cada línea en su página: un párrafo sigue en la siguiente (Nageki 10)
            boxes[line[0]].append(tuple(line[1:5]))
        if b.rect and not b.lines:
            boxes[b.page].append(tuple(b.rect))
    if not any(b.lines for b in book.blocks):
        return []
    text = re.sub(r"\W+", "", "".join(_plain(b) for b in book.blocks).lower())
    seen, found = collections.defaultdict(set), []
    for num in sorted({b.page for b in book.blocks if b.lines} - done):
        lines, height = collections.defaultdict(list), _ReadingSpace(doc[num - 1]).rect.height
        for w in doc[num - 1].get_text("words"):
            # por el centro: la caja de la palabra de algunas fuentes abarca tres líneas (Oukoku 2)
            # tuplas y no Rect.contains: cada llamada a MuPDF costaba 12 µs × palabras × líneas (12 s en Easygoing 1);
            # mismo intervalo semiabierto que fz_is_point_inside_rect
            cx, cy = (w[0] + w[2]) / 2, (w[1] + w[3]) / 2
            if (UNUSED_MARGIN * height < cy < (1 - UNUSED_MARGIN) * height
                    and not any(x0 <= cx < x1 and y0 <= cy < y1 for x0, y0, x1, y1 in boxes[num])):
                lines[w[5:7]].append(w[4])
        for words in lines.values():
            line = " ".join(words)
            seen[re.sub(r"\d+", "#", line.lower())].add(num)
            found.append((num, line))
    lost = collections.Counter()
    for num, line in found:
        joined = key(line).lstrip("0123456789")  # una nota al pie lleva su número delante
        # texto girado (Eminence 7, contracubierta): sus palabras están en los párrafos de la página aunque las
        # líneas no casen con sus recuadros
        absent = [w for w in line.split() if key(w) and key(w) not in near[num]]
        if (len(seen[re.sub(r"\d+", "#", line.lower())]) < UNUSED_PAGES and _letters(line) >= UNUSED_LETTERS
                and joined not in text and len(absent) * 2 > len(line.split())):
            lost[num] += _letters(line)
    return [(num, letters, UNUSED_WHY) for num, letters in sorted(lost.items())]


def _line_box(num, row):
    """Línea del PDF para Block.lines: página, rectángulo y cuántas letras lleva."""
    return (num, *_rect([row]), len(" ".join(row.text.split())))


