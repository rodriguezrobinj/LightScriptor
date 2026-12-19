"""Detectores de estilo del informe de calidad (capa «style»): muletillas, -mente, inicios, frases largas, voseo/tuteo, unidades y variantes."""

import collections
import os
import re

from lnc.motor.convert.markup import SCENE_BREAK, TAGS, _line, _plain
from lnc.motor.convert.memo import _memo

from .lemma import match_case
from .model import Issue, _around
from .ocr import _foreign
from .typos import HELD_DOT, TITLE_DOT, _beside_icons, _englishy


# 1. Muletillas cerradas
CRUTCHES = (
    "sin embargo",
    "de repente",
    "de pronto",
    "en ese momento",
    "por alguna razón",
    "al parecer",
    "en cualquier caso",
    "por supuesto",
    "de hecho",
    "sin más",
)
_CRUTCH_RE = re.compile(
    r"(?<![\w-])(" + "|".join(re.escape(c) for c in CRUTCHES) + r")(?![\w-])",
    re.I,
)
_LEAD_PUNCT = re.compile(r"^[\s—―–─«“\"'‘¡¿(\[]*")

# 2. Adverbios en -mente (se excluyen sustantivos, adjetivos y verbos acabados en -mente)
_MENTE_RE = re.compile(r"(?<![\w-])([^\W\d_]+mente)(?![\w-])", re.I)
_NON_ADVERB_MENTE = frozenset(
    "mente demente clemente inclemente simiente amente aumente comente fermente fomente "
    "lamente pavimente reglamente sedimente tormente vehemente alimente atormente argumente "
    "complemente documente experimente fundamente implemente instrumente ornamente suplemente cimente".split()
)
_SENTENCE_SPLIT = re.compile(r"(?<!\d)\.(?!\d)|[!?…;]+")
_WORD_RE = re.compile(r"[^\W_]+(?:'[^\W_]+)?")

# 3. Inicios repetidos de párrafos seguidos (solo narración en español, palabras de ≥3 letras no funcionales)
_START_WORD_RE = re.compile(r"^[\s¡¿(\[]*([^\W\d_]+)")
_DIALOG_OPEN_RE = re.compile(r"^\s*(?:[—―–─]|[«“\"])")
_ENUM_HINT_RE = re.compile(r"[:\d]")
_SAME_START_SKIP = frozenset(
    "el la los las un una unos unas al del "
    "a ante bajo con contra de desde durante en entre hacia hasta mediante para por según sin sobre tras "
    "y e o u ni pero mas aunque sino porque pues que como "
    "no es se lo le su".split()
)

# 5. Mezcla de voseo y tuteo (solo formas inequívocas de voseo; «decís» y «venís» son también de vosotros)
_PREV_WORD_RE = re.compile(r"([^\W\d_]+)\s+$")
_PREPOSITIONS = frozenset("a de con para por sin sobre hacia contra entre".split())
_NOT_VERB_AFTER_PRON = frozenset(
    "más además quizás jamás detrás atrás demás apenas entonces antes después mientras siempre nunca "
    "también todavía veces cosas personas palabras horas días manos partes tampoco donde cuando".split()
)
_VOSEO_WORDS = "sos|tenés|querés|podés|sabés|hacés|mirá|vení|decime|escuchame"
_VOSEO_VERBS = (
    r"(?:sos|eras|fuiste|estabas|estuviste|tenías|tuviste|podías|pudiste|querías|quisiste|"
    r"sabías|supiste|decías|dijiste|hacías|hiciste|venías|viniste|ibas|vas|das|ves|"
    r"estás|tienes|quieres|puedes|sabes|dices|vienes|haces|eres|"
    r"[a-záéíóúñü]+(?:ás|és|ís|aste|iste|abas|ías|arás|erás|irás|arías|erías|irías|aras|ieras))"
)
_VOSEO_RE = re.compile(
    rf"(?<![\w-])(?:(vos)\s+({_VOSEO_VERBS})|({_VOSEO_WORDS}))(?![\w-])",
    re.I,
)
_TUTEO_WORDS = "eres|tienes|quieres|puedes"
_TUTEO_VERBS = (
    r"(?:eres|estás|tienes|quieres|puedes|sabes|dices|vienes|haces|vas|das|ves|has|debes|"
    r"eras|fuiste|estabas|estuviste|tenías|tuviste|podías|pudiste|querías|quisiste|"
    r"sabías|supiste|decías|dijiste|hacías|hiciste|venías|viniste|ibas|"
    r"[a-záéíóúñü]+(?:as|es|aste|iste|abas|ías|arás|erás|irás|arías|erías|irías|aras|ieras))"
)
_TUTEO_RE = re.compile(
    rf"(?<![\w-])(?:(tú)\s+({_TUTEO_VERBS})|({_TUTEO_WORDS}))(?![\w-])",
    re.I,
)

