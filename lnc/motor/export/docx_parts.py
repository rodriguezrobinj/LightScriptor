"""Partes fijas de un .docx: estilos, numeración, ajustes, relaciones y propiedades. El texto lo pone docx_writer."""

import re
from datetime import datetime, timezone

from lnc.motor.convert.docx_styles import HEADING_ID, MONO, OWN_FRAMES, OWN_TABLES, R_NS, W_NS
from lnc.motor.convert.fonts import japanese_face, line_metrics
from lnc.motor.convert.language import mostly_japanese
from lnc.motor.design.reference import on_paper
from lnc.util.sidefiles import APP_NAME

from .files import escape
from .tables import SIDES, default_border

XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006"
MAIN = "application/vnd.openxmlformats-officedocument.wordprocessingml"
EMU = 635      # por vigésima de punto
EM = 220       # un em del texto normal (11 pt) en vigésimas de punto
BASE_SIZE = 22  # el mismo, en medios puntos
FONT = "Georgia"
HEADING_SIZES = {1: 36, 2: 30, 3: 26, 4: 24}
FAMILIES = {"serif": "Times New Roman", "sans-serif": "Arial", "monospace": MONO, "cursive": "Segoe Script", "fantasy": "Impact"}
JUSTIFY = {"left": "left", "center": "center", "right": "right", "justify": "both"}
BORDER = {"solid": "single", "double": "double", "dotted": "dotted", "dashed": "dashed", "groove": "threeDEngrave",
          "ridge": "threeDEmboss", "inset": "inset", "outset": "outset"}
# Recuadros como los pinta el EPUB (div.marco): bordes por lado, fondo y letra
FRAMES = {
    "": {"borders": dict.fromkeys(SIDES, (3, "double", "#777777")), "family": "sans-serif", "scale": 0.95},
    "juego": {"borders": dict.fromkeys(SIDES, (1, "solid", "#00219b")), "fill": "#000000", "color": "#ffffff",
              "family": "sans-serif", "scale": 0.95},
    "carta": {"borders": dict.fromkeys(SIDES, (1, "solid", "#b9a77f")), "fill": "#fbf6e9", "color": "#3a3226",
              "italic": True, "family": "serif", "scale": 0.95},
    "nota": {"borders": {"left": (4, "solid", "#8a8a8a")}, "fill": "#f2f2f2", "color": "#333333",
             "family": "sans-serif", "scale": 0.85},
    "cita": {"borders": dict.fromkeys(("top", "bottom"), (1, "solid", "#999999")), "italic": True, "align": "center",
             "family": "serif", "scale": 1.1},
}
FRAME_NAMES = {kind: name for name, kind in OWN_FRAMES.items()}
TABLE_NAMES = {style: name for name, style in OWN_TABLES.items()}
ORNAMENT_STYLE_ID = "AdornoTitulo"
ORNAMENT_STYLE_NAME = "Adorno Título"
NUMBERING = {  # estilo de lista -> (formato de Word, texto de la marca)
    "disc": ("bullet", "•"), "circle": ("bullet", "○"), "square": ("bullet", "■"), "decimal": ("decimal", "%1."),
    "lower-alpha": ("lowerLetter", "%1."), "upper-alpha": ("upperLetter", "%1."),
    "lower-roman": ("lowerRoman", "%1."), "upper-roman": ("upperRoman", "%1."),
}


def _props(tag, body):
    return f"<w:{tag}>{body}</w:{tag}>" if body else ""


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


def fonts(family, japanese=False):
    """japanese: el texto lo es, y los signos que comparte con el nuestro («…», «―») van también en su letra."""
    hint = ' w:hint="eastAsia"' * japanese
    if not family:
        return f"<w:rFonts{hint}/>" * japanese
    family = FAMILIES.get(family, family)
    name = escape(family)
    return f'<w:rFonts{hint} w:ascii="{name}" w:hAnsi="{name}" w:eastAsia="{escape(japanese_face(family))}" w:cs="{name}"/>'


