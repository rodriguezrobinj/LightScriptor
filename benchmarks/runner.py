"""Línea de órdenes del laboratorio: list, run, replay y compare. Códigos de salida: 0, todo pasó; 1, algún caso falló o hay
regresiones; 2, orden mal escrita; 3, la campaña quedó incompleta (tiempo, disco o cancelada)."""
import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

from benchmarks import core, pool, report

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "benchmarks" / "reports"
DEFAULT_SEED = 42017


def chosen(args):
    """Familias que piden --engine, --category y --difficulty, con los casos que tocan a cada una."""
    families = [f for f in core.load().values()
                if (args.engine == "all" or f.engine in args.engine.split(","))
                and (not args.category or any(part in f.name for part in args.category.split(",")))
                and (not args.difficulty or f.difficulty in args.difficulty.split(","))
                and (args.level in f.levels if f.levels else args.level != "endurance")]
    shares = {}
    for f in families:
        shares[f.engine] = shares.get(f.engine, 0) + f.weight
    plan = []
    for f in families:
        count = args.cases or core.LEVELS[args.level]
        if count is None:
            count = max(1, round(core.AREAS[core.ENGINES[f.engine]] * f.weight / shares[f.engine]))
        elif not args.cases and f.weight < 1:
            count = max(1, round(count * f.weight))
        plan.append((f, min(count, f.variants)))
    return plan


def interleaved(plan, seed):
    """Una vuelta a todas las familias antes de repetir ninguna: si se acaba el tiempo, todas tienen casos."""
    most = max((count for _, count in plan), default=0)
    return [(f.key, seed, n) for n in range(most) for f, count in plan if n < count]


def campaign(plan, args, folder, root):
    """Ejecuta un plan y deja el informe en folder. Devuelve (resumen, resultados)."""
    folder.mkdir(parents=True, exist_ok=True)
    options = {k: v for k, v in vars(args).items() if k not in ("run", "out") and v not in (None, "")}
    env = report.environment(root, {k: v.resolve().name if isinstance(v, Path) else v for k, v in options.items()})
    jobs = interleaved(plan, args.seed)
    rows, log = {}, folder / "cases.jsonl"
    stamp = folder / "code.txt"
    if args.resume and log.is_file():
        if stamp.read_text(encoding="utf-8") != env["code"]:
            sys.exit(f"No se puede reanudar «{folder}»: el código del motor ya no es el mismo. Usa otra carpeta con --out.")
        rows = {k: r for k, r in report.read_cases(folder).items() if r["status"] != core.CANCELLED}
        jobs = [j for j in jobs if core.case_id(core.FAMILIES[j[0]], j[1], j[2]) not in rows]
        print(f"Se reanuda: {len(rows)} casos ya hechos, {len(jobs)} por hacer.", flush=True)
    elif log.is_file():
        sys.exit(f"«{folder}» ya tiene una campaña. Usa --resume para seguirla u otra carpeta con --out.")
    stamp.write_text(env["code"], encoding="utf-8")
    start, said = time.monotonic(), time.monotonic()
    saved = 0
    with open(log, "a", encoding="utf-8") as out, tempfile.TemporaryDirectory(
            prefix="lnepub-lab-", dir=args.temp, ignore_cleanup_errors=True) as temp:
        def note(result, files):
            nonlocal said, saved
            rows[result["id"]] = result
            out.write(json.dumps(result, ensure_ascii=False) + "\n")
            out.flush()
            if result["status"] == core.FAILED and files and saved < args.keep_mb * 1e6:
                place = folder / "failures" / result["id"]
                place.mkdir(parents=True, exist_ok=True)
                for name, data in files.items():
                    (place / name).write_bytes(data)
                    saved += len(data)
            if time.monotonic() - said > 15:
                said = time.monotonic()
                bad = sum(r["status"] == core.FAILED for r in rows.values())
                print(f"  {len(rows)} casos, {bad} fallidos, {said - start:.0f} s", flush=True)
        pending, reason = pool.run(jobs, temp, root, workers=args.workers, case_timeout=args.case_timeout,
                                   memory_mb=args.memory_mb, temp_mb=args.temp_mb, time_limit=args.time_limit, on_result=note)
    env["seconds"] = round(time.monotonic() - start, 1)
    return report.write(folder, list(rows.values()), env, pending, reason), rows


