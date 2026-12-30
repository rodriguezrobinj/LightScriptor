"""Partes fijas de un .docx: estilos, numeración, ajustes, relaciones y propiedades. El texto lo pone docx_writer."""

import re
from datetime import datetime, timezone

from lnc.motor.convert.docx_styles import HEADING_ID, MONO, OWN_FRAMES, OWN_TABLES, R_NS, W_NS
from lnc.motor.convert.fonts import line_metrics
from lnc.motor.design.reference import on_paper
from lnc.util.sidefiles import APP_NAME

from .files import escape
from .tables import SIDES, default_border

XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006"
MAIN = "application/vnd.openxmlformats-officedocument.wordprocessingml"
EM = 220       # un em del texto normal (11 pt) en vigésimas de punto
BASE_SIZE = 22  # el mismo, en medios puntos
FONT = "Georgia"
HEADING_SIZES = {1: 36, 2: 30, 3: 26, 4: 24}
FAMILIES = {"serif": FONT, "sans-serif": "Calibri", "monospace": MONO, "cursive": "Segoe Script", "fantasy": "Impact"}
JUSTIFY = {"left": "left", "center": "center", "right": "right", "justify": "both"}
BORDER = {"solid": "single", "double": "double", "dotted": "dotted", "dashed": "dashed", "groove": "threeDEngrave",
          "ridge": "threeDEmboss", "inset": "inset", "outset": "outset"}
# Recuadros como los pinta el EPUB (div.marco): bordes por lado, fondo y letra
FRAMES = {
    "": {"borders": dict.fromkeys(SIDES, (3, "double", "#777777"))},
    "juego": {"borders": dict.fromkeys(SIDES, (1, "solid", "#00219b")), "fill": "#000000", "color": "#ffffff"},
    "carta": {"borders": dict.fromkeys(SIDES, (1, "solid", "#b9a77f")), "fill": "#fbf6e9", "color": "#3a3226",
              "italic": True},
    "nota": {"borders": {"left": (4, "solid", "#8a8a8a")}, "fill": "#f2f2f2", "color": "#333333", "size": 19},
    "cita": {"borders": dict.fromkeys(("top", "bottom"), (1, "solid", "#999999")), "italic": True, "size": 24,
             "align": "center"},
}
FRAME_NAMES = {kind: name for name, kind in OWN_FRAMES.items()}
TABLE_NAMES = {style: name for name, style in OWN_TABLES.items()}
NUMBERING = {  # estilo de lista -> (formato de Word, texto de la marca)
    "disc": ("bullet", "•"), "circle": ("bullet", "○"), "square": ("bullet", "■"), "decimal": ("decimal", "%1."),
    "lower-alpha": ("lowerLetter", "%1."), "upper-alpha": ("upperLetter", "%1."),
    "lower-roman": ("lowerRoman", "%1."), "upper-roman": ("upperRoman", "%1."),
}


def style_id(name):
    """Identificador de un estilo propio, como lo haría Word: su nombre sin espacios."""
    return name.replace(" ", "")


def border(side, spec, space=0):
    """<w:top …/> de un borde (ancho en px, estilo CSS, color)."""
    width, style, color = spec
    if not width or style == "none":
        return f'<w:{side} w:val="nil"/>'
    return (f'<w:{side} w:val="{BORDER.get(style, "single")}" w:sz="{min(96, max(2, width * 6))}" w:space="{space}" '
            f'w:color="{color.lstrip("#")}"/>')


def shade(color):
    return f'<w:shd w:val="clear" w:color="auto" w:fill="{color.lstrip("#")}"/>' if color else ""


def fonts(family):
    name = escape(FAMILIES.get(family, family))
    return f'<w:rFonts w:ascii="{name}" w:hAnsi="{name}" w:cs="{name}"/>' if family else ""


