"""Sintaxis del editor y traducción entre sus líneas y los bloques del libro."""

import bisect
import collections
import collections.abc
import difflib
import html
import re
from dataclasses import replace
from pathlib import Path
from typing import NamedTuple

from .memo import _memo
from .model import Block


SCENE_BREAK = re.compile(r"[\s☆★*＊◆◇●○■□♦♢※✦✧❖◈•·#~◎◯♠♣♥♤♧♡◊_⌘]+")  # «_____» (Easygoing, Bell T), «⌘» (Devidan 2)

TAGS = re.compile(r"<[^>]+>")
WORD_BOOKMARK = "word-"
BREAK_TAG = re.compile(r"<br\b[^>]*>", re.I)
# Elementos vacíos de HTML según MDN («Elemento vacío»): sin contenido ni etiqueta de cierre; «<hr>» vale igual que
# «<hr/>» (en el EPUB, XHTML, se escriben con la barra). param está obsoleto, pero sigue sin cierre
VOID_ELEMENTS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source",
                           "track", "wbr"})
# Una línea del editor que es solo una raya («<hr>», «<hr/>», con atributos): el elemento <hr> de HTML, que MDN define
# como cambio temático (de escena); en el libro sigue siendo una raya, no «* * *» ni un adorno
RULE_LINE = re.compile(r'<hr(?:\s+[\w:.-]+="[^"<>]*")*\s*/?>')
# U+FFFC: el hueco que PyMuPDF deja en el texto por una imagen en l\u00ednea de un EPUB (la imagen sale aparte)
BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffc\ufffe\uffff]")



# Nota al pie dentro de su párrafo. Puede llevar dentro un <span> de color o fondo (el enlace de los créditos de World
# Project): la nota acaba en el </span> que no cierra uno de ellos
NOTE = re.compile(r'<span class="nota">((?:[^<]|<(?!/?span\b)|<span\b[^>]*>(?:[^<]|<(?!/?span\b))*</span>)*?)</span>')



# Icono en imagen que no es ningún símbolo de GLYPHS: va en el párrafo con su PNG dentro, así lo llevan igual la vista
# previa, el recopilatorio y las revisiones guardadas; write_epub lo saca a un archivo
ICON = re.compile(r'<img class="icono" src="data:image/png;base64,([A-Za-z0-9+/]+=*)" alt=""/>')
ICON_TAG = re.compile(r'(<img class="icono" [^>]*>)')  # para partir una línea por sus iconos
ICON_MARK = re.compile(r'&lt;(img class="icono" src="data:image/png;base64,[A-Za-z0-9+/]+=*" alt=""/)&gt;')



TOKEN = re.compile(r"\[(Ilustración|Separador) (\d+)\]")  # marcas del editor de texto
# Imagen añadida en el editor: su archivo (hash del contenido) en la carpeta de ilustraciones del programa. Solo el
# nombre, sin ruta: una revisión ajena no hace abrir otra carpeta ni una ruta de red. «Separador»: un separador
# dibujado que se quitó y vuelve con deshacer (su bloque ya no estaba en el libro)
PICTURE = re.compile(r"\[(Imagen|Separador) ([0-9a-f]{16}\.jpg)\]")
INLINE = re.compile(r"&lt;(/?)(i|b|sup|sc)&gt;")
# Etiquetas en línea de un EPUB de entrada que el editor muestra como texto (faithful): al guardar vuelven a serlo
# Etiquetas de dentro del párrafo que una línea del editor conserva al guardar; otro «<…>» es texto («<Habilidad>»)
RAW_TAG_NAMES = ("ruby", "rb", "rt", "rp", "rtc", "span", "br", "small", "sub", "abbr", "cite", "code", "q", "s", "u",
                 "mark", "big", "tt", "del", "ins", "em", "strong", "img", "wbr", "i", "b", "sup", "kbd", "samp", "var",
                 "dfn", "bdi", "bdo", "time", "data")
RAW_TAG = re.compile(r'&lt;(/?)(' + "|".join(RAW_TAG_NAMES) + r')((?:\s+[\w:.-]+="[^"<>]*")*)\s*(/?)&gt;')
# Etiquetas estructurales permitidas dentro de una tabla HTML preservada (<table ...>...</table)
RAW_TABLE_TAG_NAMES = (*RAW_TAG_NAMES, "caption", "colgroup", "col", "thead", "tbody", "tfoot", "tr", "th", "td",
                       "p", "div", "ul", "ol", "li", "hr")
RAW_TABLE_TAG = re.compile(r'&lt;(/?)(' + "|".join(RAW_TABLE_TAG_NAMES) + r')((?:\s+[\w:.-]+="[^"<>]*")*)\s*(/?)&gt;')
_EVENT_ATTR = re.compile(r'\s+on[a-z]+\s*=\s*"[^"<>]*"', re.I)
# «<b>» escrito como texto: en la línea del editor va como «&lt;b>»; sin escapar se tomaba por negrita y se perdía.
# Solo delante de un nombre que la línea entiende (en línea, de párrafo o un prefijo: <center>); «<Habilidad>» va tal cual
_LINE_NAMES = sorted(set(RAW_TAG_NAMES) | {"a", "sc", "center", "marco", "derecha", "izquierda", "justificado",
                                           "separador", "tabla", "lista", "p", "li", "div", "blockquote", "dd", "dt",
                                           "pre", "table"} | {f"h{n}" for n in range(1, 7)},
                     key=len, reverse=True)
_AHEAD = r"(?=/?(?:" + "|".join(_LINE_NAMES) + r")(?![\w:.-]))"
LITERAL_LT, ESCAPED_LT = re.compile("<" + _AHEAD), re.compile("&lt;" + _AHEAD)
HASH = "&#35;"  # «# » escrito al principio de un párrafo: en su línea, así; sin escapar, el párrafo pasaba a título
_MARKUP_TAG = re.compile(r"""</?[A-Za-z](?:"[^"]*"|'[^']*'|[^<>"'])*>""")
_ATTR_ENTITY = re.compile(r"&amp;(?=(?:amp|lt|gt|quot|apos|#\d+|#[xX][0-9a-fA-F]+);)")


BAR = "&#124;"  # una «|» del texto en una línea del editor: la suelta separa las celdas de una fila de tabla
# Lo que en una línea del editor no se ve tal cual: las etiquetas que entiende y «<», «|» y «#» escapados. Otro «<…>»
# es texto del libro («<Habilidad>», «<<Rechazado>>»): sin esta lista, el informe lo borraba
LINE_TAG = re.compile("</?(?:" + "|".join(sorted({*_LINE_NAMES, *RAW_TABLE_TAG_NAMES}, key=len, reverse=True))
                      + r")(?![\w:.-])[^<>]*>")
LINE_MARK = re.compile(f"{LINE_TAG.pattern}|{ESCAPED_LT.pattern}|{BAR}|^{HASH}")


def mark_text(mark):
    """Lo que se lee de una marca de LINE_MARK: nada si es una etiqueta; un <br/>, un espacio."""
    return {"&lt;": "<", BAR: "|", HASH: "#"}.get(mark, " " if BREAK_TAG.match(mark) else "")


def line_text(line):
    """El texto de una línea del editor como se lee en la hoja, sin sus etiquetas."""
    return LINE_MARK.sub(lambda m: mark_text(m[0]), line)


def _text_unescape(text):
    return LITERAL_LT.sub("&lt;", BAR.join(map(html.unescape, text.split(BAR))))


def line_unescape(text):
    """Descodifica el texto sin abrir los atributos, convertir un «<b>» literal en negrita ni partir una celda."""
    out, at = [], 0
    for tag in _MARKUP_TAG.finditer(text):
        out.extend((_text_unescape(text[at:tag.start()]), tag[0]))
        at = tag.end()
    out.append(_text_unescape(text[at:]))
    return "".join(out)
