"""write_pdf: la función con la que la app y la línea de comandos piden el PDF maquetado."""

import os
import tempfile

from lnc.motor.convert.fonts import embedded_fonts_summary
from lnc.motor.convert.storage import partial_path
from lnc.util import registro

from .composer import compose
from .paginate import build_pdf
from .spec import TypesetOptions


@registro.timed
def write_pdf(book, chapters, out_path, size="A5", progress=None, **options):
    """PDF maquetado del libro al tamaño de PDF_SIZES, con las opciones de write_epub y las suyas
    (TypesetOptions.from_options): running_headers, mirror_margins, chapter_start ("any", "recto") y footnote_mode
    ("page", "chapter", "end"). Lleva marcadores, enlaces, título y autor en las propiedades y número de página, y
    cada ilustración ocupa una página entera. Se escribe en partial_path(out_path) y se renombra.
    progress(hechos, 100). Devuelve los avisos: fuentes de los estilos que faltan en el equipo, las que prohíben
    incrustarse y las del equipo que lleva dentro, con su peso."""
    options = TypesetOptions.from_options(size, **options)
    step = (lambda share: progress(int(share), 100)) if progress else (lambda share: None)
    # ignore_cleanup_errors: el antivirus aún lee el EPUB de paso recién escrito y Windows no deja borrarlo; no es
    # motivo para perder el PDF (lo que quede lo borra la limpieza de lnepub-*)
    with tempfile.TemporaryDirectory(prefix="lnepub-pdf-", ignore_cleanup_errors=True) as folder:
        document = compose(book, chapters, options, folder, lambda share: step(40 * share))
    pdf, _ = build_pdf(document, options, lambda share: step(40 + 55 * share))
    partial = partial_path(out_path)
    try:
        pdf.save(partial, garbage=3, deflate=True)
        pdf.close()
        os.replace(partial, out_path)
    except Exception:
        if os.path.exists(partial):
            os.remove(partial)
        raise
    step(100)
    warnings = [f"No se encontró la fuente «{family}» en el equipo: el PDF lleva otra en su lugar."
                for family in document.missing]
    warnings += [f"La fuente «{family}» no permite ir dentro de un PDF: lleva otra en su lugar."
                 for family in sorted(set(document.locked.values()), key=str.casefold)]
    warnings += [f"Falta la hoja de estilos «{sheet}», que pide «{file}»: el PDF sale sin ella."
                 for sheet, file in document.absent.items()]
    note, _ = embedded_fonts_summary(document.fonts)
    return warnings + ([note.replace("EPUB", "PDF")] if note else [])