def line_height(leading, family, japanese=False):
    """Interlineado de Word para leading, en partes de la letra: multiplica el alto propio de la letra, no su tamaño."""
    natural = max(line_metrics(name)[2] for name in ([family, japanese_face(family)] if japanese else [family]))
    return max(120, round(leading / natural * 240))


def frame_look(kind, colors=None, edge="", base_override=None):
    """<w:pBdr> y <w:shd> de un recuadro; colors: los propios (markup.style_colors), edge: uno de FRAME_BORDERS."""
    base = {**FRAMES[kind], **(base_override or {})}
    colors = colors or {}
    lines = dict(base.get("borders", {}))
    if edge:
        lines = dict.fromkeys(SIDES, (0, "none", "") if edge == "sin-borde" else (1, "solid", "#777777"))
    if colors.get("borde"):
        lines = {side: (width, style, colors["borde"]) if width else (width, style, "")
                 for side, (width, style, _) in lines.items()}
    inner = "".join(border(side, lines[side], 6) for side in SIDES if side in lines)
    return (f"<w:pBdr>{inner}</w:pBdr>" if inner else "") + shade(colors.get("fondo") or base.get("fill", ""))


def spacing(before=None, after=None, em=EM, line=0):
    """line: interlineado propio (w:line); 0, el de su estilo."""
    attrs = "".join(f' w:{name}="{max(0, round(value * em))}"' for name, value in (("before", before), ("after", after))
                    if value is not None) + (f' w:line="{line}" w:lineRule="auto"' if line else "")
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


def _named_style(style, name, base_size=BASE_SIZE):
    em = round(base_size * 10 * (style.font_size or 1))
    ppr = spacing(style.space_before, style.space_after, em) + first_line(style.indent, em)
    ppr += f'<w:jc w:val="{JUSTIFY[style.align]}"/>' if style.align else ""
    rpr = fonts(style.font_family) + _toggle("b", style.bold) + _toggle("i", style.italic)
    rpr += _toggle("smallCaps", style.small_caps)
    rpr += f'<w:color w:val="{style.color.lstrip("#")}"/>' if style.color else ""
    rpr += f'<w:sz w:val="{named_size(style, base_size)}"/>' if style.font_size else ""
    return _style("paragraph", style.id, name, f"<w:pPr>{ppr}</w:pPr><w:rPr>{rpr}</w:rPr>", "Normal", ' w:customStyle="1"')


def named_size(style, base_size=BASE_SIZE):
    """Tamaño de la letra de un estilo con nombre, en medios puntos."""
    return max(2, round(base_size * (style.font_size or 1)))


def _table_style(option, name, base_size=BASE_SIZE):
    line = default_border(option)
    juego = option == "juego"
    edges = "".join(border(side, line) for side in (*SIDES, "insideH", "insideV"))
    pad = 50 if option == "compacta" else 90
    compact_sz = max(2, round(base_size * 0.85))
    rpr = (f'<w:rPr><w:color w:val="ffffff"/></w:rPr>' if juego else f'<w:rPr><w:sz w:val="{compact_sz}"/></w:rPr>'
           if option == "compacta" else "")
    head = ('<w:tblStylePr w:type="firstRow"><w:rPr><w:b/></w:rPr><w:tcPr>'
            + shade("#001248" if juego else "#ebebeb") + "</w:tcPr></w:tblStylePr>")
    band = f'<w:tblStylePr w:type="band2Horz"><w:tcPr>{shade("#f6f6f6")}</w:tcPr></w:tblStylePr>'
    return _style("table", style_id(name), name,
                  f'<w:pPr><w:spacing w:before="20" w:after="20"/><w:ind w:firstLine="0"/></w:pPr>{rpr}'
                  f'<w:tblPr><w:tblStyleRowBandSize w:val="1"/><w:tblBorders>{edges}</w:tblBorders><w:tblCellMar>'
                  f'<w:left w:w="{pad}" w:type="dxa"/><w:right w:w="{pad}" w:type="dxa"/></w:tblCellMar></w:tblPr>'
                  + (f"<w:tcPr>{shade('#000000')}</w:tcPr>" if juego else "") + head + band * (option == "cebra"),
                  "TableNormal", ' w:customStyle="1"')