HEADING_TAGS = {f"h{n}" for n in range(1, 7)}
# Etiqueta de apertura de un párrafo al principio de una línea del editor (Block.opening)
OPENING = re.compile(r'<(p|h[1-6]|li|div|blockquote|dd|dt|pre|table)((?:\s+[\w:.-]+="[^"<>]*")*)\s*>')
_SINGLE_QUOTED = re.compile(r"""(\s[\w:.-]+\s*=\s*)'([^'<>]*)'""")


def double_quoted(markup):
    """Los atributos entre comillas simples (<p class='x'>, válidos en XHTML) entre dobles, como los escribe la app:
    el editor solo entendía las dobles y enseñaba la etiqueta como texto, y write_epub fallaba con ella."""
    if "'" not in markup:
        return markup
    return re.sub(r"<[A-Za-z][^<>]*>", lambda tag: _SINGLE_QUOTED.sub(
        lambda m: f'{m[1]}"{m[2].replace(chr(34), "&quot;")}"', tag[0]), markup)


# Título de capítulo que no se ve (sí en el índice): un capítulo de solo una ilustración con su nombre
HIDDEN_TITLE = '<h1 class="oculto" style="display: none">'
RAW_LINK = re.compile(r'&lt;a((?:\s+[\w:.-]+="[^"<>]*")+)\s*&gt;(.*?)&lt;/a&gt;', re.S)  # el par entero
# nota al pie en el editor de texto; puede llevar corchetes dentro («[Nota: ver [Arco 2].]»)
NOTE_MARK = re.compile(r"\[Nota: ((?:[^\[\]]|\[[^\[\]]*\])+)\]")
# Enlace escrito en el editor, ya escapado: solo direcciones web (un javascript: no sirve en un libro)
LINK_MARK = re.compile(r'&lt;a href="(https?://[^"\s<>]+)"&gt;(.*?)&lt;/a&gt;')
CENTER = "<center>"  # al principio de una línea del editor: párrafo centrado (carta, cartel)
FRAME = "<marco>"  # al principio de una línea del editor: párrafo dentro de un recuadro (ventana de estado)
RIGHT = "<derecha>"  # al principio de una línea del editor: párrafo a la derecha (firma de una carta)
BREAK = "<separador>"  # al principio de una línea del editor: separador de escena explícito (conserva su texto)
# «<separador>» o «<separador subtitulo="…">» (separador marcado manualmente como subtítulo en el índice)
BREAK_PREFIX = re.compile(r'<separador(?:\s+subtitulo="([^"<>]*)")?>')


def break_prefix(title=""):
    """Prefijo de un separador con subtítulo manual («<separador subtitulo="…">»); sin subtítulo, BREAK."""
    title = (title or "").strip()
    return f'<separador subtitulo="{html.escape(title)}">' if title else BREAK
# Alineación de una ilustración/imagen en section_text (centrada es la de siempre, sin prefijo). «A la derecha» usa
# el mismo prefijo que un párrafo (RIGHT): split_image_token mira antes si tras él viene una marca de ilustración
IMAGE_ALIGNS = {"left": "<izquierda>", "right": RIGHT, "justify": "<justificado>"}
_IMAGE_PREFIXES = (*((prefix, align) for align, prefix in IMAGE_ALIGNS.items()), (CENTER, ""))


def split_image_token(line):
    """Si line es una marca de ilustración/imagen (con o sin prefijo de alineación), (align, token_match, pic_match).
    align: 'left' | 'right' | 'justify' | '' (centrada). Si no es una imagen, ('', None, None)."""
    bare = line.strip()
    align = ""
    for prefix, code in _IMAGE_PREFIXES:
        if bare.startswith(prefix):
            align, bare = code, bare[len(prefix):].strip()
            break
    if (m := TOKEN.fullmatch(bare)) and m.group(1) == "Ilustración":
        return align, m, None
    if (p := PICTURE.fullmatch(bare)) and p.group(1) == "Imagen":
        return align, None, p
    return "", None, None


def object_match(line):
    """Match de marca de ilustración, imagen o separador (con o sin prefijo de alineación o subtítulo), o None."""
    _, img_tok, img_pic = split_image_token(line)
    if img_tok or img_pic:
        return img_tok or img_pic
    bare = line.strip()
    if bare.startswith("<separador") and (sm := BREAK_PREFIX.match(bare)):
        rest = bare[sm.end():].strip()
        m = TOKEN.fullmatch(rest) or PICTURE.fullmatch(rest)
        return m if m and m.group(1) == "Separador" else None
    return TOKEN.fullmatch(bare) or PICTURE.fullmatch(bare)
# Estilos de lista del editor, con su nombre de CSS (list-style-type): viñetas y numeradas, como en Word
LIST_STYLES = ("disc", "circle", "square", "decimal", "lower-alpha", "upper-alpha", "lower-roman", "upper-roman")
# alineación de Block -> prefijo de su línea. Un recuadro puede ir centrado o a la derecha; un elemento de lista
# lleva el estilo de su lista ("list-decimal")
# Tipos de recuadro de la cinta («Recuadro ▾»): cada recuadro el suyo, sin escribir CSS
BOX_KINDS = {"juego": "Pantalla de juego", "carta": "Carta o mensaje", "nota": "Nota del traductor",
             "cita": "Cita destacada"}
# Bordes opcionales de un recuadro: sin palabra, el borde propio del tipo
FRAME_BORDERS = {"simple": "Simple", "redondeado": "Redondeado", "sin-borde": "Sin borde"}
# Su aspecto en un párrafo suelto (el escritor fiel parchea el párrafo, no lo mete en un <div>)
BOX_INLINE = {"juego": "background-color: #000000; color: #ffffff; padding: 0.4em 0.8em",
              "carta": "border: 1px solid #b9a77f; background-color: #fbf6e9; color: #3a3226; font-style: italic; "
                       "padding: 0.4em 0.8em",
              "nota": "border-left: 4px solid #8a8a8a; background-color: #f2f2f2; color: #333333; font-size: 0.85em; "
                      "padding: 0.3em 0.8em",
              "cita": "font-style: italic; font-size: 1.1em; padding: 0.3em 0.8em"}
# CSS en línea del borde elegido para el escritor fiel, detrás del estilo del tipo
BORDER_INLINE = {"simple": "border: 1px solid #777777",
                 "redondeado": "border: 1px solid #777777; border-radius: 8px",
                 "sin-borde": "border: 0; box-shadow: none"}


# Colores propios de un recuadro, tras su borde en la marca («fondo-1a2b3c»); sin ellos, los de su tipo
FRAME_COLORS = {"fondo": "Fondo", "borde": "Borde", "texto": "Letra", "brillo": "Brillo"}
FRAME_COLOR = re.compile(r"(fondo|borde|texto|brillo)-([0-9a-f]{6})")
NO_GLOW = "sin-brillo"  # sin el brillo de la caja ni el de las letras (el azul de la Pantalla de juego)


def frame_style(words):
    """Estilo canónico de un recuadro (su borde y sus colores, «redondeado fondo-1a2b3c») de sus palabras, en
    texto o lista; lo que no es ni borde ni color se ignora. Es lo que guarda Block.align tras el tipo."""
    words = words.split() if isinstance(words, str) else list(words)
    border = next((w for w in words if w in FRAME_BORDERS), "")
    colors = {m[1]: m[0] for w in words if (m := FRAME_COLOR.fullmatch(w))}
    dark = NO_GLOW in words and "brillo" not in colors  # un color de brillo elegido manda
    return " ".join([border] * bool(border) + [NO_GLOW] * dark + [colors[name] for name in FRAME_COLORS
                                                                   if name in colors])


def style_border(style):
    """Borde (FRAME_BORDERS) de un estilo de recuadro; "" el propio del tipo."""
    return next((w for w in (style or "").split() if w in FRAME_BORDERS), "")


def style_colors(style):
    """{nombre de FRAME_COLORS: "#rrggbb"} de un estilo de recuadro; «brillo»: "none" si va sin brillo."""
    words = (style or "").split()
    colors = {m[1]: "#" + m[2] for w in words if (m := FRAME_COLOR.fullmatch(w))}
    if NO_GLOW in words and "brillo" not in colors:
        colors["brillo"] = "none"
    return colors


