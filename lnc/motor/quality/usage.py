"""Detectores de lengua española y restos de traducción automática (capa «language») del informe de calidad."""

import os
import re
import unicodedata

from lnc.motor.convert.language import CJK, proper_names
from lnc.motor.convert.markup import TAGS, _line, line_text
from lnc.motor.convert.memo import _memo

from .lexicon import LOANWORDS, known as _known_word, words as _lexicon_words
from .model import Issue, _around
from .ocr import SPANISH_HINTS, _foreign
from .typos import (
    DIALOG_LEAD,
    NOT_INFINITIVE,
    PREPOSITIONS,
    _after,
    _beside_icons,
    _case,
    _englishy,
    _facts,
    _subs,
    _words,
)


# Preposiciones españolas que convierten el pronombre siguiente en complemento y no en sujeto
_PREPOSITIONS_SET = frozenset(PREPOSITIONS.split("|")) | frozenset(
    "en desde bajo mediante durante".split()
)
_AGREEMENT_VERB_SKIP = _PREPOSITIONS_SET | frozenset(("como",))

# Palabras con forma en -o y en -ó en el léxico que suelen actuar como adverbios, preposiciones o adjetivos tras sujeto
_VERB_ACCENT_SKIP = frozenset(
    "solo justo junto medio salvo bajo abajo adentro entero completo listo quieto atento "
    "contento serio calmo fijo seco duro desnudo extraño contrario preciso falso obvio "
    "previo largo corto lleno ancho tibio primo amigo amo "
    "rio guio crio fio lio pio".split()  # monosílabos: «rio», «guio» van sin tilde (RAE, 2010)
)

# Sustantivos en -ado/-ido que nunca son participios verbales (evita falsos positivos tras «a ver» / «abría» / «halla»)
_NON_PARTICIPLE_NOUNS = frozenset(
    "lado grado ruido sonido marido mercado estadio prado vado nido ejido apodo codo".split()
)
_FIXED_PARTICIPLES = frozenset("sido estado tenido hecho habido podido".split())
_ENTORNO_SKIP = frozenset("el su un del al este ese nuestro vuestro mi tu".split())
_HALLA_REFLEXIVE = frozenset("se me te nos os".split())
_HALLA_ALWAYS_AUX = frozenset("sido estado tenido habido podido".split())
_HALLA_SUBJUNCTIVE_LEAD = frozenset("que aunque quien quienes cuando ojalá donde".split())

# Listas cerradas de concordancia de género (alta precisión sobre novelas ligeras)
FEMININE_NOUNS = (
    "espada", "mano", "casa", "puerta", "noche", "gente", "chica", "voz", "sangre",
    "ciudad", "mujer", "madre", "hermana", "princesa", "reina", "vida", "muerte", "guerra",
    "batalla", "magia", "habilidad", "fuerza", "luz", "mesa", "cama", "calle", "torre", "carta",
    "espalda", "cara", "sonrisa", "mirada", "historia", "idea", "armadura", "flecha", "daga",
)
_FEMININE_NOUNS_SET = frozenset(FEMININE_NOUNS)
_MASC_TO_FEM = {
    "el": "la", "un": "una", "este": "esta", "ese": "esa", "aquel": "aquella",
    "del": "de la", "al": "a la",
}

MASCULINE_A_NOUNS = (
    "día", "mapa", "problema", "sistema", "tema", "idioma", "planeta", "poema", "programa",
    "clima", "drama", "dilema", "sofá", "tranvía",
)
_MASCULINE_A_NOUNS_SET = frozenset(MASCULINE_A_NOUNS)
_FEM_TO_MASC = {
    "la": "el", "una": "un", "esta": "este", "esa": "ese", "aquella": "aquel",
}
# Femeninos con a tónica inicial: llevan artículo masculino («el agua»), pero adjetivo femenino («el agua fría»)
TONIC_A_NOUNS = (
    "agua", "arma", "alma", "águila", "hambre", "hacha", "área", "aula", "ala", "ancla", "hada",
)
_TONIC_A_NOUNS_SET = frozenset(TONIC_A_NOUNS)
# Adjetivos que en las novelas acompañan a «agua», «arma», «alma»…: lista cerrada, porque tras el sustantivo
# también van nombres en aposición («el área objetivo») o complementos («el agua cubo por cubo»)
TONIC_A_ADJECTIVES = frozenset(
    "poderoso frío oscuro nuevo viejo blanco negro mágico puro limpio helado sagrado maldito pesado largo rojo "
    "claro cálido profundo extraño hermoso perfecto roto afilado legendario antiguo pequeño sucio tranquilo "
    "vacío lleno oculto malvado bendito divino corrupto perdido gigantesco hambriento".split()
)

# Concordancia de sujeto plural y verbo en singular
_PLURAL_VERBS = {
    "fue": "fueron", "era": "eran", "estaba": "estaban", "tenía": "tenían", "había": "habían",
    "dijo": "dijeron", "hizo": "hicieron", "es": "son", "está": "están", "tiene": "tienen",
    "puede": "pueden", "quiere": "quieren", "sabe": "saben",
}
_PLURAL_PRONOUNS = frozenset(("ellos", "ellas", "ustedes"))

