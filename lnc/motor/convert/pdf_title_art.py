"""Detección de títulos vectoriales, portadillas sin recuadro y recuperación por huecos."""

from bisect import bisect_left
from collections import defaultdict
import html

import pymupdf
from PIL import Image, ImageChops, ImageFilter, ImageOps

from . import pdf_ocr
from .markup import HIDDEN_TITLE, _plain
from .model import Block
from .pdf_headings import SHOUT, _TocIndex, _key, _toc_match
from .pdf_pictures import _ReadingSpace
from .sections import LINKS, is_subpart
from .structure import (
    CHAPTER_LABEL,
    CHAPTER_THRESHOLD,
    FRAME_OR_SHOUT,
    INDENTED_TOC,
    NUMBER_SEQUENCE,
    PRINTED_TOC,
    SUBPART_STYLE,
    SUBTITLE_BOOKMARK,
    TITLE_ART_OCR,
    chapter_number,
    number_gaps,
    structure_decision,
    title_role,
)


VECTOR_MAX_STROKES = 3000  # por encima es una ilustración vectorial densa, no un título
VECTOR_MIN_STROKES = 4
VECTOR_INK_MIN = 0.15
VECTOR_INK_MAX = 0.70
VECTOR_MAX_BANDS = 2
BORDERLESS_MAX_STRIPS = 4
GAP_PAGES_PER_CHAPTER = 60  # un hueco de n capítulos abarca n + 1 capítulos (Azure Sword 2: 46 páginas para uno)


def _ink_key(page_number, band):
    return page_number, "ink", tuple(band)


def band_digest(page, band, cache):
    """Huella del recorte de tinta de una banda de vector_title_bands; la mide si aún no está en cache."""
    key = _ink_key(page.number, band)
    if key not in cache:
        _band_ink_coverage(_ReadingSpace(page), band, cache)
    return cache.get(key, (0.0, None))[1]


