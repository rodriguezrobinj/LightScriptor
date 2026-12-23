"""Re-exporta las tablas de plantillas y galería desde lnc.motor.design para mantener compatibilidad con convert."""

from lnc.motor.design.template import (
    ALIGN,
    BAND,
    BOXES,
    CHOICES,
    COLOR,
    LINE_HEIGHT,
    LINE_MARGIN,
    NOTES,
    NUMBER,
    OPENING,
    ORNAMENT,
    PARAGRAPH_GAP,
    SIZE,
    TEMPLATE_DEFAULTS,
    clean_template,
    template_css,
)
from lnc.motor.design.tokens import GALLERY

__all__ = [
    "ALIGN",
    "BAND",
    "BOXES",
    "CHOICES",
    "COLOR",
    "GALLERY",
    "LINE_HEIGHT",
    "LINE_MARGIN",
    "NOTES",
    "NUMBER",
    "OPENING",
    "ORNAMENT",
    "PARAGRAPH_GAP",
    "SIZE",
    "TEMPLATE_DEFAULTS",
    "clean_template",
    "template_css",
]