# Verbos de acción (no de habla) en incisos de diálogo
ACTION_VERBS = (
    "sonrió", "asintió", "rio", "rió", "se rio", "se rió", "frunció", "negó",
    "bostezó", "parpadeó", "se encogió", "se levantó", "se giró", "se volvió",
    "se acercó", "miró", "sacudió", "ladeó", "alzó", "levantó", "bajó",
    "se cruzó", "hizo una mueca", "se rascó",
)
_ACTION_START_WORDS = frozenset(v.split()[0] for v in ACTION_VERBS)

# Letras CJK propiamente dichas (Han, hiragana y katakana, excluyendo «・» U+30FB y signos de puntuación)
CJK_LETTERS = re.compile(r"[\u3040-\u309f\u30a0-\u30fa\u30fc-\u30ff\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff66-\uff9f]")
CJK_PUNCT_MAP = str.maketrans({
    "「": "«", "」": "»",
    "『": "“", "』": "”",
    "。": ".", "、": ",",
    "！": "!", "？": "?",
    "：": ":",
    "（": "(", "）": ")",
    "\u3000": " ",
})
_CJK_PUNCT_RE = re.compile(r"[「」『』。、！？：（）\u3000]")
_CJK_MARK_RE = re.compile(r"[〜～・]")

# Marcas de _line(b, k) que nunca deben alterarse al aplicar arreglos automáticos
_SKIP_MARK = re.compile(r"(<[^>]+>|\[Nota:[^\]]*\]|&(?:#\d+|#[xX][0-9a-fA-F]+|[A-Za-z]+);)")
_ITALIC_SPAN = re.compile(r"<i\b[^>]*>.*?</i>", re.I | re.S)
_PREV_WORD_RE = re.compile(r"([^\W\d_]+)(?:</?(?:i|b)>)*\s+$")
_NOT_INF_SET = frozenset(NOT_INFINITIVE.split("|")) | frozenset(("pilar",))

# Patrones compilados de las reglas de línea
_CACOPHONY_RE = re.compile(
    r"(?<![\w'-])([Yy]|[Oo])( (?:</?(?:i|b)>)*)([^\W\d_]{2,})(?![\w'-])"
)
_CACOPHONY_FAST = re.compile(
    r"(?<![\w'-])(?:[Yy] (?:</?(?:i|b)>)*[Hh]?[IiÍí]|[Oo] (?:</?(?:i|b)>)*[Hh]?[OoÓó])"
)
_OPEN_EXCL_Q_TAIL = re.compile(r"(?:</?(?:i|b)>|[\s«“\"'(])*$")
_A_VER_PART = re.compile(r"\b([Aa]) ver ([^\W\d_]+)\b")
_ABRIA_PART = re.compile(r"\b([Aa])bría(s|n)? ([^\W\d_]+)\b")
_HALLA_PART = re.compile(r"\b([Hh])alla ([^\W\d_]+)\b")
_ENTORNO_RE = re.compile(r"\b([Ee])ntorno a\b")
_PRON_VERB_O = re.compile(r"\b([Éé]l|[Ee]lla|[Uu]sted) ([a-záéíóúñü]{2,}o)\b")
_FEM_AGREE_RE = re.compile(
    r"\b([Ee]l|[Uu]n|[Ee]ste|[Ee]se|[Aa]quel|[Dd]el|[Aa]l)( (?:</?(?:i|b)>)*)("
    + "|".join(FEMININE_NOUNS) + r")\b(?![\w'-])"
)
_MASC_AGREE_RE = re.compile(
    r"\b([Ll]a|[Uu]na|[Ee]sta|[Ee]sa|[Aa]quella)( (?:</?(?:i|b)>)*)("
    + "|".join(MASCULINE_A_NOUNS) + r")\b(?![\w'-])"
)
_AGREE_VERB_RE = re.compile(
    r"\b([Ee]llos|[Ee]llas|[Uu]stedes) (" + "|".join(_PLURAL_VERBS) + r")\b"
)
_ACTION_ALT = "|".join(sorted(ACTION_VERBS, key=len, reverse=True))
_DIALOG_ACTION_RE = re.compile(
    r"(?P<tail>(?:[^\W\d_]|[?!…»”\"'])(?:</?(?:i|b)>)*)\s+[—―─–]\s*(?P<verb>" + _ACTION_ALT + r")\b"
)
_CLOSING_COMMA_DASH = re.compile(r"^[^.!?…]*[—―─–],")

