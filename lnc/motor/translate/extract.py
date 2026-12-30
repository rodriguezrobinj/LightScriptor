"""Lo que pasa en un capítulo, leído por la IA: personajes, sucesos, relaciones, atributos, lugares y decisiones. Cada hecho trae la frase
de la que sale; si esa frase no está en el texto, el hecho se tira."""
from lnc.motor.series import bible, narrative
from lnc.motor.series.cards import PROPOSED

from .budget import cost
from .capabilities import capabilities
from .engines import AI, ENGINES, LANG_NAMES
from .extras import count_tokens
from .prompts import DATA_ONLY
from .transport import TranslateError

PART = 24_000   # letras por petición: con más, la IA se deja hechos
REPLY = 1400    # tokens de una respuesta, para calcular lo que cuesta
KINDS = {"event": "Suceso", "character": "Personaje", "relationship": "Relación", "place": "Lugar", "organization": "Organización",
         "ability": "Habilidad", "object": "Objeto"}
ATTRIBUTES = {"age": "edad", "eyes": "ojos", "hair": "cabello", "status": "estado", "personality": "carácter", "speech": "forma de hablar",
              "ability": "habilidad", "origin": "origen", "gender": "género", "species": "especie", "rank": "rango", "treatment": "trato"}


def parts(paragraphs):
    """El capítulo en trozos que caben en una petición, sin partir párrafos."""
    out, size = [[]], 0
    for text in paragraphs:
        if out[-1] and size + len(text) > PART:
            out.append([])
            size = 0
        out[-1].append(text)
        size += len(text)
    return ["\n".join(p) for p in out if p]


def _system(src, known):
    said = ("\nAlready known, do not repeat:\n" + "\n".join(known)) if known else ""
    return (
        f"You read one passage of a novel written in {LANG_NAMES.get(src, src)} and list the facts a careful editor would write down to keep "
        "the series consistent. Reply only with a JSON object with a single key \"facts\": a list of at most 25 objects, each with:\n"
        f"\"kind\": one of {', '.join(KINDS)};\n"
        "\"subject\": the name exactly as written in the passage;\n"
        "\"other\": for a relationship, the other character's name; otherwise \"\";\n"
        f"\"attribute\": what changes or is stated about a character, one of {', '.join(ATTRIBUTES)}, or \"\";\n"
        "\"value\": the value of that attribute in Spanish, a few words (status: vivo, muerto, herido...);\n"
        "\"moment\": the date or day inside the story, only if the passage says it (día 3, año 1874);\n"
        "\"fact\": one short sentence in Spanish;\n"
        "\"quote\": the exact words of the passage that prove it, copied without any change, 25 words at most.\n"
        "Only what the passage says: never guess, never use what you know of the novel. Lies, dreams and suspicions of a character are not facts. "
        "Skip trivial actions. " + DATA_ONLY + said)


def estimate(name, model, chapters, src):
    """(peticiones, tokens, USD o None si no se sabe el precio) de leer esos capítulos: [[párrafo]]."""
    pieces = [p for paragraphs in chapters for p in parts(paragraphs)]
    tokens_in, tokens_out = sum(count_tokens(p) for p in pieces) + len(pieces) * count_tokens(_system(src, ())), len(pieces) * REPLY
    price = capabilities(ENGINES[name], model or ENGINES[name].get("model", "")).price
    return len(pieces), tokens_in + tokens_out, cost(price, tokens_in, tokens_out)


def extract(name, chapter, paragraphs, src, api_key="", model="", base="", timeline=()):
    """(propuestas, cuántas se tiraron por no tener prueba en el texto) de un capítulo. timeline: lo ya apuntado, también lo rechazado, que
    no se repite. TranslateError si no se puede."""
    from . import tasks
    engine = ENGINES[name]
    if engine["kind"] not in AI:
        raise TranslateError("Solo una IA puede leer el capítulo: elige una en «Motor».")
    out, lost = [], 0
    for text in parts(paragraphs):
        names = {r["subject"] for r in timeline if bible.appears(r["subject"], text)}
        known = [f"{r['subject']}: {r['fact']}" for r in timeline if r["subject"] in names][:40]
        try:
            found = tasks._json(tasks._chat(name, engine, _system(src, known), text, api_key, model or engine.get("model", ""),
                                            base or engine["base"])).get("facts")
        except tasks._Mismatch:
            found = None
        if not isinstance(found, list):
            raise tasks.failure(f"{name} no devolvió una lista de hechos que se entienda. Prueba otro modelo.", "contenido")
        for raw in found[:40]:
            if not isinstance(raw, dict) or not all(isinstance(raw.get(k, ""), str) for k in ("kind", "subject", "fact", "quote", "other", "value",
                                                                                              "attribute", "moment")):
                lost += 1
                continue
            row = bible.clean([{"kind": KINDS.get(raw.get("kind", "").casefold()), "subject": raw.get("subject", ""), "fact": raw.get("fact", ""),
                                "fragment": raw.get("quote", ""), "chapter": chapter, "state": PROPOSED, "other": raw.get("other", ""),
                                "attribute": ATTRIBUTES.get(raw.get("attribute", "").casefold(), ""), "value": raw.get("value", ""),
                                "moment": raw.get("moment", "")}])
            if not row or not narrative.proves(raw.get("quote", ""), text) or not bible.appears(row[0]["subject"], text):
                lost += 1
            elif not narrative.known([*timeline, *out], row[0]):
                out += row
    return out, lost
