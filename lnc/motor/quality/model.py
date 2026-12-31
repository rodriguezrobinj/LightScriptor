"""Modelo de datos del informe de calidad: avisos, catálogo de tipos, nota y exportación."""

import collections
import csv
import html
import operator
from dataclasses import dataclass

from .typos import TYPOS


LEVELS = ("Grave", "Revisar", "Menor")  # gravedad de un aviso del informe de calidad, de más a menos


@dataclass
class Issue:
    """Un aviso del informe de calidad, con lo que hace falta para entenderlo y arreglarlo."""
    kind: str                # tipo de aviso ("lower", "number"…): "Arreglar todos" junta los del mismo tipo
    block: int | None        # índice del bloque, o None si es texto que no llegó al libro
    page: int
    level: str               # uno de LEVELS
    title: str               # qué pasa, en una línea
    problem: str             # por qué es sospechoso
    solution: str            # qué hacer
    before: str = ""         # vista previa del texto ahora
    after: str = ""          # y con el arreglo ("" si el arreglo quita el párrafo)
    edit: tuple | None = None  # arreglo automático: (inicio, fin, texto) para edit_section
    text: str = ""           # texto que buscar en las vistas previas
    span: tuple | None = None  # (inicio, fin) del problema en el párrafo como lo muestra el editor (_issue_span)
    confidence: str = "high"   # confianza del arreglo automático ("high", "medium", "low")
    layer: str = "core"        # capa del detector ("core", "language", "style")


def _cut(text, n=160, tail=False):
    """El principio (o el final) de un texto largo, para la vista previa."""
    if len(text) <= n:
        return text
    return "…" + text[-n:].lstrip() if tail else text[:n].rstrip() + "…"


def _around(text, start, end, n=70):
    """El texto alrededor de start..end, para la vista previa."""
    a, b = max(0, start - n), min(len(text), end + n)
    return ("…" if a else "") + text[a:b] + ("…" if b < len(text) else "")


def _remojibake(text):
    """Deshace "canciÃ³n" -> "canción", o None si no se puede sin perder nada."""
    try:
        return text.encode("cp1252").decode("utf-8")
    except UnicodeError:
        return None


# Cada tipo de aviso de quality_report con su título corto, gravedad, capa y confianza.
# Opciones → Informe de calidad deja apagarlos o cambiarles la gravedad.
KINDS = [
    ("skipped", "Texto no incluido", "Grave", "core", "high"),
    ("broken", "Caracteres rotos", "Grave", "core", "high"),
    ("gap", "Falta un capítulo", "Revisar", "core", "high"),
    ("chapter-doubt", "Título que quizá no abre capítulo", "Revisar", "core", "medium"),
    ("lower", "Párrafo partido", "Revisar", "core", "high"),
    ("long", "Párrafo muy largo", "Revisar", "core", "high"),
    ("number", "Número suelto", "Revisar", "core", "high"),
    ("repeated", "Línea repetida", "Revisar", "core", "high"),
    ("duplicate", "Párrafo duplicado", "Revisar", "core", "high"),
    ("english", "Texto sin traducir", "Revisar", "language", "high"),
    ("unpaired", "Signo sin pareja", "Revisar", "core", "high"),
    ("short", "Capítulo muy corto", "Revisar", "core", "high"),
    ("link", "Enlace o red social", "Menor", "core", "high"),
    ("echo", "Palabra repetida cerca", "Menor", "style", "medium"),
    ("icon", "Icono sin reconocer", "Menor", "core", "high"),
    ("honorific", "Honorífico escrito de varias formas", "Menor", "language", "high"),
    ("glossary", "Nombre distinto al glosario", "Menor", "language", "high"),
    ("capital", "Minúscula tras un punto", "Menor", "core", "high"),
    ("end", "Falta el punto final", "Menor", "core", "high"),
    ("name-variant", "Nombre escrito de dos formas", "Menor", "language", "high"),
    ("broken-link", "Enlace interno roto", "Revisar", "core", "high"),
    ("title_case", "Mayúsculas de título al estilo inglés", "Menor", "core", "high"),
    ("merged", "Posible párrafo unido", "Revisar", "core", "high"),
    ("joined", "Posible párrafo unido (línea corta)", "Revisar", "core", "high"),
    ("confidence", "Capítulo con cortes de párrafo dudosos", "Revisar", "core", "high"),
    ("twice", "Línea del PDF en dos párrafos", "Revisar", "core", "high"),
    ("unknown-word", "Palabra desconocida", "Menor", "language", "high"),
    ("hyphen-break", "Palabra partida por guion", "Menor", "core", "high"),
    ("glued", "Palabras pegadas", "Menor", "core", "high"),
    ("split-word", "Palabra partida por un espacio", "Menor", "core", "high"),
    ("ocr", "Letra confundida al escanear", "Menor", "core", "high"),
    ("invisible", "Carácter invisible", "Menor", "core", "high"),
    ("homoglyph", "Letra de otro alfabeto", "Revisar", "core", "high"),
    ("draft", "Nota de trabajo olvidada", "Revisar", "core", "high"),
    ("orphan-note", "Llamada a nota sin nota", "Revisar", "core", "medium"),
    ("duplicate-far", "Párrafo repetido en otro capítulo", "Revisar", "core", "high"),
    ("scene-break", "Separador de escena sobrante", "Menor", "core", "high"),
    ("scene-text", "Separador escrito como texto", "Menor", "core", "high"),
    ("cacophony", "Cacofonía («y»/«e», «o»/«u»)", "Menor", "language", "high"),
    ("paronym", "Palabra confundida con otra parecida", "Menor", "language", "high"),
    ("paronym-check", "Posible confusión de palabra parecida", "Menor", "language", "medium"),
    ("verb-accent", "Falta tilde en verbo o pronombre", "Menor", "language", "high"),
    ("imperative", "Infinitivo usado como imperativo", "Menor", "language", "medium"),
    ("agreement", "Concordancia de género", "Menor", "language", "high"),
    ("agreement-verb", "Concordancia de sujeto y verbo", "Menor", "language", "medium"),
    ("plural", "Concordancia de número", "Menor", "language", "medium"),
    ("a-ver", "Confusión de «haber» y «a ver»", "Menor", "language", "medium"),
    ("sino", "«si no» por «sino»", "Menor", "language", "medium"),
    ("english-left", "Fragmento en inglés sin traducir", "Menor", "language", "medium"),
    ("cjk-punct", "Puntuación japonesa en texto en español", "Menor", "language", "high"),
    ("cjk-mark", "Marca japonesa en texto en español", "Menor", "language", "medium"),
    ("dialog-action", "Puntuación de inciso con verbo de acción", "Menor", "language", "medium"),
    ("false-friend", "Posible falso amigo del inglés", "Menor", "language", "medium"),
    ("crutch", "Muletilla repetida", "Menor", "style", "medium"),
    ("mente", "Abuso de adverbios en «-mente»", "Menor", "style", "medium"),
    ("same-start", "Párrafos seguidos con el mismo inicio", "Menor", "style", "medium"),
    ("long-sentence", "Oración muy larga", "Menor", "style", "medium"),
    ("address", "Mezcla de voseo y tuteo", "Menor", "style", "medium"),
    ("units", "Abreviatura de nivel inconsistente", "Menor", "style", "medium"),
    ("variant", "Variante léxica inconsistente", "Menor", "style", "medium"),
] + [(kind, title, "Menor", "language", "high") for kind, title, _, _, _ in TYPOS]

