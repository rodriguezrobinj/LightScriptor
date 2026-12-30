"""Instantánea pura e independiente del libro para la vista previa PDF en vivo y la exportación.

Reproduce el estado editorial efectivo —incluidos cambios sin guardar del editor, títulos renombrados o retipados,
cabeceras HTML, estilos con nombre, metadatos, filas incluidas/excluidas, plantilla y opciones PDF— sin mutar el
libro abierto, sin guardar revisiones ni tocar archivos del usuario. Sin dependencias de Qt."""

from copy import deepcopy
from dataclasses import dataclass, field, replace
import hashlib
import json

from lnc.motor import convert
from lnc.motor.convert.named_styles import clean_named_styles
from lnc.sesion.conversion import _pdf_options, _write_options
from lnc.sesion.fields import BOOK_FIELDS
from lnc.sesion.rows import NEXT, OFF, SEP, SEP_SUB, _block_title, break_label, plan as rows_plan


@dataclass
class BlockOrigin:
    """Procedencia de un bloque de la instantánea respecto del libro y las hojas abiertas del editor."""
    snapshot_index: int
    original_index: int | None
    section: tuple[int, int] | None
    sheet_block: int | None
    kind: str
    plain: str = ""


@dataclass
class LivePdfSnapshot:
    """Estado autocontenido listo para componer con lnc.motor.typeset sin acceso a la interfaz."""
    book: object
    chapters: list
    removed: list
    breaks: list
    options: dict
    size: str
    content_hash: str
    options_hash: str
    block_map: dict = field(default_factory=dict)  # bloque original -> bloque en la instantánea
    origins: list = field(default_factory=list)    # [BlockOrigin] alineado con book.blocks
    book_id: str = ""
    target_section: tuple[int, int] | None = None
    section_spans: dict = field(default_factory=dict)  # (orig_start, orig_end) -> (snap_start, snap_end)


def clone_book(book):
    """Copia independiente de Book: clona cada Block y contenedores mutables compartiendo bytes inmutables."""
    blocks = [replace(b) for b in book.blocks]
    return replace(
        book,
        blocks=blocks,
        candidates=list(book.candidates),
        skipped=list(book.skipped),
        toc=list(book.toc),
        credit_pages=deepcopy(book.credit_pages),
        dropped_titles=deepcopy(book.dropped_titles),
        css_overrides=dict(book.css_overrides or {}),
        extra_files=deepcopy(book.extra_files or {}),
        source_print=list(book.source_print or ()),
        named_styles=deepcopy(book.named_styles or []),
    )


def prepare_pdf_options(state, breaks=(), overrides=None):
    """Opciones efectivas de convert.write_pdf compartidas entre vista previa en vivo y exportación definitiva.

    Pura: no muta state ni overrides.
    """
    effective = dict(state or {})
    if overrides:
        for key, value in overrides.items():
            if key == "template" and isinstance(value, dict):
                effective["template"] = deepcopy(value)
            else:
                effective[key] = value
    return {**_write_options(effective, breaks), **_pdf_options(effective)}


def _json_digest(obj):
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def _book_content_hash(book, chapters, removed, breaks):
    """Huella determinista del contenido efectivo del libro (incluye textos, imágenes por hash y estructura)."""
    h = hashlib.sha256()
    meta = [getattr(book, name, "") for name in BOOK_FIELDS]
    h.update(json.dumps({
        "meta": meta,
        "origin": book.origin,
        "vertical": book.vertical,
        "language": book.language,
        "chapters": chapters,
        "removed": removed,
        "breaks": breaks,
        "css": sorted((book.css_overrides or {}).items()),
        "extra": sorted((k, v.get("text", ""), v.get("file", ""), bool(v.get("link")))
                        for k, v in (book.extra_files or {}).items() if isinstance(v, dict)),
        "named_styles": book.named_styles or [],
    }, sort_keys=True, ensure_ascii=False).encode("utf-8"))
    if book.cover:
        h.update(hashlib.blake2b(book.cover, digest_size=16).digest())
    for b in book.blocks:
        h.update(f"\0{b.kind}|{b.keep}|{b.layout}|{b.align}|{b.opening}|{b.title}|{b.ref}|{b.shell}\0".encode("utf-8"))
        h.update((b.html or "").encode("utf-8"))
        if b.image:
            h.update(hashlib.blake2b(b.image, digest_size=16).digest())
    return h.hexdigest()[:24]


def _options_hash(options, size):
    """Huella determinista de las opciones de composición PDF."""
    serializable = {}
    for k, v in sorted(options.items()):
        if k == "breaks":
            continue  # ya forma parte del contenido estructural
        serializable[k] = v
    return _json_digest({"size": size, "options": serializable})


