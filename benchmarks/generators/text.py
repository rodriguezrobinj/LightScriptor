"""Texto sintético en español con su estructura conocida. Nada sale de una novela: frases armadas con piezas propias."""
from dataclasses import dataclass, field

SUBJECTS = ("la viajera", "el posadero", "la capitana", "el aprendiz", "una anciana del mercado", "el guardia de la puerta",
            "la maga de la torre", "el joven escudero", "la hermana mayor de Mira", "el herrero", "Mira", "Aoi", "Kenji", "Lucía",
            "Haruto", "la princesa", "el mensajero", "la niña del farol", "el viejo relojero", "Tomás", "el dragón dormido",
            "la bibliotecaria", "el barquero", "Sakura", "nadie en la aldea", "el gato de la posada", "la general", "el príncipe")
VERBS = ("cruzó el puente", "abrió la carta", "escuchó el rumor", "recogió la espada", "encendió el farol", "miró el mapa",
         "recordó la promesa", "cerró la ventana", "guardó silencio", "siguió el sendero", "contó las monedas",
         "reconoció aquella voz", "bajó las escaleras", "esperó junto al fuego", "volvió la cabeza", "dejó caer la llave",
         "examinó la herida", "perdió la cuenta de los días", "sostuvo la mirada", "pidió otra taza de té",
         "tachó el último nombre", "apartó la cortina", "murmuró una oración", "corrió hacia el muelle", "respiró hondo",
         "limpió la hoja con un paño", "leyó la inscripción", "encontró la salida", "golpeó la mesa", "sonrió sin ganas")
TAILS = ("antes de que cayera la noche", "sin decir una palabra", "mientras la lluvia golpeaba los cristales",
         "como si el tiempo no hubiera pasado", "aunque ya era demasiado tarde", "con las manos temblorosas",
         "bajo la luz azul de la luna", "porque no quedaba otra opción", "en el rincón más oscuro de la sala",
         "cuando sonaron las campanas", "a pesar del cansancio", "delante de todos los presentes",
         "con una calma que daba miedo", "al otro lado de la muralla", "igual que aquella primera vez",
         "sin saber que alguien vigilaba", "tal y como le habían enseñado", "entre el humo y las cenizas",
         "hasta que dejó de oír los pasos", "por si acaso", "en cuanto se quedó a solas", "con el corazón encogido",
         "después de tres días de camino", "según la costumbre del norte", "sin perder de vista la puerta", "")
LINKS = ("y", "pero", "así que", "y entonces", "aunque", "mientras", "porque")
REPLIES = ("no pienso volver", "ya lo sabía", "eso no cambia nada", "tenemos que irnos", "te he esperado toda la vida",
           "aquí no queda nadie", "me lo prometiste", "no mires atrás", "es una trampa", "hace frío", "todavía hay tiempo",
           "nadie te ha visto entrar", "quédate detrás de mí", "la puerta estaba abierta", "así empezó todo", "lo haré yo",
           "me duele la cabeza", "dame la mano", "solo era un sueño", "ha dejado de llover")
QUESTIONS = ("de verdad crees eso", "quién ha abierto la puerta", "cuánto falta para llegar", "por qué no me lo dijiste",
             "has oído ese ruido", "dónde está la llave", "te encuentras bien", "qué hacemos ahora", "vas a venir o no")
SHOUTS = ("corre", "cuidado", "no la toques", "basta ya", "detrás de ti", "a cubierto", "ayuda", "que alguien la detenga")
TAGS = ("dijo", "preguntó", "respondió", "susurró", "murmuró", "añadió", "contestó", "gritó")
NAMES = ("Mira", "Aoi", "Kenji", "Lucía", "Haruto", "Tomás", "Sakura", "Elena", "Ryo", "Inés")
PLACES = ("la aldea de Brumas", "el paso del norte", "la torre del reloj", "el puerto viejo", "la academia", "el bosque de sal",
          "la ciudad flotante", "el templo hundido", "la posada del ciervo", "el archivo real", "la llanura roja", "el faro")
