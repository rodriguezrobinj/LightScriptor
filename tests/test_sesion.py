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

    assert old_rows is rows and old_conversion is conversion and conversion.analyze is conversion._analyze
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
    """Mismo orden de claves que la ventana: la revisión que escribe Flutter se compara byte a byte."""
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


def _session(pdf, settings=None):
    """Analiza como la ventana (umbral de la revisión, _fit_review): Session escribe en disco al abrir."""
    from lnc.sesion.conversion import analyze
    from lnc.sesion.session import Session

    return Session(pdf, analyze(pdf)[0], settings or {})


def test_session_reopens_review_saved_with_another_threshold():
    """Una revisión guardada con otro umbral de párrafos vuelve a abrirse sin apartarla a .bak ni perder filas."""
    from lnc.motor import convert
    from lnc.sesion.review import _review_path
    from lnc.sesion.session import Session
    from tests.helpers import make_novel

    pdf = _fresh(make_novel())
    book = convert.analyze(pdf, threshold=6)
    assert len(book.blocks) != len(convert.analyze(pdf).blocks)  # con el umbral de siempre el libro es otro
    first = Session(pdf, book, {})
    head = next(r["item"] for r in first.row_list() if first.book.blocks[int(r["item"])].kind == "heading")
    first.rename(head, "Prólogo")
    first.save()
    again = _session(pdf)
    assert again.restored.state and not again.restored.backup and not list(pdf.parent.glob("*.bak*"))
    assert _review_path(pdf).is_file() and again.rows[head][1] == "Prólogo"


def test_session_opens_changes_saves_and_reopens():
    from lnc.sesion.review import _review_path
    from lnc.sesion.rows import OFF
    from tests.helpers import make_novel

    pdf = _fresh(make_novel())
    first = _session(pdf)
    head = next(r["item"] for r in first.row_list() if first.book.blocks[int(r["item"])].kind == "heading")
    assert first.set_kind(head, OFF) == [head] and first.rows[head][0] == OFF
    assert first.rename(head, "  Prólogo  ") == [head] and first.rows[head][1] == "Prólogo"
    assert first.rename(head, "   ") == [] and first.rename(head, "Prólogo") == []
    assert first.set_fields({"title": "Mi libro", "style": "Inventado"}) == []
    first.save()
    assert _review_path(pdf).is_file()
    again = _session(pdf)
    assert again.restored.state and again.rows[head] == [OFF, "Prólogo", ""]
    assert again.fields["title"] == "Mi libro" and again.fields["style"] == "Clásico"


def test_session_undo_goes_back_one_change_at_a_time():
    from lnc.sesion.rows import CUT, OFF
    from tests.helpers import make_novel

    session = _session(_fresh(make_novel()))
    head = next(r["item"] for r in session.row_list() if session.book.blocks[int(r["item"])].kind == "heading")
    before = list(session.rows[head])
    session.set_kind(head, OFF)
    session.set_kind(head, CUT)
    session.rename(head, "Otro")
    assert session.undo() == [head] and session.rows[head][:2] == [CUT, before[1]]
    session.undo()
    session.undo()
    assert session.rows[head] == before and session.undo() == []


def test_session_generates_epub_with_its_rows():
    from lnc.sesion.rows import CUT
    from tests.helpers import make_novel

    session = _session(_fresh(make_novel()))
    heads = [r["item"] for r in session.row_list() if session.book.blocks[int(r["item"])].kind == "heading"]
    session.set_kind(heads[0], CUT)
    chapters, removed, options = session.output()
    assert int(heads[0]) in removed and all(k != int(heads[0]) for k, _ in chapters)
    out = TMP / "sesion.epub"
    problems = session.generate(str(out))
    assert out.is_file() and isinstance(problems, list)


def test_session_rejects_kind_the_row_does_not_take():
    from lnc.sesion.rows import ON, SPLIT
    from tests.helpers import make_novel

    session = _session(_fresh(make_novel()))
    image = next(r["item"] for r in session.row_list() if session.book.blocks[int(r["item"])].kind == "image")
    before = list(session.rows[image])
    for kind in (ON, SPLIT if image not in session.wide else "Inventado"):
        try:
            session.set_kind(image, kind)
        except ValueError as e:
            assert "no admite" in str(e)
        else:
            raise AssertionError(f"{kind} entró en una ilustración")
    assert session.rows[image] == before and session.undo() == []