def with_border(style, border):
    """El estilo con otro borde y los mismos colores."""
    return frame_style([border, *(style or "").split()[bool(style_border(style)):]])


def with_colors(style, colors):
    """El estilo con su borde y los colores de colors ({nombre: "#rrggbb" o None}); None o "" quita ese color y
    «brillo»: "none" lo deja sin brillo."""
    picked = {name: (value or "").lstrip("#").lower() for name, value in colors.items()}
    return frame_style([style_border(style)] + [NO_GLOW if (name, value) == ("brillo", "none") else
                                                f"{name}-{value}" for name, value in picked.items() if value])


def frame_css(style, kind=""):
    """CSS en línea de los colores del estilo (el <div class="marco"> del EPUB, el párrafo del escritor fiel y de
    la hoja web); "" sin colores. El brillo es la sombra de la caja y, en la Pantalla de juego (kind «juego»),
    también la de sus letras; «sin brillo» quita las dos."""
    colors = style_colors(style)
    rules = {"fondo": "background-color: {}", "borde": "border-color: {}", "texto": "color: {}",
             "brillo": "box-shadow: 0 0 10px 1px {}" + "; text-shadow: -1px 0 10px {}, -1px 0 6px {}" * (kind == "juego")}
    if colors.get("brillo") == "none":
        rules["brillo"] = "box-shadow: none; text-shadow: none"
    return "; ".join(rules[name].format(*[colors[name]] * 3) for name in FRAME_COLORS if name in colors)


def frame_align(side="", kind="", border=""):
    """Alineación canónica (Block.align) de un recuadro: «frame[-side][:kind estilo]»; border: el estilo
    (frame_style: borde y colores)."""
    base = f"frame-{side}" if side in ("center", "right") else "frame"
    parts = [p for p in (kind if kind in BOX_KINDS else "", frame_style(border or "")) if p]
    return f"{base}:{' '.join(parts)}" if parts else base


def frame_prefix(align):
    """Prefijo de línea de un recuadro: «<marco tipo lado estilo>»."""
    side = {"frame-center": "centro", "frame-right": "derecha"}.get(align.partition(":")[0], "")
    return f"<marco{''.join(' ' + w for w in (box_kind(align), side, box_border(align)) if w)}>"


TABLE_CELL = re.compile(r"[ \t]*\|[ \t]*")  # « | » entre las celdas de una fila de tabla del editor (conserva vacías)
ALIGN_PREFIX = ({"center": CENTER, "right": RIGHT, "table": "<tabla>", "table-head": "<tabla cabecera>"}
                | {frame_align(side, kind, border): f"<marco{''.join(' ' + w for w in (kind, word, border) if w)}>"
                   for kind in ("", *BOX_KINDS)
                   for side, word in (("", ""), ("center", "centro"), ("right", "derecha"))
                   for border in ("", *FRAME_BORDERS)}
                | {f"list-{style}": f"<lista {style}>" for style in LIST_STYLES})
# «<marco …>» con cualquier tipo, lado, borde y colores: los colores no caben en ALIGN_PREFIX
FRAME_PREFIX = re.compile(r"<marco((?: (?:" + "|".join((*BOX_KINDS, "centro", "derecha", *FRAME_BORDERS, NO_GLOW))
                          + r"|" + FRAME_COLOR.pattern + r"))*)>")
_LINE_PREFIXES = ("# ", BREAK, *ALIGN_PREFIX.values())  # los de split_prefix, en su orden: se mira miles de veces por capítulo
# Opciones de una tabla del editor, en este orden: alineación del texto (sin ella, a la izquierda) y bordes quitados.
# Van en la alineación de cada fila («table-head:centro sin-verticales») y en su prefijo («<tabla cabecera centro …>»).
# La alineación es de la fila entera (TABLE_ALIGNS) o de cada celda, una letra por celda: «alinear-icd»
TABLE_ALIGNS = {"centro": "center", "derecha": "right", "justificado": "justify"}
CELL_ALIGNS = {"i": "left", "c": "center", "d": "right", "j": "justify"}  # letra de «alinear-…» -> CSS
_ALIGN_LETTER = {"": "i", "centro": "c", "derecha": "d", "justificado": "j"}
CELL_ALIGN = re.compile(r"alinear-[icdj]+")
TABLE_BORDERS = {"sin-arriba": "Arriba", "sin-abajo": "Abajo", "sin-izquierda": "Izquierda", "sin-derecha": "Derecha",
                 "sin-horizontales": "Entre filas", "sin-verticales": "Entre columnas"}  # opción -> su casilla
BORDER_PRESETS = {"Todos": (), "Ninguno": tuple(TABLE_BORDERS),
                  "Solo fuera": ("sin-horizontales", "sin-verticales"),
                  "Solo entre filas": ("sin-arriba", "sin-abajo", "sin-izquierda", "sin-derecha", "sin-verticales")}
TABLE_STYLES = {"compacta": "Compacta", "cebra": "Filas alternas", "juego": "Pantalla de juego"}
TABLE_BORDER_STYLES = {"borde-doble": "Doble", "borde-punteado": "Punteado", "borde-discontinuo": "Discontinuo"}
_TABLE_BORDER_CSS = {"borde-doble": "double", "borde-punteado": "dotted", "borde-discontinuo": "dashed"}
TABLE_POS = {"pos-centro": "Centrada", "pos-derecha": "Derecha"}
TABLE_WIDTH = re.compile(r"ancho-(\d{2,3})")
CELL_BGS = re.compile(r"fondos(?:-(?:[0-9a-f]{6}|_))+")
BORDER_SIDES = ("top", "bottom", "left", "right")
_BORDER_SIDE_CODE = {"top": "t", "bottom": "b", "left": "l", "right": "r"}
_CODE_BORDER_SIDE = {v: k for k, v in _BORDER_SIDE_CODE.items()}
_BORDER_STYLE_CODE = {"none": "0", "solid": "s", "double": "d", "dotted": "p", "dashed": "g", "": "k"}
_CODE_BORDER_STYLE = {v: k for k, v in _BORDER_STYLE_CODE.items()}
_SIDE_BORDER_RE = re.compile(r"([tblr])(?:(0)|([sdpgk])(10|[1-9])?([0-9a-f]{6})?)")
_SIDE_BORDER_TOKEN = r"[tblr](?:0|[sdpgk](?:10|[1-9])?(?:[0-9a-f]{6})?)"
CELL_BORDERS = re.compile(rf"bordes(?:-(?:_|{_SIDE_BORDER_TOKEN}(?:_{_SIDE_BORDER_TOKEN})*))+")
TABLE_OPTIONS = (*TABLE_ALIGNS, *TABLE_BORDERS, *TABLE_STYLES, *TABLE_BORDER_STYLES, *TABLE_POS)
COL_WIDTHS = re.compile(r"anchos(?:-\d{1,3})+")  # ancho de cada columna en %, arrastrando su borde: «anchos-30-70»
# Alineación vertical de cada celda, una letra por celda («vertical-ma»: la primera en medio); sin ella, arriba
CELL_VALIGNS = {"a": "top", "m": "middle", "b": "bottom"}
CELL_VALIGN = re.compile(r"vertical-[amb]+")
# Celdas unidas a lo ancho: cuántas columnas ocupa cada celda de la fila («unir-2-1»).
CELL_SPANS = re.compile(r"unir(?:-\d{1,2})+")
CELL_ROWSPANS = re.compile(r"alto(?:-\d{1,9})+")
# Primera fila de una tabla pegada a otra sin cabecera: sin esta marca, al recargar las dos eran una sola
TABLE_NEW = "nueva"
TABLE_PREFIX = re.compile(
    r"<tabla((?: (?:cabecera|nueva|alinear-[icdj]+|vertical-[amb]+|unir(?:-\d{1,2})+|"
    + CELL_ROWSPANS.pattern + r"|anchos(?:-\d{1,3})+|" + TABLE_WIDTH.pattern + r"|" + CELL_BGS.pattern
    + r"|" + CELL_BORDERS.pattern + r"|" + FRAME_COLOR.pattern + r"|" + NO_GLOW + r"|" + "|".join(TABLE_OPTIONS) + r"))*)>"
)


