"""Erratas tipográficas, reglas de detección por párrafo y normalización de títulos del informe de calidad."""

import functools
import re

from lnc.motor.convert.markup import ICON_TAG, TAGS, _inline
from lnc.motor.convert.memo import _memo
from lnc.motor.convert.sections import LINKS
from lnc.motor.convert.typography import (
    DASHES,
    DIALOG_FIX,
    _dialog_case,
    _dialog_fix,
    _inciso,
    _subs,
    _typography,
)

from .lemma import _irregular_lemmas, _verb_root
from .lexicon import known as _known_word, words as _lexicon_words


MOJIBAKE = re.compile(r"Ã[\x80-\xbf]|Â[\xa0-\xbf]|â€")  # UTF-8 leído como Windows-1252: "canciÃ³n"
ENGLISH = set("the and you is are was were of to that it its this what with for on in at be have has had "
              "not but my your his her he she they we i i'm don't it's can will would there their about "
              "from as an".split())  # palabras vacías: en un texto inglés son una de cada tres o más
SPANISH = set("el la los las de que y en un una es por con se lo su para al del me te le mi tu".split())
_ENGLISHY_TOKEN = re.compile(r"[^\W\d_]+(?:'[a-z]+)?")


@_memo
def _englishy(text):
    """True si el párrafo parece escrito en inglés (≥ max(3, 15 %) de palabras de ENGLISH), aunque _facts no lo marque."""
    tokens = _ENGLISHY_TOKEN.findall(text.lower())
    return sum(t in ENGLISH for t in tokens) >= max(3, 0.15 * len(tokens))


# Una oración que acaba en ? o !, desde el corte anterior. Los puntos suspensivos, la raya y el cierre de
# comillas no cortan: «¿El grupo que... los fundó?», «¿Conoces este país —el reino— ahora?» (Re Zero 2,
# Nageki 1), «¿Desde cuándo el concepto de «hacer trampa» se aplica?» (Maryoku)
SENTENCE = re.compile(r"((?:\.{2,}+|[^.!?])*?)([?!]+)")  # posesivo: «Pensé....» largo no se cuelga
LEAD = re.compile(r"(?:\s|[«»“”\"'(—–-]|</?(?:i|b|sup)>|<small class=\"sc\">|</small>)*")  # lo que va antes de la primera palabra
DOUBLED = re.compile(r"(?<![\w-])([^\W\d_]+) (\1)(?![\w-])", re.I)
# Las 14 palabras funcionales originales: siempre errata al duplicarse, incluso dentro de ¡…! o ¿…?
_DOUBLED_ALWAYS = frozenset("de la el que en y los las un una por con se lo".split())
# Interjecciones, risas, onomatopeyas y refuerzos coloquiales repetidos a propósito
DOUBLED_SKIP = frozenset(
    "ja je ji jo ju ha he hi ho hu eh ah oh uh ay ey uy bah bla toc tic tac pum bang muy más ya no sí".split()
)
_DOUBLED_LAUGH = re.compile(r"^[aeiouáéíóú]?(?:j[aeioáéíó]|h[aeioáéíó]|k[iuíú]|f[uú]|m[uú]){2,}h?$")
_DOUBLED_MARK = re.compile(r"(<[^>]+>|\[Nota: |&(?:#\d+|#[xX][0-9a-fA-F]+|[A-Za-z]+);)")
_DOUBLED_TURN_OPEN = frozenset(".!?…—―–─«“\"'¡¿:")


def _enclosed_spans(text):
    """Rangos (inicio, fin) encerrados entre ¡…! o ¿…? cerrados en text."""
    spans = []
    for opener, closer in (("¡", "!"), ("¿", "?")):
        stack = []
        for i, c in enumerate(text):
            if c == opener:
                stack.append(i)
            elif c == closer and stack:
                spans.append((stack.pop(), i))
    return spans


def _doubled(line):
    """Quita la segunda aparición de una palabra repetida seguida separada solo por un espacio.
    Las 14 funcionales originales siguen igual (salvo cantos «la la laaa»); el resto exige minúsculas,
    posición interior (no inicio de frase/intervención), palabra conocida de ≥ 4 letras y menos de 3 repeticiones."""
    if not DOUBLED.search(line):
        return line
    masked = _DOUBLED_MARK.sub(lambda m: " " * len(m[0]), line)
    enclosed = _enclosed_spans(masked)
    lex = _lexicon_words()
    parts = _DOUBLED_MARK.split(line)
    out = []
    offset = 0
    for n, part in enumerate(parts):
        if n % 2:
            out.append(part)
        else:
            def repl(m, base=offset):
                w1, w2 = m[1], m[2]
                if w1[0].isupper() and w2[0].isupper():
                    return m[0]
                low = w1.lower()
                a, b = base + m.start(), base + m.end()
                if low == "la" and (re.match(r" la+(?![\w-])", masked[b:], re.I)
                                    or re.search(r"(?<![\w-])la+ $", masked[:a], re.I)):
                    return m[0]
                if low in _DOUBLED_ALWAYS:
                    return w1
                if not (w1.islower() and w2.islower()):
                    return m[0]
                if len(low) < 4 or low in DOUBLED_SKIP or _DOUBLED_LAUGH.fullmatch(low):
                    return m[0]
                before = masked[:a].rstrip()
                if not before or before[-1] in _DOUBLED_TURN_OPEN:
                    return m[0]
                if any(s <= a and b <= e for s, e in enclosed):
                    return m[0]
                # Si se repite 3 o más veces seguidas («palabra palabra palabra») es énfasis u onomatopeya
                esc = re.escape(low)
                if (re.match(rf" {esc}(?![\w-])", masked[b:], re.I)
                        or re.search(rf"(?<![\w-]){esc} $", masked[:a], re.I)):
                    return m[0]
                if not (low in lex or _known_word(low, lex)):
                    return m[0]
                return w1

            out.append(DOUBLED.sub(repl, part))
        offset += len(part)
    return "".join(out)


