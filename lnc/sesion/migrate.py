"""Anclas de contenido y migración resiliente de revisiones .lnepub.json cuando cambia el análisis."""

from collections import defaultdict
import copy
import dataclasses
import difflib
import hashlib
import time

from lnc.motor import convert
from lnc.util.sidefiles import images as _images

WINDOW = 4      # páginas alrededor de la del ancla donde se busca; fuera, solo un texto idéntico
FUZZY_MIN = 30  # letras para aceptar un párrafo parecido y no igual: «—¿Eh?» o «…» se repiten por todo el libro
CLOSE = 0.03    # dos candidatos a menos de esta puntuación: ambiguo, mejor no trasladar que caer en el otro


def _norm(text):
    return " ".join(str(text or "").split()).casefold()


def _paragraph_hash(normalized):
    """Longitud y huella, sin guardar otra copia del párrafo completo en la revisión."""
    return [len(normalized), hashlib.blake2s(normalized.encode("utf-8"), digest_size=16).hexdigest()]


def _prose_hash(blocks, start, end):
    """Huella común a un párrafo y sus fragmentos, para detectar prosa ajena al tramo."""
    return _paragraph_hash(_norm(" ".join(convert._plain(b) for b in blocks[start:end] if b.kind == "p")))


def _ctx(blocks, k):
    """El principio del bloque anterior: distingue una línea corta repetida de sus gemelas."""
    return _norm(convert._plain(blocks[k - 1])[:80]) if k > 0 and blocks[k - 1].kind != "image" else ""


def _block_anchor(blocks, k, orig=None):
    """Huella ligera del bloque k (tipo, página, texto o clave de imagen y lo que tiene delante) para
    reencontrarlo en otro análisis."""
    block = blocks[k]
    if block.kind == "image":
        key = convert.image_key(block.image) if block.image else ""
        out = {"kind": "image", "page": block.page, "key": key}
        if orig is not None and orig.kind == "image" and orig.image:
            orig_key = convert.image_key(orig.image)
            if orig_key and orig_key != key:
                out["orig"] = orig_key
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
        wanted = {k for k in (anchor.get("key"), anchor.get("orig")) if k}
        if not wanted or not block.image or convert.image_key(block.image) not in wanted:
            return None
        score = 1.0 - min(0.25, dist * 0.02)
    elif kind == "break":
        if dist > 2:
            return None
        score = 1.0 - dist * 0.2
        wanted = _norm(anchor.get("text"))
        if wanted and _norm(convert._plain(block)[:160]) == wanted:
            score += 0.05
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


class _AnchorIndex:
    """Las filas comparten el índice. Una corrección de igual longitud solo cambia su tramo."""

    def __init__(self, blocks):
        self.exact = defaultdict(set)
        self.pages = defaultdict(set)
        self.blocks = blocks
        for i, block in enumerate(blocks):
            self._index(i, block, True)

    def _index(self, i, block, add):
        if block.kind == "image":
            key = convert.image_key(block.image) if block.image else ""
        else:
            key = _norm(convert._plain(block)[:160]) if block.kind != "break" else ""
        for bucket in (self.exact[block.kind, key], self.pages[block.kind, block.page]):
            if add:
                bucket.add(i)
            else:
                bucket.discard(i)

    def update(self, blocks, start, end):
        if len(blocks) != len(self.blocks):
            self.__init__(blocks)
            return
        for i in range(start, end):
            self._index(i, self.blocks[i], False)
            self._index(i, blocks[i], True)
        self.blocks = blocks

    def candidates(self, anchor, targets, fuzzy):
        kind = anchor["kind"]
        if fuzzy or kind == "break":
            page = int(anchor.get("page") or 0)
            return (i for p in range(page - WINDOW, page + WINDOW + 1) for i in self.pages.get((kind, p), ()))
        keys = {k for k in (anchor.get("key"), anchor.get("orig")) if k} if kind == "image" else set(targets)
        return (i for key in keys for i in self.exact.get((kind, key), ()))

    def match(self, anchor, used=None, after=0, end=None):
        return _match_block(self.blocks, anchor, used, after, self, end)


