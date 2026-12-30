"""Complementos: los que fallan, se cuelgan o contestan mal no se llevan la aplicación; nada corre sin activarlo; y cada tipo llega a su
sitio de la ventana."""
import contextlib
import json
import os
import shutil
import time
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from lnc import ROOT
from lnc.motor import convert, ocr, plugins, translate
from lnc.motor.convert import BookError
from lnc.qt.qtk import messagebox
from lnc.util import sidefiles
from lnc.ventana import plugins as window
from tests.helpers import visible_window, wait_for

TMP = None
EXAMPLES = Path(ROOT) / "docs" / "complementos"
MAIN = "import json, sys, time\nr = json.load(open(sys.argv[1], encoding='utf-8'))\na = {}\n%s\njson.dump(a, open(sys.argv[2], 'w'))\n"


@contextlib.contextmanager
def place(name):
    folder = TMP / f"complementos-{name}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    # APPDATA: el proceso de trabajo busca los suyos por ahí
    with patch.dict(os.environ, APPDATA=str(folder)), patch.object(sidefiles, "SETTINGS", folder / sidefiles.APP_NAME / "ajustes.json"):
        yield folder
        for plugin in plugins.installed():
            plugins.remove(plugin.id)
        translate.use_plugins()


def make(folder, plugin_id, kind, code, on=True, **manifest):
    """Instala (y activa) un complemento cuyo programa es code, que lee r y escribe a."""
    source = folder / "origen" / plugin_id
    source.mkdir(parents=True, exist_ok=True)
    (source / plugins.MANIFEST).write_text(json.dumps({"id": plugin_id, "name": plugin_id.title(), "version": "1", "kind": kind, "contract": 1,
                                                       "run": "main.py"} | manifest), encoding="utf-8")
    (source / "main.py").write_text(MAIN % code, encoding="utf-8")
    plugins.install(source)
    if on:
        plugins.activate(plugin_id)
    return source


def fails(work, *args):
    try:
        work(*args)
    except BookError as e:
        return str(e)
    raise AssertionError("tenía que fallar")


def test_plugin_failures_stay_outside():
    with place("fallos") as folder:
        make(folder, "roto", "translate", "raise ValueError('se rompió algo')")
        for n in range(plugins.FAILS):
            said = fails(plugins.translate, "roto", ["Hola"], "es", "en")
        assert "se rompió algo" in said and "desactivado" in said, said
        plugin = plugins.installed()[0]
        assert not plugin.on and plugin.fails == plugins.FAILS and "ValueError" in plugin.last
        assert "no está activado" in fails(plugins.translate, "roto", ["Hola"], "es", "en")

        make(folder, "lento", "translate", "time.sleep(60)", timeout=1)
        started = time.monotonic()
        assert "No contestó en 1 s" in fails(plugins.translate, "lento", ["Hola"], "es", "en")
        assert time.monotonic() - started < 15

        make(folder, "corto", "translate", "a['texts'] = r['texts'][1:]")
        assert "no cumple el contrato" in fails(plugins.translate, "corto", ["uno", "dos"], "es", "en")
        make(folder, "avisa", "translate", "a['error'] = 'falta su programa'")
        assert "falta su programa" in fails(plugins.translate, "avisa", ["uno"], "es", "en")
        assert plugins.find("avisa").fails == 0, "decir que le falta algo no es fallar"


def test_plugins_only_run_as_the_user_left_them():
    with place("confianza") as folder:
        mark = folder / "corrio.txt"
        source = make(folder, "marca", "tool", f"open({str(mark)!r}, 'w').write('x')\na['changes'] = []", on=False)
        assert "no está activado" in fails(plugins.change, "marca", [], {}) and not mark.exists()
        plugins.activate("marca")
        plugins.change("marca", [], {})
        assert mark.exists()
        mark.unlink()
        (plugins.base() / "marca" / "main.py").write_text("otra cosa del todo", encoding="utf-8")
        assert plugins.installed()[0].changed and "no está activado" in fails(plugins.change, "marca", [], {})

        manifest = source / plugins.MANIFEST
        manifest.write_text(manifest.read_text(encoding="utf-8").replace('"contract": 1', '"contract": 9'), encoding="utf-8")
        assert "versión 9" in plugins.install(source).wrong and "versión 9" in fails(plugins.activate, "marca")
        manifest.write_text(manifest.read_text(encoding="utf-8").replace("main.py", "../fuera.py"), encoding="utf-8")
        assert "No se encuentra" in fails(plugins.install, source)
        bad = folder / "malo.lncomp"
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("../../fuera.txt", "x")
        assert "se salen" in fails(plugins.install, bad) and not list(folder.rglob("fuera.txt"))
        bad.write_bytes(b"no es un zip")
        assert "dañado" in fails(plugins.install, bad)


