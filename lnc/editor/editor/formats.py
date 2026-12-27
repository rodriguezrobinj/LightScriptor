"""Formatos de la hoja y aspecto de las etiquetas del libro."""

import hashlib
import html
import math
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextFormat, QTextListFormat

from lnc.motor import convert
from lnc.qt.theme import DARK, HIGHLIGHT_INK, HIGHLIGHTS


_USER = QTextFormat.Property.UserProperty.value
SOURCE = _USER + 1    # párrafo: índice del bloque del libro del que viene (el PDF sigue al cursor)
ORIGINAL = _USER + 2  # párrafo: su línea al cargar; si vuelve a quedar igual se guarda tal cual (no pierde página)
CANON = _USER + 3     # párrafo: cómo lo volcaba dump al cargar, para saber si cambió
HEADING = _USER + 4   # párrafo: es un título ("# ")
OBJECT = _USER + 5    # imagen: "Ilustración 12" / "Separador 7", la marca que vuelve a section_text
LEVEL = _USER + 6     # título: tipo de su fila ("Capítulo", "Subtítulo"); al aceptar, la fila queda así
CENTERED = _USER + 7  # párrafo centrado (carta, cartel): vuelve a section_text con <center> delante
FRAMED = _USER + 8    # párrafo dentro de un recuadro (ventana de estado): vuelve con <marco> delante
RIGHTED = _USER + 9   # párrafo a la derecha (firma de una carta): vuelve con <derecha> delante
FRAME_PAD = 16        # píxeles entre el recuadro y su texto
FRAME_GAP = 5         # píxeles entre los párrafos de un recuadro: pegados del todo costaba leerlos
SUB = 18              # sangría de una línea sin viñeta en un recuadro con viñetas («HP: 10/10» bajo «■ Lorna»)
MIME = "application/x-lnc-hoja"  # copiar y pegar dentro de la hoja conserva formato e ilustraciones
WHOLE = MIME + "-parrafos"  # lo copiado acaba en un salto de párrafo: se pegan párrafos enteros
ICON = _USER + 10     # imagen: la etiqueta <img> de un icono del texto (convert.ICON), que vuelve a section_text
STACK = _USER + 11   # letra: etiquetas del libro que la rodean, de fuera adentro (STACK_SEP entre ellas)
VOID = _USER + 12    # letra invisible (VOID_CHAR): una etiqueta vacía del libro que vuelve tal cual
OPENING = _USER + 13  # párrafo: su etiqueta de apertura (convert.Block.opening), con el estilo puesto en la cinta
USER_STYLE = _USER + 14  # letra: tamaño, color o letra puestos en la cinta, en CSS: vuelven como <span style>
TABLE_ROW = _USER + 17  # fila de tabla («Nivel | 5»): "table" o "table-head" (cabecera)
TABLE_PAD = 8           # píxeles entre el borde de una celda y su texto (arriba y abajo, la mitad)
BREAK_TAG = _USER + 18  # carácter de salto: etiqueta original con sus atributos
FRAME_KIND = _USER + 16  # párrafo en recuadro: su tipo (convert.BOX_KINDS), "" el de siempre
BOOK_LOOK = _USER + 15  # párrafo con el aspecto del libro (su etiqueta y su CSS): sin el título azul de la hoja
MONO = _USER + 19  # letra monoespaciada del libro (<code>): pantallas de estado, chats; vuelve como <code>
MARKED = _USER + 20  # letra resaltada del libro (<mark>): vuelve como <mark>
FRAME_BORDER = _USER + 21  # párrafo en recuadro: su borde (convert.FRAME_BORDERS), "" el propio del tipo
RAW_TABLE = _USER + 22     # tabla HTML/CSS preservada (<table …>…): su línea original completa
RAW_CELLS = _USER + 23     # mapa de celdas de RAW_TABLE para actualizar texto editado sin perder estilos
CELL_BG = _USER + 24       # celda de tabla nativa: color de fondo propio ('#rrggbb')
IMG_ALIGN = _USER + 25     # párrafo de imagen: 'left', 'right', 'justify' o '' (centrada)
CELL_BORDER = _USER + 26   # celda de tabla nativa: bordes propios por lado (convert.encode_cell_border)
TABLE_GLOW = _USER + 27    # tabla (nativa o RAW_TABLE): JSON con sombras box-shadow y border-radius para la hoja
SCENE = _USER + 28         # párrafo: marcado explícitamente como separador de escena (<separador>)
SCENE_TITLE = _USER + 29   # separador de escena marcado manualmente como subtítulo en el índice
CELL_LETTERS = _USER + 31  # párrafo de una celda de RAW_TABLE: aspecto de sus letras (la negrita de <th>, el CSS), no del texto
CELL_PART = _USER + 32     # ídem: a qué trozo del HTML de la celda pertenece (raw_table.cell_parts)
CELL_INDENT = _USER + 33   # ídem: su text-indent en el CSS de un EPUB
INHERITED = _USER + 30     # párrafo de un EPUB: «alineación|sangría» que hereda (faithful.BookStyle.inherited)
HIDDEN_MARK = "⊘"  # título que no se ve como texto en el EPUB (oculto o dibujado): en el margen y en el navegador
SUBTITLE_MARK = "§"  # marca de ese separador en el margen y en el navegador; ❖ ya es un separador posible
LINK_COLOR = "#2a62c8"  # enlaces en la hoja, como en Word; TextEditor pone el azul del tema
NOTE = convert.NOTE_MARK  # la de convert: con «[Arco 2]» dentro se pintaba solo hasta su «]»
THUMB = 160  # alto de las miniaturas de ilustración en la hoja, en píxeles
SPACE = 10  # píxeles entre párrafos, como el espaciado de Word (no se guarda)
FONT_SIZE = 12  # puntos del texto a 100 %