def _unclosed(text):
    """Las etiquetas que text deja abiertas, en orden: [(nombre, etiqueta entera)]. Un cierre de más se ignora."""
    stack = []
    for m in re.finditer(r"<(/?)([A-Za-z][\w:.-]*)[^<>]*?(/?)>", text):
        if m[3] or m[2].lower() in VOID_ELEMENTS:
            continue
        if not m[1]:
            stack.append((m[2], m[0]))
        elif stack and stack[-1][0] == m[2]:
            stack.pop()
    return stack


def link_targets(text, resolve):
    """Enlaces internos del editor (href="lnc:cap:Título") con su archivo: resolve(título) -> href ("#" si no está)."""
    from urllib.parse import unquote
    return re.sub(r'href="lnc:cap:([^"]*)"', lambda m: f'href="{html.escape(resolve(unquote(m[1])) or "#")}"', text)


def box_kind(align):
    """Tipo del recuadro de una alineación («frame-center:carta simple» -> «carta»); "" si es el de siempre o no es uno."""
    if not align or not align.startswith("frame"):
        return ""
    words = align.partition(":")[2].split()
    return words[0] if words and words[0] in BOX_KINDS else ""


def box_border(align):
    """Estilo (frame_style: borde y colores) del recuadro de una alineación («frame-center:juego redondeado
    fondo-112233» -> «redondeado fondo-112233»); "" si usa el borde y los colores de su tipo."""
    if not align or not align.startswith("frame"):
        return ""
    return frame_style(align.partition(":")[2])



def split_prefix(line):
    """(prefijo, resto) de una línea de section_text: "# " de un título, el de una alineación o la etiqueta de
    apertura del párrafo (Block.opening). Todo el que lea líneas lo quita aquí."""
    if m := OPENING.match(line):
        return m[0], line[m.end():]
    if line.startswith("<tabla") and (m := TABLE_PREFIX.match(line)):  # con sus opciones: no caben en la lista
        return m[0], line[m.end():]
    if line.startswith("<marco") and (m := FRAME_PREFIX.match(line)):  # con sus colores: no caben en la lista
        return m[0], line[m.end():]
    if line.startswith("<separador") and (m := BREAK_PREFIX.match(line)):
        return m[0], line[m.end():]
    if line.startswith(_LINE_PREFIXES):  # casi nunca: una sola comparación antes de buscar cuál
        for prefix in _LINE_PREFIXES:
            if line.startswith(prefix):
                return prefix, line[len(prefix):]
    return "", line
# Versalitas en el libro: <small> y no <span>, que cortaría la nota (<span class="nota">…</span>) que la lleve
SC_OPEN, SC_CLOSE = '<small class="sc">', "</small>"
BULLETS = "■◆●▪•◇□▶►◼"  # viñetas: dentro de un recuadro, las líneas sin ella van sangradas bajo la anterior


def section_text(book, start, end):
    """Texto editable de los bloques start..end-1: un párrafo por línea (con <i>/<b>), "# " delante
    de un título, y las ilustraciones y separadores como marcas "[Ilustración N]" / "[Separador N]"
    (N, el índice del bloque) para poder moverlos o borrarlos."""
    return "\n\n".join(_line(book.blocks[k], k) for k in range(start, end))


def _line(b, k):
    """Línea de section_text del bloque b, que es el número k del libro."""
    before, after = line_element(b.opening) if b.kind in ("p", "heading") else ("", "")
    if before:
        text = NOTE.sub(r"[Nota: \1]", b.html).replace(SC_OPEN, "<sc>").replace(SC_CLOSE, "</sc>")
        return before + line_unescape(text) + after
    if b.kind == "p":
        prefix = align_prefix(b.align)
        text = line_unescape(NOTE.sub(r"[Nota: \1]", b.html).replace(SC_OPEN, "<sc>").replace(SC_CLOSE, "</sc>"))
        return prefix + (HASH + text[1:] if not prefix and text.startswith("# ") else text)
    if b.kind == "heading":  # su nota, como en un párrafo: salía como <span class="nota"> y se rehacía al guardar
        return "# " + line_unescape(NOTE.sub(r"[Nota: \1]", b.html).replace(SC_OPEN, "<sc>").replace(SC_CLOSE, "</sc>"))
    if is_rule(b):
        return "<hr/>"
    if b.kind == "image":
        return f"{IMAGE_ALIGNS.get(b.align, '')}[Ilustración {k}]"
    prefix = break_prefix(b.title) if b.title else ""
    return f"{prefix}[Separador {k}]"


def is_rule(b):
    """Una raya <hr> (del EPUB o escrita en el código): el elemento de HTML tal cual, nunca un separador de escena."""
    return b.kind == "break" and b.tag == "hr" and not b.image and not b.html


def _balanced(out):
    """Cada etiqueta abierta se cierra, en orden (las vacías, como <br/>, no cuentan)."""
    stack = []
    for close, tag, empty in re.findall(r"<(/?)([A-Za-z][\w:.-]*)[^<>]*?(/?)>", out):
        if empty or tag.lower() in VOID_ELEMENTS:
            continue
        if not close:
            stack.append(tag)
        elif not stack or stack.pop() != tag:
            return False
    return not stack


def is_raw_table(item):
    """¿Es un bloque o línea de tabla HTML preservada (<table …>)?"""
    if isinstance(item, str):
        m = OPENING.match(item)
        return bool(m and m[1].lower() == "table")
    return getattr(item, "kind", "") == "p" and bool(getattr(item, "opening", "")) and is_raw_table(item.opening)


def _raw_tag(m):
    """Etiqueta de un EPUB de entrada escrita en el editor (furigana, span con clase): vuelve a ser etiqueta."""
    attrs = _EVENT_ATTR.sub("", _ATTR_ENTITY.sub("&", m[3]))
    return f"<{m[1]}{m[2]}{attrs}{'/' if m[4] or m[2] in VOID_ELEMENTS else ''}>"


def _raw_link(m):
    """Enlace escrito en el editor (nota de un EPUB, web): vuelve a ser enlace. Uno javascript: se queda como texto."""
    attrs = _EVENT_ATTR.sub("", _ATTR_ENTITY.sub("&", m[1]))
    return m[0] if "javascript:" in html.unescape(attrs).lower() else f"<a{attrs}>{m[2]}</a>"


def _inline_table(text):
    """Contenido de una tabla HTML preservada (<table …>…): conserva estructura y estilos de filas/celdas."""
    out = html.escape(BAD_XML.sub("", text), quote=False)
    out = INLINE.sub(r"<\1\2>", re.sub("&amp;lt;" + _AHEAD, "\x00", out))
    out = RAW_LINK.sub(_raw_link, RAW_TABLE_TAG.sub(_raw_tag, out))
    out = out if _balanced(out) else TAGS.sub("", out)
    out = LINK_MARK.sub(lambda m: f'<a href="{m[1]}">{m[2]}</a>' if _balanced(m[2]) else m[0], out)
    out = NOTE_MARK.sub(lambda m: f'<span class="nota">{m[1]}</span>' if _balanced(m[1]) else m[0], out)
    return ICON_MARK.sub(r"<\1>", out).replace("<sc>", SC_OPEN).replace("</sc>", SC_CLOSE).replace("\x00", "&lt;")


