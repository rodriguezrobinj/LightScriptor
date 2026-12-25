"""Resolución de capítulos candidatos, títulos descartados y portadillas tras armar los bloques."""

from bisect import bisect_right
from collections import defaultdict, deque
import html

import pymupdf

from .markup import HIDDEN_TITLE, _letters, _plain
from .model import Block
from .pdf_headings import (
    CHAPTER_LABEL,
    KEYWORDS,
    LABEL_DECOR,
    _TocIndex,
    _key,
    _rect,
    _title_prefix,
    _toc_match,
    named_after_the_book,
    repeated_subparts,
    starts_numbered_chapter,
)
from .pdf_pictures import _ReadingSpace, _images, _picture_image
from .pdf_title_art import _append_evidence, cached_card_title, recover_gaps
from .sections import is_subpart
from .structure import (
    BOOKMARK,
    CHAPTER_LABEL as CHAPTER_LABEL_WEIGHT,
    FRONT_MATTER,
    HEADING_STYLE,
    NUMBER_SEQUENCE,
    PRINTED_TOC,
    TITLE_ART_OCR,
    chapter_number,
)


CHAPTER_LETTERS = 1500  # prosa suficiente para distinguir una sección de una portadilla


def _record_evidence(blocks, candidates, bookmark_ids, toc_keys, heading_size, ocr_titles, card_ids, ocr_blocks=()):
    """Anota en Block.evidence las señales observadas de cada título candidato (sin cambiar la selección)."""
    seq_nums = []
    for pos, k in enumerate(candidates):
        parsed = chapter_number(_plain(blocks[k]))
        if parsed and parsed[0] == "chapter" and parsed[1] is not None and parsed[1].is_integer():
            seq_nums.append((pos, int(parsed[1])))
    in_sequence = set()
    for (p1, n1), (p2, n2) in zip(seq_nums, seq_nums[1:]):
        if n2 == n1 + 1:
            in_sequence.update((p1, p2))
    for pos, k in enumerate(candidates):
        b = blocks[k]
        plain = _plain(b)
        key = _key(plain)
        signals = []
        if id(b) in bookmark_ids:
            signals.append(("bookmark", BOOKMARK))
        if toc_keys.find(key):
            signals.append(("printed_toc", PRINTED_TOC))
        if KEYWORDS.match(plain.strip(LABEL_DECOR)) or chapter_number(plain) is not None:
            signals.append(("chapter_label", CHAPTER_LABEL_WEIGHT))
        is_ocr = (id(b) in card_ids or id(b) in ocr_blocks or (b.page, key) in ocr_titles
                  or any(code == "title_art_ocr" for code, _ in b.evidence))
        if id(b) in heading_size and not is_ocr:
            signals.append(("heading_style", HEADING_STYLE))
        if is_ocr:
            signals.append(("title_art_ocr", TITLE_ART_OCR))
        if pos in in_sequence:
            signals.append(("number_sequence", NUMBER_SEQUENCE))
        _append_evidence(b, signals)