def _band_ink_coverage(space, band, cache=None):
    """Tinta y huella comparten el recorte que también usa la recuperación de huecos."""
    key = _ink_key(space.page.number, band)
    padded = (band + (-3, -3, 3, 3)) & space.rect
    if padded.is_empty or band.is_empty:
        return 0.0
    pix = space.pixmap(padded, 100)
    w, h = pix.width, pix.height
    if w < 4 or h < 4:
        return 0.0
    gray = Image.frombytes("RGB", (w, h), pix.samples).convert("L")
    border = (
        list(gray.crop((0, 0, w, 1)).tobytes())
        + list(gray.crop((0, h - 1, w, h)).tobytes())
        + list(gray.crop((0, 0, 1, h)).tobytes())
        + list(gray.crop((w - 1, 0, w, h)).tobytes())
    )
    border.sort()
    paper = border[len(border) // 2]
    sx, sy = w / padded.width, h / padded.height
    ix0 = max(0, round((band.x0 - padded.x0) * sx))
    iy0 = max(0, round((band.y0 - padded.y0) * sy))
    ix1 = min(w, max(ix0 + 1, round((band.x1 - padded.x0) * sx)))
    iy1 = min(h, max(iy0 + 1, round((band.y1 - padded.y0) * sy)))
    inner = gray.crop((ix0, iy0, ix1, iy1))
    total = inner.width * inner.height
    if not total:
        return 0.0
    hist = inner.histogram()
    ink = sum(c for v, c in enumerate(hist) if abs(v - paper) > 32)
    if cache is not None:
        cache[key] = ink / total, pix.digest
    return ink / total


def vector_title_bands(page, drawings, rows, body, avoid=(), cache=None):
    """Bandas de texto pasado a curvas (trazos rellenos con forma de letra) fuera de filas y avoid.
    Agrupa por línea en O(D log D) ordenando por y y luego por x. Devuelve [Rect]."""
    if not drawings or not body or body <= 0:
        return []
    space = _ReadingSpace(page)
    min_h, max_h = 0.6 * body, 4.0 * body
    glyphs = []
    for d in drawings:
        if d.get("fill") is None or d.get("fill_opacity", 1) == 0:
            continue
        # get_drawings ya entrega coordenadas sin giro, igual que las filas.
        r = pymupdf.Rect(d["rect"]) & space.rect
        if r.is_empty:
            continue
        h, w = r.height, r.width
        if min_h <= h <= max_h and 0 < w < 3 * h:
            items = d.get("items") or ()
            plain_rect = len(items) == 1 and items[0][0] == "re"
            glyphs.append((r, plain_rect))
            if len(glyphs) > VECTOR_MAX_STROKES:
                return []
    if len(glyphs) < VECTOR_MIN_STROKES:
        return []

    # Orden por centro vertical y barrido lineal para formar líneas sin comparar todos con todos.
    glyphs.sort(key=lambda item: ((item[0].y0 + item[0].y1) / 2, item[0].x0))
    lines = []  # [y0, y1, suma_cy, cuenta, [(Rect, plain_rect)]]
    for item in glyphs:
        r = item[0]
        cy = (r.y0 + r.y1) / 2
        if lines:
            cur = lines[-1]
            cur_cy = cur[2] / cur[3]
            cur_h = cur[1] - cur[0]
            new_y0, new_y1 = min(cur[0], r.y0), max(cur[1], r.y1)
            if abs(cy - cur_cy) <= 0.6 * max(cur_h, r.height) and new_y1 - new_y0 <= max_h:
                cur[0], cur[1], cur[2], cur[3] = new_y0, new_y1, cur[2] + cy, cur[3] + 1
                cur[4].append(item)
                continue
        lines.append([r.y0, r.y1, cy, 1, [item]])

    row_boxes = [pymupdf.Rect(r.box or (r.x0, r.y - r.size, r.x1, r.y + r.size * 0.3)) for r in rows]
    avoid_boxes = [pymupdf.Rect(a) for a in avoid]
    found = []
    for _, _, _, _, items in lines:
        if len(items) < VECTOR_MIN_STROKES:
            continue
        items.sort(key=lambda item: item[0].x0)
        runs = []
        run_count, non_rect, run_box = 1, int(not items[0][1]), pymupdf.Rect(items[0][0])
        for r, plain_rect in items[1:]:
            if r.x0 - run_box.x1 <= 1.8 * max(run_box.height, r.height):
                run_count += 1
                non_rect += int(not plain_rect)
                run_box |= r
            else:
                # Una trama de rectángulos simples ('re') no es texto pasado a curvas.
                if run_count >= VECTOR_MIN_STROKES and non_rect >= 2:
                    runs.append(run_box)
                run_count, non_rect, run_box = 1, int(not plain_rect), pymupdf.Rect(r)
        if run_count >= VECTOR_MIN_STROKES and non_rect >= 2:
            runs.append(run_box)
        for band in runs:
            if not (min_h <= band.height <= max_h and band.width >= 3 * band.height):
                continue
            if any(band.intersects(rb) for rb in row_boxes) or any(band.intersects(ab) for ab in avoid_boxes):
                continue
            ink_key = _ink_key(page.number, band)
            cov = cache[ink_key][0] if cache is not None and ink_key in cache else _band_ink_coverage(space, band, cache)
            if VECTOR_INK_MIN <= cov <= VECTOR_INK_MAX:
                found.append(band)
    return sorted(found, key=lambda b: (b.y0, b.x0))


def remove_band_drawings(page, page_drawings, band):
    """Quita de page_drawings (en su sitio) los trazos dentro de band para que no salgan como separadores."""
    clip = band + (-3, -3, 3, 3)
    page_drawings[:] = [d for d in page_drawings if not clip.contains(pymupdf.Rect(d["rect"]))]


def _borderless_strips(space, gray=None):
    """Hasta 4 franjas horizontales con bordes densos (posible texto sobre ilustración o degradado)."""
    if gray is None:
        pix = space.pixmap(space.rect, pdf_ocr.CARD_DPI)
        gray = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).convert("L")
    w, h = gray.size
    if w < 20 or h < 20:
        return []
    edges = gray.filter(ImageFilter.FIND_EDGES)
    # FIND_EDGES deja un marco brillante de 1 px; recortar 2 px evita franjas falsas en los bordes.
    inner = edges.crop((2, 2, w - 2, h - 2))
    strong = inner.point(lambda v: 255 if v > 36 else 0)
    iw, ih = strong.size
    profile = strong.resize((1, ih), Image.Resampling.BOX).tobytes()
    base = sorted(profile)[ih // 2]
    peak = max(profile, default=0)
    if peak < max(base + 8, 10):
        return []
    thr = max(base + 8, int(base * 1.5) + 4)
    if peak < thr:
        thr = max(base + 5, int(peak * 0.5))
    gap_limit = max(2, round(0.006 * h))
    spans = []
    for y, val in enumerate(profile):
        if val >= thr:
            if spans and y - spans[-1][1] <= gap_limit:
                spans[-1][1] = y
            else:
                spans.append([y, y])
    scale = 72 / pdf_ocr.CARD_DPI
    min_h, max_h = 0.012 * h, 0.14 * h
    scored = []
    for idx, (sy0, sy1) in enumerate(spans):
        sh = sy1 - sy0 + 1
        if not (min_h <= sh <= max_h):
            continue
        strip = strong.crop((0, sy0, iw, sy1 + 1))
        cols = strip.resize((iw, 1), Image.Resampling.BOX).tobytes()
        cbase = sorted(cols)[iw // 2]
        cthr = max(cbase + 8, 12)
        active_x = [x for x, v in enumerate(cols) if v >= cthr]
        if not active_x:
            continue
        x0, x1 = active_x[0] + 2, active_x[-1] + 2
        y0, y1 = sy0 + 2, sy1 + 2
        sw = x1 - x0 + 1
        if sw < max(0.08 * w, 1.5 * sh):
            continue
        pad_x = max(4, round(sh * 0.35))
        pad_y = max(3, round(sh * 0.25))
        # El relleno vertical no invade la franja vecina para que dos líneas cercanas no se pisen al binarizar.
        pad_top = min(pad_y, max(0, (sy0 - spans[idx - 1][1] - 1) // 2)) if idx > 0 else pad_y
        pad_bot = min(pad_y, max(0, (spans[idx + 1][0] - sy1 - 1) // 2)) if idx + 1 < len(spans) else pad_y
        rect = pymupdf.Rect(
            max(0, x0 - pad_x) * scale,
            max(0, y0 - pad_top) * scale,
            min(w, x1 + pad_x) * scale,
            min(h, y1 + pad_bot) * scale,
        ) & space.rect
        if rect.is_empty:
            continue
        contrast = max(profile[sy0:sy1 + 1]) - base
        scored.append((contrast, rect))
    scored.sort(key=lambda item: -item[0])
    chosen = [rect for _, rect in scored[:BORDERLESS_MAX_STRIPS]]
    return sorted(chosen, key=lambda r: (r.y0, r.x0))


def _binarize_pair(crop):
    """Dos binarizaciones en negro sobre blanco: (texto oscuro sobre claro, texto claro sobre oscuro).
    Restar un desenfoque amplio elimina degradados y conserva solo los trazos finos de la letra."""
    radius = max(16, min(40, crop.height // 2))
    bg = crop.filter(ImageFilter.BoxBlur(radius))
    dark_ink = ImageChops.subtract(bg, crop)
    light_ink = ImageChops.subtract(crop, bg)
    normal = dark_ink.point(lambda v: 0 if v > 36 else 255)
    inverted = light_ink.point(lambda v: 0 if v > 36 else 255)
    return (
        ImageOps.expand(normal, border=pdf_ocr.OCR_BORDER, fill=255),
        ImageOps.expand(inverted, border=pdf_ocr.OCR_BORDER, fill=255),
    )


def borderless_card_title(page, preview=None):
    """Portadilla ilustrada sin recuadros lisos: busca hasta 4 franjas de texto sobre degradado o dibujo y las lee
    con un único OCR (normal e invertida). Devuelve «Capítulo N: Nombre» solo si hay etiqueta de capítulo."""
    if not pdf_ocr.has_ocr_data():
        return ""
    try:
        space = _ReadingSpace(page)
        strips = _borderless_strips(space, preview)
        if not strips:
            return ""
        normals, inverteds = [], []
        for box in strips:
            pix = space.pixmap(box, 300)
            crop = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).convert("L")
            norm_img, inv_img = _binarize_pair(crop)
            normals.append(norm_img)
            inverteds.append(inv_img)
        crops = normals + inverteds
        sheet = Image.new("L", (max(c.width for c in crops), sum(c.height for c in crops)), 255)
        tops, y = [], 0
        for crop in crops:
            tops.append(y)
            sheet.paste(crop, (0, y))
            y += crop.height
        rgb = sheet.convert("RGB")
        pix = pymupdf.Pixmap(pymupdf.csRGB, rgb.width, rgb.height, rgb.tobytes(), False)
        texts = [[] for _ in crops]
        with pdf_ocr.ocr_scan(pix) as scan:
            if scan[0].rect.width <= 0:
                return ""
            scale = pix.width / scan[0].rect.width
            for word in scan[0].get_text("words", sort=True):
                middle = (word[1] + word[3]) / 2 * scale
                slot = max((k for k, top in enumerate(tops) if top <= middle), default=0)
                texts[slot].append(word[4])
        count = len(strips)
        normal_labels = [(box, None, " ".join(words)) for box, words in zip(strips, texts[:count])]
        inv_labels = [(box, None, " ".join(words)) for box, words in zip(strips, texts[count:])]
        found = [t for labels in (normal_labels, inv_labels)
                 if (t := pdf_ocr._parse_card_labels(labels, space.rect.width))]
        if not found:
            return ""
        return max(found, key=lambda t: (":" in t, len(t)))
    except Exception:
        return ""


def ocr_title(page, box, cache=None, reader=None):
    """Lee una banda con _image_title usando cache por (página, caja redondeada) dentro del análisis."""
    key = (page.number, tuple(round(v) for v in box))
    if cache is not None and key in cache:
        return cache[key]
    fn = reader or pdf_ocr._image_title
    text = fn(page, box)
    if cache is not None:
        cache[key] = text
    return text


def cached_card_title(page, cache=None):
    """card_title con cache por página dentro del análisis."""
    key = (page.number, "card")
    if cache is not None and key in cache:
        return cache[key]
    text = pdf_ocr.card_title(page, cache)
    if cache is not None:
        cache[key] = text
    return text


def cached_borderless_card_title(page, cache=None):
    """borderless_card_title con cache por página dentro del análisis."""
    key = (page.number, "borderless")
    if cache is not None and key in cache:
        return cache[key]
    number, preview = cache.pop("card_preview", (None, None)) if cache is not None else (None, None)
    text = borderless_card_title(page, preview if number == page.number else None)
    if cache is not None:
        cache[key] = text
    return text


def _append_evidence(block, extra):
    """Añade pares (código, peso) sin duplicar códigos ya presentes en block.evidence."""
    seen = {code for code, _ in block.evidence}
    add = tuple((code, weight) for code, weight in extra if code not in seen)
    if add:
        block.evidence = block.evidence + add


def _matches_missing(name, wanted):
    """Número entero de capítulo que coincide con wanted, o None (nunca inventa por aritmética)."""
    parsed = chapter_number(name)
    if parsed and parsed[0] == "chapter" and parsed[1] is not None and parsed[1].is_integer():
        num = int(parsed[1])
        if num in wanted:
            return num
    return None


def _matches_toc_entry(name, toc_title, toc_key):
    """¿El título leído por OCR corresponde a esta entrada del índice impreso?"""
    key = _key(name)
    if not key:
        return False
    if _toc_match(key, toc_key):
        return True
    parsed_a, parsed_b = chapter_number(name), chapter_number(toc_title)
    return bool(parsed_a and parsed_b and parsed_a == parsed_b and parsed_a[1] is not None)


def _wide_banners(page, rows, uses, allow_empty=False):
    """Imágenes anchas encima del primer texto de la página (o solas en una separadora sin texto dentro de un hueco)
    que no se repiten por el libro (uses <= 2)."""
    if not rows and not allow_empty:
        return []
    space = _ReadingSpace(page)
    width, height = space.rect.width, space.rect.height
    text_top = min(r.y - r.size for r in rows) if rows else height
    banners = []
    for info in page.get_image_info(xrefs=True):
        xref = info.get("xref", 0)
        if xref and uses.get(xref, 0) > 2:
            continue
        box = pymupdf.Rect(info["bbox"]) & space.rect
        if box.is_empty:
            continue
        if box.y1 <= text_top + 2 and box.width > width * 0.3 and box.height <= height * 0.35:
            banners.append(box)
    return sorted(banners, key=lambda b: (b.y0, b.x0))


class _PageIndex:
    """Los bloques no cambian de posición hasta materializar las inserciones al final."""

    def __init__(self, blocks):
        self.starts, self.headings = {}, defaultdict(list)
        self.covered_breaks = set()
        for k, block in enumerate(blocks):
            self.starts.setdefault(block.page, k)
            if block.kind == "heading":
                self.headings[block.page].append(k)
        self.pages = sorted(self.starts)
        self.size = len(blocks)

    def start(self, page):
        i = bisect_left(self.pages, page)
        return self.starts[self.pages[i]] if i < len(self.pages) else self.size


def _reading_rect(page, block):
    """rect del bloque en el espacio de las bandas: las imágenes lo guardan girado (_shown), el resto sin girar."""
    rect = pymupdf.Rect(block.rect)
    return rect * page.derotation_matrix if block.kind == "image" and page.rotation else rect


def _insert_position(blocks, box, lo, hi, page):
    """Una banda a media página va después de los párrafos que la preceden (también tras resplit sin rect)."""
    for k in range(lo, hi):
        blk = blocks[k]
        rect = _reading_rect(page, blk) if blk.rect else blk.rect
        if not rect and blk.lines:
            ys = [ln[4] for ln in blk.lines if ln[0] == blk.page]
            if ys:
                if max(ys) >= box.y0:
                    return k
                continue
        if not rect or rect[3] >= box.y0:
            return k
    return hi


def _subtitle_keys_map(plan):
    """Claves de marcadores de nivel >= 2 por página (base 0), desde plan o derivadas de outline_entries."""
    sub = getattr(plan, "subtitle_keys", None)
    if sub is not None:
        return sub
    out = {}
    for level, title, p in getattr(plan, "outline_entries", ()):
        if level > 1 and (key := _key(title)):
            out.setdefault(p - 1, set()).add(key)
    return out


def _in_local_frame(page, rect, page_frames):
    """¿El centro de rect cae dentro de un recuadro local (descarta el marco de página entera)?"""
    if not rect or not page_frames:
        return False
    cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
    bounds = _ReadingSpace(page).rect
    limit = bounds.width * bounds.height * 0.7
    return any(abs(f) < limit and f.x0 <= cx <= f.x1 and f.y0 <= cy <= f.y1 for f in page_frames)


def _decide_recovery(plain, page_num, rect, positive, plan, page=None, block_id=None, inferred_subtitles=()):
    """Resuelve con StructureDecision si una promoción o inserción de recover_gaps alcanza CHAPTER_THRESHOLD."""
    ev = list(positive)
    key = _key(plain)
    sub_marks = _subtitle_keys_map(plan).get(page_num - 1, ())
    if key and sub_marks and any(_toc_match(key, mark) for mark in sub_marks):
        ev.append(("subtitle_bookmark", SUBTITLE_BOOKMARK))
    toc_sub = getattr(plan, "toc_sub", set())
    if key and key in toc_sub:
        ev.append(("indented_toc", INDENTED_TOC))
    if (block_id is not None and block_id in inferred_subtitles) or is_subpart(plain):
        ev.append(("subpart_style", SUBPART_STYLE))
    frames = getattr(plan, "frames", ())
    page_frames = frames[page_num - 1] if page is not None and page_num - 1 < len(frames) else ()
    if SHOUT.fullmatch(plain.strip()) or (page is not None and _in_local_frame(page, rect, page_frames)):
        ev.append(("frame_or_shout", FRAME_OR_SHOUT))
    decision = structure_decision(ev)
    return decision if decision.score >= CHAPTER_THRESHOLD else None


def _evidence_pairs(decision):
    return tuple((item.code, item.weight) for item in decision.evidence)


def _matched_titles(blocks, chosen_ids, inserts, contents=()):
    index = _TocIndex()
    for b in blocks:
        if id(b) in chosen_ids:
            text = _plain(b)
            index.add(_key(text), b.page, text)
    for group in inserts.values():
        for heading in group:
            text = _plain(heading)
            index.add(_key(text), heading.page, text)
    # Dos «Interludio: …» en el índice: el único «Interludio» ya casado no responde por los dos
    index.ambiguous(_key(title) for title, _ in contents)
    return index


def _estimate_toc_offset(blocks, chosen_ids, inserts, contents, toc_sub, matched=None):
    """Estima el desfase (página PDF − página impresa) como mediana sobre >= 2 entradas del índice ya casadas.
    Devuelve None si no hay al menos 2 coincidencias coherentes (±1 respecto a la mediana)."""
    matched = matched or _matched_titles(blocks, chosen_ids, inserts, contents)
    offsets = []
    for toc_title, printed_page in contents:
        if printed_page is None:
            continue
        toc_key = _key(toc_title)
        if not toc_key or toc_key in toc_sub or LINKS.search(toc_title):
            continue
        if title_role(toc_title) in ("front", "art", "subpart"):
            continue
        match_page = matched.find(toc_key, toc_title)
        if match_page is not None:
            offsets.append(match_page - printed_page)
    if len(offsets) < 2:
        return None
    offsets.sort()
    mid = len(offsets) // 2
    median = offsets[mid] if len(offsets) % 2 else round((offsets[mid - 1] + offsets[mid]) / 2)
    if sum(abs(d - median) <= 1 for d in offsets) < max(2, (len(offsets) + 1) // 2):
        return None
    return median


def _renumber_in_gap(raw, gap_context=None):
    """Normaliza la numeración OCR de raw usando los capítulos vecinos del hueco cuando un solo dígito
    quedó corrupto ('39, 49, 41' -> '40', '49, 58' -> '50'), sin reescribir números ajenos."""
    if not raw:
        return ""
    single = pdf_ocr._renumber([raw])[0]
    if not gap_context:
        return single
    prev_title, next_title = gap_context
    # Una cabecera repetida del extremo no demuestra que falte un dígito.
    name = _key(pdf_ocr.OCR_NUMBER.sub("", single, count=1))
    for neighbor in gap_context:
        if neighbor and (_key(single) == _key(pdf_ocr._renumber([neighbor])[0])
                         or name and name == _key(pdf_ocr.OCR_NUMBER.sub("", neighbor, count=1))):
            return single
    seq = [t for t in (prev_title, single, next_title) if t]
    pos = 1 if prev_title else 0
    if len(seq) < 2:
        return single
    candidate = pdf_ocr._renumber(seq)[pos]
    if candidate == single:
        return single
    m_old = pdf_ocr.OCR_NUMBER.match(single)
    m_new = pdf_ocr.OCR_NUMBER.match(candidate)
    if m_old and m_new and len(m_old[2]) == len(m_new[2]) and sum(a != b for a, b in zip(m_old[2], m_new[2])) == 1:
        return candidate
    return single


def _recover_from_page_art(doc, blocks, p, lo, hi, plan, pages, uses, cache, matcher, base_evidence,
                           inserts, chosen_ids, index, inferred_subtitles=(), check_images=True, check_banners=True,
                           allow_empty_banners=False, gap_context=None):
    """Prueba (b) imagen conservada, (c) banner ancho y (d) bandas vectoriales en la página p.
    Solo inserta si StructureDecision alcanza CHAPTER_THRESHOLD. Devuelve el resultado de matcher o None."""
    page = doc[p - 1]
    lo, hi = max(lo, index.start(p)), min(hi, index.start(p + 1))
    if lo > hi:
        return None
    if check_images:
        for k in range(lo, hi):
            b = blocks[k]
            if b.page != p or b.kind != "image" or not b.keep or k in inserts:
                continue
            if k > 0 and blocks[k - 1].kind == "heading" and blocks[k - 1].page == p and id(blocks[k - 1]) in chosen_ids:
                continue
            raw = cached_card_title(page, cache) or cached_borderless_card_title(page, cache)
            name = _renumber_in_gap(raw, gap_context) if raw else ""
            if not name:
                continue
            hit = matcher(name)
            if hit is not None:
                pos_ev = (("title_art_ocr", TITLE_ART_OCR),) + (
                    (("chapter_label", CHAPTER_LABEL),) if chapter_number(name) is not None else ()
                ) + base_evidence
                decision = _decide_recovery(name, p, (), pos_ev, plan, page=page, inferred_subtitles=inferred_subtitles)
                if decision is None:
                    continue
                heading = Block("heading", p, html.escape(name), opening=HIDDEN_TITLE, evidence=_evidence_pairs(decision))
                inserts.setdefault(k, []).append(heading)
                chosen_ids.add(id(heading))
                return hit

    rows = pages[p - 1] if p - 1 < len(pages) else []
    if check_banners:
        for box in _wide_banners(page, rows, uses, allow_empty=allow_empty_banners):
            raw = ocr_title(page, box, cache)
            name = _renumber_in_gap(raw, gap_context) if raw else ""
            hit = matcher(name) if name else None
            if hit is not None:
                pos_ev = (("title_art_ocr", TITLE_ART_OCR),) + (
                    (("chapter_label", CHAPTER_LABEL),) if chapter_number(name) is not None else ()
                ) + base_evidence
                decision = _decide_recovery(
                    name, p, tuple(box), pos_ev, plan, page=page, inferred_subtitles=inferred_subtitles,
                )
                if decision is None:
                    continue
                at = _insert_position(blocks, box, lo, hi, page)
                lives_in_img = (at < hi and blocks[at].page == p and blocks[at].kind == "image"
                                and blocks[at].keep and blocks[at].rect
                                and _reading_rect(page, blocks[at]).intersects(box))
                heading = Block(
                    "heading", p, html.escape(name), opening=HIDDEN_TITLE if lives_in_img else "",
                    rect=tuple(box), evidence=_evidence_pairs(decision),
                )
                inserts.setdefault(at, []).append(heading)
                chosen_ids.add(id(heading))
                return hit

    drawings = getattr(plan, "drawings", ())
    tables = getattr(plan, "tables", ())
    frames = getattr(plan, "frames", ())
    body = getattr(plan, "body", 0)
    if p - 1 < len(drawings) and drawings[p - 1] and body:
        avoid = ([t.box for t in tables[p - 1]] if p - 1 < len(tables) else []) + (
            list(frames[p - 1]) if p - 1 < len(frames) else [])
        for box in vector_title_bands(page, drawings[p - 1], rows, body, avoid, cache=cache)[:VECTOR_MAX_BANDS]:
            raw = ocr_title(page, box, cache)
            name = _renumber_in_gap(raw, gap_context) if raw else ""
            hit = matcher(name) if name else None
            if hit is not None:
                pos_ev = (("title_art_ocr", TITLE_ART_OCR),) + (
                    (("chapter_label", CHAPTER_LABEL),) if chapter_number(name) is not None else ()
                ) + base_evidence
                decision = _decide_recovery(
                    name, p, tuple(box), pos_ev, plan, page=page, inferred_subtitles=inferred_subtitles,
                )
                if decision is None:
                    continue
                at = _insert_position(blocks, box, lo, hi, page)
                # Solo los trazos de esta banda pudieron salir ya como adornos de escena.
                drawn = getattr(plan, "drawn_breaks", ())
                clip = box + (-3, -3, 3, 3)
                for j in range(lo, hi):
                    b = blocks[j]
                    # _drawn sale de get_drawings: sin girar, como la banda.
                    if b.kind == "break" and id(b) in drawn and b.rect and clip.contains(pymupdf.Rect(b.rect)):
                        index.covered_breaks.add(j)
                heading = Block("heading", p, html.escape(name), rect=tuple(box), evidence=_evidence_pairs(decision))
                inserts.setdefault(at, []).append(heading)
                chosen_ids.add(id(heading))
                return hit
    return None


def recover_gaps(doc, blocks, candidates, plan, contents, pages, uses, inferred_subtitles=()):
    """Recuperación dirigida por huecos de numeración y entradas del índice impreso sin candidato.
    Modifica blocks en su sitio si inserta títulos y devuelve la lista actualizada de índices candidatos."""
    if not candidates and not contents:
        return candidates
    cache = getattr(plan, "ocr_cache", None)
    if cache is None:
        cache = {}
    toc_pages = getattr(plan, "toc_pages", set())
    toc_sub = getattr(plan, "toc_sub", set())
    chosen_ids = {id(blocks[k]) for k in candidates}
    inserts = {}
    index = _PageIndex(blocks) if doc is not None else None

    # 1. Huecos en la secuencia entera de capítulos candidatos.
    cand_titles = [(k, _plain(blocks[k])) for k in candidates]
    for gap in number_gaps(cand_titles):
        p_start, p_end = blocks[gap.after].page, blocks[gap.before].page
        if p_end < p_start or p_end - p_start > GAP_PAGES_PER_CHAPTER * (len(gap.missing) + 1):
            continue
        remaining = set(gap.missing)
        lo, hi = gap.after + 1, gap.before
        # (a) Título ya detectado pero no candidato cuyo número es el que falta.
        for k in range(lo, hi):
            b = blocks[k]
            if b.kind != "heading" or id(b) in chosen_ids:
                continue
            plain = _plain(b)
            hit = _matches_missing(plain, remaining)
            if hit is not None:
                page = doc[b.page - 1] if doc is not None and 1 <= b.page <= len(doc) else None
                decision = _decide_recovery(
                    plain, b.page, b.rect,
                    (("chapter_label", CHAPTER_LABEL), ("number_sequence", NUMBER_SEQUENCE)),
                    plan, page=page, block_id=id(b), inferred_subtitles=inferred_subtitles,
                )
                if decision is None:
                    continue
                chosen_ids.add(id(b))
                _append_evidence(b, _evidence_pairs(decision))
                remaining.discard(hit)
                if not remaining:
                    break
        if not remaining or doc is None:
            continue
        # (b) Imágenes conservadas en el hueco, luego (c) banners y (d) bandas vectoriales.
        gap_context = (_plain(blocks[gap.after]), _plain(blocks[gap.before]))
        gap_pages = [p for p in range(p_start, p_end + 1) if p - 1 not in toc_pages
                     and (p_start < p < p_end or max(lo, index.start(p)) < min(hi, index.start(p + 1)))]
        for p in gap_pages:
            if not remaining:
                break
            # Si gap.after ya abre en p_start, un banner encima del texto de p_start pertenece al capítulo anterior.
            can_banner = not (p == p_start and blocks[gap.after].kind == "heading")
            hit = _recover_from_page_art(
                doc, blocks, p, lo, hi, plan, pages, uses, cache,
                lambda name: _matches_missing(name, remaining),
                (("number_sequence", NUMBER_SEQUENCE),),
                inserts, chosen_ids, index, inferred_subtitles=inferred_subtitles,
                check_images=True, check_banners=can_banner, allow_empty_banners=True, gap_context=gap_context,
            )
            if hit is not None:
                remaining.discard(hit)

    # 1b. Cola: los últimos capítulos pueden existir solo en arte, sin capítulo posterior que cierre un hueco. Solo en
    # libros que ya titulan capítulos con arte (OCR o portadilla oculta): leer cada lámina de un libro normal es caro
    # y en Kage 7 convertía su página de créditos en un capítulo «Parte».
    ocr_titles = getattr(plan, "ocr_titles", None) or set()
    ocr_blocks = getattr(plan, "ocr_blocks", None) or ()
    art_titled = any(h.opening == HIDDEN_TITLE or ("title_art_ocr", TITLE_ART_OCR) in h.evidence
                     for group in inserts.values() for h in group) or any(
        b.opening == HIDDEN_TITLE or id(b) in ocr_blocks
        or (ocr_titles and (b.page, _key(_plain(b))) in ocr_titles)
        for b in blocks if id(b) in chosen_ids)
    numbered = [(k, chapter_number(_plain(blocks[k]))) for k in candidates]
    numbered = [(k, v[1]) for k, v in numbered if v and v[0] == "chapter" and v[1] is not None and v[1].is_integer()]
    if art_titled and numbered and doc is not None:
        last, value = numbered[-1]
        hi = next((k for k in candidates if k > last), len(blocks))
        hi_page = blocks[hi].page if hi < len(blocks) else len(doc)
        next_num = int(value) + 1
        p_start = blocks[last].page
        prev_title = _plain(blocks[last])
        while p_start < hi_page:
            wanted = {next_num}
            p_end = min(hi_page, p_start + GAP_PAGES_PER_CHAPTER)
            found_page = None
            for p in range(p_start + 1, p_end + 1):
                if p - 1 in toc_pages:
                    continue
                hit = _recover_from_page_art(
                    doc, blocks, p, last + 1, hi, plan, pages, uses, cache,
                    lambda name, w=wanted: _matches_missing(name, w),
                    (("number_sequence", NUMBER_SEQUENCE),),
                    inserts, chosen_ids, index, inferred_subtitles=inferred_subtitles,
                    check_images=True, check_banners=True, allow_empty_banners=True,
                    gap_context=(prev_title, ""),
                )
                if hit is not None:
                    found_page = p
                    break
            if found_page is None:
                break
            p_start = found_page
            added = next((h for group in inserts.values() for h in group
                          if h.page == found_page and _matches_missing(_plain(h), wanted) == next_num), None)
            if added is not None:
                prev_title = _plain(added)
            next_num += 1

    # 2. Entradas del índice impreso con página que siguen sin casar (página impresa + desfase estimado ±1).
    if contents and doc is not None:
        matched = _matched_titles(blocks, chosen_ids, inserts, contents)
        offset = _estimate_toc_offset(blocks, chosen_ids, inserts, contents, toc_sub, matched)
        if offset is not None:
            total_pages = len(doc)
            for toc_title, printed_page in contents:
                if printed_page is None:
                    continue
                toc_key = _key(toc_title)
                if not toc_key or toc_key in toc_sub or LINKS.search(toc_title):
                    continue
                if title_role(toc_title) in ("front", "art", "subpart"):
                    continue
                if matched.find(toc_key, toc_title) is not None:
                    continue
                pdf_page = printed_page + offset
                if not (1 <= pdf_page <= total_pages):
                    continue
                near_pages = [p for p in (pdf_page, pdf_page - 1, pdf_page + 1)
                              if 1 <= p <= total_pages and p - 1 not in toc_pages]
                recovered = False
                for p in near_pages:
                    for k in index.headings.get(p, ()):
                        b = blocks[k]
                        if id(b) in chosen_ids:
                            continue
                        plain = _plain(b)
                        if _matches_toc_entry(plain, toc_title, toc_key):
                            pos_ev = (("printed_toc", PRINTED_TOC),) + (
                                (("chapter_label", CHAPTER_LABEL),) if chapter_number(plain) is not None else ()
                            )
                            decision = _decide_recovery(
                                plain, b.page, b.rect, pos_ev, plan,
                                page=doc[b.page - 1], block_id=id(b), inferred_subtitles=inferred_subtitles,
                            )
                            if decision is None:
                                continue
                            chosen_ids.add(id(b))
                            _append_evidence(b, _evidence_pairs(decision))
                            matched.add(_key(plain), p, plain)
                            recovered = True
                            break
                    if recovered:
                        break
                    hit = _recover_from_page_art(
                        doc, blocks, p, 0, len(blocks), plan, pages, uses, cache,
                        lambda name: name if _matches_toc_entry(name, toc_title, toc_key) else None,
                        (("printed_toc", PRINTED_TOC),),
                        inserts, chosen_ids, index, inferred_subtitles=inferred_subtitles,
                        check_images=True, allow_empty_banners=True,
                    )
                    if hit is not None:
                        matched.add(_key(hit), p, hit)
                        break

    if inserts:
        rebuilt = []
        for k, b in enumerate(blocks):
            if k in inserts:
                rebuilt.extend(inserts[k])
            if k not in index.covered_breaks:
                rebuilt.append(b)
        if len(blocks) in inserts:
            rebuilt.extend(inserts[len(blocks)])
        blocks[:] = rebuilt
    return [k for k, b in enumerate(blocks) if id(b) in chosen_ids]
