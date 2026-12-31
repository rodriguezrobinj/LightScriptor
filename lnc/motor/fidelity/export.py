"""El informe de fidelidad en un archivo .html que se lee sin la aplicación, o en .json para otras herramientas."""
import base64
import html
import io
import json
from dataclasses import asdict
from pathlib import Path

from PIL import Image

from lnc.util import sidefiles

from .ink import VIEWS, view
from .model import LEVELS, STATUS, by_severity
from .scores import overall, scores, shown

SHOWN = 12       # páginas con su mapa de diferencias dentro del .html
CSS = ('body{font:15px/1.45 "Segoe UI",sans-serif;margin:24px auto;max-width:1100px;padding:0 16px;color:#222;background:#fff}'
       "table{border-collapse:collapse;width:100%;margin:0 0 24px}th,td{border-bottom:1px solid #ddd;padding:6px 8px;"
       "text-align:left;vertical-align:top}th{background:#f3f3f3}td.n{white-space:nowrap}figure{margin:0 0 24px}"
       "figure img{max-width:100%;border:1px solid #ccc}.Grave{color:#a31515;font-weight:600}.Revisar{color:#8a5300}")


def _row(cells, tag="td"):
    return "<tr>" + "".join(f"<{tag}>{html.escape(str(c))}</{tag}>" for c in cells) + "</tr>"


def _picture(original, result, page):
    left, right = (tuple(filter(None, (n,))) for n in (page.left, page.right))
    fit = (page.scale, *page.shift)
    width, height, data = view(original, result, left, right, VIEWS[1], 700, fit=fit)[0]
    out = io.BytesIO()
    Image.frombytes("RGB", (width, height), data).save(out, "JPEG", quality=70)
    return base64.b64encode(out.getvalue()).decode("ascii")


def _json(report, names):
    rows = scores(report)
    pages = [{"original": sorted(filter(None, (p.left, *p.more_left))), "result": sorted(filter(None, (p.right, *p.more_right))),
              "status": STATUS[p.status], "level": p.level, "strict": p.strict, "tolerant": p.tolerant, "shift_pt": list(p.shift),
              "scale": p.scale, "shared_text": round(p.shared, 4), "findings": [asdict(f) for f in p.seen]} for p in report.pages]
    return json.dumps({"format": "lightscriptor-fidelity-1", "original": names[0], "result": names[1], "mode": report.mode,
                       "overall": asdict(overall(rows)), "scores": [asdict(s) for s in rows], "words": list(report.words),
                       "repeated_words": report.repeated, "missing": report.missing, "added": report.added, "moved": report.moved,
                       "pictures": report.pictures, "notes": report.pairs, "pages": pages}, ensure_ascii=False, indent=1)


def export(report, path, original, result, progress=None):
    """Guarda el informe en path (.html o .json). Devuelve path."""
    names = Path(original).name, Path(result).name
    if str(path).lower().endswith(".json"):
        sidefiles.write_text(Path(path), (_json(report, names),))
        return str(path)
    rows = scores(report)
    whole = overall(rows)
    count = {level: sum(p.level == level for p in report.pages) for level in LEVELS}
    out = [f'<!doctype html><html lang="es"><head><meta charset="utf-8"><title>Fidelidad · {html.escape(names[1])}</title>'
           f"<style>{CSS}</style></head><body><h1>Informe de fidelidad</h1><p>{html.escape(names[0])} → {html.escape(names[1])}</p>",
           f"<p><strong>Nota global · {shown(whole.value)}</strong>. {html.escape(whole.reason)}</p>",
           f"<p>Comparación {report.mode.lower()} · " + ", ".join(f"{level.lower()}: {n}" for level, n in count.items()) + " páginas</p>",
           *(f"<p>{html.escape(n)}</p>" for n in report.pairs),
           "<h2>Notas</h2><table>", _row(("Aspecto", "Nota", "Se midió en", "Confianza", "Cómo se calcula"), "th"),
           *(_row((s.name, shown(s.value) if s.value is not None else "No medible", f"{100 * s.coverage:.0f} %" if s.value is not None
                   else "—", s.confidence or "—", " ".join(filter(None, (s.reason, s.formula)))))
             for s in [whole, *rows]), "</table>"]
    wrong = [p for p in report.pages if p.level != "Igual"]
    out += ["<h2>Páginas con diferencias</h2><table>", _row(("Original → Resultado", "Estado", "Gravedad", "Diferencias"), "th")]
    for p in wrong:
        told = "".join(f'<div class="{f.level}">{html.escape(f.category)} · {html.escape(f.text)}{"" if f.sure else " (estimado)"}</div>'
                       for f in p.seen)
        out.append(f'<tr><td class="n">{p.label}</td><td>{STATUS[p.status]}</td><td class="{p.level}">{p.level}</td><td>{told}</td></tr>')
    out.append("</table>" if wrong else "</table><p>No hay diferencias.</p>")
    chosen = [p for p in by_severity(wrong) if p.left and p.right and p.score is not None and p.score < 99.5][:SHOWN]
    if chosen:
        out.append("<h2>Mapas de diferencias</h2><p>En rojo, lo que falta en el resultado. En azul, lo que solo está en él.</p>")
    for n, p in enumerate(chosen, 1):
        out.append(f'<figure><img alt="Mapa de diferencias de la página {p.label}" src="data:image/jpeg;base64,'
                   f'{_picture(original, result, p)}"><figcaption>Página {p.label} · {p.level}</figcaption></figure>')
        if progress:
            progress(n, len(chosen))
    out.append("</body></html>")
    sidefiles.write_text(Path(path), out)
    return str(path)
