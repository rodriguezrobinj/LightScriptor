"""El informe de la cola: cada serie con sus tomos, qué salió de cada uno, qué queda por mirar y qué no cuadra entre ellos."""
import html
import json
from collections import Counter
from pathlib import Path

from lnc.motor import convert, publication, series
from lnc.motor.translate import money

from ..series import audit
from .model import FORMATS


def _volume(item):
    n = series.volume_number(item.volume)
    return (n is None, n or 0, item.path)


def audits(items):
    """[(serie, [Item en orden], tomos que faltan, avisos entre tomos o None si no se pudieron comparar)]. Lee los libros: en un hilo o
    en otro proceso."""
    groups = {}
    for item in sorted(items, key=_volume):
        groups.setdefault(series.series_id(item.series), []).append(item)
    found = []
    for code, mine in sorted(groups.items()):
        numbers = {int(n) for i in mine if (n := series.volume_number(i.volume)) is not None and n.is_integer()}
        missing = [n for n in range(min(numbers), max(numbers)) if n not in numbers] if numbers else []
        issues = None
        if code:
            try:
                issues = audit(mine[0].series, [i.path for i in mine], Path(mine[0].path).parent)[1]
            except (convert.BookError, OSError):  # ningún tomo se ha revisado aún: no hay con qué comparar
                issues = None
        found.append((mine[0].series or "Sin serie", mine, missing, issues))
    return found


def _levels(item):
    count = Counter(row["level"] for rows in item.checks.values() for row in rows)
    return {level: count[level] for level in publication.LEVELS}


def as_data(groups):
    return {"format": "lightscriptor-recetas-1", "series": [{
        "name": name, "missing": missing,
        "coherence": None if issues is None else [{"level": i.severity, "volume": i.volume_label, "summary": i.summary} for i in issues],
        "volumes": [{"file": Path(i.path).name, "title": i.title, "volume": i.volume, "recipe": i.name, "state": i.state, "why": i.why,
                     "outputs": {fmt: Path(o["path"]).name for fmt, o in i.outputs.items()}, "fixes": i.fixes, "spent": i.spent,
                     "levels": _levels(i), "checks": i.checks, "log": i.log} for i in mine]} for name, mine, missing, issues in groups]}


def _html(data):
    say = lambda value: html.escape(str(value))  # noqa: E731
    out = ['<!doctype html><html lang="es"><head><meta charset="utf-8"><title>Informe de recetas</title><style>'
           'body{font:15px/1.45 "Segoe UI",sans-serif;margin:24px;color:#222}table{border-collapse:collapse;width:100%}'
           'th,td{border-bottom:1px solid #ddd;padding:6px 8px;text-align:left;vertical-align:top}th{background:#f3f3f3}'
           'summary{cursor:pointer}</style></head><body><h1>Informe de recetas</h1>']
    for group in data["series"]:
        out.append(f"<h2>{say(group['name'])} · {convert.counted(len(group['volumes']), 'tomo')}</h2>")
        if group["missing"]:
            out.append(f"<p><strong>Faltan los tomos {', '.join(map(str, group['missing']))}.</strong></p>")
        if group["coherence"] is None:
            out.append("<p>Coherencia entre tomos: no comprobada (hacen falta tomos revisados con su «Serie»).</p>")
        else:
            out.append("<p>Coherencia entre tomos: " + (convert.counted(len(group["coherence"]), "aviso") if group["coherence"] else
                       "sin avisos") + "</p>" + "".join(f"<li>{say(i['level'])} · {say(i['volume'])} · {say(i['summary'])}</li>"
                                                         for i in group["coherence"]))
        out.append("<table><tr>" + "".join(f"<th>{h}</th>" for h in (
            "Tomo", "Receta", "Estado", "Archivos", "Errores", "Avisos", "Arreglos", "Gastado")) + "</tr>")
        for v in group["volumes"]:
            spent = f"{v['spent'].get('requests', 0)} pet. · {money(v['spent'].get('usd') or 0)} USD" if v["spent"].get("requests") else ""
            cells = (f"{v['volume']} · {v['title'] or v['file']}".strip(" ·"), v["recipe"], v["state"] + (f": {v['why']}" if v["why"] else ""),
                     " · ".join(f"{FORMATS[f]}: {n}" for f, n in v["outputs"].items()), v["levels"]["Error"], v["levels"]["Aviso"],
                     sum(v["fixes"].values()), spent)
            out.append("<tr>" + "".join(f"<td>{say(c)}</td>" for c in cells) + "</tr>")
            rows = [f"{FORMATS.get(f, 'Antes de exportar')} · {r['level']} · {r['title']}{f': {r["detail"]}' if r['detail'] else ''}"
                    for f, found in v["checks"].items() for r in found if r["level"] in ("Error", "Aviso", "No comprobado")]
            if rows or v["log"]:
                out.append('<tr><td colspan="8"><details><summary>Detalle</summary><ul>' + "".join(f"<li>{say(r)}</li>" for r in rows)
                           + "</ul><ul>" + "".join(f"<li>{say(at)} · {say(text)}</li>" for at, text in v["log"]) + "</ul></details></td></tr>")
        out.append("</table>")
    return "".join(out) + "</body></html>"


def write(items, path):
    """El informe de esos tomos en .json o en una página .html."""
    data = as_data(audits(items))
    text = json.dumps(data, ensure_ascii=False, indent=1) if str(path).lower().endswith(".json") else _html(data)
    Path(path).write_text(text, encoding="utf-8")
