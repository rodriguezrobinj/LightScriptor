"""Líneas como las de Word: un párrafo justificado encoge sus espacios para meter una palabra más. MuPDF no sabe encoger;
aquí se calculan esas líneas y sus espacios se escriben más estrechos, y él las estira hasta el margen como a las demás."""
import html as html_lib
import re

import pymupdf

from lnc.motor.convert.fonts import find_system_font, font_data

_TOKEN = re.compile(r"<[^>]*>|[^<]+")
_NAME = re.compile(r"</?\s*([\w:.-]+)")
_PIECE = re.compile(r"\s+|[^\s\u2014\u2013/-]*[\u2014\u2013/-]+|[^\s\u2014\u2013/-]+")
_PLAIN = {"html", "body", "section", "div", "main", "article"}
_OPENER = re.compile(r'class="[^"]*\b(?:brk|adorno)\b')  # como en design.reference.reference_css
_INLINE = {"i": (0, 1), "em": (0, 1), "b": (1, 0), "strong": (1, 0), "a": (0, 0), "span": (0, 0)}


class _Face:
    """Los avances de una cara, en partes de su tamaño."""

    def __init__(self, path, index):
        self.font, self.known = pymupdf.Font(fontbuffer=font_data(path, index)), {}
        self.tracking = 0

    def width(self, text):
        total = 0
        for char in text:
            if char not in self.known:
                self.known[char] = self.font.glyph_advance(ord(char)) if self.font.has_glyph(ord(char)) else None
            if self.known[char] is None:
                return None
            total += self.known[char] + self.tracking
        return total


def faces_of(family, tracking=0):
    """{(negrita, cursiva): _Face} de una letra del equipo."""
    out = {}
    for weight, slant, path, index in find_system_font(family):
        face = out[int(int(weight or 400) >= 600), int(slant == "italic")] = _Face(path, index)
        face.tracking = tracking
    return out


def pick(faces, bold, italic):
    """La cara pedida, o la que haya: una letra de adorno solo tiene una, llame como llame su estilo."""
    return faces.get((int(bool(bold)), int(bool(italic)))) or next(iter(faces.values()), None)


def _paragraph(content, faces, width, indent, shrink, drop=None):
    """El contenido de un <p> con los espacios de sus líneas encogidas más estrechos, o tal cual. drop: (hueco, líneas) que deja
    a su izquierda una letra capital; lleva un blanco de ese ancho al empezar cada una. None si no se puede."""
    same = None if drop else content
    pieces, look, out = [], [(0, 0)], []  # pieces: [(ancho, es espacio, dónde está en out)]
    for token in _TOKEN.findall(content):
        if token[0] == "<":
            name = _NAME.match(token)
            if not name or name[1] not in _INLINE or "style=" in token or "class=" in token:
                return same
            if token[1] == "/":
                if len(look) == 1:  # se abrió antes de la letra capital
                    return same
                look.pop()
            elif not token.endswith("/>"):
                look.append(tuple(a | b for a, b in zip(look[-1], _INLINE[name[1]])))
            out.append(token)
            continue
        face = faces.get(look[-1])
        if not face:
            return same
        for piece in _PIECE.findall(html_lib.unescape(token)):
            wide = face.width(" " if piece.isspace() else piece)
            if wide is None or "\xad" in piece or "\xa0" in piece:
                return same
            pieces.append((wide, piece.isspace(), len(out)))
            out.append(html_lib.escape(piece, quote=False))
    gap, rows = drop or (0, 0)
    room, line, natural, spaces, tight = width - gap - indent, [], 0, 0, False
    marks, starts = set(), [0]  # starts: el trozo con el que empieza cada línea

    def close():
        nonlocal line, natural, spaces, tight, room
        if tight:
            marks.update(line)
        line, natural, spaces, tight, room = [], 0, 0, False, width - gap * (len(starts) < rows)

    pending = None  # el espacio que solo cuenta si detrás cabe algo
    for wide, blank, at in pieces:
        if blank:
            pending = (wide, at) if natural else None
            continue
        lead = pending[0] if pending else 0
        total, count = natural + lead + wide, spaces + lead
        if natural and total > room:
            if total - shrink * count > room:
                close()
                starts.append(at)
                total, count, pending = wide, 0, None
            else:
                tight = True
        if pending:
            line.append(pending[1])
        natural, spaces, pending = total, count, None
    if tight:  # la última línea no se estira: solo se encoge si no cabía
        marks.update(line)
    for at in marks:
        out[at] = f'<span style="font-size:{100 * (1 - shrink):g}%"> </span>'
    if drop:
        if len(starts) < rows or not faces.get((0, 0)) or not faces[0, 0].width(chr(160)):  # la letra taparía el párrafo siguiente
            return None
        for at in starts[1:rows]:
            # un espacio duro y no un dibujo: MuPDF parte la línea entre un dibujo y su palabra
            out[at] = f'<span style="font-size:{gap / faces[0, 0].width(chr(160)):.4g}em;line-height:0">&#160;</span>' + out[at]
    return "".join(out)


