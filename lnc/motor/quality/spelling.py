"""Detector de ortografía rápida («Palabra desconocida») con filtros anti-ruido para novelas ligeras."""

import collections
import os
import re
import unicodedata

from lnc.motor.convert.language import CJK, HONORIFICS, _fold, proper_names
from lnc.motor.convert.elements import cells_text
from lnc.motor.convert.markup import _line, line_text
from lnc.motor.convert.memo import _memo

from .lexicon import LOANWORDS, _accents, _has_accent, _morph_only, known, words
from .model import Issue, _around, _cut
from .typos import ACCENTS, ENGLISH, SPELLING, _beside_icons, _englishy, _facts


ALPHABET = "abcdefghijklmnñopqrstuvwxyzáéíóúü"

# Interjecciones y sonidos frecuentes en diálogos de novelas ligeras
INTERJECTIONS = frozenset(
    "pff pf cof ehm uhm hmm mmm hm mm heh hmpf hmph tch tsk ups oops ugh argh arg ajá aja "
    "uff uf puaj bah oh eh ah haah aah eeh ooh uuh guau miau zzz shh shhh pss pst".split()
)

# Risas y onomatopeyas de sílabas repetidas («jajaja», «jajajajajajajá», «ahaha», «kukuku»…)
LAUGH_RE = re.compile(r"^[aeiouáéíóú]?(?:j[aeioáéíó]|h[aeioáéíó]|k[iuíú]|f[uú]|m[uú]){2,}h?$")
REPEAT_RE = re.compile(r"(.)\1\1")

# Palabras ya excluidas o ya cubiertas por los detectores de TYPOS (evita avisos duplicados)
_STATIC_SKIP = HONORIFICS | ENGLISH | LOANWORDS | INTERJECTIONS | ACCENTS.keys() | SPELLING.keys()
_ION_RE = re.compile(r"^[a-záéíóúñü]+[cs]ion$")
# Vocales españolas (sin «y»): sirve para detectar rasgos ajenos al español («items», «displays», «busty», «hold»)
_VOWELS = frozenset("aeiouáéíóúü")
_NON_SPANISH_DIGRAPH = re.compile(r"sh|th|ck|ph|ee|oo")


def _looks_non_spanish(word):
    """True si la palabra tiene rasgos ortográficos impropios del español (anglicismos/extranjerismos no listados)."""
    if "w" in word or "k" in word or _NON_SPANISH_DIGRAPH.search(word):
        return True
    if word[-1] == "m":
        return True
    if len(word) >= 2:
        # s+consonante inicial («shop», «shots», «start»), dos consonantes finales («items», «hold», «displays»,
        # «busty» con consonante+y) o consonante doble ajena a ll/rr/cc/nn («hiss»)
        if word[0] == "s" and word[1] not in _VOWELS:
            return True
        if word[-1] not in _VOWELS and word[-2] not in _VOWELS:
            return True
        if any(a == b and a not in _VOWELS and a not in "lrcn" for a, b in zip(word, word[1:])):
            return True
    return False

# Tokens alfanuméricos unidos por guion: descarta en C palabras sueltas de 1-3 letras y mantiene juntos
# dígitos, mayúsculas internas, tartamudeos y honoríficos
_TOKEN_RE = re.compile(r"[^\W_]{4,}(?:-[^\W_]+)*|[^\W_]{1,3}(?:-[^\W_]+)+")
# Etiquetas HTML y apertura de nota al pie en _line(b, k): el reemplazo no toca atributos ni marcas
_SKIP_MARK = re.compile(r"(<[^>]+>|\[Nota: )")

_NO_EDIT_SOLUTION = ("Si está bien escrita, añádela al diccionario de la serie o al personal; si no, corrígela "
                     "con «Editar texto…» (tecla E).")


def _edits1(word):
    """Candidatos a distancia de edición 1: borrado, transposición, sustitución e inserción en español."""
    splits = [(word[:i], word[i:]) for i in range(len(word) + 1)]
    deletes = [a + b[1:] for a, b in splits if b]
    transposes = [a + b[1] + b[0] + b[2:] for a, b in splits if len(b) > 1]
    replaces = [a + c + b[1:] for a, b in splits if b for c in ALPHABET]
    inserts = [a + c + b for a, b in splits for c in ALPHABET]
    return set(deletes + transposes + replaces + inserts)


def suggestions(word, limit=4, lexicon=None, far=True):
    """Sugerencias de ortografía para word: primero variantes solo de tildes, luego distancia 1 y, solo si
    tiene 7 letras o más y no hubo de distancia 1, distancia 2 (con far: hasta 0,5 s por palabra)."""
    lex = words() if lexicon is None else lexicon
    if not lex or not word:
        return []
    low = unicodedata.normalize("NFC", word).lower()
    accent_hits = list(dict.fromkeys(v for v in _accents(low) if v != low and v in lex))
    e1 = _edits1(low)
    d1 = sorted({c for c in e1 if c != low and c in lex} - set(accent_hits))
    d2 = []
    if far and len(low) >= 7 and not d1:
        seen = set(accent_hits) | {low}
        found = set()
        for mid in e1:
            for cand in _edits1(mid):
                if cand in lex and cand not in seen:
                    found.add(cand)
        d2 = sorted(found)
    return (accent_hits + d1 + d2)[:limit]


