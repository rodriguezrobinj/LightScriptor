"""El motor de series (lnc/motor/series): índice de tomos, canon de nombres, avisos entre tomos y cambios en varias
revisiones a la vez; y su pestaña en el panel de serie."""
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QPoint

from lnc.motor import convert, series
from lnc.sesion.review import _fingerprint
from lnc.ventana.app import library
from tests.helpers import make_novel, time_ns, visible_window

TMP = None

STYLE = {"id": "est-sistema", "name": "Sistema", "props": {"bold": True}}
LETTER = {"id": "est-carta", "name": "Carta", "props": {"italic": True}}


@contextmanager
def own_index():
    """Carpeta de datos vacía: las series de otras pruebas no se mezclan."""
    with patch.dict(os.environ, APPDATA=str(TMP / f"datos-{time_ns()}")):
        yield


def review(folder, volume, name="Saga", stem=None, source=None, **state):
    """Un tomo con su revisión, sin analizar nada: devuelve su ruta. source: un libro de verdad que ya existe."""
    folder.mkdir(parents=True, exist_ok=True)
    pdf = source or folder / f"{stem or f'{name} {volume}'}.pdf"
    if not source:
        pdf.write_bytes(f"%PDF {pdf}".encode())
    state = {"pdf": _fingerprint(pdf), "blocks": 1, "rows": {"0": ["Capítulo", "Uno", "✓"]}, "edits": [],
             "series": name, "volume": volume, "title": f"{name} {volume}", **state}
    series.review_path(pdf).write_text(json.dumps(state), encoding="utf-8")
    return pdf


def saved(pdf):
    return json.loads(series.review_path(pdf).read_text(encoding="utf-8"))


def book(*lines):
    return convert.Book("Libro", "", b"", [convert.Block("p", 1, line) for line in lines], [])


def test_series_joins_folders_and_sorts_volumes():
    """Los tomos de dos carpetas salen juntos y en orden («2.5» entre 2 y 10, «Extra» al final), con el índice aunque
    solo uno esté en recientes. Una copia de un tomo en otra carpeta no lo repite, ni el Word exportado de un tomo que
    se abrió en la app (sigue en recientes, suelto), y un índice roto usa su copia."""
    with own_index():
        a, b = TMP / f"a-{time_ns()}", TMP / f"b-{time_ns()}"
        first = [review(a, v) for v in ("10", "2", "Extra")]
        other = [review(b, v) for v in ("1", "2.5", "2")]
        for pdf in other:
            series.register_volume(pdf, saved(pdf))
        found, = series.discover_series([str(first[0])])
        assert [v.volume for v in found.volumes] == ["1", "2", "2.5", "10", "Extra"], found.volumes
        assert Path(found.volumes[1].path) == first[1], found.volumes[1]
        assert series.missing_volumes(found) == [3, 4, 5, 6, 7, 8, 9]
        copy = TMP / f"copia-{time_ns()}.docx"
        convert.write_docx(book("Texto."), [], copy)
        series.review_path(copy).write_text(json.dumps(saved(first[1])), encoding="utf-8")
        shelf, loose = library.shelves([str(first[1]), str(copy)], {})
        assert [v["volume"] for v in shelf[0][1]] == ["1", "2", "2.5", "10", "Extra"] and loose == [str(copy)], (shelf, loose)
        # lo mismo con la carpeta pedida y nada en recientes; «Saga» y «SAGA» son la misma serie
        review(b, "3", name="SAGA")
        found, = series.discover_series([], (a, b))
        assert [v.volume for v in found.volumes] == ["1", "2", "2", "2.5", "3", "10", "Extra"], found.volumes
        assert found.name == "Saga" and found.aliases == ("SAGA",), found
        series.save_series(found)
        index = next((Path(os.environ["APPDATA"]) / "LightScriptor" / "series").glob("*.json"))
        index.write_text("{roto", encoding="utf-8")
        assert [v.volume for v in series.load_series("saga").volumes] == ["1", "2", "2.5"]


