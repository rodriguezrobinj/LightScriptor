"""Ortografía, nombres, honoríficos y métricas de lectura."""

import collections
import functools
import html
import math
from pathlib import Path
import re
import unicodedata

from lnc import ROOT

from .markup import TAGS, _plain, _unhtml
from .memo import _memo


SOFT_HYPHEN = "\u00ad"  # guion de partición: solo se ve si cae al final de la línea

HONORIFICS = {"san", "sama", "kun", "chan", "dono", "sensei", "senpai", "sempai", "nee", "nii", "onee", "onii",
              "neesan", "niisan", "oneesan", "oniisan", "ue"}


def _fold(text):
    """Clave de un nombre sin tildes, mayúsculas, guiones ni espacios: "Tiño-Sama" -> "tinosama"."""
    plain = "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))
    return re.sub(r"[\s\-]", "", plain.lower())


@_memo  # por párrafo: el informe con glosario lo pide tras cada edición, y el libro entero tardaba 0,3 s
def _block_names(block_html):
    """_name_forms de un párrafo."""
    text = html.unescape(TAGS.sub("", block_html))
    tokens = re.findall(r"[^\W\d_]+(?:-[^\W\d_]+)*", text)
    common = collections.Counter(_fold(t) for t in tokens if t[:1].islower())
    proper = collections.Counter(_fold(re.split(r"[- ]", m.group(1))[0])
                       for m in re.finditer(r"(?<=[\w,;]) ([^\W\d_][\w-]*)", text) if m.group(1)[:1].isupper())
    forms = collections.Counter(t for t in tokens if t[:1].isupper() and not (len(t) > 1 and t.isupper()))
    forms.update(f"{a} {b}" for a, b in zip(tokens, tokens[1:]) if a[:1].isupper() and b.lower() in HONORIFICS)
    return forms, common, proper


def _name_forms(book, rare=50):
    """(formas con mayúscula y sus veces, claves _fold de las palabras que salen en minúscula, claves de las que
    van con mayúscula a mitad de frase, como los nombres propios). Un nombre en minúscula una vez entre rare sigue
    siendo un nombre: por un «soy lorna» en un chat, el informe cambiaba 229 veces «Lorna» por «Loma»."""
    forms, common, proper = collections.Counter(), collections.Counter(), collections.Counter()
    for b in book.blocks:
        if b.kind in ("p", "heading"):
            f, c, p = _block_names(b.html)
            forms.update(f)
            common.update(c)
            proper.update(p)
    return forms, {k for k, n in common.items() if proper[k] < rare * n}, set(proper)


def proper_names(book, rare=50):
    """Los nombres propios del libro y sus veces: {forma: veces}. Palabras con mayúscula que nunca salen en
    minúscula (o una vez entre rare) y que van con mayúscula a mitad de frase; sin las formas con el honorífico aparte."""
    forms, common, proper = _name_forms(book, rare)
    return {f: n for f, n in forms.items() if " " not in f and len(_fold(f)) >= 3 and _fold(f) not in common
            and _fold(f.split("-")[0]) in proper}


def _one_edit(a, b):
    """a y b se diferencian en una letra: cambiada, de más o de menos."""
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    a, b = sorted((a, b), key=len)
    return len(b) - len(a) == 1 and any(b[:i] + b[i + 1:] == a for i in range(len(b)))


def glossary_fixes(book, glossary):
    """{forma del libro: término del glosario} de los nombres que no están en el glosario pero son uno de sus
    términos con otras tildes o guiones, o con una letra distinta si el término tiene 5 o más ("Emilía",
    "Reinhart"). Con menos, una letra separa nombres distintos ("Rem" / "Ram")."""
    terms = {_fold(t): t for t in glossary}
    known = set(glossary)
    fixes = {}
    for form in proper_names(book, rare=math.inf):  # si sale «la marina», Marina no es una errata de Mariana
        key = _fold(form)
        term = terms.get(key) or next((t for k, t in terms.items() if len(k) >= 5 and _one_edit(key, k)), None)
        if term and form not in known:
            fixes[form] = term
    return fixes


