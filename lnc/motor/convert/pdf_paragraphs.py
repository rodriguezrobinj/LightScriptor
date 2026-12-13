"""Decisión de párrafo del PDF: si una línea abre párrafo o sigue el anterior, con su puntuación y las pistas que
la dieron, y las uniones dudosas que avisa el informe de calidad."""

import re
from dataclasses import dataclass


PARAGRAPH_SCORE = 3
INDENT_WEIGHT = 5      # una sangría vence a un ajuste dudoso
WORD_FIT_WEIGHT = 3    # si cabía la palabra siguiente, el salto fue deliberado
SPACING_WEIGHT = 5     # el aire también separa párrafos que llegan al margen
DIALOGUE_WEIGHT = 5    # al cambiar de página, la apertura de diálogo vence a un margen lleno
STYLE_WEIGHT = 2       # la cursiva refuerza otros indicios de que empieza una carta o un pensamiento
PAGE_WEIGHT = 5        # el marcador o el cierre de frase ya señalaban el cambio de página
DROP_CAP_WEIGHT = 8    # la capitular abre el párrafo aunque su línea empiece más abajo
HYPHEN_WEIGHT = -12    # un guion de partición deja la palabra a medias
WRAP_WEIGHT = -2       # si la palabra no cabía, hace falta otra señal para cortar

DIALOGUE_OPEN = ('—', '―', '─', '–', '«', '“', '"', '「')
DIALOGUE_CLOSE = ('»', '”', '"', '’', '」')
SENTENCE_END = re.compile(r'[.!?…]["”»’」)\]]*$')
SPEECH_TAG = re.compile(r'[!?,…]["”»’」)]*$')  # acotación tras «…a todos,"» o «…ocultarlo…”» (Kage 7)
LINE_HYPHEN = re.compile(r'\w-$')
DOUBTFUL_OPEN = "¡¿—–-«\"“'(["  # signos que pueden abrir la frase delante de su mayúscula


@dataclass(frozen=True)
class Decision:
    new: bool               # la línea abre párrafo
    score: float            # suma de pesos; ±inf cuando una regla decide sola (minúscula, centrada)
    reasons: tuple = ()     # pistas que sumaron: «sangría», «cabía», «aire», «diálogo»…


def _sentence_end(text):
    return bool(SENTENCE_END.search(text))


def decide(previous, row, room, *, indented, centered=False, spaced=False, style=False, across=False,
           page_start=False):
    """¿Abre párrafo la línea row tras previous (texto de la anterior, que dejó room de hueco hasta el margen)?"""
    ended = _sentence_end(previous)
    # Una continuación en minúscula puede ir centrada (Maryoku 1, Eminence 7).
    if row.text[:1].islower() and (not ended or SPEECH_TAG.search(previous)):
        return Decision(False, float("-inf"), ("minúscula",))
    if centered:
        return Decision(True, float("inf"), ("centrada",))
    hyphen = bool(LINE_HYPHEN.search(previous))
    fits = row.lead > 0 and room > row.lead + 0.3 * row.size
    wrap = row.lead > 0 and not fits and not ended and not hyphen
    opens = row.text.startswith(DIALOGUE_OPEN)
    closes = ended and previous.endswith(DIALOGUE_CLOSE)
    dialogue = (opens and (ended or not across and previous.endswith(':'))
                # «¿Qué…?» y «¡No…!» tras cerrar un diálogo abren párrafo como una mayúscula
                or closes and (room > 0.3 * row.size or opens or row.text.lstrip('¡¿')[:1].isupper()))
    signals = (("sangría", INDENT_WEIGHT, indented), ("cabía", WORD_FIT_WEIGHT, fits), ("aire", SPACING_WEIGHT, spaced),
               ("diálogo", DIALOGUE_WEIGHT, dialogue), ("cursiva", STYLE_WEIGHT, style),
               ("página", PAGE_WEIGHT, page_start), ("capitular", DROP_CAP_WEIGHT, row.drop_cap),
               ("guion", HYPHEN_WEIGHT, hyphen), ("no cabía", WRAP_WEIGHT, wrap))
    score = sum(weight for _, weight, on in signals if on)
    return Decision(score >= PARAGRAPH_SCORE, score, tuple(name for name, _, on in signals if on))


def _paragraph_break(previous, row, room, **signals):
    return decide(previous, row, room, **signals).new


def mark_doubtful(joins):
    """Apunta en cada párrafo las líneas que lo siguieron sin estar claro, para el informe de calidad. Oukoku 2:
    en un texto justificado, una línea que acaba frase lejos del margen suele cerrar el párrafo, pero si la
    palabra siguiente no cabía y no hay sangría ni aire, el PDF no lo dice. Sin justificar, eso no dice nada.
    joins: (párrafo, hueco de la línea anterior, tamaño, ¿acababa frase?, texto de la línea que siguió)."""
    if not joins or sum(room < 0.5 * size for _, room, size, _, _ in joins) < 0.75 * len(joins):
        return
    for para, room, size, ended, text in joins:
        if ended and room > 1.5 * size and not para.align and text.lstrip(DOUBTFUL_OPEN)[:1].isupper():
            para.doubtful += (text.strip()[:40],)