# Tratamientos en inglés delante de un nombre («Mr. Smith»): en español van traducidos
ENGLISH_TITLE = re.compile(r"\b(Mrs|Mr|Ms|Miss)\.?(?= [A-ZÁÉÍÓÚÑ])")
ENGLISH_TITLES = {"mrs": "Sra.", "mr": "Sr.", "ms": "Srta.", "miss": "Srta."}
# Tratamientos que van delante de un nombre: su punto nunca acaba la frase («¡Lo siento, Sr. Drago!»). «etc.» no:
# suele cerrar una
TITLE_DOT = re.compile(r"\b(Srta|Sra|Sr|Dra|Dr|Uds|Ud|Vd|Prof|Lic|Ing|Mrs|Mr|Ms|St)\.", re.I)
HELD_DOT = "\ue001"  # el punto de un tratamiento mientras se buscan las frases (uso privado: no sale en un libro)


def _opening_marks(line):
    """Pone ¿ o ¡ al principio de las oraciones que solo llevan el signo de cierre ("Qué haces?")."""
    if "?" not in line and "!" not in line:  # sin signos, nada que recorrer
        return line
    held = TITLE_DOT.sub(r"\1" + HELD_DOT, line)

    def fix(m):
        body, close = m[1], m[2]
        lead = LEAD.match(body).end()
        # Tras «?, me pregunto» la oración sigue: no empieza otra
        if "¿" in body or "¡" in body or not any(c.isalpha() for c in body) or body[lead:lead + 1] in ",;:":
            return m[0]
        return body[:lead] + ("¿" if close[0] == "?" else "¡") + body[lead:] + close
    return SENTENCE.sub(fix, held).replace(HELD_DOT, ".")


# "(N.T.: …)", "[NdT: …]", "(Nota del traductor: …)" dentro del párrafo; sin paréntesis dentro de la nota
INLINE_NOTE = re.compile(r"\s*[(\[]\s*(?:N\.\s?T\.?|N/T|NdT|T/N|Nota del? traductor)\s*[:.\-–—]?\s*([^()\[\]]+?)\s*[)\]]",
                         re.I)


def _table(table, names=()):
    """Arreglo de las palabras de table {mal: bien}, con su mayúscula inicial. Las de names, que también son
    nombres propios ("Ivan", "Dragon"), solo en minúscula."""
    keys = list(table) + [k.capitalize() for k in table if k not in names]
    pattern = re.compile(r"\b(?:" + "|".join(sorted(keys, key=len, reverse=True)) + r")\b")

    def repl(m):
        # En mayúscula a media frase es un nombre o un título («The Legend of the Heroes»); con guion, una risa
        # o un sonido («Ahi-ha»)
        if (m[0][0].isupper() and m.string[:m.start()].rstrip()[-1:].isalpha()
                or m.string[m.end():m.end() + 1] == "-"):  # «A-Asi», tartamudeo, sí
            return m[0]
        return _case(table[m[0].lower()], m[0])

    def fix(s):
        # Mirar antes si sale alguna: recorrer cientos de alternativas en cada párrafo es lo lento
        if table.keys().isdisjoint(_words(s)):
            return s
        return pattern.sub(repl, s)
    return fix


@functools.lru_cache(maxsize=4)
def _words(s):
    """Las palabras de una línea, en minúscula; las miran varias reglas seguidas."""
    return frozenset(re.findall(r"[^\W\d_]+", s.lower()))


_CLAUSE_END = re.compile(r"[,.;:!?…—―–─]|\b(?:que|cuando|mientras|aunque|porque|si|pero)\b", re.I)
_HABER = {"habían": "había", "hubieron": "hubo", "habrán": "habrá", "habrían": "habría",
          "hayan": "haya", "hubiesen": "hubiese", "hubieran": "hubiera"}
_IRREGULAR_PARTICIPLES = frozenset(
    "abierto cubierto descubierto dicho escrito inscrito frito hecho deshecho rehecho muerto puesto compuesto "
    "dispuesto expuesto impuesto opuesto propuesto repuesto supuesto roto visto previsto vuelto devuelto envuelto "
    "resuelto absuelto".split()
)

# Delante de un nombre: en «habían dos policías en el puesto», «puesto» no es el participio de «haber»
_BEFORE_NOUN = frozenset("el un del al su mi tu este ese aquel cada otro ningún algún nuestro vuestro primer".split())


def _impersonal_haber(match):
    """Conserva el auxiliar aunque su sujeto esté entre «haber» y el participio."""
    from .usage import _is_participle

    tail = TAGS.sub("", match.string[match.end():])
    clause = _CLAUSE_END.split(tail, maxsplit=1)[0].lower()
    words = re.findall(r"[^\W\d_]+", clause)
    lex = _lexicon_words()
    if any((word in _IRREGULAR_PARTICIPLES or _is_participle(word, lex)) and before not in _BEFORE_NOUN
           for before, word in zip(["", *words], words)):
        return match[0]
    return _case(_HABER[match[0].lower()], match[0])


def _after(words, new, n=1):
    """Cambio por new de lo encontrado si lo preceden una de words (sus n palabras de antes, en minúscula).
    El patrón empieza por su palabra rara («echo», «ves»): una alternativa larga al principio, en cada
    posición de cada párrafo, hacía el informe tres veces más lento."""
    tail = re.compile(r"[^\W\d_]+" + r" [^\W\d_]+" * (n - 1) + "$")

    def repl(m):
        w = tail.search(m.string, max(0, m.start() - 40), m.start())
        return new if w and w[0].lower() in words else m[0]
    return repl


def _ion(m):
    """«informacion» -> «información»: solo palabras en minúscula ("Fusion", nombre, no) y sin "ss"
    ("mission", inglés, no)."""
    w = re.search(r"[^\W\d_]+$", m.string[max(0, m.start() - 30):m.start()])
    return "ión" if w and w[0].islower() and w[0][-1] in "cs" and w[0][-2:] != "ss" else m[0]


def _case(new, old):
    """new con la mayúscula inicial de old: ("tú", "Tu") -> "Tú"."""
    return new.capitalize() if old[:1].isupper() else new


BARE = str.maketrans("áéíóú", "aeiou")
# Palabras que sin tilde no existen («mas» y «aun», sí: «mas no», «aun así» están bien); de erratas reales
# de las traducciones de la carpeta de muestras
ACCENTS = {w.translate(BARE): w for w in (
    "también después aquí ahí allí allá acá así además quizás jamás detrás atrás todavía adiós demás ningún "
    "algún según común razón corazón ojalá país día días mío mía míos mías tío tía oír reír sonreír héroe "
    "héroes café fácil difícil útil inútil débil rápido rápida rápidos rápidas rápidamente último última "
    "últimos últimas últimamente único única únicos únicas únicamente prácticamente básicamente mágico mágica "
    "mágicos mágicas técnica técnicas música próximo próxima máximo máxima mínimo mínima lágrima lágrimas "
    "jóvenes imágenes dragón jardín están éramos íbamos estábamos").split()}
