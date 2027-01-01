"""Servicio de composición y renderizado PDF en vivo en proceso separado (sin Qt).

Usa exclusivamente el motor real de composición (lnc.motor.typeset) y PyMuPDF en un proceso de trabajo dedicado, con
directorios privados por sesión y revisión, cierre limpio de descriptores en Windows, control estricto de revisiones
y compatibilidad con multiprocessing y PyInstaller."""

import contextlib
from dataclasses import dataclass, field, replace
import hashlib
import logging
import multiprocessing
import os
from pathlib import Path
import pickle
import queue
import shutil
import tempfile
import time
import traceback
import uuid

import pymupdf

from lnc.motor.convert.fonts import embedded_fonts_summary
from lnc.motor.convert.storage import partial_path
from lnc.motor.typeset.compare import align_pdf_documents, render_comparison_image
from lnc.motor.typeset.composer import compose
from lnc.motor.typeset.diagnostics import analyze_pdf_diagnostics
from lnc.motor.typeset.incremental import IncrementalEngine, compose_provisional_chapter
from lnc.motor.typeset.live_map import build_live_page_map
from lnc.motor.typeset.paginate import build_pdf
from lnc.motor.typeset.spec import TypesetOptions
from lnc.sesion.pdf_bands import draw_dark_band
from lnc.sesion.work import _kill_tree
from lnc.util import registro

LOG = logging.getLogger("trabajo")
MAX_PAGE_PIXELS = 16_000_000  # tope seguro de píxeles por página rasterizada (~48 MB RGB)
ASSET_CACHE_MIN_BYTES = 4096  # imágenes mayores a 4 KB se envían una sola vez por trabajador


@dataclass(frozen=True)
class _AssetRef:
    """Referencia ligera a un recurso binario inmutable ya almacenado en la caché del trabajador."""
    digest: str


def _asset_digest(data):
    return hashlib.blake2b(data, digest_size=16).hexdigest()


def _dehydrate_snapshot(snapshot, assets_dir, written_assets):
    """Guarda blobs de imágenes grandes una sola vez en assets_dir y los sustituye por _AssetRef."""
    assets_dir.mkdir(parents=True, exist_ok=True)

    def pack(data):
        if isinstance(data, (bytes, bytearray)) and len(data) >= ASSET_CACHE_MIN_BYTES:
            key = _asset_digest(data)
            if key not in written_assets:
                dest = assets_dir / f"{key}.bin"
                if not dest.exists():
                    part = assets_dir / f"{key}.{os.getpid()}.tmp"
                    part.write_bytes(data)
                    os.replace(part, dest)
                written_assets.add(key)
            return _AssetRef(key)
        return data

    book = snapshot.book
    new_cover = pack(book.cover)
    new_blocks = []
    changed = new_cover is not book.cover
    for blk in book.blocks:
        img = pack(blk.image)
        if img is not blk.image:
            changed = True
            new_blocks.append(replace(blk, image=img))
        else:
            new_blocks.append(blk)
    if not changed:
        return snapshot
    return replace(snapshot, book=replace(book, cover=new_cover, blocks=new_blocks))


def _rehydrate_snapshot(snapshot, asset_cache, assets_dir):
    """Restaura cada _AssetRef desde caché en memoria o desde assets_dir en disco."""
    def unpack(data):
        if isinstance(data, _AssetRef):
            blob = asset_cache.get(data.digest)
            if blob is None:
                blob = (assets_dir / f"{data.digest}.bin").read_bytes()
                asset_cache[data.digest] = blob
                while sum(len(v) for v in asset_cache.values()) > 128 * 1024 * 1024 and len(asset_cache) > 1:
                    asset_cache.pop(next(iter(asset_cache)))
            return blob
        return data

    book = snapshot.book
    cover = unpack(book.cover)
    blocks = []
    changed = cover is not book.cover
    for blk in book.blocks:
        img = unpack(blk.image)
        if img is not blk.image:
            changed = True
            blocks.append(replace(blk, image=img))
        else:
            blocks.append(blk)
    if not changed:
        return snapshot
    return replace(snapshot, book=replace(book, cover=cover, blocks=blocks))


