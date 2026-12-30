"""El guion: qué se lee, con qué voz y cuánto se calla después. Un fragmento es lo que se graba de una vez: si el párrafo cambia, solo se
vuelve a grabar el suyo."""
import dataclasses
import re

from lnc.motor import dialogue
from lnc.motor.export.ir import plain_text

NARRATOR = ""  # el nombre del narrador en el reparto: el personaje que nadie es
PAUSES = {"heading": 1.2, "p": .45, "break": 1.5, "part": .15}  # segundos de silencio detrás de cada cosa
LIMITS = {"rate": (.5, 2.0, 1.0), "pitch": (-10, 10, 0), "pause": (.3, 3.0, 1.0)}  # lo que se puede pedir y lo que vale sin decirlo
LONGEST = 700  # letras de un fragmento: uno enorme no se puede cancelar ni rehacer a medias


@dataclasses.dataclass(frozen=True)
class Fragment:
    """block: el número del párrafo (reading); who: quién lo dice (NARRATOR o un personaje); text: lo que se pronuncia; pause: el silencio de detrás."""
    block: int
    who: str
    text: str
    pause: float


def clean_cast(data):
    """{quién: {"voice", "rate", "pitch"}} con solo lo que se entiende."""
    out = {}
    for who, given in data.items() if isinstance(data, dict) else ():
        if isinstance(who, str) and isinstance(given, dict):
            kept = {"voice": given["voice"]} if isinstance(given.get("voice"), str) else {}
            for key in ("rate", "pitch"):
                low, high, usual = LIMITS[key]
                value = given.get(key, usual)
                kept[key] = min(high, max(low, value)) if type(value) in (int, float) else usual
            out[who] = kept
    return out


def say(text, spelling=()):
    """El texto como se pronuncia: sin marcas, y con cada palabra de spelling ([(palabra, cómo suena)]) cambiada."""
    text = dialogue.plain(text)
    for word, sound in spelling:
        if word.strip():
            text = re.sub(rf"(?<!\w){re.escape(word.strip())}(?!\w)", lambda _, sound=sound: sound.strip(), text, flags=re.I)
    # las rayas y los corchetes no se leen; una serie de puntos es una pausa
    text = re.sub(r"[—―─–•*_#|\[\]{}<>~]+", " ", text)
    return " ".join(re.sub(r"\.{2,}|…+", "… ", text).split())


def _pieces(text):
    """El texto en trozos de menos de LONGEST letras, cortado por frases."""
    out = [""]
    for sentence in re.split(r"(?<=[.!?…»”])\s+", text):
        while len(sentence) > LONGEST:  # una frase sin puntos: por donde se pueda
            cut = max(sentence.rfind(mark, 0, LONGEST) for mark in ", ;") + 1 or LONGEST
            out.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if out[-1] and len(out[-1]) + len(sentence) > LONGEST:
            out.append("")
        out[-1] = f"{out[-1]} {sentence}".strip()
    return [piece for piece in out if piece]


def reading(doc):
    """[(título, [(número, tipo, texto, bloque)])] de lo que se lee de un ExportDocument: sin ilustraciones, tablas, notas ni títulos
    ocultos. número: uno por párrafo, para saber a qué hora suena; bloque: el del libro, para saber quién habla."""
    out, number = [("Inicio", [])], 0
    for node in doc.nodes:
        what, block = type(node).__name__, node.origin[0]
        if what == "HeadingNode":
            if node.level == 1:
                out.append((node.text, []))
            found = [] if node.hidden else [("heading", node.text)]
        elif what == "BreakNode":
            found = [("break", "")]
        else:
            paragraphs = {"ParagraphNode": lambda: [node], "ListNode": lambda: node.items, "FrameNode": lambda: node.paragraphs}.get(what, list)()
            found = [("p", " ".join(plain_text(p.runs).split())) for p in paragraphs]
        for kind, text in found:
            out[-1][1].append((number, kind, text, block))
            number += 1
    return [(title, rows) for title, rows in out if any(re.search(r"\w", text) for _, _, text, _ in rows)]


def fragments(blocks, speakers=(), cast=(), spelling=(), slow=1.0):
    """[Fragment] de blocks, los de reading. speakers: {bloque: quién habla en él}; cast: los personajes con voz propia (los demás los lee
    el narrador); slow: multiplica los silencios."""
    speakers, out = dict(speakers), []
    for number, kind, text, origin in blocks:
        if kind == "break":
            if out:
                out[-1] = dataclasses.replace(out[-1], pause=max(out[-1].pause, PAUSES["break"] * slow))
            continue
        who, parts = speakers.get(origin), []
        if who and who in cast and kind == "p":
            parts = [(who if part == dialogue.SAID else NARRATOR, words) for part, words in dialogue.split(text)]
        parts = parts or [(NARRATOR, text)]
        mine = [(who, piece) for who, words in parts for piece in _pieces(say(words, spelling)) if re.search(r"\w", piece)]
        for n, (who, piece) in enumerate(mine):
            out.append(Fragment(number, who, piece, PAUSES["part" if n < len(mine) - 1 else kind if kind in PAUSES else "p"] * slow))
    return out