def _match_block(blocks, anchor, used=None, after=0, index=None, end=None):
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
        indices = index.candidates(anchor, targets, fuzzy) if index else range(after, len(blocks))
        scores = sorted(((s, i) for i in indices if i >= after and (end is None or i < end) and i not in used
                         for s in [_score(blocks, i, anchor, targets, near, fuzzy)] if s is not None and s >= least),
                        reverse=True)
        if scores:
            if len(scores) > 1 and scores[0][0] - scores[1][0] < CLOSE:
                return None
            return scores[0][1]
    return None


def _follows(cache, pristine_blocks, edits):
    """El libro de trabajo de cache es el de estos cambios o el de los primeros de ellos."""
    return (bool(cache) and cache.get("pristine") is pristine_blocks and len(cache["edits"]) <= len(edits)
            and all(old == tuple(new) for old, new in zip(cache["edits"], edits)))


def advance_anchors(book, pristine_blocks, edits, cache, seconds=0.1):
    """Adelanta en cache las anclas que faltan durante unos seconds; True si quedan más. «Reemplazar todo» deja miles
    de cambios de una vez: hechos de golpe en el autoguardado, paraban la ventana más de 2 s."""
    if not (book and pristine_blocks):
        return False
    done, end = len(cache["edits"]) if _follows(cache, pristine_blocks, edits) else 0, time.monotonic() + seconds
    while done < len(edits):
        done = min(done + 50, len(edits))
        _edit_anchors(book, pristine_blocks, edits[:done], cache)
        if time.monotonic() >= end:
            break
    return done < len(edits)


def _edit_anchors(book, pristine_blocks, edits, cache, replaced=None):
    """Anclas de cada cambio, contadas sobre el libro tal como lo dejó el anterior. cache (un dict del que llama)
    guarda el libro de trabajo: si solo se añadieron cambios desde la última vez, se aplican solo esos; así el
    autoguardado no rehace todo el libro cada pocos segundos."""
    if _follows(cache, pristine_blocks, edits):
        work, anchors, stopped = cache["work"], cache["anchors"], cache["stopped"]
        start = len(cache["edits"])
        cache.clear()  # vuelve entera al acabar: con una imagen bloqueada a mitad, el libro y las anclas no casaban
    elif not edits:  # nada que rehacer: copiar los párrafos de 3000 páginas paraba la ventana 2 s al abrir
        if cache is not None:
            cache.clear()
            cache["work"] = dataclasses.replace(book, blocks=pristine_blocks)
        return []
    else:
        work = dataclasses.replace(book, blocks=[copy.copy(b) for b in pristine_blocks],
                                   candidates=list(book.candidates))
        anchors, stopped, start = [], False, 0
    for edit in () if stopped else edits[start:]:
        try:
            if edit[0] == "image":
                k, path = int(edit[1]), str(edit[2])
                if 0 <= k < len(work.blocks):
                    anchors.append({"type": "image", "at": _block_anchor(work.blocks, k), "path": path})
                    # Se recuerda la clave de la imagen original: resiste dataclasses.replace al alinearla.
                    if replaced is not None and work.blocks[k].kind == "image" and work.blocks[k].image:
                        replaced.add(convert.image_key(work.blocks[k].image))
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
                    # Los índices de [Ilustración N]/[Separador N] y subtítulos internos se guardan para validar el tramo.
                    objects = {str(i): _block_anchor(work.blocks, i) for i in range(s, e)
                               if work.blocks[i].kind in ("image", "break")
                               or (i > s and work.blocks[i].kind == "heading")}
                    anchors[-1]["objects"] = objects
                    if e - s > 1:
                        anchors[-1]["prose_hash"] = _prose_hash(work.blocks, s, e)
                    if e == s + 1 and work.blocks[s].kind == "p":
                        plain = convert._plain(work.blocks[s])
                        if len(plain) >= 160:
                            anchors[-1]["paragraph_hash"] = _paragraph_hash(_norm(plain))
                    convert.edit_section(work, s, e, text, _images(), exact=exact)
        except (TypeError, ValueError, IndexError):
            stopped = True
            break
    if cache is not None:
        cache.update(pristine=pristine_blocks, edits=[tuple(edit) for edit in edits], work=work, anchors=anchors,
                     stopped=stopped)
    return list(anchors)