@dataclass
class PdfComposeMetrics:
    """Tiempos por etapa y memoria pico de una composición PDF."""
    debounce_ms: float = 0.0
    capture_ms: float = 0.0
    serialize_ms: float = 0.0
    queue_ms: float = 0.0
    compose_ms: float = 0.0
    build_ms: float = 0.0
    save_ms: float = 0.0
    total_ms: float = 0.0
    worker_peak_mb: float = 0.0
    pages_recomputed: int = 0
    pages_total: int = 0
    provisional: bool = False
    invalidation_reason: str = ""


@dataclass
class PdfPageInfo:
    """Metadatos ligeros de cada página del PDF compuesto (viajan entre procesos sin manejadores MuPDF)."""
    index: int
    width_pt: float
    height_pt: float
    rotation: int = 0
    kind: str = "text"
    chapter_title: str = ""
    is_chapter_first: bool = False
    section_file: str = ""


@dataclass
class PdfComposeResult:
    """Resultado de una solicitud de composición."""
    session_id: str
    book_id: str
    revision: int
    options_rev: int
    job_id: int
    pdf_path: str = ""
    page_count: int = 0
    pages: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    provisional: bool = False
    page_map_data: dict = field(default_factory=dict)
    guides: list = field(default_factory=list)
    diagnostics: list = field(default_factory=list)
    metrics: PdfComposeMetrics = field(default_factory=PdfComposeMetrics)
    error: str = ""


@dataclass
class PdfCompareResult:
    """Resultado de alinear por contenido un PDF de referencia frente al PDF de salida."""
    session_id: str
    compare_id: int
    report_data: dict = field(default_factory=dict)
    error: str = ""


@dataclass
class PdfCompareRenderResult:
    """Imagen RGB de comparación (paralela, superposición o diferencias en rojo)."""
    session_id: str
    compare_render_id: int
    out_page: int
    orig_page: int | None
    mode: str
    width: int = 0
    height: int = 0
    rgb_bytes: bytes = b""
    visual_similarity: float = 0.0
    error: str = ""


@dataclass
class PdfRenderResult:
    """Resultado de rasterizar una página del PDF compuesto."""
    session_id: str
    revision: int
    render_id: int
    page_index: int
    scale: float
    dark: bool
    width: int = 0
    height: int = 0
    rgb_bytes: bytes = b""
    render_ms: float = 0.0
    error: str = ""


def _parse_hex_rgb(hex_color, fallback):
    text = str(hex_color or "").lstrip("#")
    if len(text) == 6:
        try:
            return int(text, 16)
        except ValueError:
            pass
    return fallback


def render_pdf_page(doc, page_index, scale, dark=False, sheet_hex="#1e1e1e", ink_hex="#e6e6e6"):
    """Rasteriza la página page_index de un pymupdf.Document abierto: (width, height, rgb_bytes)."""
    page = doc[page_index]
    w, h = max(1.0, page.rect.width), max(1.0, page.rect.height)
    safe_scale = min(float(scale), (MAX_PAGE_PIXELS / (w * h)) ** 0.5)
    safe_scale = max(0.05, safe_scale)
    matrix = pymupdf.Matrix(safe_scale, safe_scale)
    drawing = page.get_displaylist()
    pix = drawing.get_pixmap(matrix=matrix, colorspace=pymupdf.csRGB, alpha=False)
    if dark:
        images = page.get_image_info()
        art = pymupdf.Pixmap(pix, 0) if images else None
        sheet = _parse_hex_rgb(sheet_hex, 0x1E1E1E)
        ink = _parse_hex_rgb(ink_hex, 0xE6E6E6)
        pix.invert_irect()
        if pix.colorspace and pix.colorspace.n in (1, 3):
            pix.tint_with(sheet, ink)
        for info in images:
            rect = pymupdf.Rect(info["bbox"])
            box = (rect * matrix).irect & pix.irect
            if box.is_empty:
                continue
            # draw_bands coloca el arte importado a todo el ancho y pegado al borde.
            if (abs(rect.x0) < .1 and abs(rect.x1 - w) < .1 and rect.height <= .3 * h + .1
                    and (abs(rect.y0) < .1 or abs(rect.y1 - h) < .1)):
                draw_dark_band(pix, drawing, matrix, box, sheet, ink)
            else:
                pix.copy(art, box)
    return pix.width, pix.height, bytes(pix.samples)


