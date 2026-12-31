"""La nota de un aspecto de la comparación."""
from dataclasses import dataclass


@dataclass
class Score:
    """value: 0-100, o None si no se puede medir (y reason dice por qué). coverage: qué parte del libro se midió."""
    name: str
    value: float | None
    formula: str
    coverage: float = 0.0
    confidence: str = ""
    reason: str = ""
