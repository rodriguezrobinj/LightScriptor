"""¿Abre párrafo esta línea del PDF? Las reglas de lnc.motor.convert.pdf_paragraphs contra un umbral calibrado, una regresión
logística y un árbol, entrenados aquí con libros sintéticos.

    python -m benchmarks.training.paragraphs prepare   --out DIR            datos de cada partición, con su procedencia
    python -m benchmarks.training.paragraphs train     --out DIR            modelos.json (elige con validación)
    python -m benchmarks.training.paragraphs evaluate  --out DIR            veredicto.json, una sola vez sobre la prueba

La aplicación sigue con sus reglas pase lo que pase: activar un modelo sería un cambio aparte. Volver atrás es no usar
modelos.json, que solo lee evaluate.

CRITERIO, fijado el 2026-12-29 antes del primer ensayo. Un candidato merece activarse si, en libros enteros analizados con él:
  1. falla al menos un 10 % menos de límites de párrafo que las reglas en la prueba congelada, sin que el intervalo del 95 %
     de la diferencia por libro (remuestreo) incluya el cero;
  2. no falla más que las reglas en los diseños desconocidos ni en ninguna de sus familias;
  3. no pierde ni una palabra; y
  4. tarda menos de 50 microsegundos por línea.
Con datos solo sintéticos, cumplirlo daría permiso para probarlo con novelas reales revisadas por una persona, no más."""
import argparse
import dataclasses
import hashlib
import json
import math
import random
import re
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from benchmarks.evaluation import metrics
from benchmarks.generators.paper import Paper, random_look
from benchmarks.generators.text import Item, Prose

VERSION, SEED = 1, 42017
# Se reparte por diseño (grupo de traducción): ninguno sale en dos particiones, y sus libros van todos juntos
PARTS = {"train": 18, "validation": 6, "test": 10}
BOOKS = 4                                            # libros por diseño
UNKNOWN = ("sin marcas", "francesa", "irregular", "estrecho")  # maquetas que no salen en las demás particiones
FEATURES = ("sangría", "aire", "aire amplio", "cursiva", "cambio de página", "principio marcado", "capitular", "pegada al margen",
            "acaba frase", "cierra diálogo", "abre diálogo", "abre con raya", "mayúscula", "cifra", "guion", "dos puntos", "gritada",
            "hueco", "primera palabra", "cabía por", "largo de la anterior")


def design(part, n):
    """El diseño n de una partición: maqueta, forma de los diálogos y clase desconocida, si lo es."""
    rng = random.Random(f"{SEED}/{part}/{n}")
    fixed = {"header": "", "footer": ""}
    kind = UNKNOWN[n % len(UNKNOWN)] if part == "unknown" else ""
    if kind == "sin marcas":
        fixed.update(indent=0, gap=0, justify=True)
    elif kind == "francesa":
        fixed.update(indent=0, gap=0, justify=False)
    elif kind == "irregular":
        fixed.update(indent=20, gap=0)
    elif kind == "estrecho":
        fixed.update(width=300, height=420, left=28, right=28, top=36, bottom=32)
    return random_look(rng, **fixed), rng.choice(("raya", "comillas", "mezcla")), kind


def story(rng, speech):
    prose, out = Prose(rng), []
    for text in prose.story(26, rng.choice((0.2, 0.4, 0.6))):
        if text[0] == "—" and (speech == "comillas" or speech == "mezcla" and rng.random() < 0.5):
            said = text.strip("—").split(" —")[0]
            text = f"“{said}”" + (f" {prose.sentence()}" if rng.random() < 0.6 else "")
        elif text[0] != "—" and speech != "raya" and rng.random() < 0.35:  # una cita en medio de la narración
            text += f" “{prose.reply()}” {prose.sentence()}"
        out.append(text)
    return [Item("heading", "Capítulo 1: " + prose.title())] + [Item("p", text) for text in out]


def writer(kind, rng):
    class Hanging(Paper):
        def paragraph(self, item, **changes):
            k, step = self.look, 20
            for n, (row, _) in enumerate(self.wrap(item.text, k.width - k.left - k.right - step, -step, k.size, k.font)):
                if self.page is None or not self.room(k.size * k.leading):
                    self.new_page()
                self.y += k.size * k.leading
                self.put(k.left + (step if n else 0), self.y, row, k.size, k.font)

    class Uneven(Paper):
        def write_line(self, x, y, text, size, font, width=0):
            shift = rng.random() * 2.5
            self.y += shift
            super().write_line(x, y + shift, text, size, font, width)
    return {"francesa": Hanging, "irregular": Uneven}.get(kind, Paper)