def test_saving_a_review_updates_the_index_only_when_it_changes():
    """Cada guardado apunta el tomo; si nada cambió no se escribe, y al cambiar de serie deja la de antes."""
    with own_index():
        pdf = review(TMP / f"r-{time_ns()}", "1", name="Sag")
        series.register_volume(pdf, saved(pdf))
        state = {**saved(pdf), "series": "Saga"}
        series.review_path(pdf).write_text(json.dumps(state), encoding="utf-8")
        series.register_volume(pdf, state)
        assert series.load_series("Sag") is None and series.load_series("Saga").volumes[0].done == 1
        with patch.object(series.catalog, "save_series") as wrote:
            series.register_volume(pdf, state)
            assert not wrote.called
            series.register_volume(pdf, {**state, "rows": {"0": ["Capítulo", "Uno", ""]}})
            assert wrote.called


def test_catalog_rereads_an_atomically_replaced_review_with_the_same_date_and_size():
    with own_index():
        pdf = review(TMP / f"sello-{time_ns()}", "1", title="Ana")
        assert series.discover_series([], (pdf.parent,))[0].volumes[0].title == "Ana"
        series.register_volume(pdf, saved(pdf))
        path = series.review_path(pdf)
        before = path.stat()
        new = path.with_suffix(".nuevo")
        new.write_text(path.read_text(encoding="utf-8").replace('"Ana"', '"Eva"'), encoding="utf-8")
        os.utime(new, ns=(before.st_atime_ns, before.st_mtime_ns))
        new.replace(path)
        assert (path.stat().st_mtime_ns, path.stat().st_size) == (before.st_mtime_ns, before.st_size)
        assert series.discover_series([], (pdf.parent,))[0].volumes[0].title == "Eva"
        memo = {}
        series.read_volume(pdf, memo)
        read_text = Path.read_text

        def need_no_read(path, *args, **kwargs):
            assert path != series.review_path(pdf), "La revisión no cambió"
            return read_text(path, *args, **kwargs)

        with patch.object(Path, "read_text", need_no_read):
            assert series.read_volume(pdf, memo)["title"] == "Eva"
        with patch.object(Path, "read_text", side_effect=PermissionError(13, "en uso")):  # OneDrive la tiene ocupada
            assert series.read_volume(pdf, fresh := {})["title"] == ""
        assert series.read_volume(pdf, fresh)["title"] == "Eva"  # y no se queda vacía


def test_series_audit_accepts_an_index_with_an_old_digest():
    with own_index():
        pdf = review(TMP / f"indice-antiguo-{time_ns()}", "1")
        record = series.register_volume(pdf, saved(pdf))
        old = record.digests[series.path_key(pdf)]
        old.update(format=2, names={"Kaito": [9, 9]}, names_key=old["text_key"])  # leídos del texto entero del tomo
        del old["output"]
        series.save_series(record)
        loaded = series.load_series(record.name)
        assert loaded.digests[series.path_key(pdf)]["names"] == {"Kaito": [9, 9]}  # «Personajes» se quedaba vacío
        assert loaded.digests[series.path_key(pdf)]["stamp"] is None  # y la revisión se vuelve a leer
        assert [v.path for v in loaded.volumes] == [str(pdf)]
        assert series.audit_series(loaded) == []
        assert series.discover_series([], (pdf.parent,))[0].digests[series.path_key(pdf)]["title"] == "Saga 1"


def three_volumes(folder):
    """Tres tomos: el 3 escribe «Kayto», «Aincrat» y «sempai», y traduce otra cosa un término."""
    vols = [review(folder, "1", tr_glossary=[["Holy Sword", "Espada Santa"]], author="Ana", tr_notes="Kaito: el héroe"),
            review(folder, "2", tr_glossary=[["Holy Sword", "Espada Santa"]], author="Ana"),
            review(folder, "3", tr_glossary=[["Holy Sword", "Espada Sagrada"]], author="Eva",
                   tr_notes="Kaito: muere aquí\nRengoku: el traidor")]
    good = ["Entonces Kaito miró a Kairo, y Kairo entró en Aincrad con su senpai. —Dijo K-Kaito."] * 6
    texts = {str(vols[0]): book(*good), str(vols[1]): book(*good),
             str(vols[2]): book(*["Entonces Kayto miró a Kairo, y Kairo entró en Aincrat con su sempai y Rengoku."] * 6)}
    return vols, texts


