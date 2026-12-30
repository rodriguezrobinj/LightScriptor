"""La capa de sesión (lnc/sesion): el libro abierto sin interfaz, sin importar Qt."""
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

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


def test_review_belongs_to_the_whole_original():
    """Solo se miraban el tamaño y los últimos 64 KB: la revisión de un libro se aplicaba a otra edición igual de larga.
    Una fecha nueva no la aparta, y la de una versión de antes, sin resumen completo, se sigue abriendo."""
    import json
    import os

    from lnc.motor.series import files

    folder = TMP / "identidad"
    folder.mkdir()
    book = folder / "tomo.pdf"
    data = bytes(range(250)) * 280  # 70.000 bytes: lo de antes solo leía el final

    def saved(path, **extra):
        state = {"pdf": files.fingerprint(path), "blocks": 1, "rows": {}, **extra}
        files.review_path(path).write_text(json.dumps(state), encoding="utf-8")
        return state

    book.write_bytes(data)
    state = saved(book, source_id=files.identity(book))
    assert files.source_match(state, book) == files.SAME and files.read_review(book, 1)
    os.utime(book, ns=(1, 1))
    assert files.read_review(book, 1), "solo cambió la fecha"
    for at in (0, 3_000, 69_990):
        book.write_bytes(data[:at] + b"otro" + data[at + 4:])
        assert files.read_review(book, 1) is None, at
    book.write_bytes(b"otro" + data[4:])
    assert files.volume_status(book) == files.IN_PROGRESS  # el catálogo mira muchos tomos: sigue con el filtro rápido
    old = saved(book)
    assert files.source_match(old, book) == files.UNPROVED and files.read_review(book, 1)

    texts = folder / "capítulos"
    texts.mkdir()
    for name in ("1.txt", "2.txt"):
        (texts / name).write_text("texto uno", encoding="utf-8")
    saved(texts, source_id=files.identity(texts))
    (texts / "portada.png").write_bytes(b"no es un capitulo")
    assert files.read_review(texts, 1)
    (texts / "2.txt").write_text("texto dos", encoding="utf-8")
    assert files.read_review(texts, 1) is None


def test_original_replaced_while_it_is_read_is_refused():
    """Si el archivo cambia a mitad del análisis (aún se copia), el libro y su resumen serían de dos archivos."""
    from unittest.mock import patch

    from lnc.motor import convert
    from lnc.sesion import conversion

    path = TMP / "cambia.md"
    path.write_text("# Uno\n\nTexto.\n", encoding="utf-8")
    book = conversion._analyze(path)[0]
    assert (book.source_id, book.source_print) == (conversion.identity(path), conversion.fingerprint(path))
    real = convert.analyze

    def slow(*args, **options):
        found = real(*args, **options)
        path.write_text("# Dos\n\nOtro texto.\n", encoding="utf-8")
        return found

    with patch.object(convert, "analyze", slow):
        for read in (conversion._analyze, lambda p: conversion._prepare(p, {})):  # abrirlo y convertirlo en un lote
            path.write_text("# Uno\n\nTexto.\n", encoding="utf-8")
            try:
                read(path)
                raise AssertionError("aceptado")
            except convert.BookError as e:
                assert "cambió" in str(e)

    # y su análisis no se guarda como si fuera el del archivo de antes, que puede volver a su sitio
    pdf, other = TMP / "vuelve.pdf", convert.Book("Otro", "", b"", [convert.Block("p", 1, "Otro")], [])
    pdf.write_bytes(b"%PDF uno")
    stamp = pdf.stat().st_mtime_ns

    def swapped(*args, **options):
        pdf.write_bytes(b"%PDF dos")
        return other

    with _own_data("datos-vuelve"):
        with patch.object(convert, "analyze", swapped):
            assert conversion._cached_analysis(pdf, None, 3) is other
        pdf.write_bytes(b"%PDF uno")
        os.utime(pdf, ns=(stamp, stamp))
        with patch.object(convert, "analyze", lambda *args, **options: None if options else other):
            assert conversion._cached_analysis(pdf, None, 3, keep=False) is None, "salió el análisis del otro archivo"


