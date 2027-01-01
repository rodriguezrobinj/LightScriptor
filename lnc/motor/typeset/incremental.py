"""Repaginación incremental con garantía de fidelidad y verificador frente a composición completa (Fase 5).

Separa dominios de invalidación (geometría, estilos/fuentes, metadatos, contenido por sección, índice y dibujo),
reutiliza segmentos maquetados (FzDisplayList) y páginas compuestas únicamente cuando las entradas y el estado de
salida relevante coinciden de forma demostrable, y recurre automáticamente a recomposición completa cuando no es
seguro reutilizar. Sin dependencias de Qt."""

import contextlib
from dataclasses import dataclass, field
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import time

import pymupdf

from lnc.motor import fidelity
from lnc.motor.convert.fonts import embedded_fonts_summary
from lnc.motor.convert.storage import partial_path
from lnc.motor.design.template import clean_template
from . import chrome
from .composer import compose, resolve
from .diagnostics import analyze_pdf_diagnostics
from .layout import lay_out
from .live_map import LivePageMap, build_live_page_map
from .paginate import Assembler, PageMap, PageMeta, Paginator, build_pdf
from .reference import chapter_mark, draw_bands
from .spec import TypesetOptions


def _hash_obj(obj):
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def _geometry_key(options):
    g = options.geometry
    h = options.header
    return _hash_obj({
        "w": round(g.width, 3), "h": round(g.height, 3),
        "margins": [round(m, 3) for m in g.margins],
        "mirror": g.mirror_margins, "bleed": round(g.bleed_pt, 3),
        "em": round(g.fontsize, 3), "lh": g.line_height,
        "start": options.chapter_start, "notes": options.footnote_mode,
        "keep_sub": options.keep_subtitles_lines,
        "whole_words": options.whole_words, "hyphenate": options.hyphenate,
        "hdr": [h.enabled, h.even_template, h.odd_template, h.suppress_on_chapter_start,
                h.suppress_on_images, h.rule, h.folio_position, h.footer_template],
    })


def _style_key(options, book):
    return _hash_obj({
        "font": options.font, "hfont": options.heading_font,
        "style": options.style, "box": options.box_style,
        "sep_color": options.separator_color,
        "template": clean_template(options.template),
        "named_styles": options.named_styles if options.named_styles is not None else (book.named_styles or []),
        "css": sorted((book.css_overrides or {}).items()),
        "lang": options.book.get("lang") or book.language,
        "typography": bool(options.book.get("typography")),
        "separator": options.book.get("separator"),
        "title_style": options.book.get("title_style"),
        "indent_all": bool(options.book.get("indent_all")),
        "note_style": options.book.get("note_style"),
        "toc_style": options.book.get("toc_style"),
    })


def _metadata_key(document):
    return _hash_obj(document.details)


def _section_hash(section, notes):
    h = hashlib.sha256()
    h.update(f"{section.file}|{section.kind}|{section.title}|{int(section.starts)}".encode("utf-8"))
    if section.flow:
        h.update(section.flow.html.encode("utf-8"))
        h.update(section.flow.css.encode("utf-8"))
    for pic in section.pictures:
        h.update(f"|pic:{pic.before}:{pic.block_index}:{pic.anchors}:{pic.opening}|".encode("utf-8"))
        h.update(hashlib.blake2b(pic.data, digest_size=16).digest())
    for (f, nid), nflow in sorted(notes.items()):
        if f == section.file:
            h.update(f"|note:{nid}|".encode("utf-8"))
            h.update(nflow.html.encode("utf-8"))
    return h.hexdigest()[:24]


@dataclass
class SectionCacheEntry:
    """Estado cacheado de una sección: segmentos maquetados + estado de entrada/salida de paginación."""
    section_hash: str
    segments: list
    entry_state: tuple  # (start_page, start_parity, waiting_keys, chapter_count_before)
    exit_state: tuple   # (end_page, end_parity, waiting_keys, chapter_count_after)
    page_count: int
    rel_places: dict    # (file, anchor) -> (rel_page_offset, y)
    has_footnotes: bool
    has_toc: bool


@dataclass
class IncrementalReport:
    """Resumen auditable de cada composición incremental o completa."""
    incremental_used: bool
    pages_recomputed: int
    pages_reused: int
    pages_total: int
    sections_relayed: int
    sections_reused: int
    invalidation_reason: str
    safe_resume_page: int = 0
    provisional: bool = False
    compose_ms: float = 0.0
    build_ms: float = 0.0
    save_ms: float = 0.0
    guides: list = field(default_factory=list)
    diagnostics: list = field(default_factory=list)