def _inline(text):
    """Línea escrita por el usuario a XHTML: escapada, salvo <i> y <b>, que se conservan si están bien
    cerradas; si no, se quitan para no romper el EPUB. "[Nota: …]" vuelve a ser la nota al pie, si
    dentro las etiquetas también cierran (si no, cruzarían el límite de la nota)."""
    out = html.escape(BAD_XML.sub("", text), quote=False).replace("&amp;#124;", BAR)  # un control rompe el XML
    out = "#" + out[len("&amp;#35;"):] if out.startswith("&amp;#35;") else out  # «&#35; »: un «# » de texto (HASH)
    out = INLINE.sub(r"<\1\2>", re.sub("&amp;lt;" + _AHEAD, "\x00", out))  # «&lt;b>»: el texto «<b>», no negrita
    out = RAW_LINK.sub(_raw_link, RAW_TAG.sub(_raw_tag, out))
    out = out if _balanced(out) else TAGS.sub("", out)
    out = LINK_MARK.sub(lambda m: f'<a href="{m[1]}">{m[2]}</a>' if _balanced(m[2]) else m[0], out)
    out = NOTE_MARK.sub(lambda m: f'<span class="nota">{m[1]}</span>' if _balanced(m[1]) else m[0], out)
    return ICON_MARK.sub(r"<\1>", out).replace("<sc>", SC_OPEN).replace("</sc>", SC_CLOSE).replace("\x00", "&lt;")


def _strip_section_line(line):
    """Quita los espacios de separación; los de un pre forman parte del texto."""
    line = line.lstrip()
    opened = OPENING.match(line)
    return line if opened and opened[1] == "pre" else line.rstrip()


def _line_starts(lines, text, joins=(), span=()):
    """(dónde empieza cada línea (Block.lines) en text, letras de text por letra del PDF, números de las líneas que
    siguen a un guion). text: el texto plano del párrafo con los espacios normalizados. Las letras de cada línea
    son las del PDF: se reparten a escala por si la tipografía cambió alguna, sin las de span (Block.span: las de la
    primera y la última línea que no son del párrafo). Cada borde va al espacio más cercano (el PDF parte las líneas
    entre palabras: una o dos letras de más o de menos ponían la línea siguiente en un trozo que acababa justo
    antes de ella); tras un guion de partición (joins: Block.joins) la línea empieza a media palabra."""
    skip, rest = span or (0, 0)
    hyphen = {n + 1 for n, (_, reasons) in enumerate(joins) if "guion" in reasons} if len(joins) == len(lines) - 1 else set()
    # al unir «mien-» con «tras» se van el guion y el espacio: dos letras menos por cada uno
    total = sum(n for *_, n in lines) + max(0, len(lines) - 1) - skip - rest - 2 * len(hyphen)
    scale = len(text) / total if total > 0 else 0
    spaces = [i for i, c in enumerate(text) if c == " "]

    def snap(pos):
        k = bisect.bisect_left(spaces, pos - 1)
        near = min(spaces[max(0, k - 1):k + 1], key=lambda s: abs(s + 1 - pos), default=None)
        return near + 1 if near is not None and abs(near + 1 - pos) <= 8 else pos

    starts, at = [], -skip
    for n, line in enumerate(lines):
        if n in hyphen:
            pos = round(at * scale)
            # el guion que se queda («-dijo Subaru- mientras», «Jean-» y «Pierre»): la línea empieza tras él (y
            # tras su espacio), y las de después cuentan desde ahí. Justo en el borde: el de «Jean-Pi-» y «erre» que
            # queda tres letras antes es de la palabra, no del salto
            kept = min((i for i in range(max(0, pos - 2), min(len(text), pos + 2)) if text[i] == "-"),
                       key=lambda i: abs(i - pos), default=None)
            if kept is not None:
                pos = kept + 1 + (text[kept + 1:kept + 2] == " ")
                at = pos / scale if scale else at
            starts.append(pos)
        elif n:
            starts.append(snap(at * scale))
            # la siguiente cuenta desde el espacio hallado: una letra de más o de menos en cada línea («— Olía» en el
            # PDF, «—Olía» en el texto) no se acumula hasta caer en la palabra de otra línea
            at = starts[-1] / scale if scale else at
        else:
            starts.append(0)
        at += line[-1] + 1 - 2 * (n + 1 in hyphen)
    return starts, scale, hyphen


def _picked(starts, text, start, end, hyphen=()):
    """Números de las líneas con alguna letra de start..end (una letra del trozo en la línea basta). Antes de una
    línea que sigue a un guion no hay espacio que no sea de ninguna: la última letra es de la línea."""
    return [n for n, (lo, hi) in enumerate(zip(starts, starts[1:] + [len(text) + 1]))
            if min(hi - (n + 1 not in hyphen), end) - max(lo, start) > 0]


def lines_between(lines, text, start, end, joins=(), span=()):
    """Las líneas (Block.lines) que ocupan las letras start..end de text (ver _line_starts)."""
    starts, _, hyphen = _line_starts(lines, text, joins, span)
    return tuple(lines[n] for n in _picked(starts, text, start, end, hyphen))


def _piece(blocks, wholes, at, end):
    """(líneas, de qué bloque y línea sale cada una [[(n.º de bloque, n.º de línea)]], span) del trozo at..end del
    texto de blocks unidos con un espacio (wholes: su body_text). span: las letras de su primera y su última línea
    que quedan fuera del trozo. La línea partida entre dos bloques seguidos va una vez, con los dos orígenes."""
    lines, origins, pos, skip, rest = [], [], 0, 0, 0
    for k, (b, whole) in enumerate(zip(blocks, wholes)):
        lo, hi = max(at, pos) - pos, min(end, pos + len(whole)) - pos
        if hi > lo and b.lines:
            starts, scale, hyphen = _line_starts(b.lines, whole, b.joins, b.span)
            picked = _picked(starts, whole, lo, hi, hyphen)
            if picked:
                own = b.span or (0, 0)
                # letras de la línea n antes del sitio p del texto (la primera ya empezaba con own[0] fuera)
                before = lambda n, p: (p - starts[n]) / scale + (own[0] if n == 0 else 0) if scale else 0
                first, last = picked[0], picked[-1]
                if not lines:
                    skip = round(min(max(0, before(first, lo)), b.lines[first][-1]))
                rest = (own[1] if hi >= len(whole) and last == len(b.lines) - 1
                        else round(max(0, b.lines[last][-1] - before(last, hi))))
                for n in picked:
                    if lines and n == first and b.lines[n] == lines[-1]:
                        origins[-1].append((k, n))
                    else:
                        lines.append(b.lines[n])
                        origins.append([(k, n)])
        pos += len(whole) + 1
    return tuple(lines), origins, (skip, rest) if skip or rest else ()


def piece_lines(blocks, wholes, at, end):
    """(líneas, span) del trozo at..end del texto de blocks unidos con un espacio (ver _piece)."""
    lines, _, span = _piece(blocks, wholes, at, end)
    return lines, span


def _inherit_lines(block, olds, wholes=None, after=0, free=None):
    """(líneas, fin, span, orígenes) de un párrafo nuevo hecho de trozos seguidos de los de antes (partido, unido,
    recortado, o la cola de uno unida al siguiente): las de cada trozo, dónde acaba en el texto de todos, lo que
    queda fuera de su primera y última línea y de qué viejo sale cada línea (ver _piece). Un texto que está varias
    veces («—Sí.») es el primero desde after, donde acabó el párrafo anterior: van en orden. ((), after, (), [])
    si no está. wholes: body_text de olds; free: su texto unido con los que siguen enteros en el libro tapados
    (nada se busca ahí: el párrafo que sigue igual ya tiene sus líneas)."""
    text = body_text(block)  # sin notas: no están en las líneas del PDF y descuadraban el reparto
    wholes = wholes or [body_text(o) for o in olds]
    search = free or " ".join(wholes)
    padded = f" {search} "  # palabras enteras: «hacer» no es el final de «deshacer»
    at = padded.find(f" {text} ") if text else -1
    if at >= 0 and padded.find(f" {text} ", at + 1) >= 0:
        at = padded.find(f" {text} ", after)
    if at >= 0:
        lines, origins, span = _piece(olds, wholes, at, at + len(text))
        return lines, at + len(text), span, origins
    # unido con otro que no era el siguiente (el de en medio borrado) o con alguna palabra cambiada: las líneas de
    # cada trozo que sigue en el texto de antes
    ends = [sum(len(w) + 1 for w in wholes[:n + 1]) - 1 for n in range(len(wholes))]
    pieces = _pieces(text, search, after, bounds=[(end - len(w), end) for w, end in zip(wholes, ends) if w])
    if not pieces:
        return (), after, (), []
    found = [_piece(olds, wholes, lo, hi) for lo, hi in pieces]
    lines, origins = [], []
    for got, where, _ in found:  # la línea compartida por dos trozos seguidos va una vez
        for line, spots in zip(got, where):
            if lines and line == lines[-1]:
                origins[-1] += spots
            else:
                lines.append(line)
                origins.append(list(spots))
    first, last = found[0][2] or (0, 0), found[-1][2] or (0, 0)
    span = (first[0], last[1]) if first[0] or last[1] else ()
    return tuple(lines), pieces[-1][1], span, origins


