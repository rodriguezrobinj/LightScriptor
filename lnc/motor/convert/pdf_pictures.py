"""Extracción y clasificación de ilustraciones, adornos y dibujos de una página PDF."""

import collections
from dataclasses import dataclass

import pymupdf

from .images import _jpeg, _rgb
from .pdf_headings import BAND, KEYWORDS
from .pdf_lines import laid


class _ReadingSpace:
    """Filas y bandas en puntos desde el origen del CropBox, antes del giro de presentación."""

    def __init__(self, page):
        self.page = page
        self.rect = page.rect * page.derotation_matrix if page.rotation else page.rect

    def pixmap(self, clip, dpi, colorspace=None):
        # MuPDF recorta en la hoja girada. Deshacemos el giro al pintar para que el OCR lea en horizontal.
        extra = {"colorspace": colorspace} if colorspace is not None else {}
        if not self.page.rotation:
            return self.page.get_pixmap(dpi=dpi, clip=clip, alpha=False, **extra)
        matrix = self.page.derotation_matrix * pymupdf.Matrix(dpi / 72, dpi / 72)
        pix = self.page.get_pixmap(matrix=matrix, clip=clip * self.page.rotation_matrix, alpha=False, **extra)
        pix.set_dpi(dpi, dpi)
        return pix


def _image_info(page, digests, infos=None):
    """Imágenes dibujadas en la página, con su xref y el bbox en coordenadas de la página girada.
    La xref sale del tamaño en píxeles y los bits por componente, que no obligan a decodificar. Si dos imágenes
    de la página coinciden en eso (tiras de Re Zero 8), de la huella MD5, como get_image_info(xrefs=True):
    decodificarlas todas era un tercio del análisis de Kage 6. digests (xref -> huella) vale para todo el PDF.
    infos: page.get_image_info(), ya pedido al leer el texto de la página."""
    if infos is not None and not infos:
        return []
    sizes = collections.defaultdict(list)
    for xref, _, width, height, bpc, *_ in page.get_images():
        sizes[(width, height, bpc)].append(xref)
    if all(len(xrefs) == 1 for xrefs in sizes.values()):
        # shortcut: una imagen incrustada en el contenido (sin xref) del mismo tamaño que otra de la página
        # tomaría su xref; con huella saldría 0. No se ha visto en ningún PDF.
        return [dict(info, bbox=tuple(_shown(page, info)),
                     xref=sizes.get((info["width"], info["height"], info["bpc"]), [0])[0])
                for info in (page.get_image_info() if infos is None else infos)]
    # El número de bloque identifica la aparición, incluso si dos imágenes comparten caja.
    hashed = page.get_image_info(hashes=True)
    if infos is not None:
        wanted = {info["number"] for info in infos}
        hashed = [info for info in hashed if info["number"] in wanted]
    by_digest = {}
    for xref, *_ in page.get_images():
        if xref not in digests:
            digests[xref] = pymupdf.Pixmap(page.parent, xref).digest
        by_digest[digests[xref]] = xref
    return [dict(info, bbox=tuple(_shown(page, info)), xref=by_digest.get(info["digest"], 0))
            for info in hashed]


def _shown(page, info):
    """bbox de una imagen tal como se ve: get_image_info lo da sin girar y page.rect va girado (Re Zero 8)."""
    return pymupdf.Rect(info["bbox"]) * page.rotation_matrix


class _ImageClips(pymupdf.mupdf.FzDevice2):
    """Lee los recortes activos sin rasterizar. MuPDF da el bbox entero en get_image_info()."""

    def __init__(self):
        super().__init__()
        self.boxes = collections.defaultdict(collections.deque)
        self.shapes = []
        self.use_virtual_fill_image()
        self.use_virtual_fill_image_mask()
        self.use_virtual_clip_path()
        self.use_virtual_pop_clip()

    def clip_path(self, ctx, path, even_odd, ctm, scissor):
        if not pymupdf.mupdf.ll_fz_path_is_rect(path, ctm):
            self.shapes.append(self.m_internal.container_len)

    def pop_clip(self, ctx):
        if self.shapes and self.shapes[-1] > self.m_internal.container_len:
            self.shapes.pop()

    def fill_image(self, ctx, image, ctm, alpha, params):
        matrix = pymupdf.Matrix(ctm.a, ctm.b, ctm.c, ctm.d, ctm.e, ctm.f)
        box = pymupdf.Rect(0, 0, 1, 1) * matrix
        clip = self.fz_device_current_scissor()  # sin .internal(): apunta dentro de un objeto ya soltado, y en Linux daba cajas vacías
        self.boxes[self.key(box)].append((pymupdf.Rect(clip.x0, clip.y0, clip.x1, clip.y1), bool(self.shapes)))

    def fill_image_mask(self, ctx, image, ctm, colorspace, color, alpha, params):
        self.fill_image(ctx, image, ctm, alpha, params)

    @staticmethod
    def key(box):
        return tuple(round(v, 2) for v in box)


