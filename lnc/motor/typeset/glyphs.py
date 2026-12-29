"""Lo que Story no sabe hacer con una letra, hecho en su archivo: no juntar parejas, separar las letras e inclinarlas."""
import io


def _unkerned(data):
    """La letra sin sus tablas de parejas: con otro nombre en el índice del archivo, nadie las encuentra."""
    head = bytearray(data[:12 + 16 * int.from_bytes(data[4:6], "big")])
    for at in range(12, len(head), 16):
        if head[at:at + 4] in (b"GPOS", b"kern"):
            head[at:at + 4] = b"x" + head[at + 1:at + 4]
    return bytes(head) + data[len(head):]


def _tracked(data, extra):
    """La letra con sus avances cambiados: Story no sabe separar letras. extra: en partes del tamaño."""
    tables = {data[at:at + 4]: int.from_bytes(data[at + 8:at + 12], "big") for at in range(12, 12 + 16 * int.from_bytes(data[4:6], "big"), 16)}
    if not {b"head", b"hhea", b"hmtx"} <= tables.keys():
        return data
    out, start = bytearray(data), tables[b"hmtx"]
    step = round(extra * int.from_bytes(data[tables[b"head"] + 18:tables[b"head"] + 20], "big"))
    for at in range(start, start + 4 * int.from_bytes(data[tables[b"hhea"] + 34:tables[b"hhea"] + 36], "big"), 4):
        wide = int.from_bytes(data[at:at + 2], "big")
        out[at:at + 2] = max(0, wide + step if wide else 0).to_bytes(2, "big")  # una tilde suelta no ocupa
    return bytes(out)


def _slanted(data, ratio):
    """La letra inclinada, como hace Word con la que no trae cursiva. ratio: lo que avanza por cada punto que sube."""
    from fontTools.ttLib import TTFont
    with TTFont(io.BytesIO(data), recalcBBoxes=False, recalcTimestamp=False) as font:
        if "glyf" not in font:  # shortcut: las de curvas CFF salen rectas; inclinarlas pide volver a escribir sus trazos
            return data
        # solo las que puede llevar un título (hasta el cirílico, y la puntuación): Arial entera son 4.500 y seis segundos
        wanted, done = [name for code, name in font.getBestCmap().items() if code < 0x530 or 0x2000 <= code < 0x2070], set()
        while wanted:
            if (name := wanted.pop()) in done:
                continue
            done.add(name)
            glyph = font["glyf"][name]
            if glyph.isComposite():
                for part in glyph.components:
                    part.x = round(getattr(part, "x", 0) + ratio * getattr(part, "y", 0))
                    wanted.append(part.glyphName)
            elif glyph.numberOfContours > 0:
                glyph.coordinates.transform(((1, 0), (ratio, 1)))
                glyph.coordinates.toInt()
        for hints in ("fpgm", "prep", "cvt ", "hdmx", "gasp"):  # las instrucciones eran para la letra recta
            if hints in font:
                del font[hints]
        out = io.BytesIO()
        font.save(out)
    return out.getvalue()


def adapted(data, kern=True, tracking=0, slant=0):
    """La letra sin sus parejas si kern es False, con las letras más separadas y con la inclinación pedida."""
    data = _slanted(data, slant) if slant else data
    data = data if kern else _unkerned(data)
    return _tracked(data, tracking) if tracking else data