# Lo que el editor y «Ortografía…» tampoco marcan, como el informe. Las erratas conocidas de check_typos
# («tambien») sí se marcan: el informe las salta solo porque ya las avisa otro detector
CORRECT_SKIP = HONORIFICS | ENGLISH | LOANWORDS | INTERJECTIONS


def correct(word, lexicon=None):
    """¿Bien escrita, para el subrayado del editor y «Ortografía…»? El léxico con su morfología y los filtros de
    novelas ligeras del informe (risas incluidas). Sin léxico no se marca nada, como en el informe."""
    lex = words() if lexicon is None else lexicon
    w = unicodedata.normalize("NFC", word)
    low = w.lower()
    return (not lex or low in CORRECT_SKIP or bool(LAUGH_RE.fullmatch(low)) or known(w, lex)
            or (w.isupper() and (known(low, lex) or known(w.capitalize(), lex))))


def _is_stutter(parts):
    """Tartamudeo con guion («N-No», «p-pero», «a-a-algo»): primer trozo corto repetido al inicio del siguiente."""
    if len(parts) < 2 or len(parts[0]) > 2:
        return False
    first = _fold(parts[0])
    second = _fold(parts[1])
    return bool(first) and second.startswith(first)


@_memo
def _spell_tokens(text):
    """(palabras de ≥ 4 letras en minúscula, candidatas en minúscula, formas con mayúscula) de un párrafo.
    Memoizado por texto y transferible entre procesos en REPORT_MEMOS."""
    if not text.isascii() and not unicodedata.is_normalized("NFC", text):
        text = unicodedata.normalize("NFC", text)
    all_words = []
    suspects = []
    caps = []
    for raw in _TOKEN_RE.findall(text):
        if raw.isalpha():
            if raw.islower():
                all_words.append(raw)
                suspects.append(raw)
            else:
                low = raw.lower()
                all_words.append(low)
                if raw[:1].isupper():
                    caps.append(low)
            continue
        if any(c.isdigit() for c in raw):
            continue
        parts = raw.split("-")
        if parts[-1].lower() in HONORIFICS or _is_stutter(parts):
            if raw[:1].isupper():
                caps.extend(p.lower() for p in parts if len(p) >= 4)
            continue
        if LAUGH_RE.fullmatch("".join(parts).lower()):
            continue
        for p in parts:
            if len(p) >= 4:
                if p.islower():
                    all_words.append(p)
                    suspects.append(p)
                else:
                    low = p.lower()
                    all_words.append(low)
                    if p[:1].isupper():
                        caps.append(low)
    return tuple(all_words), tuple(suspects), tuple(caps)


def _proper_skip(book):
    """Nombres propios del libro (y sus partes con guion) en minúscula, para no avisarlos como erratas."""
    skip = set()
    for name in proper_names(book):
        low = unicodedata.normalize("NFC", name).lower()
        skip.add(low)
        if "-" in low:
            skip.update(low.split("-"))
    return skip


