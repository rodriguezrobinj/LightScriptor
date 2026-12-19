"""Comprobaciones de nombres propios, honoríficos y glosario de la serie."""

import collections
import os
import re

from lnc.motor.convert.language import counted, glossary_fixes, honorific_fixes
from lnc.motor.convert.markup import TAGS, _line, _plain

from .model import Issue, _around
from .typos import ENGLISH, _beside_icons


# Un nombre propio a mitad de frase: mayúscula tras una minúscula o una coma (al principio de la frase, cualquier
# palabra la lleva)
MID_NAME = re.compile(r"(?<=[a-záéíóúñ,;] )([A-ZÁÉÍÓÚÑ][a-záéíóúñ]{3,})\b")


def _one_apart(rare, common):
    """¿Una letra de diferencia, ni la primera ni las dos últimas? «Rimiru»/«Rimuru» sí; «Zeta»/«Beta» (otro
    personaje), «Tino»/«Tina» o «Mágicas»/«Mágicos» (otro género) y «Rey»/«Reyes» (el plural) no."""
    if abs(len(rare) - len(common)) > 1 or rare[0] != common[0] or rare[-2:] != common[-2:]:
        return False
    if len(rare) == len(common):
        return sum(a != b for a, b in zip(rare, common)) == 1
    short, long = sorted((rare, common), key=len)
    return any(long[:i] + long[i + 1:] == short for i in range(1, len(long) - 2))


def _name_variants(blocks):
    """Nombre escrito de dos formas: un nombre propio que sale poco (3 veces o menos) a una letra de otro mucho
    más usado (8 veces más) es casi siempre una errata del traductor («Nagsuki» entre muchos «Natsuki», Re Zero 1).
    Una palabra inglesa no («Good» y «Gold», Mitsuha 6), ni una forma que sale a menudo («Tiro» 18 veces junto a
    «Tino», Nageki 1: otro nombre). El arreglo pone la forma más usada."""
    counts, where = collections.Counter(), collections.defaultdict(list)
    for k, b in enumerate(blocks):
        if b.kind == "p":
            for name in MID_NAME.findall(_plain(b)):
                counts[name] += 1
                if k not in where[name]:
                    where[name].append(k)
    common = [name for name, n in counts.items() if n >= 8]
    found = []
    for rare, n in counts.items():
        if n > 3 or rare.lower() in ENGLISH:
            continue
        best = max((c for c in common if c != rare and counts[c] >= 8 * n and _one_apart(rare, c)),
                   key=counts.get, default=None)
        if not best:
            continue
        word = re.compile(rf"(?<![\w]){re.escape(rare)}(?![\w])")
        for k in where[rare]:
            line, plain = _line(blocks[k], k), _plain(blocks[k])
            fixed = word.sub(best, line)
            before = _around(plain, *next(word.finditer(plain)).span())
            found.append(Issue("name-variant", k, blocks[k].page, "Menor", "Nombre escrito de dos formas",
                               f"«{rare}» sale {counted(n, 'vez', 'veces')} y «{best}», {counts[best]}: puede ser el "
                               "mismo nombre mal escrito.",
                               "Si es el mismo personaje, arréglalo; si son dos distintos, ignora el aviso.",
                               before, word.sub(best, before), (k, k + 1, fixed) if fixed != line else None,
                               text=rare))
    return found


def prepare_honorifics(blocks):
    """Construye la tabla y expresión regular de honoríficos incoherentes del libro."""
    honorifics = honorific_fixes([_plain(b) for b in blocks if b.kind == "p"])
    pattern = re.compile(r"(?<![\w-])(" + "|".join(sorted(map(re.escape, honorifics), key=len, reverse=True))
                         + r")(?![\w-])", re.I) if honorifics else None
    return honorifics, pattern


def prepare_glossary(book, glossary):
    """Construye la tabla y expresión regular de nombres distintos al glosario de la serie."""
    named = glossary_fixes(book, glossary) if glossary else {}
    pattern = re.compile(r"(?<![\w-])(" + "|".join(sorted(map(re.escape, named), key=len, reverse=True))
                         + r")(?![\w-])") if named else None
    return named, pattern


def check_honorific(ctx, k, b, line, bare, text):
    """Aviso si el párrafo usa una forma minoritaria de un honorífico."""
    m = ctx.honorific.search(bare) if ctx.honorific else None
    if not m:
        return []
    honorifics, honorific = ctx.honorifics, ctx.honorific
    fixed = _beside_icons(lambda s: honorific.sub(lambda h: (str.upper if h[0][:1].isupper() else str.lower)(
        honorifics[h[0].lower()][0][:1]) + honorifics[h[0].lower()][0][1:], s), line)
    best, n_best, n_here = honorifics[m[0].lower()]
    before, after = TAGS.sub("", line), TAGS.sub("", fixed)
    n = len(os.path.commonprefix([before, after]))
    return [Issue("honorific", k, b.page, "Menor", "Honorífico escrito de varias formas",
                  f"El libro escribe «{best}» {counted(n_best, 'vez', 'veces')} y «{m[0]}» "
                  f"{counted(n_here, 'vez', 'veces')}: mejor una sola forma.",
                  f"Unificarlo en «{best}».", _around(before, n, n),
                  _around(after, n, n + len(after) - len(before)), (k, k + 1, fixed), text)]


def check_glossary(ctx, k, b, line, bare, text):
    """Aviso si el párrafo escribe un nombre distinto al glosario de la serie."""
    m = ctx.names.search(bare) if ctx.names else None
    if not m:
        return []
    named, names = ctx.named, ctx.names
    fixed = _beside_icons(lambda s: names.sub(lambda h: named[h[0]], s), line)
    before, after = TAGS.sub("", line), TAGS.sub("", fixed)
    n = len(os.path.commonprefix([before, after]))
    return [Issue("glossary", k, b.page, "Menor", "Nombre distinto al glosario",
                  f"El glosario de la serie escribe «{named[m[0]]}»; aquí sale «{m[0]}».",
                  f"Cambiarlo por «{named[m[0]]}». Si las dos formas valen, añade esta al glosario.",
                  _around(before, n, n), _around(after, n, n + len(after) - len(before)),
                  (k, k + 1, fixed), text)]
