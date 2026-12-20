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
