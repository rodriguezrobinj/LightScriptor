"""Descubre y reparte las pruebas entre procesos."""
import argparse
import ast
from fnmatch import fnmatchcase
import hashlib
from importlib import import_module
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import traceback

from tests import REPO_ROOT


MODULES = [
    "test_architecture",
    "test_benchmarks",
    "test_sesion",
    "test_pdf_structure",
    "test_pdf_lines",
    "test_pdf_structure_engine",
    "test_pdf_title_art",
    "test_pdf_structure_stress",
    "test_pdf_structure_megavolume",
    "test_pdf_images",
    "test_artwork_engine",
    "test_pdf_styles",
    "test_reference",
    "test_publication", "test_projects", "test_grammar_advanced", "test_series_bible",
    "test_ocr", "test_bilingual", "test_narrative", "test_lettering", "test_workspaces", "test_recipes", "test_plugins", "test_installer", "test_visual", "test_audiobook",
    "test_opds", "test_sync",
    "test_compare", "test_fidelity", "test_assistant",
    "test_epub_output",
    "test_design_engine",
    "test_epub_unused",
    "test_faithful_epub",
    "test_docx_input",
    "test_ebook_input",
    "test_text_and_export",
    "test_export_engine",
    "test_export_and_delivery",
    "test_pdf_typeset",
    "test_japanese_books",
    "test_pdf_live",
    "test_pdf_live_modes",
    "test_window_previews_and_images",
    "test_window_options",
    "test_window_reviews_and_versions",
    "test_window_series",
    "test_series_engine",
    "test_window_search_and_commands",
    "test_editor_sheet",
    "test_editor_separators",
    "test_editor_frames",
    "test_editor_frame_tools",
    "test_editor_picture_actions",
    "test_editor_navigation",
    "test_editor_source_text",
    "test_editor_glossary",
    "test_editor_format_painter",
    "test_editor_code",
    "test_editor_css_panel",
    "test_editor_manual_files",
    "test_editor_history",
    "test_editor_writing_goals",
    "test_editor_spelling_and_marks",
    "test_editor_review_tools",
    "test_editor_marks",
    "test_editor_assistant",
    "test_qt_controls_and_theme",
    "test_web_preview_and_sync",
    "test_web_lector",
    "test_web_sheet_editing",
    "test_quality_and_typography",
    "test_quality_language",
    "test_quality_style",
    "test_logging_and_workers",
    "test_translation",
    "test_translation_protection", "test_translation_engine", "test_translation_store", "test_translation_remote", "test_translation_window",
    "test_external_tools",
]


MOTOR = "test_pdf_*,test_epub_output,test_epub_unused,test_faithful_epub,test_docx_input,test_ebook_input," \
        "test_text_and_export," \
        "test_export_and_delivery,test_quality_and_typography"
