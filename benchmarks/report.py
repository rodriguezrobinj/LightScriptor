"""Resumen, tabla e informe HTML de una campaña, y comparación de dos."""
import csv
import hashlib
import gzip
import html
import json
import os
import platform
import subprocess
import sys
from collections import Counter, defaultdict
from importlib import metadata
from pathlib import Path

from benchmarks import stats
from benchmarks.core import AREAS, BLOCKED, CANCELLED, ENGINES, FAILED, FAMILIES, GENERATOR_VERSION, PASSED, SKIPPED, UNKNOWN

STATES = (PASSED, FAILED, SKIPPED, BLOCKED, CANCELLED, UNKNOWN)
MIN_CASES = 30  # con menos, la tabla avisa de muestra insuficiente


def code_digest(root):
    """Resumen de todo lo que decide el resultado del motor, para saber si dos campañas midieron lo mismo."""
    h = hashlib.sha256()
    for folder in ("lnc", "tessdata", "dict", "fonts"):
        for path in sorted((Path(root) / folder).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                h.update(str(path.relative_to(root)).replace("\\", "/").encode())
                data = path.read_bytes()
                h.update(hashlib.sha256(data.replace(b"\r\n", b"\n") if path.suffix == ".py" else data).digest())
    return h.hexdigest()[:20]


def _git(root, *args):
    try:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def environment(root, options):
    import psutil
    names = ("pymupdf", "pillow", "fonttools", "pyphen", "spylls", "mobi", "numpy", "psutil")
    versions = {}
    for name in names:
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            versions[name] = "no instalado"
    root = Path(root)
    fonts = hashlib.sha256(b"".join(p.read_bytes() for p in sorted((root / "fonts").glob("*.ttf")))).hexdigest()[:16]
    ocr = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()[:16] for p in sorted((root / "tessdata").glob("*.traineddata"))}
    return {"sha": _git(root, "rev-parse", "HEAD"), "branch": _git(root, "branch", "--show-current"),
            "dirty": bool(_git(root, "status", "--short", "--", "lnc")), "code": code_digest(root),
            "generator": GENERATOR_VERSION, "python": sys.version.split()[0], "system": platform.platform(),
            "cpu": platform.processor(), "cores": os.cpu_count(), "memory_gb": round(psutil.virtual_memory().total / 1e9, 1),
            "free_memory_gb": round(psutil.virtual_memory().available / 1e9, 1), "load": psutil.cpu_percent(0.3),
            "versions": versions, "fonts": fonts, "ocr_models": ocr, "cache": "carpeta de datos propia de cada proceso, vacía",
            "options": options}


def read_cases(folder):
    """Los resultados de una campaña. Si un caso está dos veces (se reanudó), vale el último."""
    found, path = {}, Path(folder) / "cases.jsonl"
    packed = path.with_name("cases.jsonl.gz")  # las líneas base guardadas en baselines/
    if path.is_file() or packed.is_file():
        lines = path.read_text(encoding="utf-8") if path.is_file() else gzip.decompress(packed.read_bytes()).decode("utf-8")
        for text in lines.splitlines():
            try:
                row = json.loads(text)
            except ValueError:
                continue  # la última línea, cortada al interrumpirse
            found[row["id"]] = row
    return found


