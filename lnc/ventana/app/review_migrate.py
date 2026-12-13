"""Anclas de contenido y migración resiliente de revisiones .lnepub.json cuando cambia el análisis."""

import dataclasses
import difflib

from lnc.motor import convert
from lnc.util.sidefiles import images as _images

WINDOW = 4      # páginas alrededor de la del ancla donde se busca; fuera, solo un texto idéntico
FUZZY_MIN = 30  # letras para aceptar un párrafo parecido y no igual: «—¿Eh?» o «…» se repiten por todo el libro
CLOSE = 0.03    # dos candidatos a menos de esta puntuación: ambiguo, mejor no trasladar que caer en el otro


def _norm(text):
    return " ".join(str(text or "").split()).casefold()


def _ctx(blocks, k):
    """El principio del bloque anterior: distingue una línea corta repetida de sus gemelas."""
    return _norm(convert._plain(blocks[k - 1])[:80]) if k > 0 and blocks[k - 1].kind != "image" else ""


def _block_anchor(blocks, k, orig=None):
    """Huella ligera del bloque k (tipo, página, texto o clave de imagen y lo que tiene delante) para
    reencontrarlo en otro análisis."""
    block = blocks[k]
    if block.kind == "image":
        out = {"kind": "image", "page": block.page, "key": convert.image_key(block.image) if block.image else ""}
    else:
        text = convert._plain(block)[:160]
        out = {"kind": block.kind, "page": block.page, "text": text}
        if orig is not None and orig.kind == block.kind:
            orig_text = convert._plain(orig)[:160]
            if orig_text and orig_text != text:
                out["orig"] = orig_text
    ctx = _ctx(blocks, k)
    if ctx:
        out["ctx"] = ctx
    return out


def _score(blocks, i, anchor, targets, near, fuzzy=False):
    """Cuánto se parece el bloque i al ancla (None si no vale). near: solo dentro de WINDOW páginas. fuzzy: acepta
    párrafos parecidos (solo cerca, y solo si no hubo uno idéntico: SequenceMatcher es lo caro)."""
    block, kind = blocks[i], anchor["kind"]
    if block.kind != kind:
        return None
    dist = abs(block.page - int(anchor.get("page") or 0))
    if near and dist > WINDOW:
        return None
    if kind == "image":
        wanted = anchor.get("key") or ""
        if not wanted or not block.image or convert.image_key(block.image) != wanted:
            return None
        score = 1.0 - min(0.25, dist * 0.02)
    elif kind == "break":
        if dist > 2:
            return None
        score = 1.0 - dist * 0.2
    else:
        cand = _norm(convert._plain(block)[:160])
        if not cand:
            return None
        if cand in targets:
            score = 1.0 - min(0.18, dist * 0.02)
        elif fuzzy and near and len(cand) >= FUZZY_MIN and any(len(t) >= FUZZY_MIN for t in targets):
            ratio = 0.0
            for t in targets:
                matcher = difflib.SequenceMatcher(None, t, cand)
                if matcher.real_quick_ratio() >= 0.74 and matcher.quick_ratio() >= 0.74:  # cotas baratas primero
                    ratio = max(ratio, matcher.ratio())
            if ratio < 0.74:
                return None
            score = ratio - min(0.20, dist * 0.03)
        else:
            return None
    if anchor.get("ctx") and _ctx(blocks, i) == anchor["ctx"]:
        score += 0.1
    return score


def _match_block(blocks, anchor, used=None, after=0):
    """Índice de blocks que corresponde a anchor, o None si no hay coincidencia fiable o hay dos casi iguales."""
    if not isinstance(anchor, dict) or not anchor.get("kind"):
        return None
    kind = anchor["kind"]
    targets = [t for t in (_norm(anchor.get("orig")), _norm(anchor.get("text"))) if t]
    if kind not in ("image", "break") and not targets:
        return None
    used = used or set()
    least = 0.60 if kind == "break" else 0.70
    # cerca de su página, idéntico; si no, parecido; si tampoco, idéntico en cualquier sitio
    for near, fuzzy in ((True, False), (True, True), (False, False)):
        if fuzzy and kind in ("image", "break"):
            continue
        scores = sorted(((s, i) for i in range(after, len(blocks)) if i not in used
                         for s in [_score(blocks, i, anchor, targets, near, fuzzy)] if s is not None and s >= least),
                        reverse=True)
        if scores:
            if len(scores) > 1 and scores[0][0] - scores[1][0] < CLOSE:
                return None
            return scores[0][1]
    return None


