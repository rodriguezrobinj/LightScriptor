"""Medidas y opciones de la maquetación: tamaños de página, márgenes, cabeceras, notas y apertura de capítulo."""

from dataclasses import dataclass, field, fields, replace

import pymupdf

from lnc.motor.design.template import clean_template

FOOTNOTE_MODES = ("page", "chapter", "end")
FOLIO_POSITIONS = ("bottom-center", "bottom-outer", "top-outer", "none")
FOLIO_LABELS = {
    "Automático": "",
    "Abajo al centro": "bottom-center",
    "Abajo al exterior": "bottom-outer",
    "Arriba al exterior": "top-outer",
    "Sin numeración": "none",
}
ORIENTATIONS = ("Vertical", "Horizontal")
CHAPTER_STARTS = ("any", "recto")
# Dónde van las notas, en la ventana -> footnote_mode
PDF_NOTES = {"Como en el EPUB": "", "Al pie de la página": "page", "Al final del capítulo": "chapter",
             "Al final del libro": "end"}

MM_TO_PT = 72.0 / 25.4
MODEL_SIZE = "Como el modelo"  # el papel del PDF o el Word importado en la plantilla; sin él, A5
CUSTOM_SIZE = "Personalizado"
# Nombre en la ventana -> (ancho, alto, letra) en puntos
PDF_SIZES = {
    "A5": (420, 595, 10.5),
    "A6": (298, 420, 8.5),
    "B5": (499, 709, 11.0),
    "B6 (novela ligera)": (363, 516, 9.5),  # 128 × 182 mm
    "Bunkobon": (298, 420, 8.5),            # 105 × 148 mm
    "5×8″": (360, 576, 10),
    "e-reader 6″": (300, 400, 9),
    "A4": (595, 842, 12),
    CUSTOM_SIZE: (420, 595, 10.5),
    MODEL_SIZE: (420, 595, 10.5),
}


def validate_geometry(width_pt, height_pt, margins, binding_pt=0.0):
    """Valida dimensiones y márgenes (arriba, abajo, interior, exterior) en puntos.

    Devuelve (ok, mensaje_en_español, corrección_sugerida_en_mm).
    """
    top, bottom, inner, outer = margins
    eff_inner = inner + max(0.0, float(binding_pt))
    if width_pt < 100 or height_pt < 120 or width_pt > 2000 or height_pt > 3000:
        return (False,
                "El tamaño de papel está fuera del rango admitido (entre 36×43 mm y 700×1050 mm).",
                {"pdf_width_mm": max(50, min(500, round(width_pt / MM_TO_PT))),
                 "pdf_height_mm": max(70, min(700, round(height_pt / MM_TO_PT)))})
    if any(m < 0 for m in (top, bottom, inner, outer)) or binding_pt < 0:
        return (False, "Los márgenes y la encuadernación no pueden ser negativos.",
                {"pdf_margin_top_mm": max(0.0, round(top / MM_TO_PT, 1)),
                 "pdf_margin_bottom_mm": max(0.0, round(bottom / MM_TO_PT, 1)),
                 "pdf_margin_inner_mm": max(0.0, round(inner / MM_TO_PT, 1)),
                 "pdf_margin_outer_mm": max(0.0, round(outer / MM_TO_PT, 1)),
                 "pdf_binding_mm": max(0.0, round(binding_pt / MM_TO_PT, 1))})
    usable_w = width_pt - eff_inner - outer
    usable_h = height_pt - top - bottom
    if usable_w < 72.0 or usable_h < 72.0:
        max_h_mm = round(max(5.0, (width_pt - 90.0) / 2.2 / MM_TO_PT), 1)
        max_v_mm = round(max(5.0, (height_pt - 90.0) / 2.2 / MM_TO_PT), 1)
        return (False,
                f"Los márgenes y la encuadernación eliminan el área útil de texto ({usable_w / MM_TO_PT:.0f} × "
                f"{usable_h / MM_TO_PT:.0f} mm disponibles; se requieren al menos 25 × 25 mm).",
                {"pdf_margin_top_mm": min(round(top / MM_TO_PT, 1), max_v_mm),
                 "pdf_margin_bottom_mm": min(round(bottom / MM_TO_PT, 1), max_v_mm),
                 "pdf_margin_inner_mm": min(round(inner / MM_TO_PT, 1), max_h_mm),
                 "pdf_margin_outer_mm": min(round(outer / MM_TO_PT, 1), max_h_mm),
                 "pdf_binding_mm": 0.0})
    return True, "", {}


