"""Lo que conviene mirar en una traducción. Son señales, no certezas: se cuentan cosas que se ven en los dos textos sin entenderlos."""
import re

from lnc.motor.translate.checks import doubts
from lnc.motor.translate.segments import CJK, TAG

OMITTED, ADDED, NEGATION, NUMBERS, NAMES, ADDRESS, TERMS, MEANING, FORMAT = (
    "Omisión", "Añadido", "Negación", "Cifras", "Nombres", "Tratamiento", "Términos", "Sentido", "Formato")
KINDS = (OMITTED, ADDED, NEGATION, NUMBERS, NAMES, ADDRESS, TERMS, MEANING, FORMAT)
_NO = {
    "en": re.compile(r"\b(?:no|not|never|nothing|nobody|none|without|neither|nor|cannot|nowhere)\b|n['’]t\b", re.I),
    "es": re.compile(r"\b(?:no|nunca|jamás|nadie|nada|ning[uú]n[oa]?s?|sin|tampoco|ni)\b", re.I),
    "ja": re.compile(r"ない|なかった|なく|なけれ|ません|ずに|ぬ(?:[。、」]|$)"),
    "zh": re.compile(r"[不没無无未别別]")}
# «¿No vienes?» y «Aren't you coming?» casan; «No, espera» y «Wait» no son un cambio de sentido
_TAG_NO = re.compile(r"\b(?:no,|¿no\?|no\?|, no\b)|\bno (?:doubt|matter|longer)\b", re.I)
HONORIFIC = re.compile(r"-(?:san|kun|chan|sama|sensei|senpai|dono|nii|nee)\b", re.I)
HONORIFIC_JA = re.compile(r"[ァ-ヿ一-鿿](さん|くん|君|ちゃん|様|さま|先生|先輩|殿)")
_KIND_OF = (("cambia un número", NUMBERS), ("glosario", TERMS), ("quedó sin traducir", MEANING), ("caracteres del idioma", MEANING),
            ("más corta", OMITTED), ("más larga", ADDED), ("repite una frase", ADDED))


def _lang(code):
    return code.split("-")[0].lower()


def _negated(text, lang):
    found = _NO.get(_lang(lang))
    return None if found is None else len(found.findall(_TAG_NO.sub(" ", TAG.sub("", text))))


def signals(source, text, src, dst, glossary=(), names=()):
    """[(clase, explicación)] de una pareja. names: [(como sale en el original, como va en la traducción)]."""
    source, text = source.strip(), text.strip()
    if not source and not text:
        return []
    if not text:
        return [(OMITTED, "este párrafo del original no tiene traducción")]
    if not source:
        return [(ADDED, "este párrafo no está en el original")]
    out = []
    for why in doubts(source, text, dst, glossary):
        out.append((next((kind for mark, kind in _KIND_OF if mark in why), FORMAT), why))
    if _lang(src) == "auto":
        src = "ja" if CJK.search(source) else "en"
    there, here = _negated(source, src), _negated(text, dst)
    if None not in (there, here) and bool(there) != bool(here):
        out.append((NEGATION, "el original niega y la traducción no" if there else "la traducción niega y el original no"))
    asked, answers = bool(re.search("[?？]", source)), bool(re.search("[?？]", text))
    if asked != answers:
        out.append((MEANING, "el original pregunta y la traducción no" if asked else "la traducción pregunta y el original no"))
    low = text.casefold()
    lost = [f"{a} → {b}" for a, b in names if a and b and re.search(rf"(?<!\w){re.escape(a)}(?!\w)" if not CJK.search(a) else re.escape(a), source)
            and not any(w.casefold() in low for w in (b, *b.split()) if len(w) > 2 or w == b)]
    if lost:
        out.append((NAMES, "no sale " + ", ".join(lost)))
    if HONORIFIC.search(text) and not (HONORIFIC.search(source) or HONORIFIC_JA.search(source)):
        out.append((ADDRESS, "la traducción añade un honorífico que el original no tiene"))
    elif HONORIFIC.search(source) and not HONORIFIC.search(text) and re.search(r"\b(?:tú|vos)\b", text, re.I):
        out.append((ADDRESS, "el original trata con honorífico y la traducción, de tú"))
    return out


def trust(aligned, found):
    """(confianza de 0 a 1, por qué) de una pareja: lo bien que casan los dos párrafos menos lo que piden las señales."""
    heavy = sum(.25 if kind in (OMITTED, NEGATION, NUMBERS, MEANING) else .1 for kind, _ in found)
    return round(max(0, aligned - heavy), 2), [f"{kind}: {why}" for kind, why in found]