def _language(code):
    return {"es": "es-ES", "en": "en-US", "ja": "ja-JP", "pt": "pt-BR"}.get(code.lower(), code)


def reference_run(row):
    xml = fonts(row.get("family", "")) + _toggle("b", row.get("bold")) + _toggle("i", row.get("italic"))
    xml += _toggle("caps", row.get("caps")) + _toggle("smallCaps", row.get("small_caps"))
    if "color" in row and row["color"]:
        xml += f'<w:color w:val="{row["color"].lstrip("#")}"/>'
    if row.get("tracking") and "size" in row:
        xml += f'<w:spacing w:val="{round(row["tracking"] * row["size"] * 20)}"/>'
    if "size" in row:
        sz = max(2, round(row["size"] * 2))
        xml += f'<w:sz w:val="{sz}"/><w:szCs w:val="{sz}"/>'
    if "underline" in row:
        xml += '<w:u w:val="single"/>' if row["underline"] else '<w:u w:val="none"/>'
    return xml


def reference_paragraph(row, family="", japanese=False):
    """family: la letra del párrafo si la suya no está en row; japanese: el libro está en japonés. Orden estricto del
    esquema: pBdr, shd, spacing, ind, jc."""
    p_bdr = ""
    if borders := row.get("borders"):
        pv, ph = row.get("pad_v", 6), row.get("pad_h", 8)
        inner = "".join(border(side, borders[side], pv if side in ("top", "bottom") else ph)
                        for side in SIDES if side in borders)
        if inner:
            p_bdr = f"<w:pBdr>{inner}</w:pBdr>"
    attrs = "".join(f' w:{edge}="{max(0, round(row["space_" + edge] * 20))}"' for edge in ("before", "after")
                    if "space_" + edge in row)
    if "leading" in row:
        attrs += f' w:line="{line_height(row["leading"], row.get("family") or family or FONT, japanese)}" w:lineRule="auto"'
    xml = p_bdr + shade(row.get("background", "")) + (f"<w:spacing{attrs}/>" if attrs else "")
    ind = ""
    if "inset_left" in row:
        ind += f' w:left="{max(0, round(row["inset_left"] * 20))}"'
    if "inset_right" in row:
        ind += f' w:right="{max(0, round(row["inset_right"] * 20))}"'
    if "indent" in row:
        ind += f' w:firstLine="{max(0, round(row["indent"] * 20))}"'
    if ind:
        xml += f"<w:ind{ind}/>"
    if "align" in row:
        xml += f'<w:jc w:val="{JUSTIFY[row["align"]]}"/>'
    return xml


