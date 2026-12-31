"""Constantes OOXML, resolución de colores/bordes/temas y hoja de estilos para lectura de .docx."""

import colorsys
import html
import io
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile

from PIL import Image

from .images import _jpeg
from .pdf_headings import CHAPTER_LABEL

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
STRICT_NS = "http://purl.oclc.org/ooxml/wordprocessingml/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
V_NS = "urn:schemas-microsoft-com:vml"
W14_NS = "http://schemas.microsoft.com/office/word/2010/wordml"
DC_NS = "http://purl.org/dc/elements/1.1/"
CP_NS = "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
DCTERMS_NS = "http://purl.org/dc/terms/"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

W = f"{{{W_NS}}}"
R = f"{{{R_NS}}}"
A = f"{{{A_NS}}}"
V = f"{{{V_NS}}}"
W14 = f"{{{W14_NS}}}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"

OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

# Colores de resaltado de Word (w:highlight) -> hex CSS
HIGHLIGHT_COLORS = {
    "yellow": "#ffff00", "green": "#00ff00", "cyan": "#00ffff", "magenta": "#ff00ff",
    "blue": "#0000ff", "red": "#ff0000", "darkBlue": "#000080", "darkCyan": "#008080",
    "darkGreen": "#008000", "darkMagenta": "#800080", "darkRed": "#800000",
    "darkYellow": "#808000", "darkGray": "#808080", "lightGray": "#c0c0c0",
    "black": "#000000", "white": "#ffffff",
}

# Paleta por defecto de Office si el .docx no trae word/theme/theme1.xml
DEFAULT_THEME = {
    "dk1": "000000", "lt1": "ffffff", "dk2": "44546a", "lt2": "e7e6e6",
    "accent1": "4472c4", "accent2": "ed7d31", "accent3": "a5a5a5",
    "accent4": "ffc000", "accent5": "5b9bd5", "accent6": "70ad47",
    "hlink": "0563c1", "folHlink": "954f72",
}
THEME_ALIAS = {
    "dark1": "dk1", "light1": "lt1", "dark2": "dk2", "light2": "lt2",
    "text1": "dk1", "background1": "lt1", "text2": "dk2", "background2": "lt2",
    "tx1": "dk1", "bg1": "lt1", "tx2": "dk2", "bg2": "lt2",
    "hyperlink": "hlink", "followedHyperlink": "folHlink",
}

# Estilo de borde OOXML -> CSS border-style
BORDER_CSS_STYLE = {
    "single": "solid", "thick": "solid", "wave": "solid", "doubleWave": "double",
    "double": "double", "triple": "double",
    "dotted": "dotted", "dotDash": "dashed", "dotDotDash": "dashed",
    "dashed": "dashed", "dashSmallGap": "dashed", "dashDotStroked": "dashed",
    "thinThickSmallGap": "double", "thickThinSmallGap": "double",
    "thinThickMediumGap": "double", "thickThinMediumGap": "double",
    "thinThickLargeGap": "double", "thickThinLargeGap": "double",
    "inset": "inset", "outset": "outset",
    "threeDEmboss": "ridge", "threeDEngrave": "groove",
    "none": "none", "nil": "none",
}

HEADING_ID = re.compile(r"^(?:heading|t[ií]tulo|titulo|ttulo|encabezado)\s*([1-6])$", re.I)
HEX6 = re.compile(r"^[0-9a-fA-F]{6}$")
NUM_LIST_STYLE = {
    "bullet": "disc", "decimal": "decimal", "decimalZero": "decimal",
    "lowerLetter": "lower-alpha", "upperLetter": "upper-alpha",
    "lowerRoman": "lower-roman", "upperRoman": "upper-roman",
}
BORDER_SIDES = ("top", "bottom", "left", "right")

# Nombres de los estilos con los que la app exporta recuadros y tablas (lnc.motor.export): al reabrir ese .docx se
# reconocen y vuelven a ser lo que eran. Por nombre: Word rehace los identificadores al guardar
OWN_FRAMES = {"Marco": "", "Marco Juego": "juego", "Marco Carta": "carta", "Marco Nota": "nota", "Marco Cita": "cita"}
OWN_TABLES = {"Tabla Libro": "", "Tabla Compacta": "compacta", "Tabla Cebra": "cebra", "Tabla Juego": "juego"}
OWN_ICON, OWN_BREAK, OWN_ORNAMENT = "icono", "separador", "adorno"  # nombres de sus imágenes que no son ilustraciones
OWN_ANCHOR = "_cap"  # marcador de cada título, al que apuntan los enlaces entre capítulos
MONO = "Consolas"  # letra de <code>


