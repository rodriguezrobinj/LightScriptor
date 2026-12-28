"""Combina la apariencia de una muestra PDF con los estilos semánticos de Word."""
import base64
from collections import Counter, defaultdict
import io
from pathlib import Path
import posixpath
import re
import tempfile
import xml.etree.ElementTree as ET
from zipfile import ZipFile
from functools import lru_cache

import pymupdf
from PIL import Image

from lnc.motor.convert.docx_styles import A, R, W, _StyleBook, _media_path, _read_rels, _read_theme, _wattr
from .reference import clean_reference


def _logo(data):
    try:
        with Image.open(io.BytesIO(data)) as im:
            if im.width * im.height > 16000000:
                return ""
            im.thumbnail((720, 200))
            out = io.BytesIO()
            im.convert("RGBA").quantize(128).save(out, "PNG")
            return base64.b64encode(out.getvalue()).decode("ascii")
    except (OSError, ValueError, Image.DecompressionBombError):
        return ""


def _common(rows):
    counts = defaultdict(Counter)
    for props, weight in rows:
        for k, v in props.items():
            counts[k][v] += weight
    return {k: c.most_common(1)[0][0] for k, c in counts.items()}


def _word_row(styles, p):
    para, base, level = styles.para_props(p.find(W + "pPr"))
    runs = []
    for run in p.iter(W + "r"):
        length = sum(len(t.text or "") for t in run.iter(W + "t"))
        if length:
            props = styles.run_props(run.find(W + "rPr"), base)
            for key in ("bold", "italic", "underline"):
                props.setdefault(key, False)
            runs.append((props, length))
    row = para | (_common(runs) if runs else base)
    if row.get("fixed"):
        row["leading"] /= row.get("size") or 12
    return row, level


def _word_band(z, part, styles):
    root = ET.fromstring(z.read(part))
    folder, filename = posixpath.split(part)
    rels = _read_rels(z, f"{folder}/_rels/{filename}.rels")
    result = {}
    for p in root.iter(W + "p"):
        props, _ = _word_row(styles, p)
        chunks = []
        skip = False
        cached = {t for field in p.iter(W + "fldSimple") for t in field.iter(W + "t")}
        for node in p.iter():
            if node.tag == W + "fldChar" and _wattr(node, "fldCharType") == "end":
                skip = False
            if node.tag in (W + "instrText", W + "fldSimple"):
                code = (_wattr(node, "instr") or node.text or "").strip().upper().split()
                token = {"PAGE": "{page}", "NUMPAGES": "{pages}", "TITLE": "{title}",
                         "AUTHOR": "{author}", "STYLEREF": "{chapter}"}.get(code[0] if code else "")
                if token:
                    chunks.append(token)
                    skip = node.tag == W + "instrText"
            if node.tag == W + "t" and not skip and node not in cached:
                chunks.append(node.text or "")
            if node.tag in (A + "blip", "{urn:schemas-microsoft-com:vml}imagedata"):
                target, mode = rels.get(node.get(R + "embed") or node.get(R + "id"), ("", ""))
                path = _media_path(target, folder)
                if not mode and path in z.namelist() and z.getinfo(path).file_size <= 16000000:
                    result["image"] = _logo(z.read(path))
                    result["image_align"] = "right" if chunks else "left"
        if chunks:
            result.update(props)
            result["text"] = (result.get("text", "") + " " + "".join(chunks)).strip()
    return result


