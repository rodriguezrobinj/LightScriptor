"""Gramática y tipografía: el arreglo automático no cambia lo que el texto dice, repetirlo no cambia nada más, las posiciones
de LanguageTool caen en su palabra y el informe avisa de los errores sembrados sin molestar con el texto sano."""
import random
import re
import unicodedata
from unittest.mock import patch

from benchmarks.core import family
from benchmarks.evaluation.metrics import visible
from benchmarks.generators.text import NAMES, Prose

RISKY = ("3,14 kg", "1.200 soldados", "10:45 h", "−5 °C", "-5 grados", "20 %", "¥3000", "$4.50", "1998-2003", "A-7", "H₂O", "x²",
         "24/7", "v2.0.1", "https://ejemplo.com/a--b?c=1", "correo@ejemplo.com", "Greg-sama", "medio-elfo", "S.A.", "etc.", "Sr. Vega",
         "№ 5", "1.º", "½", "№12-B", "20:15", "p. ej.", "EE. UU.", "3 × 4", "¡¿Qué?!", "O'Brien", "d'Artagnan", "’98")
WIDE = ("😀", "👩‍🚀", "🇪🇸", "𠮷", "𝔄", "e\u0301", "☕️", "ﾊﾝ", "한", "👍🏽")


def _report(blocks, **options):
    from lnc.motor import convert
    return convert.quality_report(convert.Book("", "", b"", blocks, []), **options)


def _blocks(texts):
    from lnc.motor import convert
    return [convert.Block("p", n + 1, convert._inline(t)) for n, t in enumerate(texts)]


def words(text):
    """Letras y cifras en orden: lo que la tipografía no puede cambiar."""
    return "".join(c for c in unicodedata.normalize("NFC", text) if c.isalnum())


@family("grammar", "tipografia-sana", "control")
def typography_sound(case):
    """Un texto ya bien compuesto queda igual."""
    from lnc.motor import convert
    text = " ".join(Prose(case.rng).story(1, dialogue=0.5))
    case.content(text)
    case.equal("queda igual", text, case.engine(convert._typography, text))


@family("grammar", "tipografia-segura", "difícil")
def typography_safe(case):
    """Números, unidades, direcciones, siglas y honoríficos dentro de texto con comillas, puntos y guiones de fansub: no cambia
    ninguna letra ni cifra, las etiquetas siguen y aplicarlo dos veces da lo mismo."""
    from lnc.motor import convert
    r, prose = case.rng, Prose(case.rng)
    parts = []
    for _ in range(r.randrange(2, 5)):
        said = prose.sentence()
        kind = r.randrange(6)
        parts.append((said, f'"{said}"', f"“{said}”", f"- {said}", f"{said[:-1]}...", f"<i>{said}</i>")[kind])
    risky = case.cycle("dato", RISKY)
    parts.insert(r.randrange(len(parts) + 1), risky)
    text = " ".join(parts)
    case.content(text)
    once = case.engine(convert._typography, text)
    case.equal("mismas letras y cifras", words(visible(text)), words(visible(once)), critical=True)
    case.equal("mismas etiquetas", re.findall("<[^>]+>", text), re.findall("<[^>]+>", once))
    case.equal("dos veces da lo mismo", once, convert._typography(once))
    keep = risky if not re.search(r"['’\s-]", risky) else ""
    if keep:
        case.check("el dato sigue igual", keep in once, keep, once)
    case.count("tipografía idempotente", once == convert._typography(once), 1)


@family("grammar", "informe-sano", "control")
def report_sound(case):
    """Prosa correcta con nombres, cifras, emojis y varios idiomas: ningún aviso de lengua."""
    prose = Prose(case.rng)
    texts = prose.story(case.pick("párrafos", (10, 25, 60)))
    extra = case.cycle("añadido", ("", "El tren salió a las 10:45 y llegó a las 12:30.", "—¡Buenos días, senpai! —dijo Aoi.",
                                   "Pagó 1.200 yenes por el billete.", "El cartel decía «Welcome» en letras rojas.",
                                   "Medía 1,82 m y pesaba 70 kg.", "El doctor Vega vivía en el n.º 5 de la calle Mayor."))
    if extra:
        texts.append(extra)
    case.content(texts)
    found = [i for i in case.engine(_report, _blocks(texts)) if i.kind not in ("short", "repeated", "duplicate", "lower", "end")]
    case.count("falsas alarmas (párrafos)", len({i.block for i in found}), len(texts))
    case.check("sin avisos", not found, "", " / ".join(f"{i.title}: {i.before[:80]}" for i in found[:5]))


