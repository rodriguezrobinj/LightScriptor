"""HTML en línea de un bloque (<b>, <span style>, <ruby>, notas…) a fragmentos con atributos (InlineRun)."""

import base64
import html
import re
from dataclasses import fields
from html.parser import HTMLParser
from urllib.parse import unquote

from lnc.motor.convert.markup import BAD_XML, ICON, VOID_ELEMENTS
from lnc.motor.design.cssrules import _parse_decls, blend_on_white, extract_bg_color, parse_color

from .nodes import InlineRun

ATTRIBUTE = re.compile(r'([\w:.-]+)\s*=\s*"([^"]*)"')
SPACES = re.compile(r"[ \t\r\n\f]+")  # los de HTML: el espacio duro se queda
LENGTH = re.compile(r"(-?\d*\.?\d+)(em|rem|px|pt|%)?")
WEB = re.compile(r"(?:https?://|mailto:)\S+", re.I)
MARK = "#ffff00"  # <mark> sin color propio, como lo pinta un navegador
FORMATS = {
    "b": {"bold": True}, "strong": {"bold": True}, "i": {"italic": True}, "em": {"italic": True},
    "cite": {"italic": True}, "dfn": {"italic": True}, "var": {"italic": True},
    "u": {"underline": True}, "ins": {"underline": True},
    "s": {"strike": True}, "del": {"strike": True}, "strike": {"strike": True},
    "sup": {"sup": True, "sub": False}, "sub": {"sub": True, "sup": False},
    "code": {"mono": True}, "kbd": {"mono": True}, "samp": {"mono": True}, "tt": {"mono": True},
    "mark": {"highlight": MARK},
}
SIZES = {"xx-small": 0.6, "x-small": 0.75, "small": 0.85, "medium": 1.0, "large": 1.2, "x-large": 1.5, "xx-large": 2.0}
# Bloques que pueden venir dentro de una celda: cada uno abre párrafo
BLOCKS = frozenset({"p", "div", "li", "ul", "ol", "dl", "dt", "dd", "table", "tr", "td", "th", "caption", "blockquote",
                    "pre", "section", "h1", "h2", "h3", "h4", "h5", "h6"})
_LOOK = [f.name for f in fields(InlineRun) if f.name not in ("text", "ruby", "footnote_id", "line_break", "image")]


def attributes(text):
    """{nombre: valor} de los atributos de una etiqueta de apertura."""
    return {name.lower(): html.unescape(value) for name, value in ATTRIBUTE.findall(text)}


def declarations(style):
    """{propiedad: valor} de un atributo style; gana la última."""
    return {prop.lower(): value.strip() for prop, value, _ in _parse_decls(style)} if style else {}


def css_length(value):
    """Medida CSS en em, o None si no se indica o es un porcentaje."""
    m = LENGTH.fullmatch((value or "").strip().lower())
    if not m or m[2] == "%" or (not m[2] and float(m[1])):
        return None
    return round(float(m[1]) / {"px": 16, "pt": 12}.get(m[2], 1), 3)


def css_color(value):
    """Color CSS como «#rrggbb» (el transparente, mezclado con el blanco de la página), o ""."""
    rgba = parse_color(value)
    return blend_on_white(rgba) if rgba else ""


def css_background(css):
    """Color de fondo de unas declaraciones, o ""."""
    found = ""
    for prop in ("background", "background-color"):
        color = extract_bg_color(prop, css[prop]) if prop in css else None
        found = blend_on_white(color) if isinstance(color, tuple) else "" if color == "transparent" else found
    return found


def css_align(css):
    value = css.get("text-align", "").lower()
    return {"start": "left", "end": "right"}.get(value, value if value in ("left", "center", "right", "justify") else "")


