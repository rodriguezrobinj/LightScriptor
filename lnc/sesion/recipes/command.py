"""La orden «receta»: las recetas sin abrir la ventana, para el Programador de tareas o un guion. Lleva su propia cola: la de la ventana
puede estar trabajando a la vez."""
import json
import sys
import time
from pathlib import Path

from lnc.motor import convert, privacy, translate
from lnc.util import sidefiles

from ..translation.store import Busy
from . import model, report, stages, watch
from .queue import DONE, FAILED, PARTIAL, PAUSED, REVIEW, Runs, cost, engine_for

EACH = 10  # segundos entre dos vistazos a la carpeta vigilada


def add_parser(sub):
    p = sub.add_parser("receta", help="Lleva uno o varios libros por una receta: reconocer, limpiar, traducir, corregir, maquetar, "
                                      "validar y exportar a varios formatos.")
    p.add_argument("nombre", nargs="?", help="Nombre de la receta o un archivo .lnreceta. Sin él, las enseña todas.")
    p.add_argument("entradas", nargs="*", help="Libros o carpetas. Sin ninguno, sigue con lo que quedó pendiente en la cola.")
    p.add_argument("-o", "--salida", default="", help="Carpeta de destino; por defecto la de la receta o la de cada libro.")
    p.add_argument("--simular", action="store_true", help="Dice qué haría, qué costaría y dónde saldría, sin escribir nada.")
    p.add_argument("--aprobar", action="store_true", help="Da por revisado lo que esté esperando a una persona y sigue.")
    p.add_argument("--vigilar", metavar="CARPETA", help="Convierte cada libro nuevo de esa carpeta hasta pulsar Ctrl+C.")
    p.add_argument("--informe", metavar="ARCHIVO", help="Guarda al final el informe por serie (.html o .json).")
    p.add_argument("--cola", default="ordenes", help="Nombre de la cola, para llevar varias a la vez.")


def _here(work, *args, stop):
    return None if stop.is_set() else work(*args)


def _setting(name, kind):
    try:
        saved = json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8")).get(name)
        return saved if isinstance(saved, kind) else kind()
    except (OSError, ValueError, AttributeError):
        return kind()


def _authorize(order, secret):
    """Se comprueba cada tomo, también al reanudar y al vigilar. Aprobar una revisión no autoriza envíos."""
    flow = privacy.for_order(order, secret)
    if not privacy.allowed(flow, _setting("sends", list)):
        raise convert.BookError(f"Falta permiso para enviar a {order.engine}. Revisa el destino en la ventana de Recetas. {flow.to}")


def preview(path, recipe, folder, taken, prefs):
    """[renglón] de lo que haría con un tomo."""
    seen = stages.look(path, recipe, folder, None, taken)
    out = [f"{seen['title'] or Path(path).stem}: {seen['verdict']}"]
    if seen["fixes"]:
        names = {**model.CLEAN, **model.FIX}
        out.append("  Arreglos: " + ", ".join(f"{names[k][0].lower()} ({n})" for k, n in seen["fixes"].items()))
    if seen["waiting"] is not None:
        out.append("  Traducir: " + cost(seen["waiting"], recipe, prefs))
        if seen["waiting"]:
            order, secret = engine_for(prefs, recipe)
            out.append(privacy.for_order(order, secret).notice)
    out += [f"  Saldría: {o['path']}" + (" (lo reemplaza)" if o["replaces"] else "") for o in seen["outputs"]]
    return out + [f"  AVISO: {note}" for note in seen["notes"]], seen


def _recipe(name):
    if name.lower().endswith(model.EXT):
        return model.import_recipe(name)
    found = model.load_recipes()
    match = next((n for n in found if n.casefold() == name.casefold()), None)
    if match is None:
        raise convert.BookError(f"No hay ninguna receta «{name}». Están: {', '.join(found)}.")
    return match, found[match]


