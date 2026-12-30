"""Reglas tipográficas y correcciones de texto compartidas por la edición y la exportación."""

import functools
import html
import re

from .language import LABEL_FIX, SOFT_HYPHEN
from .markup import _line


QUOTE_OPENERS = set(" \xa0([¿¡—–«“‘")  # tras estos caracteres, una comilla abre
QUOTE_CLOSE_NEXT = set(" ,.;:!?)»”")      # antes de estos, una comilla cierra aunque siga a un espacio
DASH_CLOSE_NEXT = set(",.;:!?)»”…")       # tras una raya de cierre puede venir puntuación


def _dashes(chunks):
    """Guiones que hacen de raya, al estilo RAE: el que abre el párrafo es la raya de diálogo
    ("- Hola" -> "—Hola") y los demás abren o cierran un inciso ("-dijo-." -> "—dijo—."): la raya de
    apertura va pegada a lo que sigue y la de cierre a lo que precede. Un guion entre letras o cifras
    (Greg-sama, 1-2) no se toca. Las letras quitadas quedan como "" en chunks."""
    chars = [(c, j, i) for j, chunk in enumerate(chunks) for i, c in enumerate(chunk)]
    first = next((n for n, (c, _, _) in enumerate(chars) if not c.isspace()), None)
    opened = False

    def put(n, s):
        if n < len(chars):  # tras un guion al final del párrafo, el espacio siguiente es imaginario
            chunks[chars[n][1]][chars[n][2]] = s

    for n, (c, _, _) in enumerate(chars):
        if c not in "-–—":
            continue
        prev = chars[n - 1][0] if n else " "
        nxt = chars[n + 1][0] if n + 1 < len(chars) else " "
        if n == first:
            put(n, "—")
            if nxt == " ":
                put(n + 1, "")
            continue
        before, after = prev.isspace(), nxt.isspace() or nxt in DASH_CLOSE_NEXT
        if before == after:  # entre espacios decide el inciso abierto; entre letras, palabra compuesta
            if not before:
                continue
            opening = not opened
        elif before:
            if nxt.isdigit():  # número negativo
                continue
            opening = True
        else:
            opening = False
        put(n, "—")
        if opening and nxt == " ":
            put(n + 1, "")
        elif not opening and prev == " ":
            put(n - 1, "")
        opened = opening


DOUBLE_DASH = re.compile(r"[—―─]{2,}")
SPLIT_WORD = re.compile(r"([^\W\d_]+)[—―─]{2,}(?=([^\W\d_]+)(\W?))")


def _split_word(m):
    """Una raya doble que alarga, corta o tartamudea una palabra («Gya——h!», «For——mación», «P——Prefiero») la deja unida;
    la que separa dos palabras se queda como está, para el inciso."""
    from lnc.motor.quality.lexicon import known  # quality importa este módulo

    before, after = m[1].lower(), m[2].lower()
    stutter = after == before or len(before) == 1 and after.startswith(before)
    stretched = not re.search("[aeiouyáéíóúü]", after) or (
        not after.strip(before[-1]) and (len(after) > 1 or m[3] in "!?…»”\""))  # «¡No——o!», pero no «loco——o qué»
    if not (stutter or stretched):
        halves = known(before), known(after)
        cut = known(before + after) and not all(halves) or m[2].islower() and not any(halves)
    return m[1] + "—" if stutter or stretched or cut else m[0]