def _word(path):
    rows, labels = defaultdict(list), {}
    with ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist() if i.filename.endswith((".xml", ".rels"))) > 64000000:
            raise ValueError("El XML del documento supera los 64 MB.")
        styles = _StyleBook(z, _read_theme(z))
        if "Normal" in styles.styles:
            for st in styles._chain("Normal"):
                styles.default_ppr.update(st["ppr"])
                styles.default_rpr.update(st["rpr"])
        root = ET.fromstring(z.read("word/document.xml"))
        for p in root.iter(W + "p"):
            text = "".join(t.text or "" for t in p.iter(W + "t")).strip()
            if not text:
                continue
            row, level = _word_row(styles, p)
            sid = row.get("pstyle", "")
            if level is None and (match := re.fullmatch(r"(?:heading|t[ií]tulo)\s*([1-6])", sid, re.I)):
                level = int(match[1])
            role = "h1" if level == 1 else "h2" if level else "p"
            rows[role].append((row, 1))
            if level:
                labels[text.casefold()] = role
        ref = {k: _common(v) for k, v in rows.items()}
        # Las plantillas de Word pueden definir títulos sin usarlos en el texto de muestra.
        for sid in styles.styles:
            if all(role in ref for role in ("p", "h1", "h2")):
                break
            p = ET.Element(W + "p")
            ET.SubElement(ET.SubElement(p, W + "pPr"), W + "pStyle", {W + "val": sid})
            row, level = _word_row(styles, p)
            if level in (1, 2):
                ref.setdefault(f"h{level}", row)
            elif sid == "Normal":
                ref.setdefault("p", row)
        rels = _read_rels(z, "word/_rels/document.xml.rels")
        for kind in ("header", "footer"):
            for node in root.iter(W + kind + "Reference"):
                target, mode = rels.get(node.get(R + "id"), ("", ""))
                part = _media_path(target)
                key = ("even_" if _wattr(node, "type") == "even" else "") + kind
                if not mode and part in z.namelist() and (_wattr(node, "type") != "first" or key not in ref):
                    ref[key] = _word_band(z, part, styles)
    return clean_reference(ref), labels


def _align(rect, width):
    center = (rect.x0 + rect.x1) / 2
    return "center" if abs(center - width / 2) < width * .045 else "left" if center < width / 2 else "right"


@lru_cache(maxsize=512)
def _family(name):
    from lnc.motor.convert.fonts import _system_font_index
    # Los PDF suelen omitir los espacios del nombre de familia.
    key = name.casefold().replace(" ", "")
    for family in _system_font_index():
        if family.replace(" ", "") == key:
            return " ".join(w.upper() if len(w) == 2 else w.capitalize() for w in family.split())
    return name


def _pdf_lines(page):
    rules = [d["rect"] for d in page.get_drawings() if d["rect"].height < 2.5]
    for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]:
        for line in block.get("lines", []):
            spans = line["spans"]
            text = "".join(s["text"] for s in spans).strip()
            if not text:
                continue
            s = max(spans, key=lambda s: len(s["text"].strip()))
            rect = pymupdf.Rect(line["bbox"])
            size = round(s["size"], 1)
            y = s["origin"][1]
            underline = any(-.5 <= r.y0 - y <= size * .25 and
                            min(r.x1, rect.x1) - max(r.x0, rect.x0) >= rect.width * .65 for r in rules)
            family = re.sub(r"[-,]?(BoldItalic|Bold|Italic|Regular|Oblique|Roman|Book|PSMT)$", "",
                            s["font"].split("+")[-1], flags=re.I)
            family = re.sub(r"(?:PS)?-(?:BoldItalic|Bold|Italic)MT$", "", family)
            family = {"Times": "Times New Roman", "TimesNewRoman": "Times New Roman",
                      "ArialMT": "Arial"}.get(family, family)
            props = dict(size=size, color=f"#{s['color']:06x}", family=_family(family), bold=bool(s["flags"] & 16),
                         italic=bool(s["flags"] & 2), underline=underline, align=_align(rect, page.rect.width))
            if _edge(rect, page.rect.height):
                props.update(x=rect.x0 / page.rect.width, baseline=y / page.rect.height)
                for r in rules:
                    if size * .7 < y - r.y0 < size * 1.5 and r.x0 <= rect.x0 and r.x1 >= rect.x1:
                        props["rule"] = r.width / page.rect.width
                        props["x"] = (r.x0 + r.x1) / (2 * page.rect.width)
                        break
            yield text, props, rect, y


def _edge(rect, height):
    if rect.y1 <= height * .13:
        return "header"
    if rect.y0 >= height * .87:
        return "footer"
    return ""