def test_canon_finds_terms_written_differently_across_volumes():
    """El tomo 3 cambia un nombre, un lugar, un honorífico y un término traducido: sale un aviso de cada uno, con su
    arreglo. «Kaito» y «Kairo» conviven en cada tomo: son dos personajes; «K-Kaito» es un tartamudeo. Aplicado el
    arreglo, no queda aviso."""
    with own_index():
        folder = TMP / f"canon-{time_ns()}"
        vols, texts = three_volumes(folder)
        record, = series.discover_series([], (folder,))
        issues = series.audit_series(record, texts.get)
        swaps = {i.replace for i in issues if i.replace}
        assert swaps == {("Kayto", "Kaito"), ("Aincrat", "Aincrad"), ("sempai", "senpai"),
                         ("Espada Sagrada", "Espada Santa")}, swaps
        assert {i.volume_path for i in issues if i.replace} == {str(vols[2])}
        assert [i.volume_label for i in issues if i.kind == "metadato_serie"] == ["tomo 3"], issues
        canon = {e.canonical: e for e in series.build_canon(series.refresh_names(record, texts.get)).entries}
        assert canon["Kaito"].variants == {"Kayto": ["3"]} and canon["Kaito"].first_volume == "1", canon["Kaito"]
        assert canon["Aincrad"].kind == "lugar" and canon["Espada Santa"].term == "Holy Sword", canon
        for issue in issues:
            if issue.replace:
                series.apply_canon_replacement([issue.volume_path], *issue.replace)
        record, = series.discover_series([], (folder,))
        left = [i for i in series.audit_series(record, texts.get) if i.replace]
        assert not left, left
        assert series.same_term("Sitri", "Sytry") and not series.same_term("Tino", "Tina")  # Strange Grief 1 y 2
        assert ["Kayto", "Kaito"] in saved(vols[2])["replacements"] and "Kaito" in saved(vols[2])["glossary"]


def test_canon_keeps_whole_names_and_tells_people_from_things():
    """«First Steps» es un nombre y no dos, y solo es personaje quien hace cosas o lleva un título (en Strange Grief lo
    eran 423 de 438: «First», «Steps», «Reliquia»…). «Lucci», junto a tantas «Lucy», y «Krais», del tomo 1, no son
    erratas de «Lucy» ni de «Kris», que llega en el 3: el arreglo juntaría a dos personajes. «María» y «Maria» son la
    misma, aunque salgan las dos en cada tomo."""
    with own_index():
        folder = TMP / f"nombres-{time_ns()}"
        vols = [str(review(folder, v)) for v in "123"]
        text = ["Entonces Krai miró a Lucy Andrey, y Lucy abrió la Reliquia.", "Ayer Lucy habló con dos miembros de First Steps.",
                "Hoy First Steps vive en Zebrudia, como el resto de Zebrudia.", "Dicen que Lord Gladis tiene otra Reliquia.",
                "Entonces María sonrió, y María dijo que sí.", "Luego Maria se marchó."] * 6
        books = dict(zip(vols, (book(*text, "El cazador Lucci saludó a Krais en la puerta."), book(*text),
                                book(*text, *["Al final Kris respondió con calma."] * 6))))
        record, = series.discover_series([], (folder,))
        canon = series.build_canon(series.refresh_names(record, books.get)).entries
        assert {e.canonical: e.kind for e in canon} == {
            "Krai": "personaje", "Lucy": "personaje", "Andrey": "personaje", "Reliquia": "termino", "Kris": "personaje",
            "First Steps": "organizacion", "Zebrudia": "lugar", "Gladis": "personaje", "María": "personaje"}, canon
        assert {e.canonical: list(e.variants) for e in canon if e.variants} == {"María": ["Maria"]}, canon


def test_characters_up_to_a_volume_never_spoil_later_ones():
    """La página de personajes del tomo 2 no trae al traidor del 3 ni lo que el 3 cuenta del héroe, tampoco si el tomo 1
    heredó sus notas."""
    with own_index():
        folder = TMP / f"personajes-{time_ns()}"
        vols, texts = three_volumes(folder)
        state = saved(vols[0])
        state["tr_notes"] += "\nRengoku: el traidor"
        series.review_path(vols[0]).write_text(json.dumps(state), encoding="utf-8")
        record, = series.discover_series([], (folder,))
        record = series.refresh_names(record, texts.get)
        early = {e.canonical: e.notes for e in series.characters(record, "2")}
        late = {e.canonical: e.notes for e in series.characters(record, "3")}
        assert "Rengoku" not in early and early["Kaito"] == "el héroe", early
        assert late["Rengoku"] == "el traidor", late