@functools.lru_cache(maxsize=50000)  # la vista previa reescribe el capítulo en cada cambio: casi todo igual
def _typography(html_text, dashes=True):
    """Tipografía de un párrafo al estilo RAE: «…» (y “…” dentro), ‘…’, puntos suspensivos, raya
    de diálogo e incisos (_dashes) y espacios. No toca las etiquetas <i>/<b>: la posición de cada
    comilla se mira a través de ellas. La cuenta de comillas abiertas empieza en cada párrafo, para
    no arrastrar errores del PDF. dashes=False en los títulos: en "Serie - Volumen 1" el guion separa."""
    parts = re.split(r"(<[^>]+>)", html_text)  # el texto queda en las posiciones pares
    for k in range(0, len(parts), 2):
        text = parts[k]
        if DOUBLE_DASH.search(text):
            if dashes:  # raya doble japonesa entre palabras («familia——su madre»): inciso, con sus espacios
                text = SPLIT_WORD.sub(_split_word, text)
                text = re.sub(r"(?<=[^\W\d_])\s*[—―─]{2,}\s*(?=[^\W\d_]|[¿¡«“\"])", " — ", text)
            text = DOUBLE_DASH.sub("—", text)
        text = re.sub(r"…\.+", "…", re.sub(r"\.{3,}", "…", text)).replace("─", "—")  # «….»: sobra el punto
        text = re.sub(r"(?<=[^\W\d_]{2})…(?=[A-ZÁÉÍÓÚÑ])", "… ", text)  # «Uhm…Esta» (Strange Grief 2: 76 veces)
        text = re.sub(r" {2,}", " ", text)
        parts[k] = re.sub(r" +([,.;:!?])", r"\1", text)
    chunks = [list(parts[k]) for k in range(0, len(parts), 2)]
    if dashes:
        _dashes(chunks)  # antes que las comillas: tras una raya, la comilla abre
    # Letra a letra, solo si hay comillas: en 2 de cada 3 párrafos no las hay, y era la mitad de lo que tardaba
    chars = [(c, j, i) for j, chunk in enumerate(chunks) for i, c in enumerate(chunk) if c
             ] if re.search("[\"“”']", html_text) else []
    depth = 0
    for n, (c, j, i) in enumerate(chars):
        prev = chunks[chars[n - 1][1]][chars[n - 1][2]] if n else " "  # ya convertido
        nxt = chars[n + 1][0] if n + 1 < len(chars) else " "
        # Abre tras espacio o signo de apertura, o justo tras un cierre (“Hola.”“Adiós.”)
        opening = (prev in QUOTE_OPENERS or prev in "»”") and nxt not in QUOTE_CLOSE_NEXT
        if c in '"“”':
            if opening:
                chunks[j][i] = "“" if depth else "«"
                depth += 1
            else:
                chunks[j][i] = "”" if depth > 1 else "»"
                depth = max(0, depth - 1)
        elif c == "«":
            depth += 1
        elif c == "»":
            depth = max(0, depth - 1)
        elif c == "'":
            chunks[j][i] = "‘" if opening else "’"  # entre letras es apóstrofo: ’
    for j, chunk in enumerate(chunks):
        parts[2 * j] = "".join(chunk)
    # «—Hola, —dijo» -> «—Hola —dijo»: el mismo arreglo que el aviso «Puntuación del inciso del narrador»
    if dashes:
        return DIALOG_FIX("".join(parts))
    return LABEL_START.sub(_label_accent, "".join(parts))  # títulos: «Prologo:» -> «Prólogo:»


LABEL_START = re.compile(r"^((?:<[^>]+>|[^\w<])*)(capitulo|prologo|epilogo)\b", re.I)


def _label_accent(m):
    """La tilde que le falta a Capítulo, Prólogo o Epílogo al empezar un título, con sus mayúsculas."""
    word, fixed = m[2], LABEL_FIX[m[2].lower()]
    return m[1] + (fixed.upper() if word.isupper() else fixed if word[0].isupper() else fixed.lower())


LONG_WORD = re.compile(r"(?<![\w&-])[^\W\d_]{7,}(?![\w-])")  # «&»: no partir entidades como &hellip;


@functools.lru_cache(maxsize=1)
def _hyphenator():
    import pyphen  # patrones españoles de hyph-utf8, los mismos de LibreOffice
    return pyphen.Pyphen(lang="es", left=2, right=2)


def _hyphenate(html_text):
    """Guiones blandos en las palabras largas, fuera de etiquetas y enlaces: Kindle apenas parte en español
    y el texto justificado queda con huecos. Una palabra con guion propio («Subaru-kun») no se toca."""
    parts, link = re.split(r"(<[^>]+>)", html_text), False
    for i, part in enumerate(parts):
        if part.startswith("<"):
            link = part.startswith("<a ") or (link and part != "</a>")
        elif not link:
            parts[i] = LONG_WORD.sub(lambda m: _hyphenator().inserted(m[0], hyphen=SOFT_HYPHEN), part)
    return "".join(parts)


LINE_TAG = re.compile(r"</?(?:\w+:)?(?:br|hr|p|div|li|t[dhr]|table|h[1-6]|blockquote)\b", re.I)


def _regex_hits(pattern, parts):
    """[(línea, inicio, fin, coincidencias)] de una regex en cada trozo de texto de parts (textos y etiquetas
    alternados). «^», «$» y lo que mira alrededor son los de la línea: trozo a trozo, «re:^\\s+» pegaba la palabra que
    sigue a una cursiva. Ve el texto sin entidades: «;» no rompe «&amp;»."""
    lines, hits = [[]], []
    for k in range(0, len(parts), 2):
        if k and LINE_TAG.match(parts[k - 1]):
            lines.append([])
        lines[-1].append(html.unescape(parts[k]))
    for line in lines:
        text, start, last = "".join(line), 0, -1
        for piece in line:
            end, found = start + len(piece), []
            for m in pattern.finditer(text, start, end) if piece or len(parts) == 1 else ():
                # Lo que solo vale porque el trozo acaba ahí, o ya se puso al final del trozo anterior, no cuenta
                whole = m if end == len(text) else pattern.match(text, m.start())
                if whole and whole.end() >= m.end() > last:
                    found.append(whole if whole.end() == m.end() else m)  # sus grupos son los de la línea
            if piece:  # entre dos etiquetas seguidas no hay nada que olvide lo ya puesto
                last = end if found and found[-1].end() == found[-1].start() == end else -1
            hits.append((text, start, end, found))
            start = end
    return hits