@dataclass
class _Picture:
    box: pymupdf.Rect
    xrefs: frozenset
    raw_xref: int
    repeated: bool
    share: float


def _touching_strips(a, b):
    # Re Zero 7–8: la junta puede solaparse un poco por el redondeo; los otros dos bordes se alinean.
    return ((min(abs(a.y1 - b.y0), abs(b.y1 - a.y0)) < 2 and abs(a.x0 - b.x0) < 2 and abs(a.x1 - b.x1) < 2)
            or (min(abs(a.x1 - b.x0), abs(b.x1 - a.x0)) < 2 and abs(a.y0 - b.y0) < 2 and abs(a.y1 - b.y1) < 2))


def _images(page, infos, uses):
    """Regiones visibles, de mayor a menor. Junta las tiras antes de medirlas (Re Zero 7–8)."""
    area, pictures = abs(page.rect), []
    if not any(abs(pymupdf.Rect(info["bbox"]) & page.rect) >= 0.002 * area for info in infos):
        return pictures  # en páginas de prosa solo hay glifos y adornos
    device = _ImageClips()
    mupdf = pymupdf.mupdf
    mupdf.fz_run_page_contents(page.this, device, mupdf.FzMatrix(), mupdf.FzCookie())
    for info in infos:
        original = pymupdf.Rect(info["bbox"])
        clips = device.boxes.get(device.key(original))
        clip, shaped = clips.popleft() if clips else (page.rect, False)
        shown = original & page.rect
        box = shown & clip
        if box.is_empty:
            continue
        matrix = pymupdf.Matrix(*info["transform"]) * page.rotation_matrix
        rotated = matrix.a <= 0 or matrix.d <= 0 or abs(matrix.b) > 0.001 or abs(matrix.c) > 0.001
        xref = info["xref"]
        # Maryoku 5: el borde de la hoja corta menos de un píxel a 150 ppp. Se conserva la lámina sin la prosa.
        clipped = (shaped or any(abs(a - b) > 0.01 for a, b in zip(box, shown))
                   or any(abs(a - b) > 0.48 for a, b in zip(shown, original)))
        raw = xref if not (clipped or rotated) else 0
        repeated = uses.get(xref, 0) > 2
        xrefs = frozenset((xref,)) if xref else frozenset()
        while hit := next((p for p in pictures if p.repeated == repeated and _touching_strips(p.box, box)), None):
            pictures.remove(hit)
            box |= hit.box
            xrefs |= hit.xrefs
            raw = 0
        pictures.append(_Picture(box, xrefs, raw, repeated, abs(box) / area))
    return sorted(pictures, key=lambda p: -p.share)


def _image_coverage(page, boxes):
    """Área de las cajas, sin sumar dos veces un solape de la sobrecubierta de Eminence 7."""
    if len(boxes) < 2:
        return abs(boxes[0]) / abs(page.rect) if boxes else 0
    edges = sorted({x for box in boxes for x in (box.x0, box.x1)})
    area = 0
    for left, right in zip(edges, edges[1:]):
        end = height = 0
        for y0, y1 in sorted((b.y0, b.y1) for b in boxes if b.x0 < right and b.x1 > left):
            height += max(0, y1 - max(y0, end))
            end = max(end, y1)
        area += (right - left) * height
    return area / abs(page.rect)


def _covered_width(row, boxes):
    """Ancho de la línea que tapan las cajas a su altura, sin sumar dos veces un solape."""
    end, width = row.x0, 0
    for box in sorted((b for b in boxes if b.y0 <= row.y <= b.y1), key=lambda b: b.x0):
        width += max(0, min(row.x1, box.x1) - max(end, box.x0))
        end = max(end, box.x1)
    return width