def build_anchors(book, pristine_blocks, rows, edits, editor_at, cache=None):
    """Anclas para trasladar la revisión si otra versión cambia los bloques. cache: ver _edit_anchors."""
    if not book or not pristine_blocks:
        return {}
    work_cache = {} if cache is None else cache
    edit_anchors = _edit_anchors(book, pristine_blocks, edits or [], work_cache)
    work_blocks = work_cache["work"].blocks

    def _orig_for(k):
        if book.blocks[k].kind == "image":
            return work_blocks[k] if k < len(work_blocks) and work_blocks[k].kind == "image" else None
        return pristine_blocks[k] if (not edits and k < len(pristine_blocks)) else None

    row_anchors = {}
    for item in rows or ():
        if str(item).isdigit():
            k = int(item)
            if 0 <= k < len(book.blocks):
                row_anchors[str(item)] = _block_anchor(book.blocks, k, orig=_orig_for(k))
    at_anchor = (_block_anchor(book.blocks, editor_at, orig=_orig_for(editor_at))
                 if isinstance(editor_at, int) and not isinstance(editor_at, bool) and 0 <= editor_at < len(book.blocks)
                 else None)
    return {"rows": row_anchors, "edits": edit_anchors, "editor_at": at_anchor}


def _same_edit_anchors(current, saved):
    """Compara anclas de edición tolerando revisiones de master sin clave 'objects'."""
    if not isinstance(saved, list) or len(current) != len(saved):
        return False
    for cur, sav in zip(current, saved):
        if not isinstance(sav, dict):
            return False
        probe = cur.copy()
        for field in ("objects", "paragraph_hash", "prose_hash"):
            if field not in sav:
                probe.pop(field, None)
        if probe != sav:
            return False
        if "objects" not in sav and cur.get("objects"):
            # En master solo acreditan los objetos las marcas y los títulos del texto editado.
            lines = sav["text"].splitlines()
            heads = _edited_heading_texts(lines)
            tokens = {m[2]: "image" if m[1] == "Ilustración" else "break"
                      for line in lines if (m := convert.object_match(line)) and m.re is convert.TOKEN}
            for pos, anchor in cur["objects"].items():
                if anchor["kind"] == "heading":
                    if _norm(anchor["text"]) not in heads:
                        return False
                elif tokens.get(pos) != anchor["kind"]:
                    return False
    return True


def anchors_match(state, book):
    """Comprueba los índices antes de usarlos, incluso cuando el recuento de bloques coincide."""
    anchors = state.get("anchors")
    if not anchors:
        return True  # revisión antigua
    if not isinstance(anchors, dict) or not isinstance(anchors.get("rows"), dict):
        return False
    blocks = book.blocks
    replaced = set()
    if anchors.get("edits"):
        # Cada cambio se ancló antes de aplicarlo. Las filas y el cursor se guardaron después del último.
        cache = {}
        if not _same_edit_anchors(_edit_anchors(book, blocks, state.get("edits") or [], cache, replaced),
                                  anchors["edits"]):
            return False
        blocks = cache["work"].blocks

    def matches(k, anchor):
        if not isinstance(k, int) or isinstance(k, bool) or not 0 <= k < len(blocks) or not isinstance(anchor, dict):
            return False
        actual = _block_anchor(blocks, k)
        if actual["kind"] == "image" and actual.get("key") in replaced:
            # El cambio ya comprobó la imagen original. La fila lleva la clave de su reemplazo.
            actual["key"] = anchor.get("key")
        return all(actual.get(field) == value for field, value in anchor.items() if field != "orig")

    if anchors.get("editor_at") and not matches(state.get("editor_at"), anchors["editor_at"]):
        return False
    return all(item.isdigit() and matches(int(item), anchor) for item, anchor in anchors["rows"].items())


