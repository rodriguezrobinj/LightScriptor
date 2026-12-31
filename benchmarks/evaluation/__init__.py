"""Familias de casos por motor. Cada módulo genera la respuesta conocida, llama al motor y compara."""
from importlib import import_module

MODULES = ("pdf", "paragraphs", "chapters", "ocr", "translation", "grammar", "typeset", "epub", "artwork", "recovery", "integrity", "endurance",
           "conversion")


def load():
    from pathlib import Path
    for name in MODULES:
        if (Path(__file__).parent / f"{name}.py").exists():
            import_module(f"benchmarks.evaluation.{name}")
