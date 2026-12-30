"""Maquetación editorial del PDF: páginas con cabeceras corrientes, márgenes espejo, notas al pie y folios.

spec (medidas y opciones) → composer (el libro en capítulos) → paginate (qué va en cada página y pintarlo), con
layout (medir y pintar HTML), footnotes y chrome (cabeceras, folios, ilustraciones). Sin Qt: corre en el proceso de
trabajo. pdf_compat.write_pdf es la entrada."""

import lnc.motor.convert  # noqa: F401  primero: convert re-exporta write_pdf, y a medio importar no la encontraría

from .chrome import PAGE_GRAY, full_page_images, picture_page
from .composer import ILLUSTRATION_SHARE, PDF_CSS, Flow, Picture, Section, TypesetDocument, compose
from .footnotes import allot, extract_notes
from .layout import Segment, lay_out
from .paginate import PageMap, PageMeta, build_pdf
from .pdf_compat import write_pdf
from .reference import unusable_fonts
from .spec import (
    CHAPTER_STARTS,
    CUSTOM_SIZE,
    FOLIO_LABELS,
    FOLIO_POSITIONS,
    FOOTNOTE_MODES,
    MM_TO_PT,
    MODEL_SIZE,
    ORIENTATIONS,
    PDF_NOTES,
    PDF_SIZES,
    PageGeometry,
    RunningHeaderSpec,
    TypesetOptions,
    has_paper,
    validate_geometry,
)

__all__ = [
    "CHAPTER_STARTS", "CUSTOM_SIZE", "FOLIO_LABELS", "FOLIO_POSITIONS", "FOOTNOTE_MODES", "Flow", "ILLUSTRATION_SHARE",
    "MM_TO_PT", "MODEL_SIZE", "ORIENTATIONS", "PAGE_GRAY", "PDF_CSS", "PDF_NOTES", "PDF_SIZES", "PageGeometry", "PageMap",
    "PageMeta", "Picture", "RunningHeaderSpec", "Section", "Segment", "TypesetDocument", "TypesetOptions", "allot",
    "build_pdf", "compose", "extract_notes", "full_page_images", "has_paper", "lay_out", "picture_page",
    "unusable_fonts", "validate_geometry", "write_pdf",
]