def _identical_object_in_section(index, anchor, kind, used, start, end, after_pos):
    """Desempata separadores o imágenes idénticas en contenido dentro del mismo tramo, en orden de lectura."""
    page = int(anchor.get("page") or 0)
    wanted_keys = {k for k in (anchor.get("key"), anchor.get("orig")) if k}
    wanted_text = _norm(anchor.get("text"))
    cands = []
    for j in range(start, end):
        if j in used or index.blocks[j].kind != kind:
            continue
        blk = index.blocks[j]
        if kind == "break":
            if abs(blk.page - page) <= 2 and (not wanted_text or _norm(convert._plain(blk)[:160]) == wanted_text):
                cands.append(j)
        elif blk.image and convert.image_key(blk.image) in wanted_keys:
            cands.append(j)
    if not cands:
        return None
    sigs = {(index.blocks[j].kind, index.blocks[j].html, index.blocks[j].image) for j in cands}
    if len(sigs) != 1:
        return None  # contenido distinto: no arriesgar un intercambio silencioso
    return next((j for j in cands if j >= after_pos), cands[0])


def _edited_heading_texts(lines):
    """Textos normalizados de encabezados presentes en el texto editado (soporte para revisiones de master)."""
    found = set()
    for raw in lines:
        line = raw.strip()
        if line.startswith("# ") and line[2:].strip():
            found.add(_norm(convert._unhtml(convert._inline(line[2:].strip()))[:160]))
        elif (m := convert.OPENING.match(line)) and m[1].lower() in convert.HEADING_TAGS:
            body = line[m.end():].strip()
            if body:
                found.add(_norm(convert._unhtml(convert._inline(body))[:160]))
    return found


def _remap_objects(index, item, old_start, start, end):
    """Solo cambia marcas del editor, conservando la alineación y el texto literal."""
    objects = item.get("objects", {})
    if not isinstance(objects, dict) or not isinstance(item.get("text"), str):
        return None
    lines = item["text"].splitlines(keepends=True)
    used, mapped, last_pos = set(), set(), start
    for pos, line in enumerate(lines):
        token = convert.object_match(line)
        if not token or token.re is not convert.TOKEN:
            continue
        old = int(token[2])
        kind = "image" if token[1] == "Ilustración" else "break"
        anchor = objects.get(str(old))
        if anchor:
            k = index.match(anchor, used, start, end)
            if k is None:
                k = _identical_object_in_section(index, anchor, kind, used, start, end, last_pos)
        elif "objects" not in item and item.get("span") == end - start:
            # Revisiones antiguas sin anclas de objeto: solo un desplazamiento uniforme.
            k = start + old - old_start
        else:
            return None
        if k is None or not start <= k < end or k in used or index.blocks[k].kind != kind:
            return None
        used.add(k)
        mapped.add(str(old))
        last_pos = k + 1
        lines[pos] = line.replace(token[0], f"[{token[1]} {k}]", 1)
    # Un párrafo puede haberse convertido en título sin que cambie el tamaño del tramo.
    for pos, anchor in objects.items():
        if pos not in mapped and isinstance(anchor, dict):
            k = index.match(anchor, used, start, end)
            if k is not None:
                used.add(k)
    legacy_heads = _edited_heading_texts(lines) if "objects" not in item else set()
    for k in range(start + 1, end):
        blk = index.blocks[k]
        if blk.kind in ("heading", "image", "break") and k not in used:
            if blk.kind == "heading" and _norm(convert._plain(blk)[:160]) in legacy_heads:
                continue
            return None
    return "".join(lines)