def tell(summary, folder):
    print(f"\n{'motor':14}{'casos':>7}{'aprob.':>8}{'fallos':>8}{'crít.':>7}{'tasa':>10}  {'mediana':>9}")
    for name, g in summary["engines"].items():
        print(f"{name:14}{g['cases']:7}{g['states'].get(core.PASSED, 0):8}{g['states'].get(core.FAILED, 0):8}{g['critical']:7}"
              f"{report.percent(g['pass_rate']):>10}  {g['median_s']:7.3f} s")
        for metric, v in g["metrics"].items():
            print(f"    {metric:44} {report.percent(v['rate']):>10}  ({v['hits']:g}/{v['total']:g})")
    worst = sorted(((g["states"].get(core.FAILED, 0), k) for k, g in summary["families"].items()), reverse=True)
    if worst and worst[0][0]:
        print("Familias con fallos:", ", ".join(f"{k} {n}/{summary['families'][k]['judged']}" for n, k in worst if n))
    others = {s: n for s, n in summary["total"]["states"].items() if s not in (core.PASSED, core.FAILED)}
    if others:
        print("Sin juzgar:", ", ".join(f"{s} {n}" for s, n in others.items()))
    if not summary["complete"]:
        print(f"INCOMPLETA: {summary['stopped']}. Quedan {summary['pending']} casos: repite la orden con --resume.")
    print(f"Informe: {folder / 'report.html'}")


def verdict(summary):
    return 3 if not summary["complete"] else 1 if summary["total"]["states"].get(core.FAILED) else 0


def run(args):
    plan = chosen(args)
    if not plan:
        sys.exit("Ninguna familia encaja con esos filtros. Mira «list».")
    folder = args.out or REPORTS / f"{args.engine.replace(',', '-')}-{args.level}-{args.seed}"
    if args.against:
        first, _ = campaign(plan, args, folder / "antes", args.against.resolve())
        second, _ = campaign(plan, args, folder / "después", args.engine_root.resolve())
        tell(second, folder / "después")
        return max(3 if not (first["complete"] and second["complete"]) else 0, differences(folder / "antes", folder / "después",
                                                                                              folder))
    summary, _ = campaign(plan, args, folder, args.engine_root.resolve())
    tell(summary, folder)
    return verdict(summary)


def listing(args):
    plan = chosen(args)
    for f, count in plan:
        print(f"{f.key:34}{f.difficulty:9}{f.lang:6}{count:6} casos  {f.doc.splitlines()[0] if f.doc else ''}")
    print(f"\n{len(plan)} familias, {sum(c for _, c in plan)} casos en el nivel «{args.level}»")
    return 0


def reduced(fam, seed, n, result, files, temp):
    """La versión más corta del caso que falla en lo mismo: (escala, resultado, archivos)."""
    from benchmarks.generators import text
    same = {c["name"] for c in result["failed"]}
    try:
        for step, scale in enumerate((0.05, 0.1, 0.2, 0.35, 0.5, 0.75)):
            text.SCALE, place = scale, Path(temp) / f"reducido-{step}"
            place.mkdir()
            shorter, kept = core.execute(fam, seed, n, place)
            if {c["name"] for c in shorter["failed"]} == same:
                return scale, {**shorter, "scale": scale}, kept
    finally:
        text.SCALE = 1.0
    return 1.0, result, files