def _follow(runs):
    """Espera a que la cola acabe, contando cada tomo; Ctrl+C la pausa sin perder nada."""
    told = set()
    while True:
        active = runs.active
        for item in list(runs.items):
            if item.id not in told and item.state in (DONE, PARTIAL, FAILED, REVIEW):
                told.add(item.id)
                if notice := next((text for _, text in reversed(item.log) if text.startswith("Créditos de la traducción.")), ""):
                    print(notice, flush=True)
                files = ", ".join(Path(o["path"]).name for o in item.outputs.values())
                bad = item.state in (PARTIAL, FAILED)
                print(f"{'ERROR' if bad else 'OK' if item.state == DONE else 'REVISAR'}: {Path(item.path).name}: "
                      + (item.why or files), file=sys.stderr if bad else sys.stdout, flush=True)
        if not active:
            return
        try:
            time.sleep(0.2)
        except KeyboardInterrupt:
            print("Pausando: se acaba lo que está en marcha.", flush=True)
            runs.pause()


def _simulate(paths, recipe, folder, prefs):
    taken, errors = [str(p) for p in paths], 0
    for path in paths:
        try:
            said, seen = preview(str(path), recipe, folder, taken, prefs)
            taken += [o["path"] for o in seen["outputs"]]
            print("\n".join(said))
        except (convert.BookError, OSError) as e:
            errors += 1
            print(f"ERROR: {path.name}: {e}", file=sys.stderr)
    return 1 if errors else 0


def run(args):
    if not args.nombre:
        for name, recipe in model.load_recipes().items():
            print(f"{name}: {', '.join(model.STAGES[s].lower() for s in recipe['stages'])} · "
                  f"{', '.join(model.FORMATS[f] for f in recipe['formats'])}")
        return 0
    translate.use_plugins()
    name, recipe = _recipe(args.nombre)
    if wrong := model.problems(recipe):
        raise convert.BookError(" ".join(wrong))
    if args.informe and Path(args.informe).suffix.lower() not in (".html", ".json"):
        raise convert.BookError("El informe se guarda en .html o en .json.")
    if not args.cola.replace("-", "").replace("_", "").isalnum() or args.cola == "cola":  # «cola» es la de la ventana
        raise convert.BookError("El nombre de la cola solo lleva letras, números y guiones, y no puede ser «cola».")
    if gone := next((e for e in args.entradas if not Path(e).exists()), None):
        raise convert.BookError(f"No existe «{gone}».")
    prefs, folder = _setting("translate", dict), args.salida or recipe["out"]
    try:
        runs = Runs(args.cola, _here, authorize=_authorize)
    except Busy:
        raise convert.BookError(f"La cola «{args.cola}» la tiene otra orden: espera o usa otra con --cola.") from None
    try:
        paths = [p.resolve() for entry in map(Path, args.entradas) for p in (watch.books(entry, runs) if entry.is_dir() else [entry])]
        if args.simular:
            return _simulate(paths, recipe, folder, prefs)
        runs.add(paths, name, recipe, folder)
        if args.aprobar:
            for item in runs.items:
                runs.approve(item)
        for item in runs.items:
            runs.hold(item, False)
        runs.start(prefs)
        _follow(runs)
        if args.vigilar and not runs.paused:
            if not Path(args.vigilar).is_dir():
                raise convert.BookError(f"«{args.vigilar}» no es una carpeta.")
            watched = Path(args.vigilar).resolve()
            watcher = watch.Watcher(watched, name, recipe | {"out": folder}, watch.books(watched, runs))
            print(f"Vigilando {args.vigilar}. Ctrl+C para acabar.", flush=True)
            try:
                while True:
                    if watcher.poll(runs):
                        runs.start(_setting("translate", dict))
                        _follow(runs)
                    time.sleep(EACH)
            except KeyboardInterrupt:
                pass
        if args.informe:
            report.write(runs.items, args.informe)
            runs.wrote(args.informe)
            print(f"Informe: {args.informe}")
        if runs.error:
            raise convert.BookError(runs.error)
        states = [i.state for i in runs.items]
        waiting = states.count(REVIEW)
        if waiting:
            print(f"{convert.counted(waiting, 'tomo espera', 'tomos esperan')} tu revisión: mira los archivos y repite con --aprobar.")
        return 1 if any(s in (FAILED, PARTIAL, PAUSED) for s in states) else 0
    finally:
        runs.close()