def _group(rows):
    states = Counter(r["status"] for r in rows)
    judged = states[PASSED] + states[FAILED]
    metrics = defaultdict(list)
    for r in rows:
        for name, pair in r["counts"].items():
            metrics[name].append(pair)
    times = [r["engine_s"] for r in rows if r["status"] in (PASSED, FAILED)]
    return {"cases": len(rows), "states": {s: states[s] for s in STATES if states[s]},
            "unique": len({r["digest"] for r in rows if r["digest"]}),
            "designs": len({r["signature"] for r in rows if r["signature"]}),
            "judged": judged, "pass_rate": states[PASSED] / judged if judged else None,
            "pass_ci": stats.wilson(states[PASSED], judged), "enough": judged >= MIN_CASES,
            "critical": sum(any(c["critical"] for c in r["failed"]) for r in rows),
            "metrics": {name: {"hits": sum(h for h, _ in pairs), "total": sum(t for _, t in pairs), "cases": len(pairs),
                               "rate": (sum(h for h, _ in pairs) / sum(t for _, t in pairs)) if sum(t for _, t in pairs) else None,
                               "ci": stats.clustered(pairs)} for name, pairs in sorted(metrics.items())},
            "median_s": round(stats.percentile(times, 0.5), 4), "p95_s": round(stats.percentile(times, 0.95), 4),
            "p95_enough": len(times) >= 40, "peak_mb": max((r.get("peak_mb", 0) for r in rows), default=0)}


def summarize(rows, env, pending=(), reason=""):
    engines, families, languages, levels = (defaultdict(list) for _ in range(4))
    for r in rows:
        engines[r["engine"]].append(r)
        families[f"{r['engine']}.{r['family']}"].append(r)
        languages[f"{r['engine']} · {r['lang']}"].append(r)
        levels[f"{r['engine']} · {r['difficulty']}"].append(r)
    coverage = {}
    for engine, area in ENGINES.items():
        known = [f for f in FAMILIES.values() if f.engine == engine]
        done = engines.get(engine, [])
        coverage[area] = {"target": AREAS[area], "families": len(known),
                          "designed": len({r["signature"] for r in done if r["signature"]}),
                          "generated": sum(1 for r in done if r["digest"]), "unique": len({r["digest"] for r in done if r["digest"]}),
                          "executed": sum(1 for r in done if r["status"] in (PASSED, FAILED)),
                          "passed": sum(1 for r in done if r["status"] == PASSED)}
    return {"environment": env, "complete": not pending, "stopped": reason, "pending": len(pending), "total": _group(rows),
            "coverage": coverage, "engines": {k: _group(v) for k, v in sorted(engines.items())},
            "families": {k: _group(v) for k, v in sorted(families.items())},
            "languages": {k: _group(v) for k, v in sorted(languages.items())},
            "levels": {k: _group(v) for k, v in sorted(levels.items())}}