def drop_cap(letter, rest, cap, main, size, width):
    """Una letra capital que baja varias líneas, con el texto a su lado, o "" si no se puede. MuPDF no sabe apartar el texto."""
    closing = re.match(r"(?:</\w+>)*", rest)[0]  # la letra iba sola en su cursiva o su color
    rest = rest[len(closing):]
    face = pick(faces_of(cap.get("family", main["family"])), cap.get("bold"), cap.get("italic"))
    wide = face and face.width(html_lib.unescape(letter))
    if not wide:
        return ""
    after, indent = cap.get("gap", 3), cap.get("indent", 0)
    body = _paragraph(rest, faces_of(main["family"], main.get("tracking", 0)), width / size, indent / size, main.get("shrink", 0),
                      ((wide * cap["size"] + after) / size, cap["lines"]))
    fall = cap.get("fall", (cap["lines"] - 1) * main.get("leading", 1.2) * size)
    return body and (f'<span style="font-family:\'{cap.get("family", main["family"])}\';font-size:{cap["size"]}pt;line-height:0;'
                     f'vertical-align:-{fall:.2f}pt;font-weight:{"bold" if cap.get("bold") else "normal"};'
                     f'font-style:{"italic" if cap.get("italic") else "normal"};color:{cap.get("color", "#000000")}">{letter}</span>{closing}'
                     f'<img src="lnc-reader/blank.png" style="width:{after + indent:.4g}pt;height:1pt"/>{body}')


def tighten(body, family, size, width, indent, shrink, tracking=0, first=None):
    """El cuerpo del XHTML con las líneas de sus párrafos corrientes partidas como en Word. Medidas en puntos. first: la sangría
    del que va detrás de un título o un separador, si es otra."""
    faces = faces_of(family, tracking)
    if not faces or not shrink:
        return body
    first = indent if first is None else first
    out, stack, start, opens = [], [], None, False  # start: dónde empezó, en out, el párrafo abierto; opens: es el primero de su escena
    for token in _TOKEN.findall(body):
        name = _NAME.match(token)[1] if token[0] == "<" and _NAME.match(token) else ""
        if name == "p":
            if token[1] != "/":
                plain = all(tag in _PLAIN and not odd for tag, odd in stack) and "class=" not in token and "style=" not in token
                start = len(out) + 1 if plain else None
            elif start is not None:
                content = "".join(out[start:])
                out[start:] = [_paragraph(content, faces, width / size, (first if opens else indent) / size, shrink)]
                start, opens = None, False
        elif name in _PLAIN or name in ("blockquote", "li", "td", "th"):
            if token[1] == "/":
                if stack:
                    stack.pop()
            elif not token.endswith("/>"):
                stack.append((name, "class=" in token or "style=" in token))
        if name and token[1] != "/" and name not in _INLINE and name not in ("img", "br"):
            opens = name in ("h1", "h2") or bool(_OPENER.search(token)) or opens and start is not None
        out.append(token)
    return "".join(out)
