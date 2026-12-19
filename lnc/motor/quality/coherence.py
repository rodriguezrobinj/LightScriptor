"""Detectores de coherencia y estructura del informe de calidad: borradores, notas huérfanas, duplicados lejanos y separadores."""

import bisect
import re

from lnc.motor.convert.markup import ICON, NOTE, SCENE_BREAK, _letters, _plain
from lnc.motor.convert.memo import _memo

from .model import Issue, _around, _cut


# Marcas de trabajo olvidadas: palabras clave en mayúsculas o etiquetas entre corchetes
_DRAFT_BRACKET = re.compile(r"\[\s*(?:revisar|pendiente|por traducir|tbd|tl\?|¿\?)\s*\]", re.I)
_DRAFT_WORD = re.compile(r"(?<![\w-])(TODO|FIXME|XXX)(?![\w-])")
_WORD_TOKEN = re.compile(r"[^\W\d_]+")

# Separadores escritos como texto plano en un párrafo en vez de un bloque separador
SCENE_TEXT = re.compile(r"(?:(?:-\s*){3,}|(?:[—–―─]\s*)+|(?:=\s*){3,}|(?:~\s*){3,})")

# Llamadas a nota al pie y definiciones correspondientes dentro de un capítulo
_ORPHAN_FAST = re.compile(r"\[[1-9]\d?\]|[¹²³⁴⁵⁶⁷⁸⁹†‡]")
_CALL_BRACKET = re.compile(r"\[([1-9]\d?)\]")
_CALL_SUP = re.compile(r"(?<![\w-])([^\W\d_]{2,})([¹²³⁴⁵⁶⁷⁸⁹][¹²³⁴⁵⁶⁷⁸⁹⁰]?)(?![¹²³⁴⁵⁶⁷⁸⁹⁰\w])")
_CALL_DAGGER = re.compile(r"([†‡])")
_SUP_TO_ASCII = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
# Unidades métricas frecuentes con ² o ³ («100 m²», «5 km²», «2 cm³»): no son llamadas a nota
_METRIC_UNITS = frozenset("cm km mm dm hm dam ft yd mi px".split())
# Definición de nota al principio de un párrafo: «[1]», «1.», «1)», «¹», «†», «‡»
_DEF_BRACKET = re.compile(r"^\[([1-9]\d?)\]")
_DEF_NUMBER = re.compile(r"^([1-9]\d?)[.)]\s")
_DEF_SUP = re.compile(r"^([¹²³⁴⁵⁶⁷⁸⁹][¹²³⁴⁵⁶⁷⁸⁹⁰]?)")
_DEF_DAGGER = re.compile(r"^([†‡])")


def _todo_in_all_caps(text, start, end):
    """True si «TODO» forma parte de un grito o cartel en mayúsculas (en español es la palabra «todo»)."""
    if text[end:end + 1] == ":":
        return False
    words = _WORD_TOKEN.findall(text)
    if len(words) > 1 and text.isupper():
        return True
    prev = re.search(r"([^\W\d_]{2,})\W*$", text[:start])
    if prev and prev[1].isupper():
        return True
    nxt = re.match(r"\W*([^\W\d_]{2,})", text[end:])
    if nxt and nxt[1].isupper():
        return True
    return False


@_memo
def _draft_scan(text):
    """Encuentra marcas de borrador olvidadas en un párrafo: ((marca, inicio, fin), ...).
    Memoizado por texto y compartido en REPORT_MEMOS."""
    if "[" not in text and "TODO" not in text and "FIXME" not in text and "XXX" not in text:
        return ()
    found = []
    seen = set()
    if "[" in text:
        for m in _DRAFT_BRACKET.finditer(text):
            raw = m[0]
            if raw not in seen:
                seen.add(raw)
                found.append((raw, m.start(), m.end()))
    if "TODO" in text or "FIXME" in text or "XXX" in text:
        for m in _DRAFT_WORD.finditer(text):
            raw = m[1]
            if raw == "TODO" and _todo_in_all_caps(text, m.start(), m.end()):
                continue
            if raw not in seen:
                seen.add(raw)
                found.append((raw, m.start(), m.end()))
    return tuple(found)


def check_draft(ctx, k, b, text):
    """Aviso por nota de trabajo olvidada (TODO, FIXME, XXX, [revisar], [pendiente]…) en el párrafo."""
    hits = _draft_scan(text)
    if not hits:
        return []
    return [
        Issue(
            "draft", k, b.page, "Revisar", "Nota de trabajo olvidada",
            f"Aparece «{raw}», que parece una marca provisional de traducción o revisión sin quitar.",
            "Revísalo y quita la marca con «Editar texto…» (tecla E).",
            _around(text, start, end), "", None, raw, confidence="high",
        )
        for raw, start, end in hits
    ]


