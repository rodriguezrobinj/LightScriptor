"""Detectores de restos de PDF/OCR del informe de calidad: guiones, pegadas, partidas, confusiones, invisibles y homóglifos."""

import collections
import itertools
import os
import re
import unicodedata

from lnc.motor.convert.language import HONORIFICS, proper_names
from lnc.motor.convert.markup import _line, _plain, line_text
from lnc.motor.convert.memo import _memo

from .lexicon import LOANWORDS, _accents, known, words
from .model import Issue, _around
from .spelling import INTERJECTIONS, LAUGH_RE, REPEAT_RE
from .typos import ACCENTS, ENGLISH, SPELLING, _beside_icons, _englishy, _facts


# Palabras funcionales: una de ellas sola no hace sospechosa una palabra partida por un espacio
GLUED_FUNC = (
    "a", "al", "de", "del", "el", "la", "las", "lo", "los", "le", "les",
    "me", "te", "se", "nos", "que", "en", "y", "o", "un", "una", "mi",
    "tu", "su", "por", "con", "sin", "no", "ya",
)
_GLUED_FUNC_SET = frozenset(GLUED_FUNC)
# Solo estas parten bien una palabra pegada desconocida: con «el», «de», «a», «con»… el diccionario
# no trae «elfas», «deluxe», «apelador» o «consanguíneo» y saldrían «el fas», «de luxe», «a pelador»
GLUED_PREFIX = ("del", "al", "me", "te", "se", "lo", "le", "nos")
_GLUED_BY_FIRST = collections.defaultdict(list)
for _f in GLUED_PREFIX:
    _GLUED_BY_FIRST[_f[0]].append(_f)
# Pegados frecuentes que el prefijo de arriba no cubre
GLUED_KNOWN = {
    "através": "a través", "porciento": "por ciento", "aveces": "a veces", "talvez": "tal vez",
    "osea": "o sea", "enserio": "en serio", "derrepente": "de repente", "apesar": "a pesar",
    "porfavor": "por favor", "sinembargo": "sin embargo", "envez": "en vez", "encambio": "en cambio",
}
# Palabras españolas frecuentes: una frase corta sin ninguna y con palabras desconocidas no es español
SPANISH_HINTS = frozenset(
    "el la los las de que y en un una es por con se lo su para al del me te le mi tu no sí si ya yo tú él "
    "ella qué pero como más muy eso esto esta este hay ha he nos les".split()
)

# Palabras ya cubiertas por otros detectores o extranjerismos frecuentes que parten mal en funcional + raíz
_GLUED_SKIP = (
    HONORIFICS | ENGLISH | LOANWORDS | INTERJECTIONS | ACCENTS.keys() | SPELLING.keys()
    | frozenset(("over", "enter", "under", "across"))
)
# Prefijos escritos a veces sueltos antes de una palabra («mini muro», «super genial», «mini faldas»)
_SPLIT_PREFIXES = frozenset(
    "mini super semi ex anti multi mega hiper ultra archi sub pre pos post auto contra micro macro neo pseudo "
    "tele vice".split()
)
_SPLIT_SKIP = HONORIFICS | LOANWORDS | _SPLIT_PREFIXES | frozenset(w for w in INTERJECTIONS if len(w) >= 3)
LONE_WORDS = frozenset("es era en de del se este tan me".split())
_OCR_SKIP = HONORIFICS | ENGLISH | LOANWORDS | INTERJECTIONS | ACCENTS.keys() | SPELLING.keys()

# Caracteres invisibles de copia/OCR (nunca U+00AD, que usa la partición de palabras de la app)
# Los de unión (ZWJ, ZWNJ) solo junto a una letra: entre emojis forman uno solo («👩‍👩‍👧»)
INVISIBLE = re.compile("[\u200b\u2060\ufeff\u180e]|(?<=[^\\W\\d_])[\u200c\u200d]|[\u200c\u200d](?=[^\\W\\d_])")

