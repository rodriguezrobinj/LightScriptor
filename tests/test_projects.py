"""Proyectos portátiles, copias automáticas y asociación de archivos."""
import json
import os
import stat
import zipfile
from pathlib import Path
from unittest.mock import patch

from lnc.motor import convert
from lnc.sesion import backups, projects, translation, versions
from lnc.sesion.translation import exchange, store
from lnc.util import sidefiles
from tests.helpers import jpeg

TMP = None


def _settings(name):
    return patch.object(sidefiles, "SETTINGS", Path(TMP) / name / "ajustes.json")


def _data(name):
    return patch.object(sidefiles, "data_dir", lambda: Path(TMP) / name)


def _novel(name):
    """Un Markdown con una ilustración enlazada, revisión, versión, traducción a medias y borrador."""
    folder = Path(TMP) / name
    (folder / "img").mkdir(parents=True)
    (folder / "img" / "lámina 1.jpg").write_bytes(jpeg(40, 30))
    book = folder / "Novela.md"
    book.write_text("# Uno\n\nHola a todos.\n\n![lámina](img/l%C3%A1mina%201.jpg)\n\n![](img/perdida.png)\n\nAdiós a todos.\n", encoding="utf-8")
    cover = sidefiles.store_image(jpeg(20, 20), ".jpg")
    private = folder / "privada" / "logo.png"
    private.parent.mkdir()
    private.write_bytes(jpeg(10, 10))
    font = folder / "privada" / "Cerrada.ttf"
    font.write_bytes(b"no es una fuente libre")
    state = {"title": "Novela", "stage": "En revisión", "rows": {}, "blocks": 4, "cover": ["file", cover], "logo": str(private), "font": font.name,
             "font_file": str(font), "source_id": projects.identity(book), "pdf": projects.fingerprint(book),
             "epub_output": str(folder / "salida.epub")}
    sidefiles.write_json(projects.review_path(book), state)
    versions.append(book, {"name": "Primera", "date": "2026-12-29", "state": {"title": "Antes", "cover": ["file", cover]}})
    sidefiles.write_json(sidefiles.draft_path(book), {"texto": "a medio escribir"})
    return book


def test_project_roundtrip_and_paths():
    src = Path(TMP) / "novela.txt"
    src.write_text("Prólogo", encoding="utf-8")
    target = src.with_suffix(".lncproj")
    with patch.object(sidefiles, "SETTINGS", Path(TMP) / "a" / "cfg"):
        cover = sidefiles.store_image(b"picture", ".png")
        sidefiles.write_json(projects.review_path(src), {"stage": "Validado", "cover": ["file", cover],
                             "source_id": projects.identity(src), "epub_output": "old.epub"})
        projects.pack(src, target)
    with patch.object(sidefiles, "SETTINGS", Path(TMP) / "b" / "cfg"):
        other = Path(projects.unpack(target, TMP))
        state = json.loads(projects.review_path(other).read_text(encoding="utf-8"))
        assert state["stage"] == "Validado" and "epub_output" not in state
        assert other.read_bytes() == src.read_bytes() and other != src
        assert state["cover"][1] != cover and Path(state["cover"][1]).read_bytes() == b"picture"
        # uno del formato 1, que guardaba todo en project.json y sin huellas, se sigue abriendo
        name, old = "images/0123456789abcdef.png", Path(TMP) / "antiguo.lncproj"
        with zipfile.ZipFile(old, "w") as z:
            z.writestr("project.json", json.dumps({"format": projects.OLD, "folder": False, "name": src.name, "review": {
                "stage": "Validado", "cover": ["file", name], "source_id": projects.identity(src)}}))
            z.writestr("source/" + src.name, src.read_bytes())
            z.writestr(name, b"picture")
        # cortado justo antes de la revisión: ni carpeta a medias ni proyecto tocado, y a la segunda entra
        before, folders = old.read_bytes(), {p.name for p in Path(TMP).iterdir()}
        with patch.object(sidefiles, "write_json", side_effect=OSError("corte")):
            try:
                projects.unpack(old, TMP)
                raise AssertionError("no se cortó")
            except OSError:
                pass
        assert old.read_bytes() == before and {p.name for p in Path(TMP).iterdir()} == folders
        state = json.loads(projects.review_path(projects.unpack(old, TMP)).read_text(encoding="utf-8"))
        assert state["stage"] == "Validado" and Path(state["cover"][1]).read_bytes() == b"picture"
    with zipfile.ZipFile(target, "a") as z:
        z.writestr("source/../outside.txt", "bad")
    try:
        projects.unpack(target, TMP)
    except ValueError:
        return
    raise AssertionError("Se admitió una ruta fuera del proyecto")