# Patrones compilados de check_usage (con léxico, nombres propios o avisos medium sin arreglo)
_PROPER_VERB_RE = re.compile(r"\b([A-ZÁÉÍÓÚÑ][a-záéíóúñü]{2,}) ([a-záéíóúñü]{2,}o)\b")
_TONIC_A_RE = re.compile(
    r"\b(?:[Ee]l|[Uu]n|[Aa]lgún|[Nn]ingún|[Ee]ste|[Ee]se|[Aa]quel|[Dd]el|[Aa]l) ("
    + "|".join(TONIC_A_NOUNS) + r") ([a-záéíóúñü]{3,}o)\b"
)
_PARONYM_APARTE_RE = re.compile(r"\ba parte de\b", re.I)
_PARONYM_DEMAS_RE = re.compile(
    r"\b(?:lo|los|las) de más\b(?! (?:allá|arriba|abajo|adelante|atrás|cerca|lejos|tarde|temprano)\b)", re.I
)
_IMPERATIVE_RE = re.compile(
    r"¡\s*([A-Za-zÁÉÍÓÚÑáéíóúñü]{2,}(?:ar|er|ir|ír))\s+"
    r"(aquí|acá|ya|ahora|todos|rápido|de una vez|conmigo)\b", re.I
)
_FALSE_APLICAR_RE = re.compile(
    r"\b(?:aplicar|aplicó|aplicaba|apliqué|aplicaron) para "
    r"(?:un|una|el|la|ese|esa|este|esta|su|mi|tu|puesto|trabajo|beca|empleo|cargo|plaza|academia|gremio|ser|entrar|ingresar)\b",
    re.I,
)
_FALSE_ATENDER_RE = re.compile(
    r"\b(?:atender|atendió|atendía|atendí|atendieron) (?:a la|la|una) "
    r"(?:reunión|clase|escuela|fiesta|boda|ceremonia)\b", re.I
)
_EN_CONTRACT_RE = re.compile(
    r"(?<![\w'-])(?:don['’]t|i['’]m|it['’]s|can['’]t|won['’]t|i['’]ll|you['’]re|that['’]s)(?![\w'-])", re.I
)
_EN_WORD = r"(?:the|and|you|with|that|this|what|your|of|is|are|was|were|will|would|there|their|about|from)"
_EN_WORDS_SET = frozenset(
    "the and you with that this what your of is are was were will would there their about from".split()
)
_EN_SEQ_RE = re.compile(rf"(?<![\w'-])({_EN_WORD}(?:\s+{_EN_WORD})+)(?![\w'-])", re.I)
_MASC_DETS_SET = frozenset(_MASC_TO_FEM)
_FEM_DETS_SET = frozenset(_FEM_TO_MASC)


def _in_mark(line, pos):
    """True si pos cae dentro de una etiqueta HTML (<…>) o de una nota al pie ([Nota: …])."""
    if line.rfind("<", 0, pos) > line.rfind(">", 0, pos):
        return True
    note = line.rfind("[Nota: ", 0, pos)
    return note >= 0 and line.find("]", note, pos) == -1


def _prev_word(text, pos):
    """Palabra en minúscula inmediatamente anterior a pos, o cadena vacía si no hay."""
    m = _PREV_WORD_RE.search(text, max(0, pos - 40), pos)
    return m[1].lower() if m else ""


def _is_participle(word, lex):
    """True si word (en minúscula) es un participio reconocido para «a ver»/«abría»/«halla»."""
    if word in _FIXED_PARTICIPLES:
        return True
    if len(word) >= 3 and word.endswith(("ado", "ido", "ído")) and word not in _NON_PARTICIPLE_NOUNS:
        return word in lex or _known_word(word, lex)
    return False


def _is_infinitive(word, lex):
    """True si word (en minúscula) es un infinitivo verbal conocido del léxico (no un sustantivo en -ar/-er/-ir)."""
    if word in _NOT_INF_SET or not (word in lex or _known_word(word, lex)):
        return False
    if word == "ir":
        return True
    stem = word[:-2]
    if word.endswith("ar"):
        return (stem + "ando") in lex and (stem + "amos") in lex
    if word.endswith("er"):
        return ((stem + "iendo") in lex or (stem + "yendo") in lex) and (stem + "emos") in lex
    if word.endswith(("ir", "ír")):
        return (stem + "imos") in lex or (stem + "ímos") in lex
    return False


def _known_verb_o_pair(word, lex):
    """True si word acabada en «o» y su forma aguda en «ó» son conocidas y no está en la lista de exclusión."""
    if word in _VERB_ACCENT_SKIP:
        return False
    if not (word in lex or _known_word(word, lex)):
        return False
    accented = word[:-1] + "ó"
    return accented in lex or _known_word(accented, lex)


def _fix_cacophony(line):
    """«y»→«e» ante i-/hi- (salvo diptongo hie-/hia-/hio-/hiu-, inicio de ¿/¡, siglas y cifras) y «o»→«u» ante o-/ho-."""
    if not _CACOPHONY_FAST.search(line):
        return line

    def repl(m):
        if _in_mark(line, m.start()) or line[m.end():m.end() + 1] == "-":
            return m[0]
        conj, gap, nxt = m[1], m[2], m[3]
        if nxt.isupper():
            return m[0]
        low = nxt.lower()
        if conj in ("y", "Y"):
            if not low.startswith(("i", "í", "hi", "hí")):
                return m[0]
            # Nombres japoneses en «Hi-» («Hitoribe», «Hiyori»): la h se aspira, va «y»
            if nxt[0].isupper() and low.startswith(("hi", "hí")):
                return m[0]
            if low.startswith(("hie", "hia", "hio", "hiu", "hié", "hiá", "hió", "hiú")):
                return m[0]
            # Al principio de pregunta o exclamación («¿Y Inés?», «¡Y hielo!») la «y» no cambia a «e»
            before = _OPEN_EXCL_Q_TAIL.sub("", line[:m.start()])
            if before.endswith(("¿", "¡")):
                return m[0]
            return _case("e", conj) + gap + nxt
        if not low.startswith(("o", "ó", "ho", "hó")):
            return m[0]
        return _case("u", conj) + gap + nxt

    return _CACOPHONY_RE.sub(repl, line)