def styles_xml(doc, reference=None, japanese=False):
    """word/styles.xml: los estilos de la app y uno de verdad por cada estilo con nombre del libro. japanese: está en japonés."""
    lang = escape(_language(doc.language))
    reference = reference or {}
    design = reference.get("_design")
    normal = on_paper(reference.get("p", {}))
    default_font = design["body_family"] if design else FONT
    base_pt = normal.get("size", BASE_SIZE / 2) if design else (BASE_SIZE / 2)
    base_half = max(2, round(base_pt * 2))
    body_style = (f"<w:pPr><w:widowControl/>{reference_paragraph(normal, default_font, japanese)}</w:pPr>"
                  f"<w:rPr>{reference_run(normal)}</w:rPr>" if normal else "")
    default_after = "0" if design else "120"
    parts = [
        # letra y separación en los valores por omisión, y Normal con la del libro: las tablas la heredan si no la cambian
        f'<w:docDefaults><w:rPrDefault><w:rPr>{fonts(default_font)}<w:sz w:val="{base_half}"/><w:szCs w:val="{base_half}"/>'
        f'<w:lang w:val="{lang}" w:eastAsia="ja-JP"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr>'
        f'<w:spacing w:after="{default_after}" w:line="276" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>',
        _style("paragraph", "Normal", "Normal", body_style, more=' w:default="1"'),
        '<w:style w:type="table" w:default="1" w:styleId="TableNormal"><w:name w:val="Normal Table"/><w:tblPr>'
        '<w:tblInd w:w="0" w:type="dxa"/><w:tblCellMar><w:top w:w="0" w:type="dxa"/><w:left w:w="108" w:type="dxa"/>'
        '<w:bottom w:w="0" w:type="dxa"/><w:right w:w="108" w:type="dxa"/></w:tblCellMar></w:tblPr></w:style>',
    ]
    body_family = normal.get("family", default_font)
    for level, size in HEADING_SIZES.items():
        page = "<w:pageBreakBefore/>" if level == 1 else ""
        row = on_paper(reference.get(f"h{level}", {}))
        default_sz = (size / 2) if not design else (base_pt * {1: 1.4, 2: 1.15, 3: 1.08, 4: 1.0}[level])
        defaults_p = {"space_before": 12, "space_after": 8, **({"indent": 0} if normal.get("indent") else {})}
        if design and level > 2:
            defaults_p.update(space_before=1.2 * default_sz, space_after=0.6 * default_sz, align="left")
        spacing_xml = reference_paragraph({**defaults_p, **row}, body_family, japanese)
        run_defaults = {"size": default_sz}
        if design and level > 2:
            run_defaults["bold"] = not design.get("heading_family")
            if design.get("heading_family"):
                run_defaults["family"] = design["heading_family"]
        run = reference_run({**run_defaults, **row})
        parts.append(_style(
            "paragraph", f"Heading{level}", f"heading {level}",
            f'<w:pPr><w:keepNext/><w:keepLines/>{page}{spacing_xml}'
            f'<w:outlineLvl w:val="{level - 1}"/></w:pPr><w:rPr>{run}</w:rPr>', "Normal"))
    parts.append(_style("paragraph", "Cita", "Quote", '<w:pPr><w:ind w:left="567" w:right="567" w:firstLine="0"/></w:pPr>', "Normal"))
    parts.append(_style("paragraph", ORNAMENT_STYLE_ID, ORNAMENT_STYLE_NAME,
                        '<w:pPr><w:keepNext/><w:spacing w:before="60" w:after="160"/><w:ind w:firstLine="0"/>'
                        '<w:jc w:val="center"/></w:pPr>', "Normal", ' w:customStyle="1"'))
    # Estilos de preliminares e índice: aspecto de título sin outlineLvl (no alteran STYLEREF 1 ni el panel de navegación)
    if design:
        h1_visual = on_paper(reference.get("h1", {}))
        front_p = reference_paragraph({**h1_visual, "indent": 0}, body_family, japanese)
        front_r = reference_run(h1_visual)
        parts.append(_style("paragraph", "FrontTitle", "Front Title",
                            f"<w:pPr><w:keepNext/><w:keepLines/>{front_p}</w:pPr><w:rPr>{front_r}</w:rPr>",
                            "Normal", ' w:customStyle="1"'))
        parts.append(_style("paragraph", "TOCHeading", "TOC Heading",
                            f"<w:pPr><w:keepNext/><w:keepLines/>{front_p}</w:pPr><w:rPr>{front_r}</w:rPr>",
                            "Normal", ' w:customStyle="1"'))
        entry = on_paper(reference.get("toc", {}))
        toc_p = reference_paragraph({"space_before": 0 if entry else 3, "space_after": 0 if entry else 3, "indent": 0, **entry},
                                    body_family, japanese)
        parts.append(_style("paragraph", "TOC1", "toc 1", f"<w:pPr>{toc_p}</w:pPr><w:rPr>{reference_run(entry)}</w:rPr>", "Normal"))
        parts.append(_style("paragraph", "TOC2", "toc 2",
                            f'<w:pPr><w:spacing w:before="30" w:after="30"/><w:ind w:left="{round(base_pt * 24)}" w:firstLine="0"/></w:pPr>'
                            f'<w:rPr><w:sz w:val="{max(2, round(base_half * 0.9))}"/></w:rPr>', "Normal"))
    frame_overrides = design["frames"] if design else {}
    for kind, name in FRAME_NAMES.items():
        override = frame_overrides.get(kind, {})
        look = {**FRAMES[kind], **override}
        jc = f'<w:jc w:val="{look["align"]}"/>' if "align" in look else ""
        fam = look.get("family", "")
        if fam == "serif" and design:
            fam = body_family
        sz = max(2, round(base_half * look["scale"])) if design and "scale" in look else look.get("size", 0)
        rpr = (fonts(fam) if design and fam else "") + ("<w:i/>" if look.get("italic") else "") + (
            f'<w:color w:val="{look["color"][1:]}"/>' if look.get("color") else "") + (
            f'<w:sz w:val="{sz}"/>' if sz else "")
        parts.append(_style("paragraph", style_id(name), name,
                            f'<w:pPr>{frame_look(kind, base_override=override)}<w:spacing w:before="40" w:after="40"/>'
                            f'<w:ind w:left="170" w:right="170" w:firstLine="0"/>{jc}</w:pPr><w:rPr>{rpr}</w:rPr>', "Normal",
                            ' w:customStyle="1"'))
    note_sz = max(2, round(base_half * 0.82)) if design else 18
    parts += [
        _style("paragraph", "ListParagraph", "List Paragraph", '<w:pPr><w:spacing w:after="60"/></w:pPr>', "Normal"),
        _style("paragraph", "FootnoteText", "footnote text",
               f'<w:pPr><w:spacing w:after="0"/><w:ind w:firstLine="0"/></w:pPr><w:rPr><w:sz w:val="{note_sz}"/></w:rPr>', "Normal"),
        _style("character", "FootnoteReference", "footnote reference",
               '<w:rPr><w:vertAlign w:val="superscript"/></w:rPr>'),
        _style("paragraph", "EndnoteText", "endnote text",
               f'<w:pPr><w:spacing w:after="60"/><w:ind w:firstLine="0"/></w:pPr><w:rPr><w:sz w:val="{note_sz}"/></w:rPr>', "Normal"),
        _style("character", "EndnoteReference", "endnote reference",
               '<w:rPr><w:vertAlign w:val="superscript"/></w:rPr>'),
        _style("character", "Hyperlink", "Hyperlink", '<w:rPr><w:color w:val="0563C1"/><w:u w:val="single"/></w:rPr>'),
    ]
    parts += [_table_style(option, name, base_half) for option, name in TABLE_NAMES.items()]
    used = set(re.findall(r'<w:name w:val="([^"]*)"', "".join(parts).lower()))
    for style in doc.styles:
        name = style.name
        # un nombre repetido lo rechaza Word, y uno como «Título 1» lo convertiría en título al reabrirlo
        while escape(name).lower() in used or HEADING_ID.match(name) or name.lower() in ("title", "subtitle"):
            name += " (libro)"
        used.add(escape(name).lower())
        parts.append(_named_style(style, name, base_half))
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