def check_scene_text(ctx, k, b, text):
    """Aviso cuando un párrafo es solo un separador escrito como texto («---», «—», «= = =», «~ ~ ~»)."""
    if not text or len(text) > 40 or text[0] not in "-—–―─=~":
        return []
    if b.align.startswith("table") or ICON.search(b.html) or NOTE.search(b.html):
        return []
    if not SCENE_TEXT.fullmatch(text):
        return []
    return [Issue(
        "scene-text", k, b.page, "Menor", "Separador escrito como texto",
        f"«{text}» parece un separador de escena escrito como texto normal en vez de un separador del libro.",
        "Convertirlo en separador «* * *».",
        text, "* * *", (k, k + 1, "* * *"), text, confidence="high",
    )]


def _chapter_ranges(book, chapters=None):
    """Rangos (inicio, fin) de cada capítulo activo (chapters; por defecto book.candidates), con el bloque inicial
    si hay texto antes."""
    n = len(book.blocks)
    bounds = sorted(i for i in set(book.candidates if chapters is None else chapters) if 0 <= i < n)
    if not bounds:
        return [(0, n)] if n else []
    ranges = []
    if bounds[0] > 0:
        ranges.append((0, bounds[0]))
    for a, b in zip(bounds, bounds[1:] + [n]):
        ranges.append((a, b))
    return ranges


def _note_calls(text):
    """Llamadas a nota encontradas en un párrafo: [(texto_estable, clave_normalizada, inicio)]."""
    if not _ORPHAN_FAST.search(text):
        return []
    found = []
    seen = set()
    if "[" in text:
        for m in _CALL_BRACKET.finditer(text):
            # Al inicio del párrafo es la propia nota o una lista numerada, no una llamada
            if m.start() == 0:
                continue
            key = m[1]
            if key not in seen:
                seen.add(key)
                found.append((m[0], key, m.start()))
    for m in _CALL_SUP.finditer(text):
        word, sup = m[1], m[2]
        if word.lower() in _METRIC_UNITS:
            continue
        key = sup.translate(_SUP_TO_ASCII)
        if key not in seen:
            seen.add(key)
            found.append((m[0], key, m.start()))
    if ("†" in text or "‡" in text) and any(c.isalpha() for c in text):
        for m in _CALL_DAGGER.finditer(text):
            if m.start() == 0:
                continue
            key = m[1]
            if key not in seen:
                seen.add(key)
                found.append((key, key, m.start()))
    return found


def _note_definition_key(text):
    """Clave de nota que define un párrafo si empieza por «[1]», «1.», «¹», «†» o «‡»; None si no."""
    if not text:
        return None
    c = text[0]
    if c == "[" and (m := _DEF_BRACKET.match(text)):
        return m[1]
    if c.isdigit() and (m := _DEF_NUMBER.match(text)):
        return m[1]
    if c in "¹²³⁴⁵⁶⁷⁸⁹" and (m := _DEF_SUP.match(text)):
        return m[1].translate(_SUP_TO_ASCII)
    if c in "†‡" and (m := _DEF_DAGGER.match(text)):
        return m[1]
    return None


def check_orphan_notes(ctx, chapters=None):
    """Avisos de llamadas a nota sin su nota correspondiente dentro del mismo capítulo."""
    blocks = ctx.blocks
    found = []
    for start, end in _chapter_ranges(ctx.book, chapters):
        candidates = []
        for k in range(start, end):
            b = blocks[k]
            if b.kind != "p" or not b.keep or b.align.startswith(("frame", "table")):
                continue
            if NOTE.search(b.html):
                continue
            text = _plain(b).strip()
            calls = _note_calls(text)
            if calls:
                candidates.append((k, b, text, calls))
        if not candidates:
            continue
        # Solo busca definiciones en los capítulos que realmente tienen alguna llamada candidata
        defined = set()
        for k in range(start, end):
            b = blocks[k]
            if b.kind != "p" or not b.keep:
                continue
            key = _note_definition_key(_plain(b).strip())
            if key is not None:
                defined.add(key)
        for k, b, text, calls in candidates:
            for raw, key, pos in calls:
                if key in defined:
                    continue
                found.append(Issue(
                    "orphan-note", k, b.page, "Revisar", "Llamada a nota sin nota",
                    f"Aparece «{raw}» como llamada a nota, pero en este capítulo no hay ninguna nota con esa marca.",
                    "Comprueba en el original si falta la nota al pie o si la marca sobra con «Editar texto…» (tecla E).",
                    _around(text, pos, pos + len(raw)), "", None, raw, confidence="medium",
                ))
    return found