def features(previous, row, room, k):
    from lnc.motor.convert import pdf_paragraphs as pp
    size, letters = row.size or 1, [c for c in row.text if c.isalpha()]
    ended, head = pp._sentence_end(previous), row.text.lstrip(pp.DOUBTFUL_OPEN + "".join(pp.DIALOGUE_OPEN))[:1]
    clip = lambda v: max(-4.0, min(12.0, v))
    return [float(v) for v in (
        k["indented"], k.get("spaced", False), k.get("wide", False), k.get("style", False), k.get("across", False),
        k.get("page_start", False), row.drop_cap, k.get("flush", False), ended, ended and previous.endswith(pp.DIALOGUE_CLOSE),
        row.text.startswith(pp.DIALOGUE_OPEN), row.text[:1] in pp.DASHES, head.isupper(), head.isdigit(),
        bool(pp.LINE_HYPHEN.search(previous)), previous.endswith(":"), len(letters) >= 4 and all(c.isupper() for c in letters),
        clip(room / size), clip(row.lead / size), clip((room - row.lead) / size - 0.3), min(len(previous), 120) / 60)]


def _letters(text):
    return re.sub(r"[\W_]+", "", text).casefold()


def analyze(items, look, kind, rng, model=None, seen=None):
    """Analiza el libro con las reglas o con un modelo en su lugar. seen: lista donde apuntar cada decisión."""
    from lnc.motor import convert
    from lnc.motor.convert import pdf_input
    rules, spent = pdf_input.decide, [0.0, 0]

    def decide(previous, row, room, **k):
        choice = rules(previous, row, room, **k)
        hard = abs(choice.score) == float("inf")  # minúscula y centrada deciden solas con cualquier modelo
        if seen is not None:
            seen.append((previous, row.text, features(previous, row, room, k), choice.new, choice.score if not hard else None))
        if model and not hard:
            start = time.perf_counter()
            new = model(features(previous, row, room, k), choice.score)
            spent[0], spent[1] = spent[0] + time.perf_counter() - start, spent[1] + 1
            choice = dataclasses.replace(choice, new=bool(new))
        return choice
    pdf_input.decide = decide
    try:
        with tempfile.TemporaryDirectory(prefix="lnepub-") as folder:
            path = Path(folder) / "libro.pdf"
            writer(kind, rng)(look).book(items).save(path, toc=True)
            return convert.analyze(path), spent
    finally:
        pdf_input.decide = rules


def build(job):
    part, n, b = job
    look, speech, kind = design(part, n)
    rng, seen = random.Random(f"{SEED}/{part}/{n}/{b}"), []
    items = story(rng, speech)
    analyze(items, look, kind, rng, seen=seen)
    stream, starts = "", set()
    for item in items:
        starts.add(len(stream))
        stream += _letters(item.text)
    rows, at, lost = [], 0, 0
    for previous, text, values, new, score in seen:
        before = _letters(previous)
        spot = stream.find(before + _letters(text), at) if _letters(text) else -1
        if spot < 0:
            lost += 1
            continue
        at = spot
        rows.append([*values, spot + len(before) in starts, new, score])
    return job, kind, rows, lost


def jobs(part):
    return [(part, n, b) for n in range(PARTS.get(part, len(UNKNOWN) * 2)) for b in range(BOOKS)]


def prepare(out, workers):
    out.mkdir(parents=True, exist_ok=True)
    everything = [job for part in (*PARTS, "unknown") for job in jobs(part)]
    with ProcessPoolExecutor(workers) as pool:
        done = list(pool.map(build, everything, chunksize=4))
    data = {part: [] for part in (*PARTS, "unknown")}
    for (part, n, b), kind, rows, _ in done:
        data[part] += [[n, b, *row] for row in rows]
    text = json.dumps(data)
    (out / "datos.json").write_text(text, "utf-8")
    card = {"version": VERSION, "seed": SEED, "hash": hashlib.sha256(text.encode()).hexdigest(), "origin": "sintético: benchmarks/generators",
            "license": "texto escrito para el laboratorio; ninguna novela", "split": "por diseño de grupo; el vocabulario de las frases es común",
            "features": FEATURES, "classes": ["sigue", "abre"], "rows": {p: len(r) for p, r in data.items()},
            "opens": {p: sum(row[2 + len(FEATURES)] for row in r) for p, r in data.items()}, "unplaced": sum(d[3] for d in done)}
    (out / "procedencia.json").write_text(json.dumps(card, ensure_ascii=False, indent=1), "utf-8")
    print(json.dumps({k: card[k] for k in ("rows", "opens", "unplaced", "hash")}, ensure_ascii=False))


