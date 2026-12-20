"""La capa de sesión (lnc/sesion): el libro abierto sin interfaz, lo que comparten la app Qt y el puente de Flutter."""
import subprocess
import sys
from pathlib import Path

TMP = None
REPO = Path(__file__).resolve().parent.parent


def test_session_layer_loads_without_qt():
    """lnc.sesion entera se importa sin PySide6: el puente de Flutter no carga Qt (ni tarda lo que tarda Qt)."""
    code = ("import importlib, pkgutil, sys, lnc.sesion as s\n"
            "for m in pkgutil.iter_modules(s.__path__):\n"
            "    importlib.import_module(f'lnc.sesion.{m.name}')\n"
            "import lnc.util.row_colors\n"
            "print(sorted(n for n in sys.modules if n.startswith(('PySide6', 'shiboken6'))))")
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]", out.stdout + out.stderr


def test_moved_modules_keep_their_old_names():
    """Lo movido a lnc.sesion sigue llegando por su nombre viejo: es el mismo objeto, así que un parche en
    cualquiera de los dos nombres lo ve quien lo lee."""
    import lnc.ventana.app.conversion as old_conversion
    import lnc.ventana.rows as old_rows
    from lnc.sesion import conversion, review, rows, work
    from lnc.ventana import app

    assert old_rows is rows and old_conversion is conversion
    assert app._review_path is review._review_path and app._replay is review._replay
    assert app._worker is work._worker and app._disk_error.__module__ == "lnc.sesion.paths"
    assert app.chapters._new_row_kinds is rows._new_row_kinds
