"""Mapa bidireccional extendido de composición PDF (sin Qt).

Extiende PageMap con correspondencia precisa entre bloques de la instantánea, secciones del editor, índices de
carácter (Python y UTF-16 de Qt, contemplando ligaduras, guionado, entidades, caracteres combinados, emojis,
furigana y texto bidireccional), páginas físicas y rectángulos en puntos PDF."""

from dataclasses import dataclass, field
import re
import unicodedata

import pymupdf

from lnc.motor.design.template import clean_template
from .footnotes import NOTE_GAP

# Ligaduras tipográficas comunes en fuentes serif/sans
LIGATURES = {
    "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl",
    "\ufb05": "st", "\ufb06": "st", "\u0132": "IJ", "\u0133": "ij",
}
# Caracteres invisibles de formato bidireccional o control que no aparecen como glifos
BIDI_CONTROL = set("\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff\u00ad")
QUOTE_NORM = str.maketrans({
    "«": '"', "»": '"', "“": '"', "”": '"', "„": '"',
    "‘": "'", "’": "'", "—": "-", "–": "-", "−": "-",
    "\u00a0": " ", "\u202f": " ", "\u2009": " ",
})
_GENERATED_EXPLAIN = {
    "toc": "Índice generado automáticamente desde los capítulos del libro (edita los títulos en «Contenido»).",
    "header": "Encabezado corriente generado por las opciones PDF o la plantilla (se configura en Opciones PDF).",
    "footer": "Pie de página generado por las opciones PDF o la plantilla (se configura en Opciones PDF).",
    "folio": "Número de página generado automáticamente según la paginación del PDF.",
    "cover": "Portada del libro (se cambia desde la ventana principal en «Portada…»).",
    "blank": "Página en blanco intencional (apertura de capítulo en página impar).",
}


def py_to_utf16(text, py_index):
    """Convierte un índice de Python en text a desplazamiento UTF-16 de Qt (emojis / planos astrales = 2 unidades)."""
    idx = max(0, min(int(py_index), len(text)))
    return len(text[:idx].encode("utf-16-le")) // 2


def utf16_to_py(text, u16_index):
    """Convierte un desplazamiento UTF-16 de Qt en índice de código Python dentro de text."""
    want = max(0, int(u16_index))
    acc = 0
    for i, ch in enumerate(text):
        step = 2 if ord(ch) > 0xFFFF else 1
        if acc + step > want:
            return i
        acc += step
    return len(text)


def _canonical_stream(text, *, drop_spaces=False):
    """Descompone text en [(carácter_canónico, índice_py_origen)] normalizando ligaduras, tildes, espacios y bidi."""
    out = []
    prev_space = False
    for i, ch in enumerate(text):
        if ch in BIDI_CONTROL or ch == "\ufffc":
            continue
        expanded = LIGATURES.get(ch, ch)
        if expanded == "…":
            expanded = "..."
        expanded = expanded.translate(QUOTE_NORM)
        norm = unicodedata.normalize("NFKD", expanded)
        for sub in norm:
            cat = unicodedata.category(sub)
            if cat.startswith("M") or sub in BIDI_CONTROL:
                continue
            if sub.isspace():
                if not drop_spaces and not prev_space:
                    out.append((" ", i))
                    prev_space = True
                continue
            prev_space = False
            out.append((sub.casefold(), i))
    return out


_LINE_HYPHEN = re.compile(r"[\-\u00ad\u2010\u2011]\n\s*")