# --cambios: prefijo de ruta → módulos que la prueban; manda el primero que encaja. Una ruta de código sin área
# (lnc/qt, lnc/util, tests/helpers.py…) la usa todo: pide la suite entera.
AREAS = [
    ("lnc/motor/translate", "test_translation*,test_editor_assistant,test_editor_source_text,test_publication"),
    ("lnc/motor/grammar", "test_quality_and_typography,test_external_tools,test_editor_review_tools,test_grammar_advanced,test_series_engine"),
    ("lnc/motor/upscale", "test_external_tools"),
    ("lnc/motor/export", "test_export_engine,test_text_and_export,test_docx_input,test_export_and_delivery,test_architecture,test_reference,test_compare,test_japanese_books"),
    ("lnc/motor/artwork", "test_artwork_engine,test_pdf_images,test_window_previews_and_images,test_architecture"),
    ("lnc/util/association", "test_projects"),
    ("lnc/motor/dialogue", "test_narrative"),
    ("lnc/motor/series/narrative", "test_narrative,test_series_bible"),
    ("lnc/motor/translate/extract", "test_narrative"),
    ("lnc/ventana/narrative", "test_narrative"),
    ("lnc/motor/artwork/lettering", "test_lettering"),
    ("lnc/ventana/lettering", "test_lettering"),
    ("lnc/ventana/engines", "test_lettering,test_bilingual,test_narrative"),
    ("lnc/sesion/recipes", "test_recipes,test_architecture"),
    ("lnc/motor/audio", "test_audiobook,test_architecture"),
    ("lnc/sesion/audiobook", "test_audiobook,test_architecture"),
    ("lnc/ventana/audiobook", "test_audiobook"),
    ("lnc/sesion/opds", "test_opds,test_architecture"),
    ("lnc/ventana/catalog", "test_opds"),
    ("lnc/sesion/webdav", "test_sync,test_architecture"),
    ("lnc/sesion/sync", "test_sync,test_architecture"),
    ("lnc/util/credentials", "test_sync,test_architecture"),
    ("lnc/ventana/sync", "test_sync"),
    ("lnc/motor/plugins", "test_plugins,test_architecture"),
    ("lnc/util/pluginhost", "test_plugins,test_architecture"),
    ("lnc/ventana/plugins", "test_plugins"),
    ("docs/complementos", "test_plugins"),
    ("installer", "test_installer"),
    ("licencias/", "test_installer"),
    ("lnc/ventana/recipes", "test_recipes"),
    ("lnc/ventana/workspaces", "test_workspaces,test_window_*"),
    ("lnc/ventana/devices", "test_workspaces,test_window_previews_and_images"),
    ("lnc/ventana/tour", "test_workspaces"),
    ("lnc/ventana/app/tabs", "test_workspaces"),
    ("lnc/ventana/app/session", "test_workspaces"),
    ("lnc/ventana/app/word_view", "test_workspaces"),
    ("lnc/sesion/word_page", "test_workspaces"),
    ("lnc/sesion/page_blocks", "test_workspaces,test_window_*,test_faithful_epub,test_docx_input"),
    ("lnc/motor/bilingual", "test_bilingual,test_architecture"),
    ("lnc/ventana/bilingual", "test_bilingual"),
    ("lnc/motor/ocr", "test_ocr,test_architecture"),
    ("lnc/ventana/scan_editor", "test_ocr"),
    ("lnc/motor/series", "test_series_engine,test_window_series,test_translation,test_architecture,test_publication,test_series_bible"),
    ("lnc/sesion/translation/", "test_translation*,test_editor_source_text,test_architecture"),
    ("lnc/sesion/series", "test_series_engine,test_window_series,test_translation,test_editor_assistant,test_architecture"),
    ("lnc/motor/online_metadata", "test_window_series"),
    ("lnc/motor/quality", "test_quality_and_typography,test_quality_language,test_quality_style,test_window_search_and_commands,test_external_tools,test_translation,test_window_options,test_architecture"),
    ("lnc/motor/design", "test_design_engine,test_epub_output,test_window_options,test_editor_css_panel,test_architecture,test_reference,test_japanese_books"),
    ("lnc/motor/typeset", "test_visual,test_pdf_typeset,test_pdf_live,test_pdf_live_modes,test_export_and_delivery,test_architecture,test_reference,test_japanese_books"),
    ("lnc/motor/fidelity", "test_fidelity,test_publication,test_compare,test_pdf_live,test_architecture"),
    ("lnc/ventana/fidelity", "test_fidelity,test_publication,test_compare"),
    ("lnc/ventana/assistant", "test_assistant,test_workspaces"),
    ("lnc/ventana/options_table", "test_window_options,test_workspaces,test_assistant"),
    ("lnc/motor/compare", "test_fidelity,test_publication,test_compare,test_architecture"),
    ("lnc/motor/", MOTOR),
    ("lnc/editor/websheet/", "test_web_*"),
    ("lnc/editor/webview", "test_web_*"),
    ("lnc/editor/", "test_editor_*,test_web_*,test_pdf_live,test_pdf_live_modes"),
    ("lnc/ventana/translation/", "test_translation*"),
    ("lnc/sesion/cli", "test_text_and_export,test_design_engine,test_series_engine,test_architecture"),
    ("lnc/sesion/", "test_projects,test_sesion,test_pdf_live,test_pdf_live_modes,test_window_*,test_export_and_delivery,test_logging_and_workers,test_architecture,test_reference,test_publication"),
    ("lnc/ventana/unused.py", "test_epub_unused,test_architecture"),
    ("lnc/ventana/app/epubcheck.py", "test_epub_unused,test_export_and_delivery"),
    ("lnc/ventana/", "test_window_*,test_ebook_input,test_export_and_delivery,test_logging_and_workers,test_reference,test_publication"),
    ("tests/datos/visual", "test_visual"),
    ("benchmarks/", "test_benchmarks"),
    ("tests/datos/", "test_ebook_input"),
    ("lnc/util/registro", "test_logging_and_workers"),
    ("fonts/", "test_epub_output,test_visual,test_japanese_books"),
    ("dict/", "test_editor_spelling_and_marks"),
]
# Rutas que ninguna prueba lee.
QUIET = ("docs/", ".github/", ".claude/", ".gitignore", "LICENSE", "LightScriptor.spec")