ACCENTS |= {"fué": "fue", "dió": "dio", "vió": "vio", "fuí": "fui", "tí": "ti", "ví": "vi"}
# Imperfecto y condicional: "tenia" -> "tenía". Solo raíces cuyo "-ia" sin tilde no es otra palabra ("sabia",
# "hacia", "seria" y "venia", sí)
ACCENTS |= {stem + end: stem + "í" + end[1:] for end in ("ia", "ias", "ian", "iamos") for stem in (
    "hab ten pod quer dec viv parec conoc cre le ve com deb segu sent ped sal exist sonre ment tem corr entend "
    "perd dorm ofrec volv pon tra ca o podr tendr har querr deber estar habr dir sabr vendr saldr pondr "
    "gustar encantar importar preferir").split()}
NAMES = {"dragon", "mia", "mio", "dia", "tia", "tio", "iva", "ivan", "ivas"}  # también nombres: solo en minúscula
INTERROGATIVE = {w.translate(BARE): w for w in "qué cómo dónde quién quiénes cuál cuáles cuánto cuánta cuántos "
                                                "cuántas".split()}
PREPOSITIONS = "a|de|con|para|por|sin|ante|contra|entre|hacia|hasta|según|sobre|tras"
# Tras «a el» / «de el» va un nombre («al asiento»), salvo que «el» sea el pronombre: «a él le», «de él con»
PRONOUN_NEXT = "le|les|lo|me|te|se|nos|no|ni|también|tampoco|con|y|pero"
SPELLING = {"aveces": "a veces", "talvez": "tal vez", "enserio": "en serio", "derepente": "de repente",
            "atravez": "a través", "atraves": "a través", "almenos": "al menos", "porfavor": "por favor",
            "osea": "o sea", "apesar": "a pesar", "sinembargo": "sin embargo", "deveras": "de veras",
            "haci": "así", "haiga": "haya", "haigan": "hayan", "iva": "iba", "ivan": "iban", "ivas": "ibas",
            "hiba": "iba", "hiban": "iban", "aber": "haber", "ubo": "hubo", "ubiera": "hubiera",
            "ubieran": "hubieran", "ubieron": "hubieron", "abia": "había", "abía": "había", "abian": "habían",
            "abían": "habían", "tube": "tuve", "tubiste": "tuviste", "tubimos": "tuvimos", "tubieron": "tuvieron",
            "tubiera": "tuviera", "tubieras": "tuvieras", "tubieran": "tubieran", "tubiese": "tuviese",
            "hechar": "echar", "hechaba": "echaba", "hechaban": "echaban", "hechando": "echando", "hechó": "echó",
            "hecharon": "echaron", "hechara": "echara", "dijistes": "dijiste", "hicistes": "hiciste",
            "fuistes": "fuiste", "vinistes": "viniste", "tuvistes": "tuviste", "estuvistes": "estuviste",
            "pudistes": "pudiste", "quisistes": "quisiste", "supistes": "supiste"}
# Lo que pide «de que»: «darse cuenta de que», «a pesar de que», «acordarse de que», «estar seguro de que»
# («Seguro que vendrá», sin «estar», está bien)
QUEISMO = ({f"{d} cuenta" for d in "di dio diste dimos dieron doy das da damos dan daba daban dé des darme darte "
            "darse darnos dándome dándote dándose dando".split()} | {"a pesar", "en caso"}
           | {f"{p} {a}" for p in "me te se nos".split()
              for a in "acuerdo acuerdas acuerda acordamos acuerdan acordé acordó acordaba".split()}
           | {f"{e} {s}" for e in "estoy estás está estaba estabas estaban estamos están estaría esté estés".split()
              for s in "seguro segura seguros seguras".split()})
PLACES = set("delante detrás encima debajo cerca alrededor enfrente dentro lejos".split())  # «detrás mío»
# Nombres en -ar/-er/-ir: tras «ha» no son un infinitivo («no ha lugar»)
NOT_INFINITIVE = "lugar|mar|hogar|altar|azar|bar|collar|par|mujer|ayer|placer|poder|deber|taller|alquiler"
ABBREVIATIONS = set("sr sra srta dr dra ud uds vd etc aprox pág págs núm vol cap ej av lic ing prof vs st mr mrs "
                    "ms art fig tel min máx mín seg atte".split())  # tras ellas el punto no acaba la frase
# «tomar lugar», «hacer sentido» -> «tener lugar», «tener sentido», en el mismo tiempo
TENER = {"toma": "tiene", "tomó": "tuvo", "tomaba": "tenía", "tomará": "tendrá", "tomaría": "tendría",
         "tomado": "tenido", "tomar": "tener", "toman": "tienen", "tomaron": "tuvieron", "tomaban": "tenían",
         "hace": "tiene", "hizo": "tuvo", "hacía": "tenía", "hará": "tendrá", "haría": "tendría", "hacen": "tienen",
         "hacer": "tener"}
# «realizar que» -> «darse cuenta de que» y «hacer una decisión» -> «tomar una decisión»
_REALIZAR_QUE = {
    "realizar": "darse cuenta de", "realizó": "se dio cuenta de", "realicé": "me di cuenta de",
    "realizaba": "se daba cuenta de", "realizaron": "se dieron cuenta de",
}
_DECISION_VERBS = {
    "hacer": "tomar", "hizo": "tomó", "hice": "tomé", "hacía": "tomaba",
    "hará": "tomará", "haría": "tomaría", "hecho": "tomado",
}
_DIALOG_ACTION_OVERLAP = re.compile(r"(?<!\S)([—―─–]\s*)(Ri[oó])\b")


def _realizar_que(m):
    """«realizó que» → «se dio cuenta de que», evitando «sin/por realizar que» (relativo) y «se/me realizó que»."""
    verb = m[1].lower()
    prev = re.search(r"([^\W\d_]+)\s+$", m.string[max(0, m.start() - 30):m.start()])
    if prev:
        pw = prev[1].lower()
        if verb == "realizar" and pw in ("sin", "por") or pw in ("se", "me"):
            return m[0]
    return _case(_REALIZAR_QUE[verb], m[1]) + " que"