def _paronym_aver(s):
    if "a ver " not in s and "A ver " not in s:
        return s
    lex = _lexicon_words()
    if not lex:
        return s

    def repl(m):
        if _in_mark(s, m.start()):
            return m[0]
        nxt = m[2]
        if nxt.islower() and _is_participle(nxt, lex):
            return _case("haber", m[1]) + " " + nxt
        return m[0]

    return _A_VER_PART.sub(repl, s)


def _paronym_abria(s):
    if "abría" not in s and "Abría" not in s:
        return s
    lex = _lexicon_words()
    if not lex:
        return s

    def repl(m):
        if _in_mark(s, m.start()):
            return m[0]
        nxt = m[3]
        if nxt.islower() and _is_participle(nxt, lex):
            return ("H" if m[1] == "A" else "h") + "abría" + (m[2] or "") + " " + nxt
        return m[0]

    return _ABRIA_PART.sub(repl, s)


def _paronym_halla(s):
    if "halla " not in s and "Halla " not in s:
        return s
    lex = _lexicon_words()
    if not lex:
        return s

    def repl(m):
        if _in_mark(s, m.start()):
            return m[0]
        nxt = m[2]
        if not (nxt.islower() and _is_participle(nxt, lex)):
            return m[0]
        # «halla escondido el dinero» y «se halla situado» son «hallar(se)» + participio, correctos: solo tras
        # «que», «aunque»… (subjuntivo) o con un participio que nunca sigue a «hallar» («halla sido»)
        if nxt not in _HALLA_ALWAYS_AUX and (_prev_word(s, m.start()) in _HALLA_REFLEXIVE
                                             or _prev_word(s, m.start()) not in _HALLA_SUBJUNCTIVE_LEAD):
            return m[0]
        return m[1] + "aya " + nxt

    return _HALLA_PART.sub(repl, s)


def _paronym_entorno(s):
    if "ntorno a" not in s:
        return s

    def repl(m):
        if _in_mark(s, m.start()) or _prev_word(s, m.start()) in _ENTORNO_SKIP:
            return m[0]
        return ("En" if m[1] == "E" else "en") + " torno a"

    return _ENTORNO_RE.sub(repl, s)


def _safe_sub(fn):
    """Envuelve un callback de re.sub para ignorar coincidencias dentro de etiquetas HTML o notas al pie."""
    def repl(m):
        return m[0] if _in_mark(m.string, m.start()) else fn(m)
    return repl


def _safe_after(words, new, n=1):
    """Como _after de typos.py, pero ignorando coincidencias dentro de etiquetas HTML o notas al pie."""
    inner = _after(words, new, n)
    return _safe_sub(inner)


_fix_paronym = _subs(
    (r"\b([Hh])echo de menos\b(?! de\b)", _safe_sub(lambda m: ("E" if m[1] == "H" else "e") + "cho de menos"),
     ("hecho de menos", "Hecho de menos")),
    _paronym_aver,
    (r"¡([Hh])ay(?=[!,])", _safe_sub(lambda m: "¡" + ("A" if m[1] == "H" else "a") + "y"), ("¡Hay", "¡hay")),
    (r"\b([Hh])ay está\b", _safe_sub(lambda m: ("Ahí" if m[1] == "H" else "ahí") + " está"), ("hay está", "Hay está")),
    (r"\b([Pp]or|[Dd]e) hay(?=(?:</?(?:i|b)>)*\s*(?:[.,;:!?…»”\"')\]—–]|$))",
     _safe_sub(lambda m: f"{m[1]} ahí"), (" hay",)),
    (rf"\b([Aa])y que (?=(?!(?:{NOT_INFINITIVE})\b)[a-záéíóúñü]+(?:ar|er|ir|ír)(?:me|te|se|lo|la|le|los|las|les|nos)?\b)",
     _safe_sub(lambda m: ("Hay" if m[1] == "A" else "hay") + " que "), ("ay que ", "Ay que ")),
    (r"¡([Vv])alla\b", _safe_sub(lambda m: "¡" + m[1] + "aya"), ("¡Valla", "¡valla")),
    (r"\b([Hh])as (?=(?:lo|la|los|las|eso|esto|caso)\b)", _safe_sub(lambda m: m[1] + "az "), ("has ", "Has ")),
    (r" tubo\b", _safe_after(set("él ella no se le lo la nadie quien que".split()), " tuvo"), (" tubo",)),
    _paronym_abria,
    _paronym_halla,
    (r"\b([Cc])alló (?=(?:al suelo|al piso|al agua|de rodillas)\b)", _safe_sub(lambda m: m[1] + "ayó "), ("alló ",)),
    (r"\b([Ss])i no que\b", _safe_sub(lambda m: m[1] + "ino que"), ("i no que",)),
    (r" por qué\b", _safe_after({"el", "su", "un", "ese", "este"}, " porqué"), (" por qué",)),
    _paronym_entorno,
)


def _fix_pronoun_verb_o(s):
    if not any(h in s for h in ("él ", "Él ", "ella ", "Ella ", "usted ", "Usted ")):
        return s
    if not _PRON_VERB_O.search(s):
        return s
    lex = _lexicon_words()
    if not lex:
        return s

    def repl(m):
        if _in_mark(s, m.start()) or _prev_word(s, m.start()) in _PREPOSITIONS_SET:
            return m[0]
        word = m[2]
        if _known_verb_o_pair(word, lex):
            return f"{m[1]} {word[:-1]}ó"
        return m[0]

    return _PRON_VERB_O.sub(repl, s)