def replay(args):
    """Repite un caso en este proceso y deja sus archivos, haya fallado o no."""
    with tempfile.TemporaryDirectory(prefix="lnepub-lab-", ignore_cleanup_errors=True) as temp:
        pool.sandbox(temp, args.engine_root.resolve())
        core.load()
        try:
            fam, seed, n = core.parse_id(args.case)
        except ValueError as e:
            sys.exit(str(e))
        place = Path(temp) / "caso"
        place.mkdir()
        result, files = core.execute(fam, seed, n, place)
        if args.reduce and result["status"] == core.FAILED:
            scale, result, files = reduced(fam, seed, n, result, files, temp)
            print(f"Reducido al {scale:.0%} de los párrafos.")
        folder = args.out or REPORTS / "replay" / result["id"]
        folder.mkdir(parents=True, exist_ok=True)
        for name, data in files.items():
            (folder / name).write_bytes(data)
        (folder / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{result['id']}: {result['status']} {result['reason']}\nCondiciones: {result['transforms']}")
    for c in result["failed"]:
        print(f"- {c['name']}{' (crítico)' if c['critical'] else ''}\n    esperado: {c['expected']}\n    obtenido: {c['got']}")
    for name, (hits, total) in result["counts"].items():
        print(f"  {name}: {hits:g}/{total:g}")
    print(f"Archivos: {folder}")
    return 0 if result["status"] == core.PASSED else 1 if result["status"] == core.FAILED else 3


def differences(before, after, folder):
    found = report.compare(before, after)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "comparison.json").write_text(json.dumps(found, ensure_ascii=False, indent=1), encoding="utf-8")
    (folder / "comparison.html").write_text(report.comparison_html(found), encoding="utf-8")
    for name, g in found["engines"].items():
        speed = f"  tiempo ×{g['time_ratio']}" if g["time_ratio"] else ""
        print(f"{name:14}{g['before']:6} -> {g['after']:6} de {g['cases']:6}  arreglados {g['fixed']}, rotos {g['broken']}, "
              f"críticos {g['critical_before']} -> {g['critical_after']}{speed}")
    if found["broken"]:
        print("Rotos:", ", ".join(found["broken"][:20]))
    if found["not_comparable"]:
        print(f"Fuera de la comparación, porque su contenido no es el mismo: {len(found['not_comparable'])}")
    print(f"Comparación: {folder / 'comparison.html'}")
    if not found["judged"]:
        print("No hay casos comparables.")
        return 3
    return 1 if found["broken"] or found["new_critical"] else 0


def folder_of(path):
    path = Path(path)
    return path.parent if path.suffix else path


def parser():
    main = argparse.ArgumentParser(prog="python -m benchmarks.runner", description="Laboratorio de los motores de LightScriptor.")
    commands = main.add_subparsers(dest="command", required=True)
    pick = argparse.ArgumentParser(add_help=False)
    pick.add_argument("--engine", default="all", help="motores separados por comas, o all: " + ", ".join(core.ENGINES))
    pick.add_argument("--category", default="", help="familias cuyo nombre contenga este texto (varios, con comas)")
    pick.add_argument("--difficulty", default="", help=", ".join(core.DIFFICULTIES))
    pick.add_argument("--level", choices=[*core.LEVELS, "comparative"], default="quick")
    pick.add_argument("--seed", type=int, default=DEFAULT_SEED)
    pick.add_argument("--cases", type=int, default=0, help="casos por familia (0, los del nivel)")
    where = argparse.ArgumentParser(add_help=False)
    where.add_argument("--engine-root", type=Path, default=ROOT, help="árbol del que se carga lnc/: así se mide otra revisión")
    where.add_argument("--out", type=Path, default=None, help="carpeta de resultados")
    commands.add_parser("list", parents=[pick], help="familias y casos de un nivel").set_defaults(run=listing)
    order = commands.add_parser("run", parents=[pick, where], help="ejecuta casos")
    order.add_argument("--against", type=Path, default=None, help="árbol de antes: mide los dos y los compara")
    order.add_argument("--offline", action="store_true", help="siempre es así: ningún caso puede salir a la red")
    order.add_argument("--resume", action="store_true", help="sigue la campaña de la misma carpeta")
    order.add_argument("--workers", type=int, default=2)
    order.add_argument("--time-limit", type=int, default=0, help="segundos de toda la campaña")
    order.add_argument("--case-timeout", type=int, default=120, help="segundos por caso")
    order.add_argument("--memory-mb", type=int, default=2500, help="memoria de cada proceso")
    order.add_argument("--temp", type=Path, default=None, help="carpeta de temporales")
    order.add_argument("--temp-mb", type=int, default=3000)
    order.add_argument("--keep-mb", type=int, default=60, help="archivos de casos fallidos que se guardan")
    order.set_defaults(run=run)
    again = commands.add_parser("replay", parents=[where], help="repite un caso")
    again.add_argument("--case", required=True)
    again.add_argument("--reduce", action="store_true", help="si falla, busca una versión más corta que falle en lo mismo")
    again.set_defaults(run=replay)
    both = commands.add_parser("compare", help="compara dos campañas")
    both.add_argument("--before", required=True)
    both.add_argument("--after", required=True)
    both.add_argument("--out", type=Path, default=REPORTS / "comparison")
    both.set_defaults(run=lambda a: differences(folder_of(a.before), folder_of(a.after), a.out))
    return main


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = parser().parse_args(argv)
    if getattr(args, "level", "") == "comparative":
        if args.command == "run" and not args.against:
            sys.exit("El nivel comparative necesita --against <árbol de antes>.")
        args.level = "standard"
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