def _dialog_case_rule(line):
    """Regla dialog-case para TYPOS: protege «—Rio» / «—Rió» para no chocar con dialog-action."""
    if "Rio" not in line and "Rió" not in line:
        return _dialog_case(line)
    held = _DIALOG_ACTION_OVERLAP.sub(lambda m: m[1] + "\ue002" + m[2], line)
    return _dialog_case(held).replace("\ue002", "")


DAYS_MONTHS = ("Lunes|Martes|Miércoles|Jueves|Viernes|Sábado|Enero|Febrero|Marzo|Mayo|Junio|Julio|Agosto|"
               "Septiembre|Setiembre|Octubre|Noviembre|Diciembre")  # Abril y Domingo también son nombres
# «el Señor Demonio», «el Señor Oscuro»: títulos de fantasía que hacen de nombre, con mayúscula
TITLE_NOUNS = "Demonio|Demonios|Oscuro|Supremo|Dragón|Dragones|Feudal|Celestial|Espada|Tiempo|Destino|Lich"
CAPITAL = re.compile(r"([^\W\d_]{2,})\.\s+[a-záéíóúñ]")  # "la mesa. luego"; los puntos suspensivos no cuentan


# Tras «¿que» repiten lo dicho: «¿Que el Maestro…?». Sin «esta», «estas»: suelen ser «está», «estás» sin tilde
DETERMINERS = set("el un una unos unas ese esa esos esas aquel aquella mi mis tu tus su sus nuestro nuestra "
                  "nuestros nuestras".split())
# Tras «¿como» un verbo pide «cómo» («¿Cómo supiste?»); lo demás es comparación: «¿Como tú?», «¿Como qué?»
VERB = re.compile(r" (?:es|eres|era|eras|fue|fuiste|son|soy|somos|está|estás|están|estaba|estabas|estuvo|ha|has|"
                  r"han|he|hemos|hay|había|se|te|me|nos|os|le|les|lo|sé|sabes|sabe|sabías|supiste|supo|puede|puedes|"
                  r"pueden|puedo|pudiste|pudo|podría|podrías|va|vas|van|vamos|voy|iba|hiciste|hizo|haces|hace|"
                  r"hacen|hago|quieres|quiere|quieren|dices|dice|dijiste|dijo|no|sigues|sigue|demonios|diablos|rayos|"
                  r"[^\W\d_]+(?:aste|iste|aron|ieron)|[^\W\d_]{2,}(?:ar|er|ir)(?:me|te|se|lo|la|le|los|las|les|nos)?)"
                  r"\b|\s*[?!….]")
LABEL = re.compile(r"[^.!?:]{2,60}:\s")  # «TÍTULO: …», «Corrección: Rulos»: fichas y créditos, no frases


def _pronoun(m):
    """«tu», «mi», «el», «si» antes de un signo -> «tú», «mí», «él», «sí». No si es la palabra citada a media
    frase («y “si”», «empiezan con “Mi”»; «“Si”, decretó», al principio, sí), ni «Oh mi» (de «Oh my»), ni el artículo de una frase dicha palabra a palabra:
    «¡Ese! ¡Es! ¡El! ¡Problema!» (Re Zero)."""
    before = m.string[:m.start()]
    if (before[-1:] in "“«\"'‘" and before[:-1].strip() or re.search(r"\b[Oo]h $", before)
            or m[0].lower() == "el" and re.search(r"(?:^|[.!?…]\s*)[¡¿“]*[^\W\d_]+[.!?]\s*[¡¿]*$", before)):
        return m[0]
    return _case({"tu": "tú", "mi": "mí", "el": "él", "si": "sí"}[m[0].lower()], m[0])


def _question(m):
    """«¿que…?», «¿como…?» -> «¿qué…?», «¿cómo…?». Salvo «¿Que el Maestro me está usando?», «¿Que habrá
    personas que…?», que repiten lo dicho (tras «que» un artículo o un nombre, o una pregunta larga), y «¿Como
    tú?», comparación (tras «como» no va un verbo)."""
    word, rest = m[2].lower(), m.string[m.end():]
    if word == "que":
        question = re.match(r"[^?]*", rest)[0]
        nxt = re.match(r" ([^\W\d_]+)", rest)
        if nxt and (nxt[1] in DETERMINERS or nxt[1][0].isupper()) or len(question.split()) >= 7:
            return m[0]
    if word == "como" and not VERB.match(rest):
        return m[0]
    return "¿" + m[1] + _case(INTERROGATIVE[word], m[2])


def _open_space(m):
    """Quita el espacio tras «¿ ¡ « “ (». No si “ va suelta entre espacios y en la línea sobran “: hace de raya
    («La palabra “Torre “ probablemente…», Mitsuha), ni ¡ ¿ pegados a otro signo («…?¡ campo», Re Zero)."""
    s = m.string
    before = re.sub(r"(?:<[^>]+>)+$", "", s[:m.start()])
    if (m[1] == "“" and before[-1:].isspace() and s.count("“") > s.count("”")
            or m[1] in "¿¡" and before[-1:] in ("?", "!")):
        return m[0]
    return m[1]


def _quote_space(m):
    """Espacio tras » ” ) pegados a una palabra. Una ” sin “ antes no cierra: hace de raya («piezas” quiero
    decir», Mitsuha)."""
    if m[1] in "»”" and not re.search("[«“\"]", m.string[:m.start()]):
        return m[0]
    return m[1] + " "


def _close(m):
    """Cambia por ? o ! el punto que acaba una pregunta o exclamación abierta. No tras una abreviatura («¡Hola,
    Sr. García!»), ni si la frase que sigue la cierra: «¡Oh, wow. Esos son barcos!» (Mitsuha)."""
    rest = re.search(r"[¿¡?!]", m.string[m.end():])
    if m[3].lower() in ABBREVIATIONS or rest and rest[0] in "?!":
        return m[0]
    return m[1] + m[2] + m[3] + ("?" if m[1] == "¿" else "!")


DIALOG_LEAD = re.compile(r"(?:\s|<[^>]+>)*[—―─–]")  # la raya que abre el párrafo de diálogo


