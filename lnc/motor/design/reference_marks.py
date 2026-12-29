"""Los detalles de un modelo que se repiten poco: el separador de escena, la inicial con la que arranca un capítulo, el ancho
en el que parten sus títulos y los trozos de otro aspecto dentro de una cabecera."""
import io
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from statistics import median

import pymupdf
from PIL import Image, ImageChops

from .reference import LOOK, SHEET, band_picture

SAMPLES = 12  # separadores que se miden


def _plain(html):
    from lnc.motor.convert.markup import _unhtml
    return " ".join(_unhtml(html).split())


class Marks:
    """Parte de reference_pdf._Reader: usa sus páginas, sus medidas y su _heading."""

    def measure_break(self):
        """El separador de escena más repetido: su texto o su dibujo, y lo que lo separa de los párrafos."""
        groups = defaultdict(list)
        for block in self.book.blocks if self.book else ():
            if block.kind == "break" and block.rect and (block.image or _plain(block.html)):
                x0, y0, x1, y1 = block.rect
                groups[_plain(block.html) or round((x1 - x0) / max(1, y1 - y0), 1)].append(block)
        if not groups or not self.sides:
            return {}
        blocks = max(groups.values(), key=len)[:SAMPLES]
        lines, before, after = [], [], []
        for block in blocks:
            page = self.lines_of(block.page - 1)
            x0, y0, x1, y1 = block.rect
            mine = [ln for ln in page if y0 - 1 <= (ln.rect.y0 + ln.rect.y1) / 2 <= y1 + 1 and ln.rect.x0 < x1 and ln.rect.x1 > x0]
            lines += mine if not block.image else []
            for ln in mine:
                ln.used = "break"
            text = [ln for ln in page if ln.used in ("", "p") and ln.props["size"] == self.sample.props["size"]]
            above = max((ln.y for ln in text if ln.y < y0 + 1), default=None)
            below = min((ln.y for ln in text if ln.y > y1), default=None)
            rise, fall = self.body_box
            if above is not None and y0 - above < 6 * self.leading:
                before.append((above + fall, block, mine))
            if below is not None and below - y1 < 6 * self.leading:
                after.append((below - rise, block, mine))
        if blocks[0].image:
            picture = band_picture(blocks[0].image)
            if not picture:
                return {}
            row = {"image": picture, "height": median(b.rect[3] - b.rect[1] for b in blocks), "align": self.side_of(blocks[0].rect)}
            top, bottom = (lambda block, _: block.rect[1]), (lambda block, _: block.rect[3])
        elif lines:
            row = self._heading(lines) | {"text": _plain(blocks[0].html)}
            rise, fall = self.box(row)
            top, bottom = (lambda _, mine: mine[0].y - rise if mine else None), (lambda _, mine: mine[-1].y + fall if mine else None)
        else:
            return {}
        for key, found, edge, sign in (("space_before", before, top, 1), ("space_after", after, bottom, -1)):
            gaps = [sign * (edge(block, mine) - y) for y, block, mine in found if edge(block, mine) is not None]
            row[key] = max(0, median(gaps)) if gaps else self.leading
        return {"break": row}

    def measure_initial(self):
        """La letra grande con la que empieza el primer párrafo de los capítulos."""
        from lnc.motor.typeset.tight import faces_of, pick
        size, found, placed = self.sample.props["size"], [], []  # placed: (hueco tras la letra, sangría de la primera línea, lo que baja)
        starts = 0
        for number, name in self.titles:
            last = (number + name)[-1]
            page = [ln for ln in self.pages[last.page] if ln.y > last.y and ln.used != "h1"]
            first = min((ln for ln in page if ln.used == "p"), key=lambda ln: ln.y, default=None)
            if not first:
                continue
            starts += 1
            text, look = first.spans[0]
            if look["size"] > 1.3 * size and 0 < sum(c.isalnum() for c in text) < 3:
                found.append((look, 1))
                continue
            # la capitular baja: una letra más grande delante de una línea de más abajo, junto a ella o suelta
            drop = next((ln for ln in page if ln.spans[0][1]["size"] > 1.6 * size and len(ln.spans[0][0].strip("«“\"¿¡— ")) == 1
                         and -1 < ln.y - first.y < 6 * self.leading and ln.rect.x0 < first.rect.x0), None)
            if drop:
                look = drop.spans[0][1]
                rows = sorted((ln for ln in page if ln.used == "p" and ln.y > first.y - 1 and any(c[1] == size for c in ln.chars)), key=lambda ln: ln.y)
                starts_at = [next(c[3] for c in ln.chars if c[1] == size) for ln in rows]
                beside = next((n for n, x in enumerate(starts_at) if x < min(starts_at[:2]) - 1), len(rows))  # las que se apartan de ella
                found.append((look, min(max(beside, 1 + round((drop.y - first.y) / self.leading)), 9)))
                second = min((ln for ln in page if ln.y > first.y + 1 and ln.chars[0][1] == size), key=lambda ln: ln.y, default=first)
                face = pick(faces_of(look["family"]), look["bold"], look["italic"])
                wide = face and face.width(drop.spans[0][0].strip())
                placed.append((second.rect.x0 - drop.rect.x0 - wide * look["size"] if wide else 3, first.rect.x0 - second.rect.x0, drop.y - first.y))
        if not found or len(found) * 2 < starts:
            return {}
        look, lines = Counter((tuple(sorted((k, v) for k, v in look.items() if k in LOOK or k == "size")), n)
                              for look, n in found).most_common(1)[0][0]
        return {"cap": dict(look) | {"lines": lines} | (
            {key: max(0, median(row[n] for row in placed)) for n, key in enumerate(("gap", "indent", "fall"))} if placed and lines > 1 else {})}

    def shapes(self, n):
        """[(rectángulo, qué es)] de las imágenes y los dibujos visibles de una página."""
        page = self.doc[n]
        out = [(pymupdf.Rect(i["bbox"]) & page.rect, i["digest"]) for i in page.get_image_info(hashes=True)]
        for drawing in page.get_drawings():
            color = drawing["fill"] or drawing["color"]
            if color and min(color) < .97:
                out.append((drawing["rect"] & page.rect, color))
        return [(rect, look) for rect, look in out if max(rect.width, rect.height) > 4]

    def shading(self, lines):
        """{"background"} de unas líneas escritas sobre una franja de color que las abarca."""
        found = Counter()
        for page in {ln.page for ln in lines}:
            fills = [(d["rect"], d["fill"]) for d in self.doc[page].get_drawings()
                     if d["fill"] and min(d["fill"]) < .97 and d["rect"].height < .3 * self.height]
            for ln in lines:
                if ln.page == page:
                    middle = (ln.rect.y0 + ln.rect.y1) / 2
                    found[next((fill for rect, fill in reversed(fills) if rect.y0 < middle < rect.y1 and rect.x0 < ln.rect.x0 + 2
                                and rect.x1 > ln.rect.x1 - .5 * ln.props["size"] and rect.height > .6 * ln.props["size"]), None)] += 1
        color = found.most_common(1)[0][0] if found else None
        return {"background": "#" + "".join(f"{round(c * 255):02x}" for c in color)} if color else {}

    def measure_ornament(self, ref):
        """El dibujo o la raya que acompaña a los títulos, encima o debajo, siempre igual."""
        found = defaultdict(list)  # (encima, ancho, alto) -> [(página, rectángulo, hueco antes, hueco después)]
        if "h1" not in ref:
            return {}
        size = {key: ref[key]["leading"] * ref[key]["size"] for key in ("h1", "name") if key in ref}
        for number, name in self.titles:
            first, last = number[0], (number + name)[-1]
            rows = self.pages[first.page]
            above, below = self.box(ref["h1"])[0], self.box(ref["name" if name and "name" in ref else "h1"])[1]
            following = min((ln for ln in rows if ln.used in ("p", "h2") and ln.y > last.y), key=lambda ln: ln.y, default=None)
            end = following.y - self.body_box[0] if following else last.y + 8 * size["h1"]
            shapes = [rect for rect, look in self.shapes(first.page) if rect.height < .3 * self.height
                      and not any(rect.y0 < (ln.rect.y0 + ln.rect.y1) / 2 < rect.y1 for ln in number + name)]  # no su sombreado
            shapes += [ln.rect for ln in rows if not ln.used and self.top is not None and ln.y > self.top]
            for over, low, high in ((True, (self.top or 0) - 2, first.rect.y0), (False, last.y + .3 * last.props["size"], end)):
                union = pymupdf.Rect()
                for rect in shapes:
                    if low <= rect.y0 and (rect.y0 + rect.y1) / 2 <= high:
                        union |= pymupdf.Rect(rect.x0, rect.y0, rect.x1, max(rect.y1, rect.y0 + .5))
                if union.is_empty:
                    continue
                gaps = ((union.y0 - (self.top or 0), first.y - above - union.y1) if over else
                        (union.y0 - last.y - below, end - union.y1))
                found[over, round(union.width / 12), round(union.height / 6)].append((first.page, union, *gaps))
        if not found:
            return {}
        (over, *_), hits = max(found.items(), key=lambda item: len(item[1]))
        if len(hits) * 2 < len(self.titles):
            return {}
        page, rect, *_ = hits[0]
        area = pymupdf.Rect(rect.x0 - .5, rect.y0 - .5, rect.x1 + .5, rect.y1 + .5) & self.doc[page].rect
        scale = min(1200 / area.width, 390 / area.height, 6)
        drawn = self.doc[page].get_pixmap(clip=area, matrix=pymupdf.Matrix(scale, scale), alpha=False)
        picture = band_picture(_on_nothing(drawn))
        if not picture:
            return {}
        before, after = (max(0, median(hit[k] for hit in hits)) for k in (2, 3))
        ref["h1"]["space_before" if over else "space_after"] = after if over else before
        return {"ornament": {"image": picture, "height": drawn.height / scale, "align": self.side_of(rect), "above": over,
                             "space_before": before, "space_after": after}}

    def measure_sheets(self):
        """El fondo de la hoja: un color, un marco, una marca de agua; el de los principios de capítulo puede ser otro."""
        seen, texts = defaultdict(set), {n: [ln.rect for ln in lines] for n, lines in self.pages.items()}
        counts = {}
        for n in self.pages:
            shapes = self.shapes(n)
            counts[n] = len(shapes)
            for rect, look in shapes:
                wide, tall = rect.width > .5 * self.width, rect.height > .5 * self.height
                # una ilustración no lleva el texto encima
                under = sum(rect.contains(r) for r in texts[n]) >= .5 * len(texts[n])
                if tall and (under and wide or not wide and rect.width < .12 * self.width):
                    seen[look, *(round(v / 6) for v in rect)].add(n)
        openings = {n for n in self.pages if n in self.openings}
        rest = self.pages.keys() - openings
        kept = {}
        for name, pages in (("page", {n for n in rest if n % 2 == 0}), ("even_page", {n for n in rest if n % 2}), ("opening_page", openings)):
            keys = {key for key, where in seen.items() if len(where & pages) >= max(min(2, len(pages)), .6 * len(pages))}
            if pages and keys:
                kept[name] = keys, min((n for n in pages if all(n in seen[key] for key in keys)), key=counts.get, default=None)
        for name in ("even_page", "opening_page"):
            if name in kept and kept[name][0] == kept.get("page", ({}, 0))[0]:
                del kept[name]
        from .reference_pdf import textless
        for name, (_, n) in kept.items():
            if n is not None and (image := textless(self.doc[n], self.doc[n].rect, *SHEET)):
                self.sheets[name] = {"image": image}
        for name in ("page", "even_page"):
            if name in self.sheets and openings and "opening_page" not in self.sheets and not any(
                    seen[key] & openings for key in kept[name][0]):
                self.sheets[name]["opening"] = False
        return self.sheets

    def title_inset(self, titles, align):
        """Lo que un título deja libre a los lados: parte antes de llenar la columna si su estilo lleva sangrías. titles: las líneas de
        cada uno."""
        _, x0, x1 = self.sides[0]
        widest, bounds = 0, []
        for lines in titles:
            widest = max([widest, *(ln.rect.width for ln in lines)])
            for line, below in zip(lines, lines[1:]):
                word = len(below.text.split(" ")[0])
                gap = next((b[3] - a[3] for a, b in zip(line.chars, line.chars[1:]) if a[2] == " "), .25 * line.props["size"])
                end = below.chars[word][3] if word < len(below.chars) else below.rect.x1
                bounds.append(line.rect.width + gap + end - below.rect.x0)
        if not bounds or not widest + .5 < min(bounds) < x1 - x0 - 1:
            return {}
        free = x1 - x0 - (widest + min(bounds)) / 2
        return {"left": {"inset_right": free}, "right": {"inset_left": free}}.get(align, {"inset_left": free / 2, "inset_right": free / 2})