def finalize_structure(doc, blocks, plan, contents, heading_size, inferred_subtitles, pages, uses):
    """Resuelve los títulos de capítulo candidatos a partir de marcadores, índice impreso y portadillas,
    modificando blocks en su sitio si inserta o une títulos. Devuelve (candidates, untitled)."""
    outline_entries = plan.outline_entries
    marked_pages = plan.marked_pages
    toc_sub = plan.toc_sub

    # Un marcador que solo apunta al índice no debe desactivar la detección visual.
    toc_pages = getattr(plan, "toc_pages", ())
    outline = [(title, p) for level, title, p in outline_entries if level == 1 and p - 1 not in toc_pages]
    untitled = []  # (título quitado por no tener texto, bloque que lo seguía)
    bookmark_ids = set()
    if outline:
        chosen, inserted, consumed = set(), [], set()
        by_page, by_key = defaultdict(list), defaultdict(list)
        for k, b in enumerate(blocks):
            if b.kind == "heading" and id(b) not in inferred_subtitles:
                name = _key(_plain(b))
                by_page[b.page].append((k, name))
                by_key[b.page, name].append(k)
        secondary = getattr(plan, "subtitle_keys", {})
        reserved = {(p, _key(title)) for title, p in outline}

        def available(k):
            return k not in consumed and id(blocks[k]) not in chosen

        def resolve(key, p):
            # Un subtítulo en la página de destino no desplaza una coincidencia exacta en la vecina.
            for page in (p, p + 1, p - 1):
                for k in by_key.get((page, key), ()):
                    if available(k) and (page == p or key and (page, key) not in reserved
                                         and key not in secondary.get(page - 1, ())):
                        return k
            fallback = None
            for page in (p, p + 1, p - 1):
                for k, name in by_page.get(page, ()):
                    if not available(k) or name in secondary.get(page - 1, ()) or (page, name) in reserved:
                        continue
                    if page == p:
                        if _toc_match(name, key):
                            return k
                        if fallback is None:
                            fallback = k
                    elif name and key and (_title_prefix(name, key) or _title_prefix(key, name)):
                        return k
            return fallback

        for title, p in dict.fromkeys(outline):
            bm_key = _key(title)
            k = resolve(bm_key, p)
            if k is None:
                heading = Block("heading", p, html.escape(title))
                inserted.append(heading)
                chosen.add(id(heading))
                continue
            current = blocks[k]
            chosen.add(id(current))
            # Se aplazan las bajas para que el índice de marcadores siga apuntando al bloque original.
            j = k + 1
            while j < len(blocks) and j not in consumed:
                following = blocks[j]
                if (following.kind != "heading" or following.page != current.page or not available(j)
                        or id(following) in inferred_subtitles):
                    break
                cur_plain, nxt_plain = _plain(current), _plain(following)
                nxt_key = _key(nxt_plain)
                if (KEYWORDS.match(nxt_plain.strip(LABEL_DECOR)) or is_subpart(nxt_plain)
                        or nxt_key in toc_sub or nxt_key in secondary.get(current.page - 1, ())):
                    break
                cur_key, joined_key = _key(cur_plain), _key(cur_plain + " " + nxt_plain)
                exact_match = len(cur_key) < len(bm_key) and bm_key.startswith(joined_key)
                cur_sz, nxt_sz = heading_size.get(id(current), 0), heading_size.get(id(following), 0)
                same_size = bool(cur_sz and nxt_sz and abs(cur_sz - nxt_sz) < 0.5)
                close_y = (not (current.rect and following.rect)
                           or following.rect[1] - current.rect[3] < 2.2 * cur_sz)
                # Con el marcador ya completo, solo una continuación en minúscula justifica seguir.
                truncated_cont = (same_size and close_y and bm_key and joined_key.startswith(bm_key)
                                  and (len(cur_key) < len(bm_key) or nxt_plain.lstrip()[:1].islower())
                                  and nxt_key not in plan.bookmarks.get(current.page - 1, ()))
                if not (exact_match or truncated_cont):
                    break
                current.html += " " + following.html
                if current.rect and following.rect:
                    current.rect = _rect([current, following])
                consumed.add(j)
                j += 1
        bookmark_ids.update(chosen)
        if inserted or consumed:
            # deque conserva el orden original de varios marcadores insertados en la misma página.
            pending = deque(sorted(inserted, key=lambda b: b.page))
            rebuilt = []
            for k, b in enumerate(blocks):
                while pending and pending[0].page <= b.page:
                    rebuilt.append(pending.popleft())
                if k in consumed:
                    heading_size.pop(id(b), None)
                else:
                    rebuilt.append(b)
            rebuilt.extend(pending)
            blocks[:] = rebuilt
        # Witch 1: «Cover» (la portada va aparte) y «Table of Contents» (el índice no se copia) no tienen nada:
        # como capítulos, salían vacíos en el EPUB
        positions = {id(b): k for k, b in enumerate(blocks)} if inserted else {}
        discarded, banners = set(), set()
        toc_numbers = sorted(i + 1 for i in toc_pages)
        for title in inserted:
            k = positions[id(title)]
            after = blocks[k + 1] if k + 1 < len(blocks) else None
            # Witch 1: «Insert» y «Title Page» solo tienen ilustraciones: como capítulo, una página vacía con su
            # nombre; las ilustraciones se quedan donde están. Un marcador que apunta a una página omitida como
            # índice («Table of Contents») nunca debe apropiarse de la prosa de páginas posteriores.
            # Aunque se omita el índice, sigue cerrando la portadilla que lo precede.
            pos = bisect_right(toc_numbers, title.page)
            boundary = toc_numbers[pos] if pos < len(toc_numbers) else float("inf")
            end = next((j for j in range(k + 1, len(blocks))
                        if blocks[j].kind == "heading" or blocks[j].page >= boundary), len(blocks))
            if (after is None or (after.kind == "heading" and id(after) in chosen)
                    or not any(b.kind == "p" for b in blocks[k + 1:end])):
                if after is not None and after.kind == "image":  # antes era capítulo: se recuerda dónde
                    untitled.append((title, after))
                discarded.add(k)
                chosen.discard(id(title))
                bookmark_ids.discard(id(title))
                continue
            # Witch 1: el título es un dibujo encima del texto de su página (el marcador da el nombre). Va con
            # el título y el EPUB lo muestra en su lugar; un logo de todas las páginas no cuenta
            # Una página solo de ilustración («Insert», «Title Page») no: su imagen es la ilustración
            where, rows = doc[title.page - 1], pages[title.page - 1]
            width = _ReadingSpace(where).rect.width
            text_top = min((r.y - r.size for r in rows), default=0)
            banner = next((info for info in where.get_image_info(xrefs=True)
                           if info.get("xref") and uses.get(info["xref"], 0) <= 2 and info["bbox"][3] <= text_top
                           and info["bbox"][2] - info["bbox"][0] > width * 0.3), None)
            if banner:
                banner["bbox"] = tuple(pymupdf.Rect(banner["bbox"]) * where.rotation_matrix)
                pictures = _images(where, [banner], uses)
                if not pictures:
                    continue
                title.image, title.rect = _picture_image(doc, where, pictures[0]), tuple(pictures[0].box)
                # la misma imagen, apuntada como ilustración de la página, sobraría
                banners.add((title.page, title.image))
        if discarded or banners:
            blocks[:] = [b for k, b in enumerate(blocks) if k not in discarded
                         and not (b.kind == "image" and (b.page, b.image) in banners)]
        # Marcadores incompletos: un título de capítulo en una página sin ningún marcador también cuenta.
        primary_pages = {p for _, p in outline}
        for b in blocks:
            if b.kind != "heading" or b.page in primary_pages:
                continue
            name = _plain(b)
            clean = name.strip(LABEL_DECOR)
            if b.page not in marked_pages:
                if KEYWORDS.match(clean):
                    chosen.add(id(b))
            # Un marcador secundario ajeno al capítulo no cubre su apertura (ni en arábigo, romano ni palabras).
            elif starts_numbered_chapter(clean) and not any(
                    _toc_match(_key(name), mark) for mark in plan.bookmarks[b.page - 1]):
                chosen.add(id(b))
        candidates = [k for k, b in enumerate(blocks) if id(b) in chosen]
    else:
        # Maryoku 6 (pág. 190): «Historia corta adicional» y «Juego de rol de mesa» separados en vertical
        # en la misma página salían como dos capítulos; una etiqueta sola se une al título siguiente de su página.
        ocr_blocks = getattr(plan, "ocr_blocks", None)
        j = 0
        while j + 1 < len(blocks):
            a, b = blocks[j], blocks[j + 1]
            label = _plain(a).strip(LABEL_DECOR).rstrip(":").strip() if a.kind == "heading" else ""
            name = _plain(b).strip() if b.kind == "heading" else ""
            # un subtítulo menor bajo «Prólogo» («El lado de Selene») o sangrado del índice va aparte
            if (label and name and a.page == b.page and CHAPTER_LABEL.fullmatch(label)
                    and not is_subpart(name) and not KEYWORDS.match(name.strip(LABEL_DECOR))
                    and id(b) not in inferred_subtitles and _key(name) not in toc_sub
                    and heading_size.get(id(b), 0) >= heading_size.get(id(a), 0) - 0.5):
                a.html = html.escape(f"{label}: {name}")
                a.rect = _rect([a, b]) if a.rect and b.rect else a.rect
                if ocr_blocks is not None and id(b) in ocr_blocks:
                    ocr_blocks[id(a)] = a
                heading_size.pop(id(b), None)
                del blocks[j + 1]
            else:
                j += 1
        # La portadilla ("The Eminence in Shadow", "- Volumen 5 -") va antes del primer capítulo con
        # palabra clave: no cuenta como capítulo (en la ventana queda como subtítulo).
        heads = [k for k, b in enumerate(blocks) if b.kind == "heading"]
        first = next((k for k in heads if KEYWORDS.match(html.unescape(blocks[k].html))), None)
        candidates = [k for k in heads if first is None or k >= first]
        # "El lado de Beretta" justo bajo "Capítulo 21: …" (Maryoku 6) es un subtítulo: como capítulo dejaba
        # vacío el 21. Con él, los títulos del libro que empiezan igual ("El lado de Selene").
        text = lambda k: html.unescape(blocks[k].html)
        lead = lambda k: " ".join(text(k).lower().split()[:2])
        candidate_set = set(candidates)
        under = {lead(k) for k in candidates if k - 1 in candidate_set and KEYWORDS.match(text(k - 1))
                 and not KEYWORDS.match(text(k))}
        candidates = [k for k in candidates if KEYWORDS.match(text(k)) or lead(k) not in under]
        # Easygoing (Bell T): quien narra («Van», «Arte») en 20 pt bajo capítulos de 36 pt. Un título sin palabra
        # clave bastante menor que todos los que la llevan es un apartado del capítulo, no otro capítulo. El
        # Archivista de Lunaria: «1. Pantalla de estado» en 14 pt bajo capítulos de 18 pt (78 %)
        labeled = [heading_size.get(id(blocks[k]), 0) for k in candidates if KEYWORDS.match(text(k))]
        if smallest := min(labeled, default=0):
            candidates = [k for k in candidates if KEYWORDS.match(text(k))
                          or heading_size.get(id(blocks[k]), smallest) > smallest * 0.8]
        # Megami no Yuusha 6: capítulos sin palabra clave antes de un «Capítulo 0» de avance al final;
        # un título anterior con bastante prosa debajo es un capítulo, no portadilla. Las fichas de personajes
        # o la sinopsis también llevan texto: esas siguen fuera
        if first is not None:
            prose = [k for k, nxt in zip(heads, heads[1:]) if k < first and not FRONT_MATTER.match(text(k))
                     and sum(_letters(_plain(b)) for b in blocks[k + 1:nxt] if b.kind == "p") >= CHAPTER_LETTERS]
            candidates = sorted(set(candidates) | set(prose))
        # La sangría explícita del índice distingue subtítulos aun si tienen el tamaño del capítulo.
        candidates = [k for k in candidates if KEYWORDS.match(text(k)) or _key(text(k)) not in toc_sub]
        # Devidan 2 (pág. 213): «A continuación, comienza una historia especial.» justo encima de «Amor y paz».
        # Una frase que anuncia el título siguiente de su página no abre un capítulo vacío.
        candidate_set = set(candidates)
        candidates = [k for k in candidates if not (
            k + 1 in candidate_set and blocks[k + 1].page == blocks[k].page and not KEYWORDS.match(text(k))
            and text(k).rstrip().endswith(".") and not text(k).rstrip().endswith("..") and len(text(k).split()) >= 4)]
    # Un título que el índice impreso nombra es un capítulo, aunque no lleve palabra clave ("Un caballero
    # al lado de Ischea"); los subtítulos ("El lado de…") no salen en el índice o salen sangrados (toc_sub).
    keys = _TocIndex()
    for title, _ in contents:
        if (key := _key(title)) not in toc_sub:
            keys.add(key)
    if keys.count:
        keys.ambiguous(_key(_plain(b)) for b in blocks if b.kind == "heading")
        candidates = sorted(set(candidates) | {k for k, b in enumerate(blocks)
                                               if b.kind == "heading" and keys.find(_key(_plain(b)))})
    if named := named_after_the_book(_plain(b) for b in blocks if b.kind == "heading"):
        candidates = sorted(set(candidates) | {k for k, b in enumerate(blocks)
                                               if b.kind == "heading" and _plain(b).strip(LABEL_DECOR) in named})
    candidates = [k for k in candidates if id(blocks[k]) not in inferred_subtitles]
    # "Parte 1", "Parte 2"… sin nombre y con la numeración que vuelve a empezar en cada capítulo
    # (Re Zero) son apartados del capítulo: subtítulos. "Parte uno: Stifled Shadow" sí es una parte.
    demoted = repeated_subparts((k, _plain(blocks[k])) for k in candidates)
    candidates = [k for k in candidates if k not in demoted]
    # Farming Life 1: el capítulo solo está en su portadilla, una ilustración sola en su página; los marcadores
    # son los episodios. Abre capítulo con el título del OCR, oculto (ya lo dice el dibujo). Solo la que abre
    # algo (la sigue un capítulo, o texto antes del primero): el OCR de cada ilustración costaba medio segundo
    chosen_ids = {id(blocks[k]) for k in candidates}
    first_chapter = blocks[candidates[0]].page if candidates else float("inf")
    ocr_cache = getattr(plan, "ocr_cache", None)
    if ocr_cache is None:
        ocr_cache = {}
    ocr_titles = getattr(plan, "ocr_titles", set())
    ocr_blocks = getattr(plan, "ocr_blocks", ())
    after, cards, card_ids = None, {}, set()
    for k in range(len(blocks) - 1, -1, -1):
        b = blocks[k]
        if b.kind != "image":
            after = b
            continue
        if (b.keep and b.page not in marked_pages and after is not None
                and (id(after) in chosen_ids or after.kind == "p" and after.page < first_chapter)
                and not any(o.page == b.page and o.kind != "break"
                            for o in blocks[max(0, k - 3):k] + blocks[k + 1:k + 4])
                and (name := cached_card_title(doc[b.page - 1], ocr_cache))):
            after = cards[k] = Block("heading", b.page, html.escape(name), opening=HIDDEN_TITLE)
            chosen_ids.add(id(after))
            card_ids.add(id(after))
    if cards:
        blocks[:] = [item for k, b in enumerate(blocks) for item in ((cards[k], b) if k in cards else (b,))]
    candidates = [k for k, b in enumerate(blocks) if id(b) in chosen_ids]
    candidates = recover_gaps(doc, blocks, candidates, plan, contents, pages, uses, inferred_subtitles)
    _record_evidence(blocks, candidates, bookmark_ids, keys, heading_size, ocr_titles, card_ids, ocr_blocks)
    return candidates, untitled


def dropped_titles(book, untitled):
    """Posiciones que habrían ocupado los títulos descartados por no tener texto, delante de lo que los seguía."""
    before = list(book.blocks)  # el análisis de antes: cada título quitado, delante de lo que lo seguía
    for title, after in untitled:
        at = next((i for i, b in enumerate(before) if b is after), None)
        if at is not None:
            before.insert(at, title)
    return [(i, b) for i, b in enumerate(before) if any(b is t for t, _ in untitled)]