def _css_format(css, size):
    """Atributos de InlineRun que fija un style; size es el tamaño del texto que lo rodea."""
    out = {}
    if weight := css.get("font-weight", "").lower():
        out["bold"] = weight in ("bold", "bolder") or weight.isdecimal() and int(weight) >= 600
    if slant := css.get("font-style", "").lower():
        out["italic"] = slant.startswith(("italic", "oblique"))
    if caps := css.get("font-variant", css.get("font-variant-caps", "")).lower():
        out["small_caps"] = "small-caps" in caps
    line = css.get("text-decoration", css.get("text-decoration-line", "")).lower()
    if line:
        out |= {"underline": "underline" in line, "strike": "line-through" in line}
    vertical = css.get("vertical-align", "").lower()
    if vertical in ("super", "sub"):
        out |= {"sup": vertical == "super", "sub": vertical == "sub"}
    if color := css_color(css.get("color")):
        out["color"] = color
    if back := css_background(css):
        out["highlight"] = back
    family = css.get("font-family", "").split(",")[0].strip().strip("\"'")
    if family.lower() == "monospace":
        out["mono"] = True
    elif family and family.lower() not in ("serif", "sans-serif", "inherit", "initial", "cursive", "fantasy"):
        out["font_family"] = BAD_XML.sub("", family)
    raw = css.get("font-size", "").lower()
    if raw in SIZES:
        out["size"] = SIZES[raw]
    elif m := LENGTH.fullmatch(raw):
        value = float(m[1])
        out["size"] = (value * size if m[2] == "em" else value * size / 100 if m[2] == "%"
                       else css_length(raw) or size)
    return out


