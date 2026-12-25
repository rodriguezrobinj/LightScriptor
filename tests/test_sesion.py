"""La capa de sesión (lnc/sesion): el libro abierto sin interfaz, sin importar Qt."""
import subprocess
import sys
from pathlib import Path

TMP = None
REPO = Path(__file__).resolve().parent.parent


def test_session_layer_loads_without_qt():
    """lnc.sesion entera se importa sin PySide6: el proceso de trabajo y la lógica no arrastran Qt."""
    code = ("import importlib, pkgutil, sys, lnc.sesion as s\n"
            "for m in pkgutil.iter_modules(s.__path__):\n"
            "    importlib.import_module(f'lnc.sesion.{m.name}')\n"
            "import lnc.util.row_colors\n"
            "print(sorted(n for n in sys.modules if n.startswith(('PySide6', 'shiboken6'))))")
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]", out.stdout + out.stderr


def test_field_defaults_are_the_window_ones():
    """Los valores de fábrica sin Qt son los de una ventana recién abierta, en su orden."""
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


def _fresh(pdf):
    """Sin revisiones ni ajustes de otras pruebas del módulo (comparten TMP)."""
    from lnc.util import sidefiles
    from tests.helpers import time_ns

    for old in pdf.parent.glob("*.lnepub.json*"):
        old.unlink()
    sidefiles.SETTINGS = TMP / f"ajustes-{time_ns()}.json"
    return pdf


def test_list_rows_match_the_window_list():
    """La lista sin Qt es la de la ventana: mismas filas, tipos, títulos, minutos y páginas. Al abrir, la ventana
    propone Quitar y Descartada con set_kind: es lo mismo que los defaults de _new_row_kinds."""
    from lnc.motor import convert
    from lnc.sesion.rows import _new_row_kinds, list_rows
    from tests.helpers import make_novel, visible_window

    pdf = _fresh(make_novel())
    root, window = visible_window()
    window.pdf = pdf
    window.show_book(convert.analyze(pdf))
    shown = [(i, *(window.tree.set(i, c) for c in ("inc", "title", "min", "page")))
             for i in window.tree.get_children()]
    root.destroy()
    book = convert.analyze(pdf)
    rows = list_rows(book, {}, _new_row_kinds(book, {}))
    assert [(r["item"], r["kind"], r["title"], r["reading"], str(r["page"])) for r in rows] == \
        [(i, k, t, m, str(p)) for i, k, t, m, p in shown]


def test_saved_rows_drop_what_no_longer_fits():
    from lnc.motor import convert
    from lnc.sesion.rows import CUT, IMG, OFF, ON, SEP_SUB, list_rows, saved_rows, wide_items
    from tests.helpers import make_novel

    book = convert.analyze(make_novel())
    rows = list_rows(book, {})
    head = next(r["item"] for r in rows if book.blocks[int(r["item"])].kind == "heading")
    image = next(r["item"] for r in rows if book.blocks[int(r["item"])].kind == "image")
    brk = next(r["item"] for r in rows if book.blocks[int(r["item"])].kind == "break")
    saved = {head: [CUT, "Otro", "✓"], image: [ON, "x"], brk: [OFF, "Segunda escena", 42], "9999": [ON, "x"],
             "abc": "roto", str(int(head) + 1): [ON], image + "x": [IMG, "y"]}
    kept = saved_rows(book, saved, wide_items(book))
    assert kept == {head: [CUT, "Otro", "✓"], brk: [SEP_SUB, "Segunda escena", ""]}, kept
    # Filas con tipos inválidos de un .json editado a mano: no fallan ni entran
    broken = {head: [CUT, 123], image: [["no-hashable"], "x"], brk: [SEP_SUB, None]}
    assert saved_rows(book, broken, wide_items(book)) == {}