def test_session_survives_handwritten_review():
    import json

    from lnc.motor import convert
    from lnc.sesion.review import _fingerprint, _review_path
    from tests.helpers import make_novel

    pdf = _fresh(make_novel())
    blocks = len(convert.analyze(pdf).blocks)
    _review_path(pdf).write_text(json.dumps({
        "pdf": _fingerprint(pdf), "blocks": blocks, "edits": [["x"]], "shrink_size": "mucho", "style": "Inventado",
        "typography": "sí", "rows": {"0": "roto", "9999": ["Capítulo", "x"]}, "marks": [{"text": 3}]}),
        encoding="utf-8")
    session = _session(pdf)
    assert session.fields["style"] == "Clásico" and session.fields["typography"] is True
    assert session.data["marks"] == [] and session.edits == []
    session.save()


def test_session_keeps_what_only_the_classic_app_edits():
    import json

    from lnc.sesion.review import _review_path
    from lnc.sesion.rows import OFF
    from tests.helpers import make_novel

    pdf = _fresh(make_novel())
    first = _session(pdf)
    first.data.update(comments=[{"note": "revisar", "text": "Primera"}], work={"2026-12-20": {"minutes": 5}},
                      marks=[{"k": 3, "text": "Primera", "page": 3, "note": ""}], editor_history={"3": []})
    first.book.css_overrides = {"p": "margin: 0"}  # como en la ventana: el CSS vive en el libro
    first.save()
    second = _session(pdf)
    head = next(r["item"] for r in second.row_list() if second.book.blocks[int(r["item"])].kind == "heading")
    second.set_kind(head, OFF)
    second.save()
    saved = json.loads(_review_path(pdf).read_text(encoding="utf-8"))
    assert saved["comments"] == [{"note": "revisar", "text": "Primera"}]
    assert saved["work"] == {"2026-12-20": {"minutes": 5}} and saved["marks"][0]["k"] == 3
    assert saved["editor_history"] == {"3": []} and saved["css_overrides"] == {"p": "margin: 0"}


def test_session_keeps_book_data_from_stale_review():
    import json

    from lnc.motor import convert
    from lnc.sesion.review import _fingerprint, _review_path
    from tests.helpers import make_novel

    pdf = _fresh(make_novel())
    blocks = len(convert.analyze(pdf).blocks)
    _review_path(pdf).write_text(json.dumps({"pdf": _fingerprint(pdf), "blocks": blocks + 3, "rows": {},
                                             "edits": [], "title": "De antes", "description": "Sinopsis"}),
                                 encoding="utf-8")
    session = _session(pdf)
    assert session.restored.stale and session.restored.backup.is_file()
    assert session.fields["title"] == "De antes" and session.data["description"] == "Sinopsis"


def test_session_save_failure_raises_and_leaves_no_temp():
    from lnc.sesion.review import _review_path
    from tests.helpers import make_novel

    pdf = _fresh(make_novel())
    session = _session(pdf)
    _review_path(pdf).mkdir()  # en su sitio, una carpeta: el reemplazo falla
    try:
        session.save()
    except OSError:
        pass
    else:
        raise AssertionError("guardó encima de una carpeta")
    finally:
        _review_path(pdf).rmdir()
    assert not list(TMP.glob("*.json*.tmp"))


def test_session_generates_even_if_review_cannot_be_saved():
    from lnc.sesion.review import _review_path
    from tests.helpers import make_novel

    pdf = _fresh(make_novel())
    session = _session(pdf)
    _review_path(pdf).mkdir()
    try:
        out = TMP / "sin-revision.epub"
        session.generate(str(out))
    finally:
        _review_path(pdf).rmdir()
    assert out.is_file() and any("No se pudo guardar la revisión" in n for n in session.notes)