def name_variants(book):
    """Nombres escritos de varias formas ("Greg-sama" / "Greg sama", "Tino" / "Tiño"):
    [[forma más usada, otras…]], los más frecuentes primero. Solo palabras con mayúscula que nunca
    salen en minúscula ("Él" / "El", "Tú" / "Tu") y que alguna vez van con mayúscula en mitad de una
    frase, como los nombres propios ("Utilizó" / "Utilizo" al empezar frase, "Ja-ja" / "Jaja", no)."""
    forms, common, proper = _name_forms(book)
    groups = collections.defaultdict(dict)
    for form, n in forms.items():
        key = _fold(form)
        if len(key) >= 3 and key not in common:
            groups[key][form] = n
    found = [sorted(g, key=lambda f: -g[f]) for g in groups.values()
             if len(g) > 1 and any(_fold(re.split(r"[- ]", f)[0]) in proper for f in g)]
    return sorted(found, key=lambda g: -sum(forms[f] for f in g))


# Honorífico tras un nombre: «Subaru-kun», «Subaru kun»
HONORIFIC = re.compile(r"(?<![\w-])([^\W\d_]+)(-| )((?i:" + "|".join(sorted(HONORIFICS, key=len, reverse=True))
                       + r"))(?![\w-])")
SOLE_WORD = re.compile(r"(?<![\w-])[^\W\d_]+(?![\w-])")
HONORIFIC_ENDS = tuple(HONORIFICS)  # solo una palabra que acaba en honorífico puede ser una forma junta


@_memo
def _honorific_key(form):
    """Clave de un honorífico: «Subaru-kun», «Subaru kun» y «Subarukun» son el mismo; «sempai» es «senpai»."""
    return _fold(form).replace("sempai", "senpai")


@_memo  # el informe lo pide para todo el libro tras cada edición
def _honorific_forms(text):
    """(formas con guion o espacio, palabras que acaban en honorífico) de un párrafo."""
    compounds = tuple(m[0] for m in HONORIFIC.finditer(text) if m[2] == "-"
                      or (m[3].islower() and (m[1][:1].isupper() or m[1].lower() in HONORIFICS)))
    return compounds, tuple(w for w in SOLE_WORD.findall(text) if w.lower().endswith(HONORIFIC_ENDS))


def honorific_fixes(texts):
    """Honoríficos escritos de varias formas en el libro: {forma en minúsculas: (forma elegida, sus veces, veces
    de esta)}, solo de las que no son la elegida: la más usada, o la de guion si la otra no le dobla. Con espacio solo cuentan en minúscula («San Pedro» no es uno). Juntas
    («Subarukun») solo si la separada también sale: «Hassan» no es «Has-san»."""
    forms = collections.Counter()
    for text in texts:
        forms.update(_honorific_forms(text)[0])
    keys = {_honorific_key(f) for f in forms} | {"senpai"}
    for text in texts:
        forms.update(w for w in _honorific_forms(text)[1] if _honorific_key(w) in keys)
    groups = collections.defaultdict(collections.Counter)
    for form, n in forms.items():
        groups[_honorific_key(form)][form] += n
    fixes = {}
    for group in groups.values():
        same = collections.Counter()  # «Senpai» al empezar frase y «senpai» son la misma forma
        for form, n in group.items():
            same[form.lower()] += n
        if len(same) > 1:
            top = same.most_common(1)[0][0]
            # Con guion es lo habitual en las traducciones: gana si la más usada no le dobla («sama» 2, «-sama» 1)
            hyphen = max((low for low in same if "-" in low), key=same.__getitem__, default=None)
            if hyphen and same[top] <= 2 * same[hyphen]:
                top = hyphen
            best = max((f for f in group if f.lower() == top), key=group.__getitem__)
            fixes.update({low: (best, same[top], n) for low, n in same.items() if low != top})
    return fixes


SPELL_DIR = ROOT / "dict"  # Hunspell es_ES de LibreOffice (RLA-ES); en el .exe, junto a los módulos
_CUSTOM_DICT = ""  # ruta base (sin .dic) de un diccionario Hunspell propio (.dic + .aff)


def available_dictionaries():
    """Diccionarios Hunspell disponibles en dict/: [(código, ruta_base)]."""
    if not SPELL_DIR.is_dir():
        return []
    return [(p.stem, str(p.with_suffix(""))) for p in sorted(SPELL_DIR.glob("*.dic"))
            if p.with_suffix(".aff").is_file()]


def set_dictionary(path=""):
    """Selecciona un diccionario Hunspell propio (.dic con su .aff al lado); vacío vuelve al es_ES integrado."""
    global _CUSTOM_DICT
    raw = str(path or "").strip()
    if not raw:
        _CUSTOM_DICT = ""
        return True
    p = Path(raw)
    base = p.with_suffix("") if p.suffix.lower() in (".dic", ".aff") else p
    if base.with_suffix(".dic").is_file() and base.with_suffix(".aff").is_file():
        _CUSTOM_DICT = str(base)
        return True
    return False


