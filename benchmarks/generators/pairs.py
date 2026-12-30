"""Pares original-traducción con su significado conocido: cada frase se arma en inglés y en español desde la misma estructura,
así que se sabe qué dice cada trozo. Estropear la estructura y volver a escribir solo el español da un error de verdad en una
frase bien escrita. Todo está escrito para el laboratorio."""
import copy
import re
from dataclasses import dataclass

# (inglés, [formas en español], género)
SUBJECTS = [
    ("The traveler", ["La viajera"], "f"), ("The innkeeper", ["El posadero"], "m"), ("The captain", ["La capitana"], "f"),
    ("The apprentice", ["El aprendiz"], "m"), ("An old woman from the market", ["Una anciana del mercado"], "f"),
    ("The gate guard", ["El guardia de la puerta"], "m"), ("The blacksmith", ["El herrero"], "m"), ("Mira", ["Mira"], "f"),
    ("Kenji", ["Kenji"], "m"), ("Haruto", ["Haruto"], "m"), ("The princess", ["La princesa"], "f"),
    ("The messenger", ["El mensajero"], "m"), ("Sakura", ["Sakura"], "f"), ("The librarian", ["La bibliotecaria"], "f"),
    ("The boatman", ["El barquero"], "m"), ("Aoi", ["Aoi"], "f")]
# (inglés, en negativo, [español], [español en negativo])
VERBS = [
    ("opened the letter", "did not open the letter", ["abrió la carta"], ["no abrió la carta"]),
    ("crossed the bridge", "did not cross the bridge", ["cruzó el puente"], ["no cruzó el puente", "no llegó a cruzar el puente"]),
    ("picked up the sword", "did not pick up the sword", ["recogió la espada", "tomó la espada"], ["no recogió la espada"]),
    ("lit the lantern", "did not light the lantern", ["encendió el farol"], ["no encendió el farol"]),
    ("looked at the map", "did not look at the map", ["miró el mapa", "observó el mapa"], ["no miró el mapa"]),
    ("remembered the promise", "did not remember the promise", ["recordó la promesa", "se acordó de la promesa"],
     ["no recordó la promesa", "no se acordó de la promesa"]),
    ("closed the window", "did not close the window", ["cerró la ventana"], ["no cerró la ventana"]),
    ("told the truth", "did not tell the truth", ["dijo la verdad", "contó la verdad"], ["no dijo la verdad"]),
    ("recognized that voice", "did not recognize that voice", ["reconoció aquella voz"], ["no reconoció aquella voz"]),
    ("went down the stairs", "did not go down the stairs", ["bajó las escaleras"], ["no bajó las escaleras"]),
    ("waited by the fire", "did not wait by the fire", ["esperó junto al fuego"], ["no esperó junto al fuego"]),
    ("dropped the key", "did not drop the key", ["dejó caer la llave"], ["no dejó caer la llave"]),
    ("found the way out", "never found the way out", ["encontró la salida"], ["nunca encontró la salida", "jamás dio con la salida"]),
    ("hit the table", "did not hit the table", ["golpeó la mesa"], ["no golpeó la mesa"]),
    ("read the inscription", "never read the inscription", ["leyó la inscripción"], ["nunca leyó la inscripción"]),
    ("left the room", "did not leave the room", ["salió de la habitación"], ["no salió de la habitación"])]
TAILS = [
    ("before nightfall", ["antes de que cayera la noche", "antes del anochecer"]),
    ("while the rain beat against the glass", ["mientras la lluvia golpeaba los cristales"]),
    ("although it was already too late", ["aunque ya era demasiado tarde"]),
    ("with trembling hands", ["con las manos temblorosas"]), ("under the blue moonlight", ["bajo la luz azul de la luna"]),
    ("in the darkest corner of the hall", ["en el rincón más oscuro de la sala"]),
    ("when the bells rang", ["cuando sonaron las campanas"]), ("in spite of the tiredness", ["a pesar del cansancio"]),
    ("in front of everyone present", ["delante de todos los presentes"]),
    ("on the other side of the wall", ["al otro lado de la muralla"]), ("just like that first time", ["igual que aquella primera vez"]),
    ("amid the smoke and the ashes", ["entre el humo y las cenizas"]), ("", [""])]
LINKS = [("because", ["porque"]), ("but", ["pero"]), ("so", ["así que", "por lo que"]), ("although", ["aunque"]),
         ("while", ["mientras"]), ("and then", ["y entonces", "y después"])]
