"""Detectores de calidad por párrafo, por capítulo y de estructura del libro."""

import collections
import os
import re
import statistics
import unicodedata
from dataclasses import dataclass, field, replace

from lnc.motor.convert.language import CJK, counted
from lnc.motor.convert.markup import (
    ICON, NOTE, _inline, _letters, _line, _plain, _unhtml, cut_before, line_text, split_html, split_prefix,
)
from lnc.motor.convert.pdf_headings import TOC_TITLE
from lnc.motor.convert.pdf_input import DAMAGED
from lnc.motor.convert.pdf_ocr import OCR_FAILED
from lnc.motor.convert.pdf_paragraphs import PARAGRAPH_SCORE
from lnc.motor.convert.sections import CARD_TITLE, CREDIT, END_PUNCT, PART_TITLE, TOC_SKIPPED, WORD_DRAWING
from lnc.motor.convert.structure import ART_SECTION, ART_SHEET, number_gaps

from .lemma import synonyms
from .model import KIND_CONFIDENCE, Issue, _around, _cut, _remojibake
from .names import prepare_glossary, prepare_honorifics
from .spelling import prepare_spelling
from .typos import (
    LABEL,
    MOJIBAKE,
    QUOTE_LEAD,
    UNPAIRED_STYLE,
    _all_typos,
    _echo,
    _facts,
    _find_echo,
    _fix_title_case,
    _typos,
    _unpaired,
)


# Raya de diálogo que abre frase a media línea, tras un fin de frase: otro párrafo que el PDF unió.
# Las mismas rayas que DIALOGUE_OPEN de pdf_paragraphs, «─» (U+2500) incluida
DIALOGUE_INSIDE = re.compile(r"([.!?…][»”\"’)]*)\s+([—―–─])\s?(?=[¡¿A-ZÁÉÍÓÚÑ])")
# Lo mismo en la línea del editor, con etiquetas en medio: el corte va tras el signo y sus cierres
DIALOGUE_INSIDE_LINE = re.compile(
    r"[.!?…][»”\"’)]*(?:</[a-z]+>)*()\s+(?=(?:<[a-z][^>]*>)*[—―–─]\s?(?:<[a-z][^>]*>)*[¡¿A-ZÁÉÍÓÚÑ])")


def _merged_dialogue(text):
    """Cortes de DIALOGUE_INSIDE e índices de los que abren otro párrafo: solo la primera raya de un párrafo de
    narración. Tras otra raya o en un diálogo entre comillas, «¿eh? —Mitsuha miró…» es el narrador, correcto y
    sin forma de distinguirlo de otro hablante (Mitsuha 1: cientos de avisos falsos)."""
    found = list(DIALOGUE_INSIDE.finditer(text))
    if text[:1] in "—―–─“«\"" or not found or re.search("[—―–─]", text[:found[0].start(2)]):
        return found, []
    return found, [0]


def _split_merged(line, total, valid):
    """La línea del editor partida en los cortes válidos, o None si las etiquetas no casan o quedarían abiertas."""
    cuts = list(DIALOGUE_INSIDE_LINE.finditer(line))
    if len(cuts) != total:
        return None
    parts, start = [], 0
    for n in valid:
        parts.append(line[start:cuts[n].start(1)])
        start = cuts[n].end()
    parts.append(line[start:])
    for part in parts:
        opened = collections.Counter(re.findall(r"<([a-z]+)\b[^>]*(?<!/)>", part))
        if opened != collections.Counter(re.findall(r"</([a-z]+)>", part)):
            return None
    return "\n\n".join(parts)


# Un capítulo avisa si al menos esta parte de sus decisiones de párrafo (y DOUBT_MIN) quedó justo en el umbral
DOUBT_SHARE, DOUBT_MIN = 0.01, 4
DOUBT_BOOK = 0.15  # o esta parte del libro entero: un solo aviso
DOUBT_PROBLEM = ("En {} el PDF da pocas pistas de dónde acaba cada párrafo (sin sangría ni espacio de más): el "
                 "análisis pudo unir o partir algunos de más.")
DOUBT_SOLUTION = ("Repasa con «Editar texto…» (tecla E) junto al panel «Original»; la barra de abajo dice por qué "
                  "se cortó cada párrafo.")


