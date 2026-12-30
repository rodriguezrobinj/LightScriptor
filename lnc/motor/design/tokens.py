"""Modelo de temas de diseño (dataclasses inmutables), validación estricta, galería y conversión con opciones."""

import copy
from .reference import clean_reference
from dataclasses import asdict, dataclass
import math
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from lnc.motor.convert.fonts import (
    FONTS, HEADING_FONTS, HEADING_FONT_CHOICES, _BUNDLED_FAMILIES, _GENERIC_FAMILIES, _sfnt_family_name,
    find_system_font,
)
from lnc.motor.convert.named_styles import STYLE_FLAGS, STYLE_ID, STYLE_LENGTHS, _clean_font_family, clean_named_styles

from .stylesheets import (
    BOX_STYLES, ORIGINAL, STYLES, TITLE_STYLES, TOC_ALIGN_CHOICES, TOC_READING_FORMATS, TOC_STYLES,
    TOC_SUB_LAYOUT_CHOICES, TOC_SUB_STYLE_CHOICES, separator_choice, separator_color_value,
)
from .template import (
    ALIGN, BAND, BOXES, LINE_HEIGHT, NOTES, NUMBER, OPENING, ORNAMENT, PARAGRAPH_GAP, SIZE,
    TEMPLATE_DEFAULTS, clean_template,
)


class ThemeError(ValueError):
    """Error al validar, leer o empaquetar un tema de diseño (.lnstyle)."""


@dataclass(frozen=True)
class Meta:
    """Metadatos descriptivos de un tema de diseño."""
    name: str = ""
    description: str = ""
    version: int = 1
    author: str = ""


@dataclass(frozen=True)
class Typography:
    """Fuentes y espaciado tipográfico del cuerpo y los títulos."""
    body_font: str = "Del lector"
    heading_font: str = "La del texto"
    indent_all: bool = False
    hyphenate: bool = False
    line_height: str = TEMPLATE_DEFAULTS["line_height"]
    paragraph_gap: str = TEMPLATE_DEFAULTS["paragraph_gap"]
    body_font_file: str = ""
    heading_font_file: str = ""


@dataclass(frozen=True)
class ChapterHeading:
    """Aspecto del título de capítulo (estilo base y ajustes de plantilla)."""
    title_style: str = "Según el estilo"
    align: str = TEMPLATE_DEFAULTS["align"]
    size: str = TEMPLATE_DEFAULTS["size"]
    number_style: str = TEMPLATE_DEFAULTS["number"]
    ornament: str = TEMPLATE_DEFAULTS["ornament"]
    band: str = TEMPLATE_DEFAULTS["band"]
    opening: str = TEMPLATE_DEFAULTS["opening"]
    accent_color: str = ""


@dataclass(frozen=True)
class Blocks:
    """Recuadros, notas y separadores de escena."""
    box_style: str = "Sencillo"
    box_preset: str = TEMPLATE_DEFAULTS["box"]
    note_preset: str = TEMPLATE_DEFAULTS["note"]
    separator: str = "Según el estilo"
    separator_color: str = ""
    separator_icon: str = ""


@dataclass(frozen=True)
class Toc:
    """Aspecto de la página «Contenido»."""
    style: str = "Clásico"
    heading_align: str = "Según el diseño"
    sub_layout: str = "Según el diseño"
    sub_style: str = "Según el diseño"
    reading_format: str = "Junto al título"


@dataclass(frozen=True)
class DesignTheme:
    """Tema completo de diseño del libro, independiente de la interfaz y del lector."""
    meta: Meta = Meta()
    base_style: str = "Clásico"
    typography: Typography = Typography()
    chapter_heading: ChapterHeading = ChapterHeading()
    blocks: Blocks = Blocks()
    toc: Toc = Toc()
    named_styles: tuple = ()
    reference: dict | None = None


