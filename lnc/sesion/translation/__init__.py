"""La traducción de un libro sin ventana: su base de datos (store), su copia junto al libro (exchange), el servicio que
comparten las ventanas (service), los trabajos (jobs), los envíos aplazados (remote) y la cola de una serie (series_queue)."""
from . import remote, series_queue
from .exchange import NewerFile, memory_index, path, read, remember_series, series_memory, unapplied
from .jobs import Job, dated, examples, ids_of, plan_for, resume
from .series_queue import close_all
from .service import Translation, View, flush, open_book
from .store import Busy, Newer