OPPOSITE = {"because": ["aunque"], "although": ["porque"], "but": ["porque"], "so": ["aunque"]}
HEDGES = [("Perhaps", ["Quizá", "Tal vez"]), ("Maybe", ["Quizás", "A lo mejor"]), ("Apparently,", ["Al parecer,", "Por lo visto,"])]
CERTAIN = ["Sin duda,", "Desde luego,"]
NUMBERS = {2: ("two", "dos"), 3: ("three", "tres"), 4: ("four", "cuatro"), 5: ("five", "cinco"), 6: ("six", "seis"),
           7: ("seven", "siete"), 8: ("eight", "ocho"), 9: ("nine", "nueve"), 10: ("ten", "diez"), 12: ("twelve", "doce"),
           15: ("fifteen", "quince"), 20: ("twenty", "veinte"), 30: ("thirty", "treinta"), 40: ("forty", "cuarenta")}
# (inglés, español, otra unidad en español)
AMOUNTS = [("after {} days", "después de {} días", "después de {} semanas"), ("for {} hours", "durante {} horas", "durante {} minutos"),
           ("{} miles from the village", "a {} millas de la aldea", "a {} metros de la aldea"),
           ("in exchange for {} gold coins", "a cambio de {} monedas de oro", "a cambio de {} monedas de cobre"),
           ("with {} soldiers", "con {} soldados", "con {} caballos")]
RELATIVES = [("sister", "hermana", "prima"), ("brother", "hermano", "primo"), ("mother", "madre", "abuela"),
             ("father", "padre", "tío"), ("daughter", "hija", "sobrina"), ("uncle", "tío", "padre")]


@dataclass
class Sentence:
    subject: tuple
    verb: tuple
    tail: tuple
    denied: bool = False
    hedge: tuple = None
    amount: tuple = None      # (plantilla, número, en letras el inglés, en letras el español)
    relative: tuple = None    # «y su hermana»
    link: tuple = None        # (conector, otra frase)
    said: bool = False
    quiet: bool = False       # el español calla el sujeto

    def english(self):
        verb = self.verb[1] if self.denied else self.verb[0]
        parts = [self.subject[0], verb]
        if self.relative:
            parts.append(f"with {'her' if self.subject[2] == 'f' else 'his'} {self.relative[0]}")
        if self.amount:
            shape, n, words, _ = self.amount
            parts.append(shape[0].format(NUMBERS[n][0] if words else n))
        text = " ".join(p for p in (*parts, self.tail[0]) if p)
        if self.hedge:
            text = f"{self.hedge[0]} {_lower(text, self.subject[0])}"
        if self.link:
            other = self.link[1].english()
            text += f"{' ' if self.link[0][0] in ('because', 'while') else ', '}{self.link[0][0]} {_lower(other, self.link[1].subject[0])}"
        return text

    def spanish(self, rng):
        verb = rng.choice(self.verb[3] if self.denied else self.verb[2])
        parts = [verb if self.quiet else f"{rng.choice(self.subject[1])} {verb}"]
        if self.relative:
            parts.append(f"con su {self.relative[1]}")
        if self.amount:
            shape, n, _, words = self.amount
            parts.append(shape[1].format(NUMBERS[n][1] if words else n))
        text = " ".join(p for p in (*parts, rng.choice(self.tail[1])) if p)
        if self.hedge:
            text = f"{rng.choice(self.hedge[1])} {_lower(text, self.subject[0])}"
        text = text[0].upper() + text[1:]
        if self.link:
            other = self.link[1].spanish(rng)
            word = rng.choice(self.link[0][1])
            text += f"{' ' if word in ('porque', 'mientras') else ', '}{word} {_lower(other, self.link[1].subject[0])}"
        return text


def _lower(text, name):
    """En minúscula, salvo que empiece por un nombre propio."""
    return text if " " not in name and text.startswith(name) else text[0].lower() + text[1:]


class Pairs:
    """Pares al azar, siempre los mismos con el mismo generador."""

    def __init__(self, rng):
        self.rng = rng

    def sentence(self, link=0.35):
        r = self.rng
        out = Sentence(r.choice(SUBJECTS), r.choice(VERBS), r.choice(TAILS), denied=r.random() < 0.25)
        if r.random() < 0.15:
            out.hedge = r.choice(HEDGES)
        if r.random() < 0.3:
            words = r.random() < 0.5
            out.amount = (r.choice(AMOUNTS), r.choice(list(NUMBERS)), words, words or r.random() < 0.4)
        if r.random() < 0.15:
            out.relative = r.choice(RELATIVES)
        if r.random() < link:
            out.link = (r.choice(LINKS), self.sentence(0))
            out.link[1].hedge = None
        return out

    def paragraph(self, sentences):
        out = []
        for _ in range(sentences):
            s = self.sentence()
            while out and s.verb is out[-1].verb:
                s = self.sentence()
            out.append(s)
        return out


