"""Paginado en dos pasadas: la primera decide qué va en cada página; la segunda las pinta, ya con los números."""

import io
from dataclasses import dataclass, field

import pymupdf

from lnc.motor.design.reference import contents_look
from lnc.motor.design.template import clean_template
from .reference import band_for, chapter_mark, draw_bands, has_number

from . import chrome
from .composer import resolve
from .footnotes import MAX_SHARE, NOTE_GAP, RULE_GAP, RULE_SHARE, allot
from .layout import OWN_ID, Redraw, lay_out

FOOT_ZONE = 0.85  # un subtítulo más abajo de esta parte de la caja pasa a la página siguiente
LAST_LINES = 3    # las que lleva al menos la última página de un capítulo
KEEP_PAGES = 400  # desde aquí, el dibujo de cada sección se suelta al paginarla y se rehace al pintarla: un ómnibus pedía 2 GB


@dataclass
class Band:
    """Franja de una tira en una página: de y0 a y1, con su borde de arriba en top puntos bajo el de la caja."""
    segment: object
    y0: float
    y1: float
    top: float
    first: int  # átomos que lleva
    last: int


@dataclass
class PageMeta:
    kind: str                  # text, image, blank o notes
    section: object = None
    chapter_title: str = ""
    is_chapter_first: bool = False
    footnotes: list = field(default_factory=list)  # [NotePart]
    bands: list = field(default_factory=list)
    picture: bytes = b""
    picture_block_id: int | None = None

    @property
    def is_blank(self):
        return self.kind == "blank"


@dataclass
class PageMap:
    """Lo que sabe la primera pasada: páginas (la 1 es la primera) y dónde quedó cada ancla del libro."""
    pages: list
    places: dict  # (archivo, ancla) -> (página, altura en la página); el ancla "" es el principio del archivo
    redraws: dict = field(default_factory=dict)  # id de sección -> Redraw, si se soltaron sus dibujos

    def find(self, target):
        """(página, altura) de (archivo, ancla), o la del archivo si el ancla no quedó en ninguna; None sin él."""
        return self.places.get(target) or self.places.get((target[0], ""))


