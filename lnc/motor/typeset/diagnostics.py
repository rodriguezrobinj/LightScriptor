"""Guías de maquetación y diagnóstico visual del PDF compuesto (Fase 7, sin Qt).

Calcula la geometría real de guías (área segura, caja de texto, márgenes, medianil, líneas base, sangrías,
encabezados, pies, límites de imágenes y reserva de notas) y localiza incidencias reales o sospechas tipográficas
a partir de los datos del motor (TypesetOptions, PageMeta, LivePageMap y pymupdf.Document). No modifica jamás el PDF."""

from dataclasses import dataclass, field

import pymupdf

from lnc.motor.design.template import clean_template
from .footnotes import NOTE_GAP, RULE_GAP
from .spec import MM_TO_PT

GUIDE_KEYS = (
    ("safe_area", "Área segura", "Margen de seguridad de corte e impresión"),
    ("text_box", "Caja de texto", "Área útil de composición del cuerpo"),
    ("margins", "Márgenes", "Bordes superior, inferior, interior y exterior"),
    ("gutter", "Medianil", "Zona de lomo y encuadernación"),
    ("baselines", "Líneas base", "Rejilla tipográfica de interlineado"),
    ("indents", "Sangrías", "Alineación de sangría de primera línea"),
    ("header", "Encabezado", "Banda reservada para cabecera corriente"),
    ("footer", "Pie de página", "Banda reservada para pie y numeración"),
    ("images", "Imágenes", "Límites efectivos de las ilustraciones"),
    ("footnotes", "Reserva de notas", "Espacio ocupado por las notas al pie"),
)

DIAG_ICONS = {
    "error": "✖",
    "warning": "⚠",
    "suspicion": "?",
}


@dataclass
class PdfDiagnostic:
    """Incidencia o sospecha localizada en una página concreta del PDF compuesto."""
    kind: str
    severity: str       # "error" | "warning" | "suspicion"
    page: int           # 0-based
    rect: tuple         # (x0, y0, x1, y1) en puntos PDF
    title: str
    explanation: str
    uncertain: bool = False
    block_id: int | None = None
    orig_block: int | None = None
    section: tuple | None = None
    sheet_block: int | None = None

    def to_dict(self):
        return {
            "kind": self.kind,
            "severity": self.severity,
            "page": self.page,
            "rect": list(self.rect),
            "title": self.title,
            "explanation": self.explanation,
            "uncertain": self.uncertain,
            "block_id": self.block_id,
            "orig_block": self.orig_block,
            "section": list(self.section) if self.section is not None else None,
            "sheet_block": self.sheet_block,
        }

    @classmethod
    def from_dict(cls, d):
        sec = tuple(d["section"]) if d.get("section") is not None else None
        return cls(
            kind=str(d.get("kind", "")),
            severity=str(d.get("severity", "warning")),
            page=int(d.get("page", 0)),
            rect=tuple(d.get("rect", (0.0, 0.0, 0.0, 0.0))),
            title=str(d.get("title", "")),
            explanation=str(d.get("explanation", "")),
            uncertain=bool(d.get("uncertain", False)),
            block_id=d.get("block_id"),
            orig_block=d.get("orig_block"),
            section=sec,
            sheet_block=d.get("sheet_block"),
        )


def _rect_tuple(r):
    return (round(float(r[0]), 2), round(float(r[1]), 2), round(float(r[2]), 2), round(float(r[3]), 2))


def _rects_overlap(a, b):
    x0 = max(a[0], b[0])
    y0 = max(a[1], b[1])
    x1 = min(a[2], b[2])
    y1 = min(a[3], b[3])
    return max(0.0, x1 - x0), max(0.0, y1 - y0)