def test_cli_batch_says_what_does_not_match_between_volumes():
    """lote --check-series avisa, antes de convertir, de los tomos revisados que no cuadran, y convierte igual. Una
    carpeta sin revisiones lo dice en vez de callar."""
    import io
    from contextlib import redirect_stdout

    from lnc.sesion import cli

    def run(folder):
        said = io.StringIO()
        with redirect_stdout(said):
            assert cli.main(["lote", str(folder), "-o", str(out), "--formato", "txt", "--check-series"]) == 0
        return said.getvalue()

    with own_index():
        folder, plain, out = (TMP / f"{n}-{time_ns()}" for n in ("cli-serie", "cli-suelto", "cli-salida"))
        for each in (folder, plain, out):
            each.mkdir()
        for volume, sword in (("1", "Espada Santa"), ("2", "Espada Santa"), ("3", "Espada Sagrada")):
            source = folder / f"Saga {volume}.md"
            convert.create_blank_file(source, title=f"Saga {volume}", author="Ana")
            review(folder, volume, source=source, tr_glossary=[["Holy Sword", sword]])
        said = run(folder)
        assert "Serie «Saga» (3 tomos)" in said and "[" in said.split("OK:")[0], said
        assert "tomo 3" in said and "Espada Sagrada" in said and said.count("OK:") == 3, said
        convert.create_blank_file(plain / "Suelto.md", title="Suelto", author="Ana")
        assert "ningún tomo" in run(plain)


def test_sync_design_copies_styles_with_backup():
    """Fusión: llegan los estilos con nombre y siguen los propios del tomo. Reemplazo: solo quedan los de la fuente y el
    que el texto del tomo usa, también si lo traía ya su EPUB de entrada. Siempre con .bak, sin tocar lo revisado y con
    el EPUB desfasado; una revisión dañada, o que es de otro archivo (la app la apartará), se queda como estaba."""
    folder = TMP / f"diseno-{time_ns()}"
    own = {"id": "est-propio", "name": "Propio", "props": {}}
    used = {"id": "est-usado", "name": "Usado", "props": {}}
    source = review(folder, "1", style="Moderno", named_styles=[STYLE, LETTER], glossary=["Kaito"])
    changed = dict(STYLE, props={"bold": False})
    edits = [[0, 1, '<p class="est-usado">Texto</p>']]
    targets = [review(folder, v, style="Clásico", template={"ornament": "❖"}, named_styles=[own, used, changed],
                      edits=edits, glossary=["Rengoku"]) for v in ("2", "3")]
    broken = review(folder, "4")
    series.review_path(broken).write_text("{roto", encoding="utf-8")
    foreign = review(folder, "7", style="Clásico")
    foreign.write_bytes(b"%PDF otro archivo con el mismo nombre")
    before = series.review_path(targets[0]).read_bytes()
    series.volume_epub(targets[0]).write_bytes(b"epub")
    result = series.sync_design(source, [targets[0], broken, foreign])
    assert result == ([targets[0]], [broken, foreign]) and saved(foreign)["style"] == "Clásico", result
    got = saved(targets[0])
    assert got["named_styles"] == [own, used, STYLE, LETTER] and got["style"] == "Moderno", got
    assert "template" not in got and got["edits"] == edits and got["rows"] and got["glossary"] == ["Rengoku"], got
    review_file = series.review_path(targets[0])
    assert review_file.with_name(review_file.name + ".bak").read_bytes() == before
    assert series.volume_status(targets[0]) == series.STALE
    assert series.review_path(broken).read_text(encoding="utf-8") == "{roto"
    assert series.sync_design(source, [targets[0]]).changed == []  # ya igual: ni se escribe ni se copia
    series.sync_design(source, [targets[1]], include_vocab=True, replace_styles=True)
    got = saved(targets[1])
    assert got["named_styles"] == [used, STYLE, LETTER] and got["glossary"] == ["Rengoku", "Kaito"], got
    epub = folder / "Saga 5.epub"
    text = [convert.Block("heading", 1, "Uno"), convert.Block("p", 1, "Texto", opening='<p class="est-usado">')]
    convert.write_epub(convert.Book("Saga 5", "", b"", text, [0]), [(0, "Uno")], epub)
    damaged = folder / "Saga 6.epub"
    damaged.write_bytes(b"no es un zip")
    for volume in (epub, damaged):
        state = {"pdf": _fingerprint(volume), "blocks": 2, "rows": {}, "edits": [], "named_styles": [own, used]}
        series.review_path(volume).write_text(json.dumps(state), encoding="utf-8")
    assert series.sync_design(source, [epub, damaged], replace_styles=True) == ([epub], [damaged])
    assert saved(epub)["named_styles"] == [used, STYLE, LETTER], saved(epub)
    assert saved(damaged)["named_styles"] == [own, used], "sin poder leer qué usa, no se le quita nada"