def test_session_generate_records_problems_in_review():
    import json

    from lnc.sesion.review import _review_path
    from tests.helpers import make_novel

    pdf = _fresh(make_novel())
    session = _session(pdf)
    problems = session.generate(str(TMP / "problemas.epub"))
    assert json.loads(_review_path(pdf).read_text(encoding="utf-8"))["problems"] == problems


def test_sessions_do_not_share_default_data():
    from lnc.sesion.review import DATA_KEYS
    from tests.helpers import make_novel

    pdf = _fresh(make_novel())
    first, second = _session(pdf), _session(pdf)
    first.data["comments"].append({"note": "x"})
    assert second.data["comments"] == [] and dict(DATA_KEYS)["comments"] == []


def test_session_refuses_to_overwrite_its_source():
    from tests.helpers import make_novel

    session = _session(_fresh(make_novel()))
    before = session.pdf.read_bytes()
    try:
        session.generate(str(session.pdf))
    except ValueError as e:
        assert "EPUB original" in str(e)
    else:
        raise AssertionError("escribió sobre el original")
    assert session.pdf.read_bytes() == before


def test_session_and_window_write_the_same_review():
    """Las mismas acciones en la ventana y en Session dan la misma revisión: Flutter y la app clásica pueden
    turnarse con el mismo libro. score es del informe de calidad, que Session aún no calcula."""
    import json

    from lnc.motor import convert
    from lnc.sesion.review import _review_path
    from lnc.sesion.rows import OFF
    from tests.helpers import make_novel, visible_window

    pdf = _fresh(make_novel())
    root, window = visible_window()
    window.pdf = pdf
    window.show_book(convert.analyze(pdf))
    heads = [i for i in window.tree.get_children() if window.is_title(i)]
    window.set_kind(heads[0], OFF)
    window.remember([window.row_state(heads[1])])
    window.tree.set(heads[1], "title", "Renombrado")
    window.title_var.set("Mi libro")
    assert window.save_review()
    from_window = json.loads(_review_path(pdf).read_text(encoding="utf-8"))
    window.close()
    _fresh(pdf)
    session = _session(pdf)
    session.set_kind(heads[0], OFF)
    session.rename(heads[1], "Renombrado")
    session.set_fields({"title": "Mi libro"})
    session.save()
    from_session = json.loads(_review_path(pdf).read_text(encoding="utf-8"))
    for state in (from_window, from_session):
        state.pop("score", None)
    assert list(from_session) == list(from_window)
    assert from_session == from_window, {k: (from_session.get(k), v) for k, v in from_window.items()
                                         if from_session.get(k) != v}


def test_session_and_window_agree_after_reopening():
    import json

    from lnc.motor import convert
    from lnc.sesion.review import _review_path
    from lnc.sesion.rows import CUT, OFF
    from tests.helpers import make_novel, visible_window

    pdf = _fresh(make_novel())
    root, window = visible_window()
    window.pdf = pdf
    window.show_book(convert.analyze(pdf))
    heads = [i for i in window.tree.get_children() if window.is_title(i)]
    window.set_kind(heads[-1], OFF)
    assert window.save_review()
    base = _review_path(pdf).read_bytes()
    window.close()
    results = []
    for run in ("window", "session"):
        _review_path(pdf).write_bytes(base)
        if run == "window":
            root, window = visible_window()
            window.pdf = pdf
            window.show_book(convert.analyze(pdf))
            window.set_kind(heads[0], CUT)
            assert window.save_review()
            window.close()
        else:
            session = _session(pdf)
            session.set_kind(heads[0], CUT)
            session.save()
        state = json.loads(_review_path(pdf).read_text(encoding="utf-8"))
        state.pop("score", None)
        results.append(state)
    assert results[1] == results[0], {k: (results[1].get(k), v) for k, v in results[0].items()
                                      if results[1].get(k) != v}