def _on_nothing(pix):
    """El dibujo en PNG sin el color del papel que lo rodea: detrás puede haber un fondo de hoja."""
    im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    paper = Counter(im.getpixel((x, y)) for x in range(im.width) for y in (0, im.height - 1)).most_common(1)[0][0]
    far = ImageChops.difference(im, Image.new("RGB", im.size, paper)).split()
    im.putalpha(ImageChops.lighter(ImageChops.lighter(far[0], far[1]), far[2]).point(lambda v: min(255, max(0, v - 6) * 6)))
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def line_runs(line, text):
    """Los trozos de otro aspecto de una cabecera, [{"n": letras de text, negrita, color…}], o [] si es toda igual."""
    looks = [{key: look.get(key) for key in (*LOOK, "size")} for part, look in line.spans for _ in part]
    shown = "".join(part for part, _ in line.spans)
    used = [look for look, char in zip(looks, shown) if not char.isspace()]
    if not used or all(look == used[0] for look in used):
        return []
    # cada letra del texto con campos («{page}») toma el aspecto de la que tenía en la página
    owner = [None] * len(text)
    for tag, i0, i1, j0, j1 in SequenceMatcher(None, shown, text, autojunk=False).get_opcodes():
        for j in range(j0, j1):
            if i1 > i0:
                owner[j] = looks[min(i0 + (j - j0 if tag == "equal" else 0), i1 - 1)]
    runs, last = [], next((look for look in owner if look), used[0])
    for char, look in zip(text, owner):
        last = last if look is None or char.isspace() else look
        if runs and {k: v for k, v in runs[-1].items() if k != "n"} == last:
            runs[-1]["n"] += 1
        else:
            runs.append({"n": 1, **last})
    # un campo no se parte
    at, starts = 0, set()
    for run in runs:
        starts.add(at)
        at += run["n"]
    if any("{" in text[:s] and text[:s].rfind("{") > text[:s].rfind("}") for s in starts):
        return []
    return runs if 1 < len(runs) <= 8 else []

