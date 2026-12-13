"""Exportación de libros a Word (.docx), texto plano (.txt) y Markdown (.md) sin dependencias externas."""

import html
import os
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pymupdf

from .markup import TAGS, _plain
from .storage import partial_path
from .typography import _replace, _rules, _typography

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
_A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
_PIC_NS = "http://schemas.openxmlformats.org/drawingml/2006/picture"
_INLINE_TOK = re.compile(r"(</?(?:i|b|em|strong|br\s*/?)>)", re.I)

_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Default Extension="jpg" ContentType="image/jpeg"/>
  <Default Extension="png" ContentType="image/png"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
  <Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
</Types>"""

_ROOT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
</Relationships>"""

_STYLES_XML = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{_W_NS}">
  <w:style w:type="paragraph" w:default="1" w:styleId="Normal">
    <w:name w:val="Normal"/>
    <w:rPr><w:rFonts w:ascii="Georgia" w:hAnsi="Georgia"/><w:sz w:val="22"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Heading1">
    <w:name w:val="heading 1"/><w:basedOn w:val="Normal"/>
    <w:pPr><w:pageBreakBefore/><w:spacing w:before="240" w:after="160"/></w:pPr>
    <w:rPr><w:b/><w:sz w:val="32"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Heading2">
    <w:name w:val="heading 2"/><w:basedOn w:val="Normal"/>
    <w:pPr><w:spacing w:before="200" w:after="120"/></w:pPr>
    <w:rPr><w:b/><w:sz w:val="26"/></w:rPr>
  </w:style>
