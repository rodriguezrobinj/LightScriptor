"""Comparación de textos largos: la usan la fidelidad de PDF, la de varios formatos y la alineación bilingüe. elements y
report se importan aparte: dependen de convert, y fidelity no debe arrastrarlo."""
from .sequence import Change, changes, equal_runs, tokens  # noqa: F401