def _doubts(blocks):
    """(dudosas, decisiones) del motor en estos bloques. Dudosa: un corte justo en el umbral a media frase, o una
    unión a un punto de ser corte. Un corte por «cabía» tras un punto casi siempre acierta (Farming Life, Oukoku).
    Las de la segunda pasada («cierra frase») ya se comprobaron."""
    doubtful = total = 0
    for b in blocks:
        for n, (score, reasons) in enumerate(([b.why] if b.why else []) + list(b.joins)):
            if abs(score) == float("inf") or "cierra frase" in reasons:
                continue
            total += 1
            opened = n == 0 and bool(b.why)
            doubtful += (score == PARAGRAPH_SCORE and "frase abierta" in reasons if opened
                         else score == PARAGRAPH_SCORE - 1)
    return doubtful, total


def line_parts(b):
    """[(clave de línea del PDF, inicio, fin)] que ocupa b; vacío si b no viene del análisis de párrafos."""
    if not (b.why or b.joins):
        return ()
    skip, rest = b.span or (0, 0)
    return [(line, skip if n == 0 else 0, line[-1] - (rest if n == len(b.lines) - 1 else 0))
            for n, line in enumerate(b.lines)]


@dataclass
class ReportContext:
    """Contexto compartido por los detectores de quality_report durante una pasada sobre el libro."""
    book: object
    blocks: list
    lines: collections.Counter
    owner: dict
    heads: list
    spanish: bool
    in_english: bool
    honorifics: dict
    honorific: re.Pattern | None
    named: dict
    names: re.Pattern | None
    spelling_hits: dict = field(default_factory=dict)
    extra_known: frozenset = frozenset()
    ocr_proper: frozenset | None = None
    ocr_text: str | None = None
    proper_names: frozenset | None = None
    duplicate_blocks: set = field(default_factory=set)
    prev_text: str | None = None
    prev_crutch: str | None = None
    unpaired_signs: dict = field(default_factory=dict)
    leftovers: dict = field(default_factory=dict)


def build_context(book, glossary, lang, active_layers, known=()):
    """Prepara las tablas compartidas (frecuencias, líneas del PDF, honoríficos, glosario y ortografía)."""
    blocks = book.blocks
    known = tuple(known)  # se recorre dos veces: un generador llegaría vacío a la ortografía
    spanish, in_english = lang.lower().startswith("es"), lang.lower().startswith("en")
    extra_known = set()
    for entry in (*glossary, *known):
        item = unicodedata.normalize("NFC", str(entry)).strip().lower()
        if item:
            extra_known.add(item)
            for token in re.findall(r"[^\W\d_]+", item):
                extra_known.add(token)
    if "core" in active_layers:
        lines = collections.Counter(_plain(b).strip() for b in blocks if _loose(b))
        heads = [k for k, b in enumerate(blocks) if b.kind == "heading"] + [len(blocks)]
        # línea del PDF (página, rectángulo y letras) -> [(párrafo, letras que ocupa en ella)]. Solo los del análisis
        # (why o joins). Partido a mano a media línea, esa línea va en los dos trozos, cada uno con su parte
        # (Block.span): solo es texto repetido si las partes se pisan
        owner = {}
        for k, b in enumerate(blocks):
            for key, lo, hi in line_parts(b):
                owner.setdefault(key, []).append((k, lo, hi))
    else:
        lines, heads, owner = collections.Counter(), [], {}
    if "language" in active_layers:
        honorifics, honorific = prepare_honorifics(blocks)
        named, names = prepare_glossary(book, glossary)
        spelling_hits = prepare_spelling(book, glossary, known) if spanish else {}
    else:
        honorifics, honorific, named, names, spelling_hits = {}, None, {}, None, {}
    return ReportContext(book, blocks, lines, owner, heads, spanish, in_english, honorifics, honorific, named, names,
                         spelling_hits, frozenset(extra_known))


def _drop(k):
    """Edición que elimina el bloque k completo."""
    return (k, k + 1, "")


