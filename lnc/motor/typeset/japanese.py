"""Lo japonés en un PDF: su letra, su sangría, sus separadores y sus renglones justificados, que MuPDF no sabe poner."""

import re
from bisect import bisect_left
from dataclasses import dataclass

from lnc.motor.convert.fonts import JAPANESE_FACES, japanese_face
from lnc.motor.convert.language import mostly_japanese

FONT = "lnc-reader/mincho.ttf"  # su sitio en el archivo de la maquetación
# La negrita, en la letra de palo seco: así se destaca en un libro japonés, y esta no trae negrita
CSS = f"""@font-face {{ font-family: "lnc-mincho"; src: url("{FONT}"); }}
.lnc-ja {{ font-family: "lnc-mincho"; }}
.lnc-ja b, .lnc-ja strong {{ font-family: sans-serif; }}
"""
MAX_SLACK = 4  # em: lo que puede faltarle a un renglón cortado por las reglas japonesas; más, es un salto de línea

_BLOCK = re.compile(r"<(p|li)\b([^>]*)>(.*?)</\1>", re.S)
_READING = re.compile(r"<r[tp]\b.*?</r[tp]>", re.S)
_TAG = re.compile(r"<[^>]*>")
_SPACES = re.compile(r"^((?:\s*<[^>]+>)*)\s*\u3000+")
_FAMILY = re.compile(r"(?:^|[}\n,])\s*(?:body|p)\s*(?:,[^{}]*)?\{[^}]*?font-family\s*:\s*([^;}]+)")
_ALIGN = re.compile(r"(?:^|[}\n,])\s*(?:body|p)\s*(?:,[^{}]*)?\{[^}]*?text-align\s*:\s*(\w+)")


def in_mincho(css):
    """¿Lleva remates y no tiene japonés la letra del texto? MuPDF lo escribiría en una de palo seco."""
    family = (_FAMILY.findall(css) or ["serif"])[-1].split(",")[0].strip(" \"'")
    return not family.startswith("sans") and japanese_face(family) == JAPANESE_FACES[0]


def justified(css):
    return (_ALIGN.findall(css) or [""])[-1] == "justify"


def dress(body, mincho, indented):
    """body con la clase de CSS en sus párrafos en japonés (mincho) y sin el espacio ancho que los sangra, si ya los sangra el
    estilo (indented)."""
    from lnc.motor.faithful.markup import _add_class  # faithful importa convert, que nos importa

    def block(m):
        inner = m[3]
        text = _TAG.sub("", _READING.sub("", inner)).strip()
        if not text or not mostly_japanese(text):
            return m[0]
        opening = f"<{m[1]}{m[2]}>"
        return (_add_class(opening, "lnc-ja") if mincho else opening) + (
            _SPACES.sub(r"\1", inner) if indented else inner) + f"</{m[1]}>"
    return _BLOCK.sub(block, body)


def center_breaks(body, signs):
    """body con los párrafos que solo llevan uno de los signos de separador de escena (signs) centrados y sin sangría."""
    from lnc.motor.faithful.markup import _with_css

    def block(m):
        if _TAG.sub("", m[3]).strip() not in signs:
            return m[0]
        return _with_css(f"<{m[1]}{m[2]}>", "text-align: center; text-indent: 0") + _SPACES.sub(r"\1", m[3]) + f"</{m[1]}>"
    return _BLOCK.sub(block, body) if signs else body


@dataclass
class Stretch:
    """Un renglón que se reparte hasta el margen: cada letra se aparta en proporción a su sitio."""
    base: float
    size: float
    x0: float
    last: float  # dónde empieza su última letra
    slack: float

    def moved(self, x):
        return x + self.slack * min(max((x - self.x0) / (self.last - self.x0), 0), 1)

    def at(self, dx, dy):
        return Stretch(self.base + dy, self.size, self.x0 + dx, self.last + dx, self.slack)


def find(stretches, y):
    """El renglón de stretches, por su base de arriba abajo, al que pertenece una letra con su base en y, o None."""
    n = bisect_left(stretches, y, key=lambda s: s.base + .3 * s.size)
    return stretches[n] if n < len(stretches) and y >= stretches[n].base - .7 * stretches[n].size else None


def stretches(lines, japanese, paragraphs, drawings):
    """[Stretch] de los renglones japoneses de la tira que no llegan al margen. MuPDF justifica abriendo los espacios, y el
    japonés no los tiene. japanese: las líneas que lo son, por su id(); paragraphs: sus cajas; drawings: las de lo que no es
    letra, que no se mueve. Ajusta el final de sus líneas."""
    out = []
    for box in paragraphs:
        rows = []
        for line in sorted((ln for ln in lines if box.y0 <= ln.base <= box.y1 and box.x0 - 1 <= ln.x0 <= box.x1), key=lambda ln: ln.base):
            if rows and abs(rows[-1][0].base - line.base) < 1:
                rows[-1].append(line)
            else:
                rows.append([line])
        if all(abs(min(ln.x0 for ln in row) - box.x0 + max(ln.x1 for ln in row) - box.x1) < 1 for row in rows):  # centrado
            continue
        for row in rows[:-1]:  # el último, sin justificar
            x0, end = min(ln.x0 for ln in row), max(row, key=lambda ln: ln.x1)
            slack, top, foot = box.x1 - end.x1, end.base - end.size, end.base + .3 * end.size
            if (not .1 < slack <= MAX_SLACK * end.size or end.x1 - x0 < 5 * end.size or not any(id(ln) in japanese for ln in row)
                    or any(d.y0 < foot and d.y1 > top and d.height < 3 * end.size and d.x0 < end.x1 and d.x1 > x0 for d in drawings)):
                continue
            out.append(Stretch(end.base, end.size, x0, end.x1 - end.size, slack))
            end.x1 += slack
    return sorted(out, key=lambda s: s.base)