# Estilos de párrafo predefinidos con contraste >= 4,5 sobre blanco y >= 3 sobre negro.
NAMED_STYLE_PRESETS = {
    "Sistema": {"id": "est-sistema", "name": "Sistema", "props": {
        "font_family": "monospace", "font_size": 0.92, "indent": 0,
        "space_before": 0.4, "space_after": 0.4, "color": "#2b6cb0"}},
    "Carta": {"id": "est-carta", "name": "Carta", "props": {
        "font_family": "serif", "italic": True, "indent": 1.2,
        "space_before": 0.5, "space_after": 0.5, "color": "#8b5a2b"}},
    "Chat": {"id": "est-chat", "name": "Chat", "props": {
        "font_family": "sans-serif", "font_size": 0.95, "indent": 0,
        "space_before": 0.25, "space_after": 0.25, "color": "#1e7a6d"}},
    "Recuerdo": {"id": "est-recuerdo", "name": "Recuerdo", "props": {
        "italic": True, "space_before": 0.35, "space_after": 0.35, "color": "#6b5b7b"}},
}

# Las letras se guardan junto a la plantilla, fuera del CSS de estas opciones.
GALLERY = {
    "Clásica": {
        "description": "Versalitas, adorno floral y capitular.",
        "template": {"align": "Centrado", "number": "Versalitas", "ornament": "❧", "band": "Sin adorno",
                     "size": "Grande", "opening": "Capitular", "box": "Línea simple", "note": "Discretas",
                     "color": "#743928"},
        "font": "Literata", "heading_font": "La del texto",
        "named_styles": ("Carta", "Recuerdo"),
    },
    "Moderna": {
        "description": "Número grande y barra lateral en azul.",
        "template": {"align": "Izquierda", "number": "Grande", "band": "Barra lateral", "size": "Normal",
                     "box": "Ventana clara", "note": "Barra gris", "color": "#234b77"},
        "font": "Bitter", "heading_font": "La del texto",
        "named_styles": ("Chat", "Recuerdo"),
    },
    "Pantalla de juego": {
        "description": "Cinta violeta y recuadros de estado con brillo.",
        "template": {"align": "Centrado", "number": "Pequeño", "ornament": "◆ ◆ ◆", "band": "Cinta",
                     "size": "Grande", "box": "Pantalla de juego", "note": "Recuadro fino", "color": "#4a3688"},
        "font": "Bitter", "heading_font": "La del texto",
        "named_styles": ("Sistema", "Chat"),
    },
    "Pergamino": {
        "description": "Doble línea, letra caligráfica y recuadros de fantasía.",
        "template": {"align": "Centrado", "number": "Pequeño", "ornament": "❖", "band": "Doble línea",
                     "size": "Normal", "opening": "Capitular y versalitas", "box": "Pergamino", "note": "Discretas",
                     "color": "#705322"},
        "font": "Literata", "heading_font": "Eagle Lake",
        "named_styles": ("Carta", "Recuerdo"),
    },
    "Minimalista": {
        "description": "Título limpio y notas discretas.",
        "template": {"align": "Izquierda", "number": "Oculto", "band": "Sin adorno", "size": "Normal",
                     "box": "Línea simple", "note": "Discretas", "color": "#595959"},
        "font": "Del lector", "heading_font": "La del texto",
        "named_styles": ("Carta", "Recuerdo"),
    },
    "Romántica": {
        "description": "Cinta rosa, capitular y estrellas.",
        "template": {"align": "Centrado", "number": "Versalitas", "ornament": "✦", "band": "Cinta",
                     "size": "Grande", "opening": "Capitular", "box": "Línea simple", "note": "Discretas",
                     "color": "#973858"},
        "font": "Liberation Serif", "heading_font": "La del texto",
        "named_styles": ("Carta", "Recuerdo"),
    },
    "Misterio": {
        "description": "Título a la derecha, con filete y tres puntos.",
        "template": {"align": "Derecha", "number": "Pequeño", "ornament": "· · ·", "band": "Línea abajo",
                     "size": "Grande", "opening": "Primera línea en versalitas", "box": "Línea simple",
                     "note": "Barra gris", "color": "#3d4540"},
        "font": "Liberation Serif", "heading_font": "La del texto",
        "named_styles": ("Carta", "Recuerdo"),
    },
    "Ciencia ficción": {
        "description": "Marco turquesa y recuadros de interfaz.",
        "template": {"align": "Izquierda", "number": "Versalitas", "ornament": "Línea", "band": "Recuadro",
                     "size": "Grande", "box": "Ventana clara", "note": "Recuadro fino", "color": "#12666c"},
        "font": "Bitter", "heading_font": "La del texto",
        "named_styles": ("Sistema", "Chat"),
    },
}