class IncrementalEngine:
    """Motor incremental sobre lnc.motor.typeset con estado persistente por trabajador."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.geometry_key = ""
        self.style_key = ""
        self.metadata_key = ""
        self.toc_key = ""
        self.section_order = ()
        self.sections = {}          # file -> SectionCacheEntry
        self.note_segments = {}     # (file, id, html_hash) -> Segment
        self.prev_pdf_bytes = b""
        self.prev_page_count = 0
        self.prev_page_hashes = {}  # page_index -> render_key
        self.prev_fragments_by_page = {}  # page_index -> [BlockFragment]
        self.prev_generated_by_page = {}  # page_index -> [BlockFragment]
        self.prev_guides_by_page = {}     # page_index -> guide dict
        self.prev_diags_by_page = {}      # page_index -> [diag dict] de análisis por página
        self.prev_archive_sig = ""

    def _archive_sig(self, document):
        return _hash_obj({
            "missing": document.missing,
            "locked": sorted(document.locked.items()),
            "absent": sorted(document.absent.items()),
        })

    def _invalidation_reason(self, geom_key, style_key, meta_key, options, document):
        if not self.geometry_key:
            return "primera composición"
        if geom_key != self.geometry_key:
            return "cambio de papel, márgenes o geometría"
        if style_key != self.style_key:
            return "cambio de estilos, fuentes o plantilla"
        ref = clean_template(options.template).get("reference", {})
        if meta_key != self.metadata_key and (options.header.enabled or bool(ref)):
            return "cambio de metadatos usados en encabezados o plantilla"
        if self._archive_sig(document) != self.prev_archive_sig:
            return "cambio de recursos o fuentes disponibles"
        return ""

    def compose_incremental(self, snapshot, out_path, *, progress=None):
        """Compone snapshot reutilizando segmentos y páginas cuando es demostrablemente seguro.

        Devuelve (pages_info, warnings, live_map_dict, report).
        """
        t0 = time.perf_counter()
        live_opts = {**snapshot.options, "stamp": True}
        options = TypesetOptions.from_options(snapshot.size, removed=snapshot.removed, **live_opts)
        step = (lambda share: progress(int(share), 100)) if progress else (lambda share: None)

        t_comp0 = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="lnepub-pdfinc-", ignore_cleanup_errors=True) as folder:
            document = compose(snapshot.book, snapshot.chapters, options, folder, lambda share: step(35 * share))
        compose_ms = (time.perf_counter() - t_comp0) * 1000.0

        geom_key = _geometry_key(options)
        style_key = _style_key(options, snapshot.book)
        meta_key = _metadata_key(document)
        toc_key = _hash_obj(document.toc)
        global_reason = self._invalidation_reason(geom_key, style_key, meta_key, options, document)

        if global_reason:
            self.sections.clear()
            self.note_segments.clear()
            self.prev_pdf_bytes = b""
            self.prev_page_hashes.clear()
            self.prev_fragments_by_page.clear()
            self.prev_generated_by_page.clear()
            self.prev_guides_by_page.clear()
            self.prev_diags_by_page.clear()

        t_build0 = time.perf_counter()
        paginator = Paginator(document, options)
        ref = clean_template(options.template).get("reference", {})
        ref_uses_total = any("{pages}" in str(row.get("text", "")) for row in ref.values() if isinstance(row, dict))

        sections_relayed = 0
        sections_reused = 0
        new_section_cache = {}
        sec_hashes = {}
        sec_page_ranges = {}

        # Primera pasada: reutilizar segmentos maquetados (lay_out) en secciones sin cambios
        for n, sec in enumerate(document.sections):
            step(35 + 25 * (n / max(1, len(document.sections))))
            shash = _section_hash(sec, document.notes)
            sec_hashes[sec.file] = shash
            cached = self.sections.get(sec.file)
            start_page = len(paginator.pages)
            waiting_before = tuple(k for k, _, _ in paginator.waiting)
            entry_state = (start_page, start_page % 2, waiting_before)

            if not global_reason and cached is not None and cached.section_hash == shash:
                segments = cached.segments
                sections_reused += 1
            else:
                flow = sec.flow
                segments = lay_out(
                    flow.html, flow.css, document.archive, paginator.width, paginator.em, paginator.height,
                    flow.kinds, flow.readings, flow.block_ids,
                )
                sections_relayed += 1

            # Paginar usando los segmentos (reutilizados o recién compuestos) con el Paginator real
            self._paginate_section_with_segments(paginator, sec, segments)
            end_page = len(paginator.pages)
            waiting_after = tuple(k for k, _, _ in paginator.waiting)
            exit_state = (end_page, end_page % 2, waiting_after)
            sec_page_ranges[sec.file] = (start_page, end_page)

            rel_places = {
                (f, a): (p - start_page, y)
                for (f, a), (p, y) in paginator.places.items()
                if f == sec.file and p >= start_page + 1
            }
            new_section_cache[sec.file] = SectionCacheEntry(
                section_hash=shash,
                segments=segments,
                entry_state=entry_state,
                exit_state=exit_state,
                page_count=end_page - start_page,
                rel_places=rel_places,
                has_footnotes=any(bool(p.footnotes) for p in paginator.pages[start_page:end_page]),
                has_toc=(sec.kind == "contents"),
            )

        page_map = PageMap(paginator.pages, paginator.places)
        new_total = len(page_map.pages)
        digit_width_changed = bool(self.prev_page_count) and len(str(self.prev_page_count)) != len(str(new_total))

        # Determinar qué páginas pueden reutilizarse con total garantía de equivalencia frente a composición completa
        reusable_pages = set()
        invalidation_reason = global_reason
        toc_places_changed = (toc_key != self.toc_key)
        if not invalidation_reason and digit_width_changed:
            invalidation_reason = f"cambio de ancho de numeración ({self.prev_page_count} → {new_total} págs.)"
        elif not invalidation_reason and ref_uses_total and new_total != self.prev_page_count:
            invalidation_reason = "el modelo usa {pages} y cambió el total de páginas"

        # Construir clave exacta por página (entradas + estado de salida + folio + paridad + encabezados + notas)
        new_page_hashes = {}
        chapter_count = 0
        for idx, meta in enumerate(page_map.pages):
            if meta.is_chapter_first and meta.kind != "image":
                chapter_count += 1
            sec_file = meta.section.file if meta.section else ""
            sec_kind = meta.section.kind if meta.section else ""
            # Calcular firma exacta de los bloques/bandas/notas colocados en esta página
            band_sig = [(b.first, b.last, round(b.y0, 2), round(b.y1, 2), round(b.top, 2)) for b in meta.bands]
            note_sig = [(p.key, p.first, p.last) for p in meta.footnotes]
            # El índice (contents) depende de las páginas finales de todos los destinos TOC y de len(str(new_total))
            toc_sig = ""
            if sec_kind == "contents":
                toc_sig = _hash_obj([(t, page_map.find((t[2], t[3]))) for t in document.toc] + [len(str(new_total))])
            p_hash = _hash_obj({
                "sec": sec_file, "shash": sec_hashes.get(sec_file, ""),
                "kind": meta.kind, "folio": idx + 1, "parity": (idx + 1) % 2,
                "ch": meta.chapter_title, "ch_first": meta.is_chapter_first, "ch_num": chapter_count,
                "bands": band_sig, "notes": note_sig, "toc": toc_sig,
                "digits": len(str(new_total)),
                "total": new_total if ref_uses_total else 0,
            })
            new_page_hashes[idx] = p_hash
            # Reutilizable solo si existe PDF previo, no hay invalidación global, la clave exacta coincide y no tiene
            # enlaces internos hacia otra sección (cuyo destino podría haber cambiado de página)
            has_cross_link = any(
                (tgt := resolve(sec_file, href)) is not None and tgt[0] != sec_file
                for b in meta.bands for href, _ in b.segment.links
            )
            if (not invalidation_reason and self.prev_pdf_bytes and idx < self.prev_page_count
                    and self.prev_page_hashes.get(idx) == p_hash and sec_kind != "contents"
                    and not has_cross_link):
                reusable_pages.add(idx)

        # Punto seguro anterior al cambio: las páginas contiguas al borde de cambio con notas/viudas se recalculan
        first_dirty = next((i for i in range(new_total) if i not in reusable_pages), new_total)
        safe_resume = max(0, first_dirty - 1) if first_dirty < new_total else new_total
        if first_dirty > 0 and first_dirty < new_total:
            prev_meta = page_map.pages[first_dirty - 1]
            # Si la página anterior comparte sección con el cambio y tiene notas o riesgo de arrastre, recalcularla también
            dirty_meta = page_map.pages[first_dirty]
            if prev_meta.section and dirty_meta.section and prev_meta.section.file == dirty_meta.section.file:
                if prev_meta.footnotes or dirty_meta.footnotes:
                    reusable_pages.discard(first_dirty - 1)

        # Segunda pasada: ensamblado incremental real (reutiliza páginas idénticas del PDF previo y solo pinta las
        # páginas sucias) con respaldo automático a Assembler completo si no hay páginas reutilizables o hay sangrado.
        pdf = self._assemble_incremental(document, options, page_map, reusable_pages, lambda share: step(60 + 30 * share))
        build_ms = (time.perf_counter() - t_build0) * 1000.0

        pages_reused = len(reusable_pages)
        pages_recomputed = new_total - pages_reused
        if not invalidation_reason:
            if pages_recomputed == 0:
                invalidation_reason = "sin cambios (reutilización total)"
            elif sections_reused > 0:
                invalidation_reason = (f"edición local ({pages_recomputed} de {new_total} págs. recalculadas; "
                                       f"{sections_reused} secciones reutilizadas)")
            elif toc_places_changed:
                invalidation_reason = "cambio en estructura o índice"
            else:
                invalidation_reason = "contenido modificado en todas las secciones"

        # Guardar PDF atómicamente y construir metadatos + mapa bidireccional
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        partial = partial_path(out)
        t_save0 = time.perf_counter()
        pages_info = []
        try:
            for idx, page in enumerate(pdf):
                meta = page_map.pages[idx] if idx < len(page_map.pages) else None
                pages_info.append({
                    "index": idx,
                    "width_pt": float(page.rect.width),
                    "height_pt": float(page.rect.height),
                    "rotation": int(page.rotation or 0),
                    "kind": meta.kind if meta else "text",
                    "chapter_title": meta.chapter_title if meta else "",
                    "is_chapter_first": bool(meta.is_chapter_first) if meta else False,
                    "section_file": meta.section.file if meta and meta.section else "",
                })
            step(90)
            # Reutilizar fragmentos LivePageMap y guías/diagnósticos de páginas idénticas (0 llamadas rawdict/dict)
            live_map = self._build_or_reuse_live_map(
                document, options, page_map, pdf, snapshot.origins, reusable_pages,
            )
            step(94)
            diag_reuse = {
                idx: (self.prev_guides_by_page[idx], self.prev_diags_by_page.get(idx, []))
                for idx in reusable_pages if idx in self.prev_guides_by_page
            }
            guides, diagnostics = analyze_pdf_diagnostics(document, options, page_map, pdf, live_map, reuse_pages=diag_reuse)
            step(98)
            # Guardado rápido sin garbage=3 para vista previa temporal (la exportación definitiva usa garbage=3, deflate=True)
            pdf.save(partial, garbage=0, deflate=False)
            pdf.close()
            os.replace(partial, out)
        except Exception:
            with contextlib.suppress(Exception):
                pdf.close()
            if os.path.exists(partial):
                with contextlib.suppress(OSError):
                    os.remove(partial)
            raise
        save_ms = (time.perf_counter() - t_save0) * 1000.0
        step(100)

        # Actualizar estado cacheado para la siguiente edición
        self.geometry_key = geom_key
        self.style_key = style_key
        self.metadata_key = meta_key
        self.toc_key = toc_key
        self.section_order = tuple(s.file for s in document.sections)
        self.sections = new_section_cache
        self.prev_pdf_bytes = out.read_bytes()
        self.prev_page_count = new_total
        self.prev_page_hashes = new_page_hashes
        self.prev_archive_sig = self._archive_sig(document)
        self.prev_fragments_by_page = {}
        for frag in live_map.fragments:
            self.prev_fragments_by_page.setdefault(frag.page, []).append(frag)
        self.prev_generated_by_page = {}
        for gen in live_map.generated:
            self.prev_generated_by_page.setdefault(gen.page, []).append(gen)
        self.prev_guides_by_page = {g["page"]: g for g in guides}
        per_page_kinds = {"overflow", "overlap", "excessive_space", "distorted_image", "unexpected_blank"}
        self.prev_diags_by_page = {}
        for d in diagnostics:
            if d.get("kind") in per_page_kinds:
                self.prev_diags_by_page.setdefault(d["page"], []).append(d)

        warnings = [f"No se encontró la fuente «{family}» en el equipo: el PDF lleva otra en su lugar."
                    for family in document.missing]
        warnings += [f"La fuente «{family}» no permite ir dentro de un PDF: lleva otra en su lugar."
                     for family in sorted(set(document.locked.values()), key=str.casefold)]
        warnings += [f"Falta la hoja de estilos «{sheet}», que pide «{file}»: el PDF sale sin ella."
                     for sheet, file in document.absent.items()]
        note, _ = embedded_fonts_summary(document.fonts)
        if note:
            warnings.append(note.replace("EPUB", "PDF"))

        report = IncrementalReport(
            incremental_used=not bool(global_reason) and (sections_reused > 0 or pages_reused > 0),
            pages_recomputed=pages_recomputed,
            pages_reused=pages_reused,
            pages_total=new_total,
            sections_relayed=sections_relayed,
            sections_reused=sections_reused,
            invalidation_reason=invalidation_reason,
            safe_resume_page=safe_resume,
            provisional=False,
            compose_ms=round(compose_ms, 2),
            build_ms=round(build_ms, 2),
            save_ms=round(save_ms, 2),
            guides=guides,
            diagnostics=diagnostics,
        )
        return pages_info, warnings, live_map.to_dict(), report

    @staticmethod
    def _paginate_section_with_segments(paginator, section, segments):
        """Replica exactamente Paginator.section() usando segmentos ya maquetados (evita volver a ejecutar Story)."""
        opens = section.kind == "chapter" and section.starts
        if opens and paginator.options.chapter_start == "recto" and len(paginator.pages) % 2:
            paginator.pages.append(PageMeta("blank"))
        paginator.places[section.file, ""] = len(paginator.pages) + 1, 0
        sink, fresh = True, opens
        end = len(segments), 0
        paginator.pictures = [(item.position(segments), item) for item in section.pictures]
        for n, segment in enumerate(segments):
            if segment.atoms:
                # Limpiar notas previas en átomos reutilizados para no duplicarlas entre ediciones
                for atom in segment.atoms:
                    atom.notes.clear()
                paginator.call_notes(section.file, segment)
                paginator.show(section, (n, segment.atoms[0].y0), fresh)
                paginator.flow(section, segment, n, sink, fresh)
                sink = fresh = False
        paginator.flush(section)
        paginator.show(section, end, fresh)

    def _assemble_incremental(self, document, options, page_map, reusable_pages, progress):
        """Pinta únicamente las páginas modificadas y combina en orden las páginas idénticas del PDF anterior."""
        assembler = Assembler(document, options, page_map)
        pages = page_map.pages
        total = len(pages)
        if (not reusable_pages or not self.prev_pdf_bytes or options.geometry.bleed_pt
                or len(reusable_pages) == 0 or not total):
            return assembler.run(progress)

        dirty = [n for n in range(total) if n not in reusable_pages]
        # Si ninguna página cambió, devolver copia directa del PDF anterior con metadatos y marcadores al día
        if not dirty:
            pdf = pymupdf.open("pdf", self.prev_pdf_bytes)
            assembler.outline(pdf)
            words = document.details
            pdf.set_metadata({"title": words["title"], "author": words["author"], "subject": words["series"],
                              "keywords": words["subjects"], "creator": "LightScriptor", "producer": "LightScriptor"})
            return pdf

        sheet = pymupdf.Rect(0, 0, options.geometry.width, options.geometry.height)
        dirty_drawn = [n for n in dirty if pages[n].kind != "image"]
        if dirty_drawn:
            stream = io.BytesIO()
            writer = pymupdf.DocumentWriter(stream)
            for pos, n in enumerate(dirty_drawn):
                progress(0.6 * pos / max(1, len(dirty_drawn)))
                device = writer.begin_page(sheet)
                assembler.paint(device, pages[n], n + 1)
                writer.end_page()
            writer.close()
            dirty_pdf = pymupdf.open("pdf", stream.getvalue())
        else:
            dirty_pdf = pymupdf.open()

        dirty_slot = {}
        # Insertar ilustraciones sucias en su posición relativa dentro de dirty_pdf
        drawn_idx = 0
        for n in dirty:
            if pages[n].kind == "image":
                chrome.picture_page(dirty_pdf, len(dirty_slot), pages[n].picture, sheet.width,
                                    chrome.picture_height(pages[n].picture, sheet, options.geometry.mirror_margins), 0)
                dirty_slot[n] = len(dirty_slot)
            else:
                dirty_slot[n] = len(dirty_slot)
                drawn_idx += 1

        if assembler.reference:
            cache = {}
            count, number, label = 0, None, ""
            for n in range(total):
                if pages[n].is_chapter_first and pages[n].kind != "image":
                    count += 1
                    number, label = chapter_mark(pages[n].chapter_title, count)
                if n in dirty_slot and pages[n].kind != "image" and not pages[n].is_blank:
                    words = dict(document.details, chapter_number=number, chapter_label=label,
                                 chapter=pages[n].chapter_title, page=n + 1, pages=total)
                    draw_bands(dirty_pdf[dirty_slot[n]], assembler.reference, options.geometry.box(n + 1),
                               words, cache, pages[n].is_chapter_first)

        if len(dirty_pdf):
            chrome.restore_small_caps(dirty_pdf)
            chrome.trim_fonts(dirty_pdf)

        # Combinar tramos contiguos de prev_pdf (reutilizados) y dirty_pdf (recién compuestos) en orden exacto
        out_pdf = pymupdf.open()
        with pymupdf.open("pdf", self.prev_pdf_bytes) as prev_doc:
            i = 0
            while i < total:
                if i in reusable_pages:
                    j = i
                    while j + 1 < total and (j + 1) in reusable_pages:
                        j += 1
                    out_pdf.insert_pdf(prev_doc, from_page=i, to_page=j, links=True)
                    i = j + 1
                else:
                    slot = dirty_slot[i]
                    out_pdf.insert_pdf(dirty_pdf, from_page=slot, to_page=slot, links=False)
                    i += 1
        dirty_pdf.close()

        assembler.link(out_pdf)
        progress(0.95)
        assembler.outline(out_pdf)
        words = document.details
        out_pdf.set_metadata({"title": words["title"], "author": words["author"], "subject": words["series"],
                              "keywords": words["subjects"], "creator": "LightScriptor", "producer": "LightScriptor"})
        return out_pdf

    def _build_or_reuse_live_map(self, document, options, page_map, pdf_doc, snapshot_origins, reusable_pages):
        """Reutiliza fragmentos LivePageMap de páginas idénticas y extrae solo las modificadas."""
        reuse = {
            idx: (self.prev_fragments_by_page.get(idx, []), self.prev_generated_by_page.get(idx, []))
            for idx in reusable_pages
            if idx in self.prev_fragments_by_page or idx in self.prev_generated_by_page
        }
        return build_live_page_map(document, options, page_map, pdf_doc, snapshot_origins, reuse_pages=reuse)


def compose_provisional_chapter(snapshot, section_span, out_path, *, progress=lambda share: None):
    """Muestra rápida provisional del capítulo activo para libros extensos (Fase 5.5).

    No inventa numeración definitiva; siempre se marca provisional=True y se reemplaza por el libro verificado.
    """
    from dataclasses import replace
    start, end = section_span
    blocks = snapshot.book.blocks[start:end]
    if not blocks:
        return None
    sub_book = replace(
        snapshot.book,
        cover=b"",
        blocks=blocks,
        candidates=[0] if blocks[0].kind == "heading" else [],
    )
    sub_chapters = [(0, next((t for k, t in snapshot.chapters if k == start), ""))] if blocks[0].kind == "heading" else []
    sub_opts = {**snapshot.options, "contents": False, "credits": False, "synopsis": False, "logo": "", "stamp": True}
    options = TypesetOptions.from_options(snapshot.size, **sub_opts)
    with tempfile.TemporaryDirectory(prefix="lnepub-pdfprov-", ignore_cleanup_errors=True) as folder:
        document = compose(sub_book, sub_chapters, options, folder, lambda share: progress(0.4 * share))
    pdf, page_map = build_pdf(document, options, lambda share: progress(0.4 + 0.6 * share))
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    partial = partial_path(out)
    pages_info = []
    try:
        for idx, page in enumerate(pdf):
            meta = page_map.pages[idx] if idx < len(page_map.pages) else None
            pages_info.append({
                "index": idx,
                "width_pt": float(page.rect.width),
                "height_pt": float(page.rect.height),
                "rotation": int(page.rotation or 0),
                "kind": meta.kind if meta else "text",
                "chapter_title": meta.chapter_title if meta else "",
                "is_chapter_first": bool(meta.is_chapter_first) if meta else False,
                "section_file": meta.section.file if meta and meta.section else "",
            })
        # El capítulo provisional se descarta al terminar el libro. Evitar comprimirlo en cada edición.
        pdf.save(partial, garbage=0, deflate=False)
        pdf.close()
        os.replace(partial, out)
    except Exception:
        with contextlib.suppress(Exception):
            pdf.close()
        with contextlib.suppress(OSError):
            os.remove(partial)
        raise
    return pages_info


@dataclass
class VerificationReport:
    """Resultado de contrastar composición incremental frente a composición completa independiente."""
    ok: bool
    diffs: list = field(default_factory=list)
    pages_checked: int = 0
    min_visual_similarity: float = 100.0


def verify_incremental_vs_full(inc_pdf_path, full_pdf_path, *, pos_tol_pt=0.6, visual_tol=99.5, check_visual=True):
    """Compara sistemáticamente un PDF incremental contra uno compuesto de cero (ignora metadatos volátiles).

    Contrasta: número de páginas, dimensiones, texto, posiciones de líneas (tolerancia pos_tol_pt), imágenes,
    enlaces, marcadores/índice y similitud visual por tinta (tolerancia visual_tol %).
    """
    diffs = []
    min_sim = 100.0
    with pymupdf.open(inc_pdf_path) as inc_doc, pymupdf.open(full_pdf_path) as full_doc:
        if len(inc_doc) != len(full_doc):
            diffs.append(f"Distinto número de páginas: incremental={len(inc_doc)}, completo={len(full_doc)}")
            return VerificationReport(False, diffs, min(len(inc_doc), len(full_doc)), 0.0)

        # Contraste de índice / marcadores (TOC)
        if inc_doc.get_toc() != full_doc.get_toc():
            diffs.append(f"Diferencia en marcadores TOC: inc={inc_doc.get_toc()[:5]} vs full={full_doc.get_toc()[:5]}")

        for idx in range(len(inc_doc)):
            pa, pb = inc_doc[idx], full_doc[idx]
            if abs(pa.rect.width - pb.rect.width) > pos_tol_pt or abs(pa.rect.height - pb.rect.height) > pos_tol_pt:
                diffs.append(f"Pág. {idx + 1}: tamaño distinto {pa.rect} vs {pb.rect}")
            if pa.get_text("text") != pb.get_text("text"):
                diffs.append(f"Pág. {idx + 1}: texto distinto")
            # Posiciones de líneas
            la = [ln["bbox"] for b in pa.get_text("dict")["blocks"] if b["type"] == 0 for ln in b.get("lines", ())]
            lb = [ln["bbox"] for b in pb.get_text("dict")["blocks"] if b["type"] == 0 for ln in b.get("lines", ())]
            if len(la) != len(lb):
                diffs.append(f"Pág. {idx + 1}: distinto número de líneas ({len(la)} vs {len(lb)})")
            else:
                for n, (ba, bb) in enumerate(zip(la, lb)):
                    if any(abs(x - y) > pos_tol_pt for x, y in zip(ba, bb)):
                        diffs.append(f"Pág. {idx + 1}, línea {n + 1}: posición desplazada {ba} vs {bb}")
                        break
            # Imágenes
            ia = [tuple(round(v, 1) for v in info["bbox"]) for info in pa.get_image_info()]
            ib = [tuple(round(v, 1) for v in info["bbox"]) for info in pb.get_image_info()]
            if ia != ib:
                diffs.append(f"Pág. {idx + 1}: imágenes distintas {ia} vs {ib}")
            # Enlaces
            links_a = [(l.get("kind"), l.get("page"), l.get("uri")) for l in pa.get_links()]
            links_b = [(l.get("kind"), l.get("page"), l.get("uri")) for l in pb.get_links()]
            if links_a != links_b:
                diffs.append(f"Pág. {idx + 1}: enlaces distintos ({len(links_a)} vs {len(links_b)})")
            # Similitud visual
            if check_visual:
                sim = fidelity.similarity(fidelity.raster(pa, 320), fidelity.raster(pb, 320))
                min_sim = min(min_sim, sim)
                if sim < visual_tol:
                    diffs.append(f"Pág. {idx + 1}: similitud visual {sim:.2f} % < {visual_tol} %")

        return VerificationReport(not diffs, diffs, len(inc_doc), round(min_sim, 2))