_fix_verb_accent = _subs(
    _fix_pronoun_verb_o,
    (r"\b([Ee])sta (bien|mal)(?=(?:</?(?:i|b)>)*\s*(?:[.,;:!?…»”\"')\]—–]|$))",
     _safe_sub(lambda m: ("Está" if m[1] == "E" else "está") + " " + m[2]),
     ("esta bien", "Esta bien", "esta mal", "Esta mal")),
    (r"\b([Tt])u (?=(?:eres|estás|tienes|sabes|puedes|quieres|vas|has|debes)\b)",
     _safe_sub(lambda m: ("Tú" if m[1] == "T" else "tú") + " "), ("tu ", "Tu ")),
    (r"\b([Nn]o|[Ll]o|[Yy]a lo|[Yy]o) se(?=(?:</?(?:i|b)>)*(?:\s*[.,;:!?…»”\"')\]—–]| (?:si|qué)\b|$))",
     _safe_sub(lambda m: f"{m[1]} sé"), (" se",)),
)


def _fix_agreement(line):
    """Concordancia de artículo/demostrativo con listas cerradas de sustantivos femeninos y masculinos en -a."""
    ws = _words(line)
    has_fem = not _FEMININE_NOUNS_SET.isdisjoint(ws) and not _MASC_DETS_SET.isdisjoint(ws)
    has_masc = not _MASCULINE_A_NOUNS_SET.isdisjoint(ws) and not _FEM_DETS_SET.isdisjoint(ws)
    if not (has_fem or has_masc):
        return line
    out = line
    if has_fem:
        def repl_fem(m):
            if _in_mark(out, m.start()):
                return m[0]
            det, gap, noun = m[1], m[2], m[3]
            rest = out[m.end():]
            # Locuciones fijas masculinas válidas: «un mano a mano», «un cara a cara»
            if noun == "mano" and rest.startswith(" a mano"):
                return m[0]
            if noun == "cara" and rest.startswith(" a cara"):
                return m[0]
            return _case(_MASC_TO_FEM[det.lower()], det) + gap + noun

        out = _FEM_AGREE_RE.sub(repl_fem, out)
    if has_masc:
        def repl_masc(m):
            if _in_mark(out, m.start()):
                return m[0]
            det, gap, noun = m[1], m[2], m[3]
            if det.lower() == "la" and noun in ("tema", "programa"):  # «Marta la programa»: pronombre y verbo
                return m[0]
            return _case(_FEM_TO_MASC[det.lower()], det) + gap + noun

        out = _MASC_AGREE_RE.sub(repl_masc, out)
    return out


def _fix_agreement_verb(line):
    """(ellos|ellas|ustedes) + verbo en singular → plural, saltando tras preposición o «como»."""
    if _PLURAL_PRONOUNS.isdisjoint(_words(line)):
        return line

    def repl(m):
        prev = _prev_word(line, m.start())
        # «Al frente de todos ellos estaba Mitsuha»: el sujeto es otro
        if _in_mark(line, m.start()) or prev in _AGREEMENT_VERB_SKIP or prev in ("todos", "todas", "ambos", "ambas"):
            return m[0]
        return f"{m[1]} {_PLURAL_VERBS[m[2]]}"

    return _AGREE_VERB_RE.sub(repl, line)


def _first_dash_pos(line):
    """Posición de la primera raya fuera de etiquetas, o -1."""
    for m in re.finditer(r"<[^>]+>|[—―─–]", line):
        if not m[0].startswith("<"):
            return m.start()
    return -1


def _fix_dialog_action(line):
    """«—Hola —sonrió ella.» → «—Hola. —Sonrió ella.» y «—¿Sí? —sonrió.» → «—¿Sí? —Sonrió.»."""
    if not DIALOG_LEAD.match(line):
        return line
    if line.count("—") + line.count("―") + line.count("─") + line.count("–") < 2:
        return line
    if _ACTION_START_WORDS.isdisjoint(_words(line)):
        return line
    first = _first_dash_pos(line)
    if first < 0:
        return line

    def repl(m):
        if m.start() <= first or _in_mark(line, m.start()):
            return m[0]
        # Si hay raya de cierre seguida de coma («—Hola —sonrió—, y siguió»), no añade punto antes del inciso
        if _CLOSING_COMMA_DASH.match(line[m.end():]):
            return m[0]
        tail, verb = m.group("tail"), m.group("verb")
        plain_before = line_text(line[:m.start("verb")]).rstrip("—―─– \t")
        inner = plain_before.rstrip("»”\"')")
        verb_cap = verb[0].upper() + verb[1:]
        if inner.endswith(("?", "!", "…", ".")):
            return f"{tail} —{verb_cap}"
        return f"{tail}. —{verb_cap}"

    return _DIALOG_ACTION_RE.sub(repl, line)