# Cirílicas y griegas visualmente confundibles con letras latinas
HOMOGLYPHS = {
    # Cirílicas minúsculas
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s",
    # Cirílicas mayúsculas
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O", "Р": "P", "С": "C", "Т": "T",
    "Х": "X", "І": "I", "Ј": "J", "Ѕ": "S",
    # Griegas mayúsculas
    "Α": "A", "Β": "B", "Ε": "E", "Ζ": "Z", "Η": "H", "Ι": "I", "Κ": "K", "Μ": "M", "Ν": "N", "Ο": "O",
    "Ρ": "P", "Τ": "T", "Υ": "Y", "Χ": "X",
    # Griegas minúsculas
    "α": "a", "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ο": "o", "ρ": "p", "υ": "u", "χ": "x",
}
_HOMOGLYPH_TRANS = str.maketrans(HOMOGLYPHS)
_HOMOGLYPH_CHAR = re.compile("[" + "".join(HOMOGLYPHS) + "]")
_LATIN_CHAR = re.compile(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]")
_WORD_RE = re.compile(r"[^\W\d_]+")

# Patrones de los detectores léxicos de restos de PDF/OCR
_HYPHEN_BREAK_RE = re.compile(r"(?<![\w-])([A-Za-zÁÉÍÓÚÜÑáéíóúüñ][a-záéíóúüñ]+)- ([a-záéíóúüñ]{2,})(?![\w-])")
_OCR_MIXED_TOKEN = re.compile(r"^[A-Za-zÁÉÍÓÚÜÑáéíóúüñ015]{3,}$")
_SPANISH_LOWER = re.compile(r"^[a-záéíóúüñ]+$")
_SPANISH_WORD = re.compile(r"^[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+$")
_OCR_I_TOKEN = re.compile(r"^I[a-záéíóúüñ]+$")
_LEFT_PUNCT = "¡¿«“\"'([—–―─"
_RIGHT_PUNCT = ".,;:!?»”\"')]—–―─…"
_EDGE_PUNCT = _LEFT_PUNCT + _RIGHT_PUNCT

# Excepciones de códigos, unidades y ordinales para la confusión dígito/letra
_ORDINAL_RE = re.compile(r"^\d+(?:er|ero|era|ro|ra|to|ta|do|da|vo|va|no|na|mo|ma|st|nd|rd|th)$", re.I)
_UNIT_RE = re.compile(
    r"^\d+(?:kg|km|cm|mm|mg|ml|ms|hz|kb|mb|gb|tb|px|pt|em|hp|mp|xp|lv|nv|[smglhkxd])$", re.I
)
_CODE_RE = re.compile(r"^[A-Z][A-Za-z]{0,2}\d+$|^[A-Z0-9]+$")
_SENTENCE_END = frozenset(".!?…¡¿—―–─:")
_OPEN_QUOTES = frozenset("«“\"'(")

# Etiquetas HTML, entidades y apertura de nota al pie en _line(b, k): los arreglos no las tocan
_SKIP_MARK = re.compile(r"(<[^>]+>|\[Nota: |&(?:#\d+|#[xX][0-9a-fA-F]+|[A-Za-z]+);)")

_KNOWN_LEX = None
_KNOWN_CACHE = {}


def _token_sentence_start(raw, prev_raw):
    """True si el token raw cae al principio de una frase (inicio de párrafo, tras cierre de frase o raya)."""
    if prev_raw is None:
        return True
    if raw and raw[0] in "¡¿—―–─":
        return True
    if prev_raw and prev_raw[-1] in _SENTENCE_END:
        return True
    if raw and raw[0] in _OPEN_QUOTES:
        return not prev_raw or prev_raw[-1] in _SENTENCE_END
    return False


