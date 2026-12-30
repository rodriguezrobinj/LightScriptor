"""Cuánto se equivoca una lectura frente al texto bueno."""
import re
import unicodedata

CJK = re.compile(r"[぀-ヿ㐀-鿿]")


def distance(a, b):
    """Cambios, altas y bajas para ir de a a b (Levenshtein)."""
    if len(a) < len(b):
        a, b = b, a
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (x != y))
    return row[-1]


def error_rates(read, good):
    """(errores por letra, errores por palabra), de 0 a 1 o más. Los espacios no cuentan como letras; en japonés y chino, sin espacios
    entre palabras, la segunda es la de las letras."""
    read, good = (unicodedata.normalize("NFKC", t) for t in (read, good))
    letters = ["".join(t.split()) for t in (read, good)]
    by_letter = distance(*letters) / max(1, len(letters[1]))
    if len(CJK.findall(good)) > len(letters[1]) / 3:
        return by_letter, by_letter
    return by_letter, distance(read.split(), good.split()) / max(1, len(good.split()))