def align_source_to_pdf(source_text, pdf_text):
    """Alinea índices de carácter entre source_text (editor) y pdf_text (PDF compuesto).

    Devuelve (pdf_to_src, src_to_pdf, confidence):
    - pdf_to_src: lista de len(pdf_text)+1 -> índice Python en source_text
    - src_to_pdf: lista de len(source_text)+1 -> índice Python en pdf_text
    - confidence: float en [0.0, 1.0]; >= 0.55 indica correspondencia fiable a nivel de carácter.
    """
    if not source_text or not pdf_text:
        return [0] * (len(pdf_text) + 1), [0] * (len(source_text) + 1), 0.0
    # Eliminar guiones de partición de palabras al final de línea (-, U+00AD, U+2010, U+2011)
    cleaned_chars = []
    clean_to_orig = []
    i = 0
    while i < len(pdf_text):
        m = _LINE_HYPHEN.match(pdf_text, i)
        if m:
            i = m.end()
            continue
        cleaned_chars.append(pdf_text[i])
        clean_to_orig.append(i)
        i += 1
    cleaned_pdf = "".join(cleaned_chars)
    clean_to_orig.append(len(pdf_text))

    # Alinear sobre caracteres no espacio evita que guiones invisibles o cortes de línea rompan la correspondencia
    s_stream = _canonical_stream(source_text, drop_spaces=True)
    p_stream = _canonical_stream(cleaned_pdf, drop_spaces=True)
    if not s_stream or not p_stream:
        return [0] * (len(pdf_text) + 1), [0] * (len(source_text) + 1), 0.0

    s_chars = "".join(c for c, _ in s_stream)
    p_chars = "".join(c for c, _ in p_stream)

    import difflib
    matcher = difflib.SequenceMatcher(None, s_chars, p_chars, autojunk=False)
    ratio = matcher.ratio()

    pdf_to_src = [None] * (len(pdf_text) + 1)
    src_to_pdf = [None] * (len(source_text) + 1)
    for sa, pa, size in matcher.get_matching_blocks():
        for off in range(size):
            s_py = s_stream[sa + off][1]
            p_clean = p_stream[pa + off][1]
            p_orig = clean_to_orig[min(p_clean, len(clean_to_orig) - 1)]
            if pdf_to_src[p_orig] is None:
                pdf_to_src[p_orig] = s_py
            if src_to_pdf[s_py] is None:
                src_to_pdf[s_py] = p_orig

    # Interpolación monótona para huecos (espacios, puntuación transformada, furigana)
    def fill(arr, limit):
        last = 0
        for idx in range(len(arr)):
            if arr[idx] is None:
                arr[idx] = last
            else:
                last = max(last, min(limit, arr[idx]))
                arr[idx] = last
        return arr

    return fill(pdf_to_src, len(source_text)), fill(src_to_pdf, len(pdf_text)), ratio


@dataclass
class LineBox:
    """Una línea compuesta de un fragmento con sus cajas de carácter opcionales."""
    rect: tuple  # (x0, y0, x1, y1) en puntos PDF
    text: str
    char_boxes: list = field(default_factory=list)  # [(x0, y0, x1, y1), ...] paralelo a text


@dataclass
class BlockFragment:
    """Presencia de un bloque de la instantánea en una página física del PDF."""
    block_id: int
    orig_block: int | None
    section: tuple | None
    sheet_block: int | None
    kind: str               # "p" | "heading" | "image" | "break" | "table" | "note" | "frame" | "generated"
    page: int               # índice 0-based en el PDF
    rect: tuple             # (x0, y0, x1, y1) en puntos PDF
    text: str = ""
    char_start: int = 0
    char_end: int = 0
    lines: list = field(default_factory=list)  # [LineBox]
    precision: str = "block"  # "char" | "block"
    note_id: str = ""
    generated_kind: str = ""

    def to_dict(self):
        return {
            "block_id": self.block_id,
            "orig_block": self.orig_block,
            "section": list(self.section) if self.section is not None else None,
            "sheet_block": self.sheet_block,
            "kind": self.kind,
            "page": self.page,
            "rect": list(self.rect),
            "text": self.text,
            "char_start": self.char_start,
            "char_end": self.char_end,
            "lines": [{"rect": list(ln.rect), "text": ln.text, "chars": [list(c) for c in ln.char_boxes]}
                      for ln in self.lines],
            "precision": self.precision,
            "note_id": self.note_id,
            "generated_kind": self.generated_kind,
        }

    @classmethod
    def from_dict(cls, data):
        sec = tuple(data["section"]) if data.get("section") is not None else None
        lines = [LineBox(tuple(ln["rect"]), ln.get("text", ""), [tuple(c) for c in ln.get("chars", ())])
                 for ln in data.get("lines", ())]
        return cls(
            block_id=int(data["block_id"]),
            orig_block=data.get("orig_block"),
            section=sec,
            sheet_block=data.get("sheet_block"),
            kind=str(data.get("kind", "p")),
            page=int(data["page"]),
            rect=tuple(data["rect"]),
            text=str(data.get("text", "")),
            char_start=int(data.get("char_start", 0)),
            char_end=int(data.get("char_end", 0)),
            lines=lines,
            precision=str(data.get("precision", "block")),
            note_id=str(data.get("note_id", "")),
            generated_kind=str(data.get("generated_kind", "")),
        )