def _pieces(text, joined, after, least=3, bounds=()):
    """[(inicio, fin) en joined] de los trozos de text que están en joined, en orden y de least palabras o más (o un
    párrafo de antes entero, bounds: (inicio, fin) de cada uno en joined: «Sin alguien!» unido de lejos), si
    cubren casi todo text (no más de una palabra de cada diez sin hallar); [] si no. Un texto nuevo o traducido
    sale enseguida: ni sus primeras ni sus últimas palabras están."""
    pos, chain = 0, []  # párrafos de antes enteros, seguidos o no: «Sí, claro.» y «Para nada.» sin el de en medio
    for a, b in bounds:
        if a >= after and text.startswith(joined[a:b], pos) and text[pos + b - a:pos + b - a + 1] in ("", " "):
            chain.append((a, b))
            pos += b - a + 1
            if pos > len(text):
                return chain if len(chain) <= 4 else []
    words = [(m.start(), m.end()) for m in re.finditer(r"\S+", text)]
    if len(words) < 2 * least or all(f" {joined} ".find(f" {text[words[a][0]:words[b][1]]} ") < 0 for a, b in
                                      ((0, least - 1), (-least, -1))):
        return []
    out, w, missing, start = [], 0, 0, after
    allowed = max(1, len(words) // 10)

    padded = f" {joined} "  # palabras enteras: «hacer las cosas» no está en «deshacer las cosas»

    def where(n):  # dónde está el trozo de n palabras desde w: tras el anterior (el primero, también antes)
        piece = f" {text[words[w][0]:words[w + n - 1][1]]} "
        at = padded.find(piece, start)
        return at if at >= 0 or out else padded.find(piece)

    while w < len(words) and missing <= allowed:
        lo, hi = 0, len(words) - w  # el trozo más largo que está: si está con n palabras, está con menos
        while lo < hi:
            mid = (lo + hi + 1) // 2
            lo, hi = (mid, hi) if where(mid) >= 0 else (lo, mid - 1)
        if lo < least:
            whole = next(((a, b, m) for m in range(min(least - 1, len(words) - w), 0, -1) for a, b in bounds
                          if a >= start and joined[a:b] == text[words[w][0]:words[w + m - 1][1]]), None)
            if whole:
                out.append(whole[:2])
                start, w = whole[1], w + whole[2]
            else:
                missing, w = missing + 1, w + 1
            continue
        at = where(lo)
        size = words[w + lo - 1][1] - words[w][0]
        out.append((at, at + size))
        start, w = at + size, w + lo
    return out if missing <= allowed and len(out) <= 4 else []


def _decisions(origins, sources, shared):
    """(why, joins) de un párrafo hecho con líneas de otros: las decisiones del análisis en sus bordes. origins: de
    qué fuente (sources) y línea sale cada una (ver _piece; la partida a media línea, de dos). Empezar a media
    línea (shared) no tiene decisión; si falta la de un borde, sin joins: el aprendizaje no debe atribuir un corte
    a otro sitio."""
    at = lambda s, i: sources[s].why if i == 0 else (
        sources[s].joins[i - 1] if len(sources[s].joins) == len(sources[s].lines) - 1 else ())

    def link(a, b):  # la decisión entre dos líneas seguidas: en la misma fuente o de la última de una a la otra
        return next((at(s2, i2) for s1, i1 in a for s2, i2 in b if (s1, i1 + 1) == (s2, i2)
                     or (s1 + 1, 0) == (s2, i2) and i1 == len(sources[s1].lines) - 1), ())

    joins = tuple(link(a, b) for a, b in zip(origins, origins[1:]))
    return () if shared or not origins else at(*origins[0][0]), joins if all(joins) else ()


def cut_before(marked, start, near=None):
    """Posición en marked (html o línea del editor) del espacio tras el que empieza start (texto plano de una línea
    del PDF), saltando etiquetas («<i>Naturalmente</i>») y notas (el corte nunca cae dentro de una). None si no está
    o está más de una vez: entonces el sitio no es seguro, salvo con near (dónde se espera, 0-1 del texto), que
    elige el más cercano."""
    key = " ".join(start.split())[:24]
    if not key:
        return None
    hidden = bytearray(len(marked))
    for found in (NOTE, NOTE_MARK, TAGS):
        for m in found.finditer(marked):
            hidden[m.start():m.end()] = b"\x01" * (m.end() - m.start())
    where = [i for i, h in enumerate(hidden) if not h]
    flat = "".join(marked[i] for i in where)
    found = [n for n, c in enumerate(flat) if c == " "
             and " ".join(html.unescape(flat[n + 1:n + 120]).split()).startswith(key)]
    if len(found) > 1 and near is not None:  # «&amp;» es una letra en las líneas del PDF: se mide sin entidades
        size = len(html.unescape(flat))
        found = [min(found, key=lambda n: abs(len(html.unescape(flat[:n])) - near * size))]
    return where[found[0]] if len(found) == 1 else None


def split_html(text, at):
    """text partido por el espacio at en dos trozos de XHTML válidos: lo abierto antes del corte se cierra en el
    primero y se vuelve a abrir en el segundo (una carta en cursiva de varios párrafos)."""
    left, right = text[:at].rstrip(), text[at + 1:].strip()
    stack = []
    for m in re.finditer(r"<(/?)([A-Za-z][\w:.-]*)[^<>]*?(/?)>", left):
        if m[3] or m[2].lower() in VOID_ELEMENTS:
            continue
        if not m[1]:
            stack.append((m[2], m[0]))
        elif any(name == m[2] for name, _ in stack):
            while stack and stack.pop()[0] != m[2]:
                pass
    return (left + "".join(f"</{name}>" for name, _ in reversed(stack)),
            "".join(tag for _, tag in stack) + right)


def split_joined(book, start, end, text):
    """El texto editado de start..end-1 con cada línea que es, letra por letra, varios párrafos seguidos de este
    análisis unidos por espacios (el análisis de antes los juntaba) partida como están ahora. Una línea que el
    usuario cambió no coincide y se queda como está."""
    now = [(k, _strip_section_line(_line(book.blocks[k], k))) for k in range(start, end)
           if book.blocks[k].kind == "p"]
    known = {line for _, line in now}
    out, changed = [], False
    for raw in text.splitlines():
        line = _strip_section_line(raw)
        flat = " ".join(line.split())
        parts = None
        if line and line not in known:
            for i, (k, first) in enumerate(now):
                if not first or not flat.startswith(" ".join(first.split())):
                    continue
                for j in range(i + 1, len(now)):
                    if now[j][0] != k + (j - i):  # solo párrafos seguidos, sin ilustración ni título en medio
                        break
                    joined = " ".join(" ".join(part.split()) for _, part in now[i:j + 1])
                    if joined == flat:
                        parts = [part for _, part in now[i:j + 1]]
                        break
                    if not flat.startswith(joined):
                        break
                if parts:
                    break
        changed |= bool(parts)
        out.append("\n\n".join(parts) if parts else raw)
    return "\n".join(out) if changed else text


def edit_section(book, start, end, text, folder=None, exact=False):
    """Cambia los bloques start..end-1 por el texto editado (formato de section_text). Las marcas
    recuperan su ilustración o separador; "# Título" crea un título; una línea de solo símbolos
    ("* * *") crea un separador; "[Imagen nombre]", una ilustración nueva con ese archivo de folder. Ajusta book.candidates y devuelve {índice viejo: índice nuevo} de los
    bloques que siguen en el libro (los párrafos se sustituyen: no están). exact: el texto es de ahora (el editor
    escribe «<center>»); sin él, una revisión vieja: un párrafo centrado sin «<center>» sigue siendo el mismo."""
    old = book.blocks
    page = old[start - 1].page if start else 1
    # Un párrafo o título sin cambios sigue igual (página, recuadro, centrado); lo cambiado o nuevo toma
    # la página del anterior
    # Línea -> sus bloques en orden: una repetida («「────ッ」») toma el que tenía (equal) o el siguiente, no siempre el
    # primero (en un EPUB eso la escribía en el elemento de la otra)
    same = {}
    for k in range(start, end):
        if old[k].kind in ("p", "heading"):
            line = _strip_section_line(_line(old[k], k))
            for key in dict.fromkeys((line, line if exact else line.removeprefix(CENTER))):  # vieja: sin <center>
                same.setdefault(key, []).append(old[k])
    lines = current_lines([line for raw in text.splitlines() if (line := _strip_section_line(raw))], old[start:end])
    # Mismo texto con otro aspecto (centrado, sangría, estilo) en un cambio de varios párrafos que no cuadra uno a
    # uno: sigue siendo el del PDF, con su página y su recuadro (si no, el panel «Original» recuadraba el anterior)
    plains = {}
    for k in range(start, end):
        if old[k].kind in ("p", "heading") and (words := " ".join(_plain(old[k]).split())):
            plains.setdefault(words, []).append(old[k])

    def _drop_plain(blk):
        if blk.kind in ("p", "heading") and (words := " ".join(_plain(blk).split())):
            if bucket := plains.get(words):
                for idx, item in enumerate(bucket):
                    if item is blk:
                        del bucket[idx]
                        break
    # Párrafo cambiado en su sitio, uno por uno (errata, traducción): sigue siendo el mismo del PDF y conserva
    # su página y su recuadro. Unir o partir párrafos no cuadra uno a uno y toma la página del anterior.
    origin, break_origin, equal = {}, {}, {}
    baseline = [_strip_section_line(_line(old[k], k)) for k in range(start, end)]
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, baseline, lines, autojunk=False).get_opcodes():
        if op == "equal":
            equal |= {j1 + n: old[start + i1 + n] for n in range(i2 - i1)}
        elif op == "replace" and i2 - i1 == j2 - j1:
            origin |= {j1 + n: (start + i1 + n, old[start + i1 + n]) for n in range(i2 - i1)
                       if old[start + i1 + n].kind in ("p", "heading")}
            break_origin |= {j1 + n: old[start + i1 + n] for n in range(i2 - i1)
                             if old[start + i1 + n].kind in ("p", "break")}
    # Con el mismo texto en otro sitio (una fila nueva encima lo desplaza), la pareja por posición se equivoca
    bare = [" ".join(html.unescape(re.sub(r"<[^>]*>", "", line.removeprefix("# "))).split()) for line in lines]
    origin = {j: (k, was) for j, (k, was) in origin.items() if bare[j] == (words := " ".join(_plain(was).split()))
              or (bare[j] not in plains and words not in bare)}
    held = {id(b) for b in equal.values()}
    # Líneas iguales seguidas (copias pegadas): cada una con la más cercana que sigue en su sitio, para tomar su página
    beside = {}
    for way in (range(len(lines) - 1, -1, -1), range(len(lines))):
        last = None
        for i in way:
            if i in equal or last is not None and lines[i] != lines[last]:
                last = i if i in equal else None
            if last is not None and (i not in beside or abs(i - last) < abs(i - beside[i])):
                beside[i] = last
    new, kept, renamed_heads, exact = [], {}, {}, {}
    for j, line in enumerate(lines):
        sep_match = BREAK_PREFIX.match(line) if line.startswith("<separador") else None
        sep_title = html.unescape(sep_match[1]).strip() if sep_match and sep_match[1] else ""
        bare_sep = line[sep_match.end():].strip() if sep_match else line
        img_align, img_tok, img_pic = split_image_token(line) if not sep_match else ("", None, None)
        m = img_tok or TOKEN.fullmatch(bare_sep)
        k = int(m.group(2)) if m else -1
        picture = img_pic or PICTURE.fullmatch(bare_sep)
        if picture:  # sin su archivo, descartada: el bloque sigue ahí y los cambios de después cuadran
            path = Path(folder) / picture[2] if folder else None
            kind = "break" if picture[1] == "Separador" else "image"
            title = sep_title if kind == "break" else ""
            new.append(Block(kind, page, image=path.read_bytes(), align=img_align if kind == "image" else "",
                             title=title)
                       if path and path.is_file() else Block(kind, page, keep=False, title=title))
            continue
        if m and start <= k < end and k not in kept and old[k].kind == ("image" if m.group(1) == "Ilustración" else "break"):
            kept[k] = start + len(new)
            blk = old[k]
            if blk.kind == "image" and blk.align != img_align:
                new.append(replace(blk, align=img_align))
            elif blk.kind == "break" and blk.title != sep_title:
                new.append(replace(blk, title=sep_title))
            else:
                new.append(blk)
            page = blk.page
        elif sep_match:
            new.append(Block("break", page, _inline(bare_sep) if bare_sep else "* * *", title=sep_title))
        elif line in same:
            # el suyo; una copia, el de la que tiene al lado o uno libre, sin quitárselo a otra que sigue en su sitio
            was = (equal[beside[j]] if j in beside
                   else next((b for b in same[line] if id(b) not in held), same[line][0]))
            if len(same[line]) > 1 and (j in equal or id(was) not in held):  # el último sirve a las copias de más
                same[line] = [b for b in same[line] if b is not was]
            _drop_plain(was)
            new.append(replace(was))  # copia: la línea puede estar dos veces
            exact[id(new[-1])] = was
            page = was.page
        elif (opened := OPENING.match(line)) and (body := line[opened.end():] if opened[1].lower() == "pre"
                                                   else line[opened.end():].strip()):
            tag = opened[1].lower()
            inner = _inline_table(body) if tag == "table" else _inline(body)
            new.append(Block("heading" if tag in HEADING_TAGS else "p", page, inner,
                             tag=tag, opening=opened[0]))
        elif line.startswith("# ") and line[2:].strip():
            new.append(Block("heading", page, _inline(line[2:].strip())))
        elif RULE_LINE.fullmatch(line):  # <hr>: el de antes si queda uno (EPUB: su elemento), si no uno nuevo
            k = next((k for k in range(start, end) if is_rule(old[k]) and k not in kept), None)
            if k is not None:
                kept[k] = start + len(new)
            new.append(old[k] if k is not None else Block("break", page, "", tag="hr"))
        elif SCENE_BREAK.fullmatch(line):
            new.append(Block("break", page, html.escape(line, quote=False)))
        else:
            prefix, rest = split_prefix(line)
            align = prefix_align(prefix)
            new.append(Block("p", page, _inline(rest.strip() if align else line), align=align))
        if j in origin and new[-1].kind in ("p", "heading") and not (m or line in same):
            old_k, was = origin[j]
            _drop_plain(was)
            page, new[-1].at = was.page, was.at
            new[-1].page = page
            new[-1].rect, new[-1].lines, new[-1].why, new[-1].joins = was.rect, was.lines, was.why, was.joins
            new[-1].span = was.span
            now = new[-1]
            if was.src and was.kind in ("p", "heading"):  # EPUB de entrada: se escribe en el mismo elemento
                keep_element(now, was)
            if was.kind == now.kind == "heading":
                now.image = was.image  # el título dibujado (Witch 1) sigue con su nombre corregido o traducido
                renamed_heads[old_k] = start + len(new) - 1  # un título editado sigue siendo capítulo si lo era
            # Traducido sin la marca (revisiones de antes de los recuadros, o la IA la quitó): sigue en su recuadro
            # y con su viñeta. Quitar solo el recuadro deja el mismo texto, y eso no se toca.
            if (was.kind == now.kind == "p" and was.align == "frame" and not now.align
                    and _plain(was) != _plain(now)):
                now.align = "frame"
                bullet = _plain(was)[:1]
                if bullet in BULLETS and _plain(now)[:1] not in BULLETS:
                    now.html = f"{bullet} {now.html}"
        elif j in break_origin and not (m or line in same) and new[-1].kind != break_origin[j].kind:
            was = break_origin[j]
            page, new[-1].at = was.page, was.at
            new[-1].page = page
            if not new[-1].rect and was.rect:
                new[-1].rect = was.rect
        elif (new[-1].kind in ("p", "heading") and not (m or line in same)
              and (twins := plains.get(" ".join(_plain(new[-1]).split())))):
            was, now = twins.pop(0), new[-1]
            page = now.page = was.page
            now.at = was.at
            now.rect, now.lines, now.why, now.joins, now.span = was.rect, was.lines, was.why, was.joins, was.span
            if was.src:  # EPUB de entrada: el mismo elemento, como el cambiado en su sitio
                keep_element(now, was)
    # Partido o unido a mano: cada trozo con las líneas del PDF que le tocan (el panel «Original» las recuadra)
    # También el emparejado por posición con otro texto: «mitad de uno + el siguiente» tomaba las del siguiente
    sources = [b for b in old[start:end] if b.kind == "p" and b.lines]
    wholes, after, last, ends = [body_text(b) for b in sources], 0, None, {}
    at = 0  # dónde empieza cada uno en el texto unido (sumarlos todos cada vez era cuadrático: 0,2 s)
    for o, whole in zip(sources, wholes):
        ends[id(o)] = at + len(whole)
        at += len(whole) + 1
    kept_sources = {id(was) for was in exact.values()}
    free = " ".join("\0" * len(w) if id(o) in kept_sources else w for o, w in zip(sources, wholes))
    for b in new if sources else ():
        if b.kind != "p":
            continue
        if id(b) in exact:  # sin cambios: sus líneas, aunque su texto sin notas esté también en otro
            after, last = ends.get(id(exact[id(b)]), after), b.lines[-1] if b.lines else None
            continue
        lines, after, span, origins = _inherit_lines(b, sources, wholes, after, free)
        if lines and (lines != b.lines or span != b.span):  # el trozo que empieza en la página siguiente, la suya
            b.lines, b.page, b.span = lines, lines[0][0], span  # recortado a media línea: lo de fuera, aparte
            b.rect = tuple(f(line[n] for line in lines if line[0] == b.page) for n, f in enumerate((min, min, max, max), 1))
            b.why, b.joins = _decisions(origins, sources, lines[0] == last or bool(span and span[0]))
        last = lines[-1] if lines else None
    if new and start < end and old[start].shell and not new[0].shell:  # la cabecera sigue con su capítulo
        new[0] = replace(new[0], shell=old[start].shell)
    book.blocks = old[:start] + new + old[end:]
    mapping = _Shift(start, end, len(new) - (end - start), kept, len(old))
    book.candidates = [mapping[k] if k in mapping else renamed_heads[k]
                       for k in book.candidates if k in mapping or k in renamed_heads]
    return mapping