def _nearest_fragment(live_map, page_idx, rect):
    if live_map is None:
        return None
    frags = [live_map.fragments[i] for i in live_map.by_page.get(page_idx, ())]
    if not frags:
        return None
    best, best_score = None, -1.0
    for f in frags:
        ox, oy = _rects_overlap(f.rect, rect)
        area = ox * oy
        if area > best_score:
            best_score = area
            best = f
    if best_score > 0:
        return best
    cy = (rect[1] + rect[3]) / 2.0
    return min(frags, key=lambda f: abs((f.rect[1] + f.rect[3]) / 2.0 - cy))


def _attach_origin(diag, frag):
    if frag is not None:
        diag.block_id = frag.block_id if frag.block_id >= 0 else None
        diag.orig_block = frag.orig_block
        diag.section = frag.section
        diag.sheet_block = frag.sheet_block
    return diag


def build_page_guides(options, page_map, pdf_doc, cached_guides=None, page_dicts=None):
    """Calcula las guías exactas por página en puntos PDF reutilizando caché en páginas sin cambios."""
    geom = options.geometry
    em = float(geom.fontsize)
    lh = float(geom.line_height or 1.45)
    step = round(max(6.0, em * lh), 2)
    ref = clean_template(options.template).get("reference", {})
    cached = cached_guides or {}
    dicts = page_dicts if page_dicts is not None else {}
    guides = []

    for idx in range(len(pdf_doc)):
        if idx in cached:
            guides.append(cached[idx])
            continue
        page = pdf_doc[idx]
        meta = page_map.pages[idx] if idx < len(page_map.pages) else None
        folio = idx + 1
        pw, ph = float(page.rect.width), float(page.rect.height)
        box = geom.box(folio)
        top, bottom, inner, outer = geom.margins
        is_even_mirror = bool(geom.mirror_margins and folio % 2 == 0)
        left_m = outer if is_even_mirror else inner
        right_m = inner if is_even_mirror else outer

        safe_pad = min(5.0 * MM_TO_PT, max(6.0, min(left_m, right_m, top, bottom) * 0.6))
        safe_rect = (safe_pad, safe_pad, max(safe_pad + 10.0, pw - safe_pad), max(safe_pad + 10.0, ph - safe_pad))

        gutter_w = max(8.0, inner if geom.mirror_margins else inner * 0.65)
        gutter_rect = ((pw - gutter_w, 0.0, pw, ph) if is_even_mirror else (0.0, 0.0, gutter_w, ph))

        img_rects = []
        for info in page.get_image_info():
            bb = info.get("bbox")
            if bb and (bb[2] - bb[0] > 4 and bb[3] - bb[1] > 4):
                img_rects.append(_rect_tuple(bb))

        fn_rect = None
        if meta is not None and meta.footnotes:
            gap = NOTE_GAP * em
            total_h = sum(float(p.height) for p in meta.footnotes) + gap * (len(meta.footnotes) - 1)
            fn_y0 = max(box.y0, box.y1 - total_h - RULE_GAP * em)
            fn_rect = _rect_tuple((box.x0, fn_y0, box.x1, box.y1))

        indent_x = round(float(box.x0) + 1.4 * em, 2)
        if meta is not None and meta.kind == "text":
            raw = dicts.get(idx)
            if raw is None:
                raw = dicts[idx] = page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)
            indents = []
            for blk in raw.get("blocks", ()):
                if blk.get("type") != 0:
                    continue
                lines = blk.get("lines", ())
                if len(lines) >= 2:
                    dx = lines[0]["bbox"][0] - lines[1]["bbox"][0]
                    if 0.4 * em <= dx <= 3.5 * em:
                        indents.append(lines[0]["bbox"][0])
            if indents:
                indent_x = round(sorted(indents)[len(indents) // 2], 2)

        lift = float(ref.get("h1", {}).get("lift", 0) or 0) if (meta and meta.is_chapter_first) else 0.0
        tbox = (box.x0, max(0.0, box.y0 - lift), box.x1, max(box.y0, box.y1 - lift))
        guides.append({
            "page": idx,
            "width": round(pw, 2),
            "height": round(ph, 2),
            "is_blank": bool(meta.is_blank) if meta else False,
            "kind": meta.kind if meta else "text",
            "text_box": _rect_tuple(tbox),
            "safe_area": _rect_tuple(safe_rect),
            "margins": [round(top, 2), round(bottom, 2), round(left_m, 2), round(right_m, 2)],
            "gutter": _rect_tuple(gutter_rect),
            "baseline_step": step,
            "baseline_y0": round(tbox[1] + em, 2),
            "indent_x": indent_x,
            "header": _rect_tuple((box.x0, 0.0, box.x1, max(0.0, box.y0))),
            "footer": _rect_tuple((box.x0, min(ph, box.y1), box.x1, ph)),
            "images": img_rects,
            "footnotes": fn_rect,
        })
    return guides


def analyze_pdf_diagnostics(document, options, page_map, pdf_doc, live_map=None, reuse_pages=None):
    """Analiza el PDF compuesto y devuelve (guides_by_page, diagnostics_list_of_dicts).

    reuse_pages: {page_idx: (guide_dict, [PdfDiagnostic_dict_de_página])} para omitir páginas sin cambios.
    """
    reuse = reuse_pages or {}
    cached_guides = {idx: pair[0] for idx, pair in reuse.items()}
    page_dicts = {}
    guides = build_page_guides(options, page_map, pdf_doc, cached_guides=cached_guides, page_dicts=page_dicts)
    geom = options.geometry
    em = float(geom.fontsize)
    issues = []

    # 1. Fuentes sustituidas o restringidas (hecho exacto del motor)
    first_text_page = next((i for i, m in enumerate(page_map.pages) if m.kind == "text"), 0)
    first_box = geom.box(first_text_page + 1)
    for fam in getattr(document, "missing", ()) or ():
        issues.append(PdfDiagnostic(
            kind="substituted_font", severity="warning", page=first_text_page,
            rect=_rect_tuple((first_box.x0, first_box.y0, first_box.x1, first_box.y0 + 18.0)),
            title=f"Fuente no instalada: «{fam}»",
            explanation=f"La fuente «{fam}» no está instalada en este equipo y el motor la sustituyó por otra.",
            uncertain=False,
        ))
    for fam in sorted(set((getattr(document, "locked", None) or {}).values()), key=str.casefold):
        issues.append(PdfDiagnostic(
            kind="substituted_font", severity="warning", page=first_text_page,
            rect=_rect_tuple((first_box.x0, first_box.y0, first_box.x1, first_box.y0 + 18.0)),
            title=f"Fuente sin permiso de incrustación: «{fam}»",
            explanation=f"La licencia de «{fam}» impide incrustarla en el PDF y se usó una alternativa.",
            uncertain=False,
        ))

    # 2. Notas al pie desplazadas (llamada en página p, inicio en p2 > p o página exclusiva de notas)
    called_page = {}
    started_page = {}
    for idx, meta in enumerate(page_map.pages):
        for band in meta.bands:
            atoms = band.segment.atoms
            for atom in atoms[band.first:band.last + 1]:
                for key in atom.notes:
                    called_page.setdefault(key, idx)
        for part in meta.footnotes:
            if part.first == 0:
                started_page.setdefault(part.key, idx)
        if meta.kind == "notes" and idx < len(pdf_doc):
            box = geom.box(idx + 1)
            diag = PdfDiagnostic(
                kind="displaced_footnote", severity="warning", page=idx,
                rect=_rect_tuple((box.x0, box.y0, box.x1, box.y1)),
                title="Notas desplazadas a página aparte",
                explanation="Las notas al pie no cupieron en su página de origen y continuaron en esta página.",
                uncertain=False,
            )
            issues.append(_attach_origin(diag, _nearest_fragment(live_map, idx, diag.rect)))

    for key, c_page in called_page.items():
        s_page = started_page.get(key)
        if s_page is not None and s_page > c_page and s_page < len(pdf_doc):
            box = geom.box(s_page + 1)
            diag = PdfDiagnostic(
                kind="displaced_footnote", severity="warning", page=s_page,
                rect=_rect_tuple((box.x0, box.y1 - 48.0, box.x1, box.y1)),
                title="Nota al pie desplazada a página posterior",
                explanation=f"Esta nota se llama en la página {c_page + 1}, pero comienza en la página {s_page + 1}.",
                uncertain=False,
            )
            issues.append(_attach_origin(diag, _nearest_fragment(live_map, s_page, diag.rect)))

    # 3. Análisis geométrico por página (reutiliza páginas sin cambios cuando se pasan en reuse_pages)
    for idx in range(len(pdf_doc)):
        if idx in reuse:
            for raw_d in reuse[idx][1]:
                issues.append(PdfDiagnostic.from_dict(raw_d))
            continue
        page = pdf_doc[idx]
        meta = page_map.pages[idx] if idx < len(page_map.pages) else None
        pw, ph = float(page.rect.width), float(page.rect.height)
        box = geom.box(idx + 1)
        g = guides[idx]
        tbox = g["text_box"]

        # Páginas vacías imprevistas (excluye meta.is_blank deliberadas de capítulo recto)
        if meta is not None and meta.is_blank:
            continue
        raw_dict = page_dicts.get(idx)
        if raw_dict is None:
            raw_dict = page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)
        has_text = any(
            s.get("text", "").strip()
            for blk in raw_dict.get("blocks", ()) if blk.get("type") == 0
            for ln in blk.get("lines", ()) for s in ln.get("spans", ())
        )
        imgs = page.get_image_info()
        if not has_text and not imgs and (meta is None or meta.kind != "image"):
            issues.append(PdfDiagnostic(
                kind="unexpected_blank", severity="warning", page=idx,
                rect=_rect_tuple((box.x0, box.y0, box.x1, box.y1)),
                title="Página vacía imprevista",
                explanation="Esta página no contiene texto ni imágenes y no fue insertada como blanco intencional.",
                uncertain=False,
            ))
            continue

        # Imágenes deformadas (relación de aspecto distorsionada > 12 %)
        fg_images = []
        for info in imgs:
            bb = info.get("bbox")
            if not bb:
                continue
            bw, bh = bb[2] - bb[0], bb[3] - bb[1]
            if bw < 6 or bh < 6:
                continue
            is_bg = (bw * bh) >= 0.85 * (pw * ph)
            is_ornament = bh < 1.3 * em or bw < 1.3 * em
            if not is_bg and not is_ornament:
                fg_images.append(_rect_tuple(bb))
            iw, ih = float(info.get("width") or 0), float(info.get("height") or 0)
            if iw > 8 and ih > 8 and not is_ornament:
                nat_ratio = iw / ih
                ren_ratio = bw / bh
                dist = max(nat_ratio / ren_ratio, ren_ratio / nat_ratio)
                if dist > 1.12:
                    diag = PdfDiagnostic(
                        kind="distorted_image", severity="warning", page=idx,
                        rect=_rect_tuple(bb),
                        title=f"Imagen con proporción alterada ({int((dist - 1) * 100)} %)",
                        explanation="La relación de aspecto dibujada difiere de la imagen original y puede verse deformada.",
                        uncertain=False,
                    )
                    issues.append(_attach_origin(diag, _nearest_fragment(live_map, idx, diag.rect)))

        # Líneas de texto reales del cuerpo
        body_lines = []
        overflow_found = False
        for blk in raw_dict.get("blocks", ()):
            if blk.get("type") != 0:
                continue
            for ln in blk.get("lines", ()):
                spans = [s for s in ln.get("spans", ()) if s.get("text", "").strip()]
                if not spans:
                    continue
                bb = _rect_tuple(ln["bbox"])
                max_sz = max(float(s.get("size") or em) for s in spans)
                # Ignorar furigana / glosas diminutas (< 0.65 em) para superposiciones
                mid_y = (bb[1] + bb[3]) / 2.0
                in_body_y = (tbox[1] - 4.0 <= mid_y <= tbox[3] + 4.0)
                if max_sz >= 0.65 * em and in_body_y:
                    body_lines.append((bb, max_sz, "".join(s.get("text", "") for s in spans).strip()))
                # Desbordamiento fuera de página o fuera de la caja de texto
                out_page = bb[0] < 1.5 or bb[2] > pw - 1.5 or bb[1] < 1.5 or bb[3] > ph - 1.5
                out_box = in_body_y and (bb[0] < tbox[0] - 4.0 or bb[2] > tbox[2] + 4.0)
                if (out_page or out_box) and not overflow_found:
                    overflow_found = True
                    diag = PdfDiagnostic(
                        kind="overflow",
                        severity="error" if out_page else "warning",
                        page=idx,
                        rect=bb,
                        title="Texto cortado en el borde" if out_page else "Texto fuera de la caja",
                        explanation=("Una línea supera los límites físicos de la hoja y puede cortarse al imprimir."
                                     if out_page else "Una línea rebasa los márgenes de la caja de texto configurada."),
                        uncertain=False,
                    )
                    issues.append(_attach_origin(diag, _nearest_fragment(live_map, idx, bb)))

        # Superposiciones accidentales línea-línea y línea-imagen de primer plano
        body_lines.sort(key=lambda item: (item[0][1], item[0][0]))
        overlap_reported = False
        for i in range(len(body_lines) - 1):
            a_bb, a_sz, _ = body_lines[i]
            b_bb, b_sz, _ = body_lines[i + 1]
            ox, oy = _rects_overlap(a_bb, b_bb)
            min_h = min(a_bb[3] - a_bb[1], b_bb[3] - b_bb[1])
            if ox > 6.0 and min_h > 2.0 and oy > 0.38 * min_h:
                # Comprobar que no sea la misma línea partida en dos columnas (ej. índice o tabla)
                if abs(a_bb[1] - b_bb[1]) > 1.2 or oy > 0.55 * min_h:
                    diag = PdfDiagnostic(
                        kind="overlap", severity="suspicion", page=idx,
                        rect=_rect_tuple((min(a_bb[0], b_bb[0]), min(a_bb[1], b_bb[1]),
                                          max(a_bb[2], b_bb[2]), max(a_bb[3], b_bb[3]))),
                        title="Posible superposición de líneas",
                        explanation="Dos líneas de texto se solapan verticalmente; revisa el interlineado o el HTML.",
                        uncertain=True,
                    )
                    issues.append(_attach_origin(diag, _nearest_fragment(live_map, idx, diag.rect)))
                    overlap_reported = True
                    break
        if not overlap_reported and fg_images:
            for l_bb, _, _ in body_lines:
                for i_bb in fg_images:
                    ox, oy = _rects_overlap(l_bb, i_bb)
                    if ox > 12.0 and oy > 4.0:
                        diag = PdfDiagnostic(
                            kind="overlap", severity="suspicion", page=idx,
                            rect=l_bb,
                            title="Posible texto sobre una imagen",
                            explanation="El texto se solapa con una imagen de primer plano (si es un fondo decorativo, ignora este aviso).",
                            uncertain=True,
                        )
                        issues.append(_attach_origin(diag, _nearest_fragment(live_map, idx, l_bb)))
                        overlap_reported = True
                        break
                if overlap_reported:
                    break

        # Espacios excesivos entre palabras (sospecha en líneas justificadas)
        words = page.get_text("words")
        if words and meta and meta.kind == "text":
            by_line = {}
            for w in words:
                wx0, wy0, wx1, wy1, wtxt, bno, lno, _wno = w
                mid_y = (wy0 + wy1) / 2.0
                if tbox[1] <= mid_y <= tbox[3] and wtxt.strip():
                    by_line.setdefault((bno, lno), []).append((wx0, wy0, wx1, wy1, wtxt))
            gap_limit = max(2.8 * em, 28.0)
            for ws in by_line.values():
                if len(ws) < 3:
                    continue
                ws.sort(key=lambda item: item[0])
                # Excluir filas de índice / tablas con puntos guía o tabulaciones
                line_text = " ".join(item[4] for item in ws)
                if "…" in line_text or ".." in line_text:
                    continue
                if meta.section and meta.section.kind == "contents":
                    continue
                max_gap = 0.0
                gap_rect = None
                for a, b in zip(ws, ws[1:]):
                    gap = b[0] - a[2]
                    if gap > max_gap:
                        max_gap = gap
                        gap_rect = (a[2], min(a[1], b[1]), b[0], max(a[3], b[3]))
                # Solo si la línea llega cerca del margen derecho (justificada) y no es línea corta
                if max_gap > gap_limit and ws[-1][2] >= tbox[2] - 2.0 * em:
                    diag = PdfDiagnostic(
                        kind="excessive_space", severity="suspicion", page=idx,
                        rect=_rect_tuple(gap_rect),
                        title="Espacio excesivo entre palabras",
                        explanation=f"Se detectó un hueco de {max_gap:.0f} pt entre palabras; activar guionado puede mejorarlo.",
                        uncertain=True,
                    )
                    issues.append(_attach_origin(diag, _nearest_fragment(live_map, idx, diag.rect)))
                    break

    # 4. Viudas, huérfanas y títulos aislados desde LivePageMap
    if live_map is not None:
        by_blk = {}
        for frag in live_map.fragments:
            if frag.block_id >= 0 and frag.kind == "p":
                by_blk.setdefault(frag.block_id, []).append(frag)
        for group in by_blk.values():
            if len(group) < 2:
                continue
            group.sort(key=lambda f: (f.page, f.rect[1]))
            total_lines = sum(len(f.lines) for f in group)
            if total_lines < 3:
                continue
            if len(group[0].lines) == 1:
                f = group[0]
                issues.append(PdfDiagnostic(
                    kind="orphan", severity="warning", page=f.page, rect=f.rect,
                    title="Posible línea huérfana",
                    explanation="Solo queda la primera línea de un párrafo al final de esta página.",
                    uncertain=True, block_id=f.block_id, orig_block=f.orig_block,
                    section=f.section, sheet_block=f.sheet_block,
                ))
            if len(group[-1].lines) == 1:
                f = group[-1]
                issues.append(PdfDiagnostic(
                    kind="widow", severity="warning", page=f.page, rect=f.rect,
                    title="Posible línea viuda",
                    explanation="Solo pasa la última línea de un párrafo al principio de esta página.",
                    uncertain=True, block_id=f.block_id, orig_block=f.orig_block,
                    section=f.section, sheet_block=f.sheet_block,
                ))

        # Títulos aislados al final de una página (sin párrafo debajo en la misma página)
        for p_idx, frag_indices in live_map.by_page.items():
            frags = [live_map.fragments[i] for i in frag_indices if live_map.fragments[i].kind != "note"]
            if len(frags) < 2:
                continue
            frags.sort(key=lambda f: f.rect[1])
            last = frags[-1]
            if last.kind == "heading":
                issues.append(PdfDiagnostic(
                    kind="isolated_heading", severity="warning", page=p_idx, rect=last.rect,
                    title="Título aislado al final de página",
                    explanation="Este título queda al pie de la página sin ninguna línea del párrafo siguiente.",
                    uncertain=False, block_id=last.block_id, orig_block=last.orig_block,
                    section=last.section, sheet_block=last.sheet_block,
                ))

    issues.sort(key=lambda d: (d.page, d.rect[1], d.rect[0]))
    return guides, [d.to_dict() for d in issues]
