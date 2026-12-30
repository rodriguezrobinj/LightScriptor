"""Lo que una traducción tiene mal sin preguntar a nadie: los términos que no respeta (unused), señales claras (doubts), el
informe de calidad (quality) y lo que de los dos se le devuelve a la IA para que lo repita (faults)."""
import collections
import difflib
import re

from lnc.motor import convert
from lnc.motor.convert.language import _fold
from lnc.motor.quality.lemma import _plural

from .segments import CJK, ICON_MARK, TAG


def _formatting(text):
    """Cuenta las marcas solo si se cierran en el orden en que se abrieron."""
    stack, counts = [], collections.Counter()
    for closing, name in TAG.findall(text):
        name = name.lower()
        if not closing:
            stack.append(name)
            counts[name] += 1
        elif not stack or stack.pop() != name:
            return None
    return None if stack else counts


NOTE = "[Nota: "
DIGITS = re.compile(r"\d+")


def damage(source, text):
    """Marcas rotas, que estropearían el libro al aplicar: [motivo…]. source: con los iconos como «⟦1⟧», igual que text."""
    out = []
    if not text.strip():
        return ["está vacía"]
    expected = collections.Counter(name.lower() for closing, name in TAG.findall(source) if not closing)
    if _formatting(text) != expected:
        out.append("las cursivas o negritas (<i>, <b>) del original se perdieron o no se cierran")
    if source.count(NOTE) != text.count(NOTE):
        out.append("las marcas [Nota: …] no coinciden con las del original")
    icons = ICON_MARK.findall(source)
    # Con «Pone ⟦1⟧ en la pared» también se cumple: lo que se escribió se conserva
    if icons and sorted(icons) != sorted(ICON_MARK.findall(text)):
        out.append("los dibujos del texto (⟦1⟧, ⟦2⟧…) no coinciden con los del original")
    return out


def _numbers(text):
    """Los números escritos con cifras, sin separadores de miles: «1,200», «1.200» y «１２００» son el mismo."""
    plain = re.sub(r"(?<=\d)[.,\s](?=\d{3}(?!\d))", "", ICON_MARK.sub("", text))
    return {str(int(n)) for n in DIGITS.findall(plain)}


SENTENCE = re.compile(r"[^.!?…]*[^\W_][^.!?…]*[.!?…]+")


def _sentences(text):
    """Las frases acabadas de un párrafo, en minúsculas y sin los signos de alrededor."""
    return [" ".join(re.findall(r"[\w'’-]+", s)).casefold() for s in SENTENCE.findall(TAG.sub("", text))]


def _sentence_doubts(source, text):
    """Una frase que se quedó en el idioma original, que se repite (la IA que entra en bucle) o que falta o sobra. Entre idiomas
    con letras parecidas: del japonés, las frases no se cuentan igual."""
    there, here, out = _sentences(source), _sentences(text), []
    if any(len(s.split()) >= 4 and s in there for s in here) and here != there:
        out.append("una frase quedó sin traducir")
    if max(collections.Counter(s for s in here if len(s.split()) > 2).values(), default=1) > max(
            collections.Counter(there).values(), default=1):
        out.append("repite una frase")
    ratio = len(text) / max(1, len(source))  # dos frases unidas en una son normales; con mucho menos texto, falta una
    if len(source) >= 60 and (len(here) < len(there) and ratio < 0.72 or len(here) > len(there) and ratio > 1.7):
        out.append(f"es mucho más {'corta' if ratio < 1 else 'larga'} que el original: falta o sobra una frase")
    return out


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
        elif not CJK.search(source) and not out:
            out += _sentence_doubts(source, text)
    out += damage(source, text) if plain else []
    there, here = _numbers(source), _numbers(text)
    from .meaning import converted  # meaning importa este módulo
    # «12» por «doce» vale, y «20 miles» por «32 kilómetros»; «12» por «21», no
    if there - here and here - there and not (dst == "es" and converted(source, text)):
        out.append(f"cambia un número: {', '.join(sorted(there - here))} por {', '.join(sorted(here - there))}")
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
KATAKANA = re.compile("[ァ-ヺー・]+")
WORD = re.compile(r"[^\W_]+")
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
    """Tramos (inicio, fin, término) sin solaparse. terms indica qué términos exigen mayúsculas exactas."""
    found = []
    for term in sorted((t for t in terms if t), key=lambda t: (len(t), terms[t]), reverse=True):
        for match in re.finditer(re.escape(term), source, 0 if terms[term] else re.I):
            start, end = match.span()
            if not _inside(source, start, end) and all(end <= a or start >= b for a, b, _ in found):
                found.append((start, end, term))
    return sorted(found)


def alike(a, b):
    """¿Pueden ser el mismo nombre en dos idiomas? «George» y «Jorge», «Elizabeth» e «Isabel»."""
    return difflib.SequenceMatcher(None, _fold(a), _fold(b), autojunk=False).ratio() >= 0.5


def _name_like(a, b):
    """El motor conserva la forma de nombres adaptados como «George → Jorge»."""
    return " " not in b and (alike(a, b) or bool(KATAKANA.fullmatch(a)))


def _term_cases(glossary, names):
    return {a: a == b or (a[:1].isupper() and _name_like(a, b)) for a, b in glossary} | dict.fromkeys(names, True)


def _inflections(word):
    """Raíces de palabras completas, con plurales como «lápices» y género como «loba»."""
    roots = {_stem(word), _stem(_plural(word))}
    if len(word) > 4 and word.endswith("es") and word[-3] not in "aeiouáéíóú":
        roots.add(_stem(word[:-2]))  # «boxes» conserva la raíz «box»
    return roots | {root[:-1] for root in roots if len(root) == 4 and root.endswith(("a", "o"))}


def unused(source, text, glossary, names=()):
    """Lo que source pide y text no trae: [(original, cómo debe quedar)]. De glossary cuenta la raíz («Encantadas» vale por
    «Encantado») y que no quede el original. De names, los nombres que se quedan como están, el nombre exacto cada vez:
    «Violeta» no es «Violet»."""
    cases = _term_cases(glossary, names)
    there = collections.Counter(term for _, _, term in places(TAG.sub("", source), cases))
    if not there:
        return []
    text = TAG.sub("", text)
    roots = {root for word in WORD.findall(text.lower()) for root in _inflections(word)}

    def times(word):
        return len(places(text, {word: cases[word]}))

    def translated(word):
        return bool(roots & _inflections(word) or CJK.search(word) and places(text, {word: False}))

    def changed(name):
        written = times(name)
        # Con menos veces puede bastar (el español calla el sujeto), salvo que haya otro nombre que se le parece
        return not written or written < there[name] and any(
            w[0].isupper() and w not in source and alike(name, w) for w in re.findall(r"[^\W\d_]{2,}", text))

    return ([(a, b) for a, b in glossary if b and there[a] and (a.casefold() not in b.casefold() and times(a) or
             not all(translated(w) for w in WORD.findall(b.lower()) if w not in ARTICLES))]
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