def _replace(html_text, rules):
    """Aplica los reemplazos del usuario (_rules) solo al texto, sin tocar las etiquetas <i>/<b>."""
    parts = re.split(r"(<[^>]+>)", html_text)
    for pattern, new, regex in rules:
        if not regex:
            parts[::2] = [pattern.sub(lambda _, repl=new: repl, part) for part in parts[::2]]
            continue
        for k, (text, at, end, found) in enumerate(_regex_hits(pattern, parts)):
            if found:
                out = ""
                for m in found:
                    out += text[at:m.start()] + m.expand(new)
                    at = m.end()
                # Escapado: una plantilla «\074script\076» no mete etiquetas en el EPUB
                parts[2 * k] = html.escape(out + text[at:end], quote=False)
    return "".join(parts)


def rule_pattern(find):
    """Expresión de una regla: "re:…" es una expresión regular tal cual; si no, la palabra o frase
    completa ("Ana" no cambia "Anabel"), escapada como el texto del EPUB ("Tom & Jerry" está como
    "Tom &amp; Jerry"). Lanza re.error si la expresión regular no es válida."""
    if find.startswith("re:"):
        return re.compile(find[3:])
    # tampoco dentro de una entidad: «amp» por «voltio» dejaba «A &voltio; B», que no abre ningún lector
    return re.compile(rf"(?<!\w)(?<!&)(?<!&#){re.escape(html.escape(find, quote=False))}(?!\w)")


def _rules(replacements):
    """[(buscar, reemplazo)] a [(expresión, reemplazo, es_regex)]. Una expresión regular o una plantilla
    no válida («\\2» con un solo grupo) se salta: la ventana ya avisa al escribirla, y así una conversión
    por lotes no se para."""
    rules = []
    for find, new in replacements:
        if not find:
            continue
        try:
            rules.append(_rule(find, new))
        except (re.error, IndexError):
            continue
    return rules


def _rule(find, new):
    """Una regla de _rules. La plantilla de una regex va sin escapar: «\\g<1>» escapado ya no sería un
    grupo. Lanza re.error o IndexError si la expresión o su plantilla no valen."""
    pattern, regex = rule_pattern(find), find.startswith("re:")
    if regex:
        pattern.sub(new, "")  # compila la plantilla aunque no haya coincidencias: avisa de grupos que no hay
    return pattern, new if regex else html.escape(new, quote=False), regex


def count_matches(book, replacements):
    """Cuántas veces aplica cada regla en los párrafos y títulos del libro: [(buscar, veces o error)]."""
    texts = [b.html for b in book.blocks if b.kind in ("p", "heading")]
    counts = []
    for find, new in replacements:
        try:
            pattern, _, regex = _rule(find, new)
        except (re.error, IndexError) as e:
            counts.append((find, f"expresión no válida: {e}"))
            continue
        split = (re.split(r"(<[^>]+>)", t) for t in texts)
        counts.append((find, sum(len(found) for parts in split for *_, found in _regex_hits(pattern, parts)) if regex
                       else sum(len(pattern.findall(part)) for parts in split for part in parts[::2])))
    return counts


SAFE = re.compile(r"(</?(?:i|b|sup|sc)>|\[Nota: |<img [^>]*>)")  # marcas del editor que un reemplazo no debe romper


def replace_text(book, find, new, word=False, blocks=None):
    """Arreglos para edit_section que cambian find por new en los párrafos (todos o los índices blocks).
    Sin distinguir mayúsculas, pero si lo encontrado empieza en mayúscula el reemplazo también ("Dijó" ->
    "Dijo"). word: solo palabras completas. Los títulos no: su texto es el de la lista."""
    body = re.escape(find)
    pattern = re.compile(rf"(?<!\w){body}(?!\w)" if word else body, re.I)
    swap = (lambda m: new[:1].upper() + new[1:] if m[0][:1].isupper() else new)
    edits = []
    for k in range(len(book.blocks)) if blocks is None else blocks:
        if book.blocks[k].kind != "p":
            continue
        line = _line(book.blocks[k], k)
        fixed = "".join(p if n % 2 else pattern.sub(swap, p) for n, p in enumerate(SAFE.split(line)))
        if fixed != line:
            edits.append((k, k + 1, fixed))
    return edits