def _wattr(el, name, default=""):
    return el.get(W + name, default) if el is not None else default


def _bool_prop(el):
    """Propiedad booleana de Word (<w:b/> -> True, <w:b w:val="0"/> -> False, None -> no definida)."""
    if el is None:
        return None
    val = el.get(W + "val", "true").lower()
    return val not in ("0", "false", "off", "none")


def _tint_shade(hex6, tint="", shade=""):
    """Aplica themeTint (aclara hacia blanco) o themeShade (oscurece hacia negro) de OOXML."""
    r, g, b = (int(hex6[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    if tint and re.fullmatch(r"[0-9a-fA-F]{1,2}", tint):
        f = int(tint, 16) / 255.0
        l = l * f + (1.0 - f)
    elif shade and re.fullmatch(r"[0-9a-fA-F]{1,2}", shade):
        f = int(shade, 16) / 255.0
        l = l * f
    r, g, b = colorsys.hls_to_rgb(h, max(0.0, min(1.0, l)), s)
    return f"#{round(r * 255):02x}{round(g * 255):02x}{round(b * 255):02x}"


def _resolve_color(val, theme_color="", tint="", shade="", theme=None):
    """Color OOXML (hex explícito o themeColor + tint/shade) -> '#rrggbb' o ''."""
    theme = theme or DEFAULT_THEME
    if theme_color:
        key = THEME_ALIAS.get(theme_color, theme_color)
        base = theme.get(key)
        if base and HEX6.fullmatch(base):
            return _tint_shade(base, tint, shade)
    if val and val.lower() not in ("auto", "none", "transparent") and HEX6.fullmatch(val):
        return "#" + val.lower()
    return ""


class DocxZip(zipfile.ZipFile):
    """Un .docx. El guardado como «Documento Open XML estricto» se lee como el corriente: cambian sus espacios de nombres, y sus
    medidas y porcentajes van con unidad."""

    def read(self, name, pwd=None):
        data = super().read(name, pwd)
        if b"http://purl.oclc.org/ooxml/" not in data:
            return data
        text = re.sub(r"http://purl\.oclc\.org/ooxml/(\w+)/(\w+)", r"http://schemas.openxmlformats.org/\1/2006/\2", data.decode("utf-8", "replace"))
        number = lambda m, times: f'{m[1]}"{round(float(m[2]) * times)}"'
        text = re.sub(r'( w:\w+=)"(-?\d+(?:\.\d+)?)pt"', lambda m: number(m, 20), text)
        text = re.sub(r'( w:w=)"(\d+(?:\.\d+)?)%"', lambda m: number(m, 50), text)
        text = re.sub(r'( (?:val|pos|lim)=)"(-?\d+(?:\.\d+)?)%"', lambda m: number(m, 1000), text)
        text = re.sub(r"<w:(start|end)(?= w:w=)", lambda m: "<w:left" if m[1] == "start" else "<w:right", text)  # márgenes de celda
        return text.encode()


def _read_theme(z):
    """Colores del tema (y sus letras: major, títulos; minor, texto) desde word/theme/theme1.xml."""
    theme = dict(DEFAULT_THEME)
    if "word/theme/theme1.xml" not in z.namelist():
        return theme
    try:
        root = ET.fromstring(z.read("word/theme/theme1.xml"))
    except ET.ParseError:
        return theme
    for kind in ("major", "minor"):
        latin = root.find(f".//{A}{kind}Font/{A}latin")
        if latin is not None and latin.get("typeface"):
            theme[kind] = latin.get("typeface")
    scheme = root.find(f".//{A}clrScheme")
    if scheme is None:
        return theme
    for child in scheme:
        name = child.tag.rsplit("}", 1)[-1]
        srgb = child.find(f"{A}srgbClr")
        sys_clr = child.find(f"{A}sysClr")
        val = (srgb.get("val") if srgb is not None else None) or (sys_clr.get("lastClr") if sys_clr is not None else None)
        if val and HEX6.fullmatch(val):
            theme[name] = val.lower()
    return theme


def _read_rels(z, rels_path):
    """{rId: (target, target_mode)} desde un archivo .rels."""
    rels = {}
    if rels_path not in z.namelist():
        return rels
    try:
        root = ET.fromstring(z.read(rels_path))
    except ET.ParseError:
        return rels
    for rel in root.findall(f"{REL_NS and f'{{{REL_NS}}}'}Relationship"):
        rid = rel.get("Id", "")
        if rid:
            rels[rid] = (rel.get("Target", ""), rel.get("TargetMode", ""))
    return rels


def _media_path(target, base_dir="word"):
    """Normaliza una ruta relativa dentro del ZIP del .docx."""
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(base_dir, target))


def _decode_image(raw):
    """Bytes de imagen de word/media/* -> JPEG (o PNG si tiene transparencia); b'' si no se puede abrir."""
    if not raw:
        return b""
    try:
        with Image.open(io.BytesIO(raw)) as im:
            im.load()
            if im.width < 2 or im.height < 2:
                return b""
            has_alpha = "A" in im.getbands() and im.getchannel("A").getextrema()[0] < 250
            if has_alpha:
                out = io.BytesIO()
                im.convert("RGBA").save(out, format="PNG", optimize=True)
                return out.getvalue()
            if im.format == "JPEG" and im.mode in ("RGB", "L"):
                return raw
            return _jpeg(im)
    except Exception:
        return b""


def _parse_border(el, theme):
    """Elemento de borde OOXML (<w:top .../>) -> dict(style, width_px, color) o None si no existe."""
    if el is None:
        return None
    val = _wattr(el, "val", "").strip()
    if not val:
        return None
    css_style = BORDER_CSS_STYLE.get(val, "solid")
    if css_style == "none":
        return {"style": "none", "width": 0, "color": "", "points": 0, "space": 0}
    sz_raw = _wattr(el, "sz", "4")
    try:
        sz = max(1, int(sz_raw))
    except ValueError:
        sz = 4
    # sz está en octavos de punto: 4 -> 0.5pt (1px visible), 8 -> 1pt, 12 -> 1.5pt, 24 -> 3pt
    width_px = max(1, round(sz / 6))
    color = _resolve_color(_wattr(el, "color"), _wattr(el, "themeColor"),
                           _wattr(el, "themeTint"), _wattr(el, "themeShade"), theme) or "#000000"
    space = _wattr(el, "space")
    return {"style": css_style, "width": width_px, "color": color, "points": sz / 8, "space": int(space) if space.isdecimal() else 0}


def _parse_borders_box(el, theme):
    """{lado: dict} para tblBorders, tcBorders o pBdr."""
    if el is None:
        return {}
    out = {}
    for side in ("top", "bottom", "left", "right", "insideH", "insideV"):
        parsed = _parse_border(el.find(W + side), theme)
        if parsed is not None:
            out[side] = parsed
    # Word RTL/LTR moderno usa start/end como alias de left/right
    if "left" not in out and (parsed := _parse_border(el.find(W + "start"), theme)) is not None:
        out["left"] = parsed
    if "right" not in out and (parsed := _parse_border(el.find(W + "end"), theme)) is not None:
        out["right"] = parsed
    return out


def _parse_shd(el, theme):
    """Color de relleno de <w:shd> -> '#rrggbb' o ''."""
    if el is None:
        return ""
    val = _wattr(el, "val", "")
    if val == "nil":
        return ""
    return _resolve_color(_wattr(el, "fill"), _wattr(el, "themeFill"),
                          _wattr(el, "themeFillTint"), _wattr(el, "themeFillShade"), theme)


def _parse_w14_color(el, theme):
    """Color en efectos w14 (srgbClr o schemeClr) -> '#rrggbb' o ''."""
    if el is None:
        return ""
    srgb = el.find(f"{W14}srgbClr")
    if srgb is not None:
        val = srgb.get(f"{W14}val") or srgb.get("val", "")
        if HEX6.fullmatch(val):
            return "#" + val.lower()
    scheme = el.find(f"{W14}schemeClr")
    if scheme is not None:
        val = scheme.get(f"{W14}val") or scheme.get("val", "")
        return _resolve_color("", val, theme=theme)
    return ""


def _parse_text_glow(rpr, theme):
    """Efectos de iluminación/sombra de Word (w14:glow, w14:shadow, w:shadow) -> declaración CSS text-shadow o ''."""
    if rpr is None:
        return ""
    shadows = []
    glow = rpr.find(f"{W14}glow")
    if glow is not None:
        rad_raw = glow.get(f"{W14}rad") or glow.get("rad", "63500")
        try:
            px = max(2, min(24, round(int(rad_raw) / 9525)))
        except ValueError:
            px = 6
        color = _parse_w14_color(glow, theme) or "#004fff"
        shadows.append(f"0 0 {px}px {color}")
    sh = rpr.find(f"{W14}shadow")
    if sh is not None:
        blur_raw = sh.get(f"{W14}blurRad") or sh.get("blurRad", "38100")
        try:
            px = max(1, min(16, round(int(blur_raw) / 9525)))
        except ValueError:
            px = 3
        color = _parse_w14_color(sh, theme) or "rgba(0,0,0,0.45)"
        shadows.append(f"1px 1px {px}px {color}")
    elif _bool_prop(rpr.find(W + "shadow")):
        shadows.append("1px 1px 2px rgba(0,0,0,0.4)")
    return ", ".join(shadows)


def _parse_rpr(rpr, theme):
    """Propiedades de carácter de un <w:rPr> como dict parcial."""
    if rpr is None:
        return {}
    out = {}
    for prop, key in (("b", "bold"), ("i", "italic"), ("strike", "strike"), ("dstrike", "strike"),
                      ("smallCaps", "small_caps"), ("caps", "caps")):
        val = _bool_prop(rpr.find(W + prop))
        if val is not None:
            out[key] = val
    u = rpr.find(W + "u")
    if u is not None:
        out["underline"] = _wattr(u, "val", "single").lower() not in ("none", "0", "false")
    fonts = rpr.find(W + "rFonts")
    # la letra del tema manda sobre la escrita al lado
    if font := (theme or {}).get(_wattr(fonts, "asciiTheme")[:5]) or _wattr(fonts, "ascii"):
        out["family"] = font
        out["mono"] = font == MONO
    va = rpr.find(W + "vertAlign")
    if va is not None:
        v = _wattr(va, "val", "")
        if v in ("superscript", "subscript", "baseline"):
            out["vert"] = v
    sz = rpr.find(W + "sz")
    if sz is not None:
        try:
            if (size := int(_wattr(sz, "val")) / 2.0) > 0:  # medias unidades de punto
                out["size"] = size
        except ValueError:
            pass
    c = rpr.find(W + "color")
    if c is not None:
        col = _resolve_color(_wattr(c, "val"), _wattr(c, "themeColor"),
                             _wattr(c, "themeTint"), _wattr(c, "themeShade"), theme)
        if col:
            out["color"] = col
    hl = rpr.find(W + "highlight")
    if hl is not None:
        col = HIGHLIGHT_COLORS.get(_wattr(hl, "val", ""), "")
        if col:
            out["bg"] = col
    shd = _parse_shd(rpr.find(W + "shd"), theme)
    if shd and "bg" not in out:
        out["bg"] = shd
    shadow = _parse_text_glow(rpr, theme)
    if shadow:
        out["shadow"] = shadow
    apart = _wattr(rpr.find(W + "spacing"), "val")
    if apart.lstrip("-").isdecimal():
        out["spacing"] = int(apart) / 20  # puntos de más entre letra y letra
    rstyle = rpr.find(W + "rStyle")
    if rstyle is not None:
        out["rstyle"] = _wattr(rstyle, "val")
    return out


def _parse_ppr(ppr, theme):
    """Propiedades de párrafo de un <w:pPr> como dict parcial."""
    if ppr is None:
        return {}
    out = {}
    pstyle = ppr.find(W + "pStyle")
    if pstyle is not None:
        out["pstyle"] = _wattr(pstyle, "val")
    jc = ppr.find(W + "jc")
    if jc is not None:
        v = _wattr(jc, "val", "").lower()
        align_map = {"center": "center", "right": "right", "end": "right",
                     "both": "justify", "distribute": "justify", "left": "left", "start": "left"}
        if v in align_map:
            out["align"] = align_map[v]
    ol = ppr.find(W + "outlineLvl")
    if ol is not None:
        try:
            lvl = int(_wattr(ol, "val"))
            if 0 <= lvl <= 5:
                out["outline"] = lvl
        except ValueError:
            pass
    if _bool_prop(ppr.find(W + "pageBreakBefore")):
        out["page_break_before"] = True
    if _bool_prop(ppr.find(W + "contextualSpacing")):
        out["contextual"] = True
    spacing = ppr.find(W + "spacing")
    ind = ppr.find(W + "ind")
    if _wattr(ind, "firstLine").isdecimal():
        out["indent"] = int(_wattr(ind, "firstLine")) / 20
    for side, alias in (("left", "start"), ("right", "end")):
        value = _wattr(ind, side) or _wattr(ind, alias)
        if value.lstrip("-").isdecimal():
            out[f"ind_{side}"] = int(value) / 20
    tabs = [(_wattr(t, "val"), int(_wattr(t, "pos")) / 20) for t in ppr.iterfind(f"{W}tabs/{W}tab")
            if _wattr(t, "pos").lstrip("-").isdecimal()]
    if tabs:
        out["tabs"] = tabs
    if spacing is not None:
        line = _wattr(spacing, "line")
        if line.isdecimal():
            out["leading"] = int(line) / 240 if _wattr(spacing, "lineRule", "auto") == "auto" else int(line) / 20
            out["fixed"] = _wattr(spacing, "lineRule", "auto") != "auto"
            out["rule"] = _wattr(spacing, "lineRule", "auto").lower()
        for edge in ("before", "after"):
            value = _wattr(spacing, edge, "")
            if value.isdecimal():
                out[f"space_{edge}"] = int(value) / 20
    numpr = ppr.find(W + "numPr")
    if numpr is not None:
        num_id = _wattr(numpr.find(W + "numId"), "val")
        ilvl = _wattr(numpr.find(W + "ilvl"), "val", "0")
        if num_id and num_id != "0":
            out["num"] = (num_id, ilvl)
    borders = _parse_borders_box(ppr.find(W + "pBdr"), theme)
    if borders:
        out["borders"] = borders
    shd = _parse_shd(ppr.find(W + "shd"), theme)
    if shd:
        out["bg"] = shd
    return out


class _StyleBook:
    """Estilos de párrafo, carácter, tabla y numeración resueltos desde word/styles.xml y numbering.xml."""

    def __init__(self, z, theme):
        self.theme = theme
        self.styles = {}
        self.default_rpr = {}
        self.default_ppr = {}
        self.num_styles = {}  # (numId, ilvl) -> list-style-type
        self._load_styles(z)
        self._load_numbering(z)

    def _load_styles(self, z):
        if "word/styles.xml" not in z.namelist():
            return
        try:
            root = ET.fromstring(z.read("word/styles.xml"))
        except ET.ParseError:
            return
        dd = root.find(W + "docDefaults")
        if dd is not None:
            rdef = dd.find(f"{W}rPrDefault/{W}rPr")
            pdef = dd.find(f"{W}pPrDefault/{W}pPr")
            self.default_rpr = _parse_rpr(rdef, self.theme)
            self.default_ppr = _parse_ppr(pdef, self.theme)
        for st in root.findall(W + "style"):
            sid = _wattr(st, "styleId")
            if not sid:
                continue
            name = _wattr(st.find(W + "name"), "val")
            based = _wattr(st.find(W + "basedOn"), "val")
            tbl_pr = st.find(W + "tblPr")
            tc_pr = st.find(W + "tcPr")
            conds = {}
            for cond in st.findall(W + "tblStylePr"):
                ctype = _wattr(cond, "type")
                if ctype:
                    c_tc = cond.find(W + "tcPr")
                    conds[ctype] = {
                        "rpr": _parse_rpr(cond.find(W + "rPr"), self.theme),
                        "bg": _parse_shd(c_tc.find(W + "shd"), self.theme) if c_tc is not None else "",
                        "borders": _parse_borders_box(c_tc.find(W + "tcBorders"), self.theme) if c_tc is not None else {},
                    }
            self.styles[sid] = {
                "type": _wattr(st, "type"),
                "name": name,
                "based": based,
                "ppr": _parse_ppr(st.find(W + "pPr"), self.theme),
                "rpr": _parse_rpr(st.find(W + "rPr"), self.theme),
                "tbl_borders": _parse_borders_box(tbl_pr.find(W + "tblBorders"), self.theme) if tbl_pr is not None else {},
                "tbl_bg": _parse_shd(tbl_pr.find(W + "shd"), self.theme) if tbl_pr is not None else "",
                "tc_bg": _parse_shd(tc_pr.find(W + "shd"), self.theme) if tc_pr is not None else "",
                "tc_borders": _parse_borders_box(tc_pr.find(W + "tcBorders"), self.theme) if tc_pr is not None else {},
                "conds": conds,
            }

    def _load_numbering(self, z):
        if "word/numbering.xml" not in z.namelist():
            return
        try:
            root = ET.fromstring(z.read("word/numbering.xml"))
        except ET.ParseError:
            return
        abstract = {}
        for ab in root.findall(W + "abstractNum"):
            aid = _wattr(ab, "abstractNumId")
            for lvl in ab.findall(W + "lvl"):
                ilvl = _wattr(lvl, "ilvl", "0")
                fmt = _wattr(lvl.find(W + "numFmt"), "val", "bullet")
                abstract[aid, ilvl] = NUM_LIST_STYLE.get(fmt, "disc")
        for num in root.findall(W + "num"):
            nid = _wattr(num, "numId")
            aid = _wattr(num.find(W + "abstractNumId"), "val")
            for (a, ilvl), css in abstract.items():
                if a == aid:
                    self.num_styles[nid, ilvl] = css

    def _chain(self, sid):
        """Cadena de herencia de estilos [raíz, …, sid] sin ciclos."""
        chain, seen = [], set()
        while sid and sid in self.styles and sid not in seen:
            seen.add(sid)
            chain.append(self.styles[sid])
            sid = self.styles[sid]["based"]
        chain.reverse()
        return chain

    def para_props(self, ppr_el):
        """(ppr_resuelto, rpr_heredado_del_párrafo, nivel_título_o_None)."""
        local = _parse_ppr(ppr_el, self.theme)
        ppr = dict(self.default_ppr)
        rpr = dict(self.default_rpr)
        level = None
        sid = local.get("pstyle", "")
        for st in self._chain(sid):
            ppr.update(st["ppr"])
            rpr.update(st["rpr"])
            for label in (st["name"], sid):
                if m := HEADING_ID.match(label or ""):
                    level = int(m[1])
                elif (label or "").lower() == "title":
                    level = 1
                elif (label or "").lower() == "subtitle":
                    level = 2
        ppr.update(local)
        if level is None and "outline" in ppr:
            level = ppr["outline"] + 1
        if ppr_el is not None:
            rpr.update(_parse_rpr(ppr_el.find(W + "rPr"), self.theme))
        return ppr, rpr, level

    def name(self, sid):
        return self.styles.get(sid, {}).get("name", "")

    def ours(self):
        """¿Lo escribió la app? Entonces todos sus títulos llevan estilo y lo demás es texto, aunque lo parezca."""
        return "Marco Juego" in {st["name"] for st in self.styles.values()}

    def run_props(self, rpr_el, base_rpr):
        out = dict(base_rpr)
        local = _parse_rpr(rpr_el, self.theme)
        for st in self._chain(local.get("rstyle", "")):
            if st["name"].lower() != "hyperlink":  # el azul subrayado lo pone ya <a>: escrito, taparía el del libro
                out.update(st["rpr"])
        out.update(local)
        return out

    def table_props(self, sid):
        borders, bg, conds = {}, "", {}
        for st in self._chain(sid):
            borders.update(st["tbl_borders"])
            borders.update(st["tc_borders"])
            if st["tbl_bg"]:
                bg = st["tbl_bg"]
            if st["tc_bg"]:
                bg = st["tc_bg"]
            for k, v in st["conds"].items():
                merged = dict(conds.get(k, {}))
                merged["rpr"] = {**merged.get("rpr", {}), **v["rpr"]}
                if v["bg"]:
                    merged["bg"] = v["bg"]
                merged["borders"] = {**merged.get("borders", {}), **v["borders"]}
                conds[k] = merged
        return borders, bg, conds

    def list_style(self, ppr):
        num = ppr.get("num")
        if not num:
            return ""
        return self.num_styles.get(num, "disc")


def _wrap_run(text_html, props, body_color="#000000"):
    """Envuelve un fragmento ya escapado con sus etiquetas HTML/CSS de formato."""
    if not text_html:
        return ""
    out = f"<code>{text_html}</code>" if props.get("mono") else text_html
    if props.get("small_caps"):
        out = f'<small class="sc">{out}</small>'
    if props.get("bold"):
        out = f"<b>{out}</b>"
    if props.get("italic"):
        out = f"<i>{out}</i>"
    if props.get("underline"):
        out = f"<u>{out}</u>"
    if props.get("strike"):
        out = f"<s>{out}</s>"
    if props.get("vert") == "superscript":
        out = f"<sup>{out}</sup>"
    elif props.get("vert") == "subscript":
        out = f"<sub>{out}</sub>"
    styles = []
    color = props.get("color", "")
    if color and color != body_color:
        styles.append(f"color: {color}")
    if props.get("bg"):
        styles.append(f"background-color: {props['bg']}")
    if props.get("shadow"):
        styles.append(f"text-shadow: {props['shadow']}")
    if styles:
        out = f'<span style="{"; ".join(styles)}">{out}</span>'
    return out


def _one_line(frag, ours):
    """Un título con su número y su nombre en dos renglones, en uno: «Capítulo 2: Nombre». ours: lo escribió la app, y la
    letra propia del nombre es la de la plantilla."""
    number, cut, name = (re.sub(r"<(?!br/)[^>]+>", "", frag) if ours else frag).partition("<br/>")
    label = html.unescape(re.sub(r"<[^>]+>", "", number)).strip().rstrip(":")
    if not cut or "<br/>" in name or not name.strip() or not CHAPTER_LABEL.fullmatch(label):
        return frag
    return f"{number.strip().rstrip(':')}: {name.strip()}"


def _drawing_name(elem):
    """Nombre que lleva una imagen en Word (wp:docPr): la app marca así las suyas que no son ilustraciones."""
    return next((el.get("name", "") for el in elem.iter() if el.tag.endswith("}docPr")), "")


def _live_drawings(element):
    """Gráficos y SmartArt de un párrafo o una tabla. Word los dibuja con sus datos al abrir el documento: no traen imagen.
    Leer sus datos daría números y rótulos sueltos entre los párrafos, así que se avisa de que faltan."""
    return sum(bool(re.search(r"/(?:chart|chartex|diagram)$", data.get("uri", ""))) for data in element.iter(A + "graphicData"))


def _image_rids(elem):
    """rId de imágenes incrustadas en un <w:r> (DrawingML a:blip o VML v:imagedata)."""
    rids = []
    for blip in elem.findall(f".//{A}blip"):
        rid = blip.get(R + "embed") or blip.get(R + "link")
        if rid:
            rids.append(rid)
    for vimg in elem.findall(f".//{V}imagedata"):
        rid = vimg.get(R + "id")
        if rid:
            rids.append(rid)
    return rids


def _free_boxes(body):
    """Saca el texto de los cuadros de texto y las formas detrás del párrafo que los ancla: flotan en la página, y en un
    libro que se adapta a la pantalla solo se leen si van en el hilo del texto."""
    for parent in list(body.iter()):
        for p in [child for child in parent if child.tag == W + "p"]:
            # Word guarda cada forma dos veces, en su dibujo de ahora y en el antiguo: solo se lee la primera
            twice = {id(box) for old in p.iter(MC + "Fallback") for box in old.iter(W + "txbxContent")}
            found = []
            for box in [b for b in p.iter(W + "txbxContent") if id(b) not in twice]:
                found += list(box)
                for child in list(box):
                    box.remove(child)
            at = list(parent).index(p) + 1 if found else 0
            parent[at:at] = found