def compose_snapshot_to_pdf(snapshot, out_path, progress=None):
    """Compone una LivePdfSnapshot usando exactamente el motor real lnc.motor.typeset.

    Devuelve (pages_info, warnings, page_map_data, diagnostics, metrics).
    """
    t0 = time.perf_counter()
    # stamp=True solo añade data-lnc="k" al XHTML de paso (full_page=False), sin alterar la composición visual
    live_opts = {**snapshot.options, "stamp": True}
    options = TypesetOptions.from_options(snapshot.size, removed=snapshot.removed, **live_opts)
    step = (lambda share: progress(int(share), 100)) if progress else (lambda share: None)

    t_compose0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="lnepub-pdfvivo-ep-", ignore_cleanup_errors=True) as folder:
        document = compose(snapshot.book, snapshot.chapters, options, folder, lambda share: step(40 * share))
    compose_ms = (time.perf_counter() - t_compose0) * 1000.0

    t_build0 = time.perf_counter()
    pdf, page_map = build_pdf(document, options, lambda share: step(40 + 50 * share))
    build_ms = (time.perf_counter() - t_build0) * 1000.0

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    partial = partial_path(out)
    t_save0 = time.perf_counter()
    pages_info = []
    live_map = None
    try:
        for idx, page in enumerate(pdf):
            meta = page_map.pages[idx] if idx < len(page_map.pages) else None
            pages_info.append(PdfPageInfo(
                index=idx,
                width_pt=float(page.rect.width),
                height_pt=float(page.rect.height),
                rotation=int(page.rotation or 0),
                kind=meta.kind if meta else "text",
                chapter_title=meta.chapter_title if meta else "",
                is_chapter_first=bool(meta.is_chapter_first) if meta else False,
                section_file=meta.section.file if meta and meta.section else "",
            ))
        live_map = build_live_page_map(document, options, page_map, pdf, snapshot.origins)
        guides, diagnostics = analyze_pdf_diagnostics(document, options, page_map, pdf, live_map)
        pdf.save(partial, garbage=3, deflate=True)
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

    warnings = [f"No se encontró la fuente «{family}» en el equipo: el PDF lleva otra en su lugar."
                for family in document.missing]
    warnings += [f"La fuente «{family}» no permite ir dentro de un PDF: lleva otra en su lugar."
                 for family in sorted(set(document.locked.values()), key=str.casefold)]
    warnings += [f"Falta la hoja de estilos «{sheet}», que pide «{file}»: el PDF sale sin ella."
                 for sheet, file in document.absent.items()]
    note, _ = embedded_fonts_summary(document.fonts)
    if note:
        warnings.append(note.replace("EPUB", "PDF"))

    page_map_data = live_map.to_dict() if live_map is not None else {
        "places": {f"{f}#{a}": (int(p), float(y)) for (f, a), (p, y) in page_map.places.items()},
        "sections": [s.file for s in document.sections],
    }
    page_map_data["guides"] = guides
    metrics = PdfComposeMetrics(
        compose_ms=round(compose_ms, 2),
        build_ms=round(build_ms, 2),
        save_ms=round(save_ms, 2),
        total_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        worker_peak_mb=float(registro.peak_memory_mb() or 0.0),
        pages_recomputed=len(pages_info),
        pages_total=len(pages_info),
        provisional=False,
        invalidation_reason="full",
    )
    return pages_info, warnings, page_map_data, diagnostics, metrics


def _safe_rmtree(path):
    with contextlib.suppress(OSError):
        shutil.rmtree(path, ignore_errors=True)


