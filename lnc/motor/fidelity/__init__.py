"""Fidelidad entre dos PDF, el original y el resultado. Empareja las páginas por su contenido, no por su número, y separa lo
comprobado (texto extraído, imágenes, hoja) de lo estimado (aspecto, desplazamiento)."""
from .audit import audit  # noqa: F401
from .export import export  # noqa: F401
from .ink import (VIEWS, Look, difference, displacement, look, moved_back, raster, similarity, view)  # noqa: F401
from .model import (CATEGORIES, LEVELS, MODES, STATUS, STRICT, TOLERANT, Finding, Page, Report, by_severity, grade)  # noqa: F401
from .scores import overall, scores, shown  # noqa: F401