def set_title_html(book, k, text):
    """El título k con el formato escrito en el editor (text: su línea sin «# »). Una lista nueva: el deshacer
    de la ventana guarda la de antes."""
    blocks = list(book.blocks)
    blocks[k] = replace(blocks[k], html=_inline(text))
    book.blocks = blocks


class _Shift(collections.abc.Mapping):
    """{índice viejo: nuevo} de edit_section, calculado al pedirlo: hecho entero, «Todos» de la búsqueda (920
    párrafos de Eminence 7) llenaba 920 diccionarios de 8000 bloques y tardaba 0,6 s."""

    def __init__(self, start, end, delta, kept, size):
        self.start, self.end, self.delta, self.kept, self.size = start, end, delta, kept, size

    def __getitem__(self, k):
        if 0 <= k < self.start:
            return k
        if self.end <= k < self.size:
            return k + self.delta
        return self.kept[k]

    def __iter__(self):
        yield from range(self.start)
        yield from self.kept
        yield from range(self.end, self.size)

    def __len__(self):
        return self.start + len(self.kept) + self.size - self.end

    def __repr__(self):
        return repr(dict(self))



@_memo  # el informe de calidad lo pide por párrafo tras cada edición
def _letters(text):
    return sum(map(str.isalpha, text))


def _plain(block):
    return _unhtml(block.html)