</w:styles>"""


def _xml_escape(text):
    return html.escape(str(text or ""), quote=True)


def _iter_active_blocks(book, chapters, removed=(), breaks=()):
    """Recorre (índice, bloque, tipo_efectivo, título_override) omitiendo secciones en removed."""
    chapter_map = {int(k): str(t) for k, t in (chapters or ())}
    removed_set = set(int(k) for k in (removed or ()))
    breaks_set = set(int(k) for k in (breaks or ()))
    skipping = False
    for k, b in enumerate(book.blocks):
        if b.kind == "heading":
            if k in removed_set:
                skipping = True
                continue
            if k in chapter_map or not skipping:
                skipping = False
            if skipping:
                continue
            if k in breaks_set:
                yield k, b, "break", ""
            elif k in chapter_map:
                yield k, b, "h1", chapter_map[k]
            else:
                yield k, b, "h2", _plain(b)
        elif not skipping:
            if b.kind == "image" and not b.keep:
                continue
            yield k, b, b.kind, ""


def _runs_xml(raw_html, fix_fn):
    """Convierte HTML en línea (<i>, <b>, <br/>) en elementos <w:r> de WordprocessingML."""
    bold = italic = 0
    parts = []
    for tok in _INLINE_TOK.split(raw_html):
        low = tok.lower()
        if low in ("<i>", "<em>"):
            italic += 1
        elif low in ("</i>", "</em>"):
            italic = max(0, italic - 1)
        elif low in ("<b>", "<strong>"):
            bold += 1
        elif low in ("</b>", "</strong>"):
            bold = max(0, bold - 1)
        elif low.startswith("<br"):
            parts.append("<w:r><w:br/></w:r>")
        else:
            plain = html.unescape(TAGS.sub("", tok))
            if not plain:
                continue
            plain = fix_fn(plain)
            rpr = "".join(t for on, t in ((bold, "<w:b/>"), (italic, "<w:i/>")) if on)
            rpr_xml = f"<w:rPr>{rpr}</w:rPr>" if rpr else ""
            parts.append(f'<w:r>{rpr_xml}<w:t xml:space="preserve">{_xml_escape(plain)}</w:t></w:r>')
    return "".join(parts)


def _image_paragraph(rid, doc_pr_id, data):
    """Párrafo centrado con una ilustración embebida ajustada al ancho de página (máx. 14 cm)."""
    try:
        pix = pymupdf.Pixmap(data)
        w, h = max(1, pix.width), max(1, pix.height)
    except Exception:
        w, h = 800, 1200
    max_cx, max_cy = 5_040_000, 7_200_000  # ~14 cm × 20 cm en EMUs
    scale = min(max_cx / (w * 9525), max_cy / (h * 9525), 1.0)
    cx, cy = max(9525, round(w * 9525 * scale)), max(9525, round(h * 9525 * scale))
    return (
        '<w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:drawing>'
        f'<wp:inline xmlns:wp="{_WP_NS}"><wp:extent cx="{cx}" cy="{cy}"/>'
        f'<wp:docPr id="{doc_pr_id}" name="Ilustracion {doc_pr_id}"/>'
        f'<a:graphic xmlns:a="{_A_NS}"><a:graphicData uri="{_PIC_NS}">'
        f'<pic:pic xmlns:pic="{_PIC_NS}">'
        f'<pic:nvPicPr><pic:cNvPr id="{doc_pr_id}" name="img{doc_pr_id}"/><pic:cNvPicPr/></pic:nvPicPr>'
        f'<pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
        '</pic:pic></a:graphicData></a:graphic></wp:inline>'
        '</w:drawing></w:r></w:p>'
    )


def write_docx(book, chapters, out_path, removed=(), typography=False, replacements=(), breaks=(), progress=None):
    """Exporta el libro como documento Word (.docx) editable con títulos, formato e ilustraciones."""
    rules = _rules(replacements)
    typo = (lambda s, dashes=False: _typography(s, dashes)) if typography else (lambda s, dashes=False: s)
    fix = lambda s, dashes=False: typo(_replace(s, rules) if rules else s, dashes)

    items = list(_iter_active_blocks(book, chapters, removed, breaks))
    total = max(1, len(items))
    body_parts, rels, media = [], [], {}
    rel_idx = 2  # rId1 es styles.xml
    for n, (_, b, kind, title) in enumerate(items, 1):
        if kind == "h1":
            body_parts.append(
                f'<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
                f'<w:r><w:t xml:space="preserve">{_xml_escape(fix(title, False))}</w:t></w:r></w:p>'
            )
        elif kind == "h2":
            body_parts.append(
                f'<w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr>'
                f'<w:r><w:t xml:space="preserve">{_xml_escape(fix(title, False))}</w:t></w:r></w:p>'
            )
        elif kind == "break":
            body_parts.append(
                '<w:p><w:pPr><w:jc w:val="center"/><w:spacing w:before="160" w:after="160"/></w:pPr>'
                '<w:r><w:t>* * *</w:t></w:r></w:p>'
            )
        elif kind == "image" and b.image:
            ext = "png" if b.image.startswith(b"\x89PNG") else "jpg"
            rid = f"rId{rel_idx}"
            target = f"media/image{rel_idx}.{ext}"
            rels.append((rid, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image", target))
            media[f"word/{target}"] = b.image
            body_parts.append(_image_paragraph(rid, rel_idx, b.image))
            rel_idx += 1
        elif kind == "p":
            align = '<w:jc w:val="center"/>' if b.align == "center" else ""
            ppr = f"<w:pPr>{align}<w:spacing w:after=\"120\"/></w:pPr>"
            runs = _runs_xml(b.html, lambda s: fix(s, True))
            if runs:
                body_parts.append(f"<w:p>{ppr}{runs}</w:p>")
        if progress and (n % 50 == 0 or n == total):
            progress(n, total)

    doc_xml = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{_W_NS}" xmlns:r="{_R_NS}"><w:body>'
        + "".join(body_parts)
        + "<w:sectPr/></w:body></w:document>"
    )
    doc_rels_items = [
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
    ] + [f'<Relationship Id="{rid}" Type="{rtype}" Target="{target}"/>' for rid, rtype, target in rels]
    doc_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(doc_rels_items) + "</Relationships>"
    )
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    core_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"<dc:title>{_xml_escape(book.title)}</dc:title>"
        f"<dc:creator>{_xml_escape(book.author)}</dc:creator>"
        f"<dc:description>{_xml_escape(book.description)}</dc:description>"
        f'<dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created>'
        "</cp:coreProperties>"
    )

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    part = Path(partial_path(out_path))
    try:
        with zipfile.ZipFile(part, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", _CONTENT_TYPES)
            z.writestr("_rels/.rels", _ROOT_RELS)
            z.writestr("word/document.xml", doc_xml)
            z.writestr("word/styles.xml", _STYLES_XML)
            z.writestr("word/_rels/document.xml.rels", doc_rels)
            z.writestr("docProps/core.xml", core_xml)
            for name, blob in media.items():
                z.writestr(name, blob)
        os.replace(part, out_path)
    except OSError:
        part.unlink(missing_ok=True)
        raise
    return str(out_path)


def _html_to_markdown(raw_html, fix_fn):
    bold = italic = 0
    out = []
    for tok in _INLINE_TOK.split(raw_html):
        low = tok.lower()
        if low in ("<i>", "<em>"):
            italic += 1
        elif low in ("</i>", "</em>"):
            italic = max(0, italic - 1)
        elif low in ("<b>", "<strong>"):
            bold += 1
        elif low in ("</b>", "</strong>"):
            bold = max(0, bold - 1)
        elif low.startswith("<br"):
            out.append("  \n")
        else:
            plain = fix_fn(html.unescape(TAGS.sub("", tok)))
            if not plain:
                continue
            if bold and italic:
                out.append(f"***{plain}***")
            elif bold:
                out.append(f"**{plain}**")
            elif italic:
                out.append(f"*{plain}*")
            else:
                out.append(plain)
    return "".join(out)


def write_text(book, chapters, out_path, markdown=False, removed=(), typography=False, replacements=(),
               breaks=(), progress=None):
    """Exporta el libro a texto plano (.txt) o Markdown (.md) de forma atómica."""
    rules = _rules(replacements)
    typo = (lambda s, dashes=False: _typography(s, dashes)) if typography else (lambda s, dashes=False: s)
    fix = lambda s, dashes=False: typo(_replace(s, rules) if rules else s, dashes)

    lines = []
    if markdown:
        meta = [("title", book.title), ("author", book.author), ("series", book.series),
                ("volume", book.volume), ("translator", book.translator)]
        meta = [(k, v) for k, v in meta if v]
        if meta:
            lines.append("---")
            lines.extend(f"{k}: {v}" for k, v in meta)
            lines.append("---")
            lines.append("")
    items = list(_iter_active_blocks(book, chapters, removed, breaks))
    total = max(1, len(items))
    for n, (_, b, kind, title) in enumerate(items, 1):
        if kind == "h1":
            t = fix(title, False)
            lines.append(f"# {t}" if markdown else t)
            lines.append("")
        elif kind == "h2":
            t = fix(title, False)
            lines.append(f"## {t}" if markdown else t)
            lines.append("")
        elif kind == "break":
            lines.append("---" if markdown else "* * *")
            lines.append("")
        elif kind == "p":
            txt = _html_to_markdown(b.html, lambda s: fix(s, True)) if markdown else fix(_plain(b), True)
            if txt.strip():
                lines.append(txt.strip())
                lines.append("")
        if progress and (n % 50 == 0 or n == total):
            progress(n, total)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    part = Path(partial_path(out_path))
    try:
        part.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
        os.replace(part, out_path)
    except OSError:
        part.unlink(missing_ok=True)
        raise
    return str(out_path)