def test_session_recomputes_wide_items_after_replay():
    """Si replay_saved desplaza los bloques, una ilustración doble sigue siendo doble en su nuevo índice."""
    import json
    import pymupdf

    from lnc.motor import convert
    from lnc.sesion.review import _fingerprint, _review_path
    from lnc.sesion.rows import ROTATED, SPLIT
    from lnc.sesion.session import Session
    from tests.helpers import make_novel

    pdf = _fresh(make_novel())
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 100), False)
    pix.clear_with(120)
    wide_png = pix.tobytes("png")
    make_book = lambda: convert.Book("Libro", "Autor", b"", [
        convert.Block("heading", 1, "Capítulo 1"),
        convert.Block("p", 1, "Párrafo uno."),
        convert.Block("image", 2, "", image=wide_png, keep=True),
    ], [0])
    # Editar el primer párrafo añade un bloque nuevo: la lámina doble pasa del índice 2 al 3
    state = {"pdf": _fingerprint(pdf), "blocks": 3, "edits": [[1, 2, "Párrafo uno.\n\nPárrafo añadido."]],
             "rows": {"3": [SPLIT, "Ilustración doble · página 2", ""]}}
    _review_path(pdf).write_text(json.dumps(state), encoding="utf-8")
    session = Session(pdf, make_book(), {})
    assert "3" in session.wide and session.rows["3"][0] == SPLIT
    assert session.set_kind("3", ROTATED) == ["3"] and session.rows["3"][0] == ROTATED


def test_session_rename_rejects_images_and_plain_breaks():
    """Igual que la ventana: no se renombran ilustraciones ni separadores simples, sí «Sep. + Subtítulo»."""
    from lnc.sesion.rows import SEP, SEP_SUB
    from tests.helpers import make_novel

    session = _session(_fresh(make_novel()))
    image = next(r["item"] for r in session.row_list() if session.book.blocks[int(r["item"])].kind == "image")
    brk = next(r["item"] for r in session.row_list() if session.book.blocks[int(r["item"])].kind == "break")
    img_title, brk_title = session.rows[image][1], session.rows[brk][1]
    assert session.rename(image, "Lámina") == [] and session.rows[image][1] == img_title
    assert session.rename(brk, "Escena") == [] and session.rows[brk][1] == brk_title
    assert session.undo() == []
    assert session.set_kind(brk, SEP_SUB) == [brk]
    assert session.rename(brk, "Segunda escena") == [brk] and session.rows[brk][1] == "Segunda escena"
    assert session.set_kind(brk, SEP) == [brk] and session.rows[brk][1] == brk_title


def test_session_survives_malformed_settings_and_pops_notes():
    """Un ajustes.json dañado en defaults no impide abrir y pop_notes vacía los avisos ya entregados."""
    from lnc.sesion.conversion import analyze
    from lnc.sesion.session import Session
    from tests.helpers import make_novel

    pdf = _fresh(make_novel())
    for bad in ("roto", {"defaults": "roto"}, {"defaults": None}):
        session = Session(pdf, analyze(pdf)[0], bad)
        assert session.fields["style"] == "Clásico"
    session.set_fields({"font": "Fuente Inexistente"})
    first = session.pop_notes()
    assert len(first) == 1 and "Fuente Inexistente" in first[0]
    assert session.pop_notes() == [] and session.notes == []


def test_moved_names_for_the_bridge_keep_their_old_names():
    from lnc.sesion import fields, paths, review, rows
    from lnc.ventana.app import constants, settings
    from lnc.ventana.app import review as window_review

    assert settings._same_type is fields._same_type
    assert constants.OUT_NAMES is paths.OUT_NAMES and constants.RECENT == paths.RECENT
    assert constants.KIND_TAG is rows.KIND_TAG and window_review.AUTOSAVE_MS == review.AUTOSAVE_MS == 2000


def test_session_filters_defaults_like_the_window():
    """«Libros nuevos» escrito a mano: lo de otro tipo o que no es un campo no entra, como en load_settings."""
    from tests.helpers import make_novel

    pdf = _fresh(make_novel())
    plain = _session(pdf)
    session = _session(_fresh(pdf), {"defaults": {"hyphenate": "sí", "font": 7, "nada": 1, "style": "Moderno"}})
    assert session.fields["style"] == "Moderno"
    assert session.fields["hyphenate"] == plain.fields["hyphenate"] and session.fields["font"] == plain.fields["font"]
    assert "nada" not in session.fields
    # ajustes.json de antes de «defaults»: las opciones de libro iban en la raíz, como lee load_settings
    legacy = _session(_fresh(pdf), {"style": "Moderno", "recent": []})
    assert legacy.fields["style"] == "Moderno"