def body_text(block):
    """Texto plano del párrafo sin sus notas, con los espacios normalizados: el de sus líneas del PDF."""
    return " ".join(_unhtml(NOTE.sub("", block.html)).split())


@_memo  # tras una edición casi todos los párrafos siguen igual
def _unhtml(text):
    if "icono" in text:  # «así ♡ y» sin el icono es «así y», no «así  y»
        text = ICON_TAG.sub("", text.replace(' <img class="icono"', '<img class="icono"'))
    return html.unescape(TAGS.sub("", BREAK_TAG.sub(" ", text)))  # «a.<br/>B»: dos palabras, no «a.B»



def move_section(book, start, end, dest):
    """Mueve los bloques start..end-1 para que empiecen donde estaba el bloque dest (dest fuera del
    tramo; len(blocks) los lleva al final). Ajusta book.candidates y devuelve {índice viejo: nuevo}."""
    order = list(range(len(book.blocks)))
    moved = order[start:end]
    rest = order[:start] + order[end:]
    at = rest.index(dest) if dest < len(order) else len(rest)
    order = rest[:at] + moved + rest[at:]
    mapping = {old: new for new, old in enumerate(order)}
    book.blocks = [book.blocks[k] for k in order]
    book.candidates = sorted(mapping[k] for k in book.candidates)
    return mapping



def _words_around(shown, start, end):
    """Amplía start..end a palabras enteras; si no abarca nada (falta algo, como un «de»), a la palabra de antes
    y la de después: un subrayado de un espacio no se ve."""
    if start == end:
        while start > 0 and shown[start - 1].isspace():
            start -= 1
    while start > 0 and not shown[start - 1].isspace():
        start -= 1
    while end < len(shown) and not shown[end].isspace():
        end += 1
    return start, end


def shown_text(b, k):
    """El texto del bloque k como lo muestra el editor: sin etiquetas, con «[Nota: …]» y el icono como un carácter.
    Sobre él van las posiciones de Issue.span (el informe lo enseña con lo señalado resaltado)."""
    shown = line_text(ICON.sub("￼", _line(b, k)))  # en la hoja, el icono es un objeto: un carácter
    return shown.removeprefix("# ") if b.kind == "heading" else shown


from .elements import current_lines, keep_element, line_element
from .markup_tables import (
    TableCell,
    _cell_style,
    align_options,
    align_prefix,
    apply_selection_borders,
    cell_aligns,
    cell_bgs,
    cell_bgs_options,
    cell_borders,
    cell_borders_options,
    cell_rowspans,
    cell_spans,
    cell_valigns,
    cell_widths,
    col_widths,
    effective_cell_border,
    encode_cell_border,
    group_table_blocks,
    parse_cell_border_token,
    prefix_align,
    rowspans_options,
    spans_options,
    table_align,
    table_border_style,
    table_cells,
    table_colors,
    table_css,
    table_grid,
    table_kept,
    table_options,
    table_parts,
    table_pos,
    table_rectangle,
    table_row,
    table_starts,
    table_width,
    valign_options,
    widths_option,
    with_cell_aligns,
)