# 6. Abreviaturas de nivel (solo abreviaturas entre sí; «nivel N» / «Nivel N» en narración no entra)
_LEVEL_RE = re.compile(r"(?<![\w-])(Nv\.?|Nvl\.?|Lv\.?|Lvl\.?|LV\.?)\s+(\d+)(?![\w-])")
_UNIT_PREF = {"Nv.": 0, "Nvl.": 1, "Nv": 2, "Nvl": 3, "Lv.": 4, "Lvl.": 5, "Lv": 6, "Lvl": 7, "LV": 8, "LV.": 9}

# 7. Variantes léxicas cerradas (sin sólo/solo por la ambigüedad del adjetivo «solo»)
VARIANT_FAMILIES = (
    ("oscuro/obscuro", (
        ("oscuro", "obscuro"),
        ("oscura", "obscura"),
        ("oscuros", "obscuros"),
        ("oscuras", "obscuras"),
        ("oscuridad", "obscuridad"),
        ("oscuridades", "obscuridades"),
    )),
    ("psicología/sicología", (
        ("psicología", "sicología"),
        ("psicológico", "sicológico"),
        ("psicológica", "sicológica"),
        ("psicológicos", "sicológicos"),
        ("psicológicas", "sicológicas"),
        ("psicólogo", "sicólogo"),
        ("psicóloga", "sicóloga"),
        ("psicólogos", "sicólogos"),
        ("psicólogas", "sicólogas"),
    )),
    ("septiembre/setiembre", (("septiembre", "setiembre"),)),
    ("período/periodo", (("período", "periodo"), ("períodos", "periodos"))),
    ("vídeo/video", (("vídeo", "video"), ("vídeos", "videos"))),
    ("icono/ícono", (("icono", "ícono"), ("iconos", "íconos"))),
)
_VARIANT_INFO = {}
for _fam_name, _pairs in VARIANT_FAMILIES:
    for _a, _b in _pairs:
        _VARIANT_INFO[_a] = (_fam_name, 0, _b)
        _VARIANT_INFO[_b] = (_fam_name, 1, _a)
_VARIANT_RE = re.compile(
    r"(?<![\w-])(" + "|".join(sorted(_VARIANT_INFO, key=len, reverse=True)) + r")(?![\w-])",
    re.I,
)


def _in_mark(line, pos):
    """True si pos cae dentro de una etiqueta HTML (<…>) o de una nota al pie ([Nota: …])."""
    if line.rfind("<", 0, pos) > line.rfind(">", 0, pos):
        return True
    note = line.rfind("[Nota: ", 0, pos)
    return note >= 0 and line.find("]", note, pos) == -1


def _preview_pair(line, fixed, old_len, new_len):
    """(antes, después) alrededor del primer punto en que difieren line y fixed sin etiquetas."""
    before_plain, after_plain = TAGS.sub("", line), TAGS.sub("", fixed)
    pos = len(os.path.commonprefix([before_plain, after_plain]))
    return _around(before_plain, pos, pos + old_len), _around(after_plain, pos, pos + new_len)