def _split_paragraph(index, item, start):
    """Reconstruye un párrafo partido solo cuando el texto respalda la ampliación."""
    anchor = item.get("start")
    if not isinstance(anchor, dict) or anchor.get("kind") != "p":
        return None
    blocks = index.blocks
    if start is None:
        prev = item.get("prev")
        pos = index.match(prev) if prev else -1
        if pos is None:
            return None
        start = pos + 1
    raw = anchor["text"]
    target, truncated = _norm(raw), len(raw) >= 160
    if not target or start >= len(blocks) or blocks[start].kind != "p":
        return None
    joined = _norm(convert._plain(blocks[start]))
    end = start + 1
    if truncated and (signature := item.get("paragraph_hash")):
        # La corrección puede afectar al último fragmento. Se compara el original, no la corrección.
        pieces, size = [joined], len(joined)
        while size < signature[0] and end < len(blocks) and blocks[end].kind == "p":
            piece = _norm(convert._plain(blocks[end]))
            pieces.append(piece)
            size += 1 + len(piece)
            end += 1
        if end > start + 1 and _paragraph_hash(" ".join(pieces)) == signature:
            return start, end
        return None
    while len(joined) < len(target) and target.startswith(joined + " ") and end < len(blocks):
        if blocks[end].kind != "p":
            return None
        joined += " " + _norm(convert._plain(blocks[end]))
        end += 1
    if joined != target and not (truncated and joined.startswith(target)):
        return None
    if truncated:
        # El primer fragmento solo ya puede agotar los 160 caracteres del ancla de master.
        limit = index.match(item["end"], after=end) if item.get("end") else len(blocks)
        if limit and end < limit and all(b.kind == "p" for b in blocks[end:limit]):
            tail = " ".join(_norm(convert._plain(b)) for b in blocks[end:limit])
            edited = _norm(convert._unhtml(convert._inline(item["text"])))
            if tail and edited.endswith(" " + tail):
                end = limit
    return (start, end) if end > start + 1 else None