# Reglas de línea de lengua (mismo formato que TYPOS; la confianza de cada kind sale de model.KINDS)
USAGE_TYPOS = (
    ("cacophony", "Cacofonía («y»/«e», «o»/«u»)", _fix_cacophony,
     "Ante palabras que empiezan por i-/hi- (salvo diptongos como «hielo» o «hierro») se usa «e» en vez de «y», "
     "y ante o-/ho- se usa «u» en vez de «o».", "Corregirlo."),
    ("paronym", "Palabra confundida con otra parecida", _fix_paronym,
     "Confusión frecuente entre palabras homófonas o parecidas («echo de menos», «haber» + participio, «ahí», "
     "«hay que», «¡Vaya!», «haz», «tuvo», «habría», «haya», «cayó», «sino que», «porqué», «en torno a»).",
     "Corregirlo."),
    ("verb-accent", "Falta tilde en verbo o pronombre", _fix_verb_accent,
     "Falta la tilde en un pretérito en tercera persona («él miró»), en «está bien/mal» o en los pronombres y "
     "verbos «tú» y «sé».", "Corregirlo."),
    ("agreement", "Concordancia de género", _fix_agreement,
     "El artículo o demostrativo no concuerda en género con el sustantivo («la espada», «el problema»).",
     "Corregirlo."),
    ("agreement-verb", "Concordancia de sujeto y verbo", _fix_agreement_verb,
     "El sujeto está en plural («ellos», «ellas», «ustedes») pero el verbo aparece en singular.",
     "Corregirlo."),
    ("dialog-action", "Puntuación de inciso con verbo de acción", _fix_dialog_action,
     "Con verbos de acción que no son de habla («sonrió», «asintió», «miró»…) el diálogo anterior cierra frase "
     "y la narración tras la raya empieza en mayúscula: «—Hola. —Sonrió ella.»", "Corregirlo."),
)


def _preview_pair(line, fixed, old_len, new_len):
    """(antes, después) alrededor del primer punto en que difieren line y fixed sin etiquetas."""
    before_plain, after_plain = line_text(line), line_text(fixed)
    pos = len(os.path.commonprefix([before_plain, after_plain]))
    return _around(before_plain, pos, pos + old_len), _around(after_plain, pos, pos + new_len)


def _book_proper_names(ctx):
    """Nombres propios del libro calculados una sola vez de forma diferida."""
    if ctx.proper_names is None:
        ctx.proper_names = frozenset(proper_names(ctx.book))
    return ctx.proper_names


@_memo
def _usage_scan(text):
    """Escaneo memoizado por texto para avisos de lengua sin depender del libro:
    (paronym_checks, imperatives, false_friends, tonic_a_hits, proper_verb_cands)."""
    if not text:
        return (), (), (), (), ()
    if not text.isascii() and not unicodedata.is_normalized("NFC", text):
        text = unicodedata.normalize("NFC", text)
    lex = None

    paronym_checks = []
    if "parte de" in text or "Parte de" in text:
        for m in _PARONYM_APARTE_RE.finditer(text):
            paronym_checks.append((m[0], m.start(), m.end(), "aparte"))
    if "de más" in text or "De más" in text:
        for m in _PARONYM_DEMAS_RE.finditer(text):
            paronym_checks.append((m[0], m.start(), m.end(), "demas"))

    imperatives = []
    if "¡" in text:
        for m in _IMPERATIVE_RE.finditer(text):
            verb = m[1].lower()
            if lex is None:
                lex = _lexicon_words()
            if lex and _is_infinitive(verb, lex):
                imperatives.append((m[0], m.start(), m.end(), m[1]))

    false_friends = []
    if "aplic" in text or "Aplic" in text:
        for m in _FALSE_APLICAR_RE.finditer(text):
            false_friends.append((m[0], m.start(), m.end(), "aplicar"))
    if "atend" in text or "Atend" in text:
        for m in _FALSE_ATENDER_RE.finditer(text):
            false_friends.append((m[0], m.start(), m.end(), "atender"))

    tonic_a_hits = []
    ws = _words(text)
    if not _TONIC_A_NOUNS_SET.isdisjoint(ws):
        for m in _TONIC_A_RE.finditer(text):
            adj = m[2]
            if adj not in TONIC_A_ADJECTIVES:
                continue
            if lex is None:
                lex = _lexicon_words()
            if not lex:
                break
            fem = adj[:-1] + "a"
            # Exige las 4 formas (-o/-a/-os/-as) o morfología conocida: separa adjetivos reales de verbos y adverbios
            if (adj in lex and fem in lex and (adj + "s") in lex and (fem + "s") in lex
                    and _known_word(fem, lex)):
                tonic_a_hits.append((m[0], m[1], adj, fem))

    proper_verb_cands = []
    for m in _PROPER_VERB_RE.finditer(text):
        name, word = m[1], m[2]
        if name in ("Él", "Ella", "Usted") or word in _VERB_ACCENT_SKIP or word in LOANWORDS:
            continue
        if _prev_word(text, m.start()) in _PREPOSITIONS_SET:
            continue
        if lex is None:
            lex = _lexicon_words()
        if lex and _known_verb_o_pair(word, lex):
            proper_verb_cands.append((name, word))

    return (
        tuple(paronym_checks),
        tuple(imperatives),
        tuple(false_friends),
        tuple(tonic_a_hits),
        tuple(proper_verb_cands),
    )