_HEX6_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_BAD_TEXT_RE = re.compile(r"[\x00-\x1f\x7f<>{}\ud800-\udfff]")
_SVG_NS = "{http://www.w3.org/2000/svg}"
_VIEWBOX_RE = re.compile(
    r"^\s*([+-]?\d+(?:\.\d+)?)(?:[\s,]+)([+-]?\d+(?:\.\d+)?)(?:[\s,]+)(\d+(?:\.\d+)?)(?:[\s,]+)(\d+(?:\.\d+)?)\s*$"
)
_PATH_D_RE = re.compile(r"^[MmLlHhVvCcSsQqTtAaZz0-9 .,eE+-]+$")
_PATH_ATTRS = frozenset({"fill", "fill-opacity", "fill-rule", "d"})
_MAX_ICON_BYTES = 512 * 1024
_MAX_STYLES = 200
_STYLE_PROP_KEYS = frozenset(STYLE_LENGTHS) | frozenset(STYLE_FLAGS) | frozenset({"font_family", "align", "color"})
_HEADING_OWN = "Archivo propio"


def safe_icon(svg):
    """Valida que svg sea un icono SVG seguro (solo <svg> con viewBox numérico y <path> limpios). Lanza ThemeError."""
    if not isinstance(svg, str) or not svg.startswith("<svg") or re.search(r"[\ud800-\udfff]", svg):
        raise ThemeError("El icono SVG del separador no es válido.")
    if len(svg.encode("utf-8")) > _MAX_ICON_BYTES:
        raise ThemeError("El icono SVG del separador supera el tamaño máximo de 512 KB.")
    if "<!" in svg or "<?" in svg:  # DOCTYPE, ENTITY, comentarios e instrucciones: un icono de la app no los lleva
        raise ThemeError("El icono SVG solo puede llevar trazados, sin declaraciones ni comentarios.")
    try:
        root = ET.fromstring(svg)
    except ET.ParseError as exc:
        raise ThemeError(f"El icono SVG no tiene XML válido: {exc}.") from exc
    if root.tag != f"{_SVG_NS}svg":
        raise ThemeError("El icono SVG debe usar un elemento raíz <svg> con el espacio de nombres estándar.")
    if set(root.attrib) != {"viewBox"}:
        raise ThemeError("El elemento <svg> del icono solo puede llevar los atributos xmlns y viewBox.")
    vb = _VIEWBOX_RE.match(root.attrib.get("viewBox", ""))
    if not vb:
        raise ThemeError("El atributo viewBox del icono SVG debe contener cuatro números válidos.")
    try:
        nums = [float(vb.group(i)) for i in range(1, 5)]
    except ValueError as exc:
        raise ThemeError("El atributo viewBox del icono SVG no es numérico.") from exc
    if not all(math.isfinite(n) for n in nums) or nums[2] <= 0 or nums[3] <= 0:
        raise ThemeError("El viewBox del icono SVG debe tener ancho y alto positivos.")
    if (root.text and root.text.strip()) or (root.tail and root.tail.strip()):
        raise ThemeError("El icono SVG no puede contener texto suelto.")
    if len(root) == 0:
        raise ThemeError("El icono SVG debe contener al menos un trazado <path>.")
    for child in root:
        if child.tag != f"{_SVG_NS}path":
            raise ThemeError("El icono SVG solo puede contener elementos <path>.")
        if len(child) > 0 or (child.text and child.text.strip()) or (child.tail and child.tail.strip()):
            raise ThemeError("Los elementos <path> del icono SVG no pueden tener hijos ni texto.")
        extra = set(child.attrib) - _PATH_ATTRS
        if extra:
            raise ThemeError(f"Atributo no permitido en <path> del icono SVG: {', '.join(sorted(extra))}.")
        d = child.attrib.get("d", "")
        if not d or not _PATH_D_RE.fullmatch(d):
            raise ThemeError("El atributo d de un <path> del icono SVG contiene caracteres no permitidos.")
        if "fill" in child.attrib:
            fill = child.attrib["fill"]
            if fill != "currentColor" and not _HEX6_RE.fullmatch(fill):
                raise ThemeError("El atributo fill del icono SVG debe ser currentColor o un color #rrggbb.")
        if "fill-opacity" in child.attrib:
            try:
                op = float(child.attrib["fill-opacity"])
            except ValueError as exc:
                raise ThemeError("El atributo fill-opacity del icono SVG no es numérico.") from exc
            if not math.isfinite(op) or not (0.0 <= op <= 1.0):
                raise ThemeError("El atributo fill-opacity del icono SVG debe estar entre 0 y 1.")
        if "fill-rule" in child.attrib and child.attrib["fill-rule"] not in ("evenodd", "nonzero"):
            raise ThemeError("El atributo fill-rule del icono SVG debe ser evenodd o nonzero.")
    return svg


