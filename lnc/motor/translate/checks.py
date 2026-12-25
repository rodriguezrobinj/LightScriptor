"""Lo que una traducción tiene mal sin preguntar a nadie: los términos que no respeta (unused), señales claras (doubts), el
informe de calidad (quality) y lo que de los dos se le devuelve a la IA para que lo repita (faults)."""
import collections
import difflib
import re

from lnc.motor import convert
from lnc.motor.convert.language import _fold

from .segments import CJK


def doubts(source, text, dst, glossary=()):
    """Por qué una traducción merece otro vistazo, en frases cortas; [] si no se ve nada raro. Solo señales claras:
    cada una cuesta volver a pedir el párrafo a la IA."""
    out, plain = [], " ".join(text.split())
    if plain == " ".join(source.split()) and len(plain.split()) >= 4:
        out.append("quedó sin traducir")
    if dst not in ("ja", "zh", "ko"):
        if CJK.search(text):
            out.append("quedan caracteres del idioma original")
        ratio, asian = len(text) / max(1, len(source)), len(CJK.findall(source)) > len(source) / 3
        if len(source) >= (30 if asian else 80) and not (0.9 if asian else 0.5) <= ratio <= (8 if asian else 2.2):
            out.append("es mucho más " + ("corta" if ratio < 1 else "larga") + " que el original: falta o sobra texto")
    opened, closed = len(re.findall(r"<[ib]>", text)), len(re.findall(r"</[ib]>", text))
    if opened != closed or (not opened and re.search(r"<[ib]>", source)):
        out.append("las cursivas o negritas (<i>, <b>) del original se perdieron o no se cierran")
    if source.count("[Nota: ") != text.count("[Nota: "):
        out.append("las marcas [Nota: …] no coinciden con las del original")
    if dst == "es":
        if plain[:1] in ('"', "“", "«"):  # Making Magic: con el original en «», un capítulo entero salió con comillas
            out.append("el diálogo va con comillas en vez de raya (—)")
        if ("?" in plain and "¿" not in plain) or ("!" in plain and "¡" not in plain):
            out.append("falta el signo de apertura (¿ o ¡)")
    return out + [f"el glosario pide «{b}» para «{a}»" for a, b in unused(source, text, glossary)]


ARTICLES = {"el", "la", "los", "las", "lo", "un", "una", "unos", "unas", "the", "a", "an", "le", "les", "il", "o", "os",
            "as", "der", "die", "das"}


def _stem(word):
    """Raíz sin género ni número: «Encantado» vale como «Encantadas», «Guugelheit» como «los Guugelheit»."""
    word = word.removesuffix("s")
    return word[:-1] if len(word) > 4 and word[-1] in "aoe" else word


KANA = re.compile("[぀-ヿ]")
# Lo que en coreano va pegado a un nombre sin ser parte de él: partículas, tratamientos y el verbo ser
KOREAN = tuple("은 는 이 가 을 를 의 에 와 과 도 로 으로 만 들 께 야 아 랑 한테 처럼 보다 부터 까지 님 씨 다 였 입 인".split())


def _script(letter):
    """La escritura de una letra: el japonés, el chino y el coreano no separan las palabras, y el corte lo da su cambio
    («レムは», «Subaruは»). El hiragana, de partículas y terminaciones, no une nada."""
    if "ァ" <= letter <= "ヺ" or letter == "ー":
        return "katakana"
    if "㐀" <= letter <= "鿿" or letter == "々":
        return "han"
    if "가" <= letter <= "힣":
        return "hangul"
    return "letra" if (letter.isalnum() or letter == "_") and not "぀" <= letter <= "ゟ" else ""


def _inside(source, start, end):
    """¿Es source[start:end] solo un trozo de una palabra más larga?"""
    before, after = source[start - 1:start], source[end:end + 1]
    if end - start < 2:
        return any(c and (c.isalnum() or c == "_") for c in (before, after))

    def joined(a, b):
        kind = _script(a) if a and b else ""
        return kind and kind == _script(b) and (kind != "han" or KANA.search(source))  # en chino el corte no se ve

    return joined(before, source[start]) or joined(source[end - 1], after) and not (
        _script(after) == "hangul" and source.startswith(KOREAN, end))


