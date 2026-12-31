"""El libro en párrafos para traducir: claves, prefijos, iconos, lotes y las marcas que el motor estropea."""
import hashlib
import re

from lnc.motor import convert

from .engines import AI
from .transport import TranslateError

LIMITS = {"google": (25, 4500), "gcloud": (100, 25000), "deepl": (50, 30000), "openai": (40, 9000),
          "anthropic": (40, 9000), "opencode": (25, 6000), "cli": (25, 6000)}  # párrafos, letras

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
    """La traducción text con los iconos de source donde quedaron sus marcas, cada uno una sola vez; los que el motor
    quitó, al final del párrafo: mejor fuera de sitio que perdidos. Una marca que no es de ninguno desaparece, salvo que
    source no tenga iconos: entonces «⟦1⟧» es texto del libro."""
    icons, used = convert.ICON_TAG.findall(source), set()
    if not icons:
        return text

    def put(m):
        i = int(m[1])
        if not 1 <= i <= len(icons) or i in used:  # icons[-1] es válido en Python: con ⟦0⟧ salía dos veces el último
            return ""
        used.add(i)
        return icons[i - 1]

    text = ICON_MARK.sub(put, text)
    return " ".join([text] + [icon for i, icon in enumerate(icons, 1) if i not in used])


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
    """Texto de section_text de start..end-1 con cada párrafo traducido. done: {número de bloque o clave del texto:
    traducción}; por bloque, dos párrafos iguales pueden decir cosas distintas."""
    lines = []
    for k in range(start, end):
        b, line = book.blocks[k], convert._line(book.blocks[k], k)
        if b.kind in ("p", "heading"):
            prefix, text = _split(line, b.kind)
            new = done.get(k) or done.get(key(_hide_icons(text))) or ""
            new = " ".join(str(new).split())  # un salto de línea partiría el párrafo
            if new:
                line = prefix + _show_icons(text, new)
        lines.append(line)
    return "\n\n".join(lines)


def weight(text, kind):
    """Lo que ocupa un párrafo en una petición. Una letra japonesa o china da unas tres en español: la respuesta de la IA
    no debe cortarse a medias."""
    return len(text) + (2 * len(CJK.findall(text)) if kind in AI else 0)


def batches(texts, kind, letters=None):
    """Lotes de índices de texts que caben en una petición del tipo de motor. letters: menos letras que las de siempre."""
    most, room = LIMITS[kind]
    room = min(room, letters or room)
    out, size = [], 0
    for n, text in enumerate(texts):
        more = weight(text, kind)
        if out and len(out[-1]) < most and size + more <= room:
            out[-1].append(n)
            size += more
        else:
            out.append([n])
            size = more
    return out


# Lo que no se puede partir: una etiqueta, una nota con su texto, la marca de un icono y una entidad
SOLID = re.compile(r"\[Nota:[^\]]*\]|<[^<>]*>|⟦\d+⟧|&#?\w+;")
SENTENCE_END = re.compile(r"[.!?…]+[\"'”’»)\]]*(?=\s)|[。！？]+[」』）]*")


def pieces(text, kind, letters=None):
    """text en trozos que caben en una petición: [(trozo, separador que lo sigue)]. Corta por frases y, si una no cabe, por
    palabras; nunca dentro de una etiqueta, una nota o una marca. Una cursiva abierta en el corte se cierra y se vuelve a
    abrir en el trozo siguiente (whole lo deshace)."""
    room = min(LIMITS[kind][1], letters or LIMITS[kind][1])
    if weight(text, kind) <= room:
        return [(text, "")]
    solid = [m.span() for m in SOLID.finditer(text)]
    for start, end in solid:
        if weight(text[start:end], kind) > room - 60:
            what = "una nota" if text.startswith("[Nota:", start) else "una marca"
            raise TranslateError(f"Un párrafo lleva {what} de {end - start} letras, que no cabe en una petición y no se puede "
                                 f"partir: acórtala en «Editar texto…». Empieza por «{text[start:start + 60]}…».")
    inside = {i for start, end in solid for i in range(start + 1, end)}
    ends = [m.end() for m in SENTENCE_END.finditer(text) if m.end() not in inside]
    out, start, opened = [], 0, []
    while start < len(text):
        lead = "".join(f"<{tag}>" for tag in opened)
        end, used = start, 60 + len(lead)  # hueco para las etiquetas que se cierran en el corte
        while end < len(text) and used < room:
            used += 3 if kind in AI and CJK.match(text[end]) else 1
            end += 1
        if end < len(text):
            low = start + (end - start) // 4
            free = [i for i in range(low + 1, end + 1) if i not in inside]
            end = (max((i for i in ends if low < i <= end), default=0)
                   or max((i for i in free if text[i].isspace()), default=0) or (free[-1] if free else end))
        chunk = text[start:end]
        for closing, tag in TAG.findall(chunk):
            if not closing:
                opened.append(tag.lower())
            elif opened and opened[-1] == tag.lower():
                opened.pop()
        rest = text[end:]
        gap = rest[:len(rest) - len(rest.lstrip())]
        last = end + len(gap) >= len(text)
        out.append((lead + chunk + ("" if last else "".join(f"</{tag}>" for tag in reversed(opened))), gap))
        start = end + len(gap)
    return out


def whole(parts, gaps, dst):
    """Los trozos traducidos de un párrafo, unidos: sin las etiquetas que puso el corte y con su espacio (el japonés y el
    chino no lo llevan en el original, pero el español sí)."""
    out = parts[0]
    for part, gap in zip(parts[1:], gaps):
        sep = " " if gap or dst not in ("ja", "zh") else ""
        closed, opened = re.search(r"(?:</[ib]>)+$", out), re.match(r"(?:<[ib]>)+", part)
        if closed and opened and TAG.findall(closed[0])[::-1] == [("/", tag) for _, tag in TAG.findall(opened[0])]:
            out, part = out[:closed.start()], part[opened.end():]
        out += sep + part
    return out


def cut_up(texts, kind, letters=None):
    """Cómo se reparten texts en peticiones: (trozos, {trozo: su párrafo} en orden, separadores, lotes de trozos, {párrafo:
    por qué no se puede enviar}). Lo usan la petición y el plan."""
    parts, owner, gaps, problems = [], [], [], {}
    for n, text in enumerate(texts):
        try:
            cut = pieces(text, kind, letters)
        except TranslateError as e:  # una nota que no cabe: los demás párrafos del lote sí se piden
            problems[n] = str(e)
            continue
        parts += [piece for piece, _ in cut]
        gaps += [gap for _, gap in cut]
        owner += [n] * len(cut)
    return parts, owner, gaps, batches(parts, kind, letters), problems


def _fix(source, out):
    """Arregla lo que el motor pudo estropear de las marcas: etiquetas con espacios y la palabra «Nota»."""
    out = TAG.sub(lambda m: f"<{m[1]}{m[2].lower()}>", out.strip())
    return NOTE_WORD.sub("[Nota: ", out) if "[Nota: " in source else out