def check_skipped(ctx):
    """Avisos de páginas con texto del PDF que no entró en el libro."""
    unread = [Issue("skipped", None, page, "Grave", "Página sin leer",
                    f"En la página {page}, {why}. En el libro está como ilustración.",
                    "Cierra el libro y vuelve a abrirlo: solo se intenta otra vez con las páginas que faltan. Si sigue igual, "
                    "escribe su texto con «Editar texto…» (tecla E).")
              for page, _, why in ctx.book.skipped if why == OCR_FAILED]
    unread += [Issue("skipped", None, page, "Grave", "Página dañada",
                     f"La página {page} está dañada en el PDF: en el libro falta su texto o una parte.",
                     "Vuelve a descargar el PDF y ábrelo de nuevo: suele ser una descarga cortada.")
               for page, _, why in ctx.book.skipped if why == DAMAGED]
    drawings = collections.Counter(page for page, _, why in ctx.book.skipped if why == WORD_DRAWING)
    unread += [Issue("skipped", None, page, "Grave", "Gráfico de Word no incluido",
                     f"La página {page} tiene {counted(n, 'gráfico')} o SmartArt que Word dibuja al abrir el documento: en el libro no "
                     f"{'está' if n == 1 else 'están'}.",
                     "En Word, cópialo y pégalo como imagen («Pegado especial»), guarda y vuelve a abrir el libro; o añade su captura con "
                     "«Editar texto…» (tecla E). Si no hace falta, ignora el aviso.")
               for page, n in drawings.items()]
    return unread + [Issue("skipped", None, page, "Grave", f"Texto no incluido ({letters} letras)",
                  f"La página {page} tiene texto que no entró en el libro: {why}.",
                  "Mira la página en la vista previa del PDF. Si era texto de la novela, cópialo en su "
                  "capítulo con «Editar texto…» (tecla E). Si era un índice o créditos, ignora el aviso.")
            for page, letters, why in ctx.book.skipped
            if letters >= 20 and not (why == TOC_SKIPPED and ctx.book.toc)]  # índice leído: lo compara la ventana


def check_twice(ctx, k, b, text):
    """Aviso si una línea del PDF aparece solapada en dos párrafos distintos."""
    # el de antes es el original. Una letra o dos en común entre trozos de una línea partida es el reparto de
    # letras; la línea entera en los dos («No») sí es texto repetido
    other = next((j for key, lo, hi in line_parts(b) for j, lo2, hi2 in ctx.owner[key]
                  if j < k and min(hi, hi2) - max(lo, lo2) > (0 if (lo, hi) == (lo2, hi2) == (0, key[-1]) else 2)),
                 None)
    if other is None:
        return []
    return [Issue("twice", k, b.page, "Revisar", "Línea del PDF en dos párrafos",
                  f"Una línea de la página {b.page} del PDF está también en otro párrafo (página "
                  f"{ctx.blocks[other].page}): el texto puede salir repetido.",
                  "Compara los dos párrafos con «Editar texto…» (tecla E) y quita lo repetido.",
                  _cut(text), text=text)]


def check_lower(ctx, k, b, text):
    """Aviso si el párrafo empieza en minúscula (probable continuación del párrafo anterior)."""
    # una dirección web no es una frase; en versalitas la minúscula se ve mayúscula (boleto de Azure Sword 2)
    if not (text[:1].islower() and not re.match(r"(https?:|www\.)", text)
            and not re.match(r'\s*(?:<[^>]+>)*<small class="sc">', b.html)):
        return []
    blocks = ctx.blocks
    # El párrafo anterior, saltando ilustraciones y separadores (la página se cortó con una imagen)
    j = next((j for j in range(k - 1, -1, -1) if blocks[j].kind in ("p", "heading")), None)
    head = _plain(blocks[j]).strip() if j is not None and blocks[j].kind == "p" else ""
    before = _cut(head, tail=True) + " ¶\n" + _cut(text) if head else _cut(text)
    problem = ("Empieza en minúscula: suele ser el final de la frase del párrafo anterior, cortada por "
               "un cambio de página o una ilustración.")
    if head and not head.endswith(END_PUNCT):
        between = [_line(blocks[i], i) for i in range(j + 1, k)]  # se quedan tras el párrafo unido
        # el segundo pierde su <center>/<marco>: si no, quedaría escrito en medio del párrafo
        tail = _line(replace(b, align=""), k).lstrip()
        edit = (j, k + 1, "\n\n".join([_line(blocks[j], j).rstrip() + " " + tail] + between))
        return [Issue("lower", k, b.page, "Revisar", "Párrafo partido", problem,
                      "Unirlo al párrafo anterior.", before,
                      _cut(head, tail=True) + " " + _cut(text), edit, text)]
    # Maryoku 9: el anterior ya acaba la frase; unirlos a ciegas mezclaría texto desordenado
    return [Issue("lower", k, b.page, "Revisar", "Párrafo partido", problem + (
                  " Pero el párrafo anterior ya termina la frase: puede faltar texto o estar "
                  "desordenado." if head else " Pero va justo tras un título."),
                  "Compáralo con la página del PDF y corrígelo con «Editar texto…» (tecla E): "
                  "busca de dónde viene el principio de la frase.", before, text=text)]


