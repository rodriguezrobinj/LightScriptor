"""Auditor de compatibilidad CSS y de recursos EPUB por lector."""

from pathlib import Path
import re
from typing import NamedTuple
import zipfile

from lnc.motor.convert.fonts import _GENERIC_FAMILIES
from lnc.motor.convert.named_styles import named_styles_css

from .cssrules import _split_top_level, analyze_rule_colors, luminance, parse

SEVERITY_ORDER = {"Grave": 0, "Revisar": 1, "Menor": 2}
READERS = {
    "Kindle": "Kindle",
    "Kobo": "Kobo",
    "E-reader de tinta": "Kobo",
    "Móvil": "Apple Books",
    "Tablet": "Apple Books",
    "Lector antiguo (EPUB 2)": "ADE / EPUB 2",
    "Apple Books": "Apple Books",
    "ADE / EPUB 2": "ADE / EPUB 2",
}
_ANY_READER = "Cualquier lector"
_MAX_XHTML_BYTES = 300 * 1024
_MAX_IMAGE_BYTES = 5 * 1024 * 1024
_MAX_FONTS_BYTES = 4 * 1024 * 1024

_FIRST_LETTER_RE = re.compile(r"::?first-letter\b", re.I)
_WEIGHT_RANGE_RE = re.compile(r"^\s*\d+\s+\d+\s*$")
_ZERO_RADIUS_RE = re.compile(r"^(?:0(?:px|pt|em|rem|%)?\s*)+$", re.I)
_BORDER_RADIUS_PROPS = frozenset({
    "border-radius", "border-top-left-radius", "border-top-right-radius",
    "border-bottom-left-radius", "border-bottom-right-radius",
})
_APP_CSS_RE = re.compile(r"(?:^|/)lnc[^/]*/estilo\.css$", re.I)
_CLASS_TOKEN_RE = re.compile(r"\.([a-zA-Z_-][a-zA-Z0-9_-]*)")
_XHTML_EXTS = (".xhtml", ".html", ".htm")
_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".svg")
_FONT_EXTS = (".ttf", ".otf", ".woff", ".woff2", ".ttc")
_FALLBACK_KEYWORDS = frozenset({"inherit", "initial", "unset", "revert", "revert-layer"})


class CompatWarning(NamedTuple):
    """Aviso de compatibilidad para un lector concreto (o cualquier lector)."""
    reader: str
    severity: str
    rule: str
    file: str
    message: str
    suggestion: str


def _reader_for(profile):
    return READERS.get(profile or "", _ANY_READER)


def _fmt_selectors(sels):
    shown = sels[:3]
    rest = len(sels) - len(shown)
    text = ", ".join(shown)
    return f"{text} y {rest} más" if rest > 0 else text


def _class_props(rules):
    """Mapa {nombre_clase: {prop: valor_normalizado}} de las clases en la parte final de cada selector."""
    out = {}
    for rule in rules:
        if rule.media or rule.selectors == ("@font-face",):
            continue
        for sel in rule.selectors:
            tail = re.split(r"[\s>+~]+", sel.strip())[-1]
            for cls in _CLASS_TOKEN_RE.findall(tail):
                bucket = out.setdefault(cls, {})
                for prop, val, _ in rule.decls:
                    bucket[prop] = " ".join(val.strip().lower().split())
    return out


def _read_css_from_zip(z):
    """Lee solo archivos .css de z y recopila tamaños desde infolist() sin descomprimir el resto."""
    sheets = {}
    xhtml_sizes = []
    image_sizes = []
    font_total = 0
    for info in z.infolist():
        low = info.filename.lower()
        if low.endswith(".css"):
            sheets[info.filename] = z.read(info).decode("utf-8", "replace")
        elif low.endswith(_XHTML_EXTS):
            xhtml_sizes.append((info.filename, info.file_size))
        elif low.endswith(_IMAGE_EXTS):
            image_sizes.append((info.filename, info.file_size))
        elif low.endswith(_FONT_EXTS):
            font_total += info.file_size
    return sheets, xhtml_sizes, image_sizes, font_total