TITLES = ("El puente roto", "La llave de plata", "Cenizas en la nieve", "Una visita inesperada", "El último tren", "Promesas",
          "Lo que calló la torre", "Doce campanadas", "El mapa sin nombre", "Fuego lento", "La hermana del dragón", "Marea baja",
          "Un trato justo", "La habitación vacía", "Al otro lado del espejo", "El invierno más largo", "Sombras chinescas",
          "Rumbo al sur", "La espada prestada", "Nadie duerme", "El precio del maná", "Tres noches", "Regreso", "La carta quemada")


SCALE = 1.0  # parte de los párrafos que se queda «replay --reduce» para achicar un caso que falla


@dataclass
class Item:
    """Un trozo del libro tal como es de verdad, antes de maquetarlo."""
    kind: str  # heading, p, image, break, note, table
    text: str = ""
    style: str = ""  # lo que pide a la maqueta: center, right, verse…
    data: dict = field(default_factory=dict)


def capital(text):
    for i, c in enumerate(text):
        if c.isalpha():
            return text[:i] + c.upper() + text[i + 1:]
    return text


class Prose:
    """Frases y párrafos al azar, siempre los mismos con el mismo generador."""

    def __init__(self, rng):
        self.rng = rng

    def clause(self):
        r = self.rng
        tail = r.choice(TAILS)
        return f"{r.choice(SUBJECTS)} {r.choice(VERBS)}{' ' + tail if tail else ''}"

    def sentence(self, end=None):
        r = self.rng
        text, kind = self.clause(), r.random()
        if kind < 0.35:
            text += f", {r.choice(LINKS)} {self.clause()}"
        elif kind < 0.45:
            text = f"en {r.choice(PLACES)}, {text}"
        return capital(text) + (end or r.choice((".", ".", ".", ".", ".", "…", "!") if kind > 0.9 else (".",)).replace("!", "."))

    def paragraph(self, sentences=None):
        return " ".join(self.sentence() for _ in range(sentences or self.rng.choice((1, 2, 2, 3, 3, 4, 5))))

    def reply(self):
        r, kind = self.rng, self.rng.random()
        if kind < 0.3:
            return f"¿{capital(r.choice(QUESTIONS))}?"
        if kind < 0.45:
            return f"¡{capital(r.choice(SHOUTS))}!"
        return capital(r.choice(REPLIES)) + r.choice((".", ".", ".", "…"))

    def dialogue(self, inciso=None):
        """Una intervención con raya, con o sin acotación."""
        r = self.rng
        said = self.reply()
        if not (r.random() < 0.5 if inciso is None else inciso):
            return "—" + said
        tag, name = r.choice(TAGS), r.choice(NAMES)
        said = said[:-1] if said.endswith(".") else said
        more = r.random()
        if more < 0.5:
            return f"—{said} —{tag} {name}."
        return f"—{said} —{tag} {name}—. {self.reply()}"

    def title(self):
        return self.rng.choice(TITLES)

    def story(self, paragraphs, dialogue=0.35):
        """Una sucesión de párrafos de narración y diálogo, sin dos seguidos iguales."""
        out = []
        while len(out) < paragraphs:
            text = self.dialogue() if self.rng.random() < dialogue else self.paragraph()
            if not out or out[-1] != text:
                out.append(text)
        # se generan todos y sobran los últimos: el azar de lo que viene después no cambia
        return out if SCALE == 1 else out[:max(2, round(paragraphs * SCALE))]

    def book(self, chapters=2, paragraphs=6, label="Capítulo {}: {}", dialogue=0.35):
        items = []
        for n in range(1, chapters + 1):
            items.append(Item("heading", label.format(n, self.title())))
            items += [Item("p", text) for text in self.story(paragraphs, dialogue)]
        return items