def _dialog_quotes(line):
    """Comillas inglesas en una cita dentro de un diálogo: “…” o "…" pasan a «…». Solo si el párrafo abre
    con raya y la pareja se cierra en el mismo párrafo; una comilla suelta puede ser un apóstrofo («Oni"s»)."""
    if not DIALOG_LEAD.match(line):
        return line
    parts = re.split(r"(<[^>]+>)", line)  # las comillas de una etiqueta no son del texto
    spots, depth = [], 0
    for k in range(0, len(parts), 2):
        for i, c in enumerate(parts[k]):
            if c == "«":
                depth += 1
            elif c == "»":
                depth = max(0, depth - 1)
            elif c in '"“”':
                spots.append((k, i, depth))
    if len(spots) < 2 or len(spots) % 2:
        return line  # sin pareja completa no se sabe dónde cierra
    pairs = list(zip(spots[0::2], spots[1::2]))
    for (ko, io, _), (kc, ic, _) in pairs:
        opening, closing = parts[ko][io], parts[kc][ic]
        after = parts[kc][ic + 1:ic + 2]
        # «Oni"s y Dragon"s» son apóstrofos, y “a “b” c” comillas anidadas: emparejar por orden las partiría
        if opening == "”" or closing == "“" or after.isalnum():
            return line
    edits = {}
    for (ko, io, nested), (kc, ic, _) in pairs:
        if nested:
            continue  # dentro de «…» la cita va con “…” (RAE): no se anida otra angular
        edits[(ko, io)] = "«"
        edits[(kc, ic)] = "»"
        # La comilla suele venir pegada a los dos puntos o a la palabra: se separa como una cita
        before = parts[ko][io - 1] if io else ""
        if before and not before.isspace() and before not in "([¿¡«“‘—–―─":
            edits[(ko, io)] = " «"
    return "".join(part if k % 2 else "".join(edits.get((k, i), c) for i, c in enumerate(part))
                   for k, part in enumerate(parts))