def test_session_click_and_shortcut_follow_the_window_rules():
    from lnc.sesion.rows import CUT, IMG, NEXT, OFF, ON, SEP_SUB
    from tests.helpers import make_novel

    session = _session(_fresh(make_novel()))
    blocks = session.book.blocks
    head = next(i for i in session.rows if blocks[int(i)].kind == "heading")
    image = next(i for i in session.rows if blocks[int(i)].kind == "image")
    brk = next(i for i in session.rows if blocks[int(i)].kind == "break")
    kind = session.rows[head][0]
    assert session.click(head) == [head] and session.rows[head][0] == NEXT[kind]
    assert session.shortcut(image, "c") == [] and session.rows[image][0] == IMG  # C en una ilustración: nada
    assert session.shortcut(image, "Q") == [image] and session.rows[image][0] == CUT
    assert session.shortcut(brk, "s") == [brk] and session.rows[brk][0] == SEP_SUB  # S en un separador
    assert session.shortcut(head, "z") == [] and session.click("9999") == []
    session.set_kind(head, ON)
    assert session.shortcut(head, "s") == [head] and session.rows[head][0] == OFF


def test_out_name_matches_the_window_choices():
    from pathlib import Path

    from lnc.sesion.paths import OUT_NAMES, out_name

    pdf = Path("C:/libros/Tomo 1.pdf")
    fields = {"title": "Mi: libro?", "series": "Serie", "volume": "3"}
    assert out_name(pdf, fields, OUT_NAMES[0]) == "Tomo 1"
    assert out_name(pdf, fields, OUT_NAMES[1]) == "Mi libro"
    assert out_name(pdf, fields, OUT_NAMES[2]) == "Serie - Volumen 3"
    assert out_name(pdf, {**fields, "series": ""}, OUT_NAMES[2]) == "Tomo 1"
    assert out_name(Path("C:/libros/Tomo 1.epub"), fields, OUT_NAMES[0]) == "Tomo 1 (LNC)"


def test_session_generate_in_two_steps_matches_generate():
    """El puente prepara en su proceso y escribe en el de trabajo: el EPUB es el mismo que con generate."""
    from lnc.sesion.conversion import _write_checked
    from tests.helpers import epub_text, make_novel

    pdf = _fresh(make_novel())
    one, two = TMP / "uno.epub", TMP / "dos.epub"
    _session(pdf).generate(one)
    session = _session(pdf)
    session.check_out(two)
    chapters, removed, options = session.output()
    assert session.generated(_write_checked(session.book, chapters, two, removed, options)) == []
    assert epub_text(one) == epub_text(two)
    try:
        session.check_out(pdf.with_suffix(".epub"))
    except ValueError as e:
        raise AssertionError(f"Un PDF no es el EPUB original: {e}") from e


def test_session_and_window_agree_on_an_epub_and_inherited_series():
    """Paridad con un EPUB de entrada y con los datos de la serie heredados de otro tomo."""
    import json

    from lnc.motor import convert
    from lnc.sesion.review import _review_path
    from lnc.sesion.rows import CUT
    from tests.helpers import make_novel, visible_window

    source = _fresh(make_novel())
    first = _session(source)
    first.set_fields({"series": "Serie Heredada", "volume": "1", "author": "Autora"})
    first.save()
    epub = TMP / "Serie Heredada 2.epub"
    first.generate(epub)
    results = []
    for run in ("window", "session"):
        for old in epub.parent.glob(f"{epub.name}.lnepub.json*"):
            old.unlink()
        if run == "window":
            root, window = visible_window()
            window.pdf = epub
            window.show_book(convert.analyze(epub))
            heads = [i for i in window.tree.get_children() if window.is_title(i)]
            window.set_kind(heads[0], CUT)
            assert window.save_review()
            window.close()
        else:
            session = _session(epub)
            session.set_kind(heads[0], CUT)
            session.save()
        state = json.loads(_review_path(epub).read_text(encoding="utf-8"))
        state.pop("score", None)
        state.pop("saved", None)
        results.append(state)
    assert results[1] == results[0], {k: (results[1].get(k), v) for k, v in results[0].items()
                                      if results[1].get(k) != v}


