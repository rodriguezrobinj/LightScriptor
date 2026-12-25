"""El libro en párrafos para traducir: claves, prefijos, iconos, lotes y las marcas que el motor estropea."""
import hashlib
import re

from lnc.motor import convert

from .engines import AI

LIMITS = {"google": (25, 4500), "gcloud": (100, 25000), "deepl": (50, 30000), "openai": (40, 9000), "anthropic": (40, 9000)}  # párrafos, letras

CJK = re.compile(r"[぀-ヿ㐀-鿿가-힯]")  # kana, hanzi y hangul

LETTER = re.compile(r"[^\W\d_]")
TAG = re.compile(r"<\s*(/?)\s*([ibIB])\s*>")  # Google a veces devuelve "< i>" o "</ I>"
NOTE_WORD = re.compile(r"\[[^\W\d_]{2,12}\s?:\s*")  # "[Note: " de vuelta a "[Nota: ", la marca del editor
# Icono del texto (convert.ICON) mientras se traduce: su PNG en base64 son miles de letras que se pagan y la IA rompe
ICON_MARK = re.compile(r"⟦(\d+)⟧")


def key(text):
    """Clave de un párrafo original: la traducción se encuentra aunque el párrafo cambie de sitio."""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def _split(line, kind):
    """(prefijo, texto) de una línea de section_text: "# " de un título, "<center>" de un párrafo centrado,
    "<marco>" de uno en recuadro, "<derecha>" de uno a la derecha. El prefijo no se traduce ni cuenta para la clave."""
    prefix, text = convert.split_prefix(line)
    return (prefix, text) if (prefix == "# ") == (kind == "heading") else ("", line)


def _hide_icons(text):
    """Los iconos del texto como «⟦1⟧», «⟦2⟧»… en su orden: es lo que se traduce y lo que da la clave."""
    n = iter(range(1, 1000))
    return convert.ICON_TAG.sub(lambda _: f"⟦{next(n)}⟧", text) if "icono" in text else text


def _show_icons(source, text):
    """La traducción text con los iconos de source donde quedaron sus marcas; los que el motor quitó, al final
    del párrafo: mejor fuera de sitio que perdidos."""
    icons, used = convert.ICON_TAG.findall(source), set()

    def put(m):
        i = int(m[1]) - 1
        if i < len(icons) and i not in used:
            used.add(i)
            return icons[i]
        return ""

    text = ICON_MARK.sub(put, text)
    return " ".join([text] + [icon for i, icon in enumerate(icons) if i not in used])


def units(book, start, end):
    """Párrafos y títulos de los bloques start..end-1 que tienen letras: [(bloque, prefijo, texto)]."""
    out = []
    for k in range(start, end):
        b = book.blocks[k]
        if b.kind in ("p", "heading"):
            prefix, text = _split(convert._line(b, k), b.kind)
            if LETTER.search(text):
                out.append((k, prefix, _hide_icons(text)))
    return out


def translated_section(book, start, end, done):
    """Texto de section_text de start..end-1 con cada párrafo traducido si su clave está en done."""
    lines = []
    for k in range(start, end):
        b, line = book.blocks[k], convert._line(book.blocks[k], k)
        if b.kind in ("p", "heading"):
            prefix, text = _split(line, b.kind)
            new = " ".join(str(done.get(key(_hide_icons(text))) or "").split())  # un salto de línea partiría el párrafo
            if new:
                line = prefix + _show_icons(text, new)
        lines.append(line)
    return "\n\n".join(lines)


def batches(texts, kind):
    """Lotes de índices de texts que caben en una petición del tipo de motor."""
    most, letters = LIMITS[kind]
    out, size = [], 0
    for n, text in enumerate(texts):
        # Una letra japonesa o china da unas tres en español: la respuesta de la IA no debe cortarse a medias
        weight = len(text) + (2 * len(CJK.findall(text)) if kind in AI else 0)
        if out and len(out[-1]) < most and size + weight <= letters:
            out[-1].append(n)
            size += weight
        else:
            out.append([n])
            size = weight
    return out


def _fix(source, out):
    """Arregla lo que el motor pudo estropear de las marcas: etiquetas con espacios y la palabra «Nota»."""
    out = TAG.sub(lambda m: f"<{m[1]}{m[2].lower()}>", out.strip())
    return NOTE_WORD.sub("[Nota: ", out) if "[Nota: " in source else out
