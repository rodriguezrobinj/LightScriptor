"""Las notas de una comparación, una por aspecto, y la global. Lo que no se puede medir se dice y no se puntúa."""
from lnc.motor.compare import Score

# Peso de cada nota en la global: lo que se pierde importa más que cómo se ve
WEIGHTS = {"Texto": 35, "Ilustraciones": 20, "Estructura y paginación": 15, "Aspecto": 10, "Tipografía": 10,
           "Márgenes y distribución": 10}
FORMULAS = {
    "Texto": "palabras del original que siguen ÷ (palabras del original + palabras repetidas de más)",
    "Ilustraciones": "imágenes del original que siguen y en su orden ÷ imágenes del original; una con menos resolución cuenta la mitad",
    "Estructura y paginación": "páginas del original con una sola pareja y al menos el 80 % de su texto en ella ÷ páginas de la "
                               "edición más larga, sin las vacías",
    "Aspecto": "media de lo que coincide en las páginas que se pueden comparar a la vista",
    "Tipografía": "palabras comunes que conservan familia, cuerpo y negrita o cursiva, a partes iguales ÷ palabras comunes",
    "Márgenes y distribución": "lo que se conserva ÷ lo comprobado: hoja, márgenes, interlineado, encabezado, pie y sitio de las imágenes"}
LEAST = 60       # peso medido por debajo del cual no hay nota global


def shown(value):
    """La nota como se enseña: hacia abajo, para que 100 sea de verdad 100."""
    return "—" if value is None else f"{int(value * 10 + 1e-6) / 10:.1f}".replace(".", ",").replace(",0", "")


def _score(name, value, coverage, reason=""):
    if value is not None and coverage < 0.2:
        value, reason = None, f"Solo se pudo medir en el {100 * coverage:.0f} % de las páginas."
    trust = "" if value is None else "Alta" if coverage >= 0.9 else "Media" if coverage >= 0.5 else "Baja"
    return Score(name, value, FORMULAS[name], coverage, trust, reason)


def scores(report):
    """[Score] de los seis aspectos, en el modo de la comparación."""
    rows, out = report.pages, []
    solid = [p for p in rows if not p.status.startswith("blank-")]
    pairs = [p for p in solid if p.left and p.right]
    if report.text_score is None:
        why = "El original no tiene texto extraíble." if not report.words[0] else "El resultado no tiene texto extraíble."
        out.append(_score("Texto", None, 0, why))
    else:
        lost = sum(len(t.split()) for _, t in report.missing)
        out.append(_score("Texto", 100 * max(0, report.words[0] - lost) / (report.words[0] + report.repeated), report.readable))
    p = report.pictures
    if p.get("todas"):
        out.append(_score("Ilustraciones", 100 * max(0, min(p["siguen"], p["en orden"]) - p["menos resolución"] / 2) / p["todas"], 1))
    else:
        out.append(_score("Ilustraciones", None, 0, "El original es un escaneo: sus páginas son fotos, no ilustraciones."
                          if report.scanned[0] else "El original no tiene ilustraciones."))
    single = sum(not p.more_left and not p.more_right and (p.by_sight or p.shared >= 0.8) for p in pairs)
    sides = [sum(1 + len(getattr(p, f"more_{side}")) for p in solid if getattr(p, side)) for side in ("left", "right")]
    guessed = sum(p.by_sight for p in pairs) / max(1, len(solid))  # la imagen reducida se equivoca más que el texto
    out.append(_score("Estructura y paginación", 100 * single / max(1, *sides), 1 - guessed / 2))
    seen = [p.score for p in pairs if p.score is not None]
    total = max(1, sum(bool(p.left) for p in solid))
    out.append(_score("Aspecto", sum(seen) / len(seen) if seen else None, len(seen) / total, "" if seen else
                      "Ninguna página conserva bastante texto en su pareja: el libro está repaginado."))
    words = report.styles.get("todas", 0)
    if words:
        out.append(_score("Tipografía", 100 * sum(report.styles.get(k, 0) for k in ("familia", "cuerpo", "énfasis")) / (3 * words),
                          words / max(1, report.words[0])))
    else:
        out.append(_score("Tipografía", None, 0, "No hay texto común del que mirar la letra."))
    checks = [ok for p in pairs for ok in p.checks.values()]
    out.append(_score("Márgenes y distribución", 100 * sum(checks) / len(checks) if checks else None, len(pairs) / total,
                      "" if checks else "Ninguna página tiene pareja."))
    return out


def overall(rows):
    """Score global: la media con WEIGHTS de lo medido, y nunca más que la nota del texto. Sin texto comprobado no la hay."""
    measured = {s.name: s.value for s in rows if s.value is not None}
    weight = sum(WEIGHTS[n] for n in measured)
    formula = ("media de las notas medidas con estos pesos: " + ", ".join(f"{n} {w}" for n, w in WEIGHTS.items())
               + ". Nunca supera a la del texto")
    skipped = [s.name for s in rows if s.value is None]
    if "Texto" not in measured or weight < LEAST:
        why = "no se pudo comprobar el texto" if "Texto" not in measured else "faltan demasiadas medidas"
        return Score("Global", None, formula, weight / 100, "", f"Sin nota global: {why}.")
    value = min(measured["Texto"], sum(WEIGHTS[n] * v for n, v in measured.items()) / weight)
    ranks = ("Baja", "Media", "Alta")
    least = min((s.confidence for s in rows if s.name in ("Texto", "Ilustraciones") and s.value is not None), key=ranks.index)
    return Score("Global", value, formula, weight / 100, least, f"Sin contar: {', '.join(skipped)}." if skipped else "")