def prepare_spelling(book, glossary=(), extra_known=()):
    """Analiza las palabras del libro una sola vez y devuelve {palabra: (sugerencia, confianza)} para los avisos."""
    lex = words()
    if not lex:
        return {}
    counts = collections.Counter()
    suspects = set()
    caps_seen = set()
    for b in book.blocks:
        if b.kind != "p":
            continue
        text = cells_text(b).strip()
        if not text or (not text.isascii() and CJK.search(text)):
            continue
        all_words, cand, caps = _spell_tokens(text)
        counts.update(all_words)
        suspects.update(cand)
        if caps:
            caps_seen.update(caps)
    if not suspects:
        return {}
    # Filtra primero lo barato (léxico, rasgos no españoles y saltos) antes de morfología y proper_names. Una
    # repetida solo se avisa con una única tilde posible: errata sistemática («super», «voley», «hare»)
    unknowns = [w for w in suspects if w not in lex and w not in _STATIC_SKIP
                and not REPEAT_RE.search(w) and not LAUGH_RE.fullmatch(w) and not _looks_non_spanish(w)]
    if not unknowns:
        return {}
    extra_skip = set()
    for entry in (*glossary, *extra_known):
        text = unicodedata.normalize("NFC", str(entry)).strip().lower()
        if text:
            extra_skip.add(text)
            for token in re.findall(r"[^\W\d_]+", text):
                extra_skip.add(token)
    proper = None
    hits = {}
    for word in unknowns:
        if word in extra_skip:
            continue
        # Las acabadas en -cion/-sion sin tilde ya las avisa check_typos (_ion)
        if _ION_RE.fullmatch(word) and not word.endswith("ssion") and (word[:-3] + "ión") in lex:
            continue
        if known(word, lex):
            continue
        accent_hits = list(dict.fromkeys(v for v in _accents(word) if v != word and v in lex))
        if len(accent_hits) == 1:
            suggestion = accent_hits[0]
            # Solo confianza alta si la palabra no lleva tilde, la sugerencia añade una y la morfología no la
            # acepta también («solitos»/«sólitos», «sequito»/«séquito»); quitar o mover tilde siempre es «medium»
            safe = (not _has_accent(word) and _has_accent(suggestion)
                    and not _morph_only(word, lex))
            cand = (suggestion, "high" if safe else "medium")
        elif not accent_hits and counts[word] <= 2:  # repetida a distancia 1: término del libro («vampira»)
            d1 = [c for c in _edits1(word) if c != word and c in lex]
            # Sin la buena 3+ veces en el libro es ruido: «hormigueante» (hormiguearte). Salvo dos letras cambiadas de sitio en
            # una palabra larga: es un desliz de teclado y no sale por casualidad («bilbioteca»)
            slip = len(word) >= 7 and len(d1) == 1 and len(d1[0]) == len(word) and sorted(d1[0]) == sorted(word)
            cand = (d1[0], "medium") if len(d1) == 1 and (counts[d1[0]] >= 3 or slip) else None
        else:
            cand = None
        if cand is None:
            continue
        # proper_names solo si la palabra apareció alguna vez con mayúscula en el libro
        if word in caps_seen:
            if proper is None:
                proper = _proper_skip(book)
            if word in proper:
                continue
        hits[word] = cand
    return hits


def _replace_word(line, word, replacement):
    """Sustituye word por replacement en _line(b, k) respetando límites de palabra, etiquetas, notas e iconos."""
    pattern = re.compile(rf"(?<![\w-]){re.escape(word)}(?![\w-])")

    def swap(chunk):
        parts = _SKIP_MARK.split(chunk)
        return "".join(p if n % 2 else pattern.sub(replacement, p) for n, p in enumerate(parts))

    return _beside_icons(swap, line)


def check_spelling(ctx, k, b, text, link=None, broken=None, english=None, japanese=None, line=None):
    """Detector de «Palabra desconocida» para un párrafo: solo palabras con sugerencia fuerte."""
    if not ctx.spanish or not ctx.spelling_hits:
        return []
    _, suspects, _ = _spell_tokens(text)
    matched = list(dict.fromkeys(w for w in suspects if w in ctx.spelling_hits))
    if not matched:
        return []
    if link is None or broken is None or english is None:
        _, _link, _broken, _english, _, _ = _facts(text)
        link = _link if link is None else link
        broken = _broken if broken is None else broken
        english = (_english and not ctx.in_english) if english is None else english
    if japanese is None:
        japanese = bool(CJK.search(text))
    from .ocr import _foreign  # ocr importa de spelling

    # _foreign: líneas inglesas cortas que _englishy no alcanza (Eminence 7: «You dare insult me?!»)
    if link or broken or english or japanese or _englishy(text) or _foreign(text):
        return []
    line = _line(b, k) if line is None else line
    found = []
    for word in matched:
        suggestion, confidence = ctx.spelling_hits[word]
        heads = [text[:m.start()] for m in re.finditer(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text)]
        stutters = [bool(re.search(r"(?:\.\.\.|…)\s*$", h)) for h in heads]  # tartamudeo partido: «Gra... cias»
        if heads and all(stutters):
            continue
        if any(stutters):
            confidence = "medium"  # el arreglo cambia todas: también rompería el tartamudeo
        for head in heads:
            prev = re.search(r"([^\W\d_]+)\s+$", head)
            if prev and prev[1][:1].isupper() and prev[1].lower() not in words():
                confidence = "medium"  # tras otra palabra desconocida en mayúscula: latín («Dugesia japonica»)
        problem = f"«{word}» no está en el diccionario y se parece a «{suggestion}»."
        edit = None
        after = ""
        if confidence == "high":
            fixed = _replace_word(line, word, suggestion)
            if fixed != line:
                edit = (k, k + 1, fixed)
                before_plain, after_plain = line_text(line), line_text(fixed)
                pos = len(os.path.commonprefix([before_plain, after_plain]))
                before = _around(before_plain, pos, pos + len(word))
                after = _around(after_plain, pos, pos + len(suggestion))
                solution = f"Cambiarla por «{suggestion}»."
        if edit is None:
            m = re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text)
            before = _around(text, *m.span()) if m else _cut(text)
            solution = _NO_EDIT_SOLUTION
        found.append(Issue(
            "unknown-word", k, b.page, "Menor", "Palabra desconocida",
            problem, solution, before, after, edit, word, confidence=confidence,
        ))
    return found