def _git(*args, env=None):
    return subprocess.run(["git", *args], cwd=REPO_ROOT, env=env, capture_output=True, check=True,
                          text=True, encoding="utf-8").stdout


def changed_files(base="master"):
    """Lo que cambió respecto de base: commits de la rama, cambios sin commit y archivos nuevos."""
    out = (_git("diff", "-z", "--name-only", f"{base}...HEAD") + _git("diff", "-z", "--name-only", "HEAD")
           + _git("ls-files", "-z", "--others", "--exclude-standard"))
    return {name for name in out.split("\0") if name}


def patterns_for(files):
    """Patrones de --solo que prueban esos archivos, o None si hace falta la suite entera."""
    chosen = {"test_architecture"}  # barata, y vigila las capas que cualquier cambio puede romper
    for name in files:
        if name.startswith(QUIET) or name.endswith(".md"):
            continue
        if name.startswith("tests/test_") and name.endswith(".py"):
            if (REPO_ROOT / name).exists():  # una borrada no es un patrón válido
                chosen.add(Path(name).stem)
            continue
        area = next((modules for prefix, modules in AREAS if name.startswith(prefix)), None)
        if area is None:
            return None
        chosen.update(area.split(","))
    return ",".join(sorted(chosen))


def tree_id():
    """Hash de los archivos de trabajo (versionados y nuevos no ignorados) sin tocar el índice real; None sin git."""
    try:
        with tempfile.TemporaryDirectory(prefix="lnepub-") as tmp:
            index = Path(tmp) / "index"
            # copia del índice real: conserva su caché de fechas y git no vuelve a leer cada archivo
            index.write_bytes((REPO_ROOT / _git("rev-parse", "--git-path", "index").strip()).read_bytes())
            env = {**os.environ, "GIT_INDEX_FILE": str(index)}
            _git("add", "-A", env=env)
            return _git("write-tree", env=env).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _stamp():
    """Archivo, dentro de .git, con la huella con la que pasó cada módulo por última vez."""
    return REPO_ROOT / _git("rev-parse", "--git-path", "lnc-suite-ok").strip()


def file_ids():
    """{ruta: hash} de los archivos de trabajo, o None sin git."""
    tree = tree_id()
    if tree is None:
        return None
    entries = (entry.split("\t", 1) for entry in _git("ls-tree", "-r", "-z", tree).split("\0") if entry)
    return {path: info.split()[2] for info, path in entries}


def _test_imports():
    """{módulo: módulos de prueba que usa}, él incluido y siguiendo la cadena: unos toman ayudas de otros."""
    uses = {module: {module, *re.findall(r"\btests\.(test_\w+)",
                                         (Path(__file__).parent / f"{module}.py").read_text(encoding="utf-8"))}
            for module in MODULES}
    for _ in MODULES:
        uses = {module: set().union(*(uses.get(name, {name}) for name in names)) for module, names in uses.items()}
    return uses


def fingerprints(files):
    """Huella de cada módulo: los archivos que prueba según AREAS, los que usa todo y los suyos."""
    imports = _test_imports()
    inputs = {module: [sys.version] for module in MODULES}
    for name, blob in sorted(files.items()):
        if name.startswith(QUIET) or name.endswith(".md"):
            continue
        if name.startswith("tests/test_") and name.endswith(".py"):
            modules = [m for m in MODULES if Path(name).stem in imports[m] or m == "test_architecture"]
        else:
            area = next((modules for prefix, modules in AREAS if name.startswith(prefix)), "*")
            modules = [m for m in MODULES if m == "test_architecture"
                       or any(fnmatchcase(m, pattern) for pattern in area.split(","))]
        for module in modules:
            inputs[module].append(f"{name} {blob}")
    return {module: hashlib.sha256("\n".join(lines).encode()).hexdigest() for module, lines in inputs.items()}