def has_paper(template):
    """¿La plantilla trae un papel medido, para «Como el modelo»?"""
    return "paper_width" in clean_template(template).get("reference", {}).get("p", {})


@dataclass(frozen=True)
class PageGeometry:
    """Página en puntos. margins: (arriba, abajo, interior, exterior); sin espejo, el interior va a la izquierda."""
    width: float
    height: float
    margins: tuple
    mirror_margins: bool = False
    bleed_pt: float = 0
    fontsize: float = 10.5
    line_height: float | None = None  # None: el del estilo del libro

    @classmethod
    def for_size(cls, size, mirror=False, header=False, bleed_pt=0):
        """Geometría de un tamaño de PDF_SIZES. Con espejo, el interior gana sitio para la encuadernación; con
        cabecera corriente, el margen de arriba."""
        width, height, em = PDF_SIZES[size]
        side = 2 * em + 0.04 * (width - 4 * em)
        inner, outer = (side * 1.35, side * 0.85) if mirror else (side, side)
        return cls(width, height, ((4.2 if header else 3) * em, 4 * em, inner, outer), mirror, bleed_pt, em)

    def box(self, folio):
        """Caja del texto en la página número folio (la 1 es impar: a la derecha, con el lomo a su izquierda)."""
        top, bottom, inner, outer = self.margins
        left = outer if self.mirror_margins and folio % 2 == 0 else inner
        return pymupdf.Rect(left, top, left + self.width - inner - outer, self.height - bottom)


@dataclass(frozen=True)
class RunningHeaderSpec:
    """Cabecera corriente, pie de página y número de página. Valen {title}, {chapter}, {author} y {series}."""
    enabled: bool = False
    even_template: str = "{title}"
    odd_template: str = "{chapter}"
    suppress_on_chapter_start: bool = True
    suppress_on_images: bool = True
    rule: bool = False
    folio_position: str = "bottom-center"
    footer_template: str = ""