def _render_pages(open_doc, msg, evt_queue, session_id):
    _, render_id, rev, page_indices, scale, dark, sheet_hex, ink_hex = msg
    for page_index in page_indices:
        if not 0 <= page_index < len(open_doc):
            continue
        t_r0 = time.perf_counter()
        try:
            w, h, data = render_pdf_page(open_doc, page_index, scale, dark, sheet_hex, ink_hex)
            evt_queue.put(("rendered", PdfRenderResult(
                session_id=session_id,
                revision=rev,
                render_id=render_id,
                page_index=page_index,
                scale=scale,
                dark=dark,
                width=w,
                height=h,
                rgb_bytes=data,
                render_ms=round((time.perf_counter() - t_r0) * 1000.0, 2),
            )))
        except Exception as exc:
            evt_queue.put(("rendered", PdfRenderResult(
                session_id=session_id,
                revision=rev,
                render_id=render_id,
                page_index=page_index,
                scale=scale,
                dark=dark,
                error=str(exc) or type(exc).__name__,
            )))

def _provisional_render_loop(commands, events, session_id):
    """Rasteriza el capítulo mientras el otro proceso pagina el libro completo."""
    parent = multiprocessing.parent_process()
    while parent is None or parent.is_alive():
        try:
            request = commands.get(timeout=0.5)
        except queue.Empty:
            continue
        if request is None:
            break
        path, msg = request
        try:
            with pymupdf.open(path) as doc:
                _render_pages(doc, msg, events, session_id)
        except Exception as exc:
            # Puede haberse retirado esta revisión mientras se esperaba en la cola.
            _, rid, rev, indices, scale, dark, *_ = msg
            for index in indices:
                events.put(("rendered", PdfRenderResult(session_id, rev, rid, index, scale, dark, error=str(exc))))


