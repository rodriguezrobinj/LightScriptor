"""Importa la apariencia de un PDF o de un Word como modelo, o la de los dos a la vez si son el mismo libro."""
from pathlib import Path

from .model_fonts import keep_fonts
from .reference import clean_reference, stage
from .reference_pdf import read_pdf
from .reference_word import read_word
from .word_pages import print_word


def _joined(ref, measured):
    """Lo que dicen los estilos del Word, con lo que se midió en sus páginas por encima."""
    for key, props in clean_reference(measured).items():
        original = ref.get(key, {})
        merged = original | props
        # Una columna sin desplazamientos tampoco demuestra que haya varios párrafos.
        if key == "p" and "indent" in original and not props.get("indent") and "space_after" not in props:
            merged["indent"] = original["indent"]
        if key in ("header", "footer", "even_header", "even_footer") and "{" in original.get("text", ""):
            merged["text"] = original["text"]
        if original.get("underline"):
            merged["underline"] = True
        ref[key] = merged
    for prefix in ("", "even_"):
        if "{page}" in ref.get(prefix + "footer", {}).get("text", ""):
            ref.pop(prefix + "folio", None)
    return ref


def read_model(path, companion=None, folder=None, progress=None):
    """(estilo, páginas de muestra: {"start", "even", "odd"}, desde 0, y el PDF donde están; sin páginas si el modelo es un Word que
    no se puede imprimir). folder: carpeta temporal para las páginas de un Word. progress(hecho, 100)."""
    path, pages = Path(path), {}
    kind = path.suffix.lower()
    if kind not in (".docx", ".pdf"):
        raise ValueError("Elige un PDF o un DOCX.")
    for file in filter(None, (path, companion)):  # antes de medir: con su letra a mano no se busca una parecida
        keep_fonts(file)
    word = path if kind == ".docx" else companion
    ref, labels = read_word(word) if word else ({}, None)
    printed = print_word(path, folder) if folder and kind == ".docx" else None
    if kind == ".pdf" or printed:
        try:
            # imprimir un Word es como la mitad del trabajo, y no dice por dónde va
            measured, pages = read_pdf(printed or path, labels, stage(progress, 50 if printed else 0, 100))
            ref, path = _joined(ref, measured), printed or path
        except (ValueError, OSError, RuntimeError):
            if not printed:
                raise
    ref = clean_reference(ref)
    if not ref:
        raise ValueError("No se encontró texto que medir en el documento. Si es un escaneo que no se lee bien, importa su Word.")
    return ref, pages, path


def import_reference(path, companion=None):
    return read_model(path, companion)[0]