def frame_look(kind, colors=None, edge=""):
    """<w:pBdr> y <w:shd> de un recuadro; colors: los propios (markup.style_colors), edge: uno de FRAME_BORDERS."""
    base, colors = FRAMES[kind], colors or {}
    lines = dict(base["borders"])
    if edge:
        lines = dict.fromkeys(SIDES, (0, "none", "") if edge == "sin-borde" else (1, "solid", "#777777"))
    if colors.get("borde"):
        lines = {side: (width, style, colors["borde"]) if width else (width, style, "")
                 for side, (width, style, _) in lines.items()}
    inner = "".join(border(side, lines[side], 6) for side in SIDES if side in lines)
    return f"<w:pBdr>{inner}</w:pBdr>" + shade(colors.get("fondo") or base.get("fill", ""))


def spacing(before=None, after=None, em=EM):
    attrs = "".join(f' w:{name}="{max(0, round(value * em))}"' for name, value in (("before", before), ("after", after))
                    if value is not None)
    return f"<w:spacing{attrs}/>" if attrs else ""


def first_line(indent, em=EM):
    """Sangría de la primera línea; negativa, francesa."""
    if indent is None:
        return ""
    if indent < 0:
        hang = round(-indent * em)
        return f'<w:ind w:left="{hang}" w:hanging="{hang}"/>'
    return f'<w:ind w:firstLine="{round(indent * em)}"/>'


def _style(kind, ident, name, body, based="", more=""):
    parent = f'<w:basedOn w:val="{based}"/>' if based else ""
    return (f'<w:style w:type="{kind}" w:styleId="{ident}"{more}><w:name w:val="{escape(name)}"/>{parent}'
            f"<w:qFormat/>{body}</w:style>")


def _toggle(tag, value):
    return "" if value is None else f"<w:{tag}/>" if value else f'<w:{tag} w:val="0"/>'


def _named_style(style, name):
    em = round(EM * (style.font_size or 1))
    ppr = spacing(style.space_before, style.space_after, em) + first_line(style.indent, em)
    ppr += f'<w:jc w:val="{JUSTIFY[style.align]}"/>' if style.align else ""
    rpr = fonts(style.font_family) + _toggle("b", style.bold) + _toggle("i", style.italic)
    rpr += _toggle("smallCaps", style.small_caps)
    rpr += f'<w:color w:val="{style.color.lstrip("#")}"/>' if style.color else ""
    rpr += f'<w:sz w:val="{named_size(style)}"/>' if style.font_size else ""
    return _style("paragraph", style.id, name, f"<w:pPr>{ppr}</w:pPr><w:rPr>{rpr}</w:rPr>", "Normal", ' w:customStyle="1"')


def named_size(style):
    """Tamaño de la letra de un estilo con nombre, en medios puntos."""
    return max(2, round(BASE_SIZE * (style.font_size or 1)))


def _table_style(option, name):
    line = default_border(option)
    juego = option == "juego"
    edges = "".join(border(side, line) for side in (*SIDES, "insideH", "insideV"))
    pad = 50 if option == "compacta" else 90
    rpr = (f'<w:rPr><w:color w:val="ffffff"/></w:rPr>' if juego else '<w:rPr><w:sz w:val="19"/></w:rPr>'
           if option == "compacta" else "")
    head = ('<w:tblStylePr w:type="firstRow"><w:rPr><w:b/></w:rPr><w:tcPr>'
            + shade("#001248" if juego else "#ebebeb") + "</w:tcPr></w:tblStylePr>")
    band = f'<w:tblStylePr w:type="band2Horz"><w:tcPr>{shade("#f6f6f6")}</w:tcPr></w:tblStylePr>'
    return _style("table", style_id(name), name,
                  f'<w:pPr><w:spacing w:before="20" w:after="20"/></w:pPr>{rpr}'
                  f'<w:tblPr><w:tblStyleRowBandSize w:val="1"/><w:tblBorders>{edges}</w:tblBorders><w:tblCellMar>'
                  f'<w:left w:w="{pad}" w:type="dxa"/><w:right w:w="{pad}" w:type="dxa"/></w:tblCellMar></w:tblPr>'
                  + (f"<w:tcPr>{shade('#000000')}</w:tcPr>" if juego else "") + head + band * (option == "cebra"),
                  "TableNormal", ' w:customStyle="1"')