def _audit_sheet(css, filename, reader, add_sel):
    """Audita las reglas de una hoja CSS y registra hallazgos en add_sel(rule_id, severity, file, selector)."""
    rules = parse(css)
    if not rules:
        return
    bad_text, bad_bg, opaque_bg_for, _ = analyze_rule_colors(rules)

    for _, sel, _ in bad_text:
        add_sel("oscuro-texto", "Grave", filename, sel)
    for _, sel, _ in bad_bg:
        add_sel("oscuro-fondo", "Grave", filename, sel)

    check_shadow = reader in ("Kindle", "ADE / EPUB 2")
    check_dropcap = reader in ("Kindle", "ADE / EPUB 2")
    check_rgba = reader == "ADE / EPUB 2"
    check_corners = reader == "ADE / EPUB 2"
    check_varfont = reader in ("Kindle", "ADE / EPUB 2")

    for rule in rules:
        is_ff = rule.selectors == ("@font-face",)
        label_sels = rule.selectors
        if is_ff:
            if check_varfont:
                for prop, val, _ in rule.decls:
                    if prop == "font-weight" and _WEIGHT_RANGE_RE.match(val):
                        add_sel("fuente-variable", "Revisar", filename, "@font-face")
                    elif prop == "font-variation-settings":
                        add_sel("fuente-variable", "Revisar", filename, "@font-face")
            continue

        for prop, val, _ in rule.decls:
            low = val.strip().lower()
            if check_shadow and prop in ("box-shadow", "text-shadow"):
                if low not in ("none", "inherit", "initial", "unset", ""):
                    for s in label_sels:
                        add_sel("sombra", "Menor", filename, s)
            if check_rgba and "rgba(" in low:
                for s in label_sels:
                    add_sel("rgba", "Revisar", filename, s)
            if check_varfont and prop == "font-variation-settings":
                for s in label_sels:
                    add_sel("fuente-variable", "Revisar", filename, s)
            if check_corners and prop in _BORDER_RADIUS_PROPS and not _ZERO_RADIUS_RE.match(low):
                for s in label_sels:
                    bg = opaque_bg_for(s)
                    if bg is not None and luminance(bg) < 0.2:
                        add_sel("esquinas", "Menor", filename, s)
            if prop == "font-family":
                parts = [p.strip().strip("\"'").lower() for p in _split_top_level(val, ",") if p.strip()]
                if parts and parts[0] not in _FALLBACK_KEYWORDS and parts[-1] not in _GENERIC_FAMILIES:
                    for s in label_sels:
                        add_sel("fuente-sin-respaldo", "Menor", filename, s)

        if check_dropcap and any(_FIRST_LETTER_RE.search(s) for s in label_sels):
            if any(p == "float" and v.strip().lower() not in ("none", "inherit", "initial", "unset", "")
                   for p, v, _ in rule.decls):
                for s in label_sels:
                    if _FIRST_LETTER_RE.search(s):
                        add_sel("capitular", "Revisar", filename, s)


def _check_repeated_classes(sheets, orig_sheets, overrides, named_styles, add_sel):
    """Detecta colisiones de clases est-* con hojas del original o clases cambiadas en overrides."""
    if len(sheets) < 2 and not named_styles and not overrides:
        return  # una sola hoja: no hay con qué chocar
    parsed_sheets = {name: _class_props(parse(text)) for name, text in sheets.items()}

    # 1. Clases est-* en lnc*/estilo.css frente a otras hojas del EPUB
    app_files = [name for name in parsed_sheets if _APP_CSS_RE.search(name)]
    for app_file in app_files:
        app_classes = parsed_sheets[app_file]
        for other_file, other_classes in parsed_sheets.items():
            if other_file == app_file:
                continue
            for cls, props in app_classes.items():
                if not cls.startswith("est-") or cls not in other_classes:
                    continue
                if any(p in other_classes[cls] and other_classes[cls][p] != val for p, val in props.items()):
                    add_sel("clase-repetida", "Revisar", app_file, f".{cls}")

    # 1b. Estilos con nombre pasados aparte frente a hojas ya presentes
    if named_styles:
        ns_classes = _class_props(parse(named_styles_css(list(named_styles))))
        for other_file, other_classes in parsed_sheets.items():
            if _APP_CSS_RE.search(other_file):
                continue
            for cls, props in ns_classes.items():
                if cls in other_classes and any(
                    p in other_classes[cls] and other_classes[cls][p] != val for p, val in props.items()
                ):
                    add_sel("clase-repetida", "Revisar", other_file, f".{cls}")

    # 2. Clases añadidas o cambiadas en overrides respecto al original que otra hoja del original define distinto
    if overrides and orig_sheets:
        orig_parsed = {name: _class_props(parse(text)) for name, text in orig_sheets.items()}
        for ov_file, ov_css in overrides.items():
            if not ov_file.lower().endswith(".css") or not isinstance(ov_css, str):
                continue
            new_classes = _class_props(parse(ov_css))
            old_classes = orig_parsed.get(ov_file, {})
            for cls, props in new_classes.items():
                changed_props = {p: v for p, v in props.items() if old_classes.get(cls, {}).get(p) != v}
                if not changed_props:
                    continue
                for other_file, other_classes in orig_parsed.items():
                    if other_file == ov_file or cls not in other_classes:
                        continue
                    if any(p in other_classes[cls] and other_classes[cls][p] != v for p, v in changed_props.items()):
                        add_sel("clase-repetida", "Revisar", ov_file, f".{cls}")