def _edit_anchors(book, pristine_blocks, edits, cache):
    """Anclas de cada cambio, contadas sobre el libro tal como lo dejó el anterior. cache (un dict del que llama)
    guarda el libro de trabajo: si solo se añadieron cambios desde la última vez, se aplican solo esos; así el
    autoguardado no rehace todo el libro cada pocos segundos."""
    hit = (cache is not None and cache.get("pristine") is pristine_blocks and len(cache["edits"]) <= len(edits)
           and all(old == tuple(new) for old, new in zip(cache["edits"], edits)))
    if hit:
        work, anchors, stopped = cache["work"], cache["anchors"], cache["stopped"]
        start = len(cache["edits"])
    else:
        work = dataclasses.replace(book, blocks=[dataclasses.replace(b) for b in pristine_blocks],
                                   candidates=list(book.candidates))
        anchors, stopped, start = [], False, 0
    for edit in () if stopped else edits[start:]:
        try:
            if edit[0] == "image":
                k, path = int(edit[1]), str(edit[2])
                if 0 <= k < len(work.blocks):
                    anchors.append({"type": "image", "at": _block_anchor(work.blocks, k), "path": path})
            elif edit[0] == "title":
                k, text = int(edit[1]), str(edit[2])
                if 0 <= k < len(work.blocks):
                    anchors.append({"type": "title", "at": _block_anchor(work.blocks, k), "text": text})
                    convert.set_title_html(work, k, text)
            elif edit[0] == "head":
                k, shell = int(edit[1]), [str(part) for part in edit[2:5]]
                if 0 <= k < len(work.blocks) and len(shell) == 3:
                    anchors.append({"type": "head", "at": _block_anchor(work.blocks, k), "shell": shell})
                    convert.set_shell(work, k, shell)
            elif edit[0] == "move":
                s, e, d = int(edit[1]), int(edit[2]), int(edit[3])
                if 0 <= s < e <= len(work.blocks) and 0 <= d <= len(work.blocks):
                    anchors.append({
                        "type": "move",
                        "start": _block_anchor(work.blocks, s),
                        "end": _block_anchor(work.blocks, e) if e < len(work.blocks) else None,
                        "dest": _block_anchor(work.blocks, d) if d < len(work.blocks) else None,
                    })
                    convert.move_section(work, s, e, d)
            else:
                s, e, text = int(edit[0]), int(edit[1]), str(edit[2])
                exact = len(edit) > 3
                if 0 <= s <= e <= len(work.blocks):
                    anchors.append({
                        "type": "text",
                        "start": _block_anchor(work.blocks, s) if s < len(work.blocks) else None,
                        "prev": _block_anchor(work.blocks, s - 1) if s > 0 else None,
                        "end": _block_anchor(work.blocks, e) if e < len(work.blocks) else None,
                        "span": e - s,
                        "text": text,
                        "exact": exact,
                    })
                    convert.edit_section(work, s, e, text, _images(), exact=exact)
        except (TypeError, ValueError, IndexError):
            stopped = True
            break
    if cache is not None:
        cache.update(pristine=pristine_blocks, edits=[tuple(edit) for edit in edits], work=work, anchors=anchors,
                     stopped=stopped)
    return list(anchors)


def build_anchors(book, pristine_blocks, rows, edits, editor_at, cache=None):
    """Construye las anclas de contenido que permiten trasladar la revisión si otra versión cambia el número de
    bloques. cache: ver _edit_anchors."""
    if not book or not pristine_blocks:
        return {}
    edit_anchors = _edit_anchors(book, pristine_blocks, edits or [], cache)
    row_anchors = {}
    for item in rows or ():
        if str(item).isdigit():
            k = int(item)
            if 0 <= k < len(book.blocks):
                orig = pristine_blocks[k] if (not edits and k < len(pristine_blocks)) else None
                row_anchors[str(item)] = _block_anchor(book.blocks, k, orig=orig)
    at_anchor = (_block_anchor(book.blocks, editor_at)
                 if isinstance(editor_at, int) and not isinstance(editor_at, bool) and 0 <= editor_at < len(book.blocks)
                 else None)
    return {"rows": row_anchors, "edits": edit_anchors, "editor_at": at_anchor}