# Estilos de lista (convert.LIST_STYLES, nombres de CSS) y el de Qt con que se ven en la hoja
LISTS = dict(zip(convert.LIST_STYLES, (
    QTextListFormat.Style.ListDisc, QTextListFormat.Style.ListCircle, QTextListFormat.Style.ListSquare,
    QTextListFormat.Style.ListDecimal, QTextListFormat.Style.ListLowerAlpha, QTextListFormat.Style.ListUpperAlpha,
    QTextListFormat.Style.ListLowerRoman, QTextListFormat.Style.ListUpperRoman)))


def _plain_format():
    return QTextCharFormat()


# ------------------------------------------------------------------ texto con formato: lo que se ve es el HTML
# Cada letra de la hoja recuerda las etiquetas que la rodean en el libro (STACK), tal cual: un <span class>, un
# <ruby> o una nota <a id=… epub:type=…> vuelven enteros aunque la hoja no sepa dibujarlos. Lo que sí sabe dibujar
# (cursiva, negrita, subrayado, tachado, superíndice, subíndice, tamaño, color, letra, enlaces) se ve como en el
# libro; al volcar, lo que se cambió con la cinta añade o quita sus etiquetas (_wanted).
STACK_SEP = "\x1f"
VOID_CHAR = "⁠"  # unión de palabras: ni se ve ni separa; lleva una etiqueta vacía del libro (VOID)
LINE_BREAK = " "  # salto de línea dentro del párrafo: <br/> (Mayús+Intro)
TAG = re.compile(r'<(/?)([A-Za-z][\w:.-]*)((?:\s+[^\s=<>/"]+(?:\s*=\s*"[^"<>]*")?)*)\s*(/?)>')
VOID_TAGS = convert.VOID_ELEMENTS  # los de MDN: sin cierre
# Las que convert._inline conserva al guardar: otro «<…>» es texto («<Habilidad adquirida>» de una ventana de estado);
# como etiqueta se comía su texto en la hoja
KEPT_TAGS = set(convert.RAW_TAG_NAMES) | {"i", "b", "sup", "sc", "a"}
MARK_COLOR = HIGHLIGHTS[0][1]  # el amarillo con que los lectores pintan <mark>
SIZES = (0.7, 0.8, 1.0, 1.2, 1.5, 2.0, 2.4)  # tamaños relativos de Qt: FontSizeAdjustment de -2 a 4
# tamaño exacto de una letra de un título o de un estilo con nombre, en veces el texto. Sin FontSizeAdjustment: con él
# puesto, Qt no hace caso del tamaño en puntos que le da la hoja
NAMED_SIZE = QTextFormat.Property.UserProperty + 120
NAMED_PARA = QTextFormat.Property.UserProperty + 121
UNSEEN = QTextFormat.Property.UserProperty + 122  # título que solo está en el índice del EPUB de entrada (faithful.hidden_titles)
# aspecto (paragraph_look) con que se pusieron las letras del párrafo: con el libro abierto puede cambiar el CSS («Estilo
# de la aplicación»), y lo que venía de su etiqueta no es de quien edita
LETTERS = QTextFormat.Property.UserProperty + 123
HEADING_SIZES = {"h1": "1.5em", "h2": "1.3em", "h3": "1.15em", "h4": "1.05em"}
CSS = None  # hoja del EPUB de entrada (faithful.BookStyle): sus clases y fuentes se ven en la hoja; None con un PDF
# Las que ha tenido el libro con el editor abierto, la primera al abrirlo. Cada letra dice con cuál se puso (SHEET): si
# dump leyera siempre CSS, lo que una clase (<span class="x">) pone o quita ahora pasaría al texto
SHEETS = [None]
SHEET = QTextFormat.Property.UserProperty + 124  # letra: el número de su hoja en SHEETS; sin él, la primera
REBUILT = False  # EPUB de entrada rehecho por la app («Estilo de la aplicación»): sus títulos salen con el estilo de ella
FAMILIES = {}  # familia del CSS del libro abierto -> familia registrada en Qt (sus fuentes incrustadas)
_REGISTERED = {}  # sha1 de la fuente -> (id en QFontDatabase, familia en Qt) de las del libro abierto
_SYSTEM_FAMILIES = None  # fuentes instaladas en el equipo, tomadas antes de registrar las incrustadas de un EPUB