_MESSAGES = {
    "sombra": (
        "Sombra o brillo en {sels}: este lector no lo dibuja.",
        "Usa un borde en lugar de la sombra (box-shadow, text-shadow).",
    ),
    "capitular": (
        "Letra capitular en {sels}: en este lector puede pisar las líneas de al lado.",
        "Quita «float» de la capitular y déjala solo como una letra más grande.",
    ),
    "rgba": (
        "Color con transparencia en {sels}: los lectores EPUB 2 no lo muestran.",
        "Cambia rgba(…) por un color sólido, como #e0e0e0.",
    ),
    "esquinas": (
        "Esquinas redondeadas sobre fondo oscuro en {sels}: los lectores EPUB 2 pueden dibujar mal el borde.",
        "Quita las esquinas redondeadas (border-radius) de esos recuadros.",
    ),
    "fuente-variable": (
        "Letra variable en {sels}: este lector puede mostrarla con un grosor equivocado.",
        "Usa archivos separados para la normal, la negrita y la cursiva.",
    ),
    "oscuro-texto": (
        "Texto casi negro o casi blanco, sin fondo propio, en {sels}: puede no leerse en modo oscuro o claro.",
        "Quita el color para usar el del lector, elige uno intermedio o pon también un color de fondo.",
    ),
    "oscuro-fondo": (
        "Fondo de color sin color de texto en {sels}: puede no leerse en modo oscuro.",
        "Pon también un color de texto que contraste con ese fondo.",
    ),
    "fuente-sin-respaldo": (
        "Letra sin alternativa en {sels}: si el lector no la tiene, usará una cualquiera.",
        "Añade serif, sans-serif o monospace al final de «font-family».",
    ),
    "clase-repetida": (
        "El mismo estilo tiene aspectos distintos en dos hojas del libro: {sels}.",
        "Cambia el nombre del estilo o deja el mismo aspecto en las dos hojas.",
    ),
}


def check_reader_compatibility(epub_or_css, profile="Personalizado", overrides=None, origin="", named_styles=()):
    """Audita un CSS o un EPUB (ruta, Path o ZipFile) para el perfil indicado y devuelve list[CompatWarning]."""
    reader = _reader_for(profile)
    sheets = {}
    orig_sheets = {}
    xhtml_sizes, image_sizes, font_total = [], [], 0

    if isinstance(epub_or_css, zipfile.ZipFile):
        orig_sheets, xhtml_sizes, image_sizes, font_total = _read_css_from_zip(epub_or_css)
        sheets = dict(orig_sheets)
    elif isinstance(epub_or_css, Path) or (isinstance(epub_or_css, str) and epub_or_css and "{" not in epub_or_css):
        with zipfile.ZipFile(epub_or_css) as z:
            orig_sheets, xhtml_sizes, image_sizes, font_total = _read_css_from_zip(z)
        sheets = dict(orig_sheets)
    elif isinstance(epub_or_css, str):
        if epub_or_css:
            sheets[""] = epub_or_css

    if origin:
        if isinstance(origin, zipfile.ZipFile):
            orig_sheets = _read_css_from_zip(origin)[0]
        elif Path(origin).is_file():
            with zipfile.ZipFile(origin) as z:
                orig_sheets = _read_css_from_zip(z)[0]

    if isinstance(overrides, dict) and not origin:  # con origin, epub_or_css es el libro ya generado: los lleva dentro
        for name, text in overrides.items():
            if name.lower().endswith(".css") and isinstance(text, str):
                sheets[name] = text

    grouped = {}  # (reader, rule_id, file) -> [severity, [selectors]]

    def add_sel(rule_id, severity, filename, sel):
        key = (reader, rule_id, filename)
        entry = grouped.get(key)
        if entry is None:
            grouped[key] = [severity, [sel]]
        elif sel not in entry[1]:
            entry[1].append(sel)

    for filename, css_text in sheets.items():
        _audit_sheet(css_text, filename, reader, add_sel)

    _check_repeated_classes(sheets, orig_sheets, overrides, named_styles, add_sel)

    warnings = []
    for (rd, rule_id, filename), (severity, sels) in grouped.items():
        msg_tpl, sugg = _MESSAGES[rule_id]
        warnings.append(CompatWarning(rd, severity, rule_id, filename, msg_tpl.format(sels=_fmt_selectors(sels)), sugg))

    for filename, size in xhtml_sizes:
        if size > _MAX_XHTML_BYTES:
            sev = "Grave" if reader == "ADE / EPUB 2" else "Revisar"
            kb = round(size / 1024)
            warnings.append(CompatWarning(
                reader, sev, "xhtml-grande", filename,
                f"El archivo de texto «{filename}» pesa {kb} KB (más de 300 KB): los lectores antiguos pueden no abrirlo.",
                "Divide ese capítulo en dos.",
            ))

    for filename, size in image_sizes:
        if size > _MAX_IMAGE_BYTES:
            mb = size / (1024 * 1024)
            warnings.append(CompatWarning(
                reader, "Revisar", "imagen-grande", filename,
                f"La imagen «{filename}» pesa {mb:.1f} MB (más de 5 MB): puede tardar en abrirse.",
                "Genera el libro con las imágenes reducidas.",
            ))

    if font_total > _MAX_FONTS_BYTES:
        mb = font_total / (1024 * 1024)
        warnings.append(CompatWarning(
            reader, "Revisar", "fuentes-pesadas", "",
            f"Las fuentes incrustadas suman {mb:.1f} MB (más de 4 MB).",
            "Usa menos letras distintas en el libro.",
        ))

    warnings.sort(key=lambda w: (SEVERITY_ORDER.get(w.severity, 9), w.rule, w.file, w.reader))
    return warnings