@dataclass
class HitResult:
    """Resultado de consultar una coordenada PDF o un cursor del editor en el mapa bidireccional."""
    block_id: int
    orig_block: int | None
    section: tuple | None
    sheet_block: int | None
    kind: str
    page: int
    rect: tuple
    qt_utf16_offset: int = 0
    py_offset: int = 0
    precision: str = "block"
    note_id: str = ""
    generated_kind: str = ""
    explanation: str = ""


class LivePageMap:
    """Mapa bidireccional completo entre instantánea/editor y páginas/rectángulos del PDF compuesto."""

    def __init__(self, fragments=(), generated=(), places=None, sections=()):
        self.fragments = list(fragments)
        self.generated = list(generated)  # [BlockFragment] de encabezados, folios, índice, portada, blancos
        self.places = dict(places or {})
        self.sections = list(sections)
        self.by_block = {}
        self.by_sheet = {}   # (section, sheet_block) -> [fragment_idx]
        self.by_orig = {}    # orig_block -> [fragment_idx]
        self.by_page = {}    # page_index -> [fragment_idx]
        self.gen_by_page = {}
        self._index()

    def _index(self):
        self.by_block.clear()
        self.by_sheet.clear()
        self.by_orig.clear()
        self.by_page.clear()
        self.gen_by_page.clear()
        for i, frag in enumerate(self.fragments):
            self.by_block.setdefault(frag.block_id, []).append(i)
            self.by_page.setdefault(frag.page, []).append(i)
            if frag.section is not None and frag.sheet_block is not None:
                self.by_sheet.setdefault((frag.section, frag.sheet_block), []).append(i)
            if frag.orig_block is not None:
                self.by_orig.setdefault(frag.orig_block, []).append(i)
        for i, frag in enumerate(self.generated):
            self.gen_by_page.setdefault(frag.page, []).append(i)

    def to_dict(self):
        return {
            "fragments": [f.to_dict() for f in self.fragments],
            "generated": [g.to_dict() for g in self.generated],
            "places": self.places,
            "sections": self.sections,
        }

    @classmethod
    def from_dict(cls, data):
        if not data:
            return cls()
        return cls(
            fragments=[BlockFragment.from_dict(d) for d in data.get("fragments", ())],
            generated=[BlockFragment.from_dict(d) for d in data.get("generated", ())],
            places=data.get("places") or {},
            sections=data.get("sections") or (),
        )

    def fragments_for_editor(self, section, sheet_block, orig_block=None, *, include_notes=False):
        """Localiza todos los fragmentos PDF de un párrafo del editor por identidad de bloque (nunca solo por texto)."""
        indices = []
        if section is not None and sheet_block is not None:
            indices = self.by_sheet.get((tuple(section), int(sheet_block)), [])
        if not indices and orig_block is not None:
            indices = self.by_orig.get(int(orig_block), [])
        frags = [self.fragments[i] for i in indices]
        if not include_notes:
            non_notes = [f for f in frags if f.kind != "note"]
            if non_notes:
                frags = non_notes
        return frags

    def locate_editor(self, section, sheet_block, orig_block=None, qt_utf16_offset=0, source_text=""):
        """Editor → PDF: devuelve HitResult con la página y rectángulo más preciso para el cursor."""
        frags = self.fragments_for_editor(section, sheet_block, orig_block)
        if not frags:
            return None
        py_off = utf16_to_py(source_text, qt_utf16_offset) if source_text else 0
        # Párrafo dividido entre varias páginas: elegir el fragmento cuyo rango contiene py_off
        if len(frags) == 1:
            chosen = frags[0]
            local_off = py_off
        else:
            full_pdf = "\n".join(f.text for f in frags if f.text)
            if source_text and full_pdf:
                _, src_to_pdf, conf = align_source_to_pdf(source_text, full_pdf)
                pdf_target = src_to_pdf[min(py_off, len(src_to_pdf) - 1)] if conf >= 0.4 else py_off
            else:
                pdf_target = py_off
            chosen = next((f for f in frags if f.char_start <= pdf_target <= f.char_end), None)
            if chosen is None:
                chosen = frags[0] if pdf_target < frags[0].char_start else frags[-1]
            local_off = max(0, pdf_target - chosen.char_start)

        rect = chosen.rect
        precision = "block"
        if chosen.lines and chosen.text:
            # Si tenemos texto del fragmento y del editor, alinear a la línea y carácter exactos
            if len(frags) == 1 and source_text:
                _, src_to_pdf, conf = align_source_to_pdf(source_text, chosen.text)
                if conf >= 0.5:
                    local_off = src_to_pdf[min(py_off, len(src_to_pdf) - 1)]
                    precision = "char"
            elif chosen.precision == "char":
                precision = "char"
            acc = 0
            for ln in chosen.lines:
                end = acc + len(ln.text)
                if acc <= local_off <= end:
                    if ln.char_boxes and precision == "char":
                        c_idx = max(0, min(local_off - acc, len(ln.char_boxes) - 1))
                        cb = ln.char_boxes[c_idx]
                        rect = (ln.rect[0], min(ln.rect[1], cb[1]), ln.rect[2], max(ln.rect[3], cb[3]))
                    else:
                        rect = ln.rect
                    break
                acc = end + 1

        return HitResult(
            block_id=chosen.block_id,
            orig_block=chosen.orig_block,
            section=chosen.section,
            sheet_block=chosen.sheet_block,
            kind=chosen.kind,
            page=chosen.page,
            rect=rect,
            qt_utf16_offset=qt_utf16_offset,
            py_offset=py_off,
            precision=precision,
            note_id=chosen.note_id,
        )

    def hit_test(self, page_index, x_pt, y_pt, source_lookup=None):
        """PDF → Editor: convierte (page_index, x_pt, y_pt) en el bloque y desplazamiento más preciso.

        source_lookup: callable(fragment) -> texto visible del párrafo en el editor (opcional, para precisión carácter).
        """
        # 1. Buscar impacto directo en fragmentos reales de la página
        candidates = [self.fragments[i] for i in self.by_page.get(int(page_index), ())]
        hit = None
        best_area = float("inf")
        for frag in candidates:
            x0, y0, x1, y1 = frag.rect
            if x0 - 4 <= x_pt <= x1 + 4 and y0 - 3 <= y_pt <= y1 + 3:
                area = max(1.0, (x1 - x0) * (y1 - y0))
                # Preferir el fragmento más específico (ej. nota o párrafo dentro de un marco)
                if area < best_area:
                    best_area = area
                    hit = frag

        # 2. Si no hubo impacto en bloque editable, comprobar elementos generados (encabezado, folio, índice, portada)
        if hit is None:
            for gen in (self.generated[i] for i in self.gen_by_page.get(int(page_index), ())):
                x0, y0, x1, y1 = gen.rect
                if x0 - 6 <= x_pt <= x1 + 6 and y0 - 6 <= y_pt <= y1 + 6:
                    return HitResult(
                        block_id=-1, orig_block=None, section=None, sheet_block=None,
                        kind="generated", page=int(page_index), rect=gen.rect,
                        precision="block", generated_kind=gen.generated_kind,
                        explanation=_GENERATED_EXPLAIN.get(gen.generated_kind, "Elemento generado automáticamente."),
                    )

        # 3. Respaldo por proximidad vertical si el usuario pulsó justo entre líneas de un bloque
        if hit is None and candidates:
            nearest = min(candidates, key=lambda f: max(f.rect[1] - y_pt, y_pt - f.rect[3], 0.0)
                          + 0.25 * max(f.rect[0] - x_pt, x_pt - f.rect[2], 0.0))
            dist = max(nearest.rect[1] - y_pt, y_pt - nearest.rect[3], 0.0)
            if dist <= 18.0:
                hit = nearest

        if hit is None:
            return None

        # 4. Calcular desplazamiento de carácter exacto en el bloque si hay cajas de caracteres fiables
        py_off, u16_off, precision = 0, 0, "block"
        if hit.lines and hit.kind in ("p", "heading") and source_lookup is not None:
            src_text = source_lookup(hit) or ""
            if src_text:
                # Localizar línea más cercana a y_pt y carácter más cercano a x_pt
                line_idx, best_line = min(
                    enumerate(hit.lines),
                    key=lambda pair: max(pair[1].rect[1] - y_pt, y_pt - pair[1].rect[3], 0.0),
                )
                in_line = 0
                if best_line.char_boxes:
                    in_line = min(
                        range(len(best_line.char_boxes)),
                        key=lambda ci: abs((best_line.char_boxes[ci][0] + best_line.char_boxes[ci][2]) / 2.0 - x_pt),
                    )
                    # Si el clic fue más allá del centro del último carácter, ir tras él
                    cx = (best_line.char_boxes[in_line][0] + best_line.char_boxes[in_line][2]) / 2.0
                    if x_pt > cx and in_line + 1 <= len(best_line.text):
                        in_line += 1
                pdf_local = sum(len(ln.text) + 1 for ln in hit.lines[:line_idx]) + in_line

                # Si el bloque está partido en varias páginas, alinear contra el texto completo concatenado
                sibling_frags = [self.fragments[i] for i in self.by_block.get(hit.block_id, ())
                                 if self.fragments[i].kind != "note"]
                if len(sibling_frags) > 1:
                    full_pdf = "\n".join(f.text for f in sibling_frags if f.text)
                    pdf_global = hit.char_start + pdf_local
                    p2s, _, conf = align_source_to_pdf(src_text, full_pdf)
                    if conf >= 0.5:
                        py_off = p2s[min(pdf_global, len(p2s) - 1)]
                        u16_off = py_to_utf16(src_text, py_off)
                        precision = "char"
                else:
                    p2s, _, conf = align_source_to_pdf(src_text, hit.text)
                    if conf >= 0.5:
                        py_off = p2s[min(pdf_local, len(p2s) - 1)]
                        u16_off = py_to_utf16(src_text, py_off)
                        precision = "char"

        return HitResult(
            block_id=hit.block_id,
            orig_block=hit.orig_block,
            section=hit.section,
            sheet_block=hit.sheet_block,
            kind=hit.kind,
            page=hit.page,
            rect=hit.rect,
            qt_utf16_offset=u16_off,
            py_offset=py_off,
            precision=precision,
            note_id=hit.note_id,
        )