def _live_worker_loop(cmd_queue, evt_queue, session_dir, session_id):
    """Bucle del proceso dedicado de composición y rasterizado PDF (top-level para multiprocessing spawn en Windows)."""
    if multiprocessing.parent_process() is not None:
        logging.getLogger().handlers[:] = [registro.ToQueue(evt_queue)]
        logging.getLogger().setLevel(logging.WARNING)
    parent = multiprocessing.parent_process()
    base = Path(session_dir)
    base.mkdir(parents=True, exist_ok=True)
    open_doc = None
    open_rev = None
    open_path = None
    old_dirs = []
    asset_cache = {}  # digest -> bytes inmutables reutilizados entre revisiones del mismo trabajador
    inc_engine = IncrementalEngine()
    last_book_id = ""

    def close_doc():
        nonlocal open_doc, open_rev, open_path
        if open_doc is not None:
            with contextlib.suppress(Exception):
                open_doc.close()
            open_doc = None
            open_rev = None
            open_path = None

    def cleanup_old():
        kept = []
        for folder in old_dirs:
            if folder.exists():
                _safe_rmtree(folder)
                if folder.exists():
                    kept.append(folder)
        old_dirs[:] = kept

    def activate(path, revision, doc=None):
        nonlocal open_doc, open_rev, open_path
        previous = Path(open_path).parent if open_path else None
        close_doc()
        open_doc, open_rev, open_path = doc, revision, str(path)
        if previous is not None and previous != path.parent:
            old_dirs.append(previous)
        cleanup_old()

    try:
        while True:
            try:
                msg = cmd_queue.get(timeout=0.5)
            except queue.Empty:
                if parent is not None and not parent.is_alive():
                    break
                continue
            if not msg or msg[0] == "shutdown":
                break
            kind = msg[0]

            # Coalescencia en el propio trabajador: si llegaron varias composiciones, saltar directamente a la última
            if kind == "compose":
                latest = msg
                deferred = []
                while True:
                    try:
                        nxt = cmd_queue.get_nowait()
                    except queue.Empty:
                        break
                    if not nxt or nxt[0] == "shutdown":
                        latest = None
                        break
                    if nxt[0] == "compose":
                        # Eliminar el payload obsoleto que ya no se va a usar
                        with contextlib.suppress(OSError):
                            os.remove(latest[5])
                        latest = nxt
                    else:
                        deferred.append(nxt)
                for item in deferred:
                    cmd_queue.put(item)
                if latest is None:
                    break
                _, job_id, book_id, rev, opt_rev, payload_path, enqueued_at = latest
                queue_ms = max(0.0, (time.perf_counter() - enqueued_at) * 1000.0)
                assets_dir = base / "assets"
                try:
                    with open(payload_path, "rb") as f:
                        snapshot = pickle.load(f)
                    snapshot = _rehydrate_snapshot(snapshot, asset_cache, assets_dir)
                except Exception as exc:
                    evt_queue.put(("composed", PdfComposeResult(
                        session_id=session_id, book_id=book_id, revision=rev, options_rev=opt_rev,
                        job_id=job_id, error=f"No se pudo leer la instantánea: {exc}")))
                    continue
                finally:
                    with contextlib.suppress(OSError):
                        os.remove(payload_path)

                delay = float(getattr(snapshot, "_test_delay_s", 0.0) or 0.0)
                if delay > 0:
                    time.sleep(min(delay, 5.0))
                if getattr(snapshot, "_test_fail", False):
                    evt_queue.put(("composed", PdfComposeResult(
                        session_id=session_id, book_id=book_id, revision=rev, options_rev=opt_rev,
                        job_id=job_id, error="Fallo simulado del proceso de composición PDF.")))
                    continue

                rev_dir = base / f"rev-{rev:06d}-{job_id:06d}"
                pdf_file = rev_dir / "doc.pdf"
                try:
                    if book_id != last_book_id:
                        inc_engine.reset()
                        last_book_id = book_id

                    # Un evento por porcentaje como máximo, aunque haya miles de páginas.
                    last_percent = 0

                    def report(value):
                        nonlocal last_percent
                        percent = min(98, int(value))
                        if percent > last_percent:
                            last_percent = percent
                            evt_queue.put(("progress", book_id, job_id, percent))

                    # Vista provisional rápida del capítulo activo en libros extensos si no hay otra edición en cola
                    start_percent = 0
                    target_sec = snapshot.target_section
                    if (target_sec and target_sec in snapshot.section_spans
                            and len(snapshot.book.blocks) >= 180 and cmd_queue.empty()):
                        prov_file = rev_dir / "provisional.pdf"
                        start_percent = 10
                        prov_raw = compose_provisional_chapter(
                            snapshot, snapshot.section_spans[target_sec], prov_file,
                            progress=lambda share: report(10 * share))
                        report(start_percent)
                        if prov_raw and cmd_queue.empty():
                            prov_pages = [PdfPageInfo(**p) for p in prov_raw]
                            # La caché y las respuestas tardías nunca deben mezclar capítulo y libro.
                            activate(prov_file, -rev)
                            evt_queue.put(("composed", PdfComposeResult(
                                session_id=session_id, book_id=book_id, revision=-rev, options_rev=opt_rev,
                                job_id=job_id, pdf_path=open_path, page_count=len(prov_pages), pages=prov_pages,
                                provisional=True,
                                metrics=PdfComposeMetrics(queue_ms=round(queue_ms, 2), pages_total=len(prov_pages),
                                                          provisional=True, invalidation_reason="vista provisional"),
                            )))

                    t_inc0 = time.perf_counter()
                    pages_raw, warnings, page_map_data, inc_rep = inc_engine.compose_incremental(
                        snapshot, pdf_file,
                        progress=lambda done, total: report(start_percent + (98 - start_percent) * done / total))
                    pages_info = [PdfPageInfo(**p) for p in pages_raw]
                    metrics = PdfComposeMetrics(
                        queue_ms=round(queue_ms, 2),
                        compose_ms=inc_rep.compose_ms,
                        build_ms=inc_rep.build_ms,
                        save_ms=inc_rep.save_ms,
                        total_ms=round((time.perf_counter() - t_inc0) * 1000.0, 2),
                        worker_peak_mb=float(registro.peak_memory_mb() or 0.0),
                        pages_recomputed=inc_rep.pages_recomputed,
                        pages_total=inc_rep.pages_total,
                        provisional=False,
                        invalidation_reason=inc_rep.invalidation_reason,
                    )
                    activate(pdf_file, rev, pymupdf.open(pdf_file))
                    evt_queue.put(("composed", PdfComposeResult(
                        session_id=session_id,
                        book_id=book_id,
                        revision=rev,
                        options_rev=opt_rev,
                        job_id=job_id,
                        pdf_path=open_path,
                        page_count=len(pages_info),
                        pages=pages_info,
                        warnings=warnings,
                        provisional=False,
                        page_map_data=page_map_data,
                        guides=inc_rep.guides,
                        diagnostics=inc_rep.diagnostics,
                        metrics=metrics,
                    )))
                except Exception as exc:
                    if not open_path or Path(open_path).parent != rev_dir:
                        old_dirs.append(rev_dir)
                        cleanup_old()
                    evt_queue.put(("log", traceback.format_exc()))
                    evt_queue.put(("composed", PdfComposeResult(
                        session_id=session_id,
                        book_id=book_id,
                        revision=rev,
                        options_rev=opt_rev,
                        job_id=job_id,
                        error=str(exc) or type(exc).__name__,
                    )))

            elif kind == "render":
                if open_doc is not None and open_rev == msg[2]:
                    _render_pages(open_doc, msg, evt_queue, session_id)

            elif kind == "compare":
                _, cmp_id, orig_path, out_path, manual_links, is_recon, ref_label = msg
                try:
                    rep = align_pdf_documents(orig_path, out_path, manual_links,
                                              is_reconstructed=is_recon, reference_label=ref_label)
                    evt_queue.put(("compared", PdfCompareResult(session_id, cmp_id, rep.to_dict())))
                except Exception as exc:
                    evt_queue.put(("compared", PdfCompareResult(session_id, cmp_id, error=str(exc) or type(exc).__name__)))

            elif kind == "compare_render":
                _, cr_id, orig_path, out_path, orig_page, out_page, mode, width = msg
                try:
                    with pymupdf.open(orig_path) as d_orig, pymupdf.open(out_path) as d_out:
                        w, h, data, sim = render_comparison_image(d_orig, d_out, orig_page, out_page, mode, width)
                    evt_queue.put(("compare_rendered", PdfCompareRenderResult(
                        session_id, cr_id, out_page, orig_page, mode, w, h, data, sim,
                    )))
                except Exception as exc:
                    evt_queue.put(("compare_rendered", PdfCompareRenderResult(
                        session_id, cr_id, out_page, orig_page, mode, error=str(exc) or type(exc).__name__,
                    )))

            elif kind == "release":
                prev_dir = Path(open_path).parent if open_path else None
                close_doc()
                if prev_dir is not None:
                    old_dirs.append(prev_dir)
                cleanup_old()
    finally:
        close_doc()
        cleanup_old()
        _safe_rmtree(base)


