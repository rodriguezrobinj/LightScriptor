"""PDF maquetado: lo escribe el motor de lnc/motor/typeset; aquí siguen los nombres con los que se pide desde convert."""

from lnc.motor.typeset.chrome import full_page_images as _full_page_images
from lnc.motor.typeset.composer import ILLUSTRATION_SHARE
from lnc.motor.typeset.pdf_compat import write_pdf
from lnc.motor.typeset.spec import MODEL_SIZE, PDF_NOTES, PDF_SIZES, PageGeometry, RunningHeaderSpec, TypesetOptions, has_paper

__all__ = ["ILLUSTRATION_SHARE", "MODEL_SIZE", "PDF_NOTES", "PDF_SIZES", "PageGeometry", "RunningHeaderSpec", "TypesetOptions",
           "_full_page_images", "has_paper", "write_pdf"]