def _is_local(path):
    """Archivo que existe en este equipo. Una ruta de red ni se mira: Windows se conectaría con solo consultarla."""
    return isinstance(path, str) and bool(path) and not re.match(r"[\\/]{2}", path) and Path(path).is_file()


def _font_family_from_file(path):
    """Familia legible de un archivo de fuente en disco (name table SFNT o el stem del archivo)."""
    try:
        name = _sfnt_family_name(path.read_bytes())
    except OSError:
        name = ""
    return name or path.stem


def _resolve_system_font_file(family):
    """Primera cara normal no .ttc instalada para family, o None si no existe."""
    for weight, slant, path, _ in find_system_font(family):
        if weight in (None, "400") and slant in (None, "normal") and path.suffix.lower() != ".ttc" and path.is_file():
            return path
    return None


def theme_from_options(state, named_styles=(), name="", description="", author=""):
    """Construye un DesignTheme tolerante desde los campos de revisión (.lnepub.json + template)."""
    raw = state if isinstance(state, dict) else {}
    tpl = clean_template(raw.get("template"))
    style = raw.get("style")
    base_style = style if (style in STYLES or style == ORIGINAL) else "Clásico"

    raw_font = raw.get("font", "Del lector")
    raw_font_file = raw.get("font_file", "")
    body_font, body_font_file = "Del lector", ""
    if isinstance(raw_font, str) and (raw_font == "Del lector" or raw_font in FONTS):
        body_font = raw_font
    elif _is_local(raw_font_file):
        p = Path(raw_font_file)
        if not raw_font or raw_font == p.name:
            body_font = _font_family_from_file(p)
            body_font_file = str(p)

    raw_hf = raw.get("heading_font", "La del texto")
    raw_hf_file = raw.get("heading_font_file", "")
    heading_font, heading_font_file = "La del texto", ""
    if isinstance(raw_hf, str) and raw_hf in HEADING_FONT_CHOICES:
        heading_font = raw_hf
    elif raw_hf == _HEADING_OWN and _is_local(raw_hf_file):
        p = Path(raw_hf_file)
        heading_font = _font_family_from_file(p)
        heading_font_file = str(p)

    raw_sep = separator_choice(str(raw.get("separator", "Según el estilo") or "Según el estilo"))
    if not raw_sep or len(raw_sep) > 60 or _BAD_TEXT_RE.search(raw_sep):
        raw_sep = "Según el estilo"

    raw_icon = raw.get("separator_icon", "")
    sep_icon = ""
    if isinstance(raw_icon, str) and raw_icon.strip():
        try:
            sep_icon = safe_icon(raw_icon)
        except ThemeError:
            sep_icon = ""

    raw_styles = named_styles if named_styles else raw.get("named_styles", ())
    cleaned_styles = tuple(clean_named_styles(list(raw_styles) if isinstance(raw_styles, (list, tuple)) else []))

    return DesignTheme(
        meta=Meta(name=str(name or ""), description=str(description or ""), version=1, author=str(author or "")),
        base_style=base_style,
        typography=Typography(
            body_font=body_font,
            heading_font=heading_font,
            indent_all=bool(raw.get("indent_all", False)),
            hyphenate=bool(raw.get("hyphenate", False)),
            line_height=tpl.get("line_height", TEMPLATE_DEFAULTS["line_height"]),
            paragraph_gap=tpl.get("paragraph_gap", TEMPLATE_DEFAULTS["paragraph_gap"]),
            body_font_file=body_font_file,
            heading_font_file=heading_font_file,
        ),
        chapter_heading=ChapterHeading(
            title_style=raw.get("title_style") if raw.get("title_style") in TITLE_STYLES else "Según el estilo",
            align=tpl.get("align", TEMPLATE_DEFAULTS["align"]),
            size=tpl.get("size", TEMPLATE_DEFAULTS["size"]),
            number_style=tpl.get("number", TEMPLATE_DEFAULTS["number"]),
            ornament=tpl.get("ornament", TEMPLATE_DEFAULTS["ornament"]),
            band=tpl.get("band", TEMPLATE_DEFAULTS["band"]),
            opening=tpl.get("opening", TEMPLATE_DEFAULTS["opening"]),
            accent_color=tpl.get("color", ""),
        ),
        blocks=Blocks(
            box_style=raw.get("box_style") if raw.get("box_style") in BOX_STYLES else "Sencillo",
            box_preset=tpl.get("box", TEMPLATE_DEFAULTS["box"]),
            note_preset=tpl.get("note", TEMPLATE_DEFAULTS["note"]),
            separator=raw_sep,
            separator_color=separator_color_value(raw.get("separator_color", "")),
            separator_icon=sep_icon,
        ),
        toc=Toc(
            style=raw.get("toc_style") if raw.get("toc_style") in TOC_STYLES else "Clásico",
            heading_align=(raw.get("toc_heading_align")
                           if raw.get("toc_heading_align") in TOC_ALIGN_CHOICES else "Según el diseño"),
            sub_layout=(raw.get("toc_sub_layout")
                        if raw.get("toc_sub_layout") in TOC_SUB_LAYOUT_CHOICES else "Según el diseño"),
            sub_style=(raw.get("toc_sub_style")
                       if raw.get("toc_sub_style") in TOC_SUB_STYLE_CHOICES else "Según el diseño"),
            reading_format=(raw.get("toc_reading_format")
                            if raw.get("toc_reading_format") in TOC_READING_FORMATS else "Junto al título"),
        ),
        named_styles=cleaned_styles,
        reference=tpl.get("reference"),
    )


