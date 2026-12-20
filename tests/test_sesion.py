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


def test_field_defaults_are_the_window_ones():
    """Los valores de fábrica sin Qt son los de una ventana recién abierta, en su orden: la revisión de Flutter
    sale con las mismas claves y en el mismo orden que la de la app clásica."""
    from lnc.sesion.fields import FIELD_DEFAULTS
    from tests.helpers import visible_window

    root, window = visible_window()
    fresh = {name: var.get() for name, var in window.fields().items()}
    root.destroy()
    assert list(FIELD_DEFAULTS) == list(fresh)
    assert FIELD_DEFAULTS == fresh, {k: (v, fresh[k]) for k, v in FIELD_DEFAULTS.items() if fresh.get(k) != v}


def test_field_value_types_like_the_window():
    """Un valor mal escrito a mano no entra: como qtk.Var.set."""
    from lnc.sesion.fields import field_value

    assert field_value(True, 0) is False and field_value("A5", 7) == "7" and field_value(1600, "900") == 900
    for default, wrong in ((True, "sí"), (1600, "mucho")):
        try:
            field_value(default, wrong)
        except (TypeError, ValueError):
            continue
        raise AssertionError(f"{wrong!r} entró como {type(default).__name__}")


def test_book_options_normalizes_old_separator_names():
    from lnc.motor import convert
    from lnc.sesion.fields import book_options

    options = book_options({"separator": "Según el estilo", "style": "Clásico"},
                           {"separator": "Original del PDF", "style": "Moderno"})
    assert options["style"] == "Moderno"
    assert options["separator"] == convert.separator_choice("Original del PDF")


def test_clean_fields_fixes_what_was_written_by_hand():
    from lnc.sesion.fields import FIELD_DEFAULTS, clean_fields

    fields = {**FIELD_DEFAULTS, "profile": "Celular", "style": "Inventado", "title_style": "?", "toc_style": "?",
              "toc_title": "  ", "font": "Fuente Perdida", "font_file": "\\\\servidor\\fuente.ttf"}
    clean, notes = clean_fields(fields)
    assert clean["profile"] == "Móvil" and clean["style"] == "Clásico"
    assert clean["title_style"] == "Según el estilo" and clean["toc_style"] == "Clásico"
    assert clean["toc_title"] == "Contenido" and clean["font_file"] == "" and clean["font"] == "Del lector"
    assert notes == ["No se encontró la fuente Fuente Perdida: se usa la del lector."]
    assert fields["style"] == "Inventado"  # no toca el que recibe
    assert clean_fields(dict(FIELD_DEFAULTS)) == (FIELD_DEFAULTS, [])