def check_long(ctx, k, b, text):
    """Aviso si el párrafo supera los 3000 caracteres."""
    if len(text) <= 3000:
        return []
    return [Issue("long", k, b.page, "Revisar", f"Párrafo muy largo ({len(text)} caracteres)",
                  "Un párrafo tan largo suele ser varios unidos: el PDF no marcaba bien dónde "
                  "empieza cada uno.",
                  "Ábrelo con «Editar texto…» (tecla E) y deja una línea en blanco donde empiece "
                  "cada párrafo.", _cut(text, 400), text=text)]


def check_merged(ctx, k, b, text):
    """Aviso si una raya de diálogo abre frase tras la narración dentro del mismo párrafo."""
    found, valid = _merged_dialogue(text) if ctx.spanish and not (b.align or b.opening) else ([], [])
    if not valid:
        return [], False
    first = found[valid[0]]
    split = _split_merged(_line(b, k), len(found), valid)
    issue = Issue("merged", k, b.page, "Revisar", "Posible párrafo unido",
                  "Una raya de diálogo abre frase tras la narración: en español cada intervención "
                  "va en su propio párrafo, y en el PDF a menudo lo era.",
                  "Separarlo en dos párrafos." if split else
                  "Compáralo con la página del PDF y sepáralo con «Editar texto…» (tecla E).",
                  _cut(text[:first.end()], tail=True) + _cut(text[first.end():]),
                  _cut(text[:first.end(1)], tail=True) + " ¶\n" + _cut(text[first.start(2):])
                  if split else "", (k, k + 1, split) if split else None, text)
    return [issue], True


def check_joined(ctx, k, b, text, has_merged):
    """Aviso por unión dudosa de línea corta detectada en el análisis del PDF."""
    if not (b.doubtful and not has_merged):
        return []
    prefix, line = split_prefix(_line(b, k))
    cuts = set()
    for start in b.doubtful:
        at = cut_before(line, start)
        if at is not None:  # dos sitios iguales o el texto cambió: que lo decida una persona
            cuts.add(at)
    parts = []
    for at in sorted(cuts, reverse=True):
        line, tail = split_html(line, at)
        parts.append(tail)
    split = "\n\n".join([prefix + line.lstrip(), *reversed(parts)]) if parts else ""
    first = b.doubtful[0][:24]
    at = text.find(" " + first)
    return [Issue("joined", k, b.page, "Revisar", "Posible párrafo unido (línea corta)",
                  "En el PDF una línea acaba la frase lejos del margen y la siguiente empieza en "
                  "mayúscula, sin sangría ni espacio de más: puede ser un párrafo nuevo.",
                  "Separarlo en párrafos." if split else
                  "Compáralo con la página del PDF y sepáralo con «Editar texto…» (tecla E).",
                  _cut(text[:at], tail=True) + " " + _cut(text[at + 1:]) if at >= 0 else _cut(text),
                  _cut(text[:at], tail=True) + " ¶\n" + _cut(text[at + 1:]) if split and at >= 0
                  else "", (k, k + 1, split) if split else None, text)]


IMAGE_MARK = re.compile(r"\W*(?:imagen|image|ilustraci[oó]n|illustration)\W*", re.I)  # el hueco que dejó el grupo


def _loose(b):
    """¿Es un párrafo suelto? Los de recuadros y tablas («HP: 10/10») se repiten por la historia: no son encabezados."""
    return b.kind == "p" and not b.align.startswith(("frame", "table"))


