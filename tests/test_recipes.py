"""Recetas: siete formatos de una vez, traducción con parada para revisar, tope de gasto, carpeta vigilada, fallos a medias y corte."""
import contextlib
import shutil
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pymupdf

from lnc.motor import translate
from lnc.motor.convert import BookError
from lnc.sesion import cli, recipes
from lnc.sesion.recipes import DONE, FAILED, PARTIAL, REVIEW, WAITING, stages
from lnc.sesion.translation import service, series_queue
from lnc.util import sidefiles
from lnc.ventana import recipes as window
from tests.helpers import alias, visible_window, wait_for
from tests.translation_tools import FakeTransport, offline

TMP = None
TEXT = """---
title: {title}
author: Autora
series: Faro
volume: {volume}
---

# Capítulo 1

La torre miraba al mar  y nadie subía de noche.

El guarda contó las barcas.Faltaba una.

# Capítulo 2

Volvió con la luz del alba y cerró la puerta.
"""
ENGLISH = """# Chapter 1

The tower looked at the sea and nobody went up at night.

The keeper counted the boats and one was missing.
"""


def here(work, *args, stop):
    """Como work.apart, en este proceso."""
    return None if stop.is_set() else work(*args)


@contextlib.contextmanager
def place(name, **files):
    """(carpeta con esos libros, su cola). La cola y los ajustes son de la prueba."""
    folder = TMP / f"recetas-{name}"
    shutil.rmtree(folder, ignore_errors=True)
    (folder / "libros").mkdir(parents=True)
    for stem, text in files.items():
        (folder / "libros" / f"{stem}.md").write_text(text, encoding="utf-8")
    with patch.object(sidefiles, "SETTINGS", folder / "datos" / "ajustes.json"):
        runs = recipes.Runs(work=here)
        try:
            yield folder / "libros", runs
        finally:
            runs.close()
            series_queue.close_all()
            service.close_all()


def recipe(**changes):
    return recipes.clean(recipes.load_recipes()["EPUB limpio"] | changes)


def go(runs, prefs=None):
    runs.start(prefs)
    runs.thread.join(60)
    assert not runs.active and not runs.error, runs.error
    return [i.state for i in runs.items]


def test_recipe_writes_seven_formats_and_redoes_only_what_changed():
    """Una receta saca los siete formatos corregidos sin tocar el original ni su revisión; al repetirla solo reescribe lo que cambia, y
    respeta el archivo que alguien tocó después."""
    with place("siete", Tomo1=TEXT.format(title="El faro", volume=1)) as (folder, runs):
        source = folder / "Tomo1.md"
        before = source.read_bytes()
        runs.add([source], "Todo", recipe(formats=list(recipes.FORMATS)))
        assert go(runs) == [DONE], (runs.items[0].why, runs.items[0].log)
        item = runs.items[0]
        assert set(item.outputs) == set(recipes.FORMATS) and source.read_bytes() == before
        made = {fmt: Path(o["path"]) for fmt, o in item.outputs.items()}
        assert all(p.is_file() for p in made.values()) and made["md"].name == "Tomo1 (LNC).md", made
        text = made["txt"].read_text(encoding="utf-8")
        assert "mar y nadie" in text and "barcas. Faltaba" in text and item.fixes, (text, item.fixes)
        with pymupdf.open(made["pdf"]) as doc:
            assert "Faltaba una" in "".join(p.get_text() for p in doc)
        assert not list(folder.glob("*.lnepub.json"))

        times = {fmt: p.stat().st_mtime_ns for fmt, p in made.items()}
        runs.add([source], "Todo", recipe(formats=list(recipes.FORMATS), stages=[*item.recipe["stages"], "maquetar"], theme="Manga"
                                          if "Manga" in recipes.model.design.GALLERY else next(iter(recipes.model.design.GALLERY))))
        made["docx"].write_bytes(b"corregido por mi")  # alguien trabaja ya sobre él
        assert go(runs) == [DONE]
        again = {fmt: Path(o["path"]) for fmt, o in runs.items[0].outputs.items()}
        assert again["txt"].stat().st_mtime_ns == times["txt"] and again["md"].stat().st_mtime_ns == times["md"]  # el tema no les afecta
        assert again["epub"].stat().st_mtime_ns != times["epub"]
        assert made["docx"].read_bytes() == b"corregido por mi" and again["docx"] != made["docx"] and again["docx"].is_file()


