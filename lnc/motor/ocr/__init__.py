"""OCR de escaneados por zonas: idiomas (languages), preparación de la imagen (prepare), zonas y orden de lectura (layout), lectura
con su confianza (reading), página reescrita para el conversor (compose), correcciones guardadas (corrections) y medida (measure)."""
from .corrections import Corrections, clean_page, clean_settings, settings_key
from .languages import LANGUAGES, OcrError, missing, models_for
from .measure import error_rates
from .reading import DOUBT, read_page, read_zone, text_of

__all__ = ["DOUBT", "LANGUAGES", "Corrections", "OcrError", "clean_page", "clean_settings", "error_rates", "missing", "models_for", "read_page",
           "read_zone", "settings_key", "text_of"]