def _volumes(folder, *numbers, **state):
    """Tomos de «Saga» con su revisión y un EPUB al día, sin analizar nada."""
    import json

    from lnc.motor.series import files

    folder.mkdir(exist_ok=True)
    out = []
    for number in numbers:
        pdf = folder / f"Saga {number}.pdf"
        pdf.write_bytes(f"%PDF {number}".encode())
        found = {"pdf": files.fingerprint(pdf), "blocks": 1, "rows": {}, "edits": [], "series": "Saga", "volume": number,
                 "source_id": files.identity(pdf), "style": "Clásico", **state}
        files.review_path(pdf).write_text(json.dumps(found, ensure_ascii=False, indent=1), encoding="utf-8")
        files.volume_epub(pdf).write_bytes(b"epub")
        out.append(pdf)
    return out


def _own_data(name):
    from unittest.mock import patch
    import os
    return patch.dict(os.environ, APPDATA=str(TMP / name))


def test_series_change_says_why_and_can_be_undone():
    """Igualar una serie con un tomo ocupado: los demás cambian, se dice por qué ese no y repetir solo toca el que falta.
    Deshacer devuelve cada revisión y su EPUB a como estaban, menos la que el usuario cambió después."""
    import json
    from contextlib import contextmanager

    from lnc.motor import series
    from lnc.sesion import series as jobs

    with _own_data("datos-deshacer"):
        source, *targets = _volumes(TMP / "deshacer", "1", "2", "3", "4")
        review = series.review_path(source)
        series.pin_design(source)
        state = json.loads(review.read_text(encoding="utf-8")) | {"style": "Moderno", "words": ["Lunaria"]}
        review.write_text(json.dumps(state), encoding="utf-8")
        before = [series.review_path(pdf).read_bytes() for pdf in targets]
        busy = [str(targets[1])]

        @contextmanager
        def lock(pdf):
            if str(pdf) in busy:
                raise OSError("está abierto en otra ventana")
            yield

        plan = jobs.preview(source, targets, vocab=True)
        assert plan[0][0] == str(source) and [what for *_, what in plan[1:]] == [["estilo", "1 palabra"]] * 3, plan
        assert [series.review_path(pdf).read_bytes() for pdf in targets] == before, "la vista previa no escribe"
        result, reasons = jobs.apply_design(source, targets, lock=lock, seen={path: stamp for path, stamp, _ in plan})
        assert result == ([targets[0], targets[2]], [targets[1]]) and "otra ventana" in reasons[str(targets[1])], reasons
        assert [series.volume_status(pdf) for pdf in targets] == [series.STALE, series.DONE, series.STALE]
        busy.clear()
        assert jobs.apply_design(source, targets, lock=lock) == (([targets[1]], []), {})
        assert series.load_series("Saga").design_master["style"] == "Moderno"
        assert jobs.changes.undo("Saga", lock) == ([str(targets[1])], {})
        mine = json.loads(series.review_path(targets[2]).read_text(encoding="utf-8")) | {"title": "Lo escribí después"}
        series.review_path(targets[2]).write_text(json.dumps(mine), encoding="utf-8")
        restored, kept = jobs.changes.undo("Saga", lock)
        assert restored == [str(targets[0])] and "después" in kept[str(targets[2])], (restored, kept)
        assert [series.review_path(pdf).read_bytes() for pdf in targets[:2]] == before[:2]
        assert json.loads(series.review_path(targets[2]).read_text(encoding="utf-8")) == mine
        assert [series.volume_status(pdf) for pdf in targets[:2]] == [series.DONE, series.DONE]
        assert series.load_series("Saga").design_master["style"] == "Clásico"
        assert jobs.changes.undo("Saga", lock) is None
        # Un cambio que solo fijó el diseño también se deshace, y uno que ya no se puede deshacer no tapa el anterior
        one, two = _volumes(TMP / "deshacer-2", "8", "9", series="Otra", style="Moderno")
        series.pin_design(_volumes(TMP / "deshacer-2", "7", series="Otra")[0])
        assert jobs.apply_design(one, [two]) == (([], []), {}) and jobs.changes.undo("Otra") == ([], {})
        assert series.load_series("Otra").design_master["style"] == "Clásico"
        for pdf, style in ((one, "Uno"), (two, "Dos")):
            origin, = _volumes(TMP / "deshacer-2", "7", series="Otra", style=style)
            assert jobs.apply_design(origin, [pdf])[0].changed == [pdf]
        series.review_path(two).write_text("{}", encoding="utf-8")
        assert "después" in jobs.changes.undo("Otra")[1][str(two)], "no se pisa, pero el diseño de la serie sí vuelve"
        assert series.load_series("Otra").design_master["style"] == "Uno"
        assert jobs.changes.undo("Otra") == ([str(one)], {})
        origin, = _volumes(TMP / "deshacer-2", "7", series="Otra", style="Tres")

        @contextmanager
        def other_window(pdf):  # guarda otro diseño en el origen mientras se copia
            yield
            series.review_path(origin).write_text(
                series.review_path(origin).read_text(encoding="utf-8").replace("Tres", "Cuatro"), encoding="utf-8")

        result, reasons = jobs.apply_design(origin, [one], lock=other_window)
        assert result == ([one], [origin]) and "repite" in reasons[str(origin)], (result, reasons)
        assert series.load_series("Otra").design_master["style"] == "Clásico"