def test_recipe_translates_within_its_budget_and_waits_for_a_person():
    """Traduce, se para para que alguien lo mire y, dado por bueno, exporta sin volver a pagar. Sin tope no empieza; con el tope agotado
    se para y lo dice."""
    prefs = {"engine": "DeepSeek", "keys": {"DeepSeek": "x"}}
    mine = recipe(stages=["traducir", "validar"], src="en", review=["traducir"], formats=["txt", "epub"])
    with place("traducir", Uno=ENGLISH, Dos=ENGLISH.replace("tower", "bridge")) as (folder, runs), \
            patch.object(translate, "unprotect", lambda key: key):
        runs.add([folder / "Uno.md"], "Traducir", mine)
        assert go(runs, prefs) == [FAILED] and "tope" in runs.items[0].why, runs.items[0].why
        fake = FakeTransport()
        with offline(fake):
            runs.add([folder / "Uno.md"], "Traducir", mine | {"limits": {"requests": 50}, "total": {"usd": 1.0}})
            assert go(runs, prefs) == [REVIEW] and not runs.items[0].outputs, runs.items[0].log
            paid = len(fake.calls)
            runs.approve(runs.items[0])
            assert go(runs, prefs) == [DONE], runs.items[0].why
            assert len(fake.calls) == paid > 0 and runs.items[0].spent["requests"] == paid
            text = Path(runs.items[0].outputs["txt"]["path"]).read_text(encoding="utf-8")
            assert "ES:The keeper counted" in text and "ES:Chapter 1" in text, text
            runs.add([folder / "Dos.md"], "Traducir", mine | {"total": {"requests": paid}})
            assert go(runs, prefs)[1] == FAILED and len(fake.calls) == paid, runs.items[1].log
            assert not (folder / "Dos.txt").exists()
            runs.forget_spent("Traducir")
            runs.again(runs.items[1])
            assert go(runs, prefs)[1] == REVIEW, runs.items[1].why


def test_watched_folder_never_converts_its_own_output():
    """Con la salida en la misma carpeta, un libro nuevo se convierte una vez y nada de lo escrito vuelve a entrar, ni tras reabrir."""
    with place("vigilada", Viejo=TEXT.format(title="Viejo", volume=1)) as (folder, runs):
        mine = recipe(formats=["epub", "docx", "html", "txt", "md"], stages=[])
        watcher = recipes.Watcher(folder, "Vigilar", mine, recipes.books(folder))
        (folder / "Nuevo.md").write_text(TEXT.format(title="Nuevo", volume=2)[:80], encoding="utf-8")
        assert not watcher.poll(runs)
        (folder / "Nuevo.md").write_text(TEXT.format(title="Nuevo", volume=2), encoding="utf-8")  # aún se copiaba
        assert not watcher.poll(runs)
        assert [Path(i.path).name for i in watcher.poll(runs)] == ["Nuevo.md"]
        assert go(runs) == [DONE], runs.items[0].why
        fresh = recipes.Watcher(folder, "Vigilar", mine, [folder / "Viejo.md"])
        assert not any(w.poll(runs) for w in (watcher, watcher, fresh, fresh)), [i.path for i in runs.items]
        runs.made, runs.items[0].outputs = [], {}  # un corte justo antes de apuntar lo escrito
        assert not any(fresh.poll(runs) for _ in range(3)), [i.path for i in runs.items]


def test_command_line_repeats_a_folder_without_eating_its_own_output():
    """La orden «receta» sobre una carpeta, dos veces: la segunda no toma por libros los textos ni el informe de la primera; la simulación
    no escribe."""
    with place("orden", Libro=TEXT.format(title="Uno", volume=1)) as (folder, _):
        mine = folder.parent / "Mía.lnreceta"
        recipes.export_recipe("Mía", recipe(formats=["txt", "md", "html"], stages=["corregir"]), mine)
        assert cli.main(["receta", str(mine), str(folder), "--simular"]) == 0 and len(list(folder.iterdir())) == 1
        for where in (folder, folder, alias(folder)):  # la carpeta puede llegar escrita de otra forma
            assert cli.main(["receta", str(mine), str(where), "--informe", str(where / "informe.html")]) == 0
            assert len(list(folder.glob("*.*"))) == 5, sorted(folder.iterdir())
        assert cli.main(["receta", "no existe", str(folder)]) == 1