def theme_to_options(theme):
    """Convierte un DesignTheme al diccionario de opciones de la revisión/ventana (ida y vuelta exacta)."""
    ty, ch, bl, tc = theme.typography, theme.chapter_heading, theme.blocks, theme.toc

    if ty.body_font == "Del lector" or ty.body_font in FONTS:
        font, font_file = ty.body_font, ""
    elif ty.body_font_file and Path(ty.body_font_file).is_file():
        p = Path(ty.body_font_file)
        font, font_file = p.name, str(p)
    else:
        found = _resolve_system_font_file(ty.body_font)
        font, font_file = (found.name, str(found)) if found else ("Del lector", "")

    if ty.heading_font == "La del texto" or ty.heading_font in HEADING_FONTS:
        heading_font, heading_font_file = ty.heading_font, ""
    elif ty.heading_font_file and Path(ty.heading_font_file).is_file():
        heading_font, heading_font_file = _HEADING_OWN, str(Path(ty.heading_font_file))
    else:
        found = _resolve_system_font_file(ty.heading_font)
        heading_font, heading_font_file = (_HEADING_OWN, str(found)) if found else ("La del texto", "")

    tpl = clean_template({
        "reference": theme.reference,
        "align": ch.align,
        "number": ch.number_style,
        "ornament": ch.ornament,
        "band": ch.band,
        "size": ch.size,
        "opening": ch.opening,
        "box": bl.box_preset,
        "note": bl.note_preset,
        "line_height": ty.line_height,
        "paragraph_gap": ty.paragraph_gap,
        "color": ch.accent_color,
    })

    return {
        "style": theme.base_style,
        "title_style": ch.title_style,
        "font": font,
        "font_file": font_file,
        "heading_font": heading_font,
        "heading_font_file": heading_font_file,
        "indent_all": ty.indent_all,
        "hyphenate": ty.hyphenate,
        "box_style": bl.box_style,
        "separator": bl.separator,
        "separator_color": bl.separator_color,
        "separator_icon": bl.separator_icon,
        "toc_style": tc.style,
        "toc_heading_align": tc.heading_align,
        "toc_sub_layout": tc.sub_layout,
        "toc_sub_style": tc.sub_style,
        "toc_reading_format": tc.reading_format,
        "template": tpl,
        "named_styles": [copy.deepcopy(s) for s in theme.named_styles],
    }