def test_series_sync_holds_the_same_lock_as_an_open_book():
    from types import SimpleNamespace
    from lnc.util import sidefiles
    from lnc.ventana.app import files

    folder = TMP / f"candado-{time_ns()}"
    source = review(folder, "1", style="Moderno")
    target = review(folder, "2", style="Clásico")
    path = series.review_path(target)
    before = path.read_bytes()
    other = SimpleNamespace(book_lock=None, lock_key=None)
    write_json = sidefiles.write_json
    attempts = []

    def race(out, state):
        if out == path:
            assert path.with_name(path.name + ".bak").read_bytes() == before
            opened = files.FilesMixin.lock_book(other, target)
            attempts.append(opened)
            if opened:
                write_json(path, {**saved(target), "title": "Corrección de la otra ventana"})
                files.FilesMixin.lock_book(other, None)
        return write_json(out, state)

    owner = SimpleNamespace(book=None, open_elsewhere=lambda _: False, fill_recent=lambda: None)
    volumes = [{"path": target, "stamp": (1,)}]
    with (own_index(), patch.object(sidefiles, "SETTINGS", folder / "ajustes.json"),
          patch.object(files.messagebox, "askyesno", return_value=True), patch.object(files.messagebox, "showinfo")):
        with patch.object(sidefiles, "write_json", side_effect=race):
            files.FilesMixin.align_series(owner, "Saga", source, volumes)
        assert attempts == [False], attempts
        assert saved(target)["style"] == "Moderno"
        assert files.FilesMixin.lock_book(other, target)
        try:
            write_json(path, {**saved(target), "style": "Clásico"})
            files.FilesMixin.align_series(owner, "Saga", source, volumes)
            assert saved(target)["style"] == "Clásico"
        finally:
            files.FilesMixin.lock_book(other, None)


def test_series_variant_is_only_applied_to_the_file_that_uses_it():
    with own_index():
        folder = TMP / f"tomo-repetido-{time_ns()}"
        common = [["Holy Sword", "Espada Santa"]]
        correct = review(folder, "1", stem="a", tr_glossary=common)
        wrong = review(folder, "1", stem="b", tr_glossary=[["Holy Sword", "Espada Sagrada"]])
        review(folder, "2", tr_glossary=common)
        record, = series.discover_series([], (folder,))
        issues = [i for i in series.audit_series(record) if i.replace]
        for issue in issues:
            series.apply_canon_replacement([issue.volume_path], *issue.replace)
        assert [(i.volume_path, i.volume_label) for i in issues] == [(str(wrong), "tomo 1")]
        assert saved(wrong)["replacements"] == [["Espada Sagrada", "Espada Santa"]]
        assert "replacements" not in saved(correct)