def _page_fields(hits, total):
    """Reconoce la columna que avanza con la página, aunque el libro empiece en otro folio."""
    numbers = re.compile(r"\b\d{1,6}\b")
    values = [(i, numbers.findall(t)) for i, t, *_ in hits]
    n, first = values[0]
    if len(first) == 2 and len(values) >= 3 and all(len(nums) == 2 and int(nums[1]) == int(nums[0]) + 1
                                                    and int(nums[0]) - int(first[0]) == 2 * ((i + 1) // 2 - (n + 1) // 2)
                                                    for i, nums in values) and len({nums[0] for _, nums in values}) > 1:
        fields = iter(("{spread_left}", "{spread_right}"))
        return numbers.sub(lambda m: next(fields), hits[0][1])
    slots = {}
    for index, number in enumerate(first):
        if "{page}" in slots.values() and int(number) == total:
            slots[index] = "{pages}"
        elif (len(values) > 1 or len(first) <= 2) and all(
                index < len(nums) and int(nums[index]) == int(number) + i - n for i, nums in values):
            slots[index] = "{page}"
    indexes = iter(range(len(first)))
    text = numbers.sub(lambda m: slots.get(next(indexes), m[0]), hits[0][1])
    return re.sub(r"(?i)\b(cap[ií]tulo|chapter)\s+\d+", r"\1 {chapter_number}", text) if "{page}" in text else text


def _artwork(page, side):
    """Elimina el texto en una copia para conservar máscaras, líneas y fondos sin fijar los números."""
    with pymupdf.open() as scratch:
        scratch.insert_pdf(page.parent, from_page=page.number, to_page=page.number, annots=False, links=False)
        copy = scratch[0]
        w, h = copy.rect.width, copy.rect.height
        start = 0 if side == "header" else .87 * h
        area = pymupdf.Rect(0, start, w, start + .13 * h)
        copy.add_redact_annot(area, fill=False, cross_out=False)
        copy.apply_redactions(images=0, graphics=0, text=0)
        scale = min(1200 / w, 390 / area.height)
        pix = copy.get_pixmap(clip=area, matrix=pymupdf.Matrix(scale, scale), alpha=True)
        return _logo(pix.tobytes("png"))


def _bands(doc, lines, images):
    groups = defaultdict(list)
    heights = {n: doc[n].rect.height for n in range(min(32, len(doc)))}
    for n, text, props, rect, y in lines:
        if side := _edge(rect, heights[n]):
            key = re.sub(r"\b\d+\b", "#", text)
            groups[side, key].append((n, text, props, y))
    ref, excluded = {}, set()
    candidates = defaultdict(list)
    sizes = Counter((round(doc[n].rect.width), round(heights[n])) for n in heights)
    main_size = sizes.most_common(1)[0][0]
    def regular(n):
        return (round(doc[n].rect.width), round(heights[n])) == main_size
    for (side, key), hits in groups.items():
        numeric = re.fullmatch(r"(?:p[aá]g(?:ina)?\.?|page)?\s*[-–— ]*#(?:\s*(?:de|of|/)\s*#)?[-–— ]*", key, re.I)
        # Las ilustraciones y desplegables suelen medir distinto del texto.
        def distance(hit):
            return hit[3] if side == "header" else heights[hit[0]] - hit[3]
        center = Counter(round(distance(hit)) for hit in hits).most_common(1)[0][0]
        hits = [hit for hit in hits if abs(distance(hit) - center) <= 6]
        count = len({hit[0] for hit in hits})
        if not numeric and count < max(2, min(4, len(heights) // 6)):
            continue
        field_text = _page_fields(hits, len(doc))
        if side == "footer" and field_text == "{page}":
            side = "folio"
        for n, _, props, y in hits:
            excluded.add((n, y))
        for parity in (0, 1):
            subset = [hit for hit in hits if hit[0] % 2 == parity]
            if not subset:
                continue
            n, _, props, y = max(subset, key=lambda hit: regular(hit[0]))
            if "baseline" not in props:
                continue
            name = ("even_" if parity else "") + side
            candidates[name].append((count, props | {"text": field_text}))
    for name, rows in candidates.items():
        strongest = []
        for count, row in sorted(rows, key=lambda pair: -pair[0]):
            if any(abs(row["x"] - prev["x"]) < .035 and abs(row["baseline"] - prev["baseline"]) < .012
                   for _, prev in strongest):
                continue
            strongest.append((count, row))
            if len(strongest) == 2:
                break
        for i, (_, row) in enumerate(sorted(strongest, key=lambda pair: (round(pair[1]["baseline"], 2), pair[1]["x"]))):
            ref[name + ("2" if i else "")] = row
    art = defaultdict(lambda: defaultdict(list))
    for (side, digest), hits in images.items():
        if len({n for n, *_ in hits}) >= min(2, len(doc)):
            for n, rect, xref in hits:
                art[("even_" if n % 2 else "") + side][n].append((rect, xref))
    for name, pages in art.items():
        n = max(pages, key=lambda i: (regular(i), len(pages[i]), i))
        if image := _artwork(doc[n], name.removeprefix("even_")):
            ref.setdefault(name, {}).update(image=image, artwork=True)
    for side in ("header", "footer", "folio", "header2", "footer2"):
        if ref.get("even_" + side) == ref.get(side):
            ref.pop("even_" + side, None)
    return ref, excluded


def _structure(doc):
    """Solo se aprovechan los niveles del DOCX de respaldo, nunca sus fuentes predeterminadas."""
    from lnc.motor import convert
    with tempfile.TemporaryDirectory() as folder:
        sample = Path(folder) / "muestra.pdf"
        with pymupdf.open() as subset:
            for n in range(min(12, len(doc))):
                if len(doc[n].get_text().strip()) >= 100:
                    subset.insert_pdf(doc, from_page=n, to_page=n)
            if not len(subset):
                return {}
            subset.save(sample)
        book = convert.analyze(sample)
        chapters = [(i, convert._plain(book.blocks[i])) for i in book.candidates]
        convert.write_docx(book, chapters, sample.with_suffix(".docx"))
        return _word(sample.with_suffix(".docx"))[1]


def _pdf(path, labels):
    lines, images = [], defaultdict(list)
    with pymupdf.open(path) as doc:
        if doc.needs_pass:
            raise ValueError("El PDF está protegido con contraseña.")
        for n in range(min(32, len(doc))):
            page = doc[n]
            lines.extend((n, *row) for row in _pdf_lines(page))
            for drawing in page.get_drawings():
                rect = drawing["rect"]
                if rect.width >= page.rect.width * .3 and drawing["fill"] and (side := _edge(rect, page.rect.height)):
                    key = (round(rect.width), round(rect.height), drawing["fill"])
                    images[side, key].append((n, rect, None))
            for image in page.get_image_info(hashes=True):
                rect = pymupdf.Rect(image["bbox"]) & page.rect
                if not rect.is_empty and (side := _edge(rect, page.rect.height)):
                    images[side, image["digest"]].append((n, pymupdf.Rect(image["bbox"]), None))
        widths = {n: doc[n].rect.width for n in range(min(32, len(doc)))}
        paper = Counter((widths[n], doc[n].rect.height) for n in widths)
        ref, excluded = _bands(doc, lines, images)
        lines = [line for line in lines if (line[0], line[4]) not in excluded]
        contents = {n for n, text, *_ in lines if text.casefold().strip(" :") in
                    ("tabla de contenido", "tabla de contenidos", "contenido", "índice", "contents", "table of contents")}
        if any(n not in contents for n, *_ in lines):
            lines = [line for line in lines if line[0] not in contents]
        if not lines:
            return clean_reference(ref)
        sizes = Counter()
        for _, text, props, *_ in lines:
            sizes[props["size"]] += len(text)
        base = sizes.most_common(1)[0][0]
        larger = sorted({props["size"] for _, text, props, _, _ in lines
                         if base * 1.09 < props["size"] <= base * 4.5 and any(c.isalpha() for c in text)}, reverse=True)
        if labels is None and (not larger or (len(larger) == 1 and not contents)):
            try:
                labels = _structure(doc)
            except (OSError, ValueError, RuntimeError):
                labels = {}
    rows = defaultdict(list)
    gaps, starts = Counter(), defaultdict(Counter)
    ends = defaultdict(Counter)
    previous = None
    for n, text, props, rect, y in lines:
        role = (labels or {}).get(text.casefold())
        if not role:
            role = "h1" if larger and props["size"] == larger[0] else "h2" if props["size"] in larger[1:2] else "p"
        if role == "p":
            if props["size"] == base:
                starts[n][round(rect.x0)] += 1
                ends[n][round(rect.x1)] += 1
            if previous and previous[0] == n and base * .8 <= y - previous[1] <= base * 3:
                gaps[round(y - previous[1], 1)] += 1
            previous = (n, y)
        else:
            previous = None
        rows[role].append((props, len(text) if role == "p" else 1))
    ref.update({role: _common(samples) for role, samples in rows.items()})
    if "p" in ref:
        if gaps and base:
            step = gaps.most_common(1)[0][0]
            ref["p"]["leading"] = step / base
            if extra := [g for g, count in gaps.most_common() if g > step + 1 and count > 1]:
                ref["p"]["space_after"] = extra[0] - step
        offsets, margins, right_edges = Counter(), [Counter(), Counter()], Counter()
        justified = 0
        for n, counts in starts.items():
            left, count = counts.most_common(1)[0]
            if count < 3:
                continue
            for x, weight in counts.items():
                if 3 <= x - left <= base * 4 and weight > 1:
                    offsets[x - left] += weight
            margins[n % 2][round(left / widths[n], 4)] += count
            end, matches = ends[n].most_common(1)[0]
            if matches >= 3 and end - left > widths[n] * .45:
                justified += matches
                right_edges[round(1 - end / widths[n], 4)] += matches
        body = ref["p"]
        if any(margins):
            body["indent"] = offsets.most_common(1)[0][0] if offsets else 0
            total = sum(c.total() for c in starts.values())
            body["align"] = "justify" if justified >= total * .25 else "left"
            if justified and right_edges:
                body["paper_width"], body["paper_height"] = paper.most_common(1)[0][0]
                body["left"] = (margins[0] or margins[1]).most_common(1)[0][0]
                body["even_left"] = (margins[1] or margins[0]).most_common(1)[0][0]
                body["right"] = right_edges.most_common(1)[0][0]
                if abs(body["even_left"] - body["left"]) > .02:
                    body["right"] = body["even_left"]
            if "h1" in ref and any(abs(rect.x0 / widths[n] - x) < .01
                                    for n, _, props, rect, _ in lines if props["size"] == ref["h1"].get("size")
                                    for x in margins[n % 2]):
                ref["h1"]["align"] = "left"
    return clean_reference(ref)


def import_reference(path, companion=None):
    path = Path(path)
    if path.suffix.lower() == ".docx":
        ref, _ = _word(path)
    elif path.suffix.lower() == ".pdf":
        ref, labels = _word(companion) if companion else ({}, None)
        for key, props in _pdf(path, labels).items():
            original = ref.get(key, {})
            merged = original | props
            # Una columna sin desplazamientos tampoco demuestra que haya varios párrafos.
            if key == "p" and "indent" in original and not props.get("indent") and "space_after" not in props:
                merged["indent"] = original["indent"]
            if key in ("header", "footer", "even_header", "even_footer") and "{" in original.get("text", ""):
                merged["text"] = original["text"]
            if original.get("underline"):
                merged["underline"] = True
            ref[key] = merged
        for prefix in ("", "even_"):
            if "{page}" in ref.get(prefix + "footer", {}).get("text", ""):
                ref.pop(prefix + "folio", None)
    else:
        raise ValueError("Elige un PDF o un DOCX.")
    if not ref:
        raise ValueError("No se encontraron estilos. Para un escaneo, añade un DOCX con texto editable.")
    return ref