def _lock_settings(path=None):
    """Ajustes de la prueba en TMP y restauración al salir: el candado va en <ajustes>/abiertos."""
    import contextlib

    from lnc.util import sidefiles

    @contextlib.contextmanager
    def _use():
        previous = sidefiles.SETTINGS
        sidefiles.SETTINGS = path or (TMP / "candados" / "ajustes.json")
        try:
            yield sidefiles.SETTINGS
        finally:
            sidefiles.SETTINGS = previous

    return _use()


def test_book_lock_blocks_a_second_lock_until_released():
    from lnc.sesion.lock import BookLock

    with _lock_settings():
        one, two = BookLock(TMP / "libro.pdf"), BookLock(TMP / "LIBRO.pdf")  # la misma clave que la ventana
        try:
            assert one.acquire() and not two.acquire()
            one.release()
            assert two.acquire()
            two.release()
        finally:
            one.release()
            two.release()
        assert not list((TMP / "candados" / "abiertos").glob("*.lock"))


def test_book_lock_and_qlockfile_respect_each_other():
    from PySide6.QtCore import QLockFile

    from lnc.sesion.lock import BookLock, lock_key

    with _lock_settings() as settings:
        book = (TMP / "cruzado.pdf").resolve()
        path = settings.parent / "abiertos" / f"{lock_key(book)}.lock"
        ours = BookLock(book)
        qt = QLockFile(str(path))
        qt.setStaleLockTime(0)
        again = BookLock(book)
        try:
            assert ours.acquire()
            assert not qt.tryLock(0) and qt.error() == QLockFile.LockError.LockFailedError
            ours.release()
            assert qt.tryLock(0)
            assert not BookLock(book).acquire()
            qt.unlock()
            assert again.acquire()
        finally:
            ours.release()
            again.release()
            qt.unlock()


def test_book_lock_removes_lock_of_dead_process():
    """Un puente que muere sin soltar el candado no deja el libro cerrado para siempre, ni para Qt."""
    from PySide6.QtCore import QLockFile

    from lnc.sesion.lock import BookLock, lock_key

    with _lock_settings() as settings:
        for book in ((TMP / "muerto-py.pdf").resolve(), (TMP / "muerto-qt.pdf").resolve()):
            code = ("import os, sys; from pathlib import Path; from lnc.util import sidefiles;"
                    "sidefiles.SETTINGS = Path(sys.argv[1]); from lnc.sesion.lock import BookLock;"
                    "assert BookLock(Path(sys.argv[2])).acquire(); os._exit(0)")
            subprocess.run([sys.executable, "-c", code, str(settings), str(book)], cwd=REPO, check=True, timeout=60)
            path = settings.parent / "abiertos" / f"{lock_key(book)}.lock"
            assert path.is_file()
            if book.stem.endswith("py"):
                lock = BookLock(book)
                try:
                    assert lock.acquire()
                finally:
                    lock.release()
            else:
                qt = QLockFile(str(path))
                qt.setStaleLockTime(0)
                try:
                    assert qt.tryLock(0), qt.error()
                finally:
                    qt.unlock()


def test_book_lock_opens_anyway_without_a_writable_settings_folder():
    from lnc.sesion.lock import BookLock

    blocker = TMP / "no-es-carpeta"
    blocker.write_text("x", encoding="utf-8")
    with _lock_settings(blocker / "ajustes.json"):  # «abiertos» no se puede crear: se abre igual, como la ventana
        lock = BookLock(TMP / "libro.pdf")
        assert lock.acquire()
        lock.release()