def _replace_fragment(line, old, new, word_bounds=True):
    """Sustituye old por new en _line(b, k) respetando etiquetas, entidades, notas e iconos."""
    body = re.escape(old)
    if word_bounds == "alpha":
        pattern = re.compile(rf"(?<!\w){body}(?!\w)")
    elif word_bounds:
        pattern = re.compile(rf"(?<![\w-]){body}(?![\w-])")
    else:
        pattern = re.compile(body)

    def swap(chunk):
        parts = _SKIP_MARK.split(chunk)
        texts = parts[0::2]

        def glued(n, i, m):
            """True si la coincidencia sigue a una letra de otro tramo: «anti<i>delmundo</i>» es una palabra."""
            before = texts[i - 1][-1:] if m.start() == 0 and i else ""
            after = texts[i + 1][:1] if m.end() == len(parts[n]) and i + 1 < len(texts) else ""
            return any(c.isalnum() or c in "_-" for c in before + after)

        return "".join(p if n % 2 else pattern.sub(
            lambda m, n=n: m[0] if word_bounds and glued(n, n // 2, m) else new, p) for n, p in enumerate(parts))

    return _beside_icons(swap, line)


def _strip_invisible(line):
    """Quita los caracteres invisibles de _line(b, k) sin tocar etiquetas ni iconos."""
    def clean(chunk):
        parts = _SKIP_MARK.split(chunk)
        return "".join(p if n % 2 else INVISIBLE.sub("", p) for n, p in enumerate(parts))

    return _beside_icons(clean, line)


def _is_known_fast(word, lex):
    """Comprueba primero pertenencia O(1) en el léxico y recuerda la morfología de las formas ya vistas."""
    if word in lex:
        return True
    global _KNOWN_LEX
    if lex is not _KNOWN_LEX:
        _KNOWN_LEX = lex
        _KNOWN_CACHE.clear()
    hit = _KNOWN_CACHE.get(word)
    if hit is None:
        if len(_KNOWN_CACHE) >= 8192:
            _KNOWN_CACHE.clear()
        hit = known(word, lex)
        _KNOWN_CACHE[word] = hit
    return hit


def _has_accent_variant(word, lex):
    """True si existe en el léxico una variante que solo cambia tildes (es falta de tilde, no OCR ni pegada)."""
    return any(v in lex for v in _accents(word))


def _ocr_digit_fix(tok, sentence_start, lex):
    """Devuelve la palabra conocida resultante de cambiar 0→o/O, 1→l/I, 5→s/S en tok, o None si no aplica."""
    if len(tok) < 3 or _ORDINAL_RE.fullmatch(tok) or _UNIT_RE.fullmatch(tok) or _CODE_RE.fullmatch(tok):
        return None
    letters = sum(c.isalpha() for c in tok)
    digits = len(tok) - letters
    if letters < 2 or digits == 0 or digits > 2:
        return None
    # Si hay dígitos distintos de 0/1/5 ya se descartó en el patrón; genera sustituciones según posición
    options = []
    for idx, ch in enumerate(tok):
        if ch == "0":
            options.append(("O",) if idx == 0 and sentence_start else ("o",))
        elif ch == "1":
            options.append(("l", "I") if idx == 0 else ("l",))
        elif ch == "5":
            options.append(("S",) if idx == 0 and sentence_start else ("s",))
        else:
            options.append((ch,))
    hits = []
    for combo in itertools.product(*options):
        cand = "".join(combo)
        if _is_known_fast(cand, lex):
            hits.append(cand)
    if len(hits) == 1:
        return hits[0]
    return None


def _ocr_rn_fix(tok, lex):
    """Prueba cambiar «rn»→«m» en tok si el original no es conocido y con «m» sí."""
    low = tok.lower()
    if low in _OCR_SKIP or _is_known_fast(tok, lex) or _has_accent_variant(low, lex):
        return None
    is_title = tok[0].isupper() and tok[1:].islower()
    if not (tok.islower() or is_title):
        return None
    # Prueba sustituir cada aparición de rn y, si hay varias, todas a la vez
    cands = []
    for m in re.finditer("rn", low):
        cand_low = low[:m.start()] + "m" + low[m.end():]
        if cand_low not in cands:
            cands.append(cand_low)
    if low.count("rn") > 1:
        all_m = low.replace("rn", "m")
        if all_m not in cands:
            cands.append(all_m)
    valid = [c for c in cands if _is_known_fast(c, lex)]
    if len(valid) != 1:
        return None
    fixed = valid[0].capitalize() if is_title else valid[0]
    return fixed


@_memo
def _ocr_unicode_scan(text):
    """Detecta invisibles y homóglifos (independientes del idioma): (primer_fragmento_invisible, ((mal, bien), ...))."""
    if text.isascii():
        return "", ()
    inv = ""
    if INVISIBLE.search(text):
        m = re.search(r"\S*[\u200b\u200c\u200d\u2060\ufeff\u180e]\S*", text)
        inv = m[0] if m else INVISIBLE.search(text)[0]
    homo = []
    if _HOMOGLYPH_CHAR.search(text):
        seen = set()
        for m in _WORD_RE.finditer(text):
            w = m[0]
            if w in seen or not _HOMOGLYPH_CHAR.search(w) or not _LATIN_CHAR.search(w):
                continue
            fixed = w.translate(_HOMOGLYPH_TRANS)
            # Solo si tras sustituir los homóglifos toda la palabra queda en alfabeto latino
            if fixed != w and not _HOMOGLYPH_CHAR.search(fixed) and all(_LATIN_CHAR.fullmatch(c) for c in fixed):
                seen.add(w)
                homo.append((w, fixed))
    return inv, tuple(homo)


@_memo
def _ocr_spanish_scan(text):
    """Detecta restos léxicos de PDF/OCR en español: tupla de (kind, original, arreglo, needs_proper_check).
    Memoizado por texto y compartido en REPORT_MEMOS."""
    lex = words()
    if not lex or not text:
        return ()
    if not text.isascii() and not unicodedata.is_normalized("NFC", text):
        text = unicodedata.normalize("NFC", text)
    hits = []
    seen = set()

    # 1. Palabra partida por guion + espacio («in- creíble» → «increíble»)
    if "- " in text:
        for m in _HYPHEN_BREAK_RE.finditer(text):
            left, right = m[1], m[2]
            if left.lower() == "ex" or right in HONORIFICS:
                continue
            if f"{left}-{right}".lower() in lex:
                continue
            joined = left + right
            if _is_known_fast(joined, lex):
                raw = f"{left}- {right}"
                if ("hyphen-break", raw) not in seen:
                    seen.add(("hyphen-break", raw))
                    hits.append(("hyphen-break", raw, joined, False))

    # 2, 3 y 4 en una sola pasada por tokens separados por espacio (mucho más rápido que varias regex)
    raws = text.split(" ")
    n_raws = len(raws)
    prev_raw = None
    after_ellipsis = False
    skip_split_idx = -1
    for idx, raw in enumerate(raws):
        if not raw:
            prev_raw = None
            continue
        # Tartamudeo partido tras puntos suspensivos («¡¡Us... tedes!!»): ni glued ni split-word
        starts_ellipsis = after_ellipsis or raw.lstrip(_LEFT_PUNCT).startswith(("...", "…"))
        in_lex = raw in lex
        if not in_lex:
            tok = raw.strip(_EDGE_PUNCT)
            if tok:
                if tok.islower():
                    if tok in lex:
                        pass  # 98 % de las palabras: salida O(1)
                    elif tok.isalpha():
                        # 2. Palabras pegadas («delmundo» → «del mundo»)
                        if (not starts_ellipsis and len(tok) >= 4 and tok not in _GLUED_SKIP
                                and _SPANISH_LOWER.fullmatch(tok)):
                            prefixes = _GLUED_BY_FIRST.get(tok[0]) or tok in GLUED_KNOWN
                            if (prefixes and not LAUGH_RE.fullmatch(tok) and not REPEAT_RE.search(tok)
                                    and not _is_known_fast(tok, lex) and not _has_accent_variant(tok, lex)):
                                splits = []
                                for func in _GLUED_BY_FIRST.get(tok[0], ()):
                                    if tok.startswith(func) and len(tok) - len(func) >= 4:
                                        rest = tok[len(func):]
                                        if _is_known_fast(rest, lex):
                                            splits.append((func, rest))
                                            if len(splits) > 1:
                                                break
                                if tok in GLUED_KNOWN:
                                    splits = [tuple(GLUED_KNOWN[tok].split(" "))]
                                if len(splits) == 1 and ("glued", tok) not in seen:
                                    seen.add(("glued", tok))
                                    func, rest = splits[0]
                                    hits.append(("glued", tok, f"{func} {rest}", False))
                        # 4b. Confusión «rn» → «m» en minúsculas («rnismo» → «mismo»)
                        if "rn" in tok and _SPANISH_LOWER.fullmatch(tok):
                            fixed = _ocr_rn_fix(tok, lex)
                            if fixed and ("ocr", tok) not in seen:
                                seen.add(("ocr", tok))
                                hits.append(("ocr", tok, fixed, True))
                    elif not tok.isdigit() and _OCR_MIXED_TOKEN.fullmatch(tok):
                        # 4a. Confusión dígito/letra en minúsculas («c1ase» → «clase», «0jos» → «ojos»/«Ojos»)
                        fixed = _ocr_digit_fix(tok, _token_sentence_start(raw, prev_raw), lex)
                        if fixed and ("ocr", tok) not in seen:
                            seen.add(("ocr", tok))
                            hits.append(("ocr", tok, fixed, False))
                elif tok.isalpha():
                    # 4c. «I» mayúscula inicial seguida de minúsculas → «l» («Ia casa» → «la casa»)
                    if tok[0] == "I" and len(tok) >= 2 and _OCR_I_TOKEN.fullmatch(tok):
                        if tok not in lex and tok.lower() not in lex and not _is_known_fast(tok, lex):
                            if not (len(tok) >= 4 and _has_accent_variant(tok.lower(), lex)):
                                cand = "l" + tok[1:]
                                if _is_known_fast(cand, lex) and ("ocr", tok) not in seen:
                                    seen.add(("ocr", tok))
                                    hits.append(("ocr", tok, cand, True))
                    # 4b. «Rn»/«rn» con mayúscula inicial solo al principio de frase (evita nombres como «Lorna»)
                    elif ("rn" in tok or "Rn" in tok) and _SPANISH_WORD.fullmatch(tok) and _token_sentence_start(raw, prev_raw):
                        fixed = _ocr_rn_fix(tok, lex)
                        if fixed and ("ocr", tok) not in seen:
                            seen.add(("ocr", tok))
                            hits.append(("ocr", tok, fixed, True))
                elif not tok.isdigit() and _OCR_MIXED_TOKEN.fullmatch(tok):
                    # 4a. Confusión dígito/letra con mayúscula («C1ase» → «Clase»)
                    fixed = _ocr_digit_fix(tok, _token_sentence_start(raw, prev_raw), lex)
                    if fixed and ("ocr", tok) not in seen:
                        seen.add(("ocr", tok))
                        hits.append(("ocr", tok, fixed, False))

        # 3. Palabra partida por un espacio («des pués» → «después»): unión literal en el léxico
        if not starts_ellipsis and idx > skip_split_idx and idx + 1 < n_raws:
            nxt_raw = raws[idx + 1]
            if nxt_raw and not (in_lex and nxt_raw in lex):
                a = raw if in_lex else raw.lstrip(_LEFT_PUNCT)
                b = nxt_raw if nxt_raw in lex else nxt_raw.rstrip(_RIGHT_PUNCT)
                # Una parte de una letra suele ser válida: «empezaron a bofetearse», «cast a»
                if a and b and a.islower() and b.islower() and len(a) >= 2 and len(b) >= 2 and len(a) + len(b) >= 5:
                    if not (a in lex and b in lex) and a.isalpha() and b.isalpha():
                        if (a not in _SPLIT_SKIP and b not in _SPLIT_SKIP
                                and _SPANISH_LOWER.fullmatch(a) and _SPANISH_LOWER.fullmatch(b)):
                            a_ok = a in _GLUED_FUNC_SET or _is_known_fast(a, lex)
                            b_ok = b in _GLUED_FUNC_SET or _is_known_fast(b, lex)
                            if not (a_ok and b_ok):
                                joined = a + b
                                if joined in lex:
                                    pair = f"{a} {b}"
                                    if ("split-word", pair) not in seen:
                                        seen.add(("split-word", pair))
                                        hits.append(("split-word", pair, joined, False))
                                    skip_split_idx = idx + 1
        prev_raw = raw
        after_ellipsis = raw.endswith(("...", "…"))

    return tuple(hits)


@_memo
def _foreign(text):
    """True si una frase sin ninguna palabra española frecuente tiene la mitad o más de palabras desconocidas:
    las líneas inglesas cortas («Lalanoa wiped away a tear.») que _englishy no alcanza."""
    tokens = re.findall(r"[^\W\d_]+", text)
    if any(t.lower() in SPANISH_HINTS for t in tokens):
        return False
    lower = [t for t in tokens if t.islower() and len(t) >= 3]
    lex = words()
    return bool(lower) and 2 * sum(not _is_known_fast(t, lex) for t in lower) >= len(lower)


def _ctx_proper(ctx):
    """Nombres propios del libro, glosario y diccionario conocido, calculados solo si algún aviso lo pide."""
    if ctx.ocr_proper is None:
        names = set(proper_names(ctx.book))
        for entry in ctx.extra_known:
            names.add(entry)
        ctx.ocr_proper = frozenset(names)
    return ctx.ocr_proper


def _book_word(ctx, pair):
    """«lich era», «esper es»: junto a una palabra que va sola en cualquier frase, el otro trozo es una palabra del libro
    si sale también en otro sitio, o si el par se repite y entero no sale nunca. «vec es» no: «vec» solo sale ahí."""
    a, b = pair.split()
    if a not in LONE_WORDS and b not in LONE_WORDS:
        return False
    if ctx.ocr_text is None:
        ctx.ocr_text = "\n".join(_plain(block) for block in ctx.blocks).lower().replace("\xa0", " ")
    other = rf"\b{a}\b(?! {b}\b)" if b in LONE_WORDS else rf"(?<!\b{a} )\b{b}\b"
    return bool(re.search(other, ctx.ocr_text)
                or len(re.findall(rf"\b{a} {b}\b", ctx.ocr_text)) > 1 and not re.search(rf"\b{a}{b}\b", ctx.ocr_text))


def _preview_pair(line, fixed, old, new):
    """(antes, después) alrededor del primer punto en que difieren line y fixed sin etiquetas."""
    before_plain, after_plain = line_text(line), line_text(fixed)
    pos = len(os.path.commonprefix([before_plain, after_plain]))
    return _around(before_plain, pos, pos + len(old)), _around(after_plain, pos, pos + len(new))


def check_ocr(ctx, k, b, text, line=None, link=None, broken=None, english=None, japanese=None):
    """Detectores de restos de PDF/OCR para un párrafo: hyphen-break, glued, split-word, ocr, invisible y homoglyph."""
    if not text:
        return []
    found = []
    line = _line(b, k) if line is None else line

    # Detectores independientes del idioma: caracteres invisibles y homóglifos
    inv_frag, homoglyphs = _ocr_unicode_scan(text)
    if inv_frag:
        fixed = _strip_invisible(line)
        edit = (k, k + 1, fixed) if fixed != line else None
        code = f"U+{ord(INVISIBLE.search(inv_frag)[0]):04X}"
        before_plain = line_text(line)
        after_plain = line_text(fixed) if edit else ""
        pos = len(os.path.commonprefix([before_plain, after_plain])) if edit else 0
        before = _around(before_plain, pos, pos + 1)
        after = _around(after_plain, pos, pos) if edit else ""
        found.append(Issue(
            "invisible", k, b.page, "Menor", "Carácter invisible",
            f"Hay un carácter invisible ({code}) dentro del texto: puede partir palabras o impedir búsquedas.",
            "Quitarlo." if edit else "Quítalo con «Editar texto…» (tecla E).",
            before, after, edit, inv_frag, confidence="high",
        ))
    for bad, good in homoglyphs:
        fixed = _replace_fragment(line, bad, good, word_bounds="alpha")
        edit = (k, k + 1, fixed) if fixed != line else None
        before, after = _preview_pair(line, fixed, bad, good) if edit else (_around(text, text.find(bad), text.find(bad) + len(bad)), "")
        found.append(Issue(
            "homoglyph", k, b.page, "Revisar", "Letra de otro alfabeto",
            f"«{bad}» mezcla letras latinas con letras de otro alfabeto que parecen iguales (como «{good}»).",
            f"Cambiarla por «{good}»." if edit else "Corrígela con «Editar texto…» (tecla E).",
            before, after, edit, bad, confidence="high",
        ))

    if not ctx.spanish:
        return found
    if link is None or broken is None or english is None:
        _, _link, _broken, _english, _, _ = _facts(text)
        link = _link if link is None else link
        broken = _broken if broken is None else broken
        english = (_english and not ctx.in_english) if english is None else english
    if japanese is None:
        japanese = False
    if link or broken or english or japanese:
        return found
    hits = _ocr_spanish_scan(text)
    if not hits or _englishy(text) or _foreign(text):
        return found

    for kind, raw, fixed_word, needs_proper in hits:
        if raw.lower() in ctx.extra_known:
            continue
        if needs_proper:
            proper = _ctx_proper(ctx)
            if not proper.isdisjoint((raw, raw.lower(), raw.capitalize())):  # «soy lorna», en un chat
                continue
        if kind == "split-word" and _book_word(ctx, raw):
            continue
        fixed = _replace_fragment(line, raw, fixed_word)
        edit = (k, k + 1, fixed) if fixed != line else None
        if edit:
            before, after = _preview_pair(line, fixed, raw, fixed_word)
        else:
            pos = max(0, text.find(raw))
            before, after = _around(text, pos, pos + len(raw)), ""
        if kind == "hyphen-break":
            title = "Palabra partida por guion"
            problem = f"«{raw}» parece la palabra «{fixed_word}» partida por un guion de fin de línea del PDF."
            solution = f"Unirla como «{fixed_word}»." if edit else "Únela con «Editar texto…» (tecla E)."
        elif kind == "glued":
            title = "Palabras pegadas"
            problem = f"«{raw}» parecen dos palabras pegadas sin espacio («{fixed_word}»)."
            solution = f"Separarlas como «{fixed_word}»." if edit else "Sepáralas con «Editar texto…» (tecla E)."
        elif kind == "split-word":
            title = "Palabra partida por un espacio"
            problem = f"«{raw}» parece la palabra «{fixed_word}» partida por un espacio de más."
            solution = f"Unirla como «{fixed_word}»." if edit else "Únela con «Editar texto…» (tecla E)."
        else:  # "ocr"
            title = "Letra confundida al escanear"
            problem = f"«{raw}» parece una confusión al escanear en lugar de «{fixed_word}»."
            solution = f"Cambiarla por «{fixed_word}»." if edit else "Corrígela con «Editar texto…» (tecla E)."
        found.append(Issue(
            kind, k, b.page, "Menor", title, problem, solution,
            before, after, edit, raw, confidence="high",
        ))
    return found