def _language(code):
    return {"es": "es-ES", "en": "en-US", "ja": "ja-JP", "pt": "pt-BR"}.get(code.lower(), code)


def reference_run(row):
    xml = fonts(row.get("family", "")) + _toggle("b", row.get("bold")) + _toggle("i", row.get("italic"))
    xml += _toggle("caps", row.get("caps"))
    if "color" in row:
        xml += f'<w:color w:val="{row["color"][1:]}"/>'
    if row.get("tracking") and "size" in row:
        xml += f'<w:spacing w:val="{round(row["tracking"] * row["size"] * 20)}"/>'
    if "size" in row:
        xml += f'<w:sz w:val="{round(row["size"] * 2)}"/>'
    if "underline" in row:
        xml += '<w:u w:val="single"/>' if row["underline"] else '<w:u w:val="none"/>'
    return xml


def reference_paragraph(row, family=""):
    """family: la letra del párrafo si la suya no está en row."""
    attrs = "".join(f' w:{edge}="{round(row["space_" + edge] * 20)}"' for edge in ("before", "after")
                    if "space_" + edge in row)
    if "leading" in row:
        # Word multiplica el alto propio de la letra, no su tamaño
        natural = line_metrics(row.get("family") or family or FONT)[2]
        attrs += f' w:line="{round(row["leading"] / natural * 240)}" w:lineRule="auto"'
    xml = shade(row.get("background", "")) + (f'<w:spacing{attrs}/>' if attrs else "")
    if "indent" in row:
        xml += f'<w:ind w:firstLine="{round(row["indent"] * 20)}"/>'
    if "align" in row:
        xml += f'<w:jc w:val="{JUSTIFY[row["align"]]}"/>'
    return xml