class Paginator:
    """Primera pasada."""

    def __init__(self, document, options):
        self.document, self.options = document, options
        self.geometry = options.geometry
        self.em, box = self.geometry.fontsize, self.geometry.box(1)
        self.width, self.height = box.width, box.height
        self.pages, self.places = [], {}
        self.waiting = []    # notas por colocar: (clave, segmento, primera línea)
        self.pictures = []   # ilustraciones por colocar: ((n.º de tira, altura) de lo que las sigue, Picture)
        self.placed = set()  # notas ya llamadas
        self.note_segments = {}

    def run(self, progress=lambda share: None):
        sections, redraws = self.document.sections, {}
        for n, section in enumerate(sections):
            progress(n / len(sections))
            segments, flow = self.section(section), section.flow
            if len(self.pages) > KEEP_PAGES:
                redraws[id(section)] = again = Redraw(segments, flow.html, flow.css, self.document.archive, self.width, self.em)
                again.release()
        return PageMap(self.pages, self.places, redraws)

    def section(self, section):
        """Coloca section en sus páginas. Devuelve sus tramos."""
        opens = section.kind == "chapter" and section.starts
        if opens and self.options.chapter_start == "recto" and len(self.pages) % 2:  # tocaría una par
            self.pages.append(PageMeta("blank"))
        self.places[section.file, ""] = len(self.pages) + 1, 0
        sink = True  # el primer texto conserva su margen de arriba: el título de capítulo baja en la página
        fresh, flow = opens, section.flow
        segments = lay_out(flow.html, flow.css, self.document.archive, self.width, self.em, self.height, flow.kinds,
                           flow.readings, flow.block_ids)
        end = len(segments), 0
        self.pictures = [(item.position(segments), item) for item in section.pictures]
        for n, segment in enumerate(segments):
            if segment.atoms:
                self.call_notes(section.file, segment)
                self.show(section, (n, segment.atoms[0].y0), fresh)
                self.flow(section, segment, n, sink, fresh)
                sink = fresh = False
        self.flush(section)
        self.show(section, end, fresh)
        return segments

    def show(self, section, place, fresh=False):
        """Las ilustraciones que van antes de place, cada una en su página. El texto no se corta en ellas: llena la suya y
        la ilustración va detrás (cortarlo dejaba páginas casi vacías). Tampoco parten una nota que aún sigue."""
        while self.pictures and not self.waiting and self.pictures[0][0] <= place:
            item = self.pictures.pop(0)[1]
            if chrome.picture_size(item.data):  # una imagen dañada no deja una página en blanco
                self.pages.append(PageMeta("image", section, section.title, fresh, picture=item.data,
                                           picture_block_id=item.block_index))
                for anchor in item.anchors:
                    self.places.setdefault((section.file, anchor), (len(self.pages), 0))

    def call_notes(self, file, segment):
        """Apunta en cada átomo las notas a las que llama."""
        if not self.document.notes:
            return
        for href, rect in segment.links:
            key = resolve(file, href)
            if key in self.document.notes:
                middle = rect.y1 - 0.3 * rect.height  # una llamada va alta: su pie es el que está en la línea
                atom = min(segment.atoms, key=lambda a: max(a.y0 - middle, middle - a.y1, 0))
                atom.notes.append(key)

    def note(self, key):
        if key not in self.note_segments:
            note = self.document.notes[key]
            segments = lay_out(note.html, note.css, self.document.archive, self.width, self.em, self.height,
                               note.kinds, note.readings)
            self.note_segments[key] = segments[0]
        return self.note_segments[key]

    def new_notes(self, atoms):
        keys = dict.fromkeys(key for atom in atoms for key in atom.notes if key not in self.placed)
        return [(key, self.note(key), 0) for key in keys if self.note(key).atoms]

    def flush(self, section):
        """Las notas que no cupieron, en páginas suyas antes de lo siguiente."""
        while self.waiting:
            page = PageMeta("notes", section, section.title)
            self.pages.append(page)
            self.put_notes(page, self.height)

    def put_notes(self, page, room):
        parts, rest, _ = allot(self.waiting, room, self.em)
        if not parts and room >= self.height:  # líneas muy altas (imágenes): se parte por donde se pueda
            parts, rest, _ = allot(self.waiting, room, self.em, 1)
        if not parts and room >= self.height:  # una línea más alta que la página: se pone igual, o no acabaría nunca
            key, segment, first = self.waiting[0]
            parts, rest, _ = allot([(key, segment, first)], float("inf"), self.em)
            rest += self.waiting[1:]
        page.footnotes, self.waiting = parts, rest

    def flow(self, section, segment, n, sink, fresh):
        atoms, i = segment.atoms, 0
        while i < len(atoms):
            page = PageMeta("text", section, section.title, fresh)
            self.pages.append(page)
            fresh = False
            start = min(0, atoms[0].y0) if sink and not i else atoms[i].y0
            frame = atoms[i].frame
            top = frame.inner0 - frame.y0 if frame and i > frame.first else 0  # el borde de arriba, repetido
            k = self.fit(atoms, i, start, top)
            if k < len(atoms) - 1:
                k = self.tidy(atoms, i, k, start)
                if 0 < (short := LAST_LINES - (len(atoms) - 1 - k)) < k - i - LAST_LINES:  # la última página, con una línea sola
                    k = self.tidy(atoms, i, k - short, start)
            body = top + atoms[k].y1 - start + self.tail(atoms, k)
            self.waiting += self.new_notes(atoms[i:k + 1])
            self.placed.update(key for atom in atoms[i:k + 1] for key in atom.notes)
            if self.waiting:
                self.put_notes(page, self.height - body)
            page.bands.append(Band(segment, start, atoms[k].y1, top, i, k))
            self.settle(section.file, segment, page.bands[-1], atoms[i - 1].y1 if i else float("-inf"),
                        k == len(atoms) - 1)
            i = k + 1
            if i < len(atoms):
                self.show(section, (n, atoms[i].y0))

    @staticmethod
    def tail(atoms, k):
        """Lo que ocupa cerrar el recuadro que sigue en la página siguiente."""
        frame = atoms[k].frame
        return frame.y1 - frame.inner1 if frame and k < frame.last else 0

    def fit(self, atoms, i, start, top):
        """El último átomo que cabe en la página que empieza en i, con las notas a las que llama."""
        best = None
        # Lo que quedó de una nota larga sigue aquí: sin guardarle sitio, el texto la iría aplazando página tras página
        held = allot(self.waiting, MAX_SHARE * self.height, self.em)[2]
        for k in range(i, len(atoms)):
            body = top + atoms[k].y1 - start
            if body + held > self.height + 0.5:
                break
            waiting = self.waiting + self.new_notes(atoms[i:k + 1])
            if waiting:
                _, rest, _ = allot(waiting, self.height - body - self.tail(atoms, k), self.em)
                if any(first == 0 for _, _, first in rest):  # una nota empieza siempre en la página de su llamada
                    break
            if body + self.tail(atoms, k) <= self.height + 0.5:
                best = k
        return i if best is None else best

    def tidy(self, atoms, i, k, start):
        """k retrocedido para no dejar un subtítulo colgado ni una línea suelta de un párrafo (viuda o huérfana)."""
        end = k
        while k >= i:
            last, following = atoms[k], atoms[k + 1]
            head = next((n for n in range(k, i, -1) if atoms[n].kind == "head"), None)
            if head is not None and (k - head < self.options.keep_subtitles_lines
                                     or atoms[head].y0 - start > FOOT_ZONE * self.height):
                k = head - 1
            elif last.para >= 0 and last.para == following.para and (last.line == 0 or following.line == last.count - 1):
                k -= 1
            else:
                return k
        return end  # todo lo de la página va junto: se queda como cabía

    def settle(self, file, segment, band, previous, ends):
        """Apunta la página y la altura de las anclas de la franja."""
        number = len(self.pages)
        box = self.geometry.box(number)
        for ident, y in segment.anchors.items():
            if previous < y and (y <= band.y1 or ends) and not ident.startswith(OWN_ID) and (file, ident) not in self.places:
                self.places[file, ident] = number, box.y0 + band.top + max(y - band.y0, 0)