def own_look(f):
    """¿El título se ve con su etiqueta y no con el estilo de la app? Un EPUB rehecho por ella los escribe sin sus
    clases (faithful.flattened), salvo el oculto."""
    return bool(f.property(BOOK_LOOK)) and not (REBUILT and f.property(OPENING) != convert.HIDDEN_TITLE)


def _look_plain(f):
    """Aspecto de las letras de un párrafo sin etiqueta propia: el de siempre; en un título, con su tamaño exacto; en
    una tabla preservada, el de su celda."""
    return {"named_size": True} if f.property(HEADING) else f.property(CELL_LETTERS) or {}


def system_families():
    """Nombres de las fuentes escalables instaladas en el equipo (sin las incrustadas de los libros, las @ verticales
    ni las .fon antiguas de Windows que los lectores EPUB y Chromium no pueden dibujar), ordenados alfabéticamente."""
    global _SYSTEM_FAMILIES
    if _SYSTEM_FAMILIES is None:
        from PySide6.QtGui import QFontDatabase
        embedded = {name for _, name in _REGISTERED.values() if name}
        raw = [f for f in QFontDatabase.families() if f and not f.startswith("@") and f not in embedded]
        # Descarta fuentes raster/vectoriales antiguas (.fon como Roman, Script, Modern, System): Qt/GDI las dibuja,
        # pero DirectWrite (Chromium) y los lectores EPUB no las soportan ni existen como .ttf/.otf para incrustar.
        smooth = [f for f in raw if QFontDatabase.isSmoothlyScalable(f)]
        _SYSTEM_FAMILIES = tuple(sorted(smooth or raw, key=str.casefold))
    return list(_SYSTEM_FAMILIES)


def use_css(style, rebuilt=False, live=False):
    """La hoja se ve con el CSS de un EPUB de entrada (faithful.BookStyle), con sus fuentes incrustadas; None: la de
    siempre. FAMILIES es solo del libro de ahora: con un mapa para siempre, otro EPUB con el mismo nombre de familia
    («body-font») y otra fuente se veía con la del primero. Las fuentes del libro anterior se quitan de Qt: dos con
    el mismo nombre interno y distinto dibujo hacían que Qt eligiera la que quisiera. rebuilt: ver REBUILT. live: cambia
    con las hojas ya cargadas (SHEETS)."""
    from PySide6.QtCore import QByteArray
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtWidgets import QApplication
    global CSS, REBUILT
    if _SYSTEM_FAMILIES is None and QApplication.instance() is not None:
        system_families()  # instantánea antes de registrar las fuentes incrustadas del libro
    CSS, REBUILT = style, rebuilt
    if not live:
        SHEETS[:] = [style]
    elif not any(style is sheet for sheet in SHEETS):
        if style and SHEETS[-1] and style.fonts == SHEETS[-1].fonts:
            style.fonts = SHEETS[-1].fonts  # cada vista previa del CSS traía otra copia de las fuentes (varios MB)
        SHEETS.append(style)
    FAMILIES.clear()  # se vacía y no se reasigna: editor.FAMILIES es el mismo dict
    fonts = {hashlib.sha1(data).digest(): (family, data) for family, data in (style.fonts.items() if style else ())}
    for key in [key for key in _REGISTERED if key not in fonts]:
        QFontDatabase.removeApplicationFont(_REGISTERED.pop(key)[0])
    for key, (family, data) in fonts.items():
        if key not in _REGISTERED:
            ident = QFontDatabase.addApplicationFontFromData(QByteArray(data))
            names = QFontDatabase.applicationFontFamilies(ident) if ident >= 0 else []
            _REGISTERED[key] = ident, (names[0] if names else None)
        FAMILIES[family] = _REGISTERED[key][1] or family