def test_project_carries_work_to_another_computer():
    from lnc.motor import translate
    with _settings("uno"), _data("uno"):
        book = _novel("casa")
        opened = translation.open_book(book)
        opened.place([("Uno", ["Hola a todos.", "Adiós a todos."])])
        view = opened.view() if hasattr(opened, "view") else None
        assert view is None or view.done == {}
        opened.export()
        opened.close()
        sidefiles.write_json(exchange.path(book), {"version": 2, "src": "es", "dst": "en", "libro": store.new_id(), "done": {
            translate.key("Hola a todos."): {"text": "Hello everyone.", "hand": True}}, "apariciones": {}, "alternativas": {}})
        found = projects.survey(book)
        assert {name for name, _ in found.left} == {"Imagen img/perdida.png", "Cerrada.ttf"}, found.left
        target = Path(TMP) / "viaje.lncproj"
        projects.pack(book, target)
        with zipfile.ZipFile(target) as z:
            text = b"".join(z.read(n) for n in z.namelist() if n.endswith(".json")).decode("utf-8")
        assert str(Path(TMP)) not in text and json.dumps(str(Path(TMP)))[1:-1] not in text  # ninguna ruta de este equipo
        before = convert.analyze(book)
    with _settings("dos"), _data("dos"):  # otro equipo: preferencias vacías
        away = Path(TMP) / "otro equipo"
        away.mkdir()
        other = Path(projects.unpack(target, away))
        state = json.loads(projects.review_path(other).read_text(encoding="utf-8"))
        assert state["stage"] == "En revisión" and "epub_output" not in state and state["font_file"] == ""
        assert Path(state["cover"][1]).read_bytes() == jpeg(20, 20) and Path(state["logo"]).read_bytes() == jpeg(10, 10)
        assert [b.html for b in convert.analyze(other).blocks] == [b.html for b in before.blocks]
        assert [b.image for b in convert.analyze(other).blocks] == [b.image for b in before.blocks]
        saved = versions.load(other)[0]
        assert [v["name"] for v in saved] == ["Primera"] and Path(saved[0]["state"]["cover"][1]).is_file()
        assert "a medio escribir" in sidefiles.draft_path(other).read_text(encoding="utf-8")
        assert [v["text"] for v in translation.read(other)["done"].values()] == ["Hello everyone."]
        opened = translation.open_book(other)  # y el trabajo pendiente: los párrafos que faltaban
        try:
            assert [p.text for p in opened.places] == ["Hola a todos.", "Adiós a todos."] and len(opened.entries) == 1
        finally:
            opened.close()