def theme_to_dict(theme):
    """Serializa el tema a un diccionario JSON portable sin rutas locales (*_file)."""
    data = asdict(theme)
    if not theme.reference:
        data.pop("reference", None)
    data["typography"].pop("body_font_file", None)
    data["typography"].pop("heading_font_file", None)
    data["named_styles"] = [copy.deepcopy(s) for s in theme.named_styles]
    return data


def _check_keys(obj, allowed, section):
    if not isinstance(obj, dict):
        raise ThemeError(f"La sección «{section}» debe ser un objeto JSON.")
    unknown = sorted(set(obj) - allowed)
    if unknown:
        raise ThemeError(f"Clave desconocida en «{section}»: {', '.join(unknown)}.")


def _check_str(val, field_name, max_len=200, forbid_markup=True):
    if not isinstance(val, str):
        raise ThemeError(f"El campo «{field_name}» debe ser texto.")
    if len(val) > max_len:
        raise ThemeError(f"El campo «{field_name}» supera los {max_len} caracteres.")
    if forbid_markup and _BAD_TEXT_RE.search(val):
        raise ThemeError(f"El campo «{field_name}» contiene caracteres no permitidos.")
    return val


def _check_bool(val, field_name):
    if not isinstance(val, bool):
        raise ThemeError(f"El campo «{field_name}» debe ser verdadero o falso.")
    return val


def _check_choice(val, choices, field_name):
    if not isinstance(val, str) or val not in choices:
        raise ThemeError(f"Valor no admitido en «{field_name}»: {val!r}.")
    return val


def _check_color(val, field_name):
    if not isinstance(val, str):
        raise ThemeError(f"El color «{field_name}» debe ser texto.")
    if not val:
        return ""
    if not _HEX6_RE.fullmatch(val):
        raise ThemeError(f"Color no válido en «{field_name}»: debe usar el formato #rrggbb.")
    return val.lower()


def _check_font(val, specials, bundled, field_name):
    _check_str(val, field_name, max_len=200, forbid_markup=True)
    if val in specials or val in bundled:
        return val
    cleaned = _clean_font_family(val)
    if not cleaned or cleaned != val:
        raise ThemeError(f"Nombre de fuente no válido en «{field_name}»: {val!r}.")
    return cleaned


def _check_named_styles(raw_styles):
    if not isinstance(raw_styles, (list, tuple)):
        raise ThemeError("«named_styles» debe ser una lista de estilos.")
    if len(raw_styles) > _MAX_STYLES:
        raise ThemeError(f"Un tema no puede incluir más de {_MAX_STYLES} estilos con nombre.")
    items = list(raw_styles)
    for item in items:
        _check_keys(item, {"id", "name", "props"}, "named_styles")
        if "id" not in item or "name" not in item:
            raise ThemeError("Cada estilo con nombre debe incluir «id» y «name».")
        if not isinstance(item["id"], str) or not STYLE_ID.fullmatch(item["id"]):
            raise ThemeError(f"Identificador de estilo no válido: {item['id']!r}.")
        name = _check_str(item["name"], "named_styles.name", max_len=200, forbid_markup=True)
        if not name.strip():
            raise ThemeError("El nombre de un estilo con nombre no puede estar vacío.")
        props = item.get("props", {})
        _check_keys(props, _STYLE_PROP_KEYS, f"named_styles[{item['id']}].props")
    cleaned = clean_named_styles(items)
    if len(cleaned) != len(items):
        raise ThemeError("Hay estilos con nombre duplicados o con datos no válidos.")
    for orig, clean in zip(items, cleaned):
        orig_props = orig.get("props", {})
        if set(orig_props) != set(clean["props"]):
            dropped = sorted(set(orig_props) - set(clean["props"]))
            raise ThemeError(f"Propiedades no válidas en el estilo «{orig['id']}»: {', '.join(dropped)}.")
    return tuple(cleaned)