def _run(ctx, k, text):
    """Cuántos párrafos seguidos dicen text junto al bloque k, hasta tres; las ilustraciones de en medio no cuentan.
    Un separador corta: lo mismo dicho en otra escena es del autor."""
    run = 1
    for order in (range(k - 1, -1, -1), range(k + 1, len(ctx.blocks))):
        for n in order:
            b = ctx.blocks[n]
            if b.kind in ("heading", "break") or b.kind == "p" and (run > 2 or _plain(b).strip() != text):
                break
            run += b.kind == "p"
    return run


def _leftover(ctx, text):
    """¿Sobra la línea repetida text? Un encabezado o un pie del PDF abre o cierra su página, casi siempre a la misma
    altura. «Perspectiva de Nord» o una línea de la ventana de estado, no, y «Arreglar todos» las quitaba de la novela.
    Sin posiciones (Word) no se sabe: se avisa."""
    if text not in ctx.leftovers:
        blocks = ctx.blocks
        same = [k for k, b in enumerate(blocks) if _loose(b) and _plain(b).strip() == text]

        def edge(k, step):
            page, k = blocks[k].page, k + step
            while 0 <= k < len(blocks) and blocks[k].page == page:
                if ctx.lines[_plain(blocks[k]).strip()] < 3:  # salta las otras líneas de un encabezado de varias
                    return False
                k += step
            return True
        heights = [blocks[k].lines[0][2] for k in same if blocks[k].lines]
        middle = statistics.median_low(heights) if heights else 0
        ctx.leftovers[text] = bool(
            CREDIT.match(text) or IMAGE_MARK.fullmatch(text) or not heights
            or 2 * sum(abs(y - middle) <= 6 for y in heights) > len(heights)
            and 2 * sum(edge(k, -1) or edge(k, 1) for k in same) > len(same))
    return ctx.leftovers[text]


def check_repeated_or_number(ctx, k, b, text, number):
    """Avisos mutuamente excluyentes de número suelto, línea repetida (encabezado/pie) o párrafo duplicado."""
    if number:
        return [Issue("number", k, b.page, "Revisar", "Número suelto",
                      "Un párrafo que solo es un número suele ser el número de página del PDF.",
                      "Quitarlo.", text, "", _drop(k), text)]
    if (len(text) < 60 and ctx.lines[text] >= 3 and text[:1].isalnum() and not text.endswith(END_PUNCT)
            and not ctx.book.origin and _loose(b) and _leftover(ctx, text)):
        # "Einherjar Project" sí; un diálogo repetido ("¿Eh?", "Ya veo.") empieza con signo o acaba en punto
        return [Issue("repeated", k, b.page, "Revisar", f"Línea repetida {ctx.lines[text]} veces",
                      "Una línea corta que se repite por todo el libro suele ser el encabezado o el "
                      "pie de página del PDF.", "Quitarla (con «Arreglar todos» se quitan todas).",
                      text, "", _drop(k), text)]
    # tres o más seguidos («<<Rechazado>>» once veces) los escribió el autor; un pegado doble deja dos
    if text == ctx.prev_text and len(text) >= 20 and _run(ctx, k, text) == 2:
        ctx.duplicate_blocks.add(k)
        return [Issue("duplicate", k, b.page, "Revisar", "Párrafo duplicado",
                      "Es igual que el párrafo anterior: el PDF lo repetía o se pegó dos veces.",
                      "Quitar la copia.", _cut(text), "", _drop(k), text)]
    return []


def check_link(ctx, k, b, text, link):
    """Aviso por enlace o red social del grupo de traducción."""
    if not link:
        return []
    short = len(text) < 200  # un aviso del grupo; uno largo puede ser texto de la novela con un nombre
    return [Issue("link", k, b.page, "Menor", "Enlace o red social",
                  "Enlaces y redes del grupo de traducción: en un lector no se pueden abrir.",
                  "Quitarlo." if short else "Quita el enlace con «Editar texto…» (tecla E).",
                  _cut(text), "", _drop(k) if short else None, text)]