def _scene_pictures(doc, pages, page_infos, digests):
    """Las xref de las imágenes que separan escenas en medio de alguna página: también lo hacen al pie o arriba (Kage 6,
    pág. 42; Strange Grief 2, pág. 183). No la que va en el mismo sitio en una de cada cuatro páginas: cabecera o pie."""
    streams, known, places, count = {}, set(), collections.Counter(), 0
    for page, rows, infos in zip(doc, pages, page_infos):
        if not rows:
            continue
        count += 1
        height, first = page.rect.height, min(r.y for r in rows)
        if not any(info["bbox"][3] - info["bbox"][1] < 0.1 * height for info in infos):
            continue
        infos = _image_info(page, digests, infos)
        small = [info for info in infos if info["xref"] and info["bbox"][3] - info["bbox"][1] < 0.1 * height]
        for info in small:  # la misma imagen puede ir incrustada en cada página con otra xref
            if info["xref"] not in streams:
                streams[info["xref"]] = info["width"], info["height"], doc.xref_stream_raw(info["xref"])
        places.update({(streams[info["xref"]], *map(round, info["bbox"][:2])) for info in small})
        known |= {streams[info["xref"]] for y, info in _ornaments(page, rows, infos)
                  if info["xref"] and y > first and BAND * height < y < (1 - BAND) * height}
    known -= {stream for (stream, *_), n in places.items() if n >= max(2, count / 4)}
    return {xref for xref, stream in streams.items() if stream in known}


def _ornaments(page, rows, infos, before=(), known=()):
    """Posición vertical de los adornos que hacen de separador de escena (Kage, Nageki): imágenes
    pequeñas, centradas, con texto debajo y solas en su altura; con texto encima, fuera de los márgenes. before:
    los bbox de las imágenes de la página anterior. known: _scene_pictures, que valen también en los márgenes."""
    width, height = page.rect.width, page.rect.height
    found = []
    for info in infos:
        x0, y0, x1, y1 = info["bbox"]
        scene = info["xref"] in known
        below = [r for r in rows if r.y > y1]
        # The World's Strongest Witch 86 y 144, Nageki, Megami, Kage: la escena cambia con la página y el adorno la
        # abre, sin texto encima. No lo es: lo que sigue a un título (decoración del capítulo), la misma imagen en
        # el mismo sitio de la página anterior (cabecera), una imagen ancha (título hecho imagen de Mitsuha, logo
        # de J-Novel: los adornos son de ancho/alto ≤ 1,22) ni otra con una imagen entre ella y el texto
        first = min(below, key=lambda r: r.y) if below else None
        top = (first and not first.heading and not any(r.y < y0 for r in rows) and (scene or x1 - x0 <= 1.5 * (y1 - y0))
               # (el sombreado del texto, dibujado detrás de su primera línea, no está entre los dos: Nageki 6, pág. 386)
               and not any(other is not info and y1 - 1 <= other["bbox"][1] < first.y
                           and not (other.get("drawn") and other["bbox"][3] >= first.y
                                    and other["bbox"][0] < first.x1 and first.x0 < other["bbox"][2]) for other in infos)
               and (scene or not any(all(abs(a - b) < 1 for a, b in zip(info["bbox"], box)) for box in before)))
        above = max((r for r in rows if r.y < y0), key=lambda r: r.y, default=None)
        # Eminence 7: el adorno puede cerrar la página (la escena sigue en la siguiente, pág. 58); la raya justo
        # bajo un título («Afterword», pág. 246) o pegada bajo su línea (el enlace de los créditos de Re Zero 6)
        # es su subrayado. Una calavera de 23 pt pegada a la línea de arriba no lo es (The Dirty Way 1 y 2: 35 perdidas)
        underline = above and (above.heading or y0 - above.y < 0.5 * above.size and y1 - y0 < above.size)
        # Mitsuha 4, pág. 190: «Ilustrador», título dorado hecho imagen, ancho. Los adornos son grises o negros
        title = x1 - x0 >= 2.5 * (y1 - y0) and info["xref"] and _colorful(page.parent, info["xref"])
        if (x1 - x0 < 0.3 * width and y1 - y0 < 0.1 * height and abs((x0 + x1) / 2 - width / 2) < 0.15 * width
                and not title
                and (top or above and not underline and (scene or BAND * height < (y0 + y1) / 2 < (1 - BAND) * height))
                # The World's Strongest Witch: la flecha de «Lv. 2 → Lv. 3» y el ♡ o ♪ al final de una línea corta son
                # imágenes en la línea (una línea base cruza su altura); la línea que empieza justo debajo de un adorno
                # (Kage 5, pág. 99) no cuenta
                and not any(y0 < r.y < y1 + 0.3 * r.size for r in rows)):
            found.append(((y0 + y1) / 2, info))
    return sorted(found, key=lambda f: f[0])  # [(posición vertical, info)], de arriba abajo