def _prev_word(text, pos):
    """Palabra en minúscula inmediatamente anterior a pos, o cadena vacía si no hay."""
    m = _PREV_WORD_RE.search(text, max(0, pos - 40), pos)
    return m[1].lower() if m else ""


@_memo
def _crutch_scan(text):
    """Muletillas repetidas dentro del párrafo y muletilla inicial, memoizadas por texto.
    Devuelve (((muletilla, inicio, fin), ...), (muletilla, inicio, fin) | None)."""
    if not text or not _CRUTCH_RE.search(text):
        return (), None
    seen = set()
    repeated = []
    reported = set()
    leading = None
    lead_end = _LEAD_PUNCT.match(text).end()
    for m in _CRUTCH_RE.finditer(text):
        low = m[1].lower()
        if leading is None and m.start() == lead_end:
            leading = (low, m.start(), m.end())
        if low in seen and low not in reported:
            reported.add(low)
            repeated.append((low, m.start(), m.end()))
        else:
            seen.add(low)
    return tuple(repeated), leading


def check_crutch(ctx, k, b, text):
    """Aviso de estilo por muletilla repetida en el mismo párrafo o al inicio de dos párrafos seguidos."""
    if not ctx.spanish or not text or b.align.startswith(("frame", "table")):
        ctx.prev_crutch = None
        return []
    repeated, leading = _crutch_scan(text)
    found = []
    emitted = set()
    for crutch, start, end in repeated:
        emitted.add(crutch)
        found.append(Issue(
            "crutch", k, b.page, "Menor", "Muletilla repetida",
            f"La muletilla «{crutch}» se repite dentro del mismo párrafo.",
            "Sustituye o suprime una de las apariciones con «Editar texto…» (tecla E).",
            _around(text, start, end), text=crutch, confidence="medium",
        ))
    if leading and leading[0] == ctx.prev_crutch and leading[0] not in emitted:
        crutch, start, end = leading
        found.append(Issue(
            "crutch", k, b.page, "Menor", "Muletilla repetida",
            f"Dos párrafos seguidos empiezan con la muletilla «{crutch}».",
            "Varía el inicio de este párrafo o suprime la muletilla con «Editar texto…» (tecla E).",
            _around(text, start, end), text=crutch, confidence="medium",
        ))
    ctx.prev_crutch = leading[0] if leading else None
    return found


@_memo
def _mente_scan(text):
    """Detecta abuso de adverbios en -mente (≥3 en la misma oración o ≥4 en el párrafo), memoizado por texto."""
    if not text or "mente" not in text.lower():
        return None
    held = TITLE_DOT.sub(r"\1" + HELD_DOT, text)
    all_hits = []
    sent_hit = None
    pos = 0
    for cut in list(_SENTENCE_SPLIT.finditer(held)) + [None]:
        end = cut.start() if cut else len(held)
        seg = held[pos:end]
        in_sent = []
        for m in _MENTE_RE.finditer(seg):
            raw = m[1]
            low = raw.lower()
            if len(low) < 8 or low in _NON_ADVERB_MENTE:
                continue
            hit = (raw, pos + m.start(1), pos + m.end(1))
            in_sent.append(hit)
            all_hits.append(hit)
        if sent_hit is None and len(in_sent) >= 3:
            sent_hit = (in_sent[2][0], in_sent[2][1], in_sent[2][2], tuple(w for w, _, _ in in_sent), "sentence")
        if cut:
            pos = cut.end()
    if sent_hit is not None:
        return sent_hit
    if len(all_hits) >= 4:
        raw, start, end = all_hits[3]
        return raw, start, end, tuple(w for w, _, _ in all_hits), "paragraph"
    return None