def styles_xml(doc, reference=None):
    """word/styles.xml: los estilos de la app y uno de verdad por cada estilo con nombre del libro."""
    lang = escape(_language(doc.language))
    reference = reference or {}
    normal = on_paper(reference.get("p", {}))
    body_style = (f"<w:pPr>{reference_paragraph(normal)}</w:pPr><w:rPr>{reference_run(normal)}</w:rPr>"
                  if normal else "")
    parts = [
        # letra y separación en los valores por omisión, y Normal vacío: así una tabla puede cambiarlos con su estilo
        f'<w:docDefaults><w:rPrDefault><w:rPr>{fonts(FONT)}<w:sz w:val="{BASE_SIZE}"/><w:szCs w:val="{BASE_SIZE}"/>'
        f'<w:lang w:val="{lang}" w:eastAsia="ja-JP"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr>'
        '<w:spacing w:after="120" w:line="276" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>',
        _style("paragraph", "Normal", "Normal", body_style, more=' w:default="1"'),
        '<w:style w:type="table" w:default="1" w:styleId="TableNormal"><w:name w:val="Normal Table"/><w:tblPr>'
        '<w:tblInd w:w="0" w:type="dxa"/><w:tblCellMar><w:top w:w="0" w:type="dxa"/><w:left w:w="108" w:type="dxa"/>'
        '<w:bottom w:w="0" w:type="dxa"/><w:right w:w="108" w:type="dxa"/></w:tblCellMar></w:tblPr></w:style>',
    ]
    for level, size in HEADING_SIZES.items():  # sin negrita: al reabrir el .docx quedaría escrita en cada título
        page = "<w:pageBreakBefore/>" if level == 1 else ""
        row = on_paper(reference.get(f"h{level}", {}))
        spacing_xml = reference_paragraph({"space_before": 12, "space_after": 8, **({"indent": 0} if normal.get("indent") else {}), **row}, normal.get("family", ""))
        run = reference_run({"size": size / 2, **row})
        parts.append(_style(
            "paragraph", f"Heading{level}", f"heading {level}",
            f'<w:pPr><w:keepNext/><w:keepLines/>{page}{spacing_xml}'
            f'<w:outlineLvl w:val="{level - 1}"/></w:pPr><w:rPr>{run}</w:rPr>', "Normal"))
    parts.append(_style("paragraph", "Cita", "Quote", '<w:pPr><w:ind w:left="567" w:right="567"/></w:pPr>', "Normal"))
    for kind, name in FRAME_NAMES.items():
        look = FRAMES[kind]
        jc = f'<w:jc w:val="{look["align"]}"/>' if "align" in look else ""
        rpr = ("<w:i/>" if look.get("italic") else "") + (
            f'<w:color w:val="{look["color"][1:]}"/>' if "color" in look else "") + (
            f'<w:sz w:val="{look["size"]}"/>' if "size" in look else "")
        parts.append(_style("paragraph", style_id(name), name,
                            f'<w:pPr>{frame_look(kind)}<w:spacing w:before="40" w:after="40"/>'
                            f'<w:ind w:left="170" w:right="170"/>{jc}</w:pPr><w:rPr>{rpr}</w:rPr>', "Normal",
                            ' w:customStyle="1"'))
    parts += [
        _style("paragraph", "ListParagraph", "List Paragraph", '<w:pPr><w:spacing w:after="60"/></w:pPr>', "Normal"),
        _style("paragraph", "FootnoteText", "footnote text",
               '<w:pPr><w:spacing w:after="0"/></w:pPr><w:rPr><w:sz w:val="18"/></w:rPr>', "Normal"),
        _style("character", "FootnoteReference", "footnote reference",
               '<w:rPr><w:vertAlign w:val="superscript"/></w:rPr>'),
        _style("character", "Hyperlink", "Hyperlink", '<w:rPr><w:color w:val="0563C1"/><w:u w:val="single"/></w:rPr>'),
    ]
    parts += [_table_style(option, name) for option, name in TABLE_NAMES.items()]
    used = set(re.findall(r'<w:name w:val="([^"]*)"', "".join(parts).lower()))
    for style in doc.styles:
        name = style.name
        # un nombre repetido lo rechaza Word, y uno como «Título 1» lo convertiría en título al reabrirlo
        while escape(name).lower() in used or HEADING_ID.match(name) or name.lower() in ("title", "subtitle"):
            name += " (libro)"
        used.add(escape(name).lower())
        parts.append(_named_style(style, name))
    return f'{XML}<w:styles xmlns:w="{W_NS}">{"".join(parts)}</w:styles>'


def numbering_xml(lists):
    """word/numbering.xml; lists: el estilo de cada lista del texto, que numera desde el principio."""
    abstract = "".join(
        f'<w:abstractNum w:abstractNumId="{n}"><w:multiLevelType w:val="singleLevel"/><w:lvl w:ilvl="0"><w:start w:val="1"/>'
        f'<w:numFmt w:val="{fmt}"/><w:lvlText w:val="{text}"/><w:lvlJc w:val="left"/>'
        '<w:pPr><w:ind w:left="567" w:hanging="340"/></w:pPr></w:lvl></w:abstractNum>'
        for n, (fmt, text) in enumerate(NUMBERING.values()))
    order = list(NUMBERING)
    nums = "".join(f'<w:num w:numId="{n}"><w:abstractNumId w:val="{order.index(style)}"/><w:lvlOverride w:ilvl="0">'
                   '<w:startOverride w:val="1"/></w:lvlOverride></w:num>' for n, style in enumerate(lists, 1))
    return f'{XML}<w:numbering xmlns:w="{W_NS}">{abstract}{nums}</w:numbering>'


def settings_xml(mirror=False, even=False, fonts=False):
    """word/settings.xml: sin el modo de compatibilidad de Word 2007 y con los separadores de las notas. mirror: los
    márgenes de las páginas pares, al revés; even: tienen su propia cabecera; fonts: lleva letras dentro."""
    pages = "<w:embedTrueTypeFonts/>" * fonts + "<w:mirrorMargins/>" * mirror + "<w:evenAndOddHeaders/>" * even
    return (f'{XML}<w:settings xmlns:w="{W_NS}">{pages}<w:footnotePr><w:footnote w:id="-1"/><w:footnote w:id="0"/></w:footnotePr>'
            '<w:compat><w:compatSetting w:name="compatibilityMode" w:uri="http://schemas.microsoft.com/office/word" '
            'w:val="15"/></w:compat></w:settings>')