class PdfLiveRenderer:
    """Gestor de proceso de trabajo para la vista previa PDF en vivo (interfaz compatible sin Qt).

    Aísla cada sesión en su propio directorio temporal privado, agrupa composiciones pendientes,
    descarta resultados obsoletos por revisión/libro y limpia procesos y archivos al cerrarse.
    """

    def __init__(self, book_id=""):
        self.session_id = uuid.uuid4().hex[:12]
        self.book_id = str(book_id or "")
        self.content_rev = 0
        self.options_rev = 0
        self.doc_rev = 0
        self.active_rev = 0
        self.active_options_rev = 0
        self.job_seq = 0
        self.render_seq = 0
        self.compare_seq = 0
        self.compare_render_seq = 0
        self.compare_busy = False
        self.compare_render_busy = False
        self.busy = False
        self.closed = False
        self.session_dir = Path(tempfile.mkdtemp(prefix=f"lnepub-pdfvivo-{os.getpid()}-"))
        self._proc = None
        self._cmd = None
        self._evt = None
        self._provisional_proc = None
        self._provisional_cmd = None
        self._last_compose_sent = 0
        self._last_render_sent = 0
        self._last_result = None
        self._sent_assets = set()
        self._compose_meta = {}
        self.compose_count = 0
        self.render_count = 0

    def _ensure_worker(self):
        if self.closed:
            return False
        if self._proc is not None and self._proc.is_alive():
            return True
        self._stop_worker(remove_dir=False)
        self._sent_assets.clear()
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self._cmd = multiprocessing.Queue()
        self._evt = multiprocessing.Queue()
        self._proc = multiprocessing.Process(
            target=_live_worker_loop,
            args=(self._cmd, self._evt, str(self.session_dir), self.session_id),
            daemon=True,
        )
        self._proc.start()
        return True

    def _ensure_provisional_renderer(self):
        if self._provisional_proc is not None and self._provisional_proc.is_alive():
            return
        self._provisional_cmd = multiprocessing.Queue()
        self._provisional_proc = multiprocessing.Process(
            target=_provisional_render_loop, args=(self._provisional_cmd, self._evt, self.session_id), daemon=True,
        )
        self._provisional_proc.start()

    def is_alive(self):
        return self._proc is not None and self._proc.is_alive()

    def set_book(self, book_id):
        """Cambia el identificador de libro: invalida cualquier trabajo en vuelo del libro anterior."""
        new_id = str(book_id or "")
        if new_id == self.book_id:
            return
        self.book_id = new_id
        self.content_rev += 1
        self.options_rev += 1
        self.active_rev = 0
        self._last_result = None
        self.cancel_compose()

    def request_compose(self, snapshot, *, content_changed=True, options_changed=False,
                        capture_ms=0.0, debounce_ms=0.0):
        """Envía una instantánea al proceso de trabajo. Devuelve (job_id, content_rev, options_rev)."""
        if self.closed:
            return 0, self.content_rev, self.options_rev
        if content_changed or not self.content_rev:
            self.content_rev += 1
        if options_changed or not self.options_rev:
            self.options_rev += 1
        self.doc_rev += 1
        self.job_seq += 1
        job_id = self.job_seq
        rev = self.doc_rev
        opt_rev = self.options_rev
        if not self._ensure_worker():
            return 0, rev, opt_rev

        if snapshot.target_section in snapshot.section_spans and len(snapshot.book.blocks) >= 180:
            self._ensure_provisional_renderer()
        t_ser0 = time.perf_counter()
        assets_dir = self.session_dir / "assets"
        slim = _dehydrate_snapshot(snapshot, assets_dir, self._sent_assets)
        payload = self.session_dir / f"job-{job_id:06d}.pickle"
        with payload.open("wb") as f:
            pickle.dump(slim, f, protocol=pickle.HIGHEST_PROTOCOL)
        serialize_ms = (time.perf_counter() - t_ser0) * 1000.0
        self._compose_meta.clear()
        self._compose_meta[job_id] = (capture_ms, debounce_ms, serialize_ms)
        self._last_compose_sent = job_id
        self.compose_count += 1
        self.busy = True
        self._cmd.put(("compose", job_id, self.book_id, rev, opt_rev, str(payload), time.perf_counter()))
        return job_id, rev, opt_rev

    def request_render(self, page_indices, scale, dark=False, sheet_hex="#1e1e1e", ink_hex="#e6e6e6"):
        """Solicita el rasterizado de una o varias páginas de la revisión activa sin recomponer."""
        if self.closed or not self.active_rev or not page_indices:
            return 0
        if not self.is_alive():
            return 0
        self.render_seq += 1
        render_id = self.render_seq
        self._last_render_sent = render_id
        self.render_count += 1
        msg = ("render", render_id, self.active_rev, list(page_indices), float(scale), bool(dark),
               str(sheet_hex), str(ink_hex))
        if self.active_rev < 0:
            self._ensure_provisional_renderer()
            self._provisional_cmd.put((self._last_result.pdf_path, msg))
        else:
            self._cmd.put(msg)
        return render_id

    @property
    def has_pending(self):
        return bool(self.busy or self.compare_busy or self.compare_render_busy)

    def request_compare(self, orig_path, out_path, manual_links=None, *, is_reconstructed=False, reference_label=""):
        """Solicita alinear por contenido orig_path frente a out_path en el proceso de trabajo."""
        if self.closed or not self._ensure_worker():
            return 0
        self.compare_seq += 1
        cid = self.compare_seq
        self.compare_busy = True
        self._cmd.put(("compare", cid, str(orig_path), str(out_path), dict(manual_links or {}),
                       bool(is_reconstructed), str(reference_label or "")))
        return cid

    def request_compare_render(self, orig_path, out_path, orig_page, out_page, mode="diff", width=520):
        """Solicita rasterizar una vista de comparación en el proceso de trabajo."""
        if self.closed or not self._ensure_worker():
            return 0
        self.compare_render_seq += 1
        cr_id = self.compare_render_seq
        self.compare_render_busy = True
        self._cmd.put(("compare_render", cr_id, str(orig_path), str(out_path), orig_page, int(out_page),
                       str(mode), int(width)))
        return cr_id

    def cancel_compose(self):
        """Detiene un cálculo obsoleto y reinicia el trabajador limpio si estaba ocupado."""
        self.busy = False
        if self._proc is not None and self._proc.is_alive():
            self._stop_worker(remove_dir=False)

    def poll(self):
        """Recoge eventos disponibles del trabajador descartando resultados de revisiones o libros antiguos."""
        out = []
        if self._evt is None:
            return out
        while True:
            try:
                event = self._evt.get_nowait()
            except queue.Empty:
                break
            kind = event[0]
            if kind == "rec":
                registro.replay(event)
            elif kind == "log":
                out.append(("log", event[1]))
            elif kind == "progress":
                _, book_id, job_id, percent = event
                if self.busy and book_id == self.book_id and job_id == self._last_compose_sent:
                    out.append(("progress", percent))
            elif kind == "composed":
                res = event[1]
                # Descartar estrictamente resultados de otro libro o de una solicitud ya superada
                if (res.session_id != self.session_id or res.book_id != self.book_id
                        or res.job_id < self._last_compose_sent):
                    continue
                self.busy = bool(res.provisional)
                meta = self._compose_meta.get(res.job_id) if res.provisional else self._compose_meta.pop(res.job_id, None)
                if meta:
                    res.metrics.capture_ms = round(meta[0], 2)
                    res.metrics.debounce_ms = round(meta[1], 2)
                    res.metrics.serialize_ms = round(meta[2], 2)
                if not res.error:
                    self.active_rev = res.revision
                    self.active_options_rev = res.options_rev
                    self._last_result = res
                out.append(("composed", res))
            elif kind == "rendered":
                res = event[1]
                if res.session_id != self.session_id or res.revision != self.active_rev:
                    continue
                out.append(("rendered", res))
            elif kind == "compared":
                res = event[1]
                if res.session_id != self.session_id or res.compare_id < self.compare_seq:
                    continue
                self.compare_busy = False
                out.append(("compared", res))
            elif kind == "compare_rendered":
                res = event[1]
                if res.session_id != self.session_id or res.compare_render_id < self.compare_render_seq:
                    continue
                self.compare_render_busy = False
                out.append(("compare_rendered", res))

        # Detección de caída inesperada del proceso de trabajo
        if self.busy and self._proc is not None and not self._proc.is_alive() and self._evt.empty():
            code = self._proc.exitcode
            self.busy = False
            out.append(("composed", PdfComposeResult(
                session_id=self.session_id,
                book_id=self.book_id,
                revision=self.doc_rev,
                options_rev=self.options_rev,
                job_id=self._last_compose_sent,
                error=f"El proceso de vista previa PDF terminó inesperadamente (código {code}).",
            )))
        return out

    def _stop_worker(self, remove_dir=True):
        provisional = self._provisional_proc
        if provisional is not None and provisional.is_alive():
            self._provisional_cmd.put(None)
            provisional.join(0.15)
            if provisional.is_alive():
                provisional.terminate()
                provisional.join(0.25)
        self._provisional_proc = self._provisional_cmd = None
        proc, cmd = self._proc, self._cmd
        self._proc = None
        self._cmd = None
        self._evt = None
        self.busy = False
        self.compare_busy = False
        self.compare_render_busy = False
        if proc is not None:
            if proc.is_alive() and cmd is not None:
                with contextlib.suppress(Exception):
                    cmd.put_nowait(("shutdown",))
                proc.join(0.15)
            if proc.is_alive():
                _kill_tree(proc.pid)
                with contextlib.suppress(Exception):
                    proc.terminate()
                proc.join(0.25)
        if remove_dir:
            _safe_rmtree(self.session_dir)

    def shutdown(self):
        """Libera proceso de trabajo y directorio temporal privado sin bloquear la interfaz."""
        self.closed = True
        self._stop_worker(remove_dir=True)