def test_a_failing_format_a_cut_and_two_books_with_one_name():
    """Un formato que falla no quita los demás; tras un corte la cola sigue; dos libros con el mismo nombre no se pisan, y la simulación
    lo dice sin escribir."""
    with place("fallos", Libro=TEXT.format(title="Uno", volume=1)) as (folder, runs):
        other = folder / "Libro.html"
        other.write_text("<html><head><title>Dos</title></head><body><h1>Capítulo 1</h1><p>Otro libro distinto.</p></body></html>",
                         encoding="utf-8")
        both, out = [folder / "Libro.md", other], folder / "salida"
        plan = [stages.look(str(both[0]), recipe(), str(out))]
        plan.append(stages.look(str(both[1]), recipe(), str(out), None, [plan[0]["outputs"][0]["path"]]))
        paths = [p["outputs"][0]["path"] for p in plan]
        assert paths[0] != paths[1] and not out.exists() and plan[0]["fixes"], plan
        runs.add(both, "Mío", recipe(formats=["epub", "pdf"]), out)
        runs.items[0].state = recipes.RUNNING  # la aplicación murió a mitad
        runs.save()
        runs.close()
        again = recipes.Runs(work=here)
        try:
            assert [i.state for i in again.items] == [WAITING, WAITING]
            with patch.object(cli, "_write_pdf", side_effect=BookError("sin sitio")):
                assert go(again) == [PARTIAL, PARTIAL] and "sin sitio" in again.items[0].why
            files = [Path(i.outputs["epub"]["path"]) for i in again.items]
            assert files[0] != files[1] and all(f.is_file() for f in files)
            for item in again.items:
                again.again(item)
            assert go(again) == [DONE, DONE]
            report = folder / "informe.html"
            recipes.write(again.items, report)
            assert "Faro" in report.read_text(encoding="utf-8") and "Uno" in report.read_text(encoding="utf-8")
            again.schedule("03:00", True, datetime(2026, 1, 1, 12))
            assert not again.due(datetime(2026, 1, 1, 23)) and again.due(datetime(2026, 1, 2, 3, 1))
            assert again.when == "2026-01-03T03:00:00" and again.items[0].state == WAITING
        finally:
            again.close()


def test_window_runs_a_recipe_and_keeps_what_was_edited():
    """La ventana guarda la receta tal como se dejó en sus campos, la pasa a un libro y sigue tras cerrarla; la carpeta vigilada con receta
    mete en la cola lo que llega."""
    with place("ventana", Libro=TEXT.format(title="Uno", volume=1)) as (folder, runs):
        root, app = visible_window()
        try:
            window.LIVE["runs"] = runs
            view = window.show(app).view
            view.edited.setCurrentText("Todos los formatos")
            for fmt, box in view.formats.items():
                box.setChecked(fmt in ("txt", "docx"))
            view.steps["corregir"].setChecked(False)
            view.limits.usd.setValue(1.5)
            view.save()
            kept = recipes.load_recipes()["Todos los formatos"]
            assert kept["formats"] == ["docx", "txt"] and "corregir" not in kept["stages"] and kept["limits"] == {"usd": 1.5}, kept
            view.which.setCurrentText("Todos los formatos")
            view.add([str(folder / "Libro.md")])
            view.toggle()
            view.win.close()
            assert wait_for(lambda: runs.items[0].state == DONE, 30), runs.items[0]
            assert (folder / "Libro.txt").is_file() and (folder / "Libro.docx").is_file()
            window.watch(app, folder, "Todos los formatos")
            (folder / "Otro.md").write_text(TEXT.format(title="Otro", volume=2), encoding="utf-8")
            for _ in range(2):
                window.tick(app)
            assert wait_for(lambda: len(runs.items) == 2 and runs.items[1].state == DONE, 30), runs.items
            view = window.show(app).view
            view.table.selection_set(runs.items[1].id)
            assert "Otro.txt" in view.detail.toPlainText(), view.detail.toPlainText()
            out = folder / "Informe.json"  # en el proceso de trabajo, con la barra en esta ventana
            with patch.object(window.filedialog, "asksaveasfilename", return_value=str(out)), patch.object(app, "open_external") as opened:
                view.report()
                assert view.win.findChild(window.qtk.WorkBar)
                assert wait_for(lambda: opened.called, 30) and "Otro" in out.read_text(encoding="utf-8")
        finally:
            window.LIVE.clear()
            app.close()


def test_recipe_cli_permission_before_sending():
    """Ni --aprobar ni una clave guardada autorizan por sí solos el envío. La simulación no da permiso."""
    import json
    from lnc.motor import privacy
    from lnc.sesion.recipes import command
    with place("permisos", Uno=ENGLISH) as (folder, _):
        mine = folder.parent / "Libro.lnreceta"
        name = "Google (gratis, sin clave)"
        data = recipe(stages=["traducir"], engine=name, formats=["txt"], limits={"requests": 10})
        recipes.export_recipe("Libro", data, mine)
        argv = ["receta", str(mine), str(folder / "Uno.md")]
        with patch.object(recipes.Runs, "_translate", side_effect=AssertionError("salió texto")) as send:
            assert cli.main([*argv, "--simular"]) == 0
            assert cli.main([*argv, "--aprobar"]) == 1
            send.assert_not_called()
        order, secret = recipes.engine_for({}, data)
        sidefiles.SETTINGS.write_text(json.dumps({"sends": [privacy.translation(name).key]}), encoding="utf-8")
        command._authorize(order, secret)
        sidefiles.SETTINGS.write_text("{", encoding="utf-8")
        try:
            command._authorize(order, secret)
        except BookError as error:
            assert "permiso" in str(error)
        else:
            raise AssertionError("guardó el permiso de otro tomo")