def check_duplicate_far(ctx, chapters=None):
    """Avisos de párrafos largos (≥ 80 letras) repetidos exactamente en un capítulo distinto."""
    blocks = ctx.blocks
    bounds = sorted(i for i in set(ctx.book.candidates if chapters is None else chapters) if 0 <= i < len(blocks))
    seen = {}
    found = []
    for k, b in enumerate(blocks):
        if b.kind != "p" or not b.keep or b.align.startswith(("frame", "table")):
            continue
        norm = " ".join(_plain(b).split())
        if len(norm) < 80:
            continue
        chap = bisect.bisect_right(bounds, k)
        first = seen.get(norm)
        if first is None:
            seen[norm] = (k, chap, b.page)
            continue
        if first[1] != chap and k not in ctx.duplicate_blocks and _letters(norm) >= 80:
            found.append(Issue(
                "duplicate-far", k, b.page, "Revisar", "Párrafo repetido en otro capítulo",
                f"Este párrafo es idéntico a otro de un capítulo anterior (página {first[2]}): "
                "puede haberse pegado dos veces.",
                "Compara ambos capítulos y quita la copia con «Editar texto…» (tecla E).",
                _cut(norm), "", None, norm[:60], confidence="high",
            ))
    return found


def _is_separator(b):
    """True si el bloque b actúa como separador de escena (break sin subtítulo o párrafo SCENE_BREAK)."""
    if not b.keep:
        return False
    if b.kind == "break":
        return not b.title
    if b.kind == "p" and not ICON.search(b.html) and not NOTE.search(b.html):
        text = _plain(b).strip()
        return bool(text) and len(text) <= 40 and bool(SCENE_BREAK.fullmatch(text))
    return False


def _plain_separator(b):
    """True si el separador b es solo texto («* * *», «☆»): sin imagen, sin <hr> y no leído de un EPUB."""
    return not b.image and b.tag != "hr" and not b.src


def check_scene_breaks(ctx, chapters=None):
    """Avisos de separadores de escena sobrantes: pegados a un título de capítulo, al final del libro o dos seguidos."""
    blocks = ctx.blocks
    chapters = set(ctx.book.candidates if chapters is None else chapters)
    # Secuencia sin descartados ni imágenes solo para detectar dos separadores seguidos sin texto entre medias
    sig = []
    for k, b in enumerate(blocks):
        if not b.keep or b.kind == "image":
            continue
        if _is_separator(b):
            sig.append((k, "sep"))
        elif b.kind == "heading":
            sig.append((k, "head"))
        elif b.kind == "p" and _plain(b).strip():
            sig.append((k, "text"))
    prev_sep = {k: sig[idx - 1][0] for idx, (k, role) in enumerate(sig)
                if role == "sep" and idx > 0 and sig[idx - 1][1] == "sep"}
    doubled_sep = set(prev_sep)
    last_kept = next((k for k in range(len(blocks) - 1, -1, -1) if blocks[k].keep), -1)
    found = []
    for k, b in enumerate(blocks):
        if not _is_separator(b):
            continue
        if k in doubled_sep:
            why = "Hay dos separadores de escena seguidos sin texto entre medias."
        elif k > 0 and blocks[k - 1].kind == "heading" and blocks[k - 1].keep and (k - 1) in chapters:
            why = "Hay un separador de escena justo tras un título de capítulo: ahí no separa ninguna escena."
        elif k == last_kept:
            why = "Hay un separador de escena al final del libro, sin texto detrás."
        elif k + 1 < len(blocks) and blocks[k + 1].kind == "heading" and blocks[k + 1].keep and (k + 1) in chapters:
            why = "Hay un separador de escena justo antes del siguiente capítulo: el capítulo nuevo ya cambia de escena."
        else:
            continue
        label = _plain(b).strip() or "* * *"
        # Dos adornos distintos seguidos («⌘» y «◇ ◇ ◇») pueden ser a propósito, y una imagen, un <hr> o el
        # separador de un EPUB de entrada pueden ser adornos del original: aviso sin arreglo
        sure = _plain_separator(b) and (k not in doubled_sep or (
            _plain_separator(blocks[prev_sep[k]]) and label == (_plain(blocks[prev_sep[k]]).strip() or "* * *")))
        found.append(Issue(
            "scene-break", k, b.page, "Menor", "Separador de escena sobrante",
            why, "Quitarlo." if sure else "Comprobar si sobra uno.", label, "",
            (k, k + 1, "") if sure else None, label, confidence="high" if sure else "medium",
        ))
    return found
