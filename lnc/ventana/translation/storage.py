"""Traducciones guardadas y memoria compartida por serie. Viven en la sesión (lnc.sesion.translation.exchange), que no usa
ventanas; este es el nombre con el que las conocen el editor y las pruebas."""
import json  # noqa: F401  (las pruebas simulan aquí un archivo bloqueado)

from lnc.sesion.translation.exchange import (DAMAGED, EMPTY, _memory_path, _read_file, memory_index, path, read,  # noqa: F401
                                             remember_series, series_memory)
