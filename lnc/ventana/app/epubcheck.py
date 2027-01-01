"""Administra EPUBCheck y enseña sus resultados en la ventana."""

import os
import shutil
from lnc.motor import convert
from lnc.motor.epubcheck import (  # noqa: F401  (app los reexporta)
    EPUBCHECK_LEVELS, EPUBCHECK_SHA256, EPUBCHECK_URL, EPUBCHECK_VERSION, _download_epubcheck, _epubcheck, _epubcheck_digest,
    _epubcheck_jar, _epubcheck_messages)
from lnc.qt import qtk
from lnc.qt.qtk import button as _button, label as _label, messagebox, row as _row
from lnc.sesion.conversion import _clean_unused
from lnc.util import sidefiles
from lnc.ventana import unused
from pathlib import Path


class EpubCheckMixin:
    """Ofrece la validación de los EPUB generados."""

    def unused_dialog(self):
        unused.show(self)

    def reapply_unused(self, out, problems):
        """Limpia un EPUB guardado fuera del proceso de generación del libro."""
        if not self.unused_removed or Path(out).resolve() == Path(self.pdf).resolve():
            return problems
        try:
            if _clean_unused(out, self.unused_removed):
                rebuilt = [problem for problem in problems or ()
                           if problem.startswith("EPUB 2 no admite el HTML del EPUB original")]
                return rebuilt + convert.check_epub(out)
        except unused.READ_ERRORS:
            return [*(problems or ()), "No se pudo reaplicar la limpieza de archivos sin uso."]
        return problems

    def unused_note(self, out, total):
        if total and str(out).lower().endswith(".epub"):
            return f"{total} {'archivo o regla' if total == 1 else 'archivos o reglas'} sin uso"
        return ""

    def validate_epub(self, out, parent=None):
        """«Validar con EPUBCheck»: necesita Java; el programa se descarga una vez si el usuario quiere. parent: la ventana
        que lo pide."""
        if not shutil.which("java"):
            messagebox.showinfo("EPUBCheck", "EPUBCheck necesita Java, que no está instalado en este equipo.\n\n"
                                "Instálalo gratis desde java.com y vuelve a pulsar «Validar con EPUBCheck».")
            return
        jar = _epubcheck_jar()
        if not jar.is_file():
            if messagebox.askyesno("EPUBCheck", "EPUBCheck es el validador oficial de EPUB del W3C. Hay que "
                                   "descargarlo una vez (33 MB, desde GitHub).\n\n¿Descargarlo ahora?"):
                self.run(_download_epubcheck, (str(sidefiles.SETTINGS.parent),), lambda _: self.validate_epub(out, parent),
                         busy="Descargando EPUBCheck…", parent=parent)
            return
        copy = jar.with_name(f"lnepub-epubcheck-{os.getpid()}.epub")
        self.run(_epubcheck, (str(jar), str(out), str(copy)), lambda found: self.show_epubcheck(out, found),
                 busy="Validando con EPUBCheck…", partial=[copy, copy.with_suffix(".json")], parent=parent)

    def show_epubcheck(self, out, found):
        """Lo que dijo EPUBCheck: errores y advertencias con su archivo, o que el EPUB cumple el estándar."""
        errors = sum(level.startswith("Error") for level, _, _ in found)
        self.status.setText(f"EPUBCheck: {convert.counted(errors, 'error', 'errores')}, "
                            f"{convert.counted(len(found) - errors, 'advertencia')}")
        win, column = self.dialog("EPUBCheck")
        column.addWidget(_label(Path(out).name, "muted"))
        if not found:
            column.addWidget(_label("Sin errores ni advertencias: el EPUB cumple el estándar.", "title"))
        else:
            column.addWidget(_label(f"{convert.counted(errors, 'error', 'errores')} · "
                                    f"{convert.counted(len(found) - errors, 'advertencia')}", "warn" if errors else "title"))
            table = qtk.RowList(("level", "where", "message"), {"level": "Gravedad", "where": "Dónde",
                                                                "message": "Mensaje"}, {"level": 110, "where": 200})
            for n, row in enumerate(found):
                table.insert("", "end", iid=str(n), values=row)
            table.setMinimumSize(760, 260)
            column.addWidget(table, 1)
        column.addLayout(_row(1, _button("Cerrar", win.close, "primary")))
        win.show()
        self.epubcheck_window = win