def table(data, part):
    """(características, ¿abre?, reglas, puntos) de las decisiones que las reglas no fijan solas."""
    rows = [r[2:] for r in data[part] if r[-1] is not None]
    n = len(FEATURES)
    return (np.array([r[:n] for r in rows], float), np.array([r[n] for r in rows], bool), np.array([r[n + 1] for r in rows], bool),
            np.array([r[n + 2] for r in rows], float))


def logistic(x, y, decay, steps=600):
    """Regresión logística por Newton amortiguado, con las columnas normalizadas."""
    mean, std = x.mean(0), x.std(0)
    std[std < 1e-9] = 1
    z = np.c_[(x - mean) / std, np.ones(len(x))]
    w, ridge = np.zeros(z.shape[1]), decay * np.eye(z.shape[1])
    ridge[-1, -1] = 1e-6
    for _ in range(min(steps, 40)):
        p = 1 / (1 + np.exp(-np.clip(z @ w, -30, 30)))
        step = np.linalg.solve((z * (p * (1 - p))[:, None]).T @ z + ridge, z.T @ (p - y) + ridge @ w)
        w -= step
        if abs(step).max() < 1e-7:
            break
    weights = w[:-1] / std
    return {"kind": "logística", "weights": weights.tolist(), "bias": float(w[-1] - weights @ mean), "decay": decay}


def tree(x, y, depth, leaf):
    """Árbol de decisión por impureza de Gini."""
    def grow(rows, left):
        share = float(y[rows].mean())
        if not left or len(rows) < 2 * leaf or share in (0.0, 1.0):
            return share
        best = None
        for f in range(x.shape[1]):
            order = rows[np.argsort(x[rows, f], kind="stable")]
            v, ones = x[order, f], np.cumsum(y[order])
            cuts = np.nonzero(v[1:] > v[:-1])[0]
            cuts = cuts[(cuts + 1 >= leaf) & (len(rows) - cuts - 1 >= leaf)]
            if not len(cuts):
                continue
            a, b = cuts + 1, len(rows) - cuts - 1
            pa, pb = ones[cuts] / a, (ones[-1] - ones[cuts]) / b
            cost = a * pa * (1 - pa) + b * pb * (1 - pb)
            k = int(np.argmin(cost))
            if best is None or cost[k] < best[0] - 1e-9:
                best = float(cost[k]), f, float((v[cuts[k]] + v[cuts[k] + 1]) / 2)
        if best is None:
            return share
        _, f, cut = best
        return [f, cut, grow(rows[x[rows, f] <= cut], left - 1), grow(rows[x[rows, f] > cut], left - 1)]
    return {"kind": "árbol", "root": grow(np.arange(len(x)), depth), "depth": depth, "leaf": leaf}


def chance(model, values, score):
    """Probabilidad de que la línea abra párrafo; en Python puro, como la usaría la aplicación."""
    if model["kind"] == "umbral":
        return float(score >= model["threshold"])
    if model["kind"] == "logística":
        return 1 / (1 + math.exp(-max(-30.0, min(30.0, model["bias"] + sum(w * v for w, v in zip(model["weights"], values))))))
    node = model["root"]
    while isinstance(node, list):
        node = node[2] if values[node[0]] <= node[1] else node[3]
    return node


def predict(model, x, scores):
    return np.array([chance(model, v, s) for v, s in zip(x.tolist(), scores)])


