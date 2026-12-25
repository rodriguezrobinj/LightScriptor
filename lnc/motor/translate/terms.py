"""Términos del original y cómo se tradujeron: los que cambian de un párrafo a otro y los párrafos parecidos."""
import collections
import difflib
import re

from .checks import ARTICLES, _stem, places
from .segments import TAG

WORD = re.compile(r"[^\W\d_][\w'’-]*")
KATAKANA = re.compile(r"[ァ-ヺー]{2,}")
SENTENCE_START = set('.!?…"“”«»—–:;([¿¡')  # tras esto, la mayúscula es de empezar frase, no de nombre
# Palabras que no empiezan ni acaban la forma de un término: «la Secta de la Bruja» es «Secta de la Bruja»
BORDER = ARTICLES | {"de", "del", "al", "y", "e", "en", "of", "and", "to", "in"}
LINKS = {"of", "the", "de", "no"}  # palabras en minúscula dentro de un nombre: «Cult of Diablos»
POSSESSIVE = re.compile(r"['’]s$")
DICE = 0.5  # coincidencia mínima entre un término y una forma para darla por su traducción


def _terms(source):
    """Términos de un párrafo original que merece la pena seguir: rachas de hasta 3 palabras con mayúscula que no
    empiezan frase (nombres, lugares, técnicas) y palabras en katakana."""
    plain = TAG.sub("", source)
    found, run, links, last = set(KATAKANA.findall(plain)), [], [], 0

    def close():
        if run and (len(run) > 1 or len(run[0]) >= 3):
            found.add(" ".join(run))
        run.clear()
        links.clear()

    for m in WORD.finditer(plain):
        word, before = POSSESSIVE.sub("", m.group(0)), plain[:m.start()].rstrip()
        if run and plain[last:m.start()] != " ":
            close()
        capital = word[:1].isupper() and word.replace("’", "'").split("'")[0] != "I"  # «I’m» no es un nombre
        if capital and (run or (before and before[-1] not in SENTENCE_START)) and len(run) + len(links) < 5:
            run += links + [word]  # «Cult of Diablos»: el enlace entra si lo sigue otra mayúscula
            del links[:]
        elif run and not links and word in LINKS:
            links.append(word)
        else:
            close()
        if m.group(0) != word:  # tras un posesivo empieza otra cosa: «Lalanoa’s Sword»
            close()
        last = m.end()
    close()
    return found


def _grams(text):
    """{n-grama de raíces: cómo está escrito} de una traducción, de 1 a 4 palabras, sin artículos en los bordes."""
    words, out = WORD.findall(TAG.sub("", text)), {}
    low = [w.lower() for w in words]
    for i in range(len(words)):
        if low[i] in BORDER:
            continue
        for j in range(i + 1, min(i + 4, len(words)) + 1):
            if low[j - 1] not in BORDER:
                out.setdefault(tuple(_stem(w) for w in low[i:j]), " ".join(words[i:j]))
    return out


def inconsistent(pairs, glossary=()):
    """Términos del original traducidos de varias formas: [(término, [(forma, [claves de sus párrafos])])], cada uno
    con sus formas de más a menos usada. pairs: [(clave, original, traducción)]. Sin IA: la forma de un término es
    el grupo de palabras que más coincide con él (Dice) en las traducciones de los párrafos donde sale."""
    pairs = [p for p in pairs if p[2].strip()]
    seen = collections.Counter(t for _, source, _ in pairs for t in _terms(source))
    equivalents = {a.strip(): b.strip() for a, b in glossary if a.strip() and b.strip()}
    terms = {t for t, n in seen.items() if n >= 3} | equivalents.keys()
    grams = [_grams(text) for _, _, text in pairs]
    total = collections.Counter(g for found in grams for g in found)
    out = []
    for term in terms:
        longer = [t for t in set(seen) | terms if t != term and term in t]  # «Witch» no cuenta donde dice «Witch Cult»
        cut = re.compile("|".join(sorted(map(re.escape, longer), key=len, reverse=True))) if longer else None
        word = re.compile(rf"(?<!\w){re.escape(term)}(?!\w)")
        left = {n for n, (_, source, _) in enumerate(pairs)
                if term in source and word.search(cut.sub(" ", source) if cut else source)}
        if len(left) < 3:
            continue
        forms, proper = [], term[:1].isupper()
        if equivalent := equivalents.get(term):
            # Los párrafos conformes ya tienen una forma conocida y no alimentan la inferencia.
            approved = sorted(n for n in left if places(TAG.sub("", pairs[n][2]), {equivalent: False}))
            if approved:
                forms.append((equivalent, [pairs[n][0] for n in approved]))
                left.difference_update(approved)
        while len(left) >= 2:
            here = collections.Counter(g for n in left for g in grams[n])
            scored = {g: 2 * n / (len(left) + total[g]) for g, n in here.items() if n >= 2}
            best = max(scored.values(), default=0)
            if best < DICE:
                break
            written = {g: next(grams[n][g] for n in left if g in grams[n]) for g, score in scored.items()
                       if score >= max(DICE, 0.8 * best)}
            # De las que casi empatan, la que más mayúsculas conserva (un nombre las lleva también traducido) y la más
            # larga: «Culto de la Bruja» antes que «Bruja», que comparten las dos formas
            gram = max(written, key=lambda g: (sum(w[:1].isupper() for w in written[g].split()) if proper else 0,
                                               len(g), scored[g]))
            mine = sorted(n for n in left if gram in grams[n])
            written = collections.Counter(grams[n][gram] for n in mine).most_common(1)[0][0]
            forms.append((written, [pairs[n][0] for n in mine]))
            left -= set(mine)
        if len(forms) >= 2:
            out.append((term, sorted(forms, key=lambda f: -len(f[1]))))
    return sorted(out, key=lambda t: (-sum(len(keys) for _, keys in t[1][1:]), t[0]))


def similar(text, sources, least=0.75):
    """(original, parecido de 0 a 1) del texto de sources que más se parece a text, o None si ninguno llega a
    least. Para reutilizar la traducción de un párrafo casi igual de otro tomo; uno corto se parece a cualquiera."""
    if len(text) < 30:
        return None
    matcher, best = difflib.SequenceMatcher(None, autojunk=False), None
    matcher.set_seq2(text)
    for source in sources:
        if source == text or not 0.6 * len(text) <= len(source) <= 1.6 * len(text):
            continue
        matcher.set_seq1(source)
        # Las dos cotas baratas primero: la comparación entera, con miles de párrafos, tardaría
        if matcher.real_quick_ratio() >= least and matcher.quick_ratio() >= least:
            ratio = matcher.ratio()
            if ratio >= least and (best is None or ratio > best[1]):
                best = source, ratio
    return best