def _extract_page_lines(page):
    """Extrae una sola vez todas las LineBox de page con su punto medio vertical (evita N llamadas rawdict/página)."""
    raw = page.get_text("rawdict", flags=pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES)
    out = []
    for blk in raw.get("blocks", ()):
        if blk.get("type") != 0:
            continue
        for ln in blk.get("lines", ()):
            chars, boxes = [], []
            for sp in ln.get("spans", ()):
                for ch in sp.get("chars", ()):
                    c = ch.get("c", "")
                    b = ch.get("bbox")
                    if c and b:
                        chars.append(c)
                        boxes.append(b)
            raw_joined = "".join(chars)
            text = raw_joined.strip()
            if not text:
                continue
            lead = len(raw_joined) - len(raw_joined.lstrip())
            trail = len(raw_joined.rstrip())
            trimmed_boxes = boxes[lead:trail]
            rect = tuple(round(float(v), 2) for v in ln["bbox"])
            out.append(((rect[1] + rect[3]) / 2.0, LineBox(rect=rect, text=text, char_boxes=trimmed_boxes)))
    out.sort(key=lambda item: (item[1].rect[1], item[1].rect[0]))
    return out


def _filter_lines_in_rect(page_lines, clip_rect):
    """Filtra las LineBox ya extraídas cuyo centro cae dentro de clip_rect."""
    x0, y0, x1, y1 = clip_rect
    if x1 - x0 < 1.0 or y1 - y0 < 1.0:
        return [], ""
    matched = []
    for mid_y, lb in page_lines:
        if y0 - 1.0 <= mid_y <= y1 + 1.0:
            mid_x = (lb.rect[0] + lb.rect[2]) / 2.0
            if x0 - 4.0 <= mid_x <= x1 + 4.0:
                matched.append(lb)
    return matched, "\n".join(item.text for item in matched)