def _name(raw):
    """Nombre de una etiqueta: '<span class="x">' -> "span"."""
    m = TAG.match(raw)
    return m[2].lower() if m else ""


def _attr(raw, name):
    m = re.search(r"\s" + name + r'\s*=\s*"([^"]*)"', raw or "")
    return html.unescape(m[1]) if m else ""


def _style(text):
    """Declaraciones de un atributo style: {"font-size": "1.2em", …}."""
    out = {}
    for part in (text or "").split(";"):
        key, _, value = part.partition(":")
        if key.strip() and value.strip():
            out[key.strip().lower()] = value.strip()
    return out


def css_number(value, units, strict=False):
    """Ignora valores desconocidos; señala los números mal formados al validar el código."""
    m = re.fullmatch(r"([0-9.]+)\s*" + units, value)
    if m:
        try:
            number = float(m[1])
        except ValueError:
            number = math.inf
        if math.isfinite(number):
            return number, m[2]
        if strict:
            raise ValueError(f"Valor CSS numérico no válido: «{value}».")
    return 0, None


def css_color(value):
    """QColor de un color de CSS: también rgb()/rgba(), que es como Chromium escribe los colores (QColor no los lee
    y los dejaba en negro)."""
    m = re.fullmatch(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+)\s*)?\)", (value or "").strip())
    if m:
        alpha = float(m[4]) if m[4] else 1.0
        return QColor(*(min(255, int(m[n])) for n in (1, 2, 3)), round(255 * min(1.0, alpha)))
    return QColor(value or "")


def _css(v, decls):
    """Aplica declaraciones de CSS al aspecto v (las que la hoja sabe dibujar)."""
    for key, value in decls.items():
        value = value.lower().replace("!important", "").strip()
        if value in ("inherit", "initial", "unset", "revert"):  # lo del padre sigue (el reinicio de los EPUB de Sigil)
            continue
        if key == "font-style":
            v["italic"] = value in ("italic", "oblique")
        elif key == "font-weight":
            v["bold"] = value in ("bold", "bolder") or (value.isdigit() and int(value) >= 600)
        elif key == "font-size":
            size, unit = css_number(value, "(em|rem|%)")
            if unit:
                v["size"] = v.get("size", 1.0) * size / (100 if unit == "%" else 1)
            elif value in ("smaller", "small", "x-small"):
                v["size"] = v.get("size", 1.0) * 0.83
            elif value in ("larger", "large", "x-large"):
                v["size"] = v.get("size", 1.0) * 1.2
        elif key == "font-variant":
            v["smallcaps"] = "small-caps" in value
        elif key in ("text-decoration", "text-decoration-line"):
            v["underline"], v["strike"] = "underline" in value, "line-through" in value
        elif key == "vertical-align" and value in ("super", "sub", "baseline"):
            v["valign"] = value
        elif key == "color" and re.fullmatch(r"#[0-9a-f]{3,8}|[a-z]+|rgba?\([^)]*\)", value):
            v["color"] = value
        elif key in ("background-color", "background") and re.fullmatch(r"#[0-9a-f]{3,8}|[a-z]+|rgba?\([^)]*\)", value):
            v["background"] = None if value in ("transparent", "none") else value
        elif key == "font-family":
            first = decls[key].split(",")[0].strip().strip("\"'")
            if first.lower() not in ("serif", "sans-serif", "inherit", "monospace"):
                v["family"] = FAMILIES.get(first, first)
            elif first.lower() == "monospace":
                v["family"] = "Consolas"


def visual(stack, para=None, f=None):
    """Aspecto de una letra con estas etiquetas encima en un párrafo con el aspecto para: con el CSS de ahora o, si ya
    está puesta con el formato f, con el suyo (SHEETS)."""
    v = dict(para or {})
    sheet = next((n for n, style in enumerate(SHEETS) if style is CSS), 0) if f is None else f.property(SHEET) or 0
    css = SHEETS[min(sheet, len(SHEETS) - 1)]
    if stack and sheet:
        v["sheet"] = sheet
    v.setdefault("size", 1.0)
    for raw in stack:
        name = _name(raw)
        if name in ("i", "em", "cite", "dfn", "var"):
            v["italic"] = True
        elif name in ("b", "strong"):
            v["bold"] = True
        elif name in ("u", "ins"):
            v["underline"] = True
        elif name in ("s", "del", "strike"):
            v["strike"] = True
        elif name == "sup":
            v["valign"] = "super"
        elif name == "sub":
            v["valign"] = "sub"
        elif name == "small":
            v["size"] *= 0.83
        elif name == "big":
            v["size"] *= 1.2
        elif name == "sc":
            v["smallcaps"] = True
        elif name == "rt":  # furigana: la lectura, pequeña y arriba
            v.update(size=v["size"] * 0.6, valign="super", color="#888888")
        elif name == "rp":  # los paréntesis para lectores sin furigana: en la hoja no se ven
            v["hidden"] = True
        elif name in ("code", "tt", "kbd", "samp"):
            v["family"], v["mono"] = "Consolas", True
        elif name == "mark":
            v["background"], v["marked"] = MARK_COLOR, True
        elif name == "a" and _attr(raw, "href"):
            v.update(href=_attr(raw, "href"), underline=True)
        if css:
            _css(v, css.props(name, _attr(raw, "class").split()))
        _css(v, _style(_attr(raw, "style")))
    return v