TYPOS = (  # (tipo, título, arreglo de la línea, por qué, solución): erratas típicas de las traducciones fan
    ("opening", "Falta el signo de apertura", _opening_marks,
     "En español las preguntas y exclamaciones llevan signo de apertura (¿ ¡) además del de cierre.", "Corregirlo."),
    ("doubled", "Palabra repetida", _doubled,
     "La misma palabra dos veces seguidas suele ser un error al escribir.", "Corregirlo."),
    ("aver", "«Haber si» en vez de «a ver si»",
     lambda s: re.sub(r"(^|[¿¡—«“\"(.…]\s*)([Hh])aber si\b",
                      lambda m: m[1] + ("A" if m[2] == "H" else "a") + " ver si", s),
     "«A ver si» (del verbo ver) se confunde a menudo con «haber».", "Corregirlo."),
    ("porque", "«¿Porque» en vez de «¿por qué»", lambda s: re.sub(r"¿([Pp])orque\b", r"¿\1or qué", s),
     "En una pregunta va «por qué», separado y con tilde.", "Corregirlo."),
    ("note", "Nota del traductor en el texto", lambda s: INLINE_NOTE.sub(lambda m: f"[Nota: {m[1]}]", s),
     "Una nota entre paréntesis corta la lectura; como nota emergente se lee al tocar la llamada.",
     "Convertirla en nota emergente."),
    ("accent", "Falta o sobra una tilde", _subs(
        _table(ACCENTS, NAMES),
        # Antes de un signo, «tu», «mi», «el» y «si» son pronombres o afirmación: «para mí», «¡Tú!», «¿Sí?».
        # Tras puntos suspensivos o una coma puede ser un titubeo: «mi… mi espada», «el, eh, enviado»
        (r"\b(?:[Tt]u|[Mm]i|[Ee]l|[Ss]i)(?=[.;:!?»”)](?!\.))", _pronoun),
        (rf" el(?=,| (?:{PRONOUN_NEXT})\b)", _after(set(PREPOSITIONS.split("|")), " él")),
        # «¿Que no vienes?», «¿Que si vendrá?» repiten lo dicho: ahí «que» no lleva tilde
        (r"¿(\s*(?:[Yy] )?)(" + "|".join(list(INTERROGATIVE) + [w.capitalize() for w in INTERROGATIVE]) +
         r")\b(?! (?:no|si)\b)", _question),
        (r"\bmas\b(?! no\b)", "más"),
        (r"ion\b", _ion)),
     "Palabras que sin tilde no existen («tambien», «tenia», «informacion»), pronombres que la llevan («para "
     "mí», «con él», «¡Tú!»), preguntas («¿cómo?») y monosílabos que no la llevan («fue», «dio», «ti»).",
     "Corregirlo."),
    ("spelling", "Palabra mal escrita", _subs(
        _table(SPELLING, NAMES),
        (r" ha\b", _after(set("voy vas va vamos van iba ibas iban íbamos".split()), " a")),
        (rf"\b([Hh])a (?=(?!(?:{NOT_INFINITIVE})\b)[a-záéíóúñ]+(?:ar|er|ir)\b)", lambda m: ("A" if m[1] == "H" else "a") + " ",
         ("ha ", "Ha ")),
        (r"\b([Aa]) (?=(?:sido|habido|tenido|podido)\b)", lambda m: ("Ha" if m[1] == "A" else "ha") + " ",
         ("sido", "habido", "tenido", "podido")),
        (r"\b([Ee]) (?=(?:sido|estado|hecho|visto|dicho|tenido|podido|habido|oído|querido|pensado)\b)",
         lambda m: ("He" if m[1] == "E" else "he") + " ", ("ido", "hecho", "visto", "dicho", "oído")),
        (r" echo\b", _after(set("he has ha hemos han había habías habían haber habría hubiera hubiese de".split()),
                            " hecho")),
        (r" ves\b", _after(set("una otra tal cada alguna esta primera última de".split()), " vez")),  # «¿La ves?», no
        (r" ves\b", _after({"a la"}, " vez", 2))),
     "Errata frecuente: palabras juntas que van separadas («a veces», «en serio»), «ha» por «a» («va a llover», "
     "«vino a ver»), «a» o «e» por «ha» o «he» («ha sido», «he visto»), «echo» por «hecho», «ves» por «vez».",
     "Corregirlo."),
    ("queismo", "Falta «de» antes de «que»", _subs(
        (r" que\b", _after(QUEISMO, " de que", 2))),
     "Se dice «darse cuenta de que», «a pesar de que», «estar seguro de que», «acordarse de que»: sin el "
     "«de» es queísmo.", "Corregirlo."),
    ("dequeismo", "Sobra «de» antes de «que»", _subs(
        (r" de que\b", _after(set("pienso piensas piensa pensé pensó pensaba creo crees cree creí creyó creía opino "
                                  "supongo supuso suponía parece parecía imagino imaginé considero dije dijo dijiste "
                                  "dijeron".split()), " que"))),
     "Se dice «pienso que», «creo que», «dijo que», «parece que»: con «de» es dequeísmo.", "Corregirlo."),
    ("haber", "«Había muchos», no «habían muchos»", _subs(
        (r"\b(?i:habían|hubieron|habrán|habrían|hayan|hubiesen|hubieran)(?= (?i:muchos|muchas|varios|varias|"
         r"algunos|algunas|unos|unas|pocos|pocas|tantos|tantas|demasiados|demasiadas|dos|tres|cuatro|cinco|seis|"
         r"siete|ocho|nueve|diez|cientos|miles|decenas|docenas|más)\b)",
         _impersonal_haber,
         ("abían", "ubieron", "abrán", "abrían", "ayan", "ubiesen", "ubieran"))),
     "«Haber» con el sentido de «existir» no tiene plural: «había muchos soldados», «hubo dos ataques».",
     "Corregirlo."),
    ("contraction", "«a el» o «de el» sin contraer", _subs(
        (rf"\b(a|[Dd]e) el (?!(?:{PRONOUN_NEXT}|la|los|las|os|e|o|u|mismo|misma|solo|sólo|ya|como|cómo|cuando|"
         r"mientras|en|por|para|sin|a|de)\b)(?=[a-záéíóúñ])", lambda m: {"a": "al ", "de": "del ", "De": "Del "}[m[1]],
         ("a el ", "e el "))),
     "Delante de un nombre, «a el» y «de el» se contraen: «volvió al asiento del carro». Si «el» es el "
     "pronombre, no se contrae y lleva tilde: «a él».", "Corregirlo."),
    ("construction", "Construcción incorrecta", _subs(
        (r"\b([Mm])ás (mejor|peor|mejores|peores)\b", lambda m: m[2].capitalize() if m[1] == "M" else m[2],
         ("ás mejor", "ás peor")),
        (r" mí[oa]\b", _after(PLACES, " de mí")), (r" tuy[oa]\b", _after(PLACES, " de ti"))),
     "«Más mejor» y «más peor» repiten la comparación (basta «mejor», «peor»); «detrás mío» es «detrás de mí».",
     "Corregirlo."),
    ("space", "Espacio de más junto a un signo", _subs((r"([¿¡«“(])\s+", _open_space), (r"\s+([»”)])", r"\1")),
     "Tras los signos de apertura (¿ ¡ « “ () y antes de los de cierre (» ” )) no va espacio.", "Quitarlo."),
    ("nospace", "Falta un espacio tras un signo", _subs(
        (r"(?<=[^\W\d_])([,;])(?=[^\W\d_]|[¿¡«])", r"\1 "),
        # "se burló.Shinichi"; "S.A." o "p.ej.", no; "…¡?" (signos revueltos), tampoco
        (r"(?<=[a-záéíóúñü]{2})([.?!…])(?=[A-ZÁÉÍÓÚÑ]|[¿¡]+[^\W\d_])", r"\1 "),
        (r"([»”)])(?<=[^\s¿¡(«“—―─–][»”)])(?=[^\W\d_]|[¿¡«])", _quote_space)),  # tras «¿» la ” abre: «¿”amiga”?»
     "Tras la coma, el punto, el cierre de pregunta o exclamación y el cierre de comillas va un espacio: sin él "
     "las palabras se leen pegadas.", "Ponerlo."),
    ("punct", "Signos de puntuación repetidos", _subs(
        (r",{2,}", ","), (r"[,;]\s*\.(?!\.)", "."), (r"([?!])\.(?!\.)", r"\1"), (r"…\.(?!\.)", "…"),
        (r"(?<![.…])(?<![.…] )\.\s+\.(?!\s*[.…])", ".", (". .", ".  .")),  # ". ." suelto; ". . ." son puntos suspensivos
        (r"([!?¡¿])\1{3,}", r"\1\1\1", ("!!!!", "????", "¡¡¡¡", "¿¿¿¿"))),
     "Dos signos donde va uno: «,,», «?.», «….», «. .». Tras los puntos suspensivos o el cierre de pregunta "
     "o exclamación no va punto, y más de tres «!» o «?» seguidos sobran.", "Corregirlo."),
    ("dialog", "Puntuación del inciso del narrador", DIALOG_FIX,
     "En un diálogo, el punto o la coma no van antes del inciso del narrador sino tras su raya de cierre: "
     "«—Sí —respondió—, vamos.»", "Corregirlo."),
    ("dialog-quotes", "Comillas inglesas en un diálogo", _dialog_quotes,
     "En español las citas dentro de un diálogo van con comillas angulares «…»; las inglesas “…” o \"…\" son "
     "un resto del texto original.", "Corregirlo."),
    ("dialog-case", "Mayúscula o minúscula tras el inciso", _dialog_case_rule,
     "El inciso del narrador va en minúscula tras su raya y, tras el cierre «—. », la narración sigue en "
     "mayúscula.", "Corregirlo."),
    ("calque", "Calco del inglés", _subs(
        (r"\b([Ee])n base a\b", lambda m: ("Con" if m[1] == "E" else "con") + " base en", ("base a",)),
        (r"\b((?i:tom(?:a|ó|aba|ará|aría|ado|ar|an|aron|aban)))(?= lugar\b)",
         lambda m: _case(TENER[m[1].lower()], m[1]), ("lugar",)),
        (r"\b((?i:hace|hizo|hacía|hará|haría|hacen|hacer))(?= sentido\b)",
         lambda m: _case(TENER[m[1].lower()], m[1]), ("sentido",)),
        (rf"\b([Ee])n orden (?:de|a) (?=(?!(?:{NOT_INFINITIVE})\b)[a-záéíóúñ]+(?:ar|er|ir)\b)",
         lambda m: ("Para" if m[1] == "E" else "para") + " ", ("orden",)),
        (r"\b((?i:realizar|realizó|realicé|realizaba|realizaron)) que\b", _realizar_que,
         ("realiz", "Realiz", "realic", "Realic")),
        (r"\b((?i:hacer|hizo|hice|hacía|hará|haría|hecho))(?= una decisión\b)",
         lambda m: _case(_DECISION_VERBS[m[1].lower()], m[1]), ("decisión",))),
     "Traducción literal del inglés: «based on» es «con base en», «take place» es «tener lugar», «make sense» es "
     "«tener sentido», «in order to» es «para», «realize that» es «darse cuenta de que» y «make a decision» es "
     "«tomar una decisión».", "Corregirlo."),
    ("uppercase", "Mayúscula innecesaria", _subs(
        (rf"(?<=[a-záéíóúñ,] )({DAYS_MONTHS})\b", lambda m: m[1].lower()),
        (rf"(?<=[a-záéíóúñ,] )(Señor|Señora|Señorita|Don|Doña)(?= (?!(?:{TITLE_NOUNS})\b)[A-ZÁÉÍÓÚÑ][a-záéíóúñ])",
         lambda m: m[1].lower())),
     "En español los días, los meses y los tratamientos («señor», «don») van en minúscula a mitad de frase.",
     "Corregirlo."),
    ("closing", "Falta el signo de cierre", _subs(
        # «80.000», «G.I.», no; ni con una comilla o un paréntesis antes del punto: el signo falta dentro
        # («¡Esa sí que es una gran noticia,” celebró…», Mitsuha) y no sabemos dónde
        (r"([¿¡])([^¿¡?!…—―─.”»\"')]*?)([^\W\d_]*)\.(?![.…\w])", _close)),
     "La pregunta o la exclamación se abre con ¿ o ¡ pero acaba en punto: le falta su signo de cierre.",
     "Corregirlo."),
    ("mr", "Tratamiento en inglés", lambda s: ENGLISH_TITLE.sub(lambda m: ENGLISH_TITLES[m[1].lower()], s),
     "«Mr.», «Mrs.» y «Ms.» son abreviaturas inglesas: en español, «Sr.», «Sra.» y «Srta.».", "Traducirlo."),
)