def _remap_origins(origins, start, end, new_blocks, mapping, section_bounds=None, sheet_blocks=None):
    """Actualiza la tabla de procedencias al sustituir el tramo [start:end] por new_blocks."""
    before = origins[:start]
    after = origins[end:]
    inv_map = {}
    for old_idx, new_idx in mapping.items():
        if start <= old_idx < end:
            inv_map.setdefault(new_idx, old_idx)

    mid = []
    for offset, blk in enumerate(new_blocks):
        snap_idx = start + offset
        orig_idx = inv_map.get(snap_idx)
        old_origin = origins[orig_idx] if orig_idx is not None and 0 <= orig_idx < len(origins) else None
        sheet_num = None
        if sheet_blocks is not None and offset < len(sheet_blocks):
            sheet_num = sheet_blocks[offset]
        elif old_origin is not None:
            sheet_num = old_origin.sheet_block
        sec = section_bounds if section_bounds is not None else (old_origin.section if old_origin else None)
        mid.append(BlockOrigin(
            snapshot_index=snap_idx,
            original_index=old_origin.original_index if old_origin is not None else None,
            section=sec,
            sheet_block=sheet_num,
            kind=blk.kind,
            plain=convert._plain(blk),
        ))

    combined = before + mid + after
    for idx, item in enumerate(combined):
        item.snapshot_index = idx
    return combined