def theme_from_dict(raw):
    """Valida estrictamente un diccionario JSON y devuelve un DesignTheme. Lanza ThemeError ante cualquier fallo."""
    _check_keys(raw, {"meta", "base_style", "typography", "chapter_heading", "blocks", "toc", "named_styles", "reference"}, "tema")
    reference = clean_reference(raw.get("reference"))
    if "reference" in raw and reference != raw["reference"]:
        raise ThemeError("Estilos de referencia no válidos.")

    meta_raw = raw.get("meta", {})
    _check_keys(meta_raw, {"name", "description", "version", "author"}, "meta")
    version = meta_raw.get("version", 1)
    if type(version) is not int:
        raise ThemeError("La versión del tema debe ser un número entero.")
    if version > 1:
        raise ThemeError("Este tema fue hecho con una versión más nueva de LightScriptor.")
    if version != 1:
        raise ThemeError(f"Versión de tema no compatible: {version}.")
    meta = Meta(
        name=_check_str(meta_raw.get("name", ""), "meta.name"),
        description=_check_str(meta_raw.get("description", ""), "meta.description"),
        version=1,
        author=_check_str(meta_raw.get("author", ""), "meta.author"),
    )

    base_style = raw.get("base_style", "Clásico")
    if not isinstance(base_style, str) or (base_style not in STYLES and base_style != ORIGINAL):
        raise ThemeError(f"Estilo base no admitido: {base_style!r}.")

    ty_raw = raw.get("typography", {})
    _check_keys(ty_raw, {"body_font", "heading_font", "indent_all", "hyphenate", "line_height", "paragraph_gap"},
                "typography")
    typography = Typography(
        body_font=_check_font(ty_raw.get("body_font", "Del lector"), ("Del lector",), FONTS, "typography.body_font"),
        heading_font=_check_font(ty_raw.get("heading_font", "La del texto"), ("La del texto",),
                                 HEADING_FONTS, "typography.heading_font"),
        indent_all=_check_bool(ty_raw.get("indent_all", False), "typography.indent_all"),
        hyphenate=_check_bool(ty_raw.get("hyphenate", False), "typography.hyphenate"),
        line_height=_check_choice(ty_raw.get("line_height", TEMPLATE_DEFAULTS["line_height"]),
                                  LINE_HEIGHT, "typography.line_height"),
        paragraph_gap=_check_choice(ty_raw.get("paragraph_gap", TEMPLATE_DEFAULTS["paragraph_gap"]),
                                    PARAGRAPH_GAP, "typography.paragraph_gap"),
    )

    ch_raw = raw.get("chapter_heading", {})
    _check_keys(ch_raw, {"title_style", "align", "size", "number_style", "ornament", "band", "opening",
                         "accent_color"}, "chapter_heading")
    chapter_heading = ChapterHeading(
        title_style=_check_choice(ch_raw.get("title_style", "Según el estilo"),
                                  TITLE_STYLES, "chapter_heading.title_style"),
        align=_check_choice(ch_raw.get("align", TEMPLATE_DEFAULTS["align"]), ALIGN, "chapter_heading.align"),
        size=_check_choice(ch_raw.get("size", TEMPLATE_DEFAULTS["size"]), SIZE, "chapter_heading.size"),
        number_style=_check_choice(ch_raw.get("number_style", TEMPLATE_DEFAULTS["number"]),
                                   NUMBER, "chapter_heading.number_style"),
        ornament=_check_choice(ch_raw.get("ornament", TEMPLATE_DEFAULTS["ornament"]),
                               ORNAMENT, "chapter_heading.ornament"),
        band=_check_choice(ch_raw.get("band", TEMPLATE_DEFAULTS["band"]), BAND, "chapter_heading.band"),
        opening=_check_choice(ch_raw.get("opening", TEMPLATE_DEFAULTS["opening"]),
                              OPENING, "chapter_heading.opening"),
        accent_color=_check_color(ch_raw.get("accent_color", ""), "chapter_heading.accent_color"),
    )

    bl_raw = raw.get("blocks", {})
    _check_keys(bl_raw, {"box_style", "box_preset", "note_preset", "separator", "separator_color",
                         "separator_icon"}, "blocks")
    sep = _check_str(bl_raw.get("separator", "Según el estilo"), "blocks.separator", max_len=60, forbid_markup=True)
    if not sep.strip():
        raise ThemeError("El separador de escena no puede estar vacío.")
    raw_icon = bl_raw.get("separator_icon", "")
    if not isinstance(raw_icon, str):
        raise ThemeError("El icono del separador debe ser texto SVG.")
    sep_icon = safe_icon(raw_icon) if raw_icon else ""
    blocks = Blocks(
        box_style=_check_choice(bl_raw.get("box_style", "Sencillo"), BOX_STYLES, "blocks.box_style"),
        box_preset=_check_choice(bl_raw.get("box_preset", TEMPLATE_DEFAULTS["box"]), BOXES, "blocks.box_preset"),
        note_preset=_check_choice(bl_raw.get("note_preset", TEMPLATE_DEFAULTS["note"]), NOTES, "blocks.note_preset"),
        separator=sep,
        separator_color=_check_color(bl_raw.get("separator_color", ""), "blocks.separator_color"),
        separator_icon=sep_icon,
    )

    tc_raw = raw.get("toc", {})
    _check_keys(tc_raw, {"style", "heading_align", "sub_layout", "sub_style", "reading_format"}, "toc")
    toc = Toc(
        style=_check_choice(tc_raw.get("style", "Clásico"), TOC_STYLES, "toc.style"),
        heading_align=_check_choice(tc_raw.get("heading_align", "Según el diseño"),
                                    TOC_ALIGN_CHOICES, "toc.heading_align"),
        sub_layout=_check_choice(tc_raw.get("sub_layout", "Según el diseño"),
                                 TOC_SUB_LAYOUT_CHOICES, "toc.sub_layout"),
        sub_style=_check_choice(tc_raw.get("sub_style", "Según el diseño"),
                                TOC_SUB_STYLE_CHOICES, "toc.sub_style"),
        reading_format=_check_choice(tc_raw.get("reading_format", "Junto al título"),
                                     TOC_READING_FORMATS, "toc.reading_format"),
    )

    styles = _check_named_styles(raw.get("named_styles", ()))
    return DesignTheme(meta=meta, base_style=base_style, typography=typography,
                       chapter_heading=chapter_heading, blocks=blocks, toc=toc, named_styles=styles, reference=reference or None)