# qué es -> (párrafo sano, estropeado); el error se siembra en una frase propia para saber que es un error de verdad
MISTAKES = {
    "tilde que falta": ("Nadie recordó la canción del faro.", "Nadie recordó la cancion del faro."),
    "letras cambiadas": ("La biblioteca seguía abierta.", "La bilbioteca seguía abierta."),
    "letra de más": ("Encontró la puerta cerrada.", "Encontró la puertta cerrada."),
    "palabra repetida": ("Se sentó junto a la ventana.", "Se sentó junto a la la ventana."),
    "palabras pegadas": ("Volvió a casa sin decir nada.", "Volvió acasa sin decir nada."),
    "palabra partida": ("La muralla resistió tres días.", "La mura lla resistió tres días."),
    "espacio antes de la coma": ("Llegó tarde, como siempre.", "Llegó tarde , como siempre."),
    "signo sin pareja": ("Abrió la caja (la pequeña) y sonrió.", "Abrió la caja (la pequeña y sonrió."),
    "falta el signo de apertura": ("—¿Dónde está la llave?", "—Dónde está la llave?"),
    "minúscula tras punto": ("Cerró la puerta. Después se durmió.", "Cerró la puerta. después se durmió."),
    "sin traducir": ("Caminó hasta la puerta y desapareció con el viento.",
                     "He walked to the door and then he was gone with the wind."),
    "caracteres rotos": ("La canción terminó al anochecer.", "La canciÃ³n terminÃ³ al anochecer."),
    "haber y a ver": ("Vamos a ver qué hay dentro.", "Vamos haber qué hay dentro."),
    "concordancia": ("Las puertas estaban cerradas.", "Las puerta estaban cerradas."),
    "dequeísmo": ("Pienso que deberíamos irnos.", "Pienso de que deberíamos irnos."),
    "hubieron": ("Hubo muchos heridos aquella noche.", "Hubieron muchos heridos aquella noche."),
    "tilde de más": ("Ella fue la primera en llegar.", "Ella fué la primera en llegar."),
    "si no y sino": ("No era un lobo, sino un perro.", "No era un lobo, si no un perro."),
    "confusión de OCR": ("El hombre miró al niño.", "El hornbre miró al niño."),
    "punto repetido": ("Se marchó sin mirar atrás.", "Se marchó sin mirar atrás.."),
}


@family("grammar", "errores-sembrados", "media")
def seeded(case):
    """Un error conocido entre prosa sana: el informe lo señala, y su arreglo automático, si lo hay, no toca nada más."""
    what = case.cycle("error", tuple(MISTAKES))
    from lnc.motor import convert
    good, bad = MISTAKES[what]
    texts = Prose(case.rng).story(8, dialogue=0)
    spot = case.rng.randrange(len(texts))
    case.content(what, texts)
    before = {(i.kind, i.title) for i in _report(_blocks([*texts[:spot], good, *texts[spot:]])) if i.block == spot}
    blocks = _blocks([*texts[:spot], bad, *texts[spot:]])
    found = [i for i in case.engine(_report, blocks) if i.block == spot and (i.kind, i.title) not in before]
    case.count(f"exhaustividad: {what}", bool(found), 1)
    # lo que la tipografía ya arregla sola al exportar no necesita aviso
    alone = visible(convert._typography(bad, True)) == good
    case.check("avisa, o se arregla solo al exportar", found or alone, bad, "sin aviso")
    case.check("lo sano no avisa de lo mismo", not before, good, before)
    for i in found:
        if i.edit and i.confidence == "high" and isinstance(i.edit[2], str):
            fixed = visible(i.edit[2])
            case.count("arreglo automático correcto", fixed == good, 1)
            case.check("el arreglo deja la frase buena", fixed == good or i.edit[0] != spot, good, fixed)