def highlight_ink(color):
    """Letra clara sobre un resaltado oscuro y oscura sobre uno claro."""
    c = QColor(color)
    if not c.isValid():
        return HIGHLIGHT_INK
    lum = 0.299 * c.redF() + 0.587 * c.greenF() + 0.114 * c.blueF()
    return DARK["ink"] if lum < 0.5 else HIGHLIGHT_INK


def size_step(size):
    """El FontSizeAdjustment (-2 a 4) más parecido a size veces la letra del texto."""
    return min(range(len(SIZES)), key=lambda n: abs(SIZES[n] - size)) - 2


def size_of(f):
    """Tamaño de una letra de la hoja, en veces el del texto."""
    return f.property(NAMED_SIZE) or SIZES[int(f.property(QTextFormat.Property.FontSizeAdjustment) or 0) + 2]


def look_format(v):
    """QTextCharFormat de un aspecto de visual()."""
    f = link_format(v["href"]) if v.get("href") else QTextCharFormat()
    f.setFontItalic(bool(v.get("italic")))
    f.setFontWeight(QFont.Weight.Bold if v.get("bold") else QFont.Weight.Normal)
    f.setFontUnderline(bool(v.get("underline")))
    f.setFontStrikeOut(bool(v.get("strike")))
    f.setVerticalAlignment({"super": QTextCharFormat.VerticalAlignment.AlignSuperScript,
                            "sub": QTextCharFormat.VerticalAlignment.AlignSubScript}.get(
        v.get("valign"), QTextCharFormat.VerticalAlignment.AlignNormal))
    f.setFontCapitalization(QFont.Capitalization.SmallCaps if v.get("smallcaps") else QFont.Capitalization.MixedCase)
    size = 0.7 if v.get("hidden") else v.get("size", 1.0)
    if v.get("named_size"):
        f.setProperty(NAMED_SIZE, size)
    elif step := size_step(size):
        f.setProperty(QTextFormat.Property.FontSizeAdjustment, step)
    if v.get("family"):
        f.setFontFamilies([v["family"]])
    if v.get("sheet"):
        f.setProperty(SHEET, v["sheet"])
    if v.get("mono"):
        f.setProperty(MONO, True)
    if v.get("marked"):
        f.setProperty(MARKED, True)
    background = css_color(v["background"]) if v.get("background") else None
    if background is not None and background.isValid() and background.alpha():
        f.setBackground(background)
    if v.get("hidden"):
        f.setForeground(QColor(0, 0, 0, 0))
    elif v.get("color") and not v.get("href"):
        c = css_color(v["color"])
        if c.isValid():
            f.setForeground(c)
    elif background is not None and background.isValid() and background.alpha() and not v.get("href"):
        f.setForeground(QColor(highlight_ink(background)))  # contraste legible sobre el resaltado (claro u oscuro)
    return f


def relaid(f, tags, para):
    """Formato de una letra puesta otra vez, con las etiquetas tags y el CSS de ahora, en un párrafo con el aspecto para."""
    g = look_format(visual(tags, para))
    if tags:
        g.setProperty(STACK, STACK_SEP.join(tags))
    for prop in (VOID, BREAK_TAG):
        if f.property(prop):
            g.setProperty(prop, f.property(prop))
    return g


def _drawn(kind, value):
    """¿Ocupa sitio en la línea? No los espacios sueltos ni una etiqueta vacía, salvo una imagen."""
    return bool(value.strip(" \t\r\n")) if kind == "text" else kind != "void" or _name(value) == "img"


def _is_end_break(item):
    return item[0] == "void" and _name(item[1]) == "br"