def missing_fonts(theme):
    """Familias usadas por el tema (cuerpo, títulos y estilos con nombre) que no están empaquetadas ni instaladas."""
    missing, seen = [], set()

    def check(family, local_file=""):
        if not family:
            return
        low = family.casefold()
        if low in seen or low in _GENERIC_FAMILIES or low in _BUNDLED_FAMILIES:
            return
        if family in ("Del lector", "La del texto"):
            return
        seen.add(low)
        if local_file and Path(local_file).is_file():
            return
        if not find_system_font(family):
            missing.append(family)

    check(theme.typography.body_font, theme.typography.body_font_file)
    check(theme.typography.heading_font, theme.typography.heading_font_file)
    for style in theme.named_styles:
        check(style.get("props", {}).get("font_family", ""))
    for row in (theme.reference or {}).values():
        if isinstance(row, dict):
            for look in (row, *(row.get("runs") or ())):
                if isinstance(look, dict):
                    check(look.get("family", ""))
    return missing


def gallery_theme(name, with_styles=False):
    """Construye un DesignTheme a partir de un preset de GALLERY (opcionalmente con sus estilos con nombre)."""
    if name not in GALLERY:
        raise KeyError(f"Tema de galería desconocido: {name!r}")
    preset = GALLERY[name]
    state = {
        "font": preset["font"],
        "heading_font": preset["heading_font"],
        "template": preset["template"],
    }
    styles = [copy.deepcopy(NAMED_STYLE_PRESETS[s]) for s in preset["named_styles"]] if with_styles else ()
    return theme_from_options(state, named_styles=styles, name=name, description=preset["description"])