def _drawn(page, drawings=None):
    """Dibujos de trazos de la página agrupados en cajas, como las imágenes de _image_info ({"bbox", "xref": 0}):
    Eminence 7 dibuja su separador de escena (dos barras y una raya) sin imagen ni texto. El fondo de página
    no cuenta. drawings: page.get_drawings(), compartido con _frames."""
    drawings = page.get_drawings() if drawings is None else drawings
    if len(drawings) > 300:
        # shortcut: agrupar es cuadrático (2000 trazos, 22 s); una página así es una ilustración vectorial, no
        # un separador. Si un PDF dibuja su separador en una página tan cargada, agrupar con una rejilla
        return []
    boxes = []
    for d in drawings:
        r = pymupdf.Rect(d["rect"]) + (-1, -1, 1, 1)  # una línea recta no tiene alto: sin margen no se toca con nada
        if abs(r) > 0.05 * abs(page.rect):
            continue
        while hit := next((b for b in boxes if b.intersects(r)), None):
            boxes.remove(hit)
            r |= hit
        boxes.append(r)
    return [{"bbox": tuple(b), "xref": 0, "drawn": True} for b in boxes]


def _colorful(doc, xref):
    """¿Imagen de color? Media de saturación de la tinta (lo que no es fondo claro): los adornos-separador
    medidos van de 0 a 9 (negros o grises); el título dorado «Ilustrador» de Mitsuha 4, 183."""
    try:
        pix = _rgb(pymupdf.Pixmap(doc, xref), alpha=False)
    except Exception:
        return False
    if pix.n != 3:  # en gris: sin color
        return False
    pix = pymupdf.Pixmap(pix, 40, 40, None)  # muestra pequeña: basta para el color
    data = pix.samples
    ink = [data[i:i + 3] for i in range(0, len(data), 3) if min(data[i:i + 3]) < 230]
    return bool(ink) and sum(max(p) - min(p) for p in ink) / len(ink) > 60


def _ornament_image(doc, page, info):
    """La imagen de un adorno-separador, por si se quiere el original: la incrustada o, si va dibujado, su dibujo."""
    if info["xref"]:
        return _extract(doc, info["xref"])
    return page.get_pixmap(dpi=200, clip=info["bbox"], alpha=True).tobytes("png") if info.get("drawn") else b""


def _with_mask(pix, mask):
    """Aplica una máscara de transparencia. PyMuPDF a veces entrega la imagen con un canal alfa
    opaco y la forma en la máscara aparte: ese alfa se descarta y manda la máscara."""
    if pix.alpha:
        pix = pymupdf.Pixmap(pix, 0)
    return pymupdf.Pixmap(pix, mask)


def _extract(doc, xref):
    """Imagen incrustada tal como está en el PDF, sin el texto que tenga encima. Con transparencia
    (logos), en PNG para conservarla: sin el canal alfa, un logo negro con la forma en la
    transparencia quedaría como un rectángulo negro. Sin transparencia, en JPEG."""
    pix = pymupdf.Pixmap(doc, xref)
    smask = doc.extract_image(xref).get("smask")
    if smask:  # la forma está en la máscara: se aplica siempre, aunque la imagen ya traiga un alfa
        mask = pymupdf.Pixmap(doc, smask)
        if (mask.width, mask.height) == (pix.width, pix.height):
            pix = _with_mask(pix, mask)
    pix = _rgb(pix)
    if pix.alpha:
        return pix.tobytes("png")
    return _jpeg(pix, 85)


SHARE = 0.15  # parte de la hoja desde la que una imagen es una ilustración; por debajo suele ser un adorno o un logo
SCAN_SHARE = 0.02  # las de un escaneo ya las eligió el OCR por su tamaño, fuera del texto (pdf_ocr._drawings)


def _letterheads(small):
    """De los dibujos pequeños de un escaneo [(caja, bloque)], los que salen en tres hojas o más en el mismo sitio: un membrete o
    un sello, no una ilustración. Cada hoja tiene su propia foto, así que se comparan en pequeño."""
    seen = []  # [(caja, muestra, bloques)]
    for box, block in small:
        look = pymupdf.Pixmap(pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.Pixmap(block.image)), 12, 12, None).samples
        for other, sample, blocks in seen:
            if (max(abs(a - b) for a, b in zip(box, other)) < 9 and len(sample) == len(look)
                    and sum(abs(a - b) for a, b in zip(look, sample)) < 14 * len(look)):
                blocks.append(block)
                break
        else:
            seen.append((box, look, [block]))
    return [b for *_, blocks in seen if len(blocks) > 2 for b in blocks]