def _end_break_last(seq):
    """El <br/> final del párrafo no se ve en la hoja (parse_inline): con algo escrito o unido detrás partiría la
    línea en el libro. Vuelve al final, y solo uno."""
    last = max((n for n, item in enumerate(seq) if _drawn(*item[:2])), default=0)
    loose = [item for item in seq[:last] if _is_end_break(item)]
    if not loose:
        return seq
    head, tail = [item for item in seq[:last + 1] if not _is_end_break(item)], seq[last + 1:]
    if not any(map(_is_end_break, tail)):
        tail = [("void", loose[-1][1], seq[last][2]), *tail]
    return head + tail


def parse_inline(text):
    """Línea del editor sin su prefijo -> [(tipo, valor, pila)]: ("text", texto), ("br", etiqueta), ("void", etiqueta
    vacía tal cual: <a id="x"></a>, <span …/>, y el <br/> final, que en HTML no abre otra línea) o ("icon", <img> de
    un icono); pila: las etiquetas abiertas, de fuera adentro, tal cual. Un cierre sin su apertura queda como texto."""
    items, stack, opened, pos = [], [], [], 0
    if text.startswith(convert.HASH):  # «# » de texto al principio del párrafo (convert.HASH)
        text = "#" + text[len(convert.HASH):]

    def add_text(piece):
        if piece:  # «&lt;b>»: el texto «<b>» (convert.LITERAL_LT); una «|» de una celda (convert.BAR)
            items.append(("text", convert.ESCAPED_LT.sub("<", piece).replace(convert.BAR, "|"), tuple(stack)))

    for m in TAG.finditer(text):
        add_text(text[pos:m.start()])
        pos = m.end()
        raw, name = m[0], m[2].lower()
        if convert.ICON.fullmatch(raw):
            items.append(("icon", raw, tuple(stack)))
        elif m[2] not in KEPT_TAGS:
            add_text(raw)
        elif m[1]:
            at = next((n for n in range(len(stack) - 1, -1, -1) if _name(stack[n]) == name), None)
            if at is None:
                add_text(raw)
                continue
            if at == len(stack) - 1 and opened[at] == len(items):  # vacía: <a id="x"></a>
                items.append(("void", stack[at] + raw, tuple(stack[:at])))
            del stack[at:], opened[at:]
        elif m[4] or name in VOID_TAGS:
            items.append(("br" if name == "br" else "void", raw, tuple(stack)))
        else:
            stack.append(raw)
            opened.append(len(items))
    add_text(text[pos:])
    last = max((n for n, item in enumerate(items) if _drawn(*item[:2])), default=None)
    if last is not None and items[last][0] == "br":  # como línea, dejaba un renglón vacío que el libro no tiene
        items[last] = ("void", *items[last][1:])
    return items


def _serialize(seq):
    """[(tipo, valor, etiquetas)] -> HTML con las etiquetas bien anidadas: entre trozo y trozo se cierra lo justo y
    se abre lo que falta (las comunes por fuera siguen abiertas)."""
    out, opened, link_ids = [], [], set()
    for kind, value, tags in _end_break_last(seq):
        same = 0
        while same < min(len(opened), len(tags)) and opened[same] == tags[same]:
            same += 1
        out.extend(f"</{_name(t)}>" for t in reversed(opened[same:]))
        for tag in tags[same:]:
            ident = _attr(tag, "id") if _name(tag) == "a" else ""
            if ident in link_ids:
                tag = re.sub(r'\sid\s*=\s*"[^"]*"', "", tag)
            elif ident:
                link_ids.add(ident)
            out.append(tag)
        opened = list(tags)
        out.append(convert.LITERAL_LT.sub("&lt;", value) if kind == "text" else value)
    out += [f"</{_name(t)}>" for t in reversed(opened)]
    return "".join(out)


def _still(raw, f):
    """¿Sigue la etiqueta raw en una letra con el formato f? Las que la cinta pone o quita (cursiva, negrita…) solo
    si su formato sigue ahí; las demás (span, ruby…) siempre."""
    name = _name(raw)
    va = f.verticalAlignment()
    owned = {"i": f.fontItalic(), "em": f.fontItalic(), "b": f.fontWeight() >= QFont.Weight.DemiBold,
             "strong": f.fontWeight() >= QFont.Weight.DemiBold, "u": f.fontUnderline(), "ins": f.fontUnderline(),
             "s": f.fontStrikeOut(), "del": f.fontStrikeOut(), "strike": f.fontStrikeOut(),
             "sup": va == QTextCharFormat.VerticalAlignment.AlignSuperScript,
             "sub": va == QTextCharFormat.VerticalAlignment.AlignSubScript,
             "sc": f.fontCapitalization() == QFont.Capitalization.SmallCaps,
             "code": bool(f.property(MONO)), "tt": bool(f.property(MONO)), "kbd": bool(f.property(MONO)),
             "samp": bool(f.property(MONO)), "mark": bool(f.property(MARKED))}
    if name in owned:
        return owned[name]
    if name == "a" and _attr(raw, "href"):
        return f.isAnchor() and f.anchorHref() == _attr(raw, "href")
    return True