def english(sentences):
    return " ".join(s.english() + "." for s in sentences)


def spanish(sentences, rng, free=True):
    """La traducción. free: con las libertades de una buena (callar un sujeto repetido)."""
    out = []
    for n, s in enumerate(sentences):
        s = copy.copy(s)
        s.quiet = free and bool(n) and s.subject is sentences[n - 1].subject and not s.hedge
        out.append(s.spanish(rng) + ".")
    return " ".join(out)


# --- errores: cada uno cambia una copia de la estructura; None si el párrafo no se presta ---

def _where(sentences, rng, ok):
    found = [n for n, s in enumerate(sentences) if ok(s)]
    return rng.choice(found) if found else None


def drop_sentence(s, r):
    if len(s) < 2:
        return None
    del s[r.randrange(len(s))]
    return s


def drop_clause(s, r):
    n = _where(s, r, lambda x: x.link)
    if n is None:
        return None
    s[n].link = None
    return s


def drop_detail(s, r):
    n = _where(s, r, lambda x: x.tail[0] and len(x.tail[0].split()) > 3)
    if n is None:
        return None
    s[n].tail = TAILS[-1]
    return s


def add_sentence(s, r):
    s.insert(r.randrange(len(s) + 1), Pairs(r).sentence())
    return s


def add_clause(s, r):
    n = _where(s, r, lambda x: not x.link)
    if n is None:
        return None
    s[n].link = (r.choice(LINKS), Pairs(r).sentence(0))
    return s


def repeat_sentence(s, r):
    n = r.randrange(len(s))
    s.insert(n + 1, s[n])
    return s


def negation(s, r):
    s[r.randrange(len(s))].denied ^= True
    return s


def certainty(s, r):
    n = _where(s, r, lambda x: x.hedge)
    if n is None:
        return None
    s[n].hedge = (s[n].hedge[0], CERTAIN)
    return s


def cause(s, r):
    n = _where(s, r, lambda x: x.link and x.link[0][0] in OPPOSITE)
    if n is None:
        return None
    s[n].link = ((s[n].link[0][0], OPPOSITE[s[n].link[0][0]]), s[n].link[1])
    return s


def subject(s, r):
    n = r.randrange(len(s))
    s[n].subject = r.choice([x for x in SUBJECTS if x is not s[n].subject])
    return s


def quantity(s, r):
    n = _where(s, r, lambda x: x.amount)
    if n is None:
        return None
    shape, was, a, b = s[n].amount
    s[n].amount = (shape, r.choice([k for k in NUMBERS if k != was]), a, b)
    return s


def unit(s, r):
    n = _where(s, r, lambda x: x.amount)
    if n is None:
        return None
    shape, was, a, b = s[n].amount
    s[n].amount = ((shape[0], shape[2], shape[2]), was, a, b)
    return s


def relative(s, r):
    n = _where(s, r, lambda x: x.relative)
    if n is None:
        return None
    a, b, other = s[n].relative
    s[n].relative = (a, other, other)
    return s


def swap_sentences(s, r):
    if len(s) < 2:
        return None
    n = r.randrange(len(s) - 1)
    s[n], s[n + 1] = s[n + 1], s[n]
    return s


ERRORS = {"falta una frase": drop_sentence, "falta una oración": drop_clause, "falta un detalle": drop_detail,
          "sobra una frase": add_sentence, "sobra una oración": add_clause, "frase repetida": repeat_sentence,
          "negación": negation, "certeza": certainty, "causa": cause, "sujeto": subject, "cantidad": quantity, "unidad": unit,
          "parentesco": relative, "orden": swap_sentences}


def spoil(sentences, kind, rng):
    """La estructura con ese error, o None si no se presta."""
    copied = [copy.deepcopy(s) for s in sentences]
    for new, old in zip(copied, sentences):  # la copia profunda rompe el «es el mismo sujeto»
        new.subject, new.verb = old.subject, old.verb
    return ERRORS[kind](copied, rng)


def similar(a, b):
    return re.sub(r"\W+", "", a).casefold() == re.sub(r"\W+", "", b).casefold()