def test_restore_finds_matching_review_and_series_data():
    import json

    from lnc.motor import convert
    from lnc.sesion.review import _fingerprint, _review_path, book_data, restore, series_data
    from tests.helpers import make_novel

    pdf = _fresh(make_novel())
    book = convert.analyze(pdf)
    state = {"pdf": _fingerprint(pdf), "blocks": len(book.blocks), "rows": {}, "edits": [], "title": "Guardado",
             "comments": [{"note": "n", "text": "t"}, "roto"], "work": {"2026-12-20": {"minutes": 3, "x": 1}},
             "words": ["Lunaria"], "replacements": [["a", "b"], "roto"]}
    _review_path(pdf).write_text(json.dumps(state), encoding="utf-8")
    found = restore(pdf, book)
    assert found.state["title"] == "Guardado" and not found.moved and found.stale is None
    assert book_data(found.state)["comments"] == [{"note": "n", "text": "t"}]
    assert book_data(found.state)["work"] == {"2026-12-20": {"minutes": 3}}
    data = series_data(found.state, {"replacements": [["x", "y"]], "words": []})
    assert data["words"] == ["Lunaria"] and data["replacements"] == [["x", "y"]]  # reemplazos mal escritos: se quedan los de antes


def test_restore_sets_aside_review_of_another_pdf():
    import json

    from lnc.motor import convert
    from lnc.sesion.review import _fingerprint, _review_path, restore
    from tests.helpers import make_novel

    pdf = _fresh(make_novel())
    book = convert.analyze(pdf)
    print_ = _fingerprint(pdf)
    state = {"pdf": print_, "blocks": len(book.blocks) + 7, "rows": {}, "edits": [], "title": "Datos viejos"}
    _review_path(pdf).write_text(json.dumps(state), encoding="utf-8")
    found = restore(pdf, book)
    assert found.state is None and found.stale["title"] == "Datos viejos"
    assert found.backup and found.backup.is_file() and not _review_path(pdf).exists()


def test_build_state_has_the_window_keys_in_order():
    """Mismo orden de claves que la ventana."""
    from lnc.motor import convert
    from lnc.sesion.fields import FIELD_DEFAULTS
    from lnc.sesion.review import build_state
    from tests.helpers import make_novel, visible_window

    pdf = _fresh(make_novel())
    root, window = visible_window()
    window.pdf = pdf
    window.show_book(convert.analyze(pdf))
    expected = list(window.review_state())
    book = convert.analyze(pdf)
    root.destroy()
    state = build_state(dict(FIELD_DEFAULTS), {}, book, len(book.blocks), (), {})
    assert list(state) == expected


def test_prepare_never_inherits_the_translation_of_a_later_volume():
    import json
    from lnc.sesion.conversion import _prepare
    from lnc.sesion.review import _review_path

    folder = TMP / "orden-herencia"
    folder.mkdir()
    src = folder / "tomo.md"
    vocab = {"tr_glossary": [["Traitor", "Traidor"]], "tr_notes": "Kaito: el traidor"}
    _review_path(folder / "otro.md").write_text(
        json.dumps({"series": "Saga", "volume": "7", "style": "Moderno", **vocab}), encoding="utf-8")
    for volume, allowed in (("", True), ("2", False), ("8", True)):
        src.write_text(f"---\ntitle: Tomo\nseries: Saga\nvolume: {volume}\n---\n\n# Uno\n\nTexto.\n",
                       encoding="utf-8")
        _, _, _, state = _prepare(src, {})
        assert state["style"] == "Moderno"
        assert {key: state[key] for key in vocab if key in state} == (vocab if allowed else {}), (volume, state)


def test_cover_from_a_network_folder_is_never_opened():
    """La revisión de otra persona puede traer una portada en \\\\servidor\\…: solo con abrirla, Windows entrega el
    hash de la contraseña. Se rechaza sin tocar la ruta."""
    from unittest.mock import patch

    from lnc.motor import convert
    from lnc.sesion import conversion

    for path in ("\\\\servidor\\libros\\portada.jpg", "//servidor/libros/portada.jpg"):
        with patch.object(convert, "load_cover") as opened:
            try:
                conversion._cover_image(None, ("file", path))
            except convert.BookError as e:
                assert "carpeta de red" in str(e), e
            else:
                raise AssertionError(f"{path} se aceptó como portada")
        assert not opened.called, path