def test_new_volume_inherits_named_styles():
    """«Sistema» y «Carta» del tomo 1 están al abrir el 2 por primera vez, en la ventana y en el lote."""
    from lnc.sesion.conversion import _prepare

    folder = TMP / f"hereda-{time_ns()}"
    folder.mkdir()
    vols = [folder / f"Heredera - Volumen 0{n}.pdf" for n in (1, 2)]
    for pdf in vols:
        make_novel().replace(pdf)
    root, window = visible_window()
    try:
        window.pdf = vols[0]
        window.show_book(convert.analyze(vols[0]))
        window.book.named_styles = [STYLE, LETTER]
        window.save_review()
        assert _prepare(vols[1], {})[0].named_styles == [STYLE, LETTER]
        window.pdf = vols[1]
        window.show_book(convert.analyze(vols[1]))
        assert window.book.named_styles == [STYLE, LETTER], window.book.named_styles
        window.save_review()
        assert saved(vols[1])["named_styles"] == [STYLE, LETTER]
    finally:
        window.close()


def wait(root, window):
    limit = time.time() + 60
    while window.done and time.time() < limit:
        root.update()
        time.sleep(0.02)
    root.update()


def test_series_panel_checks_and_fixes_the_series():
    """La pestaña «Coherencia y canon» se comprueba sola en el proceso de trabajo; «Aplicar» arregla el tomo elegido (el
    abierto, en la ventana), «Sincronizar» copia el diseño y el informe se guarda. Un tomo sin número sale con su título
    entero."""
    from lnc.ventana import app, series_check

    folder = TMP / f"panel-{time_ns()}"
    folder.mkdir()
    names = [["Holy Sword", "Espada Santa"]]
    vols = [folder / "Panelera - Volumen 01.pdf"] + [
        review(folder, v, name="Panelera", stem=f"Panelera - Volumen 0{v}", tr_glossary=words, named_styles=[STYLE])
        for v, words in (("2", names), ("3", [["Holy Sword", "Espada Sagrada"]]), ("4", names))]
    extra = "Panelera y la bruja que no quería ser heroína, SS1"
    review(folder, "", name="Panelera", stem=extra, title=extra, tr_glossary=[["Holy Sword", "Espada Bendita"]])
    make_novel().replace(vols[0])
    with own_index():
        root, window = visible_window()
        try:
            window.pdf = vols[0]
            window.show_book(convert.analyze(vols[0]))
            window.series_var.set("Panelera")
            window.volume_var.set("1")
            window.tr_glossary = [["Holy Sword", "Espada Divina"]]
            window.style_var.set("Moderno")
            window.series_panel()
            win = window.series_window[0]
            check = win.check
            win.tabs.setCurrentIndex(1)
            assert window.done and not check.check_btn.isEnabled()  # en el proceso de trabajo, no aquí
            wait(root, window)
            shown = {check.table.set(i, "summary"): i for kind in check.table.get_children()
                     for i in check.table.get_children(kind)}
            wrong = [i for text, i in shown.items() if text.startswith(("«Espada Divina»", "«Espada Sagrada»"))]
            assert len(wrong) == 2, shown
            cell = check.table.visualItemRect(check.table.rows[next(i for text, i in shown.items() if "Bendita" in text)])
            cell.moveLeft(check.table.columnViewportPosition(1) + 5)
            assert check.table.full_text_at(cell.center() - QPoint(cell.width() // 2, 0)) is None, "título cortado"
            assert check.canon.set(check.canon.get_children()[0], "name") == "Espada Santa (Holy Sword)"
            with patch.object(series_check.messagebox, "askyesno", return_value=True), \
                    patch.object(series_check.messagebox, "showinfo") as told:
                check.table.selection_set("glosario_desviado")
                assert check.apply_btn.isEnabled()
                check.apply_btn.click()
                wait(root, window)
                assert ["Espada Divina", "Espada Santa"] in window.replacements
                assert ["Espada Sagrada", "Espada Santa"] in saved(vols[2])["replacements"]
                assert not [i for i in check.issues if i.replace], check.issues
                check.sync_btn.click()
                assert check.sync_window.parts["source"].currentData() == str(vols[0])
                check.sync_window.parts["start"]()
                wait(root, window)
                assert told.call_count == 2, told.call_args_list
            assert saved(vols[1])["style"] == saved(vols[2])["style"] == "Moderno"
            assert saved(vols[1])["named_styles"] == [STYLE]
            assert not [i for i in check.issues if i.kind == "diseno_desfasado"], check.issues
            out = folder / "informe.md"
            with patch.object(series_check.filedialog, "asksaveasfilename", return_value=str(out)):
                check.export_btn.click()
            text = out.read_text(encoding="utf-8")
            assert text.startswith("# Panelera\n") and "Espada Santa (Holy Sword)" in text, text
        finally:
            window.close()


def test_character_page_offers_the_ones_of_the_series():
    """«Página de personajes» propone los de los tomos anteriores, con su nota, y ninguno de los posteriores."""
    from lnc.ventana.app import metadata

    folder = TMP / f"pagina-{time_ns()}"
    with own_index():
        vols = [review(folder, "1", name="Reparto", tr_notes="Kaito: el héroe"),
                review(folder, "3", name="Reparto", tr_notes="Rengoku: el traidor")]
        for pdf in vols:
            series.register_volume(pdf, saved(pdf))
        root, window = visible_window()
        try:
            window.pdf = folder / "Reparto - Volumen 02.pdf"
            make_novel().replace(window.pdf)
            window.show_book(convert.analyze(window.pdf))
            assert (window.series_var.get(), window.volume_var.get()) == ("Reparto", "2")
            window.tr_notes = ""
            with patch.object(metadata.messagebox, "askyesno", return_value=True) as asked:
                window.character_page()
                wait(root, window)
            assert "1 personaje" in asked.call_args[0][1], asked.call_args
            parts = root.dialogs()[-1].parts
            assert [(r["name"].text(), r["note"].text(), r["check"].isChecked()) for r in parts["rows"]] == \
                [("Kaito", "el héroe", True)]
        finally:
            window.close()


def test_a_proposal_never_beats_what_someone_decided():
    """Lo que la IA propuso y nadie confirmó cede ante lo decidido en otro tomo, y lo de un tomo posterior no llega. Las fichas
    viajan por la serie: con ellas la IA sabe quién es alguien aunque lo llamen de otra forma."""
    from lnc.motor.translate.context import relevant_notes
    from lnc.sesion import series as jobs
    text = "Lady Mira and Rook climbed the Mountain to find the Silver Key and the Old Gate."
    with own_index():
        folder = TMP / f"fichas-{time_ns()}"
        review(folder, "1", lang="es", tr_glossary=[["Mountain", "Monte"], ["Silver Key", "Llave Rara"]],
               tr_notes="Mira: chica seria",
               tr_cards={"terms": {"Silver Key": {"state": "propuesta"}},
                         "people": {"Mira": {"gender": "mujer", "aliases": "Lady Mira, La Relojera", "manner": "de usted"}}})
        review(folder, "2", lang="es", tr_glossary=[["Silver Key", "Llave de Plata"], ["Old Gate", "Puerta Vieja"]],
               tr_cards={"terms": {"Old Gate": {"state": "propuesta"}}})
        mine = review(folder, "3", lang="es")
        review(folder, "4", lang="es", tr_notes="Rook: es el traidor", tr_glossary=[["Old Gate", "SECRETO"]],
               tr_cards={"people": {"Rook": {"gender": "SECRETO"}}})
        found = jobs.terms(mine, "Saga", "3", text, "es")
        own, guess = [["Mountain", "Cumbre"]], {"terms": {"Mountain": {"state": "propuesta"}}}
        proposed, decided = dict(found.glossary(own, guess)), dict(found.glossary(own, {}))
        notes = found.notes("Tono ligero", {})
        # sin número no se sabe qué tomos van después: de los personajes, nada
        loose = jobs.terms(mine, "Saga", "", text, "es")
    assert proposed == {"Mountain": "Monte", "Silver Key": "Llave de Plata"}, proposed  # Old Gate solo está propuesto
    assert decided["Mountain"] == "Cumbre" and found.conflicts(own) == {"Mountain": ("Monte", "1")}, decided
    assert "old gate" in found.guesses and "silver key" not in found.guesses, found.guesses
    assert notes.startswith("Tono ligero\nMira: mujer; trato: de usted;") and "chica seria" in notes and "SECRETO" not in notes, notes
    assert "Mira" in relevant_notes(notes, "—dijo La Relojera.", found.called()), "la llaman de otra forma"
    assert "Mira" not in relevant_notes(notes, "Rook siguió andando.", found.called())
    assert not loose.cards.get("people") and "Mira" not in loose.notes("", {}), loose