def build_live_snapshot(book, rows, state, editor_delta=None, size=None, overrides=None):
    """Construye una LivePdfSnapshot independiente aplicando metadatos, ediciones sin guardar y opciones.

    Parámetros:
    - book: convert.Book activo (no se modifica).
    - rows: {str(k): [kind, title, ...]} de la lista de capítulos (no se modifica).
    - state: diccionario con campos de App.fields() más claves auxiliares opcionales:
      replacements, alts, template, description, cover_choice, pdf_stem, css_overrides, extra_files, book_id.
    - editor_delta: diccionario opcional con cambios sin guardar del editor:
      edits ([[start, end, text], ...] orden descendente), titles ({str(k): title}),
      kinds ([[level, ...], ...]), retype ({str(k): kind}), heads ([(start, shell), ...]),
      named_styles (lista), images_dir (Path | str), sections ([(start, end), ...]),
      section_sheet_blocks ({(start, end): [sheet_block_num_per_line, ...]}),
      edit_sheet_blocks ([[sheet_block_num, ...], ...] paralelo a edits).
    - size: tamaño PDF explícito; si es None, usa overrides/state['pdf_size'] o 'A5'.
    - overrides: ajustes temporales de maquetación (Fase 6) sobre state sin mutarlo.
    """
    draft = clone_book(book)
    rows_copy = {str(k): list(v) for k, v in (rows or {}).items()}
    effective_state = dict(state or {})
    if overrides:
        for k, v in overrides.items():
            effective_state[k] = deepcopy(v) if isinstance(v, (dict, list)) else v

    # Metadatos y recursos del libro según el estado actual de la ventana
    for name in BOOK_FIELDS:
        if name in effective_state and isinstance(effective_state[name], str):
            setattr(draft, name, effective_state[name].strip())
    if "description" in effective_state:
        draft.description = str(effective_state.get("description") or "")
    if not draft.title and effective_state.get("pdf_stem"):
        draft.title = str(effective_state["pdf_stem"])
    cover_choice = effective_state.get("cover_choice")
    if cover_choice and len(cover_choice) >= 2 and cover_choice[0] == "text":
        draft.cover = convert.text_cover(draft, style=cover_choice[1] or "Clásico")
    if "css_overrides" in effective_state and effective_state["css_overrides"] is not None:
        draft.css_overrides = dict(effective_state["css_overrides"])
    if "extra_files" in effective_state and effective_state["extra_files"] is not None:
        draft.extra_files = deepcopy(effective_state["extra_files"])

    delta = editor_delta or {}
    if "named_styles" in delta and delta["named_styles"] is not None:
        draft.named_styles = clean_named_styles(deepcopy(delta["named_styles"]))

    # Procedencias iniciales: 1 a 1 con los bloques originales
    sections_list = list(delta.get("sections") or ())
    section_sheet_blocks = delta.get("section_sheet_blocks") or {}
    origins = []
    for idx, blk in enumerate(draft.blocks):
        sec = next(((s, e) for s, e in sections_list if s >= 0 and s <= idx < e), None)
        sheet_num = None
        if sec is not None and sec in section_sheet_blocks:
            rel = idx - sec[0]
            nums = section_sheet_blocks[sec]
            if 0 <= rel < len(nums):
                sheet_num = nums[rel]
        origins.append(BlockOrigin(idx, idx, sec, sheet_num, blk.kind, convert._plain(blk)))

    # Mapa acumulativo bloque original -> bloque actual en draft
    orig_to_curr = {i: i for i in range(len(draft.blocks))}

    titles = delta.get("titles") or {}
    retype = delta.get("retype") or {}
    if titles:
        rows_copy = {k: [v[0], titles[k], *v[2:]] if k in titles else v for k, v in rows_copy.items()}
    if retype:
        rows_copy = {k: [retype[k], *v[1:]] if k in retype else v for k, v in rows_copy.items()}

    for k, shell in delta.get("heads") or ():
        if 0 <= k < len(draft.blocks):
            convert.set_shell(draft, k, shell)

    for k, title in titles.items():
        ik = int(k)
        block = draft.blocks[ik] if 0 <= ik < len(draft.blocks) else None
        if (block is not None and block.kind == "heading" and not block.opening
                and convert._inline(title) != block.html and ("<" in title or "<" in block.html)):
            convert.set_title_html(draft, ik, title)

    edits = list(delta.get("edits") or ())
    kinds = list(delta.get("kinds") or ())
    edit_sheet_blocks = list(delta.get("edit_sheet_blocks") or ())
    images_dir = delta.get("images_dir")

    for n, edit in enumerate(edits):
        start, end, text = edit[0], edit[1], edit[2]
        if start < 0 or end < start or start > len(draft.blocks):
            continue
        end = min(end, len(draft.blocks))
        old_total = len(draft.blocks)
        mapping = convert.edit_section(draft, start, end, text, images_dir, exact=True)
        rows_copy = {str(mapping[int(k)]): v for k, v in rows_copy.items() if int(k) in mapping}
        new_end = end + (len(draft.blocks) - old_total)
        for j in range(start, new_end):
            blk = draft.blocks[j]
            if blk.kind == "break" and not convert.is_rule(blk):
                done = rows_copy[str(j)][2] if str(j) in rows_copy and len(rows_copy[str(j)]) > 2 else ""
                if blk.title:
                    rows_copy[str(j)] = [SEP_SUB, blk.title, done]
                elif str(j) in rows_copy and rows_copy[str(j)][0] in (SEP_SUB, OFF):
                    rows_copy[str(j)] = [SEP, break_label(blk), done]
        if n < len(kinds) and kinds[n]:
            heads = [j for j in range(start, new_end) if draft.blocks[j].kind == "heading"]
            for j, kind in zip(heads, kinds[n]):
                if kind in NEXT:
                    rows_copy[str(j)] = [kind, _block_title(draft.blocks[j]), ""]

        sec_bounds = edit[3] if len(edit) > 3 else next(
            ((s, e) for s, e in sections_list if 0 <= s <= start < e), None)
        if sec_bounds is None and start == end:
            sec_bounds = next(((s, e) for s, e in sections_list if 0 <= s and e == start), None)
        sb = edit_sheet_blocks[n] if n < len(edit_sheet_blocks) else None
        origins = _remap_origins(origins, start, end, draft.blocks[start:new_end], mapping, sec_bounds, sb)
        orig_to_curr = {orig: mapping[cur] for orig, cur in orig_to_curr.items() if cur in mapping}

    # Actualizar texto plano final de títulos renombrados
    for k, title in titles.items():
        snap_idx = orig_to_curr.get(int(k))
        if snap_idx is not None and 0 <= snap_idx < len(origins):
            origins[snap_idx].plain = convert._plain(draft.blocks[snap_idx])

    chapters, removed, breaks = rows_plan(draft, rows_copy)
    effective_size = size or effective_state.get("pdf_size") or "A5"
    if effective_size not in convert.PDF_SIZES:
        effective_size = "A5"
    options = prepare_pdf_options(effective_state, breaks)

    # Tramos efectivos de cada sección del editor dentro de la instantánea y reasignación exacta de sheet_block
    section_spans = {}
    for orig_sec in sections_list:
        if orig_sec[0] < 0:
            continue
        indices = [o.snapshot_index for o in origins if o.section == orig_sec]
        if indices:
            section_spans[orig_sec] = (min(indices), max(indices) + 1)
            nums = section_sheet_blocks.get(orig_sec)
            if nums and len(nums) == len(indices):
                for snap_idx, s_blk in zip(indices, nums):
                    origins[snap_idx].sheet_block = s_blk

    return LivePdfSnapshot(
        book=draft,
        chapters=chapters,
        removed=removed,
        breaks=breaks,
        options=options,
        size=effective_size,
        content_hash=_book_content_hash(draft, chapters, removed, breaks),
        options_hash=_options_hash(options, effective_size),
        block_map=orig_to_curr,
        origins=origins,
        book_id=str(effective_state.get("book_id") or ""),
        section_spans=section_spans,
    )