def _cased(word, suggestions):
    """Las sugerencias del léxico (en minúscula) con la mayúscula inicial de word."""
    return [s[:1].upper() + s[1:] for s in suggestions] if word[:1].isupper() else suggestions


def spell_words(text):
    """Palabras de un texto, como las cuenta la ortografía."""
    return re.findall(r"[^\W\d_]+", unicodedata.normalize("NFC", text))


def spell_skip(known=()):
    """Lo que la ortografía no revisa: el diccionario de la serie (known) y los honoríficos."""
    return {w.lower() for w in known} | HONORIFICS


def spell_candidate(word, skip, caps=False):
    """¿Se revisa la palabra? Solo en minúscula (con caps, también en mayúscula: con ella suelen ser nombres) y de 3
    letras o más, fuera de skip (spell_skip) y sin onomatopeyas ("aaah")."""
    return ((word[:1].islower() or caps) and len(word) >= 3 and word not in skip
            and not re.search(r"(.)\1\1", word))


def spell_suggestions(word, good=(), limit=4):
    """Sugerencias para una palabra que no está, como en «Ortografía…»: primero la que solo cambia en tildes,
    luego las del léxico a una letra (las del informe de calidad), antes las que están en good (el libro)."""
    return _ranked(word, lambda s: s not in good, limit)


def _ranked(word, order, limit=4, same=()):
    """Las tildes primero, same y luego el léxico a una letra ordenado por order. Sin la distancia 2 del informe:
    con muchos nombres en el libro, «Ortografía…» tardaba 20 s."""
    from lnc.motor.quality.spelling import correct, suggestions  # quality importa este módulo
    accents = [v for v in _accents(word) if v != word and correct(v)]
    lexical = sorted(_cased(word, suggestions(word, None, far=False)), key=order)
    return list(dict.fromkeys(accents + list(same) + lexical))[:limit]


DIALOG_START = ("—", "–", "-", "«", "“", '"', "'", "‘")  # un párrafo de diálogo empieza por raya o comillas


def text_stats(texts):
    """Cifras de unos párrafos: palabras, párrafos, minutos de lectura (230 por minuto, como
    reading_minutes) y el porcentaje de palabras en párrafos de diálogo."""
    texts = [t.strip() for t in texts if t.strip()]
    counts = [word_count(t) for t in texts]
    words = sum(counts)
    dialog = sum(n for t, n in zip(texts, counts) if t.startswith(DIALOG_START))
    return {"words": words, "paragraphs": len(texts), "minutes": max(1, round(words / 230)) if words else 0,
            "dialog": round(100 * dialog / words) if words else 0}