def places(source, terms):
    """[(inicio, fin)] de los términos de terms en source, como palabras enteras y en orden. Manda el más largo: en «Witch
    Cult» no está «Witch»."""
    found = []
    for term in sorted({t for t in terms if t and t in source}, key=len, reverse=True):
        start = source.find(term)
        while start >= 0:
            end = start + len(term)
            if not _inside(source, start, end) and all(end <= a or start >= b for a, b in found):
                found.append((start, end))
            start = source.find(term, start + 1)
    return sorted(found)


def alike(a, b):
    """¿Pueden ser el mismo nombre en dos idiomas? «George» y «Jorge», «Elizabeth» e «Isabel»."""
    return difflib.SequenceMatcher(None, _fold(a), _fold(b), autojunk=False).ratio() >= 0.5


def unused(source, text, glossary, names=()):
    """Lo que source pide y text no trae: [(original, cómo debe quedar)]. De glossary cuenta la raíz («Encantadas» vale por
    «Encantado») y que no quede el original. De names, los nombres que se quedan como están, el nombre exacto cada vez:
    «Violeta» no es «Violet»."""
    there = collections.Counter(source[a:b] for a, b in places(source, [*(a for a, _ in glossary), *names]))
    if not there:
        return []
    low = text.lower()

    def times(word):
        return len(re.findall(rf"(?<!\w){re.escape(word)}(?!\w)", text)) if word in text else 0

    def changed(name):
        written = times(name)
        # Con menos veces puede bastar (el español calla el sujeto), salvo que haya otro nombre que se le parece
        return not written or written < there[name] and any(
            w[0].isupper() and w not in source and alike(name, w) for w in re.findall(r"[^\W\d_]{2,}", text))

    return ([(a, b) for a, b in glossary if b and there[a] and (a not in b and times(a) or
             not all(_stem(w) in low for w in b.lower().split() if w not in ARTICLES))]
            + [(n, n) for n in names if there[n] and changed(n)])


# Avisos del informe de calidad que son de la maquetación del PDF, no del texto de una traducción
STRUCTURE = {"skipped", "lower", "long", "number", "repeated", "duplicate", "link", "end", "short", "gap"}
# Avisos que no se devuelven a la IA: un nombre nuevo se puede parecer a otro («Kairo» y «Kaito»), una palabra que no está en
# el diccionario puede ser de la novela y los honoríficos se cuentan en el libro entero. Los ve la persona, en «Con avisos»
FOR_PEOPLE = {"unknown-word", "glossary", "name-variant", "honorific"}


def _issues(texts, names, lang="es"):
    """[(posición, aviso)] del informe de calidad sobre traducciones sueltas. Un arreglo que estropea un nombre de names no
    es un fallo: «Señorita Teto» lleva mayúscula a mitad de frase porque lo pide el glosario."""
    blocks = [convert.Block("p", n + 1, convert._inline(text)) for n, text in enumerate(texts)]
    found = []
    for issue in convert.quality_report(convert.Book("", "", b"", blocks, []), glossary=names, lang=lang):
        if issue.block is None or issue.kind in STRUCTURE:
            continue
        text, fixed = texts[issue.block], issue.edit[2] if issue.edit else ""
        if not (fixed and any(name in text and name not in fixed for name in names)):
            found.append((issue.block, issue))
    return found


def quality(pairs, glossary=(), lang="es"):
    """Avisos del informe de calidad sobre las traducciones, antes de aplicarlas al libro: {clave: [(título,
    problema)]}. pairs: [(clave, traducción)]. Solo los de texto (signos sin pareja, sin traducir, erratas, calcos,
    honoríficos, nombres del glosario): los de estructura hablan del PDF. glossary: los nombres de la serie."""
    out = {}
    for n, issue in _issues([text for _, text in pairs], glossary, lang):
        found = out.setdefault(pairs[n][0], [])
        if (issue.title, issue.problem) not in found:
            found.append((issue.title, issue.problem))
    return out


def faults(pairs, dst, glossary=()):
    """Por qué la IA debe repetir cada traducción de un lote: [[motivo…]], uno por par (original, traducción). Lo de doubts y,
    en español, los signos sin pareja y los avisos de lengua de los que el informe de calidad está seguro."""
    out = [doubts(source, text, dst, glossary) for source, text in pairs]
    if dst == "es":
        for n, issue in _issues([text for _, text in pairs], [b for _, b in glossary if b]):
            if issue.kind == "unpaired" or (issue.layer == "language" and issue.confidence == "high"
                                            and issue.kind not in FOR_PEOPLE):
                out[n].append(f"{issue.title.lower()}: «{issue.before}»")
    return out