def _wanted(f, stack, para):
    """Etiquetas de una letra al volcar: las suyas que siguen y las que pide lo puesto con la cinta."""
    original = visual(stack, para, f)
    kept, original_format = [], None
    for tag in stack:
        if _still(tag, f):
            kept.append(tag)
        elif _name(tag) == "a" and f.isAnchor() and f.anchorHref():
            href = html.escape(f.anchorHref())
            kept.append(re.sub(r'(\shref\s*=\s*)"[^"]*"', lambda m: f'{m[1]}"{href}"', tag))
        else:
            if original_format is None:
                original_format = look_format(original)
            if not _still(tag, original_format):
                kept.append(tag)
    v = original if tuple(kept) == stack else visual(kept, para, f)
    va = f.verticalAlignment()
    add = []
    if f.isAnchor() and f.anchorHref() and f.anchorHref() != v.get("href"):
        add.append(f'<a href="{html.escape(f.anchorHref())}">')
    if f.fontWeight() >= QFont.Weight.DemiBold and not v.get("bold"):
        add.append("<b>")
    if f.fontItalic() and not v.get("italic"):
        add.append("<i>")
    if f.fontUnderline() and not v.get("underline") and not f.isAnchor():
        add.append("<u>")
    if f.fontStrikeOut() and not v.get("strike"):
        add.append("<s>")
    if f.fontCapitalization() == QFont.Capitalization.SmallCaps and not v.get("smallcaps"):
        add.append("<sc>")
    if va == QTextCharFormat.VerticalAlignment.AlignSuperScript and v.get("valign") != "super":
        add.append("<sup>")
    if va == QTextCharFormat.VerticalAlignment.AlignSubScript and v.get("valign") != "sub":
        add.append("<sub>")
    if f.property(MONO) and not v.get("mono"):
        add.append("<code>")
    if f.property(MARKED) and not v.get("marked"):
        add.append("<mark>")
    overrides = []
    if v.get("bold") and f.fontWeight() < QFont.Weight.DemiBold:
        overrides.append("font-weight: normal")
    if v.get("italic") and not f.fontItalic():
        overrides.append("font-style: normal")
    if v.get("smallcaps") and f.fontCapitalization() != QFont.Capitalization.SmallCaps:
        overrides.append("font-variant: normal")
    if (v.get("underline") and not f.fontUnderline()) or (v.get("strike") and not f.fontStrikeOut()):
        marks = [name for name, on in (("underline", f.fontUnderline()), ("line-through", f.fontStrikeOut())) if on]
        overrides.append("text-decoration: " + (" ".join(marks) or "none"))
    if v.get("valign") in ("super", "sub") and va == QTextCharFormat.VerticalAlignment.AlignNormal:
        overrides.append("vertical-align: baseline")
    if v.get("background") and f.background().style() == Qt.BrushStyle.NoBrush:
        overrides.append("background-color: transparent")  # «Sin resaltado» sobre un fondo del libro
    if (v.get("color") and css_color(v["color"]).isValid() and not v.get("hidden")
            and not f.isAnchor() and f.foreground().style() == Qt.BrushStyle.NoBrush):
        overrides.append("color: inherit")  # «Automático» sobre un color del libro
    if user_style := f.property(USER_STYLE):
        overrides.append(user_style)
    if overrides:
        add.append(f'<span style="{html.escape("; ".join(overrides))}">')
    return tuple(kept + add)


def _stack_of(f):
    value = f.property(STACK)
    return tuple(value.split(STACK_SEP)) if isinstance(value, str) and value else ()


