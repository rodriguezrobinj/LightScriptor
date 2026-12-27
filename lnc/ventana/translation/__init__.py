"""Ventana «Traducir»: cada párrafo con su traducción, que se corrige, se pide a un motor o se revisa. Lo que se guarda y los
trabajos viven en lnc.sesion.translation; aquí está lo que se ve."""
from lnc.sesion.translation import close_all

from .deferred import queues_running
from .series_view import show_queue
from .storage import _memory_path, _read_file, memory_index, path, read, remember_series, series_memory
from .views import DONE_STATES, LANG_ROLE, MARKUP, WARN_ROLE, _Cards, _two_lines, lang_code
from .window import show