@_memo
def _english_left_scan(line):
    """Fragmentos en inglés (contracciones o 2+ palabras seguidas) fuera de <i>…</i> en la línea."""
    if not line:
        return ()
    has_apos = "'" in line or "’" in line
    if not has_apos and _EN_WORDS_SET.isdisjoint(_words(line)):
        return ()
    stripped = _ITALIC_SPAN.sub(" \ufffc ", line) if "<i" in line or "<I" in line else line
    plain = TAGS.sub(" ", stripped) if "<" in stripped else stripped
    plain = re.sub(r"\[Nota:[^\]]*\]", " \ufffc ", plain) if "[Nota:" in plain else plain
    found = []
    seen = set()
    if has_apos:
        for m in _EN_CONTRACT_RE.finditer(plain):
            frag = m[0]
            key = frag.lower()
            if key not in seen:
                seen.add(key)
                found.append((frag, m.start(), m.end()))
    for m in _EN_SEQ_RE.finditer(plain):
        frag = m[1]
        key = frag.lower()
        if key not in seen:
            seen.add(key)
            found.append((frag, m.start(), m.end()))
    return tuple(found)


_CJK_SPACE = re.compile(r"([。、！？：）」』])(?=[^\s\d.,;:!?»”)\]」』。、！？：）])")


def _fix_cjk_punct(line):
    """Convierte puntuación de ancho completo japonesa a su equivalente español, sin tocar etiquetas ni iconos."""
    def swap(chunk):
        parts = _SKIP_MARK.split(chunk)
        # «empezó。Llegaron» -> «empezó. Llegaron»: el signo japonés de ancho completo no lleva espacio detrás
        return "".join(p if n % 2 else _CJK_SPACE.sub(r"\1 ", p.replace("\u3000", " ")).translate(CJK_PUNCT_MAP)
                       for n, p in enumerate(parts))

    return _beside_icons(swap, line)


def _replace_pair_in_line(line, old_pair, new_pair):
    """Sustituye el par de palabras old_pair por new_pair en _line(b, k), permitiendo etiquetas en medio y sin tocar notas ni iconos."""
    w1, w2 = old_pair.split(" ", 1)
    n1, n2 = new_pair.split(" ", 1)
    pattern = re.compile(rf"(?<![\w-])({re.escape(w1)})((?:</?(?:i|b)>)* (?:</?(?:i|b)>)*)({re.escape(w2)})(?![\w-])")

    def swap(chunk):
        return pattern.sub(lambda m: m[0] if _in_mark(chunk, m.start()) else f"{n1}{m[2]}{n2}", chunk)

    return _beside_icons(swap, line)