def _passed():
    try:
        saved = json.loads(_stamp().read_text(encoding="utf-8"))
    except (OSError, ValueError):  # no existe, o es el sello antiguo (un solo hash)
        return {}
    return saved if isinstance(saved, dict) else {}


def results(tests, lines):
    """(módulos con todas sus pruebas correctas, módulos con algún FAIL). Si una parte se cayó, ninguno pasa."""
    said = {parts[1]: parts[0] for parts in map(str.split, lines) if len(parts) == 3 and parts[0] in ("ok", "FAIL")}
    crashed = any(line.startswith("FAIL la parte") for line in lines)
    names = {}
    for module, name in tests:
        names.setdefault(module, []).append(said.get(name))
    return ({m for m, found in names.items() if not crashed and all(r == "ok" for r in found)},
            {m for m, found in names.items() if "FAIL" in found})


def _remember(tests, lines, before):
    """Apunta los módulos que pasaron, salvo los que cambiaron mientras corrían."""
    now = fingerprints(file_ids() or {})
    good, bad = results(tests, lines)
    passed = {m: mark for m, mark in _passed().items() if m not in bad}
    passed.update({m: before[m] for m in good if before[m] == now[m]})
    _stamp().write_text(json.dumps(passed, indent=1), encoding="utf-8")


def slowest(lines, count=10):
    """Las pruebas más lentas según las líneas «ok nombre 1.2s» / «FAIL nombre 1.2s»."""
    times = []
    for line in lines:
        parts = line.split()
        if len(parts) == 3 and parts[0] in ("ok", "FAIL") and parts[2].endswith("s"):
            try:
                times.append((float(parts[2][:-1]), parts[1]))
            except ValueError:
                pass
    times.sort(reverse=True)
    return times[:count]


def _print_slowest(lines):
    top = slowest(lines)
    if top:
        print("\nMás lentas:")
        for secs, name in top:
            print(f"  {secs:6.1f} s  {name}")


def _test_names(path):
    tree = ast.parse(path.read_bytes(), filename=str(path))
    return [node.name for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")]


def discover():
    """Devuelve los pares (módulo, prueba) en el orden del reparto."""
    directory = Path(__file__).parent
    missing = [path.stem for path in sorted(directory.glob("*.py"))
               if path.stem not in MODULES and _test_names(path)]
    if missing:
        raise ValueError(f"Módulos de pruebas ausentes de MODULES: {', '.join(missing)}")

    tests = []
    seen = set()
    for module in MODULES:
        for name in _test_names(directory / f"{module}.py"):
            if name in seen:
                raise ValueError(f"Nombre de prueba duplicado: {name} ({module})")
            seen.add(name)
            tests.append((module, name))
    return tests


def select(tests, solo):
    """Filtra por nombre de prueba o de módulo, con comodines; un archivo vale por su módulo.
    Devuelve las pruebas elegidas y los patrones que no eligieron ninguna."""
    patterns = {Path(p.strip()).stem if p.strip().endswith(".py") else p.strip() for p in solo.split(",")}
    patterns.discard("")
    hit = {p: [t for t in tests if fnmatchcase(t[1], p) or fnmatchcase(t[0], p)] for p in patterns}
    chosen = {t for found in hit.values() for t in found}
    return [t for t in tests if t in chosen], {p for p, found in hit.items() if not found}


def no_modal_dialogs():
    """Sin pantalla, un aviso modal bloquearía la prueba: los que ninguna prueba espera se apuntan y responden «No»."""
    from lnc.qt import qtk

    def show(icon, title, message, buttons, parent, first=None):
        test = next((f.name for f in reversed(traceback.extract_stack()) if f.name.startswith("test_")), "?")
        print("aviso no previsto:", title, "·", (message or "").splitlines()[:1], "· en", test)

    show.real = qtk._MessageBox._show  # para la prueba que necesita el aviso de verdad
    qtk._MessageBox._show = staticmethod(show)


def _run_tests(part, parts, tests, lines=None):
    """Ejecuta una parte en este proceso. Devuelve cuántas pruebas fallaron; apunta sus resultados en lines."""
    failed = 0
    lines = [] if lines is None else lines
    # El prefijo lnepub- permite que el hook de limpieza borre restos de una parte interrumpida.
    with tempfile.TemporaryDirectory(prefix="lnepub-test-", ignore_cleanup_errors=True) as tmp:
        temp = Path(tmp)
        # Antes de importar Qt y la app. Los procesos de trabajo heredan este entorno.
        for var in ("APPDATA", "LOCALAPPDATA"):
            os.environ[var] = str(temp / var.lower())
        os.environ["LNC_SIN_CHROMIUM"] = "1"
        no_modal_dialogs()
        logging.getLogger().addHandler(logging.NullHandler())
        from lnc.ventana import app
        from lnc.util import sidefiles
        from tests import helpers

        sidefiles.SETTINGS = temp / "ajustes.json"
        helpers.TMP = temp
        app.App.may_send = lambda self, flow, parent=None: True  # la pregunta tiene su prueba (test_translation_window)
        selected = tests[part::parts]
        modules = {}
        for module_name, _ in selected:
            if module_name not in modules:
                module = import_module(f"tests.{module_name}")
                if hasattr(module, "TMP"):
                    module.TMP = temp
                modules[module_name] = module
        for module_name, name in selected:
            start = time.perf_counter()
            try:
                getattr(modules[module_name], name)()
                lines.append(f"ok {name} {time.perf_counter() - start:.1f}s")
                print(lines[-1], flush=True)
            except Exception:
                failed += 1
                lines.append(f"FAIL {name} {time.perf_counter() - start:.1f}s")
                print(lines[-1])
                traceback.print_exc()
                sys.stdout.flush()
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication
    if QApplication.instance():  # el portapapeles de Qt puede provocar un fallo al salir
        QApplication.clipboard().clear()
        # las vistas de Chromium con deleteLater, como al acabar exec(): destruidas al salir de Python, se caía
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    return failed


# s sin acabar ninguna prueba: la parte está colgada. No es un límite total, que cortaba suites lentas pero sanas
# (la prueba más lenta vista en local tardó 95 s)
STALL_LIMIT = 300


def _quiet_crashes():
    """Un proceso hijo que aborta (Qt, Chromium) se cierra y deja su código: Windows lo dejaba esperando a su
    ventana de error, sin cerrar, y la suite esperaba con él (CI colgada 10 minutos)."""
    if sys.platform != "win32":
        return
    import ctypes
    ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)  # sin ventanas de error críticos ni de fallo
    try:
        ctypes.cdll.ucrtbase._set_abort_behavior(0, 0x1 | 0x2)  # abort(): sin mensaje ni informe a Windows
    except (OSError, AttributeError):
        pass