def footnotes_xml(notes):
    """word/footnotes.xml; notes: [(número, contenido ya en XML)]."""
    marks = "".join(f'<w:footnote w:type="{kind}" w:id="{n}"><w:p><w:pPr><w:spacing w:after="0" w:line="240" '
                    f'w:lineRule="auto"/></w:pPr><w:r><w:{kind}/></w:r></w:p></w:footnote>'
                    for n, kind in ((-1, "separator"), (0, "continuationSeparator")))
    body = "".join(
        f'<w:footnote w:id="{n}"><w:p><w:pPr><w:pStyle w:val="FootnoteText"/></w:pPr><w:r><w:rPr>'
        '<w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteRef/></w:r><w:r><w:t xml:space="preserve"> </w:t></w:r>'
        f"{text}</w:p></w:footnote>" for n, text in notes)
    return f'{XML}<w:footnotes xmlns:w="{W_NS}" xmlns:r="{R_NS}">{marks}{body}</w:footnotes>'


def relationships(items):
    """Un .rels de [(id, tipo, destino, externo)]."""
    return (f'{XML}<Relationships xmlns="{PACKAGE}/relationships">' + "".join(
        f'<Relationship Id="{ident}" Type="{kind}" Target="{escape(target)}"{" TargetMode=\"External\"" * external}/>'
        for ident, kind, target, external in items) + "</Relationships>")


def content_types(bands=()):
    defaults = {"rels": "application/vnd.openxmlformats-package.relationships+xml", "xml": "application/xml",
                "jpg": "image/jpeg", "png": "image/png", "gif": "image/gif",
                "odttf": "application/vnd.openxmlformats-officedocument.obfuscatedFont"}
    parts = {f"/word/{name}.xml": f"{MAIN}.{kind}+xml" for name, kind in (
        ("document", "document.main"), ("styles", "styles"), ("numbering", "numbering"), ("settings", "settings"),
        ("footnotes", "footnotes"))}
    for name, kind in bands:
        parts[f"/word/{name}"] = f"{MAIN}.{kind}+xml"
    parts["/docProps/core.xml"] = "application/vnd.openxmlformats-package.core-properties+xml"
    return (f'{XML}<Types xmlns="{PACKAGE}/content-types">'
            + "".join(f'<Default Extension="{ext}" ContentType="{kind}"/>' for ext, kind in defaults.items())
            + "".join(f'<Override PartName="{name}" ContentType="{kind}"/>' for name, kind in parts.items()) + "</Types>")


def root_relationships():
    return relationships([("rId1", f"{OFFICE}/officeDocument", "word/document.xml", False),
                          ("rId2", f"{PACKAGE}/relationships/metadata/core-properties", "docProps/core.xml", False)])


def core_xml(doc):
    """docProps/core.xml: lo que Word enseña en «Propiedades». La serie va en la categoría: no tiene campo propio.
    «Modificado por» deja de ser la app en cuanto alguien lo guarda en Word: hasta entonces es una copia de su libro
    (series.files.exported_volume)."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    series = f"{doc.series}, volumen {doc.volume}" if doc.series and doc.volume else doc.series
    fields = "".join(f"<{tag}>{escape(value)}</{tag}>" for tag, value in (
        ("dc:title", doc.title), ("dc:creator", doc.author), ("dc:subject", doc.subjects), ("cp:category", series),
        ("dc:description", doc.description), ("dc:language", doc.language), ("cp:lastModifiedBy", APP_NAME)) if value)
    return (f'{XML}<cp:coreProperties xmlns:cp="{PACKAGE}/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            f'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">{fields}'
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created></cp:coreProperties>')
