"""Lo que Story no sabe hacer con una letra, hecho en su archivo: no juntar parejas, separar las letras e inclinarlas."""
import io


_JOINED = b"kern", b"liga", b"clig", b"calt"  # lo que Word no hace si no se le pide


def _unkerned(data):
    """La letra sin juntar parejas ni ligaduras. Pierde el nombre de esas funciones, no sus tablas enteras: las versalitas y las
    tildes sueltas también están en ellas."""
    out, number = bytearray(data), lambda at, size=2: int.from_bytes(data[at:at + size], "big")
    end = 12 + 16 * number(4)
    records = [data[at:at + 16] for at in range(12, end, 16)]
    for record in records:
        if record[:4] in (b"GPOS", b"GSUB"):
            start = int.from_bytes(record[8:12], "big")
            features = start + number(start + 6)
            for at in range(features + 2, features + 2 + 6 * number(features), 6):
                if data[at:at + 4] in _JOINED:
                    out[at:at + 1] = b"x"
    # el índice va por orden alfabético: desordenado, MuPDF no encuentra las tablas que siguen
    out[12:end] = b"".join(sorted(b"x" + r[1:] if r[:4] == b"kern" else r for r in records))
    return bytes(out)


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
        # solo las que puede llevar un título (hasta el cirílico, y la puntuación): Arial entera son 4.500 y seis segundos
        wanted, done = [name for code, name in font.getBestCmap().items() if code < 0x530 or 0x2000 <= code < 0x2070], set()
        if "glyf" not in font:
            return _slanted_curves(font, wanted, ratio) if "CFF " in font else data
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
        for name in done:  # sus medidas, y el hueco de su izquierda: si no casan, la letra se corre
            if (glyph := font["glyf"][name]).numberOfContours:
                glyph.recalcBounds(font["glyf"])
                font["hmtx"][name] = font["hmtx"][name][0], glyph.xMin
                font["head"].xMin, font["head"].xMax = min(font["head"].xMin, glyph.xMin), max(font["head"].xMax, glyph.xMax)
        for hints in ("fpgm", "prep", "cvt ", "hdmx", "gasp"):  # las instrucciones eran para la letra recta
            if hints in font:
                del font[hints]
        out = io.BytesIO()
        font.save(out)
    return out.getvalue()


def _slanted_curves(font, names, ratio):
    """Lo mismo en una letra de curvas CFF (.otf): sus trazos se vuelven a escribir, inclinados y sin instrucciones."""
    from fontTools.pens.t2CharStringPen import T2CharStringPen
    from fontTools.pens.transformPen import TransformPen
    glyphs, top = font.getGlyphSet(), font["CFF "].cff.topDictIndex[0]
    fresh = {}
    for name in set(names):
        pen = T2CharStringPen(None, glyphs)
        glyphs[name].draw(TransformPen(pen, (1, 0, ratio, 1, 0, 0)))
        fresh[name] = pen.getCharString()
    for name, new in fresh.items():
        old = top.CharStrings[name]
        # el ancho va delante, contado desde el de su diccionario
        old.setProgram([font["hmtx"][name][0] - old.private.nominalWidthX, *new.program])
    low, high = font["head"].yMin, font["head"].yMax
    font["head"].xMin, font["head"].xMax = font["head"].xMin + round(min(0, ratio * low)), font["head"].xMax + round(max(0, ratio * high))
    top.FontBBox = [font["head"].xMin, low, font["head"].xMax, high]
    out = io.BytesIO()
    font.save(out)
    return out.getvalue()


def adapted(data, kern=True, tracking=0, slant=0):
    """La letra sin sus parejas si kern es False, con las letras más separadas y con la inclinación pedida."""
    data = _slanted(data, slant) if slant else data
    data = data if kern else _unkerned(data)
    return _tracked(data, tracking) if tracking else data