def paragraph_look(opening, inherited="", chain=()):
    """(aspecto de sus letras, {"align", "indent", "quote"}) de un párrafo con esa etiqueta de apertura: el de su
    etiqueta (un título, más grande), el de sus clases en el CSS del libro y el de su style. inherited: lo que hereda
    de lo que lo rodea (INHERITED), si nada suyo dice otra cosa; chain: en una tabla, los elementos que lo rodean
    (BookStyle.nested)."""
    m = convert.OPENING.match(opening or "")
    if not m:
        return {}, {}
    tag, attrs = m[1].lower(), m[2] or ""
    decls = {"font-weight": "bold", "font-size": HEADING_SIZES.get(tag, "1em")} if tag in convert.HEADING_TAGS else {}
    if CSS:
        decls.update({k: v for k, v in CSS.props("body", []).items() if k == "font-family"})
        decls.update(CSS.nested((*chain, (tag, tuple(_attr(attrs, "class").split())))))
    style = NAMED_LOOK.get(named_style_id(attrs)) if "est-" in attrs else None
    if style:
        decls.update(style)
    inline_decls = _style(_attr(attrs, "style"))
    decls.update(inline_decls)
    for key, value in zip(("text-align", "text-indent"), inherited.split("|") if inherited else ()):
        if value and decls.get(key, "inherit").lower() in ("inherit", "unset"):
            decls[key] = value
    v = {}
    _css(v, decls)
    if style and style.get("font-family") in ("serif", "sans-serif") and "font-family" not in inline_decls:
        v["family"] = "Georgia" if style["font-family"] == "serif" else "Segoe UI"
    if style and "font-size" in style or tag in convert.HEADING_TAGS:
        v["named_size"] = True
    v.pop("background", None)  # el fondo de un párrafo del CSS (p { background: #fff }) pintaba cada letra en la hoja
    return v, {"align": decls.get("text-align", "").lower(), "indent": decls.get("text-indent", "").lower(),
               "quote": tag == "blockquote", "left": decls.get("margin-left", "").lower(),
               "above": decls.get("margin-top", "").lower(), "below": decls.get("margin-bottom", "").lower(),
               "size": v.get("size", 1.0) if style else 1.0}


def _retag(opening, tag):
    """La etiqueta de apertura con otro nombre y los mismos atributos: '<p class="x">' -> '<h3 class="x">'."""
    m = convert.OPENING.match(opening)
    return f"<{tag}{m[2] if m and m[2] else ''}>"


NAMED_LOOK = {}
_NAMED_FONTS = {}


def use_named_styles(styles):
    from PySide6.QtCore import QByteArray
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtWidgets import QApplication

    clean = convert.clean_named_styles(styles)
    if QApplication.instance() is not None:
        if _SYSTEM_FAMILIES is None:
            system_families()  # instantánea de fuentes del equipo antes de registrar las empaquetadas
        known = {name.casefold() for name in QFontDatabase.families()}
        families = {s["props"]["font_family"] for s in clean if "font_family" in s["props"]}
        for family in sorted(families, key=str.casefold):
            is_bundled = family.casefold() in {n.casefold() for n in (*convert.FONTS, *convert.HEADING_FONTS)}
            if not is_bundled and family.casefold() in known:
                continue  # fuente del equipo ya conocida por Qt: no hace falta volver a abrirla
            for _, _, path, ttc_idx in convert.find_system_font(family):
                key = (path, ttc_idx)
                if key not in _NAMED_FONTS:
                    if ttc_idx:
                        ident = QFontDatabase.addApplicationFontFromData(QByteArray(convert.font_data(path, ttc_idx)))
                    else:
                        ident = QFontDatabase.addApplicationFont(str(path))
                    _NAMED_FONTS[key] = QFontDatabase.applicationFontFamilies(ident) if ident >= 0 else []
    NAMED_LOOK.clear()
    NAMED_LOOK.update({s["id"]: convert.named_style_declarations(s["props"]) for s in clean})


def named_style_id(opening):
    return next((key for key in convert.named_style_ids(opening) if key in NAMED_LOOK), "")


def with_named_style(opening, style_id=""):
    """Cambia la clase del estilo y conserva las demás clases y atributos."""
    changes = {key: "" for key in convert.named_style_ids(opening) if key in NAMED_LOOK and key != style_id}
    return convert.change_style_classes(convert.double_quoted(opening or "<p>"), changes, add=style_id)


def _with_style(opening, key, value):
    """La etiqueta de apertura con key: value en su style (None quita key; sin nada, sin style)."""
    m = convert.OPENING.match(opening)
    tag, attrs = (m[1], m[2] or "") if m else ("p", "")
    decls = _style(_attr(attrs, "style"))
    if value is None:
        decls.pop(key, None)
    else:
        decls[key] = value
    style = "; ".join(f"{k}: {v}" for k, v in decls.items())
    attrs = re.sub(r'\sstyle\s*=\s*"[^"]*"', "", attrs)
    return f'<{tag}{attrs} style="{html.escape(style)}">' if style else f"<{tag}{attrs}>"


VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


def link_format(href, f=None):
    """Formato de carácter de un enlace (o sin enlace, con href vacío): subrayado y en color, como Word."""
    f = f or QTextCharFormat()
    f.setAnchor(bool(href))
    f.setAnchorHref(href)
    f.setFontUnderline(bool(href))
    if href:
        f.setForeground(QColor(LINK_COLOR))
    else:
        f.clearForeground()
    return f