def check_usage(ctx, k, b, line, text, link=None, broken=None, english=None, japanese=None):
    """Detectores de lengua de la fase 3 que requieren léxico, nombres propios, etiquetas o confianza sin arreglo."""
    if not (ctx.spanish and text):
        return []
    if link is None or broken is None or english is None:
        _, _link, _broken, _english, _, _ = _facts(text)
        link = _link if link is None else link
        broken = _broken if broken is None else broken
        english = (_english and not ctx.in_english) if english is None else english
    if link or broken:
        return []
    if japanese is None:
        japanese = bool(CJK.search(text))
    line = _line(b, k) if line is None else line
    found = []

    # 7. Puntuación y marcas japonesas en párrafos sin letras CJK (Han, hiragana, katakana)
    if japanese:
        if CJK_LETTERS.search(text):
            return []
        if _CJK_PUNCT_RE.search(text):
            fixed = _fix_cjk_punct(line)
            if fixed != line:
                before, after = _preview_pair(line, fixed, 1, 1)
                found.append(Issue(
                    "cjk-punct", k, b.page, "Menor", "Puntuación japonesa en texto en español",
                    "Quedan signos de puntuación o espacios japoneses de ancho completo («「」», «。», «、», «！», «？», «（）»).",
                    "Convertirlos a puntuación española.",
                    before, after, (k, k + 1, fixed), text, confidence="high",
                ))
        mark = _CJK_MARK_RE.search(text)
        if mark:
            found.append(Issue(
                "cjk-mark", k, b.page, "Menor", "Marca japonesa en texto en español",
                f"Aparece la marca japonesa «{mark[0]}» en un párrafo en español: suele ser un resto del original.",
                "Revísala y cámbiala por puntuación española o un espacio con «Editar texto…» (tecla E).",
                _around(text, mark.start(), mark.end()), "", None, mark[0], confidence="medium",
            ))

    if english:
        return found

    en_hits = _english_left_scan(line)
    paronym_checks, imperatives, false_friends, tonic_a_hits, proper_verb_cands = _usage_scan(text)
    if not (en_hits or paronym_checks or imperatives or false_friends or tonic_a_hits or proper_verb_cands):
        return found
    if _englishy(text) or _foreign(text):
        return found

    # 6. Fragmentos en inglés residuales fuera de <i>…</i>: solo en párrafos que de verdad están en español
    # (las líneas cortas de un capítulo en inglés, «“It’s fine.”», no tienen ninguna palabra española frecuente)
    if en_hits and sum(w.lower() in SPANISH_HINTS for w in re.findall(r"[^\W\d_]+", text)) >= 2:
        text_low = text.lower() if ctx.extra_known else ""
        for frag, _, _ in en_hits:
            frag_low = frag.lower()
            tokens = re.findall(r"[^\W\d_']+", frag_low.replace("’", "'"))
            if frag_low in ctx.extra_known or (tokens and all(t in LOANWORDS for t in tokens)):
                continue
            # Si el fragmento pertenece a una frase del glosario presente en el párrafo («Lord of the Rings»), no avisar
            if text_low and any(" " in entry and frag_low in entry and entry in text_low for entry in ctx.extra_known):
                continue
            pos = text.find(frag)
            # Nombre propio en inglés con mayúsculas («Embrace of the Moon», «Master of The Garden»)
            if pos >= 0 and re.search(r"[A-ZÁÉÍÓÚÑ][^\W\d_]*\W*$", text[:pos]) and re.match(r"\W*[A-ZÁÉÍÓÚÑ]", text[pos + len(frag):]):
                continue
            before = _around(text, pos, pos + len(frag)) if pos >= 0 else _around(text, 0, min(len(text), 40))
            found.append(Issue(
                "english-left", k, b.page, "Menor", "Fragmento en inglés sin traducir",
                f"Aparece el fragmento en inglés «{frag}» dentro de un párrafo en español.",
                "Tradúcelo o ponlo en cursiva si es una cita con «Editar texto…» (tecla E).",
                before, "", None, frag, confidence="medium",
            ))

    # 2b. Parónimos dudosos (medium, sin arreglo)
    for raw, start, end, kind_tag in paronym_checks:
        if kind_tag == "aparte":
            problem = f"«{raw}» se escribe junto («aparte de») cuando equivale a «además de» o «salvo»."
            solution = "Si significa «además de», cámbialo a «aparte de» con «Editar texto…» (tecla E)."
        else:
            problem = f"«{raw}» suele escribirse junto («demás») cuando equivale a «el resto»."
            solution = "Si equivale a «el resto», cámbialo a «demás» con «Editar texto…» (tecla E)."
        found.append(Issue(
            "paronym-check", k, b.page, "Menor", "Posible confusión de palabra parecida",
            problem, solution, _around(text, start, end), "", None, raw, confidence="medium",
        ))

    # 4. Infinitivo usado como imperativo (medium, sin arreglo)
    for raw, start, end, verb in imperatives:
        found.append(Issue(
            "imperative", k, b.page, "Menor", "Infinitivo usado como imperativo",
            f"«{raw}» usa el infinitivo «{verb}» como orden directa.",
            "Usa el imperativo en español (por ejemplo, «¡Venid aquí!» o «¡Vengan aquí!») con «Editar texto…» (tecla E).",
            _around(text, start, end), "", None, raw, confidence="medium",
        ))

    # 9a. Falsos amigos del inglés (medium, sin arreglo)
    for raw, start, end, kind_tag in false_friends:
        if kind_tag == "aplicar":
            problem = f"«{raw}» parece un falso amigo del inglés («apply for»)."
            solution = "En español suele decirse «solicitar» o «presentarse a»: revísalo con «Editar texto…» (tecla E)."
        else:
            problem = f"«{raw}» parece un falso amigo del inglés («attend»)."
            solution = "En español suele decirse «asistir a»: revísalo con «Editar texto…» (tecla E)."
        found.append(Issue(
            "false-friend", k, b.page, "Menor", "Posible falso amigo del inglés",
            problem, solution, _around(text, start, end), "", None, raw, confidence="medium",
        ))

    # 5c. Femenino con a tónica + adjetivo en -o → -a (high, con arreglo)
    if tonic_a_hits:
        fixed_line = line
        first_old = first_new = ""
        for _, noun, adj, fem in tonic_a_hits:
            if adj in ctx.extra_known:
                continue
            old_pair, new_pair = f"{noun} {adj}", f"{noun} {fem}"
            cand = _replace_pair_in_line(fixed_line, old_pair, new_pair)
            if cand != fixed_line:
                fixed_line = cand
                if not first_old:
                    first_old, first_new = old_pair, new_pair
        if fixed_line != line:
            before, after = _preview_pair(line, fixed_line, len(first_old), len(first_new))
            found.append(Issue(
                "agreement", k, b.page, "Menor", "Concordancia de género",
                f"«{first_old.split()[0]}» es femenino aunque lleve artículo «el»/«un»: su adjetivo va en femenino («{first_new}»).",
                f"Cambiarlo a «{first_new}».",
                before, after, (k, k + 1, fixed_line), text, confidence="high",
            ))

    # 3b. Nombre propio del libro + pretérito sin tilde (medium, con arreglo)
    if proper_verb_cands:
        proper = _book_proper_names(ctx)
        fixed_line = line
        first_old = first_new = ""
        for name, word in proper_verb_cands:
            if name not in proper or word in ctx.extra_known:
                continue
            old_pair, new_pair = f"{name} {word}", f"{name} {word[:-1]}ó"
            cand = _replace_pair_in_line(fixed_line, old_pair, new_pair)
            if cand != fixed_line:
                fixed_line = cand
                if not first_old:
                    first_old, first_new = old_pair, new_pair
        if fixed_line != line:
            before, after = _preview_pair(line, fixed_line, len(first_old), len(first_new))
            found.append(Issue(
                "verb-accent", k, b.page, "Menor", "Falta tilde en verbo o pronombre",
                f"Tras el nombre propio «{first_old.split()[0]}», «{first_old.split()[1]}» parece el pretérito «{first_new.split()[1]}» sin tilde.",
                f"Cambiarlo a «{first_new}».",
                before, after, (k, k + 1, fixed_line), text, confidence="medium",
            ))

    return found
