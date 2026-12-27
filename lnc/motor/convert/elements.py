"""El elemento de un EPUB de entrada en la línea del editor: cuál se escribe delante del texto y cuál se queda con su
bloque (una celda, un pie de foto)."""

import re

from .markup import OPENING, RAW_TAG_NAMES, _plain, _unhtml, is_raw_table

_NAME = re.compile(r"<([\w:.-]*)")


def line_element(opening):
    """(antes, después) del texto de una línea por la etiqueta de su bloque: tal cual la que entiende la hoja; una en
    línea (<a href>), con su cierre; de una celda o un <figcaption>, nada: la hoja los enseñaba como texto."""
    if not opening or OPENING.match(opening):
        return opening, ""
    name = _NAME.match(opening)[1]
    return (opening, f"</{name}>") if name == "a" or name in RAW_TAG_NAMES else ("", "")


def cells_text(block):
    """El texto de un bloque con un espacio entre las celdas de una tabla entera, y entre sus párrafos. _plain las junta
    («ObjetoEfecto») y así debe seguir: las anclas de las revisiones guardadas llevan ese texto."""
    return _unhtml(re.sub(r"</(?:t[dh]|p|div)>", " ", block.html)) if is_raw_table(block) else _plain(block)


def current_lines(lines, blocks):
    """Las líneas de una revisión de antes como las escribe _line ahora: «<td>Poción» llevaba su etiqueta sin cerrar."""
    for opening in {b.opening for b in blocks if b.opening and not OPENING.match(b.opening)}:
        before, after = line_element(opening)
        lines = [before + line[len(opening):] + after
                 if line.startswith(opening) and f"</{_NAME.match(opening)[1]}>" not in line else line for line in lines]
    return lines


def keep_element(now, was):
    """El bloque now, editado, se escribe en el elemento de was (EPUB de entrada)."""
    now.src, now.orig, now.title, now.tag = was.src, was.orig, was.title, now.tag or was.tag
    if not now.opening and was.opening and line_element(was.opening) == ("", ""):  # no va en la línea: sigue aquí
        now.opening = was.opening