def settings_xml(mirror=False, even=False, fonts=False, hyphenate=False, endnotes_pos="", contents=False):
    """word/settings.xml: sin el modo de compatibilidad de Word 2007 y con los separadores de las notas. mirror: los
    márgenes de las páginas pares, al revés; even: tienen su propia cabecera; fonts: lleva letras dentro; contents: un
    índice, cuyos números de página solo sabe Word: pregunta al abrir y los pone."""
    pages = ("<w:embedTrueTypeFonts/>" * fonts + "<w:mirrorMargins/>" * mirror + "<w:autoHyphenation/>" * hyphenate
             + "<w:evenAndOddHeaders/>" * even + "<w:strictFirstAndLastChars/>" + '<w:updateFields w:val="true"/>' * contents)
    end_pr = (f'<w:endnotePr><w:pos w:val="{endnotes_pos}"/><w:endnote w:id="-1"/><w:endnote w:id="0"/></w:endnotePr>'
              if endnotes_pos else "")
    return (f'{XML}<w:settings xmlns:w="{W_NS}">{pages}<w:footnotePr><w:footnote w:id="-1"/><w:footnote w:id="0"/></w:footnotePr>'
            f'{end_pr}<w:compat><w:compatSetting w:name="compatibilityMode" w:uri="http://schemas.microsoft.com/office/word" '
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


def endnotes_xml(notes):
    """word/endnotes.xml; notes: [(número, contenido ya en XML)]."""
    marks = "".join(f'<w:endnote w:type="{kind}" w:id="{n}"><w:p><w:pPr><w:spacing w:after="0" w:line="240" '
                    f'w:lineRule="auto"/></w:pPr><w:r><w:{kind}/></w:r></w:p></w:endnote>'
                    for n, kind in ((-1, "separator"), (0, "continuationSeparator")))
    body = "".join(
        f'<w:endnote w:id="{n}"><w:p><w:pPr><w:pStyle w:val="EndnoteText"/></w:pPr><w:r><w:rPr>'
        '<w:rStyle w:val="EndnoteReference"/></w:rPr><w:endnoteRef/></w:r><w:r><w:t xml:space="preserve"> </w:t></w:r>'
        f"{text}</w:p></w:endnote>" for n, text in notes)
    return f'{XML}<w:endnotes xmlns:w="{W_NS}" xmlns:r="{R_NS}">{marks}{body}</w:endnotes>'


def relationships(items):
    """Un .rels de [(id, tipo, destino, externo)]."""
    return (f'{XML}<Relationships xmlns="{PACKAGE}/relationships">' + "".join(
        f'<Relationship Id="{ident}" Type="{kind}" Target="{escape(target)}"{" TargetMode=\"External\"" * external}/>'
        for ident, kind, target, external in items) + "</Relationships>")


def content_types(bands=(), has_endnotes=False):
    defaults = {"rels": "application/vnd.openxmlformats-package.relationships+xml", "xml": "application/xml",
                "jpg": "image/jpeg", "png": "image/png", "gif": "image/gif",
                "odttf": "application/vnd.openxmlformats-officedocument.obfuscatedFont"}
    parts = {f"/word/{name}.xml": f"{MAIN}.{kind}+xml" for name, kind in (
        ("document", "document.main"), ("styles", "styles"), ("numbering", "numbering"), ("settings", "settings"),
        ("footnotes", "footnotes"), *(("endnotes", "endnotes"),) * has_endnotes)}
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


def svg_to_png(svg_text, color=""):
    """Convierte un icono SVG de separador en PNG nítido para incrustarlo en Word; b'' si no se puede."""
    import pymupdf

    if not svg_text:
        return b""
    svg = svg_text.replace('fill="currentColor"', f'fill="{color or "#000000"}"')
    try:
        with pymupdf.open("svg", svg.encode("utf-8")) as doc:
            if not len(doc):
                return b""
            pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(4, 4), alpha=True)
            return pix.tobytes("png")
    except Exception:
        return b""


def fit_header_text(text, max_chars=72):
    """Recorta una cabecera muy larga con «…» para que no salte a dos renglones."""
    text = " ".join((text or "").split())
    if len(text) <= max_chars:
        return text
    return text[:max_chars - 1].rstrip(" …,.:;—-") + "…"