def unknown_words(texts, known=(), caps=False, progress=None):
    """Palabras de texts que no están en el diccionario: [(palabra, veces, [sugerencias])], las más repetidas
    primero. Solo en minúscula y de 3 letras o más: con mayúscula suelen ser nombres. No cuentan known (el
    diccionario de la serie), los honoríficos ni las onomatopeyas ("aaah"). Se sugieren palabras correctas
    del léxico, primero la que solo cambia en tildes y luego las más usadas en el libro. Decide lo mismo que el
    informe de calidad (quality.spelling.correct). caps: también las que empiezan en mayúscula (Opciones →
    Ortografía)."""
    from lnc.motor.quality.spelling import correct  # quality importa este módulo
    if progress:
        progress(2, 100)
    words = collections.Counter(w for t in texts for w in spell_words(t))
    skip = spell_skip(known)
    good, bad = [], []
    candidates = [w for w in words if spell_candidate(w, skip, caps)]
    if progress:
        progress(15, 100)
    total_c = max(1, len(candidates))
    step_c = max(1, total_c // 50)
    for i, w in enumerate(candidates, 1):
        (good if correct(w) else bad).append(w)
        if progress and (i % step_c == 0 or i == total_c):
            progress(15 + i * 50 // total_c, 100)
    folded = {_fold(w): w for w in sorted(good, key=lambda w: words[w])}  # la más usada gana
    found = []
    total_b = max(1, len(bad))
    step_b = max(1, total_b // 35)
    for i, w in enumerate(bad, 1):
        same = [folded[_fold(w)]] if _fold(w) in folded else []
        found.append((w, words[w], _ranked(w, lambda s: -words[s], 4, same)))
        if progress and (i % step_b == 0 or i == total_b):
            progress(65 + i * 35 // total_b, 100)
    if progress:
        progress(100, 100)
    return sorted(found, key=lambda f: (-f[1], f[0]))


def _accents(word):
    """La palabra sin tildes y con una tilde en cada vocal ("dijó" -> "dijo", "tambien" -> "también"): la
    errata más común, y pocas consultas al diccionario. La ñ y la ü se conservan."""
    bare = unicodedata.normalize("NFC", unicodedata.normalize("NFD", word).replace("́", ""))
    marks = {"a": "á", "e": "é", "i": "í", "o": "ó", "u": "ú"}
    return [bare] + [bare[:n] + marks[c] + bare[n + 1:] for n, c in enumerate(bare) if c in marks]


def body_words(book):
    """Cómo escribe el libro cada palabra: (veces en minúscula, veces con mayúscula en mitad de una
    frase), para saber cuáles son nombres propios."""
    text = " ".join(html.unescape(TAGS.sub("", b.html)) for b in book.blocks if b.kind == "p")
    lower = collections.Counter(w for w in re.findall(r"[^\W\d_]+", text) if w.islower())
    proper = collections.Counter(m.group(1).lower() for m in re.finditer(r"(?<=[\w,;] )([^\W\d_]+)", text)
                                 if m.group(1)[:1].isupper())
    return lower, proper


def spanish_case(title, words):
    """Título con las mayúsculas del español: solo la primera palabra (y la que sigue a ":" o a un
    punto, cierre de exclamación o interrogación) y los nombres propios. words: body_words; es nombre
    la palabra que el libro escribe con mayúscula en mitad de frase más veces que en minúscula."""
    lower, proper = words
    all_caps = title.isupper()
    parts = re.split(r"([^\W\d_]+)", title)  # las palabras quedan en las posiciones impares
    capital = True
    for k, part in enumerate(parts):
        if k % 2 == 0:
            if re.search(r"[.:!?]", part):
                capital = True
            continue
        low = part.lower()
        if capital:
            parts[k] = low[:1].upper() + low[1:] if all_caps else part[:1].upper() + part[1:]
        elif proper[low] > lower[low]:
            parts[k] = low[:1].upper() + low[1:] if all_caps else part
        elif all_caps or part[1:] == low[1:]:  # "Al" -> "al"; una sigla ("NPC") en un título normal, no
            parts[k] = low
        capital = False
    return "".join(parts)



def counted(n, one, many=None):
    """«1 capítulo», «3 capítulos»: el número con su palabra (many si el plural no es one + "s")."""
    return f"{n} {one if n == 1 else (many or one + 's')}"



NUMBER_WORDS = ("cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciséis"
                " diecisiete dieciocho diecinueve veinte veintiuno veintidós veintitrés veinticuatro veinticinco"
                " veintiséis veintisiete veintiocho veintinueve treinta").split()
_EN_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
            "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_EN_DIGITS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
EN_NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19, "hundred": 100, "one-hundred": 100,
    **_EN_TENS,
    **{f"{ten}-{w}": value + n for ten, value in _EN_TENS.items() for n, w in enumerate(_EN_DIGITS, 1)},
}
_EN_COMPOUND_TOKEN = rf"(?:one[\s-]+hundred|(?:{'|'.join(_EN_TENS)})[\s-]+(?:{'|'.join(_EN_DIGITS)}))\b"
LABEL_FIX = {"capitulo": "Capítulo", "prologo": "Prólogo", "epilogo": "Epílogo"}  # sin tilde -> con tilde
ROMAN = re.compile(r"(?=[IVXLC])(C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})")


def _roman(text):
    """Valor de un número romano ("XIV" -> 14) o None."""
    m = ROMAN.fullmatch(text.upper())
    if not m or text != text.upper():
        return None
    values = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}
    total = 0
    for a, b in zip(text, text[1:] + " "):
        total += -values[a] if values.get(b, 0) > values[a] else values[a]
    return total


def numbered(title):
    """Numeración uniforme: "Capítulo Uno" / "Capítulo IV" / "Chapter Three" / "Capitulo 3" -> "Capítulo 1" /
    "Capítulo 4" / "Chapter 3" / "Capítulo 3". También pone la tilde que falte en Capítulo, Prólogo y Epílogo."""
    m = re.match(rf"(cap[ií]tulo|chapter|parte|part|volumen|libro|pr[oó]logo|ep[ií]logo)(?:\b|(?=\d+\b))"
                 rf"(\s+)?({_EN_COMPOUND_TOKEN}|[^\W_]+)?",
                 title, re.I)
    if not m:
        return title
    word = m.group(1)
    fixed = LABEL_FIX.get(_fold(word), word)
    fixed = fixed if word[:1].isupper() or word.isupper() else fixed.lower()
    if word.isupper() and len(word) > 1:
        fixed = fixed.upper()
    number = m.group(3)
    if number and m.group(2):
        low = re.sub(r"[\s-]+", "-", number.lower())
        if low in NUMBER_WORDS:
            value = NUMBER_WORDS.index(low)
        elif low in EN_NUMBER_WORDS:
            value = EN_NUMBER_WORDS[low]
        else:
            value = _roman(number)
        if value is not None:
            return f"{fixed} {value}{title[m.end():]}"
    return fixed + title[len(word):]


CJK_CHARS = "⺀-鿿豈-﫿＀-￯"  # chino y japonés (kana, kanji, signos de ancho completo)
CJK = re.compile(f"[{CJK_CHARS}]")


# Palabras muy frecuentes de cada idioma, para saber en cuál está un libro
COMMON_WORDS = {code: frozenset(words.split()) for code, words in {
    "es": "el los las una y con por pero más muy había que del",
    "en": "the and of to was that with his her you for it is not",
    "pt": "os as uma e com por mas mais não ele ela você do da que",
    "fr": "le les une et avec pour mais plus des est dans pas il elle que",
    "it": "il gli una e con per ma più non che della sono lei lui",
    "de": "der die das und mit für aber nicht ist ich ein eine zu sie"}.items()}
LANGUAGE_3 = {"spa": "es", "eng": "en", "por": "pt", "fra": "fr", "fre": "fr", "ita": "it", "deu": "de", "ger": "de",
              "jpn": "ja", "zho": "zh", "chi": "zh", "kor": "ko"}


def text_language(text):
    """Idioma de un texto por su escritura y sus palabras más frecuentes («es», «ja»…), o «» si no está claro."""
    letters = sum(c.isalpha() for c in text) or 1
    for code, chars in (("ja", "\u3041-\u30ff"), ("ko", "\uac00-\ud7a3"), ("zh", "\u4e00-\u9fff")):
        if len(re.findall(f"[{chars}]", text)) > letters * 0.2:
            return code
    words = re.findall(r"[^\W\d_]+", text.lower())
    counts = collections.Counter(words)
    ranking = sorted(((sum(counts[w] for w in common), code) for code, common in COMMON_WORDS.items()), reverse=True)
    (best, code), (second, _) = ranking[:2]
    return code if len(words) >= 200 and best > len(words) * 0.08 and best > second * 1.5 else ""


def source_language(declared, blocks):
    """Idioma de un libro de entrada: el que declara, con su región («es-VE»), si es el de su texto. Muchas
    traducciones conservan el «en» o el «ja» del original y el lector las partía y las leía en ese idioma."""
    declared = declared.strip()
    if not re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{1,8})*", declared):
        declared = ""
    paragraphs = [b for b in blocks if b.kind == "p"]
    sample = paragraphs[::max(1, len(paragraphs) // 400)]  # repartida: los créditos pueden ir en otro idioma
    found = text_language(" ".join(_plain(b) for b in sample))
    base = declared.split("-")[0].lower()
    return declared if not found or LANGUAGE_3.get(base, base) == found else found


def mostly_japanese(text):
    """¿Es japonés un párrafo? Con más de un tercio de sus letras basta: los nombres y las cifras pueden ir en las nuestras."""
    return 3 * len(CJK.findall(text)) > len(text)


def word_count(text):
    """Palabras de text. El japonés no lleva espacios (un párrafo era una palabra y un capítulo, «1 min»): se lee
    a unas 500 letras por minuto, así que cada 2,2 letras cuentan como una de las 230 palabras por minuto."""
    letters = len(CJK.findall(text))
    if not letters:
        return len(text.split())
    return len(CJK.sub(" ", text).split()) + round(letters / 2.2)


@functools.lru_cache(maxsize=1 << 17)
def _html_words(text):
    return word_count(_unhtml(text))


def block_words(block):
    """Palabras de un bloque. Se recuerdan: la lista las suma todas tras cada edición, y con 3000 páginas eran un segundo."""
    return _html_words(block.html)


def total_words(blocks, kinds=("p",)):
    """Palabras de los bloques de esos tipos."""
    return sum(map(_html_words, [b.html for b in blocks if b.kind in kinds]))


def minutes_of(words):
    """Minutos de lectura de unas palabras, a 230 por minuto."""
    return max(1, round(words / 230)) if words else 0


def reading_minutes(blocks):
    """Minutos de lectura de unos bloques."""
    return minutes_of(total_words(blocks, ("p", "heading")))