def check_broken(ctx, k, b, text, broken):
    """Aviso por caracteres rotos (mojibake UTF-8 o carácter de reemplazo)."""
    if not broken:
        return []
    m = MOJIBAKE.search(text) or re.search("\ufffd", text)
    fixed = _remojibake(_line(b, k)) if MOJIBAKE.search(text) else None
    return [Issue("broken", k, b.page, "Grave", "Caracteres rotos",
                  "Hay letras que el PDF guardó mal (tildes o eñes cambiadas por símbolos).",
                  "Corregirlas." if fixed else "Corrígelas con «Editar texto…» (tecla E) o con "
                  "«Reemplazos…» si se repiten en todo el libro.",
                  _around(text, m.start(), m.end()),
                  _around(_remojibake(text) or "", m.start(), m.end()) if fixed else "",
                  (k, k + 1, fixed) if fixed else None, text)]


def check_english(ctx, k, b, text, english):
    """Aviso por párrafo que parece estar sin traducir (en inglés)."""
    if not english:
        return []
    return [Issue("english", k, b.page, "Revisar", "Texto sin traducir",
                  "El párrafo parece estar en inglés: el traductor se lo saltó o es una nota del "
                  "grupo.", "Tradúcelo o quítalo con «Editar texto…» (tecla E).", _cut(text),
                  text=text)]


def check_unpaired(ctx, k, b, text, nxt, link):
    """Aviso por comillas o paréntesis sin pareja en el párrafo (salvo citas multipárrafo)."""
    unpaired = _unpaired(text) if not link else None
    if unpaired:
        sign, open_ = unpaired[1:]
        twin = _unpaired(nxt if open_ else ctx.prev_text or "")
        # Cita o diálogo de varios párrafos: los siguientes empiezan con comillas y solo el último cierra
        # (Maryoku, Kage); o el PDF partió el párrafo y el signo que falta está en el de al lado
        if sign != "(" and QUOTE_LEAD.match(nxt if open_ else text) or twin and twin[1:] == (sign, not open_):
            unpaired = None
    if not unpaired:
        return []
    pos = unpaired[0]
    ctx.unpaired_signs[k] = unpaired[1]
    return [Issue("unpaired", k, b.page, "Revisar", "Signo sin pareja",
                  "Se abren comillas o un paréntesis que no se cierran, o se cierran sin abrirse: "
                  "falta un signo o sobra.",
                  "Compáralo con el PDF y corrígelo con «Editar texto…» (tecla E).",
                  _around(text, pos, pos + 1), text=text)]


def check_echo(ctx, k, b, text):
    """Aviso de estilo por palabra larga o raíz verbal repetida a poca distancia, con sinónimos del tesauro."""
    echo = _echo(text) if ctx.spanish else None
    if not echo:
        return []
    hit = _find_echo(text)
    word = text[echo[0]:echo[1]]
    first = hit[2] if hit else word
    if first.lower() == word.lower():
        problem = f"«{word}» sale dos veces en pocas palabras: suena repetido."
    else:
        problem = f"«{first}» y «{word}» repiten la misma raíz verbal en pocas palabras: suena repetido."
    syns = synonyms(word, limit=5)
    solution = "Cambia una por un sinónimo o reescribe la frase con «Editar texto…» (tecla E)."
    if syns:
        solution += f" Sinónimos: {', '.join(syns)}."
    return [Issue("echo", k, b.page, "Menor", "Palabra repetida cerca",
                  problem, solution, _around(text, *echo), text=text, confidence="medium")]


def check_icon(ctx, k, b, line, text):
    """Aviso por símbolo del PDF insertado como imagen en línea sin reconocer."""
    if not ICON.search(line):
        return []
    return [Issue("icon", k, b.page, "Menor", "Icono sin reconocer",
                  "El PDF dibuja aquí un símbolo como imagen y no se parece a ningún carácter conocido: "
                  "va en el libro como una imagen pequeña dentro del texto.",
                  "Si es un símbolo de texto (♡, ★, ♪…), bórralo y escribe el carácter con «Editar "
                  "texto…» (tecla E), en «Insertar › Símbolos». Si se ve bien, ignora el aviso.",
                  _cut(_unhtml(ICON.sub("[icono]", b.html)).strip()), text=text)]