_ATTRS = re.compile(r"(<[A-Za-z][\w:-]*)(\s[^<>]*?)(/?>)|&#?\w+;")
_HIDDEN = "\ue000"  # uso privado: ocupa el sitio de los atributos y entidades mientras se aplica la regla


def _beside_attrs(fix, text):
    """fix(texto) sin ver los atributos de sus etiquetas: «class="realizar que"» no es texto del libro. Ni el punto y
    coma de las entidades: a un «<sup>1</sup>» escrito tal cual en el PDF se le ponía un espacio, «< sup>».
    Si la regla toca la marca que los guarda, no se arregla nada."""
    if "=" not in text and "&" not in text or _HIDDEN in text:
        return fix(text)
    saved = []
    masked = _ATTRS.sub(lambda m: saved.append(m[2] or m[0]) or (m[1] or "") + _HIDDEN + (m[3] or ""), text)
    fixed = fix(masked)
    if fixed.count(_HIDDEN) != len(saved):
        return text
    rest = iter(saved)
    return re.sub(_HIDDEN, lambda _: next(rest), fixed)


def _beside_icons(fix, line):
    """fix(texto) aplicado a line salvo a sus iconos (las letras del base64 de su PNG no son palabras) y a los
    atributos de sus etiquetas."""
    if "icono" not in line:
        return _beside_attrs(fix, line)
    parts = ICON_TAG.split(line)
    return "".join(p if n % 2 else _beside_attrs(fix, p) for n, p in enumerate(parts))


_ALL_TYPOS = None


def _all_typos():
    """Reglas de línea activas: TYPOS más USAGE_TYPOS (carga diferida para evitar import circular)."""
    global _ALL_TYPOS
    if _ALL_TYPOS is None:
        from .usage import USAGE_TYPOS
        _ALL_TYPOS = TYPOS + USAGE_TYPOS
    return _ALL_TYPOS


@_memo
def _typos(line):
    """Las erratas de TYPOS y USAGE_TYPOS de una línea: ((índice en _all_typos(), línea arreglada)…).
    Recordadas por línea: tras un arreglo, el informe solo vuelve a mirar los párrafos que cambiaron."""
    found = []
    for n, (_, _, rule, _, _) in enumerate(_all_typos()):
        fixed = _beside_icons(rule, line)
        # Lo que la limpieza tipográfica del EPUB ya arregla («— dijo» -> «—dijo»), no se avisa
        if fixed != line and _typography(_inline(fixed)) != _typography(_inline(line)):
            found.append((n, fixed))
    return tuple(found)


@_memo  # tras una edición casi todos los párrafos siguen igual
def _facts(text):
    """Lo que el informe mira de un párrafo sin sus vecinos: (número suelto, enlace, caracteres rotos, inglés,
    posición de la minúscula tras un punto o None, acaba en letra)."""
    words = re.findall(r"[a-záéíóúñü']+", text.lower())
    english = sum(w in ENGLISH for w in words)
    capital = next((m.span() for m in CAPITAL.finditer(text) if m[1].lower() not in ABBREVIATIONS), None)
    # «—¡3!» es un diálogo (una cuenta atrás), no un número de página
    return (bool(re.fullmatch(r"\W*\d+\W*", text)) and not re.search(r"[—―¡¿!?«»]", text),
            bool(LINKS.search(text)),
            "\ufffd" in text or bool(MOJIBAKE.search(text)),
            len(words) >= 6 and english >= 0.35 * len(words) and sum(w in SPANISH for w in words) < english,
            capital, bool(re.search(r"[^\W\d_]$", text)))


PAIRS = (("«", "»"), ("“", "”"), ("(", ")"))
# Emoticonos «:)» y enumeraciones «a)»: un «)» que no cierra nada
LONE_CLOSE = re.compile(r"[:;]-?\)|(?:^|(?<=\s))[a-z0-9]\)")
UNPAIRED_STYLE = 20  # más avisos de un mismo signo en un libro: es su estilo, no se avisan
QUOTE_LEAD = re.compile(r"\s*(?:[—―─–]\s*)?[«»“”\"]")  # párrafo que empieza con comillas: sigue una cita


