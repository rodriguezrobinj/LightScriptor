"""Un original y su traducción, de dos archivos distintos: qué párrafo va con cuál (align), el proyecto y sus cambios (project), lo que
conviene mirar (signals), lo ya traducido que se puede aprovechar (memory) y el intercambio con otros programas (xliff)."""
from .align import align
from .memory import Memory
from .project import APPROVED, LOCKED, NEW, PARA, REVIEWED, STATES, Pair, Project, Segment, read_side, side_of
from .signals import signals
from .xliff import read_xliff, write_xliff

__all__ = ["APPROVED", "LOCKED", "NEW", "PARA", "REVIEWED", "STATES", "Memory", "Pair", "Project", "Segment", "align", "read_side", "read_xliff", "side_of",
           "signals", "write_xliff"]