@family("grammar", "posiciones", "difícil")
def positions(case):
    """LanguageTool cuenta en UTF-16: con emojis, banderas, letras fuera del plano básico y párrafos partidos, cada aviso cae en su
    palabra y ninguna sale dos veces."""
    from lnc.motor import grammar
    r, prose = case.rng, Prose(case.rng)
    limit = case.cycle("límite", (50_000, 900, 300))
    texts = []
    for _ in range(case.pick("párrafos", (3, 8, 20))):
        tokens = prose.paragraph().split(" ")
        for _ in range(r.randrange(4)):
            tokens.insert(r.randrange(len(tokens) + 1), r.choice(WIDE))
        for _ in range(r.randrange(3)):
            tokens.insert(r.randrange(len(tokens) + 1), "zzfalta")
        texts.append(" ".join(tokens))
    case.content(limit, texts)

    def post(base, fields, tries=3):
        """Un servidor que marca «zzfalta», con las posiciones de Java."""
        text = fields["text"]
        return {"matches": [{"offset": len(text[:m.start()].encode("utf-16-le")) // 2, "length": 7, "message": "Errata",
                             "replacements": [{"value": "falta"}], "rule": {"id": "X", "category": {"id": "TYPOS"}}}
                            for m in re.finditer("zzfalta", text)]}

    cache = case.dir / "g.json"
    with patch.object(grammar, "_post", post):
        case.engine(grammar.review, cache, "http://local", texts, "es", limit=limit)
        found = grammar.load(cache, "es")
        again = grammar.review(cache, "http://local", texts, "es", limit=limit)
    for text in texts:
        rows = found.get(grammar.key(text), [])
        spots = [m.start() for m in re.finditer("zzfalta", text)]
        case.count("avisos en su sitio", sum(row[0] in spots for row in rows), len(spots))
        case.equal("cada aviso en su palabra, una vez", spots, sorted(row[0] for row in rows))
    case.equal("lo revisado no se vuelve a pedir", 0, again.checked)
    from lnc.motor import convert
    blocks = _blocks(texts)
    for issue in grammar.issues(blocks, found)[:4]:
        fixed = visible(issue.edit[2]) if issue.edit else ""
        source = convert._plain(blocks[issue.block])
        case.check("aceptar cambia solo esa palabra", fixed.replace("zzfalta", "").replace("falta", "") ==
                   " ".join(source.split()).replace("zzfalta", ""), source, fixed, critical=True)


@family("grammar", "orden-de-arreglos", "extrema")
def order(case):
    """Varios errores en el mismo párrafo: aceptar los arreglos en cualquier orden llega al mismo texto, y no quedan bucles."""
    kinds = case.rng.sample([k for k in MISTAKES if k not in ("sin traducir",)], case.cycle("errores", (2, 3, 4)))
    text = " ".join(MISTAKES[k][1] for k in kinds if not MISTAKES[k][1].startswith("—"))
    case.content(text)

    def settle(rng):
        line, seen = text, set()
        for step in range(40):
            found = [i for i in case.engine(_report, _blocks([line])) if i.edit and i.edit[:2] == (0, 1)
                     and i.confidence == "high" and i.edit[2]]
            if not found:
                return line, True
            line = visible(rng.choice(found).edit[2])
            if line in seen:
                return line, False
            seen.add(line)
        return line, False

    ends = [settle(random.Random(n)) for n in range(4)]
    case.check("sin bucles", all(done for _, done in ends), text, ends)
    case.count("mismo final en cualquier orden", len({line for line, _ in ends}) == 1, 1)
    case.check("mismo final en cualquier orden", len({line for line, _ in ends}) == 1, ends[0][0], " ‖ ".join({t for t, _ in ends}))


@family("grammar", "nombres", "media")
def names(case):
    """Nombres propios, honoríficos y términos de la serie que el diccionario no trae: con glosario, ningún aviso."""
    r = case.rng
    made = ["".join(r.choice(("ka", "ri", "zu", "mo", "ne", "sha", "gro", "vel", "tha", "ryn")) for _ in range(r.randrange(2, 5))).capitalize()
            for _ in range(4)]
    base = Prose(r).story(12)
    texts = [re.sub("|".join(NAMES), lambda m: r.choice(made) + r.choice(("", "-san", "-sama", "")), t) for t in base]
    texts += [f"{name} cerró la puerta." for name in made for _ in range(2)]
    case.content(texts)
    found = [i for i in case.engine(_report, _blocks(texts), glossary=made) if i.kind in ("unknown-word", "glossary", "name-variant", "typo")
             and any(n in i.before for n in made)]
    case.count("falsas alarmas en nombres", len(found), len(texts))
    case.check("los nombres del glosario no avisan", not found, made, " / ".join(f"{i.title}: {i.before[:70]}" for i in found[:4]))


@family("grammar", "reemplazos", "difícil")
def replacements(case):
    """Reemplazos del usuario sobre texto con etiquetas y entidades: cambia lo pedido, nunca una etiqueta ni parte de otra palabra."""
    from lnc.motor import convert
    r, prose = case.rng, Prose(case.rng)
    word, new = case.cycle("cambio", (("i", "I"), ("span", "tramo"), ("amp", "voltio"), ("Mira", "Mirai"), ("sol", "luna"), ("&", "y")))
    base = f"{prose.sentence()} {word} <i>{word} {prose.sentence()}</i> consol{word} <span class=\"nota\">{word}</span> A &amp; B"
    if word == "&":
        base = base.replace(" & ", " &amp; ").replace(">&", ">&amp;").replace("consol& ", "")
    case.content(word, base)
    fixed = case.engine(convert._replace, base, convert._rules([(word, new)]))
    case.equal("mismas etiquetas", re.findall("<[^>]+>", base), re.findall("<[^>]+>", fixed), critical=True)
    want = re.sub(rf"(?<!\w){re.escape(word)}(?!\w)", new, visible(base))
    case.equal("cambia solo lo pedido", want, visible(fixed))