@dataclass(frozen=True)
class TypesetOptions:
    """Todo lo que decide el aspecto del PDF. Lo que es del libro (letra, estilo, recuadros…) llega a write_epub, que
    escribe su HTML; book guarda las demás opciones de write_epub."""
    geometry: PageGeometry
    header: RunningHeaderSpec = RunningHeaderSpec()
    footnote_mode: str = "chapter"
    chapter_start: str = "any"
    keep_subtitles_lines: int = 3
    font: str = ""
    heading_font: str = ""
    named_styles: list | None = None  # None: los del libro
    template: dict | None = None
    style: str = "Clásico"
    box_style: str = "Sencillo"
    separator_color: str = ""
    whole_words: bool = False
    hyphenate: bool = False
    book: dict = field(default_factory=dict)

    def __post_init__(self):
        for value, allowed in ((self.footnote_mode, FOOTNOTE_MODES), (self.chapter_start, CHAPTER_STARTS),
                               (self.header.folio_position, FOLIO_POSITIONS)):
            if value not in allowed:
                raise ValueError(f"{value!r} no es una de {allowed}")

    @classmethod
    def from_options(cls, size="A5", running_headers=False, mirror_margins=False, chapter_start="any",
                     footnote_mode="", geometry=None, header=None, keep_subtitles_lines=3,
                     orientation="Vertical", custom_width_mm=0.0, custom_height_mm=0.0,
                     margin_top_mm=0.0, margin_bottom_mm=0.0, margin_inner_mm=0.0, margin_outer_mm=0.0,
                     binding_mm=0.0, font_size_pt=0.0, line_height=0.0,
                     folio_position="", header_even="", header_odd="", footer_text="", **options):
        """Las opciones de write_pdf: las suyas y, en options, las de write_epub. Sin footnote_mode, las notas van
        como en el EPUB (endnotes). En un libro para imprimir el número va en la esquina de fuera."""
        resolved_folio = (folio_position if folio_position in FOLIO_POSITIONS
                          else ("bottom-outer" if mirror_margins else "bottom-center"))
        header = header or RunningHeaderSpec(
            enabled=bool(running_headers),
            even_template=str(header_even).strip() or "{title}",
            odd_template=str(header_odd).strip() or "{chapter}",
            folio_position=resolved_folio,
            footer_template=str(footer_text or "").strip(),
        )
        if geometry is None:
            size_key = size if size in PDF_SIZES else "A5"
            reference = clean_template(options.get("template")).get("reference", {})
            geometry = PageGeometry.for_size(size_key, bool(mirror_margins), header.enabled
                                             or header.folio_position == "top-outer" or "header" in reference
                                             or "even_header" in reference)
            if size_key == CUSTOM_SIZE and (custom_width_mm or custom_height_mm):
                geometry = replace(geometry, width=float(custom_width_mm) * MM_TO_PT,
                                   height=float(custom_height_mm) * MM_TO_PT)
            body_size = reference.get("p", {}).get("size")
            if body_size and 6 <= body_size <= 24:
                geometry = replace(geometry, fontsize=body_size)
            body = reference.get("p", {})
            if "left" in body and "right" in body:
                w, h = geometry.width, geometry.height
                original_w, original_h = body.get("paper_width", w), body.get("paper_height", h)
                if size_key == MODEL_SIZE or (size_key != CUSTOM_SIZE
                                              and abs(original_w / w - 1) < .025 and abs(original_h / h - 1) < .025):
                    w, h = original_w, original_h
                    geometry = replace(geometry, width=w, height=h)
                top, bottom, *_ = geometry.margins
                if "header" in reference:
                    top = max(top, h * .096)
                if "footer" in reference or "folio" in reference:
                    bottom = max(bottom, h * .095)
                if "top" in body and "bottom" in body:  # medidos: ya dejan sitio a sus franjas
                    top, bottom = body["top"] * h, body["bottom"] * h
                mirror = abs(body.get("even_left", body["left"]) - body["left"]) > .02
                geometry = replace(geometry, margins=(top, bottom, body["left"] * w, body["right"] * w),
                                   mirror_margins=mirror or geometry.mirror_margins)
            if str(orientation).lower().startswith("horiz") and geometry.width < geometry.height:
                geometry = replace(geometry, width=geometry.height, height=geometry.width)
            top, bottom, inner, outer = geometry.margins
            if margin_top_mm and margin_top_mm > 0:
                top = float(margin_top_mm) * MM_TO_PT
            if margin_bottom_mm and margin_bottom_mm > 0:
                bottom = float(margin_bottom_mm) * MM_TO_PT
            if margin_inner_mm and margin_inner_mm > 0:
                inner = float(margin_inner_mm) * MM_TO_PT
            if margin_outer_mm and margin_outer_mm > 0:
                outer = float(margin_outer_mm) * MM_TO_PT
            bind_pt = max(0.0, float(binding_mm or 0.0)) * MM_TO_PT
            eff_margins = (top, bottom, inner + bind_pt, outer)
            ok, msg, _ = validate_geometry(geometry.width, geometry.height, (top, bottom, inner, outer), bind_pt)
            if not ok:
                raise ValueError(msg)
            geometry = replace(geometry, margins=eff_margins)
            if font_size_pt and 6.0 <= float(font_size_pt) <= 24.0:
                geometry = replace(geometry, fontsize=float(font_size_pt))
            if line_height and 1.0 <= float(line_height) <= 3.0:
                geometry = replace(geometry, line_height=float(line_height))
        own = {f.name for f in fields(cls)} - {"book"}
        named = {k: options.pop(k) for k in list(options) if k in own}
        return cls(geometry=geometry, header=header, chapter_start=chapter_start,
                   footnote_mode=footnote_mode or ("end" if options.get("endnotes") else "chapter"),
                   keep_subtitles_lines=keep_subtitles_lines, book=options, **named)

    def epub_options(self):
        """Los argumentos de write_epub para el libro de paso del que sale el HTML."""
        # El PDF va siempre con HTML de EPUB 3 sin adaptar a un lector, y las ilustraciones a página las pone el motor.
        # Sin portada, empieza en el texto: la del título es para la biblioteca del lector
        forced = {"endnotes": self.footnote_mode == "end", "kepub": False, "epub2": False, "full_page": False,
                  "target": "epub3", "size_budget_mb": 0, "title_cover": False}
        return {**self.book, "font": self.font, "heading_font": self.heading_font, "template": self.template,
                "style": self.style, "box_style": self.box_style, "separator_color": self.separator_color,
                "whole_words": self.whole_words, "hyphenate": self.hyphenate, **forced}

    def styled(self, book):
        """El libro con los estilos con nombre pedidos aquí, si los hay."""
        return book if self.named_styles is None else replace(book, named_styles=self.named_styles)
