"""Exportación a Word (.docx), texto (.txt), Markdown (.md) y página web (.html): puerta al motor lnc.motor.export.

Se importa al usarlo: ese motor lee módulos de este paquete, que al cargarse aún no están."""


def write_docx(book, chapters, out_path, removed=(), typography=False, replacements=(), breaks=(), progress=None,
               alts=None, include_cover=False, template=None, pdf_options=None):
    """Exporta el libro como documento Word editable (ver export.write_docx)."""
    from lnc.motor import export
    return export.write_docx(book, chapters, out_path, removed, typography, replacements, breaks, progress, alts,
                             include_cover, template, pdf_options)


def write_text(book, chapters, out_path, markdown=False, removed=(), typography=False, replacements=(), breaks=(),
               progress=None, alts=None, export_images=False):
    """Exporta el libro a texto plano o Markdown (ver export.write_text)."""
    from lnc.motor import export
    return export.write_text(book, chapters, out_path, markdown, removed, typography, replacements, breaks, progress,
                             alts, export_images)


def write_html(book, chapters, out_path, **options):
    """Exporta el libro como página web en un solo archivo (ver export.write_html)."""
    from lnc.motor import export
    return export.write_html(book, chapters, out_path, **options)