def _wait_parts(runs, limit=STALL_LIMIT, pause=0.5):
    """Espera a los procesos [(proceso, registro)]; para el que lleva limit segundos sin acabar una prueba.
    Devuelve sus códigos de salida."""
    codes = [None] * len(runs)
    done = [0] * len(runs)
    since = [time.monotonic()] * len(runs)
    while True:
        for i, (proc, log) in enumerate(runs):
            if codes[i] is not None:
                continue
            codes[i] = proc.poll()
            if codes[i] is not None:
                continue
            with open(log.name, encoding="utf-8", errors="replace") as written:
                count = sum(line.startswith(("ok ", "FAIL ")) for line in written)
            if count != done[i]:
                done[i], since[i] = count, time.monotonic()
            elif time.monotonic() - since[i] > limit:  # cuenta como caída, con lo que llegó a escribir
                proc.kill()
                codes[i] = proc.wait()
                log.seek(0, os.SEEK_END)
                log.write(f"\nparte parada: {limit} s sin acabar ninguna prueba\n")
        if None not in codes:
            return codes
        time.sleep(pause)


def _run_parallel(parts, tests, launcher, only, every=None):
    """Reparte la suite en parts procesos, cada uno con su propia carpeta temporal (TEMP): dos pruebas a la vez no
    ven los archivos de la otra. Muestra la salida de cada parte al acabar. Devuelve el código de salida."""
    # la salida de las partes, a un archivo en cp1252: una letra que no cabe («❮») tiraba el lanzador y el resultado
    sys.stdout.reconfigure(errors="replace")
    start = time.time()
    with tempfile.TemporaryDirectory(prefix="lnepub-test-", ignore_cleanup_errors=True) as root:
        runs = []
        for part in range(parts):
            temp = Path(root) / f"parte{part}"
            temp.mkdir()
            log = open(temp.with_suffix(".log"), "w+", encoding="utf-8", errors="replace")
            env = {**os.environ, "TEMP": str(temp), "TMP": str(temp), "TMPDIR": str(temp), "PYTHONIOENCODING": "utf-8"}
            # -X faulthandler: si el proceso se cae (código 3221225477) deja la pila de Python en su salida
            args = [sys.executable, "-X", "faulthandler", str(launcher), "--parte", f"{part}/{parts}"]
            if only is not None:
                args.extend(["--solo", only])
            proc = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, env=env)
            runs.append((proc, log))
        ok = failed = 0
        codes = _wait_parts(runs)
        for part, ((_, log), code) in enumerate(zip(runs, codes)):
            log.seek(0)
            output = log.read()
            log.close()
            print(output, end="")
            lines = output.splitlines()
            if every is not None:
                every.extend(lines)
            ok_here = sum(line.startswith("ok ") for line in lines)
            failed_here = sum(line.startswith("FAIL ") for line in lines)
            ok, failed = ok + ok_here, failed + failed_here
            done = {line.split()[1] for line in lines if line.startswith(("ok ", "FAIL ")) and len(line.split()) > 1}
            undone = [name for _, name in tests[part::parts] if name not in done]
            if undone or (code and not failed_here):
                failed += 1  # se cayó (con o sin un FAIL antes): las que quedaban no pasan por buenas
                # todas hechas y aun así un código: se cayó al cerrar (orden de destrucción de Qt/WebEngine), no en una prueba
                crash = (f"FAIL la parte {part + 1} de {parts} terminó con el código {code} " +
                         (f"y {len(undone)} pruebas sin hacer, desde {undone[0]}" if undone else
                          "al salir del proceso, con todas sus pruebas hechas"))
                print(crash)
                if every is not None:
                    every.append(crash)
    print(f"\n{ok} correctas, {failed} con FAIL en {time.time() - start:.0f} s ({parts} procesos)")
    return 1 if failed else 0