class _Inline(HTMLParser):
    """Recorre el HTML llevando el formato vigente. add_note(fragmentos) apunta una nota y devuelve su número."""

    def __init__(self, add_note, linked, pre):
        super().__init__(convert_charrefs=True)
        self.add_note, self.linked, self.pre = add_note, linked, pre
        self.paragraphs, self.format, self.stack = [([], "")], {}, []
        self.ruby = None    # base que espera su lectura; None fuera de un <ruby>
        self.base_format = {}  # el de esa base: su <b> ya se cerró al llegar la lectura
        self.reading = None  # lectura que se está leyendo; None fuera de un <rt>

    @property
    def runs(self):
        return self.paragraphs[-1][0]

    def new_paragraph(self, align=""):
        self.paragraphs.append(([], align))

    def handle_starttag(self, tag, attrs):
        attrs = {name: value or "" for name, value in attrs}
        css = declarations(attrs.get("style", ""))
        if tag in VOID_ELEMENTS:
            if tag == "br":
                self.runs.append(InlineRun(line_break=True))
            elif tag == "hr":
                self.new_paragraph()
            elif tag == "img":
                self.picture(attrs)
            return
        kind, saved = "", (self.format, self.paragraphs, self.ruby, self.reading)
        if tag in BLOCKS:
            kind = "block"
            self.new_paragraph(css_align(css) or attrs.get("align", "").lower())
        elif tag == "ruby":
            kind, self.ruby = "ruby", ""
        elif tag in ("rt", "rtc") and self.ruby is not None and self.reading is None:
            kind, self.reading = "rt", ""
        elif tag == "rp":
            kind = "rp"
        elif tag == "span" and attrs.get("class") == "nota":
            kind, self.paragraphs, self.format = "note", [([], "")], {}
        self.stack.append((tag, kind, saved))
        look = dict(FORMATS.get(tag, {}))
        size = self.format.get("size", 1.0)
        if tag == "small":
            look = {"small_caps": True} if "sc" in attrs.get("class", "").split() else {"size": size * 0.85}
        elif tag == "big":
            look = {"size": size * 1.2}
        elif tag == "a":
            href = attrs.get("href", "").strip()
            if href.startswith("lnc:cap:"):
                look = {"href": unquote(href)}
            elif WEB.fullmatch(href):  # los demás apuntan a archivos del EPUB de origen, que aquí no están
                look = {"href": BAD_XML.sub("", href)}
            elif "noteref" in attrs.get("epub:type", "") + attrs.get("role", "") or "nref" in attrs.get("class", "").split():
                look = dict(FORMATS["sup"])  # elevada por su hoja de estilo: aquí no está y quedaba «vida1»
        look |= _css_format(css, size)
        if look:
            self.format = self.format | look

    def handle_endtag(self, tag):
        if tag in VOID_ELEMENTS or all(name != tag for name, _, _ in self.stack):
            return
        while True:
            name, kind, saved = self.stack.pop()
            self.leave(kind, saved)
            if name == tag:
                return

    def leave(self, kind, saved):
        if kind == "rt":
            self.pair()
        elif kind == "ruby":
            base, self.ruby = self.ruby, saved[2]
            self.text(base)  # lo que no llevaba lectura
        elif kind == "note":
            runs = _joined(self.paragraphs)
            self.paragraphs = saved[1]
            if runs:
                self.runs.append(InlineRun(footnote_id=self.add_note(runs)))
        elif kind == "block":
            self.new_paragraph()
        self.format = saved[0]

    def pair(self):
        """Cierra una lectura: con su base; la de más («<rb>漢</rb><rb>字</rb><rt>かん</rt><rt>じ</rt>») sigue a la anterior."""
        base, reading = self.ruby, " ".join(self.reading.split())
        self.ruby, self.reading, self.format = "", None, self.base_format
        last = self.runs[-1] if self.runs else None
        if base and reading:
            self.append(InlineRun(base, ruby=(base, reading)))
        elif base:
            self.text(base)
        elif reading and last and last.ruby:
            last.ruby = (last.ruby[0], last.ruby[1] + reading)
        elif reading:
            self.text(reading)

    def picture(self, attrs):
        icon = ICON.fullmatch(f'<img class="{attrs.get("class", "")}" src="{attrs.get("src", "")}" alt=""/>')
        if icon:
            self.runs.append(InlineRun(image=base64.b64decode(icon[1])))
        elif alt := attrs.get("alt", "").strip():  # imagen suelta de un EPUB: su archivo no está en el bloque
            self.text(alt)

    def handle_data(self, data):
        if any(kind == "rp" for _, kind, _ in self.stack):
            return
        data = BAD_XML.sub("", data)
        if self.reading is not None:
            self.reading += data
        elif self.ruby is not None:
            self.ruby += SPACES.sub(" ", data).strip(" ")
            self.base_format = self.format
        elif self.pre:
            for n, line in enumerate(data.replace("\r\n", "\n").split("\n")):
                if n:
                    self.runs.append(InlineRun(line_break=True))
                self.text(line.replace("\t", "    "))
        else:
            self.text(SPACES.sub(" ", data))

    def text(self, data):
        last = self.runs[-1] if self.runs else None
        if not self.pre and (last is None or last.line_break or last.text.endswith(" ")):
            data = data.lstrip(" ")
        if data:
            self.append(InlineRun(data))

    def append(self, run):
        for name, value in self.format.items():
            setattr(run, name, value)
        last = self.runs[-1] if self.runs else None
        if (last and last.text and not (last.ruby or run.ruby)
                and all(getattr(last, name) == getattr(run, name) for name in _LOOK)):
            last.text += run.text
            return
        self.runs.append(run)
        if run.href.startswith("lnc:cap:"):
            self.linked.append(run)


def _clean(runs, pre):
    """Sin el espacio del final ni los saltos de línea de los bordes."""
    while runs and runs[-1].line_break:
        runs.pop()
    while runs and runs[0].line_break:
        runs.pop(0)
    if runs and not pre and runs[-1].text and not runs[-1].ruby:
        runs[-1].text = runs[-1].text.rstrip(" ")
        if not runs[-1].text:
            runs.pop()
    return runs


def _joined(paragraphs):
    out = []
    for runs, _ in paragraphs:
        if runs := _clean(runs, False):
            out += [InlineRun(line_break=True)] * bool(out) + runs
    return out


def parse_inline(source, add_note, linked, pre=False):
    """[(fragmentos, alineación)] de los párrafos de source que no están vacíos. linked recoge los fragmentos con un
    enlace a otro capítulo (href «lnc:cap:Título»)."""
    parser = _Inline(add_note, linked, pre)
    parser.feed(source)
    parser.close()
    while parser.stack:
        parser.handle_endtag(parser.stack[-1][0])
    return [(runs, align) for runs, align in parser.paragraphs if _clean(runs, pre)]