def migrate_by_anchors(state, book):
    """Traslada una revisión guardada con anclas a un análisis nuevo cuyo número de bloques cambió.
    Devuelve el nuevo estado o None si alguna edición no encaja con seguridad (se evita corromper el libro)."""
    anchors = state.get("anchors")
    if not isinstance(anchors, dict) or not isinstance(anchors.get("rows"), dict):
        return None
    work = dataclasses.replace(book, blocks=[dataclasses.replace(b) for b in book.blocks],
                               candidates=list(book.candidates))
    new_edits = []
    for item in anchors.get("edits") or ():
        kind = item.get("type") if isinstance(item, dict) else None
        if kind == "image":
            k = _match_block(work.blocks, item.get("at"))
            if k is None:
                return None
            new_edits.append(["image", k, str(item.get("path") or "")])
        elif kind == "title":
            k = _match_block(work.blocks, item.get("at"))
            if k is None or work.blocks[k].kind != "heading":
                return None
            text = str(item.get("text") or "")
            convert.set_title_html(work, k, text)
            new_edits.append(["title", k, text])
        elif kind == "head":
            k = _match_block(work.blocks, item.get("at"))
            shell = [str(p) for p in (item.get("shell") or ())[:3]]
            if k is None or len(shell) != 3:
                return None
            convert.set_shell(work, k, shell)
            new_edits.append(["head", k, *shell])
        elif kind == "move":
            s = _match_block(work.blocks, item.get("start"))
            e = len(work.blocks) if item.get("end") is None else _match_block(work.blocks, item.get("end"), after=(s or 0) + 1)
            d = len(work.blocks) if item.get("dest") is None else _match_block(work.blocks, item.get("dest"))
            if s is None or e is None or d is None or not (0 <= s < e <= len(work.blocks)) or s <= d < e:
                return None
            convert.move_section(work, s, e, d)
            new_edits.append(["move", s, e, d])
        elif kind == "text":
            start_a, prev_a, end_a = item.get("start"), item.get("prev"), item.get("end")
            s = _match_block(work.blocks, start_a) if start_a else None
            if s is None and prev_a:
                p = _match_block(work.blocks, prev_a)
                s = p + 1 if p is not None else None
            elif s is None and start_a is None and prev_a is None:
                s = 0
            if s is None:
                return None
            if end_a is None:
                e = len(work.blocks)
            elif item.get("span") == 0:
                e = s
            else:
                e = _match_block(work.blocks, end_a, after=s)
                if e is None and item.get("span") == 1 and s < len(work.blocks):
                    e = s + 1
                elif e is None and start_a and start_a.get("kind") == "heading":
                    e = next((i for i in range(s + 1, len(work.blocks)) if work.blocks[i].kind == "heading"),
                             len(work.blocks))
            if e is None or not (0 <= s <= e <= len(work.blocks)):
                return None
            text, exact = str(item.get("text") or ""), bool(item.get("exact"))
            # El análisis nuevo parte párrafos que el viejo unía: si el usuario no los tocó, quedan partidos
            text = convert.split_joined(work, s, e, text)
            convert.edit_section(work, s, e, text, _images(), exact=exact)
            new_edits.append([s, e, text, *([1] if exact else [])])
        else:
            return None
    # Si había ediciones originales y no quedaron ancladas, no fingimos haberlas migrado
    if (state.get("edits") or []) and not new_edits:
        return None
    used, new_rows = set(), {}
    old_rows = state.get("rows") or {}
    row_anchors = anchors.get("rows") or {}
    for old_item, anchor in row_anchors.items():
        if old_item not in old_rows:
            continue
        k = _match_block(work.blocks, anchor, used=used)
        if k is not None:
            used.add(k)
            new_rows[str(k)] = old_rows[old_item]
    if row_anchors and len(new_rows) < max(1, len(row_anchors) // 2):
        return None
    new_at = _match_block(work.blocks, anchors.get("editor_at")) if anchors.get("editor_at") else None
    return {**state, "blocks": len(book.blocks), "edits": new_edits, "rows": new_rows, "editor_at": new_at}
