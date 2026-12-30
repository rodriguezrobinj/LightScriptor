"""Confusiones que dejan una frase mal escrita con palabras bien escritas: «vamos haber», «no era un lobo, si no un perro»,
«las puerta estaban». Ni la ortografía ni la lista de erratas las ven. Pocas reglas y muy ceñidas: cada una se contó sobre
novelas reales, y ninguna corrige sola."""

import re

from lnc.motor.convert.markup import line_text

from .lemma import verb_lemma
from .lexicon import known, words
from .model import Issue, _around

ASKS = r"qué|que|si|cómo|quién|quiénes|cuál|cuáles|cuánto|cuántos|cuánta|cuántas|dónde|cuándo"
GOING = r"voy|vas|va|vamos|vais|van|iba|ibas|íbamos|iban|vayamos|vengo|viene|vino|ven|vienen|pasó|pasa"
HABER = re.compile(rf"\b(?:{GOING})\s+(?P<bad>haber)(?=\s+(?:{ASKS})\b)", re.I)  # «Haber si…» ya es la errata «aver»
A_VER = re.compile(r"\b(?:puede|podría|debe|debería|tiene que|tenía que|va a|iba a|suele|parece|pudo|podía|debía)\s+(?P<bad>a ver)"
                   r"(?=\s+(?:un|una|unos|unas|algún|alguna|algo|alguien|mucho|muchos|más|sido|\w+[ai]do)\b)", re.I)
NOT = re.compile(r"\b(?:no|nunca|jamás|ni|tampoco)\b", re.I)
SI_NO = re.compile(r",\s(?P<bad>si no)\s(?P<rest>(?:que|un|una|unos|unas|el|la|los|las|de|del|por|para|en|con|a|al|su|sus|mi|tu)\b[^.,;:!?…—»”\"]*)"
                   r"(?=[.!?…»”\"—]|$)")
# Con verbo detrás es una condición: «no grites, si no el guardia nos oirá»
CLAUSE = re.compile(r"me|te|se|nos|os|lo|le|les|\w+(?:ré|rás|rá|remos|réis|rán|rías?|rían|ríamos)|es|son|hay|va|van|está|están")
# Tras «sus», «unos»… solo cabe un nombre o un adjetivo; tras «los» también un verbo («los miraba»): ahí hace falta el plural de después
PLURAL = re.compile(r"(?<![\w-])(?<!los )(?<!las )(?P<det>mis|tus|sus|unos|unas|nuestros|nuestras|algunos|algunas|muchos|muchas|los|las|estos|estas|esos|esas)\s"
                    r"(?P<noun>[a-záéíóúñü]{4,}[aeo])(?=\s(?P<next>[a-záéíóúñü]+)|\W|$)", re.I)
SURE = frozenset("mis tus sus nuestros nuestras".split())
VERBS = frozenset("son eran están estaban estuvieron fueron parecen parecían tenían habían quedaron quedaban seguían".split())
NOUNLESS = frozenset("""once doce trece catorce quince siete nueve veinte treinta cuarenta cincuenta sesenta setenta ochenta noventa cuatro
    cinco mil casi siempre nunca ahora donde cuando mientras bastante demasiado aunque desde sobre entre ante mucho poco tanto cada
    otro alguna ambos apenas cerca fuera dentro antes incluso mismo todo clase""".split())


def _number(text):
    """(inicio, fin, nombre) de los nombres en singular con su determinante en plural."""
    lexicon = words()
    if not lexicon:
        return
    for m in PLURAL.finditer(text):
        noun, det = m["noun"], m["det"].lower()
        if noun in NOUNLESS or noun.startswith(("dieci", "veinti")) or noun.endswith(("ía", "aba")) or noun != noun.lower() or not known(noun, lexicon) or not known(noun + "s", lexicon):
            continue
        if det in SURE and not verb_lemma(noun) or (m["next"] or "") in VERBS:
            yield m.start(), m.end("noun"), noun


def check_confusions(ctx, k, b, line, text):
    """Avisos «a-ver», «sino» y «plural» de un párrafo en español."""
    found = []

    def add(kind, title, start, end, problem, solution):
        found.append(Issue(kind, k, b.page, "Menor", title, problem, solution, _around(text, start, end), "", None, text[start:end],
                           confidence="medium"))
    by_hand = "con «Editar texto…» (tecla E)"
    if "aber" in text:
        for m in HABER.finditer(text):
            add("a-ver", "«haber» por «a ver»", m.start("bad"), m.end("bad"), "«haber» es el verbo de «hay» y «había»; para mirar o "
                "comprobar algo se escribe «a ver».", f"Si quiere decir «veamos», escribe «a ver» {by_hand}.")
    if "a ver" in text:
        for m in A_VER.finditer(text):
            add("a-ver", "«a ver» por «haber»", m.start("bad"), m.end("bad"), "Tras un verbo como «puede» o «debe» va el infinitivo "
                "«haber»: «puede haber alguien».", f"Escribe «haber» {by_hand}.")
    if ", si no " in text:
        for m in SI_NO.finditer(text):
            before = re.split(r"[.!?…:;]", text[:m.start()])[-1]
            rest = re.findall(r"[^\W\d_]+", m["rest"].lower())
            if NOT.search(before) and len(rest) <= 7 and not any(verb_lemma(w) or CLAUSE.fullmatch(w) for w in rest[1:]):
                add("sino", "«si no» por «sino»", m.start("bad"), m.end("bad"), "Para corregir lo que se acaba de negar se escribe "
                    "«sino», junto: «no era un lobo, sino un perro».", f"Si no es una condición, escribe «sino» {by_hand}.")
    for start, end, noun in _number(text):
        add("plural", "Concordancia de número", start, end, f"«{text[start:end]}» junta un plural con un singular.",
            f"Si son varios, escribe «{noun}s» {by_hand}.")
    return found