def main(launcher):
    parser = argparse.ArgumentParser()
    parser.add_argument("--cambios", action="store_true",
                        help="los módulos de las áreas que cambiaron respecto de master (sin commit incluido), "
                             "menos los que ya pasaron con su código actual")
    parser.add_argument("--si-hace-falta", action="store_true",
                        help="la suite entera, menos los módulos que ya pasaron con su código actual")
    parser.add_argument("--parte", metavar="K/N")
    parser.add_argument("--paralelo", type=int, metavar="N")
    parser.add_argument("--solo", metavar="PRUEBA[,PRUEBA...]",
                        help="pruebas o módulos por nombre o patrón: test_a,test_pdf_*,tests/test_web_sheet_editing.py")
    args = parser.parse_args()
    tests = every = discover()
    if args.cambios:
        if args.solo is not None:
            parser.error("--cambios y --solo no van juntos")
        files = changed_files()
        args.solo = patterns_for(files)
        print("--cambios:", "toda la suite" if args.solo is None else args.solo, flush=True)
    if args.solo is not None:
        tests, unknown = select(tests, args.solo)
        if unknown:
            parser.error(f"Pruebas desconocidas: {', '.join(repr(name) for name in sorted(unknown))}")

    if args.parte is not None:
        part, parts = map(int, args.parte.split("/"))
        _quiet_crashes()
        return int(bool(_run_tests(part, parts, tests)))
    files = file_ids()
    prints = fingerprints(files) if files is not None else None
    if prints is not None and (args.cambios or args.si_hace_falta):
        passed = _passed()
        left = [test for test in tests if passed.get(test[0]) != prints[test[0]]]
        if not left:
            print("Todos esos módulos ya pasaron con su código actual: no se repiten.")
            return 0
        if len(left) < len(tests):
            print(f"{len(tests) - len(left)} pruebas ya pasaron con su código actual; faltan {len(left)}.", flush=True)
            tests, args.solo = left, ",".join(dict.fromkeys(module for module, _ in left))
    # pocas pruebas en un proceso: arrancar cuatro (Qt, la app) cuesta más de lo que se gana
    default_parts = 1 if len(tests) < 40 else min(4, os.cpu_count() or 1)
    parts = args.paralelo if args.paralelo is not None else default_parts
    lines = []
    if parts > 1:
        code = _run_parallel(parts, tests, launcher, args.solo, lines)
    else:
        code = int(bool(_run_tests(0, 1, tests, lines)))
    _print_slowest(lines)
    if prints is not None:
        _remember(every, lines, prints)
    return code