def build_live_page_map(document, options, page_map, pdf_doc, snapshot_origins=(), reuse_pages=None):
    """Construye el LivePageMap completo a partir del resultado real de Paginator y del pymupdf.Document.

    reuse_pages: {page_idx: ([BlockFragment], [BlockFragment])} opcional de páginas sin cambios para omitir rawdict.
    """
    origins = {o.snapshot_index: o for o in snapshot_origins}
    geometry = options.geometry
    reference = clean_template(options.template).get("reference", {})
    reuse = reuse_pages or {}
    fragments = []
    generated = []

    for idx, meta in enumerate(page_map.pages):
        if idx >= len(pdf_doc):
            break
        if idx in reuse:
            r_frags, r_gens = reuse[idx]
            for f in r_frags:
                ori = origins.get(f.block_id) if f.block_id >= 0 else None
                if ori is not None and (f.orig_block != ori.original_index or f.section != ori.section
                                        or f.sheet_block != ori.sheet_block):
                    f = BlockFragment(
                        f.block_id, ori.original_index, ori.section, ori.sheet_block, f.kind, f.page, f.rect,
                        f.text, f.char_start, f.char_end, f.lines, f.precision, f.note_id, f.generated_kind,
                    )
                fragments.append(f)
            generated.extend(r_gens)
            continue

        page = pdf_doc[idx]
        folio = idx + 1
        box = geometry.box(folio)
        pw, ph = float(page.rect.width), float(page.rect.height)

        if meta.is_blank:
            generated.append(BlockFragment(-1, None, None, None, "generated", idx, (0.0, 0.0, pw, ph),
                                           generated_kind="blank"))
            continue

        if meta.kind == "image":
            is_cover = meta.section is not None and meta.section.kind == "cover"
            blk_id = meta.picture_block_id
            if is_cover and blk_id is None:
                generated.append(BlockFragment(-1, None, None, None, "generated", idx, (0.0, 0.0, pw, ph),
                                               generated_kind="cover"))
            elif blk_id is not None:
                ori = origins.get(blk_id)
                fragments.append(BlockFragment(
                    block_id=blk_id,
                    orig_block=ori.original_index if ori else None,
                    section=ori.section if ori else None,
                    sheet_block=ori.sheet_block if ori else None,
                    kind="image",
                    page=idx,
                    rect=(0.0, 0.0, pw, ph),
                    precision="block",
                ))
            continue

        # Zonas de encabezado y pie/folio generadas automáticamente
        if box.y0 > 6:
            generated.append(BlockFragment(-1, None, None, None, "generated", idx, (0.0, 0.0, pw, float(box.y0)),
                                           generated_kind="header"))
        if ph - box.y1 > 6:
            generated.append(BlockFragment(-1, None, None, None, "generated", idx, (0.0, float(box.y1), pw, ph),
                                           generated_kind="folio"))

        if meta.section is not None and meta.section.kind == "contents":
            generated.append(BlockFragment(-1, None, None, None, "generated", idx,
                                           (float(box.x0), float(box.y0), float(box.x1), float(box.y1)),
                                           generated_kind="toc"))
            continue

        page_lines = _extract_page_lines(page)
        lift = reference.get("h1", {}).get("lift", 0) if meta.is_chapter_first else 0
        text_box = box - (0, lift, 0, lift)

        for band in meta.bands:
            seg = band.segment
            shift_y = float(text_box.y0) + float(band.top) - float(band.y0)
            for blk_id, strip_rect, elem_kind in getattr(seg, "block_boxes", ()):
                y0 = max(float(strip_rect.y0), float(band.y0))
                y1 = min(float(strip_rect.y1), float(band.y1))
                if y1 - y0 < 1.0:
                    continue
                px0 = max(float(text_box.x0), float(text_box.x0) + float(strip_rect.x0))
                px1 = min(float(text_box.x1), max(px0 + 4.0, float(text_box.x0) + float(strip_rect.x1)))
                py0 = max(0.0, y0 + shift_y)
                py1 = min(ph, y1 + shift_y)
                if py1 - py0 < 1.0:
                    continue
                rect = (round(px0, 2), round(py0, 2), round(px1, 2), round(py1, 2))
                ori = origins.get(blk_id)
                kind = (ori.kind if ori else elem_kind) or "p"
                if elem_kind in ("table", "row", "frame"):
                    kind = "table" if elem_kind in ("table", "row") else "frame"
                lines, txt = _filter_lines_in_rect(page_lines, rect)
                prec = "char" if lines and any(ln.char_boxes for ln in lines) and kind in ("p", "heading") else "block"
                fragments.append(BlockFragment(
                    block_id=blk_id,
                    orig_block=ori.original_index if ori else None,
                    section=ori.section if ori else None,
                    sheet_block=ori.sheet_block if ori else None,
                    kind=kind,
                    page=idx,
                    rect=rect,
                    text=txt,
                    lines=lines,
                    precision=prec,
                ))

        # Notas al pie de página (colocadas en el fondo de la caja de texto)
        if meta.footnotes:
            em = geometry.fontsize
            gap = NOTE_GAP * em
            y = float(box.y1) - sum(part.height for part in meta.footnotes) - gap * (len(meta.footnotes) - 1)
            for part in meta.footnotes:
                h = float(part.height)
                rect = (round(float(box.x0), 2), round(max(0.0, y), 2),
                        round(float(box.x1), 2), round(min(ph, y + h), 2))
                owner_blk = document.note_owners.get(part.key)
                ori = origins.get(owner_blk) if owner_blk is not None else None
                lines, txt = _filter_lines_in_rect(page_lines, rect)
                fragments.append(BlockFragment(
                    block_id=owner_blk if owner_blk is not None else -1,
                    orig_block=ori.original_index if ori else None,
                    section=ori.section if ori else None,
                    sheet_block=ori.sheet_block if ori else None,
                    kind="note",
                    page=idx,
                    rect=rect,
                    text=txt,
                    lines=lines,
                    precision="block",
                    note_id=str(part.key[1]),
                ))
                y += h + gap

    # Asignar rangos acumulados char_start / char_end a bloques repartidos entre varias páginas
    by_blk = {}
    for frag in fragments:
        if frag.block_id >= 0 and frag.kind != "note":
            by_blk.setdefault(frag.block_id, []).append(frag)
    for group in by_blk.values():
        group.sort(key=lambda f: (f.page, f.rect[1], f.rect[0]))
        pos = 0
        for frag in group:
            frag.char_start = pos
            frag.char_end = pos + len(frag.text)
            pos = frag.char_end + (1 if frag.text else 0)

    places = {f"{f}#{a}": (int(p), float(y)) for (f, a), (p, y) in page_map.places.items()}
    return LivePageMap(fragments, generated, places, [s.file for s in document.sections])