def check_typos(ctx, k, b, line, text, link, japanese):
    """Avisos de erratas típicas de traducciones fan (tablas TYPOS y USAGE_TYPOS) en el párrafo."""
    if not (ctx.spanish and not link and not japanese):
        return []
    rules = _all_typos()
    found = []
    for t, fixed in _typos(line):
        kind, title, _, why, solution = rules[t]
        before, after = line_text(line), line_text(fixed)
        n = len(os.path.commonprefix([before, after]))
        found.append(Issue(kind, k, b.page, "Menor", title, why, solution,
                           _around(before, n, n), _around(after, n, n + len(after) - len(before)),
                           (k, k + 1, fixed), text, confidence=KIND_CONFIDENCE.get(kind, "high")))
    return found


def check_capital(ctx, k, b, text, capital, link):
    """Aviso por minúscula tras un punto (ignorando puntos finales dentro de notas al pie)."""
    # La nota al pie va dentro del párrafo: su punto final no corta la frase (Psychology of Harem 2)
    flow = _unhtml(NOTE.sub(" ", b.html)).strip() if capital and NOTE.search(b.html) else text
    capital = _facts(flow)[4] if flow is not text else capital
    if not (capital and not link):
        return []
    return [Issue("capital", k, b.page, "Menor", "Minúscula tras un punto",
                  "Tras un punto la frase nueva empieza en mayúscula. Si la frase sigue, el punto "
                  "sobra: suele quedar de un salto de línea del PDF.",
                  "Compáralo con el PDF y corrígelo con «Editar texto…» (tecla E): quita el punto o "
                  "pon la mayúscula.", _around(flow, *capital), text=text)]


def check_end(ctx, k, b, text, nxt, letter_end, link):
    """Aviso si un párrafo largo acaba en letra y el siguiente empieza en mayúscula."""
    if not (len(text) >= 40 and letter_end and nxt[:1].isupper() and not link and not b.align.startswith("table")
            and not LABEL.match(text.strip()) and not LABEL.match(nxt)):  # una fila de tabla no es prosa
        return []
    return [Issue("end", k, b.page, "Menor", "Falta el punto final",
                  "El párrafo acaba sin punto y el siguiente empieza en mayúscula: falta el punto, "
                  "o el párrafo está partido y el siguiente sigue la frase.",
                  "Compáralo con el PDF y corrígelo con «Editar texto…» (tecla E): pon el punto o "
                  "une los dos párrafos.", _cut(text, tail=True) + " ¶\n" + _cut(nxt), text=text)]


def filter_unpaired_style(ctx, report):
    """Descarta avisos «Signo sin pareja» de un signo cuando se repite como estilo en todo el libro."""
    # Un signo sin pareja en todo el libro es el estilo del grupo (Maryoku no cierra las “ del diálogo), no una
    # errata: decenas de avisos que nadie va a revisar uno a uno
    many = {s for s, n in collections.Counter(ctx.unpaired_signs.values()).items() if n > UNPAIRED_STYLE}
    return [i for i in report if not (i.kind == "unpaired" and ctx.unpaired_signs[i.block] in many)]


def active_chapters(book, chapters=None):
    """Los bloques donde empieza cada capítulo que sale en el libro, en orden (chapters; None: los del análisis)."""
    return sorted({k for k in (book.candidates if chapters is None else chapters) if 0 <= k < len(book.blocks)})


def check_book_confidence(ctx, chapters):
    """Aviso único si todo el libro tiene demasiados cortes de párrafo dudosos. chapters: active_chapters."""
    # Todo el libro dudoso (Farming Life: sin sangría ni aire, cada corte por una sola pista): un aviso, no uno por capítulo
    doubtful, total = _doubts(ctx.blocks)
    whole = doubtful >= max(DOUBT_MIN, DOUBT_BOOK * total) and ctx.book.candidates
    if not whole:
        return [], False
    k = min(chapters or ctx.book.candidates)
    issue = Issue("confidence", k, ctx.blocks[k].page, "Revisar",
                  f"Libro con cortes de párrafo dudosos ({doubtful} de {total})", DOUBT_PROBLEM.format("el libro"),
                  DOUBT_SOLUTION, _cut(_plain(ctx.blocks[k]).strip()), text=_plain(ctx.blocks[k]).strip())
    return [issue], True