def write(folder, rows, env, pending=(), reason=""):
    folder, rows = Path(folder), sorted(rows, key=lambda r: (r["engine"], r["family"], r["seed"], r["n"]))
    summary = summarize(rows, env, pending, reason)
    (folder / "report.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    with open(folder / "cases.csv", "w", encoding="utf-8-sig", newline="") as out:
        table = csv.writer(out, delimiter=";")
        table.writerow(["caso", "motor", "familia", "dificultad", "idioma", "sano", "estado", "motivo", "comprobaciones",
                        "falladas", "crítico", "segundos del motor", "memoria máxima (MB)", "transformaciones"])
        for r in rows:
            table.writerow([r["id"], r["engine"], r["family"], r["difficulty"], r["lang"], "sí" if r["healthy"] else "no",
                            r["status"], r["reason"], r["checks"], " | ".join(c["name"] for c in r["failed"]),
                            "sí" if any(c["critical"] for c in r["failed"]) else "", r["engine_s"], r.get("peak_mb", ""),
                            json.dumps(r["transforms"], ensure_ascii=False)])
    (folder / "report.html").write_text(_html(summary, rows, folder), encoding="utf-8")
    return summary


def percent(value):
    return "—" if value is None else f"{100 * value:.2f} %".replace(".", ",")


def _interval(ci):
    return "" if not ci else f"{100 * ci[0]:.1f}–{100 * ci[1]:.1f}".replace(".", ",")


STYLE = """body{font:15px/1.45 system-ui,sans-serif;margin:24px auto;max-width:1180px;padding:0 16px;color:#1d1d1f;background:#fff}
table{border-collapse:collapse;width:100%;margin:8px 0 24px}th,td{border-bottom:1px solid #ddd;padding:5px 8px;text-align:left;
vertical-align:top}th{background:#f4f4f6;position:sticky;top:0}td.n{text-align:right;font-variant-numeric:tabular-nums}
.fallido{color:#a5121b;font-weight:600}.aprobado{color:#17683a}.critico{background:#fff0f0}ins{background:#d9f5df;text-decoration:none}
del{background:#fbd9dc}input,select{font:inherit;padding:4px 8px;margin-right:8px}code{font-size:13px}img{max-width:320px;border:1px solid #ccc}
@media(prefers-color-scheme:dark){body{background:#17171a;color:#e8e8ea}th{background:#26262b}th,td{border-color:#3a3a40}
.fallido{color:#ff8f96}.aprobado{color:#7fd6a0}.critico{background:#3a1d20}ins{background:#1d4a2b}del{background:#5a2429}}"""
SCRIPT = """const q=document.getElementById('q'),m=document.getElementById('m'),s=document.getElementById('s'),c=document.getElementById('c');
function f(){let n=0;for(const r of document.querySelectorAll('#casos tbody tr')){const ok=(!m.value||r.dataset.m===m.value)&&
(!s.value||r.dataset.s===s.value)&&(!c.checked||r.dataset.c==='1')&&(!q.value||r.textContent.toLowerCase().includes(q.value.toLowerCase()));
r.hidden=!ok;n+=ok}document.getElementById('n').textContent=n}for(const e of[q,m,s,c])e.addEventListener('input',f);f()"""
SHOWN = 3000  # filas del HTML; las demás, en cases.csv


def marked_difference(expected, got):
    """Lo esperado y lo obtenido con lo que cambia marcado."""
    import difflib
    a, b, out = expected.split(" "), got.split(" "), []
    for kind, i, j, k, m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if kind == "equal":
            out.append(html.escape(" ".join(a[i:j])))
            continue
        if j > i:
            out.append(f"<del>{html.escape(' '.join(a[i:j]))}</del>")
        if m > k:
            out.append(f"<ins>{html.escape(' '.join(b[k:m]))}</ins>")
    return " ".join(out)


def _table(title, groups, metrics=True):
    out = [f"<h2>{html.escape(title)}</h2><table><tr><th>Grupo<th>Casos<th>Distintos<th>Aprobados<th>Tasa<th>IC 95 %<th>Críticos"
           "<th>Mediana<th>P95<th>Memoria"]
    for name, g in groups.items():
        few = "" if g["enough"] else " <small>(muestra insuficiente)</small>"
        out.append(f"<tr><td>{html.escape(name)}{few}<td class=n>{g['cases']}<td class=n>{g['unique']}<td class=n>"
                   f"{g['states'].get(PASSED, 0)}/{g['judged']}<td class=n>{percent(g['pass_rate'])}<td class=n>{_interval(g['pass_ci'])}"
                   f"<td class=n>{g['critical'] or ''}<td class=n>{g['median_s']} s<td class=n>"
                   f"{str(g['p95_s']) + ' s' if g['p95_enough'] else 'pocos casos'}<td class=n>{g['peak_mb']} MB")
        for metric, v in g["metrics"].items() if metrics else ():
            out.append(f"<tr><td style='padding-left:28px'><small>{html.escape(metric)}</small><td class=n><small>{v['cases']}</small>"
                       f"<td><td class=n><small>{v['hits']:g}/{v['total']:g}</small><td class=n><small>{percent(v['rate'])}</small>"
                       f"<td class=n><small>{_interval(v['ci'])}</small><td colspan=4>")
    return "".join(out) + "</table>"


def _html(summary, rows, folder):
    env = summary["environment"]
    out = [f"<!DOCTYPE html><html lang=es><meta charset=utf-8><meta name=viewport content='width=device-width'>"
           f"<title>Laboratorio de motores</title><style>{STYLE}</style><h1>Laboratorio de motores</h1>",
           f"<p>Revisión <code>{env['sha'][:10]}</code>{' con cambios sin confirmar' if env['dirty'] else ''}, código "
           f"<code>{env['code']}</code>. {html.escape(env['system'])}, {env['cores']} procesadores, {env['memory_gb']} GB.</p>"]
    if not summary["complete"]:
        out.append(f"<p class=fallido>Campaña incompleta: {html.escape(summary['stopped'])}. Sin ejecutar: {summary['pending']}.</p>")
    out.append("<h2>Cobertura frente al objetivo</h2><p>«Diseñados»: combinaciones distintas de familia y condiciones; "
               "cambiar solo el texto o la semilla no suma. «Distintos»: documentos que no se repiten.</p><table><tr><th>Área<th>Objetivo<th>Familias<th>Diseñados<th>Generados"
               "<th>Distintos<th>Ejecutados<th>Aprobados")
    for area, c in summary["coverage"].items():
        out.append(f"<tr><td>{area}" + "".join(f"<td class=n>{c[k]}" for k in (
            "target", "families", "designed", "generated", "unique", "executed", "passed")))
    out.append("</table>" + _table("Por motor", summary["engines"]) + _table("Por familia", summary["families"], False)
               + _table("Por idioma", summary["languages"], False) + _table("Por dificultad", summary["levels"], False))
    order = {FAILED: 0, CANCELLED: 1, BLOCKED: 2, UNKNOWN: 3, SKIPPED: 4, PASSED: 5}
    shown = sorted(rows, key=lambda r: (order[r["status"]], not any(c["critical"] for c in r["failed"])))[:SHOWN]
    engines = "".join(f"<option>{e}" for e in sorted({r["engine"] for r in rows}))
    states = "".join(f"<option>{e}" for e in STATES)
    out.append(f"<h2>Casos</h2><p><input id=q placeholder='Buscar' aria-label='Buscar'><select id=m aria-label='Motor'><option value=''>"
               f"Todos los motores{engines}</select><select id=s aria-label='Estado'><option value=''>Todos los estados{states}</select>"
               f"<label><input type=checkbox id=c>Solo críticos</label> <span id=n></span> de {len(rows)}</p>"
               "<table id=casos><thead><tr><th>Caso<th>Estado<th>Qué falló y qué se esperaba<th>Condiciones<th>Tiempo</thead><tbody>")
    for r in shown:
        critical = any(c["critical"] for c in r["failed"])
        detail = "".join(f"<p><b>{html.escape(c['name'])}</b>{' · crítico' if c['critical'] else ''}<br>"
                         f"{marked_difference(c['expected'], c['got'])}</p>" for c in r["failed"][:4])
        if len(r["failed"]) > 4:
            detail += f"<p>y {len(r['failed']) - 4} más</p>"
        kept = Path(folder) / "failures" / r["id"]
        if r["status"] == FAILED and kept.is_dir():
            for file in sorted(kept.iterdir()):
                link = f"failures/{r['id']}/{file.name}"
                detail += (f"<a href='{link}'><img loading=lazy src='{link}' alt='{html.escape(file.name)}'></a> "
                           if file.suffix in (".png", ".jpg") else f"<a href='{link}'>{html.escape(file.name)}</a> ")
        out.append(f"<tr class='{'critico' if critical else ''}' data-m='{r['engine']}' data-s='{r['status']}' data-c='{int(critical)}'>"
                   f"<td><code>{r['id']}</code><td class='{r['status']}'>{r['status']}<br><small>{html.escape(r['reason'][:200])}</small>"
                   f"<td>{detail}<td><small>{html.escape(', '.join(f'{k}: {v}' for k, v in r['transforms']))}</small>"
                   f"<td class=n>{r['engine_s']} s")
    return "".join(out) + f"</tbody></table><script>{SCRIPT}</script></html>"


def compare(before, after):
    """Compara dos campañas caso a caso. Los que solo están en una no cuentan para mejorar ni empeorar."""
    old, new = read_cases(before), read_cases(after)
    shared = [k for k in old if k in new and old[k]["generator"] == new[k]["generator"] and
              old[k]["digest"] == new[k]["digest"]]
    changed = [k for k in old if k in new and k not in set(shared)]
    judged = [k for k in shared if {old[k]["status"], new[k]["status"]} <= {PASSED, FAILED}]
    worse = [k for k in judged if old[k]["status"] == PASSED and new[k]["status"] == FAILED]
    better = [k for k in judged if old[k]["status"] == FAILED and new[k]["status"] == PASSED]

    def critical(row):
        return {c["name"] for c in row["failed"] if c["critical"]}
    severe = [k for k in judged if critical(new[k]) - critical(old[k])]
    groups = {}
    for engine in sorted({old[k]["engine"] for k in judged}):
        mine = [k for k in judged if old[k]["engine"] == engine]
        a, b = _group([old[k] for k in mine]), _group([new[k] for k in mine])
        slower = [new[k]["engine_s"] / old[k]["engine_s"] for k in mine if old[k]["engine_s"] >= 0.05]
        groups[engine] = {"cases": len(mine), "before": a["states"].get(PASSED, 0), "after": b["states"].get(PASSED, 0),
                          "fixed": sum(k in set(better) for k in mine), "broken": sum(k in set(worse) for k in mine),
                          "critical_before": a["critical"], "critical_after": b["critical"],
                          "p": stats.sign_test(sum(k in set(better) for k in mine), sum(k in set(worse) for k in mine)),
                          "time_ratio": round(stats.percentile(slower, 0.5), 3) if len(slower) >= 5 else None,
                          "metrics": {m: [a["metrics"][m], b["metrics"].get(m)] for m in a["metrics"]}}
    return {"before": str(before), "after": str(after), "only_before": len(set(old) - set(new)), "only_after": len(set(new) - set(old)),
            "not_comparable": changed, "judged": len(judged), "fixed": better, "broken": worse, "new_critical": severe,
            "engines": groups}


def comparison_html(found):
    out = [f"<!DOCTYPE html><html lang=es><meta charset=utf-8><title>Comparación</title><style>{STYLE}</style><h1>Antes y después</h1>"
           f"<p>{found['judged']} casos comparables. Solo antes: {found['only_before']}. Solo después: {found['only_after']}. Con otro "
           f"contenido: {len(found['not_comparable'])}.</p><table><tr><th>Motor<th>Casos<th>Aprobados antes<th>Después<th>Arreglados"
           "<th>Rotos<th>Críticos antes<th>Después<th>p (signos)<th>Tiempo (mediana)"]
    for name, g in found["engines"].items():
        out.append(f"<tr><td>{name}<td class=n>{g['cases']}<td class=n>{g['before']}<td class=n>{g['after']}<td class=n>{g['fixed']}"
                   f"<td class=n>{g['broken']}<td class=n>{g['critical_before']}<td class=n>{g['critical_after']}<td class=n>{g['p']:.3g}"
                   f"<td class=n>{g['time_ratio'] or '—'}")
        for metric, (a, b) in g["metrics"].items():
            if b:
                out.append(f"<tr><td style='padding-left:28px'><small>{html.escape(metric)}</small><td><td class=n><small>"
                           f"{percent(a['rate'])}</small><td class=n><small>{percent(b['rate'])}</small><td colspan=6>")
    out.append("</table>")
    for title, key in (("Casos rotos", "broken"), ("Críticos nuevos", "new_critical"), ("Casos arreglados", "fixed")):
        out.append(f"<h2>{title} ({len(found[key])})</h2><p>" + ", ".join(f"<code>{k}</code>" for k in found[key][:400]) + "</p>")
    return "".join(out) + "</html>"