def test_plugin_reads_scans_and_translates():
    with place("lectores") as folder:
        make(folder, "lector", "ocr", "a['lines'] = [{'box': [10, 10, 90, 30], 'text': 'La  torre', 'sure': 0.5}, {'box': [0, 0, 0, 0], 'text': 'x'}]")
        assert plugins.read_image("lector", Image.new("L", (100, 50), 255), ["spa"], False) == [([10, 10, 90, 30], "La torre", 0.5)]
        assert ocr.clean_settings({"reader": "lector"})["reader"] == "lector"
        make(folder, "eco", "translate", "a.update(texts=[t.upper() for t in r['texts']], src='en')")
        translate.use_plugins()
        assert translate.ENGINES["Eco (complemento)"]["kind"] == "plugin-eco"
        found = translate.services.ask("plugin-eco", ["hello", "bye"], "en", "es")
        assert list(found[0]) == ["HELLO", "BYE"], found
        plugins.activate("eco", False)
        translate.use_plugins()
        assert "Eco (complemento)" not in translate.ENGINES


def test_plugins_in_the_window():
    """Los tres sitios: aviso en el informe, cambio con un solo deshacer y formato en «Exportar como»; y el ejemplo de docs/."""
    with place("ventana") as folder, patch.object(messagebox, "askyesno", return_value=True):
        novel = folder / "libro.md"
        novel.write_text("# Uno\n\n" + "\n\n".join(f"Ella miró la *torre* {n}." for n in ("alta", "baja", "rota")) + "\n\nLlovía mucho.\n", encoding="utf-8")
        make(folder, "copia", "export", "open(r['out'], 'wb').write(open(r['source'], 'rb').read())\na['notes'] = ['Sin índice']",
             formats=[{"ext": ".xyz", "name": "Prueba"}], source="html")
        make(folder, "lluvia", "tool", "a['changes'] = [{'id': p['id'], 'text': p['text'].replace('<i>', '').replace('</i>', '')"
             ".replace('Llovía', 'Nevaba')} for p in r['document']['paragraphs']]")
        root, h = visible_window(sidefiles.SETTINGS)
        try:
            h.open_path(str(novel))
            wait_for(lambda: h.book is not None and not h.done)
            win = window.show(h)
            win.parts["install"](EXAMPLES / "repeticiones")
            assert not plugins.active("analyse")
            win.parts["toggle"]()
            win.parts["probe"]()
            wait_for(lambda: not h.done)
            assert "Prueba correcta" in win.parts["detail"].toPlainText()
            win.close()

            window.analyse(h, plugins.active("analyse")[0])
            wait_for(lambda: not h.done)
            assert [i.title for i in window.issues(h)] == ["3 párrafos seguidos empiezan por «ella»"]
            assert any(i.kind == "plugin-repeticiones" for i in h.quality_report()), "no llegó al informe"

            before = [convert._plain(b) for b in h.book.blocks]
            window.change(h, plugins.active("tool")[0])
            wait_for(lambda: not h.done)
            h.plugin_changes.accept_changes()
            after = [convert._plain(b) for b in h.book.blocks]
            assert [a for a, b in zip(after, before) if a != b] == ["Nevaba mucho."], after  # las cursivas perdidas no pasan
            h.undo()
            assert [convert._plain(b) for b in h.book.blocks] == before

            out = folder / "salida.xyz"
            with patch("lnc.ventana.app.files.filedialog.asksaveasfilename", return_value=str(out)):
                h.export_as(".xyz", "Prueba", window._write_plugin, "copia", "html")
                wait_for(lambda: not h.done)
            assert "Ella miró" in out.read_text(encoding="utf-8")
        finally:
            root.destroy()