def test_series_change_never_uses_or_touches_the_review_of_another_file():
    from lnc.motor import convert, series
    from lnc.sesion import series as jobs

    with _own_data("datos-ajenos"):
        source, foreign, edited = _volumes(TMP / "ajenos", "1", "2", "3")
        plan = {path: stamp for path, stamp, _ in jobs.preview(source, [foreign, edited])}
        series.review_path(source).write_text(series.review_path(source).read_text(encoding="utf-8").replace(
            "Clásico", "Moderno"), encoding="utf-8")
        try:
            jobs.apply_design(source, [foreign, edited], seen=plan)
            raise AssertionError("copió un diseño que no salía en la vista previa")
        except convert.BookError as e:
            assert "vista previa" in str(e)
        plan = {path: stamp for path, stamp, _ in jobs.preview(source, [foreign, edited])}
        foreign.write_bytes(b"%PDF X")  # igual de largo: solo lo dice el contenido entero
        review = series.review_path(edited)
        review.write_bytes(review.read_bytes() + b"\n")
        result, reasons = jobs.apply_design(source, [foreign, edited], seen=plan)
        assert result == ([], [foreign, edited]), result
        assert "otro archivo" in reasons[str(foreign)] and "vista previa" in reasons[str(edited)], reasons
        source.write_bytes(b"%PDF Y")
        try:
            jobs.apply_design(source, [edited])
            raise AssertionError("copió el diseño de otro libro")
        except convert.BookError as e:
            assert "otro archivo" in str(e)


def test_series_change_cut_halfway_leaves_the_epub_outdated():
    """El programa muere tras escribir una revisión y antes de marcar su EPUB: seguía saliendo como «EPUB generado»."""
    from unittest.mock import patch

    from lnc.motor import series
    from lnc.sesion import series as jobs

    with _own_data("datos-cortado"):
        source, target = _volumes(TMP / "cortado", "1", "2")
        text = series.review_path(source).read_text(encoding="utf-8")
        series.review_path(source).write_text(text.replace("Clásico", "Moderno"), encoding="utf-8")
        with patch.object(jobs.sync_engine, "outdate_epub", side_effect=KeyboardInterrupt), \
                patch.object(jobs.changes, "outdate_epub", side_effect=KeyboardInterrupt):
            try:
                jobs.apply_design(source, [target])
            except KeyboardInterrupt:
                pass
        assert series.volume_status(target) == series.DONE
        for record in jobs.changes.folder().glob("*.json"):  # uno reciente puede ser de otra ventana: no se toca
            os.utime(record, (0, 0))
        assert jobs.apply_design(source, [target])[0] == ([], [])  # ya tenía el diseño
        assert series.volume_status(target) == series.STALE
        text = series.review_path(target).read_text(encoding="utf-8")
        assert "Moderno" in text and jobs.changes.undo("Saga") == ([], {})  # solo el diseño de la serie: la revisión, no
        assert series.review_path(target).read_text(encoding="utf-8") == text, "pudo cambiarla el usuario después"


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