def check_mente(ctx, k, b, text):
    """Aviso de estilo por abuso de adverbios acabados en «-mente»."""
    if not ctx.spanish or not text or b.align.startswith(("frame", "table")):
        return []
    hit = _mente_scan(text)
    if not hit:
        return []
    raw, start, end, words, reason = hit
    listed = ", ".join(f"«{w}»" for w in words[:4])
    why = (f"Hay {len(words)} adverbios en «-mente» en la misma oración ({listed}): recarga el ritmo."
           if reason == "sentence"
           else f"Hay {len(words)} adverbios en «-mente» en el mismo párrafo ({listed}): recarga el ritmo.")
    return [Issue(
        "mente", k, b.page, "Menor", "Abuso de adverbios en «-mente»",
        why, "Reemplaza alguno por una locución o un verbo más preciso con «Editar texto…» (tecla E).",
        _around(text, start, end), text=raw, confidence="medium",
    )]


@_memo
def _long_sentence_scan(text):
    """Oraciones de más de 60 palabras sin . ! ? … ni punto y coma: ((palabras, primeras, inicio, fin), ...)."""
    if not text or len(text) < 120:
        return ()
    held = TITLE_DOT.sub(r"\1" + HELD_DOT, text)
    found = []
    pos = 0
    for cut in list(_SENTENCE_SPLIT.finditer(held)) + [None]:
        end = cut.start() if cut else len(held)
        seg = held[pos:end]
        words = list(_WORD_RE.finditer(seg))
        if len(words) > 60:
            lead_start = pos + words[0].start()
            lead_end = pos + words[min(5, len(words) - 1)].end()
            found.append((len(words), text[lead_start:lead_end], lead_start, lead_end))
        if cut:
            pos = cut.end()
    return tuple(found)


def check_long_sentence(ctx, k, b, text):
    """Aviso de estilo por oración de más de 60 palabras sin pausas fuertes."""
    if not ctx.spanish or not text or b.align.startswith(("frame", "table")):
        return []
    hits = _long_sentence_scan(text)
    if not hits:
        return []
    return [
        Issue(
            "long-sentence", k, b.page, "Menor", f"Oración muy larga ({count} palabras)",
            f"Esta oración tiene {count} palabras sin punto, cierre de pregunta/exclamación ni punto y coma.",
            "Divídela en frases más cortas para facilitar la lectura con «Editar texto…» (tecla E).",
            _around(text, start, end), text=preview, confidence="medium",
        )
        for count, preview, start, end in hits
    ]


def _replace_level_in_line(line, majority):
    """Sustituye las abreviaturas de nivel distintas a majority en _line(b, k) sin tocar etiquetas ni iconos."""
    first = []

    def swap(chunk):
        def repl(m):
            if _in_mark(chunk, m.start()):
                return m[0]
            if m[1] == majority:
                return m[0]
            new = f"{majority} {m[2]}"
            if not first:
                first.append((m[0], new))
            return new

        return _LEVEL_RE.sub(repl, chunk)

    fixed = _beside_icons(swap, line)
    return fixed, (first[0] if first else None)


def _replace_variant_in_line(line, family, minority_side):
    """Sustituye las palabras minoritarias de family en _line(b, k) por su variante mayoritaria."""
    first = []

    def swap(chunk):
        def repl(m):
            if _in_mark(chunk, m.start()):
                return m[0]
            info = _VARIANT_INFO.get(m[1].lower())
            if not info or info[0] != family or info[1] != minority_side:
                return m[0]
            new = match_case(m[1], info[2])
            if not first:
                first.append((m[1], new))
            return new

        return _VARIANT_RE.sub(repl, chunk)

    fixed = _beside_icons(swap, line)
    return fixed, (first[0] if first else None)