def _subs(*rules):
    """Arreglo de una línea que aplica varias sustituciones seguidas: una función o (patrón, cambio[, pistas]).
    Con pistas (textos), el patrón solo se prueba si la línea tiene alguna: mucho más rápido que el patrón."""
    rules = [r if callable(r) else (functools.partial(re.compile(r[0]).sub, r[1]), r[2] if len(r) > 2 else ())
             for r in rules]

    def fix(s):
        for rule in rules:
            if callable(rule):
                s = rule(s)
            elif not rule[1] or any(h in s for h in rule[1]):
                s = rule[0](s)
        return s
    return fix


DASHES = ("—", "―", "─", "–")  # rayas del PDF: «—», «―» (Re Zero), «─» (Kage), «–»


def _inciso(m):
    """«—Hola, — dijo» -> «—Hola —dijo». No si la raya, pegada al signo, cierra un inciso («pieles, etc.— que»,
    Maryoku), ni si es la primera y única de la línea: abre el diálogo tras la narración, «El guardia contestó,
    ―tengo entendido…» (Re Zero)."""
    s = m.string
    if re.match(r"[^\W\d_][.,][—―─–]\s", m[0]) or (
            not any(d in s[:m.start()] or d in s[m.end():] for d in DASHES)):
        return m[0]
    return m[1] + " —"


# Regla compartida entre _typography (salida del EPUB) y TYPOS (aviso «dialog» del informe de calidad)
DIALOG_FIX = _subs(
    # Mitsuha: «—Sí, — respondió el soldado, —un buque…» -> «—Sí —respondió el soldado—, un buque…»
    (r",\s*[—―─–]\s*([a-záéíóúñ][^—―─–.!?]*?),\s*[—―─–]\s*", r" —\1—, ", DASHES),
    (r"([^\W\d_])[.,]\s*[—―─–]\s*(?=[a-záéíóúñ])", _inciso, DASHES),
    # Making Magic (DeepSeek): «Creación!— Y aquello» -> «Creación! —Y aquello»: la narración abre con su raya
    (r"([!?…])[—―─–]\s*(?=[A-ZÁÉÍÓÚÑ¿¡])", r"\1 —", DASHES),
)
_dialog_fix = DIALOG_FIX


# Verbos de habla frecuentes, en pretérito, presente e imperfecto: solo estos se ponen en minúscula tras la raya
SPEECH_VERBS = set(
    "dijo dice decía preguntó pregunta preguntaba respondió responde respondía contestó contesta contestaba "
    "gritó grita gritaba murmuró murmura murmuraba susurró susurra susurraba exclamó exclama exclamaba replicó "
    "replica replicaba añadió añade añadía continuó continúa continuaba explicó explica explicaba pensó piensa "
    "pensaba insistió insiste insistía comentó comenta comentaba masculló masculla mascullaba suspiró suspira "
    "suspiraba rio rió ríe reía rieron reían".split())


def _first_dash(line):
    """La posición de la primera raya de la línea fuera de las etiquetas, o None."""
    for m in re.finditer(r"<[^>]+>|[—―─–]", line):
        if not m[0].startswith("<"):
            return m.start()
    return None


def _dialog_case(line):
    """Mayúscula o minúscula tras el inciso: «—Vamos —Dijo Ana.» -> «—Vamos —dijo Ana.» (solo con verbos de
    habla y sin tocar nombres) y, tras el cierre «—. », la narración sigue en mayúscula. La primera raya
    abre el diálogo, no un inciso; un punto antes del inciso tampoco se toca."""
    first = _first_dash(line)

    def in_tag(i):  # dentro de una etiqueta (un href con «—. ana») cambiarlo rompería el enlace
        return line.rfind("<", 0, i) > line.rfind(">", 0, i)

    def lower(m):
        before = re.sub(r"<[^>]+>", "", m.string[:m.start()]).rstrip()  # «<span>—Ven.</span> —Dijo»: acabó en punto
        word = m[1]
        # La primera raya abre el diálogo; si el diálogo acabó en punto, el inciso del narrador no se toca
        if m.start() == first or in_tag(m.start()) or before.endswith(".") and not before.endswith("..."):
            return m[0]
        return m[0][:-len(word)] + word.lower() if word.lower() in SPEECH_VERBS else m[0]

    def upper(m):
        return m[0] if m.start() == first or in_tag(m.start()) else m[0][:-1] + m[1].upper()

    fixed = re.sub(r"(?<!\S)[—―─–]\s*([A-ZÁÉÍÓÚÑ][a-záéíóúñü]+)\b", lower, line)
    return re.sub(r"[—―─–]\.\s+([a-záéíóúñü])", upper, fixed)  # «—. vámonos»: empieza otra frase