def migrate_by_anchors(state, book):
    """Traslada una revisión guardada con anclas a un análisis nuevo cuyos bloques cambiaron.
    Devuelve el nuevo estado o None si alguna edición no encaja con seguridad (se evita corromper el libro)."""
    anchors = state.get("anchors")
    if not isinstance(anchors, dict) or not isinstance(anchors.get("rows"), dict):
        return None
    work = dataclasses.replace(book, blocks=[dataclasses.replace(b) for b in book.blocks],
                               candidates=list(book.candidates))
    new_edits, replaced_keys = [], set()
    index = _AnchorIndex(work.blocks)
    original_edits = state.get("edits") or []
    if len(original_edits) != len(anchors.get("edits") or []):
        return None
    for original, item in zip(original_edits, anchors.get("edits") or ()):
        kind = item.get("type") if isinstance(item, dict) else None
        if kind == "image":
            k = index.match(item.get("at"))
            if k is None:
                return None
            if work.blocks[k].kind == "image" and work.blocks[k].image:
                replaced_keys.add(convert.image_key(work.blocks[k].image))
            new_edits.append(["image", k, str(item.get("path") or "")])
        elif kind == "title":
            k = index.match(item.get("at"))
            if k is None or work.blocks[k].kind != "heading":
                return None
            text = str(item.get("text") or "")
            convert.set_title_html(work, k, text)
            index.update(work.blocks, k, k + 1)
            new_edits.append(["title", k, text])
        elif kind == "head":
            k = index.match(item.get("at"))
            shell = [str(p) for p in (item.get("shell") or ())[:3]]
            if k is None or len(shell) != 3:
                return None
            convert.set_shell(work, k, shell)
            index.update(work.blocks, k, k + 1)
            new_edits.append(["head", k, *shell])
        elif kind == "move":
            s = index.match(item.get("start"))
            e = len(work.blocks) if item.get("end") is None else index.match(item.get("end"), after=(s or 0) + 1)
            d = len(work.blocks) if item.get("dest") is None else index.match(item.get("dest"))
            if s is None or e is None or d is None or not (0 <= s < e <= len(work.blocks)) or s <= d < e:
                return None
            convert.move_section(work, s, e, d)
            index = _AnchorIndex(work.blocks)
            new_edits.append(["move", s, e, d])
        elif kind == "text":
            start_a, prev_a, end_a = item.get("start"), item.get("prev"), item.get("end")
            s = index.match(start_a) if start_a else None
            split = _split_paragraph(index, item, s) if item.get("span") == 1 else None
            if split:
                s = split[0]
            elif s is None and start_a and item.get("span") == 1:
                return None  # un vecino solo no autoriza sobrescribir otro párrafo
            if s is None and prev_a:
                p = index.match(prev_a)
                s = p + 1 if p is not None else None
            elif s is None and start_a is None and prev_a is None:
                s = 0
            if s is None:
                return None
            if split:
                e = split[1]
            elif item.get("span") == 0:
                e = s
            elif item.get("span") == 1 and s < len(work.blocks):
                e = s + 1
            elif end_a is None:
                e = len(work.blocks)
            else:
                e = index.match(end_a, after=s)
                if e is None and isinstance(start_a, dict) and start_a.get("kind") == "heading":
                    cands = set(work.candidates)
                    e = next((i for i in range(s + 1, len(work.blocks))
                              if work.blocks[i].kind == "heading" and (i in cands if s in cands else True)),
                             len(work.blocks))
            if e is None or not (0 <= s <= e <= len(work.blocks)):
                return None
            text = _remap_objects(index, item, int(original[0]), s, e)
            if text is None:
                return None
            exact = bool(item.get("exact"))
            # El análisis nuevo parte párrafos que el viejo unía: si el usuario no los tocó, quedan partidos
            split_text = convert.split_joined(work, s, e, text)
            span = item.get("span", int(original[1]) - int(original[0]))
            if span > 1:
                if signature := item.get("prose_hash"):
                    if _prose_hash(work.blocks, s, e) != signature:
                        return None
                else:
                    # Sin la huella, solo amplían el tramo las líneas que se han podido dividir literalmente.
                    split_lines = sum(bool(line.strip()) for line in split_text.splitlines())
                    old_lines = sum(bool(line.strip()) for line in text.splitlines())
                    if e - s > span + split_lines - old_lines:
                        return None
            text = split_text
            convert.edit_section(work, s, e, text, _images(), exact=exact)
            index.update(work.blocks, s, e)
            new_edits.append([s, e, text, *([1] if exact else [])])
        else:
            return None
    def _match_row(anchor, used_set=None):
        k = index.match(anchor, used=used_set)
        if (k is None and isinstance(anchor, dict) and anchor.get("kind") == "image"
                and not anchor.get("orig") and replaced_keys):
            # Revisiones antiguas donde el ancla de fila solo guardó la clave de la imagen reemplazada.
            page = int(anchor.get("page") or 0)
            cands = [i for i, blk in enumerate(work.blocks)
                     if (used_set is None or i not in used_set) and blk.kind == "image" and blk.image
                     and convert.image_key(blk.image) in replaced_keys and abs(blk.page - page) <= WINDOW]
            if len(cands) == 1:
                return cands[0]
            same_page = [i for i in cands if work.blocks[i].page == page]
            if len(same_page) == 1:
                return same_page[0]
        return k

    used, new_rows, positions = set(), {}, {}
    old_rows = state.get("rows") or {}
    row_anchors = anchors.get("rows") or {}
    for old_item, anchor in row_anchors.items():
        if old_item not in old_rows:
            continue
        k = _match_row(anchor, used_set=used)
        if k and k not in work.candidates and k - 1 in work.candidates and k - 1 not in used \
                and work.blocks[k].src[:1] == work.blocks[k - 1].src[:1] and work.blocks[k - 1].src[1:2] == (-1,):
            k -= 1  # EPUB: el capítulo lo abre ahora el nombre del índice, puesto delante del título de la página
        if k is not None:
            used.add(k)
            new_rows[str(k)] = old_rows[old_item]
            positions[old_item] = k
    if row_anchors and len(new_rows) < max(1, len(row_anchors) // 2):
        return None
    new_at = _match_row(anchors.get("editor_at")) if anchors.get("editor_at") else None
    cover = state.get("cover")
    if isinstance(cover, (list, tuple)) and len(cover) == 2 and cover[0] == "image":
        # por la image_key de la lámina, o por su sitio en las revisiones de antes
        item = str(cover[1]) if isinstance(cover[1], int) else next(
            (item for item, a in row_anchors.items() if cover[1] in (a.get("key"), a.get("orig"))), None)
        k = positions.get(item)
        if k is not None and work.blocks[k].kind == "image" and work.blocks[k].image:
            state = {**state, "cover": ["image", convert.image_key(work.blocks[k].image)]}
        elif isinstance(cover[1], int):
            state = {**state, "cover": None}
    return {**state, "blocks": len(book.blocks), "edits": new_edits, "rows": new_rows, "editor_at": new_at,
            "anchors": build_anchors(work, book.blocks, new_rows, new_edits, new_at)}