@_memo
def _unpaired(text):
    """El primer signo sin pareja del párrafo: (posición, signo de apertura, True si falta el cierre), o None."""
    clean = LONE_CLOSE.sub(lambda m: " " * len(m[0]), text)
    for a, b in PAIRS:
        depth, first = 0, None
        for i, c in enumerate(clean):
            if a == "“" and c == '"':  # «“Hola"» (Maryoku, Nageki): la recta cierra la abierta o abre otra
                c = b if depth else a
            if c == a:
                first = first if depth else i
                depth += 1
            elif c == b:
                if not depth:
                    return i, a, False
                depth -= 1
        if depth:
            return first, a, True
    return None


# Palabras de 5 letras o más tan comunes que repetirlas no se nota
ECHO_SKIP = set("cuando porque entonces también estaba estaban había habían tenía tenían puede pueden quiero quería "
                "sobre desde hasta donde mientras siempre todavía mucho mucha muchos muchas nuestro nuestra algún "
                "alguna alguien nadie nada cosas parece podía después antes ahora aquí estoy estás están somos "
                "fueron siendo hacia contra otros otras tanto todos todas porqué quizás realmente simplemente".split())


# Verbos auxiliares y muy comunes cuya repetición por raíz no suena a eco
ECHO_SKIP_VERBS = frozenset(
    "ser estar haber tener hacer ir poder decir ver dar querer saber parecer deber".split()
)
_ECHO_SENTENCE_START = re.compile(r"(?:^|[.!?…]\s*)[—―–─«“\"'‘¡¿(\s]*$")


@_memo  # check_echo lo pide otra vez para la primera palabra: sin memo, ~0,3 s por informe
def _find_echo(text):
    """(inicio, fin, primera_palabra) de la segunda de dos palabras iguales o de la misma raíz verbal a 3–12
    palabras, o None. Solo en minúscula para la segunda aparición (los nombres propios se repiten a propósito),
    de 5 letras o más y excluyendo palabras comunes y verbos auxiliares; a menos de 3 es repetición buscada
    («espera, espera»)."""
    seen_word = {}
    seen_lemma = {}
    for n, m in enumerate(re.finditer(r"[^\W\d_]+", text)):
        w = m[0]
        low = w.lower()
        if len(low) < 5 or low in ECHO_SKIP:
            continue
        if not w.islower():
            # Un verbo al comienzo de frase («Corrió … corriendo») sí cuenta como primera aparición de su raíz
            if not (w[0].isupper() and w[1:].islower() and _ECHO_SENTENCE_START.search(text[:m.start()])):
                continue
            lemma = _verb_root(low)
            if lemma and lemma not in ECHO_SKIP_VERBS:
                seen_lemma[lemma] = (n, w)
            continue
        lemma = _verb_root(low)
        if lemma in ECHO_SKIP_VERBS or any(inf in ECHO_SKIP_VERBS for inf in _irregular_lemmas(low)):
            continue
        if low in seen_word and 3 <= n - seen_word[low] <= 12:
            return m.start(), m.end(), w
        if lemma and lemma in seen_lemma and 3 <= n - seen_lemma[lemma][0] <= 12:
            return m.start(), m.end(), seen_lemma[lemma][1]
        seen_word[low] = n
        if lemma:
            seen_lemma[lemma] = (n, w)
    return None


@_memo
def _echo(text):
    """(inicio, fin) de la segunda de dos palabras iguales o de la misma raíz verbal a 3–12 palabras, o None."""
    hit = _find_echo(text)
    return hit[:2] if hit else None


# Palabras funcionales españolas que van en minúscula dentro de un título (artículos, preposiciones y conjunciones)
TITLE_LOWER = frozenset(
    "a al con de del el en la las lo los o para por que se sin su sus un una unos unas y e u ni "
    "entre hacia hasta desde sobre tras contra".split()
)
# Signos que abren un tramo nuevo en un título: la palabra que sigue puede ir en mayúscula
TITLE_BREAK = re.compile(r"[:—–―─.¿¡?!\n]|\s+-\s+")  # ─ y ―: rayas de traducciones fan (Farming Life 51)
# Etiquetas HTML y notas al pie dentro de la línea del título: su contenido no se toca
_TITLE_SKIP = re.compile(r"</?[a-z][^>]*>|\[Nota:[^\]]*\]")


def _fix_title_case(line, opening=""):
    """Pone en minúscula las palabras funcionales españolas con mayúscula inicial dentro de cada tramo de un título,
    sobre _line para conservar cursiva, negrita y notas. Devuelve la línea arreglada o None si no hay cambios."""
    prefix = opening or ("# " if line.startswith("# ") else "")
    body = line[len(prefix):]
    chars, pos, cursor = [], [], 0
    for m in _TITLE_SKIP.finditer(body):
        for i in range(cursor, m.start()):
            chars.append(body[i])
            pos.append(i)
        if m[0].startswith("<br"):
            chars.append("\n")
            pos.append(-1)
        cursor = m.end()
    for i in range(cursor, len(body)):
        chars.append(body[i])
        pos.append(i)
    plain = "".join(chars)
    if not plain.strip() or plain.isupper():
        return None
    out = list(body)
    changed = False
    cuts = [0, *(x for m in TITLE_BREAK.finditer(plain) for x in m.span()), len(plain)]
    for s, e in zip(cuts[0::2], cuts[1::2]):
        seg = plain[s:e]
        if not seg.strip() or seg.isupper():
            continue
        words = list(re.finditer(r"[^\W\d_]+", seg))
        for idx, m in enumerate(words):
            if idx == 0:
                continue
            w = m[0]
            if (m.start() > 0 and seg[m.start() - 1] in "-'’"
                    or m.end() < len(seg) and seg[m.end()] in "-'’"):
                continue
            if w.lower() not in TITLE_LOWER:
                continue
            if len(w) == 1:
                # «A», «Y»…: solo si sigue una palabra en mayúscula (no «Rango A» ni «Proyecto Y» ni «Rango A en…»)
                if not (w.isupper() and idx + 1 < len(words) and words[idx + 1][0][0].isupper()):
                    continue
            elif not (w[0].isupper() and w[1:].islower()):
                continue
            at = pos[s + m.start()]
            out[at] = out[at].lower()
            changed = True
    return prefix + "".join(out) if changed else None