def _illustration(page, images, rows, least=SHARE):
    """Ilustraciones entre líneas (Re Zero 7–8) y la que lleva prosa encima (Maryoku 5). least: la parte de la hoja mínima."""
    figures, overlay = [], None
    for picture in images:
        if picture.share < least:
            break
        if picture.repeated:
            continue
        # las líneas van en la hoja sin girar; picture.box, en la página como se ve
        box = picture.box * page.derotation_matrix if page.rotation else picture.box
        # Fichas de personajes de Leadale: el texto va al lado, no encima. Con una línea pegada debajo, el párrafo
        # rodea la imagen y ponerla ahí lo partiría
        wrapped = any(0.65 * r.size <= r.y - box.y1 < 2.5 * r.size for r in rows)
        overlap = next((r for r in rows if box.y0 + 0.3 * r.size < r.y < box.y1 + 0.65 * r.size
                        and (wrapped or r.x1 > box.x0 + r.size and r.x0 < box.x1 - r.size)), None)
        if overlap:
            # Re Zero 6: el margen blanco de la última tira llega hasta la prosa. El blanco separa la figura.
            top = overlap.y - overlap.size
            band = pymupdf.Rect(box.x0, top - 2, box.x1, top) * page.rotation_matrix
            if top > box.y0 + box.height * 0.8 and min(page.get_pixmap(clip=band, colorspace=pymupdf.csGRAY).samples) >= 245:
                picture.box = pymupdf.Rect(box.x0, box.y0, box.x1, top) * page.rotation_matrix
                picture.raw_xref = 0
            else:
                if picture is images[0] and picture.share >= 0.5:
                    overlay = picture  # la prosa sigue abierta al cambiar de página
                continue
        # Las piezas superpuestas de la sobrecubierta de Eminence 7 no son ilustraciones sueltas.
        if any(other is not picture and not other.repeated and abs(other.box & picture.box) > 0.1 * abs(picture.box)
               for other in images):
            continue
        figures.append(picture)
    return sorted(figures, key=lambda p: p.box.y1), overlay


def _hidden(page, title):
    """La ilustración se dibuja encima del título (rectángulo title): en el PDF solo se ve ella. Debajo de la letra es
    un fondo. Con texto invisible, no: es la capa de OCR de una página escaneada, que ya es su imagen."""
    title, seen = pymupdf.Rect(title), True
    for kind, box in page.get_bboxlog():
        shared = abs(pymupdf.Rect(box) & title)
        if kind == "ignore-text" and shared:
            return False
        if "text" in kind and shared:
            seen = True
        elif kind == "fill-image" and shared > 0.9 * abs(title):
            seen = False
    return not seen


def _caption(row, box, right):
    """Pie corto y próximo al borde de la ilustración, centrado o en cursiva."""
    # Re Zero 7: una línea que llena la caja de prosa puede parecer centrada bajo una ilustración ancha.
    full_line = right - row.x1 < 0.5 * row.size and row.x1 - row.x0 > 0.65 * box.width
    if (row.starts or KEYWORDS.match(row.text) or len(row.text) > 90 or full_line
            or not 0 < row.y - box.y1 < 2.2 * row.size):
        return None
    centered = abs((row.x0 + row.x1 - box.x0 - box.x1) / 2) < 0.06 * box.width
    if row.x0 >= box.x0 - row.size and row.x1 <= box.x1 + row.size and (centered or row.italic):
        return "center" if centered else ""
    return None


def _picture_image(doc, page, picture):
    if picture.raw_xref:
        return _extract(doc, picture.raw_xref)
    return _render(page, clip=picture.box)


def _render(page, crop=False, clip=None, images=None):
    """La página como JPEG. Con crop, solo la zona de la ilustración: rara vez llega al borde exacto
    de la página (medido: 0,2 a 2,8 pt) y el blanco del papel se veía como un marco. El recorte entra
    1 pt para no dejar píxeles a medias con el blanco."""
    if crop:
        art = pymupdf.Rect()
        for info in page.get_image_info():
            art |= _shown(page, info) & page.rect
        if abs(art) >= 0.5 * abs(page.rect):
            clip = art + (1, 1, -1, -1)
            if images is not None:
                visible = pymupdf.Rect()
                for picture in images:
                    visible |= picture.box
                clip &= visible  # Strange Grief 8: el margen de 1 pt ya quita el recorte del borde
    if page.number in laid(page):  # texto en vertical: la hoja está acostada, y la ilustración con ella
        return _jpeg(page.get_pixmap(matrix=pymupdf.Matrix(150 / 72, 150 / 72).prerotate(90), clip=clip), 85)
    return _jpeg(page.get_pixmap(dpi=150, clip=clip), 85)