def test_project_refuses_hostile_and_damaged_files():
    with _settings("tres"), _data("tres"):
        book = _novel("hostil")
        good = Path(TMP) / "bueno.lncproj"
        projects.pack(book, good)
        away = Path(TMP) / "destino"
        away.mkdir()

        def rebuilt(change, name="malo.lncproj"):
            """El proyecto bueno con sus entradas cambiadas por change(entradas, manifiesto)."""
            with zipfile.ZipFile(good) as z:
                entries = {i.filename: z.read(i) for i in z.infolist()}
            head = json.loads(entries["manifest.json"])
            more = change(entries, head) or []
            entries["manifest.json"] = json.dumps(head).encode()
            bad = Path(TMP) / name
            with zipfile.ZipFile(bad, "w", zipfile.ZIP_DEFLATED) as z:
                for info, data in [*entries.items(), *more]:
                    z.writestr(info, data)
            return bad

        def listed(name, data=b"x"):
            def change(entries, head):
                entries[name] = data
                head["files"][name] = [len(data), "0" * 64]
            return change

        def link(entries, head):
            info = zipfile.ZipInfo("source/enlace.png")
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            head["files"]["source/enlace.png"] = [1, ""]
            return [(info, b"x")]
        cases = [listed("source/../fuera.png"), listed("/abs.png"), listed("source/CON.png"), listed("source/C:x.png"),
                 listed("source/novela.MD"), listed("source/guion.py"), listed("plugins/malo.py"), listed("source/img"), link,
                 lambda e, h: e.update({"review.json": e["review.json"].replace(b"Novela", b"Alterada")}),
                 lambda e, h: e.pop("source/Novela.md") and None, lambda e, h: h.update(format=9),
                 listed("source/bomba.png", b"\0" * 30_000_000)]
        for n, change in enumerate(cases):
            bad = rebuilt(change)
            try:
                projects.unpack(bad, away)
            except (ValueError, zipfile.BadZipFile):
                assert not list(away.iterdir()), n  # sin restos de lo que empezó
            else:
                raise AssertionError(f"Se admitió el caso {n}")
        cut = Path(TMP) / "cortado.lncproj"
        cut.write_bytes(good.read_bytes()[:-200])
        try:
            projects.unpack(cut, away)
        except zipfile.BadZipFile:
            assert not list(away.iterdir())
        else:
            raise AssertionError("Se admitió un proyecto cortado")


def test_backups_rotate_and_come_back():
    with _settings("cuatro"), _data("cuatro"):
        book, options = _novel("copias"), {"keep": 2, "days": 0}
        path = projects.review_path(book)
        assert backups.make(book, options) and backups.make(book, options) is None  # sin cambios no hay otra
        for n, title in enumerate(("Dos", "Tres"), 1):
            state = json.loads(path.read_text(encoding="utf-8")) | {"title": title}
            sidefiles.write_json(path, state)
            made = backups.make(book, options)
            os.utime(made, (made.stat().st_mtime + n, made.stat().st_mtime + n))
        copies = backups.listing(book)
        assert [c["title"] for c in copies] == ["Tres", "Dos"] and copies[0]["origin"] == str(book.resolve())
        sidefiles.write_json(path, json.loads(path.read_text(encoding="utf-8")) | {"title": "Estropeado"})
        backups.restore(copies[1]["path"], book, {"keep": 9})
        assert json.loads(path.read_text(encoding="utf-8"))["title"] == "Dos"
        assert "Estropeado" in [c["title"] for c in backups.listing(book)]  # volver atrás no pierde lo que había
        away = Path(TMP) / "aparte"
        away.mkdir()
        other = projects.unpack(copies[1]["path"], away, source=copies[1]["origin"])
        assert Path(other).read_bytes() == book.read_bytes()


def test_file_association_is_reversible():
    from lnc.util import association
    if not association.available():
        return
    base = rf"Software\LightScriptor-prueba-{os.getpid()}"
    try:
        association._set(rf"{base}\.lncproj", "Otra.Aplicacion")
        association.register(base)
        assert association.registered(base)
        association.unregister(base)
        assert association._get(rf"{base}\.lncproj") == "Otra.Aplicacion" and not association._get(rf"{base}\{association.PROG_ID}")
    finally:
        association._drop(base)


def test_window_backups_and_recovery():
    from lnc.ventana import projects as window_projects
    from tests.helpers import alias, make_novel, visible_window, wait_for
    root, app = visible_window()
    try:
        app.pdf = make_novel()
        app.show_book(convert.analyze(app.pdf))
        app.title_var.set("Primero")
        assert app.save_review()
        app.backup_seen = None
        app.backup_now().join()
        assert app.backup_now() is None  # sin cambios no hay otra copia
        first = backups.listing(app.pdf)[0]
        place = Path(TMP) / "copias-ruta"
        place.mkdir()
        assert backups.folder(alias(place) / "a.pdf") == backups.folder(place / "a.pdf")  # la carpeta, escrita de otra forma
        app.title_var.set("Segundo")
        app.save_review()
        window_projects.copies(app)
        assert app.copies_window.isVisible()
        app.copies_window.close()
        window_projects.recover(app, first["path"])
        assert wait_for(lambda: app.book is not None and not app.done, 60) and app.title_var.get() == "Primero"
        assert {c["title"] for c in backups.listing(app.pdf)} == {"Primero", "Segundo"}
    finally:
        app.close()