class Assembler:
    """Segunda pasada: pinta las páginas, añade ilustraciones, enlaces, marcadores y propiedades."""

    def __init__(self, document, options, page_map):
        self.document, self.options, self.map = document, options, page_map
        self.reference = clean_template(options.template).get("reference", {})
        self.geometry, self.em = options.geometry, options.geometry.fontsize
        self.painter = chrome.Painter(document.archive, self.em)
        self.redrawn = None  # el Redraw de la sección que se pinta: las páginas van en orden, y al dejarla se suelta
        self.links = []  # (página desde 0, Rect, destino o dirección)

    def run(self, progress=lambda share: None):
        """El pymupdf.Document acabado, sin guardar."""
        pages, stream = self.map.pages, io.BytesIO()
        sheet = pymupdf.Rect(0, 0, self.geometry.width, self.geometry.height)
        drawn = [n for n, page in enumerate(pages) if page.kind != "image"]
        if drawn:
            writer = pymupdf.DocumentWriter(stream)
            for n in drawn:
                progress(0.8 * n / len(pages))
                device = writer.begin_page(sheet)
                self.paint(device, pages[n], n + 1)
                writer.end_page()
            writer.close()
            pdf = pymupdf.open("pdf", stream.getvalue())
        else:
            pdf = pymupdf.open()
        bleed = self.geometry.bleed_pt
        for n, page in enumerate(pages):  # en orden: cada una cae en su sitio definitivo
            if page.kind == "image":
                same = self.geometry.mirror_margins or bleed
                chrome.picture_page(pdf, n, page.picture, sheet.width, chrome.picture_height(page.picture, sheet, same), bleed)
        if self.reference:
            cache = {}
            count, number, label = 0, None, ""
            for n in drawn:
                if pages[n].is_chapter_first:
                    count += 1
                    number, label = chapter_mark(pages[n].chapter_title, count)
                if not pages[n].is_blank:
                    words = dict(self.document.details, chapter_number=number, chapter_label=label, chapter=pages[n].chapter_title, page=n + 1, pages=len(pdf))
                    draw_bands(pdf[n], self.reference, self.geometry.box(n + 1), words, cache, pages[n].is_chapter_first)
        if bleed:
            chrome.add_bleed(pdf, bleed)
        if not len(pdf):
            pdf.new_page(width=sheet.width, height=sheet.height)
        self.link(pdf)
        progress(0.9)
        chrome.restore_small_caps(pdf)
        chrome.trim_fonts(pdf)
        self.outline(pdf)
        words = self.document.details
        pdf.set_metadata({"title": words["title"], "author": words["author"], "subject": words["series"],
                          "keywords": words["subjects"], "creator": "LightScriptor", "producer": "LightScriptor"})
        return pdf

    def redraw(self, section):
        """Los dibujos de section, si se soltaron al paginarla."""
        now = self.map.redraws.get(id(section))
        if now is self.redrawn:
            return
        if self.redrawn:
            self.redrawn.release()
        if now:
            now.draw()
        self.redrawn = now

    def paint(self, device, page, folio):
        if page.is_blank:
            return
        self.redraw(page.section)
        first = page.is_chapter_first
        spec, box = self.options.header, self.geometry.box(folio)
        css = page.section.flow.css
        opening = page.is_chapter_first and spec.suppress_on_chapter_start
        if (spec.enabled and page.section.kind in ("chapter", "back") and not opening
                and not band_for(self.reference, "header", folio, first)):
            words = {**self.document.details, "chapter": page.chapter_title}
            chrome.header(self.painter, device, spec, box, self.em, folio, css, words)
        lift = self.reference.get("h1", {}).get("lift", 0) if first else 0  # el modelo sube la página de sus títulos
        text = box - (0, lift, 0, lift)
        for band in page.bands:
            self.band(device, band, text, css, page.section.file, folio)
            if page.section.kind == "contents":
                self.contents(device, page.section, band, text, css, folio)
        self.notes(device, page, box, folio)
        # Pie de página personalizado cuando el usuario lo configura
        if spec.footer_template and not band_for(self.reference, "footer", folio):
            words = {**self.document.details, "chapter": page.chapter_title, "page": folio, "pages": len(self.map.pages)}
            try:
                ftext = " ".join(spec.footer_template.format(**words).split())
            except (KeyError, ValueError):
                ftext = spec.footer_template
            if ftext:
                fsize = chrome.FOLIO_SCALE * self.em
                fbase = self.geometry.height - (self.geometry.height - box.y1) / 2 + 0.5 * self.em
                ftext = self.painter.fitted(ftext, css, fsize, box.width * 0.75)
                align = "left" if spec.folio_position == "bottom-outer" and folio % 2 else "right" if spec.folio_position == "bottom-outer" else "center"
                fx = box.x0 if align == "left" else box.x1 if align == "right" else (box.x0 + box.x1) / 2
                if spec.folio_position == "bottom-center":
                    fbase -= 1.15 * fsize
                self.painter.write(device, ftext, css, fsize, fx, fbase, align)
        # un modelo con sus páginas medidas y sin número tampoco lo lleva aquí
        custom_folio = (spec.folio_position == "none" or has_number(self.reference, folio)
                        or band_for(self.reference, "footer", folio) or "top" in self.reference.get("p", {}))
        if not custom_folio and not (opening and spec.folio_position == "top-outer"):
            x, base, align = chrome.folio_place(spec, box, self.em, self.geometry.height, folio)
            self.painter.write(device, str(folio), css, chrome.FOLIO_SCALE * self.em, x, base, align)

    def band(self, device, band, box, css, file, folio):
        """La franja, con el recuadro que se parte en ella cerrado por arriba y por abajo con su propio borde."""
        segment, atoms = band.segment, band.segment.atoms
        first, last, y = atoms[band.first], atoms[band.last], box.y0 + band.top
        above = below = self.em
        if band.first:
            above = min(self.em, max(band.y0 - atoms[band.first - 1].y1, 0) / 2)
        if band.last < len(atoms) - 1:
            below = min(self.em, max(atoms[band.last + 1].y0 - band.y1, 0) / 2)
        if band.top:  # viene de la página anterior
            frame, above = first.frame, 0
            segment.draw(device, box.x0, y - band.top, frame.y0, frame.inner0, above=1, text=False)
        if last.frame and band.last < last.frame.last:
            frame, below = last.frame, 0
            segment.draw(device, box.x0, y + band.y1 - band.y0, frame.inner1, frame.y1, below=1, text=False)
        cut = segment.cut(band.first, band.last)
        if cut:  # la línea anterior pisa a la primera: sin esto, sus tildes salían cortadas
            above, below = max(above, .25 * self.em), max(below, .25 * self.em)
        segment.draw(device, box.x0, y, band.y0, band.y1, above, below, cut=cut)
        self.over(device, segment, band.y0, band.y1, box.x0, y - band.y0, css, cut)
        self.gather(file, segment, band.y0, band.y1, box.x0, y - band.y0, folio, cut)

    @staticmethod
    def lift(segment, rect, y0, y1, cut):
        """Lo que sube algo que va en la franja, o None si va en otra."""
        if cut:
            return (cut.rise(rect) or 0) if cut.lo <= segment.base(rect) < cut.hi else None
        return 0 if y0 <= (rect.y0 + rect.y1) / 2 < y1 else None

    def over(self, device, segment, y0, y1, dx, dy, css, cut=None):
        """Las lecturas del furigana, sobre su palabra."""
        for reading, rect, color in segment.readings:
            if (up := self.lift(segment, rect, y0, y1, cut)) is not None:
                size = 0.5 * rect.height
                self.painter.write(device, reading, css, size, dx + (rect.x0 + rect.x1) / 2,
                                   dy - up + rect.y0 - 0.12 * size, "center", color=f"#{color:06x}")

    def gather(self, file, segment, y0, y1, dx, dy, folio, cut=None):
        """Los enlaces de la franja, con su sitio en la página; se ponen cuando el PDF está escrito."""
        for href, rect in segment.links:
            if (up := self.lift(segment, rect, y0, y1, cut)) is not None:
                target = resolve(file, href)
                if target or href.lower().startswith(("http://", "https://", "mailto:")):
                    self.links.append((folio - 1, rect + (dx, dy - up, dx, dy - up), target or href))

    def notes(self, device, page, box, folio):
        """Las notas de la página, apoyadas en el pie de la caja, bajo su filete."""
        parts = page.footnotes
        if not parts:
            return
        gap = NOTE_GAP * self.em
        y = box.y1 - sum(part.height for part in parts) - gap * (len(parts) - 1)
        self.painter.rule(device, box.x0, box.x0 + RULE_SHARE * box.width, y - 0.45 * RULE_GAP * self.em)
        for part in parts:
            atoms = part.segment.atoms
            y0, y1 = atoms[part.first].y0, atoms[part.last].y1
            file, _ = part.key
            if part.first == 0:  # la llamada lleva a la línea de su nota
                self.map.places[part.key] = folio, y
            part.segment.draw(device, box.x0, y, y0, y1, 0.1 * self.em, 0.1 * self.em)
            self.over(device, part.segment, y0, y1, box.x0, y - y0, self.document.notes[part.key].css)
            self.gather(file, part.segment, y0, y1, box.x0, y - y0, folio)
            y += part.height + gap

    def contents(self, device, section, band, box, css, folio):
        """Números de página y puntos guía de «Contenido». El enlace de cada título llega hasta su número."""
        segment, shift = band.segment, box.y0 + band.top - band.y0
        widest = str(len(self.map.pages))
        grid = None
        row = self.reference.get("toc", {})  # en gris solo sin un modelo que imitar
        look = {"color": "inherit", "more": "; " + contents_look(self.reference).replace('"', "'")} if "p" in self.reference else {}
        for n, (href, rect) in enumerate(segment.links):
            after = segment.links[n + 1] if n + 1 < len(segment.links) else None
            target = resolve(section.file, href)
            if not band.y0 <= (rect.y0 + rect.y1) / 2 < band.y1 or not target:
                continue
            if after and (after[0] == href or abs(after[1].y0 - rect.y0) < 1):
                continue  # el título sigue en la línea siguiente, u otro detrás en la misma
            place = self.map.find(target)
            line = next((ln for ln in segment.lines if ln.y0 <= (rect.y0 + rect.y1) / 2 <= ln.y1), None)
            if not place or not line:
                continue
            base = line.base + shift
            self.painter.write(device, str(place[0]), css, line.size, box.x1, base, "right", **look)
            if grid is None:  # de la letra del primer título: un subtítulo, más pequeño, sigue la misma rejilla
                _, number = self.painter.text(widest, css, line.size, **look)
                grid = box.x1 - (number.x1 - number.x0) - 0.4 * line.size, line.size
            chrome.leaders(self.painter, device, css, grid[1], box.x0 + line.x1, grid[0], base, **(look if row else {}))
            self.links.append((folio - 1, pymupdf.Rect(box.x0 + rect.x1, rect.y0 + shift, box.x1, rect.y1 + shift),
                               target))

    def link(self, pdf):
        """Pone los enlaces. El sitio de cada destino se busca ahora: una nota se pinta después que su llamada."""
        by_page = {}
        for number, rect, target in self.links:
            by_page.setdefault(number, []).append((rect, target))
        for number, links in by_page.items():
            page = pdf[number]
            for rect, target in links:
                if isinstance(target, str):
                    page.insert_link({"kind": pymupdf.LINK_URI, "from": rect, "uri": target})
                elif place := self.map.find(target):
                    page.insert_link({"kind": pymupdf.LINK_GOTO, "from": rect, "page": min(place[0], len(pdf)) - 1,
                                      "to": pymupdf.Point(0, max(place[1] - self.em, 0))})

    def outline(self, pdf):
        entries, level = [], 0
        for depth, title, file, anchor in self.document.toc:
            place = self.map.find((file, anchor))
            if place:
                level = min(depth, level + 1)  # el primero es de nivel 1 y ninguno baja dos de golpe
                entries.append([level, title, min(place[0], len(pdf)),
                                {"kind": pymupdf.LINK_GOTO, "to": pymupdf.Point(0, max(place[1] - self.em, 0))}])
        pdf.set_toc(entries)


def build_pdf(document, options, progress=lambda share: None):
    """El PDF del documento, sin guardar, y el PageMap con el que se pintó."""
    page_map = Paginator(document, options).run(lambda share: progress(0.5 * share))
    return Assembler(document, options, page_map).run(lambda share: progress(0.5 + 0.5 * share)), page_map