def train(out):
    from lnc.motor import convert
    data = json.loads((out / "datos.json").read_text("utf-8"))
    x, y, _, scores = table(data, "train")
    vx, vy, vr, vs = table(data, "validation")
    report = {"rules": {"validation_errors": int((vr != vy).sum()), "of": len(vy)}, "candidates": []}
    tried = [{"kind": "umbral", "threshold": convert.learned_threshold(list(zip(scores.tolist(), y.tolist())))}]
    tried += [logistic(x, y.astype(float), decay) for decay in (0.1, 1.0, 10.0, 100.0)]
    tried += [tree(x, y.astype(float), depth, leaf) for depth in (3, 5, 7) for leaf in (10, 40)]
    for model in tried:
        p = predict(model, vx, vs)
        cuts = [0.5] if model["kind"] == "umbral" else [round(c, 2) for c in np.arange(0.2, 0.81, 0.05)]
        model["cut"] = min(cuts, key=lambda c: (int(((p >= c) != vy).sum()), abs(c - 0.5)))
        q = np.clip(p, 1e-6, 1 - 1e-6)
        model["validation_errors"] = int(((p >= model["cut"]) != vy).sum())
        model["brier"], model["log_loss"] = float(((p - vy) ** 2).mean()), float(-(vy * np.log(q) + ~vy * np.log(1 - q)).mean())
        # calibración: probabilidad dicha contra frecuencia real, por tramos
        model["calibration"] = [[round(float(p[m].mean()), 3), round(float(vy[m].mean()), 3), int(m.sum())]
                                for lo in np.arange(0, 1, 0.2) if (m := (p >= lo) & (p < lo + 0.2 + (lo > 0.7))).any()]
        report["candidates"].append(model)
    report["chosen"] = [min((m for m in tried if m["kind"] == kind), key=lambda m: (m["validation_errors"], m["brier"]))
                        for kind in ("umbral", "logística", "árbol")]
    report["features"], report["data"] = FEATURES, json.loads((out / "procedencia.json").read_text("utf-8"))["hash"]
    (out / "modelos.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), "utf-8")
    print("reglas en validación:", report["rules"])
    for m in tried:
        print(m["kind"], {k: m[k] for k in ("threshold", "decay", "depth", "leaf", "cut", "validation_errors") if k in m}, round(m["brier"], 4))


def whole(job):
    """Un libro entero analizado con las reglas y con cada modelo: límites fallados, palabras perdidas y tiempo."""
    part, n, b, models = job
    look, speech, kind = design(part, n)
    out = {}
    for name, model in (("reglas", None), *((m["kind"], m) for m in models)):
        rng = random.Random(f"{SEED}/{part}/{n}/{b}")
        items = story(rng, speech)
        use = (lambda values, score, m=model: chance(m, values, score) >= m["cut"]) if model else None
        book, spent = analyze(items, look, kind, rng, use)
        d = metrics.compare([i.text for i in items], [t for _, t in metrics.blocks_text(book)[0]])
        hit, extra, missing = d.starts
        out[name] = [extra + missing, d.truth - d.matched, *spent, hit + missing]
    return part, n, b, kind, out


def evaluate(out, workers):
    verdict = out / "veredicto.json"
    if verdict.exists():
        raise SystemExit(f"{verdict} ya existe: la prueba congelada se mira una vez. Para otro ensayo, sube VERSION y SEED.")
    models = json.loads((out / "modelos.json").read_text("utf-8"))["chosen"]
    with ProcessPoolExecutor(workers) as pool:
        rows = list(pool.map(whole, [(*job, models) for part in ("test", "unknown") for job in jobs(part)], chunksize=2))
    report, rng = {"rows": rows, "models": {}}, random.Random(SEED)
    for name in [m["kind"] for m in models]:
        frozen = [(r[4]["reglas"][0], r[4][name][0]) for r in rows if r[0] == "test"]
        gains = sorted(sum(a - b for a, b in rng.choices(frozen, k=len(frozen))) for _ in range(4000))
        by = {kind: [sum(r[4][who][0] for r in rows if r[3] == kind) for who in ("reglas", name)] for kind in UNKNOWN}
        lost = sum(r[4][name][1] for r in rows) - sum(r[4]["reglas"][1] for r in rows)
        micro = 1e6 * sum(r[4][name][2] for r in rows) / max(1, sum(r[4][name][3] for r in rows))
        old, new = (sum(f[k] for f in frozen) for k in (0, 1))
        checks = {"mejora": new <= 0.9 * old and gains[100] > 0, "desconocidos": all(b <= a for a, b in by.values()),
                  "sin pérdidas": lost <= 0, "rápido": micro < 50}
        report["models"][name] = {"test_errors": [old, new], "gain_95": [gains[100], gains[-101]], "unknown": by, "lost_words": lost,
                                  "microseconds": round(micro, 1), "checks": checks, "activate": all(checks.values())}
    report["boundaries"] = {part: sum(r[4]["reglas"][4] for r in rows if r[0] == part) for part in ("test", "unknown")}
    verdict.write_text(json.dumps(report, ensure_ascii=False, indent=1), "utf-8")
    print(report["boundaries"])
    print(json.dumps(report["models"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Clasificador de párrafos del PDF")
    parser.add_argument("command", choices=("prepare", "train", "evaluate"))
    parser.add_argument("--out", type=Path, default=Path("benchmarks/reports/training-paragraphs"))
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    train(args.out) if args.command == "train" else {"prepare": prepare, "evaluate": evaluate}[args.command](args.out, args.workers)