# Compatibilidad con Opciones y App.quality_kinds(), que desempaquetan 3-tuplas (kind, título, gravedad)
QUALITY_KINDS = [(kind, title, level) for kind, title, level, _, _ in KINDS]
KIND_LAYER = {kind: layer for kind, _, _, layer, _ in KINDS}
KIND_CONFIDENCE = {kind: conf for kind, _, _, _, conf in KINDS}


SCORE_WEIGHTS = {"Grave": 10, "Revisar": 3, "Menor": 1}


def quality_score(report, words):
    """Nota del libro de 0 a 100: cada aviso resta según su gravedad, por cada 10 000 palabras, para que un libro
    largo y uno corto se comparen igual."""
    if not words:
        return 100
    counts = collections.Counter(map(operator.attrgetter("level"), report))
    penalty = sum(SCORE_WEIGHTS.get(level, 0) * n for level, n in counts.items()) * 10000 / words
    return max(0, min(100, round(100 - penalty)))


def export_report(report, path, title, score):
    """Guarda el informe para otra persona: .csv (para Excel en español: «;» y UTF-8 con BOM) o una página .html
    que se lee sin la app."""
    rows = [(i.level, str(i.page), i.title, i.problem, i.solution, i.before) for i in report]
    head = ("Gravedad", "Página", "Aviso", "Problema", "Solución", "Texto")
    if str(path).lower().endswith(".csv"):
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f, delimiter=";").writerows([head, *rows])
        return
    counts = collections.Counter(i.level for i in report)
    summary = " · ".join(f"{counts[level]} {level.lower()}" for level in LEVELS if counts[level]) or "Sin avisos"
    color = {"Grave": "#c62828", "Revisar": "#b26a00", "Menor": "#1f5fb4"}
    cells = "\n".join(f'<tr><td class="lvl" style="color:{color.get(level, "#333")}">{html.escape(level)}</td>'
                      + "".join(f"<td>{html.escape(c)}</td>" for c in rest) + "</tr>" for level, *rest in rows)
    page = f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><title>Informe de calidad · {html.escape(title)}</title>
<style>
body {{ font: 15px/1.45 "Segoe UI", sans-serif; margin: 24px; color: #222; background: #fff; }}
h1 {{ font-size: 22px; margin: 0 0 4px; }} .muted {{ color: #666; margin: 0 0 16px; }}
.score {{ font-size: 18px; font-weight: 600; }}
table {{ border-collapse: collapse; width: 100%; }} th, td {{ border-bottom: 1px solid #ddd; padding: 6px 8px;
text-align: left; vertical-align: top; }} th {{ background: #f3f3f3; }} .lvl {{ font-weight: 600; white-space: nowrap; }}
</style></head><body>
<h1>Informe de calidad · {html.escape(title)}</h1>
<p class="muted"><span class="score">Nota {score}/100</span> · {html.escape(summary)}</p>
<table><tr>{"".join(f"<th>{h}</th>" for h in head)}</tr>
{cells}
</table></body></html>
"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