def check_style_book(ctx):
    """Detectores de estilo a nivel de libro en una sola pasada por bloques: same-start, address, units y variant."""
    if not ctx.spanish:
        return []
    blocks = ctx.blocks
    found = []

    # Acumuladores de una sola pasada
    run_low = None
    run = []
    prev_p_text = None
    same_start_runs = []

    voseo_hits = []
    tuteo_hits = []

    unit_counts = collections.Counter()
    unit_blocks = []  # [(k, b, text, {keys})]

    var_counts = {fam: [0, 0] for fam, _ in VARIANT_FAMILIES}
    var_blocks = {fam: ([], []) for fam, _ in VARIANT_FAMILIES}

    def flush_run():
        nonlocal run_low, run
        if len(run) >= 3:
            same_start_runs.append(run)
        run_low, run = None, []

    for k, b in enumerate(blocks):
        if b.kind != "p" or not b.keep:
            flush_run()
            prev_p_text = None
            continue
        text = _plain(b).strip()
        if not text:
            flush_run()
            prev_p_text = None
            continue

        # 6. Abreviaturas de nivel (incluye recuadros y tablas de estado; excluye «nivel N» / «Nivel N»)
        if _LEVEL_RE.search(text):
            keys_here = set()
            for m in _LEVEL_RE.finditer(text):
                unit_counts[m[1]] += 1
                keys_here.add(m[1])
            unit_blocks.append((k, b, text, keys_here))

        # 7. Variantes léxicas cerradas (incluye recuadros)
        if _VARIANT_RE.search(text):
            seen_here = set()
            for m in _VARIANT_RE.finditer(text):
                fam, side, _ = _VARIANT_INFO[m[1].lower()]
                var_counts[fam][side] += 1
                if (fam, side) not in seen_here:
                    seen_here.add((fam, side))
                    var_blocks[fam][side].append((k, b, text))

        is_frame_or_table = b.align.startswith(("frame", "table"))
        is_sep = len(text) <= 40 and bool(SCENE_BREAK.fullmatch(text))
        if is_frame_or_table or is_sep:
            flush_run()
            prev_p_text = None
            continue

        # 3. Párrafos seguidos con el mismo inicio (sin diálogos, enumeraciones ni palabras funcionales/cortas)
        m_start = None if _DIALOG_OPEN_RE.match(text) else _START_WORD_RE.match(text)
        if not m_start:
            flush_run()
            prev_p_text = None
        else:
            raw, low = m_start[1], m_start[1].lower()
            tail = text[m_start.end(1):m_start.end(1) + 25]
            if len(low) < 3 or low in _SAME_START_SKIP or _ENUM_HINT_RE.search(tail):
                flush_run()
            elif low == run_low:
                # Un párrafo duplicado idéntico al anterior pertenece a la capa core («duplicate»), no a estilo
                if text != prev_p_text:
                    run.append((k, b, text, raw, m_start.start(1), m_start.end(1)))
            else:
                flush_run()
                run_low = low
                run = [(k, b, text, raw, m_start.start(1), m_start.end(1))]
            prev_p_text = text

        # 5. Voseo y tuteo
        for m in _VOSEO_RE.finditer(text):
            if m[1]:  # vos + verbo
                verb = m[2].lower()
                if (verb == "sois" or verb.endswith(("áis", "éis"))
                        or verb in _NOT_VERB_AFTER_PRON or _prev_word(text, m.start()) in _PREPOSITIONS):
                    continue
            voseo_hits.append((k, b, text, m[0], m.start(), m.end()))
        for m in _TUTEO_RE.finditer(text):
            if m[1]:  # tú + verbo
                verb = m[2].lower()
                if verb == "sois" or verb.endswith(("áis", "éis")) or verb in _NOT_VERB_AFTER_PRON:
                    continue
            tuteo_hits.append((k, b, text, m[0], m.start(), m.end()))

    flush_run()

    # Emitir same-start (descartando párrafos en inglés/extranjeros solo en las rachas candidatas)
    for items in same_start_runs:
        sub = []
        for item in items:
            if _englishy(item[2]) or _foreign(item[2]):
                if len(sub) >= 3:
                    k3, b3, text3, raw3, s3, e3 = sub[2]
                    found.append(Issue(
                        "same-start", k3, b3.page, "Menor", "Párrafos seguidos con el mismo inicio",
                        f"{len(sub)} párrafos seguidos empiezan por «{raw3}»: puede resultar repetitivo.",
                        "Varía el comienzo de alguno de los párrafos con «Editar texto…» (tecla E).",
                        _around(text3, s3, e3), text=raw3, confidence="medium",
                    ))
                sub = []
            else:
                sub.append(item)
        if len(sub) >= 3:
            k3, b3, text3, raw3, s3, e3 = sub[2]
            found.append(Issue(
                "same-start", k3, b3.page, "Menor", "Párrafos seguidos con el mismo inicio",
                f"{len(sub)} párrafos seguidos empiezan por «{raw3}»: puede resultar repetitivo.",
                "Varía el comienzo de alguno de los párrafos con «Editar texto…» (tecla E).",
                _around(text3, s3, e3), text=raw3, confidence="medium",
            ))

    # Emitir address (solo si ambos >= 3)
    if len(voseo_hits) >= 3 and len(tuteo_hits) >= 3:
        if len(voseo_hits) <= len(tuteo_hits):
            minority, min_label, maj_label = voseo_hits, "voseo", "tuteo"
            min_n, maj_n = len(voseo_hits), len(tuteo_hits)
        else:
            minority, min_label, maj_label = tuteo_hits, "tuteo", "voseo"
            min_n, maj_n = len(tuteo_hits), len(voseo_hits)
        for k, b, text, raw, start, end in minority:
            found.append(Issue(
                "address", k, b.page, "Menor", "Mezcla de voseo y tuteo",
                f"El libro mezcla voseo y tuteo: «{raw}» usa {min_label} mientras predomina el "
                f"{maj_label} ({maj_n} frente a {min_n}).",
                f"Revisa si conviene unificar al {maj_label} con «Editar texto…» (tecla E).",
                _around(text, start, end), text=raw, confidence="medium",
            ))

    # Emitir units (solo si hay >= 2 abreviaturas distintas)
    if len(unit_counts) >= 2:
        majority = max(unit_counts, key=lambda form: (unit_counts[form], -_UNIT_PREF.get(form, 99)))
        for k, b, text, keys_here in unit_blocks:
            if not any(key != majority for key in keys_here):
                continue
            line = _line(b, k)
            fixed, sample = _replace_level_in_line(line, majority)
            if fixed != line and sample:
                old, new = sample
                before, after = _preview_pair(line, fixed, len(old), len(new))
                found.append(Issue(
                    "units", k, b.page, "Menor", "Abreviatura de nivel inconsistente",
                    f"En el libro predomina «{majority} N» ({unit_counts[majority]} veces), pero aquí "
                    f"aparece «{old}».",
                    f"Cambiarlo a «{new}».",
                    before, after, (k, k + 1, fixed), text, confidence="medium",
                ))

    # Emitir variant para los 6 pares léxicos (text = palabra variante para subrayarla en el editor)
    for fam, _ in VARIANT_FAMILIES:
        c0, c1 = var_counts[fam]
        if not (c0 and c1):
            continue
        min_side = 1 if c0 >= c1 else 0
        maj_side = 1 - min_side
        fam_a, fam_b = fam.split("/")
        maj_name, min_name = (fam_a, fam_b) if maj_side == 0 else (fam_b, fam_a)
        for k, b, text in var_blocks[fam][min_side]:
            line = _line(b, k)
            fixed, sample = _replace_variant_in_line(line, fam, min_side)
            if fixed != line and sample:
                old, new = sample
                before, after = _preview_pair(line, fixed, len(old), len(new))
                found.append(Issue(
                    "variant", k, b.page, "Menor", "Variante léxica inconsistente",
                    f"El libro mezcla «{maj_name}» ({var_counts[fam][maj_side]}) y «{min_name}» "
                    f"({var_counts[fam][min_side]}): aquí aparece «{old}».",
                    f"Cambiarlo a «{new}».",
                    before, after, (k, k + 1, fixed), old, confidence="medium",
                ))

    return found