def test_paragraph_profiles_survive_a_busy_or_damaged_file():
    """Con el archivo de perfiles ocupado, aprender de un libro borraba lo aprendido de todos los demás grupos."""
    from lnc.sesion import profiles
    from lnc.util import sidefiles

    saved = sidefiles.SETTINGS
    sidefiles.SETTINGS = TMP / "perfiles" / "ajustes.json"
    path = sidefiles.SETTINGS.parent / profiles.PROFILES_FILE
    samples = [(4, False)] * 6 + [(8, True)] * 6
    try:
        profiles._learn("Uno [Alfa].pdf", samples)
        profiles._learn("Dos [Beta].pdf", samples)
        before = path.read_bytes()
        read = Path.read_text

        def busy(self, *args, **kwargs):
            if self == path:
                raise PermissionError(13, "ocupado")
            return read(self, *args, **kwargs)

        Path.read_text = busy
        try:
            assert profiles._learn("Tres [Gamma].pdf", samples)[0] == "Gamma"
        finally:
            Path.read_text = read
        assert path.read_bytes() == before
        path.write_text(before.decode("utf-8")[:-40], encoding="utf-8")
        profiles._learn("Tres [Gamma].pdf", samples)
        assert list(profiles._read_profiles()) == ["Gamma"]
        assert path.with_name(path.name + ".bak").is_file(), "lo dañado se aparta, no se pierde"
    finally:
        sidefiles.SETTINGS = saved


def test_learned_paragraphs_can_be_undone_disabled_forgotten_and_recovered():
    """Deshacer las correcciones de un libro no quitaba lo aprendido de ellas, y nada dejaba verlo, apagarlo ni olvidarlo.
    Cinco correcciones que solo casan con ellas mismas tampoco mueven el umbral."""
    from lnc.motor import convert
    from lnc.sesion import profiles
    from lnc.util import sidefiles

    saved, sidefiles.SETTINGS = sidefiles.SETTINGS, TMP / "aprendido" / "ajustes.json"
    usual, new = convert.PARAGRAPH_SCORE, "Tomo 9 [Alfa].pdf"
    splits = [(2, True)] * 6 + [(5, True)] * 20 + [(-2, False)] * 40
    try:
        profiles._learn("Tomo 1 [Alfa].pdf", splits)
        profiles._learn("Tomo 1 [Alfa].pdf", splits)  # abrirlo otra vez no cuenta doble
        assert profiles._threshold(new) < usual and profiles.learned()[0]["fixes"] == 6, profiles.learned()
        profiles.change("Alfa", "off")
        assert profiles._threshold(new) == usual
        profiles.change("Alfa", "on")
        profiles.change("Alfa", "forget")
        assert profiles._threshold(new) == usual and profiles.learned()[0]["books"] == 0
        profiles._learn("Tomo 1 [Alfa].pdf", splits)
        assert profiles._threshold(new) == usual, "abrir el libro no trae lo que se olvidó"
        profiles.change("Alfa", "recover")
        assert profiles._threshold(new) < usual
        profiles._learn("Tomo 1 [Alfa].pdf", [])  # sus correcciones se deshicieron
        assert profiles._threshold(new) == usual and profiles.learned()[0]["books"] == 0
        lucky = [[(2, True)] * 5 + [(2, False)] * 1, [(2, False)] * 3 + [(5, True)] * 9]
        assert convert.learned_threshold(sum(lucky, []), books=lucky) == usual
        real = profiles._load_profiles

        def slow():  # entre leer y escribir, otra ventana guarda lo de su grupo
            data = real()
            if "Beta" not in data:
                with patch.object(profiles, "_load_profiles", real):
                    profiles._learn("Tomo 1 [Beta].pdf", splits)
            return data
        with patch.object(profiles, "_load_profiles", slow):
            profiles._learn("Tomo 1 [Gamma].pdf", splits)
        assert {"Beta", "Gamma"} <= set(real()), "lo de la otra ventana se borraba"
    finally:
        sidefiles.SETTINGS = saved


def test_review_with_damaged_edits_still_opens_the_book():
    from lnc.motor import convert
    from lnc.sesion import review

    book = convert.Book("", "", b"", [convert.Block("p", 1, "Uno.")], [])
    pdf = TMP / "Dañada.pdf"
    for edits in (7, "x", {"a": 1}, None, [3]):
        state = {"edits": edits, "rows": {}}
        review._review_path(pdf).write_text(json.dumps(state), "utf-8")
        assert review.replay_saved(pdf, book, state, False) == [], edits