def check_title_case(ctx, k, title):
    """Aviso si un título en español usa mayúsculas de título al estilo inglés."""
    if not ctx.spanish:
        return []
    blocks = ctx.blocks
    line = _line(blocks[k], k)
    fixed = _fix_title_case(line, blocks[k].opening)
    if not fixed:
        return []
    prefix = blocks[k].opening or ("# " if fixed.startswith("# ") else "")
    after_plain = _unhtml(_inline(fixed[len(prefix):])).strip()
    return [Issue(
        "title_case", k, blocks[k].page, "Menor", "Mayúsculas de título al estilo inglés",
        "En español solo va en mayúscula la primera palabra del título y los nombres propios, no todas "
        "las palabras.",
        "«Arreglar» pone en minúscula solo artículos, preposiciones y conjunciones; el resto (por si hay "
        "nombres propios) revísalo con «Editar texto…» (tecla E).",
        _cut(title), _cut(after_plain), (k, k + 1, fixed), title)]


def check_short_chapter(ctx, k, nxt, title):
    """Aviso si un capítulo tiene menos de 300 letras (salvo portadillas o partes)."""
    blocks = ctx.blocks
    letters = sum(_letters(_plain(b)) for b in blocks[k + 1:nxt] if b.kind == "p")
    if letters >= 300 or PART_TITLE.match(title):
        return []
    # Solo láminas: la portadilla de Farming Life 1, «Ilustraciones»… y, en un EPUB, la que sea: el título es de su índice
    epub = bool(ctx.book.origin)
    if not letters and (any(b.kind == "image" and b.keep for b in blocks[k + 1:nxt])
                        and (epub or CARD_TITLE.match(title) or ART_SECTION.match(title) or ART_SHEET.match(title))
                        or epub and TOC_TITLE.fullmatch(title)):  # su página de índice, que la app no edita
        return []
    return [Issue("short", k, blocks[k].page, "Revisar", f"Capítulo muy corto ({counted(letters, 'letra')})",
                  f"«{title}» casi no tiene texto: puede ser un título mal detectado (una cita, "
                  "un cartel) o un capítulo cuyo texto quedó en otro.",
                  "Si no es un capítulo, cámbialo a Subtítulo (tecla S) o quítalo (tecla Q) en la "
                  "lista.", _cut(title + "\n" + " ".join(_plain(b) for b in blocks[k + 1:nxt]
                                                         if b.kind == "p")), text=title)]


def check_chapter_confidence(ctx, k, nxt, title, whole):
    """Aviso si un capítulo concreto tiene cortes de párrafo dudosos por encima del umbral."""
    if whole:
        return []
    doubtful, total = _doubts(ctx.blocks[k + 1:nxt])
    if doubtful < max(DOUBT_MIN, DOUBT_SHARE * total):
        return []
    return [Issue("confidence", k, ctx.blocks[k].page, "Revisar",
                  f"Capítulo con cortes de párrafo dudosos ({doubtful} de {total})",
                  DOUBT_PROBLEM.format(f"«{title}»"), DOUBT_SOLUTION, _cut(title), text=title)]


def check_chapter_gaps(ctx, titles, chapters):
    """Avisos por saltos en la numeración de los capítulos activos."""
    blocks = ctx.blocks
    given = list(ctx.book.candidates if chapters is None else chapters)  # en el orden de titles
    names = dict(zip(given, titles)) if isinstance(titles, (tuple, list)) and len(titles) == len(given) else {}
    cand_titles = {k: names[k] if k in names else _plain(blocks[k]).strip() for k in active_chapters(ctx.book, chapters)}
    found = []
    for gap in number_gaps(cand_titles.items()):
        prev_title, next_title = cand_titles[gap.after], cand_titles[gap.before]
        missing = str(gap.missing[0]) if len(gap.missing) == 1 else f"{gap.missing[0]} a {gap.missing[-1]}"
        lead = f"Falta el capítulo {missing}" if len(gap.missing) == 1 else f"Faltan los capítulos {missing}"
        found.append(Issue(
            "gap", gap.before, blocks[gap.before].page, "Revisar", lead,
            f"{lead} entre «{prev_title}» y «{next_title}»: puede que su título esté en una ilustración.",
            "Busca su título en el documento (Ctrl+F) y márcalo como Capítulo (tecla C). Si "
            "el original tampoco lo tiene, ignora el aviso.",
            next_title, text=next_title,
        ))
    return found
